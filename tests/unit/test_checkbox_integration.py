"""Checkbox intent on the production paths: writer, readback, planner, review rows and approval payload."""
import pytest

from jobagent.filling.facts import Fact
from jobagent.filling.planned import PlannedFiller
from jobagent.filling.privacy import checkbox_facts
from jobagent.steps import apply as A
from jobagent.steps import submit as S
from jobagent.tools import forms
from test_filling_strategy import SourceModel, world  # noqa: F401  (fixture)

YES = "Yes, I have a disability, or have had one in the past"
NO = "No, I do not have a disability and have not had one in the past"
DECLINE = "I do not want to answer"
HISPANIC = "I am Hispanic or Latino"
CONTACT = ('<label>Given Name<input required></label><label>Family Name<input required></label>'
           '<label>Email<input type=email required></label>')


def box(ident, caption, extra=""):
    return f'<div><input type=checkbox id={ident} {extra}><label for={ident}>{caption}</label></div>'


def question(*boxes):
    """Separate checkboxes of one question whose author declares the group."""
    return '<div role="group" aria-label="Choose one">' + "".join(boxes) + "</div>"


def cc305(wrapper="<div>"):
    """The observed disability layout: three separately named boxes in a plain wrapper, with no declared group."""
    return "<h2>Please check one of the boxes below:</h2>" + wrapper + box("y", YES) + box("n", NO) + box("d", DECLINE) + "</div>"


def form(inner, buttons="<button>Submit Application</button>"):
    return f'<h1>Application</h1><form onsubmit="window.sent=true;return false">{CONTACT}{inner}{buttons}</form>'


def run(world, html, declarations):
    world.data["Self identification"] = [{"question": q, "answer": a} for q, a in declarations]
    world.setup(form(html))
    offered = []

    def at_review(page, view, result):
        offered.append(S.freeze_payload(page, view, result["fields"])[1])
        return {"state": "test_review_only"}
    result = A.run(world.page, world.job, "fixture", model=SourceModel(), filling_strategy="experimental", at_review=at_review,
                   log=lambda _: None)
    assert not world.page.evaluate("!!window.sent")
    return result, offered


def ticked(page):
    return page.evaluate("[...document.querySelectorAll('input[type=checkbox]')].filter(e=>e.checked).map(e=>e.id)")


@pytest.mark.parametrize("declared,expected", [(NO, ["n"]), ("No", ["n"]), ("Prefer not to say", ["d"])])
def test_the_owners_declaration_selects_exactly_its_box_through_review(world, declared, expected):  # noqa: F811
    result, offered = run(world, cc305(), [("Disability status", declared)])
    assert ticked(world.page) == expected, [(r["label"][:20], r["outcome"], r["error"]) for r in result["fields"]]
    assert result["state"] == "review" and result["ready_to_submit"], result.get("blockers")
    shown = {i["label"]: i["readback"] for i in offered[0]["reviewed"] if i.get("kind") == "checkbox"}
    assert sorted(shown.values()) == ["", "", "checked"]


@pytest.mark.parametrize("prechecked", ["", "checked"])
def test_an_optional_refusal_leaves_the_box_blank_and_says_declined(world, prechecked):  # noqa: F811
    result, offered = run(world, box("h", HISPANIC, prechecked), [(HISPANIC, "Prefer not to say")])
    assert ticked(world.page) == []
    row = next(r for r in result["fields"] if r["label"] == HISPANIC)
    assert row["outcome"] == "declined" and not row["verified"] and not row["answered"], row
    assert result["state"] == "review" and result["ready_to_submit"], result.get("blockers")
    item = next(i for i in offered[0]["reviewed"] if i["label"] == HISPANIC)
    assert item["outcome"] == "declined" and item["verified"] is False
    assert result["verified"] == sum(r["outcome"] == "verified" for r in result["fields"])


@pytest.mark.parametrize("extra", ["", "required"])
def test_unsupported_text_is_never_clicked_or_called_verified(world, extra):  # noqa: F811
    result, offered = run(world, box("p", "I have a preferred name", f"{extra} checked"), [("I have a preferred name", "Casey Morgan")])
    assert ticked(world.page) == ["p"]                                              # left exactly as it was
    row = next(r for r in result["fields"] if r["label"].startswith("I have a preferred name"))
    assert row["outcome"] != "verified" and not row["verified"], row


def test_a_required_box_cannot_be_satisfied_by_a_refusal(world):  # noqa: F811
    result, offered = run(world, box("h", HISPANIC, "required"), [(HISPANIC, "Prefer not to say")])
    assert ticked(world.page) == [] and result["state"] != "review" and not offered


# --- the writer and the readback --------------------------------------------------------------------------------------------------

def read(page, html):
    page.set_content(html)
    page.evaluate("window.clicks=0; document.addEventListener('click',()=>window.clicks++,true)")
    view = forms.read_page(page)
    return view, {f.label.strip(" *"): f for f in view.fields if f.kind == "checkbox"}


