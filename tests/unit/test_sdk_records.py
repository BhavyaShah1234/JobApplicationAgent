"""SAP SmartRecruiters SDK inline records (oc-experience / oc-education).

The section, header and open-editor structure below is rebuilt from the native captures in
outputs/verification/portal-queue-completion-20261202/sap-editors/ (editors opened and cancelled only). The shadow roots of
the spl-* components and saved entries IN THIS FIXTURE are synthetic stand-ins. `standin_cards` is an injected test mapper,
not real-card evidence. The separate test_sdk_saved_cards module uses the subsequently captured year-only summary structure
and exercises the production Edit/readback/Cancel controller; its component behavior is still an offline simulation.
"""
import json
from dataclasses import replace

import pytest

from jobagent.filling.facts import compile_facts
from jobagent.filling.planned import PlannedFiller, read_view
from jobagent.filling.sdk_records import (SdkRecords, attribute, card_matches, history_records, record_values,
                                          unmapped_cards)
from jobagent.tools import forms
from test_filling_strategy import world  # noqa: F401  (real Chrome fixture)

ROLES = [
    {'title': 'Robotics Software Engineer', 'company': 'Acme Robotics', 'location': 'Tempe, AZ', 'from': 'March 2024',
     'to': 'Present', 'current': True, 'description': 'Built planners. Tested them.'},
    {'title': 'Data Engineering Intern', 'company': 'Coastal Data Works', 'location': 'Pune', 'from': 'June 2022',
     'to': 'August 2023', 'current': False, 'description': 'Maintained pipelines.'},
]
DEGREES = [
    {'school': ['Desert State University - Main', 'Desert State University'], 'degree': ['Master of Science', 'MS'],
     'field': ['Applied Robotics', 'Robotics'], 'start': 'August 2024', 'end': 'May 2026'},
    {'school': ['Coastal Institute of Technology'], 'degree': ['Bachelor of Technology'],
     'field': ['Computer Engineering'], 'start': 'July 2019', 'end': 'April 2023'},
]


def applicant(roles=ROLES, degrees=DEGREES, work_instructions=''):
    work = {'question': 'Work history', 'answer': [dict(r) for r in roles], 'source': "the job's tailored resume"}
    if work_instructions:
        work['instructions'] = work_instructions
    return {'Contact': [{'question': 'Legal name', 'answer': {'first': 'Casey', 'last': 'Morgan'}}],
            'Experience': [work],
            'Education': [{'question': 'Degrees', 'answer': [dict(d) for d in degrees],
                           'instructions': 'One education entry per degree.'}]}


