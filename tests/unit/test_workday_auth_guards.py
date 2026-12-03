"""Workday and generic auth failures preserve identities, budgets and account evidence."""
from types import SimpleNamespace
import pytest
from jobagent.tools import portal_auth as auth, portal_agent as agent

URL='https://example.wd5.myworkdayjobs.com/en-US/external/job/Engineer_R1'
HOST='example.wd5.myworkdayjobs.com'

@pytest.fixture
def adapter(monkeypatch,tmp_path):
    calls=[];stored={};page=SimpleNamespace(wait_for_timeout=lambda _:None)
    vault=SimpleNamespace(get=lambda key:stored.get(key),set=lambda key,**v:stored.update({key:v}))
    memory=SimpleNamespace(data={},note=lambda *a:None,record_visit=lambda *a,**k:None)
    monkeypatch.setattr(agent,'_rejections_file',lambda host:tmp_path/(host+'-rejected.json'))
    monkeypatch.setattr(agent,'_lockout_file',lambda host:tmp_path/(host+'-locked.json'))
    monkeypatch.setattr(auth,'PortalMemory',lambda *a:memory)
    monkeypatch.setattr(auth.db,'record_agent_domain',lambda *a:None)
    monkeypatch.setattr(auth.challenge,'goto',lambda *a,**kw:calls.append('visit'))
    monkeypatch.setattr(auth.challenge,'detect',lambda *a:None)
    monkeypatch.setattr(auth,'_clear_site_cookies',lambda *a:calls.append('clear'))
    monkeypatch.setattr(auth,'_confirm_email',lambda *a,**kw:calls.append('mail') or False)
    monkeypatch.setattr(auth,'ensure_with_agent',lambda *a,**kw:pytest.fail('an adapter failure must not replay credentials in the generic agent'))
    def signin(page,email,password):
        calls.append(('signin',email,password));return 'Incorrect email or password'
    def create(*a):calls.append('create');return ''
    monkeypatch.setitem(auth.ADAPTERS,'workday',(lambda _:URL,signin,create,lambda _:False))
    def run():return auth.ensure_account(page,URL,vault,SimpleNamespace(conn=None),None,'new@example.test',log=lambda _:None)
    return calls,stored,run

@pytest.mark.parametrize('provider',['myworkdayjobs.com','myworkdaysite.com'])
def test_workday_adapter_only_matches_exact_domain_suffixes(provider):
    assert auth.platform_of('https://tenant.'+provider+'/job/1')=='workday'
    for host in [provider+'.evil.test','fake'+provider,'evil.test']:
        assert auth.platform_of('https://'+host+'/job/1')!='workday'

@pytest.mark.parametrize('kind',['rejected','locked'])
def test_adapter_refuses_before_browser_navigation_when_auth_hold_is_active(adapter,kind):
    calls,stored,run=adapter
    if kind=='rejected':agent.record_rejection(HOST);agent.record_rejection(HOST)
    else:agent.record_lockout(HOST)
    with pytest.raises(auth.PortalError):run()
    assert calls==[] and not stored

@pytest.mark.parametrize('stamp',[None,'invalid-date'])
def test_existing_legacy_account_stays_known_without_activation_timestamp(adapter,stamp):
    calls,stored,run=adapter
    stored['portal:'+HOST]={'email':'saved@example.test','password':'saved-secret','account':True,'created':stamp}
    with pytest.raises(auth.PortalError,match='could not sign in'):run()
    assert calls==['visit',('signin','saved@example.test','saved-secret')]
    assert stored['portal:'+HOST]['account'] is True
    assert len(agent.recent_rejections(HOST))==1


def test_verified_account_failure_does_not_search_old_activation_mail(adapter):
    calls,stored,run=adapter
    stored['portal:'+HOST]={'password':'saved-secret','account':True,'verified':True,'created':'2026-10-01T00:00:00+00:00'}
    with pytest.raises(auth.PortalError):run()
    assert 'mail' not in calls and 'create' not in calls


def test_adapter_shares_cross_run_credential_rejection_cap(adapter):
    calls,stored,run=adapter
    stored['portal:'+HOST]={'password':'saved-secret','account':True}
    for _ in range(3):
        with pytest.raises(auth.PortalError):run()
    assert sum(isinstance(c,tuple) and c[0]=='signin' for c in calls)==2
    assert len(agent.recent_rejections(HOST))==2 and 'create' not in calls


def test_confirmation_retries_do_not_exceed_the_same_password_budget(adapter,monkeypatch):
    calls,stored,run=adapter
    stored['portal:'+HOST]={'password':'saved-secret','account':True,'attempted':'2026-12-03T00:00:00+00:00'}
    monkeypatch.setattr(auth,'_confirm_email',lambda *a,**kw:True)
    with pytest.raises(auth.PortalError):run()
    assert sum(isinstance(c,tuple) and c[0]=='signin' for c in calls)==2
    assert 'create' not in calls


