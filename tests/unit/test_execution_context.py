"""Managed contexts keep existing canonical storage and cancelled admission fenced."""

from dataclasses import asdict
import json
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from jobagent.execution import context as C, store as S


@pytest.fixture
def managed(tmp_path, monkeypatch):
    from jobagent.config import get_settings
    from jobagent.tools import queue_ingest
    for name in ('state', 'data', 'outputs'):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(name.upper() + '_DIR', str(tmp_path / name))
    get_settings.cache_clear()
    state = tmp_path / 'state'
    conn = queue_ingest.connect(SimpleNamespace(state_dir=state))
    conn.executescript("""INSERT INTO companies(id,company,company_key) VALUES(1,'Acme','acme');
        INSERT INTO jobs(id,url,company,company_id,status) VALUES
        (1,'https://jobs.test/acme/1','Acme',1,'queued'),
        (2,'https://jobs.test/acme/2','Acme',1,'queued');""")
    S.ensure_schema(conn)
    run = S.create_execution(conn, str(uuid4()), {'scope': {'job_ids': [1]}})
    task = S.add_task(conn, run['id'], 'prepare', job_id=1)
    group = S.reserve_group(conn, run['id'], 'group-1', 2048)
    S.confirm_group_running(conn, group['id'], group['generation'], 'test-runtime')
    attempt = S.claim_task(conn, run['id'], 'one', group_id=group['id'])
    S.start_attempt(conn, attempt['id'], attempt['token'], 'test-runtime')
    runtime = state / 'runtime' / attempt['id']
    runtime.mkdir(parents=True)
    snapshot = state / 'snapshots' / run['id']
    snapshot.mkdir(parents=True)
    scope = C.Scope(run['id'], task['id'], attempt['id'], attempt['token'], group['id'],
                    group['generation'], 'prepare', state, runtime, snapshot,
                    tmp_path / 'outputs', 1, None)
    path = runtime / 'scope.json'
    body = {**asdict(scope), 'version': 1}
    body = {k: str(v) if isinstance(v, Path) else v for k, v in body.items()}
    path.write_text(json.dumps(body))
    path.chmod(0o600)
    monkeypatch.setenv(C.ENVIRONMENT, str(path))
    C._SEEN.clear()
    try:
        yield scope, conn, path
    finally:
        C._SEEN.clear()
        conn.close()
        get_settings.cache_clear()


def test_existing_database_routes_without_migration_or_private_clone(managed, monkeypatch):
    from jobagent import db
    scope, conn, _ = managed
    monkeypatch.setattr(db, 'create_schema', lambda *a: pytest.fail('worker migrated'))
    for path in (None, scope.database, scope.private_state / 'jobs.sqlite'):
        with db.connect(path) as opened:
            assert opened.execute('PRAGMA database_list').fetchone()[2] == str(scope.database)
            assert opened.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
    assert not scope.private_state.exists()
    with pytest.raises(C.ManagedContextError):
        db.connect(scope.runtime_root / 'clone.sqlite')


def test_context_loss_change_and_nonrunning_task_fail_closed(managed, monkeypatch):
    scope, conn, path = managed
    assert C.current() == scope
    monkeypatch.delenv(C.ENVIRONMENT)
    with pytest.raises(C.ManagedContextError):
        C.current()
    monkeypatch.setenv(C.ENVIRONMENT, str(path))
    with conn:
        conn.execute("UPDATE execution_tasks SET state='orphaned' WHERE id=?", (scope.task_id,))
    with pytest.raises(C.ManagedContextError):
        scope.assert_live(conn)


@pytest.mark.parametrize('change', ['version', 'nested', 'public'])
def test_invalid_scope_paths_and_private_permissions(managed, change):
    _, _, path = managed
    body = json.loads(path.read_text())
    if change == 'version':
        body['version'] = True
    elif change == 'nested':
        body['snapshot_root'] = body['runtime_root']
    else:
        path.chmod(0o644)
    path.write_text(json.dumps(body))
    with pytest.raises(C.ManagedContextError):
        C.current()


def test_cancel_after_acquisition_releases_even_retained_permit(managed):
    scope, conn, _ = managed
    checks = 0
    def cancel():
        nonlocal checks
        checks += 1
        if checks == 2:
            raise TimeoutError('cancelled before dispatch')
    with pytest.raises(TimeoutError):
        with scope.resource('llm', cancel_check=cancel, retain_until_stopped=True):
            pytest.fail('cancelled request dispatched')
    assert conn.execute("SELECT count(*) FROM execution_permits WHERE state='held'").fetchone()[0] == 0


def test_exhaustion_wait_checks_cancellation_without_masking_stale_owner(managed):
    scope, conn, _ = managed
    first = S.acquire_resource(conn, scope.attempt_id, scope.token, 'llm')
    second = S.acquire_resource(conn, scope.attempt_id, scope.token, 'llm')
    checks = 0
    def cancel():
        nonlocal checks
        checks += 1
        if checks > 1:
            raise TimeoutError('wait cancelled')
    with pytest.raises(TimeoutError):
        with scope.resource('llm', cancel_check=cancel):
            pytest.fail('exhausted request dispatched')
    assert conn.execute("SELECT count(*) FROM execution_permits WHERE state='held'").fetchone()[0] == 2