PAGE = r'''<meta charset=utf-8><title>Apply</title>
<style>oc-experience,oc-education,oc-experience-entry,oc-education-entry,oc-experience-edit-form,oc-education-edit-form,
spl-input,spl-textarea,spl-date-field,spl-autocomplete,spl-checkbox,oc-validation-summary,spl-typography-title{display:block}
spl-button,oc-button{display:inline-block}</style>
<main><label for=fn>First name</label><input id=fn required>
<oc-experience></oc-experience><oc-education></oc-education>
<button type=button onclick="window.next=true">Next</button><button type=button onclick="window.sent=true">Submit</button></main>
<script>
window.MODE='__MODE__';window.sent=false;window.next=false;window.cancelled=0;
window.adds={experience:0,education:0};window.saves={experience:0,education:0};window.saved={experience:[],education:[]};
const SUGGEST=['Acme Robotics Holdings','Senior Robotics Software Engineer','Desert State University - West','Tempe, AZ, US','Punewadi, IN'];
const define=(name,build)=>customElements.define(name,class extends HTMLElement{connectedCallback(){
  if(this.shadowRoot)return;const r=this.attachShadow({mode:'open'});build(this,r);}});
define('spl-button',(h,r)=>{r.innerHTML=`<button type=${window.MODE==='submitadd'?'submit':'button'} aria-expanded=false><slot name=prefixIcon></slot><slot></slot></button>`;});
const labelled=(h,r,control)=>{r.innerHTML=`<label for="${h.id||'c'}">${h.getAttribute('label')}${h.getAttribute('required')?'*':''}</label>${control}`;};
define('spl-input',(h,r)=>labelled(h,r,`<input type=text id="${h.id}">`));
define('spl-textarea',(h,r)=>labelled(h,r,`<textarea id="${h.id}"></textarea>`));
const control=h=>h&&(h.shadowRoot.querySelector('input,textarea')||h.shadowRoot.querySelector('spl-inner')?.shadowRoot.querySelector('input'));
define('spl-inner',()=>{});
define('spl-autocomplete',(h,r)=>{
  if(window.MODE==='nested'){r.innerHTML='<spl-inner></spl-inner>';r=r.querySelector('spl-inner').shadowRoot;}
  labelled(h,r,`<input type=text role=combobox aria-autocomplete=list aria-controls=lb id="${h.id}" autocomplete=off><ul id=lb role=listbox hidden></ul>`);
  const i=r.querySelector('input'),list=r.querySelector('ul');
  i.addEventListener('input',()=>{list.innerHTML='';for(const s of SUGGEST.filter(s=>s.toLowerCase().includes(i.value.toLowerCase())&&i.value.length>1)){
    const o=document.createElement('li');o.setAttribute('role','option');o.textContent=s;o.onmousedown=e=>e.preventDefault();
    o.onclick=()=>{i.value=s;h.chosen=s;window.picked=s;list.hidden=true;};list.appendChild(o);}list.hidden=!list.children.length;});
  i.addEventListener('blur',()=>{list.hidden=true;if(window.MODE==='dropcustom'||!h.hasAttribute('allowcustomvalues')&&i.value!==h.chosen)i.value='';});
});
define('spl-date-field',(h,r)=>{
  labelled(h,r,`<input type=text id="${h.id}" placeholder="Pick a date">`);
  const i=r.querySelector('input'),names=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
  i.addEventListener('blur',()=>{
    const iso=i.value.match(/^(\d{4})-(\d{2})-01$/);
    if(iso&&window.MODE==='shiftmonth'){i.value=iso[1]+'-'+String((+iso[2])%12+1).padStart(2,'0')+'-01';return;}
    const m=i.value.match(/^(\d\d)\/(\d{4})$/);if(!m)return;
    let n=+m[1]-1;if(window.MODE==='shiftmonth')n=(n+1)%12;
    i.value=window.MODE==='isoformat' ? m[2]+'-01-01' : window.MODE==='isomonth' ? m[2]+'-'+m[1]+'-01' : names[n]+' '+m[2];});
});
define('spl-checkbox',(h,r)=>{r.innerHTML='<label><input type=checkbox><slot name=label-content></slot></label>';
  const box=r.querySelector('input');box.addEventListener('change',()=>{
    const end=h.closest('[data-test$=edit-form]').querySelector('[data-test$=date-to] spl-date-field').shadowRoot.querySelector('input');
    if(window.MODE!=='endstays')end.disabled=box.checked;});
});
const date=(e,which,label)=>`<oc-datepicker data-test=${e}-date-${which}><spl-date-field type=month-year id=${e}-${which} required=true label=${label} allowinput></spl-date-field></oc-datepicker>`;
const place=(e,label)=>`<oc-location-autocomplete-wrapper data-test=${e}-form-location><oc-location-autocomplete><spl-autocomplete data-test=location-autocomplete id=${e}-loc label="${label}"></spl-autocomplete></oc-location-autocomplete></oc-location-autocomplete-wrapper>`;
const text=(e,name,label)=>`<oc-input formcontrolname=${name} data-test=${e}-${name}><spl-input id=${e}-${name} label=${label}></spl-input></oc-input>`;
const auto=(test,id,label)=>`<spl-autocomplete data-test=${test} id=${id} label=${label} allowcustomvalues></spl-autocomplete>`;
const BODY={
 experience:e=>`<oc-job-title-autocomplete>${auto('job-title-autocomplete','t1','Title required=true')}</oc-job-title-autocomplete>
   <oc-company-autocomplete>${auto('company-autocomplete','c1','Company')}</oc-company-autocomplete>${place(e,'Office location')}`,
 education:e=>`<oc-institution-autocomplete>${auto('institution-autocomplete','i1','Institution')}</oc-institution-autocomplete>
   ${text(e,'major','Major')}${text(e,'degree','Degree')}${place(e,'School location')}`};
const button=(test,name,word)=>`<oc-button data-test=${test}><spl-button aria-label="${name}"><span>${word}</span></spl-button></oc-button>`;
function section(e){
  const host=document.querySelector('oc-'+e),Title=e[0].toUpperCase()+e.slice(1);
  const add=button('add-'+e,window.MODE==='misowned'?'Add something else':`Add ${e} entry`,'Add');
  host.innerHTML=`<div data-test=${e}>${e==='education'?'<oc-education-connecticut-disclaimer></oc-education-connecticut-disclaimer>':''}
   <div><spl-typography-title data-test=section-title>${Title} <span data-test=section-required-mark>*</span></spl-typography-title>${add}${window.MODE==='twoadds'?add:''}</div>
   <oc-validation-summary><ul data-test=validation-summary></ul></oc-validation-summary><div></div></div>`;
  host.querySelector(`[data-test=add-${e}] spl-button`).addEventListener('click',()=>open(e));
}
function open(e){
  window.adds[e]++;if(window.MODE==='noeditor')return;
  const list=document.querySelector(`oc-${e} > div > div:last-child`),entry=document.createElement(`oc-${e}-entry`);
  entry.innerHTML=`<div data-test=${e}-entry><oc-${e}-edit-form><div data-test=${e}-edit-form><p>Fields marked with * are required.</p>${BODY[e](e)}
    <oc-textarea data-test=${e}-description><spl-textarea id=${e}-desc label=Description></spl-textarea></oc-textarea>
    ${date(e,'from','From')}${date(e,'to','To')}
    <oc-checkbox data-test=${e}-current><spl-checkbox><div slot=label-content><span data-test=checkbox-label>I currently ${e==='experience'?'work here':'attend'}</span></div></spl-checkbox></oc-checkbox>
    ${button(e+'-cancel',`Cancel adding ${e} entry`,'Cancel')}${button(e+'-save',`Save ${e} entry`,'Save')}</div></oc-${e}-edit-form></div>`;
  list.appendChild(entry);
  const first=()=>control(entry.querySelector('spl-autocomplete'));
  if(window.MODE==='otherdefault')first().value='Someone Else';
  if(window.MODE==='lateprefill')setTimeout(()=>{first().value='Someone Else';},300);
  if(window.MODE==='samedefault'&&e==='experience'&&window.adds[e]===1)first().value='Robotics Software Engineer';
  if(window.MODE==='swap'&&e==='experience'&&!window.swapped)entry.querySelector('spl-checkbox').shadowRoot.querySelector('input')
    .addEventListener('change',()=>{window.swapped=true;entry.remove();open(e);window.adds[e]--;
      control(list.querySelector('spl-autocomplete')).value='Another Saved Record';});
  entry.querySelector(`[data-test=${e}-cancel] spl-button`).addEventListener('click',()=>{window.cancelled++;entry.remove();});
  entry.querySelector(`[data-test=${e}-save] spl-button`).addEventListener('click',()=>{
    window.saves[e]++;if(window.MODE==='stuck')return;
    const get=(sel)=>{const c=control(entry.querySelector(sel));return c?c.value:'';};
    const row={start:get(`[data-test=${e}-date-from] spl-date-field`),
      end:entry.querySelector('spl-checkbox').shadowRoot.querySelector('input').checked?'Present':get(`[data-test=${e}-date-to] spl-date-field`),
      description:get('spl-textarea'),location:get('[data-test$=form-location] spl-autocomplete')};
    if(e==='experience'){row.title=get('[data-test=job-title-autocomplete]');row.company=get('[data-test=company-autocomplete]');}
    else{row.school=get('[data-test=institution-autocomplete]');row.field=get('[data-test=education-major] spl-input');row.degree=get('[data-test=education-degree] spl-input');}
    window.saved[e].push(row);
    const done=document.createElement(`oc-${e}-entry`);
    const body='<div data-test=standin-saved-entry><p>STAND-IN saved entry, not captured SAP '+(row.company||row.school)+'</p></div>';
    if(window.MODE==='nocard'){entry.remove();return;}
    if(window.MODE==='latecard'){      // the editor goes first; an empty shell and then its content render later
      entry.remove();setTimeout(()=>list.appendChild(done),700);setTimeout(()=>{done.innerHTML=body;},1200);return;}
    done.innerHTML=body;entry.replaceWith(done);
  });
}
section('experience');section('education');
if(window.MODE==='open')open('experience');
if(window.MODE==='prefilled')document.querySelector('oc-experience > div > div:last-child').innerHTML='<oc-experience-entry><div data-test=standin-saved-entry><p>Parsed resume entry</p></div></oc-experience-entry>';
</script>'''


