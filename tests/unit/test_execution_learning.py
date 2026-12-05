"""Actual SQLite/immutable-receipt learning promotion and conflict regressions."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import threading
from types import SimpleNamespace
from uuid import uuid4

import pytest
import yaml

from jobagent.config import Settings, get_settings
from jobagent.execution import artifacts as A, context as C, learning as L, store as S
from jobagent.execution.group import write_private
from jobagent.tools import learned, queue_ingest


DAY = '2026-12-05'
SHA = 'f' * 64


def arguments(question='Have you worked with Python?', answer='Yes', **values):
    return dict(question=question, options=['Yes', 'No'], answer=answer,
                company='Learning Employer', portal='careers.example.test', rule='', policy_context='') | values


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Create distinct accepted owners sharing one genuine canonical data root."""
    monkeypatch.delenv(C.ENVIRONMENT, raising=False)
    settings = Settings(_env_file=None, state_dir=tmp_path / 'state', data_dir=tmp_path / 'data', outputs_dir=tmp_path / 'outputs')
    for name in ('state', 'data', 'outputs'):
        folder = getattr(settings, name + '_dir')
        folder.mkdir()
        monkeypatch.setenv(name.upper() + '_DIR', str(folder))
    get_settings.cache_clear()
    conn = queue_ingest.connect(settings)
    S.ensure_schema(conn)
    with conn:
        conn.execute("INSERT INTO companies(id,company,company_key) VALUES(1,'Learning Employer','learning employer')")
    def make(*, validation=False):
        token = uuid4().hex
        with conn:
            jid = conn.execute("INSERT INTO jobs(url,company,company_id,job_id,status) VALUES(?,'Learning Employer',1,?,'queued')",
                               ('https://careers.example.test/jobs/' + token, token)).lastrowid
        run = S.create_execution(conn, str(uuid4()), {'mode': 'multi-container', 'scope': {'job_ids': [jid]}})
        task = S.add_task(conn, run['id'], 'full', job_id=jid, input_fingerprint=SHA)
        group = S.reserve_group(conn, run['id'], 'learning-' + token, 4096)
        S.confirm_group_running(conn, group['id'], 1, 'runtime:' + token)
        attempt = S.claim_task(conn, run['id'], 'learning-worker', group_id=group['id'])
        S.start_attempt(conn, attempt['id'], attempt['token'], 'runtime:' + token)
        runtime = settings.state_dir / 'runtime' / attempt['id']
        runtime.mkdir(parents=True)
        scope = C.Scope(run['id'], task['id'], attempt['id'], attempt['token'], group['id'], 1, 'full',
                        settings.state_dir, runtime, settings.state_dir / 'snapshots' / run['id'], settings.outputs_dir, jid, None)
        snapshot = A.snapshot_inputs(scope.snapshot_root, {'data': settings.data_dir}, trusted_roots=[tmp_path])
        A.prepare_attempt(scope, scope.snapshot_root)
        record = {'version': 1, 'request': run['request'], 'validation': validation,
                  'canonical_data_root': str(settings.data_dir), 'snapshot_fingerprint': snapshot['fingerprint']}
        record_path = settings.state_dir / 'executions' / run['id'] / 'execution.json'
        write_private(record_path, record)
        return SimpleNamespace(conn=conn, settings=settings, scope=scope, runtime_identity='runtime:' + token,
                               record=record, record_path=record_path)
    try:
        yield make
    finally:
        conn.close()
        get_settings.cache_clear()


def append(value, args=None):
    return L.record_event(value.scope, args or arguments(), learned_on=DAY)


def accept(value):
    receipt = A.build_receipt(value.scope, input_fingerprint=SHA)
    S.finish_attempt(value.conn, value.scope.attempt_id, value.scope.token, outcome='succeeded',
                     receipt_ref=receipt['path'], receipt_sha256=receipt['sha256'])
    S.acknowledge_stopped(value.conn, value.scope.attempt_id, value.scope.token, value.runtime_identity)
    value.published = A.publish_receipt(value.conn, value.scope, receipt['path'], expected_fingerprint=SHA,
                                       publish_root=value.settings.state_dir / 'versions')
    S.accept_manifest(value.conn, value.scope.attempt_id, value.scope.token, value.published['path'], value.published['sha256'])
    return value


def promote(value, conn=None):
    return L.publish_learning(conn or value.conn, value.scope, value.published, value.settings)


def canonical(value):
    return learned.load(value.settings.data_dir)


