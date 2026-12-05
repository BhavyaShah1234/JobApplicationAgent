"""Company identity and removal tests, with private databases and no live actors."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from jobagent.tools import company_queue as C


@pytest.fixture
def conn(tmp_path):
    connection = sqlite3.connect(tmp_path / 'companies.sqlite')
    connection.row_factory = sqlite3.Row
    connection.executescript('''
        CREATE TABLE jobs(id INTEGER PRIMARY KEY,url TEXT UNIQUE,company TEXT,status TEXT,claimed_by TEXT,deferred_at TEXT);
        CREATE TABLE applications(id INTEGER PRIMARY KEY,job_id INTEGER, url TEXT,state TEXT);
        CREATE TABLE queue_requests(id INTEGER PRIMARY KEY, company TEXT,company_key TEXT,source TEXT,status TEXT,note TEXT);
        CREATE UNIQUE INDEX one_open_company_request ON queue_requests(company_key) WHERE status IN ('pending','running');
    ''')
    C.ensure_schema(connection)
    yield connection
    connection.close()


def job(conn, cid, status='queued', claim=None, started=0, deferred=None):
    number = conn.execute('SELECT count(*) FROM jobs').fetchone()[0] + 1
    return conn.execute('INSERT INTO jobs(url,company,company_id,status,claimed_by,company_work_started,deferred_at) VALUES(?,?,?,?,?,?,?)',
                        (f'https://jobs.example.test/{number}','Acme',cid,status,claim,started,deferred)).lastrowid


def test_duplicate_imports_share_identity_and_retain_sources(conn):
    first = C.register(conn,'Acme, Inc.','first.csv row 1')
    second = C.register(conn,'acme','second.csv row 3')
    assert first[0] == 'added' and second[0] == 'already' and first[1] == second[1]
    assert conn.execute('SELECT count(*) FROM companies').fetchone()[0] == 1
    assert conn.execute('SELECT count(*) FROM company_sources').fetchone()[0] == 2
    C.register(conn,'acme','second.csv row 3')
    assert conn.execute('SELECT count(*) FROM company_sources').fetchone()[0] == 2


def test_running_discovery_without_started_openings_merges(conn):
    _,cid,_ = C.register(conn,'Acme')
    C.mark_discovery(conn,cid,'running')
    job(conn,cid)
    assert C.register(conn,'Acme')[0] == 'already'
    assert C.list_companies(conn)[0]['refresh_pending'] == 0


def test_reimport_during_new_discovery_cycle_preserves_running_request(conn):
    _,cid,_=C.register(conn,'Acme')
    job(conn,cid,status='filled',started=1)
    C.mark_discovery(conn,cid,'running')
    conn.execute("INSERT INTO queue_requests(company,company_key,status) VALUES('Acme','acme','running')")
    assert C.register(conn,'Acme','another.csv')[0]=='deferred_refresh'
    assert conn.execute('SELECT status,refresh_pending FROM companies').fetchone()[:]==('running',1)
    assert C.promote_refresh(conn)==0
    C.mark_discovery(conn,cid,'done')
    conn.execute("UPDATE queue_requests SET status='done'")
    assert C.promote_refresh(conn)==1
    assert conn.execute("SELECT count(*) FROM queue_requests WHERE status='pending'").fetchone()[0]==1


def test_restore_preserves_failed_state_of_late_unlinked_opening(conn):
    _,cid,_=C.register(conn,'Acme')
    conn.execute("INSERT INTO jobs(url,company,status,company_work_started) VALUES('https://example.test/late-failure','Acme Inc.','failed',1)")
    C.remove(conn,[cid])
    assert conn.execute('SELECT status FROM jobs').fetchone()[0]=='cancelled'
    C.restore(conn,[cid])
    row=conn.execute('SELECT * FROM jobs').fetchone()
    assert row['status']=='failed' and row['company_id'] is None
    assert row['company_cancel_requested']==0


def test_legacy_unresolved_company_request_does_not_prevent_database_upgrade(tmp_path):
    conn=sqlite3.connect(tmp_path/'legacy-unknown.sqlite');conn.row_factory=sqlite3.Row
    try:
        conn.executescript('''
            CREATE TABLE jobs(id INTEGER PRIMARY KEY,url TEXT,company TEXT,status TEXT,claimed_by TEXT,deferred_at TEXT);
            CREATE TABLE queue_requests(id INTEGER PRIMARY KEY,company TEXT,company_key TEXT,source TEXT,status TEXT,note TEXT);
            INSERT INTO queue_requests(company,company_key,status) VALUES('unknown','unknown','pending'),('Acme','acme','pending');
        ''')
        C.ensure_schema(conn)
        assert C.resolve_company(conn,'Acme') is not None
        assert C.resolve_company(conn,'unknown') is None
        row=conn.execute("SELECT * FROM queue_requests WHERE company='unknown'").fetchone()
        assert row['status']=='failed' and 'unresolved' in row['note']
        assert conn.execute("SELECT status FROM queue_requests WHERE company='Acme'").fetchone()[0]=='pending'
    finally:conn.close()


def test_started_deferred_opening_retains_one_refresh_and_promotes_only_after_settled(conn):
    _,cid,_ = C.register(conn,'Acme')
    C.mark_discovery(conn,cid,'done')
    jid = job(conn,cid,started=1,deferred='2026-12-05')
    assert C.register(conn,'Acme','one.csv')[0] == 'deferred_refresh'
    assert C.register(conn,'Acme','two.csv')[0] == 'deferred_refresh'
    assert C.promote_refresh(conn) == 0
    conn.execute("UPDATE jobs SET status='filled',deferred_at=NULL WHERE id=?", (jid,))
    assert C.promote_refresh(conn) == 1
    assert C.promote_refresh(conn) == 0
    assert conn.execute("SELECT count(*) FROM queue_requests WHERE status='pending'").fetchone()[0] == 1
    assert conn.execute('SELECT count(*) FROM companies').fetchone()[0] == 1


def test_terminal_company_reimport_schedules_same_identity_without_resetting_jobs(conn):
    _,cid,_ = C.register(conn,'Acme')
    C.mark_discovery(conn,cid,'done')
    jid = job(conn,cid,status='failed',started=1)
    outcome,other,_ = C.register(conn,'Acme','new.csv')
    assert outcome == 'requeued' and other == cid
    assert conn.execute('SELECT status FROM jobs WHERE id=?',(jid,)).fetchone()[0] == 'failed'


def test_filtered_out_openings_do_not_hold_completed_company_refresh_forever(conn):
    _,cid,_=C.register(conn,'Acme')
    C.mark_discovery(conn,cid,'done')
    job(conn,cid,status='filled',started=1)
    job(conn,cid,status='skipped')
    assert C.register(conn,'Acme','later.csv')[0]=='requeued'
    assert [r[0] for r in conn.execute('SELECT status FROM jobs ORDER BY id')]==['filled','skipped']


@pytest.mark.parametrize('only_skipped',[False,True])
def test_completed_discovery_without_waiting_openings_can_refresh_same_company(conn,only_skipped):
    _,cid,_=C.register(conn,'Acme')
    C.mark_discovery(conn,cid,'done')
    if only_skipped:job(conn,cid,status='skipped')
    outcome,again,_=C.register(conn,'Acme','new-search.csv')
    assert outcome=='requeued' and again==cid
    assert conn.execute('SELECT count(*) FROM companies').fetchone()[0]==1


def test_removal_preview_is_read_only_and_real_removal_preserves_history_and_claims(conn):
    _,cid,_ = C.register(conn,'Acme')
    pending = job(conn,cid)
    active = job(conn,cid,status='running',claim='owner',started=1)
    sent = job(conn,cid,status='applied',started=1)
    conn.execute("INSERT INTO applications(job_id,url,state) SELECT id,url,'submitted' FROM jobs WHERE id=?",(sent,))
    conn.execute("INSERT INTO queue_requests(company,company_key,status) VALUES('Acme','acme','pending')")
    before = conn.total_changes
    impact = C.remove(conn,[cid],preview=True)
    assert (impact['opening_count'],impact['pending_count'],impact['active_count'],impact['protected_count']) == (3,1,1,1)
    assert conn.total_changes == before
    result = C.remove(conn,[cid])
    assert result['cancellation_requested'] == [active]
    assert conn.execute('SELECT status FROM jobs WHERE id=?',(pending,)).fetchone()[0] == 'cancelled'
    assert conn.execute('SELECT claimed_by FROM jobs WHERE id=?',(active,)).fetchone()[0] == 'owner'
    assert conn.execute('SELECT status FROM jobs WHERE id=?',(active,)).fetchone()[0] == 'running'
    assert conn.execute('SELECT status FROM jobs WHERE id=?',(sent,)).fetchone()[0] == 'applied'
    assert conn.execute('SELECT count(*) FROM applications').fetchone()[0] == 1
    assert C.register(conn,'Acme')[0] == 'refused'
    assert C.promote_refresh(conn) == 0


def test_restore_schedules_company_but_does_not_retry_leaf_work(conn):
    _,cid,_ = C.register(conn,'Acme')
    jid = job(conn,cid)
    C.remove(conn,[cid])
    assert C.restore(conn,[cid]) == {'restored':1}
    assert C.list_companies(conn)[0]['status'] == 'pending'
    assert conn.execute('SELECT status FROM jobs WHERE id=?',(jid,)).fetchone()[0] == 'cancelled'
    assert C.restore(conn,[cid]) == {'restored':0}


def test_company_counts_are_unique_and_search_is_literal(conn):
    _,cid,_ = C.register(conn,'Acme')
    job(conn,cid)
    job(conn,cid,status='running',claim='owner')
    review = job(conn,cid,status='filled')
    sent = job(conn,cid,status='applied')
    conn.execute("INSERT INTO applications(job_id,state) VALUES(?,'filled')",(review,))
    conn.execute("INSERT INTO applications(job_id,state) VALUES(?,'submitted')",(sent,))
    row = C.list_companies(conn,'ACME')[0]
    assert (row['opening_count'],row['active_count'],row['review_count']) == (4,1,1)
    assert not C.list_companies(conn,'%')


def test_schema_and_mutations_rollback_with_caller(conn):
    C.ensure_schema(conn)
    conn.commit()
    conn.execute('BEGIN IMMEDIATE')
    _,cid,_ = C.register(conn,'Transient')
    C.ensure_schema(conn)
    conn.rollback()
    assert not C.list_companies(conn,'Transient')


def test_old_jobs_are_backfilled_once_without_unknown_employer(conn):
    conn.execute("INSERT INTO jobs(url,company,status) VALUES('https://example.test/known','Acme Inc.','queued')")
    conn.execute("INSERT INTO jobs(url,company,status) VALUES('https://example.test/unknown','unknown','queued')")
    C.link_jobs(conn)
    assert conn.execute("SELECT company_id FROM jobs WHERE company='Acme Inc.'").fetchone()[0]
    assert conn.execute("SELECT company_id FROM jobs WHERE company='unknown'").fetchone()[0] is None


def test_concurrent_importers_share_one_identity(conn):
    path = conn.execute('PRAGMA database_list').fetchone()[2]
    conn.commit()
    def add(source):
        c = sqlite3.connect(path,timeout=10)
        c.row_factory=sqlite3.Row
        try:
            c.execute('BEGIN IMMEDIATE')
            result=C.register(c,'Acme',source)
            c.commit()
            return result[1]
        finally:c.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        ids=list(pool.map(add,['a.csv','b.csv']))
    assert ids[0] == ids[1]
    assert len(C.list_companies(conn)) == 1


@pytest.mark.parametrize('ids',[[],[True],[-1],[1.5]])
def test_company_actions_reject_invalid_ids(conn,ids):
    with pytest.raises(ValueError):C.remove(conn,ids)
    with pytest.raises(ValueError):C.restore(conn,ids)


def test_normal_connection_migrates_company_queue_and_preserves_caller_rollback(tmp_path):
    from jobagent import db
    c = db.connect(tmp_path / 'agent.sqlite')
    try:
        assert {'company_id','company_work_started','company_cancel_requested'} <= {r[1] for r in c.execute('PRAGMA table_info(jobs)')}
        c.execute('BEGIN IMMEDIATE')
        C.register(c,'Transient Company')
        C.ensure_schema(c)
        c.rollback()
        assert not C.list_companies(c,'Transient Company')
    finally:c.close()


def test_human_paused_terminal_label_does_not_promote_refresh(conn):
    _,cid,_=C.register(conn,'Acme')
    C.mark_discovery(conn,cid,'done')
    job(conn,cid,status='blocked',started=1,deferred='2026-12-05')
    assert C.register(conn,'Acme')[0]=='deferred_refresh'
    assert C.promote_refresh(conn)==0


def test_initial_schema_does_not_commit_existing_transaction():
    c=sqlite3.connect(':memory:');c.row_factory=sqlite3.Row
    try:
        c.execute('CREATE TABLE jobs(id INTEGER PRIMARY KEY,url TEXT,company TEXT,status TEXT,claimed_by TEXT,deferred_at TEXT)')
        c.commit();c.execute('BEGIN IMMEDIATE')
        c.execute("INSERT INTO jobs(url,company,status) VALUES('https://example.test/one','Acme','queued')")
        C.ensure_schema(c)
        assert C.list_companies(c)[0]['company']=='Acme'
        c.rollback()
        assert c.execute('SELECT count(*) FROM jobs').fetchone()[0]==0
        assert c.execute("SELECT count(*) FROM sqlite_master WHERE name='companies'").fetchone()[0]==0
    finally:c.close()


def test_reimport_links_raw_started_openings_created_after_migration(conn):
    conn.execute("INSERT INTO jobs(url,company,status,claimed_by) VALUES('https://example.test/late','Acme Inc.','running','live-owner')")
    outcome,cid,_=C.register(conn,'Acme','later.csv')
    assert outcome=='deferred_refresh'
    assert conn.execute("SELECT company_id FROM jobs WHERE url='https://example.test/late'").fetchone()[0]==cid
    assert C.promote_refresh(conn)==0


def test_readonly_list_and_removal_preview_include_late_unlinked_jobs(conn):
    _,cid,_=C.register(conn,'Acme')
    conn.execute("INSERT INTO jobs(url,company,status,claimed_by) VALUES('https://example.test/late','Acme Inc.','running','live-owner')")
    conn.execute("INSERT INTO jobs(url,company,status) VALUES('https://example.test/other','Other Employer','queued')")
    conn.execute("INSERT INTO jobs(url,company,status) VALUES('https://example.test/unknown','unknown','queued')")
    conn.commit()
    path=conn.execute('PRAGMA database_list').fetchone()[2]
    reader=sqlite3.connect(f'file:{path}?mode=ro',uri=True)
    reader.row_factory=sqlite3.Row
    try:
        item=C.list_companies(reader,'Acme')[0]
        assert item['opening_count']==1 and item['active_count']==1
        impact=C.remove(reader,[cid],preview=True)
        assert impact['opening_count']==1 and impact['active_count']==1
        assert reader.total_changes==0
        assert reader.execute("SELECT company_id FROM jobs WHERE url='https://example.test/late'").fetchone()[0] is None
    finally:reader.close()


def test_deferred_refresh_waits_for_unlinked_legacy_work(conn):
    _,cid,_=C.register(conn,'Acme')
    C.mark_discovery(conn,cid,'done')
    conn.execute('UPDATE companies SET refresh_pending=1 WHERE id=?',(cid,))
    conn.execute("INSERT INTO jobs(url,company,status,company_work_started) VALUES('https://example.test/late','Acme Inc.','queued',1)")
    assert C.promote_refresh(conn)==0
    assert not conn.execute('SELECT 1 FROM queue_requests').fetchone()


@pytest.fixture
def adobe_aliases(monkeypatch):
    from jobagent.tools import referrals
    group={referrals.company_key('Adobe'),referrals.company_key('Adobe Systems')}
    monkeypatch.setattr(referrals,'company_keys',lambda name:group if referrals.company_key(name) in group else {referrals.company_key(name)})


def test_verified_alias_import_reuses_identity_and_unstarted_merge(conn,adobe_aliases):
    first=C.register(conn,'Adobe Systems','first.csv')
    second=C.register(conn,'Adobe','later.csv')
    assert first[0]=='added' and second[0]=='already' and first[1]==second[1]
    assert conn.execute('SELECT count(*) FROM companies').fetchone()[0]==1
    assert conn.execute('SELECT count(*) FROM company_sources').fetchone()[0]==2
    assert C.resolve_company(conn,'Adobe')['id']==first[1]
    assert C.identity(conn,'Adobe')==first[1]


def test_verified_aliases_also_resolve_corporate_suffix_variants(conn,adobe_aliases):
    _,cid,_=C.register(conn,'Adobe Systems Inc.')
    assert C.register(conn,'Adobe Corporation')[1]==cid
    conn.execute("INSERT INTO jobs(url,company,status) VALUES('https://example.test/adobe-suffix','Adobe Inc.','queued')")
    assert C.list_companies(conn,'Adobe')[0]['opening_count']==1
    assert C.resolve_company(conn,'Adobe Inc.')['id']==cid
    C.link_jobs(conn,company_id=cid)
    assert conn.execute('SELECT company_id FROM jobs').fetchone()[0]==cid
    assert conn.execute('SELECT count(*) FROM companies').fetchone()[0]==1


def test_verified_alias_late_job_is_counted_readonly_then_linked(conn,adobe_aliases):
    cid=C.identity(conn,'Adobe Systems')
    conn.execute("INSERT INTO jobs(url,company,status) VALUES('https://example.test/adobe','Adobe','queued')")
    conn.commit()
    path=conn.execute('PRAGMA database_list').fetchone()[2]
    reader=sqlite3.connect(f'file:{path}?mode=ro',uri=True);reader.row_factory=sqlite3.Row
    try:
        assert C.list_companies(reader,'Adobe')[0]['opening_count']==1
        assert C.remove(reader,[cid],preview=True)['opening_count']==1
        assert reader.total_changes==0
    finally:reader.close()
    C.link_jobs(conn)
    assert conn.execute("SELECT company_id FROM jobs WHERE url='https://example.test/adobe'").fetchone()[0]==cid


def test_existing_distinct_verified_alias_identities_fail_closed_even_exact_match(conn,adobe_aliases):
    conn.execute("INSERT INTO companies(company,company_key) VALUES('Adobe','adobe')")
    conn.execute("INSERT INTO companies(company,company_key) VALUES('Adobe Systems','adobe-systems')")
    before=conn.total_changes
    for operation in (C.resolve_company,C.identity,C.register):
        with pytest.raises(ValueError,match='reconciliation'):
            operation(conn,'Adobe')
    assert conn.total_changes==before
    assert conn.execute('SELECT count(*) FROM companies').fetchone()[0]==2


def test_missing_verified_alias_group_does_not_merge_similar_names(conn,monkeypatch):
    from jobagent.tools import referrals
    monkeypatch.setattr(referrals,'company_keys',lambda name:{referrals.company_key(name)})
    first=C.identity(conn,'Adobe')
    second=C.identity(conn,'Adobe Systems')
    assert first!=second
    assert C.resolve_company(conn,'unknown') is None
    assert C.resolve_company(conn,'') is None
    assert C.resolve_company(conn,'Unseen') is None


def test_restore_preserves_failed_outcome_without_automatically_retrying(conn):
    cid = C.identity(conn, 'Acme')
    jid = job(conn, cid, status='failed', started=1)
    C.remove(conn, [cid])
    assert conn.execute('SELECT status FROM jobs WHERE id=?', (jid,)).fetchone()[0] == 'cancelled'
    C.restore(conn, [cid])
    row = conn.execute('SELECT * FROM jobs WHERE id=?', (jid,)).fetchone()
    assert row['status'] == 'failed' and not row['company_cancel_requested']
    assert row['company_work_started'] == 1


def test_pause_keeps_discovery_status_and_active_opening_untouched(conn):
    _,cid,_=C.register(conn,'Acme')
    C.mark_discovery(conn,cid,'running','lookup underway')
    jid=job(conn,cid,status='running',claim='native-owner',started=1)
    before=tuple(conn.execute('SELECT * FROM jobs WHERE id=?',(jid,)).fetchone())
    assert C.set_paused(conn,[cid],True)=={'paused':True,'changed':1}
    row=C.list_companies(conn)[0]
    assert row['paused']==1 and row['status']=='running'
    assert row['note']=='lookup underway'
    assert tuple(conn.execute('SELECT * FROM jobs WHERE id=?',(jid,)).fetchone())==before
    assert C.set_paused(conn,[cid],True)=={'paused':True,'changed':0}
    assert C.set_paused(conn,[cid],False)=={'paused':False,'changed':1}
    assert C.list_companies(conn)[0]['status']=='running'


def test_paused_import_does_not_resume_and_refresh_waits_for_resume(conn):
    _,cid,_=C.register(conn,'Acme')
    C.mark_discovery(conn,cid,'done')
    jid=job(conn,cid,status='failed',started=1)
    C.set_paused(conn,[cid],True)
    # Imports can request work, but cannot lift the independent pause.
    assert C.register(conn,'Acme','later.csv')[0]=='requeued'
    assert C.list_companies(conn)[0]['paused']==1
    conn.execute("UPDATE companies SET status='done',refresh_pending=1 WHERE id=?",(cid,))
    assert C.promote_refresh(conn)==0
    assert conn.execute('SELECT refresh_pending FROM companies WHERE id=?',(cid,)).fetchone()[0]==1
    C.set_paused(conn,[cid],False)
    assert C.promote_refresh(conn)==1
    assert conn.execute('SELECT status FROM jobs WHERE id=?',(jid,)).fetchone()[0]=='failed'


def test_remove_and_restore_do_not_implicitly_clear_pause(conn):
    _,cid,_=C.register(conn,'Acme')
    C.set_paused(conn,[cid],True)
    C.remove(conn,[cid])
    before=dict(conn.execute('SELECT * FROM companies WHERE id=?',(cid,)).fetchone())
    assert C.set_paused(conn,[cid],False)=={'paused':False,'changed':0}
    assert dict(conn.execute('SELECT * FROM companies WHERE id=?',(cid,)).fetchone())==before
    assert C.restore(conn,[cid])=={'restored':1}
    assert C.list_companies(conn)[0]['paused']==1
    assert C.set_paused(conn,[cid],False)=={'paused':False,'changed':1}


@pytest.mark.parametrize('value',[0,1,'true',None,[]])
def test_pause_rejects_non_boolean_state_without_writes(conn,value):
    _,cid,_=C.register(conn,'Acme')
    before=conn.total_changes
    with pytest.raises(ValueError,match='paused'):C.set_paused(conn,[cid],value)
    assert conn.total_changes==before


@pytest.mark.parametrize('ids',[[],[True],[-1],[1.5]])
def test_pause_rejects_invalid_company_identifiers(conn,ids):
    with pytest.raises(ValueError):C.set_paused(conn,ids,True)


def test_pause_only_migration_preserves_legacy_application_history_and_rolls_back(conn):
    _,cid,_=C.register(conn,'Acme')
    jid=conn.execute("INSERT INTO jobs(url,company,status) VALUES('https://example.test/legacy-pause','Acme','scraped')").lastrowid
    conn.execute("INSERT INTO applications(job_id,url,state) VALUES(?,'https://example.test/legacy-pause','filled')",(jid,))
    conn.commit()
    conn.execute('ALTER TABLE companies DROP COLUMN paused')
    before=tuple(conn.execute('SELECT * FROM jobs WHERE id=?',(jid,)).fetchone())
    conn.execute('BEGIN IMMEDIATE')
    C.ensure_schema(conn)
    assert conn.execute('SELECT paused FROM companies WHERE id=?',(cid,)).fetchone()[0]==0
    assert tuple(conn.execute('SELECT * FROM jobs WHERE id=?',(jid,)).fetchone())==before
    conn.rollback()
    assert 'paused' not in {r[1] for r in conn.execute('PRAGMA table_info(companies)')}
    C.ensure_schema(conn)
    assert conn.execute('SELECT paused FROM companies WHERE id=?',(cid,)).fetchone()[0]==0
    assert tuple(conn.execute('SELECT * FROM jobs WHERE id=?',(jid,)).fetchone())==before
