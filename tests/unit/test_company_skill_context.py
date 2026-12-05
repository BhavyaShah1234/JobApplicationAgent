"""Accepted JD observations are advisory, source-bound and unique by posting."""

from datetime import UTC, datetime
import hashlib
import io
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from uuid import uuid4

import pytest

from jobagent.tools import company_skill_context as CS


@pytest.fixture
def world(tmp_path, monkeypatch):
    from jobagent.config import get_settings
    from jobagent.execution import context
    from jobagent.tools import queue_ingest
    for name in ('data', 'state', 'outputs', 'config'):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(name.upper() + '_DIR', str(tmp_path / name))
    monkeypatch.delenv(context.ENVIRONMENT, raising=False)
    monkeypatch.setenv('OPENAI_API_KEY', 'offline-fixture')
    monkeypatch.setenv('OPENAI_BASE_URL', 'http://127.0.0.1:9/v1')
    get_settings.cache_clear()
    context._SEEN.clear()
    settings = get_settings()
    conn = queue_ingest.connect(settings)
    CS.ensure_schema(conn)
    try:
        yield settings, conn, monkeypatch
    finally:
        conn.close()
        context._SEEN.clear()
        get_settings.cache_clear()


def posting(world, *, company='Acme', role_id='swe'):
    from jobagent.tools import company_queue
    settings, conn, _ = world
    cid = company_queue.identity(conn, company)
    url = 'https://careers.fixture.invalid/' + str(uuid4())
    with conn:
        jid = conn.execute("INSERT INTO jobs(url,company,company_id,job_id,role_id,status) VALUES(?,?,?,?,?,'scraped')",
                           (url, company, cid, str(uuid4()), role_id)).lastrowid
    return jid, cid, url


def sources(directory, url, *, company='Acme', observed='2020-11-01T10:00:00Z', changes=None):
    from jobagent.state import JobDescription
    directory.mkdir(parents=True, exist_ok=True)
    values = {'title': 'Software Engineer', 'company': company, 'source_url': url, 'apply_url': url,
              'locations': ['Fixture City'], 'responsibilities': ['Maintain Go services.', 'Review code.', 'Deliver features.'],
              'basic_qualifications': ['Python is required.'], 'preferred_qualifications': ['Python is preferred.'],
              'technical_skills': ['Python', 'Go', 'Java']}
    values.update(changes or {})
    jd = JobDescription.model_validate(values)
    text = ('Fictional public posting.\n' + '\n'.join([*jd.responsibilities, *jd.basic_qualifications,
            *jd.preferred_qualifications, 'Named technologies: ' + ', '.join(jd.technical_skills)])).encode()
    source = {'source_url': url, 'captured_at': observed, 'jd_txt_sha256': hashlib.sha256(text).hexdigest(), 'review_flags': []}
    (directory / 'jd.json').write_text(jd.model_dump_json(indent=2))
    (directory / 'jd.source.json').write_text(json.dumps(source))
    (directory / 'jd.txt').write_bytes(text)
    CS.stage_accepted(directory)
    return {key: (directory / name).read_bytes() for key, name in
            [('jd_raw', 'jd.json'), ('source_raw', 'jd.source.json'), ('text_raw', 'jd.txt'), ('marker_raw', CS.MARKER)]}


def record(world, jid, raw, **kwargs):
    _, conn, _ = world
    return CS.record_accepted(conn, job_id=jid, **raw, source_kind='single', source_ref='fixture/accepted-marker.json',
                              source_sha256='a' * 64, accepted_at='2020-12-01T00:00:00Z', **kwargs)


def skills(result):
    return {item['skill']: item for item in result['skills']}


def test_unique_posting_support_preserves_required_preferred_and_exact_sources(world):
    settings, conn, _ = world
    jid, cid, url = posting(world)
    raw = sources(settings.outputs_dir / 'one', url)
    assert record(world, jid, raw)['recorded']
    assert record(world, jid, raw)['idempotent']
    result = CS.summary(conn, cid)
    named = skills(result)
    assert result['unique_postings'] == 1
    assert named['Python']['posting_count'] == named['Python']['required_count'] == named['Python']['preferred_count'] == 1
    assert named['Go']['duty_count'] == 1 and named['Java']['unspecified_count'] == 1
    assert named['Python']['sources'][0]['source_url'] == url
    assert named['Python']['sources'][0]['observed_at'].startswith('2020-11-01T10:00:00')
    assert {entry['field'] for entry in named['Python']['sources'][0]['evidence']} >= {'basic_qualifications', 'preferred_qualifications'}
    assert not result['candidate_ownership_inferred'] and not result['automatic_reranking']
    assert conn.execute('SELECT COUNT(*) FROM company_skill_observations').fetchone()[0] == 1


