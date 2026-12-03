"""guest_application.is_open_application: a model's 'no account needed' is accepted only when a real guest application form is open.

The rule is about OWNERSHIP: one form container must hold the candidate's name and email fields and an application anchor (a resume-like
document slot, or a button naming the application), and must not be a utility, search, sign-up or profile form. A pure matrix first, then
real Chrome fixtures read through the real ``forms.read_page`` on private routed pages (nothing is typed, clicked or submitted; every
test asserts the URL, every field value and the request log are unchanged). Each negative has a control that differs by the one defect."""
import re

import pytest
from playwright.sync_api import Frame, sync_playwright

from jobagent.tools import guest_application as G

ORIGIN = "https://jobs.example.test"


# --- the pure rule ------------------------------------------------------------------------------------------------------------------

def form(**kw):
    base = {"names": 1, "emails": 1, "docs": 1, "password": False, "search": False, "actions": ["Submit application"], "links": [], "marks": []}
    base.update(kw)
    return base


def facts(*forms_, **page):
    base = {"complete": True, "password": False, "form_refusal": "", "auth_heading": False}
    base.update(page)
    return {"page": base, "forms": list(forms_) or [form()]}


def test_the_rule_accepts_one_form_that_owns_the_candidate_and_an_application_anchor():
    ok, why = G._decide(facts())
    assert ok and "name and email" in why
    assert G._decide(facts(form(docs=0, actions=["Apply now"])))[0]                  # a button naming the application is an anchor too
    assert G._decide(facts(form(actions=[])))[0]                                      # a resume slot alone is an anchor
    assert G._decide(facts(form(), form(names=0, emails=0, docs=0, actions=["Subscribe"], marks=["Newsletter"])))[0]   # an unrelated second form is ignored


@pytest.mark.parametrize("name,fact,reason", [
    ("an incompletely read page", facts(complete=False), "completely"),
    ("a password field on the page", facts(password=True), "password"),
    ("a one-time-code form in the candidate frame", facts(form_refusal="a one-time-code field is visible"), "one-time-code"),
    ("a sign-in heading", facts(auth_heading=True), "headed"),
    ("no form with a name and an email", facts(form(names=0)), "name and email"),
    ("a name but no email", facts(form(emails=0)), "name and email"),
    ("the fields spread over two forms", facts(form(emails=0), form(names=0)), "name and email"),
    ("a password inside the form", facts(form(password=True)), "password"),
    ("a search form", facts(form(search=True)), "search"),
    ("no resume slot and no application button", facts(form(docs=0, actions=["Send", "Cancel"])), "no resume slot"),
    ("a newsletter button", facts(form(actions=["Subscribe"])), "sign-up"),
    ("a talent network heading", facts(form(marks=["Join our Talent Network"])), "sign-up"),
    ("a profile heading", facts(form(marks=["My profile"])), "sign-up"),
    ("a create-account link", facts(form(links=["Create an account"])), "sign-up"),
    ("a contact form", facts(form(docs=0, actions=["Apply to speak to us"], marks=["Contact us"])), "sign-up"),
    ("no forms at all", {"page": facts()["page"], "forms": []}, "name and email"),
])
def test_the_rule_refuses_each_unestablished_or_utility_case_with_a_control(name, fact, reason):
    ok, why = G._decide(fact)
    assert not ok and reason in why, (name, why)
    assert G._decide(facts())[0]                                                       # the control


def test_a_verification_frame_is_not_evidence_either_way():
    """The caller's challenge controller owns CAPTCHAs; this rule has no 'challenge' fact at all."""
    assert G._decide(facts(challenge=True))[0]
    assert "challenge" not in facts()["page"]


def test_field_labels_are_never_scanned_so_a_job_alerts_checkbox_inside_a_real_application_is_fine():
    assert G._decide(facts(form(marks=["Apply for Platform Engineer", "application-form"])))[0]


# --- the field roles -------------------------------------------------------------------------------------------------------------

class F:
    def __init__(self, kind, label):
        self.kind, self.label = kind, label


