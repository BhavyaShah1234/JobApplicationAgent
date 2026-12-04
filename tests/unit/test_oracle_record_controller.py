"""Audit-only record controller against a small stateful toy portal built from the captured shapes. All people and records are
synthetic; every press of every control is counted in the page."""
import json

import pytest
from playwright.sync_api import sync_playwright

from jobagent.filling import oracle_record_controller as C
from jobagent.filling.facts import compile_facts
from test_oracle_record_view import (CHECK, PILLS, block, dates, editor, page_html, picker, plain, select, textbox, tile)

POSTING = "https://careers.fixture.test/en/sites/s/job/123456"
URL = POSTING + "/apply/section/2"

STUDIES = [{"school": "Fixture University", "degree": "Master of Science", "field": "Robotics and Autonomous Systems",
            "start": "08/2024", "end": "05/2026", "gpa": "4.0", "graduated": "Yes"},
           {"school": "Sample Institute", "degree": "Bachelor of Technology", "field": "Computer Science",
            "start": "08/2020", "end": "05/2024", "gpa": "3.5", "graduated": "Yes"}]
JOBS = [{"company": "Example Lab", "title": "Researcher", "start": "01/2026", "end": "Present"},
        {"company": "Sample Works", "title": "Engineer", "start": "05/2025", "end": "08/2025"}]
SKILLS = ["Python", "Robot Operating System"]
OWN_EDIT = "click: $parent.editProfileItem.bind($parent)"


def facts(studies=STUDIES, jobs=JOBS, skills=SKILLS):
    return compile_facts({"History": [{"question": "Degrees", "answer": studies}, {"question": "Work history", "answer": jobs},
                                      {"question": "Skills", "answer": skills}]}, "")


def study_editor(row, latest):
    check = CHECK.replace('type="checkbox"', 'type="checkbox" checked') if row.get("graduated") == "Yes" else CHECK
    pills = PILLS if latest else PILLS.replace('aria-checked="true"', 'aria-checked="x"').replace(
        'aria-checked="false"', 'aria-checked="true"').replace('aria-checked="x"', 'aria-checked="false"')
    return editor(select("contentItemId", "Degree", row["degree"]) + textbox("major", "Major", row["field"]) +
                  select("educationalEstablishment", "School", row["school"]) + textbox("gpa", "GPA", row.get("gpa", ""), False) + check + pills)


def month_pair(name, label, value, required):
    month, year = value.split("/") if value else ("", "")
    return dates(name, label, required, picker("month", name, month) + picker("year", name, year))


def job_editor(row):
    current = row["end"] == "Present"
    box = ('<div class="input-row input-row--checkbox"><input type="checkbox" class="input-row__hidden-control" id="af-checkbox-currentJobFlag-7" '
           f'aria-labelledby="currentJobFlag-7-label" {"checked" if current else ""}><label class="apply-flow-input-checkbox__label" '
           'id="currentJobFlag-7-label">Current Job</label></div>')
    return editor(plain("employerName", "Employer Name", row["company"]) + plain("jobTitle", "Job Title", row["title"]) +
                  month_pair("startDate", "Start Date", row["start"], True) +
                  month_pair("endDate", "End Date", "" if current else row["end"], False) + box)


