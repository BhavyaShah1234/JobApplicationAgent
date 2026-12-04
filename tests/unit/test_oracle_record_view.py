"""The read-only map of Oracle's saved records and open editor. Template classes, params and bindings are the captured ones; every
value, title and identifier is synthetic."""
import json
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent.filling.oracle_record_view import BINDS, map_records

URL = "https://careers.fixture.test/en/sites/s/job/123456/apply/section/2"
EDIT = BINDS["edit"] + ", i18nAttr: {'title': 't', 'aria-label' : {key: 'k'}}"
DELETE = BINDS["delete"] + ", i18nAttr: {'title': 'general.delete-button', 'aria-label' : {key: 'general.delete-button'}}"
COMPONENT = '<div style="display:none"><resume-upload-button params="model: resumeUploadButtonViewModel"></resume-upload-button></div>'


def tile(ident, title="Synthetic major", subtitle="Synthetic school", state="", invalid="false", edit=EDIT, delete=DELETE, extra="", edit_attrs=""):
    return (f'<article class="apply-flow-profile-item-tile {state}" id="{ident}" data-qa="profileItem1">'
            f'<div class="apply-flow-profile-item-tile__summary" role="group" tabindex="0" data-profile-item-invalid="{invalid}">'
            f'<div class="apply-flow-profile-item-tile__summary-content"><div class="apply-flow-profile-item-tile__summary-title">'
            f'<span data-bind="text: form[$parent.inlineFormInfo.itemKey]">{title}</span></div>'
            f'<div class="apply-flow-profile-item-tile__summary-subtitle text-color-secondary" data-bind="text: form.tileSubtitle">{subtitle}</div></div>'
            f'<div class="apply-flow-profile-item-tile__actions-container">'
            f'<button class="apply-flow-profile-item-tile__edit-item-icon" data-bind="{edit}" aria-label="Edit" {edit_attrs}>e</button>'
            f'<button class="apply-flow-profile-item-tile__delete-icon" data-bind="{delete}" aria-label="Delete">d</button>{extra}</div></div></article>')


def label(name, text, required=True):
    mark = " input-row__label--required" if required else ""
    return (f'<form-element-label params="element: element, forId: element.id"><label class="input-row__label{mark}" for="{name}-1">'
            f'<span class="input-row__linebreak">{text}</span></label></form-element-label>')


def select(name, text, value):
    return (f'<div class="input-row">{label(name, text)}<div class="input-row__control-container" data-qa="{name}"><div><div class="cx-select-container">'
            f'<div class="input-field-container"><div class="input-field-container__left"><input name="{name}" id="{name}-1" type="text" role="combobox" '
            f'aria-required="true" class="cx-select-input " value="{value}"></div></div><button type="button" id="{name}-1-toggle-button">v</button>'
            '</div></div></div></div>')


def textbox(name, text, value, required=True):
    return (f'<div class="input-row">{label(name, text, required)}<div class="input-row__control-container" data-qa="{name}">'
            f'<input class="input-row__control" name="{name}" id="{name}-2" aria-required="{str(required).lower()}" value="{value}"></div></div>')


CHECK = ('<div class="input-row"><input type="checkbox" class="input-row__hidden-control" id="af-checkbox-graduatedFlag-3" '
         'aria-labelledby="graduatedFlag-3-label" style="opacity:0;position:absolute"><label class="apply-flow-input-checkbox__label" '
         'id="graduatedFlag-3-label">Graduated</label></div>')
PILLS = ('<div class="input-row">' + label("trmnlDegDiscpFlag", "Most recent or current education", False) +
         '<div class="input-row__control-container reset-z-index" data-qa="trmnlDegDiscpFlag"><div><ul role="radiogroup" class="cx-select-pills-container" '
         'aria-label="Most recent or current education"><li><button type="button" role="radio" aria-checked="true" class="cx-select-pill-section">Yes</button></li>'
         '<li><button type="button" role="radio" aria-checked="false" class="cx-select-pill-section">No</button></li></ul></div></div></div>')
FIELDS = (select("contentItemId", "Degree", "Synthetic degree") + textbox("major", "Major", "Synthetic major text") +
          select("educationalEstablishment", "School", "Synthetic school") + textbox("gpa", "GPA", "", False) + CHECK + PILLS)


