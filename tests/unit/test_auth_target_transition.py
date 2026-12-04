"""The observed control can vanish right after it was validated (a code screen moving on to the application). The action is dropped
and the page read again: no crash, no second code request, nothing written into the application by the account agent. Real headless
Chrome on routed pages, the real loop and strict IMAP fake; only the model's choices are scripted."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from playwright.sync_api import Error, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from jobagent.tools import email_code, portal_agent as PA
from test_auth_application_after_code import EMAIL, ENTRY, ORIGIN, PROFILE, SECTION
from test_deferred_verification_receipt import EpochImap
from test_inbox_privacy import make, vendor_mail
from test_split_email_code import CODE, code_page


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        instance = pw.chromium.launch(channel="chrome", headless=True)
        yield instance
        instance.close()


@pytest.fixture
def login(browser, tmp_path, monkeypatch):
    inbox, _ = make(tmp_path, [])
    inbox._imap = EpochImap([vendor_mail("1", EMAIL, datetime.now(UTC) + timedelta(seconds=2), code=CODE)])
    context = browser.new_context()
    page = context.new_page()
    wait = page.wait_for_timeout
    page.wait_for_timeout = lambda ms: wait(min(ms, 40))
    native_outcome = PA.verification.outcome
    monkeypatch.setattr(PA.verification, "outcome", lambda *a, **k: native_outcome(*a, **{**k, "settle_s": .5, "poll_s": .025}))
    monkeypatch.setattr(PA.llm, "writer", lambda *a, **k: object())
    posts, calls, logs = [], [], []

    def serve(route):
        if route.request.method == "POST":
            posts.append(route.request.url)
            return route.fulfill(status=201, body="ok")
        html = code_page().replace("location='/details'", "void 0")                  # the code leaves, the screen stays for now
        route.fulfill(status=200, content_type="text/html", body=html if route.request.url == ENTRY else PROFILE)
    page.route("**/*", serve)

    def run(script):
        steps = iter(script)

        def model(*a, **k):
            calls.append(1)
            action, selector, value = next(steps, ("failed", None, ""))
            index = None
            if selector:
                index = int(page.locator(selector).first.get_attribute("data-agent-auth-ref").rsplit(":", 1)[-1])
            return PA.AuthAction(action=action, frame=0, element=index, value=value, thought="fixture decision")
        monkeypatch.setattr(PA.llm, "structured_invoke", model)
        page.goto(ENTRY)
        out = PA.run(page, ENTRY, {"EMAIL": EMAIL, "PASSWORD": "fixture-shared-password"}, inbox,
                     SimpleNamespace(ask=lambda *a, **k: pytest.fail("no HITL")), "vendor.com", log=logs.append)
        return out, page
    yield run, posts, calls, logs, inbox
    context.close()


def after_target(monkeypatch, change, only_call=3):
    """Run `change(page)` immediately after the loop's target lookup has validated and returned the control of one decision."""
    native, seen = PA._target, []

    def target(frames, action):
        found = native(frames, action)
        seen.append(1)
        if found is not None and len(seen) == only_call - 1:
            change(found.page)
        return found
    monkeypatch.setattr(PA, "_target", target)


REFILL = [("code_sent", None, ""), ("fill", "#pin-code-1", "{CODE}"), ("fill", "#pin-code-1", "{CODE}")]


def test_a_control_gone_after_validation_hands_off_to_the_open_application(login, monkeypatch):
    run, posts, calls, logs, inbox = login
    after_target(monkeypatch, lambda page: page.goto(SECTION))
    out, page = run(REFILL)
    assert out["state"] == "application_open", (out, logs)
    assert len(posts) == 1 and len(calls) == 3                                      # no second code, no model call on the application
    assert page.get_by_label("Postal Code", exact=True).input_value() == "" and page.get_by_label("First Name").input_value() == ""
    assert not page.evaluate("!!window.sent") and CODE not in "\n".join(logs)


def test_removal_during_the_split_code_inspection_drops_the_action(login, monkeypatch):
    run, posts, calls, logs, inbox = login
    native, count = email_code.is_digit_box, []

    def inspect(target):
        count.append(1)
        if len(count) == 2:
            target.owner_frame().page.goto(SECTION)
        return native(target)
    monkeypatch.setattr(email_code, "is_digit_box", inspect)
    out, page = run(REFILL)
    assert out["state"] == "application_open" and len(posts) == 1, (out, logs)
    assert page.get_by_label("Postal Code", exact=True).input_value() == ""


def test_a_vanished_control_without_an_application_is_read_again_and_stops_bounded(login, monkeypatch):
    run, posts, calls, logs, inbox = login
    after_target(monkeypatch, lambda page: page.evaluate("document.body.innerHTML='<h1>Please wait</h1><input aria-label=\"Other\">'"))
    out, page = run(REFILL)
    assert out["state"] != "application_open" and out["state"] != "signed_in", out
    assert len(posts) == 1 and len(calls) <= PA.MAX_STEPS and page.get_by_label("Other").input_value() == ""


@pytest.mark.parametrize("error,gone", [
    (PlaywrightTimeoutError("Timeout 2000ms exceeded"), True), (Error("Execution context was destroyed"), True),
    (Error("Element is not attached to the DOM"), True), (Error("Target page, context or browser has been closed"), False),
    (Error("ReferenceError: broken script"), False)])
def test_only_a_vanished_control_is_treated_as_gone(error, gone):
    assert PA._target_gone(error) is gone
