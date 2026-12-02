"""An operator can pin a cross-site application entry without granting a whole ATS."""
import json
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from jobagent.tools import browser, desktop_browser as D, desktop_handoff as H

SOURCE = 'https://source.example.test/careers/42'
ENTRY = 'https://ats.example.test/apply/publication-42?lang=en'


@pytest.fixture(autouse=True)
def public_only(monkeypatch):
    monkeypatch.setattr(D, 'public_destination', lambda u: isinstance(u, str) and
        urlsplit(u).scheme == 'https' and urlsplit(u).hostname in {'source.example.test', 'ats.example.test'} and
        not urlsplit(u).username and not urlsplit(u).password)


@pytest.mark.parametrize('declared,current,expected', [
    (ENTRY, ENTRY, True), (None, ENTRY, False),
    ('https://ats.example.test', ENTRY, False),
    ('https://ats.example.test/', ENTRY, False),
    (ENTRY, ENTRY.replace('publication-42', 'publication-99'), False),
    (ENTRY, ENTRY.replace('lang=en', 'lang=fr'), False),
    (ENTRY, ENTRY+'#different-route', False),
    (ENTRY, ENTRY.replace('ats.example.test', 'other.example.test'), False),
    ('https://127.0.0.1/apply', ENTRY, False),
    ('https://user:password@ats.example.test/apply', ENTRY, False),
])
def test_only_the_explicit_exact_application_entry_is_allowed(declared, current, expected):
    class Page:
        url = current
        def evaluate(self, *args):
            raise AssertionError('This is an application, not a credential-only exception')
    assert browser.handoff_tab_allowed(SOURCE, Page(), entry_url=declared) is expected


def test_origin_trust_alone_does_not_grant_a_different_application():
    page = SimpleNamespace(url=ENTRY, evaluate=lambda *args: False)
    assert not browser.handoff_tab_allowed(SOURCE, page, ['https://ats.example.test'])


def test_a_live_handoff_can_pin_an_entry_without_restarting_or_navigating(tmp_path, monkeypatch):
    manifest = {'url': SOURCE, 'kind': 'consented', 'pid': 12345, 'protocol': D.PROTOCOL}
    store = tmp_path/'session.json'
    store.write_text(json.dumps(manifest))
    (tmp_path/'approved.json').write_text('{"old":"lease"}')
    monkeypatch.setattr(D, 'process_alive', lambda _: True)
    checked = []
    monkeypatch.setattr(H, 'validate_identity', lambda root, old, port: checked.append((root, old['pid'], port)))
    monkeypatch.setattr(H.subprocess, 'Popen', lambda *a, **kw: pytest.fail('Do not restart the browser'))
    result = H.prepare(tmp_path, SOURCE, 34567, entry_url=ENTRY)
    assert checked == [(tmp_path, 12345, 34567)]
    assert result['url'] == SOURCE and result['pid'] == 12345 and result['entry_url'] == ENTRY
    assert json.loads(store.read_text())['entry_url'] == ENTRY
    assert store.stat().st_mode & 0o777 == 0o600
    assert not (tmp_path/'approved.json').exists()


@pytest.mark.parametrize('entry', ['https://ats.example.test/', 'http://ats.example.test/apply',
                                 'https://127.0.0.1/apply', ['invalid']])
def test_invalid_entry_does_not_modify_a_session(tmp_path, entry):
    store = tmp_path/'session.json'
    store.write_text(json.dumps({'url': SOURCE, 'kind': 'consented', 'pid': 12345}))
    before = store.read_bytes()
    with pytest.raises(ValueError):
        H.prepare(tmp_path, SOURCE, 34567, entry_url=entry)
    assert store.read_bytes() == before


def test_the_broker_passes_an_explicit_entry_to_the_owned_handoff(tmp_path, monkeypatch):
    calls = []
    def prepare(root, url, port, **kwargs):
        calls.append((root, url, port, kwargs))
        return {'entry_url': kwargs['entry_url']}
    monkeypatch.setattr(H, 'prepare', prepare)
    result = D.open_request(tmp_path, {'protocol': D.PROTOCOL, 'action': 'handoff', 'url': SOURCE,
                                      'entry_url': ENTRY}, SimpleNamespace(port=34567))
    assert calls == [(D.agent_profile_root(tmp_path, SOURCE), SOURCE, 34567, {'entry_url': ENTRY})]
    assert result['entry_url'] == ENTRY and result['url'] == SOURCE and result['prepared']


def test_empty_cli_entry_is_rejected_before_connect(monkeypatch):
    import sys
    monkeypatch.setattr(sys, 'argv', ['bridge', 'handoff', SOURCE, '--application-url', ''])
    with pytest.raises(SystemExit) as error:
        D.main()
    assert error.value.code == 2


@pytest.mark.parametrize('entry', [ENTRY+'x'*2048, 'https://source.example.test/jobs/99/role/job'])
def test_oversized_or_provably_wrong_job_leaves_session_unchanged(tmp_path, entry):
    source = 'https://source.example.test/jobs/42/role/job'
    store = tmp_path/'session.json'
    store.write_text(json.dumps({'url': source, 'pid': 12345}))
    before = store.read_bytes()
    with pytest.raises(ValueError):
        H.prepare(tmp_path, source, 34567, entry_url=entry)
    assert store.read_bytes() == before
    assert not browser.handoff_tab_allowed(source, SimpleNamespace(url=entry), entry_url=entry)


@pytest.mark.parametrize('entry', ['https://source.example.test/jobs/42/role/login',
                                  'https://source.example.test/apply?req=abc',
                                  'https://ats.example.test/jobs/99'])
def test_conflicting_job_check_does_not_guess_unknown_namespaces(entry):
    assert not H.conflicting_job('https://source.example.test/jobs/42/role/job', entry)