def footer(cancel=BINDS["cancel"], save=BINDS["save"], extra="", attrs=""):
    return ('<div class="profile-item-footer"><div class="app-dialog__buttons-bar font-family-secondary">'
            f'<button class="button app-dialog__footer-button cancel-btn" data-bind="{cancel}" {attrs}>Cancel</button>'
            f'<button class="button app-dialog__footer-button save-btn" data-qa="profileItemInlineSaveButton" data-bind="{save}">Save</button>'
            f'{extra}</div></div>')


def editor(fields=FIELDS, params="form: activeForm", foot=None):
    return (f'<div class="profile-item-content"><div class="profile-item-content--form"><form-builder params="{params}">{fields}</form-builder></div></div>'
            + (footer() if foot is None else foot))


def block(tiles, edit="", title="Education", ident="block-900", kind="apply-flow-block--tile-profile-items", listing="", style=""):
    return (f'<li {style}><apply-flow-block id="{ident}"><div class="apply-flow-block {kind}"><div class="apply-flow-block__header">'
            f'<apply-flow-block-title><h2 class="apply-flow-block__title apply-flow-block__title--required"><span data-bind="text: title">{title}</span></h2>'
            f'</apply-flow-block-title></div><div class="apply-flow-block__form-list" role="region" aria-label="{title} Required">'
            f'<div class="profile-item-container standard-apply-flow-profile-item-1"><div class="standard-apply-flow-profile-item">'
            f'<div class="profile-item-list {listing}" role="group">{tiles}</div>{edit}</div></div></div></div></apply-flow-block></li>')


def page_html(blocks, component=COMPONENT, form_class="apply-flow__content apply-flow__content-form", extra=""):
    return (f'<!doctype html><style>.apply-flow-profile-item-tile__actions-container{{visibility:hidden}} '
            '.apply-flow-profile-item-tile:hover .apply-flow-profile-item-tile__actions-container{visibility:visible}</style>'
            f'<form class="{form_class}" onsubmit="window.sent=true;return false"><ul class="apply-flow-page-list">{blocks}</ul>{component}{extra}</form>'
            '<form id="other"></form>'
            "<script>window.clicks=0;document.addEventListener('click',()=>window.clicks++,true)</script>")


CLOSED = block(tile("tile-1") + tile("tile-2", "Synthetic other", invalid="true"))
OPEN = block(tile("tile-1", state="apply-flow-profile-item-tile--active") + tile("tile-2"), editor(), listing="profile-item-list--disabled")


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        instance = pw.chromium.launch(channel="chrome", headless=True)
        yield instance
        instance.close()


@pytest.fixture
def show(browser):
    context = browser.new_context()
    page = context.new_page()
    requests = []

    def run(html, url=URL):
        context.unroute("**/*")
        context.route("**/*", lambda r: r.fulfill(content_type="text/html", body=html))
        page.goto(url)
        page.evaluate("window.mutations=0; new MutationObserver(m=>window.mutations+=m.length).observe(document,"
                      "{subtree:true,childList:true,attributes:true,characterData:true})")
        requests.clear()
        page.on("request", lambda r: requests.append(r.url))
        result = map_records(SimpleNamespace(frames={0: page.main_frame}))
        page.wait_for_timeout(50)
        assert page.evaluate("[window.clicks, window.mutations, !!window.sent]") == [0, 0, False] and requests == []   # read only
        assert json.loads(json.dumps(result)) == result
        return result
    yield run
    context.close()


def only(result, entity="Education"):
    assert len(result["frames"]) == 1, result
    found = [b for b in result["frames"][0]["blocks"] if b["entity"] == entity]
    assert len(found) == 1, result
    return found[0]


def test_closed_records_are_counted_one_per_article_with_hover_actions_present_but_not_actionable(show):
    result = show(page_html(CLOSED))
    entry = only(result)
    assert result["frames"][0]["route"] == URL and entry["block_id"] == "block-900" and entry["variant"] == "tiles"
    assert entry["required"] and entry["region_label"] == "Education Required" and entry["editor"] is None and entry["problems"] == []
    assert [(r["tile_id"], r["title"], r["invalid"], r["active"]) for r in entry["records"]] == \
        [("tile-1", "Synthetic major", False, False), ("tile-2", "Synthetic other", True, False)]
    edit = entry["records"][0]["edit"]
    assert edit == {"count": 1, "tag": "button", "type": "submit", "type_attribute": None, "bind_matches": True, "overrides": [],
                    "owned_by_application_form": True, "disabled": False, "shown": False, "supported_type": True, "actionable_now": False}


