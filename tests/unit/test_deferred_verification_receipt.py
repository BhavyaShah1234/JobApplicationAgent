"""A one-time code that was SUBMITTED but not yet shown to be accepted becomes a short-lived receipt (tools/portal_receipts.py). The mail is
consumed only after a fresh, identity-bound look at the account, and only for the exact message the receipt names.

Real headless Chrome on private routed pages (nothing leaves the machine; the OTP is sent by a real ``fetch`` POST and its body is never
logged or stored) and the strict IMAP fake from the inbox privacy tests, extended with a UIDVALIDITY epoch. Every negative has a control that
differs by the one defect only and is then accepted."""
import imaplib
import time
from datetime import timedelta
from uuid import uuid4

import pytest
from playwright.sync_api import sync_playwright

from test_inbox_privacy import NOW, Msg, StrictImap, make, vendor_mail
from jobagent.tools import portal_receipts as R

ORIGIN = "http://127.0.0.1:8123"
OTHER = "http://127.0.0.1:8124"
ME = "agent+job42@gmail.com"
CODE = "483920"
POLL = 0.3


# --- fixtures ---------------------------------------------------------------------------------------------------------------------

class EpochImap(StrictImap):
    """StrictImap that also names the folder's UIDVALIDITY, and answers a missing UID the way a server does."""
    def __init__(self, msgs, epoch="1700000001"):
        super().__init__(msgs)
        self.epoch = epoch

    def response(self, name):
        return ("UIDVALIDITY", [self.epoch.encode()]) if self.epoch is not None and name == "UIDVALIDITY" else (name, [None])

    def uid(self, cmd, *args):
        if cmd == "FETCH" and args[0] not in self.msgs:
            self.log.append((cmd, *args))
            return "OK", [None]
        return super().uid(cmd, *args)


class Pages:
    """Routes every request to fixture HTML and records what was requested."""
    def __init__(self):
        self.html, self.served, self.bodies = {}, [], []

    def handler(self, route):
        req = route.request
        self.served.append((req.method, req.url))
        if req.method == "POST":
            self.bodies.append(req.post_data)               # kept only to prove below that the receipt holds none of it
            return route.fulfill(status=200, content_type="text/plain", body="ok")
        html = self.html.get(req.url.split("?")[0])
        route.fulfill(status=200 if html is not None else 404, content_type="text/html", body=html or "<h1>Not here</h1>")

    def paths(self):
        return [url for _, url in self.served]


@pytest.fixture(scope="module")
def chrome():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        yield browser
        browser.close()


@pytest.fixture
def site(chrome):
    context = chrome.new_context()
    pages = Pages()
    context.route("**/*", pages.handler)
    page = context.new_page()
    pages.page = page
    yield pages
    context.close()


def profile(email=ME, signout=True, extra="", head="<h1>Account details</h1>", delay_ms=0):
    out = f'<button onclick="location=\'/logout\'">Sign out</button>' if signout else ""
    if delay_ms:
        out = f'<div id=slot></div><script>setTimeout(()=>document.getElementById("slot").innerHTML=`<button>Sign out</button>`,{delay_ms})</script>'
    return f"<body>{head}<p>Signed in as {email}</p>{out}{extra}</body>"


DASH = '<h1>Applications</h1><p>You have no applications yet.</p><a href="{href}">{label}</a>'


def submit_code(site, origin=ORIGIN):
    """Send the code the way a portal page does (a real POST carrying it); return the metadata the request watcher would keep."""
    site.html[origin + "/verify"] = '<h1>Check your email</h1><input name=code autocomplete=one-time-code>'
    site.page.goto(origin + "/verify")
    started = time.monotonic()
    site.page.evaluate("code => fetch('/otp', {method: 'POST', body: 'code=' + code})", CODE)
    return R.Submission(origin=origin, method="POST", carries_selected_code=True, started=started)


def mail_in(tmp_path, epoch="1700000001", to=ME, uid="5", mid=None):
    inbox, _ = make(tmp_path / f'mail-{uuid4().hex}', [])
    msg = vendor_mail(uid, to, NOW - timedelta(minutes=1))
    if mid:
        msg.mid = mid
    inbox._imap = EpochImap([msg], epoch)
    mail, _ = inbox.wait_for_verification('https://vendor.com', NOW - timedelta(minutes=2), address=to, timeout_s=0)
    inbox._imap.log.clear()  # The receipt tests measure subsequent exact-UID header reads, not initial code selection.
    return inbox, mail