def test_mixed_and_optional_qualifications_are_not_promoted_to_required(world):
    settings, conn, _ = world
    jid, cid, url = posting(world)
    raw = sources(settings.outputs_dir / 'mixed', url, changes={
        'technical_skills': ['C#', '.NET', 'React', 'Python', 'Rust', 'Java'],
        'basic_qualifications': ['C#/.NET and React experience preferred.', 'Python is required; Rust is preferred.',
                                 'Java or Python experience.', 'React is not required.'],
        'preferred_qualifications': [], 'responsibilities': ['Build features.', 'Review work.', 'Support releases.']})
    record(world, jid, raw)
    named = skills(CS.summary(conn, cid))
    for name in ('C#', '.NET', 'React', 'Java'):
        assert named[name]['required_count'] == 0 and named[name]['unspecified_count'] == 1
    assert named['Python']['required_count'] == 1
    assert named['Rust']['preferred_count'] == 1
    assert any('experience preferred' in source['quote'] for source in named['C#']['sources'][0]['evidence'])


def test_refresh_replaces_current_support_and_late_old_observation_cannot_restore_it(world):
    settings, conn, _ = world
    jid, cid, url = posting(world)
    original = sources(settings.outputs_dir / 'old', url, changes={'technical_skills': ['Python']})
    record(world, jid, original)
    current = sources(settings.outputs_dir / 'new', url, observed='2020-11-03T10:00:00Z',
                      changes={'technical_skills': ['Rust'], 'basic_qualifications': ['Rust is required.'], 'preferred_qualifications': []})
    record(world, jid, current)
    stale = sources(settings.outputs_dir / 'stale', url, observed='2020-11-02T10:00:00Z',
                    changes={'technical_skills': ['Java'], 'basic_qualifications': ['Java is required.']})
    record(world, jid, stale)
    result = CS.summary(conn, cid)
    assert result['unique_postings'] == 1 and set(skills(result)) == {'Rust'}
    assert conn.execute('SELECT COUNT(*) FROM company_skill_observations').fetchone()[0] == 3
    assert record(world, jid, original)['idempotent']
    assert set(skills(CS.summary(conn, cid))) == {'Rust'}


def test_source_aliases_and_duplicate_imports_share_the_canonical_posting_count(world):
    from jobagent.tools import queue_ingest
    settings, conn, _ = world
    jid, cid, url = posting(world)
    record(world, jid, sources(settings.outputs_dir / 'canonical', url))
    alias = url + '/apply'
    with conn:
        conn.execute('INSERT INTO url_aliases(alias,canonical) VALUES(?,?)', (alias, url))
    assert queue_ingest.add(conn, [url])['counts'] == {'needs_retry': 1}
    record(world, jid, sources(settings.outputs_dir / 'alias', alias, company='Acme Corporation', observed='2020-11-02T10:00:00Z'))
    result = CS.summary(conn, cid)
    assert result['unique_postings'] == 1
    assert result['skills'][0]['sources'][0]['source_url'] == alias
    assert conn.execute('SELECT COUNT(*) FROM company_skill_observations').fetchone()[0] == 2


def test_latest_observation_moves_role_or_corrected_company_without_old_support(world):
    from jobagent.tools import company_queue
    settings, conn, _ = world
    jid, first, url = posting(world)
    record(world, jid, sources(settings.outputs_dir / 'before', url))
    second = company_queue.identity(conn, 'Different Employer')
    with conn:
        conn.execute('UPDATE jobs SET company=?,company_id=?,role_id=? WHERE id=?', ('Different Employer', second, 'ml', jid))
    record(world, jid, sources(settings.outputs_dir / 'after', url, company='Different Employer', observed='2020-11-02T10:00:00Z'))
    assert CS.summary(conn, first)['unique_postings'] == 0
    assert CS.summary(conn, second, role_id='swe')['unique_postings'] == 0
    assert CS.summary(conn, second, role_id='ml')['unique_postings'] == 1


