"""Independent managed phase integration through the real resumable Pipeline.

Only audited command callbacks and online enrichment are replaced. Canonical
SQLite identities, Pipeline ordering, workflow fingerprints, and path resolution
remain real; no provider, browser, account or production state is used.
"""

import inspect
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from jobagent.execution import context, store, worker
from jobagent.tools import pipeline as P, queue_ingest


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Create one isolated opening and record callback invocations."""
    from jobagent import config, log
    from jobagent.tools import places

    original_get_settings = config.get_settings
    monkeypatch.delenv(context.ENVIRONMENT, raising=False)
    for name in ('state', 'data', 'outputs', 'config'):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(name.upper() + '_DIR', str(tmp_path / name))
    config.get_settings.cache_clear()
    conn = queue_ingest.connect(SimpleNamespace(state_dir=tmp_path / 'state'))
    conn.executescript("""INSERT INTO companies(id,company,company_key) VALUES(1,'Independent Employer','independent employer');
        INSERT INTO jobs(id,url,company,company_id,job_id,title,status) VALUES
        (1,'https://careers.example.test/jobs/R1','Independent Employer',1,'R1','Engineer','queued');""")
    runtime = tmp_path / 'state' / 'runtime' / 'independent'
    # The actual group sets these variables before starting a fresh worker.
    # Replacing just config.get_settings leaves modules that already imported
    # the original cached function reading a different (canonical) directory.
    for name in ('state', 'data', 'outputs', 'config'):
        (runtime / name).mkdir(parents=True)
        monkeypatch.setenv(name.upper() + '_DIR', str(runtime / name))
    monkeypatch.setenv('SKILLS_USE_GRAPH', 'false')
    monkeypatch.setenv('DOCUMENT_STRATEGY', 'current')
    original_get_settings.cache_clear()
    settings = original_get_settings()
    scope = SimpleNamespace(kind='prepare', job_id=1, company_id=1,
                            private_outputs=settings.outputs_dir, runtime_root=runtime,
                            state_root=tmp_path / 'state', execution_id=str(uuid4()),
                            task_id=str(uuid4()), group_id=str(uuid4()), assert_live=lambda: None,
                            attempt_id='independent-attempt', token=1,
                            require_company_reservation=lambda conn=None: None,
                            assert_job=lambda database, ident: ident == 1)
    monkeypatch.setattr(context, 'current', lambda: scope)
    monkeypatch.setattr(log, 'progress', lambda *args, **kwargs: None)
    monkeypatch.setattr(P.Pipeline, '_skill_graph', lambda *args: None)
    monkeypatch.setattr(P.Pipeline, '_eligibility', lambda *args: None)
    directory = settings.outputs_dir / 'independent-employer' / 'R1'
    calls = []

    def invoke(stage, **values):
        calls.append((stage, values))
        if stage == 'scrape':
            directory.mkdir(parents=True, exist_ok=True)
            (directory / 'jd.json').write_text(json.dumps({
                'title': 'Engineer', 'company': 'Independent Employer',
                'source_url': 'https://careers.example.test/jobs/R1',
                'locations': ['Boston, Massachusetts'],
            }))
            (directory / 'jd.txt').write_text('A fixture software engineering posting.')
        elif stage == 'research':
            from datetime import UTC, datetime
            from jobagent.tools import research
            folder = settings.state_dir / 'companies'
            folder.mkdir(exist_ok=True)
            profile=research.CompanyProfile(name='Independent Employer',website='https://independentemployer.example',
                what_they_do=[research.Claim(text='Builds reliable developer tools',sources=[1])],
                sources={1:{'kind':'official','url':'https://independentemployer.example/about'}},researched_at=datetime.now(UTC).isoformat())
            (folder / 'independent-employer.json').write_text(profile.model_dump_json())
            (folder / 'independent-employer.md').write_text(research.render_md(profile))
        elif stage == 'apply':
            folder = directory / 'application'
            folder.mkdir(exist_ok=True)
            (folder / 'application.json').write_text(json.dumps({
                'state': 'review', 'ready_to_submit': True,
                'fields': [{'label': 'Name', 'required': True, 'verified': True}],
                'pages': [{'url': 'https://careers.example.test/jobs/R1'}],
            }))
        elif stage != 'tailor':
            raise AssertionError('Unexpected command: ' + stage)
        return 0

    def resolve(job_dir, company, **kwargs):
        calls.append(('locations', {'job_dir': str(job_dir), 'company': company}))
        return ['Boston, Massachusetts']

    monkeypatch.setattr(P.Pipeline, '_invoke', staticmethod(invoke))
    monkeypatch.setattr(places, 'resolve_job', resolve)
    value = SimpleNamespace(conn=conn, scope=scope, settings=settings,
                            directory=directory, calls=calls, invoke=invoke)
    try:
        yield value
    finally:
        conn.close()
        original_get_settings.cache_clear()


def request(through='apply', **options):
    """Use the production request normalizer, including default options."""
    return store.normalize_request({'mode': 'multi-phase', 'scope': {'job_ids': [1]},
                                    'through': through, 'options': options})


def dispatch(world, kind, body=None):
    world.scope.kind = kind
    return worker.run_phase(world.scope, body or request(), world.conn, lambda line: None)


def test_prepare_runs_scrape_research_and_locations_before_returning_private_artifacts(world):
    result = dispatch(world, 'prepare')
    assert result['state'] == 'prepared' and result['code'] == 0
    assert result['job_dir'] == 'independent-employer/R1'
    assert [stage for stage, _ in world.calls] == ['scrape', 'research', 'locations']
    assert (world.directory / 'workflow.json').is_file()
    assert (world.settings.state_dir / 'companies/independent-employer.json').is_file()
    assert not (world.settings.state_dir.parent.parent.parent / 'companies').exists()


def test_full_scrape_preserves_single_pipeline_stop_without_documents_or_application(world):
    result = dispatch(world, 'full', request('scrape'))
    assert result['state'] == 'scraped' and result['job_dir'] == 'independent-employer/R1'
    assert [stage for stage, _ in world.calls] == ['scrape']
    assert not (world.directory / 'application').exists()


def test_prepare_reuses_unchanged_research_inside_same_private_overlay(world):
    dispatch(world, 'prepare')
    world.calls.clear()
    result = dispatch(world, 'prepare')
    assert result['state'] == 'prepared'
    assert world.calls == [], 'Unchanged stage fingerprints should avoid all repeated callbacks'


def test_full_tailor_passes_document_options_and_never_dispatches_apply(world):
    result = dispatch(world, 'full', request('tailor', force=True, no_ats=False,
        document_strategy='incremental', ats_refine=True, filling_strategy='experimental'))
    assert result['state'] == 'tailored'
    assert [stage for stage, _ in world.calls] == ['scrape', 'research', 'locations', 'tailor']
    values = world.calls[-1][1]
    assert values == {'job_dir': str(world.directory), 'company': 'independent-employer',
                      'force': True, 'no_ats': False, 'document_strategy': 'incremental', 'ats_refine': True}


def test_full_apply_uses_existing_unsubmitted_pipeline_and_private_directory(world):
    result = dispatch(world, 'full', request(filling_strategy='experimental', no_ats=True))
    assert result['state'] in ('filled', 'review', 'ready') and result['code'] == 0
    assert [stage for stage, _ in world.calls] == ['scrape', 'research', 'locations', 'tailor', 'apply']
    values = world.calls[-1][1]
    assert values['browser_mode'] == 'auto'
    assert values['job_dir'] == str(world.directory)
    assert values['filling_strategy'] == 'experimental'
    assert 'submit' not in [stage for stage, _ in world.calls]
    # This path invokes the audited CLI callback's safe default rather than
    # supplying no_submit explicitly. Assert that real default remains True.
    from jobagent.main import apply_cmd
    assert inspect.signature(apply_cmd).parameters['no_submit'].default.default is True


def test_documents_calls_real_tailor_contract_without_filler_only_option(world, monkeypatch):
    from jobagent.tools import documents
    from jobagent.main import tailor_cmd
    world.invoke('scrape')
    world.calls.clear()
    monkeypatch.setattr(documents, 'verify', lambda path, shortfall: {'ok': True, 'warnings': [], 'reasons': []})
    result = dispatch(world, 'documents', request('tailor', force=True,
        document_strategy='incremental', ats_refine=True, filling_strategy='experimental'))
    assert result['state'] == 'tailored' and result['code'] == 0
    assert len(world.calls) == 1 and world.calls[0][0] == 'tailor'
    values = world.calls[0][1]
    inspect.signature(tailor_cmd).bind_partial(ctx=None, **values)
    assert values['document_strategy'] == 'incremental' and values['ats_refine'] is True
    assert values['force'] is True and values['no_ats'] is False
    assert 'filling_strategy' not in values


def test_documents_does_not_report_success_when_existing_document_gate_fails(world, monkeypatch):
    from jobagent.tools import documents
    world.invoke('scrape')
    monkeypatch.setattr(documents, 'verify', lambda *args: {'ok': False, 'reasons': ['Missing degree'], 'warnings': []})
    result = dispatch(world, 'documents', request('tailor'))
    assert result['state'] == 'failed' and result['code'] != 0
    assert result['validation']['reasons'] == ['Missing degree']


def test_apply_dispatches_unsubmitted_command_and_leaves_entry_to_real_cli_boundary(world):
    world.invoke('scrape')
    world.calls.clear()
    result = dispatch(world, 'apply', request(filling_strategy='adaptive'))
    assert result['ready_to_submit'] is True and result['state'] in ('filled', 'review', 'ready')
    assert world.calls == [('apply', {'job_dir': str(world.directory), 'company': 'independent-employer',
        'browser_mode': 'auto', 'no_submit': True, 'filling_strategy': 'adaptive'})]


@pytest.mark.parametrize('kind', ['documents', 'apply'])
def test_later_phase_requires_posting_predecessor_before_any_callback(world, kind):
    with pytest.raises(context.ManagedContextError, match='accepted predecessor'):
        dispatch(world, kind)
    assert world.calls == []


def test_later_phase_refuses_assigned_external_id_escaping_private_outputs(world):
    with world.conn:
        world.conn.execute("UPDATE jobs SET job_id='../../../../outside' WHERE id=1")
    with pytest.raises(context.ManagedContextError, match='accepted predecessor'):
        dispatch(world, 'documents')
    assert world.calls == []


@pytest.mark.parametrize('kind', ['full', 'prepare'])
def test_resolved_quota_decline_preserves_jd_but_stops_before_downstream_work(world, monkeypatch, kind):
    def deferred(conn=None):
        raise context.PacingDeferred('Company quota is full')
    world.scope.require_company_reservation = deferred
    monkeypatch.setattr(P.Pipeline, '_skill_graph', lambda *args: pytest.fail('Graph/model work began after deferral'))
    result = dispatch(world, kind)
    assert result['state'] == 'queued' and result['code'] == 4
    assert [stage for stage, _ in world.calls] == ['scrape']
    assert (world.directory / 'jd.json').is_file()
    row = world.conn.execute('SELECT status,notes FROM jobs WHERE id=1').fetchone()
    assert row['status'] == 'queued' and 'quota' in row['notes']
    assert not (world.directory / 'application').exists()


def test_metadata_only_scrape_does_not_require_a_downstream_company_reservation(world):
    def deferred(conn=None):
        pytest.fail('Metadata-only scrape attempted downstream admission')
    world.scope.require_company_reservation = deferred
    result = dispatch(world, 'full', request('scrape'))
    assert result['state'] == 'scraped' and result['code'] == 0
    assert [stage for stage, _ in world.calls] == ['scrape']


@pytest.mark.parametrize('kind', ['documents', 'apply'])
def test_separate_phase_checks_reservation_before_document_or_browser_callback(world, kind):
    def deferred(conn=None):
        raise context.PacingDeferred('Company reservation is provisional')
    world.scope.require_company_reservation = deferred
    result = dispatch(world, kind)
    assert result['state'] == 'queued' and result['code'] == 4
    assert result['job_dir'] == ''
    assert world.calls == []
