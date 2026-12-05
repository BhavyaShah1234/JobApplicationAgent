"""Real private SQLite ownership, dependency and reservation regressions."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4
import sqlite3
from types import SimpleNamespace

import pytest

from jobagent.execution import store as S

SHA = 'a' * 64


def connect(path):
    conn = sqlite3.connect(path, timeout=2)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    return conn


@pytest.fixture
def world(tmp_path, monkeypatch):
    from jobagent.config import get_settings
    from jobagent.tools import queue_ingest
    for name in ("state", "data", "outputs"):
        folder = tmp_path / name
        folder.mkdir()
        monkeypatch.setenv(name.upper() + "_DIR", str(folder))
    get_settings.cache_clear()
    path = tmp_path / 'jobs.sqlite'
    conn = queue_ingest.connect(SimpleNamespace(state_dir=tmp_path))
    # Use the actual canonical/request schema, including its restrictive FKs.
    conn.executescript("""
        INSERT INTO companies(id,company,company_key) VALUES(1,'Acme','acme'),(2,'Other','other');
        INSERT INTO jobs(id,url,company,company_id) VALUES
          (1,'https://jobs.test/acme/1','Acme',1),(2,'https://jobs.test/acme/2','Acme',1),
          (3,'https://jobs.test/other/3','Other',2);
        UPDATE jobs SET status='queued';
        INSERT INTO queue_requests(id,company,company_key,company_id) VALUES
          (1,'Acme','acme',1),(2,'Other','other',2);
    """)
    S.ensure_schema(conn)
    try:
        yield conn, path
    finally:
        conn.close()
        get_settings.cache_clear()


def request(**values):
    return {'scope': {'job_ids': [1]}, **values}


def execution(conn, **values):
    return S.create_execution(conn, str(uuid4()), request(**values))


def task(conn, run, kind='prepare', **values):
    return S.add_task(conn, run['id'], kind, **({'job_id': 1} | values))


def claim(conn, run, **values):
    return S.claim_task(conn, run['id'], 'worker-one', **values)


def succeed(conn, attempt, *, runtime='not_launched', manifest='accepted/manifest.json'):
    S.finish_attempt(conn, attempt['id'], attempt['token'], outcome='succeeded',
                     receipt_ref='receipts/result.json', receipt_sha256=SHA)
    S.acknowledge_stopped(conn, attempt['id'], attempt['token'], runtime)
    return S.accept_manifest(conn, attempt['id'], attempt['token'], manifest, SHA)


def test_schema_and_operations_preserve_caller_rollback(world):
    conn, _ = world
    conn.execute('BEGIN IMMEDIATE')
    conn.execute("UPDATE companies SET company='Changed' WHERE id=1")
    S.ensure_schema(conn)
    run = execution(conn)
    task(conn, run)
    assert conn.in_transaction
    conn.rollback()
    assert conn.execute('SELECT company FROM companies WHERE id=1').fetchone()[0] == 'Acme'
    assert conn.execute('SELECT COUNT(*) FROM execution_runs').fetchone()[0] == 0
    assert conn.execute('SELECT COUNT(*) FROM execution_tasks').fetchone()[0] == 0


@pytest.mark.parametrize('bad', [
    {}, {'scope': {}}, {'scope': {'job_ids': []}}, {'scope': {'job_ids': [True]}},
    {'scope': {'company_ids': [0]}}, {'scope': {'all_queued': False}},
    {'scope': {'all_queued': 1}}, {'scope': {'job_ids': [1], 'all_queued': True}},
    {'scope': {'job_ids': [1]}, 'through': 'submit'},
    {'scope': {'job_ids': [1]}, 'mode': 'single', 'replicas': 2},
    {'scope': {'job_ids': [1]}, 'mode': 'multi-phase', 'replicas': 2},
    {'scope': {'job_ids': [1]}, 'replicas': True},
    {'scope': {'job_ids': [1]}, 'limit': True},
    {'scope': {'job_ids': [1]}, 'limit': 0},
    {'scope': {'job_ids': [1]}, 'options': {'cmd': 'anything'}},
    {'scope': {'job_ids': [1]}, 'options': {'force': 1}},
    {'scope': {'job_ids': [1]}, 'options': {'ats_refine': True}},
    {'scope': {'job_ids': [1]}, 'env': {}},
])
def test_request_validation_never_falls_through_to_global_scope(bad):
    with pytest.raises(ValueError):
        S.normalize_request(bad)


def test_request_defaults_normalization_and_idempotent_conflicts(world):
    conn, _ = world
    rid = str(uuid4())
    first = S.create_execution(conn, rid, {'scope': {'job_ids': [2, 1, 1]}, 'mode': 'hybrid'})
    again = S.create_execution(conn, rid, {'mode': 'hybrid', 'scope': {'job_ids': [1, 2]},
        'replicas': 2, 'backend': 'container', 'through': 'apply', 'limit': 5,
        'options': {'no_ats': False, 'force': False, 'ats_refine': False}})
    assert first['id'] == again['id'] and first['revision'] == 0
    assert first['request']['scope'] == {'job_ids': [1, 2]}
    with pytest.raises(S.Conflict):
        S.create_execution(conn, rid, request(mode='single'))
    with pytest.raises(ValueError):
        S.create_execution(conn, str(uuid4()), request(scope={'job_ids': [999]}))


def test_request_id_race_creates_exactly_one_execution(world):
    conn, path = world
    barrier, rid = Barrier(2), str(uuid4())
    def create(_):
        other = connect(path)
        try:
            barrier.wait(timeout=3)
            return S.create_execution(other, rid, request())['id']
        finally:
            other.close()
    with ThreadPoolExecutor(2) as workers:
        ids = list(workers.map(create, range(2)))
    assert len(set(ids)) == 1
    assert conn.execute('SELECT COUNT(*) FROM execution_runs').fetchone()[0] == 1


def test_command_revision_idempotence_and_irreversible_drain(world):
    conn, _ = world
    run = execution(conn)
    cid = str(uuid4())
    paused = S.command_execution(conn, run['id'], cid, 0, 'pause')
    assert paused['revision'] == 1 and paused['requested_state'] == 'paused'
    assert S.command_execution(conn, run['id'], cid, 0, 'pause') == paused
    with pytest.raises(S.Conflict):
        S.command_execution(conn, run['id'], cid, 0, 'resume')
    with pytest.raises(S.Conflict):
        S.command_execution(conn, run['id'], str(uuid4()), 0, 'resume')
    S.command_execution(conn, run['id'], str(uuid4()), 1, 'resume')
    S.command_execution(conn, run['id'], str(uuid4()), 2, 'drain')
    with pytest.raises(S.Conflict):
        S.command_execution(conn, run['id'], str(uuid4()), 3, 'resume')
    result = S.command_execution(conn, run['id'], str(uuid4()), 3, 'cancel')
    assert result['requested_state'] == 'cancelled'


def test_pause_blocks_new_claims_without_changing_existing_owner(world):
    conn, _ = world
    run = execution(conn, scope={'job_ids': [1, 2]})
    task(conn, run)
    task(conn, run, job_id=2)
    active = claim(conn, run)
    S.command_execution(conn, run['id'], str(uuid4()), 0, 'pause')
    assert claim(conn, run) is None
    assert S.heartbeat(conn, active['id'], active['token'])


def test_task_identity_scope_and_phase_order_are_strict(world):
    conn, _ = world
    run = execution(conn)
    first = task(conn, run)
    assert task(conn, run)['id'] == first['id']
    with pytest.raises(S.Conflict):
        task(conn, run, job_id=3)
    with pytest.raises(S.Conflict):
        task(conn, run, kind='documents')
    with pytest.raises(ValueError):
        S.add_task(conn, run['id'], 'discovery', company_id=True, discovery_request_id=1)
    other = execution(conn)
    with pytest.raises(S.Conflict):
        task(conn, other, kind='documents', depends_on=[first['id']])
    assert conn.execute('SELECT COUNT(*) FROM jobs').fetchone()[0] == 3


def test_receipt_is_not_acceptance_and_each_dependency_needs_manifest(world):
    conn, _ = world
    run = execution(conn)
    prep = task(conn, run)
    docs = task(conn, run, 'documents', depends_on=[prep['id']])
    task(conn, run, 'apply', depends_on=[docs['id']])
    first = claim(conn, run, kinds=['prepare'])
    assert claim(conn, run, kinds=['documents', 'apply']) is None
    S.finish_attempt(conn, first['id'], first['token'], outcome='succeeded',
                     receipt_ref='receipts/prep.json', receipt_sha256=SHA)
    assert S.get_task(conn, prep['id'])['state'] == 'awaiting_acceptance'
    with pytest.raises(S.Conflict):
        S.accept_manifest(conn, first['id'], first['token'], 'accepted/prep.json', SHA)
    assert claim(conn, run, kinds=['documents']) is None
    S.acknowledge_stopped(conn, first['id'], first['token'], 'not_launched')
    S.accept_manifest(conn, first['id'], first['token'], 'accepted/prep.json', SHA)
    second = claim(conn, run, kinds=['documents'])
    assert second['task_id'] == docs['id']
    assert claim(conn, run, kinds=['apply']) is None
    succeed(conn, second)
    assert claim(conn, run, kinds=['apply']) is not None


def test_atomic_claim_race_has_only_one_winner(world):
    conn, path = world
    run = execution(conn)
    task(conn, run)
    barrier = Barrier(2)
    def take(number):
        other = connect(path)
        try:
            barrier.wait(timeout=3)
            return S.claim_task(other, run['id'], 'worker-' + str(number))
        finally:
            other.close()
    with ThreadPoolExecutor(2) as workers:
        attempts = list(workers.map(take, range(2)))
    assert sum(value is not None for value in attempts) == 1
    assert conn.execute('SELECT COUNT(*) FROM execution_attempts').fetchone()[0] == 1


def test_another_execution_cannot_claim_the_same_physically_owned_opening(world):
    conn, _ = world
    first, second = execution(conn), execution(conn)
    task(conn, first)
    task(conn, second)
    attempt = claim(conn, first)
    S.finish_attempt(conn, attempt['id'], attempt['token'], outcome='failed')
    assert claim(conn, second) is None
    S.acknowledge_stopped(conn, attempt['id'], attempt['token'], 'not_launched')
    assert claim(conn, second) is not None


def test_expiry_preserves_scope_and_resources_until_stop_then_retry_increases_token(world):
    conn, _ = world
    run = execution(conn)
    created = task(conn, run)
    first = claim(conn, run, now=100, lease_seconds=5)
    permit = S.acquire_resource(conn, first['id'], first['token'], 'browser')
    assert S.expire_attempts(conn, now=106) == [first['id']]
    assert claim(conn, run) is None
    with pytest.raises(S.Conflict):
        S.retry_task(conn, created['id'])
    with pytest.raises(S.Conflict):
        S.release_resource(conn, permit['id'], first['id'], first['token'])
    with pytest.raises(S.Conflict):
        S.finish_attempt(conn, first['id'], first['token'], outcome='succeeded', receipt_ref='late', receipt_sha256=SHA)
    S.acknowledge_stopped(conn, first['id'], first['token'], 'not_launched')
    with pytest.raises(S.Conflict):
        S.retry_task(conn, created['id'])
    S.release_resource(conn, permit['id'], first['id'], first['token'])
    S.retry_task(conn, created['id'])
    second = claim(conn, run)
    assert second['token'] == first['token'] + 1 and second['id'] != first['id']
    with pytest.raises(S.StaleOwner):
        S.heartbeat(conn, first['id'], first['token'])
    assert conn.execute('SELECT COUNT(*) FROM execution_attempts').fetchone()[0] == 2


def test_runtime_identity_and_application_uncertainty_require_reconciliation(world):
    conn, _ = world
    run = execution(conn)
    created = task(conn, run, kind='full')
    attempt = claim(conn, run)
    S.start_attempt(conn, attempt['id'], attempt['token'], 'container:actual-generation')
    S.mark_application_entered(conn, attempt['id'], attempt['token'])
    lock = S.acquire_resource(conn, attempt['id'], attempt['token'], 'account:identity.example')
    S.finish_attempt(conn, attempt['id'], attempt['token'], outcome='failed')
    with pytest.raises(S.Conflict):
        S.acknowledge_stopped(conn, attempt['id'], attempt['token'], 'different-runtime')
    stopped = S.acknowledge_stopped(conn, attempt['id'], attempt['token'], 'container:actual-generation')
    assert stopped['reconciliation_required'] == 1
    with pytest.raises(S.Conflict):
        S.retry_task(conn, created['id'])
    with pytest.raises(S.Conflict):
        S.release_resource(conn, lock['id'], attempt['id'], attempt['token'])
    S.reconcile_attempt(conn, attempt['id'], attempt['token'], safe_to_retry=False, note='remote outcome still unknown')
    with pytest.raises(S.Conflict):
        S.retry_task(conn, created['id'])
    S.reconcile_attempt(conn, attempt['id'], attempt['token'], safe_to_retry=True, note='read-back established no unfinished remote action')
    S.release_resource(conn, lock['id'], attempt['id'], attempt['token'])
    S.retry_task(conn, created['id'])
    assert claim(conn, run)['token'] == 2


def test_group_capacity_is_reserved_before_launch_and_decrease_is_confirmed(world):
    conn, _ = world
    run = execution(conn, mode='multi-container')
    first = S.reserve_group(conn, run['id'], 'worker-1', 6144)
    with pytest.raises(S.Conflict):
        S.reserve_group(conn, run['id'], 'worker-2', 4096)
    S.confirm_group_running(conn, first['id'], 1, 'runtime:first')
    operation = str(uuid4())
    smaller = S.reserve_group_capacity(conn, first['id'], 1, 4096, expected_revision=0, operation_id=operation)
    assert smaller['reserved_mb'] == 6144 and smaller['requested_mb'] == 4096
    with pytest.raises(S.Conflict):
        S.reserve_group(conn, run['id'], 'worker-2', 4096)
    with pytest.raises(S.Conflict):
        S.confirm_group_capacity(conn, first['id'], 1, 4096, 'wrong-runtime', capacity_revision=smaller['capacity_revision'], operation_id=operation)
    S.confirm_group_capacity(conn, first['id'], 1, 4096, 'runtime:first', capacity_revision=smaller['capacity_revision'], operation_id=operation)
    second = S.reserve_group(conn, run['id'], 'worker-2', 4096)
    with pytest.raises(S.Conflict):
        S.reserve_group_capacity(conn, first['id'], 1, 6144, expected_revision=smaller['capacity_revision'], operation_id=str(uuid4()))
    assert second['reserved_mb'] == 4096
    assert conn.execute('SELECT SUM(reserved_mb) FROM execution_groups').fetchone()[0] == 8192


def test_group_stop_keeps_capacity_until_children_are_acknowledged(world):
    conn, _ = world
    run = execution(conn)
    group = S.reserve_group(conn, run['id'], 'worker-1', 4096)
    S.confirm_group_running(conn, group['id'], group['generation'], 'runtime:group-one')
    task(conn, run)
    attempt = claim(conn, run, group_id=group['id'])
    S.start_attempt(conn, attempt['id'], attempt['token'], 'runtime:child-one')
    stopping = S.request_group_stop(conn, group['id'], 1)
    assert stopping['reserved_mb'] == 4096
    with pytest.raises(S.Conflict):
        S.confirm_group_stopped(conn, group['id'], 1, 'runtime:group-one')
    S.acknowledge_stopped(conn, attempt['id'], attempt['token'], 'runtime:child-one')
    stopped = S.confirm_group_stopped(conn, group['id'], 1, 'runtime:group-one')
    assert stopped['reserved_mb'] == 0 and stopped['state'] == 'stopped'
    replacement = S.reserve_group(conn, run['id'], 'worker-1', 4096)
    assert replacement['generation'] == 2 and replacement['id'] != group['id']
    assert conn.execute('SELECT COUNT(*) FROM execution_groups').fetchone()[0] == 2


def test_fixed_pool_named_locks_and_nested_references_do_not_double_count(world):
    conn, _ = world
    run = execution(conn, scope={'job_ids': [1, 2]})
    task(conn, run)
    task(conn, run, job_id=2)
    first, second = claim(conn, run), claim(conn, run)
    parent = S.acquire_resource(conn, first['id'], first['token'], 'llm')
    nested = S.acquire_resource(conn, first['id'], first['token'], 'llm', parent_permit_id=parent['id'])
    other = S.acquire_resource(conn, second['id'], second['token'], 'llm')
    assert conn.execute("SELECT SUM(charged_units) FROM execution_permits WHERE state='held'").fetchone()[0] == 2
    with pytest.raises(S.Conflict):
        S.acquire_resource(conn, second['id'], second['token'], 'llm')
    with pytest.raises(S.Conflict):
        S.release_resource(conn, parent['id'], first['id'], first['token'])
    S.release_resource(conn, nested['id'], first['id'], first['token'])
    S.release_resource(conn, parent['id'], first['id'], first['token'])
    S.release_resource(conn, other['id'], second['id'], second['token'])
    lock = S.acquire_resource(conn, first['id'], first['token'], 'account:shared-idp')
    with pytest.raises(S.Conflict):
        S.acquire_resource(conn, second['id'], second['token'], 'account:shared-idp')
    S.release_resource(conn, lock['id'], first['id'], first['token'])
    assert S.acquire_resource(conn, second['id'], second['token'], 'account:shared-idp')


def test_limit_counts_openings_once_and_discovery_does_not_consume_it(world):
    conn, _ = world
    run = execution(conn, scope={'company_ids': [1]}, limit=1)
    discovery = S.add_task(conn, run['id'], 'discovery', company_id=1, discovery_request_id=1)
    prep = task(conn, run, depends_on=[discovery['id']])
    docs = task(conn, run, kind='documents', depends_on=[prep['id']])
    task(conn, run, job_id=2)
    found = claim(conn, run, kinds=['discovery'])
    succeed(conn, found)
    first = claim(conn, run, kinds=['prepare'])
    succeed(conn, first)
    second = claim(conn, run, kinds=['documents'])
    assert second['task_id'] == docs['id']
    assert claim(conn, run, kinds=['prepare']) is None
    assert conn.execute('SELECT COUNT(*) FROM execution_admissions').fetchone()[0] == 1


def test_company_pause_and_removal_are_rechecked_at_claim(world):
    conn, _ = world
    run = execution(conn, scope={'job_ids': [1, 3]})
    task(conn, run)
    task(conn, run, job_id=3)
    conn.execute('UPDATE companies SET paused=1 WHERE id=1')
    conn.commit()
    attempt = claim(conn, run)
    assert attempt['task']['job_id'] == 3
    conn.execute("UPDATE companies SET paused=0,status='removed' WHERE id=1")
    conn.commit()
    assert claim(conn, run) is None


def test_discovery_identity_retains_multiple_work_cycles_under_one_company(world):
    conn, _ = world
    run = execution(conn, scope={'company_ids': [1]})
    first = S.add_task(conn, run['id'], 'discovery', company_id=1, discovery_request_id=1)
    assert S.add_task(conn, run['id'], 'discovery', company_id=1, discovery_request_id=1)['id'] == first['id']
    with pytest.raises(S.Conflict):
        S.add_task(conn, run['id'], 'discovery', company_id=1, discovery_request_id=2)
    with pytest.raises(ValueError):
        S.add_task(conn, run['id'], 'discovery', company_id=1)
    active = claim(conn, run)
    conn.execute("UPDATE queue_requests SET status='done' WHERE id=1")
    conn.execute("INSERT INTO queue_requests(id,company,company_key,company_id) VALUES(3,'Acme','acme',1)")
    conn.commit()
    second = S.add_task(conn, run['id'], 'discovery', company_id=1, discovery_request_id=3)
    assert second['id'] != first['id'] and second['company_id'] == first['company_id']
    assert claim(conn, run) is None
    succeed(conn, active)
    assert claim(conn, run) is not None


def test_live_remote_uncertainty_retains_account_lock_before_failure(world):
    conn, _ = world
    run = execution(conn)
    task(conn, run, 'full')
    active = claim(conn, run)
    S.start_attempt(conn, active['id'], active['token'], 'runtime:live-uncertain')
    permit = S.acquire_resource(conn, active['id'], active['token'], 'account:shared')
    S.mark_application_entered(conn, active['id'], active['token'], uncertain=True)
    with pytest.raises(S.Conflict):
        S.release_resource(conn, permit['id'], active['id'], active['token'])
    assert S.get_attempt(conn, active['id'])['state'] == 'running'
    assert conn.execute('SELECT state FROM execution_permits WHERE id=?', (permit['id'],)).fetchone()[0] == 'held'


@pytest.mark.parametrize('change', ['pause', 'cancel', 'removed', 'legacy', 'filled'])
def test_dispatch_rechecks_claimed_but_not_started_attempt(world, change):
    conn, _ = world
    run = execution(conn)
    task(conn, run, 'full')
    active = claim(conn, run)
    if change in {'pause', 'cancel'}:
        S.command_execution(conn, run['id'], str(uuid4()), 0, change)
    elif change == 'removed':
        conn.execute("UPDATE companies SET status='removed' WHERE id=1")
        conn.commit()
    else:
        column, value = ('claimed_by', 'legacy-owner') if change == 'legacy' else ('status', 'filled')
        conn.execute(f'UPDATE jobs SET {column}=? WHERE id=1', (value,))
        conn.commit()
    with pytest.raises(S.Conflict):
        S.start_attempt(conn, active['id'], active['token'], 'runtime:not-authorized')
    with pytest.raises(S.Conflict):
        S.mark_application_entered(conn, active['id'], active['token'])


def test_pause_allows_already_running_phase_to_finish(world):
    conn, _ = world
    run = execution(conn)
    task(conn, run, 'full')
    active = claim(conn, run)
    S.start_attempt(conn, active['id'], active['token'], 'runtime:already-running')
    S.command_execution(conn, run['id'], str(uuid4()), 0, 'pause')
    S.finish_attempt(conn, active['id'], active['token'], outcome='succeeded', receipt_ref='phase-receipt', receipt_sha256=SHA)
    assert S.get_attempt(conn, active['id'])['state'] == 'awaiting_acceptance'


def test_capacity_operation_revision_rejects_aba_and_requires_reconciliation(world):
    conn, _ = world
    run = execution(conn)
    group = S.reserve_group(conn, run['id'], 'slot', 6144)
    S.confirm_group_running(conn, group['id'], 1, 'runtime:capacity')
    first_id = str(uuid4())
    first = S.reserve_group_capacity(conn, group['id'], 1, 4096, expected_revision=0, operation_id=first_id)
    with pytest.raises(S.Conflict):
        S.reserve_group_capacity(conn, group['id'], 1, 6144, expected_revision=1, operation_id=str(uuid4()))
    S.confirm_group_capacity(conn, group['id'], 1, 4096, 'runtime:capacity', capacity_revision=1, operation_id=first_id)
    second_id = str(uuid4())
    S.reserve_group_capacity(conn, group['id'], 1, 6144, expected_revision=1, operation_id=second_id)
    S.confirm_group_capacity(conn, group['id'], 1, 6144, 'runtime:capacity', capacity_revision=2, operation_id=second_id)
    third_id = str(uuid4())
    S.reserve_group_capacity(conn, group['id'], 1, 4096, expected_revision=2, operation_id=third_id)
    with pytest.raises(S.Conflict):
        S.confirm_group_capacity(conn, group['id'], 1, 4096, 'runtime:capacity', capacity_revision=first['capacity_revision'], operation_id=first_id)
    assert conn.execute('SELECT reserved_mb FROM execution_groups WHERE id=?', (group['id'],)).fetchone()[0] == 6144
    restored = S.reconcile_group_capacity(conn, group['id'], 1, 6144, 'runtime:capacity', capacity_revision=3, operation_id=third_id, evidence='kernel inspection after failed shrink')
    assert restored['reserved_mb'] == 6144 and restored['capacity_pending'] == 0
    assert S.reserve_group_capacity(conn, group['id'], 1, 4096, expected_revision=3, operation_id=str(uuid4()))['capacity_revision'] == 4


def test_claimed_child_waits_for_current_capacity_operation_before_dispatch(world):
    conn, _ = world
    run = execution(conn)
    group = S.reserve_group(conn, run['id'], 'slot', 4096)
    S.confirm_group_running(conn, group['id'], 1, 'runtime:capacity-parent')
    task(conn, run, 'full')
    active = claim(conn, run, group_id=group['id'])
    operation = str(uuid4())
    changed = S.reserve_group_capacity(conn, group['id'], 1, 6144, expected_revision=0, operation_id=operation)
    with pytest.raises(S.Conflict):
        S.start_attempt(conn, active['id'], active['token'], 'runtime:not-admitted-yet')
    S.confirm_group_capacity(conn, group['id'], 1, 6144, 'runtime:capacity-parent',
                             capacity_revision=changed['capacity_revision'], operation_id=operation)
    assert S.start_attempt(conn, active['id'], active['token'], 'runtime:admitted-child')['state'] == 'running'


def test_drain_finishes_admitted_opening_phases_without_admitting_new_work(world):
    conn, _ = world
    run = execution(conn, scope={'company_ids': [1]})
    prep = task(conn, run)
    task(conn, run, job_id=2)
    S.add_task(conn, run['id'], 'discovery', company_id=1, discovery_request_id=1)
    active = claim(conn, run, kinds=['prepare'])
    succeed(conn, active)
    S.command_execution(conn, run['id'], str(uuid4()), 0, 'drain')
    documents = task(conn, run, 'documents', depends_on=[prep['id']])
    application = task(conn, run, 'apply', depends_on=[documents['id']])
    with pytest.raises(S.Conflict):
        task(conn, run, 'full', job_id=2)
    assert claim(conn, run, kinds=['prepare', 'discovery']) is None
    docs_attempt = claim(conn, run, kinds=['documents'])
    assert docs_attempt['task_id'] == documents['id']
    S.start_attempt(conn, docs_attempt['id'], docs_attempt['token'], 'runtime:draining-documents')
    succeed(conn, docs_attempt, runtime='runtime:draining-documents')
    apply_attempt = claim(conn, run, kinds=['apply'])
    assert apply_attempt['task_id'] == application['id']
    S.start_attempt(conn, apply_attempt['id'], apply_attempt['token'], 'runtime:draining-application')
    succeed(conn, apply_attempt, runtime='runtime:draining-application')
    assert conn.execute('SELECT COUNT(*) FROM execution_admissions').fetchone()[0] == 1
    assert claim(conn, run) is None


def test_drain_runtime_recovery_requires_admitted_work_and_physical_stop(world):
    conn, _ = world
    run = execution(conn)
    group = S.reserve_group(conn, run['id'], 'worker-1', 4096)
    S.confirm_group_running(conn, group['id'], 1, 'runtime:original')
    task(conn, run)
    attempt = claim(conn, run, group_id=group['id'])
    S.start_attempt(conn, attempt['id'], attempt['token'], 'runtime:child')
    S.command_execution(conn, run['id'], str(uuid4()), 0, 'drain')
    with pytest.raises(S.Conflict):
        S.reserve_group(conn, run['id'], 'worker-1', 4096)
    S.request_group_stop(conn, group['id'], 1)
    with pytest.raises(S.Conflict):
        S.confirm_group_stopped(conn, group['id'], 1, 'runtime:original')
    assert conn.execute('SELECT SUM(reserved_mb) FROM execution_groups').fetchone()[0] == 4096
    S.acknowledge_stopped(conn, attempt['id'], attempt['token'], 'runtime:child')
    S.confirm_group_stopped(conn, group['id'], 1, 'runtime:original')
    replacement = S.reserve_group(conn, run['id'], 'worker-1', 4096)
    assert replacement['generation'] == 2
    S.confirm_group_stopped(conn, replacement['id'], 2, 'not_launched')
    conn.execute("UPDATE execution_tasks SET state='succeeded' WHERE execution_id=?", (run['id'],))
    conn.commit()
    with pytest.raises(S.Conflict):
        S.reserve_group(conn, run['id'], 'worker-1', 4096)


def test_drain_does_not_create_group_for_unadmitted_or_discovery_work(world):
    conn, _ = world
    run = execution(conn, scope={'company_ids': [1]})
    task(conn, run)
    S.add_task(conn, run['id'], 'discovery', company_id=1, discovery_request_id=1)
    S.command_execution(conn, run['id'], str(uuid4()), 0, 'drain')
    with pytest.raises(S.Conflict):
        S.reserve_group(conn, run['id'], 'worker-1', 4096)


PACING = {'max_per_company': 1, 'window_days': 7}


def test_pacing_atomic_new_admission_prevents_two_same_company_owners(world):
    conn, path = world
    runs = [execution(conn, scope={'job_ids': [identifier]}) for identifier in (1, 2)]
    for identifier, run in zip((1, 2), runs):
        task(conn, run, job_id=identifier)
    barrier = Barrier(2)
    def take(index):
        other = connect(path)
        try:
            barrier.wait(timeout=3)
            return S.claim_task(other, runs[index]['id'], f'worker-{index}', pacing=PACING)
        finally:
            other.close()
    with ThreadPoolExecutor(2) as workers:
        attempts = list(workers.map(take, range(2)))
    assert sum(value is not None for value in attempts) == 1
    assert conn.execute('SELECT COUNT(*) FROM execution_admissions').fetchone()[0] == 1
    assert conn.execute('SELECT COUNT(*) FROM jobs WHERE claimed_by IS NOT NULL').fetchone()[0] == 0


def test_pacing_allows_different_companies_and_zero_disables_limit(world):
    conn, _ = world
    first = execution(conn)
    second = execution(conn, scope={'job_ids': [3]})
    third = execution(conn, scope={'job_ids': [2]})
    task(conn, first)
    task(conn, second, job_id=3)
    task(conn, third, job_id=2)
    assert S.claim_task(conn, first['id'], 'one', pacing=PACING)
    assert S.claim_task(conn, second['id'], 'two', pacing=PACING)
    assert S.claim_task(conn, third['id'], 'three', pacing={'max_per_company': 0, 'window_days': 7})


@pytest.mark.parametrize('bad', [{}, {'max_per_company': True, 'window_days': 7},
    {'max_per_company': -1, 'window_days': 7}, {'max_per_company': 1, 'window_days': 0},
    {'max_per_company': 1, 'window_days': True}, {'max_per_company': 1, 'window_days': 7, 'extra': 1}])
def test_pacing_policy_strict_validation_precedes_admission(world, bad):
    conn, _ = world
    run = execution(conn)
    task(conn, run)
    with pytest.raises(ValueError):
        S.claim_task(conn, run['id'], 'one', pacing=bad)
    assert conn.execute('SELECT COUNT(*) FROM execution_admissions').fetchone()[0] == 0


def test_pacing_does_not_charge_recent_filled_application_twice(world):
    conn, _ = world
    prior = execution(conn)
    task(conn, prior)
    assert S.claim_task(conn, prior['id'], 'one', pacing=PACING)
    conn.execute("INSERT INTO applications(job_dir,url,company,state,job_id,filled_at) VALUES('outputs/acme/1',?,?,'filled',1,strftime('%Y-%m-%dT%H:%M:%SZ','now'))",
                 ('https://jobs.test/acme/1', 'Acme'))
    conn.commit()
    run = execution(conn, scope={'job_ids': [2]})
    task(conn, run, job_id=2)
    assert S.claim_task(conn, run['id'], 'two', pacing={'max_per_company': 2, 'window_days': 7})


def test_pacing_counts_legacy_owner_but_does_not_duplicate_managed_legacy_row(world):
    conn, _ = world
    first = execution(conn)
    task(conn, first)
    S.claim_task(conn, first['id'], 'one', pacing=PACING)
    conn.execute("UPDATE jobs SET status='running',claimed_by='legacy-owner' WHERE id=1")
    conn.commit()
    run = execution(conn, scope={'job_ids': [2]})
    task(conn, run, job_id=2)
    assert S.claim_task(conn, run['id'], 'two', pacing=PACING) is None
    assert S.claim_task(conn, run['id'], 'two', pacing={'max_per_company': 2, 'window_days': 7})


def test_pacing_stopped_safe_failure_releases_but_unacknowledged_failure_holds(world):
    conn, _ = world
    first = execution(conn)
    task(conn, first)
    active = S.claim_task(conn, first['id'], 'one', pacing=PACING)
    S.finish_attempt(conn, active['id'], active['token'], outcome='failed')
    second = execution(conn, scope={'job_ids': [2]})
    task(conn, second, job_id=2)
    assert S.claim_task(conn, second['id'], 'two', pacing=PACING) is None
    S.acknowledge_stopped(conn, active['id'], active['token'], 'not_launched')
    assert S.claim_task(conn, second['id'], 'two', pacing=PACING)


@pytest.mark.parametrize('uncertain', [False, True])
def test_pacing_orphan_and_remote_uncertainty_keep_reservation(world, uncertain):
    conn, _ = world
    first = execution(conn)
    task(conn, first, kind='full')
    active = S.claim_task(conn, first['id'], 'one', pacing=PACING, now=100, lease_seconds=5)
    if uncertain:
        S.mark_application_entered(conn, active['id'], active['token'], uncertain=True)
        S.finish_attempt(conn, active['id'], active['token'], outcome='failed')
        S.acknowledge_stopped(conn, active['id'], active['token'], 'not_launched')
    else:
        S.expire_attempts(conn, now=106)
    second = execution(conn, scope={'job_ids': [2]})
    task(conn, second, job_id=2)
    assert S.claim_task(conn, second['id'], 'two', pacing=PACING) is None


def test_pacing_admitted_downstream_is_not_recharged_and_lazy_pipeline_holds(world):
    conn, _ = world
    first = execution(conn)
    prep = task(conn, first)
    active = S.claim_task(conn, first['id'], 'one', pacing=PACING)
    succeed(conn, active)
    second = execution(conn, scope={'job_ids': [2]})
    task(conn, second, job_id=2)
    assert S.claim_task(conn, second['id'], 'two', pacing=PACING) is None
    docs = task(conn, first, kind='documents', depends_on=[prep['id']])
    downstream = S.claim_task(conn, first['id'], 'one', kinds=['documents'], pacing=PACING)
    assert downstream['task_id'] == docs['id']


def test_pacing_verified_alias_legacy_null_fk_counts_without_rewriting(world, monkeypatch):
    from jobagent.tools import referrals
    conn, _ = world
    original = referrals.company_keys
    monkeypatch.setattr(referrals, 'company_keys', lambda name: {'acme', 'acmeholdings'}
                        if referrals.company_key(name) in {'acme', 'acmeholdings'} else original(name))
    first = execution(conn)
    task(conn, first)
    S.claim_task(conn, first['id'], 'one', pacing=PACING)
    conn.execute("INSERT INTO jobs(id,url,company,status) VALUES(4,'https://jobs.test/alias/4','Acme Holdings','queued')")
    conn.commit()
    alias = execution(conn, scope={'job_ids': [4]})
    task(conn, alias, job_id=4)
    assert S.claim_task(conn, alias['id'], 'alias-worker', pacing=PACING) is None
    assert conn.execute('SELECT company_id FROM jobs WHERE id=4').fetchone()[0] is None


def test_exact_task_claim_does_not_fall_through_when_dependency_blocks(world):
    conn, _ = world
    run = execution(conn, scope={'job_ids': [1, 2]})
    prep = task(conn, run)
    docs = task(conn, run, kind='documents', depends_on=[prep['id']])
    other = task(conn, run, job_id=2)
    assert S.claim_task(conn, run['id'], 'one', task_id=docs['id']) is None
    assert S.claim_task(conn, run['id'], 'one', task_id=str(uuid4())) is None
    selected = S.claim_task(conn, run['id'], 'one', task_id=other['id'])
    assert selected['task_id'] == other['id']
    assert conn.execute('SELECT state FROM execution_tasks WHERE id=?', (prep['id'],)).fetchone()[0] == 'pending'
    with pytest.raises(ValueError):
        S.claim_task(conn, run['id'], 'one', task_id=1)


def test_recovered_stopped_group_identity_attaches_without_false_running_or_release(world):
    conn, _ = world
    run = execution(conn)
    group = S.reserve_group(conn, run['id'], 'worker-1', 4096)
    attached = S.attach_group_identity(conn, group['id'], 1, 'runtime:recovered-stopped')
    assert attached['state'] == 'reserved' and attached['reserved_mb'] == 4096
    assert S.attach_group_identity(conn, group['id'], 1, 'runtime:recovered-stopped') == attached
    with pytest.raises(S.Conflict):
        S.attach_group_identity(conn, group['id'], 2, 'runtime:recovered-stopped')
    with pytest.raises(S.Conflict):
        S.attach_group_identity(conn, group['id'], 1, 'runtime:another-incarnation')
    S.request_group_stop(conn, group['id'], 1)
    stopping = S.attach_group_identity(conn, group['id'], 1, 'runtime:recovered-stopped')
    assert stopping['state'] == 'stopping' and stopping['reserved_mb'] == 4096
    stopped = S.confirm_group_stopped(conn, group['id'], 1, 'runtime:recovered-stopped')
    assert stopped['state'] == 'stopped' and stopped['reserved_mb'] == 0
    with pytest.raises(S.Conflict):
        S.attach_group_identity(conn, group['id'], 1, 'runtime:recovered-stopped')


def test_recovered_running_group_identity_is_idempotent_and_rollback_neutral(world):
    conn, _ = world
    run = execution(conn)
    group = S.reserve_group(conn, run['id'], 'worker-1', 4096)
    conn.execute('BEGIN IMMEDIATE')
    S.attach_group_identity(conn, group['id'], 1, 'runtime:uncommitted')
    assert conn.in_transaction
    conn.rollback()
    assert conn.execute('SELECT runtime_identity FROM execution_groups WHERE id=?', (group['id'],)).fetchone()[0] is None
    running = S.confirm_group_running(conn, group['id'], 1, 'runtime:live')
    assert S.attach_group_identity(conn, group['id'], 1, 'runtime:live') == running
    with pytest.raises(S.Conflict):
        S.attach_group_identity(conn, group['id'], 1, 'runtime:replacement')


def test_company_pause_preserves_started_opening_across_accepted_phase_boundaries(world):
    conn, _ = world
    run = execution(conn, scope={'job_ids': [1, 2]})
    prep = task(conn, run)
    task(conn, run, job_id=2)
    active = S.claim_task(conn, run['id'], 'one', task_id=prep['id'])
    succeed(conn, active)
    conn.execute('UPDATE companies SET paused=1 WHERE id=1')
    conn.commit()
    docs = task(conn, run, kind='documents', depends_on=[prep['id']])
    assert S.claim_task(conn, run['id'], 'new-opening', kinds=['prepare']) is None
    writing = S.claim_task(conn, run['id'], 'one', task_id=docs['id'])
    assert writing is not None
    S.start_attempt(conn, writing['id'], writing['token'], 'runtime:continued-docs')
    succeed(conn, writing, runtime='runtime:continued-docs')
    application = task(conn, run, kind='apply', depends_on=[docs['id']])
    filling = S.claim_task(conn, run['id'], 'one', task_id=application['id'])
    assert filling is not None
    S.start_attempt(conn, filling['id'], filling['token'], 'runtime:continued-apply')
    assert conn.execute('SELECT COUNT(*) FROM execution_admissions').fetchone()[0] == 1


def test_company_pause_does_not_start_claimed_but_unstarted_first_phase(world):
    conn, _ = world
    run = execution(conn)
    prep = task(conn, run)
    active = S.claim_task(conn, run['id'], 'one', task_id=prep['id'])
    conn.execute('UPDATE companies SET paused=1 WHERE id=1')
    conn.commit()
    with pytest.raises(S.Conflict):
        S.start_attempt(conn, active['id'], active['token'], 'runtime:never-authorized')
    assert S.get_attempt(conn, active['id'])['runtime_identity'] is None


def test_execution_pause_still_stops_downstream_claim_of_started_opening(world):
    conn, _ = world
    run = execution(conn)
    prep = task(conn, run)
    active = S.claim_task(conn, run['id'], 'one', task_id=prep['id'])
    succeed(conn, active)
    docs = task(conn, run, kind='documents', depends_on=[prep['id']])
    conn.execute('UPDATE companies SET paused=1 WHERE id=1')
    conn.commit()
    S.command_execution(conn, run['id'], str(uuid4()), 0, 'pause')
    assert S.claim_task(conn, run['id'], 'one', task_id=docs['id']) is None
    S.command_execution(conn, run['id'], str(uuid4()), 1, 'resume')
    assert S.claim_task(conn, run['id'], 'one', task_id=docs['id']) is not None
