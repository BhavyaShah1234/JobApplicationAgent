"""An emailed code split over one labelled box per digit is entered box by box, and only into one complete, unambiguous group.

Real headless Chrome on private routed pages, the real sign-in loop, request listener and strict IMAP fake; only the model's choices are
scripted. All codes are fixtures."""
import json
from datetime import datetime, UTC, timedelta
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent.tools import email_code, portal_agent as PA
from test_deferred_verification_receipt import EpochImap
from test_inbox_privacy import make, vendor_mail

ORIGIN = "https://portal.vendor.com"
EMAIL = "agent@gmail.com"
CODE = "246810"
WORD = "six"


def box(i, total=WORD, extra=""):
    return (f'<div class=seg><input id="pin-code-{i}" type="text" class=pin aria-label="Enter verification code digit {i} of {total}."'
            f' {extra}></div>')


def group(indices=range(1, 7), extra="", suffix=""):
    return '<fieldset class="pin-code-fieldset">' + "".join(box(i, extra=extra) for i in indices) + suffix + "</fieldset>"


# A React-like controlled input: whatever lands in one box is cut to a single character, as Oracle's boxes did.
CONTROLLED = "document.addEventListener('input',e=>{if(e.target.classList.contains('pin'))e.target.value=e.target.value.slice(0,1)},true);"
SEND = """async function send(){window.sends=(window.sends||0)+1;
  const code=[...document.querySelectorAll('.pin')].map(e=>e.value).join('');
  if(code.length!==6)return;
  await fetch('/otp',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({otp:code})});
  location='/details';}"""
VARIANTS = {
    "controlled": "",
    "advance": "document.addEventListener('input',e=>{const n=e.target.closest('.seg')?.nextElementSibling?.querySelector('input');"
               "if(e.target.value&&n)n.focus()},true);",
    # every keystroke re-creates the boxes, keeping only their values
    "rerender": "document.addEventListener('input',()=>setTimeout(()=>{const f=document.querySelector('fieldset');if(!f)return;"
                "const v=[...f.querySelectorAll('input')].map(e=>e.value);const g=f.cloneNode(true);"
                "g.querySelectorAll('input').forEach((e,i)=>{[...e.attributes].filter(a=>a.name.startsWith('data-')).forEach(a=>e.removeAttribute(a.name));e.value=v[i]});"
                "f.replaceWith(g)},0),true);",
    # the sixth character submits by itself; the next page shows a button that must not be pressed
    "autosubmit": "document.addEventListener('input',e=>{if([...document.querySelectorAll('.pin')].every(x=>x.value))send()},true);",
    # it submits itself only later, with the boxes still shown meanwhile
    "late": "document.addEventListener('input',e=>{if([...document.querySelectorAll('.pin')].every(x=>x.value))setTimeout(send,700)},true);",
    # the request leaves at once and the page moves on later: pressing Verify now would send the code twice
    "inflight": "document.addEventListener('input',e=>{const v=[...document.querySelectorAll('.pin')].map(x=>x.value).join('');"
                "if(v.length===6&&!window.auto){window.auto=1;fetch('/otp',{method:'POST',headers:{'Content-Type':'application/json'},"
                "body:JSON.stringify({otp:v})}).then(()=>setTimeout(()=>location='/details',700))}},true);",
}


def code_page(variant="controlled", fields=None):
    maxlength = "maxlength=1" if variant == "advance" else ""
    return ("<h1>Confirm Your Identity</h1><p>The verification code was sent to your email.</p>"
            + (fields if fields is not None else group(extra=maxlength))
            + '<button id=verify onclick="send()">VERIFY</button><button type=button>Send New Code</button>'
            + "<script>" + SEND + CONTROLLED + VARIANTS[variant] + "</script>")


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        instance = pw.chromium.launch(channel="chrome", headless=True)
        yield instance
        instance.close()


