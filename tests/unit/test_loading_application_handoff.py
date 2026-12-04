"""A mounted application is evidence; its intermediate empty shell only permits waiting."""
import json
import time
import pytest
from playwright.sync_api import sync_playwright
from jobagent.tools import application_handoff as H
from test_auth_application_after_code import ORIGIN, ENTRY, SECTION, PROFILE
from test_auth_application_after_code import test_a_real_code_transition_hands_off_before_any_application_model_call as run_auth_transition


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as pw:
        value = pw.chromium.launch(channel='chrome', headless=True)
        yield value
        value.close()


def shell(extra=''):
    return '<h1>Job application form</h1><form></form>' + extra


def test_delayed_owned_form_is_waited_for_without_any_input_or_submission(browser):
    page = browser.new_page()
    page.route('**/*', lambda route: route.fulfill(status=200, content_type='text/html', body=shell(
        '<script>window.events=[];for(const t of ["input","change","click","submit"])'
        'document.addEventListener(t,()=>events.push(t),true);setTimeout(()=>document.body.innerHTML='
        + json.dumps(PROFILE) + ',400)</script>')))
    try:
        page.goto(SECTION)
        assert H.wait_for_open_application(page, ENTRY, settle_s=2, poll_s=.02)[0]
        assert page.get_by_label('Postal Code').input_value() == ''
        assert page.evaluate('events') == [] and not page.evaluate('!!window.sent')
    finally:
        page.close()


def test_native_account_loop_waits_for_the_delayed_mount_without_a_third_model_call(browser, tmp_path, monkeypatch):
    delayed = shell('<script>setTimeout(()=>document.body.innerHTML=' + json.dumps(PROFILE) + ',3000)</script>')
    run_auth_transition(browser, tmp_path, monkeypatch, ORIGIN, SECTION, delayed, True)


def test_a_detected_human_challenge_ends_only_the_wait_without_interaction(browser, monkeypatch):
    from jobagent.tools import challenge
    page = browser.new_page()
    page.route('**/*', lambda route: route.fulfill(status=200, content_type='text/html', body=shell()))
    monkeypatch.setattr(challenge, 'detect', lambda *a, **kw: object())
    try:
        page.goto(SECTION)
        assert not H.wait_for_open_application(page, ENTRY, settle_s=30)[0]
    finally:
        page.close()


@pytest.mark.parametrize('result', ['expired', 'interrupted'])
def test_account_loop_stops_or_reenters_its_challenge_controller_without_another_model_action(browser, monkeypatch, result):
    from jobagent.tools import portal_agent as PA
    page = browser.new_page()
    page.route('**/*', lambda route: route.fulfill(status=200, content_type='text/html', body=PROFILE))
    calls, checks = [], []
    real_wait = page.wait_for_timeout
    page.wait_for_timeout = lambda ms: real_wait(min(ms, 10))
    monkeypatch.setattr(PA, 'recent_lockout', lambda *a: None)
    monkeypatch.setattr(PA, 'too_many_recent_rejections', lambda *a: None)
    monkeypatch.setattr(PA, '_settle_unknown', lambda *a: checks.append(1))
    monkeypatch.setattr(PA.llm, 'writer', lambda *a, **kw: object())
    monkeypatch.setattr(PA.llm, 'structured_invoke', lambda *a, **kw: pytest.fail('No new account-model action is needed'))
    def wait(*a, **kw):
        calls.append(1)
        return ((False, H.WAIT_EXPIRED) if result == 'expired' else
                (False, H.WAIT_INTERRUPTED) if len(calls) == 1 else H.open_application(*a, **kw))
    monkeypatch.setattr(H, 'wait_for_open_application', wait)
    try:
        page.goto(SECTION)
        out = PA._run(page, ENTRY, {'EMAIL':'agent@gmail.com'}, None, None, 'vendor.com', lambda _: None,
                      None, [], 'sign_in', [{'selected_code':True}])
        if result == 'expired':
            assert out['state'] == 'failed' and out['reason'] == H.WAIT_EXPIRED
            assert len(calls) == len(checks) == 1
        else:
            assert out['state'] == 'application_open'
            assert len(calls) == len(checks) == 2
        assert page.get_by_label('Postal Code').input_value() == '' and not page.evaluate('!!window.sent')
    finally:
        page.close()


@pytest.mark.parametrize('extra', [
    '<label>Password<input type=password></label>',
    '<label>Code<input autocomplete=one-time-code></label>',
    '<p>Your verification code is incorrect</p>',
    '<p>Access denied</p>',
])
def test_authentication_or_rejection_never_becomes_a_loading_handoff(browser, extra):
    page = browser.new_page()
    page.route('**/*', lambda route: route.fulfill(status=200, content_type='text/html', body=shell(extra)))
    try:
        page.goto(SECTION)
        started = time.monotonic()
        assert not H.wait_for_open_application(page, ENTRY, settle_s=30)[0]
        assert time.monotonic()-started < 5
    finally:
        page.close()


@pytest.mark.parametrize('target,html', [
    (SECTION, shell()),
    (ORIGIN+'/en/sites/jobsearch/job/999999/apply/section/1', PROFILE),
    (SECTION, '<h1>Careers</h1><form></form>'),
])
def test_a_stuck_shell_wrong_job_or_unidentified_page_never_grants_handoff(browser, target, html):
    page = browser.new_page()
    page.route('**/*', lambda route: route.fulfill(status=200, content_type='text/html', body=html))
    try:
        page.goto(target)
        assert not H.wait_for_open_application(page, ENTRY, settle_s=.15, poll_s=.02)[0]
    finally:
        page.close()
