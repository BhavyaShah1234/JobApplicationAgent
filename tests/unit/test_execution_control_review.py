"""Managed-run controls: closing with unresolved remote actions, retrying finished runs, and pausing a company."""
from dataclasses import asdict
import hashlib
import json
import sqlite3
from uuid import uuid4

import pytest
import typer

from jobagent.execution import admission, coordinator as C, runtime, service as V, store as S
from jobagent.execution.group import write_private
from jobagent.tools import jobqueue, queue_ingest
from test_execution_coordinator_independent import managed  # noqa: F401  (fixture)

IDLE = {'snapshot_fingerprint': 'a' * 64, 'pacing': {'max_per_company': 0, 'window_days': 7}}


@pytest.fixture
def quiet(managed, monkeypatch):  # noqa: F811
    """No runtime may be launched: no memory for new groups, and a backend that has nothing to do."""
    supervisor = managed[0]
    monkeypatch.setattr(C, 'available_memory_mb', lambda: 0)
    monkeypatch.setattr(supervisor, '_backend', lambda *args: object())
    return managed


def ended_attempt(world, run, kind='full', *, entered=True, job_id=1):
    """One attempt that failed and whose enclosing runtime is confirmed stopped."""
    supervisor, conn = world[0], world[1]
    task = S.add_task(conn, run['id'], kind, job_id=job_id, input_fingerprint='a' * 64)
    group = S.reserve_group(conn, run['id'], 'group-' + str(job_id), 2048)
    identity = 'container:' + group['id']
    S.confirm_group_running(conn, group['id'], 1, identity)
    attempt = S.claim_task(conn, run['id'], 'worker', group_id=group['id'], task_id=task['id'])
    S.start_attempt(conn, attempt['id'], attempt['token'], identity)
    lock = None
    if entered:
        lock = S.acquire_resource(conn, attempt['id'], attempt['token'], 'account:jobs.test')
        S.mark_application_entered(conn, attempt['id'], attempt['token'])
    S.finish_attempt(conn, attempt['id'], attempt['token'], outcome='failed')
    supervisor._release_stopped(conn, S.acknowledge_stopped(conn, attempt['id'], attempt['token'], identity))
    S.request_group_stop(conn, group['id'], 1)
    S.confirm_group_stopped(conn, group['id'], 1, identity)
    return task, attempt, lock


def tick(world, run):
    supervisor, conn = world[0], world[1]
    supervisor.run_once(conn, S.get_execution(conn, run['id']))
    return S.get_execution(conn, run['id'])


def command(conn, run, name):
    S.command_execution(conn, run['id'], str(uuid4()), S.get_execution(conn, run['id'])['revision'], name)


def second_run(conn, jobs):
    return S.create_execution(conn, str(uuid4()), {'mode': 'multi-container', 'scope': {'job_ids': jobs}})


def held_lock(conn, lock):
    return conn.execute('SELECT state FROM execution_permits WHERE id=?', (lock['id'],)).fetchone()[0] == 'held'