def standin_cards(page, view, info):
    """Injected test mapper over the stand-in's own memory. NOT a reading of any real SAP card."""
    rows = page.evaluate('e=>window.saved[e]', info['entity'])
    if len(rows) != len(info['saved']):
        return None
    return [{k: v for k, v in row.items() if v or k in ('title', 'company', 'school')} for row in rows]


def open_page(world, mode='ok'):
    world.setup(PAGE.replace('__MODE__', mode))
    world.page.goto('https://fixture.test/apply')


def run(world, data=None, mapper=None, rounds=12):
    filler = PlannedFiller(compile_facts(data or applicant(), '', '2026-12-02'), lambda questions: {})
    if mapper:
        filler.sdk = SdkRecords(card_reader=mapper, timeout_s=4, settle_s=0.8)
    else:
        filler.sdk = SdkRecords(timeout_s=4, settle_s=0.8)
    return filler, filler.fill(world.page, max_rounds=rounds, advance_pages=False)


def state(world):
    return world.page.evaluate('({adds:window.adds,saves:window.saves,saved:window.saved,sent:window.sent,next:window.next,'
                               'cancelled:window.cancelled,picked:window.picked||null})')


def never_sent(world):
    now = state(world)
    assert (now['sent'], now['next'], now['cancelled']) == (False, False, 0)


