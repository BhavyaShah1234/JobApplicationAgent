"""A recovery model's 'link_sent' claim cannot replace the actual request."""
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent.tools import portal_agent as agent


REQUEST = '''<h1>Forgot Your Password?</h1>
  <p>Enter your username or email address, and we'll send you a link to reset your password.</p>
  <form onsubmit="event.preventDefault(); window.requests++;
    document.body.innerHTML='<h1>Check Your Email</h1><p>We have sent you a reset email.</p>'">
    <label>Username or email address<input value="fixture@example.test"></label>
    <button>Continue</button></form><script>window.requests=0</script>'''


@pytest.fixture
def page(monkeypatch, tmp_path):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page()
        page.route('https://auth.example.test/**', lambda r: r.fulfill(
            content_type='text/html', body=REQUEST))
        page.goto('https://auth.example.test/u/reset-password/request/tenant')
        page.wait_for_timeout = lambda ms: None
        monkeypatch.setattr(agent, '_settle_unknown', lambda page: None)
        monkeypatch.setattr(agent, '_lockout_file', lambda host: tmp_path/'lockout.json')
        monkeypatch.setattr(agent, '_rejections_file', lambda host: tmp_path/'rejections.json')
        monkeypatch.setattr(agent.llm, 'writer', lambda *a, **kw: object())
        monkeypatch.setattr(agent.verification, 'outcome', lambda *a, **kw: 'unknown')
        try:
            yield page
        finally:
            browser.close()


def run(page, monkeypatch, actions, wait):
    actions = iter(actions)
    monkeypatch.setattr(agent.llm, 'structured_invoke', lambda *a, **kw: next(actions))
    return agent._run(page, page.url, {}, SimpleNamespace(wait_for_verification=wait), None,
                      'careers.example.test', lambda msg: None, None, [], 'reset_password', [])


def test_premature_claim_must_submit_the_request_before_waiting(page, monkeypatch):
    calls = []
    def wait(*args, **kwargs):
        assert page.evaluate('window.requests') == 1, 'No reset email was actually requested'
        calls.append(1)
        return SimpleNamespace(subject='Reset your password'), SimpleNamespace(
            link='https://auth.example.test/reset-password/set', code=None)
    result = run(page, monkeypatch, [
        agent.AuthAction(action='link_sent', thought='The page says it will send a reset email'),
        agent.AuthAction(action='click', frame=0, element=1, thought='Submit the reset request'),
        agent.AuthAction(action='link_sent', thought='The page now confirms delivery'),
        agent.AuthAction(action='failed', thought='End the fixture after reading its email'),
    ], wait)
    assert calls == [1]
    assert any('confirmation' in step.lower() for step in result['steps'])


@pytest.mark.parametrize('claim', ['link_sent', 'code_sent'])
def test_repeated_unconfirmed_claims_stop_without_an_inbox_wait(page, monkeypatch, claim):
    result = run(page, monkeypatch,
                 [agent.AuthAction(action=claim, thought='An email will be sent')]*3,
                 lambda *a, **kw: pytest.fail('The request form was not submitted'))
    assert result['state'] == 'failed'
    assert 'confirm' in result['reason'].lower()
    assert page.evaluate('window.requests') == 0


@pytest.mark.parametrize('html', [
    '<h1>Check Your Email</h1><p>We have sent you a link to reset your password.</p>',
    '<h1>Check Your Email</h1><p>We\u2019ve sent an email with instructions.</p>'
    '<label>Email<input value="fixture@example.test" readonly></label><button>Resend</button>',
    '<h1>Enter your code</h1><p>We sent a verification code to your email.</p><input aria-label="Code">',
    '<h1>Enter your code</h1><p>We sent a verification code to your email.</p>'
    '<input aria-label="Code"><input type=password disabled><input type=password disabled>',
])
def test_real_confirmation_still_waits_once_and_never_resends(page, monkeypatch, html):
    page.set_content(html)
    calls = []
    def wait(*args, **kwargs):
        calls.append(1)
        raise TimeoutError('No mail in the fixture')
    result = run(page, monkeypatch,
                 [agent.AuthAction(action='link_sent', thought='Delivery was acknowledged')], wait)
    assert calls == [1]
    assert 'No recovery email' in result['reason']


@pytest.mark.parametrize('html', [
    REQUEST,
    '<h1>Reset password</h1><p>An email will be sent after you click Continue.</p>'
    '<label>Email<input></label><button>Continue</button>',
    '<h1>Reset password</h1><p>Enter your email.</p>'
    '<label>Email<input></label><button>We have sent your reset email</button>',
    '<h1>Check Your Email</h1><p>The email has not been sent. Try again.</p>'
    '<label>Email<input></label><button>Continue</button>',
    '<h1>Check Your Email</h1><p>No email was sent.</p>',
    '<h1>Set a new password</h1><input type=password><input type=password>',
])
def test_request_help_errors_and_new_password_forms_are_not_delivery_receipts(page, html):
    page.set_content(html)
    view, frames = agent.snapshot(page)
    assert agent.recovery_delivery_refusal(view, frames)


def test_another_frames_email_message_cannot_confirm_the_active_request(page):
    page.set_content('<h1>We have sent you an email</h1><iframe src="https://auth.example.test/request"></iframe>')
    page.frame_locator('iframe').locator('button').wait_for()
    view, frames = agent.snapshot(page)
    assert agent.recovery_delivery_refusal(view, frames)
