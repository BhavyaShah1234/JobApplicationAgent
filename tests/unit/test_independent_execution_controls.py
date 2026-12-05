"""Independent SQLite/control regressions for stopped holds, retry and pause.

Queue imports, execution commands, claims, stop acknowledgments, coordinator
decisions and HTTP-service functions are real. Only the external kernel/runtime
adapter is simulated; these cases make no physical-container recovery claim.
"""
from dataclasses import asdict
import csv
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
import typer

from jobagent import db
from jobagent.config import get_settings
from jobagent.execution import admission, coordinator, runtime, service, store
from jobagent.execution.group import write_private
from jobagent.tools import company_queue, queue_ingest, queue_runner


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Import two different employers through the normal canonical queue API."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv('JOBAGENT_MANAGED_SCOPE', raising=False)
    for name in ('state', 'data', 'outputs', 'config'):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(name.upper() + '_DIR', str(tmp_path / name))
    monkeypatch.setenv('PACING_MAX_PER_COMPANY', '0')
    monkeypatch.setenv('SKILLS_USE_GRAPH', 'false')
    get_settings.cache_clear(); settings = get_settings()
    (settings.data_dir / 'applicant.yaml').write_text('name: Fictional Controls Fixture\n')
    intake = settings.data_dir / 'openings.csv'
    urls = ['https://held.example.test/jobs/one', 'https://other.example.test/jobs/two']
    with intake.open('w', newline='') as stream:
        writer = csv.writer(stream); writer.writerow(['company', 'url'])
        writer.writerows(zip(['Held Employer', 'Other Employer'], urls))
    conn = queue_ingest.connect(settings)
    assert queue_ingest.add(conn, [str(intake)])['counts'] == {'added': 2}
    intake.unlink()
    store.ensure_schema(conn)
    jobs = [dict(conn.execute('SELECT * FROM jobs WHERE url=?', (url,)).fetchone()) for url in urls]
    supervisor = coordinator.Supervisor(settings, image_id='sha256:' + 'a' * 64, validation=True)
    try:
        yield SimpleNamespace(conn=conn, settings=settings, jobs=jobs, supervisor=supervisor)
    finally:
        conn.close(); get_settings.cache_clear()


def new_run(world, *, include_other=False):
    selected = [job['id'] for job in world.jobs] if include_other else [world.jobs[0]['id']]
    return store.create_execution(world.conn, str(uuid4()), {
        'mode': 'multi-container', 'backend': 'container', 'replicas': 1,
        'through': 'apply', 'limit': len(selected), 'scope': {'job_ids': selected},
        'options': {'no_ats': True},
    })


def started_full(world, run, *, group_id=None):
    task = store.add_task(world.conn, run['id'], 'full', job_id=world.jobs[0]['id'])
    attempt = store.claim_task(world.conn, run['id'], 'independent-controls', group_id=group_id,
        pacing={'max_per_company': 0, 'window_days': 7})
    assert attempt is not None and attempt['task_id'] == task['id']
    identity = 'b' * 64 if group_id else 'independent-controls-child'
    store.start_attempt(world.conn, attempt['id'], attempt['token'], identity)
    return task, attempt, identity


def stopped_failure(world, run, *, entered=False, uncertain=False, group_id=None):
    task, attempt, identity = started_full(world, run, group_id=group_id)
    if entered:
        store.mark_application_entered(world.conn, attempt['id'], attempt['token'], uncertain=uncertain)
    store.finish_attempt(world.conn, attempt['id'], attempt['token'], outcome='failed',
        note='Fictional incomplete draft; stop alone is not safe-retry evidence')
    store.acknowledge_stopped(world.conn, attempt['id'], attempt['token'], identity,
        evidence='Independent fixture runtime stop acknowledgment')
    return task, attempt, identity