def test_reader_owns_closed_sections_without_a_generic_add(world):
    open_page(world)
    view = read_view(world.page)
    assert [(i['entity'], i['required'], i['add_safe'], i['add_enabled'], i['editors'], i['saved'], i['problems'])
            for i in view.sdk] == [('experience', True, True, True, 0, [], []), ('education', True, True, True, 0, [], [])]
    assert view.adds == [] and view.collections == []


def test_reader_exposes_component_labels_month_year_format_and_explicit_custom_values(world):
    open_page(world, 'open')
    view = read_view(world.page)
    drafts = {f.sdk_role: f for f in view.fields if f.sdk == 'sdk:experience'}
    assert set(drafts) == {'title', 'company', 'location', 'description', 'start', 'end', 'current'}
    assert drafts['current'].label == 'I currently work here' and drafts['current'].kind == 'checkbox'
    assert [(drafts[r].label, drafts[r].format, drafts[r].month_year, drafts[r].calendar, drafts[r].required)
            for r in ('start', 'end')] == [('From', 'MM/YYYY', True, False, True), ('To', 'MM/YYYY', True, False, True)]
    assert {r for r, f in drafts.items() if f.custom_value} == {'title', 'company'}
    assert all(f.section == 'Experience SDK editor (unbound)' for f in drafts.values())
    info = view.sdk[0]
    assert info['editors'] == 1 and info['save_safe'] and info['unread_editor_controls'] == 0 and info['problems'] == []


def test_records_come_from_source_ids_and_incomplete_sources_are_refused(world):
    facts = compile_facts(applicant(), '', '2026-12-02')
    experience = history_records(facts, 'experience')
    assert len(experience) == 2 and len(history_records(facts, 'education')) == 2
    values, problems = record_values('experience', list(experience.values())[0])
    assert not problems and (values['start'], values['end'], values['current']) == ('03/2024', '', 'checked')
    # a portal projection renumbering rows does not change which record is which
    moved = [replace(f, section='Work Experience 7') if f.section == 'Work Experience 2' else f for f in facts]
    assert list(history_records(moved, 'experience')) == list(experience)
    for bad, word in (({'from': '2024'}, 'month and year'), ({'from': ''}, 'no source start'), ({'company': ''}, 'no source company'),
                      ({'current': False}, 'contradicts')):
        row = next(iter(history_records(compile_facts(applicant([{**ROLES[0], **bad}]), '', '2026-12-02'), 'experience').values()))
        assert any(word in p for p in record_values('experience', row)[1]), bad
    conditional = compile_facts(applicant(work_instructions='Only list these if asked.'), '', '2026-12-02')
    row = next(iter(history_records(conditional, 'experience').values()))
    assert any('conditional' in p for p in record_values('experience', row)[1])


