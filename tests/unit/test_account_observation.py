"""Only authenticated immutable identity can update combined-flow account metadata."""
from copy import deepcopy

import pytest
from playwright.sync_api import sync_playwright

from jobagent.tools.portal_auth import observe_account

pytestmark=pytest.mark.browser
ORIGIN='https://careers-example.icims.com'
EMAIL='candidate@example.test'
HTML='''<h1>Candidate Profile</h1><input type=email value="candidate@example.test" readonly>
<a href="/candidate/profile">My Profile</a><a href="/candidate/dashboard">Dashboard</a><button>Sign Out</button>'''


class Vault:
    def __init__(self):
        self.data={f'portal:careers-example.icims.com':{'email':EMAIL,'password':'not-a-live-password',
            'account':False,'verified':False,'rejections':2,'hold_until':'2099-01-01T00:00:00Z'}}
        self.writes=[]
    def get(self,key):return deepcopy(self.data.get(key))
    def set(self,key,**values):self.data[key]=deepcopy(values);self.writes.append((key,values))


@pytest.fixture
def page():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page()
        try:yield page
        finally:browser.close()


def load(page,html=HTML,origin=ORIGIN):
    page.route(origin+'/**',lambda route:route.fulfill(status=200,content_type='text/html',body=html))
    page.goto(origin+'/jobs/1/candidate/profile')


def test_observer_preserves_password_verification_and_rejection_hold(page):
    load(page);vault=Vault();key='portal:careers-example.icims.com';before=vault.get(key)
    assert observe_account(page,vault,EMAIL,ORIGIN+'/jobs/1/job',lambda _:None)
    after=vault.get(key)
    assert after['account'] is True and after['verified'] is False
    assert after['password']==before['password'] and after['rejections']==2 and after['hold_until']==before['hold_until']
    assert after['account_evidence']['kind']=='readonly_authenticated_profile'
    assert not observe_account(page,vault,EMAIL,ORIGIN+'/jobs/1/job',lambda _:None)
    assert len(vault.writes)==1


@pytest.mark.parametrize('html',[
    HTML.replace(' readonly',''), HTML.replace(EMAIL,'other@example.test'),
    HTML.replace(' readonly',' hidden readonly'), HTML.replace('Sign Out','Sign In'),
    HTML.replace('Candidate Profile','Create Account'),
    HTML.replace('/candidate/dashboard','https://careers-other.icims.com/candidate/dashboard'),
    HTML+'<input type=password>',
])
def test_guest_editable_hidden_other_identity_or_navigation_is_not_proof(page,html):
    load(page,html);vault=Vault();before=deepcopy(vault.data)
    assert not observe_account(page,vault,EMAIL,ORIGIN+'/jobs/1/job',lambda _:None)
    assert vault.data==before and not vault.writes


def test_another_tenant_on_shared_icims_domain_cannot_confirm_this_account(page):
    load(page,origin='https://careers-other.icims.com');vault=Vault()
    assert not observe_account(page,vault,EMAIL,ORIGIN+'/jobs/1/job',lambda _:None)
    assert not vault.writes


def test_guest_identity_without_prepared_vault_credentials_is_not_an_account(page):
    load(page);vault=Vault();vault.data.clear()
    assert not observe_account(page,vault,EMAIL,ORIGIN+'/jobs/1/job',lambda _:None)
    assert not vault.writes