def portal(studies=STUDIES, jobs=JOBS, skills=SKILLS, mode="", extra=""):
    study_tiles = "".join(tile(f"tile-e{i}", r["field"][:22], r["school"],edit=OWN_EDIT) for i, r in enumerate(studies))
    job_tiles = "".join(tile(f"tile-x{i}", r["title"], f"{r['company']} {r['start']} - {r['end']}",edit=OWN_EDIT) for i, r in enumerate(jobs))
    skill_tiles = "".join(tile(f"tile-s{i}", s, "",edit=OWN_EDIT) for i, s in enumerate(skills))
    templates = {f"tile-e{i}": study_editor(r, i == 0) for i, r in enumerate(studies)}
    templates.update({f"tile-x{i}": job_editor(r) for i, r in enumerate(jobs)})
    blocks = (block(study_tiles, ident="block-e") + block(job_tiles, title="Experience", ident="block-x") +
              block(skill_tiles, title="Skills", ident="block-s", kind="apply-flow-block--skill"))
    script = """<script>
const T=%s, mode=%s; window.counts={edit:0,cancel:0,save:0,del:0,add:0,next:0,sent:0};
document.addEventListener('submit',()=>window.counts.sent++);
document.addEventListener('click',e=>{const b=e.target.closest('button'); if(!b)return;
 if(b.matches('.apply-flow-profile-item-tile__delete-icon'))window.counts.del++;
 if(b.matches('.save-btn'))window.counts.save++; if(/^add/i.test(b.textContent))window.counts.add++; if(/^next/i.test(b.textContent))window.counts.next++;
 const post=()=>fetch('/hcm/rest/profileItems/300000012345678?q=SECRET-QUERY',{method:'POST',headers:{'content-type':'application/json'},
   body:JSON.stringify({recordId:'SECRET-VALUE',action:'SECRET-VALUE'})});
 if(b.matches('.apply-flow-profile-item-tile__edit-item-icon')){
   if(mode!=='raw')e.preventDefault(); window.counts.edit++;
   let art=b.closest('article'); const holder=art.closest('.standard-apply-flow-profile-item');
   if(mode==='wrong')art=[...holder.querySelectorAll('article')].find(a=>a!==art);
   art.classList.add('apply-flow-profile-item-tile--active'); holder.querySelector('.profile-item-list').classList.add('profile-item-list--disabled');
   holder.insertAdjacentHTML('beforeend',T[art.id]);
   if(mode==='post-edit')post();
   if(mode==='replace'){const list=holder.querySelector('.profile-item-list'); list.innerHTML=list.innerHTML;}
   if(mode==='dialog')document.body.insertAdjacentHTML('beforeend','<div role="dialog" style="width:90px;height:90px">x</div>');
 }
 if(b.matches('.cancel-btn')){e.preventDefault(); window.counts.cancel++;
   if(mode==='post-cancel-stuck'){post(); return;}
   const holder=b.closest('.standard-apply-flow-profile-item');
   holder.querySelector('.profile-item-content').remove(); holder.querySelector('.profile-item-footer').remove();
   holder.querySelector('.profile-item-list').classList.remove('profile-item-list--disabled');
   holder.querySelectorAll('article').forEach(a=>a.classList.remove('apply-flow-profile-item-tile--active'));
   if(mode==='cancel-mutates')holder.querySelector('.apply-flow-profile-item-tile__summary-title span').textContent='Changed';
   if(mode==='post-cancel')post();
 }
},false);
</script>""" % (json.dumps(templates), json.dumps(mode))
    return page_html(blocks, extra='<button type="button">Next</button>' + extra) + script


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        instance = pw.chromium.launch(channel="chrome", headless=True)
        yield instance
        instance.close()


@pytest.fixture
def run(browser):
    context = browser.new_context()
    page = context.new_page()
    posted = []

    def go(html, source=None, posting=POSTING, url=URL, **kw):
        context.unroute("**/*")

        def serve(route):
            if route.request.method != "GET":
                posted.append(route.request.url)
                return route.fulfill(status=200, body="{}")
            route.fulfill(content_type="text/html", body=html)
        context.route("**/*", serve)
        page.goto(url)
        result = C.audit(page, facts() if source is None else source, posting=posting, timeout_s=3.0, **kw)
        counts = page.evaluate("window.counts")
        assert [counts[k] for k in ("save", "del", "add", "next", "sent")] == [0, 0, 0, 0, 0], counts
        if result['stopped'].startswith('the owned action was refused at dispatch:'):
            # A guarded dispatch attempt must not reach the portal's handler.
            assert not result['trusted']
            assert all(0 <= result['presses'][k] - counts[k] <= 1 for k in ('edit', 'cancel'))
        else:
            assert counts["edit"] == result["presses"]["edit"] and counts["cancel"] == result["presses"]["cancel"], (counts, result["presses"])
        assert page.evaluate("!window.__jobagentRecordGuard && HTMLFormElement.prototype.submit.toString().includes('native code')")
        return result, page
    yield go
    context.close()


def differences(result):
    return sorted((r["tile_id"], d["role"]) for r in result["records"] for d in r["differences"])


