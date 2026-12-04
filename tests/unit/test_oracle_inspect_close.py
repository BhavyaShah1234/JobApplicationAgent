"""The off-default one-shot close of a source-matching education editor, on a stateful synthetic portal that answers Cancel with a
validation reply. The portal's real Cancel protocol is not established by these tests."""
import json

import pytest

from jobagent.filling import oracle_record_controller as C
from jobagent.filling import oracle_record_writer as W
from test_oracle_record_controller import OWN_EDIT, POSTING, STUDIES, URL, browser, facts  # noqa: F401  (browser is a fixture)
from test_oracle_record_view import block, tile
from test_oracle_record_writer import GOOD, ITEMS, WRONG, portal, record

MARKER = "IRC-Education Validation Successful (IRC--1)"


def toy(models=GOOD, calls=1, mode="Y", url=ITEMS, effect="", extra=""):
    """On Cancel the portal sends `calls` validation requests (before its own handler closes the editor)."""
    send = ("fetch(%s,{method:'POST',headers:{'content-type':'application/json','Ora-Irc-Validation-Mode':%s},body:'{}'}).catch(()=>{});"
            % (json.dumps(url), json.dumps(mode)))
    script = ("<script>document.addEventListener('click',e=>{if(!e.target.closest('.cancel-btn'))return;" + send * calls + effect +
              "},true)</script>")
    return portal(models=list(models)) + script + extra


@pytest.fixture
def close(browser):  # noqa: F811
    context = browser.new_context()
    page = context.new_page()
    syntax_errors = []
    page.on("pageerror", lambda error: syntax_errors.append(str(error)) if "SyntaxError" in str(error) else None)

    def go(html, reply=(400, MARKER), operation=W.inspect_and_close):
        def serve(route):
            if route.request.method != "GET":
                if reply is None:
                    return None                                          # never answered
                return route.fulfill(status=reply[0], content_type="text/plain", body=reply[1])
            route.fulfill(content_type="text/html", body=html)
        context.unroute("**/*")
        context.route("**/*", serve)
        page.goto(URL)
        assert not syntax_errors, syntax_errors
        source = facts()
        result = operation(page, source, posting=POSTING, tile_id="tile-e0", source_record=record(source, STUDIES[0]["school"]),
                           timeout_s=3.0)
        assert [page.evaluate("counts." + k) for k in ("save", "add", "del", "next", "sent")] == [0, 0, 0, 0, 0]
        assert result["presses"]["save"] == 0 and result["persistence"] == result["server_operation"] == "not_established"
        assert result["server"] == "not_observed" and "ready" not in result and "trusted" not in result
        assert page.evaluate("!window.__jobagentWriteGuard && !window.__jobagentRecordGuard")
        return result, page
    yield go
    context.close()


def test_a_matching_editor_is_closed_once_with_every_card_unchanged(close):
    result, page = close(toy())
    assert result["state"] == "matching_editor_closed", result
    assert result["presses"] == {"edit": 1, "save": 0, "cancel": 1} and result["close_server"] == "validation_passed"
    assert result["ui_readback"] == "matched_before_cancel" and not result["editor_left_open"]
    assert page.locator(".profile-item-content").count() == 0 and page.locator("article").count() == 2
    assert page.evaluate("model['tile-e0']") == GOOD[0] and len(result["requests"]) == 1


def new_caption():
    html = toy()
    marker = r">Save<\/button>"  # the editor is encoded inside JavaScript
    assert marker in html
    return html.replace(marker, r">Add Education<\/button>")


@pytest.mark.parametrize("html,state", [
    (lambda: toy(models=WRONG), "differences_found_editor_open"),
    (lambda: toy().replace('data-profile-item-invalid="false"', 'data-profile-item-invalid="true"', 1), "differences_found_editor_open"),
    (new_caption, "close_refused"),
])
def test_a_different_invalid_or_possibly_new_record_is_left_open(close, html, state):
    result, page = close(html())
    assert result["state"] == state and result["presses"] == {"edit": 1, "save": 0, "cancel": 0}, result
    assert page.evaluate("counts.cancel") == 0 and page.locator(".profile-item-content").count() == 1