def test_card_attribution_refuses_unknown_partial_and_duplicate_cards():
    values = {'title': 'A', 'company': 'B', 'start': '03/2024', 'end': '', 'current': 'checked', 'description': 'd'}
    card = {'title': 'A', 'company': 'B', 'start': 'Mar 2024', 'end': 'Present'}
    assert card_matches(card, values)
    for wrong in ({**card, 'title': 'Senior A'}, {**card, 'extra': 'x'}, {k: v for k, v in card.items() if k != 'company'},
                  {**card, 'start': '2024'}, {'text': 'A B resume.pdf'}):
        assert not card_matches(wrong, values), wrong
    assert attribute([card], {'one': values}) == {'one'}
    assert attribute([card, card], {'one': values}) is None and attribute([card], {'one': values, 'two': dict(values)}) is None


def test_unmapped_saved_card_is_saved_once_per_section_and_blocks_further_adds(world):
    open_page(world)
    filler, result = run(world)
    now = state(world)
    never_sent(world)
    assert now['adds'] == {'experience': 1, 'education': 1} and now['saves'] == {'experience': 1, 'education': 1}
    assert now['saved']['experience'] == [{'title': 'Robotics Software Engineer', 'company': 'Acme Robotics',
                                           'start': 'Mar 2024', 'end': 'Present', 'description': 'Built planners. Tested them.',
                                           'location': 'Tempe, AZ, US'}]
    assert now['saved']['education'] == [{'school': 'Desert State University - Main', 'field': 'Applied Robotics',
                                          'degree': 'Master of Science', 'start': 'Aug 2024', 'end': 'May 2026',
                                          'description': '', 'location': ''}]
    assert now['picked'] == 'Tempe, AZ, US'            # only the strict location picker chose; similar names never did
    assert any(e['event'] == 'sdk_record_note_not_applied' for e in result['events']) is False
    assert result['state'] == 'blocked' and result['model_calls'] == 0 and result['questions'] == 0
    assert sum('card shape that has not been captured' in b for b in result['blockers']) >= 2
    structures = [e for e in result['events'] if e['event'] == 'sdk_saved_entry_unmapped']
    assert structures and 'standin-saved-entry' in str(structures) and 'Acme' not in str(structures)
    assert world.page.input_value('#fn') == 'Casey'
    # a second pass over the same page adds and saves nothing
    result = filler.fill(world.page, max_rounds=6, advance_pages=False)
    assert state(world)['adds'] == {'experience': 1, 'education': 1} and result['state'] == 'blocked'


@pytest.mark.parametrize('mode', ['ok', 'endstays'])
def test_with_an_injected_standin_mapper_every_record_is_saved_exactly_once(world, mode):
    open_page(world, mode)
    filler, result = run(world, mapper=standin_cards)
    now = state(world)
    never_sent(world)
    assert now['adds'] == {'experience': 2, 'education': 2} == now['saves'], result['blockers']
    assert [r['company'] for r in now['saved']['experience']] == ['Acme Robotics', 'Coastal Data Works']
    # a location the strict catalogue does not offer stays blank and is reported, never replaced by a look-alike
    assert [r['location'] for r in now['saved']['experience']] == ['Tempe, AZ, US', '']
    assert [e['record'] for e in result['events'] if e['event'] == 'sdk_location_not_entered'] == [2]
    assert [(r['start'], r['end']) for r in now['saved']['experience']] == [('Mar 2024', 'Present'), ('Jun 2022', 'Aug 2023')]
    assert [r['school'] for r in now['saved']['education']] == ['Desert State University - Main', 'Coastal Institute of Technology']
    assert result['state'] == 'page_complete' and result['blockers'] == [], result['blockers']
    assert {r['outcome'] for r in result['records']} == {'verified'}
    filler.fill(world.page, max_rounds=4, advance_pages=False)
    assert state(world)['adds'] == {'experience': 2, 'education': 2}


@pytest.mark.parametrize('mode,word', [
    ('open', 'not opened here'), ('prefilled', 'already holds 1 saved'), ('misowned', 'no single enabled local Add'),
    ('submitadd', 'no single enabled local Add'), ('twoadds', 'no single enabled local Add'),
    ('noeditor', 'no single settled editor appeared'), ('stuck', 'did not close after one Save'),
    ('nocard', 'did not settle at one more saved entry'),
    ('shiftmonth', 'month-year component shows'), ('dropcustom', 'instead of the sourced value'),
])
def test_unsafe_or_unproven_states_fail_closed(world, mode, word):
    open_page(world, mode)
    _, result = run(world, data=applicant(degrees=[]) if mode in ('open', 'prefilled') else None, mapper=standin_cards
                    if mode != 'prefilled' else None)
    now = state(world)
    never_sent(world)
    assert result['state'] == 'blocked' and any(word in b for b in result['blockers']), result['blockers']
    assert max(now['adds'].values()) <= 1 and max(now['saves'].values()) <= 1
    if mode == 'open':
        assert world.page.evaluate("document.querySelector('#t1').shadowRoot.querySelector('input').value") == ''
        assert now['saves']['experience'] == 0
    if mode in ('misowned', 'submitadd', 'twoadds', 'prefilled'):
        assert now['adds']['experience'] == 0
    if mode in ('shiftmonth', 'dropcustom'):
        assert now['saves'] == {'experience': 0, 'education': 0}


