"""Three separate disability checkboxes honor an explicit refusal without inferring a trait."""
from jobagent.filling.facts import Fact
from jobagent.filling.planned import PlannedFiller
from jobagent.filling.privacy import checkbox_facts
from jobagent.tools.forms import Field


def fields():
    return [Field(i,'checkbox',label,section='Please check one of the boxes below:') for i,label in enumerate([
        'Yes, I have a disability, or have had one in the past',
        'No, I do not have a disability and have not had one in the past',
        'I do not want to answer'])]


def owner(value='Prefer not to say'):
    return Fact('privacy',['Disability status'],value,'applicant/self_identification/Disability status/answer')


def test_cc305_projects_only_control_states_and_retains_owner_policy_provenance():
    fs=fields();facts=[owner()];derived=checkbox_facts(fs,facts)
    assert [x.value for x in derived]==['No','No','Yes']
    assert all(x.policy_fact_id==facts[0].id and x.target_key and 'no trait inferred' in x.policy_context for x in derived)
    def forbidden(*a,**kw):raise AssertionError('Nondisclosure preference is already known')
    filler=PlannedFiller(facts+derived,forbidden,model=object());filler.invoke=forbidden
    answers=filler.plan(fs)
    assert [answers[f.id].value for f in fs]==['No','No','Yes']
    assert filler.model_calls==filler.questions==0


def test_incomplete_or_cross_frame_groups_are_not_guessed():
    assert checkbox_facts(fields()[1:],[owner()])==[]
    fs=fields();fs[0].frame=1
    assert checkbox_facts(fs,[owner()])==[]
    fs=fields();fs[1].section='Another question'
    assert checkbox_facts(fs,[owner()])==[]


def test_a_factual_no_or_stale_learned_refusal_does_not_trigger_privacy_projection():
    assert checkbox_facts(fields(),[owner('No')])==[]
    stale=Fact('old',['Disability status'],'Prefer not to say','learned:fixture:Disability status')
    assert checkbox_facts(fields(),[stale])==[]
