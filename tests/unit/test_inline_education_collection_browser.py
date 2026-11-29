"""Inline single-editor Education collection (replica of the captured Workable structure).

Captured semantics (outputs/verification/project-status-20261129/claude-reruns/workable-education-*/ and
workable-month-*): a BUTTON type=button aria-label="Add Education" showing "+ Add" beside P#education_label
"Education (Optional)" inside the Profile section. One Add opens ONE editor (School required, Field of study, Degree,
Start/End date text inputs advertising MM/YYYY inside a react-datepicker wrapper) with type=button Update/Cancel. Update
collapses it into an owned UL>LI card of DL/DT/DD (School, Field of study, Degree, Period "August 2024 - May 2026(almost
2 years)") with Edit/Delete <school> actions. A direct fill of MM/YYYY is cleared; the same value typed key by key stays.
"""
import pytest

from jobagent.filling.facts import compile_facts
from jobagent.filling.inline_collections import InlineCollections, compare, source_records
from jobagent.filling.planned import PlannedFiller, read_view
from jobagent.tools import forms
from test_filling_strategy import world  # noqa: F401  (real Chrome fixture)

DEGREES = [
    {'school': ['Desert State University - Main', 'Desert State University'], 'degree': ['Master of Science', 'MS'],
     'field': ['Applied Robotics and Learning', 'Robotics'], 'start': 'August 2024', 'end': 'May 2026', 'gpa': '4.0',
     'instructions': 'Choose the closest field.'},
    {'school': ['Coastal Institute of Technology'], 'degree': ['Bachelor of Technology', 'B.Tech'],
     'field': ['Computer Science and Engineering'], 'start': 'July 2019', 'end': 'April 2023', 'gpa': '4.0'},
]


def applicant(degrees=DEGREES):
    return {'Contact': [{'question': 'Legal name', 'answer': {'first': 'Casey', 'last': 'Morgan'}}],
            'Education': [{'question': 'Degrees', 'answer': [dict(d) for d in degrees],
                           'instructions': 'One education entry per degree.'}]}


