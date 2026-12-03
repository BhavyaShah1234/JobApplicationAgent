"""The real planner refuses unrelated tenure evidence even if both models accept it."""
from types import SimpleNamespace

import pytest

from jobagent.filling.facts import Fact
from jobagent.filling.planned import PlannedFiller, Mappings, Mapping, Supported
from jobagent.tools import forms


LABEL = 'How many months of experience do you have in Docker and Kubernetes?'


@pytest.mark.parametrize('quoted_only', [False, True])
def test_unsupported_technology_tenure_asks_instead_of_accepting_a_model_estimate(quoted_only):
    facts = [Fact('overall', ['Years of relevant experience'], '5', 'applicant/overall'),
             Fact('volunteer', ['Experience working or volunteering with Christian churches or non-profits'],
                  'Yes', 'applicant/volunteering')]
    asked = []
    schemas = []

    class Model:
        model_name = 'synthetic-adversarial-planner'
        callbacks = []

        def with_structured_output(self, schema, **kwargs):
            def invoke(messages, **invoke_kwargs):
                schemas.append(schema)
                if schema is Mappings:
                    return Mappings(mappings=[Mapping(field_id=1, value='36',
                        fact_ids=[] if quoted_only else ['overall', 'volunteer'],
                        source='resume' if quoted_only else '',
                        quote='Required: 36 months with Docker and Kubernetes.' if quoted_only else '')])
                assert schema is Supported
                return Supported(supported_ids=[1])  # Deliberately rubber-stamps the bad proposal.
            return SimpleNamespace(invoke=invoke)

    def ask(fields):
        asked.extend(fields)
        return {'1': '12'}  # Synthetic private answer, not a real applicant claim.

    filler = PlannedFiller(facts, ask, model=Model(), narrative_sources={
        'resume': 'Required: 36 months with Docker and Kubernetes.'})
    result = filler.plan([forms.Field(1, 'number', LABEL, required=True)])
    assert [f['label'] for f in asked] == [LABEL]
    assert result[1].value == '12'
    assert result[1].source == 'human'
    assert Mappings in schemas


def test_exact_private_tenure_answer_needs_no_model_or_new_question():
    fact = Fact('application.answer.1', [LABEL], '12', 'private same-job answer')
    def ask(_):
        pytest.fail('The exact saved answer should be reused')
    filler = PlannedFiller([fact], ask)
    decision = filler.plan([forms.Field(1, 'number', LABEL, required=True)])[1]
    assert decision.value == '12'
    assert decision.fact_id == fact.id
