"""Two-level imports, runtime claims and server search using private local state."""
import csv
from types import SimpleNamespace

import pytest

from jobagent.config import Settings
from jobagent.dashboard import data
from jobagent.tools import company_queue as C, queue_ingest as I, jobqueue as Q
from jobagent.tools.matching import Match


def world(tmp_path):
    """Return isolated settings and a migrated queue connection."""
    settings = Settings(state_dir=tmp_path/'state', data_dir=tmp_path/'data', outputs_dir=tmp_path/'outputs', pacing_max_per_company=0)
    settings.data_dir.mkdir()
    return settings, I.connect(settings)


def test_four_csvs_extract_ten_companies_without_a_csv_queue(tmp_path):
    settings, conn = world(tmp_path)
    paths=[]; n=0
    for size in (1,2,3,4):
        path=settings.data_dir/f'{size}.csv'; paths.append(str(path))
        with path.open('w', newline='') as out:
            writer=csv.writer(out);writer.writerow(['company'])
            for _ in range(size):
                writer.writerow([f'Example Tech {n}']);n+=1
    result=I.add(conn,paths)
    assert result['counts']=={'added':10}
    assert conn.execute('SELECT count(*) FROM companies').fetchone()[0]==10
    assert conn.execute('SELECT count(*) FROM queue_import_audit').fetchone()[0]==4
    assert all(row['status']=='pending' for row in C.list_companies(conn))
    assert all(Path.exists() for Path in map(__import__('pathlib').Path, paths))
    I.add(conn,paths)
    assert conn.execute('SELECT count(*) FROM companies').fetchone()[0]==10
    assert conn.execute("SELECT count(*) FROM queue_requests WHERE status='pending'").fetchone()[0]==10
    conn.close()


def test_claimed_company_reimports_coalesce_and_do_not_restart_opening(tmp_path):
    settings,conn=world(tmp_path)
    I.add(conn,['Example Tech'])
    cid=conn.execute('SELECT id FROM companies').fetchone()[0]
    with conn:
        C.mark_discovery(conn,cid,'done')
        conn.execute("UPDATE queue_requests SET status='done'")
    Q.enqueue(conn,Q.Listing('Example Tech','Software Engineer','https://example.test/jobs/1'),Match('queued','regex','swe',1,''))
    row=Q.claim(conn,'worker')
    assert row and row['company_work_started']==1
    for _ in range(3):
        assert I.add(conn,['Example Tech'])['counts']=={'deferred_refresh':1}
    assert conn.execute('SELECT count(*) FROM companies').fetchone()[0]==1
    assert C.promote_refresh(conn)==0
    Q.finish(conn,row['url'],'worker','filled')
    with conn:
        assert C.promote_refresh(conn)==1
        assert C.promote_refresh(conn)==0
    assert conn.execute("SELECT count(*) FROM queue_requests WHERE status='pending'").fetchone()[0]==1
    assert conn.execute('SELECT status FROM jobs').fetchone()[0]=='filled'
    conn.close()


def test_suppression_prevents_claim_and_discovery_even_with_late_results(tmp_path):
    settings,conn=world(tmp_path)
    I.add(conn,['Example Tech'])
    listing=Q.Listing('Example Tech','Software Engineer','https://example.test/jobs/1')
    match=Match('queued','regex','swe',1,'')
    Q.enqueue(conn,listing,match)
    cid=conn.execute('SELECT id FROM companies').fetchone()[0]
    with conn:
        assert C.remove(conn,[cid],preview=True)['pending_count']==1
        assert C.remove(conn,[cid])['removed']==1
    assert Q.claim(conn,'worker') is None
    assert Q.enqueue(conn,Q.Listing('Example Tech','Other','https://example.test/jobs/2'),match)=='unchanged'
    assert I.add(conn,['Example Tech'])['counts']=={'refused':1}
    assert conn.execute('SELECT count(*) FROM jobs').fetchone()[0]==1
    conn.close()


