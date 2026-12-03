"""Deferred OTP cleanup through the real auth loop, request listener and IMAP.

Scripted model decisions choose actual observed controls; no acceptance or
cleanup result is mocked. All HTTP is private routed Chrome fixture traffic.
"""
import json
from datetime import datetime, UTC, timedelta
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent.tools import portal_agent as PA
from test_deferred_verification_receipt import EpochImap
from test_inbox_privacy import make, vendor_mail


ORIGIN = 'https://portal.vendor.com'
EMAIL = 'agent@gmail.com'
CODE = '246810'


@pytest.fixture
def login(tmp_path, monkeypatch):
    inbox, conn = make(tmp_path, [])
    inbox._imap = EpochImap([vendor_mail('1', EMAIL, datetime.now(UTC) + timedelta(seconds=2), code=CODE)])
    logs = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page()
        wait = page.wait_for_timeout
        page.wait_for_timeout = lambda ms: wait(min(ms, 50))
        native_outcome = PA.verification.outcome
        monkeypatch.setattr(PA.verification, 'outcome', lambda *a, **k: native_outcome(*a, **{**k, 'settle_s': .2, 'poll_s': .025}))
        monkeypatch.setattr(PA.llm, 'writer', lambda *a, **k: object())

        def run(defect='none'):
            routes, actions = [], []
            profile = f'<h1>My profile</h1><p>{EMAIL}</p><a href="/logout">Sign out</a>'
            dashboard = '<h1>Applications</h1><a href="/account">Profile</a>'
            if defect == 'dialog':
                dashboard += '<button id=alert onclick="alert(123);window.alertFinished=true">Notice</button>'
            if defect == 'other_action':
                dashboard += '<input aria-label="Nickname">'
            if defect == 'new_credentials':
                dashboard += '<input type=password aria-label=Password><button id=again>Continue</button><script>document.getElementById("again").onclick=async()=>{await fetch("/auth",{method:"POST",body:"password=correct-password"});location="/details"}</script>'
            request = 'await (await fetch("/otp",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({otp:document.getElementById("code").value})})).text();'
            if defect == 'no_post':
                request = ''
            if defect == 'beacon':
                request = 'navigator.sendBeacon("/telemetry","code=246810");await fetch("/otp",{method:"POST",body:"hash=unbound"});'
            if defect == 'ambiguous_posts':
                request += 'await fetch("/telemetry",{method:"POST",body:"event=filled"});'
            if defect == 'wrong_code_body':
                request = 'await fetch("/otp",{method:"POST",body:"unrelated=999999"});'
            if defect == 'cross_origin':
                dashboard = dashboard.replace('href="/account"', 'href="https://other.vendor.com/account"')
            html = ('<h1>Enter the verification code</h1><input id=code autocomplete=one-time-code>'
                    '<button id=verify>Verify</button><script>document.getElementById("verify").onclick=async()=>{' + request +
                    'location="/applications"};</script>')
            def serve(route):
                r = route.request
                routes.append((r.method, r.url))
                if r.method == 'POST':
                    return route.fulfill(status=422 if defect=='http_error' else 200, body='ok')
                path = r.url.split(ORIGIN)[-1]
                if r.url.startswith('https://other.vendor.com'):
                    content = profile
                else:
                    content = {'/verify': html, '/applications': dashboard,
                               '/account': '<h1>Account</h1><a href="/details">My details</a>', '/details': profile.replace('<a href="/logout">Sign out</a>', '<a href="/profile">My profile</a>') if defect=='ordinary_identity' else profile}.get(path, '')
                route.fulfill(status=200, content_type='text/html', body=content)
            page.route('**/*', serve)
            page.goto(ORIGIN + '/verify')
            script = [('code_sent', None, ''), ('fill', '#code', '{CODE}')]
            if defect == 'dialog':
                script += [('click', '#alert', '')]
            if defect == 'human':
                script += [('need_human', None, '')]
            if defect == 'other_action':
                script += [('fill', 'input[aria-label=Nickname]', '{FIRST_NAME}')]
            if defect == 'new_credentials':
                script += [('fill', 'input[type=password]', '{PASSWORD}'), ('click', '#again', '')]
            else:
                script += [('click', 'a', '')]
                if defect != 'cross_origin':
                    script += [('click', 'a', '')]
            script += [('signed_in', None, '')] * 3
            steps = iter(script)
            def model(*args, **kwargs):
                action, selector, value = next(steps)
                actions.append(action)
                index = None
                if selector:
                    ref = page.locator(selector).first.get_attribute('data-agent-auth-ref')
                    assert ref, 'native auth observation must bind the action'
                    index = int(ref.rsplit(':', 1)[-1])
                return PA.AuthAction(action=action, frame=0, element=index, value=value, thought='fixture decision')
            monkeypatch.setattr(PA.llm, 'structured_invoke', model)
            out = PA.run(page, page.url, {'EMAIL': EMAIL, 'PASSWORD': 'correct-password', 'FIRST_NAME': 'Bhavya'}, inbox,
                         SimpleNamespace(ask=lambda *a, **k: 'done'), 'vendor.com', logs.append)
            return out, routes, actions

        yield run, inbox, conn, logs
        browser.close()


