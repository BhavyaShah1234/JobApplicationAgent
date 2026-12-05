"""Company/opening HTTP contracts against private real servers and SQLite state."""

import http.client
import json
import sqlite3
import threading
from urllib.parse import urlencode

import pytest

from jobagent.config import Settings
from jobagent.dashboard.server import make_server
from jobagent.tools import company_queue as C, queue_ingest as I


@pytest.fixture
def api(tmp_path):
    settings=Settings(state_dir=tmp_path/'state',data_dir=tmp_path/'data',outputs_dir=tmp_path/'outputs')
    settings.data_dir.mkdir()
    conn=I.connect(settings)
    with conn:
        acme=C.identity(conn,'Acme')
        beta=C.identity(conn,'Beta Labs')
        for cid,name,title,status,req in [(acme,'Acme','Backend Engineer','queued','AC-1'),
                                           (acme,'Acme','ML Engineer','failed','AC-2'),
                                           (beta,'Beta Labs','Platform Engineer','queued','BE-1')]:
            conn.execute('INSERT INTO jobs(url,company,company_id,title,status,req_id,role_id,source,jd_json,jd_text) VALUES(?,?,?,?,?,?,?,?,?,?)',
                         (f'https://jobs.example.test/{req}',name,cid,title,status,req,'swe','discovery','{"private":"RAW_JD_SENTINEL"}','RAW_JD_SENTINEL'))
    conn.close()
    servers=[]
    def start(read_only=False,other_settings=None):
        s=make_server(other_settings or settings,'127.0.0.1',0,read_only=read_only,novnc_url='')
        t=threading.Thread(target=s.serve_forever,daemon=True);t.start();servers.append((s,t));return s
    server=start()
    yield settings,server,start,acme,beta
    for s,t in servers:
        s.shutdown();s.server_close();t.join(timeout=5)


def request(server,path,method='GET',body=None,*,authenticated=True,guard=True,origin=None,host=None):
    connection=http.client.HTTPConnection('127.0.0.1',server.server_address[1],timeout=10)
    headers={}
    if authenticated:headers['Cookie']='jobagent_dashboard='+server.token
    if host:headers['Host']=host
    if method=='POST':
        headers['Content-Type']='application/json'
        if guard:headers['X-Dashboard']='1'
        headers['Origin']=origin or f'http://127.0.0.1:{server.server_address[1]}'
    try:
        connection.request(method,path,body=json.dumps(body) if body is not None else None,headers=headers)
        response=connection.getresponse();raw=response.read().decode()
        try:payload=json.loads(raw)
        except ValueError:payload=raw
        return response.status,payload
    finally:connection.close()


def test_pause_is_independent_of_removal_and_enforced_at_claim(api):
    from jobagent.tools import jobqueue as Q
    settings,server,_,acme,beta=api
    status,body=request(server,'/api/queue/companies/pause','POST',{'ids':[acme],'paused':True})
    assert status==200 and body=={'paused':True,'changed':1}
    conn=I.connect(settings)
    try:
        claimed=Q.claim(conn,'worker')
        assert claimed['company_id']==beta
        assert Q.claim(conn,'other') is None
        assert I.status(settings,company_ids=[acme])['startable']==0
        assert conn.execute('SELECT status FROM companies WHERE id=?',(acme,)).fetchone()[0]!='removed'
        assert request(server,'/api/queue/companies/pause','POST',{'ids':[acme],'paused':False})[0]==200
        assert Q.claim(conn,'resumed')['company_id']==acme
    finally:conn.close()


@pytest.mark.parametrize('value',[None,1,'yes',[]])
def test_pause_rejects_nonboolean_values(api,value):
    _,server,_,acme,_=api
    assert request(server,'/api/queue/companies/pause','POST',{'ids':[acme],'paused':value})[0]==400


def test_pause_requires_authenticated_writable_dashboard(api):
    _,server,start,acme,_=api
    body={'ids':[acme],'paused':True}
    assert request(server,'/api/queue/companies/pause','POST',body,authenticated=False)[0]==401
    assert request(start(True),'/api/queue/companies/pause','POST',body)[0]==403


