"""Sign-in that ends inside the requested posting's own application may continue into filling, without claiming a signed-in account.

Real headless Chrome on privately routed https fixtures; the model's choices are scripted; every identity and code is a fixture."""
from datetime import datetime, UTC, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from playwright.sync_api import sync_playwright

from jobagent.steps import apply
from jobagent.tools import application_handoff as H
from jobagent.tools import guest_application, portal_agent as PA, portal_auth
from test_deferred_verification_receipt import EpochImap
from test_inbox_privacy import make, vendor_mail

ORIGIN = "https://careers.vendor.com"
ENTRY = ORIGIN + "/en/sites/jobsearch/job/346620/apply/email"
SECTION = ORIGIN + "/en/sites/jobsearch/job/346620/apply/section/1"
EMAIL = "agent@gmail.com"

IDENTITY = ('<label>Last Name <input required></label><label>First Name <input required></label>'
            f'<label>Email Address <input type=email required value="{EMAIL}"></label>')
IMPORT = '<label>Import your profile from resume / CV/RESUME <input type=file></label>'


def application(inner=IDENTITY + IMPORT, heading="Contact Information", buttons="<button>NEXT</button>", outside=""):
    return (f'<h1>{heading}</h1><form onsubmit="window.sent=true;return false">{inner}<button type=button>Apply with Indeed</button>'
            f'{buttons}</form>{outside}')


CODE = ('<h1>Confirm Your Identity</h1><form onsubmit="return false">' + "".join(
    f'<input aria-label="Enter verification code digit {i} of six." required>' for i in range(1, 7)) + "<button>VERIFY</button></form>")
EMAIL_ONLY = '<h1>Sign in</h1><form><label>Email Address <input type=email></label><button>Next</button></form>'


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        instance = pw.chromium.launch(channel="chrome", headless=True)
        yield instance
        instance.close()


@pytest.fixture
def site(browser):
    context = browser.new_context()
    page = context.new_page()
    wait = page.wait_for_timeout
    page.wait_for_timeout = lambda ms: wait(min(ms, 40))
    pages, served = {}, []

    def serve(route):
        served.append((route.request.method, route.request.url))
        route.fulfill(status=200, content_type="text/html", body=pages.get(route.request.url, "<p>nothing</p>"))
    page.route("**/*", serve)

    def show(html, url=SECTION):
        pages[url] = html
        page.goto(url)
        return page
    yield SimpleNamespace(page=page, pages=pages, served=served, show=show)
    context.close()


# --- the address -------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("requested,current,same", [
    (ENTRY, SECTION, True), (ENTRY, ENTRY, True), (ENTRY + "?utm_source=x", SECTION, True),
    (ORIGIN + "/job/R-12/apply", ORIGIN + "/job/R-12/apply/section/2", True),
    (ENTRY, ORIGIN + "/en/sites/jobsearch/job/346621/apply/section/1", False),
    (ENTRY, ORIGIN + "/en/sites/other/job/346620/apply/section/1", False),
    (ENTRY, "https://other.vendor.com/en/sites/jobsearch/job/346620/apply/section/1", False),
    (ENTRY, "http://careers.vendor.com/en/sites/jobsearch/job/346620/apply/section/1", False),
    (ENTRY, "https://user:pw@careers.vendor.com/en/sites/jobsearch/job/346620/apply/section/1", False),
    (ENTRY, ORIGIN + ":8443/en/sites/jobsearch/job/346620/apply/section/1", False),
    (ENTRY, ORIGIN + "/en/sites/jobsearch/job/346620", False),
    (ENTRY, ORIGIN + "/en/sites/jobsearch/job/346620/applying", False),
    (ORIGIN + "/en/sites/jobsearch/job/346620", SECTION, False),
    (ORIGIN + "/job/search/apply", ORIGIN + "/job/search/apply", False),
    (ORIGIN + "/jobs/346620/apply", ORIGIN + "/jobs/346620/apply", False),
    (ENTRY, "about:blank", False), (ENTRY, "https://[bad", False),
])
def test_only_application_routes_of_one_posting_match(requested, current, same):
    assert H.same_application(requested, current) is same


