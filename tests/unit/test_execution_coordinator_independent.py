"""Independent SQLite crash-window regressions for host phase supervision."""

from dataclasses import asdict
import json
from pathlib import Path
from uuid import uuid4

import pytest

from jobagent.execution import artifacts as A, coordinator as C, runtime as R, store as S
from jobagent.execution.group import write_private


@pytest.fixture
def managed(tmp_path, monkeypatch):
    from jobagent.config import get_settings
    from jobagent.tools import queue_ingest
    for name in ('state', 'data', 'outputs'):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(name.upper() + '_DIR', str(tmp_path / name))
    monkeypatch.delenv('JOBAGENT_MANAGED_SCOPE', raising=False)
    get_settings.cache_clear()
    settings = get_settings()
    (settings.data_dir / 'applicant.yaml').write_text('name: Test Applicant\n')
    conn = queue_ingest.connect(settings)
    conn.executescript("""INSERT INTO companies(id,company,company_key) VALUES(1,'Acme','acme');
        INSERT INTO jobs(id,url,company,company_id,status) VALUES
        (1,'https://jobs.test/acme/1','Acme',1,'queued');""")
    S.ensure_schema(conn)
    supervisor = C.Supervisor(settings, image_id='sha256:' + 'a' * 64, validation=True)
    run = S.create_execution(conn, str(uuid4()), {'mode': 'multi-phase', 'scope': {'job_ids': [1]}})
    root = supervisor._execution_root(run['id'])
    root.mkdir()
    snapshot = root / 'inputs'
    frozen = A.snapshot_inputs(snapshot, {'data': settings.data_dir}, trusted_roots=[settings.data_dir])
    write_private(root / 'execution.json', {'version': 1, 'request': run['request'],
        'snapshot_fingerprint': frozen['fingerprint'], 'environment': {}, 'timezone': settings.timezone,
        'validation': True, 'canonical_data_root': str(settings.data_dir),
        'pacing': {'max_per_company': 0, 'window_days': 7}})
    try:
        yield supervisor, conn, run, snapshot
    finally:
        conn.close()
        get_settings.cache_clear()


def owner(world, *, start=True):
    supervisor, conn, run, snapshot = world
    task = S.add_task(conn, run['id'], 'prepare', job_id=1, input_fingerprint='a' * 64)
    group = S.reserve_group(conn, run['id'], 'group-1', 2048)
    ref = R.RuntimeRef('container', R._name(group['id'], 1), 'b' * 64, group['id'], 1)
    S.confirm_group_running(conn, group['id'], 1, ref.identity)
    group = dict(conn.execute('SELECT * FROM execution_groups WHERE id=?', (group['id'],)).fetchone())
    folder = supervisor._execution_root(run['id']) / 'groups' / group['id']
    (folder / 'completed').mkdir(parents=True)
    group.update(root=folder, ref=ref)
    attempt = S.claim_task(conn, run['id'], 'worker', group_id=group['id'])
    if start:
        S.start_attempt(conn, attempt['id'], attempt['token'], ref.identity)
    scope = supervisor._scope(run, task, attempt, group, snapshot)
    return group, attempt, scope


def completed_success(world):
    _, conn, _, snapshot = world
    group, attempt, scope = owner(world)
    A.prepare_attempt(scope, snapshot)
    directory = scope.private_outputs / 'acme/1'
    directory.mkdir(parents=True)
    (directory / 'jd.json').write_text(json.dumps({'source_url': 'https://jobs.test/acme/1', 'company': 'Acme'}))
    receipt = A.build_receipt(scope, input_fingerprint='a' * 64)
    write_private(group['root'] / 'completed' / (attempt['id'] + '.json'),
                  {'version': 1, 'attempt_id': attempt['id'], 'token': attempt['token'],
                   'exit_code': 0, 'stopped': True, 'group_id': group['id'], 'generation': 1})
    return group, attempt, scope, receipt


def test_restart_after_finish_before_stop_ack_completes_recorded_success(managed):
    supervisor, conn, run, snapshot = managed
    group, attempt, _, receipt = completed_success(managed)
    S.finish_attempt(conn, attempt['id'], attempt['token'], outcome='succeeded',
                     receipt_ref=receipt['path'], receipt_sha256=receipt['sha256'])
    supervisor._collect(conn, run, [group], snapshot)
    assert S.get_task(conn, attempt['task_id'])['state'] == 'succeeded'
    assert S.get_attempt(conn, attempt['id'])['stopped_at'] is not None
    assert conn.execute('SELECT COUNT(*) FROM applications').fetchone()[0] == 0


@pytest.mark.parametrize('start', [False, True])
def test_restart_never_renews_a_claim_forever_without_dispatch_or_stop_proof(managed, start):
    supervisor, conn, run, snapshot = managed
    group, attempt, _ = owner(managed, start=start)
    try:
        supervisor._collect(conn, run, [group], snapshot)
    except R.RuntimeUnavailable:
        return  # Holding the reservation for enclosing-scope reconciliation is safe.
    stopped = S.get_attempt(conn, attempt['id'])['stopped_at'] is not None
    dispatched = (group['root'] / 'commands' / (attempt['id'] + '.json')).is_file()
    assert stopped or dispatched, 'A never-dispatched claim was merely renewed; it will wait forever'


