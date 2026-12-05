"""Independent SQLite/controller cases for the stopped-to-publication gap.

These use real immutable receipts, publication and canonical SQLite state. A
fixture boundary exception models a coordinator that did not accept a receipt;
it does not claim an actual process crash, browser run or kernel-stop proof.
"""
import csv
import json
from uuid import uuid4

import pytest
import typer

from jobagent.execution import admission, coordinator, publication, service, store
from jobagent.execution.group import write_private
from jobagent.tools import jobqueue, queue_ingest
from test_execution_publication import world  # noqa: F401 -- real publication fixture


ACCOUNT = 'account:careers.example.test'
SIBLING = 'https://careers.example.test/posting/REQ-2'
UNRELATED = 'https://other.example.test/posting/REQ-3'


class BeforeAcceptance(RuntimeError):
    """Interrupt only the coordinator's call boundary, without altering SQLite."""


@pytest.fixture
def pending(world, monkeypatch):  # noqa: F811
    """Build a stopped entered result through ordinary store/artifact operations."""
    def make(*, accepted=True, released=False):
        captured = []

        def enter(value):
            value.permit = store.acquire_resource(value.conn, value.scope.attempt_id, value.scope.token, ACCOUNT)
            store.mark_application_entered(value.conn, value.scope.attempt_id, value.scope.token)
            captured.append(value)

        if accepted:
            value = world(mutate=enter)
        else:
            with monkeypatch.context() as boundary:
                def interrupt(*args, **kwargs):
                    raise BeforeAcceptance('Receipt copied, but no manifest acceptance committed')
                boundary.setattr(store, 'accept_manifest', interrupt)
                with pytest.raises(BeforeAcceptance):
                    world(mutate=enter)
            value = captured[0]
            value.target = value.settings.outputs_dir / 'publication-employer/REQ-1'
        assert store.get_task(value.conn, value.scope.task_id)['state'] == ('succeeded' if accepted else 'awaiting_acceptance')
        attempt = store.get_attempt(value.conn, value.scope.attempt_id)
        assert attempt['entered_application'] == 1 and attempt['stopped_at'] is not None
        assert not attempt['remote_uncertain'] and not attempt['reconciliation_required']
        # The fixture acknowledged the child. Close the enclosing declared
        # group via normal APIs so a global runtime lease cannot mask the gap.
        store.request_group_stop(value.conn, value.scope.group_id, value.scope.generation)
        store.confirm_group_stopped(value.conn, value.scope.group_id, value.scope.generation, 'runtime:publication')
        if released:
            # This public API was valid in 974's stopped-success window. The
            # historical row stays released; derived protection must not depend
            # on resurrecting that permit after a newer coordinator starts.
            store.release_resource(value.conn, value.permit['id'], value.scope.attempt_id, value.scope.token)
            assert value.conn.execute('SELECT state FROM execution_permits WHERE id=?', (value.permit['id'],)).fetchone()[0] == 'released'
        intake = value.settings.data_dir / 'pending-companions.csv'
        with intake.open('w', newline='') as stream:
            writer = csv.writer(stream); writer.writerow(['company', 'url'])
            writer.writerows([['Publication Employer', SIBLING], ['Other Employer', UNRELATED]])
        assert queue_ingest.add(value.conn, [str(intake)])['counts'] == {'added': 2}
        intake.unlink()
        value.companions = {row['url']: dict(row) for row in value.conn.execute('SELECT * FROM jobs WHERE url IN (?,?)', (SIBLING, UNRELATED))}
        value.supervisor = coordinator.Supervisor(value.settings, image_id='sha256:' + 'a' * 64, validation=True)
        write_private(value.settings.state_dir / 'executions' / value.scope.execution_id / 'execution.json',
            {'validation': True, 'canonical_data_root': str(value.settings.data_dir)})
        return value
    return make


def direct(value, name, url):
    """Use the actual supported direct-command decorator before any agent body."""
    from jobagent.progress import job_command
    folder = value.settings.outputs_dir / name
    folder.mkdir()
    (folder / 'jd.json').write_text(json.dumps({'source_url': url, 'company': 'Fixture', 'title': 'Engineer'}))
    reached = []

    @job_command('apply')
    def apply_body(job_dir: str):
        reached.append(job_dir)
    apply_body(job_dir=str(folder))
    return reached


def assert_pending(value):
    openings, hosts = admission.retained_holds(value.conn)
    assert openings[value.scope.job_id] == value.scope.attempt_id
    assert hosts['careers.example.test'] == value.scope.attempt_id
    assert store.opening_hold(value.conn, value.scope.job_id)['attempt_id'] == value.scope.attempt_id
    assert store.account_hold(value.conn, SIBLING)['attempt_id'] == value.scope.attempt_id


