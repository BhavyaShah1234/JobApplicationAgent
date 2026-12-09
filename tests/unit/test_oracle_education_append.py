"""Append a missing sourced study beside verified existing rows; stateful synthetic portal, counted native actions."""
import json

import pytest

from jobagent.filling import oracle_education_create as A
from test_oracle_empty_education import add
from test_oracle_record_controller import OWN_EDIT, POSTING, STUDIES, URL, browser, facts  # noqa: F401
from test_oracle_record_view import block, page_html, tile, show  # noqa: F401 (read-only fixture)
from test_oracle_record_writer import CATALOGUE, EDITOR, GOOD, ITEMS, SCRIPT, record

MARKER = "IRC-Education Validation Successful (IRC--1)"


def portal(models=GOOD[:1], effect="", add_effect=""):
    tiles = "".join(tile(f"tile-e{i}", m["field"][:22], m["school"], edit=OWN_EDIT) for i, m in enumerate(models))
    section = block(tiles, ident="block-e")
    marker = '</div></div></div></div></apply-flow-block>'
    assert marker in section
    section = section.replace(marker, '<div class="profile-add-item">' + add() + '</div>' + marker, 1)
    script = SCRIPT
    old = "if(mode==='plain-create')send(ITEMS,'POST',J)"
    assert old in script
    script = script.replace(old, "if(mode==='plain-create')send(ITEMS,'POST',{...J,'Ora-Irc-Validation-Mode':'Y'})", 1)
    old = "} else { window.counts.cancel++; }"
    assert old in script
    script = script.replace(old, "} else { window.counts.cancel++; send(ITEMS,'POST',{'content-type':'application/json','Ora-Irc-Validation-Mode':'Y'}); " + effect + " }", 1)
    for key, value in (("__EDITOR__", EDITOR), ("__CATALOGUE__", CATALOGUE),
                       ("__MODEL__", {f"tile-e{i}": m for i, m in enumerate(models)}), ("__MODE__", "plain-create"), ("__ITEMS__", ITEMS)):
        script = script.replace(key, json.dumps(value).replace("</", "<\\/"))
    adding = r'''<script>document.addEventListener('click',e=>{
      const b=e.target.closest('button.apply-flow-profile-item-tile__new-tile');if(!b)return;
      const holder=b.closest('.standard-apply-flow-profile-item');
      const id='tile-new'; const list=holder.querySelector('.profile-item-list');
      list.insertAdjacentHTML('beforeend',__TILE__);list.classList.add('profile-item-list--disabled');
      holder.insertAdjacentHTML('beforeend',__EDITOR__);
      M[id]={degree:'',field:'',school:'',gpa:'',graduated:false,latest:''};
      document.querySelectorAll('button[role=radio]').forEach(p=>p.setAttribute('aria-checked','false'));
      __EFFECT__
    });</script>'''
    for key, value in (("__TILE__", tile("tile-new", "", "", edit=OWN_EDIT, state="apply-flow-profile-item-tile--active")),
                       ("__EDITOR__", EDITOR)):
        adding = adding.replace(key, json.dumps(value).replace("</", "<\\/"))
    adding = adding.replace("__EFFECT__", add_effect)
    return page_html(section, extra='<button type="button">Next</button>') + script + adding


@pytest.fixture
def run(browser, tmp_path):  # noqa: F811
    context = browser.new_context()
    page = context.new_page()

    def go(html=None, source=None, reply=MARKER, intent=None):
        context.unroute("**/*")
        errors = []
        page.on("pageerror", lambda error: errors.append(error))
        def serve(route):
            if route.request.method != "GET":
                return route.fulfill(status=400, content_type="text/plain", body=reply)
            return route.fulfill(content_type="text/html", body=html or portal())
        context.route("**/*", serve)
        page.goto(URL)
        assert not errors, [str(e) for e in errors]
        assert page.evaluate("typeof window.counts === 'object'")
        source = facts() if source is None else source
        path = intent or tmp_path / "education-append-intent.json"
        result = A.append_checked(page, source, posting=POSTING, source_record=record(source, STUDIES[1]["school"]),
                                  intent_path=path, timeout_s=3.0)
        counts = page.evaluate("window.counts")
        assert [counts[k] for k in ("del", "next", "sent")] == [0, 0, 0], counts
        assert counts["add"] <= 1 and counts["save"] <= 1, counts
        assert result["persistence"] == "not_established" and not ({"ready", "trusted"} & set(result))
        assert "SECRET" not in json.dumps(result)
        assert page.evaluate("!window.__jobagentAddGuard && !window.__jobagentWriteGuard && !window.__jobagentRecordGuard")
        return result, page, path, counts
    yield go
    context.close()


