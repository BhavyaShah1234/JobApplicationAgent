"""A positive visa need entails named now-or-future support; a negative does not."""
import pytest
from jobagent.filling.facts import Fact
from jobagent.filling.routing import resolve_routed
from jobagent.tools.forms import Field
from test_ip_ownership_routing import AUTHORIZED, now, future, owner

Q='Will you now, or in the future, require Company sponsorship or assistance to obtain or maintain authorization to work in the United States?'

def field(label=Q):
    return Field(0,'radio',label,required=True,options=['Yes','No'])

@pytest.mark.parametrize('current,later',[('Yes','Yes'),('Yes','No'),('No','Yes')])
def test_positive_either_period_entails_named_combined_support(current,later):
    d=resolve_routed(field(),[AUTHORIZED,now(current),future(later)])
    assert d.value=='Yes' and 'sponsorship' in d.fact_id and AUTHORIZED.id not in d.fact_id


def test_all_negative_visa_answers_leave_broader_support_unknown():
    assert resolve_routed(field(),[AUTHORIZED,now('No'),future('No')]).value is None


@pytest.mark.parametrize('suffix',[' (Yes/No)',' [Yes / No]',' Yes or No', ' (Yes/No) *'])
def test_answer_legend_is_not_a_negated_question(suffix):
    d=resolve_routed(field(Q+suffix),[now('Yes'),future('No')])
    assert d.value=='Yes' and 'sponsorship' in d.fact_id


def test_legend_does_not_erase_actual_negation_or_change_negative_evidence():
    assert resolve_routed(field(Q.replace('require','NOT require')+' (Yes/No)'),[now('Yes')]).value is None
    assert resolve_routed(field(Q+' (Yes/No)'),[now('No'),future('No')]).value is None


def test_applicant_answer_legends_do_not_trigger_the_negation_guard_either():
    fact=Fact('sponsor',['Will you now require sponsorship? (Yes/No)'],'Yes','applicant/sponsor')
    d=resolve_routed(field(Q+' (Yes/No)'),[fact])
    assert d.value=='Yes' and d.fact_id==fact.id


def test_upload_help_is_not_work_permission_support():
    from jobagent.filling.routing import family
    assert family('Do you need help to get your visa documents uploaded to this application?')!='immigration_support'


@pytest.mark.parametrize('label',[
    'Do you now require employer sponsorship or assistance to obtain work authorization?',
    'Will you in the future require employer sponsorship or assistance to obtain work authorization?',
    'Will you now or in the future NOT require employer sponsorship or assistance to obtain work authorization?',
    'Will you now or in the future require employer sponsorship or assistance to obtain work authorization? This includes OPT documentation.',
])
def test_other_timeframes_negation_or_opt_definitions_do_not_shortcut(label):
    assert resolve_routed(field(label),[now('Yes'),future('Yes')]).value is None


def test_explicit_support_no_keeps_precedence_over_broader_yes():
    own=owner('support-no',[Q],'No')
    d=resolve_routed(field(),[own,now('Yes'),future('Yes')])
    assert d.value=='No' and d.fact_id==own.id


def test_conflicting_same_period_declarations_do_not_shortcut():
    other=Fact('second',['Will you now require sponsorship?'],'No','applicant/second')
    assert resolve_routed(field(),[now('Yes'),other]).value is None


@pytest.mark.parametrize('current,later,combined',[('Yes','No','No'),('No','No','Yes')])
def test_inconsistent_combined_and_individual_periods_need_clarification(current,later,combined):
    both=Fact('combined',['Will you now or in the future require sponsorship?'],combined,'applicant/combined')
    assert resolve_routed(field(),[now(current),future(later),both]).value is None


@pytest.mark.parametrize('source,section',[('learned:other-company:sponsorship',''),('applicant/reference','Reference 1')])
def test_other_company_or_person_cannot_supply_the_positive(source,section):
    wrong=Fact('wrong',['Will you now require sponsorship?'],'Yes',source,section=section)
    assert resolve_routed(field(),[wrong]).value is None


def test_original_enforcer_uses_the_positive_implication():
    from jobagent.steps.apply import Answer,enforce
    f=field();answers={0:Answer(id=0,value='',source='none',ask_human=True)}
    profile={'work_authorization':[{'question':'Will you now require sponsorship?','answer':False},
                                  {'question':'Will you in the future require sponsorship?','answer':True}]}
    enforce([f],answers,{'_applicant':profile,'_jd':{'company':'fixture'}},lambda _:None)
    assert answers[0].value=='Yes' and not answers[0].ask_human


def test_original_classic_combined_visa_question_keeps_its_or_rule():
    from jobagent.steps.apply import Answer,enforce
    f=field('Will you now or in the future require sponsorship?')
    answers={0:Answer(id=0,value='No',source='applicant')}
    profile={'work_authorization':[{'question':'Will you now require sponsorship?','answer':False},
                                  {'question':'Will you in the future require sponsorship?','answer':True}]}
    enforce([f],answers,{'_applicant':profile,'_jd':{'company':'fixture'}},lambda _:None)
    assert answers[0].value=='Yes' and not answers[0].ask_human