def receipt_for(site, tmp_path, origin=ORIGIN, **kw):
    inbox, mail = mail_in(tmp_path)
    receipt = R.new_receipt(mail, submit_code(site, origin), ME, **kw)
    assert receipt is not None
    return inbox, mail, receipt


def show(site, path, html, origin=ORIGIN):
    site.html[origin + path] = html
    site.page.goto(origin + path)


# --- the positive path ------------------------------------------------------------------------------------------------------------

def test_a_submitted_code_is_proven_through_the_profile_link_and_the_exact_mail_is_authorised(site, tmp_path):
    inbox, mail, receipt = receipt_for(site, tmp_path)
    site.html[ORIGIN + "/profile"] = profile()
    show(site, "/applications", DASH.format(href="/profile", label="My Profile"))     # accepted, but the page does not yet say whose account
    assert not R.prove(site.page, receipt, poll_s=POLL).accepted and receipt.hops == 0    # passive: it did not go looking
    assert site.paths().count(ORIGIN + "/profile") == 0
    link = site.page.get_by_role("link", name="My Profile")
    assert receipt.allow_profile_action(link, site.page.url)                          # the parent asks BEFORE the agent's ordinary click
    link.click()
    site.page.wait_for_url(ORIGIN + "/profile")
    proof = R.prove(site.page, receipt, poll_s=POLL)
    assert (proof.accepted, proof.hops) == (True, 1), proof
    assert not any(CODE in str(v) for v in vars(receipt).values())                    # the receipt never holds the code
    assert site.bodies == [f"code={CODE}"]                                            # it was a real code-bearing POST
    fresh = R.authorise_consume(inbox, receipt)
    assert fresh is not None and fresh.message_id == mail.message_id
    assert R.authorise_consume(inbox, receipt) is None                                # one receipt authorises one consume
    fetched = [a for a in inbox._imap.log if a[0] == "FETCH"]
    assert [a[0] for a in inbox._imap.log if a[0] != "FETCH"] == [] and all("HEADER.FIELDS" in a[2] for a in fetched)   # exact uid, headers only
    assert fetched[-1][1] == "5"


def test_proof_on_the_first_page_needs_no_hop(site, tmp_path):
    _, _, receipt = receipt_for(site, tmp_path)
    show(site, "/profile", profile())
    assert R.prove(site.page, receipt, poll_s=POLL) == R.Proof(True, "the receipt's own address and a sign-out control are visible", 0)


def test_a_sign_out_control_that_renders_late_is_waited_for_within_the_poll_budget(site, tmp_path):
    _, _, receipt = receipt_for(site, tmp_path)
    show(site, "/profile", profile(delay_ms=1500))
    assert R.prove(site.page, receipt, poll_s=3.0).accepted


def test_the_address_may_appear_in_a_readonly_field(site, tmp_path):
    _, _, receipt = receipt_for(site, tmp_path)
    show(site, "/profile", f'<h1>My details</h1><input readonly value="{ME}"><a href="#">Sign out</a>')
    assert R.prove(site.page, receipt, poll_s=POLL).accepted


# --- negatives on the page itself: each control differs by one defect --------------------------------------------------------------