def test_roles_use_recorded_or_unambiguous_regex_only_without_model_calls(world, monkeypatch):
    from jobagent import llm
    from jobagent.tools import skillgraph
    monkeypatch.setattr(llm, 'writer', lambda *args, **kwargs: pytest.fail('Unexpected model construction'))
    monkeypatch.setattr(skillgraph, 'default_embed', lambda *args, **kwargs: pytest.fail('Unexpected embedding'))
    settings, conn, _ = world
    role_config = {'roles': [{'id': 'software', 'patterns': ['Software Engineer']}]}
    jid, cid, url = posting(world, role_id=None)
    record(world, jid, sources(settings.outputs_dir / 'regex', url), roles=role_config)
    result = CS.summary(conn, cid, role_id='software')
    assert result['unique_postings'] == 1 and result['skills'][0]['sources'][0]['role_source'] == 'regex'
    second, _, second_url = posting(world, role_id=None)
    record(world, second, sources(settings.outputs_dir / 'unclassified', second_url), roles={'roles': []})
    assert {row['role_id'] for row in CS.summary(conn, cid)['role_families']} == {'software', None}


@pytest.mark.parametrize('changed', ['source', 'text', 'schema', 'extra', 'missing', 'time'])
def test_marker_rejects_source_tamper_unrecognized_enrichment_and_incomplete_data(world, changed):
    settings, _, _ = world
    _, _, url = posting(world)
    raw = sources(settings.outputs_dir / changed, url)
    if changed == 'text':
        raw['text_raw'] += b'changed'
    elif changed == 'source':
        source = json.loads(raw['source_raw']);source['captured_at'] = '2020-11-02T00:00:00Z';raw['source_raw'] = json.dumps(source).encode()
    elif changed == 'time':
        marker = json.loads(raw['marker_raw']);marker['observed_at'] = 'not-a-time';raw['marker_raw'] = json.dumps(marker).encode()
    else:
        jd = json.loads(raw['jd_raw'])
        if changed == 'schema':jd['technical_skills'] = ['Unexpected']
        elif changed == 'extra':jd['invented_source_authority'] = True
        else:jd['title'] = ''
        raw['jd_raw'] = json.dumps(jd).encode()
    with pytest.raises(CS.ContextError):CS.accepted_observation(**raw)


def test_location_enrichment_is_allowed_without_ignoring_declared_jd_changes(world):
    settings, _, _ = world
    _, _, url = posting(world)
    raw = sources(settings.outputs_dir / 'locations', url)
    jd = json.loads(raw['jd_raw']);jd.update(locations_resolved=[{'city': 'Fixture City'}], locations_resolver_version=3)
    raw['jd_raw'] = json.dumps(jd).encode()
    assert CS.accepted_observation(**raw)['jd']['locations'] == ['Fixture City']


def test_schema_and_record_are_transaction_neutral_and_ownership_files_untouched(world):
    settings, conn, _ = world
    jid, cid, url = posting(world)
    ownership = settings.state_dir / 'skills';ownership.mkdir()
    for name in ('graph.json', 'approved.json'):(ownership / name).write_text('{"owner-controlled":true}')
    before = {name: (ownership / name).read_bytes() for name in ('graph.json', 'approved.json')}
    raw = sources(settings.outputs_dir / 'rollback', url)
    conn.execute('BEGIN')
    CS.ensure_schema(conn)
    record(world, jid, raw)
    assert conn.in_transaction and CS.summary(conn, cid)['unique_postings'] == 1
    conn.rollback()
    assert CS.summary(conn, cid)['unique_postings'] == 0
    assert before == {name: (ownership / name).read_bytes() for name in before}


def test_single_recording_uses_only_explicit_staged_folder_and_preserves_observation_time(world):
    settings, conn, _ = world
    jid, cid, url = posting(world)
    folder = settings.outputs_dir / 'explicit'
    sources(folder, url)
    assert CS.record_single(folder, settings)['recorded']
    assert CS.record_single(folder, settings)['idempotent']
    row = conn.execute('SELECT * FROM company_skill_observations').fetchone()
    assert row['observed_at'].startswith('2020-11-01T10:00:00')
    assert row['source_kind'] == 'single' and row['source_ref'].endswith(CS.MARKER)
    (folder / CS.MARKER).unlink()
    with pytest.raises(CS.ContextError):CS.record_single(folder, settings)