def test_matching_records_are_read_by_their_own_edit_and_cancel(run):
    result, page = run(portal())
    assert result["trusted"], (result["stopped"], result["blockers"], result["unknown"], differences(result),
                               [r["unknown"] for r in result["records"]])
    assert result["presses"] == {"edit": 4, "cancel": 4} and not result["editor_left_open"] and result["requests"] == []
    assert [(r["tile_id"], r["source_record"].split("/")[-3:]) for r in result["records"]] == [
        ("tile-e0", ["Degrees", "answer", "0"]), ("tile-e1", ["Degrees", "answer", "1"]),
        ("tile-x0", ["Work history", "answer", "0"]), ("tile-x1", ["Work history", "answer", "1"])]
    first = result["records"][0]
    assert first["readback"]["field"] == STUDIES[0]["field"] and len(first["readback_sha256"]) == 64 and first["source_fact_ids"]
    assert "start" in first["not_shown"] and "end" in first["not_shown"]                  # this form has no study dates
    assert result["records"][2]["readback"] == {"company": "Example Lab", "title": "Researcher", "start": "01/2026", "end": "", "current": "checked"}
    assert result["skills"]["not_in_source"] == [] and page.url == URL


def change(rows, index, **values):
    return [{**r, **values} if i == index else r for i, r in enumerate(rows)]


def test_a_saved_value_that_differs_is_named_even_when_the_card_looks_the_same(run):
    saved = change(STUDIES, 0, field="Robotics and Autonomous")                       # the card text is truncated the same way
    result, _ = run(portal(studies=saved))
    assert not result["trusted"] and differences(result) == [("tile-e0", "field")], result["blockers"]


@pytest.mark.parametrize("saved,expected", [
    (change(JOBS, 1, end="09/2025"), [("tile-x1", "end")]),
    (change(JOBS, 1, end="Present"), [("tile-x1", "current"), ("tile-x1", "end")]),
    (change(JOBS, 0, end="03/2026"), [("tile-x0", "current"), ("tile-x0", "end")]),
])
def test_full_months_years_and_the_current_flag_are_checked(run, saved, expected):
    result, _ = run(portal(jobs=saved))
    found = differences(result)
    assert not result["trusted"] and set(found) <= set(expected) | {(expected[0][0], "end"), (expected[0][0], "current")} and found, found


def test_a_wrong_start_month_leaves_the_record_unmatched_and_its_source_unsaved(run):
    result, _ = run(portal(jobs=change(JOBS, 1, start="06/2025")))
    assert not result["trusted"] and result["records"][3]["source_record"] is None
    assert result["records"][3]["candidates"] and len(result["unmatched_sources"]) == 1


def test_a_blank_extra_card_and_a_repeated_card_block(run):
    blank = {"school": "", "degree": "", "field": "", "gpa": ""}
    result, _ = run(portal(studies=STUDIES + [blank]))
    assert not result["trusted"] and any("matches no source record" in b for b in result["blockers"]), result["blockers"]
    result, _ = run(portal(jobs=JOBS + [JOBS[1]]))
    assert any("is saved 2 times" in b for b in result["blockers"]), result["blockers"]


def test_source_records_that_cannot_be_told_apart_are_never_guessed(run):
    result, _ = run(portal(), source=facts(jobs=JOBS + [JOBS[1]]))
    assert any("fits several source records" in b for b in result["blockers"]), result["blockers"]


@pytest.mark.parametrize("source,said", [
    (facts(studies=[{k: v for k, v in r.items() if k != "graduated"} for r in STUDIES]), "completed is not an explicit owner statement"),
    (facts(studies=[{k: v for k, v in r.items() if k != "end"} if i == 1 else r for i, r in enumerate(STUDIES)]), "most recent is not settled"),
    (facts(studies=change(STUDIES, 1, end="05/2026")), "most recent is not settled"),
])
def test_completion_and_recency_are_never_inferred_loosely(run, source, said):
    result, _ = run(portal(), source=source)
    assert not result["trusted"] and any(said in u for r in result["records"] for u in r["unknown"]), [r["unknown"] for r in result["records"]]


def test_skills_are_compared_as_whole_names_and_a_missing_list_is_unknown(run):
    result, _ = run(portal(skills=SKILLS + ["Python Programming"]))
    assert result["skills"]["not_in_source"] == ["Python Programming"] and not result["trusted"]
    result, _ = run(portal(), source=facts(skills=[]))
    assert not result["trusted"]


