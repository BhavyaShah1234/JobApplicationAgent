"""A rerun may resume on a known later page of the SAME declared SmartRecruiters publication, and an expired session says so.

Only the literal /screening child of the declared canonical publication entry is accepted, with the exact query and fragment, and only for the
task, Chrome tab and origin the existing lease already approved. Nothing here grants an origin, a prefix, or any navigation."""
import io
import json
import socket
import time
from contextlib import nullcontext
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from jobagent.tools import browser, desktop_browser as D, desktop_handoff as H

HOST = 'jobs.smartrecruiters.com'
UUID = '471218a6-1308-4580-82bf-899c78e5edcc'
BASE = f'https://{HOST}/oneclick-ui/company/SAPITBusinessSysteme/publication/{UUID}'
ENTRY = BASE + '?dcr_ci=OPAQUE-VALUE'
SOURCE = 'https://source.example.test/careers/42'
LEASE = {'url': SOURCE, 'target_id': 'T1', 'origins': [D.origin(ENTRY)]}
PUBLIC_HOSTS = {HOST, 'www.smartrecruiters.com', 'source.example.test'}


@pytest.fixture(autouse=True)
def public_only(monkeypatch):
    monkeypatch.setattr(D, 'public_destination', lambda u: isinstance(u, str) and D.allowed(u) and urlsplit(u).hostname in PUBLIC_HOSTS)


class Page:
    """Everything beyond the URL is forbidden: a resume decision must never evaluate, navigate or reload."""
    def __init__(self, url): self.url = url
    def evaluate(self, *args): raise AssertionError('no page script may run for an application route')
    def goto(self, *args, **kwargs): raise AssertionError('the agent must never navigate the owner\'s tab')
    def reload(self, *args, **kwargs): raise AssertionError('the agent must never reload the owner\'s tab')


def allowed(current, *, lease=LEASE, target='T1', entry=ENTRY, requested=SOURCE):
    return browser.handoff_tab_allowed(requested, Page(current), lease=lease, target_id=target, entry_url=entry)


@pytest.mark.parametrize('current', [BASE + '/screening?dcr_ci=OPAQUE-VALUE', BASE + '/screening/?dcr_ci=OPAQUE-VALUE'])
def test_the_known_screening_page_of_the_declared_publication_is_resumed(current):
    assert allowed(current) is True


def test_the_exact_declared_entry_is_still_allowed_without_a_lease():
    assert allowed(ENTRY, lease=None, target=None) is True


@pytest.mark.parametrize('name,kwargs', [
    ('no lease', {'lease': None}), ('empty lease', {'lease': {}}),
    ('other task', {'lease': {**LEASE, 'url': 'https://source.example.test/careers/43'}}),
    ('other tab', {'target': 'T2'}), ('no target', {'target': None}),
    ('origin not leased', {'lease': {**LEASE, 'origins': ['https://other.example.test']}}),
    ('lease without origins', {'lease': {'url': SOURCE, 'target_id': 'T1'}}),
    ('no declared entry', {'entry': None}),
    ('entry is only an origin', {'entry': f'https://{HOST}/'}),
    ('entry is not a canonical publication page', {'entry': f'https://{HOST}/oneclick-ui/company/SAP/apply?dcr_ci=OPAQUE-VALUE'}),
])
def test_resume_needs_the_same_task_tab_origin_and_a_declared_canonical_entry(name, kwargs):
    assert allowed(BASE + '/screening?dcr_ci=OPAQUE-VALUE', **kwargs) is False, name


@pytest.mark.parametrize('current', [
    BASE.replace('SAPITBusinessSysteme', 'OtherCompany') + '/screening?dcr_ci=OPAQUE-VALUE',             # another tenant
    BASE[:-1] + '0/screening?dcr_ci=OPAQUE-VALUE',                                                       # one digit of the publication changed
    BASE + '/screening/extra?dcr_ci=OPAQUE-VALUE', BASE + '/screeningx?dcr_ci=OPAQUE-VALUE',
    BASE + '/screening%2e?dcr_ci=OPAQUE-VALUE', BASE + '/screening%2F..%2Fother?dcr_ci=OPAQUE-VALUE',
    BASE + '/questions?dcr_ci=OPAQUE-VALUE', BASE + '/apply?dcr_ci=OPAQUE-VALUE',                        # not an evidenced step
    BASE + '/screening?dcr_ci=OTHER-VALUE', BASE + '/screening', BASE + '/screening?dcr_ci=OPAQUE-VALUE&x=1',
    BASE + '/screening?dcr_ci=OPAQUE-VALUE#step-2',
    BASE.replace(HOST, 'www.smartrecruiters.com') + '/screening?dcr_ci=OPAQUE-VALUE',
    BASE.replace('https', 'http') + '/screening?dcr_ci=OPAQUE-VALUE',
    BASE.replace(HOST, 'user:pw@' + HOST) + '/screening?dcr_ci=OPAQUE-VALUE',
    BASE.replace(HOST, HOST + ':8443') + '/screening?dcr_ci=OPAQUE-VALUE',
    f'https://{HOST}/oneclick-ui/session/expired?redir_uri=https%3A%2F%2Fexample.test%2Fx',             # a perfect lease cannot allow this
])
def test_nothing_but_the_literal_screening_child_with_the_same_query_is_resumed(current):
    assert H.flow_route(ENTRY,current) is False  # also exercise the helper when the outer URL guard would reject first
    assert allowed(current) is False


