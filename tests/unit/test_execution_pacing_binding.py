"""Real SQLite and scrape binding enforce frozen per-employer reservations."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
import csv
import json
from pathlib import Path
import sqlite3
from threading import Barrier
from uuid import uuid4

import pytest

from jobagent.execution import artifacts as A, context as C, store as S

POLICY = {'max_per_company': 1, 'window_days': 7}


@pytest.fixture
def world(tmp_path, monkeypatch):
    from jobagent.config import get_settings
    from jobagent.tools import queue_ingest
    for name in ('state', 'data', 'outputs', 'config'):
        folder = tmp_path / name
        folder.mkdir()
        monkeypatch.setenv(name.upper() + '_DIR', str(folder))
    monkeypatch.delenv(C.ENVIRONMENT, raising=False)
    monkeypatch.setenv('SKILLS_USE_GRAPH', 'false')
    monkeypatch.setenv('ELIGIBILITY_MODE', 'off')
    monkeypatch.setenv('OPENAI_API_KEY', 'offline-fixture')
    monkeypatch.setenv('OPENAI_BASE_URL', 'http://127.0.0.1:9/v1')
    C._SEEN.clear()
    get_settings.cache_clear()
    settings = get_settings()
    (settings.data_dir / 'fixture.txt').write_text('Fictional employer pacing inputs.')
    conn = queue_ingest.connect(settings)
    S.ensure_schema(conn)
    try:
        yield settings, conn, monkeypatch
    finally:
        C._SEEN.clear()
        get_settings.cache_clear()
        conn.close()


def enqueue(world, company=None):
    from jobagent.tools import queue_ingest
    settings, conn, _ = world
    url = 'https://jobs.fixture.invalid/' + str(uuid4())
    given = url
    if company:
        table = settings.data_dir / (str(uuid4()) + '.csv')
        with table.open('w', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(['company', 'url'])
            writer.writerow([company, url])
        given = str(table)
    result = queue_ingest.add(conn, [given])
    assert result['counts'] == {'added': 1}
    return dict(conn.execute('SELECT * FROM jobs WHERE url=?', (url,)).fetchone())


def historical_application(world, company='Paced Employer'):
    from jobagent.tools import company_queue
    _, conn, _ = world
    cid = company_queue.identity(conn, company)
    with conn:
        url = 'https://history.fixture.invalid/' + str(uuid4())
        jid = conn.execute("INSERT INTO jobs(url,company,company_id,status) VALUES(?,?,?,'filled')",
                           (url, company, cid)).lastrowid
        conn.execute("INSERT INTO applications(job_id,job_dir,url,company,state,filled_at) VALUES(?,?,?,?,'filled',?)",
                     (jid, 'history/' + str(jid), url, company, datetime.now(UTC).isoformat()))
    return cid


def owned(world, *, kind='full', company=None, pacing=POLICY):
    settings, conn, _ = world
    job = enqueue(world, company)
    run = S.create_execution(conn, str(uuid4()), {'mode': 'single' if kind == 'full' else 'multi-phase',
        'backend': 'process', 'through': 'apply', 'scope': {'job_ids': [job['id']]}})
    task = S.add_task(conn, run['id'], kind, job_id=job['id'], input_fingerprint='a' * 64)
    group = S.reserve_group(conn, run['id'], 'sql-fixture', 4096)
    identity = 'sql-fixture:' + group['id']
    S.confirm_group_running(conn, group['id'], 1, identity)
    attempt = S.claim_task(conn, run['id'], 'fixture-worker', group_id=group['id'], task_id=task['id'], pacing=pacing)
    if attempt is None:
        return run, task, None, group
    S.start_attempt(conn, attempt['id'], attempt['token'], identity)
    snapshot = settings.state_dir / 'snapshots' / run['id']
    A.snapshot_inputs(snapshot, {'data': settings.data_dir}, trusted_roots=[settings.data_dir])
    root = settings.state_dir / 'attempts' / attempt['id']
    root.mkdir(parents=True)
    scope = C.Scope(run['id'], task['id'], attempt['id'], attempt['token'], group['id'], 1, kind,
                    settings.state_dir, root, snapshot, settings.outputs_dir, job['id'], None)
    A.prepare_attempt(scope, snapshot)
    from jobagent.execution.group import write_private
    write_private(root / 'scope.json', {'version': 1, **{key: str(value) if isinstance(value, Path) else value
                                                       for key, value in asdict(scope).items()}})
    return run, task, scope, group


@contextmanager
def active(world, scope):
    from jobagent.config import get_settings
    _, _, monkeypatch = world
    with monkeypatch.context() as patch:
        patch.setenv(C.ENVIRONMENT, str(scope.runtime_root / 'scope.json'))
        for name, path in (('state', scope.private_state), ('data', scope.private_data),
                           ('outputs', scope.private_outputs), ('config', scope.runtime_root / 'config')):
            patch.setenv(name.upper() + '_DIR', str(path))
        C._SEEN.clear()
        get_settings.cache_clear()
        try:
            yield
        finally:
            C._SEEN.clear()
            get_settings.cache_clear()


def save_company(world, scope, company='Paced Employer'):
    from jobagent.state import JobDescription
    from jobagent.tools import scrape
    _, conn, _ = world
    job = S._row(conn, 'jobs', scope.job_id)
    jd = JobDescription(title='Fictional Software Engineer', company=company, source_url=job['url'], apply_url=job['url'],
                        req_id='FIXTURE', locations=['Fixture City'], responsibilities=['Build', 'Review', 'Maintain'])
    return scrape.save(jd, job['url'], 'Fictional posting.')


def accept_preparation(conn, scope):
    receipt = A.build_receipt(scope, input_fingerprint='a' * 64)
    S.finish_attempt(conn, scope.attempt_id, scope.token, outcome='succeeded', receipt_ref=receipt['path'], receipt_sha256=receipt['sha256'])
    identity = S._row(conn, 'execution_groups', scope.group_id)['runtime_identity']
    S.acknowledge_stopped(conn, scope.attempt_id, scope.token, identity, evidence='SQL fixture; no process was launched')
    published = A.publish_receipt(conn, scope, Path(receipt['path']), expected_fingerprint='a' * 64,
                                  publish_root=scope.state_root / 'versions')
    S.accept_manifest(conn, scope.attempt_id, scope.token, published['path'], published['sha256'])


@pytest.mark.parametrize('kind', ['full', 'prepare'])
def test_real_raw_url_scrape_commits_identity_but_defers_at_company_cap(world, kind):
    settings, conn, monkeypatch = world
    cid = historical_application(world)
    run, _, scope, _ = owned(world, kind=kind)
    assert scope is not None
    assert S._row(conn, 'jobs', scope.job_id)['company_id'] is None
    with active(world, scope):
        monkeypatch.setenv('PACING_MAX_PER_COMPANY', '999')
        _, directory = save_company(world, scope)
        assert S._row(conn, 'jobs', scope.job_id)['company_id'] == cid
        assert (directory / 'jd.json').is_file()
        record = json.loads((directory / 'company-pacing.json').read_text())
        assert record['status'] == 'deferred' and not record['confirmed']
        assert 'maximum 1' in record['reason']
        with pytest.raises(C.PacingDeferred):
            scope.require_company_reservation()
        with pytest.raises(S.PacingDeferred):
            S.mark_application_entered(conn, scope.attempt_id, scope.token)
        assert S.get_attempt(conn, scope.attempt_id)['entered_application'] == 0
        assert not conn.in_transaction
    other = sqlite3.connect(scope.database)
    try:
        assert other.execute('SELECT company_id FROM jobs WHERE id=?', (scope.job_id,)).fetchone()[0] == cid
    finally:
        other.close()
    reservation = S._reservation(conn, run['id'], scope.job_id)
    assert reservation['pacing_captured'] == 1 and reservation['pacing_max_per_company'] == 1


def test_provisional_prepare_cannot_authorize_documents_even_with_accepted_receipt(world):
    _, conn, _ = world
    run, task, scope, group = owned(world, kind='prepare')
    with active(world, scope):
        with pytest.raises(C.PacingDeferred):
            scope.require_company_reservation(conn)
        accept_preparation(conn, scope)
    docs = S.add_task(conn, run['id'], 'documents', job_id=scope.job_id, depends_on=[task['id']])
    assert S.claim_task(conn, run['id'], 'documents', task_id=docs['id'], group_id=group['id'], pacing=POLICY) is None


def test_known_company_at_cap_is_declined_before_creating_a_new_reservation(world):
    _, conn, _ = world
    historical_application(world)
    _, _, scope, _ = owned(world, company='Paced Employer')
    assert scope is None
    assert conn.execute('SELECT COUNT(*) FROM execution_admissions').fetchone()[0] == 0


@pytest.mark.parametrize('policy', [None, {'max_per_company': 0, 'window_days': 3}])
def test_explicit_off_policy_is_captured_and_late_binding_still_confirms_identity(world, policy):
    _, conn, _ = world
    historical_application(world)
    run, _, scope, _ = owned(world, pacing=policy)
    assert scope is not None
    reservation = S._reservation(conn, run['id'], scope.job_id)
    assert reservation['pacing_captured'] == 1 and reservation['pacing_max_per_company'] == 0
    assert reservation['pacing_status'] == 'provisional'
    with active(world, scope):
        save_company(world, scope)
        assert scope.require_company_reservation()['confirmed']
        S.mark_application_entered(conn, scope.attempt_id, scope.token)


def test_known_reservation_is_idempotent_and_downstream_does_not_charge_it_again(world):
    _, conn, _ = world
    run, task, scope, group = owned(world, kind='prepare', company='Paced Employer')
    with active(world, scope):
        save_company(world, scope)
        cid = scope.require_company_reservation(conn)['company_id']
        assert S.confirm_company_reservation(conn, scope.attempt_id, scope.token, cid)['confirmed']
        assert S.confirm_company_reservation(conn, scope.attempt_id, scope.token, cid)['confirmed']
        assert not conn.in_transaction
        accept_preparation(conn, scope)
    docs = S.add_task(conn, run['id'], 'documents', job_id=scope.job_id, depends_on=[task['id']])
    assert S.claim_task(conn, run['id'], 'documents', task_id=docs['id'], group_id=group['id'], pacing=POLICY)
    assert conn.execute('SELECT COUNT(*) FROM execution_admissions').fetchone()[0] == 1


def test_provisional_binding_to_paused_company_commits_identity_but_waits_for_resume(world):
    from jobagent.tools import company_queue
    _, conn, _ = world
    cid = company_queue.identity(conn, 'Paced Employer')
    company_queue.set_paused(conn, [cid], True)
    run, _, scope, _ = owned(world)
    with active(world, scope):
        _, directory = save_company(world, scope)
        assert S._row(conn, 'jobs', scope.job_id)['company_id'] == cid
        assert json.loads((directory / 'company-pacing.json').read_text())['status'] == 'deferred'
        with pytest.raises(C.PacingDeferred, match='paused'):
            scope.require_company_reservation()
        assert S._reservation(conn, run['id'], scope.job_id)['pacing_company_id'] is None
        company_queue.set_paused(conn, [cid], False)
        assert S.confirm_company_reservation(conn, scope.attempt_id, scope.token, cid)['confirmed']
        assert scope.require_company_reservation(conn)['confirmed']
        conn.commit()  # The dashboard owns and commits this pause/resume transaction.
        assert scope.require_company_reservation()['confirmed']


def test_pause_preserves_previously_verified_active_opening_reservation(world):
    from jobagent.tools import company_queue
    _, conn, _ = world
    _, _, scope, _ = owned(world, company='Paced Employer')
    cid = S._row(conn, 'jobs', scope.job_id)['company_id']
    company_queue.set_paused(conn, [cid], True)
    conn.commit()  # Simulate the committed external dashboard control.
    with active(world, scope):
        save_company(world, scope)
        assert scope.require_company_reservation()['confirmed']
        assert S.confirm_company_reservation(conn, scope.attempt_id, scope.token, cid)['confirmed']


def test_old_active_admission_is_not_migrated_into_an_unlimited_policy(world):
    _, conn, _ = world
    run, _, scope, _ = owned(world, company='Paced Employer')
    with conn:
        conn.execute('DROP TABLE execution_admissions')
        conn.execute('CREATE TABLE execution_admissions(execution_id TEXT,job_id INTEGER,PRIMARY KEY(execution_id,job_id))')
        conn.execute('INSERT INTO execution_admissions VALUES(?,?)', (run['id'], scope.job_id))
    S.ensure_schema(conn)
    migrated = S._reservation(conn, run['id'], scope.job_id)
    assert migrated['pacing_captured'] == 0 and migrated['pacing_max_per_company'] is None
    with active(world, scope):
        save_company(world, scope)
        with pytest.raises(C.PacingDeferred, match='older admission'):
            scope.require_company_reservation(conn)
        with pytest.raises(S.PacingDeferred):
            S.mark_application_entered(conn, scope.attempt_id, scope.token)
    assert S._reservation(conn, run['id'], scope.job_id)['pacing_captured'] == 0


def test_reservation_check_is_read_only_and_maps_company_drift_to_identity_conflict(world):
    from jobagent.tools import company_queue
    _, conn, _ = world
    _, _, scope, _ = owned(world, company='Paced Employer')
    other = company_queue.identity(conn, 'Different Employer')
    conn.commit()
    with active(world, scope):
        conn.execute('BEGIN')
        assert scope.require_company_reservation(conn)['confirmed']
        assert conn.in_transaction
        conn.rollback()
        assert scope.require_company_reservation(conn)['confirmed']
        assert not conn.in_transaction
        with conn:
            conn.execute('UPDATE jobs SET company_id=?,company=? WHERE id=?', (other, 'Different Employer', scope.job_id))
        with pytest.raises(C.ManagedIdentityConflict):
            scope.require_company_reservation(conn)
        with pytest.raises(S.PacingIdentityConflict):
            S.mark_application_entered(conn, scope.attempt_id, scope.token)


def test_unresolved_urls_do_not_share_a_company_quota_or_get_cancelled_by_seed(world):
    from jobagent.execution.coordinator import Supervisor
    settings, conn, _ = world
    jobs = [enqueue(world) for _ in range(2)]
    run = S.create_execution(conn, str(uuid4()), {'mode': 'multi-container', 'replicas': 2, 'scope': {'job_ids': [job['id'] for job in jobs]}})
    tasks = [S.add_task(conn, run['id'], 'full', job_id=job['id']) for job in jobs]
    assert S.claim_task(conn, run['id'], 'first', task_id=tasks[0]['id'], pacing=POLICY)
    Supervisor(settings, image_id='sha256:' + 'a' * 64, validation=True)._seed(conn, run, {'snapshot_fingerprint': 'a' * 64, 'pacing': POLICY})
    assert S.get_task(conn, tasks[1]['id'])['state'] == 'pending'
    assert S.claim_task(conn, run['id'], 'second', task_id=tasks[1]['id'], pacing=POLICY)


def test_two_late_bindings_reserve_atomically_and_preserve_both_resolved_identities(world):
    from jobagent.tools import company_queue
    _, conn, _ = world
    owners = [owned(world, kind='prepare') for _ in range(2)]
    cid = company_queue.identity(conn, 'Paced Employer')
    conn.commit()
    path = Path(conn.execute('PRAGMA database_list').fetchone()[2])
    barrier = Barrier(2)
    def bind(item):
        _, _, scope, _ = item
        other = sqlite3.connect(path, timeout=5)
        other.row_factory = sqlite3.Row
        other.execute('PRAGMA foreign_keys=ON')
        try:
            barrier.wait(timeout=3)
            other.execute('BEGIN IMMEDIATE')
            other.execute('UPDATE jobs SET company=?,company_id=? WHERE id=?', ('Paced Employer', cid, scope.job_id))
            result = S.confirm_company_reservation(other, scope.attempt_id, scope.token, cid)
            assert other.in_transaction
            other.commit()
            return result
        finally:
            other.close()
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(bind, owners))
    assert sum(result['confirmed'] for result in results) == 1
    assert sorted(result['status'] for result in results) == ['deferred', 'verified']
    assert conn.execute('SELECT COUNT(*) FROM jobs WHERE company_id=?', (cid,)).fetchone()[0] == 2


@pytest.mark.parametrize('counted_elsewhere', ['none', 'application', 'legacy'])
def test_mutable_job_identity_cannot_move_or_discharge_a_reserved_company_hold(world, counted_elsewhere):
    from jobagent.tools import company_queue
    _, conn, _ = world
    _, _, scope, _ = owned(world, company='Paced Employer')
    other_cid = company_queue.identity(conn, 'Different Employer')
    with conn:
        conn.execute('UPDATE jobs SET company_id=?,company=? WHERE id=?',
                     (other_cid, 'Different Employer', scope.job_id))
        if counted_elsewhere == 'application':
            conn.execute("INSERT INTO applications(job_id,job_dir,company,state,filled_at) VALUES(?,?,?,'filled',?)",
                         (scope.job_id, 'different/fixture', 'Different Employer', datetime.now(UTC).isoformat()))
        elif counted_elsewhere == 'legacy':
            conn.execute("UPDATE jobs SET status='running',claimed_by='fixture-worker' WHERE id=?", (scope.job_id,))
    second = enqueue(world, company='Paced Employer')
    run = S.create_execution(conn, str(uuid4()), {'scope': {'job_ids': [second['id']]}})
    task = S.add_task(conn, run['id'], 'full', job_id=second['id'])
    assert S.claim_task(conn, run['id'], 'second', task_id=task['id'], pacing=POLICY) is None


def test_schema_and_confirmation_never_commit_caller_transaction(world):
    _, conn, _ = world
    _, _, scope, _ = owned(world)
    conn.execute('BEGIN')
    conn.execute("INSERT INTO kv(key,value) VALUES('binding-rollback','test')")
    S.ensure_schema(conn)
    assert conn.in_transaction
    conn.rollback()
    assert conn.execute("SELECT 1 FROM kv WHERE key='binding-rollback'").fetchone() is None
    with active(world, scope):
        conn.execute('BEGIN')
        assert not S.confirm_company_reservation(conn, scope.attempt_id, scope.token, None)['confirmed']
        assert conn.in_transaction
        conn.rollback()
