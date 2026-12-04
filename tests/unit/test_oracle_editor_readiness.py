"""The yes/no pills of an opened record editor may be shown before their state is set. The same editor is read again within the
opening budget; nothing else is waited for, and nothing is pressed or typed while waiting."""
import pytest

from test_oracle_education_resume import clean, intent_file, toy, world  # noqa: F401  (world is a fixture)
from test_oracle_record_controller import browser  # noqa: F401
from test_oracle_record_writer import GOOD, portal, run  # noqa: F401

EDIT = ".apply-flow-profile-item-tile__edit-item-icon"


def late_pills(delay, meanwhile="", at=300):
    """After every Edit the pills lose their state and get it back `delay` ms later (never when None); `meanwhile` runs at `at` ms."""
    restore = "" if delay is None else "setTimeout(()=>kept.forEach(([p,v])=>p.setAttribute('aria-checked',v)),%d);" % delay
    other = "setTimeout(()=>{%s},%d);" % (meanwhile, at) if meanwhile else ""
    return ("<script>document.addEventListener('click',e=>{if(!e.target.closest('" + EDIT + "'))return;"
            "const kept=[...document.querySelectorAll('button[role=radio]')].map(p=>[p,p.getAttribute('aria-checked')]);"
            "kept.forEach(([p])=>p.removeAttribute('aria-checked'));" + restore + other + "})</script>")


@pytest.mark.parametrize("delay", [100, 700, 1500])
def test_pills_that_settle_late_are_read_afresh_and_the_record_completes(run, delay):  # noqa: F811
    result, page = run(portal() + late_pills(delay))
    assert result["state"] == "saved_reopen_matched_editor_open", result
    assert result["presses"] == {"edit": 2, "save": 1, "cancel": 0} and page.evaluate("model['tile-e0']") == GOOD[0]


def test_pills_that_never_settle_stop_after_one_press(run):  # noqa: F811
    result, page = run(portal() + late_pills(None))
    assert result["state"] == "stopped" and result["presses"] == {"edit": 1, "save": 0, "cancel": 0}, result
    assert "not the recognised one" in result["reason"] and result["editor_left_open"]
    assert page.evaluate("document.querySelector('#major-2').value") == page.evaluate("model['tile-e0'].field")


@pytest.mark.parametrize("meanwhile", [
    "(f=>f.replaceWith(f.cloneNode(true)))(document.querySelector('form-builder'));",
    "const cards=[...document.querySelectorAll('article')]; cards[0].classList.remove('apply-flow-profile-item-tile--active');"
    "cards[1].classList.add('apply-flow-profile-item-tile--active');",
    "(a=>a.replaceWith(a.cloneNode(true)))(document.querySelector('article:not(.apply-flow-profile-item-tile--active)'));",
    "document.querySelector('form-builder').insertAdjacentHTML('beforeend','<div class=\"input-row\"><input aria-label=\"x\"></div>');",
    "document.querySelector('.save-btn').setAttribute('data-bind','click: remove');",
    "document.body.insertAdjacentHTML('beforeend','<div role=dialog style=\"width:90px;height:90px\">x</div>');",
    "history.pushState({},'',location.pathname+'?moved');",
])
def test_anything_else_changing_while_waiting_stops_without_typing_or_saving(run, meanwhile):  # noqa: F811
    result, page = run(portal() + late_pills(2000, meanwhile))
    assert result["state"] == "stopped" and result["presses"] == {"edit": 1, "save": 0, "cancel": 0}, result
    assert page.evaluate("counts.save") == 0 and result["editor_left_open"]


def test_the_confirmed_recovery_also_waits_for_the_same_editor(world):  # noqa: F811
    open_, session, source, tmp = world
    page = open_(toy() + late_pills(700))
    with session(intent_file(tmp, source)) as held:
        assert held.question, held.result
        held.resume(held.question["id"], "Yes")
    assert held.result["state"] == "saved_reopen_matched_editor_open", held.result
    clean(page, held.result, saves=1)