def test_server_search_finds_openings_beyond_legacy_limit(tmp_path):
    settings,conn=world(tmp_path)
    with conn:
        cid=C.identity(conn,'Example Tech')
        for n in range(325):
            conn.execute("INSERT INTO jobs(url,company,title,status,company_id) VALUES (?,?,?,'queued',?)",(f'https://example.test/{n}','Example Tech',f'Engineer {n}',cid))
    result=data.queue_page(settings,'openings',{'q':['Engineer 0'],'company_id':[str(cid)]})
    assert result['total']==1 and result['items'][0]['title']=='Engineer 0'
    page=data.queue_page(settings,'openings',{'offset':['300'],'limit':['25']})
    assert page['total']==325 and len(page['items'])==25
    companies=data.queue_page(settings,'companies',{'q':['tech']})
    assert companies['total']==1 and companies['items'][0]['opening_count']==325
    conn.close()


def test_verified_alias_pacing_counts_unlinked_history_without_rewriting_it(tmp_path, monkeypatch):
    from jobagent.tools import referrals, pacing
    original = referrals.company_keys
    monkeypatch.setattr(referrals, 'company_keys', lambda name: {'adobe', 'adobesystems'} if referrals.company_key(name) in {'adobe', 'adobesystems'} else original(name))
    settings, conn = world(tmp_path)
    with conn:
        C.identity(conn, 'Adobe')
        jid = conn.execute("INSERT INTO jobs(url,company,status) VALUES('https://example.test/old','Adobe Systems','scraped')").lastrowid
        conn.execute("INSERT INTO applications(job_id,url,job_dir,company,state,filled_at) VALUES(?,'https://example.test/old','outputs/old','Adobe Systems','filled',strftime('%Y-%m-%dT%H:%M:%SZ','now'))", (jid,))
    before = tuple(conn.execute('SELECT * FROM jobs WHERE id=?', (jid,)).fetchone())
    Q.enqueue(conn, Q.Listing('Adobe', 'Engineer', 'https://example.test/new'), Match('queued','regex','swe',1,''))
    assert pacing.recent_counts(conn, 7) == {'adobe': 1}
    assert Q.claim(conn, 'worker', pace=(1,7)) is None
    assert tuple(conn.execute('SELECT * FROM jobs WHERE id=?', (jid,)).fetchone()) == before
    conn.close()


def test_claim_skips_removed_company_late_unlinked_row_and_takes_next_allowed(tmp_path):
    _,conn=world(tmp_path)
    try:
        with conn:
            removed=C.identity(conn,'Removed Tech')
            C.remove(conn,[removed])
            late=conn.execute("INSERT INTO jobs(url,company,status,source,match_score) VALUES('https://example.test/late-removed','Removed Tech Inc.','queued','pasted',1)").lastrowid
        Q.enqueue(conn,Q.Listing('Allowed Tech','Engineer','https://example.test/allowed'),Match('queued','regex','swe',0.1,''))
        claimed=Q.claim(conn,'native-worker')
        assert claimed is not None and claimed['url']=='https://example.test/allowed'
        late_row=conn.execute('SELECT * FROM jobs WHERE id=?',(late,)).fetchone()
        assert late_row['claimed_by'] is None and late_row['lease_until'] is None
        assert late_row['company_work_started']==0 and late_row['status']!='running'
        assert Q.claim(conn,'another-worker') is None
    finally:conn.close()


def test_claimable_deferred_excludes_cancel_requested_and_removed_fk_or_unlinked_rows(tmp_path):
    _,conn=world(tmp_path)
    try:
        with conn:
            allowed=C.identity(conn,'Allowed Tech')
            other=C.identity(conn,'Other Tech')
            removed=C.identity(conn,'Removed Tech')
            C.remove(conn,[removed])
            for url,name,cid,cancel in [
                ('allowed','Allowed Tech',allowed,0),
                ('other','Other Tech',other,0),
                ('cancelled','Allowed Tech',allowed,1),
                ('removed-fk','Removed Tech',removed,0),
                ('removed-null-fk','Removed Tech Inc.',None,0),
            ]:
                conn.execute("INSERT INTO jobs(url,company,company_id,status,deferred_at,company_cancel_requested) VALUES(?,?,?,'queued','2026-12-05T00:00:00Z',?)",
                             ('https://example.test/'+url,name,cid,cancel))
        assert Q.claimable_deferred(conn)==2
        assert Q.claimable_deferred(conn,companies=('allowed-tech',))==1
        assert Q.claimable_deferred(conn,companies=('removed-tech',))==0
        assert Q.claimable_deferred(conn,exclude=('allowed-tech',))==1
    finally:conn.close()