PAGE = r'''<meta charset=utf-8><title>Apply</title>
<form id=app onsubmit="window.sent=true;return false">
 <section><h2 id=s0>Personal information</h2>
  <label id=fn_l for=firstname>First name</label><input id=firstname aria-labelledby=fn_l required></section>
 <section><h2 id=s1>Profile</h2>
  <div class=collection>
   <div class=head><p id=education_label>Education&nbsp;<small>(Optional)</small></p>
    <button aria-label="Add Education" id=add type=button>+ Add</button></div>
   <ul id=cards>__CARDS__</ul>
  </div>
  <div><label id=dist_l for=distractor>School</label><input id=distractor aria-labelledby=dist_l></div>
 </section>
 <p>Desert State University - Main was mentioned elsewhere on this page.</p>
 <button type=button id=elsewhere onclick="window.wrongUpdate=true">Update</button>
 <button type=submit>Submit application</button>
</form>
<script>
window.MODE='__MODE__';window.sent=false;window.adds=0;window.updates=0;window.removed=false;window.wrongUpdate=false;
const months=['January','February','March','April','May','June','July','August','September','October','November','December'];
const words=v=>{const m=v.match(/^(\d\d)\/(\d{4})$/);return m?months[+m[1]-1]+' '+m[2]:''};
const mask=i=>{
  // Masked month picker: a value inserted at once is discarded; typed keys are kept.
  i.addEventListener('input',ev=>{if(window.MODE==='rejectkeys'||(ev.data&&ev.data.length>1))i.value='';});
  i.addEventListener('blur',()=>{if(i.value&&!/^(0[1-9]|1[0-2])\/\d{4}$/.test(i.value))i.value='';});
};
const field=(id,label,optional,required,date)=>`<div><label for=${id}>${required?'<span>*</span>':''}<span id=${id}_label>${label}</span></label>`+
  (optional?' <small>(Optional)</small>':'')+(date?`<div class=react-datepicker-wrapper><div class=react-datepicker__input-container>`+
  `<input type=text id=${id} name=${id} aria-labelledby=${id}_label placeholder=MM/YYYY></div></div>`:
  `<input type=text id=${id} name=${id} aria-labelledby=${id}_label${required?' required':''}>`)+`</div>`;
function openEditor(){
  window.adds++;
  if(window.MODE==='noeditor')return;
  // As captured natively: the OPEN editor is another LI of the same UL as the saved summaries.
  const box=document.createElement('li');box.className='editor';
  box.innerHTML=field('school','School',false,true)+field('field_of_study','Field of study',true)+field('degree','Degree',true)+
    field('start_date','Start date',true,false,true)+field('end_date','End date',true,false,true)+
    (window.MODE==='submitupdate'?'<button id=update>Update</button>':'<button type=button id=update>Update</button>')+
    (window.MODE==='twoupdates'?'<button type=button>Update</button>':'')+
    '<button type=button id=cancel>Cancel</button><p id=err></p>'+
    '<ul class=suggestions><li>Desert State University - Main</li><li>Coastal Institute of Technology</li></ul>';
  document.getElementById('cards').appendChild(box);
  // As captured: Add is disabled while its single editor is open, and re-enabled (a moment later) after it closes.
  const add=document.getElementById('add');add.disabled=true;
  const reenable=()=>setTimeout(()=>{add.disabled=false;},250);
  box.querySelectorAll('[placeholder="MM/YYYY"]').forEach(mask);
  if(window.MODE==='prefilldegree')box.querySelector('#degree').value='Associate of Arts';   // a portal-supplied value
  box.querySelector('#update').addEventListener('click',ev=>{
    window.updates++;
    if(window.MODE==='stuck')return;
    const v=id=>box.querySelector('#'+id).value;
    if(!v('school')){box.querySelector('#err').textContent='School is required';return;}
    let degree=v('degree');
    if(window.MODE==='mismatch'&&window.updates===2)degree='Bachelor of Arts';
    const part=(l,x)=>x?`<dl><dt>${l}</dt><dd class=v><span>${x}</span></dd></dl>`:'';
    const li=document.createElement('li');
    li.innerHTML='<div>'+part('School',v('school'))+part('Field of study',v('field_of_study'))+part('Degree',degree)+
      (v('start_date')&&v('end_date')?part('Period',words(v('start_date'))+' - '+words(v('end_date'))+'(almost 2 years)'):'')+
      `<div><div><a role=button aria-label="Edit ${v('school')}" onclick="window.edited=true"></a>`+
      `<a role=button aria-label="Delete ${v('school')}" onclick="window.removed=true"></a></div></div></div>`;
    const cards=document.getElementById('cards');
    box.remove();
    window.MODE==='prepend'?cards.prepend(li):cards.appendChild(li);
    reenable();
  });
  box.querySelector('#cancel').onclick=()=>{box.remove();reenable();};
}
document.getElementById('add').onclick=openEditor;
if(window.MODE==='open')openEditor();
</script>'''

CARD = ('<li><div><dl><dt>School</dt><dd><span>{school}</span></dd></dl><dl><dt>Field of study</dt><dd><span>{field}</span>'
        '</dd></dl><dl><dt>Degree</dt><dd><span>{degree}</span></dd></dl>{period}<div><div>'
        '<a role=button aria-label="Edit {school}" onclick="window.edited=true"></a>'
        '<a role=button aria-label="Delete {school}" onclick="window.removed=true"></a></div></div></div></li>')


def card(school, field, degree, period=''):
    return CARD.format(school=school, field=field, degree=degree,
                       period=f'<dl><dt>Period</dt><dd><span>{period}</span></dd></dl>' if period else '')


