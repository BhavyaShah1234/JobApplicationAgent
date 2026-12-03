"""Exercise the production account-claim predicate, including embedded forms."""
import pytest
from playwright.sync_api import sync_playwright
from jobagent.tools import portal_agent as PA

EMAIL='owner@example.test'
VALUES={'EMAIL':EMAIL,'FIRST_NAME':'Owner'}

@pytest.mark.parametrize('html,expected',[
    (f'<p>{EMAIL}</p><a href=/logout>Sign out</a>', True),
    (f'<p>We sent a verification code to {EMAIL}</p><input autocomplete=one-time-code>', False),
    (f'<p>{EMAIL}</p><a href=/logout>Sign out</a><input type=password>', False),
    (f'<p>prefix{EMAIL}</p><a href=/logout>Sign out</a>', False),
    (f'<p>{EMAIL}.evil.org</p><a href=/logout>Sign out</a>', False),
    ('<p>Welcome Owner</p><a href=/logout>Sign out</a>', False),
    (f'<div style="opacity:0">{EMAIL}<a href=/logout>Sign out</a></div>', False),
    (f'<h1>My Profile</h1><input type=email value="{EMAIL}"><div style="opacity:0"><a href=/logout>Sign out</a></div>', False),
    (f'<h1>My Profile</h1><input type=email value="{EMAIL}"><a href=/logout style="position:absolute;left:-9999px">Sign out</a>', False),
    (f'<h1>My Profile</h1><input type=email value="{EMAIL}"><a>Sign out</a>', False),
    (f'<h1>My Profile</h1><input type=email value="{EMAIL}"><div style="height:0;overflow:hidden"><button>Sign out</button></div>', False),
    (f'<h1>My Profile</h1><input type=email value="{EMAIL}"><a href=/logout>Sign out</a>', True),
    (f'<h1>My Profile</h1><input type=email value="{EMAIL}"><a href=/logout>Sign out</a><input autocomplete=one-time-code>', False),
])
def test_a_signin_claim_requires_current_own_identity_and_no_auth_form(html,expected):
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        try:
            page=browser.new_page()
            page.route('**/*',lambda r:r.fulfill(body=html,content_type='text/html'))
            page.goto('https://portal.example.test/profile')
            assert PA._shows_account(page,VALUES) is expected
        finally:browser.close()

@pytest.mark.parametrize('host,hidden,expected',[
    ('portal.example.test',False,True),('unrelated.other.test',False,False),
    ('portal.example.test',True,False),
])
def test_foreign_or_hidden_frames_cannot_establish_the_account(host,hidden,expected):
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        try:
            page=browser.new_page()
            def serve(route):
                html=(f'<p>{EMAIL}</p><a href=/logout>Sign out</a>' if '/embedded' in route.request.url else
                      '<h1>Careers</h1><iframe '+('hidden ' if hidden else '')+f'src="https://{host}/embedded"></iframe>')
                route.fulfill(body=html,content_type='text/html')
            page.route('**/*',serve);page.goto('https://portal.example.test/profile')
            assert PA._shows_account(page,VALUES) is expected
        finally:browser.close()


def test_name_only_is_insufficient_to_claim_login_but_keeps_logout_conservative():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        try:
            page=browser.new_page();page.set_content('<h1>Welcome Owner</h1>')
            assert not PA._shows_account(page,VALUES)
            assert PA._shows_account_loose(page,VALUES)
        finally:browser.close()


@pytest.mark.parametrize('foreign', [False,True])
def test_an_active_portal_login_frame_vetoes_a_cached_account_header(foreign):
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        try:
            page=browser.new_page()
            frame_host='other.external.test' if foreign else 'portal.example.test'
            def serve(route):
                html=('<h1>Sign in</h1><input type=password>' if '/embedded' in route.request.url else
                      f'<p>{EMAIL}</p><a href=/logout>Sign out</a><iframe src="https://{frame_host}/embedded"></iframe>')
                route.fulfill(body=html,content_type='text/html')
            page.route('**/*',serve);page.goto('https://portal.example.test/profile')
            assert PA._shows_account(page,VALUES) is foreign
        finally:browser.close()
