"""Explicit application-locality policy uses the selected job address."""
import copy
import pytest

from jobagent.filling import locality
from jobagent.filling.facts import Fact
from jobagent.filling.routing import route,resolve_routed,personal_facts,binding_valid
from jobagent.tools import forms
from test_filling_strategy import world,SourceModel

SAS=('This position is located in Cary, NC and requires you to be in the HQ office in a Hybrid capacity '
     '(minimum of 3 days in the office). Are you local to Cary HQ and able to work in this Hybrid capacity?')


def context(city='Cary',state='North Carolina'):
    return {'_applicant':{'application_policies':{'job_locality_basis':'selected_application_address'},
        'preferences':[{'question':"Able to work on site in the job's location?",'answer':True},
                       {'question':'Remote / hybrid / on-site','answer':{'hybrid':True}}]},
        '_personal_address':{'city':'Tempe','state':'Arizona','country':'United States'},
        '_application_address':{'target':{'city':city,'state':state},'address':{
            'line1':'123 Example Street','city':city,'state':state,'postal_code':'27513','country':'United States'}}}


def field(label=SAS,**kwargs):
    return forms.Field(id=1,kind='select',label=label,required=True,options=['Yes','No'],**kwargs)


@pytest.mark.parametrize('city,state,label',[
    ('Cary','North Carolina',SAS),
    ('Boston','Massachusetts','Are you local to Boston, MA?'),
    ('Olathe','Kansas','Do you live within commuting distance of Olathe, KS?'),
    ('New York','New York','Are you local to New York, NY?'),
    ('Kansas City','Missouri','Are you local to Kansas City, MO?'),
    ('Cary','North Carolina','Are you local to the office?'),
])
def test_opted_in_policy_is_bound_to_selected_city_and_question(city,state,label):
    ctx=context(city,state);f=field(label);facts=personal_facts(ctx)+locality.declarations(ctx,[f])
    r=route(f,facts);d=resolve_routed(f,facts,r)
    assert r.family=='job_locality' and d.value=='Yes'
    assert 'selected application address' in d.source
    assert binding_valid(f,[x for x in facts if x.id==d.fact_id],d.value,r)
    assert next(x.value for x in facts if x.id=='owner.residence.location')=='Tempe, Arizona'


@pytest.mark.parametrize('case', ['disabled','no_address','different_city','different_state','different_code',
                                 'third_party','employment','history','tax','shift','ability_unknown','wrong_named_office',
                                 'language','passport','prefixed_condition'])
def test_postal_address_is_not_an_unconditional_yes(case):
    ctx=context();f=field()
    if case=='disabled':ctx['_applicant']['application_policies']={}
    if case=='no_address':ctx.pop('_application_address')
    if case=='different_city':f=field('Are you local to Boston?')
    if case=='different_state':f=field('Are you local to Cary, South Carolina?')
    if case=='different_code':f=field('Are you local to Cary, SC?')
    if case=='third_party':f=field('Is your reference local to Cary?')
    if case=='employment':f=field(section='Work Experience 1')
    if case=='history':f=field('Have you ever been local to Cary?')
    if case=='tax':f=field('Are you local to Cary for tax residence purposes?')
    if case=='shift':f=field('Are you local to Cary and willing to work overnight shifts?')
    if case=='language':f=field('Are you local to Cary and fluent in French?')
    if case=='passport':f=field('Are you local to Cary and do you have a US passport?')
    if case=='prefixed_condition':f=field('Are you fluent in French and local to Cary?')
    if case=='ability_unknown':ctx['_applicant']['preferences']=[]
    if case=='wrong_named_office':f=field('This position is located in Boston. Are you local to our office?')
    assert not any(x.id.startswith(locality.DECLARATION_PREFIX) for x in locality.declarations(ctx,[f]))
    if locality.question(f.label) and not f.section and case!='third_party':
        assert resolve_routed(f,personal_facts(ctx)+locality.declarations(ctx,[f])).value is None


def test_latest_policy_overrides_an_older_learned_no():
    ctx=context();f=field();old=Fact('old',[f.label],'No','learned:sas:old')
    facts=[old,*locality.declarations(ctx,[f])]
    assert resolve_routed(f,facts).value=='Yes'


def test_a_projected_answer_cannot_cross_into_a_different_contact_row():
    ctx=context();own=field('Are you local to Cary?');facts=locality.declarations(ctx,[own])
    other=field(own.label,section='Reference 1')
    assert resolve_routed(other,facts).value is None


@pytest.mark.parametrize('source',['applicant','learned'])
def test_original_enforces_the_same_selected_address_policy(source):
    from jobagent.steps import apply
    ctx=context();f=field();answers={f.id:apply.Answer(id=f.id,value='No',source=source)}
    apply.enforce([f],answers,ctx,lambda _:None)
    assert answers[f.id].value=='Yes' and not answers[f.id].ask_human


def test_fresh_human_override_is_preserved():
    from jobagent.steps import apply
    ctx=context();f=field();answers={f.id:apply.Answer(id=f.id,value='No',source='human')}
    apply.enforce([f],answers,ctx,lambda _:None)
    assert answers[f.id].value=='No'


@pytest.mark.parametrize('strategy',['experimental','adaptive','original'])
def test_native_locality_only_page_prepares_address_once_and_stops_before_submit(world,monkeypatch,strategy):
    from jobagent.steps import apply
    ctx=context();world.data.update(ctx['_applicant']);calls=[]
    world.setup(f'<h1>Application</h1><label>{SAS}<select id=local required><option>No</option><option>Yes</option></select></label>'
                '<button onclick="window.sent=true">Submit application</button><script>window.sent=false</script>')
    monkeypatch.setattr(apply,'match_entries',lambda *args:{})
    def prepare(current,out_dir,model,log):
        calls.append(out_dir);current['_application_address']=copy.deepcopy(ctx['_application_address'])
        current['_personal_address']=copy.deepcopy(ctx['_personal_address'])
        return current['_application_address']
    monkeypatch.setattr(apply.application_address,'prepare',prepare)
    if strategy=='original':
        monkeypatch.setattr(apply,'plan',lambda todo,*args,**kwargs:({f.id:apply.Answer(id=f.id,value='No',source='applicant') for f in todo},[]))
        monkeypatch.setattr(apply,'check',lambda *args,**kwargs:None)
    result=apply.run(world.page,world.job,'fixture',model=SourceModel(),filling_strategy=strategy,log=lambda _:None)
    assert result['state']=='review',result.get('blockers')
    assert world.page.locator('#local').input_value()=='Yes'
    assert len(calls)==1
    assert world.page.evaluate('window.sent') is False