@pytest.mark.parametrize("change", [
    "document.querySelector('#major-2').value='changed';",
    "(f=>f.replaceWith(f.cloneNode(true)))(document.querySelector('form-builder'));",
])
def test_a_change_as_cancel_is_pressed_is_refused_before_the_portal_acts(close, change):
    extra = "<script>window.addEventListener('pointerdown',e=>{if(e.target.closest&&e.target.closest('.cancel-btn')){" + change + "}},true)</script>"
    result, page = close(toy(extra=extra))
    assert result["state"] == "close_outcome_unknown" and page.evaluate("counts.cancel") == 0, result
    assert result["close_server"] in ("none_observed", "not_observed")


def test_typing_between_the_reading_and_cancel_is_noticed_even_when_the_value_returns(close, monkeypatch):
    native, calls = C._Audit.hold_editor, []

    def hold(self, block_id, editor):
        held = native(self, block_id, editor)
        calls.append(1)
        if len(calls) == 3:
            self.frame.evaluate("document.querySelector('#major-2').dispatchEvent(new Event('input',{bubbles:true}))")
        return held
    monkeypatch.setattr(C._Audit, "hold_editor", hold)
    result, page = close(toy())
    assert result["state"] == "close_refused" and result["presses"]["cancel"] == 0 and page.evaluate("counts.cancel") == 0, result


@pytest.mark.parametrize("kw,reply,state", [
    ({}, (400, "Invalid education"), "close_failed"), ({}, (200, MARKER), "close_outcome_unknown"),
    ({}, (400, MARKER + " and more"), "close_failed"), ({}, None, "close_outcome_unknown"),
    ({"calls": 0}, (400, MARKER), "close_outcome_unknown"), ({"calls": 2}, (400, MARKER), "close_outcome_unknown"),
    ({"mode": "N"}, (400, MARKER), "close_outcome_unknown"), ({"url": "/unknown/write"}, (400, MARKER), "close_outcome_unknown"),
    ({"effect": "document.querySelector('#tile-e1').remove();"}, (400, MARKER), "close_outcome_unknown"),
    ({"effect": "document.querySelector('#tile-e0 .apply-flow-profile-item-tile__summary-title span').textContent='x';"}, (400, MARKER),
     "close_outcome_unknown"),
])
def test_only_one_exact_validation_reply_and_unchanged_cards_close_it(close, kw, reply, state):
    result, page = close(toy(**kw), reply=reply)
    assert result["state"] == state and result["presses"] == {"edit": 1, "save": 0, "cancel": 1}, result
    assert page.evaluate("counts.cancel") == 1


def test_a_submission_attempted_by_cancel_fails_the_close(close):
    result, _ = close(toy(effect="document.querySelector('form.apply-flow__content-form').requestSubmit();"))
    assert result["state"] == "guard_failed" and result["submit_attempts"], result


@pytest.mark.parametrize("kw", [{}, {"check_only": True}])
def test_the_existing_operations_still_never_cancel(close, kw):
    result, page = close(toy(), operation=lambda *a, **k: W.correct(*a, **k, **kw))
    assert result["state"] == "matching_editor_open" and result["presses"]["cancel"] == 0 and "close_server" not in result, result


# --- every other section is preserved, and nothing may touch the editor while Cancel is pressed --------------------------------------

def with_sections():
    other = block(tile("tile-x0", "Synthetic job", "Synthetic company", edit=OWN_EDIT), title="Experience", ident="block-x")
    unknown = ('<li><apply-flow-block id="block-u"><div class="apply-flow-block apply-flow-block--tile-profile-items">'
               '<apply-flow-block-title><h2 class="apply-flow-block__title"><span data-bind="text: title">Skills</span></h2>'
               '</apply-flow-block-title><div class="apply-flow-block__form-list" role="region" aria-label="Skills">'
               '<div class="standard-apply-flow-profile-item"><p>nothing yet</p></div></div></div></apply-flow-block></li>')
    return ("<script>document.querySelector('ul.apply-flow-page-list').insertAdjacentHTML('beforeend',%s)</script>"
            % json.dumps(other + unknown).replace("</", "<\\/"))