def open_page(world, mode='ok', cards=''):
    world.setup(PAGE.replace('__MODE__', mode).replace('__CARDS__', cards))
    world.page.goto('https://fixture.test/apply')


def run(world, degrees=DEGREES, rounds=12):
    facts = compile_facts(applicant(degrees), '', '2026-11-29')
    filler = PlannedFiller(facts, lambda questions: {})
    result = filler.fill(world.page, max_rounds=rounds, advance_pages=False)
    return filler, result


def saved_cards(world):
    # Only actual saved summaries: the open editor LI (controls, suggestion LIs) is never a saved degree.
    return world.page.evaluate('''()=>[...document.querySelectorAll('#cards > li')].filter(li=>li.querySelector('dl') &&
        !li.querySelector('input,select,textarea')).map(li=>
        Object.fromEntries([...li.querySelectorAll('dl')].map(d=>[d.querySelector('dt').innerText,d.querySelector('dd').innerText])))''')


def untouched(world):
    state = world.page.evaluate('({sent:window.sent,removed:window.removed,edited:!!window.edited,wrong:window.wrongUpdate,'
                                'distractor:document.getElementById("distractor").value})')
    assert state == {'sent': False, 'removed': False, 'edited': False, 'wrong': False, 'distractor': ''}


def test_reader_exposes_the_owned_collection_without_a_generic_add_and_month_fields_without_a_day_calendar(world):
    open_page(world)
    view = forms.read_page(world.page)
    assert view.adds == []                      # never the directly repeated row queue
    [c] = view.collections
    assert (c['key'], c['entity'], c['optional'], c['editor_open'], c['cards']) == (
        'collection:education:education_label', 'education', True, False, [])
    world.page.click('#add')
    view = read_view(world.page)
    [c] = view.collections
    drafts = [f for f in view.fields if f.collection]
    assert [f.label for f in drafts] == ['School', 'Field of study', 'Degree', 'Start date', 'End date']
    # Not opened by the controller: unbound, so no Education N fact can reach these controls.
    assert {f.section for f in drafts} == {'Education (unbound inline editor)'}
    assert InlineCollections.excluded(drafts[0])
    dates = [f for f in drafts if f.label.endswith('date')]
    assert [(f.calendar, f.format) for f in dates] == [(False, 'MM/YYYY')] * 2
    assert (c['update_count'], c['update_submits'], c['cancel_count'], c['unread_editor_controls']) == (1, False, 1, 0)
    assert c['add_enabled'] is False and c['editor_open']     # retained while Add is disabled
    assert next(f for f in view.fields if f.label == 'School' and not f.collection).section == 'Profile'


def test_full_day_picker_keeps_its_calendar_contract(world):
    world.setup('<div class=react-datepicker-wrapper><label for=d>Available from</label>'
                '<input id=d type=text placeholder=MM/DD/YYYY></div>')
    world.page.goto('https://fixture.test/apply')
    [f] = forms.read_page(world.page).fields
    assert (f.calendar, f.format) == (True, 'YYYY-MM-DD')


def test_workday_style_add_with_entity_name_stays_a_repeated_row_add(world):
    world.setup('<h2>Education</h2><div><button type=button aria-label="Add Education">Add</button></div>')
    world.page.goto('https://fixture.test/apply')
    view = forms.read_page(world.page)
    assert [a['text'] for a in view.adds] == ['Add'] and view.collections == []


def test_masked_month_year_keeps_only_the_same_value_typed_by_keys(world):
    open_page(world, 'open')
    world.page.fill('#start_date', '08/2024')
    assert world.page.input_value('#start_date') == ''          # the fixture reproduces the captured clearing
    view = read_view(world.page)
    f = next(x for x in view.fields if x.label == 'Start date')
    assert forms.fill_field(world.page, view, f, '08/2024', {}) == '08/2024'
    assert world.page.input_value('#start_date') == '08/2024'
    assert forms.month_year_mask('MM/YYYY', '08/2024') and not forms.month_year_mask('MM/YYYY', '2024-08-01')
    assert not forms.month_year_mask('MM/DD/YYYY', '08/01/2024')