BAD_PAGES = {
    "a prefilled sign-in form": f'<h1>Sign in</h1><input type=email value="{ME}"><input type=password><button>Continue</button>',
    "an authenticated page without a sign-out control": profile(signout=False),
    "a generic verified sentence only": "<h1>Thanks</h1><p>Your email was verified successfully.</p><button>Sign out</button>",
    "another identity": profile(email="someone.else@gmail.com"),
    "a longer address that ends with the receipt's": profile(email="x" + ME),
    "a longer address that starts with the receipt's": profile(email=ME + ".evil.org"),
    "a code field still visible": profile(extra="<input autocomplete=one-time-code>"),
    "a labelled code field still visible": profile(extra='<label>Enter code <input name=otp></label>'),
    "a verify button still visible": profile(extra="<button>Verify</button>"),
    "rejection text": profile(extra="<p>That code is incorrect.</p>"),
    "a pending notice": profile(extra="<p>Verification is still required.</p>"),
    "a sign-out control that is not displayed": profile(signout=False, extra='<button style="display:none">Sign out</button>'),
    "a sign-out control inside a hidden block": profile(signout=False, extra='<div hidden><button>Sign out</button></div>'),
    "a href-less non-link caption": profile(signout=False, extra='<a>Sign out</a>'),
    "a disabled sign-out control": profile(signout=False, extra='<button disabled>Sign out</button>'),
    "an aria-disabled sign-out control": profile(signout=False, extra='<a href=/logout aria-disabled=true>Sign out</a>'),
    "a transparent ancestor of sign-out": profile(signout=False, extra='<div style="opacity:0"><button>Sign out</button></div>'),
    "a transparent address": f'<h1>My profile</h1><div style="opacity:0">{ME}</div><button>Sign out</button>',
    "a modal covering the account": profile(extra='<div role=dialog aria-modal=true>Account action</div>'),
}


@pytest.mark.parametrize("name", BAD_PAGES)
def test_a_page_that_is_not_the_receipts_signed_in_account_is_not_accepted(site, tmp_path, name):
    _, _, receipt = receipt_for(site, tmp_path)
    show(site, "/profile", BAD_PAGES[name])
    proof = R.prove(site.page, receipt, poll_s=POLL)
    assert not proof.accepted, name
    assert not receipt.proven
    show(site, "/profile", profile())                                                 # the control: only the defect is gone
    assert R.prove(site.page, receipt, poll_s=POLL).accepted


# --- the POSITIVE signals (a sign-out control, the account's own address) must be really on screen --------------------------------------
# Each pair differs by the one defect: the bad page is refused, the good page is accepted by the SAME receipt. Negative signals (a password
# or code field, a verify button, rejection text) stay conservative and are not viewport-bound: see BAD_PAGES above.

def acct(who=f"<p>Signed in as {ME}</p>", out="<button>Sign out</button>", before="", tail=""):
    return f"<body>{before}<h1>Account details</h1>{who}{out}{tail}</body>"