@pytest.mark.parametrize('app_state,expected',[
    ('filled','requeued'),('submitted','requeued'),('confirmed','requeued'),
    ('submission_unknown','deferred_refresh'),('submission_in_progress','deferred_refresh'),
])
def test_legacy_scraped_application_reimport_respects_completion_without_rewriting_history(tmp_path,app_state,expected):
    _,conn=world(tmp_path)
    try:
        I.add(conn,['Example Tech'])
        cid=conn.execute('SELECT id FROM companies').fetchone()[0]
        with conn:
            C.mark_discovery(conn,cid,'done')
            conn.execute("UPDATE queue_requests SET status='done'")
            jid=conn.execute("INSERT INTO jobs(url,company,title,status) VALUES('https://example.test/legacy-app','Example Tech','Engineer','scraped')").lastrowid
            aid=conn.execute("INSERT INTO applications(job_id,url,job_dir,company,state) VALUES(?,'https://example.test/legacy-app','outputs/example/legacy','Example Tech',?)",(jid,app_state)).lastrowid
        job_before=tuple(conn.execute('SELECT * FROM jobs WHERE id=?',(jid,)).fetchone())
        app_before=tuple(conn.execute('SELECT * FROM applications WHERE id=?',(aid,)).fetchone())
        result=I.add(conn,['Example Tech'])
        assert result['counts']=={('added' if expected=='requeued' else expected):1}
        assert conn.execute('SELECT count(*) FROM companies').fetchone()[0]==1
        assert tuple(conn.execute('SELECT * FROM jobs WHERE id=?',(jid,)).fetchone())==job_before
        assert tuple(conn.execute('SELECT * FROM applications WHERE id=?',(aid,)).fetchone())==app_before
        pending=conn.execute("SELECT count(*) FROM queue_requests WHERE status='pending'").fetchone()[0]
        assert pending==(1 if expected=='requeued' else 0)
        assert conn.execute('SELECT refresh_pending FROM companies WHERE id=?',(cid,)).fetchone()[0]==(1 if expected=='deferred_refresh' else 0)
    finally:conn.close()


def test_discovery_completion_cannot_resurrect_a_cancelled_request(tmp_path):
    settings,conn=world(tmp_path)
    try:
        I.add(conn,['Example Tech'])
        request=conn.execute('SELECT * FROM queue_requests').fetchone()
        with conn:
            conn.execute("UPDATE queue_requests SET status='running' WHERE id=?",(request['id'],))
            C.remove(conn,[request['company_id']])
        I._mark_request(conn,request['id'],'done','late collector returned')
        assert conn.execute('SELECT status FROM queue_requests').fetchone()[0]=='cancelled'
        assert conn.execute('SELECT status FROM companies').fetchone()[0]=='removed'
    finally:conn.close()


def test_conflicting_alias_inputs_do_not_abort_unrelated_siblings(tmp_path,monkeypatch):
    from jobagent.tools import referrals
    monkeypatch.setattr(referrals,'company_keys',lambda name: {'adobe','adobesystems'} if referrals.company_key(name) in {'adobe','adobesystems'} else {referrals.company_key(name)})
    _,conn=world(tmp_path)
    try:
        with conn:
            conn.execute("INSERT INTO companies(company,company_key) VALUES('Adobe','adobe')")
            conn.execute("INSERT INTO companies(company,company_key) VALUES('Adobe Systems','adobe-systems')")
        result=I.add(conn,['Adobe','Adobe','Unaffiliated Tech'])
        assert result['counts']=={'invalid':2,'added':1}
        assert conn.execute("SELECT 1 FROM companies WHERE company='Unaffiliated Tech'").fetchone()
        assert conn.execute('SELECT count(*) FROM companies').fetchone()[0]==3
    finally:conn.close()


