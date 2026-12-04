"""The captured empty required Education section: only its own native Add button inside empty wrappers. Anything else is not empty.
Template classes and bindings are the captured ones; identifiers are synthetic."""
from types import SimpleNamespace

import pytest

from jobagent.filling import oracle_records
from jobagent.filling.oracle_record_view import map_records
from test_oracle_record_view import URL, browser, page_html, show, tile  # noqa: F401  (browser, show are fixtures)

BIND = ("enable: canAddProfileItem, attr: { id: addButtonId, 'data-qa': qaAttributeAdd, 'data-profile-item-invalid': "
        "$component.isNidBlock || $component.isCitizenshipBlock ? !$component.isValid() : !isRequiredValidation() || "
        "customJsValidation?.showMessage?.()}, click: addProfileItem")


def add(caption="Add Education", bind=BIND, kind='type="button"', attrs=""):
    return (f'<button {kind} class="button apply-flow-profile-item-tile__new-tile" data-bind="{bind}" id="profileItemsAddButton-9" '
            f'data-qa="add106" {attrs}><span class="button__label">{caption}</span></button>')


def section(button=None, title="Education", required=True, label=None, wrapper="profile-add-item", holder_extra="", region_extra="",
            block_extra=""):
    mark = " apply-flow-block__title--required" if required else ""
    return (f'<li><apply-flow-block id="block-700"><div class="apply-flow-block apply-flow-block--tile-profile-items">'
            f'<div class="apply-flow-block__header"><apply-flow-block-title><h2 class="apply-flow-block__title{mark}">'
            f'<span data-bind="text: title">{title}</span><span aria-hidden="true" class="apply-flow-block__title--required-star"></span>'
            '</h2></apply-flow-block-title><p class="apply-flow-block__instructions"><b>Synthetic instructions.</b> Pick “Other”.</p></div>'
            f'<div class="apply-flow-block__form-list" role="region" aria-label="{label or title + (" Required" if required else "")}">'
            '<div class="profile-item-container standard-apply-flow-profile-item-1"><div class="standard-apply-flow-profile-item">'
            f'<div class="{wrapper}">{add() if button is None else button}</div>{holder_extra}</div></div>{region_extra}</div>'
            f'{block_extra}</div></apply-flow-block></li>')


def entry(result):
    assert len(result["frames"]) == 1, result
    return result["frames"][0]["blocks"][0]


@pytest.mark.parametrize("url", [URL, "https://jobs.other-brand.test/hcmUI/CandidateExperience/de/sites/CX_7/job/90210/apply/section/3"])
def test_the_captured_empty_education_is_declared_empty_with_its_add_described(show, url):  # noqa: F811
    found = entry(show(page_html(section()), url))
    assert found["empty_declared"] is True and found["problems"] == [] and found["records"] == [] and found["editor"] is None
    assert found["add"] == {"caption": "Add Education", "type": "button", "id": "profileItemsAddButton-9",
                            "owned_by_application_form": True, "shown": True, "disabled": False}
    assert not {"actionable_now", "trusted", "ready"} & (set(found) | set(found["add"]))


def test_the_application_guard_still_blocks_an_empty_education_section(browser):  # noqa: F811
    context = browser.new_context()
    page = context.new_page()
    context.route("**/*", lambda r: r.fulfill(content_type="text/html", body=page_html(section())))
    page.goto(URL)
    view = SimpleNamespace(frames={0: page.main_frame})
    assert entry(map_records(view))["empty_declared"]
    assert [s["entity"] for s in oracle_records.unverified_sections(view)] == ["Education"]
    context.close()


CLICKY = '<button type="button">Help</button>'
NOT_EMPTY = {
    "another title": section(title="Projects", button=add("Add Project")),
    "not required": section(required=False),
    "another region label": section(label="Education"),
    "another caption": section(add("Add School")),
    "another binding": section(add(bind="click: addProfileItem")),
    "submit button": section(add(kind='type="submit"')),
    "untyped button": section(add(kind="")),
    "form override": section(add(attrs='form="other"')),
    "action override": section(add(attrs='formaction="/x"')),
    "disabled add": section(add(attrs="disabled")),
    "aria disabled add": section(add(attrs='aria-disabled="true"')),
    "disabled wrapper": section(wrapper="profile-add-item profile-add-item--disabled"),
    "hidden add": section(add(attrs='style="display:none"')),
    "two adds": section(add() + add()),
    "a disabled duplicate": section(add() + add(attrs="disabled")),
    "text beside the add": section(holder_extra="<div>Something went wrong</div>"),
    "text in the region": section(region_extra="<div>1 saved entry</div>"),
    "an input": section(holder_extra='<input aria-label="x">'),
    "another button": section(block_extra=CLICKY),
    "an editor": section(holder_extra='<div class="profile-item-content"><form-builder></form-builder></div>'),
    "a custom element": section(holder_extra="<oj-spinner></oj-spinner>"),
    "editable content": section(holder_extra='<div contenteditable="true"></div>'),
    "a shadow root": section(holder_extra='<div id="host"></div>') +
                     "<li><script>document.getElementById('host').attachShadow({mode:'open'}).innerHTML='x'</script></li>",
    "a stray card": section(holder_extra=tile("tile-9")),
}


@pytest.mark.parametrize("name", NOT_EMPTY)
def test_anything_else_is_never_declared_empty(show, name):  # noqa: F811
    found = entry(show(page_html(NOT_EMPTY[name])))
    assert not found.get("empty_declared") and "add" not in found and found["problems"], (name, found)


def test_a_section_with_a_record_list_is_read_as_records_not_as_empty(show):  # noqa: F811
    listed = section(holder_extra='<div class="profile-item-list">' + tile("tile-1") + "</div>")
    found = entry(show(page_html(listed)))
    assert not found.get("empty_declared") and [r["tile_id"] for r in found["records"]] == ["tile-1"]


def test_outside_the_application_form_nothing_is_empty(show):  # noqa: F811
    found = entry(show(page_html(section(), form_class="something-else")))
    assert not found.get("empty_declared") and found["problems"]


def test_the_captured_optional_licences_shape_is_unchanged(show):  # noqa: F811
    found = entry(show(page_html(section(add("Add License"), title="Licenses and Certificates", required=False))))
    assert found["empty_declared"] is True and "add" not in found and found["problems"] == []


@pytest.mark.parametrize('markup,empty', [('<button type="submit">Submit</button>',False),
    ('<a href="/help">Degree guidance</a>',True),('<a href="/submit" role="button">Submit</a>',False)])
def test_instruction_text_does_not_hide_action_controls(show,markup,empty):
    html=section().replace('<b>Synthetic instructions.</b>',markup)
    found=entry(show(page_html(html)))
    assert bool(found.get('empty_declared')) is empty


def test_the_captured_empty_experience_is_described_without_granting_actions(show):
    found=entry(show(page_html(section(add("Add Experience"),title="Experience"))))
    assert found['empty_declared'] and found['add']['caption']=='Add Experience' and found['problems']==[]
    assert not {'ready','trusted','verified'} & set(found)
