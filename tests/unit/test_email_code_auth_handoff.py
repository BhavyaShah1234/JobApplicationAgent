"""A credential-only split one-time-code screen belongs to the account agent, never to the application filling planner."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.steps import apply
from jobagent.tools import challenge, forms

WORDS = ["one", "two", "three", "four", "five", "six", "seven", "eight"]


def boxes(count=6, label="Enter verification code digit {n} of {total}.", total=None, kind="text", frame=0):
    total = total or WORDS[count - 1]
    return [forms.Field(i, kind, label.format(n=i + 1, total=total), required=True, frame=frame) for i in range(count)]


def view(fields=None, buttons=("Back to Job Details", "VERIFY", "Send New Code"), headings=("Confirm Your Identity",)):
    return forms.PageView(boxes() if fields is None else fields, list(buttons), [], list(headings), {})


@pytest.mark.parametrize("screen", [
    view(),
    view(boxes(4), headings=["Verify your email"], buttons=["Verify Code"]),
    view(boxes(8, label="Enter the security code digit {n} of {total}", total="8"), headings=["Confirm your email address"],
         buttons=["Confirm"]),
    view(boxes(6, label="Enter one-time code digit {n} of {total}.", kind="tel"), headings=["Sign in"]),
])
def test_a_credential_only_split_code_screen_is_authentication(screen):
    assert apply._authentication_page(screen) is True
    assert not apply._account_with_application(screen)


def swapped():
    fields = boxes()
    fields[0], fields[1] = fields[1], fields[0]
    return fields


def two_frames():
    fields = boxes()
    fields[5] = forms.Field(5, "text", fields[5].label, frame=1)
    return fields


@pytest.mark.parametrize("why,screen", [
    ("an application question beside the boxes", view([*boxes(), forms.Field(6, "text", "First Name")])),
    ("a resume upload beside the boxes", view([*boxes(), forms.Field(6, "file", "Resume")])),
    ("a missing box", view(boxes(6)[:5])),
    ("a box out of order", view(swapped())),
    ("boxes of two frames", view(two_frames())),
    ("a stated total that differs", view(boxes(6, total="eight"))),
    ("three boxes only", view(boxes(3))),
    ("a drop-down among them", view(boxes(6, kind="select"))),
    ("an image code", view(boxes(6, label="Enter the characters shown in the image, digit {n} of {total}"))),
    ("a code of another kind", view(boxes(6, label="Enter referral code digit {n} of {total}"))),
    ("a postal code split in boxes", view(boxes(6, label="Postal code digit {n} of {total}"))),
    ("an unrelated heading", view(headings=["Application questions"])),
    ("a signature heading", view(headings=["Verify your signature"])),
    ("no heading", view(headings=[])),
    ("no verify action", view(buttons=["Send New Code"])),
    ("an application submit action", view(buttons=["VERIFY", "Submit Application"])),
    ("an apply action", view(buttons=["VERIFY", "Apply Now"])),
    ("a send-application action", view(buttons=["VERIFY", "Send Application"])),
    ("a bare send of something else", view(buttons=["VERIFY", "Send my application"])),
    ("no fields", view([])),
])
def test_anything_else_stays_out_of_the_account_agent(why, screen):
    assert apply._authentication_page(screen) is False, why


class Page:
    url = "https://careers.example.test/en/sites/jobsearch/job/1/apply/email"


def test_the_account_agent_gets_it_once_and_the_same_screen_is_not_retried():
    calls, attempted = [], set()
    ensure = lambda url: calls.append(url) or type("Auth", (), {"signed_in": True})()
    assert apply._resume_authentication(Page(), view(), ensure, lambda *_: None, attempted) is True
    assert calls == [Page.url]
    with pytest.raises(apply.FormNotReady, match="unresolved authentication"):
        apply._resume_authentication(Page(), view(), ensure, lambda *_: None, attempted)
    assert calls == [Page.url]


@pytest.mark.parametrize("ensure,message", [
    (None, "no account agent"),
    (lambda url: type("Auth", (), {"signed_in": False})(), "did not complete"),
])
def test_an_unfinished_sign_in_never_falls_through_to_filling(ensure, message):
    with pytest.raises(apply.FormNotReady, match=message):
        apply._resume_authentication(Page(), view(), ensure, lambda *_: None, set())


def test_the_application_email_code_challenge_is_still_a_human_step():
    text = "A verification code was sent to you. To submit your application, enter the code below."
    assert challenge._APPLICATION_EMAIL_CODE.search(text)


# --- the observed structure read by the real reader ---------------------------------------------------------------------------------

@pytest.mark.parametrize("resend", ["Send New Code", "Resend code", "Resend", "Send a new verification code", "Send again"])
def test_a_resend_code_button_does_not_make_it_an_application_screen(resend):
    assert apply._authentication_page(view(buttons=["VERIFY", resend]))


def oracle_html(extra=""):
    segments = "".join(
        f'<div class="pin-code-input__segment"><input id="pin-code-{i}" type="text" required maxlength="1" '
        f'aria-label="Enter verification code digit {i} of six."></div>' for i in range(1, 7))
    return f"""<!doctype html><button aria-label="Back to Job Details" role="link">&lt;</button><h1>Confirm Your Identity</h1>
    <p>The verification code was sent to this email address: someone@example.test. When you get the code, type the code into the field
    to confirm your identity and complete your job application.</p>
    <form onsubmit="window.sent=true;return false"><fieldset class="pin-code-fieldset"><div class="pin-code-input">{segments}</div></fieldset>
    {extra}<button type="submit">VERIFY</button><button type="button">Send New Code</button></form>
    <div class="oda-chat-none" style="display:none"><div class="oda-chat-footer-actions"><button title="Upload File">u</button>
    <textarea required aria-label="Chat"></textarea><div><input type="file" class="oda-chat-none"></div></div></div>"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        instance = pw.chromium.launch(channel="chrome", headless=True)
        yield instance
        instance.close()


def read(browser, html):
    page = browser.new_page()
    page.set_content(html)
    return page, forms.read_page(page)


def test_the_observed_oracle_screen_as_the_reader_sees_it(browser):
    page, seen = read(browser, oracle_html())
    try:
        assert [f.label for f in seen.fields] == [f"Enter verification code digit {i} of six." for i in range(1, 7)]   # as captured live
        assert apply._authentication_page(seen), (seen.headings, seen.buttons, [(f.kind, f.label) for f in seen.fields])
        assert not challenge.detect(page)                                  # not a human-only challenge
        assert page.evaluate("[...document.querySelectorAll('input[id^=pin]')].every(e=>!e.value) && !window.sent")
    finally:
        page.close()


def test_the_same_screen_with_an_application_question_is_not_taken_over(browser):
    page, seen = read(browser, oracle_html('<label>First Name <input required></label>'))
    try:
        assert not apply._authentication_page(seen)
    finally:
        page.close()
