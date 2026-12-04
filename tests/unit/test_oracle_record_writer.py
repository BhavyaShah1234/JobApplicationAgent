"""The one-record education writer against a stateful toy portal: searchable pickers, text boxes, a checkbox and pills whose values
are saved by the card's own Save and shown again on reopening. All people and records are synthetic."""
import json

import pytest

from jobagent.filling import oracle_record_controller as C
from jobagent.filling import oracle_record_writer as W
from test_oracle_record_controller import OWN_EDIT, POSTING, STUDIES, URL, browser, facts  # noqa: F401  (browser is a fixture)
from test_oracle_record_view import PILLS, block, editor, page_html, select, textbox, tile

ITEMS = "/hcmRestApi/resources/latest/recruitingCECandidateEducationItems"
CHECK = ('<div class="input-row"><input type="checkbox" class="input-row__hidden-control" id="af-checkbox-graduatedFlag-3" '
         'aria-labelledby="graduatedFlag-3-label" style="opacity:0;position:absolute"><label class="apply-flow-input-checkbox__label" '
         'for="af-checkbox-graduatedFlag-3" id="graduatedFlag-3-label">Graduated</label></div>')
EDITOR = editor(select("contentItemId", "Degree", "") + textbox("major", "Major", "") + select("educationalEstablishment", "School", "") +
                textbox("gpa", "GPA", "", False) + CHECK + PILLS)
CATALOGUE = {"contentItemId": ["MS - Master of Science", "MA - Master of Arts", "Bachelor of Technology"],
             "educationalEstablishment": ["Fixture University", "Fixture University Online", "Sample Institute"]}
GOOD = [dict(degree="MS - Master of Science", field=STUDIES[0]["field"], school=STUDIES[0]["school"], gpa="4.0", graduated=True, latest="Yes"),
        dict(degree=STUDIES[1]["degree"], field=STUDIES[1]["field"], school=STUDIES[1]["school"], gpa="3.5", graduated=True, latest="No")]
WRONG = [dict(GOOD[0], field=STUDIES[0]["field"][:22], gpa="3.1", graduated=False, latest="No"), GOOD[1]]

