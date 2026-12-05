"""Cancel and publication: acceptance is the commit point; what cannot be published is settled durably, never blessed.

Real SQLite, immutable versions and canonical filesystem publication. Cancel is the real durable command.
"""
from dataclasses import asdict, replace
import json
import os
from uuid import uuid4

import pytest

from jobagent.execution import artifacts, coordinator as C, publication, runtime, store as S
from jobagent.execution.cache_publish import CachePublicationError
from jobagent.execution.group import write_private
from jobagent.tools import queue_ingest
from test_execution_control_review import command, managed, quiet, tick  # noqa: F401  (fixtures)
from test_execution_publication import world  # noqa: F401  (fixture)

ACCOUNT = 'account:careers.example.test'


def entered(value):
    """Inside the live attempt, as the apply command does: take the account lock and record entry."""
    S.acquire_resource(value.conn, value.scope.attempt_id, value.scope.token, ACCOUNT)
    S.mark_application_entered(value.conn, value.scope.attempt_id, value.scope.token)


def accepted(world, **kwargs):  # noqa: F811
    value = world(**({'mutate': entered} | kwargs))
    root = value.settings.state_dir / 'executions' / value.scope.execution_id
    write_private(root / 'execution.json', {'version': 1, 'validation': True, 'canonical_data_root': str(value.settings.data_dir)})
    value.supervisor = C.Supervisor(value.settings, image_id='sha256:' + 'a' * 64, validation=True)
    value.marker = root / 'accepted' / (value.scope.attempt_id + '.json')
    return value


def cancel(value):
    run = S.get_execution(value.conn, value.scope.execution_id)
    S.command_execution(value.conn, run['id'], str(uuid4()), run['revision'], 'cancel')


def settle(value):
    attempt = S.get_attempt(value.conn, value.scope.attempt_id)
    value.supervisor._settle_cancelled(value.conn, value.scope, S.get_task(value.conn, value.scope.task_id), attempt)


def facts(value):
    attempt = S.get_attempt(value.conn, value.scope.attempt_id)
    task = S.get_task(value.conn, value.scope.task_id)
    held = [row[0] for row in value.conn.execute("SELECT resource FROM execution_permits WHERE state='held'")]
    filled = [row[0] for row in value.conn.execute('SELECT state FROM applications')]
    return attempt, task, held, filled


def close(value):
    S.request_group_stop(value.conn, value.scope.group_id, 1)
    S.confirm_group_stopped(value.conn, value.scope.group_id, 1, 'runtime:publication')
    S.set_observed_state(value.conn, value.scope.execution_id, 'cancelled')


def test_cancel_landing_after_the_durable_intent_does_not_stop_the_accepted_publication(world, monkeypatch):  # noqa: F811
    value = accepted(world)
    written = publication._write_intent

    def intent(path, body):
        written(path, body)
        if body['status'] == 'pending':
            other = queue_ingest.connect(value.settings)          # another process's cancel, committed after the intent
            try:                                                  # and before the final database transaction
                run = S.get_execution(other, value.scope.execution_id)
                S.command_execution(other, run['id'], str(uuid4()), run['revision'], 'cancel')
            finally:
                other.close()
    monkeypatch.setattr(publication, '_write_intent', intent)
    value.supervisor._complete_publication(value.conn, value.scope, value.published)
    attempt, task, held, filled = facts(value)
    assert S.get_execution(value.conn, value.scope.execution_id)['requested_state'] == 'cancelled'
    assert filled == ['filled'] and held == [] and task['state'] == 'succeeded' and not attempt['reconciliation_required']
    assert value.target.is_symlink() and value.marker.is_file()
    close(value)


def test_an_accepted_result_is_published_while_cancelling_and_keeps_the_account_until_then(world, monkeypatch):  # noqa: F811
    value = accepted(world)
    cancel(value)
    value.supervisor._release_stopped(value.conn, S.get_attempt(value.conn, value.scope.attempt_id))
    assert facts(value)[2] == [ACCOUNT]
    seen = []
    commit = publication._commit
    monkeypatch.setattr(publication, '_commit', lambda *a: (seen.append(facts(value)[2]), commit(*a))[1])
    settle(value)
    attempt, task, held, filled = facts(value)
    assert seen == [[ACCOUNT]] and held == [] and filled == ['filled'] and task['state'] == 'succeeded'
    settle(value)                                                              # replay is harmless
    assert facts(value)[3] == ['filled']
    close(value)