def test_cancel_closes_a_stopped_run_and_keeps_every_hold_on_the_opening(quiet):
    supervisor, conn, run, _ = quiet
    conn.executescript("""INSERT INTO companies(id,company,company_key) VALUES(2,'Other','other');
        INSERT INTO jobs(id,url,company,company_id,status) VALUES
        (2,'https://other.test/2','Other',2,'queued'),(3,'https://acme-two.test/3','Acme',1,'queued'),
        (4,'https://jobs.test/other/4','Other',2,'queued');""")
    conn.commit()
    task, attempt, lock = ended_attempt(quiet, run)
    assert tick(quiet, run)['observed_state'] == 'blocked'
    with pytest.raises(S.Conflict):
        S.set_observed_state(conn, run['id'], 'failed')
    command(conn, run, 'cancel')
    assert tick(quiet, run)['observed_state'] == 'cancelled'
    assert S.get_task(conn, task['id'])['state'] == 'reconciliation_required' and held_lock(conn, lock)
    assert S.get_attempt(conn, attempt['id'])['reconciliation_required'] == 1
    assert conn.execute('SELECT status FROM jobs WHERE id=1').fetchone()[0] == 'needs_attention'
    assert 1 not in [row['id'] for row in jobqueue.pending(conn)]
    assert queue_ingest.requeue(conn, [1])['queued'] == 0
    note = V.execution_detail(supervisor.settings, run['id'])['execution']['note']
    assert 'need reconciliation' in note and 'cancel this execution' not in note

    # even if something queued it again, no later run may work it; other openings go on; the employer's quota stays taken
    conn.execute("UPDATE jobs SET status='queued' WHERE id=1")
    conn.commit()
    later = second_run(conn, [1, 2, 3, 4])
    held = S.add_task(conn, later['id'], 'full', job_id=1)
    other = S.add_task(conn, later['id'], 'full', job_id=2)
    sibling = S.add_task(conn, later['id'], 'full', job_id=3)
    same_account = S.add_task(conn, later['id'], 'full', job_id=4)
    assert S.account_hold(conn, 'https://JOBS.test/other/4')['attempt_id'] == attempt['id']
    assert S.claim_task(conn, later['id'], 'd', task_id=same_account['id']) is None
    quota = {'max_per_company': 1, 'window_days': 7}
    assert S.claim_task(conn, later['id'], 'a', task_id=held['id']) is None
    assert S.claim_task(conn, later['id'], 'b', task_id=sibling['id'], pacing=quota) is None
    assert S.claim_task(conn, later['id'], 'c', task_id=other['id'], pacing=quota)


def test_only_a_safe_reconciliation_frees_a_closed_hold(quiet):
    _, conn, run, _ = quiet
    task, attempt, lock = ended_attempt(quiet, run)
    command(conn, run, 'cancel')
    assert tick(quiet, run)['observed_state'] == 'cancelled'
    S.reconcile_attempt(conn, attempt['id'], attempt['token'], safe_to_retry=False, note='a draft may exist')
    assert held_lock(conn, lock) and S.opening_hold(conn, 1)['attempt_id'] == attempt['id']
    S.reconcile_attempt(conn, attempt['id'], attempt['token'], safe_to_retry=True, note='read back: nothing was created')
    assert not held_lock(conn, lock) and S.opening_hold(conn, 1) is None
    assert S.account_hold(conn, 'https://jobs.test/acme/1') is None
    with pytest.raises(S.Conflict, match=r'jobagent queue requeue 1'):
        S.retry_task(conn, task['id'])
    assert queue_ingest.requeue(conn, [1])['queued'] == 1
    later = second_run(conn, [1])
    S.add_task(conn, later['id'], 'full', job_id=1)
    assert S.claim_task(conn, later['id'], 'again')


def test_cancel_does_not_close_while_a_runtime_is_not_proved_stopped(quiet):
    _, conn, run, _ = quiet
    S.add_task(conn, run['id'], 'full', job_id=1)
    attempt = S.claim_task(conn, run['id'], 'worker')
    S.start_attempt(conn, attempt['id'], attempt['token'], 'container:alive')
    S.mark_application_entered(conn, attempt['id'], attempt['token'])
    command(conn, run, 'cancel')
    with pytest.raises(S.Conflict, match='unacknowledged'):
        S.set_observed_state(conn, run['id'], 'cancelled')


@pytest.mark.parametrize('safely_reconciled', [False, True])
def test_retry_of_a_finished_run_is_refused_with_the_way_back(quiet, safely_reconciled):
    _, conn, run, _ = quiet
    task, attempt, _ = ended_attempt(quiet, run, entered=safely_reconciled)
    if safely_reconciled:
        S.reconcile_attempt(conn, attempt['id'], attempt['token'], safe_to_retry=True, note='read back: nothing was created')
    assert tick(quiet, run)['observed_state'] == 'failed'
    with pytest.raises(S.Conflict, match=r'retry cannot reopen it.*queue requeue 1.*execution start --job-id 1'):
        S.retry_task(conn, task['id'])
    assert S.get_task(conn, task['id'])['state'] == 'failed'


def seeded(world, **request):
    supervisor, conn = world[0], world[1]
    run = world[2] if not request else S.create_execution(conn, str(uuid4()), {'mode': 'multi-phase', **request})
    supervisor._seed(conn, run, IDLE)
    return run