@pytest.mark.parametrize("answer", ["checked", "yes", "agree", "I agree", "accept", "I consent to the policy"])
def test_writer_and_readback_agree_on_agreements(world, answer):  # noqa: F811
    view, fields = read(world.page, box("c", "I consent to the policy"))
    chosen = forms.fill_field(world.page, view, fields["I consent to the policy"], answer, {})
    assert chosen == "checked" and ticked(world.page) == ["c"]
    assert forms.same_value(answer, "checked", "checkbox", "I consent to the policy")
    assert not forms.same_value(answer, "", "checkbox", "I consent to the policy")


@pytest.mark.parametrize("answer", ["Casey", None, "maybe", "I disagree"])
def test_the_writer_clicks_nothing_for_an_answer_that_does_not_say(world, answer):  # noqa: F811
    view, fields = read(world.page, box("c", "Send me alerts", "checked"))
    with pytest.raises(forms.FillError, match="left untouched"):
        forms.fill_field(world.page, view, fields["Send me alerts"], answer, {})
    assert ticked(world.page) == ["c"] and world.page.evaluate("window.clicks") == 0
    assert not forms.same_value(answer, "", "checkbox", "Send me alerts")
    assert not forms.same_value(answer, "checked", "checkbox", "Send me alerts")


def test_a_sibling_answer_needs_the_same_form_and_question(world):  # noqa: F811
    one = "<form>" + question(box("a", "Remote"), box("b", "Onsite", "checked")) + "</form>"
    view, fields = read(world.page, one)
    assert forms.fill_field(world.page, view, fields["Onsite"], "Remote", {}) == "" and ticked(world.page) == []
    elsewhere = "<form>" + box("a", "Remote") + "</form><form>" + box("b", "Onsite", "checked") + "</form>"
    view, fields = read(world.page, elsewhere)
    with pytest.raises(forms.FillError, match="left untouched"):
        forms.fill_field(world.page, view, fields["Onsite"], "Remote", {})
    assert ticked(world.page) == ["b"]
    twins = question(box("a", "Remote"), box("b", "Remote"))
    view, _ = read(world.page, twins)
    with pytest.raises(forms.FillError, match="left untouched"):
        forms.fill_field(world.page, view, [f for f in view.fields if f.kind == "checkbox"][0], "Remote", {})
    assert ticked(world.page) == []


# --- authority and shared answers ---------------------------------------------------------------------------------------------------

def plan(page, html, facts):
    view, fields = read(page, html)
    filler = PlannedFiller(facts, lambda q: {})
    filler.boxes = forms.checkbox_boxes(view)
    return fields, filler.plan([f for f in view.fields if f.kind == "checkbox"])


@pytest.mark.parametrize("authority,selected", [("owner", True), ("document", False), ("resume", False), ("lookup", False)])
def test_only_the_candidate_selects_a_declaration_by_its_wording(world, authority, selected):  # noqa: F811
    fact = Fact("f", ["I certify that I am a protected veteran"], "I certify that I am a protected veteran", "src", authority=authority)
    fields, answers = plan(world.page, box("v", "I certify that I am a protected veteran"), [fact])
    value = answers[fields["I certify that I am a protected veteran"].id].value
    assert (value is not None) is selected, (authority, value)


def test_one_plain_yes_never_ticks_several_boxes_of_one_question(world):  # noqa: F811
    html = question(box("a", "Email me"), box("b", "Text me"))
    shared = Fact("both", ["Email me", "Text me"], "Yes", "applicant/contact")
    fields, answers = plan(world.page, html, [shared])
    assert [answers[f.id].value for f in fields.values()] == [None, None]
    separate = [Fact("e", ["Email me"], "Yes", "applicant/e"), Fact("t", ["Text me"], "Yes", "applicant/t")]
    fields, answers = plan(world.page, html, separate)
    assert [answers[f.id].value for f in fields.values()] == ["Yes", "Yes"]


def test_projected_control_states_are_bound_to_their_own_box(world):  # noqa: F811
    view, fields = read(world.page, form(cc305()))
    owner = Fact("privacy", ["Disability status"], "No", "applicant/self_identification/Disability status/answer")
    boxes = forms.checkbox_boxes(view)
    assert all(not b.group and b.trio for b in boxes.values())                       # no declared question: only the exact trio rule
    assert [f.value for f in checkbox_facts(view.fields, [owner], boxes)] == ["No", "Yes", "No"]
    split = {i: type(b)(b.caption, (), b.required, b.ident, ("f", 1, "trio", i)) for i, b in boxes.items()}
    assert checkbox_facts(view.fields, [owner], split) == []                          # three different wrappers: nothing is bound


OWNER = Fact("privacy", ["Disability status"], "No", "applicant/self_identification/Disability status/answer")