def test_the_open_editor_is_pinned_to_the_one_active_record_with_its_own_fields_and_actions(show):
    entry = only(show(page_html(OPEN)))
    ed = entry["editor"]
    assert entry["problems"] == [] and entry["list_disabled"] and ed["pinned"] and ed["active_tile_id"] == "tile-1"
    assert [(f["key"], f["kind"], f["required"]) for f in ed["fields"]] == [
        ("contentItemId", "select", True), ("major", "text", True), ("educationalEstablishment", "select", True), ("gpa", "text", False),
        ("graduatedFlag", "checkbox", False), ("trmnlDegDiscpFlag", "radio", False)]
    by = {f["key"]: f for f in ed["fields"]}
    assert by["major"]["value"] == "Synthetic major text" and by["gpa"]["value"] == "" and by["graduatedFlag"]["checked"] is False
    assert by["graduatedFlag"]["label"] == "Graduated"
    assert by["trmnlDegDiscpFlag"]["value"] == "Yes" and [o["selected"] for o in by["trmnlDegDiscpFlag"]["options"]] == [True, False]
    for name in ("save", "cancel"):
        assert ed[name]["type"] == "submit" and ed[name]["type_attribute"] is None and ed[name]["actionable_now"], ed[name]


def test_skills_are_records_too_and_every_shown_block_is_listed(show):
    skills = block(tile("tile-7", "Synthetic skill", ""), title="Skills", ident="block-901", kind="apply-flow-block--skill")
    result = show(page_html(CLOSED + skills))
    assert [(b["entity"], b["variant"], len(b["records"])) for b in result["frames"][0]["blocks"]] == [("Education", "tiles", 2), ("Skills", "skills", 1)]


def test_named_controls_that_clobber_dom_properties_change_nothing(show):
    clobber = "".join(f'<input type="hidden" name="{n}">' for n in (
        "querySelectorAll", "getAttribute", "hasAttribute", "closest", "elements", "matches", "parentElement", "getRootNode", "hidden",
        "tagName", "textContent", "contains", "getBoundingClientRect", "nodeType"))
    entry = only(show(page_html(OPEN, extra=clobber)))
    assert entry["problems"] == [] and entry["editor"]["pinned"] and len(entry["records"]) == 2


@pytest.mark.parametrize("component,url", [
    ("", URL), ('<resume-upload-button params="model: coverLetterUploadButtonViewModel"></resume-upload-button>', URL),
    (COMPONENT, "https://careers.fixture.test/en/sites/s/job/123456"), (COMPONENT, URL.replace("https", "http")),
])
def test_other_pages_and_engines_map_nothing(show, component, url):
    assert show(page_html(OPEN, component=component), url) == {"frames": []}


def test_a_block_of_another_step_is_not_listed(show):
    assert show(page_html(block(tile("tile-1"), style='style="display:none"')))["frames"][0]["blocks"] == []


ACTIVE = "apply-flow-profile-item-tile--active"
BAD = {
    "two active records": block(tile("tile-1", state=ACTIVE) + tile("tile-2", state=ACTIVE), editor()),
    "editor without an active record": block(tile("tile-1"), editor()),
    "active record without an editor": block(tile("tile-1", state=ACTIVE)),
    "another form params": block(tile("tile-1", state=ACTIVE), editor(params="form: otherForm")),
    "two editors": block(tile("tile-1", state=ACTIVE), editor() + '<div class="profile-item-content"><div class="profile-item-content--form">'
                         '<form-builder params="form: activeForm">' + textbox("x", "X", "") + '</form-builder></div></div>'),
    "two footers": block(tile("tile-1", state=ACTIVE), editor(foot=footer() + footer())),
    "no footer": block(tile("tile-1", state=ACTIVE), editor(foot="")),
    "two cancels": block(tile("tile-1", state=ACTIVE), editor(foot=footer(extra=f'<button class="cancel-btn" data-bind="{BINDS["cancel"]}">c</button>'))),
    "cancel bound elsewhere": block(tile("tile-1", state=ACTIVE), editor(foot=footer(cancel="click: remove"))),
    "save bound elsewhere": block(tile("tile-1", state=ACTIVE), editor(foot=footer(save="click: submit"))),
    "cancel overrides its form": block(tile("tile-1", state=ACTIVE), editor(foot=footer(attrs='form="other"'))),
    "unrecognised editor control": block(tile("tile-1", state=ACTIVE), editor(FIELDS + '<div class="input-row"><input class="mystery"></div>')),
    "control outside any row": block(tile("tile-1", state=ACTIVE), editor(FIELDS + '<input class="input-row__control">')),
    "two fields of one key": block(tile("tile-1", state=ACTIVE), editor(FIELDS + textbox("major", "Major again", ""))),
    "a control outside the editor": block(tile("tile-1"), '<input aria-label="loose">'),
    "edit bound elsewhere": block(tile("tile-1", edit="click: $parent.onDelete.bind($parent)")),
    "edit overrides its form": block(tile("tile-1", edit_attrs='formaction="/x"')),
    "edit owned by another form": block(tile("tile-1", edit_attrs='form="other"')),
    "two edits": block(tile("tile-1", extra=f'<button class="apply-flow-profile-item-tile__edit-item-icon" data-bind="{EDIT}">e2</button>')),
    "tile outside the list": block(tile("tile-1"), tile("tile-9")),
    "two records of one id": block(tile("tile-1") + tile("tile-1")),
}


