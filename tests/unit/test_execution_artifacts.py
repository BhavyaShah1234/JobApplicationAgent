"""Actual canonical SQLite and filesystem fencing of immutable phase artifacts."""

from dataclasses import replace
import json
import os
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from uuid import uuid4

import pytest

from jobagent.execution import artifacts as A, context as C, store as S


@pytest.fixture
def world(tmp_path, monkeypatch):
    from jobagent.config import get_settings
    from jobagent.tools import queue_ingest
    for name in ('state', 'data', 'outputs'):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(name.upper() + '_DIR', str(tmp_path / name))
    monkeypatch.delenv(C.ENVIRONMENT, raising=False)
    get_settings.cache_clear()
    state = tmp_path / 'state'
    conn = queue_ingest.connect(SimpleNamespace(state_dir=state))
    conn.executescript("""INSERT INTO companies(id,company,company_key) VALUES(1,'Acme','acme');
        INSERT INTO jobs(id,url,company,company_id,status) VALUES
        (1,'https://jobs.test/acme/1','Acme',1,'queued');""")
    S.ensure_schema(conn)
    run = S.create_execution(conn, str(uuid4()), {'scope': {'job_ids': [1]}})
    task = S.add_task(conn, run['id'], 'prepare', job_id=1)
    group = S.reserve_group(conn, run['id'], 'group-1', 2048)
    S.confirm_group_running(conn, group['id'], 1, 'test-runtime')
    attempt = S.claim_task(conn, run['id'], 'one', group_id=group['id'])
    S.start_attempt(conn, attempt['id'], attempt['token'], 'test-runtime')
    runtime = state / 'runtime' / attempt['id']
    runtime.mkdir(parents=True)
    snapshot = state / 'snapshots' / run['id']
    scope = C.Scope(run['id'], task['id'], attempt['id'], attempt['token'], group['id'],
                    1, 'prepare', state, runtime, snapshot, tmp_path / 'outputs', 1, None)
    source = tmp_path / 'inputs'
    (source / 'data' / 'templates').mkdir(parents=True)
    (source / 'config').mkdir()
    (source / 'data' / 'applicant.yaml').write_text('name: Test Applicant\n')
    (source / 'data' / 'templates' / 'resume.tex').write_text('TEMPLATE')
    (source / 'config' / 'models.yaml').write_text('model: fixture\n')
    (source / 'asu_contacts.csv').write_text('company,name\nAcme,Person\n')
    A.snapshot_inputs(snapshot, {'data': source / 'data', 'config': source / 'config',
                                'contacts/asu_contacts.csv': source / 'asu_contacts.csv'}, trusted_roots=[source])
    try:
        yield scope, conn, source
    finally:
        conn.close()
        get_settings.cache_clear()


def overlay(world):
    scope, _, _ = world
    A.prepare_attempt(scope, scope.snapshot_root)
    target = scope.private_outputs / 'acme' / '1'
    target.mkdir(parents=True)
    (target / 'jd.json').write_text('{"title":"Engineer"}')
    return scope


def receipt(world, *, paths=None):
    scope = overlay(world)
    return A.build_receipt(scope, paths=paths, input_fingerprint='a' * 64)


def stopped(world, result):
    scope, conn, _ = world
    S.finish_attempt(conn, scope.attempt_id, scope.token, outcome='succeeded',
                     receipt_ref=result['path'], receipt_sha256=result['sha256'])
    S.acknowledge_stopped(conn, scope.attempt_id, scope.token, 'test-runtime')


def publish(world, result):
    scope, conn, _ = world
    return A.publish_receipt(conn, scope, result['path'], expected_fingerprint='a' * 64,
                             publish_root=scope.state_root / 'published')


def test_frozen_input_private_copy_preserves_template_contacts_and_mutability(world):
    scope, _, source = world
    A.prepare_attempt(scope, scope.snapshot_root)
    copied = scope.private_data / 'templates/resume.tex'
    assert copied.read_text() == 'TEMPLATE'
    assert (scope.runtime_root / 'contacts/asu_contacts.csv').read_text().startswith('company')
    assert os.stat(copied).st_ino != os.stat(scope.snapshot_root / 'data/templates/resume.tex').st_ino
    copied.write_text('EDITED')
    assert (scope.snapshot_root / 'data/templates/resume.tex').read_text() == 'TEMPLATE'
    assert (source / 'data/templates/resume.tex').read_text() == 'TEMPLATE'
    assert os.stat(copied).st_mode & 0o077 == 0
    assert os.stat(scope.snapshot_root).st_mode & 0o222 == 0
    with pytest.raises(A.ArtifactError, match='already exists'):
        A.prepare_attempt(scope, scope.snapshot_root)
    assert copied.read_text() == 'EDITED'