SCRIPT = r"""<script>
const T=__EDITOR__, CAT=__CATALOGUE__, M=__MODEL__, mode=__MODE__, ITEMS=__ITEMS__;
window.counts={edit:0,cancel:0,save:0,del:0,add:0,next:0,sent:0}; window.model=M;
document.addEventListener('submit',()=>window.counts.sent++);
const q=s=>document.querySelector(s), close=()=>document.querySelectorAll('ul.toy-list').forEach(x=>x.remove());
const send=(url,method,headers)=>fetch(url,{method:method||'POST',headers:headers||{'content-type':'application/json','upsert-mode':'true'},
  body:JSON.stringify({Major:'SECRET-VALUE'})}).catch(()=>{});
function open(input, filter){
  close(); const list=document.createElement('ul'); list.className='toy-list'; list.setAttribute('role','listbox'); list.id='list-'+input.id;
  input.setAttribute('aria-controls',list.id); input.setAttribute('aria-expanded','true');
  for(const o of CAT[input.name].filter(o=>!filter||o.toLowerCase().includes(filter.toLowerCase()))){
    if(mode==='no-option'&&input.name==='contentItemId')continue;
    const li=document.createElement('li'); li.setAttribute('role','option'); li.textContent=o;
    li.onmousedown=e=>e.preventDefault();
    li.onclick=()=>{input.value=o; input.setAttribute('aria-expanded','false'); close(); input.dispatchEvent(new Event('change',{bubbles:true}));};
    list.appendChild(li);
  }
  document.body.appendChild(list);
}
document.addEventListener('input',e=>{ if(e.target.matches('input.cx-select-input'))open(e.target,e.target.value);
  if(e.target.name==='major'&&mode==='typing-post')send('/unknown/endpoint');
  if(e.target.name==='major'&&mode==='builder-replaced'){const f=q('form-builder'); f.replaceWith(f.cloneNode(true));}
  if(e.target.name==='major'&&mode==='guard-clobbered')HTMLFormElement.prototype.submit=function(){};
  if(e.target.name==='major'&&mode==='submits-while-typing')q('form.apply-flow__content-form').requestSubmit();
  if(e.target.name==='major'&&mode==='save-rebound')q('.save-btn').setAttribute('data-bind','click: remove'); });
document.addEventListener('keydown',e=>{ if(e.key==='Escape')close(); });
document.addEventListener('click',e=>{
  if(e.target.matches('input.cx-select-input')){open(e.target,'');return;}
  const pill=e.target.closest('button[role=radio]');
  if(pill){pill.closest('ul').querySelectorAll('button').forEach(b=>b.setAttribute('aria-checked',String(b===pill)));return;}
  const b=e.target.closest('button'); if(!b)return;
  if(b.matches('.apply-flow-profile-item-tile__delete-icon'))window.counts.del++;
  if(/^add/i.test(b.textContent))window.counts.add++; if(/^next/i.test(b.textContent))window.counts.next++;
  if(b.matches('.apply-flow-profile-item-tile__edit-item-icon')){
    e.preventDefault(); window.counts.edit++; const art=b.closest('article'), holder=art.closest('.standard-apply-flow-profile-item'), m=M[art.id];
    art.classList.add('apply-flow-profile-item-tile--active'); holder.querySelector('.profile-item-list').classList.add('profile-item-list--disabled');
    holder.insertAdjacentHTML('beforeend',T);
    q('#contentItemId-1').value=m.degree; q('#major-2').value=m.field; q('#educationalEstablishment-1').value=m.school; q('#gpa-2').value=m.gpa;
    q('#af-checkbox-graduatedFlag-3').checked=m.graduated;
    document.querySelectorAll('button[role=radio]').forEach(p=>p.setAttribute('aria-checked',String(p.textContent===m.latest)));
  }
  if(b.matches('.cancel-btn,.save-btn')){
    e.preventDefault(); close(); const holder=b.closest('.standard-apply-flow-profile-item'), art=holder.querySelector('article.apply-flow-profile-item-tile--active');
    if(b.matches('.save-btn')){
      window.counts.save++;
      const J={'content-type':'application/json'};
      if(mode==='plain-create')send(ITEMS,'POST',J);
      else if(mode==='odd-upsert')send(ITEMS,'POST',{...J,'upsert-mode':'maybe'});
      else if(mode==='override')send(ITEMS,'POST',{...J,'upsert-mode':'true','x-http-method-override':'DELETE'});
      else if(mode==='post-item')send(ITEMS+'/300000012345678');
      else if(mode==='patch-item')send(ITEMS+'/300000012345678','PATCH',J);
      else if(mode.startsWith('https://'))send(mode+ITEMS);
      else if(mode!=='post-none')send(ITEMS);
      if(mode==='submits-on-save')q('form.apply-flow__content-form').requestSubmit();
      if(mode==='stays-open')return;
      M[art.id]={degree:q('#contentItemId-1').value, field:mode==='stores-other'?'Something else':q('#major-2').value,
        school:q('#educationalEstablishment-1').value, gpa:q('#gpa-2').value, graduated:q('#af-checkbox-graduatedFlag-3').checked,
        latest:[...document.querySelectorAll('button[role=radio]')].find(p=>p.getAttribute('aria-checked')==='true')?.textContent||''};
      art.querySelector('.apply-flow-profile-item-tile__summary-title span').textContent=M[art.id].field.slice(0,22);
      if(mode==='other-changes')holder.querySelector('article:not(#'+art.id+') .apply-flow-profile-item-tile__summary-title span').textContent='Changed';
    } else { window.counts.cancel++; }
    holder.querySelector('.profile-item-content').remove(); holder.querySelector('.profile-item-footer').remove();
    holder.querySelector('.profile-item-list').classList.remove('profile-item-list--disabled');
    art.classList.remove('apply-flow-profile-item-tile--active');
  }
});
</script>"""


def portal(models=WRONG, mode=""):
    tiles = "".join(tile(f"tile-e{i}", m["field"][:22], m["school"], edit=OWN_EDIT) for i, m in enumerate(models))
    script = SCRIPT
    for key, value in (("__EDITOR__", EDITOR), ("__CATALOGUE__", CATALOGUE), ("__MODEL__", {f"tile-e{i}": m for i, m in enumerate(models)}),
                       ("__MODE__", mode), ("__ITEMS__", ITEMS)):
        script = script.replace(key, json.dumps(value).replace("</", "<\\/"))
    return page_html(block(tiles, ident="block-e"), extra='<button type="button">Next</button>') + script


def record(source, school):
    return next(i for i, row in C.source_records(source, "education")[0].items() if row["school"].value == school)