@pytest.mark.parametrize("name", BAD)
def test_anything_unexpected_is_reported_and_never_pinned(show, name):
    entry = only(show(page_html(BAD[name])))
    assert entry["problems"], name
    assert entry["editor"] is None or entry["editor"]["pinned"] is False, (name, entry["editor"])


def test_records_outside_the_application_form_are_reported(show):
    entry = only(show(page_html(OPEN, form_class="something-else")))
    assert "the records are not inside the application form" in entry["problems"] and not entry["editor"]["pinned"]
    assert not entry["records"][0]["edit"]["owned_by_application_form"]


def test_duplicate_titles_or_two_open_editors_pin_nothing(show):
    other = block(tile("tile-5", state=ACTIVE), editor(), ident="block-902")
    result = show(page_html(OPEN + other))
    frame = result["frames"][0]
    assert "two shown blocks carry the same title" in frame["problems"] and "more than one record editor is shown" in frame["problems"]
    assert all(not b["editor"]["pinned"] and b["problems"] for b in frame["blocks"])
    experience = block(tile("tile-5", state=ACTIVE), editor(), title="Experience", ident="block-903")
    frame = show(page_html(OPEN + experience))["frames"][0]
    assert frame["problems"] == ["more than one record editor is shown"] and all(not b["editor"]["pinned"] for b in frame["blocks"])


def test_a_hidden_application_form_stays_hidden_even_with_clobbered_node_properties(show):
    clobber = '<input type="hidden" name="nodeType"><input type="hidden" name="parentElement">'
    html = page_html(OPEN, extra=clobber).replace('class="apply-flow__content apply-flow__content-form" ',
                                                  'class="apply-flow__content apply-flow__content-form" style="display:none" ')
    assert show(html)["frames"][0]["blocks"] == []


# --- the experience editor, shaped from the captured one --------------------------------------------------------------------------

def plain(name, text, value):
    return (f'<div class="input-row input-row--text input-row--filled"><form-element-label><label class="input-row__label input-row__label--required" '
            f'for="{name}-4">{text}<span class="input-row__label--required-star"></span></label></form-element-label>'
            f'<div class="input-row__control-container"><input class="input-row__control" id="{name}-4" name="{name}" aria-required="true" value="{value}">'
            '</div></div>')


def picker(part, name, value, suffix="5", caption=None, input_name=None, ident=None):
    ident = ident or f"{part}-{name}-{suffix}"
    return (f'<div class="input-row-composite__input datepicker-row__input"><div><div class="cx-select-container"><div class="input-field-container">'
            f'<div class="input-field-container__left"><span id="inputFieldLabel-{ident}" class="input-field__label">{caption or part.title()}</span>'
            f'<input name="{input_name or name}" id="{ident}" type="text" role="combobox" class="cx-select-input" value="{value}"></div>'
            f'<div class="input-field-container__right"><button type="button" id="{ident}-toggle-button">v</button></div></div></div></div></div>')


