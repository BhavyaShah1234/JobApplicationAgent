"""Independently probe learned custom domains and unproven question continuations."""
import pytest

from jobagent.tools import forms, wizard
from test_icims_final_boundary import CUSTOM, EARLY, CONFIRMED, chrome, page, clicked, form, serve, tracker  # noqa: F401


def test_previously_known_custom_tracker_with_unmarked_invalid_nodes_is_not_absent(page):
    """A partially rendered tracker cannot forget a custom origin already recognized as iCIMS."""
    serve(page, CUSTOM, {'': tracker(CONFIRMED, 2) + form('Continue')})
    assert wizard.icims_step(page)['current'] == 2
    page.locator('li[id^="Step_"]').evaluate_all("nodes=>nodes.forEach(e=>e.removeAttribute('class'))")
    view = forms.read_page(page)
    assert forms.advance(page, view) is None
    assert not clicked(page)
    assert wizard.icims_declined_outcome(page, view)[0] == 'blocked'


@pytest.mark.parametrize('label', ['Candidate Questions', 'Application Questions'])
def test_question_page_before_only_optional_forms_has_no_proven_continue(page, label):
    """Changing Submit to Continue does not establish that a question POST is nonfinal."""
    serve(page, CUSTOM, {'': tracker(['Candidate Profile', label, 'Voluntary Disclosure Forms'], 2) + form('Continue')})
    view = forms.read_page(page)
    assert forms.advance(page, view) is None
    assert not clicked(page)
    assert wizard.icims_declined_outcome(page, view)[0] == 'blocked'


def test_candidate_questions_with_later_job_questions_retains_the_proven_continuation(page):
    """The captured early-questions route remains distinct from an unproven terminal questionnaire."""
    serve(page, CUSTOM, {'': tracker(EARLY, 2) + form('Continue')})
    assert forms.advance(page, forms.read_page(page)) == 'Continue'
    assert clicked(page)