def test_scoped_start_cannot_fall_through_to_another_company(api,monkeypatch):
    from jobagent.dashboard import server as S
    settings,server,_,acme,beta=api
    launches=[]
    monkeypatch.setattr(S,'_launch',lambda settings,args,*rest:(launches.append(args) or (123,'private',['jobagent',*args])))
    status,body=request(server,'/api/queue/start','POST',{'through':'scrape','company_ids':[acme]})
    assert status==200 and launches[0][-2:]==['--company-id',str(acme)]
    assert request(server,'/api/queue/companies/pause','POST',{'ids':[acme],'paused':True})[0]==200
    assert request(server,'/api/queue/start','POST',{'through':'scrape','company_ids':[acme]})[0]==400
    assert len(launches)==1
    assert I.status(settings,company_ids=[beta])['startable']==1


def test_authenticated_company_search_and_server_pagination(api):
    _,server,_,acme,beta=api
    status,body=request(server,'/api/queue/companies?limit=1&offset=0')
    assert status==200 and body['total']==2 and len(body['items'])==1
    assert (body['limit'],body['offset'])==(1,0)
    status,second=request(server,'/api/queue/companies?limit=1&offset=1')
    assert status==200 and second['total']==2
    assert body['items'][0]['id']!=second['items'][0]['id']
    status,filtered=request(server,'/api/queue/companies?q=ACME')
    assert status==200 and filtered['total']==1
    assert filtered['items'][0]['id']==acme and filtered['items'][0]['opening_count']==2
    assert request(server,'/api/queue/companies?q=%25')[1]['total']==0


def test_opening_search_company_status_and_pagination(api):
    _,server,_,acme,_=api
    query=urlencode({'company_id':acme,'status':'queued','q':'AC-1','limit':1})
    status,body=request(server,'/api/queue/openings?'+query)
    assert status==200 and body['total']==1
    assert body['items'][0]['title']=='Backend Engineer'
    assert body['items'][0]['company_id']==acme
    assert request(server,f'/api/queue/openings?company_id={acme}&limit=1&offset=1')[1]['total']==2
    assert request(server,'/api/queue/openings?company_id=999999')[1]['total']==0
    assert request(server,'/api/queue/openings?q=Beta')[1]['total']==1


@pytest.mark.parametrize('path',[
    '/api/queue/companies?limit=0','/api/queue/companies?limit=101',
    '/api/queue/companies?limit=oops','/api/queue/openings?offset=-1',
    '/api/queue/openings?company_id=0','/api/queue/openings?company_id=nope',
    '/api/queue/openings?status='+('x'*41),'/api/queue/companies?q='+('x'*201),
])
def test_invalid_query_parameters_are_json_errors(api,path):
    _,server,*_=api
    status,body=request(server,path)
    assert status==400 and isinstance(body.get('error'),str)


@pytest.mark.parametrize('path',['/api/queue/companies','/api/queue/openings'])
def test_queue_levels_require_authentication_and_local_host(api,path):
    _,server,*_=api
    assert request(server,path,authenticated=False)[0]==401
    assert request(server,path,host='attacker.example')[0]==403


def test_opening_payload_does_not_expose_raw_jd(api):
    _,server,*_=api
    status,body=request(server,'/api/queue/openings')
    assert status==200 and body['total']==3
    assert 'RAW_JD_SENTINEL' not in json.dumps(body)
    assert all('jd_json' not in x and 'jd_text' not in x for x in body['items'])


def test_unresolved_and_late_legacy_rows_are_read_without_mutation(api):
    settings,server,_,acme,_=api
    conn=I.connect(settings)
    with conn:
        conn.execute("INSERT INTO jobs(url,company,status,source) VALUES('https://jobs.example.test/unresolved',NULL,'queued','pasted')")
        conn.execute("INSERT INTO jobs(url,company,status,source) VALUES('https://jobs.example.test/legacy','Acme Inc.','failed','pasted')")
    before=[tuple(r) for r in conn.execute('SELECT id,company_id,status FROM jobs ORDER BY id')]
    conn.close()
    status,body=request(server,'/api/queue/openings?q=unresolved')
    assert status==200 and body['total']==1 and body['items'][0]['company_id'] is None
    status,body=request(server,f'/api/queue/openings?company_id={acme}&q=legacy')
    assert status==200 and body['total']==1 and body['items'][0]['company_id'] is None
    status,companies=request(server,'/api/queue/companies?q=Acme')
    assert status==200 and companies['items'][0]['opening_count']==3
    raw=sqlite3.connect(settings.state_dir/'jobs.sqlite')
    try:assert raw.execute('SELECT id,company_id,status FROM jobs ORDER BY id').fetchall()==before
    finally:raw.close()


