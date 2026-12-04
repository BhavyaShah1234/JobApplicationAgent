"""A refused Edit press is described with fixed words only, stays refused, and the open-editor report follows what can be proven."""
import json

import pytest

from test_oracle_record_controller import browser, portal, run  # noqa: F401  (browser, run are fixtures)

KEYS = {"phase", "event", "trusted", "own_button_in_path", "target", "in_card", "in_editor", "reason"}


def during_press(body):
    """Page script registered before the audit's guard: it acts on the pointerdown of the real Edit press, once."""
    return ('<div id="SECRET-ID" class="SECRET-CLASS" data-note="SECRET-ATTR">SECRET-TEXT</div>'
            "<script>let done=false; window.addEventListener('pointerdown',e=>{const b=e.target.closest&&"
            "e.target.closest('.apply-flow-profile-item-tile__edit-item-icon'); if(!b||done)return; done=true; " + body + "},true)</script>")


def described(result):
    seen = result["action_dispatch_rejections"]
    assert seen and len(seen) <= 8 and all(set(x) == KEYS for x in seen), seen
    assert "SECRET" not in json.dumps(seen)
    return seen


def suppressed_edit(extra=""):
    """Keep the mapped card intact; site code suppresses its ordinary click."""
    html = during_press("document.body.dispatchEvent(new MouseEvent('click',{bubbles:true}));" + extra)
    return html.replace("<script>", "<script>window.addEventListener('click',e=>{if(e.target.closest&&"
                        "e.target.closest('.apply-flow-profile-item-tile__edit-item-icon')){"
                        "e.preventDefault();e.stopImmediatePropagation()}},true);", 1)


def test_a_press_refused_before_any_editor_reports_closed(run):  # noqa: F811
    result, page = run(portal(extra=suppressed_edit()))
    assert result["stopped"].startswith("the owned action was refused at dispatch:") and not result["trusted"]
    assert result["editor_left_open"] is False and page.locator(".profile-item-content").count() == 0
    assert page.evaluate("counts.edit") == 0
    seen = described(result)
    assert seen == [{"phase": "edit", "event": "click", "trusted": False, "own_button_in_path": False,
                     "target": "BODY", "in_card": False, "in_editor": False, "reason": "another action received the click"}]


@pytest.mark.parametrize("target,tag,inside", [
    ("document.getElementById('SECRET-ID')", "DIV", False), ("document.body", "BODY", False),
    ("b.closest('article')", "ARTICLE", True)])
def test_another_target_is_still_refused_and_an_editor_that_opened_stays_reported(run, target, tag, inside):  # noqa: F811
    change = target + ".dispatchEvent(new MouseEvent('click',{bubbles:true}));"
    result, page = run(portal(extra=during_press(change)))
    assert "another action received the click" in result["stopped"]
    assert result["editor_left_open"] is True and page.locator(".profile-item-content").count() == 1
    assert described(result)[0] == {"phase": "edit", "event": "click", "trusted": False, "own_button_in_path": False, "target": tag,
                                    "in_card": inside, "in_editor": False, "reason": "another action received the click"}


def test_when_the_page_can_no_longer_be_proven_the_editor_stays_reported_open(run):  # noqa: F811
    result, _ = run(portal(extra=suppressed_edit("history.pushState({},'',location.pathname+'?moved');")))
    assert result["editor_left_open"] is True and not result["trusted"]


def test_at_most_eight_refusals_are_kept(run):  # noqa: F811
    change = "for(let i=0;i<30;i++)document.body.dispatchEvent(new MouseEvent('click',{bubbles:true}));"
    result, _ = run(portal(extra=during_press(change)))
    assert len(described(result)) == 8


def test_an_undisturbed_audit_reports_no_refusal(run):  # noqa: F811
    result, _ = run(portal())
    assert result["trusted"] and result["action_dispatch_rejections"] == []