@pytest.mark.parametrize("kind,label,role", [
    ("text", "First Name *", "name"), ("text", "Last name", "name"), ("text", "Full name", "name"), ("text", "Name", "name"),
    ("text", "Your name:", "name"), ("text", "Given name", "name"), ("text", "Family name", "name"), ("text", "Legal Name", "name"),
    ("text", "Company name", ""), ("text", "School name", ""), ("text", "Preferred pronouns", ""),
    ("email", "Contact", "email"), ("text", "E-mail address", "email"), ("text", "Email", "email"),
    ("checkbox", "Email notifications", ""), ("radio", "Email", ""), ("select", "Email", ""),
    ("combobox", "Email", ""), ("textarea", "Email", ""),
    ("file", "Resume/CV", "doc"), ("file", "Cover letter", "doc"), ("file", "Attach", "doc"), ("file", "", "doc"),
    ("file", "Profile photo", ""), ("file", "Company logo", ""), ("file", "Headshot image", ""),
    ("tel", "Phone", ""), ("select", "Country", ""),
])
def test_the_role_of_a_reader_field(kind, label, role):
    assert G._role(F(kind, label)) == role


# --- real pages ---------------------------------------------------------------------------------------------------------------------

class Site:
    def __init__(self):
        self.html, self.requests = {}, []

    def handler(self, route):
        req = route.request
        self.requests.append((req.method, req.url))
        body = self.html.get(req.url)
        route.fulfill(status=200 if body is not None else 404, content_type="text/html", body=body if body is not None else "<p>none</p>")


@pytest.fixture(scope="module")
def chrome():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        yield browser
        browser.close()


@pytest.fixture
def site(chrome):
    context = chrome.new_context(viewport={"width": 1280, "height": 900})
    s = Site()
    context.route("**/*", s.handler)
    s.context = context
    yield s
    context.close()


def ask(site, body, frame=None):
    """Load a page and ask the predicate; assert it changed nothing and requested nothing."""
    site.html[ORIGIN + "/job"] = f"<!doctype html><html><body>{body}</body></html>"
    if frame:
        site.html["https://boards.example.test/embed"] = f"<!doctype html><html><body>{frame}</body></html>"
    page = site.context.new_page()
    page.goto(ORIGIN + "/job")
    page.wait_for_load_state("load")
    page.wait_for_timeout(300)
    values = "[...document.querySelectorAll('input,textarea,select')].map(e => e.value)"
    before = (page.url, page.evaluate(values), list(site.requests))
    result = G.application_evidence(page)
    assert (page.url, page.evaluate(values), site.requests) == before, "the predicate navigated, typed or requested something"
    assert all(m == "GET" for m, _ in site.requests)
    page.close()
    return result


def lab(text, kind="text", name=None, owner=None):
    n = name or text.lower().replace(" ", "_").replace("/", "_")
    own = f' form="{owner}"' if owner is not None else ""
    return f'<div><label for="{n}">{text}</label><input id="{n}" name="{n}" type="{kind}"{own}></div>'


LEVER = ('<form id="application-form" action="/apply">' + lab("Full name") + lab("Email", "email") + lab("Phone", "tel") + lab("Current company") +
         lab("Resume/CV", "file") + '<button type="submit">Submit application</button></form>')
GREENHOUSE = ('<h1>Apply for this job</h1><form id="application_form" action="/submit">' + lab("First Name") + lab("Last Name") + lab("Email", "email") +
              lab("Phone", "tel") + lab("Resume/CV", "file") + lab("Cover Letter", "file") +
              '<label><input type="checkbox" name="alerts"> Subscribe to job alerts</label><button type="submit">Submit Application</button></form>')


def test_a_lever_like_guest_application_is_open(site):
    ok, why = ask(site, "<h1>Platform Engineer</h1>" + LEVER)
    assert ok, why


def test_a_greenhouse_like_guest_application_is_open_even_with_a_job_alerts_checkbox(site):
    ok, why = ask(site, GREENHOUSE)
    assert ok, why


def test_a_greenhouse_like_application_inside_an_embedded_frame_is_open(site):
    ok, why = ask(site, '<h1>Careers</h1><iframe src="https://boards.example.test/embed" width="900" height="900"></iframe>', frame=GREENHOUSE)
    assert ok, why