def jobs_of(conn, run):
    return {row['job_id']: (row['state'], row['note']) for row in
            conn.execute('SELECT job_id,state,note FROM execution_tasks WHERE execution_id=?', (run['id'],))}


def pause(conn, value, company=1):
    conn.execute('UPDATE companies SET paused=? WHERE id=?', (value, company))
    conn.commit()


def test_a_paused_companys_queued_opening_waits_and_runs_once_after_resume(quiet):
    supervisor, conn, _, _ = quiet
    run = seeded(quiet)
    pause(conn, 1)
    for _ in range(2):
        assert tick(quiet, run)['observed_state'] not in S.TERMINAL
    row = conn.execute('SELECT state,waiting_reason FROM execution_tasks WHERE execution_id=?', (run['id'],)).fetchone()
    assert tuple(row) == ('pending', 'company is paused') and S.claim_task(conn, run['id'], 'early') is None
    pause(conn, 0)
    supervisor._seed(conn, run, IDLE)
    assert len(jobs_of(conn, run)) == 1 and S.claim_task(conn, run['id'], 'one') and S.claim_task(conn, run['id'], 'two') is None


def test_a_paused_opening_does_not_use_up_the_limit_and_is_dropped_once_others_fill_it(quiet):
    supervisor, conn, _, _ = quiet
    conn.executescript("""INSERT INTO companies(id,company,company_key) VALUES(2,'Other','other');
        INSERT INTO jobs(id,url,company,company_id,status) VALUES(2,'https://other.test/2','Other',2,'queued');""")
    conn.commit()
    run = seeded(quiet, limit=1, scope={'all_queued': True})
    assert list(jobs_of(conn, run)) == [1]
    pause(conn, 1)
    supervisor._seed(conn, run, IDLE)
    assert {job: state for job, (state, _) in jobs_of(conn, run).items()} == {1: 'pending', 2: 'pending'}
    assert S.claim_task(conn, run['id'], 'one')['task']['job_id'] == 2
    pause(conn, 0)
    supervisor._seed(conn, run, IDLE)
    assert jobs_of(conn, run)[1] == ('cancelled', 'Opening limit filled by other openings')


@pytest.mark.parametrize('change,note', [
    ('UPDATE jobs SET company_cancel_requested=1 WHERE id=1', 'No longer admissible'),
    ("UPDATE companies SET status='removed', paused=1 WHERE id=1", 'No longer admissible'),
])
def test_real_refusals_still_cancel_the_unstarted_opening(quiet, change, note):
    supervisor, conn, _, _ = quiet
    run = seeded(quiet)
    conn.execute(change)
    conn.commit()
    supervisor._seed(conn, run, IDLE)
    state, said = jobs_of(conn, run)[1]
    assert state == 'cancelled' and said.startswith(note)


# --- direct commands and the ordinary queue honour the same holds ------------------------------------------------------------

def direct(stage, folder, ran):
    from jobagent.progress import job_command

    @job_command(stage)
    def command_body(job_dir: str):
        ran.append(stage)
    return command_body(job_dir=str(folder))


def posting(supervisor, name, url, req=''):
    folder = supervisor.settings.outputs_dir / 'acme' / name
    folder.mkdir(parents=True)
    (folder / 'jd.json').write_text(json.dumps({'source_url': url, 'req_id': req, 'company': 'Acme', 'title': 'Engineer'}))
    return folder


@pytest.mark.parametrize('stage', ['apply', 'submit'])
def test_a_direct_command_cannot_enter_a_held_opening_or_account(quiet, stage):
    supervisor, conn, run, _ = quiet
    _, attempt, _ = ended_attempt(quiet, run)
    conn.commit()
    ran = []
    for name, url in (('same', 'https://jobs.test/acme/1'), ('sibling', 'https://JOBS.test/acme/other'), ('nothing', '')):
        with pytest.raises(typer.Exit) as stopped:
            direct(stage, posting(supervisor, name, url), ran)
        assert stopped.value.exit_code == 4 and ran == []
    direct(stage, posting(supervisor, 'elsewhere', 'https://other.test/jobs/9'), ran)
    direct('documents', posting(supervisor, 'writing', 'https://jobs.test/acme/1b'), ran)
    assert ran == [stage, 'documents']
    S.reconcile_attempt(conn, attempt['id'], attempt['token'], safe_to_retry=True, note='read back: nothing was created')
    direct(stage, posting(supervisor, 'after', 'https://jobs.test/acme/1'), ran)
    assert ran[-1] == stage


