"""A prior nondisclosure record must agree with the wire state when review begins."""
from jobagent.steps import submit as S
from jobagent.tools import forms
from jobagent.filling.privacy import declined_blockers
from test_checkbox_integration import run, box, HISPANIC
from test_filling_strategy import world  # noqa: F401


def test_a_declined_trait_rechecked_before_review_is_blocked(world):
    result, offered = run(world, box('h', HISPANIC, 'checked'), [(HISPANIC, 'Prefer not to say')])
    row = next(r for r in result['fields'] if r['label'] == HISPANIC)
    assert offered and row['outcome'] == 'declined' and not row['verified']
    assert not world.page.locator('#h').is_checked()
    assert not S.live_blockers(world.page, forms.read_page(world.page), result['fields'])
    # A site-side rerender/autofill is not a new owner instruction. It happens
    # before a payload is frozen, so the later approval-hash check cannot help.
    world.page.locator('#h').check()
    blockers = S.live_blockers(world.page, forms.read_page(world.page), result['fields'])
    assert any('declin' in value.lower() or 'nondisclosure' in value.lower() for value in blockers), blockers
    assert not world.page.evaluate('!!window.sent')


def test_wire_guard_uses_the_latest_exact_control_and_accepts_json_records(world):
    import json
    from copy import deepcopy
    result, _ = run(world, box('h', HISPANIC), [(HISPANIC, 'Prefer not to say')])
    rows = json.loads(json.dumps(result['fields']))
    row = next(r for r in rows if r['label'] == HISPANIC)
    world.page.locator('#h').check()
    view = forms.read_page(world.page)
    assert declined_blockers(view, rows)
    elsewhere = deepcopy(row)
    elsewhere['field_key'][0] = 'a different frame'
    assert declined_blockers(view, [elsewhere]) == []
    updated = {**row, 'outcome':'verified', 'answered':True, 'verified':True, 'readback':'checked'}
    assert declined_blockers(view, rows+[updated]) == []
    assert not world.page.evaluate('!!window.sent')


def test_site_retick_after_final_navigation_inspection_never_becomes_ready(world, monkeypatch):
    advance = forms.advance
    def retick(page, view):
        result = advance(page, view)
        if result is None and page.locator('#h').count():
            page.locator('#h').evaluate('e=>e.checked=true')
        return result
    monkeypatch.setattr(forms, 'advance', retick)
    result, _ = run(world, box('h', HISPANIC), [(HISPANIC, 'Prefer not to say')])
    assert not result['ready_to_submit']
    assert any('declin' in value.lower() for value in result['blockers'])
    assert not world.page.evaluate('!!window.sent')