@pytest.mark.parametrize('broken', [lambda *_: 1 / 0, lambda page, view, info: [] if not info['saved'] else ['text']])
def test_a_failing_card_reader_is_an_explicit_blocker(world, broken):
    open_page(world)
    _, result = run(world, mapper=broken)
    never_sent(world)
    assert result['state'] == 'blocked' and any('saved-card reader' in b for b in result['blockers']), result['blockers']
    assert max(state(world)['adds'].values()) <= 1


def test_an_owner_record_note_is_reported_and_changes_no_value(world):
    open_page(world)
    noted = [{**DEGREES[0], 'instructions': 'Choose a field aligned with the posting.'}, DEGREES[1]]
    _, result = run(world, data=applicant(degrees=noted))
    assert [e['record'] for e in result['events'] if e['event'] == 'sdk_record_note_not_applied'] == [1]
    assert state(world)['saved']['education'][0]['field'] == 'Applied Robotics'


def test_custom_value_capability_is_revalidated_on_the_live_component(world):
    open_page(world, 'open')
    view = read_view(world.page)
    title = next(f for f in view.fields if f.sdk_role == 'title')
    world.page.evaluate("document.querySelector('#t1').removeAttribute('allowcustomvalues')")
    with pytest.raises(forms.FillError, match='currently allows'):
        forms.fill_field(world.page, view, title, 'Robotics Software Engineer', {}, strict=True)
    assert world.page.evaluate("document.querySelector('#t1').shadowRoot.querySelector('input').value") == ''


def test_a_card_that_renders_after_the_editor_closes_is_waited_for_without_another_save(world):
    open_page(world, 'latecard')
    _, result = run(world)
    never_sent(world)
    assert state(world)['saves'] == {'experience': 1, 'education': 1} == state(world)['adds'], result['blockers']
    structures = [e['saved_entry_structure'] for e in result['events'] if e['event'] == 'sdk_saved_entry_unmapped']
    assert len(structures) >= 2 and all('standin-saved-entry' in str(s) for s in structures[:2]), structures
    assert any('card shape that has not been captured' in b for b in result['blockers'])
    assert not any('did not settle' in b for b in result['blockers'])


def test_late_cards_still_complete_every_record_once_with_the_standin_mapper(world):
    open_page(world, 'latecard')

    def filled_cards(page, view, info):         # an empty shell is not a card
        return None if any('standin-saved-entry' not in str(s) for s in info['saved']) else standin_cards(page, view, info)
    _, result = run(world, mapper=filled_cards)
    assert state(world)['adds'] == {'experience': 2, 'education': 2} == state(world)['saves'], result['blockers']
    assert result['state'] == 'page_complete', result['blockers']


@pytest.mark.parametrize('mode,word', [('otherdefault', 'already holds values'), ('lateprefill', 'already holds values'),
                                       ('swap', 'replaced')])
def test_an_unexpected_or_replaced_editor_is_never_overwritten_or_saved(world, mode, word):
    open_page(world, mode)
    _, result = run(world, mapper=standin_cards)
    never_sent(world)
    now = state(world)
    assert result['state'] == 'blocked' and any(word in b for b in result['blockers']), result['blockers']
    assert now['saves']['experience'] == 0 and now['adds']['experience'] == 1
    shown = world.page.evaluate("document.querySelector('#t1').shadowRoot.querySelector('input').value")
    assert shown == ('Another Saved Record' if mode == 'swap' else 'Someone Else')
    assert world.page.evaluate("document.querySelector('#c1').shadowRoot.querySelector('input').value") == ''


