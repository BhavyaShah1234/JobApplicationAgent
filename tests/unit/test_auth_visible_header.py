"""The auth model must see account text outside the heading/paragraph subset."""
from playwright.sync_api import sync_playwright
from jobagent.tools import portal_agent as PA


def test_visible_div_span_account_identity_is_in_the_model_observation():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        try:
            page=browser.new_page();page.set_content('''<header><div>Hi, Test Owner</div>
              <span>owner@example.test</span><a href=/logout>Sign out</a></header>
              <h2>Resume</h2><p>Update your profile</p><a href=/details>My details</a>''')
            view,_=PA.snapshot(page)
            assert 'Hi, Test Owner' in view and 'owner@example.test' in view
            assert 'Resume' in view and 'Update your profile' in view
        finally:browser.close()


def test_a_required_dialog_does_not_expose_the_background_account_as_active():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        try:
            page=browser.new_page();page.set_content('''<header>Background Owner owner@example.test</header>
              <div role=dialog style="position:fixed;inset:0;background:white"><h1>Account terms</h1>
              <button>Accept</button></div>''')
            view,_=PA.snapshot(page)
            assert 'ACTIVE_DIALOG:' in view and 'Account terms' in view
            assert 'Background Owner' not in view and 'owner@example.test' not in view
        finally:browser.close()