def test_a_resume_record_that_repeats_an_owner_record_is_one_record(run):
    from dataclasses import replace
    base = facts()
    copies = [replace(f, id=f.id.replace("applicant/History/Work history", "resume/Experience"), authority="resume",
                      source="resume") for f in base if "/Work history/answer/" in f.id and not f.record]
    result, _ = run(portal(), source=base + copies)
    assert result["trusted"], (result["blockers"], result["unknown"])
    assert all(r["source_also"] for r in result["records"] if r["entity"] == "Experience")


def test_another_records_editor_is_cancelled_and_the_audit_stops(run):
    result, page = run(portal(mode="wrong"))
    assert "another record's editor" in result["stopped"] and result["presses"] == {"edit": 1, "cancel": 1}
    assert not result["trusted"] and not result["editor_left_open"] and result["records"] == []


def test_a_cancel_that_changes_the_cards_stops(run):
    result, _ = run(portal(mode="cancel-mutates"))
    assert "did not leave the saved cards" in result["stopped"] and result["presses"] == {"edit": 1, "cancel": 1} and not result["trusted"]


@pytest.mark.parametrize("mode,phase,cancels,left_open", [("post-edit", "edit", 0, True), ("post-cancel", "cancel", 1, False),
                                                          ("post-cancel-stuck", "cancel", 1, True)])
def test_the_first_non_read_request_stops_all_further_presses_and_is_described_without_values(run, mode, phase, cancels, left_open):
    result, page = run(portal(mode=mode))
    assert not result["trusted"] and result["presses"] == {"edit": 1, "cancel": cancels}, (result["presses"], result["stopped"])
    assert result["editor_left_open"] is left_open and page.locator(".profile-item-content").count() == int(left_open)
    assert result["requests"] == [{"phase": phase, "method": "POST", "resource": "fetch", "origin": "https://careers.fixture.test",
                                   "path": "/hcm/rest/profileItems/{id}", "body_keys": ["action", "recordId"]}]
    assert result["responses"] == [{"request_index": 0, "status": 200}]
    assert any("not classified" in b for b in result["blockers"]) and result["stopped"]
    if mode != "post-cancel-stuck":
        assert [r["tile_id"] for r in result["records"]] == ["tile-e0"]                      # what was already shown is kept
    assert "SECRET" not in json.dumps(result)


@pytest.mark.parametrize("url,path", [
    ("https://x.test/hcmRestApi/resources/latest/recruitingCECandidateEducationItems?q=SECRET",
     "/hcmRestApi/resources/latest/recruitingCECandidateEducationItems"),
    ("https://x.test/hcmRestApi/resources/11.13.18.05/recruitingCECandidateExperienceItems/300000012345678",
     "/hcmRestApi/resources/11.13.18.05/recruitingCECandidateExperienceItems/{id}"),
    ("https://x.test/hcmRestApi/resources/latest/recruitingCECandidateEducationItems/00020000000EACED0005770800000001",
     "/hcmRestApi/resources/latest/recruitingCECandidateEducationItems/{id}"),
    ("https://x.test/other/resources/latest/recruitingCECandidateEducationItems", "/other/resources/latest/{id}"),
    ("https://x.test/hcmRestApi/resources/latest/x/recruitingCECandidateEducationItems", "/hcmRestApi/resources/latest/x/{id}"),
    ("https://x.test/hcmRestApi/resources/latest/recruitingCECandidate123456EducationItems", "/hcmRestApi/resources/latest/{id}"),
])
def test_only_a_public_resource_name_in_its_own_position_stays_readable(url, path):
    assert C._shape(url) == {"origin": "https://x.test", "path": path}


def test_up_to_eighty_body_key_names_are_kept_and_never_a_value():
    from types import SimpleNamespace
    body = {f"Key{i:03d}": "SECRET-VALUE" for i in range(100)}
    names = C._body_keys(SimpleNamespace(post_data=json.dumps(body), headers={"content-type": "application/json"}))
    assert names == [f"Key{i:03d}" for i in range(80)]