@pytest.mark.parametrize('entry,current', [(None, ENTRY), (ENTRY, None), (ENTRY, ['x']), ('', BASE + '/screening')])
def test_flow_route_never_raises_on_unusable_input(entry, current):
    assert H.flow_route(entry, current) is False


def test_flow_route_is_a_pure_url_rule_and_the_entry_must_be_the_publication_itself():
    assert H.flow_route(ENTRY, BASE + '/screening?dcr_ci=OPAQUE-VALUE')
    assert not H.flow_route(BASE + '/screening?dcr_ci=OPAQUE-VALUE', BASE + '/screening?dcr_ci=OPAQUE-VALUE')   # equality is same_entry's job


@pytest.mark.parametrize('url,expected', [
    (f'https://{HOST}/oneclick-ui/session/expired?redir_uri=https%3A%2F%2Fexample.test%2FSECRET-TOKEN', True),
    (f'https://{HOST}/oneclick-ui/session/expired/', True),
    (f'https://{HOST}/oneclick-ui/session/expired/x', False), (f'https://{HOST}/oneclick-ui/session/expiredx', False),
    ('https://www.smartrecruiters.com/oneclick-ui/session/expired', False),
    (f'http://{HOST}/oneclick-ui/session/expired', False), (f'https://u:p@{HOST}/oneclick-ui/session/expired', False),
    (f'https://{HOST}/other/oneclick-ui/session/expired', False), (BASE + '/screening', False), (None, False), (7, False),
])
def test_only_the_exact_expired_session_page_is_recognised(url, expected):
    assert H.session_expired(url) is expected


# --- the real caller: application_context forwards the lease and chooses the message -------------------------------------------------
def handoff_world(tmp_path, monkeypatch, page_url):
    page = Page(page_url)
    ctx = SimpleNamespace(pages=[page], new_cdp_session=lambda p: SimpleNamespace(send=lambda *a, **k: {'targetInfo': {'targetId': 'T1'}}))
    page.context = ctx
    root = D.agent_profile_root(tmp_path / D.ROOT, SOURCE)
    root.mkdir(parents=True)
    (root / 'approved.json').write_text(json.dumps(LEASE))
    (tmp_path / D.ROOT / 'bridge.sock').touch()
    reply = {'ok': True, 'protocol': D.PROTOCOL, 'url': SOURCE, 'port': 9222, 'guarded': True, 'handoff': True, 'fresh': False,
             'websocket_path': '/devtools/browser/abc', 'expires_at': time.time() + 60, 'entry_url': ENTRY, 'view_url': ''}

    class Client:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def settimeout(self, timeout): pass
        def connect(self, path): pass
        def sendall(self, data): pass
        def makefile(self, *args): return io.BytesIO(json.dumps(reply).encode() + b'\n')

    remote = SimpleNamespace(contexts=[ctx], close=lambda: None)
    monkeypatch.setattr(socket, 'socket', lambda *a: Client())
    monkeypatch.setattr(socket, 'getaddrinfo', lambda host, port, *a, **k: [(2, 1, 6, '', ('93.184.216.34', 443))])
    monkeypatch.setattr(browser, 'sync_playwright', lambda: nullcontext(SimpleNamespace(
        chromium=SimpleNamespace(connect_over_cdp=lambda endpoint, **kwargs: remote))))
    return SimpleNamespace(state_dir=tmp_path)


def test_the_caller_forwards_the_lease_target_and_declared_entry_to_the_guard(tmp_path, monkeypatch):
    settings = handoff_world(tmp_path, monkeypatch, BASE + '/screening?dcr_ci=OPAQUE-VALUE')
    seen = []
    def spy(requested, page, related_urls=(), **kwargs):
        seen.append((requested, page.url, kwargs))
        raise RuntimeError('guard reached')
    monkeypatch.setattr(browser, 'handoff_tab_allowed', spy)
    with pytest.raises(RuntimeError, match='guard reached'):
        with browser.application_context('desktop', SOURCE, settings): pytest.fail('stopped by the spy')
    assert seen and seen[0][0] == SOURCE and seen[0][2]['lease'] == LEASE
    assert seen[0][2]['target_id'] == 'T1' and seen[0][2]['entry_url'] == ENTRY


def test_an_expired_session_gets_the_fixed_reason_and_never_leaks_or_follows_the_redirect(tmp_path, monkeypatch):
    expired = f'https://{HOST}/oneclick-ui/session/expired?redir_uri=https%3A%2F%2Fexample.test%2FSECRET-TOKEN123'
    settings = handoff_world(tmp_path, monkeypatch, expired)
    with pytest.raises(RuntimeError) as caught:
        with browser.application_context('desktop', SOURCE, settings): pytest.fail('must not yield')
    assert str(caught.value) == H.SESSION_EXPIRED_MESSAGE
    assert 'redir_uri' not in str(caught.value) and 'SECRET-TOKEN123' not in str(caught.value)   # Page.goto/reload would have failed the test


def test_any_other_wrong_tab_keeps_the_original_different_posting_message(tmp_path, monkeypatch):
    other = f'https://{HOST}/oneclick-ui/company/Other/publication/{UUID}?dcr_ci=OPAQUE-VALUE'
    settings = handoff_world(tmp_path, monkeypatch, other)
    with pytest.raises(RuntimeError, match='belongs to a different posting'):
        with browser.application_context('desktop', SOURCE, settings): pytest.fail('must not yield')