@pytest.mark.parametrize('uncertain', [False, True])
@pytest.mark.parametrize('named_account', [False, True])
def test_cancel_closes_stopped_run_but_preserves_opening_and_account_holds(world, monkeypatch, uncertain, named_account):
    """An explicit close must free scheduling without asserting safe remote retry."""
    conn = world.conn; run = new_run(world)
    snapshot, frozen = world.supervisor._snapshot(run)
    group = store.reserve_group(conn, run['id'], 'controls-slot', 4096)
    identity = 'b' * 64
    store.confirm_group_running(conn, group['id'], group['generation'], identity)
    ref = runtime.RuntimeRef('container', runtime._name(group['id'], group['generation']),
        identity, group['id'], group['generation'])
    group_root = world.supervisor._execution_root(run['id']) / 'groups' / group['id']
    write_private(group_root / 'runtime.json', {'version': 1, **asdict(ref)})
    task, attempt, _ = started_full(world, run, group_id=group['id'])
    account = (store.acquire_resource(conn, attempt['id'], attempt['token'], 'account:held.example.test')
               if named_account else None)
    store.mark_application_entered(conn, attempt['id'], attempt['token'], uncertain=uncertain)
    store.finish_attempt(conn, attempt['id'], attempt['token'], outcome='failed', note='Unfinished fixture draft')
    store.acknowledge_stopped(conn, attempt['id'], attempt['token'], identity, evidence='Exact fixture child stopped')
    held = store.get_attempt(conn, attempt['id'])
    assert held['reconciliation_required'] == 1 and held['stopped_at'] is not None
    assert conn.execute('SELECT count(*) FROM submission_attempts').fetchone()[0] == 0
    store.set_observed_state(conn, run['id'], 'blocked')
    service.command(world.settings, run['id'], {'command_id': str(uuid4()),
        'expected_revision': store.get_execution(conn, run['id'])['revision'], 'command': 'cancel'})
    # A stopped child is not a stopped enclosing runtime. The terminal write
    # must still refuse until the normal coordinator receives that observation.
    with pytest.raises(store.Conflict):
        store.set_observed_state(conn, run['id'], 'cancelled')

    class DeclaredRuntime:
        """Simulate only external stop observation, never a store/control result."""
        stopped = False
        calls = []
        def inspect(self, actual):
            assert actual == ref
            return runtime.RuntimeStatus(ref, not self.stopped, self.stopped, 4096 * 1024**2,
                0, None if self.stopped else 1024, False, None)
        def stop(self, actual):
            assert actual == ref
            self.calls.append(actual.identity); self.stopped = True
            return self.inspect(actual)
        def start_group(self, *args, **kwargs):
            pytest.fail('Cancel attempted a new runtime launch')
    backend = DeclaredRuntime()
    monkeypatch.setattr(world.supervisor, '_backend', lambda *args: backend)
    world.supervisor.run_once(conn, store.get_execution(conn, run['id']))
    assert store.get_execution(conn, run['id'])['observed_state'] == 'cancelled'
    assert backend.calls == [identity]
    old_group = dict(conn.execute('SELECT * FROM execution_groups WHERE id=?', (group['id'],)).fetchone())
    assert old_group['state'] == 'stopped' and old_group['reserved_mb'] == 0
    retained = store.get_attempt(conn, attempt['id'])
    assert retained['reconciliation_required'] == 1 and retained['entered_application'] == 1
    assert retained['remote_uncertain'] == int(uncertain) and retained['token'] == attempt['token']
    assert store.get_task(conn, task['id'])['state'] == 'reconciliation_required'
    if account:
        assert conn.execute('SELECT state FROM execution_permits WHERE id=?', (account['id'],)).fetchone()[0] == 'held'
    assert conn.execute('SELECT count(*) FROM execution_admissions WHERE execution_id=? AND job_id=?',
        (run['id'], world.jobs[0]['id'])).fetchone()[0] == 1

    # Produce the ordinary private capability lease, simulating only a verified
    # external backend. The real service must now admit another execution.
    world.supervisor.verified = True; world.supervisor.capabilities()
    created, fresh = service.create(world.settings, {'request_id': str(uuid4()), 'mode': 'multi-container',
        'backend': 'container', 'replicas': 1, 'through': 'apply', 'limit': 2,
        'scope': {'all_queued': True}, 'options': {'no_ats': True}})
    assert fresh is True
    following = store.get_execution(conn, created['id'])
    world.supervisor._seed(conn, following, frozen)
    next_owner = store.claim_task(conn, following['id'], 'unrelated-controls',
        pacing={'max_per_company': 0, 'window_days': 7})
    assert next_owner is not None and next_owner['task']['job_id'] == world.jobs[1]['id']
    assert store.claim_task(conn, following['id'], 'held-opening-must-not-run',
        pacing={'max_per_company': 0, 'window_days': 7}) is None
    if account:
        with pytest.raises(store.Conflict):
            store.acquire_resource(conn, next_owner['id'], next_owner['token'], 'account:held.example.test')
        assert store.acquire_resource(conn, next_owner['id'], next_owner['token'], 'account:other.example.test')['state'] == 'held'
    assert store.get_attempt(conn, attempt['id'])['reconciliation_required'] == 1