def test_a_submission_the_press_would_cause_is_cancelled_and_reported(run):
    result, _ = run(portal(mode="raw"))
    assert any("edit: submit event" == a for a in result["submit_attempts"]) and not result["trusted"]
    assert result["presses"] == {"edit": 4, "cancel": 4}


@pytest.mark.parametrize("mode,said", [("replace", "was replaced"), ("dialog", "dialog is open")])
def test_replaced_cards_or_a_dialog_stop_with_the_editor_reported_open(run, mode, said):
    result, _ = run(portal(mode=mode))
    assert said in result["stopped"] and result["presses"]["edit"] == 1 and not result["trusted"], result["stopped"]


@pytest.mark.parametrize("change_,said", [
    ({"posting": "https://careers.fixture.test/en/sites/s/job/999999"}, "not an application route"),
    ({"html": portal(extra='<div role="dialog" style="width:90px;height:90px">x</div>')}, "dialog"),
    ({"html": page_html(block(tile("tile-e0", state="apply-flow-profile-item-tile--active"), editor()))}, "already open"),
    ({"html": page_html('<li></li>', component="", extra="<h1>Application questions</h1>" + "".join(
        f'<label>Question {i} <input name="q{i}"></label>' for i in range(6)))}, "no recognised record page"),
])
def test_unsuitable_pages_press_nothing(run, change_, said):
    html = change_.pop("html", portal())
    if "window.counts" not in html:
        html += "<script>window.counts={edit:0,cancel:0,save:0,del:0,add:0,next:0,sent:0}</script>"
    result, _ = run(html, **change_)
    assert said in result["stopped"] and result["presses"] == {"edit": 0, "cancel": 0} and not result["trusted"], result["stopped"]


def test_licences_with_entries_block_without_being_opened(run):
    licences = block(tile("tile-l0", "Some licence", ""), title="Licenses and Certificates", ident="block-l")
    result, _ = run(portal().replace('</ul>', licences + '</ul>', 1))
    assert any("cannot be audited" in b for b in result["blockers"]) and result["presses"] == {"edit": 4, "cancel": 4}


TAILORED = r"""\section{Experience}
\resumeSubheading{Researcher}{Jan 2026 - Present}{Example Lab}{Anywhere}
\resumeItem{Synthetic duty}
\resumeSubheading{Engineer}{May 2025 - Aug 2025}{Sample Works}{Anywhere}
\resumeItem{Synthetic duty}
\section{Technical Skills}
\textbf{Languages}{: Python, Robot Operating System}
\end{document}
"""


def test_experience_and_skills_from_the_tailored_resume_audit_through_the_real_adapter(run):
    from jobagent.tools import applicant
    data = applicant.with_resume({"History": [{"question": "Degrees", "answer": STUDIES}, {"question": "Work history", "answer": []},
                                              {"question": "Skills", "answer": []}]}, applicant.resume_experience(TAILORED))
    source = compile_facts(data, "")
    assert {f.authority for f in source if "/Work history/answer/" in f.id} == {"resume"}
    result, _ = run(portal(), source=source)
    assert result["trusted"], (result["stopped"], result["blockers"], result["unknown"], differences(result),
                               [r["unknown"] for r in result["records"]])
    assert result["skills"]["source_known"] and result["skills"]["not_in_source"] == []


def test_required_skills_cannot_be_trusted_when_the_list_is_empty(run):
    result,_=run(portal(skills=[]))
    assert not result['trusted'] and result['blockers'],result


def test_an_empty_graduation_placeholder_is_not_an_owner_no(run):
    rows=change(STUDIES,0,graduated='')
    result,_=run(portal(studies=rows),source=facts(studies=rows))
    assert not result['trusted'] and any(r['unknown'] for r in result['records']),result


def test_an_optional_blank_gpa_source_can_remain_blank(run):
    rows=change(STUDIES,0,gpa='')
    result,_=run(portal(studies=rows),source=facts(studies=rows))
    assert result['trusted'],result


def test_a_current_flag_that_contradicts_the_source_end_is_not_ignored(run):
    result,_=run(portal(),source=facts(jobs=change(JOBS,0,current=False)))
    assert not result['trusted'],result


def test_an_unowned_gpa_fact_cannot_be_used_as_an_owner_record_component(run):
    from dataclasses import replace
    source=[replace(f,authority='jd') if '/Degrees/answer/0/gpa' in f.id else f for f in facts()]
    result,_=run(portal(),source=source)
    assert not result['trusted'],result


