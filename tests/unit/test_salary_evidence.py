"""Salary rules need actual numbers, never a plausible explanation from a model."""
import pytest

from jobagent.filling.facts import Fact
from jobagent.filling.planned import PlannedFiller,Mapping,Mappings,Supported
from jobagent.filling.routing import route,resolve_routed,binding_valid,personal_facts
from jobagent.filling.salary import valid_value,amounts
from jobagent.tools.forms import Field


Q='What is your desired salary for this role?'
RULE=Fact('salary-rule',['Desired salary'],'','applicant/preferences/Desired salary/answer',
    instructions="The job description's range; if none, the median for this role in the job's county.",tools=['web_search'])


def field(label=Q):return Field(0,'text',label,required=True)


def test_exact_saved_company_salary_without_a_dynamic_rule_needs_no_model():
    known=Fact('learned:fixture:'+Q,[Q],'135980','learned:fixture:'+Q)
    def forbidden(*a,**kw):raise AssertionError('Saved amount already supplied')
    filler=PlannedFiller([known],forbidden,model=object());filler.invoke=forbidden
    d=filler.plan([field()])[0]
    assert d.value=='135980' and d.fact_id==known.id and filler.model_calls==filler.questions==0


def test_current_jd_median_rule_overrides_an_old_company_only_amount():
    known=Fact('learned:fixture:'+Q,[Q],'135980','learned:fixture:'+Q)
    r=route(field(),[RULE,known])
    assert r.fact_ids==[RULE.id]
    assert resolve_routed(field(),[RULE,known],r).value is None


@pytest.mark.parametrize('value',[
    'The JD does not specify pay; approximately $110,000 per year.',
    '110000 based on market research', 'approximately 110000', '100,000 - 90,000',
])
def test_prose_and_reversed_ranges_are_not_salary_values(value):
    assert not valid_value(value)


@pytest.mark.parametrize('value',['135980','$120,000 - $150,000','USD 120000 to 150000 per year','100k–125k'])
def test_concise_amounts_and_ranges_are_valid(value):assert valid_value(value)


@pytest.mark.parametrize('value',['5000 month','5000 mo','7500 monthly'])
def test_month_word_is_not_a_million_suffix(value):
    assert valid_value(value)
    assert amounts(value)==(int(value.split()[0]),)


def test_published_raw_range_is_preferred_when_it_is_already_a_valid_amount():
    ctx={'_jd':{'pay_range':{'min':125000.0,'max':165000.0,'currency':'USD','period':'year',
                           'raw':'$125,000 - $165,000 a year'}}}
    pay=next(x for x in personal_facts(ctx) if x.id=='jd.job.pay_range')
    assert resolve_routed(field(),[RULE,pay]).value==ctx['_jd']['pay_range']['raw']


def test_a_rule_without_research_cannot_prove_even_a_plausible_number():
    f=field();r=route(f,[RULE])
    assert resolve_routed(f,[RULE]).value is None
    assert not binding_valid(f,[RULE],'110000',r)
    filler=PlannedFiller([RULE],lambda _: {},model=object())
    def fake(schema,*a,**kw):
        assert schema is Mappings
        return Mappings(mappings=[Mapping(field_id=0,fact_id=RULE.id,value='110000')])
    filler.invoke=fake
    assert filler.plan([f],allow_human=False)[0].value is None


def test_a_published_range_must_be_cited_with_the_owner_rule():
    pay=next(x for x in personal_facts({'_jd':{'pay_range':{
        'min':120000,'max':150000,'currency':'USD','period':'year'}}}) if x.id=='jd.job.pay_range')
    f=field();r=route(f,[RULE,pay])
    assert binding_valid(f,[RULE,pay],'USD 120000 - 150000',r)
    d=resolve_routed(f,[RULE,pay])
    assert d.value=='USD 120000 - 150000 year' and RULE.id in d.fact_id and pay.id in d.fact_id
    assert not binding_valid(f,[pay],'USD 120000 - 150000',r)
    assert not binding_valid(f,[RULE,pay],'USD 190000 - 210000',r)
    assert not binding_valid(f,[RULE,pay],'EUR 120000 - 150000',r)
    annual=field('What is your desired annual salary?')
    hourly=Fact(pay.id,pay.aliases,'USD 50 - 65 hour',pay.source,authority='document')
    assert not binding_valid(annual,[RULE,hourly],'50 - 65',route(annual,[RULE,hourly]))


def test_a_lookup_result_has_to_contain_the_amount_that_is_being_claimed():
    looked=Fact('lookup:web:county salary',[],'Software engineer county median salary USD 135980.',
                'lookup:web:county salary',record=True,authority='lookup')
    f=field();r=route(f,[RULE]);r.fact_ids.append(looked.id)
    assert binding_valid(f,[RULE,looked],'135980',r)
    assert not binding_valid(f,[RULE,looked],'110000',r)


def test_an_existing_literal_prose_answer_does_not_bypass_the_format_guard():
    bad=Fact('old',[Q],'The expected pay is $110000.','applicant/preferences/old')
    assert resolve_routed(field(),[bad]).value is None