@pytest.mark.parametrize('accepted', [False, True])
@pytest.mark.parametrize('released', [False, True])
def test_stopped_success_waiting_for_canonical_commit_holds_every_entry(pending, accepted, released):
    value = pending(accepted=accepted, released=released)
    assert_pending(value)
    assert value.conn.execute('SELECT count(*) FROM applications').fetchone()[0] == 0
    # No supervisor or owned kernel group exists here. Legacy Single must
    # refuse the opening/account independently of its global flock guard.
    with admission.lease(value.settings.state_dir):
        claimed = jobqueue.claim(value.conn, 'independent-legacy', through='apply', pace=(0, 7))
    assert claimed is not None and claimed['url'] == UNRELATED
    assert jobqueue.claim(value.conn, 'must-not-enter', through='apply', pace=(0, 7)) is None
    with pytest.raises(typer.Exit) as original:
        direct(value, 'original-direct', value.jd['source_url'])
    assert original.value.exit_code == 4
    with pytest.raises(typer.Exit) as sibling:
        direct(value, 'sibling-direct', SIBLING)
    assert sibling.value.exit_code == 4
    assert len(direct(value, 'unrelated-direct', UNRELATED)) == 1
    # Normal service ownership is broader: it must not mint a second durable
    # run while the first run remains open, even for an unrelated scope.
    before = value.conn.execute('SELECT count(*) FROM execution_runs').fetchone()[0]
    value.supervisor.verified = True
    value.supervisor.backends['container'] = True
    value.supervisor.capabilities()
    request_id = str(uuid4())
    with pytest.raises(store.Conflict):
        service.create(value.settings, {'request_id': request_id, 'mode': 'multi-container',
            'backend': 'container', 'replicas': 1, 'through': 'apply', 'limit': 1,
            'scope': {'job_ids': [value.scope.job_id]}, 'options': {}})
    assert value.conn.execute('SELECT count(*) FROM execution_runs').fetchone()[0] == before
    assert not value.conn.execute('SELECT 1 FROM execution_runs WHERE request_id=?', (request_id,)).fetchone()
    # The lower store's per-opening policy remains necessary even when a
    # caller legitimately already owns scheduling admission.
    follow = store.create_execution(value.conn, str(uuid4()), {'mode': 'multi-container',
        'scope': {'all_queued': True}, 'limit': 3, 'through': 'apply'})
    tasks = {url: store.add_task(value.conn, follow['id'], 'full', job_id=jid)
        for url, jid in [(value.jd['source_url'], value.scope.job_id), (SIBLING, value.companions[SIBLING]['id']),
                         (UNRELATED, value.companions[UNRELATED]['id'])]}
    for url in (value.jd['source_url'], SIBLING):
        assert store.claim_task(value.conn, follow['id'], 'managed-held', task_id=tasks[url]['id'],
            pacing={'max_per_company': 0, 'window_days': 7}) is None
    # Return the unrelated legacy claim through its normal owner API so it
    # becomes eligible for the independent managed positive control.
    assert jobqueue.unclaim(value.conn, UNRELATED, 'independent-legacy')
    allowed = store.claim_task(value.conn, follow['id'], 'managed-other', task_id=tasks[UNRELATED]['id'],
        pacing={'max_per_company': 0, 'window_days': 7})
    assert allowed and allowed['task']['job_id'] == value.companions[UNRELATED]['id']
    assert_pending(value)
    if released:
        assert value.conn.execute('SELECT state FROM execution_permits WHERE id=?', (value.permit['id'],)).fetchone()[0] == 'released'