def tamper(value):
    path = next((value.settings.state_dir / 'versions').rglob('resume.pdf'))
    os.chmod(path.parent, 0o700)
    os.chmod(path, 0o600)
    path.write_bytes(b'changed')


def unlink_manifest(value):
    path = next((value.settings.state_dir / 'versions').rglob('manifest.json'))
    os.chmod(path.parent, 0o700)
    path.unlink()


def remove_company(value):
    with value.conn:
        value.conn.execute("UPDATE companies SET status='removed'")


def protect(value):
    with value.conn:
        value.conn.execute("INSERT INTO applications(job_id,job_dir,url,company,state) VALUES(?,?,?,?,'submitted')",
                           (value.scope.job_id, 'outputs/elsewhere/REQ-1', value.jd['source_url'], value.jd['company']))


@pytest.mark.parametrize('damage', [tamper, unlink_manifest, remove_company, protect])
def test_an_accepted_result_that_may_not_be_published_becomes_a_hold_and_the_run_can_close(world, damage):  # noqa: F811
    value = accepted(world)
    damage(value)
    before = facts(value)[3]
    cancel(value)
    settle(value)
    attempt, task, held, filled = facts(value)
    assert attempt['state'] == task['state'] == 'reconciliation_required' and attempt['reconciliation_required']
    assert held == [ACCOUNT] and filled == before and 'filled' not in filled and not value.target.exists()
    assert task['accepted_manifest_ref'] and json.loads(value.marker.read_text())['held'] is True
    settle(value)
    assert facts(value)[2] == [ACCOUNT]
    close(value)
    assert S.opening_hold(value.conn, value.scope.job_id)['attempt_id'] == value.scope.attempt_id
    later = S.create_execution(value.conn, str(uuid4()), {'mode': 'multi-container', 'scope': {'job_ids': [value.scope.job_id]}})
    task = S.add_task(value.conn, later['id'], 'full', job_id=value.scope.job_id)
    assert S.claim_task(value.conn, later['id'], 'again', task_id=task['id']) is None


def test_a_failure_after_the_canonical_record_leaves_no_hold(world, monkeypatch):  # noqa: F811
    value = accepted(world)
    from jobagent.execution import cache_publish

    def broken(*args, **kwargs):
        raise CachePublicationError('cache refused')
    monkeypatch.setattr(cache_publish, 'publish_caches', broken)
    cancel(value)
    settle(value)
    attempt, task, held, filled = facts(value)
    assert filled == ['filled'] and held == [] and task['state'] == 'succeeded' and not attempt['reconciliation_required']
    assert json.loads(value.marker.read_text())['refused'] == 'CachePublicationError'
    close(value)


def test_a_passing_system_error_records_nothing_and_the_next_cancel_attempt_publishes(world, monkeypatch):  # noqa: F811
    value = accepted(world)
    finalize = publication.finalize
    calls = []

    def flaky(*args):
        calls.append(1)
        if len(calls) == 1:
            raise OSError('disk busy')
        return finalize(*args)
    monkeypatch.setattr(publication, 'finalize', flaky)
    cancel(value)
    with pytest.raises(OSError):
        settle(value)
    attempt, task, held, filled = facts(value)
    assert task['state'] == 'succeeded' and held == [ACCOUNT] and filled == [] and not value.marker.exists()
    settle(value)
    assert facts(value)[3] == ['filled'] and facts(value)[2] == []


def test_cancel_still_refuses_a_stale_owner_of_an_accepted_result(world):  # noqa: F811
    value = accepted(world)
    cancel(value)
    with pytest.raises((artifacts.ArtifactError, S.Conflict)):
        publication.finalize(value.conn, replace(value.scope, token=value.scope.token + 1), value.published, value.settings)
    assert facts(value)[3] == []