NEWSLETTER = '<form action="/newsletter"><h3>Newsletter</h3>' + lab("Email", "email") + '<button>Subscribe</button></form>'
SEARCH = '<form role="search"><input type="search" name="q" aria-label="Search jobs"><button>Search</button></form>'

PAIRS = {
    "an ordinary careers home with utilities": (
        '<h1>Careers</h1><a href="/apply">Apply now</a><ul><li>Platform Engineer</li><li>Data Engineer</li></ul>' + SEARCH + NEWSLETTER,
        "name and email"),
    "name and email in a newsletter with a resume-matching upload": (
        '<form action="/talent"><h2>Stay in touch</h2>' + lab("Name") + lab("Email", "email") + lab("Resume", "file") + '<button>Join</button></form>', "sign-up"),
    "an email-only sign-up": ('<form><h2>Create account</h2>' + lab("Email", "email") + '<button>Continue</button></form>', "headed"),
    "an email and password sign-up": ('<form>' + lab("Email", "email") + lab("Password", "password") + '<button>Create account</button></form>', "password"),
    "an Apply link outside a newsletter form": ('<a href="/apply">Apply</a>' + '<form action="/newsletter">' + lab("Name") + lab("Email", "email") +
                                                 '<button>Subscribe</button></form>', "sign-up"),
    "a candidate profile with a resume (no password)": (
        '<form><h2>Candidate profile</h2>' + lab("First Name") + lab("Last Name") + lab("Email", "email") + lab("Resume", "file") + '<button>Save profile</button></form>', "headed|sign-up"),
    "a profile combined with account creation and a password": (
        '<form><h2>Create your profile</h2>' + lab("First Name") + lab("Email", "email") + lab("Password", "password") + lab("Resume", "file") +
        '<button>Create account</button></form>', "password"),
    "a talent network with a resume": (
        '<form><h2>Join our Talent Network</h2>' + lab("Full name") + lab("Email", "email") + lab("Resume", "file") + '<button>Submit</button></form>', "headed|sign-up"),
    "a split resume-matching upload in another form": (
        '<form action="/contact">' + lab("Name") + lab("Email", "email") + '<button>Send</button></form>'
        '<form action="/match"><label>Upload your resume to find matching roles <input type="file" name="r"></label><button>Match me</button></form>',
        "no resume slot"),
    "a contact-us form": ('<form action="/contact"><h2>Contact us</h2>' + lab("Name") + lab("Email", "email") +
                          '<div><label for="m">Message</label><textarea id="m" name="m"></textarea></div><button>Send message</button></form>', "sign-up"),
    "a signed-in my-profile page with a resume": ('<h1>My profile</h1><form>' + lab("First Name") + lab("Email", "email") + lab("Resume", "file") +
                                                   '<button>Save</button></form>', "headed|sign-up"),
    "candidate fields that are not inside a form": ('<div id="application-form">' + lab("Full name") + lab("Email", "email") + lab("Resume/CV", "file") +
                                                    '<button type="button">Submit application</button></div>', "name and email"),
    "a sign-in header next to the application": (
        '<h1>Sign in</h1><form action="/login">' + lab("Email", "email") + lab("Password", "password") + '<button>Log in</button></form>' + LEVER, "password"),
    "an application form whose fields sit in a shadow root": (
        '<div id="host"></div><script>document.getElementById("host").attachShadow({mode:"open"}).innerHTML=' + repr(LEVER) + '</script>', "name and email"),
}


@pytest.mark.parametrize("name", PAIRS)
def test_a_page_that_is_not_an_open_guest_application_is_refused_and_the_control_is_accepted(site, name):
    body, reason = PAIRS[name]
    ok, why = ask(site, body)
    assert not ok and re.search(reason, why), (name, why)
    ok, why = ask(site, LEVER)                                                          # the control: a real guest application
    assert ok, (name, why)


