"""An autocomplete that fills its default list only on an input event is still read as a list of offered choices.

Structure follows a captured SmartRecruiters visa-status question: `spl-autocomplete` > `spl-input` > input[role=combobox,
aria-autocomplete=list] naming a `div[slot=menu][role=listbox]` in the OUTER shadow root, `spl-select-option` rows, and a
disabled "No matches" row before any query. A typed saved wording ("F-1 OPT") matches no label. The components are
SYNTHETIC behaviour on that structure: they show what the agent does, not that the live widget behaves identically.
"""
import json

import pytest

from jobagent.filling.facts import Fact
from jobagent.filling.planned import Mapping, Mappings, PlannedFiller, Supported
from jobagent.tools import forms
from test_filling_strategy import world  # noqa: F401

CAPTION = 'Please select the option that best describes your current visa status:'
CHOICES = ['Citizen or otherwise authorized to work without visa', 'Work Permit', 'Student Visa', 'Dependent Visa',
           'Permanent Resident', 'Other']
CITIES = ['Tempe, AZ, USA', 'Mesa, AZ, USA']
VISA = Fact('owner.visa', ['Visa status', 'Current visa status'], 'F-1 OPT', 'applicant/work_authorization/visa_status')
RACE = Fact('owner.race', ['Race / ethnicity'], 'Prefer not to answer', 'applicant/self_identification/Race / ethnicity/answer')

PAGE = r'''<!doctype html><body><h1>Application</h1>__BODY__<button type=button onclick="window.submitted=true">Submit</button>
<script>
window.queries=[];window.selections=[];window.submitted=false;
const CONFIG=__CONFIG__;
customElements.define('spl-input',class extends HTMLElement{connectedCallback(){
 const r=this.attachShadow({mode:CONFIG.mode}),id=this.id;
 r.innerHTML=`<label id="lab" for="${id}"><slot name="label-content"></slot></label><input id="${id}" type="text" autocomplete="off"
   role="combobox" aria-labelledby="lab" aria-controls="menu-${id}" aria-autocomplete="list" aria-haspopup="listbox"
   aria-expanded="false" aria-required="true" required style="width:320px">`;
 this.control=r.querySelector('input');
}});
customElements.define('spl-autocomplete',class extends HTMLElement{connectedCallback(){
 const r=this.attachShadow({mode:CONFIG.mode}),id=this.id;
 r.innerHTML=`<style>spl-select-option{display:block;padding:4px;min-width:240px}</style>
   <spl-input id="${id}"><slot name="label-content" slot="label-content"></slot></spl-input>
   <div slot="menu" id="menu-${id}" role="listbox" hidden></div>`;
 const input=r.querySelector('spl-input').control,menu=r.querySelector('[role=listbox]');
 input.value=this.getAttribute('selected')||'';
 const note=(value,text)=>`<spl-select-option value="${value}" disabled><spl-typography-body variant="b2">${text}</spl-typography-body></spl-select-option>`;
 const open=on=>{menu.hidden=!on;input.setAttribute('aria-expanded',on?'true':'false');};
 const render=()=>{
   const query=input.value.trim().toLowerCase();
   if(query.length<CONFIG.minimum){menu.innerHTML=note('#spl-type-to-search','Type to search');return;}
   const hits=CONFIG.labels.filter(l=>l.toLowerCase().includes(query));
   menu.innerHTML=hits.length?'':note('#spl-no-match-options','No matches');
   for(const label of hits){
     const option=document.createElement('spl-select-option');option.setAttribute('value','opaque-'+CONFIG.labels.indexOf(label));
     option.innerHTML=`<spl-typography-body variant="b2"><spl-truncate title="${label}">${label}</spl-truncate></spl-typography-body>`;
     option.addEventListener('mousedown',e=>e.preventDefault());
     option.addEventListener('click',()=>{input.value=label;window.selections.push(label);open(false);});
     menu.append(option);
   }
 };
 menu.innerHTML=note('#spl-no-match-options','No matches');      // nothing is listed until the first input event
 input.addEventListener('input',()=>{window.queries.push(input.value);render();open(true);});
 input.addEventListener('click',()=>open(true));
 input.addEventListener('keydown',e=>{if(e.key==='Escape')open(false);});
}});
</script></body>'''


def autocomplete(caption, ident='question_visa', selected=''):
    return (f'<spl-autocomplete id="{ident}" required minquerylength="0" selected="{selected}">'
            f'<span slot="label-content">{caption}</span></spl-autocomplete>')


def show(world, *, body=None, labels=CHOICES, minimum=0, mode='open'):
    html = PAGE.replace('__BODY__', body or autocomplete(CAPTION)).replace(
        '__CONFIG__', json.dumps({'labels': labels, 'minimum': minimum, 'mode': mode}))
    world.setup(html)
    world.page.goto('https://fixture.test/apply')
    return world.page


def only_field(page, label=CAPTION):
    view = forms.read_page(page)
    found = [f for f in view.fields if f.label == label]
    assert len(found) == 1 and found[0].kind == 'combobox', [(f.kind, f.label) for f in view.fields]
    return view, found[0]


def discover(page, view, field):
    messages = []
    forms.discover_options(page, view, messages.append, fields=[field])
    return messages


def state(page):
    return page.evaluate('({queries:window.queries, selections:window.selections, submitted:window.submitted})')


