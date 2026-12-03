"""A model's no-account claim cannot verify a careers home or account form."""
from types import SimpleNamespace
import pytest
from playwright.sync_api import sync_playwright
from jobagent.tools import portal_agent as PA
from jobagent.tools.guest_application import application_evidence

GUEST='<h1>Apply</h1><form><label>Full name<input name=name></label><label>Email<input type=email></label><label>Resume<input type=file></label><button>Submit Application</button></form>'

@pytest.mark.parametrize('html,expected',[
    ('<h1>Careers</h1><a href=/apply>Apply</a>',False),
    ('<h1>Sign in</h1><form><label>Email<input type=email></label><label>Password<input type=password></label><button>Sign in</button></form>',False),
    ('<form><label>Full name<input></label><label>Email<input type=email></label><label>Resume<input type=file></label><button>Check my resume match</button></form>',False),
    (GUEST,True),
])
def test_only_a_proven_guest_form_can_end_the_account_step_successfully(monkeypatch,tmp_path,html,expected):
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        try:
            page=browser.new_page();requests=[]
            def serve(route):
                requests.append(route.request.method);route.fulfill(body=html,content_type='text/html')
            page.route('**/*',serve);page.goto('https://portal.example.test/apply')
            wait=page.wait_for_timeout;page.wait_for_timeout=lambda ms:wait(min(ms,5))
            monkeypatch.setattr(PA,'too_many_recent_rejections',lambda *_:None)
            monkeypatch.setattr(PA,'recent_lockout',lambda *_:None)
            monkeypatch.setattr(PA.llm,'writer',lambda *a,**kw:object())
            calls=[]
            def decision(*a,**kw):
                calls.append(1);return PA.AuthAction(action='no_account_needed',thought='fixture claim')
            monkeypatch.setattr(PA.llm,'structured_invoke',decision)
            out=PA.run(page,page.url,{'EMAIL':'owner@example.test'},None,
                       SimpleNamespace(ask=lambda *_:pytest.fail('No human needed')),'portal.example.test',log=lambda _:None)
            assert (out['state']=='no_account_needed') is expected
            assert len(calls)==(1 if expected else 3)
            assert not out['registered'] and not out['verified_mail']
            assert requests==['GET']
            assert page.locator('input[type=file]').count()==(1 if 'type=file' in html else 0)
        finally:browser.close()
