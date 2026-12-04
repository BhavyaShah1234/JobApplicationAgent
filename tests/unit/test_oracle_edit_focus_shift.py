"""Focus can move a still-visible Edit between pointer down and pointer up."""
import pytest

from test_oracle_record_controller import browser  # noqa: F401
from test_oracle_record_writer import GOOD, portal, run  # noqa: F401


@pytest.mark.parametrize('explicit_type', [False, True])
def test_a_visible_edit_that_moves_on_focus_can_complete_the_sourced_record(run, explicit_type):  # noqa: F811
    html = portal()
    if explicit_type:
        html = html.replace('class="apply-flow-profile-item-tile__edit-item-icon"',
                            'type="button" class="apply-flow-profile-item-tile__edit-item-icon"')
    html += """<script>document.addEventListener('focus',e=>{
      if(e.target.matches('.apply-flow-profile-item-tile__edit-item-icon'))
        e.target.style.transform='translateX(100px)';
    },true)</script>"""
    result, page = run(html)
    assert result['state'] == 'saved_reopen_matched_editor_open', result
    assert result['presses']['save'] == 1
    assert page.evaluate("model['tile-e0']") == GOOD[0]
    assert not result.get('action_dispatch_rejections')