@pytest.mark.browser
@pytest.mark.parametrize('mode', ['open', 'closed'])
def test_a_blank_query_is_announced_and_every_default_choice_is_harvested(world, mode):  # noqa: F811
    page = show(world, mode=mode)
    view, field = only_field(page)
    assert field.value == '' and not field.options
    discover(page, view, field)
    assert field.options == CHOICES and field.options_state == 'partial'      # the disabled "No matches" row is not a choice
    seen = state(page)
    assert seen['queries'] and set(seen['queries']) == {''} and seen['selections'] == []
    assert forms.locate(view, field).input_value() == ''


@pytest.mark.browser
def test_opening_alone_finds_nothing_on_this_widget(world):  # noqa: F811
    """The captured failure: a click without an input event shows only the disabled no-match row."""
    page = show(world)
    view, field = only_field(page)
    assert forms._open_options(view.frames[field.frame], forms.locate(view, field), page) == []
    assert state(page)['queries'] == []


@pytest.mark.browser
def test_a_selected_prefilled_value_is_not_cleared(world):  # noqa: F811
    page = show(world, body=autocomplete(CAPTION, selected='Work Permit'))
    view, field = only_field(page)
    assert field.value == 'Work Permit'
    discover(page, view, field)
    assert forms.locate(view, field).input_value() == 'Work Permit'
    assert state(page) == {'queries': [], 'selections': [], 'submitted': False}


@pytest.mark.browser
@pytest.mark.parametrize('read_before_typing', [False, True])
def test_a_typed_query_is_not_cleared_even_when_the_reading_is_stale(world, read_before_typing):  # noqa: F811
    page = show(world)
    control = page.locator('spl-autocomplete').locator('input')
    if read_before_typing:
        view, field = only_field(page)
    control.evaluate("e => e.value = 'Stu'")
    if not read_before_typing:
        view, field = only_field(page)
    assert field.value == ('' if read_before_typing else 'Stu')
    discover(page, view, field)
    assert control.input_value() == 'Stu' and state(page)['queries'] == []


@pytest.mark.browser
@pytest.mark.parametrize('change', ["e => e.readOnly = true", "e => e.removeAttribute('aria-autocomplete')"])
def test_only_a_live_editable_list_autocomplete_gets_the_blank_event(world, change):  # noqa: F811
    page = show(world)
    view, field = only_field(page)
    forms.locate(view, field).evaluate(change)
    messages = discover(page, view, field)
    assert state(page)['queries'] == [] and not field.options
    assert not any('unreadable' in message for message in messages), messages


@pytest.mark.browser
def test_an_empty_default_list_stays_empty(world):  # noqa: F811
    page = show(world, labels=[])
    view, field = only_field(page)
    discover(page, view, field)
    assert field.options == [] and state(page)['selections'] == []


@pytest.mark.browser
def test_a_static_button_picker_is_read_as_before(world):  # noqa: F811
    body = ('<button type=button role=combobox aria-haspopup=listbox aria-controls=shifts aria-label="Preferred shift" '
            'onclick="document.querySelector(\'#shifts\').hidden=false">Select</button>'
            '<ul id=shifts role=listbox hidden><li role=option>Day</li><li role=option>Night</li></ul>')
    page = show(world, body=body)
    view, field = only_field(page, 'Preferred shift')
    messages = discover(page, view, field)
    assert field.options == ['Day', 'Night'] and state(page)['queries'] == []
    assert not any('unreadable' in message for message in messages), messages


@pytest.mark.browser
def test_a_remote_list_that_needs_a_prefix_is_still_searched_with_the_sourced_city(world):  # noqa: F811
    page = show(world, body=autocomplete('City', 'city'), labels=CITIES, minimum=3)
    view, field = only_field(page, 'City')
    discover(page, view, field)
    assert field.options == []                                              # "Type to search" is not a city
    assert forms.fill_field(page, view, field, 'Tempe', {}, strict=True) == 'Tempe, AZ, USA'
    seen = state(page)
    assert seen['selections'] == ['Tempe, AZ, USA'] and 'Tempe' in seen['queries'] and not seen['submitted']
    assert forms.locate(view, field).input_value() == 'Tempe, AZ, USA'


@pytest.mark.browser
def test_the_planned_filler_renders_the_owner_fact_into_an_offered_choice_and_reaches_review(world):  # noqa: F811
    page = show(world)
    packets = []

    def invoke(schema, messages, **_):
        request = json.loads(messages[1].content)
        packets.append((schema, request))
        if schema is Supported:
            return Supported(supported_ids=[p['field']['id'] for p in request['proposals']])     # accepts whatever is proposed
        assert schema is Mappings
        mappings = []
        for asked in request['fields']:
            # Without the whole offered inventory this stand-in can only repeat the saved wording.
            value = 'Student Visa' if asked['options'] == CHOICES else None
            mappings.append(Mapping(field_id=asked['id'], fact_id=VISA.id, value=value))
        return Mappings(mappings=mappings)

    filler = PlannedFiller([VISA, RACE], lambda questions: pytest.fail(f'no owner question expected: {questions}'),
                           model=object())
    filler.invoke = invoke
    result = filler.fill(page)

    assert result['state'] == 'review', result['blockers']
    mapping_requests = [request for schema, request in packets if schema is Mappings]
    assert len(mapping_requests) == 1
    assert [asked['options'] for asked in mapping_requests[0]['fields']] == [CHOICES]
    assert [fact['id'] for fact in mapping_requests[0]['facts']] == [VISA.id]      # race is never offered for a visa question
    seen = state(page)
    assert seen['selections'] == ['Student Visa'] and not seen['submitted']
    assert set(seen['queries']) <= {''}                                           # the saved wording was never searched
    view, field = only_field(page)
    assert field.value == 'Student Visa'