def test_a_required_degree_left_empty_is_not_an_audited_complete_record(run):
    rows=change(STUDIES,0,degree='')
    source=[{k:v for k,v in r.items() if k!='degree'} if i==0 else r for i,r in enumerate(STUDIES)]
    result,_=run(portal(studies=rows),source=facts(studies=source))
    assert not result['trusted'],result


def test_an_action_rebound_to_save_after_mapping_is_never_pressed(run,monkeypatch):
    node=C._Audit.node;changed=False
    def swapped(self,block_id,tile_id,kind):
        nonlocal changed
        found=node(self,block_id,tile_id,kind)
        if kind=='edit' and not changed:
            changed=True
            found.evaluate("e=>{e.setAttribute('data-bind','click: save, disable: isValidationInProgress');e.classList.add('save-btn')}")
        return found
    monkeypatch.setattr(C._Audit,'node',swapped)
    result,page=run(portal())
    assert not result['trusted'] and page.evaluate('counts.edit===0 && counts.save===0')


def test_an_editor_replaced_between_reading_and_cancel_is_left_untouched(run,monkeypatch):
    node=C._Audit.node;changed=False
    def replaced(self,block_id,tile_id,kind):
        nonlocal changed
        found=node(self,block_id,tile_id,kind)
        if kind=='cancel' and not changed:
            changed=True
            self.frame.evaluate("()=>{const b=document.querySelector('form-builder');b.replaceWith(b.cloneNode(true))}")
        return found
    monkeypatch.setattr(C._Audit,'node',replaced)
    result,page=run(portal())
    assert not result['trusted'] and page.evaluate('counts.cancel===0'),result


def test_a_missing_guard_is_reported_and_native_submit_methods_are_restored(run):
    script='''<script>document.addEventListener('click',e=>{
      if(e.target.closest('.apply-flow-profile-item-tile__edit-item-icon'))delete window.__jobagentRecordGuard;
    })</script>'''
    result,_=run(portal()+script)
    assert not result['trusted'] and result['submit_attempts'],result


def test_a_different_postings_iframe_is_never_inspected_or_cancelled(browser):
    context=browser.new_context();page=context.new_page()
    other=POSTING.replace('123456','654321')+'/apply/section/2'
    def route(r):
        body=portal() if r.request.url==other else ('<h1>Application for the requested posting</h1>'
            '<p>This application embeds its candidate profile below.</p><iframe style="width:900px;height:700px" src="'+other+'"></iframe>')
        r.fulfill(content_type='text/html',body=body)
    context.route('**/*',route);page.goto(URL)
    iframe=page.frame(url=other);assert iframe is not None
    iframe.locator('.profile-item-list').first.wait_for()
    result=C.audit(page,facts(),posting=POSTING,timeout_s=1)
    assert not result['trusted'] and iframe.evaluate('counts.edit===0 && counts.cancel===0 && counts.save===0'),result
    context.close()


def test_a_degree_display_wrapper_can_bind_while_the_truncated_major_remains_a_difference(run):
    saved=change(STUDIES,0,degree='MS - Master of Science',field='Robotics and Autonomous')
    result,_=run(portal(studies=saved))
    assert result['records'][0]['source_record'] is not None,result
    assert differences(result)==[('tile-e0','field')] and not result['trusted'],result


@pytest.mark.parametrize('shown,source,wanted',[
 ('MS - Master of Science','Master of Science',True),
 ('M.Sc. - Master of Science','Master of Science',True),
 ('BTech - Bachelor of Technology','Bachelor of Technology',True),
 ('MS - Bachelor of Science','Bachelor of Science',False),
 ('MS - Master of Arts','Master of Arts',False),
 ('BS - Master of Science','Master of Science',False),
 ('MS - Master of Science in X','Master of Science',False),
])
def test_a_degree_wrapper_never_changes_the_award_or_matches_a_partial_name(shown,source,wanted):
    from jobagent.filling.facts import Fact
    assert C._degree_same(shown,Fact('owner.degree',['Degree'],source,'owner')) is wanted