@pytest.fixture
def run(browser):  # noqa: F811
    context = browser.new_context()
    page = context.new_page()

    def go(html, tile_id="tile-e0", school=STUDIES[0]["school"], source=None, answer=200, native=True, save_matching=False):
        def serve(route):
            if route.request.method == "OPTIONS":
                return route.fulfill(status=204, headers={"access-control-allow-origin": "*", "access-control-allow-headers": "*"})
            if route.request.method != "GET":
                if answer is None:
                    return None                                   # never answered
                return route.fulfill(status=answer, content_type="application/json", headers={"access-control-allow-origin": "*"},
                                     body='{"x":"SECRET-RESPONSE"}')
            route.fulfill(content_type="text/html", body=html)
        context.unroute("**/*")
        context.route("**/*", serve)
        page.goto(URL)
        source = facts() if source is None else source
        result = W.correct(page, source, posting=POSTING, tile_id=tile_id, source_record=record(source, school), timeout_s=3.0,save_matching=save_matching)
        counts = page.evaluate("window.counts")
        assert [counts[k] for k in ("del", "add", "next", "sent")] == [0, 0, 0, 0], counts
        assert counts["save"] <= 1 and counts["cancel"] == 0 == result["presses"]["cancel"]
        assert result["persistence"] == result["server_operation"] == "not_established"
        assert "ready" not in result and "trusted" not in result and "SECRET" not in json.dumps(result)
        assert page.evaluate("!window.__jobagentWriteGuard && !window.__jobagentRecordGuard")
        assert not native or page.evaluate("HTMLFormElement.prototype.submit.toString().includes('native code')")
        return result, page
    yield go
    context.close()


def test_one_record_is_corrected_saved_once_and_read_back_from_its_reopened_editor(run):
    result, page = run(portal())
    assert result["state"] == "saved_reopen_matched_editor_open", result
    assert result["presses"] == {"edit": 2, "save": 1, "cancel": 0} and result["ui_readback"] == "matched_on_reopen"
    assert result["server"] == "http_2xx" and [r["status"] for r in result["requests"]] == [200]
    assert page.evaluate("model['tile-e0']") == GOOD[0] and page.evaluate("model['tile-e1']") == GOOD[1]
    assert result["saved_tile_id"] == "tile-e0" and result["editor_left_open"]


def test_a_record_that_already_matches_is_read_and_left_open(run):
    result, page = run(portal(models=GOOD))
    assert result["state"] == "matching_editor_open" and result["presses"] == {"edit": 1, "save": 0, "cancel": 0}, result
    assert result["editor_left_open"] and page.locator(".profile-item-content").count() == 1


def test_a_missing_graduation_statement_asks_both_degrees_and_presses_nothing(run):
    source = facts(studies=[{k: v for k, v in r.items() if k != "graduated"} for r in STUDIES])
    result, _ = run(portal(), source=source)
    assert result["state"] == "needs_source" and result["presses"] == {"edit": 0, "save": 0, "cancel": 0}
    assert sorted(q["role"] for q in result["questions"]) == ["graduated", "graduated"]
    mine = next(q for q in result["questions"] if q["record"] == record(source, STUDIES[0]["school"]))
    told = W.answered(source, mine, "Yes")
    assert [q["record"] for q in W.prepare(told)["questions"]] == [r for r in W.prepare(source)["records"] if r != mine["record"]]
    result, page = run(portal(), source=told)
    assert result["state"] == "saved_reopen_matched_editor_open" and page.evaluate("model['tile-e0'].graduated") is True, result


def test_answers_stay_bound_to_their_question():
    source = facts(studies=[{k: v for k, v in r.items() if k != "graduated"} for r in STUDIES])
    spec = W.prepare(source)["questions"][0]
    for bad, said in (({**spec, "id": "elsewhere/graduated"}, "Yes"), ({**spec, "role": "gpa"}, "4.0"), (spec, "Probably"), (spec, "")):
        with pytest.raises(ValueError):
            W.answered(source, bad, said)
    with pytest.raises(ValueError):
        W.answered(W.answered(source, spec, "No"), spec, "Yes")


@pytest.mark.parametrize("tile_id,school", [("tile-e1", STUDIES[0]["school"]), ("tile-e0", STUDIES[1]["school"])])
def test_another_records_card_is_never_typed_into(run, tile_id, school):
    # Remove the other source-matching summary so this reaches the opened-editor
    # identity check instead of the earlier duplicate-summary refusal.
    models = list(WRONG)
    models[1 - int(tile_id[-1])] = dict(degree="", field="", school="", gpa="", graduated=False, latest="No")
    result, page = run(portal(models=models), tile_id=tile_id, school=school)
    assert result["state"] == "refused" and result["presses"] == {"edit": 1, "save": 0, "cancel": 0}, result
    assert page.evaluate("model") == {f"tile-e{i}": row for i, row in enumerate(models)}
    assert result["editor_left_open"]