def test_an_incompletely_read_page_is_refused_whatever_it_holds(site, monkeypatch):
    from jobagent.tools import forms
    real = forms.read_page

    def partial(page):
        view = real(page)
        view.coverage.unreadable.append({"url": "https://other.example.test/frame", "reason": "could not be read"})
        return view
    monkeypatch.setattr(forms, "read_page", partial)
    ok, why = ask(site, LEVER)
    assert not ok and "completely" in why
    monkeypatch.setattr(forms, "read_page", real)
    assert ask(site, LEVER)[0]                                                          # the control: the same page read completely


RECAPTCHA = "https://www.google.com/recaptcha/api2/anchor?k=fixture"


def test_a_static_verification_frame_beside_a_guest_application_is_not_a_reason_to_refuse_and_is_never_inspected(site, monkeypatch):
    """A real account-free Lever/Greenhouse form keeps its reCAPTCHA iframe after it is solved. The helper must still recognise the form
    and must not read, query or evaluate anything inside the provider frame."""
    from jobagent.tools import forms
    touched = []
    for name in ("evaluate", "locator", "query_selector", "query_selector_all", "eval_on_selector", "eval_on_selector_all", "content",
                 "inner_text", "text_content"):
        real = getattr(Frame, name)

        def spy(self, *args, _real=real, _name=name, **kwargs):
            if self.url.startswith("https://www.google.com/recaptcha/"):
                touched.append(_name)
            return _real(self, *args, **kwargs)
        monkeypatch.setattr(Frame, name, spy)
    site.html[RECAPTCHA] = "<!doctype html><html><body><div class='recaptcha-checkbox'>I am not a robot</div></body></html>"
    body = LEVER.replace("</form>", f'<iframe src="{RECAPTCHA}" width="304" height="78" title="reCAPTCHA"></iframe></form>')
    page_view = {}

    real_read = forms.read_page

    def watch(page):
        page_view["view"] = real_read(page)
        return page_view["view"]
    monkeypatch.setattr(forms, "read_page", watch)
    ok, why = ask(site, "<h1>Platform Engineer</h1>" + body)
    assert ok, why
    assert page_view["view"].coverage.challenge_frames, "the fixture must really be a verification frame to the reader"
    assert touched == [], f"the provider frame was inspected: {touched}"


def test_the_same_fields_with_a_real_form_and_an_application_button_are_accepted(site):
    """Controls for the refusals above: only the defect is removed."""
    assert ask(site, '<form action="/apply"><h2>Apply for Platform Engineer</h2>' + lab("Name") + lab("Email", "email") +
               lab("Resume", "file") + '<button>Submit application</button></form>')[0]                       # talent-network markup, but an application
    assert ask(site, '<form action="/contact">' + lab("Name") + lab("Email", "email") + lab("Resume", "file") + '<button>Send</button></form>')[0]   # the upload joins the form
    assert ask(site, '<form>' + lab("Name") + lab("Email", "email") + '<button>Apply</button></form>')[0]       # a button naming the application


def test_an_unfilled_and_a_prefilled_application_read_the_same(site):
    filled = LEVER.replace('name="full_name"', 'name="full_name" value="Pat Example"').replace('name="email"', 'name="email" value="pat@example.test"')
    assert ask(site, LEVER)[0] and ask(site, filled)[0]


def test_an_exception_while_reading_refuses(monkeypatch):
    class Boom:
        def __getattr__(self, name):
            raise RuntimeError("detached")
    ok, why = G.application_evidence(Boom())
    assert not ok and "could not be inspected" in why
    assert G.is_open_application(Boom()) is False


# --- real HTML form ownership (form="id") ----------------------------------------------------------------------------------------------

def owned(owner):
    return lab("Full name", owner=owner) + lab("Email", "email", owner=owner) + lab("Resume/CV", "file", owner=owner)


def test_fields_inside_the_application_form_but_owned_by_a_registration_form_do_not_make_it_a_guest_application(site):
    bad = ('<form id="registration" action="/register"></form>'
           '<form id="app" action="/apply"><h2>Apply</h2>' + owned("registration") + '<button type="submit">Submit application</button></form>')
    ok, why = ask(site, bad)
    assert not ok and "sign-up" in why, why
    good = ('<form id="app" action="/apply"><h2>Apply</h2>' + owned(None) + '<button type="submit">Submit application</button></form>')
    assert ask(site, good)[0]                                                           # the control: the same page, owned by the application form