def test_managed_add_records_exact_delta_after_private_write_without_touching_canonical(world, monkeypatch):
    value = world()
    private = Settings(_env_file=None, data_dir=value.scope.private_data, state_dir=value.scope.private_state)
    monkeypatch.setattr(learned, 'get_settings', lambda: private)
    monkeypatch.setattr(C, 'current', lambda: value.scope)
    item = learned.add(**arguments(policy_context='Candidate-selected source'))
    event_path = value.scope.private_outputs / Path(L.EVENT_FILE).name
    event = json.loads(event_path.read_text())
    assert event['arguments'] == arguments(policy_context='Candidate-selected source')
    assert event['identity']['attempt_id'] == value.scope.attempt_id
    assert learned.load() == [item] and canonical(value) == []
    monkeypatch.setattr(C, 'current', lambda: None)
    accept(value)
    assert promote(value)['promoted'] == 1
    assert canonical(value) == [item]


def test_failed_private_write_never_creates_promotion_event(world, monkeypatch):
    value = world()
    monkeypatch.setattr(C, 'current', lambda: value.scope)
    monkeypatch.setattr(learned, 'get_settings', lambda: SimpleNamespace(data_dir=value.scope.private_data))
    def fail(entries):
        raise OSError('fixture disk failure')
    monkeypatch.setattr(learned, '_write', fail)
    with pytest.raises(OSError, match='disk failure'):
        learned.add(**arguments())
    assert not (value.scope.private_outputs / Path(L.EVENT_FILE).name).exists()


def test_application_only_qualification_answer_is_never_persisted_or_emitted(world, monkeypatch):
    value = world()
    monkeypatch.setattr(C, 'current', lambda: value.scope)
    item = learned.add(**arguments(question='Do you meet all basic qualifications?'))
    assert item['stored'] is False
    assert not (value.scope.private_outputs / Path(L.EVENT_FILE).name).exists()


def test_validation_answers_are_audited_but_never_promoted(world):
    value = world(validation=True)
    append(value)
    accept(value)
    assert promote(value) == {'promoted': 0, 'already_present': 0, 'conflicts': 0, 'skipped_validation': 1}
    assert canonical(value) == []
    assert promote(value)['skipped_validation'] == 1
    assert value.conn.execute("SELECT COUNT(*) FROM kv WHERE key LIKE 'execution_learning_receipt:%'").fetchone()[0] == 1


def test_production_exact_answer_and_rule_deltas_share_original_add_semantics(world):
    value = world()
    entries = [arguments(policy_context='Source policy'), arguments(question='Travel preference?', answer='', rule='Use the travel bound in the posting')]
    expected = []
    for args in entries:
        append(value, args)
        expected, _ = learned.apply_event(expected, args, learned_on=DAY)
    accept(value)
    assert promote(value)['promoted'] == 2
    assert canonical(value) == expected
    before = learned.path(value.settings.data_dir).read_bytes()
    assert promote(value)['promoted'] == 2
    assert learned.path(value.settings.data_dir).read_bytes() == before
    assert value.conn.execute("SELECT COUNT(*) FROM kv WHERE key LIKE 'execution_learning_event:%'").fetchone()[0] == 2


def test_post_snapshot_same_key_edit_is_preserved_while_unrelated_answer_merges(world):
    value = world()
    append(value)
    append(value, arguments(question='Willing to travel?', answer='No'))
    _, edited = learned.apply_event([], arguments(answer='No'), learned_on=DAY)
    learned._write([edited], data_root=value.settings.data_dir, state_root=value.settings.state_dir)
    accept(value)
    result = promote(value)
    assert result['conflicts'] == 1 and result['promoted'] == 1
    assert {entry['question']: entry['answer'] for entry in canonical(value)} == {
        'Have you worked with Python?': 'No', 'Willing to travel?': 'No'}


def test_two_simultaneous_distinct_receipts_do_not_lose_each_others_entries(world):
    first, second = world(), world()
    append(first, arguments(question='First independent question'))
    append(second, arguments(question='Second independent question'))
    accept(first); accept(second)
    barrier = threading.Barrier(2)
    def run(value):
        connection = value.scope.connect(validate=False)
        try:
            barrier.wait(timeout=5)
            return promote(value, connection)
        finally:
            connection.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, (first, second)))
    assert [result['promoted'] for result in results] == [1, 1]
    assert {entry['question'] for entry in canonical(first)} == {'First independent question', 'Second independent question'}


