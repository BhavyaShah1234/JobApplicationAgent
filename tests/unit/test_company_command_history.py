"""Standalone commands bind company history before work, without live services."""

import json

import click
import pytest
import typer
from typer.testing import CliRunner

from jobagent import db, main
from jobagent.config import get_settings
from jobagent.tools import company_queue as C, queue_ingest as I


@pytest.fixture
def command_world(tmp_path,monkeypatch):
    # Do not replace get_settings: lazy imports retain that function reference.
    for name in ('state','data','outputs'):
        path=tmp_path/name;path.mkdir()
        monkeypatch.setenv(name.upper()+'_DIR',str(path))
    get_settings.cache_clear()
    settings=get_settings()
    directory=settings.outputs_dir/'acme'/'R-1';directory.mkdir(parents=True)
    source='https://jobs.example.test/acme/R-1'
    jd={'company':'Acme','title':'Software Engineer','source_url':source}
    (directory/'jd.json').write_text(json.dumps(jd))
    conn=I.connect(settings)
    with conn:
        cid=C.identity(conn,'Acme')
        jid=conn.execute("INSERT INTO jobs(url,company,company_id,title,status) VALUES(?,'Acme',?,'Software Engineer','queued')",(source,cid)).lastrowid
    conn.close()
    try:
        yield settings,directory,jd,cid,jid
    finally:
        get_settings.cache_clear()


def snapshot(settings):
    c=db.connect(settings.state_dir/'jobs.sqlite')
    try:
        return {'companies':[dict(r) for r in c.execute('SELECT * FROM companies ORDER BY id')],
                'jobs':[dict(r) for r in c.execute('SELECT * FROM jobs ORDER BY id')],
                'applications':[dict(r) for r in c.execute('SELECT * FROM applications ORDER BY id')]}
    finally:c.close()


def test_known_standalone_source_marks_existing_opening_without_new_identity(command_world):
    settings,directory,_,cid,jid=command_world
    main._note_company_work(directory)
    main._note_company_work(directory)
    state=snapshot(settings)
    assert len(state['companies'])==1 and len(state['jobs'])==1
    assert state['jobs'][0]['id']==jid and state['jobs'][0]['company_id']==cid
    assert state['jobs'][0]['company_work_started']==1
    assert state['jobs'][0]['status']=='queued'
    assert not state['applications']


def test_original_source_and_recorded_apply_alias_bind_same_job(command_world):
    settings,directory,jd,cid,jid=command_world
    alias='https://apply.example.test/positions/R-1'
    conn=db.connect(settings.state_dir/'jobs.sqlite')
    db.record_url_alias(conn,alias,jd['source_url']);conn.close()
    jd['source_url']=alias;jd['apply_url']='https://jobs.example.test/acme/R-1?utm_source=referral'
    (directory/'jd.json').write_text(json.dumps(jd))
    main._note_company_work(directory)
    state=snapshot(settings)
    assert len(state['jobs'])==1
    assert state['jobs'][0]['id']==jid and state['jobs'][0]['company_id']==cid
    assert state['jobs'][0]['url']=='https://jobs.example.test/acme/R-1'
    assert state['jobs'][0]['company_work_started']==1


def test_suppressed_company_causes_exit_without_history_mutation(command_world):
    settings,directory,_,cid,_=command_world
    conn=I.connect(settings)
    with conn:C.remove(conn,[cid])
    conn.close();before=snapshot(settings)
    with pytest.raises(typer.Exit) as stopped:main._note_company_work(directory)
    assert stopped.value.exit_code==1
    assert snapshot(settings)==before


@pytest.mark.parametrize('stage',['apply','submit'])
def test_lock_job_stops_removed_company_before_workflow_or_stage(command_world,monkeypatch,stage):
    settings,directory,_,cid,_=command_world
    conn=I.connect(settings)
    with conn:C.remove(conn,[cid])
    conn.close();before=snapshot(settings)
    monkeypatch.setattr('jobagent.tools.workflow.Workflow',lambda *_:pytest.fail('removed company reached stage workflow'))
    with click.Context(click.Command('private-test')) as ctx:
        with pytest.raises(typer.Exit):main._lock_job(ctx,str(directory),stage)
    assert snapshot(settings)==before


def test_tailor_command_stops_before_generation_for_removed_company(command_world,monkeypatch):
    settings,directory,_,cid,_=command_world
    conn=I.connect(settings)
    with conn:C.remove(conn,[cid])
    conn.close();before=snapshot(settings)
    monkeypatch.setattr(main,'runlog',lambda *args:lambda _:None)
    monkeypatch.setattr('jobagent.tools.availability.known',lambda _:None)
    monkeypatch.setattr('jobagent.steps.tailor.main',lambda *a,**k:pytest.fail('removed company reached writer'))
    monkeypatch.setattr('jobagent.steps.tailor.cover_letter',lambda *a,**k:pytest.fail('removed company reached letter writer'))
    result=CliRunner().invoke(main.app,['tailor',str(directory),'acme','--no-ats'])
    assert result.exit_code==1 and 'removed globally' in result.output
    assert snapshot(settings)==before


@pytest.mark.parametrize('value',['',None,'unknown','Unknown Inc.'])
def test_unknown_or_missing_company_does_not_invent_history(command_world,value):
    settings,directory,jd,_,_=command_world
    jd['company']=value;(directory/'jd.json').write_text(json.dumps(jd))
    before=snapshot(settings)
    main._note_company_work(directory)
    assert snapshot(settings)==before


@pytest.mark.parametrize('jd',[
    {'company':'New Employer','title':'Role'},
    {'company':'New Employer','source_url':''},
    {'company':'New Employer','source_url':'not-a-job-url'},
    {'company':'New Employer','source_url':42},
    {'company':'New Employer','source_url':['https://example.test/job']},
    {'company':'New Employer','source_url':'javascript:alert(1)'},
])
def test_missing_or_unusable_url_does_not_invent_legacy_queue_rows(command_world,jd):
    settings,directory,*_=command_world
    (directory/'jd.json').write_text(json.dumps(jd))
    before=snapshot(settings)
    main._note_company_work(directory)
    assert snapshot(settings)==before