def test_one_missing_study_is_appended_after_existing_full_check_and_close(run):
    result, page, path, counts = run()
    assert result["state"] == "saved_reopen_matched_editor_open", result
    assert counts == {"edit": 2, "cancel": 1, "save": 1, "del": 0, "add": 1, "next": 0, "sent": 0}
    assert result["server"] == "validation_passed" and result["ui_readback"] == "matched_on_reopen"
    assert len(result["checked_existing"]) == 1
    assert page.evaluate("model['tile-e0']") == GOOD[0]
    assert page.evaluate("model['tile-new']") == GOOD[1]
    assert page.locator('article').count() == 2
    assert json.loads(path.read_text())["add_pressed"] == 1


def test_no_add_when_target_already_present(run):
    result, _, path, counts = run(portal(models=GOOD))
    assert result["state"] == "already_present" and not path.exists(), result
    assert counts["edit"] == counts["add"] == 0


@pytest.mark.parametrize("models", [[GOOD[0], GOOD[0]], [dict(GOOD[0], school="Unknown School", field="Unknown Major")]])
def test_duplicate_or_unattributed_cards_refuse_before_edit(run, models):
    result, _, path, counts = run(portal(models=models))
    assert result["state"] == "refused" and not path.exists(), result
    assert counts["edit"] == counts["add"] == 0


def test_complete_facts_for_existing_rows_required_before_ui(run):
    source = facts(studies=[{k: v for k, v in r.items() if k != "graduated"} for r in STUDIES])
    result, _, path, counts = run(source=source)
    assert result["state"] == "needs_source" and not path.exists(), result
    assert not any(counts.values())


def test_differing_existing_row_stays_open_and_no_add(run):
    result, _, path, counts = run(portal(models=[dict(GOOD[0], gpa="2.1")]))
    assert result["state"] == "refused" and not path.exists(), result
    assert counts["edit"] == 1 and counts["cancel"] == counts["add"] == counts["save"] == 0


def test_missing_completed_exact_cancel_validation_never_grants_add(run):
    result, _, path, counts = run(reply="Not the validation marker")
    assert result["state"] == "close_failed" and not path.exists(), result
    assert counts["cancel"] == 1 and counts["add"] == counts["save"] == 0


def test_replaced_old_card_during_close_never_grants_add(run):
    # Perform the replacement after the native Cancel handler closes its editor, while completion is settling.
    result, page, path, counts = run(portal(effect="setTimeout(()=>{const a=document.getElementById('tile-e0');a.replaceWith(a.cloneNode(true));window.replaced=true},50);"))
    assert page.evaluate("window.replaced")
    assert result["state"] != "saved_reopen_matched_editor_open" and not path.exists(), result
    assert counts["add"] == counts["save"] == 0


def test_existing_row_changed_after_add_refuses_save_and_retains_intent(run):
    result, page, path, counts = run(portal(add_effect="document.querySelector('#tile-e0 .apply-flow-profile-item-tile__summary-title span').textContent='Changed';window.changed=true;"))
    assert page.evaluate("window.changed") and counts["add"] == 1
    assert result["state"] == "stopped" and counts["save"] == 0 and path.exists(), result


def test_same_intent_cannot_add_a_second_time(run):
    first, _, path, _ = run()
    assert first["state"] == "saved_reopen_matched_editor_open", first
    again, _, _, counts = run(intent=path)
    assert again["state"] == "intent_exists" and not any(counts.values())


def test_add_rebound_during_pointer_dispatch_is_refused(run):
    hook = '''<script>['pointerdown','keydown'].forEach(t=>window.addEventListener(t,e=>{const b=e.target.closest('.apply-flow-profile-item-tile__new-tile');if(b){b.setAttribute('data-bind','click: removeProfileItem');window.rebound=true}},true))</script>'''
    result, page, path, counts = run(portal() + hook)
    assert page.evaluate("window.rebound") and path.exists()
    assert result["state"] == "add_refused" and counts["add"] == counts["save"] == 0, result


def test_every_existing_card_is_checked_before_a_single_append(run):
    third = dict(STUDIES[0], school="Third University", field="Physics", start="08/2016", end="05/2018", gpa="3.0")
    source = facts(studies=STUDIES + [third])
    third_model = dict(GOOD[0], school="Third University", field="Physics", gpa="3.0", latest="No")
    result, page, _, counts = run(portal(models=[GOOD[0], third_model]), source=source)
    assert result["state"] == "saved_reopen_matched_editor_open", result
    assert len(result["checked_existing"]) == 2 and counts["cancel"] == 2 and counts["edit"] == 3
    assert counts["add"] == counts["save"] == 1
    assert page.evaluate("model['tile-e0']") == GOOD[0] and page.evaluate("model['tile-e1']") == third_model