def test_a_really_externally_associated_application_form_counts_when_its_fields_and_action_all_belong_to_it(site):
    external = ('<form id="app" action="/apply"></form><section><h2>Apply for Platform Engineer</h2>' + owned("app") +
                '<button type="submit" form="app">Submit application</button></section>')
    ok, why = ask(site, external)
    assert ok, why
    # the control with one defect: the action is associated with another form, so this form owns no application button... but it does own
    # the resume slot, so what must change to refuse is the form's own identity
    registration = external.replace('<form id="app" action="/apply">', '<form id="app" action="/register">')
    ok, why = ask(site, registration)
    assert not ok and "sign-up" in why, why


def test_a_control_naming_a_missing_form_is_not_attributed_to_the_form_it_sits_inside(site):
    ghost = '<form id="app" action="/apply">' + owned("ghost") + '<button type="submit">Submit application</button></form>'
    ok, why = ask(site, ghost)
    assert not ok and "name and email" in why, why
    assert ask(site, ghost.replace('form="ghost"', ""))[0]                              # the control: no dangling association


def test_a_submit_button_owned_by_a_newsletter_form_is_not_this_forms_application_button(site):
    """Visually inside the application form, but its form attribute hands it to the newsletter: it is not this form's action."""
    page = ('<form id="news" action="/newsletter"></form><form id="app" action="/apply">' + lab("Full name") + lab("Email", "email") +
            '<button type="submit" form="news">Apply</button></form>')
    ok, why = ask(site, page)
    assert not ok and "no resume slot" in why, why
    assert ask(site, page.replace(' form="news"', ""))[0]                               # the control: the button belongs to the application form


# --- a code-entry form coexisting with name, email and a resume ------------------------------------------------------------------------

def test_a_one_time_code_field_beside_name_email_and_resume_is_refused_but_a_postal_code_is_not(site):
    otp = LEVER.replace("</form>", lab("Verification code") + "</form>")
    ok, why = ask(site, otp)
    assert not ok and "one-time-code" in why, why
    assert ask(site, LEVER.replace("</form>", lab("Postal code") + lab("Country code") + "</form>"))[0]      # ordinary code fields stay fine
    autocomplete = LEVER.replace("</form>", '<input name="x" autocomplete="one-time-code" aria-label="digits"></form>')
    assert not ask(site, autocomplete)[0]


def test_a_prompt_for_an_emailed_code_beside_the_candidate_fields_is_refused(site):
    prompt = "<p>Enter the verification code we sent to your email to continue.</p>" + LEVER
    ok, why = ask(site, prompt)
    assert not ok and "verification code" in why, why
    assert ask(site, "<p>Enter your details below to apply.</p>" + LEVER)[0]           # the control: ordinary instructions


def test_the_code_guard_reads_only_the_candidate_bearing_frames(site, monkeypatch):
    """A CAPTCHA frame carries no candidate field, so it is never evaluated (the spy test above also covers the reader)."""
    seen = []
    real = Frame.evaluate

    def spy(self, *args, **kwargs):
        seen.append(self.url)
        return real(self, *args, **kwargs)
    monkeypatch.setattr(Frame, "evaluate", spy)
    site.html[RECAPTCHA] = "<!doctype html><html><body>I am not a robot</body></html>"
    body = LEVER.replace("</form>", f'<iframe src="{RECAPTCHA}" width="304" height="78" title="reCAPTCHA"></iframe></form>')
    assert ask(site, body)[0]
    assert not any(u.startswith("https://www.google.com/recaptcha/") for u in seen)


def test_email_notification_checkbox_cannot_replace_candidate_email(site):
    body = LEVER.replace(lab("Email", "email"), lab("Email notifications", "checkbox"))
    ok, reason = ask(site, body)
    assert not ok and "name and email" in reason
    assert ask(site, LEVER)[0]
