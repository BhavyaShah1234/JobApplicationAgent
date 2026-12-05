"""The native filler replaces stale demographic/sponsorship selections."""
import pytest
import json

from jobagent.steps import apply
from jobagent.tools import forms
from test_filling_strategy import world, SourceModel


def test_native_filler_renders_availability_components_from_one_owner_rule_without_model(world):
    from jobagent.filling.facts import compile_facts
    from jobagent.filling.planned import PlannedFiller
    world.setup('''<h1>Application</h1><fieldset><legend>Extra Information</legend>
      <label>Earliest Available Date Month<select required><option selected>January</option><option>December</option></select></label>
      <label>Earliest Available Date Day<select required><option selected>18</option><option>7</option></select></label>
      <label>Earliest Available Date Year<select required><option selected>2027</option><option>2026</option></select></label>
      </fieldset><button type=button onclick="window.sent++">Submit</button><script>window.sent=0</script>''')
    world.page.goto('https://fixture.test/apply')
    facts=compile_facts({'preferences':[{'question':'Earliest start date','answer':'',
        'instructions':"The coming Monday's date; in a list, 'immediately'."}]},'', '2026-12-04')
    def unknown(*args,**kwargs):pytest.fail('The owner rule and clock fully determine these components')
    filler=PlannedFiller(facts,unknown,unknown)
    result=filler.fill(world.page)
    assert result['state']=='review',result['blockers']
    assert [f.value for f in forms.read_page(world.page).fields]==['December','7','2026']
    assert world.page.evaluate('window.sent')==0


def test_native_date_component_hitl_answers_are_used_when_no_availability_rule_exists(world):
    from jobagent.filling.planned import PlannedFiller
    world.setup('''<h1>Application</h1><fieldset><legend>Extra Information</legend>
      <label>Earliest Available Date Month<select required><option value="" selected></option><option>December</option></select></label>
      <label>Earliest Available Date Day<select required><option value="" selected></option><option>7</option></select></label>
      <label>Earliest Available Date Year<select required><option value="" selected></option><option>2026</option></select></label>
      </fieldset><button type=button onclick="window.sent++">Submit</button><script>window.sent=0</script>''')
    world.page.goto('https://fixture.test/apply');asked=[]
    def answer(questions):
        asked.extend(questions)
        values={'Month':'December','Day':'7','Year':'2026'}
        return {str(q['id']):values[q['label'].split()[-1]] for q in questions}
    filler=PlannedFiller([],answer)
    result=filler.fill(world.page)
    assert result['state']=='review',result['blockers']
    assert len(asked)==3 and filler.batches==1
    assert [f.value for f in forms.read_page(world.page).fields]==['December','7','2026']
    assert world.page.evaluate('window.sent')==0


@pytest.mark.parametrize('initial',['','Prefer'])
@pytest.mark.parametrize('refusal',['I do not wish to answer','Do not wish to disclose',None])
def test_searchable_grid_refusal_clears_stale_query_and_selects_only_an_offered_refusal(world,initial,refusal):
    from jobagent.tools import forms
    options=['Male','Female']+([refusal] if refusal else [])
    html='''<h1>Application</h1><label for=gender>Gender</label>
      <input id=gender role=combobox aria-haspopup=grid aria-controls=choices aria-expanded=false required>
      <div id=choices role=grid hidden></div><button type=button onclick="window.sent++">Submit</button>
      <script>window.sent=0;window.selected='';const input=document.querySelector('#gender'),menu=document.querySelector('#choices');
      const choices=__OPTIONS__;
      function render(){menu.innerHTML='';for(const text of choices.filter(s=>s.toLowerCase().includes(input.value.toLowerCase()))){
        const row=document.createElement('div');row.setAttribute('role','row');const cell=document.createElement('div');
        cell.setAttribute('role','gridcell');cell.setAttribute('aria-selected','false');cell.textContent=text;
        cell.onclick=()=>{input.value=text;window.selected=text;menu.hidden=true;input.setAttribute('aria-expanded','false')};
        row.append(cell);menu.append(row)}}
      input.value=__INITIAL__;input.onclick=()=>{menu.hidden=false;input.setAttribute('aria-expanded','true');render()};
      input.oninput=render;</script>'''.replace('__OPTIONS__',json.dumps(options)).replace('__INITIAL__',json.dumps(initial))
    world.setup(html);world.page.goto('https://fixture.test/apply')
    view=forms.read_page(world.page);field=next(f for f in view.fields if f.label=='Gender')
    if refusal:
        assert forms.fill_field(world.page,view,field,'Prefer not to say',{},strict=True)==refusal
        assert world.page.evaluate('window.selected')==refusal
    else:
        with pytest.raises(forms.UnavailableOption):forms.fill_field(world.page,view,field,'Prefer not to say',{},strict=True)
        assert world.page.locator('#gender').input_value()=='' and world.page.evaluate('window.selected')==''
    assert world.page.evaluate('window.sent')==0