BOX = "position:absolute;left:300px;top:200px;width:120px;height:30px;z-index:1"
VEIL = '<div style="position:fixed;left:0;top:0;right:0;bottom:0;background:#fff;z-index:9"></div>'
FAR = '<div style="height:3000px"></div>'                                   # pushes the account content far below the fold
SOFF = '<button style="{}">Sign out</button>'
POSITIVE_PAIRS = {
    "a sign-out left of the page": (acct(out=SOFF.format("position:absolute;left:-9999px;top:20px")), acct(out=SOFF.format("position:absolute;left:20px;top:20px;z-index:1"))),
    "a sign-out above the page": (acct(out=SOFF.format("position:absolute;left:20px;top:-9999px")), acct(out=SOFF.format("position:absolute;left:20px;top:20px;z-index:1"))),
    "a sign-out far to the right of the viewport": (acct(out=SOFF.format("position:absolute;left:99999px;top:20px")), acct(out=SOFF.format("position:absolute;left:20px;top:20px;z-index:1"))),
    "a sign-out under an overlay": (acct(out=f'<button style="{BOX}">Sign out</button><div style="position:absolute;left:290px;top:190px;width:160px;height:60px;z-index:5;background:#fff"></div>'),
                                    acct(out=f'<button style="{BOX}">Sign out</button>')),
    "an address under an overlay": (acct(who=f'<p style="position:absolute;left:20px;top:300px;margin:0">Signed in as {ME}</p><div style="position:absolute;left:10px;top:290px;width:600px;height:50px;z-index:5;background:#fff"></div>'),
                                    acct(who=f'<p style="position:absolute;left:20px;top:300px;margin:0">Signed in as {ME}</p>')),
    "everything under a full-page veil, below the fold": (acct(before=FAR + VEIL), acct(before=FAR)),
    "a sign-out in a zero-height clip": (acct(out='<div style="height:0;overflow:hidden"><button>Sign out</button></div>'), acct(out='<div style="overflow:hidden"><button>Sign out</button></div>')),
    "a sign-out in a zero-width clip": (acct(out='<div style="width:0;overflow:hidden"><button>Sign out</button></div>'), acct(out='<div style="overflow:hidden"><button>Sign out</button></div>')),
    "a sign-out cut away by clip-path": (acct(out='<div style="clip-path:inset(100%)"><button>Sign out</button></div>'), acct(out='<div style="clip-path:inset(0)"><button>Sign out</button></div>')),
    "an address in a zero-height clip": (acct(who=f'<div style="height:0;overflow:hidden"><p>Signed in as {ME}</p></div>'), acct(who=f'<div style="overflow:hidden"><p>Signed in as {ME}</p></div>')),
    "a sign-out hidden with the clip property": (acct(out='<button style="position:absolute;clip:rect(0,0,0,0)">Sign out</button>'), acct(out='<button style="position:absolute;z-index:1">Sign out</button>')),
    "a sign-out one pixel wide": (acct(out='<button style="width:1px;height:1px;padding:0;border:0;overflow:hidden">Sign out</button>'), acct(out="<button>Sign out</button>")),
    "a sign-out in a disabled fieldset": (acct(out="<fieldset disabled><button>Sign out</button></fieldset>"), acct(out="<fieldset><button>Sign out</button></fieldset>")),
    "a sign-out under content-visibility hidden": (acct(out='<div style="content-visibility:hidden"><button>Sign out</button></div>'), acct(out='<div style="content-visibility:visible"><button>Sign out</button></div>')),
    "a sign-out in a zero-height clip below the fold": (acct(before=FAR, out='<div style="height:0;overflow:hidden"><button>Sign out</button></div>'), acct(before=FAR, out='<div style="overflow:hidden"><button>Sign out</button></div>')),
    "an address in a zero-width clip below the fold": (acct(before=FAR, who=f'<div style="width:0;overflow:hidden"><p>Signed in as {ME}</p></div>'), acct(before=FAR, who=f'<div style="overflow:hidden"><p>Signed in as {ME}</p></div>')),
    "a sign-out cut away by clip-path below the fold": (acct(before=FAR, out='<div style="clip-path:inset(100%)"><button>Sign out</button></div>'), acct(before=FAR, out="<div><button>Sign out</button></div>")),
    "a transparent ancestor of the address": (acct(who=f'<div style="opacity:0"><p>Signed in as {ME}</p></div>'), acct(who=f'<div style="opacity:1"><p>Signed in as {ME}</p></div>')),
}


@pytest.mark.parametrize("name", POSITIVE_PAIRS)
def test_a_positive_signal_that_is_not_really_on_screen_does_not_count(site, tmp_path, name):
    bad, good = POSITIVE_PAIRS[name]
    _, _, receipt = receipt_for(site, tmp_path)
    show(site, "/profile", bad)
    proof = R.prove(site.page, receipt, poll_s=POLL)
    assert not proof.accepted, (name, proof)
    assert receipt.live() and not receipt.proven                                     # a refused look neither proves nor spends the receipt
    show(site, "/profile", good)
    assert R.prove(site.page, receipt, poll_s=POLL).accepted, name                   # the control: only the defect is gone
    assert site.page.evaluate("[scrollX, scrollY]") == [0, 0]                        # passive: it never scrolled


def test_account_content_far_below_the_fold_still_proves_without_scrolling(site, tmp_path):
    _, _, receipt = receipt_for(site, tmp_path)
    show(site, "/profile", acct(before=FAR))
    assert R.prove(site.page, receipt, poll_s=POLL).accepted
    assert site.page.evaluate("[scrollX, scrollY]") == [0, 0]


def test_a_tall_block_whose_text_is_at_the_top_is_judged_by_its_text_not_its_midpoint(site, tmp_path):
    """The identity text sits at the top of a tall block; an unrelated element covers the block's midpoint. The text is what is judged."""
    _, _, receipt = receipt_for(site, tmp_path)
    who = (f'<div style="position:relative;height:600px;width:100%">Signed in as {ME}'
           '<div style="position:absolute;left:0;top:250px;width:100%;height:200px;background:#eee;z-index:2"></div></div>')
    show(site, "/profile", acct(who=who))
    assert R.prove(site.page, receipt, poll_s=POLL).accepted