def test_summary_and_cli_are_read_only_and_bound_source_lists(world, monkeypatch):
    import typer
    from typer.testing import CliRunner
    from rich.console import Console
    from jobagent import cli_skills
    settings, conn, _ = world
    cid = None
    for index in range(3):
        jid, cid, url = posting(world)
        record(world, jid, sources(settings.outputs_dir / str(index), url))
    result = CS.summary(conn, cid, limit=1, source_limit=1)
    assert result['unique_postings'] == 3 and len(result['skills']) == len(result['skills'][0]['sources']) == 1
    assert result['truncated'] and result['skills'][0]['sources_truncated']
    output, app = io.StringIO(), typer.Typer()
    cli_skills.register(app, Console(file=output))
    original = sqlite3.connect
    def readonly(*args, **kwargs):
        assert '?mode=ro' in str(args[0]) and kwargs.get('uri') is True
        return original(*args, **kwargs)
    monkeypatch.setattr(sqlite3, 'connect', readonly)
    invoked = CliRunner().invoke(app, ['skills', 'company-context', 'Acme', '--json', '--limit', '1'])
    assert invoked.exit_code == 0, invoked.exception
    data = json.loads(output.getvalue())
    assert data['unique_postings'] == 3 and len(data['skills']) == 1


@pytest.mark.parametrize('incomplete', [False, True])
def test_actual_scrape_hook_requires_existing_complete_extraction_boundary(world, monkeypatch, incomplete):
    from jobagent.state import JobDescription
    from jobagent.tools import scrape, jdtext
    settings, conn, _ = world
    jid, cid, url = posting(world)
    jd = JobDescription(title='Software Engineer', company='Acme', locations=['Fixture City'],
        responsibilities=['Maintain Python services.', 'Review code.', 'Deliver features.'], technical_skills=['Python'])
    text = 'Maintain Python services. Review code. Deliver features. ' * 25
    page = SimpleNamespace(url=url, wait_for_load_state=lambda *args, **kwargs: None, wait_for_timeout=lambda *args: None)
    class Memory:
        known = False
        data = {'content_selector': 'article', 'has_jsonld': False, 'settle_ms': 0}
        def __init__(self, *args):pass
        def note(self, *args):pass
        def record_visit(self, *args, **kwargs):pass
    monkeypatch.setattr(scrape, 'PortalMemory', Memory)
    monkeypatch.setattr(scrape.challenge, 'goto', lambda *args, **kwargs: None)
    monkeypatch.setattr(scrape, 'posting_document', lambda *args: page)
    monkeypatch.setattr(scrape, '_jsonld_jobposting', lambda *args: None)
    monkeypatch.setattr(scrape.availability, 'check_page', lambda *args: None)
    monkeypatch.setattr(scrape, '_best_text', lambda *args: ('article', text))
    blocks = [jdtext.Block('p', text)]
    monkeypatch.setattr(scrape.jdtext, 'blocks', lambda *args, **kwargs: blocks)
    monkeypatch.setattr(scrape, 'choose_source', lambda **kwargs: blocks)
    monkeypatch.setattr(scrape.jdtext, 'attachment_links', lambda *args: [])
    monkeypatch.setattr(scrape, '_posting_headings', lambda *args: ['Software Engineer'])
    monkeypatch.setattr(scrape, '_header_text', lambda *args: ['Fixture City'])
    monkeypatch.setattr(scrape.jdtext, 'sections', lambda *args: [])
    monkeypatch.setattr(scrape, 'apply_labeled', lambda *args: None)
    monkeypatch.setattr(scrape, 'ground_lists', lambda *args: [])
    monkeypatch.setattr(scrape, 'completeness_problems', lambda *args: ['source section incomplete'] if incomplete else [])
    calls = []
    def structured(schema, role):
        calls.append(role)
        return SimpleNamespace(invoke=lambda *args: jd.model_copy(deep=True))
    monkeypatch.setattr(scrape.llm, 'structured', structured)
    log = []
    result = scrape.scrape(page, url, SimpleNamespace(), log.append)
    assert calls == ['fast']
    assert (result.out_dir / 'jd.json').is_file()
    assert conn.execute('SELECT COUNT(*) FROM company_skill_observations').fetchone()[0] == (0 if incomplete else 1)
    assert not any('advisory source not recorded' in line for line in log)