def test_unknown_post_submission_readback_does_not_start_generic_replay(monkeypatch):
    control=SimpleNamespace(first=None,fill=lambda _:None);control.first=control
    page=SimpleNamespace(locator=lambda _:control)
    monkeypatch.setattr(auth,'_wd_open_email_form',lambda _:None)
    monkeypatch.setattr(auth,'_wd_click',lambda *a:None)
    def interrupted(*a):raise RuntimeError('screenshot interrupted after credential click')
    monkeypatch.setattr(auth,'_shot',interrupted)
    with pytest.raises(auth.PortalError,match='no automatic replay'):auth._wd_sign_in(page,'agent@example.test','secret')


def test_generic_noncredential_failure_is_not_counted_as_wrong_password(monkeypatch):
    stored={};vault=SimpleNamespace(get=lambda k:stored.get(k),set=lambda k,**v:stored.update({k:v}))
    monkeypatch.setattr(auth,'PortalMemory',lambda *a:SimpleNamespace(data={},note=lambda *a:None,record_visit=lambda *a,**kw:None))
    monkeypatch.setattr(auth.db,'record_agent_domain',lambda *a:None)
    monkeypatch.setattr(auth.challenge,'goto',lambda *a,**k:None)
    monkeypatch.setattr(auth,'candidate_values',lambda email,password:{'EMAIL':email,'PASSWORD':password})
    monkeypatch.setattr(agent,'run',lambda *a,**k:{'state':'failed','registered':False,'verified_mail':False,'steps':['no verification email arrived']})
    monkeypatch.setattr(agent,'record_rejection',lambda *a:pytest.fail('a technical/email failure is not a credential rejection'))
    result=auth.ensure_with_agent(SimpleNamespace(url='https://careers.example.test/login'),'https://careers.example.test/login',vault,SimpleNamespace(conn=None),None,'agent@example.test',log=lambda _:None)
    assert not result.signed_in and not result.created


def test_existing_account_reuses_its_saved_identity_and_password(adapter,monkeypatch):
    calls,stored,run=adapter
    stored['portal:'+HOST]={'email':'saved@example.test','password':'saved-secret','account':True,'verified':True}
    site,_,create,signed=auth.ADAPTERS['workday']
    def accepted(page,email,password):
        calls.append(('signin',email,password));return ''
    monkeypatch.setitem(auth.ADAPTERS,'workday',(site,accepted,create,signed))
    result=run()
    assert result.signed_in and not result.created and not result.verified_mail
    assert calls==['visit',('signin','saved@example.test','saved-secret')]
    assert stored['portal:'+HOST]['account'] and stored['portal:'+HOST]['verified']
    assert not agent.recent_rejections(HOST)


def test_absent_account_creates_once_and_saves_password_before_creation(adapter,monkeypatch):
    calls,stored,run=adapter
    site,signin,_,_=auth.ADAPTERS['workday'];session={'signed':False}
    def create(page,email,password):
        assert stored['portal:'+HOST]['password']==password and stored['portal:'+HOST]['attempted']
        calls.append('create');session['signed']=True;return ''
    monkeypatch.setitem(auth.ADAPTERS,'workday',(site,signin,create,lambda _:session['signed']))
    result=run()
    assert result.signed_in and result.created and calls.count('create')==1
    assert stored['portal:'+HOST]['account'] and stored['portal:'+HOST]['verified']


def test_interrupted_registration_is_not_automatically_repeated(adapter):
    calls,stored,run=adapter
    stored['portal:'+HOST]={'password':'saved-secret','attempted':'2026-12-03T00:00:00+00:00','account':False}
    with pytest.raises(auth.PortalError,match='previous registration is unconfirmed'):run()
    assert 'mail' in calls and 'create' not in calls
    assert sum(isinstance(c,tuple) and c[0]=='signin' for c in calls)==1


def test_unknown_registration_dispatch_is_not_replayed_with_enter(monkeypatch):
    calls=[]
    class Control:
        first=property(lambda self:self)
        def click(self):calls.append('open-create')
        def wait_for(self,**kwargs):pass
        def fill(self,value):pass
        def count(self):return 0
        def inner_text(self):return 'Create account: choose email and password'
        def press(self,key):pytest.fail('an unknown registration outcome must not resend with Enter')
    page=SimpleNamespace(locator=lambda _:Control(),wait_for_timeout=lambda _:None)
    monkeypatch.setattr(auth,'_wd_open_email_form',lambda _:None)
    monkeypatch.setattr(auth,'_wd_click',lambda *a:calls.append('create-dispatch'))
    monkeypatch.setattr(auth,'_wd_signed_in',lambda _:False)
    monkeypatch.setattr(auth,'_wd_error',lambda _: '')
    monkeypatch.setattr(auth,'_shot',lambda *a:None)
    # A retained creation form needs a positive count; it is not an accepted disappearance.
    class Dialog(Control):
        def count(self):return 1
    page.locator=lambda selector:Dialog() if selector=='[data-automation-id="signInContent"]' else Control()
    assert auth._wd_create(page,'agent@example.test','secret')=='no result after creating the account'
    assert calls.count('create-dispatch')==1