def test_existing_invalid_flag_changed_during_save_cannot_report_success(run):
    hook = """<script>document.addEventListener('click',e=>{if(e.target.closest('.save-btn')){
      document.getElementById('tile-e0').classList.add('apply-flow-profile-item-tile--invalid');window.invalidated=true;}},true)</script>"""
    result, page, path, counts = run(portal() + hook)
    assert page.evaluate("window.invalidated") and counts["save"] == 1 and path.exists()
    assert result["state"] != "saved_reopen_matched_editor_open", result
    assert result["server"] == "validation_passed"  # refusal must be preservation, not a missing toy validation


def test_nonempty_add_description_does_not_claim_existing_rows_verified(show):
    from test_oracle_record_view import only
    found = only(show(portal()))
    assert found["add"]["caption"] == "Add Education" and not found.get("empty_declared")
    assert len(found["records"]) == 1 and found["editor"] is None and not found["problems"]
    assert not ({"ready", "trusted", "verified"} & (set(found) | set(found["add"])))


@pytest.mark.parametrize("change", [
    lambda s: s.replace('click: addProfileItem', 'click: removeProfileItem', 1),
    lambda s: s.replace('<span class="button__label">Add Education</span>', '<span class="button__label">Add School</span>', 1),
    lambda s: s.replace('id="profileItemsAddButton-9"', 'id="profileItemsAddButton-9" disabled', 1),
    lambda s: s.replace('id="profileItemsAddButton-9"', 'id="profileItemsAddButton-9" form="other"', 1),
    lambda s: s.replace('<div class="profile-add-item">', '<div class="profile-add-item profile-add-item--disabled">', 1),
])
def test_nonempty_different_or_disabled_add_is_not_described(show, change):
    from test_oracle_record_view import only
    original = portal()
    html = change(original)
    assert html != original
    assert "add" not in only(show(html))


def test_normal_application_guard_still_blocks_nonempty_education(browser):  # noqa: F811
    from types import SimpleNamespace
    from jobagent.filling import oracle_records
    context = browser.new_context()
    try:
        context.route('**/*', lambda route: route.fulfill(content_type='text/html', body=portal()))
        page = context.new_page()
        page.goto(URL)
        blocked = oracle_records.unverified_sections(SimpleNamespace(frames={0: page.main_frame}))
        assert [item['entity'] for item in blocked] == ['Education']
        assert not any(page.evaluate('window.counts').values())
    finally:
        context.close()


@pytest.mark.parametrize('when', ['close', 'add'])
def test_accounting_for_old_validation_never_hides_an_unrelated_write(run, when):
    action = "window.unknownSent=true;fetch('/unrelated-write',{method:'POST'}).catch(()=>{});"
    html = portal(effect=action) if when == 'close' else portal(add_effect=action)
    result, page, path, counts = run(html)
    assert page.evaluate('window.unknownSent')
    assert any(r['path'] == '/unrelated-write' and r.get('classification') is None for r in result['requests'])
    assert result['state'] != 'saved_reopen_matched_editor_open' and counts['save'] == 0
    assert counts['add'] == (when == 'add') and path.exists() == (when == 'add')


def test_unrelated_write_during_intent_reservation_refuses_add(run, monkeypatch, tmp_path):
    # Inject through the native Add lookup after the durable intent, before the new pre-press request check.
    from playwright.sync_api import Frame
    native = Frame.evaluate_handle
    injected = False
    def evaluate(frame, expression, arg=None):
        nonlocal injected
        # Only the Add lookup made AFTER the durable intent exists (earlier lookups precede the reservation).
        if expression == A._ADD_NODE and not injected and (tmp_path / 'education-append-intent.json').exists():
            injected = True
            frame.evaluate("()=>{window.intentRace=true;fetch('/intent-race',{method:'POST'}).catch(()=>{});}")
        return native(frame, expression, arg)
    monkeypatch.setattr(Frame, 'evaluate_handle', evaluate)
    result, page, path, counts = run()
    assert injected and page.evaluate('window.intentRace') and path.exists()
    assert any(r['path'] == '/intent-race' for r in result['requests'])
    assert result['state'] == 'request_blocked' and counts['add'] == counts['save'] == 0, result
