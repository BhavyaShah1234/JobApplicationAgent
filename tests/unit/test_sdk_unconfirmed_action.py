"""An unconfirmed SDK mutation must not be followed by another history action."""
import pytest

from test_filling_strategy import world  # noqa: F401
from test_sdk_empty_cleanup import empty_row, run, seed_sources
from test_sdk_records import state


@pytest.mark.parametrize('mode', ['noeffect', 'wrongrow', 'submit'])
def test_unconfirmed_empty_delete_stops_other_section_inspections(world, mode):
    """A dialog or unknown deletion outcome blocks before trying Education's Edit."""
    seed_sources(world)
    empty_row(world, 'experience', mode)
    _, result, _ = run(world)
    assert result['state'] == 'blocked'
    assert world.page.evaluate('window.emptyDeletes') == ['experience']
    assert world.page.evaluate('window.edits.education') == 0
    assert state(world)['saves'] == {'experience': 0, 'education': 0}
    assert not state(world)['sent'] and not state(world)['next']