@pytest.fixture
def login(browser, tmp_path, monkeypatch):
    inbox, conn = make(tmp_path, [])
    inbox._imap = EpochImap([vendor_mail("1", EMAIL, datetime.now(UTC) + timedelta(seconds=2), code=CODE)])
    logs = []
    context = browser.new_context()
    page = context.new_page()
    wait = page.wait_for_timeout
    page.wait_for_timeout = lambda ms: wait(min(ms, 50))
    native_outcome = PA.verification.outcome
    monkeypatch.setattr(PA.verification, "outcome", lambda *a, **k: native_outcome(*a, **{**k, "settle_s": 1.0, "poll_s": .025}))
    monkeypatch.setattr(PA.llm, "writer", lambda *a, **k: object())

    def run(html, target="#pin-code-1", value="{CODE}"):
        posts = []
        profile = (f'<h1>My profile</h1><p>{EMAIL}</p><a href="/logout">Sign out</a>'
                   '<button onclick="fetch(\'/extra\',{method:\'POST\'})">Continue</button>')

        def serve(route):
            r = route.request
            if r.method == "POST":
                posts.append((r.url.removeprefix(ORIGIN), r.post_data))
                return route.fulfill(status=200, body="ok")
            route.fulfill(status=200, content_type="text/html",
                          body={"/verify": html, "/details": profile}.get(r.url.removeprefix(ORIGIN), ""))
        page.route("**/*", serve)
        page.goto(ORIGIN + "/verify")
        script = iter([("code_sent", None, ""), ("fill", target, value)] + [("signed_in", None, "")] * 3)

        def model(*args, **kwargs):
            action, selector, text = next(script)
            index = None
            if selector:
                index = int(page.locator(selector).first.get_attribute("data-agent-auth-ref").rsplit(":", 1)[-1])
            return PA.AuthAction(action=action, frame=0, element=index, value=text, thought="fixture decision")
        monkeypatch.setattr(PA.llm, "structured_invoke", model)
        out = PA.run(page, page.url, {"EMAIL": EMAIL, "PASSWORD": "correct-password"}, inbox,
                     SimpleNamespace(ask=lambda *a, **k: "done"), "vendor.com", logs.append)
        return out, posts, page

    yield run, inbox, logs
    context.close()


@pytest.mark.parametrize("variant,target,value", [
    ("controlled", "#pin-code-1", "{CODE}"), ("controlled", "#pin-code-1", "{CODE[0]}"), ("controlled", "#pin-code-4", "{CODE}"),
    ("advance", "#pin-code-1", "{CODE}"), ("rerender", "#pin-code-1", "{CODE}"), ("autosubmit", "#pin-code-1", "{CODE}"),
    ("late", "#pin-code-1", "{CODE}"), ("inflight", "#pin-code-1", "{CODE}"),
])
def test_the_whole_code_is_distributed_submitted_once_and_proven(login, variant, target, value):
    run, inbox, logs = login
    out, posts, page = run(code_page(variant), target, value)
    assert out["state"] == "signed_in" and out["verified_mail"], (out, posts, logs)
    assert posts == [("/otp", json.dumps({"otp": CODE}, separators=(",", ":")))], posts           # one submission, nothing else pressed
    assert inbox._imap.moved == ["1"]
    assert CODE not in json.dumps(out) and CODE not in "\n".join(logs)


def test_a_page_that_moved_on_before_verify_is_pressed_gets_no_press(login, monkeypatch):
    run, inbox, logs = login
    native = email_code.fill

    def moved(frame, target, code, before_last=None):
        entered = native(frame, target, code, before_last=before_last)       # the boxes were still there ...
        frame.page.goto(ORIGIN + "/details")                                 # ... and the next page, with its own Continue, won
        return entered
    monkeypatch.setattr(PA.email_code, "fill", moved)
    out, posts, _ = run(code_page())
    assert posts == [], posts
    assert any("nothing was pressed" in s or "submitted themselves" in s for s in out["steps"]), out["steps"]


@pytest.mark.parametrize("caption", ["Continue", "Next", "Submit", "Sign in"])
def test_only_the_code_screens_own_verify_action_is_pressed(login, caption):
    run, inbox, logs = login
    out, posts, page = run(code_page().replace(">VERIFY</button>", f">{caption}</button>"))
    assert posts == [] and not out["verified_mail"] and inbox._imap.moved == [], (posts, out["steps"])
    assert page.evaluate("[...document.querySelectorAll('.pin')].map(e=>e.value).join('')") == CODE