def test_marker_failure_after_yaml_write_repairs_without_duplicate_or_reversion(world):
    value = world()
    append(value, arguments(answer='No'))
    append(value, arguments(answer='Yes'))
    accept(value)
    value.conn.execute("CREATE TRIGGER fail_learning_marker BEFORE INSERT ON kv WHEN NEW.key LIKE 'execution_learning_event:%' BEGIN SELECT RAISE(ABORT,'fixture marker failure'); END")
    value.conn.commit()
    with pytest.raises(Exception, match='fixture marker failure'):
        promote(value)
    assert canonical(value)[0]['answer'] == 'Yes'
    value.conn.execute('DROP TRIGGER fail_learning_marker'); value.conn.commit()
    result = promote(value)
    assert result['already_present'] == 2 and result['conflicts'] == 0
    assert len(canonical(value)) == 1 and canonical(value)[0]['answer'] == 'Yes'


@pytest.mark.parametrize('change', ['manifest_bytes', 'event_bytes', 'validation_missing', 'destination_changed', 'snapshot_bytes'])
def test_untrusted_or_changed_publication_never_promotes(world, change):
    value = world()
    # Ensure snapshot tampering has a baseline file to change.
    if change == 'snapshot_bytes':
        value.scope.private_data.joinpath('unused').write_text('not canonical')
    append(value)
    accept(value)
    if change == 'manifest_bytes':
        Path(value.published['path']).chmod(0o600)
        Path(value.published['path']).write_text('{}')
    elif change == 'event_bytes':
        path = Path(value.published['root']) / L.EVENT_FILE
        path.chmod(0o600); path.write_text('{}\n')
    elif change == 'validation_missing':
        value.record.pop('validation')
        write_private(value.record_path, value.record)
    elif change == 'destination_changed':
        value.record['canonical_data_root'] = str(value.scope.private_data)
        write_private(value.record_path, value.record)
    else:
        path = value.scope.snapshot_root / 'snapshot.json'
        path.chmod(0o600); path.write_text('{}')
    with pytest.raises((L.LearningError, A.ArtifactError)):
        promote(value)
    assert canonical(value) == []


def test_unaccepted_attempt_cannot_promote_even_a_valid_stopped_receipt(world):
    value = world()
    append(value)
    receipt = A.build_receipt(value.scope, input_fingerprint=SHA)
    S.finish_attempt(value.conn, value.scope.attempt_id, value.scope.token, outcome='succeeded', receipt_ref=receipt['path'], receipt_sha256=receipt['sha256'])
    S.acknowledge_stopped(value.conn, value.scope.attempt_id, value.scope.token, value.runtime_identity)
    value.published = A.publish_receipt(value.conn, value.scope, receipt['path'], expected_fingerprint=SHA, publish_root=value.settings.state_dir / 'versions')
    with pytest.raises(L.LearningError, match='accepted'):
        promote(value)
    assert canonical(value) == []


@pytest.mark.parametrize('args', [arguments(question='Portal password', answer='hidden'), arguments(answer='obl_' + 'a' * 50)])
def test_authentication_secrets_cannot_enter_event_output(world, args):
    value = world()
    with pytest.raises(L.LearningError, match='secrets'):
        append(value, args)
    assert not (value.scope.private_outputs / Path(L.EVENT_FILE).name).exists()


@pytest.mark.parametrize('values', [
    {'question': 'OTP', 'answer': '123456'},
    {'question': 'Enter the 6-digit code sent to your email', 'answer': '123456'},
    {'question': 'Security code', 'answer': '123456'},
    {'question': 'Select account', 'options': ['Personal', 'sk-' + 'a' * 24]},
    {'question': 'Select account', 'options': ['Bearer fixture-secret-token', 'Personal']},
])
def test_authentication_add_returns_without_writing_yaml_events_or_raising(world, monkeypatch, values):
    value = world()
    monkeypatch.setattr(C, 'current', lambda: value.scope)
    monkeypatch.setattr(learned, 'get_settings', lambda: SimpleNamespace(data_dir=value.scope.private_data))
    item = learned.add(**arguments(**values))
    assert item == {'question': arguments(**values)['question'], 'scope': 'authentication', 'stored': False}
    assert not (value.scope.private_data / 'learned.yaml').exists()
    assert not (value.scope.private_outputs / Path(L.EVENT_FILE).name).exists()
    assert canonical(value) == []


@pytest.mark.parametrize('question,answer', [
    ('Do you currently hold F-1 OPT?', 'Yes'),
    ('Do you require sponsorship?', 'Yes'),
    ('How many months of experience do you have?', '6'),
    ('Desired salary', '123456'),
    ('Postal code', '123456'),
])
def test_ordinary_opt_sponsorship_and_numeric_answers_remain_learnable(world, question, answer):
    value = world()
    append(value, arguments(question=question, answer=answer))
    accept(value)
    assert promote(value)['promoted'] == 1
    assert canonical(value)[0]['answer'] == answer