def dates(name, text, required, pickers=None, aria=None):
    mark = " input-row__label--required" if required else ""
    star = '<span class="input-row__label--required-star"></span>' if required else ""
    pickers = picker("month", name, "05") + picker("year", name, "2001") if pickers is None else pickers
    return (f'<div class="datepicker-row quick-apply-flow-datepicker-row input-row input-row--with-picker" aria-label="{aria or text}">'
            f'<form-element-label><label class="input-row__label{mark}" for="{name}-5">{text}{star}</label></form-element-label>'
            f'<div class="input-row__control-container"><div class="input-row-composite__inputs">{pickers}</div></div></div>')


CURRENT = ('<div class="input-row input-row--checkbox"><input type="checkbox" class="input-row__hidden-control" id="af-checkbox-currentJobFlag-7" '
           'aria-labelledby="currentJobFlag-7-label"><div class="input-row__control-container"><label class="apply-flow-input-checkbox" '
           'for="af-checkbox-currentJobFlag-7"><span class="apply-flow-input-checkbox__label" id="currentJobFlag-7-label">Current Job</span></label></div></div>')
EXPERIENCE = (plain("employerName", "Employer Name", "Synthetic employer") + plain("jobTitle", "Job Title", "Synthetic title") +
              dates("startDate", "Start Date", True) + dates("endDate", "End Date", False) + CURRENT)


def experience(fields=EXPERIENCE):
    return block(tile("tile-3", "Synthetic title", "Synthetic employer 05/2001 - Present", state=ACTIVE), editor(fields),
                 title="Experience", ident="block-905", listing="profile-item-list--disabled")


def test_the_experience_editor_maps_employer_title_current_job_and_month_year_pairs(show):
    entry = only(show(page_html(experience())), "Experience")
    ed = entry["editor"]
    assert entry["problems"] == [] and ed["pinned"] and ed["active_tile_id"] == "tile-3"
    assert [(f["key"], f["kind"], f["label"], f["required"]) for f in ed["fields"]] == [
        ("employerName", "text", "Employer Name", True), ("jobTitle", "text", "Job Title", True),
        ("startDate", "month_year", "Start Date", True), ("endDate", "month_year", "End Date", False),
        ("currentJobFlag", "checkbox", "Current Job", False)]
    start = ed["fields"][2]
    assert start["value"] == "" and start["parts"] == [{"part": "month", "id": "month-startDate-5", "disabled": False, "value": "05"},
                                                       {"part": "year", "id": "year-startDate-5", "disabled": False, "value": "2001"}]
    assert ed["fields"][4]["checked"] is False and ed["save"]["actionable_now"] and ed["cancel"]["actionable_now"]


MONTH, YEAR = picker("month", "startDate", "05"), picker("year", "startDate", "2001")
ODD = {
    "one picker only": dates("startDate", "Start Date", True, MONTH),
    "three pickers": dates("startDate", "Start Date", True, MONTH + YEAR + picker("year", "startDate", "", suffix="6")),
    "pickers swapped": dates("startDate", "Start Date", True, YEAR + MONTH),
    "names differ": dates("startDate", "Start Date", True, MONTH + picker("year", "startDate", "", input_name="endDate")),
    "identifier of another field": dates("startDate", "Start Date", True, MONTH + picker("year", "startDate", "", ident="year-endDate-5")),
    "suffixes differ": dates("startDate", "Start Date", True, MONTH + picker("year", "startDate", "", suffix="9")),
    "caption contradicts the part": dates("startDate", "Start Date", True, MONTH + picker("year", "startDate", "", caption="Day")),
    "row name contradicts its label": dates("startDate", "Start Date", True, aria="End Date"),
    "a labelled row without a control": '<div class="input-row"><form-element-label><label class="input-row__label input-row__label--required">'
                                        'Country</label></form-element-label></div>',
    "an extra custom picker": dates("startDate", "Start Date", True).replace('<div class="input-row-composite__inputs">',
                                  '<div class="input-row-composite__inputs"><div role="combobox" style="width:20px;height:20px">x</div>'),
    "a custom control outside rows": '<div role="textbox" style="width:20px;height:20px">x</div>',
    "a rich text box": '<div class="input-row"><div contenteditable="true" style="width:20px;height:20px">x</div></div>',
}


@pytest.mark.parametrize("name", ODD)
def test_an_unrecognised_date_or_extra_control_is_a_problem_never_silently_absent(show, name):
    entry = only(show(page_html(experience(plain("employerName", "Employer Name", "") + ODD[name]))), "Experience")
    assert entry["problems"] and entry["editor"]["pinned"] is False, (name, entry["problems"], entry["editor"]["fields"])