@pytest.mark.parametrize("posting,same", [
    (None, True), ("", True), (ORIGIN + "/en/sites/jobsearch/job/346620", True), (ORIGIN + "/en/sites/jobsearch/job/346620/", True),
    (ENTRY, True), (ORIGIN + "/en/sites/jobsearch/job/346620/senior-engineer", True),
    (ORIGIN + "/en/sites/jobsearch/job/999999", False), (ORIGIN + "/en/sites/jobsearch", False), (ORIGIN + "/careers", False),
    (ORIGIN + "/en/sites/jobsearch/job/3466200", False), ("https://other.vendor.com/en/sites/jobsearch/job/346620", False),
])
def test_the_posting_that_was_asked_for_binds_both_addresses(posting, same):
    assert H.same_application(ENTRY, SECTION, posting) is same


def test_another_jobs_application_cannot_bind_itself_when_the_asked_posting_is_known():
    other = ENTRY.replace("346620", "999999")
    assert H.same_application(other, SECTION.replace("346620", "999999"))                            # alone it is consistent
    assert not H.same_application(other, SECTION.replace("346620", "999999"), ORIGIN + "/en/sites/jobsearch/job/346620")


# --- the page ----------------------------------------------------------------------------------------------------------------------

def test_the_requested_postings_application_form_is_recognised(site):
    assert H.open_application(site.show(application()), ENTRY) == (True, "one form holds the candidate's name and email with an application anchor")


NOT_APPLICATIONS = {
    "split code": CODE,
    "password": application(IDENTITY + IMPORT + '<label>Password <input type=password></label>'),
    "email only": EMAIL_ONLY,
    "mixed sign-up": application(heading="Create an account"),
    "talent network": application(buttons="<button>Join our talent network</button>"),
    "newsletter": application(buttons="<button>Subscribe to job alerts</button>"),
    "profile": application(IDENTITY + IMPORT, heading="My profile"),
    "apply-with button as the only anchor": application(IDENTITY),
    "document outside the identity form": application(IDENTITY, outside="<form>" + IMPORT + "</form>"),
    "no form": IDENTITY + IMPORT,
}


@pytest.mark.parametrize("name", NOT_APPLICATIONS)
def test_other_screens_of_the_same_address_are_not(site, name):
    found, why = H.open_application(site.show(NOT_APPLICATIONS[name]), ENTRY)
    assert not found, (name, why)


@pytest.mark.parametrize("url", [ORIGIN + "/en/sites/jobsearch/job/999999/apply/section/1",
                                 "https://other.vendor.com/en/sites/jobsearch/job/346620/apply/section/1"])
def test_the_same_form_elsewhere_is_not(site, url):
    assert not H.open_application(site.show(application(), url), ENTRY)[0]


def test_the_guest_predicate_is_unchanged_unless_a_document_is_required(site):
    page = site.show(application(IDENTITY))                                        # only the application-sounding button
    assert guest_application.application_evidence(page)[0]
    found, why = guest_application.application_evidence(page, require_document=True)
    assert not found and "owns no resume or document slot" in why


# --- the account agent ---------------------------------------------------------------------------------------------------------------

@pytest.fixture
def agent(site, tmp_path, monkeypatch):
    inbox, conn = make(tmp_path, [])
    inbox._imap = EpochImap([vendor_mail("1", EMAIL, datetime.now(UTC) + timedelta(seconds=2), code="246810")])
    monkeypatch.setattr(PA.llm, "writer", lambda *a, **k: object())

    def run(html, goal="sign_in", action="click", url=ENTRY):
        site.show(html, url)
        script = iter([(action, "text=NEXT")] + [("failed", None)] * 3)

        def model(*a, **k):
            act, selector = next(script)
            index = None
            if selector and act == "click":
                index = int(site.page.locator(selector).first.get_attribute("data-agent-auth-ref").rsplit(":", 1)[-1])
            return PA.AuthAction(action=act, frame=0, element=index, value="", thought="fixture decision")
        monkeypatch.setattr(PA.llm, "structured_invoke", model)
        # the sign-in was requested at the email step; the agent finds itself on the section the portal moved to
        return PA.run(site.page, ENTRY, {"EMAIL": EMAIL, "PASSWORD": "fixture-password"}, inbox,
                      SimpleNamespace(ask=lambda *a, **k: "done"), "vendor.com", lambda *_: None, goal=goal)
    yield run, inbox, conn


def test_stopping_at_the_application_boundary_reports_the_open_application(site, agent):
    run, inbox, conn = agent
    out = run(application(), url=SECTION)
    assert out["state"] == "application_open" and out["application_proof"] and not out["verified_mail"] and not out["registered"]
    assert inbox._imap.moved == [] and not conn.execute("SELECT 1 FROM agent_actions WHERE status='consumed'").fetchall()
    assert not site.page.evaluate("!!window.sent")