def test_empty_drain_reaches_drained_without_attempting_runtime_launch(managed, monkeypatch):
    supervisor, conn, run, _ = managed
    S.command_execution(conn, run['id'], str(uuid4()), 0, 'drain')
    run = S.get_execution(conn, run['id'])
    monkeypatch.setattr(C, 'available_memory_mb', lambda: 20000)
    class NoLaunch:
        def start_group(self, *args, **kwargs):
            pytest.fail('An empty draining execution launched a runtime')
    monkeypatch.setattr(supervisor, '_backend', lambda *args: NoLaunch())
    supervisor.run_once(conn, run)
    assert S.get_execution(conn, run['id'])['observed_state'] == 'drained'
    assert conn.execute('SELECT COUNT(*) FROM execution_groups').fetchone()[0] == 0


def test_pacing_blocked_candidate_does_not_consume_admitted_opening_limit(managed):
    supervisor, conn, _, _ = managed
    conn.executescript("""INSERT INTO companies(id,company,company_key) VALUES(2,'Other','other');
        INSERT INTO jobs(id,url,company,company_id,status) VALUES
        (2,'https://jobs.test/other/2','Other',2,'queued'),
        (3,'https://jobs.test/acme/3','Acme',1,'filled');
        INSERT INTO applications(job_dir,url,company,state,job_id,filled_at)
        VALUES('old/acme/3','https://jobs.test/acme/3','Acme','filled',3,strftime('%Y-%m-%dT%H:%M:%SZ','now'));""")
    run = S.create_execution(conn, str(uuid4()), {'mode': 'multi-phase', 'limit': 1,
                                                'scope': {'all_queued': True}})
    supervisor._seed(conn, run, {'snapshot_fingerprint': 'a' * 64,
        'pacing': {'max_per_company': 1, 'window_days': 7}})
    attempt = S.claim_task(conn, run['id'], 'one', pacing={'max_per_company': 1, 'window_days': 7})
    assert attempt is not None, 'A pacing-blocked unadmitted company starved another eligible employer'
    assert attempt['task']['job_id'] == 2
    assert conn.execute('SELECT COUNT(*) FROM execution_admissions WHERE execution_id=?', (run['id'],)).fetchone()[0] == 1


@pytest.mark.parametrize('blocker', ['paused', 'protected', 'cancelled'])
def test_canonical_blocker_does_not_consume_unadmitted_opening_limit(managed, blocker):
    supervisor, conn, _, _ = managed
    conn.executescript("""INSERT INTO companies(id,company,company_key) VALUES(2,'Other','other');
        INSERT INTO jobs(id,url,company,company_id,status) VALUES
        (2,'https://jobs.test/other/2','Other',2,'queued');""")
    with conn:
        if blocker == 'paused':
            conn.execute('UPDATE companies SET paused=1 WHERE id=1')
        elif blocker == 'cancelled':
            conn.execute('UPDATE jobs SET company_cancel_requested=1 WHERE id=1')
        else:
            conn.execute("INSERT INTO applications(job_dir,url,company,state,job_id,filled_at) VALUES('old/acme/1','https://jobs.test/acme/1','Acme','filled',1,strftime('%Y-%m-%dT%H:%M:%SZ','now'))")
    run = S.create_execution(conn, str(uuid4()), {'mode': 'multi-phase', 'limit': 1,
                                                'scope': {'all_queued': True}})
    supervisor._seed(conn, run, {'snapshot_fingerprint': 'a' * 64,
        'pacing': {'max_per_company': 0, 'window_days': 7}})
    attempt = S.claim_task(conn, run['id'], 'one', pacing={'max_per_company': 0, 'window_days': 7})
    assert attempt is not None, 'An inadmissible task starved an eligible company before admission'
    assert attempt['task']['job_id'] == 2
    assert conn.execute('SELECT COUNT(*) FROM execution_admissions WHERE execution_id=?', (run['id'],)).fetchone()[0] == 1


def test_reused_runtime_with_larger_kernel_cap_than_reservation_is_rejected(managed):
    supervisor, conn, run, snapshot = managed
    group, _, _ = owner(managed)
    write_private(group['root'] / 'runtime.json', {'version': 1, **asdict(group['ref'])})
    class EnlargedKernelCap:
        def inspect(self, ref):
            return R.RuntimeStatus(ref, True, False, 4096 * 1024**2, 0, 10 * 1024**2, False, None)
    assert conn.execute('SELECT reserved_mb FROM execution_groups WHERE id=?', (group['id'],)).fetchone()[0] == 2048
    with pytest.raises(R.RuntimeUnavailable):
        supervisor._groups(conn, run, EnlargedKernelCap(), snapshot)