@pytest.mark.parametrize('kind',['reset','submit'])
def test_an_uncaptured_native_action_type_is_not_actionable_or_pinned(show,kind):
    html=page_html(OPEN).replace('class="button app-dialog__footer-button save-btn"',
                                'type="'+kind+'" class="button app-dialog__footer-button save-btn"')
    entry=only(show(html))
    assert entry['editor']['save']['supported_type'] is False
    assert entry['editor']['save']['actionable_now'] is False
    assert entry['problems'] and not entry['editor']['pinned']


@pytest.mark.parametrize('change',[
    lambda s:s.replace('aria-checked="false"','aria-checked="true"'),
    lambda s:s.replace('aria-checked="true"','aria-checked="unknown"'),
    lambda s:s.replace('role="radio"','role="button"'),
    lambda s:s.replace('>No</button>','>Yes</button>'),
    lambda s:s.replace('>No</button>','></button>'),
])
def test_an_ambiguous_radio_catalogue_or_selection_never_pins_the_editor(show,change):
    entry=only(show(change(page_html(OPEN))))
    assert entry['problems'] and not entry['editor']['pinned'],entry


# --- the live page hides the whole record list while an editor is open -------------------------------------------------------------

HIDE = {"display": "<style>.profile-item-list--disabled{display:none}</style>",
        "visibility": "<style>.profile-item-list--disabled{visibility:hidden}</style>"}
OFF = "profile-item-list--disabled"


@pytest.mark.parametrize("how", HIDE)
def test_a_hidden_list_still_names_its_one_active_card_and_reports_no_hidden_record(show, how):
    tiles = tile("tile-1", "Hidden own title", state=ACTIVE) + tile("tile-2", "Hidden unrelated title", "Hidden unrelated school")
    result = show(page_html(block(tiles, editor(), listing=OFF), extra=HIDE[how]))
    entry = only(result)
    ed = entry["editor"]
    assert entry["records"] == [] and entry["list_disabled"] and entry["problems"] == []
    assert ed["pinned"] and ed["active_tile_id"] == "tile-1" and ed["cancel"]["actionable_now"]
    assert [f["key"] for f in ed["fields"]][:2] == ["contentItemId", "major"]
    assert "Hidden" not in json.dumps(result) and "tile-2" not in json.dumps(result)


HIDDEN_BAD = {
    "two active": tile("tile-1", state=ACTIVE) + tile("tile-2", state=ACTIVE),
    "none active": tile("tile-1") + tile("tile-2"),
    "active without identifier": tile("", state=ACTIVE) + tile("tile-2"),
    "active identifier shared": tile("tile-1", state=ACTIVE) + tile("tile-1"),
}


@pytest.mark.parametrize("name", HIDDEN_BAD)
def test_a_hidden_list_with_an_ambiguous_or_absent_active_card_pins_nothing(show, name):
    entry = only(show(page_html(block(HIDDEN_BAD[name], editor(), listing=OFF), extra=HIDE["display"])))
    assert entry["records"] == [] and entry["problems"], name
    assert entry["editor"]["pinned"] is False and entry["editor"]["active_tile_id"] is None, (name, entry["editor"])


def test_an_active_mark_on_a_hidden_list_without_an_editor_is_reported(show):
    entry = only(show(page_html(block(tile("tile-1", state=ACTIVE), listing=OFF), extra=HIDE["display"])))
    assert entry["editor"] is None and "a record is marked active but no editor is shown" in entry["problems"]


def test_a_card_hidden_apart_from_its_shown_list_is_never_the_active_authority(show):
    tiles = tile("tile-1", state=ACTIVE + " gone") + tile("tile-2")
    entry = only(show(page_html(block(tiles, editor()), extra="<style>.gone{display:none}</style>")))
    assert [r["tile_id"] for r in entry["records"]] == ["tile-2"]
    assert entry["editor"]["active_tile_id"] is None and not entry["editor"]["pinned"]
    assert "the active record is hidden although its list is shown" in entry["problems"]


def test_a_saved_hidden_list_without_any_editor_cannot_be_treated_as_an_empty_section(show):
    entry=only(show(page_html(block(tile('tile-1'),listing=OFF),extra=HIDE['display'])))
    assert entry['records']==[] and entry['editor'] is None
    assert 'saved cards are concealed without an owned editor' in entry['problems']
