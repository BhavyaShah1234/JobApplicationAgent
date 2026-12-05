"""Actual research-pair gates at workflow, direct CLI and filling boundaries."""
from datetime import UTC, datetime
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from jobagent import db, llm, main
from jobagent.config import get_settings
from jobagent.state import JobDescription
from jobagent.tools import research, workflow
from test_workflow_resume import tailor_world


def write_profile(state, *, company='Acme', basename='acme'):
    profile=research.CompanyProfile(name=company,website='https://'+company.lower()+'.example',
        what_they_do=[research.Claim(text='Builds reliable developer tools',sources=[1])],
        sources={1:{'kind':'official','url':'https://'+company.lower()+'.example/about'}},
        researched_at=datetime.now(UTC).isoformat())
    root=state/'companies';root.mkdir(exist_ok=True)
    path=root/(basename+'.json');path.write_text(profile.model_dump_json())
    path.with_suffix('.md').write_text(research.render_md(profile))
    return path


@pytest.fixture
def world(tmp_path,monkeypatch):
    data=tmp_path/'data';state=tmp_path/'state';job=tmp_path/'outputs/acme/job-1'
    (data/'templates').mkdir(parents=True);state.mkdir();job.mkdir(parents=True)
    (data/'templates/resume.tex').write_text('Owner template')
    (data/'templates/cover_letter.tex').write_text('Owner letter template')
    monkeypatch.setenv('STATE_DIR',str(state));monkeypatch.setenv('DATA_DIR',str(data))
    monkeypatch.setenv('OUTPUTS_DIR',str(tmp_path/'outputs'));monkeypatch.setenv('SKILLS_USE_GRAPH','0')
    get_settings.cache_clear()
    from jobagent.tools import places
    jd=JobDescription(company='Acme',title='Engineer',source_url='https://acme.example/jobs/1',
        apply_url='https://acme.example/jobs/1',req_id='job-1').model_dump()
    jd.update(locations_resolved=[],locations_resolver_version=places.RESOLVER_VERSION)
    (job/'jd.json').write_text(json.dumps(jd));(job/'jd.txt').write_text('Acme software engineer posting')
    (job/'resume.tex').write_text('Existing owner resume')
    monkeypatch.setattr(main,'_stop_if_unavailable',lambda *a,**kw:None)
    monkeypatch.setattr(main,'_note_company_work',lambda *a,**kw:None)
    yield SimpleNamespace(data=data,state=state,job=job,jd=jd)
    get_settings.cache_clear()


def bad_cache(world,kind):
    path=write_profile(world.state,company='Other' if kind=='wrong_company' else 'Acme')
    if kind=='md_only':path.unlink()
    elif kind=='mismatched_md':path.with_suffix('.md').write_text('Acme exists. Unrelated employer mission pasted here.')
    return path


@pytest.mark.parametrize('kind',['md_only','mismatched_md','wrong_company'])
@pytest.mark.parametrize('consumer',['team_current','team_incremental','legacy','letter','cli_tailor','cli_letter'])
def test_unsafe_research_cannot_reach_any_document_writer(world,monkeypatch,kind,consumer):
    from jobagent.steps import multi_agent,tailor
    bad_cache(world,kind)
    def forbidden(*args,**kwargs):pytest.fail('Invalid cached research must be rejected before any model call')
    monkeypatch.setattr(llm,'writer',forbidden);monkeypatch.setattr(llm,'structured',forbidden)
    monkeypatch.setattr(llm,'structured_invoke',forbidden)
    if consumer.startswith('cli_'):
        command='tailor' if consumer=='cli_tailor' else 'cover-letter'
        result=CliRunner().invoke(main.app,[command,str(world.job),'acme','--no-ats'] if command=='tailor'
                                  else [command,str(world.job),'acme'])
        assert result.exit_code!=0 and isinstance(result.exception,ValueError)
        assert 'research' in str(result.exception).lower()
    else:
        with pytest.raises(ValueError,match='research'):
            if consumer.startswith('team_'):
                multi_agent.run_job(world.job,'acme',multi_agent.DEFAULT_MODELS,sites=(),log=lambda _:None,
                    document_strategy='incremental' if consumer=='team_incremental' else 'current')
            elif consumer=='legacy':tailor.main(world.job,'acme',ats=False,letter=False,log=lambda _:None)
            else:tailor.cover_letter(world.job,'acme',log=lambda _:None)


@pytest.mark.parametrize('kind',['md_only','mismatched_md','wrong_company'])
def test_apply_rejects_existing_invalid_company_pair_before_locations_or_profile_use(world,monkeypatch,kind):
    from jobagent.steps import apply
    from jobagent.tools import places
    bad_cache(world,kind)
    def forbidden(*a,**kw):pytest.fail('Do not use invalid company research during apply preparation')
    monkeypatch.setattr(places,'resolve_job',forbidden)
    monkeypatch.setattr(apply.applicant,'load',forbidden)
    with pytest.raises(ValueError,match='research'):apply.context(world.job,'acme')


