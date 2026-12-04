"""Opening an owned record by focusing its authored Edit and pressing Enter keeps every guard of the pointer press."""
import pytest

from jobagent.filling import oracle_record_controller as C
from test_oracle_record_controller import POSTING, URL, browser, facts, portal  # noqa: F401  (browser is a fixture)

EDIT = ".apply-flow-profile-item-tile__edit-item-icon"


@pytest.fixture
def audit(browser):  # noqa: F811
    context = browser.new_context()
    page = context.new_page()

    def go(html, activation="keyboard"):
        context.unroute("**/*")
        context.route("**/*", lambda r: r.fulfill(content_type="text/html", body=html) if r.request.method == "GET"
                      else r.fulfill(status=200, body="{}"))
        page.goto(URL)
        run = C._Audit(page, POSTING, 3.0, edit_activation=activation)
        try:
            run.run(facts())
        except C._Stop as stop:
            run.result["stopped"] = str(stop)
        counts = page.evaluate("window.counts")
        assert [counts[k] for k in ("save", "del", "add", "next", "sent")] == [0, 0, 0, 0, 0], counts
        assert page.evaluate("!window.__jobagentRecordGuard && HTMLFormElement.prototype.submit.toString().includes('native code')")
        return run.result, counts, page
    yield go
    context.close()


def on(event, body):
    return ("<script>document.addEventListener('%s',e=>{const b=e.target.closest&&e.target.closest('%s'); if(!b)return; %s},true)"
            "</script>" % (event, EDIT, body))


def read_all(result, counts):
    assert not result["stopped"] and result["presses"] == {"edit": 4, "cancel": 4} and counts["edit"] == 4, result["stopped"]
    assert len(result["records"]) == 4 and all(r["source_record"] and not r["differences"] for r in result["records"])
    assert result["action_dispatch_rejections"] == []


@pytest.mark.parametrize("explicit", [False, True])
def test_the_authored_edit_opens_from_the_keyboard(audit, explicit):
    html = portal()
    if explicit:
        html = html.replace('class="apply-flow-profile-item-tile__edit-item-icon"',
                            'type="button" class="apply-flow-profile-item-tile__edit-item-icon"')
    result, counts, _ = audit(html)
    read_all(result, counts)


MOVES_AWAY = on("focus", "b.style.transform='translateX(100px)';")


def test_a_pointer_press_that_loses_its_target_is_refused_and_the_keyboard_still_reaches_the_action(audit):
    result, counts, _ = audit(portal() + MOVES_AWAY, activation="pointer")
    assert "another action received the click" in result["stopped"] and counts["edit"] == 0
    assert result["action_dispatch_rejections"][-1]["trusted"] is True and not result["action_dispatch_rejections"][-1]["own_button_in_path"]
    result, counts, _ = audit(portal() + MOVES_AWAY)
    read_all(result, counts)


@pytest.mark.parametrize("body", [
    "b.style.visibility='hidden';", "b.disabled=true;", "b.setAttribute('data-bind','click: removeProfileItem');",
    "b.replaceWith(b.cloneNode(true));", "b.closest('article').remove();", "document.body.focus(); b.blur();",
    "document.body.insertAdjacentHTML('beforeend','<div role=dialog style=\"width:90px;height:90px\">x</div>');",
    "fetch('/unknown/endpoint',{method:'POST',body:'x'});", "document.body.click();",
])
def test_anything_changed_by_focusing_stops_before_enter(audit, body):
    result, counts, _ = audit(portal() + on("focus", body))
    assert result["stopped"] and result["presses"] == {"edit": 0, "cancel": 0} and counts["edit"] == 0, result["stopped"]
    assert result["editor_left_open"] is False and not result["trusted"]


@pytest.mark.parametrize("body", [
    "b.setAttribute('data-bind','click: removeProfileItem');", "b.replaceWith(b.cloneNode(true));",
    "document.body.dispatchEvent(new MouseEvent('click',{bubbles:true}));",
])
def test_a_change_during_the_keystroke_never_reaches_a_wrong_handler(audit, body):
    result, counts, _ = audit(portal() + on("keydown", body))
    assert result["stopped"] and result["presses"]["edit"] == 1 and result["presses"]["cancel"] == 0 and not result["trusted"]
    if "dispatchEvent" in body:
        assert "another action received the click" in result["stopped"]             # the unrelated click is refused, not exempted
    else:
        assert counts["edit"] == 0


def test_a_submission_the_activation_would_cause_is_still_cancelled(audit):
    result, counts, _ = audit(portal(mode="raw"))
    assert any(a == "edit: submit event" for a in result["submit_attempts"]) and counts["sent"] == 0


def test_the_default_stays_a_pointer_press_and_other_values_are_refused(audit):
    assert C._Audit(None, POSTING, 1.0).edit_activation == "pointer"
    with pytest.raises(ValueError):
        C._Audit(None, POSTING, 1.0, edit_activation="script")
