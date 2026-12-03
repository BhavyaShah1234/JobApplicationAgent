"""The experiment runners move pages on and decide "ready" through the production iCIMS guard, not a bare Next click."""
import inspect

import pytest

from jobagent.experiments import benchmark, filling
from jobagent.tools import forms
from test_icims_final_boundary import (CONFIRMED, CUSTOM, UNPROVEN, chrome, clicked, form, page,  # noqa: F401  (browser fixtures)
                                       serve, tracker, untrusted)


def read(page):
    return forms.read_page(page)


def test_both_runners_use_the_shared_guarded_helpers_and_no_bare_next_click():
    for module, function in ((benchmark, benchmark.execute), (filling, filling.run)):
        source = inspect.getsource(function)
        assert 'click_button(page,view,forms.NEXT)' not in source
        assert 'advance_current(page,view)' in source and 'current_readiness(page,view' in source
    assert filling.advance_current is benchmark.advance_current and filling.current_readiness is benchmark.current_readiness


@pytest.mark.browser
@pytest.mark.parametrize('caption', ['Continue', 'Next', 'Submit', 'Save and Continue'])
def test_nonterminal_job_question_page_is_neither_clicked_nor_ready(page, caption):
    serve(page, CUSTOM, {'': tracker(UNPROVEN, 3) + form(caption)})
    view = read(page)
    assert benchmark.advance_current(page, view) is None
    assert not clicked(page)
    ready, blockers = benchmark.current_readiness(page, view, [])
    assert ready is False and any('Nonterminal wizard step 3/4' in b for b in blockers)


@pytest.mark.browser
@pytest.mark.parametrize('kind', ['two_active', 'inconsistent_total', 'duplicate_frames', 'evaluation_error'])
@pytest.mark.parametrize('caption', ['Continue', 'Submit'])
def test_untrusted_tracker_is_never_clicked_and_never_ready(page, kind, caption):
    address, pages = untrusted(kind, caption)
    serve(page, address, pages)
    view = read(page)
    assert benchmark.advance_current(page, view) is None
    assert not clicked(page)
    ready, blockers = benchmark.current_readiness(page, view, [])
    assert ready is False and blockers and 'cannot be trusted' in blockers[-1]


@pytest.mark.browser
def test_true_final_review_is_ready_and_still_not_clicked(page):
    serve(page, CUSTOM, {'': tracker(CONFIRMED, 3) + form('Submit')})
    view = read(page)
    assert benchmark.advance_current(page, view) is None and not clicked(page)
    assert benchmark.current_readiness(page, view, []) == (True, [])
    ready, blockers = benchmark.current_readiness(page, view, ['a required field is empty'])
    assert ready is False and blockers == ['a required field is empty']          # existing blockers still win


@pytest.mark.browser
@pytest.mark.parametrize('labels,current,caption', [(CONFIRMED, 2, 'Next'), (CONFIRMED, 2, 'Continue'), (UNPROVEN, 1, 'Continue')])
def test_ordinary_nonterminal_wizard_steps_still_advance(page, labels, current, caption):
    serve(page, CUSTOM, {'': tracker(labels, current) + form(caption)})
    assert benchmark.advance_current(page, read(page)) == caption
    assert clicked(page)


@pytest.mark.browser
def test_a_synthetic_page_without_any_tracker_keeps_the_old_rules(page):
    serve(page, CUSTOM, {'': form('Next')})
    assert benchmark.advance_current(page, read(page)) == 'Next' and clicked(page)
    serve(page, CUSTOM + '?last', {'': form('Submit application')})
    view = read(page)
    assert benchmark.current_readiness(page, view, []) == (True, [])
    serve(page, CUSTOM + '?none', {'': '<form><input aria-label="Name"></form>'})
    assert benchmark.current_readiness(page, read(page), []) == (False, [])        # no Submit-like button: not ready