@pytest.mark.parametrize('reconciled_application', [False, True])
def test_retry_of_terminal_failed_run_is_rejected_without_mutating_task(world, reconciled_application):
    run = new_run(world)
    task, attempt, _ = stopped_failure(world, run, entered=reconciled_application)
    if reconciled_application:
        store.reconcile_attempt(world.conn, attempt['id'], attempt['token'], safe_to_retry=True,
            note='Explicit fictional owner evidence; no remote retry performed')
    assert world.supervisor._idle_result(world.conn, store.get_execution(world.conn, run['id'])) == 'failed'
    store.set_observed_state(world.conn, run['id'], 'failed')
    before = store.get_task(world.conn, task['id'])
    with pytest.raises(store.Conflict, match=r'(?i)(terminal|new execution|new run)'):
        store.retry_task(world.conn, task['id'])
    assert store.get_task(world.conn, task['id']) == before
    assert store.get_execution(world.conn, run['id'])['observed_state'] == 'failed'


def test_stopped_failed_task_in_active_run_can_still_retry_with_new_fence(world):
    run = new_run(world); task, old, _ = stopped_failure(world, run)
    assert store.retry_task(world.conn, task['id'])['state'] == 'pending'
    replacement = store.claim_task(world.conn, run['id'], 'independent-controls')
    assert replacement and replacement['id'] != old['id'] and replacement['token'] == old['token'] + 1


@pytest.mark.parametrize('named_account', [False, True])
def test_cancelled_managed_hold_cannot_be_bypassed_by_legacy_single(world, named_account):
    """The normal Single runner can work elsewhere without retrying held work."""
    conn = world.conn; run = new_run(world)
    task, attempt, identity = started_full(world, run)
    if named_account:
        store.acquire_resource(conn, attempt['id'], attempt['token'], 'account:held.example.test')
        intake = world.settings.data_dir / 'same-account.csv'
        with intake.open('w', newline='') as stream:
            writer = csv.writer(stream); writer.writerow(['company', 'url'])
            writer.writerow(['Held Employer', 'https://held.example.test/jobs/another'])
        assert queue_ingest.add(conn, [str(intake)])['counts'] == {'added': 1}
        intake.unlink()
    store.mark_application_entered(conn, attempt['id'], attempt['token'], uncertain=True)
    store.finish_attempt(conn, attempt['id'], attempt['token'], outcome='failed')
    store.acknowledge_stopped(conn, attempt['id'], attempt['token'], identity,
        evidence='Fictional child physically stopped; account still needs reconciliation')
    store.set_observed_state(conn, run['id'], 'blocked')
    service.command(world.settings, run['id'], {'command_id': str(uuid4()),
        'expected_revision': store.get_execution(conn, run['id'])['revision'], 'command': 'cancel'})
    current = store.get_execution(conn, run['id'])
    assert world.supervisor._idle_result(conn, current) == 'cancelled'
    store.set_observed_state(conn, run['id'], 'cancelled')
    assert conn.execute("SELECT count(*) FROM execution_groups WHERE state!='stopped'").fetchone()[0] == 0
    seen = []

    class RecordingPipeline:
        """Observe entry to actual work; never read a posting or run a model."""
        def run(self, url, **kwargs):
            stage = kwargs['through']; seen.append((url, stage))
            return SimpleNamespace(code=0, state='scraped' if stage == 'scrape' else 'filled', note='', job_dir='')

    # This is the same global admission and queue runner used by normal Single.
    # A retained per-opening hold must not prohibit unrelated legacy work, but
    # must prevent any stage of the held opening from reaching the pipeline.
    # When a named account remains owned, another opening on that account
    # must not reach application filling; another employer/account is eligible.
    with admission.lease(world.settings.state_dir):
        queue_runner.run_queue(conn, through='apply', limit=3, company=None,
            outputs_dir=world.settings.outputs_dir, slug_of=lambda value: value.lower().replace(' ', '-'),
            log=lambda message: None, worker='independent-legacy-single',
            connect=lambda: queue_ingest.connect(world.settings), pipeline=RecordingPipeline(),
            settings=world.settings)
    assert [url for url, stage in seen if stage == 'apply'] == [world.jobs[1]['url']]
    assert world.jobs[0]['url'] not in [url for url, _ in seen]
    retained = store.get_attempt(conn, attempt['id'])
    assert retained['reconciliation_required'] == 1 and retained['remote_uncertain'] == 1
    assert store.get_task(conn, task['id'])['state'] == 'reconciliation_required'


