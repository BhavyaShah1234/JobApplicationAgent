"""The actual account wrapper must pass real managed named-lock admission."""

import hashlib
from types import SimpleNamespace

import pytest

from jobagent.execution import context as C
from jobagent.tools import portal_auth as P
from test_execution_context import managed


URL = 'https://portal.example.test/jobs/1'


def invoke(email):
    return P.ensure_account(SimpleNamespace(url=URL), URL, None, None, None, email)


def test_real_account_wrapper_hashes_mailbox_before_store_resource_validation(managed, monkeypatch):
    _, conn, _ = managed
    observed = []
    def agent(*args, **kwargs):
        rows = conn.execute("SELECT resource FROM execution_permits WHERE state='held' AND resource LIKE 'authentication:%'").fetchall()
        assert len(rows) == 1
        observed.append(rows[0][0])
        return 'signed-in-fixture'
    monkeypatch.setattr(P, 'ensure_with_agent', agent)
    assert invoke('  Candidate+Tag@Example.test ') == 'signed-in-fixture'
    assert invoke('candidate+tag@example.TEST') == 'signed-in-fixture'
    expected = 'authentication:' + hashlib.sha256(b'candidate+tag@example.test').hexdigest()
    assert observed == [expected, expected]
    assert '@' not in expected and 'candidate' not in expected
    assert conn.execute("SELECT COUNT(*) FROM execution_permits WHERE state='held'").fetchone()[0] == 0


def test_different_mailboxes_have_distinct_real_managed_locks(managed, monkeypatch):
    _, conn, _ = managed
    names = []
    def agent(*args, **kwargs):
        names.append(conn.execute("SELECT resource FROM execution_permits WHERE state='held'").fetchone()[0])
        return True
    monkeypatch.setattr(P, 'ensure_with_agent', agent)
    invoke('first@example.test')
    invoke('second@example.test')
    assert len(set(names)) == 2


def test_authentication_failure_releases_the_validated_named_permit(managed, monkeypatch):
    _, conn, _ = managed
    def failed(*args, **kwargs):
        assert conn.execute("SELECT COUNT(*) FROM execution_permits WHERE state='held'").fetchone()[0] == 1
        raise P.PortalError('offline fixture failure')
    monkeypatch.setattr(P, 'ensure_with_agent', failed)
    with pytest.raises(P.PortalError, match='offline fixture failure'):
        invoke('candidate@example.test')
    assert conn.execute("SELECT COUNT(*) FROM execution_permits WHERE state='held'").fetchone()[0] == 0


def test_unmanaged_account_path_adds_no_execution_permits(managed, monkeypatch):
    _, conn, _ = managed
    monkeypatch.setattr(C, 'current', lambda: None)
    passed = []
    def agent(*args, **kwargs):
        passed.append(args[5])
        return 'legacy-fixture'
    monkeypatch.setattr(P, 'ensure_with_agent', agent)
    assert invoke('candidate@example.test') == 'legacy-fixture'
    assert passed == ['candidate@example.test']
    assert conn.execute('SELECT COUNT(*) FROM execution_permits').fetchone()[0] == 0