@pytest.mark.parametrize("html", [
    "<form>" + box("y", YES) + box("n", NO) + "</form><form>" + box("d", DECLINE) + "</form>",
    '<form id=here><div>' + box("y", YES) + box("n", NO) + box("d", DECLINE, 'form="other"') + '</div></form><form id=other></form>',
    "<form><div>" + box("y", YES) + box("n", NO) + box("d", DECLINE) + box("x", "Send me alerts") + "</div></form>",
    "<form><div>" + box("y", YES) + box("n", NO) + "</div><div><label>Name<input></label>" + box("d", DECLINE) + "</div></form>",
])
def test_the_trio_must_be_one_wrapper_of_one_form(world, html):  # noqa: F811
    view, _ = read(world.page, html)
    assert checkbox_facts([f for f in view.fields if f.kind == "checkbox"], [OWNER], forms.checkbox_boxes(view)) == []


def test_independent_questions_under_one_wrapper_never_explain_each_other(world):  # noqa: F811
    cards = ('<form><section><div><p>Question one</p>' + box("a", "Remote") + '</div><div><p>Question two</p>'
             + box("b", "Onsite", "checked") + "</div></section></form>")
    view, fields = read(world.page, cards)
    assert all(not b.group for b in forms.checkbox_boxes(view).values())
    with pytest.raises(forms.FillError, match="left untouched"):
        forms.fill_field(world.page, view, fields["Onsite"], "Remote", {})
    assert ticked(world.page) == ["b"]
    shared = Fact("both", ["Remote", "Onsite"], "Yes", "applicant/work")
    fields, answers = plan(world.page, cards.replace(" checked", ""), [shared])
    assert [answers[f.id].value for f in fields.values()] == [None, None]             # nor does one plain yes tick both


@pytest.mark.parametrize("html", [
    '<form id=app><input type=hidden name=form><input type=hidden name=elements>' + question(box("a", "Remote"), box("b", "Onsite", "checked")) + "</form>",
    '<form id=app></form>' + question(box("a", "Remote", 'form="app"'), box("b", "Onsite", 'form="app" checked')),
])
def test_ownership_survives_clobbered_and_externally_associated_forms(world, html):  # noqa: F811
    view, fields = read(world.page, html)
    owned = forms.checkbox_boxes(view)
    assert len({b.group for b in owned.values()}) == 1 and all(b.group and b.group[1] for b in owned.values()), owned
    assert forms.fill_field(world.page, view, fields["Onsite"], "Remote", {}) == "" and ticked(world.page) == []


def formless(inner):
    return "<div>" + inner + "</div>"


@pytest.mark.parametrize("html", [
    # HTML gives a control whose form attribute names nothing NO form owner: it is not part of the form around it
    "<form id=f><div>" + box("y", YES) + box("n", NO) + box("d", DECLINE, 'form="missing"') + "</div></form>",
    "<form id=f><div>" + box("y", YES, 'form="missing"') + box("n", NO, 'form="missing"') + box("d", DECLINE, 'form="missing"') + "</div></form>",
    # nor is it the same as an ordinary form-less question
    formless(box("y", YES) + box("n", NO) + box("d", DECLINE, 'form="missing"')),
    "<form id=f><div>" + box("y", YES) + box("n", NO) + box("d", DECLINE, 'form=""') + "</div></form>",
], ids=["one dangling", "all dangling", "dangling among form-less", "empty form attribute"])
def test_a_declared_missing_form_owns_nothing(world, html):  # noqa: F811
    view, _ = read(world.page, html)
    owned = forms.checkbox_boxes(view)
    dangling = {f.id for f in view.fields if f.kind == "checkbox" and forms.locate(view, f).get_attribute("form") in ("missing", "")}
    assert all(not owned[i].group and not owned[i].trio for i in dangling), owned
    assert checkbox_facts([f for f in view.fields if f.kind == "checkbox"], [OWNER], owned) == [], owned


@pytest.mark.parametrize("html", [
    formless(box("y", YES) + box("n", NO) + box("d", DECLINE)),
    '<form id=app></form>' + formless(box("y", YES, 'form="app"') + box("n", NO, 'form="app"') + box("d", DECLINE, 'form="app"')),
    "<form id=app><input type=hidden name=id><input type=hidden name=elements>" +
    formless(box("y", YES, 'form="app"') + box("n", NO) + box("d", DECLINE)) + "</form>",
], ids=["form-less", "existing external form", "clobbered id"])
def test_valid_ownership_still_projects_the_declaration(world, html):  # noqa: F811
    view, _ = read(world.page, html)
    derived = checkbox_facts([f for f in view.fields if f.kind == "checkbox"], [OWNER], forms.checkbox_boxes(view))
    assert [f.value for f in derived] == ["No", "Yes", "No"], forms.checkbox_boxes(view)


def test_boxes_inside_a_shadow_root_keep_their_hosts_form(world):  # noqa: F811
    world.page.set_content("<form><div id=host></div></form>")
    world.page.evaluate("html => { document.getElementById('host').attachShadow({mode:'open'}).innerHTML = html }",
                        formless(box("y", YES) + box("n", NO) + box("d", DECLINE)))
    view = forms.read_page(world.page)
    owned = forms.checkbox_boxes(view)
    assert len(owned) == 3 and len({b.trio for b in owned.values()}) == 1 and all(b.trio and b.trio[1] for b in owned.values()), owned