@pytest.mark.parametrize('include_other', [False, True])
def test_company_pause_after_seed_preserves_pending_identity_until_resume(world, include_other):
    run = new_run(world, include_other=include_other)
    frozen = {'snapshot_fingerprint': 'c' * 64, 'pacing': {'max_per_company': 0, 'window_days': 7}}
    world.supervisor._seed(world.conn, run, frozen)
    task = dict(world.conn.execute('SELECT * FROM execution_tasks WHERE execution_id=? AND job_id=?',
        (run['id'], world.jobs[0]['id'])).fetchone())
    assert task['state'] == 'pending'
    with world.conn:
        company_queue.set_paused(world.conn, [world.jobs[0]['company_id']], True)
    # This is the real race: task already exists, then Pause, then the next
    # coordinator tick BEFORE a worker claims it.
    world.supervisor._seed(world.conn, store.get_execution(world.conn, run['id']), frozen)
    assert store.get_task(world.conn, task['id'])['state'] == 'pending'
    assert store.claim_task(world.conn, run['id'], 'paused-controls', task_id=task['id']) is None
    assert world.supervisor._idle_result(world.conn, store.get_execution(world.conn, run['id'])) not in store.TERMINAL
    if include_other:
        eligible = store.claim_task(world.conn, run['id'], 'other-controls')
        assert eligible and eligible['task']['job_id'] == world.jobs[1]['id']
    with world.conn:
        company_queue.set_paused(world.conn, [world.jobs[0]['company_id']], False)
    world.supervisor._seed(world.conn, store.get_execution(world.conn, run['id']), frozen)
    resumed = store.claim_task(world.conn, run['id'], 'resumed-controls', task_id=task['id'])
    assert resumed and resumed['task_id'] == task['id'] and resumed['token'] == 1
    assert store.claim_task(world.conn, run['id'], 'duplicate-resume', task_id=task['id']) is None
    assert world.conn.execute('SELECT count(*) FROM execution_tasks WHERE execution_id=? AND job_id=?',
        (run['id'], world.jobs[0]['id'])).fetchone()[0] == 1


def test_company_pause_does_not_revoke_an_already_running_phase(world):
    run = new_run(world); task, attempt, _ = started_full(world, run)
    with world.conn:
        company_queue.set_paused(world.conn, [world.jobs[0]['company_id']], True)
    store.mark_application_entered(world.conn, attempt['id'], attempt['token'])
    assert store.get_attempt(world.conn, attempt['id'])['entered_application'] == 1
    assert store.get_task(world.conn, task['id'])['current_attempt_id'] == attempt['id']


def cancelled_account_hold(world):
    """Close a physically stopped application while retaining its account hold."""
    run = new_run(world); task, attempt, identity = started_full(world, run)
    permit = store.acquire_resource(world.conn, attempt['id'], attempt['token'], 'account:held.example.test')
    store.mark_application_entered(world.conn, attempt['id'], attempt['token'], uncertain=True)
    store.finish_attempt(world.conn, attempt['id'], attempt['token'], outcome='failed')
    store.acknowledge_stopped(world.conn, attempt['id'], attempt['token'], identity,
        evidence='Fictional account owner stopped without remote-state reconciliation')
    service.command(world.settings, run['id'], {'command_id': str(uuid4()),
        'expected_revision': store.get_execution(world.conn, run['id'])['revision'], 'command': 'cancel'})
    assert world.supervisor._idle_result(world.conn, store.get_execution(world.conn, run['id'])) == 'cancelled'
    store.set_observed_state(world.conn, run['id'], 'cancelled')
    assert world.conn.execute("SELECT count(*) FROM execution_permits WHERE resource LIKE 'authentication:%'").fetchone()[0] == 0
    return task, attempt, permit


def ownership_snapshot(conn):
    """Read the durable ownership tables so refused entry cannot erase a hold."""
    result = {table: [tuple(row) for row in conn.execute('SELECT * FROM ' + table + ' ORDER BY id')]
        for table in ('execution_runs', 'execution_tasks', 'execution_attempts', 'execution_permits')}
    result['execution_admissions'] = [tuple(row) for row in conn.execute(
        'SELECT * FROM execution_admissions ORDER BY execution_id,job_id')]
    return result


