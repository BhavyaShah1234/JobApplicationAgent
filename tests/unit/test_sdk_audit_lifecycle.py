"""Independent saved-history lifecycle checks beyond the controller author's cases."""
from jobagent.filling.planned import read_view
from test_filling_strategy import world  # noqa: F401
from test_sdk_records import state
from test_sdk_saved_cards import fill, setup
from test_sdk_validation_cycle import again, on_education_edit, saved_degree


def test_saved_end_month_loading_after_identity_is_not_mistaken_for_a_mismatch(world):
    """A real saved end date can arrive after school and start date already read correctly."""
    setup(world)
    on_education_edit(world, r'''
      const end=control(form.querySelector('[data-test=education-date-to] spl-date-field'));
      const original=end.value;end.value='';setTimeout(()=>{end.value=original;},1200);
    ''')
    _, result, _ = fill(world, roles=[])
    assert not any(b.startswith('Education') for b in result['blockers']), result['blockers']
    assert any(e['event'] == 'sdk_card_inspection_verified' and e['section'] == 'sdk:education'
               for e in result['events'])
    assert state(world)['saves']['education'] == 0


def test_same_node_with_a_changed_saved_month_must_be_read_again_after_observed_edit(world):
    """Reusing a summary DOM node must not revive a pre-edit full-date reading."""
    setup(world)
    filler, result, facts = fill(world)
    assert result['state'] == 'page_complete', result['blockers']
    initial = read_view(world.page).sdk[1]['cards'][0]
    # Simulate a provider retaining a card node across an external edit/save.
    # Its rendered summary still contains the same year; only the full editor
    # persisted data changes. The agent observes the card's absence while editing.
    world.page.evaluate('''()=>{
      const node=document.querySelector('oc-education-entry');
      window.externalSavedCard={node,parent:node.parentElement};node.remove();
    }''')
    assert filler.sdk.verify(filler.step, read_view(world.page), facts)
    world.page.evaluate('''row=>{
      const {node,parent}=window.externalSavedCard;
      bindSaved('education',node,row);parent.appendChild(node);
    }''', saved_degree(0, start='Jan 2024'))
    restored = read_view(world.page).sdk[1]['cards'][0]
    assert restored['id'] == initial['id'] and restored['summary'] == initial['summary']
    rows, blockers = filler.sdk.report_rows(filler.step, read_view(world.page), facts, 1)
    assert any(b.startswith('Education') for b in blockers)
    assert not [r for r in rows if r['section'].startswith('Education')]
    result = again(world, filler)
    assert result['state'] == 'blocked'
    assert any('saved editor component does not match' in b for b in result['blockers'])
    assert world.page.evaluate('window.edits.education') == 2
    assert state(world)['saves']['education'] == 1  # only the original agent Save