def test_actual_submitted_code_then_two_native_profile_clicks_proves_exact_mail(login):
    run, inbox, conn, logs = login
    out, routes, actions = run()
    if not out['verified_mail']:
        print('Deferred verification diagnostic:', json.dumps({'out':out,'logs':logs,'routes':routes}))
    assert out['state'] == 'signed_in' and out['verified_mail'], (out, logs, routes)
    assert inbox._imap.moved == ['1']
    assert actions == ['code_sent', 'fill', 'click', 'click', 'signed_in']
    assert routes == [('GET', ORIGIN + '/verify'), ('POST', ORIGIN + '/otp'),
                      ('GET', ORIGIN + '/applications'), ('GET', ORIGIN + '/account'), ('GET', ORIGIN + '/details')]
    assert conn.execute("SELECT consumed_message_id FROM agent_actions WHERE status='consumed'").fetchone()[0] == '<m1@x>'
    assert any('delayed identity proof' in line for line in logs)
    assert CODE not in json.dumps(out) and CODE not in '\n'.join(logs)


@pytest.mark.parametrize('defect', ['no_post', 'wrong_code_body', 'cross_origin', 'human', 'other_action', 'new_credentials', 'dialog', 'beacon', 'ambiguous_posts', 'http_error'])
def test_later_signed_in_does_not_claim_an_unbound_or_interrupted_code(login, defect):
    run, inbox, conn, _ = login
    out, _, _ = run(defect)
    assert not out['verified_mail']
    assert inbox._imap.moved == []
    assert not conn.execute("SELECT 1 FROM agent_actions WHERE status='consumed'").fetchall()


@pytest.mark.parametrize('body,expected', [
    ('otp=246810', True), ('{"verificationCode":"246810"}', True), ('{"code":246810}', True),
    ('{"analytics":"a246810b"}', False), ('code=12468101', False), ('code=999999', False),
    ('&'.join('x=a' for _ in range(201)), False), ('{"code":true}', False),
])
def test_submission_metadata_binds_exact_code_values_without_retaining_body(body, expected):
    assert PA._body_has_code(body, CODE) is expected


def test_receipt_cleanup_strictness_does_not_veto_normal_current_identity(login):
    run, inbox, _, _ = login
    out, _, _ = run('ordinary_identity')
    assert out['state'] == 'signed_in'
    assert not out['verified_mail'] and inbox._imap.moved == []


def test_shared_employer_credentials_never_enter_linkedin_account_flow(monkeypatch):
    from jobagent.tools import portal_auth
    def forbidden(*a, **k):
        raise AssertionError('No account agent or vault lookup is permitted')
    monkeypatch.setattr(portal_auth, 'ensure_with_agent', forbidden)
    for url in ('https://www.linkedin.com/login', 'https://linkedin.com/login', 'https://uk.linkedin.com/login'):
        with pytest.raises(portal_auth.PortalError, match='LinkedIn sign-in is outside'):
            portal_auth.ensure_account(SimpleNamespace(url=url), url, SimpleNamespace(get=forbidden), None, None, EMAIL)
    assert PA.account_route_refusal('https://notlinkedin.com/login') is None
    assert PA.account_route_refusal('https://linkedin.com.example.test/login') is None


@pytest.mark.parametrize('attributes', ['autocomplete=one-time-code', 'name=verificationCode', 'id=otp'])
def test_an_unlabelled_otp_never_becomes_its_own_observed_caption(attributes):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page()
        page.set_content('<h1>Verify your account</h1><input ' + attributes + '><button>Verify</button>')
        page.locator('input').fill(CODE)
        view, _ = PA.snapshot(page)
        assert CODE not in view
        assert 'Verification code' in view or 'verificationCode' in view or 'otp' in view
        browser.close()