@pytest.mark.parametrize('entry', [True, False])
def test_a_result_not_yet_accepted_is_never_published_by_cancel(quiet, monkeypatch, entry):  # noqa: F811
    supervisor, conn, run, _ = quiet
    group = S.reserve_group(conn, run['id'], 'group-1', 4096)
    identity = 'b' * 64
    S.confirm_group_running(conn, group['id'], 1, identity)
    ref = runtime.RuntimeRef('container', runtime._name(group['id'], 1), identity, group['id'], 1)
    write_private(supervisor._execution_root(run['id']) / 'groups' / group['id'] / 'runtime.json', {'version': 1, **asdict(ref)})
    S.add_task(conn, run['id'], 'full' if entry else 'prepare', job_id=1)
    attempt = S.claim_task(conn, run['id'], 'worker', group_id=group['id'])
    S.start_attempt(conn, attempt['id'], attempt['token'], identity)
    S.acquire_resource(conn, attempt['id'], attempt['token'], 'account:jobs.test')
    if entry:
        S.mark_application_entered(conn, attempt['id'], attempt['token'])
    S.finish_attempt(conn, attempt['id'], attempt['token'], outcome='succeeded', receipt_ref='unread', receipt_sha256='a' * 64)

    class Stops:
        stopped = False

        def inspect(self, actual):
            return runtime.RuntimeStatus(ref, not self.stopped, self.stopped, 4096 * 1024**2, 0, None, False, None)

        def stop(self, actual):
            self.stopped = True
            return self.inspect(actual)
    backend = Stops()
    monkeypatch.setattr(supervisor, '_backend', lambda *args: backend)
    monkeypatch.setattr(artifacts, 'publish_receipt', lambda *a, **k: pytest.fail('cancel accepted a result'))
    command(conn, run, 'cancel')
    assert tick(quiet, run)['observed_state'] == 'cancelled'
    row = S.get_attempt(conn, attempt['id'])
    held = [r[0] for r in conn.execute("SELECT resource FROM execution_permits WHERE state='held'")]
    assert bool(row['reconciliation_required']) is entry and held == (['account:jobs.test'] if entry else [])
    assert S.get_task(conn, attempt['task_id'])['state'] == ('reconciliation_required' if entry else 'failed')
    assert conn.execute('SELECT COUNT(*) FROM applications').fetchone()[0] == 0
    assert conn.execute('SELECT accepted_manifest_ref FROM execution_tasks').fetchone()[0] is None


def test_an_unpublished_success_left_by_a_finished_execution_can_still_be_reconciled(world):  # noqa: F811
    value = accepted(world)
    S.request_group_stop(value.conn, value.scope.group_id, 1)
    S.confirm_group_stopped(value.conn, value.scope.group_id, 1, 'runtime:publication')
    value.supervisor._release_published(value.conn, value.scope.attempt_id)          # an older coordinator released first
    with pytest.raises(S.Conflict):
        S.reconcile_attempt(value.conn, value.scope.attempt_id, value.scope.token, safe_to_retry=True, note='too early')
    S.set_observed_state(value.conn, value.scope.execution_id, 'completed')
    assert S.opening_hold(value.conn, value.scope.job_id)['attempt_id'] == value.scope.attempt_id
    S.reconcile_attempt(value.conn, value.scope.attempt_id, value.scope.token, safe_to_retry=True, note='read back: nothing exists')
    assert S.opening_hold(value.conn, value.scope.job_id) is None and S.unpublished_applications(value.conn) == []


@pytest.mark.parametrize('folder', ['saved-artifacts', 'nested/outputs'])
def test_a_real_publication_under_a_configured_output_root_is_recognised(world, tmp_path, folder):  # noqa: F811
    value = accepted(world)
    custom = tmp_path / folder
    custom.mkdir(parents=True)
    settings = value.settings.model_copy(update={'outputs_dir': custom})
    scope = replace(value.scope, canonical_outputs=custom)
    S.request_group_stop(value.conn, scope.group_id, 1)
    S.confirm_group_stopped(value.conn, scope.group_id, 1, 'runtime:publication')
    assert S.opening_hold(value.conn, scope.job_id)
    assert publication.finalize(value.conn, scope, value.published, settings)['finalized']
    assert (custom / 'publication-employer/REQ-1').is_symlink()
    task = S.get_task(value.conn, scope.task_id)
    assert S.canonical_commit(value.conn, scope.job_id, scope.attempt_id, scope.token, task['accepted_manifest_sha256'])
    assert S.unpublished_applications(value.conn) == [] and S.opening_hold(value.conn, scope.job_id) is None
    with value.conn:
        value.conn.execute("UPDATE applications SET job_dir=job_dir || '-else'")
    assert S.opening_hold(value.conn, scope.job_id)