def test_a_held_opening_and_its_account_history_stay_refused_after_the_permit_is_released(quiet):
    supervisor, conn, run, _ = quiet
    _, attempt, lock = ended_attempt(quiet, run)
    S.reconcile_attempt(conn, attempt['id'], attempt['token'], safe_to_retry=False, note='unknown')
    conn.execute("UPDATE execution_permits SET state='released' WHERE id=?", (lock['id'],))
    conn.commit()
    with pytest.raises(typer.Exit):
        direct('apply', posting(supervisor, 'held', 'https://jobs.test/acme/1?utm_source=x'), [])
    with pytest.raises(typer.Exit):
        direct('apply', posting(supervisor, 'sibling', 'https://jobs.test/acme/2'), [])
    direct('apply', posting(supervisor, 'other', 'https://other.test/jobs/2'), ran := [])
    assert ran == ['apply']


def test_the_ordinary_queue_leaves_a_held_account_for_scraping_only(quiet):
    _, conn, run, _ = quiet
    ended_attempt(quiet, run)
    conn.executescript("""UPDATE jobs SET status='queued' WHERE id=1;
        INSERT INTO jobs(id,url,company,company_id,status) VALUES(2,'https://jobs.test/acme/2','Acme',1,'queued');""")
    conn.commit()
    assert jobqueue.claim(conn, 'applying') is None
    assert jobqueue.claim(conn, 'reading', through='scrape')['id'] == 2


def test_an_old_database_has_no_holds_and_a_partial_record_is_not_read_as_none(tmp_path):
    conn = sqlite3.connect(tmp_path / 'jobs.sqlite')
    conn.execute('CREATE TABLE jobs(id INTEGER PRIMARY KEY, url TEXT)')
    conn.commit()
    assert admission.retained_holds(conn) == ({}, {}) and admission.entry_refusal(tmp_path, {}) == ''
    assert admission.entry_refusal(tmp_path / 'absent', {}) == ''
    conn.execute('CREATE TABLE execution_attempts(id TEXT)')
    conn.commit()
    for read in (lambda: admission.retained_holds(conn), lambda: admission.entry_refusal(tmp_path, {})):
        with pytest.raises(admission.HoldsUnreadable, match='incomplete'):
            read()
    assert {row[0] for row in conn.execute('SELECT name FROM sqlite_master')} == {'jobs', 'execution_attempts'}
    (tmp_path / 'jobs.sqlite').write_bytes(b'not a database' * 100)
    with pytest.raises(admission.HoldsUnreadable):
        admission.entry_refusal(tmp_path, {})


@pytest.mark.parametrize('entry', ['ensure_account', 'reset_once', 'wrapped'])
def test_a_sign_in_lock_left_by_an_unresolved_attempt_refuses_direct_authentication(quiet, entry):
    from jobagent.tools import portal_auth
    supervisor, conn, run, _ = quiet
    mailbox = 'candidate@example.test'
    name = 'authentication:' + hashlib.sha256(mailbox.encode()).hexdigest()
    S.add_task(conn, run['id'], 'full', job_id=1)
    attempt = S.claim_task(conn, run['id'], 'worker')
    S.start_attempt(conn, attempt['id'], attempt['token'], 'container:killed')
    S.mark_application_entered(conn, attempt['id'], attempt['token'])
    S.acquire_resource(conn, attempt['id'], attempt['token'], name)             # killed inside authentication: never released
    supervisor._release_stopped(conn, S.acknowledge_stopped(conn, attempt['id'], attempt['token'], 'container:killed'))
    conn.commit()
    ran = []
    call = (getattr(portal_auth, entry) if entry != 'wrapped'
            else portal_auth._authentication_admission(lambda *a, **k: ran.append(a[5])))
    with pytest.raises(portal_auth.PortalError, match='reconcile ' + attempt['id']) as refused:
        call(None, 'https://unrelated.test/login', None, None, None, '  Candidate@Example.test ')
    assert ran == [] and name.split(':')[1] not in str(refused.value) and 'candidate@' not in str(refused.value).casefold()
    assert admission.resource_refusal(supervisor.settings.state_dir, 'authentication:' + '0' * 64) == ''
    S.reconcile_attempt(conn, attempt['id'], attempt['token'], safe_to_retry=True, note='read back: no sign-in is pending')
    conn.commit()
    assert admission.resource_refusal(supervisor.settings.state_dir, name) == ''
    if entry == 'wrapped':
        call(None, 'https://unrelated.test/login', None, None, None, mailbox)
        assert ran == [mailbox]


