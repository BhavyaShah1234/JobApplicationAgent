"""Reviewer preferences become suggestions only when the exact artifact proves it; real defects stay errors."""
import pytest

from jobagent.steps import multi_agent as M
from jobagent.tools import document_review as DR, tailor as T

BULLET = 'Led a Python project to integrate user feedback, cutting iteration time.'
NO_RESULT = 'Worked on the platform with the team.'
SUMMARY = "Software Engineer with strong Python skills. Committed to advancing NVIDIA's mission of accelerated computing."
MIXED = "Software Engineer. Committed to NVIDIA's mission as a member of the NVIDIA team for 5 years."


def finding(agent, issue, quote='', severity='error'):
    return M.Finding(agent=agent, issue=issue, severity=severity, claim_quote=quote)


def filled(summary=SUMMARY, *bullet_lists):
    roles = [T.FillRole.model_construct(role=i, bullets=[T.FillBullet.model_construct(text=x, duties=[], original=None, estimated=[]) for x in texts])
             for i, texts in enumerate(bullet_lists or ([BULLET, NO_RESULT],))]
    return T.Filled.model_construct(summary=summary, skills=[], notes='', roles=roles)


@pytest.mark.parametrize('issue', [
    'The bullet does not specify the amount by which iteration time was cut.',
    'It lacks a measurable outcome: fails to quantify the improvement or give a baseline.',
])
def test_an_amount_request_on_an_exactly_bound_bullet_that_states_its_result_is_only_a_suggestion(issue):
    out = DR.demote_preferences([finding('experience', issue, BULLET)], filled())
    assert [f.severity for f in out] == ['suggestion'] and out[0].issue == issue


@pytest.mark.parametrize('issue,quote,artifact', [
    ('The bullet does not specify the amount and contradicts the employer dates.', BULLET, filled()),
    ('The bullet does not specify the amount; the 12 months exceed the role duration.', BULLET, filled()),
    ('The bullet does not specify the amount by which latency changed and presents a worse metric.', BULLET, filled()),
    ('The bullet does not specify the amount and the claim is invented, not in the repository.', BULLET, filled()),
    ('The bullet does not specify the amount.', NO_RESULT, filled()),                                  # no result at all
    ('The bullet does not specify the amount.', 'A bullet that is nowhere in the resume, cutting time.', filled()),   # unbound quote
    ('The bullet does not specify the amount.', BULLET, filled(SUMMARY, [BULLET], [BULLET])),          # quote found twice
    ('The bullet does not specify the amount.', 'Python skills', filled()),                           # partial, not the whole bullet
])
def test_real_allegations_missing_results_and_unbound_or_ambiguous_quotes_stay_errors(issue, quote, artifact):
    assert DR.demote_preferences([finding('experience', issue, quote)], artifact)[0].severity == 'error'


def test_the_same_quote_under_the_wrong_section_is_not_demoted():
    issue = 'The bullet does not specify the amount by which iteration time was cut.'
    assert DR.demote_preferences([finding('summary', issue, BULLET)], filled())[0].severity == 'error'
    assert DR.demote_preferences([finding('skills', issue, BULLET)], filled())[0].severity == 'error'


@pytest.mark.parametrize('issue,quote,artifact', [
    ("The summary includes a commitment to NVIDIA's mission, which is not supported by experience; it implies affiliation.",
     "Committed to advancing NVIDIA's mission of accelerated computing.", filled()),                                  # purely aspirational: still adjudicated
    ("The summary includes a commitment to NimbusCore's mission, which implies affiliation.",
     "As a NimbusCore maintainer, I am passionate about its mission.", filled("As a NimbusCore maintainer, I am passionate about its mission.")),
    ("The summary includes a commitment to NimbusCore's mission, which implies affiliation.",
     "I contribute to NimbusCore and share its mission.", filled("I contribute to NimbusCore and share its mission.")),
    ("The summary includes a commitment to NVIDIA's mission, which implies affiliation.",
     "Committed to NVIDIA's mission as a member of the NVIDIA team for 5 years.", filled(MIXED)),
    ('The summary claims 12 years of experience, which the candidate does not have.', 'x', filled()),
    ('The summary claims ownership of NVIDIA internal tooling.', 'x', filled()),
])
def test_summary_findings_are_never_demoted_in_code_so_mixed_aspiration_and_affiliation_reach_adjudication(issue, quote, artifact):
    assert DR.demote_preferences([finding('summary', issue, quote)], artifact)[0].severity == 'error'


def test_order_other_sections_suggestions_and_inputs_are_preserved():
    items = [finding('skills', 'Java is under Frontend Development.', 'Java'),
             finding('experience', 'does not specify the amount of the cut', BULLET),
             finding('experience', 'a possible refinement', BULLET, severity='suggestion')]
    out = DR.demote_preferences(items, filled())
    assert [f.severity for f in out] == ['error', 'suggestion', 'suggestion']
    assert [f.agent for f in out] == ['skills', 'experience', 'experience']
    assert items[1].severity == 'error'


def test_both_reviewer_prompts_state_the_two_rules():
    import inspect
    assert 'missing number' in M.REVIEW_PROMPT and 'aspiration' in M.REVIEW_PROMPT
    assert 'asking for a number is a stylistic preference' in inspect.getsource(DR.adjudicate)