@pytest.mark.parametrize('kind',[auth.challenge.Blocked,auth.challenge.DesktopFallback])
def test_adapter_challenge_decisions_propagate_without_generic_retry(adapter,monkeypatch,kind):
    calls,stored,run=adapter
    def stopped(*args,**kwargs):raise kind('fixture: human handoff or hard restriction')
    monkeypatch.setattr(auth,'_ensure_with_adapter',stopped)
    with pytest.raises(kind):run()
    assert calls==[] and not stored


@pytest.mark.parametrize('host',['amazon.jobs','www.amazon.jobs','passport.amazon.jobs'])
def test_amazon_jobs_frontend_and_passport_reuse_the_same_candidate_credentials(host):
    assert auth.account_host('https://'+host+'/en/login')=='passport.amazon.jobs'


@pytest.mark.parametrize('host',['amazon.com','www.amazon.com','hiring.amazon.com','amazon.jobs.example.test','fakeamazon.jobs'])
def test_other_amazon_accounts_and_lookalikes_do_not_share_job_portal_credentials(host):
    assert auth.account_host('https://'+host+'/login')==host


def test_public_amazon_jobs_entry_prefers_verified_passport_credentials_over_legacy_frontend_password(monkeypatch):
    url='https://www.amazon.jobs/en/login';stored={
        'portal:www.amazon.jobs':{'email':'agent@example.test','password':'stale-password','verified':False},
        'portal:passport.amazon.jobs':{'email':'agent@example.test','password':'current-password','verified':True,'account':True}}
    vault=SimpleNamespace(get=lambda k:stored.get(k),set=lambda k,**v:stored.update({k:v}))
    monkeypatch.setattr(auth,'PortalMemory',lambda *a:SimpleNamespace(data={},note=lambda *a:None,record_visit=lambda *a,**kw:None))
    monkeypatch.setattr(auth.db,'record_agent_domain',lambda *a:None)
    monkeypatch.setattr(auth.challenge,'goto',lambda *a,**kw:None)
    monkeypatch.setattr(auth,'candidate_values',lambda email,password:{'EMAIL':email,'PASSWORD':password})
    def signin(page,url,values,inbox,hitl,host,**kwargs):
        assert host=='passport.amazon.jobs' and values['PASSWORD']=='current-password'
        return {'state':'signed_in','registered':False,'verified_mail':False,'steps':[]}
    monkeypatch.setattr(agent,'run',signin)
    result=auth.ensure_with_agent(SimpleNamespace(url=url),url,vault,SimpleNamespace(conn=None),None,'agent@example.test',log=lambda _:None)
    assert result.signed_in and result.host=='passport.amazon.jobs' and not result.created
    assert stored['portal:www.amazon.jobs']['password']=='stale-password'


@pytest.mark.parametrize('legacy',['www.amazon.jobs','amazon.jobs'])
def test_missing_passport_entry_preserves_a_legacy_jobs_account_before_authentication(monkeypatch,legacy):
    url='https://www.amazon.jobs/en/login';saved={'email':'agent@example.test','password':'legacy-password','account':True}
    stored={'portal:'+legacy:dict(saved)}
    vault=SimpleNamespace(get=lambda k:stored.get(k),set=lambda k,**v:stored.update({k:v}))
    monkeypatch.setattr(auth,'PortalMemory',lambda *a:SimpleNamespace(data={},note=lambda *a:None,record_visit=lambda *a,**kw:None))
    monkeypatch.setattr(auth.db,'record_agent_domain',lambda *a:None)
    monkeypatch.setattr(auth.challenge,'goto',lambda *a,**kw:None)
    monkeypatch.setattr(auth,'candidate_values',lambda email,password:{'EMAIL':email,'PASSWORD':password})
    def signin(page,url,values,inbox,hitl,host,**kwargs):
        assert all(stored['portal:passport.amazon.jobs'].get(k)==v for k,v in saved.items())
        assert values['PASSWORD']==saved['password']
        return {'state':'signed_in','registered':False,'verified_mail':False,'steps':[]}
    monkeypatch.setattr(agent,'run',signin)
    result=auth.ensure_with_agent(SimpleNamespace(url=url),url,vault,SimpleNamespace(conn=None),None,'agent@example.test',log=lambda _:None)
    assert result.signed_in and not result.created and stored['portal:'+legacy]==saved