def test_other_known_and_unrecognised_sections_that_stay_put_do_not_stop_the_close(close):
    result, page = close(toy(extra=with_sections()))
    assert result["state"] == "matching_editor_closed", result
    assert page.locator("#tile-x0").count() == 1 and page.locator("#block-u").count() == 1


@pytest.mark.parametrize("effect", [
    "document.querySelector('#tile-x0').remove();",
    "(a=>a.replaceWith(a.cloneNode(true)))(document.querySelector('#tile-x0'));",
    "document.querySelector('#tile-x0 .apply-flow-profile-item-tile__summary-title span').textContent='Changed';",
    "document.querySelector('#block-x').closest('li').remove();",
    "(b=>b.replaceWith(b.cloneNode(true)))(document.querySelector('#block-u'));",
    "document.querySelector('#block-u p').textContent='one entry';",
    'document.querySelector(\'ul.apply-flow-page-list\').insertAdjacentHTML(\'beforeend\',\'<li><apply-flow-block id="block-new"></apply-flow-block></li>\');',
])
def test_any_change_to_another_section_during_cancel_never_succeeds(close, effect):
    result, page = close(toy(effect=effect, extra=with_sections()))
    assert result["state"] in ("close_outcome_unknown", "stopped") and result["state"] != "matching_editor_closed", result
    assert result["presses"]["cancel"] == 1


@pytest.mark.parametrize("effect,probe", [
    ("document.querySelector('#tile-x0').remove();", "document.querySelector('#tile-x0')===null"),
    ("(a=>a.replaceWith(a.cloneNode(true)))(document.querySelector('#tile-x0'));", "!window.oldOther.isConnected"),
    ("document.querySelector('#tile-x0 .apply-flow-profile-item-tile__summary-title span').textContent='Changed';",
     "document.querySelector('#tile-x0 .apply-flow-profile-item-tile__summary-title span').textContent==='Changed'"),
    ("document.querySelector('#block-x').closest('li').remove();", "document.querySelector('#block-x')===null"),
    ("(b=>b.replaceWith(b.cloneNode(true)))(document.querySelector('#block-u'));", "!window.oldUnknown.isConnected"),
    ("document.querySelector('#block-u p').textContent='one entry';", "document.querySelector('#block-u p').textContent==='one entry'"),
    ('''document.querySelector('ul.apply-flow-page-list').insertAdjacentHTML('beforeend','<li><apply-flow-block id="block-new"></apply-flow-block></li>');''',
     "document.querySelector('#block-new')!==null"),
])
def test_other_section_rejections_have_an_actual_effect_and_validation_reply(close, effect, probe):
    extra = with_sections() + """<script>window.oldOther=document.querySelector('#tile-x0');
      window.oldUnknown=document.querySelector('#block-u');</script>"""
    result, page = close(toy(effect=effect, extra=extra))
    assert page.evaluate(probe), 'The fixture did not perform its stated mutation'
    assert result['close_server'] == 'validation_passed', result
    assert result['state'] == 'close_outcome_unknown', result
    assert result['presses'] == {'edit': 1, 'save': 0, 'cancel': 1}


TOUCH = "document.querySelector('#major-2')?.dispatchEvent(new Event('input',{bubbles:true}));"


@pytest.mark.parametrize("event", ["pointerdown", "mousedown", "click"])
@pytest.mark.parametrize("registered", ["at load", "after the hold"])
def test_input_arriving_while_cancel_is_pressed_stops_the_portal_even_with_the_same_value(close, event, registered):
    listen = ("window.addEventListener('%s',e=>{if(e.target.closest&&e.target.closest('.cancel-btn')){%s}},true)" % (event, TOUCH))
    if registered == "after the hold":
        listen = ("let added=false;document.addEventListener('mouseover',e=>{if(!added&&e.target.closest&&"
                  "e.target.closest('.cancel-btn')){added=true;%s}},true)" % listen)
    result, page = close(toy(extra="<script>" + listen + "</script>"))
    assert page.evaluate("counts.cancel") == 0, result
    assert result["state"] == "close_outcome_unknown" and result["ui_readback"] == "touched_during_cancel", result
    assert page.evaluate("document.querySelector('#major-2').value") == GOOD[0]["field"]
    assert page.locator(".profile-item-content").count() == 1