def test_input_exclusions_and_nested_symlinks_never_copy_runtime_secrets(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    for name in ('.env', 'jobs.sqlite', 'jobs.sqlite-wal', 'vault.enc', 'secret.key', 'token.json'):
        (source / name).write_text('SECRET')
    (source / 'ok.txt').write_text('safe')
    (source / 'link').symlink_to(source / 'ok.txt')
    (source / 'linked-dir').symlink_to(source, target_is_directory=True)
    result = A.snapshot_inputs(tmp_path / 'snapshot', {'data': source}, trusted_roots=[source])
    assert [item['path'] for item in result['files']] == ['data/ok.txt']
    assert not (tmp_path / 'snapshot/data/jobs.sqlite').exists()


@pytest.mark.parametrize('label', ['../escape', '/absolute', 'state/jobs.sqlite', 'state/browser', 'outputs', '.env'])
def test_invalid_input_roots_are_rejected(tmp_path, label):
    source = tmp_path / 'safe.txt'
    source.write_text('safe')
    with pytest.raises(A.ArtifactError):
        A.snapshot_inputs(tmp_path / 'snapshot', {label: source}, trusted_roots=[tmp_path])


def test_outside_trusted_source_and_credential_fields_are_rejected(tmp_path):
    trusted = tmp_path / 'trusted'
    trusted.mkdir()
    secret = tmp_path / 'profile.yaml'
    secret.write_text('nested:\n  api_key: credential\n')
    with pytest.raises(A.ArtifactError, match='outside'):
        A.snapshot_inputs(tmp_path / 'out', {'data/profile.yaml': secret}, trusted_roots=[trusted])
    with pytest.raises(A.ArtifactError, match='credential'):
        A.snapshot_inputs(tmp_path / 'out', {'data/profile.yaml': secret}, trusted_roots=[tmp_path])
    secret.write_text('api_key: env:VOYAGER_API_KEY\n')
    assert A.snapshot_inputs(tmp_path / 'out', {'data/profile.yaml': secret}, trusted_roots=[tmp_path])


def test_snapshot_detects_source_inventory_added_during_copy(tmp_path, monkeypatch):
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'one.txt').write_text('one')
    original = A._file
    def copy(root, relative, destination=None, **kwargs):
        value = original(root, relative, destination, **kwargs)
        if destination is not None:
            (source / 'late.txt').write_text('late')
        return value
    monkeypatch.setattr(A, '_file', copy)
    with pytest.raises(A.ArtifactError, match='inventory changed'):
        A.snapshot_inputs(tmp_path / 'snapshot', {'data': source}, trusted_roots=[source])
    assert not (tmp_path / 'snapshot').exists()


def test_receipt_rejects_tampering_symlinks_and_stale_context(world):
    scope, _, _ = world
    result = receipt(world)
    assert A.validate_receipt(scope, result['path'], expected_fingerprint='a' * 64)
    target = scope.private_outputs / 'acme/1/jd.json'
    target.write_text('{"changed":true}')
    with pytest.raises(A.ArtifactError, match='bytes'):
        A.validate_receipt(scope, result['path'], expected_fingerprint='a' * 64)
    target.unlink()
    target.symlink_to(scope.snapshot_root / 'data/applicant.yaml')
    with pytest.raises(A.ArtifactError):
        A.validate_receipt(scope, result['path'], expected_fingerprint='a' * 64)
    with pytest.raises(C.ManagedContextError):
        A.build_receipt(replace(scope, token=scope.token + 1), input_fingerprint='a' * 64)


@pytest.mark.parametrize('path', ['../outside', 'state/jobs.sqlite', 'data/applicant.yaml', 'state/browser/profile', 'outputs/.env'])
def test_receipt_publication_allowlist_rejects_sensitive_paths(world, path):
    scope = overlay(world)
    with pytest.raises(A.ArtifactError):
        A.build_receipt(scope, paths=[path], input_fingerprint='a' * 64)