def test_unmigrated_readonly_state_reports_migration_without_mutating(api,tmp_path):
    _,_,start,*_=api
    settings=Settings(state_dir=tmp_path/'old-state',data_dir=tmp_path/'old-data',outputs_dir=tmp_path/'old-outputs')
    settings.state_dir.mkdir()
    path=settings.state_dir/'jobs.sqlite'
    conn=sqlite3.connect(path);conn.execute('CREATE TABLE jobs(id INTEGER PRIMARY KEY,url TEXT)');conn.commit();conn.close()
    server=start(True,settings)
    for endpoint in ('companies','openings'):
        status,body=request(server,'/api/queue/'+endpoint)
        assert status==200 and body['migration_required'] is True and body['items']==[]
    conn=sqlite3.connect(path)
    try:assert conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()==[('jobs',)]
    finally:conn.close()


def test_remove_preview_is_read_only_then_global_remove_preserves_other_company(api):
    settings,server,_,acme,beta=api
    status,preview=request(server,'/api/queue/companies/preview','POST',{'ids':[acme]})
    assert status==200 and preview['opening_count']==2 and preview['pending_count']==2
    conn=I.connect(settings)
    assert conn.execute('SELECT status FROM companies WHERE id=?',(acme,)).fetchone()[0]=='pending'
    conn.close()
    status,body=request(server,'/api/queue/companies/remove','POST',{'ids':[acme]})
    assert status==200 and body['removed']==1
    conn=I.connect(settings)
    try:
        assert conn.execute('SELECT status FROM companies WHERE id=?',(acme,)).fetchone()[0]=='removed'
        assert conn.execute('SELECT status FROM companies WHERE id=?',(beta,)).fetchone()[0]=='pending'
        assert conn.execute("SELECT count(*) FROM jobs WHERE company_id=? AND status='cancelled'",(acme,)).fetchone()[0]==2
        assert conn.execute("SELECT count(*) FROM jobs WHERE company_id=? AND status='queued'",(beta,)).fetchone()[0]==1
    finally:conn.close()


@pytest.mark.parametrize('action',['preview','remove','restore'])
def test_company_actions_require_auth_same_site_guard_and_writable_mode(api,action):
    _,server,start,acme,_=api
    path='/api/queue/companies/'+action
    assert request(server,path,'POST',{'ids':[acme]},authenticated=False)[0]==401
    assert request(server,path,'POST',{'ids':[acme]},guard=False)[0]==403
    assert request(server,path,'POST',{'ids':[acme]},origin='https://attacker.example')[0]==403
    assert request(start(True),path,'POST',{'ids':[acme]})[0]==403
    assert request(server,path,'POST',{'ids':[True]})[0]==400


def test_restore_does_not_schedule_unselected_pending_company(api):
    settings,server,_,acme,beta=api
    assert request(server,'/api/queue/companies/remove','POST',{'ids':[acme]})[0]==200
    status,body=request(server,'/api/queue/companies/restore','POST',{'ids':[acme]})
    assert status==200 and body['restored']==1
    conn=I.connect(settings)
    try:
        scheduled=[r[0] for r in conn.execute("SELECT company_id FROM queue_requests WHERE status='pending'")]
        assert scheduled==[acme] and beta not in scheduled
    finally:conn.close()


@pytest.mark.parametrize('application_state',['filled','submission_in_progress','submission_unknown','submitted','confirmed'])
def test_remove_inflight_preserves_application_and_owner_until_boundary(api,application_state):
    settings,server,_,acme,_=api
    conn=I.connect(settings)
    with conn:
        job=conn.execute('SELECT id,url FROM jobs WHERE company_id=? ORDER BY id LIMIT 1',(acme,)).fetchone()
        conn.execute("UPDATE jobs SET status='running',claimed_by='native-owner',company_work_started=1 WHERE id=?",(job['id'],))
        conn.execute('INSERT INTO applications(job_id,job_dir,url,company,state) VALUES(?,?,?,?,?)',
                     (job['id'],'outputs/acme/test',job['url'],'Acme',application_state))
    conn.close()
    status,body=request(server,'/api/queue/companies/remove','POST',{'ids':[acme]})
    assert status==200 and job['id'] in body['cancellation_requested']
    conn=I.connect(settings)
    try:
        row=conn.execute('SELECT * FROM jobs WHERE id=?',(job['id'],)).fetchone()
        assert row['status']=='running' and row['claimed_by']=='native-owner' and row['company_cancel_requested']==1
        assert conn.execute('SELECT state FROM applications WHERE job_id=?',(job['id'],)).fetchone()[0]==application_state
    finally:conn.close()
