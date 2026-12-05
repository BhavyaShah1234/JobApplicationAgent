"""Real SQLite/immutable filesystem publication, including crash recovery."""

from dataclasses import replace
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from jobagent.config import Settings, get_settings
from jobagent.execution import artifacts, context, publication, store
from jobagent.tools import queue_ingest


SHA = 'c' * 64
TEMPLATE = 'Frozen publication test template'


@pytest.fixture
def world(tmp_path, monkeypatch):
    connections = []
    monkeypatch.delenv(context.ENVIRONMENT, raising=False)
    def make(*, through='apply', kind='full', mutate=None):
        root = tmp_path / str(uuid4())
        settings = Settings(state_dir=root / 'state', data_dir=root / 'data', outputs_dir=root / 'outputs')
        for name in ('state', 'data', 'outputs'):
            getattr(settings, name + '_dir').mkdir(parents=True)
            monkeypatch.setenv(name.upper() + '_DIR', str(getattr(settings, name + '_dir')))
        get_settings.cache_clear()
        (settings.data_dir / 'templates').mkdir()
        (settings.data_dir / 'templates/resume.tex').write_text(TEMPLATE)
        conn = queue_ingest.connect(settings)
        connections.append(conn)
        queue_ingest.add(conn, ['Publication Employer'])
        cid = conn.execute('SELECT id FROM companies').fetchone()[0]
        with conn:
            jid = conn.execute("INSERT INTO jobs(url,company,company_id,job_id,title,status) VALUES(?,?,?,?,?,'queued')",
                ('https://careers.example.test/posting/REQ-1', 'Publication Employer', cid, 'REQ-1', 'Software Engineer')).lastrowid
        store.ensure_schema(conn)
        run = store.create_execution(conn, str(uuid4()), {'mode': 'multi-container', 'scope': {'job_ids': [jid]}, 'through': through})
        task = store.add_task(conn, run['id'], kind, job_id=jid, input_fingerprint=SHA)
        group = store.reserve_group(conn, run['id'], 'publication-group', 4096)
        store.confirm_group_running(conn, group['id'], 1, 'runtime:publication')
        attempt = store.claim_task(conn, run['id'], 'publication-worker', group_id=group['id'])
        store.start_attempt(conn, attempt['id'], attempt['token'], 'runtime:publication')
        runtime = settings.state_dir / 'runtime' / attempt['id']
        runtime.mkdir(parents=True)
        scope = context.Scope(run['id'], task['id'], attempt['id'], attempt['token'], group['id'], 1, kind,
            settings.state_dir, runtime, settings.state_dir / 'snapshots' / run['id'], settings.outputs_dir, jid, None)
        artifacts.snapshot_inputs(scope.snapshot_root, {'data': settings.data_dir}, trusted_roots=[root])
        artifacts.prepare_attempt(scope, scope.snapshot_root)
        directory = scope.private_outputs / 'publication-employer/REQ-1'
        directory.mkdir(parents=True)
        jd = {'source_url': 'https://careers.example.test/posting/REQ-1', 'company': 'Publication Employer',
              'title': 'Software Engineer', 'portal': 'fixture'}
        (directory / 'jd.json').write_text(json.dumps(jd))
        for name in ('resume.pdf', 'cover_letter.pdf'):
            (directory / name).write_bytes(b'%PDF-1.4\n% Immutable byte identity fixture\n%%EOF\n')
        documents = {'version': 1, 'status': 'complete', 'valid': True, 'ready': True,
            'resume': {'sha256': hashlib.sha256((directory / 'resume.pdf').read_bytes()).hexdigest(),
                       'template_sha256': hashlib.sha256(TEMPLATE.encode()).hexdigest()},
            'cover_letter': {'sha256': hashlib.sha256((directory / 'cover_letter.pdf').read_bytes()).hexdigest()},
            'ats': {'status': 'met'}, 'blockers': [], 'warnings': [], 'estimates': []}
        (directory / 'documents.json').write_text(json.dumps(documents))
        application = {'state': 'review', 'ready_to_submit': True, 'extraction_complete': True, 'blockers': [],
            'fields': [{'required': True, 'verified': True, 'outcome': 'verified', 'label': 'Name', 'page': 1}],
            'pages': [{'page': 1, 'extraction': {'complete': True, 'problems': []}}]}
        if through == 'apply' and kind == 'full':
            (directory / 'application').mkdir()
            (directory / 'application/application.json').write_text(json.dumps(application))
        result = {'version': 1, 'kind': kind, 'task_id': task['id'], 'attempt_id': attempt['id'], 'code': 0,
                  'state': 'review' if through == 'apply' and kind == 'full' else 'tailored' if through == 'tailor' else 'prepared',
                  'job_dir': 'publication-employer/REQ-1'}
        (scope.private_outputs / 'execution-phase-result.json').write_text(json.dumps(result))
        record = {'job_dir': str(directory), 'jd': jd,
                  'fields': {'state': 'filled', 'filled_at': datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}}
        if through == 'apply' and kind == 'full':
            (scope.private_outputs / 'execution-application-record.json').write_text(json.dumps(record))
        value = SimpleNamespace(scope=scope, conn=conn, settings=settings, directory=directory,
                                result=result, application=application, record=record, jd=jd)
        if mutate:
            mutate(value)
        receipt = artifacts.build_receipt(scope, input_fingerprint=SHA)
        store.finish_attempt(conn, scope.attempt_id, scope.token, outcome='succeeded', receipt_ref=receipt['path'], receipt_sha256=receipt['sha256'])
        store.acknowledge_stopped(conn, scope.attempt_id, scope.token, 'runtime:publication')
        value.published = artifacts.publish_receipt(conn, scope, receipt['path'], expected_fingerprint=SHA, publish_root=settings.state_dir / 'versions')
        store.accept_manifest(conn, scope.attempt_id, scope.token, value.published['path'], value.published['sha256'])
        value.target = settings.outputs_dir / 'publication-employer/REQ-1'
        return value
    try:
        yield make
    finally:
        for conn in connections:
            conn.close()
        get_settings.cache_clear()