def test_a_default_equal_to_the_bound_record_is_kept(world):
    open_page(world, 'samedefault')
    _, result = run(world, mapper=standin_cards)
    assert result['state'] == 'page_complete', result['blockers']
    assert [r['title'] for r in state(world)['saved']['experience']] == [r['title'] for r in ROLES]


def test_inputs_behind_a_further_wrapper_root_use_their_own_autocomplete(world):
    open_page(world, 'nested')
    _, result = run(world, mapper=standin_cards)
    never_sent(world)
    assert result['state'] == 'page_complete', result['blockers']
    assert [r['company'] for r in state(world)['saved']['experience']] == ['Acme Robotics', 'Coastal Data Works']
    assert state(world)['saved']['education'][0]['school'] == 'Desert State University - Main'


def test_only_the_nearest_autocomplete_grants_custom_values(world):
    world.setup('<spl-autocomplete allowcustomvalues><spl-autocomplete><div><input id=inner></div></spl-autocomplete>'
                '<div><input id=own></div></spl-autocomplete><spl-autocomplete><input id=plain></spl-autocomplete><input id=none>')
    world.page.goto('https://fixture.test/apply')
    allowed = {i: world.page.locator('#' + i).evaluate(forms.CUSTOM_VALUE_OWNER_JS) for i in ('inner', 'own', 'plain', 'none')}
    assert allowed == {'inner': False, 'own': True, 'plain': False, 'none': False}


def test_required_history_without_a_source_is_blocked_not_invented(world):
    open_page(world)
    _, result = run(world, data={'Contact': applicant()['Contact']})
    assert state(world)['adds'] == {'experience': 0, 'education': 0}
    assert result['state'] == 'blocked' and sum('none was invented' in b for b in result['blockers']) == 2


def test_nothing_is_added_while_a_resume_upload_is_pending(world):
    open_page(world)
    filler = PlannedFiller(compile_facts(applicant(), '', '2026-12-02'), lambda questions: {})
    view = read_view(world.page)
    assert filler.sdk_records().step(filler, world.page, None, view, [], True) is False
    assert state(world)['adds'] == {'experience': 0, 'education': 0}
    assert unmapped_cards(world.page, view, view.sdk[0]) == []


def test_custom_values_are_only_for_components_that_declare_them(world):
    open_page(world, 'open')
    view = read_view(world.page)
    drafts = {f.sdk_role: f for f in view.fields if f.sdk}
    assert forms.fill_field(world.page, view, drafts['title'], 'Robotics Software Engineer', {}, strict=True) == \
        'Robotics Software Engineer'
    assert state(world)['picked'] is None
    with pytest.raises(forms.FillError):
        forms.fill_field(world.page, view, drafts['location'], 'Scottsdale', {}, strict=True)
    with pytest.raises(forms.FillError):
        forms.fill_month_year(world.page, forms.locate(view, drafts['start']), '2024')
    never_sent(world)


def test_a_refused_upload_still_traces_its_proof_diagnostic(world, tmp_path, monkeypatch):
    # The page drops the dispatched file and shows nothing: the fill raises before the ordinary proof trace.
    world.setup('<label for=r>Resume</label><input type=file id=r required onchange="window.sends=(window.sends||0)+1;this.value=\'\'">')
    world.page.goto('https://fixture.test/apply')
    # This fixture clears the file synchronously and has no server activity to
    # await. Exercise every production polling attempt without its real delay.
    wait = world.page.wait_for_timeout
    monkeypatch.setattr(world.page, 'wait_for_timeout', lambda ms: wait(min(ms, 5)))
    resume = tmp_path / 'resume.pdf'
    resume.write_bytes(b'%PDF-1.4 synthetic')
    filler = PlannedFiller([], lambda questions: {})
    filler.evidence_dir = tmp_path
    result = filler.fill(world.page, {'resume': str(resume)}, max_rounds=2, advance_pages=False)
    events = [json.loads(line) for line in (tmp_path / 'fill-trace.jsonl').read_text().splitlines()]
    assert result['state'] == 'blocked'
    assert any(e['ev'] == 'upload_proof' and e['ok'] is False for e in events), events
    assert 'synthetic' not in json.dumps([e for e in events if e['ev'] == 'upload_proof'])