def test_two_distinct_degrees_are_added_saved_and_verified_one_at_a_time(world):
    open_page(world)
    filler, result = run(world)
    assert result['state'] == 'page_complete', result['blockers']
    assert saved_cards(world) == [
        {'School': 'Desert State University - Main', 'Field of study': 'Applied Robotics and Learning',
         'Degree': 'Master of Science', 'Period': 'August 2024 - May 2026(almost 2 years)'},
        {'School': 'Coastal Institute of Technology', 'Field of study': 'Computer Science and Engineering',
         'Degree': 'Bachelor of Technology', 'Period': 'July 2019 - April 2023(almost 2 years)'}]
    assert world.page.evaluate('[window.adds,window.updates]') == [2, 2]
    untouched(world)
    events = [e for e in result['events'] if e['event'].startswith('inline_')]
    assert [(e['event'], e['record']) for e in events] == [
        ('inline_editor_opened', 1), ('inline_collection_committed', 1),
        ('inline_editor_opened', 2), ('inline_collection_committed', 2)]
    rows = [r for r in result['records'] if r['section'].startswith('Education')]
    assert {(r['section'], r['label'], r['readback']) for r in rows} >= {
        ('Education 1', 'Start date', '08/2024'), ('Education 1', 'End date', '05/2026'),
        ('Education 2', 'Start date', '07/2019'), ('Education 2', 'End date', '04/2023')}
    assert all(r['outcome'] == 'verified' for r in rows)
    checks, blockers = filler.inline.verify(filler.step, read_view(world.page), filler.facts)
    assert blockers == [] and sorted(r['record'] for r, card, problems in checks if not problems) == [1, 2]
    report, blockers = filler.inline.report_rows(filler.step, read_view(world.page), filler.facts, 1)
    assert blockers == [] and len(report) == 10 and all(r['verified'] for r in report)
    assert {r['readback'] for r in report if r['label'] == 'Start date'} == {
        'August 2024 - May 2026(almost 2 years)', 'July 2019 - April 2023(almost 2 years)'}
    assert {r['collection_receipt']['record'] for r in report} == {1, 2}


def test_cards_reordered_by_the_portal_are_still_attributed_by_content(world):
    open_page(world, 'prepend')
    filler, result = run(world)
    assert result['state'] == 'page_complete', result['blockers']
    assert [c['School'] for c in saved_cards(world)] == ['Coastal Institute of Technology', 'Desert State University - Main']
    untouched(world)


@pytest.mark.parametrize('mode,reason', [
    ('submitupdate', 'no single local Update control'),
    ('twoupdates', 'no single local Update control'),
])
def test_submitting_or_ambiguous_update_is_never_clicked(world, mode, reason):
    open_page(world, mode)
    filler, result = run(world)
    assert result['state'] == 'blocked' and any(reason in b for b in result['blockers'])
    assert world.page.evaluate('[window.adds,window.updates]') == [1, 0]
    assert saved_cards(world) == []
    untouched(world)


def test_add_that_opens_no_editor_is_clicked_once_and_reported(world, monkeypatch):
    import jobagent.filling.inline_collections as inline
    monkeypatch.setattr(inline, 'ADD_TIMEOUT_S', 0.4)
    open_page(world, 'noeditor')
    filler, result = run(world)
    assert result['state'] == 'blocked' and any('Add did not open an editor for Education 1' in b for b in result['blockers'])
    assert world.page.evaluate('window.adds') == 1
    assert world.page.input_value('#firstname') == 'Casey'         # the rest of the page is still filled
    untouched(world)


