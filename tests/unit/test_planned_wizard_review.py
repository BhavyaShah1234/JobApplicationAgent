"""The planned filler's own page advance must agree with the production run: a Submit alone is not an iCIMS review."""
import pytest

from jobagent.filling.facts import Fact
from jobagent.filling.planned import PlannedFiller
from test_icims_final_boundary import (CONFIRMED, CUSTOM, UNPROVEN, chrome, clicked, form, page,  # noqa: F401
                                       serve, tracker, untrusted)

FACTS = [Fact('first', ['Given Name'], 'Casey', 'applicant'), Fact('last', ['Family Name'], 'Morgan', 'applicant'),
         Fact('email', ['Email'], 'casey@example.test', 'applicant')]


def fill(tab):
    return PlannedFiller(FACTS, lambda _: pytest.fail('every fixture answer is supplied')).fill(tab)


@pytest.mark.browser
@pytest.mark.parametrize('labels,current,caption,state', [
    (UNPROVEN, 3, 'Submit', 'blocked'),
    (UNPROVEN, 3, 'Continue', 'blocked'),
    (CONFIRMED, 3, 'Continue', 'review'),
    (CONFIRMED, 3, 'Submit', 'review'),
    (None, 0, 'Submit', 'review'),                       # another portal's final page is unaffected
])
def test_direct_planned_fill_classifies_a_held_page(page, labels, current, caption, state):  # noqa: F811
    serve(page, CUSTOM, {'': (tracker(labels, current) if labels else '') + form(caption)})
    result = fill(page)
    assert result['state'] == state, result['blockers']
    assert result['ready'] is (state == 'review')
    assert not clicked(page)


@pytest.mark.browser
@pytest.mark.parametrize('kind', ['two_active', 'inconsistent_total', 'duplicate_frames', 'evaluation_error'])
@pytest.mark.parametrize('caption', ['Continue', 'Submit'])
def test_direct_planned_fill_blocks_an_untrusted_tracker(page, kind, caption):  # noqa: F811
    serve(page, *untrusted(kind, caption))
    result = fill(page)
    assert result['state'] == 'blocked' and not result['ready']
    assert any('tracker cannot be trusted' in blocker for blocker in result['blockers']), result['blockers']
    assert not clicked(page)