@pytest.mark.parametrize('present',[False,True])
def test_apply_keeps_missing_optional_context_empty_and_uses_only_bound_context(world,monkeypatch,present):
    from jobagent.steps import apply
    if present:write_profile(world.state)
    monkeypatch.setattr(apply.applicant,'load',lambda:{})
    monkeypatch.setattr(apply.applicant,'with_resume',lambda *a:{})
    monkeypatch.setattr(apply.applicant,'degrees',lambda:[])
    monkeypatch.setattr(apply.forms,'set_approved_aliases',lambda *a:None)
    monkeypatch.setattr(apply.referrals,'contact_for_company',lambda *a:{})
    context=apply.context(world.job,'acme')
    assert context['COMPANY']==((world.state/'companies/acme.md').read_text()[:3000] if present else '')


def test_cover_letter_rejects_json_only_edit_without_discarding_the_edit(world,monkeypatch):
    from jobagent.steps import tailor
    from jobagent.tools import cover_letter,documents
    path=write_profile(world.state);edited=path.read_text()+'\n'
    monkeypatch.setattr(llm,'writer',lambda *a:object())
    def generate(*a,**kw):
        path.write_text(edited)
        return {'valid':True}
    monkeypatch.setattr(cover_letter,'write',generate)
    with pytest.raises(RuntimeError,match='source inputs changed'):tailor.cover_letter(world.job,'acme',log=lambda _:None)
    assert path.read_text()==edited and documents.load(world.job)['valid'] is False


@pytest.fixture
def pipeline(world,monkeypatch):
    from jobagent.tools.pipeline import Pipeline
    from jobagent.tools import places
    conn=db.connect(world.state/'jobs.sqlite');calls=[];refresh={'valid':True}
    def invoke(stage,**kw):
        calls.append(stage)
        if stage=='scrape':
            with conn:
                conn.execute("INSERT OR IGNORE INTO jobs(url,company,job_id,status) VALUES(?,'Acme','job-1','scraped')",(world.jd['source_url'],))
        elif stage=='research' and refresh['valid']:write_profile(world.state)
        return 0
    monkeypatch.setattr(Pipeline,'_eligibility',lambda *a:None)
    monkeypatch.setattr(Pipeline,'_skill_graph',lambda *a:None)
    monkeypatch.setattr(places,'resolve_job',lambda *a,**kw:[])
    runner=Pipeline(conn,get_settings(),invoke=invoke,log=lambda _:None)
    assert runner.run(world.jd['source_url'],through='scrape').state=='scraped'
    calls.clear()
    yield SimpleNamespace(run=runner,calls=calls,refresh=refresh)
    conn.close()


def cache_research_stage(world,*,version):
    source=json.loads((world.job/'jd.json').read_text())
    for key in ('locations_resolved','locations_resolver_version'):source.pop(key,None)
    inputs={'company':'Acme','jd':workflow.fingerprint(source)}
    if version:inputs['research_identity_version']=research.RESEARCH_IDENTITY_VERSION
    # Actual workflow machinery records a previously accepted pair, reproducing
    # the bad-cache condition without bypassing queue ownership or SQL state.
    paths=[str((world.state/'companies'/('acme'+ext)).resolve()) for ext in ('.json','.md')]
    workflow.Workflow(world.job).run('research',lambda:{'code':0},inputs=inputs,outputs=paths,log=lambda _:None)


@pytest.mark.parametrize('version',[False,True])
def test_pipeline_refreshes_byte_unchanged_unsafe_previously_done_research(world,pipeline,version):
    bad_cache(world,'mismatched_md');cache_research_stage(world,version=version)
    result=pipeline.run.run(world.jd['source_url'],through='tailor',no_ats=True)
    assert result.state=='tailored' and pipeline.calls==['research','tailor']
    assert research.validated_cached_markdown('Acme',expected_slug='acme')
    stage=workflow.Workflow(world.job).stage('research')
    assert stage['status']=='done' and stage['inputs']['research_identity_version']==research.RESEARCH_IDENTITY_VERSION


def test_pipeline_rejects_nominally_successful_research_that_leaves_invalid_pair(world,pipeline):
    bad_cache(world,'mismatched_md');pipeline.refresh['valid']=False
    result=pipeline.run.run(world.jd['source_url'],through='tailor')
    assert result.state=='failed' and result.code and 'research' in result.note.lower()
    assert pipeline.calls==['research'] and workflow.Workflow(world.job).stage('research')['status']=='failed'


def test_valid_research_reuses_normally_but_a_new_gate_version_revalidates(world,pipeline,monkeypatch):
    write_profile(world.state);cache_research_stage(world,version=True)
    assert pipeline.run.run(world.jd['source_url'],through='tailor').state=='tailored'
    assert pipeline.calls==['tailor']
    monkeypatch.setattr(research,'RESEARCH_IDENTITY_VERSION',research.RESEARCH_IDENTITY_VERSION+1)
    assert pipeline.run.run(world.jd['source_url'],through='tailor').state=='tailored'
    assert pipeline.calls==['tailor','research','tailor']