def test_a_blank_card_identifies_nothing(run):
    blank = dict(degree="", field="", school="", gpa="", graduated=False, latest="No")
    result, _ = run(portal(models=[blank, GOOD[1]]))
    assert result["state"] == "refused" and result["presses"]["save"] == 0


@pytest.mark.parametrize("mode,answer,state,server", [
    ("", 400, "save_response_failed", "failed"),
    ("", None, "save_response_unknown", "unknown"),
    ("stays-open", 200, "save_not_accepted", "http_2xx"),
])
def test_a_failed_unanswered_or_unaccepted_save_is_never_repeated(run, mode, answer, state, server):
    result, _ = run(portal(mode=mode), answer=answer)
    assert (result["state"], result["server"]) == (state, server), result
    assert result["presses"] == {"edit": 1, "save": 1, "cancel": 0}


def test_a_closed_editor_without_any_response_claims_only_the_ui(run):
    result, _ = run(portal(mode="post-none"))
    assert result["state"] == "saved_reopen_matched_editor_open" and result["server"] == "none_observed", result


@pytest.mark.parametrize("mode,state", [("no-option", "entry_failed"), ("typing-post", "request_blocked")])
def test_nothing_is_saved_when_entry_fails_or_typing_sends_something(run, mode, state):
    result, _ = run(portal(mode=mode))
    assert result["state"] == state and result["presses"]["save"] == 0 and result["editor_left_open"], result


def test_a_save_rebound_while_typing_is_not_pressed(run):
    result, page = run(portal(mode="save-rebound"))
    assert page.evaluate("counts.save") == 0 and result["state"] != "saved_ui_verified" and result["editor_left_open"], result


@pytest.mark.parametrize("mode,state", [("other-changes", "saved_unverified"), ("stores-other", "readback_mismatch")])
def test_changed_neighbours_or_a_different_stored_value_are_reported(run, mode, state):
    result, _ = run(portal(mode=mode))
    assert result["state"] == state and result["presses"]["save"] == 1, result


@pytest.mark.parametrize("mode,state,server", [
    ("patch-item", "saved_reopen_matched_editor_open", "http_2xx"),
    ("plain-create", "save_response_unknown", "unknown"), ("odd-upsert", "save_response_unknown", "unknown"),
    ("override", "save_response_unknown", "unknown"), ("post-item", "save_response_unknown", "unknown"),
    ("https://eeho.fa.us2.oraclecloud.com", "save_response_unknown", "unknown"),
    ("https://careers.fixture.test.evil.test", "save_response_unknown", "unknown"),
])
def test_only_an_update_operation_on_the_pages_own_origin_is_recognised(run, mode, state, server):
    result, _ = run(portal(mode=mode))
    assert (result["state"], result["server"]) == (state, server), result
    assert result["presses"]["save"] == 1


@pytest.mark.parametrize("mode,saves,native", [
    ("builder-replaced", 0, True), ("guard-clobbered", 0, False), ("submits-while-typing", 0, True), ("submits-on-save", 1, True)])
def test_a_replaced_editor_a_lost_hold_or_a_submission_attempt_never_succeeds(run, mode, saves, native):
    result, page = run(portal(mode=mode), native=native)
    assert result["presses"]["save"] == saves == page.evaluate("counts.save"), result
    assert result["state"] in (("stopped", "entry_failed") if mode == "builder-replaced" else ("guard_failed",)), result
    assert result["presses"]["edit"] == 1


@pytest.mark.parametrize("extra", [
    (STUDIES[0]["field"][:22], STUDIES[0]["school"]), (STUDIES[0]["field"], ""), ("Unlisted major", STUDIES[0]["school"])])
def test_another_card_that_could_be_the_same_study_stops_before_any_press(run, extra):
    twin = dict(WRONG[0], field=extra[0], school=extra[1])
    result, _ = run(portal(models=[WRONG[0], GOOD[1], twin]))
    assert result["state"] == "ambiguous_cards" and result["presses"] == {"edit": 0, "save": 0, "cancel": 0}, result


def test_a_blank_card_or_another_school_is_no_duplicate(run):
    blank = dict(degree="", field="Unnamed Major", school="", gpa="", graduated=False, latest="No")
    result, _ = run(portal(models=[WRONG[0], GOOD[1], blank]))
    assert result["state"] == "saved_reopen_matched_editor_open", result