@pytest.mark.parametrize('strategy',['experimental','adaptive'])
def test_native_filler_honors_privacy_and_sponsorship_without_submitting(world,strategy):
    labels=['Gender','Race / ethnicity','Hispanic or Latino?','Veteran status','Disability status',
            'Do you require visa sponsorship?']
    world.data['preferences']=[{'question':label,'answer':'Yes' if i==5 else 'Prefer not to say'}
                               for i,label in enumerate(labels)]
    refusal=["I don't wish to answer",'Decline to self-identify','Prefer not to say',
             'I choose not to disclose','I do not want to answer','Yes']
    wrong=['Male','Asian','No','Not a veteran','No','No']
    fields=''.join(f'<label>{label}<select id="q{i}" required><option selected>{wrong[i]}</option>'
                   f'<option>{refusal[i]}</option></select></label>' for i,label in enumerate(labels))
    world.setup('<h1>Application</h1>'+fields+
        '<button onclick="window.sent++">Submit application</button><script>window.sent=0</script>')
    result=apply.run(world.page,world.job,'fixture',model=SourceModel(),
                     filling_strategy=strategy,log=lambda _:None)
    assert result['state']=='review',result.get('blockers')
    assert [world.page.locator(f'#q{i}').input_value() for i in range(6)]==refusal
    assert world.page.evaluate('window.sent')==0


@pytest.mark.parametrize('strategy', ['experimental', 'adaptive'])
def test_optional_eeo_selects_choose_opt_out_instead_of_clearing_the_placeholder(world, strategy):
    world.data['preferences'] = [
        {'question': label, 'answer': 'Prefer not to say'} for label in ('Gender', 'Race')]
    world.setup('''<h1>EEO</h1><fieldset><legend>Voluntary Information</legend>
        <label>Gender<select id=gender><option value="" disabled selected>— Make a Selection —</option>
          <option value=M>Male</option><option value=F>Female</option><option value=O>Opt Out</option></select></label>
        <label>Race<select id=race><option value="" disabled selected>— Make a Selection —</option>
          <option value=A>Asian</option><option value=O>Opt Out</option></select></label></fieldset>
        <button onclick="window.sent++">Submit application</button><script>window.sent=0</script>''')
    result = apply.run(world.page, world.job, 'fixture', model=SourceModel(),
                       filling_strategy=strategy, log=lambda _: None)
    assert result['state'] == 'review', result.get('blockers')
    assert world.page.locator('#gender').input_value() == 'O'
    assert world.page.locator('#race').input_value() == 'O'
    assert world.page.evaluate('window.sent') == 0


@pytest.mark.parametrize('strategy', ['experimental', 'adaptive'])
def test_optional_disability_selects_the_punctuated_refusal(world, strategy):
    world.data['self_identification'] = [
        {'question': 'Disability status', 'answer': 'Prefer not to say'}]
    world.setup(
        '<h1>Preliminary questions</h1><fieldset><legend>Do you have (or have a history/record of having) a disability? (definitions)</legend>'
        '<label><input type=radio name=disability value=yes>Yes, I have a disability, or have had one in the past.</label>'
        '<label><input type=radio name=disability value=no>No, I do not have a disability and have not had one in the past.</label>'
        '<label><input type=radio name=disability value=decline>I do not want to answer.</label></fieldset>'
        '<button onclick="window.sent++">Submit application</button><script>window.sent=0</script>')
    result = apply.run(world.page, world.job, 'fixture', model=SourceModel(),
                       filling_strategy=strategy, log=lambda _: None)
    assert result['state'] == 'review', result.get('blockers')
    assert world.page.locator('input[name=disability]:checked').count() == 1
    assert world.page.locator('input[name=disability]:checked').input_value() == 'decline'
    assert world.page.evaluate('window.sent') == 0