def test_a_fixed_full_page_application_shell_does_not_count_as_a_veil(site, tmp_path):
    """Single-page apps often render inside one fixed, scrolling container: content below the fold in it is still the page."""
    _, _, receipt = receipt_for(site, tmp_path)
    show(site, "/profile", f'<body><div style="position:fixed;left:0;top:0;right:0;bottom:0;overflow:auto">{acct(before=FAR)}</div></body>')
    assert R.prove(site.page, receipt, poll_s=POLL).accepted


def test_a_frozen_clock_cannot_make_polling_endless(site, tmp_path):
    """The receipt's injected clock may stand still (tests) or be slow; polling is also bounded by real time."""
    inbox, mail = mail_in(tmp_path)
    receipt = R.new_receipt(mail, R.Submission(ORIGIN, "POST", True, 1000.0), ME, clock=lambda: 1000.0)
    show(site, "/profile", acct(out=""))                                              # refused: no sign-out
    started = time.monotonic()
    proof = R.prove(site.page, receipt, poll_s=0.5)
    assert not proof.accepted and time.monotonic() - started < 5
    started = time.monotonic()
    assert not R.prove(site.page, receipt, poll_s=0).accepted and time.monotonic() - started < 3      # poll_s=0 is one look


def test_authorising_without_a_proof_returns_nothing(site, tmp_path):
    inbox, _, receipt = receipt_for(site, tmp_path)
    inbox._imap.log.clear()
    assert R.authorise_consume(inbox, receipt) is None
    assert inbox._imap.log == []                                                      # not even a read


# --- the follow-up link --------------------------------------------------------------------------------------------------------------

def refused_link(site, tmp_path, html, name):
    """The agent is about to click the only link/button on the page: the receipt must say no (and is then spent), and nothing is requested."""
    _, _, receipt = receipt_for(site, tmp_path)
    site.html[ORIGIN + "/profile"] = profile()
    site.html[OTHER + "/profile"] = profile()
    show(site, "/applications", html)
    assert receipt.allow_profile_action(site.page.locator("a, button").first, site.page.url) is False, name
    assert receipt.hops == 0 and not receipt.live() and receipt.reason.startswith("disallowed action"), (name, receipt.reason)
    assert not R.prove(site.page, receipt, poll_s=POLL).accepted                      # the page it would have reached is never trusted
    visited = {url for method, url in site.served if method == "GET" and not url.endswith("favicon.ico")}
    assert visited == {ORIGIN + "/verify", ORIGIN + "/applications"}, (name, visited)       # this module never navigated or clicked


LINKS = {
    "a logout link labelled My account": DASH.format(href="/logout", label="My account"),
    "a sign-out link by its path": DASH.format(href="/signout/profile", label="Profile"),
    "a cross-origin profile link": DASH.format(href=OTHER + "/profile", label="Profile"),
    "a link that opens another window": '<a href="/profile" target="_blank">Profile</a>',
    "a link inside a form": '<form action="/x"><a href="/profile">Profile</a></form>',
    "a link in an open dialog": '<div role="dialog"><a href="/profile">Profile</a></div>',
    "a link with a token in its query": DASH.format(href="/profile?token=abc", label="Profile"),
    "a link with an action in its query": DASH.format(href="/profile?action=delete", label="Profile"),
    "a download link": '<a href="/profile" download>Profile</a>',
    "a link that is not a profile link": DASH.format(href="/jobs", label="Jobs"),
    "an apply link": DASH.format(href="/apply/profile", label="Apply"),
    "a javascript link": '<a href="javascript:location=\'/profile\'">Profile</a>',
    "an anchor without an address": '<a onclick="location=\'/profile\'">Profile</a>',
    "a button that navigates": '<button onclick="location=\'/profile\'">Profile</button>',
    "a link that is not on screen": '<a href="/profile" style="display:none">Profile</a>',
}


@pytest.mark.parametrize("name", LINKS)
def test_only_a_read_only_same_origin_published_profile_link_may_be_clicked(site, tmp_path, name):
    refused_link(site, tmp_path, LINKS[name], name)


