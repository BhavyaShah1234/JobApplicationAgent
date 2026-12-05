"""Normal run-input orchestration uses durable company imports, without live sites."""

from types import SimpleNamespace

import pytest

from jobagent import db
from jobagent.config import get_settings
from jobagent.tools import company_queue as C, multi_input as M, queue_ingest as I
from jobagent.tools.pipeline import PipelineResult


@pytest.fixture
def world(tmp_path,monkeypatch):
    # Keep the real cached getter: modules imported during this fixture bind it
    # by reference, so replacing the function leaks a stale fixture into later tests.
    for name in ('state','data','outputs'):
        path=tmp_path/name;path.mkdir()
        monkeypatch.setenv(name.upper()+'_DIR',str(path))
    monkeypatch.setenv('PACING_MAX_PER_COMPANY','100')
    get_settings.cache_clear()
    settings=get_settings()
    calls=[]
    class Pipeline:
        def __init__(self,conn=None,settings=None,log=print):pass
        def run(self,url,*,through,**options):
            calls.append((url,through,options))
            return PipelineResult('scraped' if through=='scrape' else 'filled')
    monkeypatch.setattr('jobagent.tools.pipeline.Pipeline',Pipeline)
    def discover(names):
        conn=I.connect(settings)
        try:
            for name in names:
                cid=C.identity(conn,name)
                conn.execute("INSERT OR IGNORE INTO jobs(url,company,company_id,company_slug,title,status,source) VALUES(?,?,?,?,?,'queued','discovery')",
                             (f'https://jobs.example.test/{name}',name,cid,name.lower(),'Engineer'))
            conn.commit()
        finally:conn.close()
        return [SimpleNamespace(company=n,counts={'queued':1},listings=1,note='') for n in names]
    try:
        yield settings,calls,discover
    finally:
        get_settings.cache_clear()


def run(inputs,discover,**kwargs):
    return M.run_inputs(inputs,through=kwargs.pop('through','scrape'),limit=50,discover=discover,log=lambda _:None,**kwargs)


def test_normal_run_imports_four_files_once_and_builds_ten_company_items(world,tmp_path,monkeypatch):
    settings,calls,discover=world
    files=[];names=[f'Tech{i}' for i in range(10)];at=0
    for number,size in enumerate([1,2,3,4]):
        path=tmp_path/f'group-{number}.csv';path.write_text('company\n'+'\n'.join(names[at:at+size])+'\n');files.append(str(path));at+=size
    count=[];original=I._route
    def route(*args,**kwargs):count.append(args[0]);return original(*args,**kwargs)
    monkeypatch.setattr(I,'_route',route)
    result=run(files,discover)
    assert not M.exit_code(result),result
    assert count==files
    conn=I.connect(settings)
    try:
        assert conn.execute('SELECT count(*) FROM companies').fetchone()[0]==10
        assert conn.execute('SELECT count(*) FROM queue_import_audit').fetchone()[0]==4
        assert conn.execute('SELECT count(*) FROM jobs WHERE company_id IS NOT NULL').fetchone()[0]==10
        assert len(calls)==10
    finally:conn.close()
    assert all(__import__('pathlib').Path(p).exists() for p in files)


def test_selected_companies_do_not_process_unrelated_queue_or_refresh(world):
    settings,calls,discover=world
    conn=I.connect(settings)
    try:
        _,other,_=C.register(conn,'Other')
        conn.execute("UPDATE companies SET status='done',refresh_pending=1 WHERE id=?",(other,))
        conn.commit()
    finally:conn.close()
    result=run(['Acme'],discover)
    assert not M.exit_code(result),result
    assert len(calls)==1 and 'Acme' in calls[0][0]
    conn=I.connect(settings)
    try:
        company=conn.execute('SELECT * FROM companies WHERE id=?',(other,)).fetchone()
        assert company['status']=='done' and company['refresh_pending']==1
        assert not conn.execute('SELECT 1 FROM queue_requests WHERE company_key=?',('other',)).fetchone()
    finally:conn.close()


def test_completed_discovery_with_unstarted_openings_is_merged_without_rescan(world):
    settings,calls,_=world
    conn=I.connect(settings)
    try:
        _,cid,_=C.register(conn,'Acme')
        C.mark_discovery(conn,cid,'done')
        conn.execute("INSERT INTO jobs(url,company,company_id,company_slug,status,source) VALUES('https://jobs.example.test/existing','Acme',?,'acme','queued','discovery')",(cid,))
        conn.commit()
    finally:conn.close()
    result=run(['Acme'],lambda _:pytest.fail('completed unstarted company must not rescan'))
    assert not M.exit_code(result),result
    assert [x[0] for x in calls]==['https://jobs.example.test/existing']


def test_active_company_duplicate_defers_refresh_but_existing_pending_work_can_continue(world):
    settings,calls,_=world
    conn=I.connect(settings)
    try:
        _,cid,_=C.register(conn,'Acme')
        C.mark_discovery(conn,cid,'done')
        conn.execute("INSERT INTO jobs(url,company,company_id,company_slug,status,source,company_work_started,deferred_at) VALUES('https://jobs.example.test/paused','Acme',?,'acme','blocked','discovery',1,'2026-12-05')",(cid,))
        conn.execute("INSERT INTO jobs(url,company,company_id,company_slug,status,source) VALUES('https://jobs.example.test/pending','Acme',?,'acme','queued','discovery')",(cid,))
        conn.commit()
    finally:conn.close()
    result=run(['Acme'],lambda _:pytest.fail('active company refresh must wait'))
    assert not M.exit_code(result),result
    assert [x[0] for x in calls]==['https://jobs.example.test/pending']
    conn=I.connect(settings)
    try:assert conn.execute('SELECT refresh_pending FROM companies WHERE id=?',(cid,)).fetchone()[0]==1
    finally:conn.close()


def test_suppressed_company_is_neither_discovered_nor_worked(world):
    settings,calls,_=world
    conn=I.connect(settings)
    try:
        _,cid,_=C.register(conn,'Acme')
        C.remove(conn,[cid]);conn.commit()
    finally:conn.close()
    result=run(['Acme'],lambda _:pytest.fail('removed company must not rediscover'))
    assert M.exit_code(result) and not calls


def test_single_url_submit_keeps_existing_pipeline_approval_path_for_filled_record(world):
    settings,calls,_=world
    url='https://jobs.example.test/draft'
    conn=I.connect(settings)
    try:
        cid=C.identity(conn,'Acme')
        jid=conn.execute("INSERT INTO jobs(url,company,company_id,status,source) VALUES(?,'Acme',?,'filled','pasted')",(url,cid)).lastrowid
        conn.execute("INSERT INTO applications(job_id,job_dir,url,state) VALUES(?,'outputs/acme/draft',?,'filled')",(jid,url));conn.commit()
    finally:conn.close()
    result=run([url],lambda _:pytest.fail('URL must not discover'),through='submit')
    assert not M.exit_code(result),result
    assert calls==[(url,'submit',{})]


def test_company_batch_submit_is_clamped_to_apply(world):
    _,calls,discover=world
    result=run(['Acme'],discover,through='submit',ignore_eligibility=True,allow_desktop_submit=True)
    assert not M.exit_code(result),result
    assert len(calls)==1 and calls[0][1]=='apply'
    assert 'ignore_eligibility' not in calls[0][2] and 'allow_desktop_submit' not in calls[0][2]
