"""An optional social-login detour must never receive employer credentials."""
from types import SimpleNamespace

import pytest
from jobagent.tools import portal_auth
from jobagent.tools.portal_routes import shared_credential_refusal


@pytest.mark.parametrize('host', ['linkedin.com', 'www.linkedin.com', 'uk.linkedin.com'])
@pytest.mark.parametrize('redirected', [False, True])
def test_linkedin_detour_stops_before_vault_or_agent(monkeypatch, host, redirected):
    def forbidden(*a, **k):
        raise AssertionError('No credential read or browser action is permitted')
    monkeypatch.setattr(portal_auth, 'ensure_with_agent', forbidden)
    target = 'https://' + host + '/login'
    source = 'https://jobs.jobvite.com/employer/job/id/apply' if redirected else target
    with pytest.raises(portal_auth.PortalError, match='LinkedIn sign-in is outside'):
        portal_auth.ensure_account(SimpleNamespace(url=target), source, SimpleNamespace(get=forbidden),
                                   None, None, 'fixture@example.test', already_open=True)


@pytest.mark.parametrize('url', ['https://notlinkedin.com/login', 'https://linkedin.com.example.test/login',
                               'https://jobs.jobvite.com/employer/linkedin.com',
                               'https://careers.oracle.com/?from=linkedin.com'])
def test_boundary_uses_the_host_and_preserves_employer_flows(url):
    assert shared_credential_refusal(url) is None
