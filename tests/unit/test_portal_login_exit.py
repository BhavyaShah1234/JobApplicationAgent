"""Native login command failure must be observable to a shell or queue supervisor."""
from contextlib import contextmanager
from types import SimpleNamespace
import pytest
from typer.testing import CliRunner
from jobagent import main
from jobagent.tools import browser,hitl,inbox,portal_auth,vault


@pytest.mark.parametrize('signed_in,expected_exit',[(True,0),(False,1)])
def test_portal_login_exit_matches_verified_account_outcome(monkeypatch,signed_in,expected_exit):
    @contextmanager
    def context():yield SimpleNamespace(pages=[object()])
    @contextmanager
    def mail():yield object()
    monkeypatch.setattr(browser,'persistent_context',context)
    monkeypatch.setattr(inbox,'open_inbox',mail)
    monkeypatch.setattr(vault,'open_vault',lambda:SimpleNamespace(get=lambda _: {'email':'agent@example.test'}))
    monkeypatch.setattr(hitl,'open_hitl',lambda *a:None)
    monkeypatch.setattr(main,'runlog',lambda *a:lambda _:None)
    monkeypatch.setattr(portal_auth,'ensure_account',lambda *a,**kw:portal_auth.PortalLogin('careers.example.test','unknown',signed_in=signed_in))
    result=CliRunner().invoke(main.app,['portal-login','https://careers.example.test/'])
    assert result.exit_code==expected_exit,result.output
    assert 'signed_in=True' in result.output if signed_in else 'signed_in=False' in result.output
