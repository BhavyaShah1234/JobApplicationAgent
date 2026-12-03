"""Ordinary sign-in identity: portal_receipts.account_view(snapshot, email, code_accepted=...).

A claim that the portal signed the account in needs the account's own address shown as real on-screen TEXT and a genuine visible sign-out
control; a code-entry or password form, or a prompt for a code, rules it out. The site's acceptance of a code may stand in for the sign-out
control ONLY. Pending, contradicted or rejection text and an open dialog are not part of this contract (they belong to the mail-cleanup
proof, ``judge``, which is unchanged).

First a pure matrix over snapshots (each negative has a control that differs by the one defect), then a few real-Chrome pages read through
the real ``_LOOK`` snapshot. Nothing leaves the machine."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.tools import portal_receipts as R

ME = "agent+job42@gmail.com"


def snap(**kw):
    """A snapshot of a signed-in account page, with whatever is overridden."""
    base = {"text": f"Account details Signed in as {ME}", "strict_text": f"Account details Signed in as {ME}", "values": [], "strict_values": [],
            "labels": ["Sign out"], "strict_labels": ["Sign out"], "password": False, "code_fields": [], "modal": False}
    base.update(kw)
    return base


def view(snapshot, **kw):
    return R.account_view(snapshot, ME, **kw)


# --- the positive and the identity rules ----------------------------------------------------------------------------------------------

def test_the_address_as_text_with_a_sign_out_control_is_the_signed_in_account():
    ok, reason = view(snap())
    assert ok and "sign-out" in reason
    assert view(snap(strict_labels=["Log out"]))[0] and view(snap(strict_labels=["Sign Out"]))[0] and view(snap(strict_labels=["  sign-out"]))[0]


@pytest.mark.parametrize("name,change,reason", [
    ("an address only in an input value", dict(strict_text="Account details", strict_values=[ME], values=[ME]), "not shown as text"),
    ("phantom text (in the lenient text only)", dict(strict_text="Account details"), "not shown as text"),
    ("a longer address that starts with it", dict(strict_text=f"x{ME}", text=f"x{ME}"), "not shown as text"),
    ("a longer address that ends with it", dict(strict_text=f"{ME}.evil.org", text=f"{ME}.evil.org"), "not shown as text"),
    ("another address", dict(strict_text="Signed in as someone@gmail.com"), "not shown as text"),
    ("the first name only", dict(strict_text="Hi Bhavya Welcome back", text="Hi Bhavya Welcome back"), "not shown as text"),
    ("a sign-out that is not really on screen", dict(strict_labels=[]), "no visible sign-out"),
    ("a control that is not a sign-out", dict(strict_labels=["Sign in", "My profile", "Apply"]), "no visible sign-out"),
    ("a sign-out control worded in the middle", dict(strict_labels=["Do not sign out"]), "no visible sign-out"),
])
def test_identity_and_the_control_must_both_be_real_each_with_its_control(name, change, reason):
    ok, why = view(snap(**change))
    assert not ok and reason in why, (name, why)
    assert view(snap())[0]                                                            # the control: only the defect is gone


def test_the_address_match_ignores_case_and_is_bounded_by_punctuation():
    assert view(snap(strict_text=f"Signed in as {ME.upper()}."))[0]                    # a sentence end is not part of the address
    assert view(snap(strict_text=f"({ME}) is signed in"))[0]
    assert not R.account_view(snap(), "")[0]                                           # nothing to look for proves nothing


# --- the exclusions --------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name,change,reason", [
    ("a password field", dict(password=True), "password"),
    ("an autocomplete one-time-code field", dict(code_fields=[[True, ""]]), "one-time-code"),
    ("an OTP-named field", dict(code_fields=[[False, "otp"]]), "one-time-code"),
    ("a verification-code field", dict(code_fields=[[False, "verification_code Verification code"]]), "one-time-code"),
    ("a security-code field", dict(code_fields=[[False, "Security code"]]), "one-time-code"),
    ("a bare code field", dict(code_fields=[[False, "code Code"]]), "one-time-code"),
    ("code-entry text", dict(text=f"Enter the verification code Signed in as {ME}"), "verification code"),
    ("an announcement that a code was sent", dict(text=f"We have sent a code to {ME}"), "verification code"),
    ("a one-time passcode notice", dict(text=f"Your one-time passcode {ME}"), "verification code"),
])
def test_a_code_or_password_form_rules_the_page_out(name, change, reason):
    ok, why = view(snap(**change))
    assert not ok and reason in why, (name, why)
    assert not view(snap(**change), code_accepted=True)[0], name                       # the site's acceptance never lifts a guard
    assert view(snap())[0]


@pytest.mark.parametrize("field", ["Postal code", "zip_code", "Country code", "area code", "Promo code", "Referral code", "State code"])
def test_an_ordinary_code_field_on_a_profile_page_is_not_a_one_time_code(field):
    assert view(snap(code_fields=[[False, field]]))[0], field
    assert not view(snap(code_fields=[[False, "Verification code"]]))[0]               # the control: an actual one-time code still excludes


@pytest.mark.parametrize("text", [
    "Processing your request Please wait.",                  # pending: cleanup-only (the unchanged privacy test)
    "Email not verified. Please contact support.",           # contradicted: cleanup-only
    "That code is incorrect.",                               # rejection with no code field left: cleanup-only
    "Verification is still required for your phone number.",
])
def test_pending_contradicted_and_rejection_text_do_not_count_against_ordinary_sign_in(text):
    assert view(snap(text=f"{text} {ME}", strict_text=f"{text} {ME} Sign out"))[0], text


def test_an_open_dialog_does_not_count_against_ordinary_sign_in():
    assert view(snap(modal=True))[0]


# --- the site's acceptance of a code relaxes ONLY the control ---------------------------------------------------------------------

def test_code_accepted_stands_in_for_the_sign_out_control_and_nothing_else():
    welcome = snap(strict_labels=[], labels=[], strict_text=f"Your email is verified. Welcome {ME}", text=f"Your email is verified. Welcome {ME}")
    assert not view(welcome)[0]                                                        # without the acceptance: no control, refused
    ok, why = view(welcome, code_accepted=True)
    assert ok and "acceptance" in why
    # it never supplies the identity
    assert not view(snap(strict_labels=[], strict_text="Your email is verified. Welcome", text="Your email is verified. Welcome"), code_accepted=True)[0]
    assert not view(snap(strict_labels=[], strict_text=f"Welcome x{ME}"), code_accepted=True)[0]
    assert not view(snap(strict_labels=[], strict_text="Welcome", strict_values=[ME]), code_accepted=True)[0]
    assert not R.account_view(welcome, "", code_accepted=True)[0]


def test_code_accepted_with_a_sign_out_control_is_still_fine():
    assert view(snap(), code_accepted=True)[0]


def test_judge_is_untouched_by_this_contract():
    """The strict mail-cleanup proof still refuses what ordinary sign-in accepts."""
    receipt = R.Receipt(uid="5", message_id="<m5@x>", uidvalidity="1", folder="INBOX", recipient=ME, origin="https://portal.example.test", started=0.0)
    pending = snap(text=f"Processing your request Please wait. {ME}", strict_text=f"Processing your request Please wait. {ME}")
    assert view(pending)[0]
    assert not R.judge(pending, receipt)[0]


# --- the same contract on real pages, through the real _LOOK snapshot -----------------------------------------------------------------

@pytest.fixture(scope="module")
def chrome():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        yield browser
        browser.close()


@pytest.fixture
def page(chrome):
    page = chrome.new_page(viewport={"width": 1280, "height": 800})
    yield page
    page.close()


def page_snapshot(page, html):
    page.set_content(f"<!doctype html><html><body>{html}</body></html>")
    return page.evaluate(R._LOOK)


def real(page, html, **kw):
    return R.account_view(page_snapshot(page, html), ME, **kw)


SIGNED = f"<h1>Account details</h1><p>Signed in as {ME}</p>"
CHROME_CASES = {
    "a prefilled sign-in form": (f'<h1>Sign in</h1><input type=email value="{ME}"><input type=password><button>Continue</button>', SIGNED + "<a href=#>Sign out</a>"),
    "a code-sent page with a menu sign-out hidden for visitors": (
        f'<p>We sent a code to {ME}</p><input autocomplete=one-time-code><nav style="display:none"><a href=#>Sign out</a></nav>',
        SIGNED + "<a href=#>Sign out</a>"),
    "the address only in an editable input": (f'<h1>Account</h1><input type=email value="{ME}"><a href=#>Sign out</a>', SIGNED + "<a href=#>Sign out</a>"),
    "the first name only": ("<h1>Welcome Bhavya</h1><a href=#>Sign out</a>", SIGNED + "<a href=#>Sign out</a>"),
    "an href-less sign-out caption": (SIGNED + "<a>Sign out</a>", SIGNED + "<a href=#>Sign out</a>"),
    "a transparent sign-out": (SIGNED + '<div style="opacity:0"><a href=#>Sign out</a></div>', SIGNED + '<div style="opacity:1"><a href=#>Sign out</a></div>'),
    "a phantom address": (f'<h1>Account</h1><div style="opacity:0">{ME}</div><a href=#>Sign out</a>', SIGNED + "<a href=#>Sign out</a>"),
    "an off-screen sign-out": (SIGNED + '<a href=# style="position:absolute;left:-9999px">Sign out</a>', SIGNED + '<a href=# style="position:absolute;left:20px">Sign out</a>'),
}


@pytest.mark.parametrize("name", CHROME_CASES)
def test_real_pages_that_are_not_the_signed_in_account_are_refused_with_a_control_each(page, name):
    bad, good = CHROME_CASES[name]
    assert not real(page, bad)[0], name
    assert real(page, good)[0], name                                                   # the control


def test_a_real_signed_in_profile_with_a_postal_code_input_and_a_button_sign_out_is_accepted(page):
    ok, why = real(page, SIGNED + '<label>Postal code <input name=postal_code></label><button>Sign out</button>')
    assert ok, why


def test_a_real_accepted_code_page_with_no_sign_out_needs_the_acceptance(page):
    html = f"<h1>Your email is verified. Welcome {ME}</h1>"
    assert not real(page, html)[0]
    assert real(page, html, code_accepted=True)[0]
    assert not real(page, f"<h1>Welcome {ME}</h1><input autocomplete=one-time-code>", code_accepted=True)[0]    # the guard holds


def test_a_real_pending_and_contradicted_account_page_is_still_the_account(page):
    """The two fixtures of the unchanged privacy tests: the account shows, whatever the verification text says."""
    assert real(page, f"<h1>Processing your request</h1><p>Please wait.</p><p>{ME} <a href=#>Sign out</a></p>")[0]
    assert real(page, f"<h1>Email not verified</h1><p>{ME} <a href=#>My account</a> <a href=#>Sign out</a></p>")[0]


# --- the shared form guard, for every identity route --------------------------------------------------------------------------------------

@pytest.mark.parametrize("change,expect", [
    (dict(), ""),                                                                       # nothing wants a password or a code
    (dict(password=True), "password"),
    (dict(code_fields=[[True, ""]]), "one-time-code"),
    (dict(code_fields=[[False, "Security code"]]), "one-time-code"),
    (dict(code_fields=[[False, "Postal code"]]), ""),                                   # an ordinary code field is not a one-time code
    (dict(text="Enter the verification code"), "verification code"),
    (dict(text="We have sent a code to you"), "verification code"),
    (dict(text="Processing your request Please wait. Email not verified. That code is incorrect."), ""),    # cleanup-only text is not checked
    (dict(modal=True), ""),
])
def test_the_form_refusal_is_the_three_guards_only_and_needs_no_identity(change, expect):
    why = R.account_form_refusal(snap(**change))
    assert (expect in why) if expect else why == "", (change, why)
    assert R.account_form_refusal({}) == ""                                             # an empty snapshot refuses nothing
    assert R.account_form_refusal(snap(strict_text="", strict_labels=[], text="")) == ""    # and it never looks at identity or controls


def test_account_view_uses_the_same_refusal_so_the_routes_cannot_disagree():
    for change in (dict(password=True), dict(code_fields=[[True, ""]]), dict(text=f"Enter the code Signed in as {ME}")):
        assert view(snap(**change))[1] == R.account_form_refusal(snap(**change))


def test_an_address_only_in_a_field_of_a_form_that_still_wants_a_password_is_refused_by_the_shared_guard(page):
    """The legacy routes read a profile or read-only input: with the guard asked first, a login form cannot be a signed-in account."""
    login = f'<h1>Contact information</h1><input type=email readonly value="{ME}"><input type=password>'
    assert R.account_form_refusal(page_snapshot(page, login))
    signed = f'<h1>Contact information</h1><input type=email readonly value="{ME}"><a href=#>Sign out</a>'
    assert R.account_form_refusal(page_snapshot(page, signed)) == ""                    # the control: the same field, no password
    otp = f'<h1>Check your email</h1><input type=email readonly value="{ME}"><input autocomplete=one-time-code>'
    assert R.account_form_refusal(page_snapshot(page, otp))