@pytest.mark.parametrize("goal,action,html,url", [
    ("register", "click", application(), SECTION),
    ("reset_password", "click", application(), SECTION),
    ("sign_in", "failed", application(), SECTION),                                   # a model's claim is never the boundary
    ("sign_in", "click", application(IDENTITY), SECTION),                            # nothing there makes it a boundary or a proof
    ("sign_in", "click", application(), ORIGIN + "/en/sites/jobsearch/job/999999/apply/section/1"),
])
def test_nothing_else_reports_it(site, agent, goal, action, html, url):
    run, inbox, _ = agent
    out = run(html, goal=goal, action=action, url=url)
    assert out["state"] != "application_open" and "application_proof" not in out and inbox._imap.moved == [], out
    assert not site.page.evaluate("!!window.sent") or html == application(IDENTITY)


# --- the wrapper keeps the account's recorded state ------------------------------------------------------------------------------------

@pytest.mark.parametrize("before", [{}, {"email": EMAIL, "password": "kept", "verified": True, "account": True, "no_account": False}])
def test_an_open_application_claims_nothing_about_the_account(site, monkeypatch, before):
    key = "portal:careers.vendor.com"
    stored = {key: dict(before)} if before else {}
    vault = SimpleNamespace(get=lambda k: stored.get(k), set=lambda k, **v: stored.update({k: v}))
    visits = []
    monkeypatch.setattr(portal_auth, "PortalMemory", lambda *a: SimpleNamespace(data={}, note=lambda *a: None,
                                                                              record_visit=lambda *a, **k: visits.append(a)))
    monkeypatch.setattr(portal_auth.db, "record_agent_domain", lambda *a: None)
    monkeypatch.setattr(portal_auth, "candidate_values", lambda email, password: {"EMAIL": email, "PASSWORD": password})
    monkeypatch.setattr(portal_auth, "portal_password", lambda v: "shared")
    monkeypatch.setattr(PA, "run", lambda *a, **k: {"state": "application_open", "application_proof": "fixture proof",
                                                   "registered": False, "verified_mail": False, "steps": []})
    monkeypatch.setattr(portal_auth.challenge, "goto", lambda *a, **k: None)
    result = portal_auth.ensure_with_agent(site.show(application()), ENTRY, vault, SimpleNamespace(conn=None), None, EMAIL,
                                           log=lambda _: None)
    assert result.application_ready is True and result.application_proof.startswith("one form holds")
    assert not (result.signed_in or result.created or result.verified_mail or result.reset) and visits == []
    record = stored[key]
    for name in ("verified", "account", "no_account"):
        if name in before:
            assert record[name] == before[name]
        else:
            assert not record.get(name)
    assert "created" not in record


@pytest.mark.parametrize("posting,ready", [(ORIGIN + "/en/sites/jobsearch/job/346620", True),
                                           (ORIGIN + "/en/sites/jobsearch/job/999999", False), (ORIGIN + "/en/sites/jobsearch", False)])
def test_the_wrapper_binds_the_asked_posting_and_still_claims_nothing(site, monkeypatch, posting, ready):
    key = "portal:careers.vendor.com"
    stored = {key: {"email": EMAIL, "password": "kept", "verified": True, "account": True}}
    vault = SimpleNamespace(get=lambda k: stored.get(k), set=lambda k, **v: stored.update({k: v}))
    monkeypatch.setattr(portal_auth, "PortalMemory", lambda *a: SimpleNamespace(data={}, note=lambda *a: None,
                                                                              record_visit=lambda *a, **k: pytest.fail("no visit")))
    monkeypatch.setattr(portal_auth.db, "record_agent_domain", lambda *a: None)
    monkeypatch.setattr(portal_auth, "candidate_values", lambda email, password: {"EMAIL": email, "PASSWORD": password})
    monkeypatch.setattr(portal_auth.challenge, "goto", lambda *a, **k: None)
    monkeypatch.setattr(PA, "run", lambda *a, **k: {"state": "application_open", "application_proof": "p", "registered": False,
                                                   "verified_mail": False, "steps": []})
    page = site.show(application())
    result = portal_auth.ensure_with_agent(page, ENTRY, vault, SimpleNamespace(conn=None), None, EMAIL, log=lambda _: None,
                                           account_url=posting)
    assert result.application_ready is ready and not result.signed_in
    assert stored[key]["verified"] is True and stored[key]["account"] is True


