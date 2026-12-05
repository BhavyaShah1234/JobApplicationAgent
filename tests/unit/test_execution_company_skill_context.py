"""Only receipt-bound stopped accepted phases publish advisory employer context."""

from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from jobagent.execution import artifacts as A, context as C, coordinator as K, store as S
from jobagent.execution.company_skill_context import ContextPublicationError, publish_company_context
from jobagent.execution.group import write_private
from jobagent.tools import company_skill_context as CS

from test_company_skill_context import sources


def one_page_pdf(text):
    """Create a valid single-page PDF fixture without a model or LaTeX runtime."""
    content = ('BT /F1 12 Tf 50 740 Td (' + text + ') Tj ET').encode()
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
        b'<< /Length ' + str(len(content)).encode() + b' >>\nstream\n' + content + b'\nendstream']
    data, positions = bytearray(b'%PDF-1.4\n% fixture\n'), [0]
    for number, body in enumerate(objects, 1):
        positions.append(len(data)); data.extend(str(number).encode() + b' 0 obj\n' + body + b'\nendobj\n')
    xref = len(data); data.extend(b'xref\n0 6\n0000000000 65535 f \n')
    for position in positions[1:]: data.extend(f'{position:010} 00000 n \n'.encode())
    data.extend(b'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n' + str(xref).encode() + b'\n%%EOF\n')
    return bytes(data)


@pytest.fixture
def world(tmp_path, monkeypatch):
    from jobagent.config import get_settings
    from jobagent.tools import company_queue, documents, queue_ingest
    for name in ('state', 'data', 'outputs', 'config'):
        path = tmp_path / name; path.mkdir(); monkeypatch.setenv(name.upper() + '_DIR', str(path))
    monkeypatch.delenv(C.ENVIRONMENT, raising=False)
    monkeypatch.setenv('OPENAI_API_KEY', 'offline-fixture')
    monkeypatch.setenv('OPENAI_BASE_URL', 'http://127.0.0.1:9/v1')
    C._SEEN.clear(); get_settings.cache_clear(); settings = get_settings()
    (settings.data_dir / 'templates').mkdir()
    (settings.data_dir / 'templates/resume.tex').write_text('Fictional immutable template')
    (settings.data_dir / 'target_roles.yaml').write_text('roles:\n  - id: swe\n    patterns: [Software Engineer]\n')
    conn = queue_ingest.connect(settings); S.ensure_schema(conn); CS.ensure_schema(conn)
    cid = company_queue.identity(conn, 'Acme')
    url = 'https://careers.fixture.invalid/REQ-1'
    with conn:
        jid = conn.execute("INSERT INTO jobs(url,job_id,company,company_id,title,role_id,status) VALUES(?,'REQ-1','Acme',?,'Software Engineer','swe','queued')", (url, cid)).lastrowid
    supervisor = K.Supervisor(settings, image_id='sha256:' + 'a' * 64, validation=True, log=lambda *_: None)
    run = S.create_execution(conn, str(uuid4()), {'mode': 'single', 'backend': 'container', 'scope': {'job_ids': [jid]}})
    snapshot, _ = supervisor._snapshot(run)
    task = S.add_task(conn, run['id'], 'full', job_id=jid, input_fingerprint='a' * 64)
    group = S.reserve_group(conn, run['id'], 'sql-fixture', 4096)
    S.confirm_group_running(conn, group['id'], 1, 'fixture:no-runtime-launched')
    attempt = S.claim_task(conn, run['id'], 'fixture', group_id=group['id'], task_id=task['id'])
    S.start_attempt(conn, attempt['id'], attempt['token'], 'fixture:no-runtime-launched')
    root = supervisor._execution_root(run['id']) / 'attempts' / attempt['id']; root.mkdir(parents=True)
    scope = C.Scope(run['id'], task['id'], attempt['id'], attempt['token'], group['id'], 1, 'full', settings.state_dir,
                    root, snapshot, settings.outputs_dir, jid, None)
    A.prepare_attempt(scope, snapshot)
    directory = scope.private_outputs / 'acme/REQ-1'
    observed = (datetime.now(UTC) - timedelta(seconds=10)).isoformat()
    sources(directory, url, observed=observed)
    for name in ('resume', 'cover_letter'):(directory / (name + '.pdf')).write_bytes(one_page_pdf('Fictional accepted document'))
    assessed = documents.assess(directory, resume={'produced': True, 'hard_issues': [], 'claims_issues': [],
        'template_sha256': documents.template_fingerprint()}, letter={'issues': [], 'words': 3},
        ats={'scored': False, 'complete': False, 'missing': []}, policy='warn', target=85)
    assert assessed['valid'] and assessed['ready']
    documents.save(directory, assessed)
    application = {'version': 1, 'state': 'review', 'ready_to_submit': True, 'extraction_complete': True, 'blockers': [],
        'fields': [{'page': 1, 'label': 'Fictional name', 'required': True, 'verified': True, 'outcome': 'verified'}],
        'pages': [{'page': 1, 'extraction': {'complete': True, 'problems': []}}]}
    write_private(directory / 'application/application.json', application)
    scope.stage_application_record({'job_dir': str(directory), 'jd': json.loads((directory / 'jd.json').read_text()),
        'fields': {'state': 'filled', 'filled_at': datetime.now(UTC).isoformat()}})
    write_private(scope.private_outputs / 'execution-phase-result.json', {'version': 1, 'kind': 'full', 'task_id': task['id'],
        'attempt_id': attempt['id'], 'state': 'filled', 'code': 0, 'job_dir': 'acme/REQ-1'})
    value = SimpleNamespace(settings=settings, conn=conn, cid=cid, jid=jid, supervisor=supervisor,
                            run=run, task=task, scope=scope, directory=directory)
    try:
        yield value
    finally:
        conn.close(); C._SEEN.clear(); get_settings.cache_clear()