def test_update_that_does_not_save_is_not_repeated_and_no_next_row_is_opened(world, monkeypatch):
    import jobagent.filling.inline_collections as inline
    monkeypatch.setattr(inline, 'COMMIT_TIMEOUT_S', 0.4)
    open_page(world, 'stuck')
    filler, result = run(world)
    assert result['state'] == 'blocked'
    assert any('Update did not save exactly one new card for Education 1' in b for b in result['blockers'])
    assert world.page.evaluate('[window.adds,window.updates]') == [1, 1]
    untouched(world)


def test_a_saved_card_that_differs_from_the_source_is_not_verified(world):
    open_page(world, 'mismatch')
    filler, result = run(world)
    assert result['state'] == 'blocked'
    assert any("degree: the card shows 'Bachelor of Arts'" in b for b in result['blockers'])
    report, blockers = filler.inline.report_rows(filler.step, read_view(world.page), filler.facts, 1)
    assert {r['section'] for r in report} == {'Education 1'} and all(r['verified'] for r in report)
    assert any('Education 2' in b or 'Bachelor of Arts' in b for b in blockers)
    untouched(world)


def test_an_editor_already_open_is_never_filled_or_saved(world):
    open_page(world, 'open')
    filler, result = run(world)
    assert result['state'] == 'blocked'
    assert any('not opened for a known source record' in b for b in result['blockers'])
    assert world.page.input_value('#school') == '' and world.page.evaluate('window.updates') == 0
    untouched(world)


def test_existing_incomplete_card_is_reported_not_edited_or_called_verified(world):
    open_page(world, 'ok', card('Coastal Institute of Technology', 'Computer Science and Engineering', 'Bachelor of Technology'))
    filler, result = run(world)
    assert result['state'] == 'blocked'
    assert any('existing saved card does not exactly match' in b for b in result['blockers'])
    assert world.page.evaluate('window.adds') == 0 and len(saved_cards(world)) == 1
    untouched(world)


def test_existing_exact_card_is_verified_and_only_the_missing_degree_is_added(world):
    open_page(world, 'ok', card('Coastal Institute of Technology', 'Computer Science and Engineering',
                                'Bachelor of Technology', 'July 2019 - April 2023(3 years)'))
    filler, result = run(world)
    assert result['state'] == 'page_complete', result['blockers']
    assert world.page.evaluate('[window.adds,window.updates]') == [1, 1]
    schools = [c['School'] for c in saved_cards(world)]
    assert schools == ['Coastal Institute of Technology', 'Desert State University - Main']
    origins = sorted((r['record'], r['origin']) for r in filler.inline.receipts[(filler.step, 'collection:education:education_label')])
    assert origins == [(1, 'saved by owned Update'), (2, 'existing card')]
    untouched(world)


def test_a_changed_source_invalidates_a_previously_saved_card(world):
    open_page(world)
    filler, result = run(world)
    assert result['state'] == 'page_complete'
    changed = [dict(DEGREES[0], end='December 2026'), DEGREES[1]]
    checks, blockers = filler.inline.verify(filler.step, read_view(world.page),
                                            compile_facts(applicant(changed), '', '2026-11-29'))
    assert any('Education 1' in b and 'period' in b for b in blockers)
    renamed = [dict(DEGREES[0], school=['Another University']), DEGREES[1]]
    _, blockers = filler.inline.verify(filler.step, read_view(world.page), compile_facts(applicant(renamed), '', '2026-11-29'))
    assert any('Education 1' in b and 'school' in b for b in blockers)


def test_a_known_date_rejected_even_by_keys_blocks_the_row_without_saving_it(world):
    open_page(world, 'rejectkeys')
    filler, result = run(world)
    assert result['state'] == 'blocked'
    assert world.page.evaluate('window.updates') == 0 and saved_cards(world) == []
    assert any('Start date' in b or 'End date' in b for b in result['blockers'])
    untouched(world)


