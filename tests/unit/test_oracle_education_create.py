"""Creating one education record in an empty declared section of a stateful toy portal built from the captured template. All records
are synthetic; every control press and request is counted."""
import json

import pytest

from jobagent.filling import oracle_education_create as A
from test_oracle_empty_education import section
from test_oracle_record_controller import OWN_EDIT, POSTING, STUDIES, URL, browser, facts  # noqa: F401  (browser is a fixture)
from test_oracle_record_view import block, page_html, tile
from test_oracle_record_writer import CATALOGUE, EDITOR, GOOD, ITEMS, SCRIPT, record

MARKER = "IRC-Education Validation Successful (IRC--1)"
OTHER_BRAND = ("https://jobs.other-brand.test/hcmUI/CandidateExperience/de/sites/CX_7/job/90210",
               "https://jobs.other-brand.test/hcmUI/CandidateExperience/de/sites/CX_7/job/90210/apply/section/3")
ADDING = r"""<script>
document.addEventListener('click',e=>{const b=e.target.closest('button.apply-flow-profile-item-tile__new-tile'); if(!b)return;
  window.adds=(window.adds||0)+1; const holder=b.closest('.standard-apply-flow-profile-item'), mode=__MODE__;
  const id='tile-new-'+Math.floor(Math.random()*1e9);
  holder.insertAdjacentHTML('afterbegin','<div class="profile-item-list profile-item-list--disabled" role="group">'+__TILE__.replaceAll('__NEW__',id)+'</div>');
  holder.insertAdjacentHTML('beforeend',__EDITOR__);
  M[id]={degree:'',field:'',school:'',gpa:'',graduated:false,latest:''};
  document.querySelectorAll('button[role=radio]').forEach(p=>p.setAttribute('aria-checked','false'));
  if(mode==='prefilled')document.querySelector('#major-2').value='Something already here';
  if(mode==='extra-control')document.querySelector('form-builder').insertAdjacentHTML('beforeend','<div class="input-row"><input aria-label="x"></div>');
  if(mode==='draft-post')fetch('/hcmRestApi/resources/latest/recruitingCEJobApplicationDrafts/300000000000001',{method:'PATCH',headers:{'content-type':'application/json'},body:'{"Content":"SECRET"}'}).catch(()=>{});
  if(mode==='other-changes')document.querySelector('#tile-x0 .apply-flow-profile-item-tile__summary-title span').textContent='Changed';
},false);
</script>"""


def portal(mode="", save="validate", add_html=None):
    empty = section(add_html).replace('class="apply-flow-block__form-list" role="region"', 'class="apply-flow-block__form-list" role="region"')
    jobs = block(tile("tile-x0", "Synthetic job", "Synthetic company", edit=OWN_EDIT), title="Experience", ident="block-x")
    script = SCRIPT
    if save == "validate":
        target = "if(mode==='plain-create')send(ITEMS,'POST',J)"
        assert target in script
        script = script.replace(target, "if(mode==='plain-create')send(ITEMS,'POST',{...J,'Ora-Irc-Validation-Mode':'Y'})")
    for key, value in (("__EDITOR__", EDITOR), ("__CATALOGUE__", CATALOGUE), ("__MODEL__", {}),
                       ("__MODE__", "plain-create" if save == "validate" else save), ("__ITEMS__", ITEMS)):
        script = script.replace(key, json.dumps(value).replace("</", "<\\/"))
    adding = ADDING
    for key, value in (("__MODE__", mode), ("__TILE__", tile("__NEW__", "", "", edit=OWN_EDIT, state="apply-flow-profile-item-tile--active")),
                       ("__EDITOR__", EDITOR)):
        adding = adding.replace(key, json.dumps(value).replace("</", "<\\/"))
    return page_html(empty + jobs, extra='<button type="button">Next</button>') + script + adding


@pytest.fixture
def run(browser, tmp_path):  # noqa: F811
    context = browser.new_context()
    page = context.new_page()

    def go(html, source=None, reply=(400, MARKER), url=URL, posting=POSTING, intent=None, school=STUDIES[0]["school"]):
        def serve(route):
            if route.request.method == "OPTIONS":
                return route.fulfill(status=204, headers={"access-control-allow-origin": "*", "access-control-allow-headers": "*"})
            if route.request.method != "GET":
                if reply is None:
                    return route.abort()
                return route.fulfill(status=reply[0], content_type="text/plain", body=reply[1])
            route.fulfill(content_type="text/html", body=html)
        context.unroute("**/*")
        context.route("**/*", serve)
        page.goto(url)
        source = facts() if source is None else source
        path = intent or tmp_path / "application" / "education-add-intent.json"
        result = A.create(page, source, posting=posting, source_record=record(source, school), intent_path=path, timeout_s=3.0)
        counts = page.evaluate("window.counts")
        assert [counts[k] for k in ("del", "next", "sent", "cancel")] == [0, 0, 0, 0], counts
        assert (page.evaluate("window.adds||0") <= 1) and counts["save"] <= 1
        assert result["persistence"] == "not_established" and "ready" not in result and "trusted" not in result
        assert "SECRET" not in json.dumps(result)
        assert page.evaluate("!window.__jobagentAddGuard && !window.__jobagentWriteGuard && !window.__jobagentRecordGuard")
        return result, page, path
    yield go
    context.close()


