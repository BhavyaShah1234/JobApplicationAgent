"""A post-save inspection must never become another correction or Save."""
import pytest

from jobagent.filling import oracle_record_writer as W
from test_oracle_record_controller import POSTING, STUDIES, URL, browser, facts  # noqa: F401
from test_oracle_record_writer import GOOD, WRONG, portal, record


@pytest.mark.parametrize('kind', ['matching', 'different', 'invalid'])
def test_check_only_never_types_or_saves_even_when_correction_is_needed(browser, kind):  # noqa: F811
    models = WRONG if kind == 'different' else GOOD
    html = portal(models=models)
    if kind == 'invalid':
        html = html.replace('data-profile-item-invalid="false"', 'data-profile-item-invalid="true"', 1)
    with browser.new_context() as context:
        page = context.new_page()
        context.route('**/*', lambda route: route.fulfill(content_type='text/html', body=html))
        page.goto(URL)
        page.evaluate("""() => {window.inputs=0;document.addEventListener('input',()=>window.inputs++,true);
          document.addEventListener('change',()=>window.inputs++,true)}""")
        source = facts()
        result = W.correct(page, source, posting=POSTING, tile_id='tile-e0',
                           source_record=record(source, STUDIES[0]['school']), check_only=True, timeout_s=3)
        expected = 'matching_editor_open' if kind == 'matching' else 'differences_found_editor_open'
        assert result['state'] == expected, result
        assert result['presses'] == {'edit': 1, 'save': 0, 'cancel': 0}
        assert page.evaluate('model') == {f'tile-e{i}': row for i, row in enumerate(models)}
        assert page.evaluate('inputs') == 0
        assert page.evaluate('[counts.add,counts.del,counts.next,counts.sent,counts.save,counts.cancel]') == [0]*6
        assert not result['requests'] and not result['submit_attempts']
        assert page.evaluate('!window.__jobagentRecordGuard && !window.__jobagentWriteGuard')


def test_a_forced_save_and_check_only_cannot_be_requested_together():
    with pytest.raises(ValueError, match='check_only'):
        W.correct(None, [], posting=POSTING, tile_id='tile-e0', source_record='synthetic',
                  check_only=True, save_matching=True)