def test_resume_upload_is_settled_before_any_inline_row_is_opened(world, tmp_path, monkeypatch):
    import jobagent.filling.planned as planned
    monkeypatch.setattr(planned, 'settle_after_upload', lambda page, **_: page.evaluate('window.order.push("settled")'))
    resume = tmp_path / 'resume.pdf'
    resume.write_bytes(b'%PDF-1.4 fixture')
    html = PAGE.replace('__MODE__', 'ok').replace('__CARDS__', '').replace(
        '<div><label id=dist_l', '<div><label for=cv>Resume</label><input type=file id=cv onchange="window.order.push(\'upload\')"></div>'
        '<div><label id=dist_l').replace("window.MODE='ok';", "window.order=[];window.MODE='ok';").replace(
        'function openEditor(){', 'function openEditor(){window.order.push("add");')
    world.setup(html)
    world.page.goto('https://fixture.test/apply')
    facts = compile_facts(applicant(), '', '2026-11-29')
    filler = PlannedFiller(facts, lambda questions: {})
    result = filler.fill(world.page, files={'resume': str(resume)}, max_rounds=12, advance_pages=False)
    order = world.page.evaluate('window.order')
    assert order.index('upload') < order.index('add') and order.count('add') == 2, (order, result['blockers'])


def test_source_records_and_card_comparison_use_ordered_month_boundaries():
    records = source_records(compile_facts(applicant(), '', '2026-11-29'), 'education')
    assert sorted(records) == [1, 2]
    good = {'components': [{'label': 'School', 'value': 'Desert State University - Main'},
                           {'label': 'Field of study', 'value': 'Applied Robotics and Learning'},
                           {'label': 'Degree', 'value': 'Master of Science'},
                           {'label': 'Period', 'value': 'August 2024 - May 2026 (almost 2 years)'}], 'actions': []}
    assert compare(good, records[1]) == []
    swapped = {**good, 'components': good['components'][:3] + [{'label': 'Period', 'value': 'May 2026 - August 2024'}]}
    assert compare(swapped, records[1]) and compare(good, records[2])


# --- follow-up: action targeting, source binding, budget, reporting and disappearance ---------------------------------

import jobagent.filling.inline_collections as inline_module
from dataclasses import replace as _replace
from jobagent.filling.facts import Fact
from jobagent.steps import apply as A
from test_filling_strategy import SourceModel


def test_parent_update_replaced_by_application_submit_after_capture_is_not_clicked(world, monkeypatch):
    """Parent counterexample 1 (ported verbatim in substance): Update cloned as type=submit after capture."""
    open_page(world)
    original = inline_module.InlineCollections._commit
    monkeypatch.setattr(inline_module, 'COMMIT_TIMEOUT_S', 0.3)

    def replaced(self, filler, page, live, view, collection, ident, records, drafts):
        page.locator('#update').evaluate("e=>{const n=e.cloneNode(true);n.type='submit';e.replaceWith(n);}")
        return original(self, filler, page, live, view, collection, ident, records, drafts)
    monkeypatch.setattr(inline_module.InlineCollections, '_commit', replaced)
    filler, result = run(world)
    assert world.page.evaluate('window.sent') is False, 'stale local Update dispatched an application Submit'
    assert world.page.evaluate('window.updates') == 0
    assert result['state'] == 'blocked'
    assert any('not a native button[type=button]' in b for b in result['blockers'])


def test_parent_add_replaced_by_application_submit_after_capture_is_not_clicked(world, monkeypatch):
    """Parent counterexample 2: Add cloned as type=submit after capture, form noValidate."""
    open_page(world)
    original = inline_module.InlineCollections._add
    monkeypatch.setattr(inline_module, 'ADD_TIMEOUT_S', 0.3)

    def replaced(self, filler, page, live, view, collection, ident, record):
        page.locator('#app').evaluate('e=>e.noValidate=true')
        page.locator('#add').evaluate("e=>{const n=e.cloneNode(true);n.type='submit';e.replaceWith(n);}")
        return original(self, filler, page, live, view, collection, ident, record)
    monkeypatch.setattr(inline_module.InlineCollections, '_add', replaced)
    filler, result = run(world)
    assert world.page.evaluate('window.sent') is False, 'stale Add dispatched an application Submit'
    assert world.page.evaluate('window.adds') == 0
    assert result['state'] == 'blocked'