@pytest.mark.parametrize('stage', ['apply', 'submit'])
def test_direct_job_command_respects_known_cross_host_alias_of_held_opening(world, stage):
    """The real command decorator resolves canonical posting identity across hosts."""
    from jobagent.progress import job_command

    task, attempt, _ = cancelled_account_hold(world)
    alias = 'https://separate-ats.example.test/candidate/opening-77'
    db.record_url_alias(world.conn, alias, world.jobs[0]['url'])
    assert db.job_for_urls(world.conn, alias)['id'] == world.jobs[0]['id']
    before = ownership_snapshot(world.conn)
    seen = []

    @job_command(stage)
    def command_body(job_dir: str):
        seen.append(job_dir)

    def folder(name, url):
        root = world.settings.outputs_dir / name
        root.mkdir()
        (root / 'jd.json').write_text(json.dumps({'source_url': url, 'company': 'Fictional Employer',
            'title': 'Engineer', 'req_id': 'unrelated-format'}))
        return str(root)

    with pytest.raises(typer.Exit) as rejected:
        command_body(job_dir=folder('known-ats-alias', alias))
    assert rejected.value.exit_code == 4 and seen == []
    assert ownership_snapshot(world.conn) == before
    other = folder('independent-posting', world.jobs[1]['url'])
    command_body(job_dir=other)
    assert seen == [other] and ownership_snapshot(world.conn) == before
    assert store.get_task(world.conn, task['id'])['state'] == 'reconciliation_required'
    assert store.get_attempt(world.conn, attempt['id'])['remote_uncertain'] == 1


@pytest.mark.parametrize('entry', ['ensure_account', 'reset_once'])
@pytest.mark.parametrize('shared_identity', [False, True])
def test_portal_auth_wrappers_respect_account_only_hold(world, monkeypatch, entry, shared_identity):
    """Login/reset reject retained host ownership even after authentication ended."""
    from jobagent.tools import portal_agent, portal_auth

    _, attempt, permit = cancelled_account_hold(world)
    before = ownership_snapshot(world.conn)
    seen = []

    class MemoryVault:
        """Private fictional credentials; the real portal wrapper remains active."""
        def __init__(self):
            self.values = {'portal_default': {'password': 'Fictional-Test-Only-123!'}}
        def get(self, key):
            return self.values.get(key)
        def set(self, key, **values):
            self.values[key] = {**self.values.get(key, {}), **values}

    def login_agent(page, url, *args, **kwargs):
        seen.append(('login', url))
        return portal_auth.PortalLogin('other.example.test', 'generic', signed_in=True)

    def reset_agent(page, url, *args, **kwargs):
        seen.append(('reset', url))
        return {'state': 'signed_in', 'verified_mail': False, 'steps': []}

    # Only the network/browser-facing agent is replaced; real wrapper checks,
    # resource lookup, routing, reset bookkeeping and ownership stay in use.
    monkeypatch.setattr(portal_auth, 'ensure_with_agent', login_agent)
    monkeypatch.setattr(portal_agent, 'run', reset_agent)
    monkeypatch.setattr(portal_auth.challenge, 'goto', lambda *args, **kwargs: None)
    vault = MemoryVault(); inbox = SimpleNamespace(conn=world.conn)
    wrapper = getattr(portal_auth, entry)
    held_url = 'https://login.icims.com/u/login/identifier' if shared_identity else world.jobs[0]['url']
    held_kwargs = {'account_url': world.jobs[0]['url']} if shared_identity else {}
    vault_before = {key: dict(value) for key, value in vault.values.items()}
    with pytest.raises(portal_auth.PortalError, match='reconcile ' + attempt['id']):
        wrapper(SimpleNamespace(url=held_url), held_url, vault, inbox, None, 'candidate@example.test',
            log=lambda message: None, **held_kwargs)
    assert seen == [] and vault.values == vault_before
    assert ownership_snapshot(world.conn) == before
    unrelated = world.jobs[1]['url']
    result = wrapper(SimpleNamespace(url=unrelated), unrelated, vault, inbox, None, 'candidate@example.test',
        log=lambda message: None)
    assert result.signed_in and seen == [('login' if entry == 'ensure_account' else 'reset', unrelated)]
    assert ownership_snapshot(world.conn) == before
    assert world.conn.execute('SELECT state FROM execution_permits WHERE id=?', (permit['id'],)).fetchone()[0] == 'held'