def finalize(value):
    return publication.finalize(value.conn, value.scope, value.published, value.settings)


def test_exposure_precedes_filled_commit_and_retry_does_not_rewrite_history(world):
    value = world()
    result = finalize(value)
    assert result['finalized'] and value.target.is_symlink()
    assert not os.readlink(value.target).startswith('/'), 'Canonical pointer should survive matching host/container mounts'
    app = dict(value.conn.execute('SELECT * FROM applications').fetchone())
    assert app['job_id'] == value.scope.job_id and app['state'] == 'filled'
    assert app['job_dir'] == 'outputs/publication-employer/REQ-1'
    assert finalize(value)['idempotent'] is True
    assert dict(value.conn.execute('SELECT * FROM applications').fetchone()) == app
    assert value.conn.execute('SELECT COUNT(*) FROM submission_attempts').fetchone()[0] == 0


def test_existing_nonempty_directory_is_atomically_exchanged_and_archived(world):
    value = world()
    value.target.mkdir(parents=True)
    (value.target / 'old-owner-file.txt').write_text('Keep this historical artifact')
    finalize(value)
    assert value.target.is_symlink()
    old = list((value.settings.outputs_dir / '.execution-history').iterdir())
    assert len(old) == 1 and old[0].is_dir() and not old[0].is_symlink()
    assert (old[0] / 'old-owner-file.txt').read_text() == 'Keep this historical artifact'


def test_old_version_symlink_is_preserved_in_history(world):
    value = world()
    old = value.settings.state_dir / 'old-version'
    old.mkdir()
    (old / 'original.txt').write_text('Prior accepted bytes')
    value.target.parent.mkdir(parents=True)
    value.target.symlink_to(os.path.relpath(old, value.target.parent), target_is_directory=True)
    finalize(value)
    retained = list((value.settings.outputs_dir / '.execution-history').iterdir())
    assert len(retained) == 1 and retained[0].resolve() == old
    assert (retained[0] / 'original.txt').read_text() == 'Prior accepted bytes'


def test_crash_after_pointer_before_database_commit_is_replayed(world, monkeypatch):
    value = world()
    commit = publication._commit
    monkeypatch.setattr(publication, '_commit', lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError('Injected stop before DB commit')))
    with pytest.raises(RuntimeError):
        finalize(value)
    assert value.target.is_symlink()
    assert value.conn.execute('SELECT COUNT(*) FROM applications').fetchone()[0] == 0
    intents = list((value.settings.state_dir / 'executions/publications').glob('*.json'))
    assert len(intents) == 1 and json.loads(intents[0].read_text())['status'] == 'pending'
    monkeypatch.setattr(publication, '_commit', commit)
    assert finalize(value)['finalized']
    assert value.conn.execute('SELECT COUNT(*) FROM applications').fetchone()[0] == 1
    assert json.loads(intents[0].read_text())['status'] == 'complete'


