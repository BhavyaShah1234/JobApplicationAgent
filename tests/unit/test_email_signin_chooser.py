"""Email auth entry is navigation; a form's own similarly named action is not."""
from types import SimpleNamespace
import json
import pytest
from playwright.sync_api import sync_playwright

from jobagent.steps import apply
from jobagent.tools import forms


@pytest.fixture
def page():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page()
        wait = page.wait_for_timeout
        page.wait_for_timeout = lambda ms: wait(min(ms, 30))
        yield page
        browser.close()


def test_fieldless_email_chooser_hands_credentials_to_the_account_agent(page):
    url = 'https://employer.test/job/123/apply'
    state = {'signed': False, 'auth_calls': 0, 'requests': []}
    login = '<h1>Sign in with email</h1><label>Email<input type=email></label><button>Continue</button>'
    chooser = '<h1>Sign In</h1><button onclick="window.social++">Sign in with Google</button>' + \
        '<button onclick="window.social++">Sign in with LinkedIn</button><button type=button ' + \
        'onclick=\'document.body.innerHTML='+json.dumps(login)+'\'>Sign in with email</button>'
    application = '<h1>Application</h1><form onsubmit="event.preventDefault();window.sent++">' + \
        '<label>Name<input required></label><label>Email<input type=email required></label>' + \
        '<label>Phone<input type=tel required></label><button>Submit Application</button></form><script>window.sent=0</script>'
    def serve(route):
        state['requests'].append(route.request.url)
        route.fulfill(content_type='text/html', body=application if state['signed'] else chooser)
    page.route('**/*', serve)
    def account(current_url):
        assert current_url == url
        assert [f.kind for f in forms.read_page(page).fields] == ['email']
        state['auth_calls'] += 1
        state['signed'] = True
        return SimpleNamespace(signed_in=True)
    view = apply._start(page, url, account, lambda _: None)
    assert len(view.fields) == 3 and state['auth_calls'] == 1
    assert all(request == url for request in state['requests'])
    assert page.evaluate('window.sent') == 0


def test_an_unresponsive_email_entry_is_not_clicked_repeatedly(page):
    page.set_content('<h1>Sign In</h1><button onclick="window.attempts++">Sign in with email</button>'
                     '<script>window.attempts=0</script>')
    with pytest.raises(apply.FormNotReady):
        apply._start(page, 'https://employer.test/apply', lambda _: pytest.fail('No credential form opened'),
                     lambda _: None, already_open=True)
    assert page.evaluate('window.attempts') == 1


@pytest.mark.parametrize('heading', ['Application', 'Sign In'])
def test_email_entry_never_sends_a_form_with_applicant_fields(page, heading):
    page.set_content('<h1>'+heading+'</h1><form onsubmit="event.preventDefault();window.sent++">'
                     '<label>Name<input required></label><button>Sign in with email</button></form>'
                     '<script>window.sent=0</script>')
    view = apply._start(page, 'https://employer.test/apply', lambda _: pytest.fail('This is not an auth form'),
                        lambda _: None, already_open=True)
    assert len(view.fields) == 1 and page.evaluate('window.sent') == 0


def test_email_chooser_is_a_usable_destination_after_a_human_challenge(page, tmp_path, monkeypatch):
    from contextlib import contextmanager
    from jobagent.tools import challenge
    page.set_content('<h1>Sign In</h1><button type=button>Sign in with email</button>')
    @contextmanager
    def recovered_session(p, hitl, ready, *args):
        assert ready(p), 'Clearing a challenge must allow the normal email-entry screen to resume'
        yield
    monkeypatch.setattr(challenge, 'session', recovered_session)
    monkeypatch.setattr(apply, '_run', lambda *a, **k: {'state': 'review'})
    assert apply._guarded_run(page, tmp_path, 'fixture', filling_strategy='original')['state'] == 'review'