TWICE = group() + group()


@pytest.mark.parametrize("why,fields", [
    ("two groups", TWICE),
    ("an incomplete group", group(range(1, 6))),
    ("out of order", group([2, 1, 3, 4, 5, 6])),
    ("another control among the boxes", group(suffix='<input aria-label="First Name">')),
])
def test_an_ambiguous_group_receives_nothing_and_nothing_is_submitted(login, why, fields):
    run, inbox, logs = login
    out, posts, page = run(code_page(fields=fields))
    assert posts == [] and not out["verified_mail"] and inbox._imap.moved == [], (why, out, posts)
    assert page.evaluate("[...document.querySelectorAll('.pin')].every(e=>!e.value) && !window.sends"), why
    assert any("not one complete, unambiguous group" in step for step in out["steps"]), (why, out["steps"])
    assert CODE not in json.dumps(out) and CODE not in "\n".join(logs)


# --- the box module on its own -----------------------------------------------------------------------------------------------------

@pytest.fixture
def page(browser):
    p = browser.new_page()
    yield p
    p.close()


def typed(page):
    return page.evaluate("[...document.querySelectorAll('.pin')].map(e=>e.value).join('')")


def refuse(page, html, code=CODE, match=""):
    page.set_content(html + "<script>" + CONTROLLED + "</script>")
    with pytest.raises(email_code.CodeFillError, match=match) as caught:
        email_code.fill(page.main_frame, page.locator("#pin-code-1").first, code)
    message = str(caught.value)
    assert code not in message and caught.value.__cause__ is None and caught.value.__suppress_context__ in (True, False)
    return message


@pytest.mark.parametrize("html", [
    TWICE, group(range(1, 6)), group([2, 1, 3, 4, 5, 6]), group(suffix='<select><option>x</option></select>'),
    group(extra="disabled"), group(extra="readonly"),
    group(range(1, 6)) + "<input class=pin aria-label='Enter verification code digit 6 of eight.'>",
])
def test_shapes_that_are_not_one_writable_group_are_left_untouched(page, html):
    refuse(page, html, match="nothing was typed")
    assert typed(page) == ""


@pytest.mark.parametrize("code", ["12345", "1234567", "12 456", "12345-"])
def test_a_code_that_does_not_fit_is_not_typed(page, code):
    refuse(page, group(), code=code, match="does not fit")
    assert typed(page) == ""


def test_boxes_that_drop_a_character_stop_before_the_last_one(page):
    drops = group() + "<script>document.addEventListener('input',e=>{if(e.target.id==='pin-code-3')e.target.value=''},true)</script>"
    refuse(page, drops, match="did not keep")
    assert page.input_value("#pin-code-6") == ""


def test_a_browser_failure_is_reported_by_type_without_the_value(page):
    numbers = group().replace('type="text"', 'type="number"')
    message = refuse(page, numbers, code="AB12CD", match="code entry failed")
    assert "AB12CD" not in message and "A" != message


def test_unrelated_controls_outside_the_group_do_not_block_it(page):
    page.set_content("<input aria-label=Search>" + group() + "<script>" + CONTROLLED + "</script>")
    assert email_code.fill(page.main_frame, page.locator("#pin-code-1"), CODE) == "filled"
    assert typed(page) == CODE and page.input_value("input[aria-label=Search]") == ""


@pytest.mark.parametrize("label,expected", [
    ("Enter verification code digit 1 of six.", (1, 6)), ("Enter the security code digit 8 of 8", (8, 8)),
    ("Enter one-time code digit 4 of four *", (4, 4)), ("Enter verification code digit 7 of six.", None),
    ("Enter verification code digit 1 of three.", None), ("Enter referral code digit 1 of six.", None),
    ("Verification code", None), ("", None),
])
def test_the_shared_label_parser(label, expected):
    assert email_code.digit_box(label) == expected