def test_parent_dom_caption_id_cannot_change_the_add_action_selector(world, monkeypatch):
    """Parent counterexample 3: a caption ID with selector syntax stays a quoted literal."""
    open_page(world)
    monkeypatch.setattr(inline_module, 'ADD_TIMEOUT_S', 0.3)
    world.page.locator('#app').evaluate('e=>e.noValidate=true')
    world.page.locator('#education_label').evaluate('(e,value)=>e.id=value', 'x"],button[type=submit],[data-unrelated="x')
    filler, result = run(world)
    assert world.page.evaluate('window.sent') is False, 'DOM caption ID changed the collection selector to Submit'
    # The quoted selector still reaches the real owned Add: both degrees are saved normally.
    assert result['state'] == 'page_complete', result['blockers']
    assert world.page.evaluate('[window.adds,window.updates]') == [2, 2]


def test_a_submission_caused_by_an_owned_click_is_cancelled_and_reported(world, monkeypatch):
    """Defence in depth: a type=button whose own handler submits the form is guarded during the click."""
    open_page(world)
    world.page.locator('#app').evaluate('e=>e.noValidate=true')
    world.page.evaluate("document.getElementById('add').addEventListener('click',()=>document.getElementById('app').requestSubmit())")
    filler, result = run(world)
    assert world.page.evaluate('window.sent') is False
    assert result['state'] == 'blocked' and any('tried to submit a form' in b for b in result['blockers'])
    assert world.page.evaluate('window.updates') == 0


def test_round_extension_counts_only_actions_of_the_current_fill(world):
    open_page(world)
    facts = compile_facts(applicant(), '', '2026-11-29')
    filler = PlannedFiller(facts, lambda questions: {})
    filler.inline_collections().actions = 40      # inherited from earlier page steps
    result = filler.fill(world.page, max_rounds=1, advance_pages=False)
    assert result['state'] == 'blocked' and 'discovery/filling round budget exhausted' in result['blockers']


def test_a_wrong_component_from_the_same_record_is_rejected_before_update(world, monkeypatch):
    open_page(world)
    original = inline_module.InlineCollections._commit

    def swapped(self, filler, page, live, view, collection, ident, records, drafts):
        drafts = [_replace(f, value='Master of Science') if f.label == 'Field of study' else f for f in drafts]
        return original(self, filler, page, live, view, collection, ident, records, drafts)
    monkeypatch.setattr(inline_module.InlineCollections, '_commit', swapped)
    filler, result = run(world)
    assert result['state'] == 'blocked'
    assert any("field: 'Master of Science' is not the source field" in b for b in result['blockers'])
    assert world.page.evaluate('window.updates') == 0 and saved_cards(world) == []
    untouched(world)


def test_a_source_change_while_the_editor_is_open_is_rejected_before_update(world, monkeypatch):
    open_page(world)
    original = inline_module.InlineCollections._commit

    def changed(self, filler, page, live, view, collection, ident, records, drafts):
        filler.facts = [_replace(x, value='Another University', variants=[]) if x.section == 'Education 1' and
                        'School' in x.aliases and not x.record else x for x in filler.facts]
        return original(self, filler, page, live, view, collection, ident, records, drafts)
    monkeypatch.setattr(inline_module.InlineCollections, '_commit', changed)
    filler, result = run(world)
    assert result['state'] == 'blocked' and any("school: 'Desert State University - Main' is not the source school"
                                                in b for b in result['blockers'])
    assert world.page.evaluate('window.updates') == 0


