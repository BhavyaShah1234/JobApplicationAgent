"""Independent behavioral boundaries for post-baseline document repairs."""
from types import SimpleNamespace as NS
import pytest
from jobagent.steps import multi_agent as M
from jobagent.tools import document_review as DR, number_claims as NC

@pytest.mark.parametrize('substantive', [
    'its professional license assertion is unsubstantiated',
    'the patent assertion has no supporting evidence',
    'the security qualification is not established by the source',
])
def test_compound_quantification_and_substantive_complaint_remains_independently_adjudicated(substantive):
    quote='Built Python services under a professional license, reducing processing time.'
    artifact=NS(summary='',roles=[NS(bullets=[NS(text=quote)])])
    finding=M.Finding(agent='experience',severity='error',claim_quote=quote,
        issue='The bullet does not specify the amount of the improvement, and '+substantive+'.')
    demote=getattr(DR,'demote_preferences',lambda findings,_:findings)
    assert demote([finding],artifact)[0].severity=='error'

def test_worded_quantity_does_not_erase_its_rate_or_conflate_a_digit_estimate():
    per_day=NC.metric_tokens('handling millions of concurrent events per day')
    assert per_day
    assert per_day != NC.metric_tokens('handling millions of concurrent events per month')
    assert per_day != NC.metric_tokens('handling 2M concurrent events per day')
