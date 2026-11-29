"""An adjacent generic sourcing follow-up belongs to its actual parent category."""
import pytest
from jobagent.filling.facts import Fact
from jobagent.filling.planned import PlannedFiller
from jobagent.tools import referrals, forms

CONTACT={'name':'Example Employee','email':'employee@example.test'}


def fields(value='Employee Referral', *, boundary=''):
    parent=forms.Field(id=0,kind='combobox',label='How did you hear about this job?',section='Personal Information',
                       options=['Employee Referral','Company Website','Other'],options_state='complete',value=value)
    child=forms.Field(id=1,kind='text',label='Additional Details',section='Personal Information',required=True)
    if boundary=='frame':child.frame=1
    if boundary=='section':child.section='Salary information'
    result=[parent,child]
    if boundary=='gap':result.insert(1,forms.Field(id=2,kind='text',label='Favorite food',section='Personal Information'))
    referrals.contextualize(result)
    return parent,child


def test_actual_referral_details_override_a_stale_other_source_answer_without_model_or_hitl():
    parent,child=fields()
    old=Fact('learned:amphenol:Additional Details',['Additional Details'],'Company careers website','learned:amphenol:Additional Details')
    other=Fact('applicant/sourcing/other',['Source details when Other is chosen'],'Company careers website','applicant/sourcing/other')
    agent=PlannedFiller([old,other],lambda *_:pytest.fail('Matching contact already exists'),
                        referral_context={'company':'Amphenol','contact':CONTACT})
    got=agent.plan([parent,child])[1]
    assert got.value=='Referred by employee: Example Employee (employee@example.test)'
    assert got.source=='saved referral policy'
    assert agent.questions==agent.model_calls==0


@pytest.mark.parametrize('boundary',['frame','section','gap'])
def test_similar_generic_details_outside_the_adjacent_source_remain_unclassified(boundary):
    _,child=fields(boundary=boundary)
    assert not child.source_followup
    assert referrals.answer_for(child,CONTACT,'Amphenol') is None


def test_missing_referrer_cannot_turn_other_explanation_into_employee_details():
    _,child=fields()
    got=referrals.answer_for(child,{},'Amphenol')
    assert got['ask_human'] and not got['value']


def test_selected_other_without_referrer_has_a_consistent_careers_site_description():
    _,child=fields('Other')
    assert referrals.answer_for(child,{},'Amphenol')['value']=='Company careers website'