def test_a_skipped_nonempty_optional_control_blocks_before_update(world):
    open_page(world, 'prefilldegree')
    no_degree = [{k: v for k, v in DEGREES[0].items() if k != 'degree'}, DEGREES[1]]
    filler, result = run(world, no_degree)
    assert result['state'] == 'blocked' and any('Degree: no verified value' in b for b in result['blockers'])
    assert world.page.evaluate('window.updates') == 0 and saved_cards(world) == []


def test_a_vanished_collection_keeps_its_saved_rows_as_blockers(world):
    open_page(world)
    filler, result = run(world)
    assert result['state'] == 'page_complete'
    world.page.evaluate("document.querySelector('.collection').remove()")
    view = read_view(world.page)
    checks, blockers = filler.inline.verify(filler.step, view, filler.facts)
    assert any('no longer on the page' in b for b in blockers)
    rows, blockers = filler.inline.report_rows(filler.step, view, filler.facts, 1)
    assert len(rows) == 10 and not any(r['verified'] for r in rows)
    assert {r['readback'] for r in rows} == {'(collection or card gone)'}
    # An earlier page step's collection is not re-presented on a later page.
    assert filler.inline.verify(filler.step + 1, view, filler.facts)[1] == []


def test_normal_application_record_keeps_ten_card_verified_rows_for_existing_and_new_degrees(world):
    world.data['Education'] = applicant()['Education']
    world.setup(PAGE.replace('__MODE__', 'ok').replace('__CARDS__', card(
        'Coastal Institute of Technology', 'Computer Science and Engineering', 'Bachelor of Technology',
        'July 2019 - April 2023(3 years)')))
    result = A.run(world.page, world.job, 'fixture', model=SourceModel(), filling_strategy='experimental', log=lambda _: None)
    rows = [f for f in result['fields'] if f.get('collection_receipt')]
    assert len(rows) == 10, [(f['section'], f['label']) for f in result['fields']]
    assert all(r['verified'] and r['outcome'] == 'verified' and r['answer'] and r['filled'] for r in rows)
    by = {(r['section'], r['label']): r for r in rows}
    assert by[('Education 1', 'School')]['answer'] == 'Desert State University - Main'
    assert by[('Education 1', 'Start date')]['answer'] == '08/2024'
    assert by[('Education 2', 'School')]['answer'] == 'Coastal Institute of Technology'
    assert by[('Education 2', 'Degree')]['answer'] == 'Bachelor of Technology'
    assert by[('Education 2', 'End date')]['answer'] == 'April 2023'
    assert by[('Education 2', 'School')]['source'].startswith('applicant/')
    assert {r['collection_receipt']['origin'] for r in rows} == {'existing card', 'saved by owned Update'}
    assert by[('Education 2', 'Start date')]['readback'] == 'July 2019 - April 2023(3 years)'
    assert world.page.evaluate('[window.sent,window.adds,window.updates]') == [False, 1, 1]


def test_reader_treats_the_open_editor_list_item_as_the_editor_not_a_saved_card(world):
    """Native 10da0f4 regression: the open editor is a direct UL > LI beside saved summary LIs."""
    open_page(world, 'ok', card('Coastal Institute of Technology', 'Computer Science and Engineering',
                                'Bachelor of Technology', 'July 2019 - April 2023(3 years)'))
    world.page.click('#add')
    assert world.page.evaluate("document.querySelector('#cards > li.editor') !== null")
    view = read_view(world.page)
    [c] = view.collections
    assert c['editor_open'] and c['update_count'] == 1 and c['cancel_count'] == 1 and c['unread_editor_controls'] == 0
    assert [card['components'][0]['value'] for card in c['cards']] == ['Coastal Institute of Technology']  # no suggestion LI
    assert [f.label for f in view.fields if f.collection] == ['School', 'Field of study', 'Degree', 'Start date', 'End date']
    assert c['stray_summaries'] == 0