def test_json_only_valid_source_metadata_change_invalidates_both_document_workflows(tailor_world):
    job,calls=tailor_world;runner=CliRunner();command=['tailor',str(job),'acme','--no-ats']
    first=runner.invoke(main.app,command);assert first.exit_code==0,first.exception
    path=get_settings().state_dir/'companies/acme.json';before_md=path.with_suffix('.md').read_bytes()
    profile=json.loads(path.read_text());profile['sources']['1']['audit_note']='Same source, independently rechecked'
    path.write_text(json.dumps(profile))
    assert path.with_suffix('.md').read_bytes()==before_md
    assert research.validated_cached_markdown('Acme',expected_slug='acme')
    second=runner.invoke(main.app,command);assert second.exit_code==0,second.exception
    assert (calls['resume'],calls['cover'])==(2,2)


def test_apply_reuses_identity_bound_older_research_without_refreshing_sources(world, monkeypatch):
    """A week passing must not invalidate reviewed documents or rewrite sources."""
    from datetime import timedelta
    from jobagent.steps import apply
    from jobagent.tools import places
    path = write_profile(world.state)
    profile = research.CompanyProfile.model_validate_json(path.read_text())
    profile.researched_at = (datetime.now(UTC) - timedelta(days=research.CACHE_DAYS + 2)).isoformat()
    path.write_text(profile.model_dump_json())
    path.with_suffix('.md').write_text(research.render_md(profile))
    before = {p: p.read_bytes() for p in (path, path.with_suffix('.md'))}
    monkeypatch.setattr(apply.applicant, 'load', lambda: {})
    monkeypatch.setattr(apply.applicant, 'with_resume', lambda *args: {})
    monkeypatch.setattr(apply.applicant, 'degrees', lambda: [])
    monkeypatch.setattr(apply.forms, 'set_approved_aliases', lambda *args: None)
    monkeypatch.setattr(apply.referrals, 'contact_for_company', lambda *args: {})
    def forbidden(*args, **kwargs):
        pytest.fail('Filling cannot silently refresh research, call models or alter reviewed sources')
    monkeypatch.setattr(research, 'research', forbidden)
    monkeypatch.setattr(llm, 'writer', forbidden)
    monkeypatch.setattr(places, 'resolve_job', forbidden)
    context = apply.context(world.job, 'acme')
    assert context['COMPANY'] == before[path.with_suffix('.md')].decode()[:3000]
    assert all(p.read_bytes() == saved for p, saved in before.items())
    with pytest.raises(ValueError, match='research'):
        research.validated_cached_markdown('Acme')


@pytest.mark.parametrize('consumer', ['team_current', 'team_incremental', 'legacy', 'letter'])
def test_new_document_generation_still_rejects_older_research_before_models(world, monkeypatch, consumer):
    """Freshness remains a generation input policy, not an application-age limit."""
    from datetime import timedelta
    from jobagent.steps import multi_agent, tailor
    path = write_profile(world.state)
    profile = research.CompanyProfile.model_validate_json(path.read_text())
    profile.researched_at = (datetime.now(UTC) - timedelta(days=research.CACHE_DAYS + 2)).isoformat()
    path.write_text(profile.model_dump_json())
    path.with_suffix('.md').write_text(research.render_md(profile))
    def forbidden(*args, **kwargs):
        pytest.fail('New documents need current research before model calls')
    monkeypatch.setattr(llm, 'writer', forbidden)
    monkeypatch.setattr(llm, 'structured', forbidden)
    with pytest.raises(ValueError, match='research'):
        if consumer.startswith('team_'):
            multi_agent.run_job(world.job, 'acme', multi_agent.DEFAULT_MODELS, sites=(), log=lambda _: None,
                document_strategy='incremental' if consumer == 'team_incremental' else 'current')
        elif consumer == 'legacy':
            tailor.main(world.job, 'acme', ats=False, letter=False, log=lambda _: None)
        else:
            tailor.cover_letter(world.job, 'acme', log=lambda _: None)


def test_already_bound_generation_sources_can_cross_freshness_boundary(world, monkeypatch):
    """A stable start snapshot remains usable when the clock crosses seven days."""
    from datetime import timedelta
    path = write_profile(world.state)
    at_start = datetime.now(UTC)
    profile = research.CompanyProfile.model_validate_json(path.read_text())
    profile.researched_at = (at_start - timedelta(days=research.CACHE_DAYS) + timedelta(seconds=1)).isoformat()
    path.write_text(profile.model_dump_json())
    path.with_suffix('.md').write_text(research.render_md(profile))
    clock = [at_start]
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0] if tz else clock[0].replace(tzinfo=None)
    monkeypatch.setattr(research, 'datetime', Clock)
    bound = research.validated_cached_markdown('Acme')
    clock[0] += timedelta(seconds=2)
    assert research.validated_cached_markdown('Acme', require_fresh=False) == bound
    with pytest.raises(ValueError, match='research'):
        research.validated_cached_markdown('Acme')