@pytest.mark.parametrize('bad', ['malformed', 'empty', 'wrong-hash', 'wrong-job', 'wrong-relative', 'wrong-state', 'shape-only'])
def test_uncommitted_or_mismatched_publication_marker_cannot_clear_hold(pending, bad):
    value = pending(accepted=True, released=True)
    marker = 'execution-publication:' + value.scope.attempt_id + ':' + str(value.scope.token)
    if bad != 'shape-only':
        # Isolate marker binding: all canonical commit evidence genuinely
        # existed first, and only its marker is corrupted below. Merely seeing
        # a filled application or the right pointer must not hide bad binding.
        assert publication.finalize(value.conn, value.scope, value.published, value.settings)['finalized']
        assert value.target.is_symlink()
        assert tuple(value.conn.execute('SELECT job_id,state FROM applications').fetchone()) == (value.scope.job_id, 'filled')
    body = {'job_id': value.scope.job_id, 'manifest_sha256': value.published['sha256'],
            'relative': 'publication-employer/REQ-1', 'state': 'filled'}
    if bad == 'malformed':
        text = 'not valid JSON'
    else:
        if bad == 'empty': body = {}
        elif bad == 'wrong-hash': body['manifest_sha256'] = 'f' * 64
        elif bad == 'wrong-job': body['job_id'] += 1000
        elif bad == 'wrong-relative': body['relative'] = 'someone-else/REQ-9'
        elif bad == 'wrong-state': body['state'] = 'scraped'
        # Even a shape-only marker lacks the atomically paired application
        # record and installed canonical pointer of an actual final commit.
        text = json.dumps(body)
    with value.conn:
        value.conn.execute('INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (marker, text))
    assert_pending(value)
    with pytest.raises(typer.Exit):
        direct(value, 'must-stay-held', SIBLING)
    expected = 0 if bad == 'shape-only' else 1
    assert value.conn.execute('SELECT count(*) FROM applications').fetchone()[0] == expected
    if expected:
        assert value.target.is_symlink()
        assert tuple(value.conn.execute('SELECT job_id,state FROM applications').fetchone()) == (value.scope.job_id, 'filled')


def test_real_canonical_finalization_clears_pending_hold_without_losing_filled_protection(pending):
    value = pending(accepted=True)
    assert_pending(value)
    result = publication.finalize(value.conn, value.scope, value.published, value.settings)
    assert result['finalized'] and value.target.is_symlink()
    assert admission.retained_holds(value.conn) == ({}, {})
    assert store.opening_hold(value.conn, value.scope.job_id) is None
    assert store.account_hold(value.conn, SIBLING) is None
    app = value.conn.execute('SELECT job_id,state FROM applications').fetchone()
    assert tuple(app) == (value.scope.job_id, 'filled')
    claimed = jobqueue.claim(value.conn, 'post-commit', through='apply', pace=(0, 7))
    assert claimed and claimed['url'] == SIBLING
    assert len(direct(value, 'sibling-after-commit', SIBLING)) == 1
    assert value.conn.execute('SELECT count(*) FROM submission_attempts').fetchone()[0] == 0


def test_advisory_failure_after_final_commit_does_not_retain_account_ownership(pending, monkeypatch):
    from jobagent.execution import cache_publish
    value = pending(accepted=True)

    def fail_advisory(*args, **kwargs):
        raise cache_publish.CachePublicationError('Independent advisory interruption after canonical commit')
    monkeypatch.setattr(cache_publish, 'publish_caches', fail_advisory)
    try:
        value.supervisor._complete_publication(value.conn, value.scope, value.published)
    except cache_publish.CachePublicationError:
        pass  # Surfacing the advisory error is allowed; retaining ownership is not.
    assert value.target.is_symlink()
    assert tuple(value.conn.execute('SELECT job_id,state FROM applications').fetchone()) == (value.scope.job_id, 'filled')
    assert admission.retained_holds(value.conn) == ({}, {})
    assert value.conn.execute('SELECT state FROM execution_permits WHERE id=?', (value.permit['id'],)).fetchone()[0] == 'released'
    ack = value.settings.state_dir / 'executions' / value.scope.execution_id / 'accepted' / (value.scope.attempt_id + '.json')
    if ack.exists():
        assert json.loads(ack.read_text()).get('refused') == 'CachePublicationError'


def test_a_negative_reconciliation_keeps_the_historical_released_account_hold(pending):
    """Recording an unresolved terminal orphan must not discard its derived host protection."""
    value = pending(accepted=True, released=True)
    assert_pending(value)
    # Reproduce a retained historical terminal execution through store APIs;
    # the new reader must keep it protected despite the old released permit.
    store.set_observed_state(value.conn, value.scope.execution_id, 'completed')
    store.reconcile_attempt(value.conn, value.scope.attempt_id, value.scope.token,
        safe_to_retry=False, note='Fictional remote state remains uncertain')
    assert store.get_attempt(value.conn, value.scope.attempt_id)['reconciliation_required'] == 1
    assert_pending(value)
    assert value.conn.execute('SELECT state FROM execution_permits WHERE id=?',
        (value.permit['id'],)).fetchone()[0] == 'released'
    store.reconcile_attempt(value.conn, value.scope.attempt_id, value.scope.token,
        safe_to_retry=True, note='Fictional owner confirms another attempt cannot duplicate remote effects')
    assert admission.retained_holds(value.conn) == ({}, {})