def test_a_dialog_open_elsewhere_blocks_even_a_good_link(site, tmp_path):
    _, _, receipt = receipt_for(site, tmp_path)
    show(site, "/applications", '<div role="dialog">Cookies</div><a href="/profile">Profile</a>')
    assert receipt.allow_profile_action(site.page.get_by_role("link", name="Profile"), site.page.url) is False


@pytest.mark.parametrize("html", [DASH.format(href="/profile?lang=en", label="Profile"), '<a href="/profile" target="_self">My profile</a>',
                                  DASH.format(href="/account/details", label="Details"), DASH.format(href="/profile", label="My Profile")])
def test_the_matching_allowed_links_pass_the_gate(site, tmp_path, html):                 # the controls for the refusals above
    _, _, receipt = receipt_for(site, tmp_path)
    show(site, "/applications", html)
    assert receipt.allow_profile_action(site.page.locator("a, button").first, site.page.url) is True and receipt.hops == 1 and receipt.live()


def click_through(site, receipt, label):
    link = site.page.get_by_role("link", name=label)
    allowed = receipt.allow_profile_action(link, site.page.url)
    if allowed:
        link.click()
        site.page.wait_for_load_state("domcontentloaded")
    return allowed


def test_two_clicks_are_allowed_and_a_third_is_refused_and_ends_the_receipt(site, tmp_path):
    _, _, receipt = receipt_for(site, tmp_path)
    site.html[ORIGIN + "/account"] = '<h1>Account</h1><a href="/details">Details</a>'
    site.html[ORIGIN + "/details"] = '<h1>Details</h1><a href="/profile">Profile</a>'
    site.html[ORIGIN + "/profile"] = profile()
    show(site, "/applications", DASH.format(href="/account", label="Account"))
    assert click_through(site, receipt, "Account") and click_through(site, receipt, "Details")
    assert click_through(site, receipt, "Profile") is False                             # the third
    assert receipt.hops == 2 and not receipt.live() and "more than two" in receipt.reason
    assert ORIGIN + "/profile" not in site.paths()
    assert not R.prove(site.page, receipt, poll_s=POLL).accepted
    _, _, two = receipt_for(site, tmp_path)                                             # the control: two clicks reach the proof
    site.html[ORIGIN + "/account"] = '<h1>Account</h1><a href="/profile">Profile</a>'
    show(site, "/applications", DASH.format(href="/account", label="Account"))
    assert click_through(site, two, "Account") and click_through(site, two, "Profile")
    assert R.prove(site.page, two, poll_s=POLL).accepted and two.hops == 2


def test_a_redirect_off_the_origin_after_an_allowed_click_ends_the_receipt(site, tmp_path):
    _, _, receipt = receipt_for(site, tmp_path)
    show(site, "/applications", DASH.format(href="/profile", label="Profile"))
    site.html[ORIGIN + "/profile"] = f'<script>location="{OTHER}/profile"</script>'
    site.html[OTHER + "/profile"] = profile()
    assert click_through(site, receipt, "Profile")
    site.page.wait_for_url(OTHER + "/profile")
    proof = R.prove(site.page, receipt, poll_s=POLL)
    assert not proof.accepted and not receipt.live() and "left the origin" in receipt.reason


# --- the pure link rule, without a browser -----------------------------------------------------------------------------------------------

def bare_receipt(**kw):
    return R.Receipt(uid="5", message_id="<m5@x>", uidvalidity="1", folder="INBOX", recipient=ME, origin=ORIGIN, started=time.monotonic(), **kw)


@pytest.mark.parametrize("href,text,ok", [
    (ORIGIN + "/profile", "Profile", True), (ORIGIN + "/me/account", "x", True), (ORIGIN + "/en/my-details", "x", True),
    (ORIGIN + "/profile/logout", "Profile", False), (ORIGIN + "/profile", "Log out", False), (ORIGIN + "/profile?next=/x", "Profile", False),
    (ORIGIN + "/profile#top", "Profile", True), ("ftp://127.0.0.1:8123/profile", "Profile", False), (OTHER + "/profile", "Profile", False),
    (ORIGIN + "/passwords", "Account", False), (ORIGIN + "/account/delete", "Account", False), (ORIGIN + "/profile", "Withdraw application", False)])