def test_a_lock_still_owned_by_a_live_or_cleanly_stopped_attempt_does_not_refuse(quiet):
    supervisor, conn, run, _ = quiet
    S.add_task(conn, run['id'], 'prepare', job_id=1)
    attempt = S.claim_task(conn, run['id'], 'worker')
    S.start_attempt(conn, attempt['id'], attempt['token'], 'container:alive')
    S.acquire_resource(conn, attempt['id'], attempt['token'], 'authentication:' + 'a' * 64)
    conn.commit()
    assert admission.resource_refusal(supervisor.settings.state_dir, 'authentication:' + 'a' * 64) == ''


def alias(conn, new, known):
    conn.execute('INSERT INTO url_aliases(alias,canonical) VALUES(?,?)', (new, known))
    conn.commit()


def test_a_recorded_alias_on_another_host_does_not_slip_past_a_hold(quiet):
    supervisor, conn, run, _ = quiet
    ended_attempt(quiet, run)
    alias(conn, 'https://boards.elsewhere.test/posting/7', 'https://jobs.test/acme/1')
    alias(conn, 'https://short.other.test/p7', 'https://boards.elsewhere.test/posting/7')
    ran = []
    for name, url in (('one', 'https://boards.elsewhere.test/posting/7'), ('two', 'https://short.other.test/p7')):
        with pytest.raises(typer.Exit):
            direct('apply', posting(supervisor, name, url), ran)
    direct('apply', posting(supervisor, 'unrelated', 'https://boards.elsewhere.test/posting/8'), ran)
    assert ran == ['apply']


@pytest.mark.parametrize('entry', ['ensure_account', 'reset_once', 'wrapped'])
def test_automated_sign_in_or_reset_cannot_touch_a_held_account(quiet, entry):
    from jobagent.tools import portal_auth
    supervisor, conn, run, _ = quiet
    _, attempt, _ = ended_attempt(quiet, run)
    alias(conn, 'https://boards.elsewhere.test/posting/7', 'https://jobs.test/acme/1')
    ran = []
    free = portal_auth._authentication_admission(lambda *a, **k: ran.append(a[1]))
    call = free if entry == 'wrapped' else getattr(portal_auth, entry)
    for url in ('https://jobs.test/login', 'https://boards.elsewhere.test/posting/7'):
        with pytest.raises(portal_auth.PortalError, match='reconcile ' + attempt['id']):
            call(None, url, None, None, None, 'candidate@example.test')
    free(None, 'https://other.test/login', None, None, None, 'candidate@example.test')
    assert ran == ['https://other.test/login']
    S.reconcile_attempt(conn, attempt['id'], attempt['token'], safe_to_retry=True, note='read back: nothing is pending')
    conn.commit()
    free(None, 'https://jobs.test/login', None, None, None, 'candidate@example.test')
    assert ran[-1] == 'https://jobs.test/login'