@pytest.mark.parametrize('status', ['needs_review', 'failed'])
def test_single_context_history_can_be_removed_without_deleting_accepted_observations(world, status):
    from jobagent.tools import company_queue, jobqueue, queue_admin, queue_ingest
    from jobagent.tools.locations import Decision
    from jobagent.tools.matching import Match
    settings, conn, _ = world
    jid, cid, url = posting(world)
    tracked = url + '?utm_source=removal-proof'
    with conn:
        conn.execute('UPDATE jobs SET url=? WHERE id=?', (tracked, jid))
    folder = settings.outputs_dir / 'single-removal'
    sources(folder, tracked)
    assert CS.record_single(folder, settings)['recorded']
    assert not company_queue._table(conn, 'execution_tasks'), 'This is Single history without managed-task retention'
    with conn:
        conn.execute('UPDATE jobs SET status=? WHERE id=?', (status, jid))
    assert queue_admin.delete(conn, [jid]) == {'deleted': 1, 'refused': []}
    job = conn.execute('SELECT status,company_cancel_requested FROM jobs WHERE id=?', (jid,)).fetchone()
    assert job['status'] == 'cancelled' and job['company_cancel_requested'] == 1
    removed = {row['url'] for row in conn.execute('SELECT url FROM queue_removed')}
    assert {tracked, queue_ingest.url_key(tracked)} <= removed
    assert conn.execute('SELECT COUNT(*) FROM company_skill_observations o JOIN jobs j ON j.id=o.job_id WHERE j.id=?', (jid,)).fetchone()[0] == 1
    assert list(conn.execute('PRAGMA foreign_key_check')) == []
    listing = jobqueue.Listing(company='Acme', title='Software Engineer', url=url, locations=['Fixture City'])
    assert jobqueue.enqueue(conn, listing, Match('queued', 'regex', 'swe', .9, 'fixture'), Decision('us', 'fixture')) == 'unchanged'
    assert CS.summary(conn, cid)['unique_postings'] == 1


def test_context_removal_mixed_batch_preserves_history_hard_deletes_plain_job_and_refuses_application(world):
    from jobagent.tools import queue_admin
    settings, conn, _ = world
    historical, _, url = posting(world)
    sources(settings.outputs_dir / 'historical', url)
    CS.record_single(settings.outputs_dir / 'historical', settings)
    plain, _, _ = posting(world)
    protected, _, protected_url = posting(world)
    with conn:
        conn.execute("UPDATE jobs SET status='failed' WHERE id IN (?,?,?)", (historical, plain, protected))
        conn.execute("INSERT INTO applications(job_id,job_dir,url,state) VALUES(?,?,?,'filled')",
                     (protected, 'fixture/protected', protected_url))
    result = queue_admin.delete(conn, [historical, plain, protected])
    assert result['deleted'] == 2 and result['refused'] == [{'id': protected, 'why': 'it has an application on record'}]
    assert conn.execute('SELECT status FROM jobs WHERE id=?', (historical,)).fetchone()[0] == 'cancelled'
    assert conn.execute('SELECT 1 FROM jobs WHERE id=?', (plain,)).fetchone() is None
    assert conn.execute('SELECT state FROM applications WHERE job_id=?', (protected,)).fetchone()[0] == 'filled'
    assert conn.execute('SELECT COUNT(*) FROM company_skill_observations').fetchone()[0] == 1
    assert list(conn.execute('PRAGMA foreign_key_check')) == []


@pytest.mark.parametrize('protection', ['application', 'managed_owner', 'running'])
def test_context_history_does_not_bypass_existing_active_or_application_removal_protections(world, protection):
    from jobagent.execution import store
    from jobagent.tools import queue_admin
    settings, conn, _ = world
    jid, _, url = posting(world)
    folder = settings.outputs_dir / 'protected'
    sources(folder, url)
    CS.record_single(folder, settings)
    with conn:
        conn.execute("UPDATE jobs SET status='queued' WHERE id=?", (jid,))
        if protection == 'application':
            conn.execute("INSERT INTO applications(job_id,job_dir,url,state) VALUES(?,?,?,'failed')", (jid, 'fixture/app', url))
        elif protection == 'running':
            conn.execute("UPDATE jobs SET status='running' WHERE id=?", (jid,))
    if protection == 'managed_owner':
        store.ensure_schema(conn)
        run = store.create_execution(conn, str(uuid4()), {'scope': {'job_ids': [jid]}})
        store.add_task(conn, run['id'], 'full', job_id=jid)
        assert store.claim_task(conn, run['id'], 'sql-fixture-no-runtime') is not None
    result = queue_admin.delete(conn, [jid])
    assert result['deleted'] == 0 and result['refused'][0]['id'] == jid
    assert conn.execute('SELECT COUNT(*) FROM queue_removed').fetchone()[0] == 0
    assert conn.execute('SELECT COUNT(*) FROM company_skill_observations').fetchone()[0] == 1