def test_the_link_rule(href, text, ok):
    assert R.allowed_anchor({"href": href, "text": text}, bare_receipt(), ORIGIN + "/applications")[0] is ok


# --- invalidation and lifetime ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("event", ["rejected", "new mail request", "human hand-off", "new credential-bearing request", "an action", "a pop-up"])
def test_events_that_end_the_receipt_make_it_permanently_ineligible(site, tmp_path, event):
    _, _, receipt = receipt_for(site, tmp_path)
    show(site, "/profile", profile())
    assert R.prove(site.page, receipt, poll_s=POLL).accepted                          # the control: untouched, the page is proof
    receipt.proven = False
    receipt.rejected() if event == "rejected" else receipt.invalidate(event)
    assert not R.prove(site.page, receipt, poll_s=POLL).accepted                      # nothing revives it, not even a perfect page
    assert receipt.reason and not receipt.live()
    receipt.invalidate("second reason")
    assert receipt.reason != "second reason"                                          # the first reason is kept


def test_an_explicit_initial_rejection_is_never_eligible_even_if_a_later_page_looks_signed_in(site, tmp_path):
    inbox, _, receipt = receipt_for(site, tmp_path)
    receipt.rejected()
    show(site, "/profile", profile())
    assert not R.prove(site.page, receipt, poll_s=POLL).accepted and R.authorise_consume(inbox, receipt) is None


def test_the_lifetime_is_120_seconds_from_before_the_submission(site, tmp_path):
    inbox, mail = mail_in(tmp_path)
    now = [1000.0]
    receipt = R.new_receipt(mail, R.Submission(ORIGIN, "POST", True, 1000.0), ME, clock=lambda: now[0])
    show(site, "/profile", profile())
    now[0] = 1119.9
    assert R.prove(site.page, receipt, poll_s=POLL).accepted
    other = R.new_receipt(mail, R.Submission(ORIGIN, "POST", True, 1000.0), ME, clock=lambda: now[0])
    now[0] = 1120.1
    assert not R.prove(site.page, other, poll_s=POLL).accepted
    assert R.authorise_consume(inbox, receipt) is None                                # proven earlier, but its lifetime is over now


def test_leaving_the_origin_invalidates_and_a_perfect_page_elsewhere_proves_nothing(site, tmp_path):
    _, _, receipt = receipt_for(site, tmp_path)
    show(site, "/profile", profile(), origin=OTHER)
    proof = R.prove(site.page, receipt, poll_s=POLL)
    assert not proof.accepted and "left the origin" in proof.reason and not receipt.live()


@pytest.mark.parametrize("a,b,ok", [
    ("https://passport.amazon.jobs/x", "https://www.amazon.jobs/y", True), ("https://www.amazon.jobs", "https://passport.amazon.jobs", True),
    ("https://www.amazon.jobs", "https://www.amazon.jobs:443/z", True),
    ("https://www.amazon.jobs", "https://www.amazon.jobs.evil.test", False), ("https://www.amazon.jobs", "http://www.amazon.jobs", False),
    ("https://www.amazon.jobs", "https://amazon.jobs", False), ("https://www.amazon.jobs", "https://jobs.amazon.com", False),
    ("https://example.com", "https://www.example.com", False), ("https://careers.example.com", "https://login.example.com", False),
    (ORIGIN, OTHER, False), (ORIGIN, ORIGIN + "/a", True), ("", ORIGIN, False), ("about:blank", "about:blank", False)])
def test_only_exact_origins_and_the_listed_amazon_aliases_match(a, b, ok):
    assert R.same_origin(a, b) is ok and R.same_origin(b, a) is ok


def test_the_amazon_alias_is_usable_in_both_directions(site, tmp_path):
    for start, end in (("https://passport.amazon.jobs", "https://www.amazon.jobs"), ("https://www.amazon.jobs", "https://passport.amazon.jobs")):
        _, _, receipt = receipt_for(site, tmp_path, origin=start)
        show(site, "/profile", profile(), origin=end)
        assert R.prove(site.page, receipt, poll_s=POLL).accepted, (start, end)