def accept(value):
    scope, conn = value.scope, value.conn
    receipt = A.build_receipt(scope, input_fingerprint='a' * 64)
    S.finish_attempt(conn, scope.attempt_id, scope.token, outcome='succeeded', receipt_ref=receipt['path'], receipt_sha256=receipt['sha256'])
    S.acknowledge_stopped(conn, scope.attempt_id, scope.token, 'fixture:no-runtime-launched', evidence='SQL fixture; no process launched')
    published = A.publish_receipt(conn, scope, Path(receipt['path']), expected_fingerprint='a' * 64,
                                  publish_root=value.supervisor._execution_root(value.run['id']) / 'versions')
    S.accept_manifest(conn, scope.attempt_id, scope.token, published['path'], published['sha256'])
    return published


def test_actual_complete_publication_records_valid_context_and_idempotent_marker(world):
    published = accept(world)
    world.supervisor._complete_publication(world.conn, world.scope, published)
    marker = world.supervisor._execution_root(world.run['id']) / 'accepted' / (world.scope.attempt_id + '.json')
    result = json.loads(marker.read_text())
    assert result['company_context']['recorded'] is True
    assert world.conn.execute('SELECT state FROM applications WHERE job_id=?', (world.jid,)).fetchone()[0] == 'filled'
    assert CS.summary(world.conn, world.cid)['unique_postings'] == 1
    first = world.conn.execute('SELECT accepted_at,source_ref,source_sha256 FROM company_skill_observations').fetchone()
    world.supervisor._complete_publication(world.conn, world.scope, published)
    assert world.conn.execute('SELECT COUNT(*) FROM company_skill_observations').fetchone()[0] == 1
    assert tuple(world.conn.execute('SELECT accepted_at,source_ref,source_sha256 FROM company_skill_observations').fetchone()) == tuple(first)


def test_malformed_advisory_marker_preserves_actual_accepted_application_without_false_evidence(world):
    path = world.directory / CS.MARKER
    marker = json.loads(path.read_text()); marker['complete'] = False; path.write_text(json.dumps(marker))
    published = accept(world)
    world.supervisor._complete_publication(world.conn, world.scope, published)
    result = json.loads((world.supervisor._execution_root(world.run['id']) / 'accepted' / (world.scope.attempt_id + '.json')).read_text())
    assert result['company_context']['recorded'] is False and result['company_context']['error'] == 'ContextPublicationError'
    assert world.conn.execute('SELECT state FROM applications WHERE job_id=?', (world.jid,)).fetchone()[0] == 'filled'
    assert CS.summary(world.conn, world.cid)['unique_postings'] == 0


def test_old_receipt_without_marker_skips_explicitly_and_does_not_backfill(world):
    (world.directory / CS.MARKER).unlink()
    published = accept(world)
    result = publish_company_context(world.conn, world.scope, published, world.settings)
    assert not result['recorded'] and 'legacy' in result['skipped']
    assert CS.summary(world.conn, world.cid)['unique_postings'] == 0


def test_unaccepted_private_attempt_cannot_publish_and_worker_cannot_initialize_ledger(world, monkeypatch):
    with pytest.raises(A.ArtifactError):
        publish_company_context(world.conn, world.scope, {'path': 'unaccepted', 'sha256': 'a' * 64}, world.settings)
    path = world.scope.runtime_root / 'scope.json'
    write_private(path, {'version': 1, **{key: str(value) if isinstance(value, Path) else value for key, value in asdict(world.scope).items()}})
    monkeypatch.setenv(C.ENVIRONMENT, str(path)); C._SEEN.clear()
    with pytest.raises(CS.ContextError, match='workers'):
        CS.ensure_schema(world.conn)
    with pytest.raises(CS.ContextError, match='coordinator'):
        CS.record_single(world.directory, world.settings)


@pytest.mark.parametrize('bad', ['token', 'hash', 'bytes'])
def test_stale_or_changed_accepted_sources_never_enter_ledger(world, bad):
    published = accept(world)
    scope = world.scope
    if bad == 'token':scope = replace(scope, token=scope.token + 1)
    elif bad == 'hash':published = {**published, 'sha256': 'b' * 64}
    else:
        path = Path(published['root']) / 'outputs/acme/REQ-1/jd.txt'
        path.chmod(0o600); path.write_text('Changed after acceptance')
    with pytest.raises((A.ArtifactError, S.Conflict)):
        publish_company_context(world.conn, scope, published, world.settings)
    assert CS.summary(world.conn, world.cid)['unique_postings'] == 0


def test_owner_is_rechecked_inside_writer_after_receipt_source_reads(world, monkeypatch):
    from jobagent.execution import company_skill_context as managed
    published = accept(world)
    original = managed._read
    changed = False
    def lose_owner(root, relative, inventory):
        nonlocal changed
        value = original(root, relative, inventory)
        if relative.endswith(CS.MARKER) and not changed:
            with world.conn:
                world.conn.execute('UPDATE execution_tasks SET token=token+1 WHERE id=?', (world.task['id'],))
            changed = True
        return value
    monkeypatch.setattr(managed, '_read', lose_owner)
    with pytest.raises(S.StaleOwner):
        managed.publish_company_context(world.conn, world.scope, published, world.settings)
    assert changed
    assert CS.summary(world.conn, world.cid)['unique_postings'] == 0
