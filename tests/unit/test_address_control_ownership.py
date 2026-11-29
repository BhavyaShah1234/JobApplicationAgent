"""Address auxiliaries are not questions; owned guidance chooses full addresses."""
import shutil
import pytest
from playwright.sync_api import sync_playwright
from jobagent.tools import forms
from jobagent.filling.discovery import INVENTORY
from jobagent.filling.facts import compile_facts
from jobagent.filling.planned import PlannedFiller
from jobagent.filling.routing import route, binding_valid


@pytest.fixture
def page():
    if not shutil.which('google-chrome'):pytest.skip('Chrome required')
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        tab=browser.new_page()
        tab.context.jobagent_policy=lambda _:None
        yield tab
        browser.close()


@pytest.mark.parametrize('conceal',[
    'aria-hidden="true"',
    'style="position:absolute;width:1px;height:1px;overflow:hidden"',
])
def test_hidden_address_auxiliaries_never_inherit_personal_info_caption(page,conceal):
    page.set_content(f'''<form><label>First name *<input id=first required></label>
      <label>Email *<input id=email required type=email></label>
      <label id=address_label for=address>Address *
      <svg><desc aria-hidden=true>SVGs not supported by this browser.</desc></svg></label>
      <p id=address_help>Include your city, region, and country.</p>
      <input id=address aria-labelledby=address_label aria-describedby=address_help required>
      <div {conceal}><label><input id=city aria-label=City></label>
        <label><input id=postcode aria-label="Postal Code"></label>
        <label><input id=country aria-label=Country></label></div></form>''')
    view=forms.read_page(page)
    assert [f.label for f in view.fields]==['First name *','Email *','Address *']
    assert 'city, region, and country' in view.fields[-1].help
    inventory=page.evaluate(INVENTORY)
    assert not {'city','postcode','country'} & {f['native_id'] for f in inventory}
    page.locator('div').evaluate("e=>{e.removeAttribute('aria-hidden');e.removeAttribute('style')}")
    assert {'City','Postal Code','Country'} <= {f.label for f in forms.read_page(page).fields}


def test_unlabelled_control_cannot_borrow_email_or_required_star(page):
    page.set_content('''<form><label>Email *<input type=email required></label>
      <div><input id=unlabelled></div></form>''')
    field=next(f for f in forms.read_page(page).fields if f.kind=='text')
    assert field.label=='' and not field.required


def test_hidden_file_styled_options_and_below_fold_text_remain_questions(page):
    page.set_content('''<form><div><label for=resume>Resume</label><button type=button>Attach</button>
      <input id=resume type=file style="display:none"></div>
      <label><input type=checkbox style="position:absolute;width:1px;height:1px;opacity:0">Agree</label>
      <fieldset><legend>Available?</legend><label><input type=radio name=available value=Yes
        style="opacity:0">Yes</label><label><input type=radio name=available value=No
        style="opacity:0">No</label></fieldset>
      <label style="display:block;margin-top:3000px">City<input id=city></label></form>''')
    fields=forms.read_page(page).fields
    assert {'file','checkbox','radio','text'} <= {f.kind for f in fields}
    assert any(f.label=='City' for f in fields)


def test_coherent_checkbox_question_keeps_its_unlabelled_group_caption(page):
    page.set_content('''<div class=application-question><div>Which days can you work?</div>
      <label><input type=checkbox name=monday>Monday</label>
      <label><input type=checkbox name=tuesday>Tuesday</label></div>''')
    field=forms.read_page(page).fields[0]
    assert field.kind=='checkboxes' and 'Which days can you work?' in field.label
    assert field.options==['Monday','Tuesday']


def address_facts(instructions="Use this job's selected address consistently.",source='application_address_lookup'):
    return compile_facts({'address':[{'question':'Current address','source':source,'instructions':instructions,
        'answer':{'line1':'1 Example Street','city':'Mesa','state':'Arizona','postal_code':'85209','country':'United States'}}]},'')


