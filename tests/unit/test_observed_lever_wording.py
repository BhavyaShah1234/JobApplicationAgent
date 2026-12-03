"""Observed sourcing/locality/immigration wording keeps source and predicate boundaries."""
import pytest
from jobagent.tools import forms,referrals
from jobagent.filling import locality
from jobagent.filling.facts import Fact
from jobagent.filling.routing import family,resolve_routed,route,personal_facts
from jobagent.filling.planned import PlannedFiller
from test_application_locality import context

REFERRAL='Were you referred by anyone at Example? If so, who?'
CONTACT={'name':'Pat Example','first_name':'Pat','last_name':'Example','email':'pat@example.test'}
CASE=('Will you now, or in the future require Example to commence an immigration case in order to employ you '
      '(for example, H-1B or other employment-based immigration case)?')


def test_conditional_who_referral_uses_real_name_and_email_without_human_or_model():
    field=forms.Field(1,'textarea',REFERRAL,section='REFERRAL')
    result=referrals.answer_for(field,CONTACT,'Example')
    assert result and result['value']=='Pat Example (pat@example.test)' and not result['ask_human']
    agent=PlannedFiller([],lambda _:pytest.fail('existing company contact should suffice'),referral_context={'company':'Example','contact':CONTACT})
    answer=agent.plan([field])[field.id]
    assert answer.value=='Pat Example (pat@example.test)' and agent.questions==0 and agent.model_calls==0


@pytest.mark.parametrize('label',[
    REFERRAL.replace('who?','whom?'),
    'Have you been referred by an employee of Example? If so, who?',
    'Were you referred by someone at Example? If so who? *',
])
def test_conditional_referrer_equivalents_keep_the_complete_real_contact(label):
    result=referrals.answer_for(forms.Field(1,'text',label),CONTACT,'Example')
    assert result and result['value']=='Pat Example (pat@example.test)'


@pytest.mark.parametrize('contact',[{}, {'name':'Pat Example'}])
def test_missing_conditional_referrer_details_are_not_invented(contact):
    result=referrals.answer_for(forms.Field(1,'textarea',REFERRAL),contact,'Example')
    assert result and not result['value'] and result['ask_human']


@pytest.mark.parametrize('label',[
    'Were you referred by a senior government official? If so, who?',
    'Were you interviewed by anyone at Example? If so, who?',
    'Were you supervised by an employee? If so, who?',
    'Who is your current manager?',
])
def test_other_people_questions_do_not_borrow_the_employee_referrer(label):
    assert referrals.answer_for(forms.Field(1,'textarea',label),CONTACT,'Example') is None


@pytest.mark.parametrize('action',['commence','initiate','file','start'])
def test_employment_immigration_case_uses_positive_owner_sponsorship(action):
    question=CASE.replace('commence',action)
    field=forms.Field(2,'radio',question,required=True,options=['Yes.','No.'])
    positive=Fact('sponsor',['Will you now or in the future require sponsorship?'],'Yes','applicant/work_authorization/sponsor')
    authorization=Fact('auth',['Are you legally authorized to work in the United States?'],'Yes','applicant/auth')
    assert family(question)=='immigration_support'
    answer=resolve_routed(field,[authorization,positive])
    assert answer.value=='Yes.' and answer.fact_id==positive.id
    assert resolve_routed(field,[authorization]).value is None


@pytest.mark.parametrize('label',[
    CASE.replace('Will you','Will your spouse'),
    CASE.replace('require','NOT require'),
    CASE.replace('Will you now, or in the future','Have you ever'),
    'Will you require Example to commence a criminal case?',
    'Do you have professional experience filing immigration cases?',
    'Do you require assistance to upload an immigration case to this application?',
])
def test_other_cases_history_and_parties_do_not_gain_sponsorship_inference(label):
    assert family(label)!='immigration_support'


def test_case_defining_opt_paperwork_and_negative_visa_facts_need_specific_evidence():
    field=forms.Field(2,'radio',CASE+' This includes STEM OPT paperwork.',options=['Yes','No'])
    positive=Fact('sponsor',['Will you now or in the future require sponsorship?'],'Yes','applicant/sponsor')
    assert resolve_routed(field,[positive]).value is None
    field.label=CASE
    negative=Fact('sponsor-no',['Will you now or in the future require sponsorship?'],'No','applicant/sponsor')
    assert resolve_routed(field,[negative]).value is None


@pytest.mark.parametrize('label',[
    'Are you currently located in the Chicago area?',
    'Are you currently based in the Chicago area?',
    'Are you presently located in the Chicago metropolitan area?',
])
def test_current_named_city_area_uses_only_explicit_selected_address_policy(label):
    ctx=context('Chicago','Illinois');field=forms.Field(4,'radio',label,options=['Yes.','No - I would need to relocate for this position.'])
    facts=personal_facts(ctx)+locality.declarations(ctx,[field]);decision=resolve_routed(field,facts)
    assert route(field,facts).family=='job_locality' and decision.value=='Yes.'
    assert 'selected application address' in decision.source
    assert next(x.value for x in facts if x.id=='owner.residence.location')=='Tempe, Arizona'
    ctx['_applicant']['application_policies']={}
    assert not any(x.id.startswith(locality.DECLARATION_PREFIX) for x in locality.declarations(ctx,[field]))


@pytest.mark.parametrize('label',[
    'Where are you currently located?',
    'Were you previously located in the Chicago area?',
    'Are you currently located in the Chicago area for tax residence purposes?',
    'Are you currently located in the Chicago area and fluent in French?',
    'Are you currently located in the Chicago area and licensed to practice law?',
    'Are you currently located in the Boston area?',
    'Is your reference currently located in the Chicago area?',
])
def test_new_city_wording_does_not_establish_other_places_people_or_conditions(label):
    ctx=context('Chicago','Illinois');field=forms.Field(4,'radio',label,options=['Yes','No'])
    assert not any(x.id.startswith(locality.DECLARATION_PREFIX) for x in locality.declarations(ctx,[field]))
