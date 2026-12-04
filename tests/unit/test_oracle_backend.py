"""Only the open document's own single BASE declaration binds a separate Oracle backend. Every request is intercepted."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.tools import oracle_backend as O

SITE = "https://careers.oracle.com"
API = "https://eeho.fa.us2.oraclecloud.com"
POSTING = SITE + "/en/sites/jobsearch/job/346620"
URL = POSTING + "/apply/section/2"


def base(href="/en/sites/jobsearch", api=API + ":443", fa=API + ":443", vanity=SITE + "/", extra=""):
    attrs = {"href": href, "data-apibaseurl": api, "data-fahosturl": fa, "data-vanitybaseurl": vanity}
    return "<base " + " ".join(f'{k}="{v}"' for k, v in attrs.items() if v is not None) + f' data-sitenumber="CX_1" {extra}>'


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        instance = pw.chromium.launch(channel="chrome", headless=True)
        yield instance
        instance.close()


@pytest.fixture
def show(browser):
    context = browser.new_context()
    page = context.new_page()

    def go(head, url=URL, body="<form></form>"):
        context.unroute("**/*")
        context.route("**/*", lambda r: r.fulfill(content_type="text/html", body=f"<!doctype html><html><head>{head}</head><body>{body}</body></html>"))
        page.goto(url)
        return page.main_frame
    yield go
    context.close()


def test_the_captured_front_and_backend_bind_to_the_canonical_origin(show):
    frame = show(base())
    bound = O.bind(frame, POSTING)
    assert bound.origin == API and bound.valid()
    bound.close()
    assert not bound.valid()
    bound.close()                                                                       # closing again is harmless
    for handle in (bound._owner, bound._base):
        with pytest.raises(Exception):
            handle.evaluate("x => x")


def test_another_brand_and_tenant_bind_by_their_own_declaration(show):
    site, api = "https://jobs.fixture-brand.test", "https://abcd.fa.em3.oraclecloud.com"
    posting = site + "/de/sites/talent/job/777001"
    frame = show(base("/de/sites/talent/", api, api + "/", site), url=posting + "/apply/email")
    assert O.bind(frame, posting).origin == api


@pytest.mark.parametrize("head", ["", '<base href="/en/sites/jobsearch">', '<link href="https://eeho.fa.us2.oraclecloud.com/x.css">'])
def test_no_declaration_binds_nothing(show, head):
    assert O.bind(show(head), POSTING) is None


@pytest.mark.parametrize("head,body", [
    (base() + base(), ""), (base() + "<base href='/x'>", ""), ("", base()),
    (base(api=None), ""), (base(fa=None), ""), (base(vanity=None), ""),
    (base(fa="https://other.fa.us2.oraclecloud.com"), ""),
    (base(vanity="https://careers.oracle.com.evil.test/"), ""), (base(vanity=SITE + "/en"), ""),
    (base(api=API + "/hcmRestApi", fa=API + "/hcmRestApi"), ""), (base(api=API + "?x=1", fa=API + "?x=1"), ""),
    (base(api=API + "#x", fa=API + "#x"), ""), (base(api="https://u@eeho.fa.us2.oraclecloud.com", fa="https://u@eeho.fa.us2.oraclecloud.com"), ""),
    (base(api="http://eeho.fa.us2.oraclecloud.com", fa="http://eeho.fa.us2.oraclecloud.com"), ""),
    (base(api="https://eeho.fa.us2.oraclecloud.com.evil.test", fa="https://eeho.fa.us2.oraclecloud.com.evil.test"), ""),
    (base(api="https://eviloraclecloud.com", fa="https://eviloraclecloud.com"), ""),
    (base(api="https://oraclecloud.com", fa="https://oraclecloud.com"), ""),
    (base(api="https://127.0.0.1", fa="https://127.0.0.1"), ""), (base(api="https://localhost", fa="https://localhost"), ""),
    (base(api="https://eeho.fa.us2.oraclecloud.com.", fa="https://eeho.fa.us2.oraclecloud.com."), ""),
    (base(api="sameorigin", fa="sameorigin"), ""),
    (base(href="/en/sites/other"), ""), (base(href="/en/sites/jobs"), ""), (base(href="/"), ""),
    (base(href="/en/sites/jobsearch/../jobsearch"), ""), (base(href="//careers.oracle.com/en/sites/jobsearch"), ""),
    (base(href=API + "/en/sites/jobsearch"), ""), (base(href="/en/sites/jobsearch?x=1"), ""), (base(href=None), ""),
])
def test_a_present_but_unclear_declaration_is_an_error(show, head, body):
    with pytest.raises(O.Error):
        O.bind(show(head, body=body or "<form></form>"), POSTING)


@pytest.mark.parametrize("posting", [SITE + "/en/sites/jobsearch/job/999999", "https://careers.fixture.test/en/sites/jobsearch/job/346620"])
def test_a_declaration_never_binds_another_posting(show, posting):
    with pytest.raises(O.Error):
        O.bind(show(base()), posting)


@pytest.mark.parametrize("change", [
    "document.querySelector('base').setAttribute('data-apibaseurl','https://x.fa.us2.oraclecloud.com')",
    "document.querySelector('base').setAttribute('data-fahosturl','https://x.fa.us2.oraclecloud.com')",
    "document.querySelector('base').setAttribute('href','/en/sites')",
    "(b=>b.replaceWith(b.cloneNode(true)))(document.querySelector('base'))",
    "document.head.appendChild(document.createElement('base'))",
    "document.body.appendChild(document.querySelector('base'))",
    "document.querySelector('base').remove()",
    "history.pushState({}, '', '/en/sites/jobsearch/job/346620/apply/section/3')",
])
def test_any_later_change_ends_the_binding(show, change):
    frame = show(base())
    bound = O.bind(frame, POSTING)
    frame.evaluate("() => { " + change + " }")
    assert not bound.valid()
    bound.close()


def test_a_new_document_at_the_same_address_ends_the_binding(show):
    frame = show(base())
    bound = O.bind(frame, POSTING)
    show(base())
    assert not bound.valid() and O.bind(frame, POSTING).valid()


JPMC = "https://jpmc.fa.oraclecloud.com"
SPACE = "/hcmUI/CandidateExperience/en/sites/CX_1002"
OWN = JPMC + SPACE + "/job/210801295"


def test_the_default_layout_binds_its_own_origin_when_both_other_attributes_are_empty(show):
    frame = show(base(SPACE, JPMC + ":443", "", ""), url=OWN + "/apply/email")
    bound = O.bind(frame, OWN)
    assert bound.origin == JPMC and bound.valid()
    frame.evaluate("document.querySelector('base').setAttribute('data-fahosturl','https://other.fa.oraclecloud.com')")
    assert not bound.valid()
    bound.close()


@pytest.mark.parametrize("api,fa,vanity", [
    (API, "", ""), ("https://other.fa.oraclecloud.com", "", ""), (JPMC + ":8443", "", ""),
    (JPMC, "", None), (JPMC, None, ""), (JPMC, None, None), (JPMC, "", JPMC), (JPMC, JPMC, ""),
    (JPMC, API, JPMC), (API, JPMC, JPMC), (JPMC, " ", " "),
])
def test_blank_attributes_never_excuse_another_origin_a_half_blank_pair_or_a_mismatch(show, api, fa, vanity):
    with pytest.raises(O.Error):
        O.bind(show(base(SPACE, api, fa, vanity), url=OWN + "/apply/email"), OWN)


def test_the_full_layout_on_its_own_origin_still_binds(show):
    assert O.bind(show(base(SPACE, JPMC, JPMC, JPMC + "/"), url=OWN + "/apply/email"), OWN).origin == JPMC