def test_owned_complete_address_guidance_uses_all_source_components_without_model():
    field=forms.Field(id=1,kind='text',label='Address *',help='Include your city, region, and country.')
    filler=PlannedFiller(address_facts(),lambda *_:pytest.fail('Complete address already supplied'))
    answer=filler.plan([field])[1]
    assert answer.value=='1 Example Street, Mesa, Arizona 85209, United States'
    assert answer.fact_id.endswith('/formatted')
    assert filler.model_calls==filler.questions==0
    facts=address_facts();r=route(field,facts);bound=[x for x in facts if x.id in r.fact_ids]
    assert binding_valid(field,bound,answer.value,r)
    assert not binding_valid(field,bound,'1 Example Street',r)
    street=forms.Field(id=2,kind='text',label='Address')
    assert filler.plan([street])[2].value=='1 Example Street'


def test_native_adapter_prepares_single_complete_address_before_planning(page,monkeypatch,tmp_path):
    from jobagent.filling import adapter
    from jobagent.steps import apply
    from jobagent.tools import application_address,learned
    page.set_content('''<form onsubmit="window.sent=true;return false">
      <label for=address>Address</label><p id=guidance>Include your city, region, and country.</p>
      <input id=address aria-describedby=guidance required><button type=submit>Submit application</button>
      </form><script>window.sent=false</script>''')
    calls=[]
    def prepare(ctx,*args):
        calls.append(True)
        ctx['_application_address']={'address':{'city':'Mesa','state':'Arizona'}}
        ctx['_applicant']={'address':[{'question':'Current address','source':'application_address_lookup',
            'instructions':"Use this job's selected address consistently.",
            'answer':{'line1':'1 Example Street','city':'Mesa','state':'Arizona','postal_code':'85209','country':'United States'}}]}
    monkeypatch.setattr(application_address,'prepare',prepare)
    monkeypatch.setattr(apply,'match_entries',lambda *args:{})
    monkeypatch.setattr(learned,'load',lambda:[])
    ctx={'_applicant':{},'_jd':{'company':'Example'},'_filling_strategy':'experimental'}
    rows=[]
    adapter.fill_page(page,ctx,{},None,lambda _:None,rows,1,{'out_dir':tmp_path,'company':'example'})
    assert calls==[True]
    assert page.locator('#address').input_value()=='1 Example Street, Mesa, Arizona 85209, United States'
    assert all(row['verified'] for row in rows)
    assert ctx['_experimental_filler'].questions==ctx['_experimental_filler'].model_calls==0
    assert not page.evaluate('window.sent')


@pytest.mark.parametrize('section',['Work Experience 1','Education 2','References','Please enter your last three employers'])
def test_complete_personal_address_cannot_become_another_entity_address(section):
    f=forms.Field(id=1,kind='text',label='Full address',section=section)
    assert route(f,address_facts()).fact_ids==[]


@pytest.mark.parametrize('help_text',["Provide your employer's address.",'Address of the university.'])
def test_owned_help_can_identify_a_third_party_even_under_personal_information(help_text):
    f=forms.Field(id=1,kind='text',label='Full address',section='Personal Information',help=help_text)
    assert route(f,address_facts()).fact_ids==[]


def test_formatted_address_is_not_a_fuzzy_answer_for_another_subject():
    formatted=[x for x in address_facts() if x.id.endswith('/formatted')]
    field=forms.Field(id=1,kind='text',label='Employer full address')
    assert route(field,formatted).fact_ids==[]


@pytest.mark.parametrize('instructions,source',[
    ('Use this address only if the job is remote.','application_address_lookup'),
    ("Use this job's selected address consistently.",''),
])
def test_complete_address_keeps_unresolved_owner_rules(instructions,source):
    from jobagent.filling.routing import resolve_routed
    f=forms.Field(id=1,kind='text',label='Full address')
    answer=resolve_routed(f,address_facts(instructions,source))
    assert answer is None or answer.value is None