def test_month_year_sdk_first_day_iso_storage_preserves_the_sourced_month(world):
    # Observed native SAP input.value after typing 01/2026: 2026-01-01.
    open_page(world, 'isomonth')
    _, result = run(world, mapper=standin_cards)
    never_sent(world)
    assert result['state'] == 'page_complete', result['blockers']
    assert state(world)['adds'] == {'experience': 2, 'education': 2} == state(world)['saves']
    assert [r['start'] for r in state(world)['saved']['experience']] == ['2024-03-01', '2022-06-01']


@pytest.mark.parametrize('text,expected', [('2026-01-01','2026-01'), ('Jan 2026','2026-01'),
    ('2026-01-02',None), ('2026-13-01',None), ('2026',None), ('2026-01-01 to 2026-02-01',None)])
def test_first_day_iso_normalization_is_limited_to_month_components(text, expected):
    assert forms.component_month_of(text) == expected
    if len(text) == 10:
        assert forms.month_of(text) is None  # ordinary date precision remains strict


def test_a_stale_month_year_flag_does_not_authorize_an_ordinary_date_field(world):
    open_page(world, 'open')
    view = read_view(world.page)
    field = next(f for f in view.fields if f.sdk_role == 'start')
    world.page.evaluate("document.querySelector('[data-test=experience-date-from] spl-date-field').setAttribute('type','date')")
    with pytest.raises(forms.FillError, match='not an owned'):
        forms.fill_field(world.page, view, field, '01/2026', {}, strict=True)
    assert forms.locate(view, field).input_value() == ''


def test_iso_format_repair_does_not_accept_a_widget_that_turned_august_into_january(world):
    # Observed SPL text input: 08/2024 -> 2024-01-01; its ISO representation retains August.
    open_page(world, 'isoformat')
    _, result = run(world, mapper=standin_cards)
    never_sent(world)
    assert result['state'] == 'page_complete', result['blockers']
    assert [r['start'] for r in state(world)['saved']['education']] == ['2024-08-01', '2019-07-01']
    assert [r['end'] for r in state(world)['saved']['education']] == ['2026-05-01', '2023-04-01']


def add_captured_empty_template(page, entity, *, change=''):
    """Insert the sanitized structure of the actually captured empty SDK summary components."""
    suffixes = ['title','date','company','description'] if entity=='experience' else ['institution','date','major','degree','description']
    markup = '<div data-test="'+entity+'-entry">'+''.join(
        '<p data-test="'+entity+'-entry-'+s+'"></p>' for s in suffixes)+''.join(
        '<spl-button data-test="'+entity+'-entry-'+s+'"></spl-button>' for s in ['edit','delete'])+'</div>'
    if change=='text':markup=markup.replace('-entry-description"></p>', '-entry-description">Stored work</p>')
    if change=='missing':markup=markup.replace('<p data-test="'+entity+'-entry-date"></p>', '')
    if change=='hidden_value':markup+='<input type=hidden value="unknown-record">'
    if change=='new_control':markup+='<spl-input label=Extra value="unknown-record"></spl-input>'
    if change=='unknown_node':markup+='<span data-value="unknown-record"></span>'
    page.evaluate('''([entity,markup])=>{const entry=document.createElement('oc-'+entity+'-entry');entry.innerHTML=markup;
        document.querySelector('oc-'+entity+' > div > div:last-child').appendChild(entry);}''',[entity,markup])


@pytest.mark.parametrize('entity', ['experience','education'])
def test_captured_completely_empty_summary_template_is_not_saved_history(world, entity):
    open_page(world);add_captured_empty_template(world.page,entity)
    info=next(i for i in read_view(world.page).sdk if i['entity']==entity)
    assert info['saved']==[]
    assert info['empty_entries']==1


@pytest.mark.parametrize('change', ['text','missing','hidden_value','new_control','unknown_node'])
def test_partial_or_unknown_templates_are_never_discarded_as_empty(world, change):
    open_page(world);add_captured_empty_template(world.page,'experience',change=change)
    info=next(i for i in read_view(world.page).sdk if i['entity']=='experience')
    assert info['empty_entries']==0 and len(info['saved'])==1


def test_empty_summary_templates_never_satisfy_required_history_but_do_not_prevent_native_add(world):
    open_page(world)
    for entity in ['experience','education']:add_captured_empty_template(world.page,entity)
    _, result=run(world, data=applicant(roles=ROLES[:1],degrees=DEGREES[:1]), mapper=standin_cards)
    assert result['state']=='page_complete', result['blockers']
    assert state(world)['adds']=={'experience':1,'education':1}==state(world)['saves']
    never_sent(world)