def test_cross_job_alias_and_early_filled_publication_are_guarded(managed):
    from jobagent import db
    from jobagent.steps.submit import record
    scope, conn, _ = managed
    with pytest.raises(C.ManagedIdentityConflict):
        db.ensure_job(conn, {'source_url': 'https://jobs.test/acme/2'}, 'other')
    with pytest.raises(C.ManagedIdentityConflict):
        db.record_url_alias(conn, 'https://jobs.test/acme/2', 'https://jobs.test/acme/1')
    jd = {'source_url': 'https://jobs.test/acme/1', 'company': 'Acme'}
    record(conn, scope.private_outputs / 'acme/1', jd, state='filled')
    assert conn.execute('SELECT count(*) FROM applications').fetchone()[0] == 0
    assert json.loads((scope.private_outputs / 'execution-application-record.json').read_text())['fields']['state'] == 'filled'
    with pytest.raises(C.ManagedContextError):
        record(conn, scope.private_outputs / 'acme/1', jd, state='submitted')


def test_company_controls_and_deletion_see_managed_ownership(managed):
    from jobagent.tools import company_queue, queue_admin
    scope, conn, _ = managed
    preview = company_queue.remove(conn, [1], preview=True)
    assert preview['active_count'] == 1
    assert queue_admin.delete(conn, [1])['refused'][0]['why'].startswith('a managed phase')
    company_queue.remove(conn, [1])
    assert conn.execute('SELECT company_cancel_requested FROM jobs WHERE id=1').fetchone()[0] == 1
    with pytest.raises(C.ManagedContextError):
        scope.assert_live(conn)


def test_durable_group_blocks_legacy_even_without_a_supervisor_flock(managed, monkeypatch):
    from jobagent.execution import admission
    scope, _, _ = managed
    monkeypatch.delenv(C.ENVIRONMENT)
    C._SEEN.clear()
    with pytest.raises(admission.ExecutionBusy):
        with admission.lease(scope.state_root):
            pytest.fail('legacy writer entered unresolved physical scope')
    with admission.lease(scope.state_root, supervisor=True):
        with pytest.raises(admission.ExecutionBusy):
            with admission.lease(scope.state_root):
                pytest.fail('authority changed inside supervisor')


def test_managed_human_requests_reject_expired_attempt_metadata(managed):
    scope, conn, _ = managed
    metadata = C.request_metadata()
    assert C.pending_owner_active(scope.state_root, metadata)
    with conn:
        conn.execute('UPDATE execution_attempts SET lease_until=0 WHERE id=?', (scope.attempt_id,))
    assert not C.pending_owner_active(scope.state_root, metadata)


def test_resource_queue_and_hold_times_follow_actual_owned_permit(managed):
    scope, conn, _ = managed
    from jobagent.execution.service import _resources
    ticket = S.begin_resource_wait(conn, scope.attempt_id, scope.token, 'llm')
    assert _resources(conn)['llm']['waiting'] == 1
    S.complete_resource_wait(conn, ticket, scope.attempt_id, scope.token)
    assert _resources(conn)['llm']['waiting'] == 0
    with scope.resource('llm'):
        current = conn.execute("SELECT * FROM execution_resource_waits WHERE state='acquired'").fetchone()
        assert current['acquired_at'] >= current['created_at']
        assert _resources(conn)['llm']['in_use'] == 1
    final = conn.execute('SELECT * FROM execution_resource_waits WHERE id=?', (current['id'],)).fetchone()
    assert final['state'] == 'released' and final['released_at'] >= final['acquired_at']


def test_cancel_immediately_revokes_worker_and_human_request_authority(managed):
    scope, conn, _ = managed
    metadata = C.request_metadata()
    S.command_execution(conn, scope.execution_id, str(uuid4()), 0, 'cancel')
    assert not C.pending_owner_active(scope.state_root, metadata)
    with pytest.raises(C.ManagedContextError):
        scope.assert_live(conn)


def test_managed_progress_uses_shared_logs_and_stable_public_job_identity(managed):
    from jobagent import progress
    from jobagent.log import runlog
    scope, _, _ = managed
    with progress.execution(new=True, execution_id='must-not-replace-owner',
                            job_dir=str(scope.private_outputs / 'acme/1')):
        log = runlog('managed-test', '1', quiet=True)
        log.info('Native managed phase started')
        path = log.path.with_suffix('.jsonl')
        log.close()
    assert path.parent == scope.state_root / 'logs'
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert all(row['execution_id'] == scope.execution_id and row['attempt_id'] == scope.attempt_id for row in rows)
    assert all(row['job_dir'] == 'outputs/acme/1' for row in rows)