def test_a_near_miss_origin_is_refused_even_with_a_perfect_page(site, tmp_path):
    _, _, receipt = receipt_for(site, tmp_path, origin="https://passport.amazon.jobs")
    show(site, "/profile", profile(), origin="https://www.amazon.jobs.evil.test")
    assert not R.prove(site.page, receipt, poll_s=POLL).accepted


# --- what may become a receipt -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("change", [
    {"method": "GET"}, {"carries_selected_code": False}, {"origin": "http://portal.example.com"}, {"origin": ""}, {"origin": "javascript:alert(1)"}])
def test_only_a_code_bearing_post_to_a_secure_origin_becomes_pending(tmp_path, change):
    _, mail = mail_in(tmp_path)
    good = dict(origin="https://portal.example.com", method="POST", carries_selected_code=True, started=1.0)
    assert R.new_receipt(mail, R.Submission(**good), ME) is not None                  # the control
    assert R.new_receipt(mail, R.Submission(**{**good, **change}), ME) is None


def test_a_mail_that_cannot_be_named_for_good_never_becomes_pending(tmp_path):
    inbox, mail = mail_in(tmp_path)
    sub = R.Submission("https://portal.example.com", "POST", True, 1.0)
    assert R.new_receipt(mail, sub, ME) is not None
    assert R.new_receipt(mail, sub, "other@gmail.com") is None                        # not addressed to that identity
    assert R.new_receipt(mail, sub, "") is None
    for field, empty in (("uidvalidity", ""), ("message_id", ""), ("uid", "")):
        broken = type(mail)(**{**mail.__dict__, field: empty})
        assert R.new_receipt(broken, sub, ME) is None, field
    assert R.new_receipt(None, sub, ME) is None


# --- the mail guard ----------------------------------------------------------------------------------------------------------------

def proven(site, tmp_path, **kw):
    inbox, mail, receipt = receipt_for(site, tmp_path, **kw)
    show(site, "/profile", profile())
    assert R.prove(site.page, receipt, poll_s=POLL).accepted
    return inbox, mail, receipt


def reused():
    """Another message that now holds UID 5 (the same epoch, a different Message-ID)."""
    other = vendor_mail("5", ME, NOW, code="999999")
    other.mid = "<reused@x>"
    return other


def test_the_mail_guard_passes_only_the_same_message_in_the_same_mailbox_epoch(site, tmp_path):
    inbox, mail, receipt = proven(site, tmp_path)
    assert R.authorise_consume(inbox, receipt).message_id == mail.message_id          # the control


@pytest.mark.parametrize("name,change", [
    ("a changed UIDVALIDITY", lambda i: setattr(i._imap, "epoch", "1700000002")),
    ("an empty UIDVALIDITY", lambda i: setattr(i._imap, "epoch", "")),
    ("an unreported UIDVALIDITY", lambda i: setattr(i._imap, "epoch", None)),
    ("a reused UID holding another message", lambda i: i._imap.msgs.update({"5": reused()})),
    ("a message that is gone", lambda i: i._imap.msgs.pop("5")),
    ("a message no longer addressed to the identity", lambda i: setattr(i._imap.msgs["5"], "to", "somebody@gmail.com")),
    ("a transient IMAP error", lambda i: setattr(i._imap, "uid", lambda *a: (_ for _ in ()).throw(imaplib.IMAP4.error("boom")))),
])
def test_the_mail_guard_refuses_anything_that_is_not_the_stored_message(site, tmp_path, name, change):
    inbox, mail, receipt = proven(site, tmp_path)
    change(inbox)
    assert R.authorise_consume(inbox, receipt) is None, name
    assert not receipt.spent


def test_the_mail_guard_never_searches_or_falls_back_to_other_mail(site, tmp_path):
    inbox, _, receipt = proven(site, tmp_path)
    newer = vendor_mail("9", ME, NOW, code="777777")
    inbox._imap.msgs["9"] = newer
    inbox._imap.msgs.pop("5")
    assert R.authorise_consume(inbox, receipt) is None
    assert all(a[0] == "FETCH" and a[1] == "5" for a in inbox._imap.log if a[0] != "SELECT"), inbox._imap.log   # asked for uid 5 only