# --- the coordinator ----------------------------------------------------------------------------------------------------------------

def login(ready=True, signed=False):
    return portal_auth.PortalLogin("careers.vendor.com", "oracle", signed_in=signed, application_ready=ready, application_proof="p")


def entering(site, then, result, url_after=SECTION):
    """The email step's callback: what a portal does after the code (it moves the same tab on, without a new document load)."""
    calls = []

    def ensure(url):
        calls.append(url)
        site.page.evaluate("([u, html]) => { history.pushState({}, '', u); document.body.innerHTML = html }", [url_after, then])
        return result
    return ensure, calls


def test_a_later_authentication_step_continues_in_the_open_application(site):
    page = site.show(CODE, ENTRY)
    from jobagent.tools import forms
    ensure, calls = entering(site, application(), login())
    assert apply._resume_authentication(page, forms.read_page(page), ensure, lambda *_: None, set()) is True
    assert calls == [ENTRY] and page.url == SECTION and [m for m, _ in site.served] == ["GET"]


def unready():
    fake = MagicMock()
    fake.signed_in = False                                                   # application_ready is then a truthy mock, not True
    return fake


@pytest.mark.parametrize("why,result,then,url_after", [
    ("no typed outcome", lambda: login(ready=False), application(), SECTION),
    ("a truthy fake", unready, application(), SECTION),
    ("a truthy string", lambda: SimpleNamespace(signed_in=False, application_ready="yes"), application(), SECTION),
    ("an untyped failure", lambda: SimpleNamespace(signed_in=False), application(), SECTION),
    ("now a code screen", lambda: login(), CODE, SECTION),
    ("now another posting", lambda: login(), application(), ORIGIN + "/en/sites/jobsearch/job/999999/apply/section/1"),
])
def test_anything_unconfirmed_still_stops(site, why, result, then, url_after):
    page = site.show(CODE, ENTRY)
    from jobagent.tools import forms
    ensure, _ = entering(site, then, result(), url_after)
    with pytest.raises(apply.FormNotReady, match="did not complete"):
        apply._resume_authentication(page, forms.read_page(page), ensure, lambda *_: None, set())


def test_the_start_keeps_the_open_form_instead_of_loading_the_posting_again(site):
    site.pages[ENTRY] = CODE
    ensure, calls = entering(site, application(), login())
    view = apply._start(site.page, ENTRY, ensure, lambda *_: None)
    assert calls == [ENTRY] and site.page.url == SECTION
    assert any(f.label.startswith("Last Name") for f in view.fields)
    assert [u for m, u in site.served] == [ENTRY]                               # one load: nothing was reloaded afterwards
    assert not site.page.evaluate("!!window.sent")


def test_the_start_still_stops_on_an_unproven_failure(site):
    site.pages[ENTRY] = CODE
    ensure, calls = entering(site, application(), login(ready=False))
    with pytest.raises(RuntimeError, match="sign-in did not complete"):
        apply._start(site.page, ENTRY, ensure, lambda *_: None)
    assert calls == [ENTRY]


JOB = ORIGIN + "/en/sites/jobsearch/job/346620"


@pytest.mark.parametrize("entry,after,continues", [
    (ENTRY, SECTION, True),
    # redirected to another job BEFORE the code screen: consistent with itself, but not what was asked for
    (ENTRY.replace("346620", "999999"), SECTION.replace("346620", "999999"), False),
    (ENTRY, SECTION.replace("346620", "999999"), False),
])
def test_the_coordinator_binds_to_the_job_that_was_asked_for(site, entry, after, continues):
    from jobagent.tools import forms
    page = site.show(CODE, entry)
    ensure, _ = entering(site, application(), login(), after)
    run = lambda: apply._resume_authentication(page, forms.read_page(page), ensure, lambda *_: None, set(), JOB)
    if continues:
        assert run() is True
    else:
        with pytest.raises(apply.FormNotReady, match="did not complete"):
            run()


def test_the_start_binds_to_its_source_posting(site):
    other = ENTRY.replace("346620", "999999")
    site.pages[other] = CODE
    ensure, calls = entering(site, application(), login(), SECTION.replace("346620", "999999"))
    with pytest.raises(RuntimeError, match="sign-in did not complete"):
        apply._start(site.page, other, ensure, lambda *_: None, fallback=JOB)
    assert calls == [other]