def test_crash_between_directory_exchange_and_archiving_preserves_original(world, monkeypatch):
    value = world()
    value.target.mkdir(parents=True)
    (value.target / 'original.txt').write_text('Original folder must survive')
    move = publication._move_history
    monkeypatch.setattr(publication, '_move_history', lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError('Injected archive interruption')))
    with pytest.raises(RuntimeError):
        finalize(value)
    assert value.target.is_symlink()
    assert value.conn.execute('SELECT COUNT(*) FROM applications').fetchone()[0] == 0
    monkeypatch.setattr(publication, '_move_history', move)
    finalize(value)
    archived = next((value.settings.outputs_dir / '.execution-history').iterdir())
    assert (archived / 'original.txt').read_text() == 'Original folder must survive'


@pytest.mark.parametrize('state', ['filled', 'approved', 'submission_in_progress', 'submission_unknown', 'submitted', 'confirmed'])
def test_protected_application_under_another_folder_key_is_untouched(world, state):
    value = world()
    with value.conn:
        value.conn.execute("INSERT INTO applications(job_id,job_dir,company,state) VALUES(?,?,?,?)",
            (value.scope.job_id, 'outputs/old-alias/REQ-1', 'Publication Employer', state))
    before = dict(value.conn.execute('SELECT * FROM applications').fetchone())
    with pytest.raises(publication.PublicationError, match='[Pp]rotected'):
        finalize(value)
    assert not value.target.exists() and not value.target.is_symlink()
    assert dict(value.conn.execute('SELECT * FROM applications').fetchone()) == before


@pytest.mark.parametrize('change', ['not_ready', 'required_unverified', 'coverage', 'submitted', 'bad_fields', 'bad_docs', 'wrong_job'])
def test_invalid_native_evidence_never_exposes_a_pointer_or_filled_row(world, change):
    def mutate(value):
        if change == 'not_ready':
            value.application['ready_to_submit'] = False
        elif change == 'required_unverified':
            value.application['fields'][0]['verified'] = False
        elif change == 'coverage':
            value.application['pages'][0]['extraction']['complete'] = False
        elif change == 'submitted':
            value.application['state'] = 'submitted'
        elif change == 'bad_fields':
            value.record['fields']['state'] = 'confirmed'
        elif change == 'bad_docs':
            (value.directory / 'resume.pdf').write_bytes(b'changed after document validation')
        else:
            value.result['job_dir'] = '../other-job'
        (value.directory / 'application/application.json').write_text(json.dumps(value.application))
        (value.scope.private_outputs / 'execution-application-record.json').write_text(json.dumps(value.record))
        (value.scope.private_outputs / 'execution-phase-result.json').write_text(json.dumps(value.result))
    value = world(mutate=mutate)
    with pytest.raises((publication.PublicationError, artifacts.ArtifactError)):
        finalize(value)
    assert not value.target.exists() and not value.target.is_symlink()
    assert value.conn.execute('SELECT COUNT(*) FROM applications').fetchone()[0] == 0


def test_wrong_scope_or_changed_manifest_cannot_publish(world):
    value = world()
    with pytest.raises((publication.PublicationError, artifacts.ArtifactError, store.StaleOwner)):
        publication.finalize(value.conn, replace(value.scope, token=value.scope.token + 1), value.published, value.settings)
    with pytest.raises(publication.PublicationError):
        publication.finalize(value.conn, value.scope, {**value.published, 'sha256': 'f' * 64}, value.settings)
    assert not value.target.exists()


def test_early_prepare_does_not_expose_or_record_a_filled_application(world):
    value = world(kind='prepare')
    assert finalize(value)['finalized'] is False
    assert not value.target.exists()
    assert value.conn.execute('SELECT COUNT(*) FROM applications').fetchone()[0] == 0


@pytest.mark.parametrize('through', ['scrape', 'tailor'])
def test_nonapplication_terminal_phase_exposes_artifacts_without_filled_state(world, through):
    value = world(through=through, kind='prepare' if through == 'scrape' else 'full')
    assert finalize(value)['finalized'] is True
    assert value.target.is_symlink()
    assert value.conn.execute('SELECT COUNT(*) FROM applications').fetchone()[0] == 0
    assert value.conn.execute('SELECT status FROM jobs').fetchone()[0] == ('scraped' if through == 'scrape' else 'tailored')


def test_parent_symlink_escape_is_refused_without_touching_its_target(world, tmp_path):
    value = world()
    outside = tmp_path / 'outside'
    outside.mkdir()
    value.target.parent.symlink_to(outside, target_is_directory=True)
    with pytest.raises(artifacts.ArtifactError):
        finalize(value)
    assert list(outside.iterdir()) == [] and value.conn.execute('SELECT COUNT(*) FROM applications').fetchone()[0] == 0