def test_an_edit_rebound_during_pointer_dispatch_never_reaches_the_portal_handler(run):
    script='''<script>document.addEventListener('pointerdown', e=>{
      const b=e.target.closest('.apply-flow-profile-item-tile__edit-item-icon');
      if(b){b.setAttribute('data-bind','click: save, disable: isValidationInProgress');b.classList.add('save-btn');}
    });</script>'''
    result,page=run(portal()+script)
    assert not result['trusted'] and 'refused at dispatch' in result['stopped'],result
    assert page.evaluate('counts.edit===0 && counts.save===0 && counts.cancel===0')


def test_an_editor_changed_during_cancel_dispatch_is_not_discarded(run):
    script='''<script>document.addEventListener('pointerdown', e=>{
      if(e.target.closest('.cancel-btn'))document.querySelector('form-builder input').value='Uncommitted change';
    });</script>'''
    result,page=run(portal()+script)
    assert not result['trusted'] and result['editor_left_open'],result
    assert 'refused at dispatch' in result['stopped'] and page.evaluate('counts.cancel===0'),result


@pytest.mark.parametrize('source',['2026','2026-13','01/2026 - 02/2026'])
def test_a_source_without_one_valid_month_never_becomes_an_exact_month(source):
    assert C._month(source) is None


def test_an_extra_action_binding_is_not_accepted_as_an_edit(run):
    script='''<script>const b=document.querySelector('.apply-flow-profile-item-tile__edit-item-icon');
      b.setAttribute('data-bind',b.getAttribute('data-bind')+', click: save');b.classList.add('save-btn');</script>'''
    result,page=run(portal()+script)
    assert not result['trusted'] and page.evaluate('counts.edit===0 && counts.save===0'),result


def test_the_captured_edit_label_binding_does_not_change_the_action(run):
    label=", i18nAttr: {'title': 'candidate-self-service.communication-channel.edit', 'aria-label' : {key: 'candidate-self-service.communication-channel.edit'}}"
    script='<script>document.querySelectorAll(".apply-flow-profile-item-tile__edit-item-icon").forEach(b=>b.setAttribute("data-bind",b.getAttribute("data-bind")+'+json.dumps(label)+'));</script>'
    result,_=run(portal()+script)
    assert result['trusted'],result


@pytest.mark.parametrize('title,kind',[('Education','apply-flow-block--skill'),
                                     ('Experience','apply-flow-block--skill'),
                                     ('Skills','apply-flow-block--tile-profile-items')])
def test_an_empty_optional_section_with_an_unexpected_widget_shape_is_not_trusted(run,title,kind):
    html=portal(studies=[],jobs=[],skills=[])
    start=html.index('<li ');end=html.index('</ul>')
    # Preserve the toy portal's independent click counters, replacing only its
    # record blocks with one optional empty block of the wrong component kind.
    html=html[:start]+block('',title=title,kind=kind).replace('apply-flow-block__title--required','')+html[end:]
    result,page=run(html,source=facts(studies=[],jobs=[],skills=[]))
    assert not result['trusted'] and any('shape' in b for b in result['blockers']),result
    assert page.evaluate('counts.edit===0 && counts.cancel===0')


@pytest.mark.parametrize('css',['.profile-item-list--disabled {display:none}',
                                '.profile-item-list--disabled {visibility:hidden}'])
def test_the_original_visible_record_remains_bound_when_the_site_hides_its_card_during_edit(run,css):
    result,page=run(portal()+'<style>'+css+'</style>')
    assert result['trusted'] and len(result['records'])==4,result
    assert page.evaluate('counts.edit===4 && counts.cancel===4')


def test_a_new_hidden_active_card_cannot_replace_the_original_record_binding(run):
    script='''<script>document.addEventListener('click',e=>{
      if(e.target.closest('.apply-flow-profile-item-tile__edit-item-icon')){
        const original=document.querySelector('.apply-flow-profile-item-tile--active');
        const unknown=original.cloneNode(true);unknown.id='unseen-card';unknown.style.display='none';
        original.classList.remove('apply-flow-profile-item-tile--active');original.parentElement.append(unknown);
      }
    });</script>'''
    result,page=run(portal()+script)
    assert not result['trusted'] and result['editor_left_open'],result
    assert page.evaluate('counts.edit===1 && counts.cancel===0')