@pytest.mark.parametrize("url,posting", [(URL, POSTING), (OTHER_BRAND[1], OTHER_BRAND[0])])
def test_one_record_is_added_typed_validated_and_read_back(run, url, posting):
    result, page, path = run(portal(), url=url, posting=posting)
    assert result["state"] == "saved_reopen_matched_editor_open", result
    assert result["presses"] == {"add": 1, "edit": 1, "save": 1, "cancel": 0} and page.evaluate("window.adds") == 1
    assert result["server"] == "validation_passed" and result["server_operation"] == "validation_only"
    assert result["tile_id"].startswith("tile-new-") and result["saved_tile_id"] == result["tile_id"]
    assert page.evaluate("id => model[id]", result["tile_id"]) == GOOD[0]
    noted = json.loads(path.read_text())
    assert noted["state"] == result["state"] and noted["tile_id"] == result["tile_id"] and (path.stat().st_mode & 0o777) == 0o600
    assert noted["add_pressed"] == 1 and STUDIES[0]["field"] not in path.read_text()


def test_the_same_intent_never_adds_twice(run):
    first, _, path = run(portal(save="stays-open"))
    assert first["presses"]["add"] == 1
    second, page, _ = run(portal(), intent=path)
    assert second["state"] == "intent_exists" and second["presses"] == {"add": 0, "edit": 0, "save": 0, "cancel": 0}
    assert not page.evaluate("window.adds||0")


def test_missing_source_facts_ask_before_anything_is_pressed_or_recorded(run):
    source = facts(studies=[{k: v for k, v in r.items() if k != "graduated"} for r in STUDIES])
    result, page, path = run(portal(), source=source)
    assert result["state"] == "needs_source" and result["questions"] and not path.exists()
    assert result["presses"]["add"] == 0 and not page.evaluate("window.adds||0")


ADD = 'button type="button" class="button apply-flow-profile-item-tile__new-tile"'


@pytest.mark.parametrize("change", [
    lambda h: h.replace("click: addProfileItem", "click: removeProfileItem", 1),
    lambda h: h.replace(ADD, ADD + ' form="other"', 1),
    lambda h: h.replace(ADD, ADD.replace('type="button"', 'type="submit"'), 1),
    lambda h: h.replace(ADD, ADD + " disabled", 1),
    lambda h: h.replace('<span class="button__label">Add Education</span>', '<span class="button__label">Add School</span>', 1),
])
def test_a_different_add_is_never_pressed(run, change):
    html = portal()
    changed = change(html)
    assert changed != html
    result, page, path = run(changed)
    assert result["state"] == "refused" and result["presses"]["add"] == 0 and not path.exists(), result
    assert not page.evaluate("window.adds||0")


def test_an_add_rebound_at_the_moment_of_the_press_is_refused(run):
    swap = ("<script>['mouseover','keydown'].forEach(t=>document.addEventListener(t,e=>{const b=e.target.closest('.apply-flow-profile-item-tile__new-tile');"
            "if(b)b.setAttribute('data-bind','click: removeProfileItem')},true))</script>")
    result, page, path = run(portal() + swap)
    assert result["state"] in ("add_refused", "refused") and not page.evaluate("window.adds||0") and result["presses"]["save"] == 0
    assert path.exists()                                                                   # intended, so never retried blindly


@pytest.mark.parametrize("mode,state", [("prefilled", "unrecognised_editor"), ("extra-control", "unrecognised_editor"),
                                        ("draft-post", "request_blocked"), ("other-changes", "stopped")])
def test_anything_unexpected_after_add_stops_without_typing_or_saving(run, mode, state):
    result, page, path = run(portal(mode=mode), reply=(200, "ok"))
    assert result["state"] == state and result["presses"] == {"add": 1, "edit": 0, "save": 0, "cancel": 0}, result
    assert json.loads(path.read_text())["state"] == state and result["editor_left_open"]


@pytest.mark.parametrize("save,reply,state", [
    ("validate", (400, "Invalid education"), "save_response_failed"), ("validate", None, "save_response_failed"),
    ("validate", (200, MARKER), "save_response_unknown"), ("post-none", (400, MARKER), "save_not_validated"),
    ("stays-open", (400, MARKER), "save_response_unknown"),
])
def test_only_the_exact_validation_answer_completes_a_creation(run, save, reply, state):
    result, _, path = run(portal(save=save), reply=reply)
    assert result["state"] in ((state, "save_not_accepted") if save == "stays-open" else (state,)), result
    assert result["presses"]["save"] == 1 and result["presses"]["edit"] == 0 and result["presses"]["add"] == 1
    assert json.loads(path.read_text())["save_pressed"] == 1
