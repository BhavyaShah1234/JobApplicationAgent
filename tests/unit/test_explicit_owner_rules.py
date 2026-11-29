"""Typed source guards preserve explicit owner amounts and intentional field clearing."""
from dataclasses import replace

import pytest

from jobagent.filling.facts import Fact
from jobagent.filling.planned import PlannedFiller
from jobagent.filling.routing import route,resolve_routed,binding_valid
from jobagent.tools.forms import Field


def salary_rule(instructions,value=''):
    return Fact('salary-rule',['Desired salary'],value,'applicant/preferences/Desired salary/answer',instructions=instructions)


@pytest.mark.parametrize('instructions,value,expected',[
    ('Use 125000.','','125000'),
    ('Enter "125000".','90000','125000'),
    ('Answer "$125,000".','','$125,000'),
])
def test_explicit_salary_amount_instruction_needs_no_model_or_human(instructions,value,expected):
    f=Field(0,'text','Desired salary',required=True);fact=salary_rule(instructions,value)
    def forbidden(*a,**kw):raise AssertionError('The owner already supplied an unconditional amount')
    filler=PlannedFiller([fact],forbidden,model=object());filler.invoke=forbidden
    d=filler.plan([f])[0]
    assert (d.value,d.fact_id)==(expected,fact.id)
    assert filler.model_calls==filler.questions==0
    assert binding_valid(f,[fact],d.value,route(f,[fact]))


@pytest.mark.parametrize('instructions',[
    'Use 125000 if the posting has no salary.',
    'Use "125000 based on the median".',
    'Use the median for this role in the county.',
])
def test_conditional_or_researched_salary_instruction_is_not_a_number(instructions):
    f=Field(0,'text','Desired salary',required=True);fact=salary_rule(instructions)
    assert resolve_routed(f,[fact]).value is None
    assert not binding_valid(f,[fact],'125000',route(f,[fact]))


def test_explicit_salary_rule_preserves_its_pay_period():
    f=Field(0,'text','Desired annual salary',required=True)
    fact=salary_rule('Use "$5000 per month".')
    assert resolve_routed(f,[fact]).value is None
    assert not binding_valid(f,[fact],'5000',route(f,[fact]))


def test_conflicting_explicit_salary_rules_require_clarification():
    f=Field(0,'text','Desired salary',required=True)
    facts=[salary_rule('Use 125000.'),replace(salary_rule('Use 150000.'),id='other-rule')]
    assert resolve_routed(f,facts).value is None


def profile_clear(value='',instructions='Leave blank.'):
    return Fact('clear-portfolio',['Portfolio'],value,'applicant/links/Portfolio/answer',instructions=instructions)


@pytest.mark.parametrize('value',['','https://old.example.test'])
def test_explicit_clear_applies_to_a_matching_optional_profile_field(value):
    f=Field(0,'url','Portfolio',value='https://old.example.test');fact=profile_clear(value)
    d=resolve_routed(f,[fact]);assert (d.value,d.fact_id)==('',fact.id)
    assert binding_valid(f,[fact],'',route(f,[fact]))


@pytest.mark.parametrize('instructions',['','Leave blank if the employer allows it.'])
def test_unknown_or_conditional_empty_profile_answer_cannot_erase_prefill(instructions):
    f=Field(0,'url','Portfolio',value='https://old.example.test');fact=profile_clear(instructions=instructions)
    assert resolve_routed(f,[fact]).value is None
    assert not binding_valid(f,[fact],'',route(f,[fact]))


def test_another_persons_clear_rule_cannot_erase_the_applicants_profile():
    f=Field(0,'url','Portfolio',value='https://old.example.test')
    fact=replace(profile_clear(),section='Reference 1')
    assert resolve_routed(f,[fact]).value is None
    assert not binding_valid(f,[fact],'',route(f,[fact]))


def test_profile_clear_cannot_silently_satisfy_a_required_field():
    f=Field(0,'url','Portfolio',required=True);fact=profile_clear()
    assert resolve_routed(f,[fact]).value is None
    assert not binding_valid(f,[fact],'',route(f,[fact]))


def test_clear_rule_does_not_override_a_conflicting_exact_saved_link():
    f=Field(0,'url','Portfolio')
    facts=[profile_clear(),Fact('saved-link',['Portfolio'],'https://current.example.test','applicant/links/Portfolio2/answer')]
    assert resolve_routed(f,facts).value is None


def test_clearing_one_platform_does_not_clear_a_question_accepting_another():
    f=Field(0,'url','LinkedIn or GitHub')
    facts=[Fact('clear-linkedin',['LinkedIn'],'','applicant/links/LinkedIn/answer',instructions='Leave blank.'),
           Fact('github',['GitHub'],'https://github.com/casey','applicant/links/GitHub/answer')]
    d=resolve_routed(f,facts)
    assert (d.value,d.fact_id)==(facts[1].value,facts[1].id)


def test_current_profile_pay_rule_precedes_old_company_amount_with_confirmation_notes():
    f=Field(0,'text','Desired salary')
    policy=salary_rule("The job description's range; if none, the median for this role in the job's county.")
    old=Fact('learned:fixture:salary',['Desired salary'],'135980','learned:fixture:salary',
             instructions='Owner-confirmed value. Do not invent another value.')
    pay=Fact('jd.job.pay_range',['Pay range'],'$120000 - $150000 per year','jd.json',authority='document')
    d=resolve_routed(f,[policy,old,pay])
    assert d.value==pay.value and old.id not in d.fact_id