def test_publish_requires_stopped_owner_preserves_existing_version_and_no_job_writes(world):
    scope, conn, _ = world
    before = tuple(conn.execute('SELECT * FROM jobs WHERE id=1').fetchone())
    result = receipt(world)
    with pytest.raises(A.ArtifactError, match='stopped'):
        publish(world, result)
    stopped(world, result)
    published = publish(world, result)
    assert (Path(published['root']) / 'outputs/acme/1/jd.json').read_text() == '{"title":"Engineer"}'
    assert publish(world, result) == published
    assert tuple(conn.execute('SELECT * FROM jobs WHERE id=1').fetchone()) == before
    assert conn.execute('SELECT COUNT(*) FROM applications').fetchone()[0] == 0
    assert conn.execute('SELECT state FROM execution_tasks WHERE id=?', (scope.task_id,)).fetchone()[0] == 'awaiting_acceptance'
    assert os.stat(published['root']).st_mode & 0o222 == 0
    S.accept_manifest(conn, scope.attempt_id, scope.token, published['path'], published['sha256'])
    assert Path(published['path']).exists()


def test_publication_rechecks_owner_after_copy_before_atomic_visibility(world, monkeypatch):
    scope, conn, _ = world
    result = receipt(world)
    stopped(world, result)
    original = A._file
    changed = False
    def copy(root, relative, destination=None, **kwargs):
        nonlocal changed
        value = original(root, relative, destination, **kwargs)
        if destination is not None and not changed:
            changed = True
            conn.execute("UPDATE companies SET status='removed' WHERE id=1")
            conn.commit()
        return value
    monkeypatch.setattr(A, '_file', copy)
    with pytest.raises(A.ArtifactError, match='removal'):
        publish(world, result)
    assert not list((scope.state_root / 'published').glob('*-t*'))


def test_replaced_token_or_other_database_cannot_publish(world):
    scope, conn, _ = world
    result = receipt(world)
    stopped(world, result)
    conn.execute('UPDATE execution_tasks SET token=token+1 WHERE id=?', (scope.task_id,))
    conn.commit()
    with pytest.raises(S.Conflict):
        publish(world, result)
    other = sqlite3.connect(':memory:')
    with pytest.raises(A.ArtifactError, match='canonical'):
        A.publish_receipt(other, scope, result['path'], expected_fingerprint='a' * 64,
                          publish_root=scope.state_root / 'published')
    other.close()


def test_cache_continuity_is_copied_from_accepted_dependency_only(world):
    scope, conn, _ = world
    overlay(world)
    cached = scope.private_state / 'companies/acme/research.json'
    cached.parent.mkdir(parents=True)
    cached.write_text('{"mission":"source-grounded"}')
    result = A.build_receipt(scope, paths=['outputs/acme/1/jd.json', 'state/companies/acme/research.json'],
                             input_fingerprint='a' * 64)
    stopped(world, result)
    published = publish(world, result)
    S.accept_manifest(conn, scope.attempt_id, scope.token, published['path'], published['sha256'])
    task = S.add_task(conn, scope.execution_id, 'documents', job_id=1, depends_on=[scope.task_id])
    attempt = S.claim_task(conn, scope.execution_id, 'two', group_id=scope.group_id)
    S.start_attempt(conn, attempt['id'], attempt['token'], 'test-runtime')
    runtime = scope.state_root / 'runtime' / attempt['id']
    runtime.mkdir()
    downstream = replace(scope, kind='documents', task_id=task['id'], attempt_id=attempt['id'],
                         token=attempt['token'], runtime_root=runtime)
    A.prepare_attempt(downstream, scope.snapshot_root, accepted_inputs=[published['path']])
    inherited = downstream.private_state / 'companies/acme/research.json'
    assert inherited.read_text() == cached.read_text()
    inherited.write_text('{"private":"edit"}')
    assert 'source-grounded' in (Path(published['root']) / 'state/companies/acme/research.json').read_text()
    assert (downstream.private_outputs / 'acme/1/jd.json').exists()


def test_manifest_identity_fingerprint_and_bounds_are_checked(world, monkeypatch):
    scope, _, _ = world
    result = receipt(world)
    path = Path(result['path'])
    value = json.loads(path.read_text())
    value['identity']['job_id'] = 2
    path.write_text(json.dumps(value))
    with pytest.raises(A.ArtifactError, match='identity'):
        A.validate_receipt(scope, path, expected_fingerprint='a' * 64)
    with pytest.raises(A.ArtifactError, match='SHA-256'):
        A.validate_receipt(scope, path, expected_fingerprint='bad')
    monkeypatch.setattr(A, 'MAX_MANIFEST_BYTES', 10)
    with pytest.raises(A.ArtifactError, match='budget'):
        A.validate_receipt(scope, path, expected_fingerprint='a' * 64)


def test_fifo_output_is_rejected_before_a_blocking_read(world):
    scope = overlay(world)
    os.mkfifo(scope.private_outputs / 'named-pipe', 0o600)
    with pytest.raises(A.ArtifactError, match='regular'):
        A.build_receipt(scope, input_fingerprint='a' * 64)
