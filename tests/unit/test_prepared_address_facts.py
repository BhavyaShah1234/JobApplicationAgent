"""Concrete verified address components should not need a model or escape record scope."""
import pytest
from jobagent.filling.facts import compile_facts, resolve
from jobagent.filling.planned import PlannedFiller
from jobagent.tools.forms import Field


def facts(*,source='application_address_lookup',instructions="Use this job's selected address consistently."):
    return compile_facts({'address':[{'question':'Current address','source':source,'instructions':instructions,
        'answer':{'line1':'1 Example Street','line2':'','city':'Mesa','state':'Arizona','country':'United States','postal_code':'85209'}}]},'')


@pytest.mark.parametrize('caption',['ZIP Code','ZIP','Postal Code','Zip / Postal Code','Postal / Zip Code','Post Code','Pincode'])
@pytest.mark.parametrize('kind',['text','tel'])
def test_current_generated_postal_code_resolves_without_model_or_question(caption,kind):
    field=Field(id=1,label=caption,kind=kind,section='Personal Information',required=True)
    agent=PlannedFiller(facts(),lambda *_:pytest.fail('The current generated address is known'))
    answer=agent.plan([field])[1]
    assert answer.value=='85209' and answer.fact_id.endswith('/postal_code')
    assert agent.questions==agent.model_calls==0


@pytest.mark.parametrize('section',['Education History 2','Employment History 1','References','Please enter your last three employers'])
def test_generated_personal_zip_is_not_the_school_employer_or_reference_zip(section):
    field=Field(id=1,label='Zip / Postal Code',kind='text',section=section)
    assert resolve(field,facts()).value is None


@pytest.mark.parametrize('source,instructions',[
    ('',"Use this job's selected address consistently."),
    ('application_address_lookup','Use this address only if the job is remote.'),
    ('application_address_lookup','Leave blank unless the employer requests it.'),
])
def test_only_the_exact_internal_lookup_annotation_is_nonconditional(source,instructions):
    field=Field(id=1,label='Postal Code',kind='text',section='Personal Information')
    assert resolve(field,facts(source=source,instructions=instructions)).value is None