@pytest.mark.parametrize('failing_stops', [2, 5])
def test_an_error_while_cancelling_is_retried_instead_of_wedging_the_run(quiet, monkeypatch, failing_stops):
    supervisor, conn, run, _ = quiet
    group = S.reserve_group(conn, run['id'], 'group-1', 4096)
    identity = 'b' * 64
    S.confirm_group_running(conn, group['id'], 1, identity)
    ref = runtime.RuntimeRef('container', runtime._name(group['id'], 1), identity, group['id'], 1)
    write_private(supervisor._execution_root(run['id']) / 'groups' / group['id'] / 'runtime.json', {'version': 1, **asdict(ref)})
    calls, waits = [], []

    class Flaky:
        def inspect(self, actual):
            return runtime.RuntimeStatus(ref, len(calls) <= failing_stops, len(calls) > failing_stops, 4096 * 1024**2, 0,
                                         None, False, None)

        def stop(self, actual):
            calls.append(1)
            if len(calls) <= failing_stops:
                raise runtime.RuntimeUnavailable('transient')
            return self.inspect(actual)

    monkeypatch.setattr(supervisor, '_backend', lambda *args: Flaky())
    monkeypatch.setattr(supervisor, 'verify_backends', lambda: None)
    monkeypatch.setattr(supervisor, 'capabilities', lambda: None)
    monkeypatch.setattr(C.time, 'sleep', waits.append)
    command(conn, run, 'cancel')
    for _ in range(failing_stops):
        supervisor.serve(once=True)
        if S.get_execution(conn, run['id'])['observed_state'] == 'cancelled':
            break
    supervisor.serve(once=True)
    assert S.get_execution(conn, run['id'])['observed_state'] == 'cancelled' and len(calls) > failing_stops


def test_a_blocked_marker_still_holds_a_run_that_is_not_being_cancelled(quiet, monkeypatch):
    supervisor, conn, run, _ = quiet
    write_private(supervisor.root / 'blocked' / (run['id'] + '.json'), {'version': 1, 'revision': 0, 'reason': 'earlier'})
    monkeypatch.setattr(supervisor, 'verify_backends', lambda: None)
    monkeypatch.setattr(supervisor, 'capabilities', lambda: None)
    monkeypatch.setattr(supervisor, 'run_once', lambda *args: pytest.fail('a blocked run was advanced without a command'))
    supervisor.serve(once=True)


@pytest.mark.parametrize('failure', [C.artifacts.ArtifactError, ValueError, OSError])
def test_cancel_stops_the_workers_before_replaying_a_publication_that_fails(quiet, monkeypatch, failure):
    supervisor, conn, run, _ = quiet
    group = S.reserve_group(conn, run['id'], 'group-1', 4096)
    identity = 'b' * 64
    S.confirm_group_running(conn, group['id'], 1, identity)
    ref = runtime.RuntimeRef('container', runtime._name(group['id'], 1), identity, group['id'], 1)
    write_private(supervisor._execution_root(run['id']) / 'groups' / group['id'] / 'runtime.json', {'version': 1, **asdict(ref)})
    S.add_task(conn, run['id'], 'prepare', job_id=1)
    attempt = S.claim_task(conn, run['id'], 'worker', group_id=group['id'])
    S.start_attempt(conn, attempt['id'], attempt['token'], identity)
    S.finish_attempt(conn, attempt['id'], attempt['token'], outcome='succeeded', receipt_ref='corrupt', receipt_sha256='a' * 64)
    seen = []

    class Stops:
        def inspect(self, actual):
            return runtime.RuntimeStatus(ref, not seen, bool(seen), 4096 * 1024**2, 0, None, False, None)

        def stop(self, actual):
            seen.append('stop')
            return self.inspect(actual)

    def replay(*args):
        seen.append('replay')
        raise failure('corrupt publication')

    monkeypatch.setattr(supervisor, '_backend', lambda *args: Stops())
    monkeypatch.setattr(supervisor, '_replay_acceptance', replay)
    command(conn, run, 'cancel')
    with pytest.raises(failure):
        tick(quiet, run)
    assert seen == ['stop', 'replay']
    assert S.get_attempt(conn, attempt['id'])['stopped_at'] is not None
    assert S.get_task(conn, attempt['task_id'])['state'] == 'awaiting_acceptance'
    assert conn.execute('SELECT accepted_manifest_ref FROM execution_tasks').fetchone()[0] is None
    assert S.get_execution(conn, run['id'])['observed_state'] not in S.TERMINAL
