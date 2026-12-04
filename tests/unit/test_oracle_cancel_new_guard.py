"""A record the portal still holds as new is removed by its editor's Cancel, and its Save then carries the Add caption. The audit
presses Cancel only beside one plain Save. Synthetic stateful portal; effects are counted in the page."""
import json

import pytest

from test_oracle_record_controller import browser, portal, run  # noqa: F401  (browser, run are fixtures)

# the portal's behaviour for a new item: cancelling it deletes its card
REMOVES = ("<script>window.removed=0;document.addEventListener('click',e=>{const c=e.target.closest&&e.target.closest('.cancel-btn');"
           "if(!c)return; const save=c.parentElement&&c.parentElement.querySelector('.save-btn');"
           "if(save&&save.textContent.trim()!=='Save'){window.removed++;"
           "document.querySelector('.apply-flow-profile-item-tile--active')?.remove();}},true)</script>")


def new_item(caption="Add Education"):
    html = portal()
    assert ">Save</button>" in html
    # The editor template is inside the page's JSON-encoded script string.
    encoded = json.dumps(caption)[1:-1]
    return html.replace(">Save</button>", f">{encoded}</button>") + REMOVES


def refused(result, page):
    assert page.locator("#tile-e0").count() == 1   # baseline must demonstrate the destructive effect, not just a new result field
    assert result["presses"] == {"edit": 1, "cancel": 0} and not result["trusted"] and result["editor_left_open"], result["stopped"]
    assert "Cancel could remove a new record" in result["stopped"]
    assert page.evaluate("[window.counts.cancel, window.counts.del, window.removed]") == [0, 0, 0]
    assert page.locator("#tile-e0").count() == 1 and page.locator(".profile-item-content").count() == 1


@pytest.mark.parametrize("caption", ["Add Education", "ADD EDUCATION", "Save and add", "Saved", "",
                                     'Save<span style="display:none">Add Education</span>'])
def test_an_editor_whose_save_does_not_read_save_is_never_cancelled(run, caption):  # noqa: F811
    result, page = run(new_item(caption))
    refused(result, page)


@pytest.mark.parametrize("change", [
    "s.textContent='Add Education';",
    "s.setAttribute('data-bind','click: remove');",
    "s.style.visibility='hidden';",
    "s.parentElement.appendChild(s.cloneNode(true));",
    "s.setAttribute('formaction','/x');",
    "s.remove();",
    "const x=document.createElementNS('http://www.w3.org/2000/svg','button');"
    "x.setAttribute('class','save-btn');x.setAttribute('data-bind','click: save, disable: isValidationInProgress');"
    "x.textContent='Add Education';s.replaceWith(x);",
])
def test_a_save_that_changes_as_cancel_is_pressed_stops_before_the_handler(run, change):  # noqa: F811
    script = ("<script>window.removed=0;window.addEventListener('pointerdown',e=>{const c=e.target.closest&&e.target.closest('.cancel-btn');"
              "if(!c)return; const s=c.parentElement.querySelector('.save-btn'); " + change + "},true)</script>")
    result, page = run(portal() + script)
    assert not result["trusted"] and result["editor_left_open"] and result["presses"]["edit"] == 1, result["stopped"]
    assert page.evaluate("[window.counts.cancel, window.counts.del]") == [0, 0] and page.locator("#tile-e0").count() == 1


def test_beside_a_plain_save_every_record_is_still_read_and_cancelled(run):  # noqa: F811
    result, page = run(portal() + REMOVES)
    assert result["trusted"] and result["presses"] == {"edit": 4, "cancel": 4} and page.evaluate("window.removed") == 0, result


def test_a_value_changed_as_cancel_is_pressed_is_still_refused(run):  # noqa: F811
    script = ("<script>window.addEventListener('pointerdown',e=>{if(e.target.closest&&e.target.closest('.cancel-btn'))"
              "document.querySelector('#major-2').value='changed'},true)</script>")
    result, page = run(portal() + script)
    assert "values changed before Cancel" in result["stopped"] and page.evaluate("window.counts.cancel") == 0
