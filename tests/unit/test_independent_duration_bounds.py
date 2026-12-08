"""Do not confuse percentage targets, references and asserted duration changes."""
import pytest
from jobagent.tools import metric_direction as MD

@pytest.mark.parametrize('text', [
    'Optimized deployment without downtime and reduced computation time by 300%.',
    'Not only reduced computation time by 300%, but also improved throughput.',
    'Solved a previously impossible scheduling problem by reducing runtime by 300%.',
    'Delivered a "300% reduction in runtime" for the service.',
])
def test_unrelated_negative_words_or_quotation_do_not_waive_an_asserted_impossible_result(text):
    assert MD.contradictions(text)

@pytest.mark.parametrize('text', [
    'Reduced runtime to 200% of the target from 400%.',
    'Prevented a bad report that said we were reducing response time by 400%.',
    'Rejected a claim that response time was reduced by 400%.',
    'Documented why "reduced runtime by 300%" is impossible.',
    'Reduced latency by 75% and improved throughput by 300%.',
])
def test_actual_targets_and_explicit_nonclaim_references_remain_valid(text):
    assert MD.contradictions(text) == []


@pytest.mark.parametrize('text,invalid', [
    ('Reduced runtime by 300% to improve responsiveness.', True),
    ('Runtime was reduced by 300% of the target budget from 400% of that budget.', False),
    ('I didn’t reduce runtime by 300%; I corrected a false claim.', False),
])
def test_reduction_purpose_reference_and_unicode_negation_keep_their_meaning(text,invalid):
    assert bool(MD.contradictions(text)) is invalid