def test_process_scope_and_pause_do_not_touch_other_company_work(tmp_path):
    from jobagent.tools.pipeline import PipelineResult
    settings,conn=world(tmp_path)
    I.add(conn,['Allowed Tech','Other Tech','Paused Tech'])
    identities={r['company']:r['id'] for r in conn.execute('SELECT * FROM companies')}
    with conn:
        C.set_paused(conn,[identities['Paused Tech']],True)
    for name in identities:
        Q.enqueue(conn,Q.Listing(name,'Engineer','https://example.test/'+Q.slug(name)),Match('queued','regex','swe',1,''))
    discovery=[];worked=[]
    def discover(names):
        discovery.extend(names)
        return [SimpleNamespace(company=n,listings=1,counts={'queued':1},note='') for n in names]
    class Pipeline:
        def run(self,url,**kwargs):
            worked.append(url)
            return PipelineResult('scraped')
    try:
        result=I.process(settings,through='scrape',company_ids=[identities['Allowed Tech'],identities['Paused Tech']],pipeline=Pipeline(),discover=discover,log=lambda _:None)
        assert discovery==['Allowed Tech']
        assert worked==['https://example.test/allowed-tech']
        assert result['done']==1
        assert conn.execute("SELECT status FROM queue_requests WHERE company='Other Tech'").fetchone()[0]=='pending'
        assert conn.execute("SELECT status FROM queue_requests WHERE company='Paused Tech'").fetchone()[0]=='pending'
        assert conn.execute("SELECT status FROM jobs WHERE company='Other Tech'").fetchone()[0]=='queued'
        assert conn.execute("SELECT status FROM jobs WHERE company='Paused Tech'").fetchone()[0]=='queued'
    finally:conn.close()


def test_scoped_queue_status_searches_beyond_the_request_display_limit(tmp_path):
    settings,conn=world(tmp_path)
    try:
        with conn:
            for n in range(105):
                cid=C.identity(conn,f'Status Fixture {n}')
                C._schedule(conn,conn.execute('SELECT * FROM companies WHERE id=?',(cid,)).fetchone())
                if n==0:
                    first=cid
        scoped=I.status(settings,company_ids=[first])
        assert scoped['startable']==1 and len(scoped['requests'])==1
        assert scoped['requests'][0]['company_id']==first
        assert I.status(settings)['startable']==105
    finally:conn.close()


def test_restored_company_allows_explicit_readd_of_unstarted_pasted_opening(tmp_path):
    settings,conn=world(tmp_path)
    try:
        I.add(conn,['Example Tech'])
        cid=conn.execute('SELECT id FROM companies').fetchone()[0]
        url='https://example.test/pasted'
        with conn:
            jid=conn.execute("INSERT INTO jobs(url,company,company_id,status,source) VALUES(?,'Example Tech',?,'queued','pasted')",(url,cid)).lastrowid
            C.remove(conn,[cid])
        assert I.add(conn,[url])['counts']=={'refused':1}
        with conn:C.restore(conn,[cid])
        assert conn.execute('SELECT status FROM jobs WHERE id=?',(jid,)).fetchone()[0]=='cancelled'
        assert I.add(conn,[url])['counts']=={'requeued':1}
        row=conn.execute('SELECT * FROM jobs WHERE id=?',(jid,)).fetchone()
        assert row['status']=='queued' and not row['company_cancel_requested']
        assert row['company_id']==cid
    finally:conn.close()


def test_import_during_standalone_opening_defers_even_before_first_discovery(tmp_path):
    _,conn=world(tmp_path)
    try:
        Q.enqueue(conn,Q.Listing('Example Tech','Engineer','https://example.test/direct'),Match('queued','regex','swe',1,''))
        row=Q.claim(conn,'standalone-worker')
        assert row and not conn.execute('SELECT 1 FROM queue_requests').fetchone()
        assert I.add(conn,['Example Tech'])['counts']=={'deferred_refresh':1}
        assert not conn.execute('SELECT 1 FROM queue_requests').fetchone()
        Q.finish(conn,row['url'],'standalone-worker','filled')
        with conn:assert C.promote_refresh(conn)==1
        assert conn.execute("SELECT count(*) FROM queue_requests WHERE status='pending'").fetchone()[0]==1
    finally:conn.close()
