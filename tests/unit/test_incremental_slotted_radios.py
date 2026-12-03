"""After a native fill, the incremental readback (LiveView.refresh) must equal a fresh full read for slotted radio groups.

Captured production failure (cb6171f, SAP screening page): all ten slotted radio groups were visibly filled and the full reader later showed the
right values, but LiveView.refresh read members only from `fieldset.getRootNode()`, which cannot see light-DOM option hosts assigned through the
fieldset's slot, and so reported blank. The components below are SYNTHETIC behaviour with the captured structure (see
test_slotted_question_fields), not a recording of SAP."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.filling.facts import Fact
from jobagent.filling.live_view import LiveView
from jobagent.filling.planned import PlannedFiller
from jobagent.tools import forms, shadow
from test_slotted_question_fields import COMPONENTS, Q1, Q2, extra_page, page  # noqa: F401  (browser fixtures)


def checked(tab, label, answer):
    """Native fill, then incremental refresh vs a fresh full read of the same field."""
    live = LiveView(tab, forms.read_page)
    live.capture()
    field = next(f for f in live.view.fields if f.label == label)
    assert forms.fill_field(tab, live.view, field, answer, {}) == answer
    refreshed = live.refresh(field)
    fresh = next(f for f in forms.read_page(tab).fields if f.label == label)
    assert refreshed is not None, 'the incremental reader could not locate the group'
    assert (refreshed.label, refreshed.options, refreshed.value) == (fresh.label, fresh.options, fresh.value)
    assert refreshed.value == answer
    return live


@pytest.mark.browser
@pytest.mark.parametrize('label,answer', [(Q1, 'No'), (Q2, 'Prefer not to answer'), ('Native choice', 'Option B')])
def test_refresh_equals_a_fresh_read_for_slotted_and_native_groups(page, label, answer):  # noqa: F811
    checked(page, label, answer)


@pytest.mark.browser
@pytest.mark.parametrize('label,answer', [('Do you hold an active clearance?', 'No'), ('Plain ARIA choice', 'NO')])
def test_refresh_equals_a_fresh_read_for_a_native_input_in_the_host_and_for_rendered_aria_text(extra_page, label, answer):  # noqa: F811
    checked(extra_page, label, answer)          # ordinary ARIA `<b>Y</b>es` + uppercase: the same label/value from both readers


@pytest.mark.browser
def test_filling_one_slotted_group_leaves_its_neighbour_blank_in_both_readers(page):  # noqa: F811
    live = checked(page, Q1, 'No')
    neighbour = next(f for f in live.view.fields if f.label == Q2)
    assert live.refresh(neighbour).value == ''
    assert next(f for f in forms.read_page(page).fields if f.label == Q2).value == ''
    assert live.refresh(next(f for f in live.view.fields if f.label == Q1)).options == ['Yes', 'No']          # no option leaked across groups


@pytest.mark.browser
def test_refresh_follows_a_change_made_outside_the_agent(page):  # noqa: F811
    live = checked(page, Q1, 'No')
    page.evaluate("() => document.querySelector('#g1 spl-radio[value=\"1\"]').click()")                      # someone picks Yes instead
    assert live.refresh(next(f for f in live.view.fields if f.label == Q1)).value == 'Yes'


# --- the real planned filler: actual .fill, fast readback, no asks, one click per choice ---------------------------------------------
PLANNED_BODY = """<h1>Preliminary questions</h1>
<spl-radio-group id="p1"><span slot="label-content">Do you prefer tea or coffee?</span>
  <spl-radio role="radio" label="Tea" value="t" aria-checked="false"></spl-radio>
  <spl-radio role="radio" label="Coffee" value="c" aria-checked="false"></spl-radio></spl-radio-group>
<spl-radio-group id="p2"><span slot="label-content">Do you have a pet?</span>
  <spl-radio role="radio" label="Yes" value="1" aria-checked="false"></spl-radio>
  <spl-radio role="radio" label="No" value="0" aria-checked="false"></spl-radio></spl-radio-group>
<button type="button" onclick="window.sent = true">Submit application</button>
<script>window.sent = false; window.clicks = [];
document.querySelectorAll('spl-radio').forEach(r => r.addEventListener('click', () => window.clicks.push(r.getAttribute('label'))));</script>"""


@pytest.fixture(params=['open', 'closed'])
def planned_page(request):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        ctx = browser.new_context(); shadow.install(pw, ctx); p = ctx.new_page()
        html = '<!doctype html><html><body>' + COMPONENTS.replace('__MODE__', request.param) + PLANNED_BODY + '</body></html>'
        p.route('**/*', lambda r: r.fulfill(content_type='text/html', body=html))
        p.goto('https://fixture.test/')
        yield p
        browser.close()


@pytest.mark.browser
def test_the_planned_filler_fills_two_slotted_groups_once_each_and_reaches_review_without_submitting(planned_page):
    facts = [Fact('tea', ['Do you prefer tea or coffee?'], 'Tea', 'applicant'), Fact('pet', ['Do you have a pet?'], 'No', 'applicant')]
    result = PlannedFiller(facts, lambda prompt: pytest.fail('every answer comes from a source fact: ' + str(prompt))).fill(planned_page)
    assert result['state'] == 'review' and result['ready'] is True and result['blockers'] == [], result['blockers']
    assert planned_page.evaluate('window.clicks') == ['Tea', 'No']                       # exactly one click per group: no blank readback, no retry
    assert planned_page.evaluate("() => [...document.querySelectorAll('spl-radio')].map(r => r.getAttribute('aria-checked'))") == \
        ['true', 'false', 'false', 'true']
    assert planned_page.evaluate('window.sent') is False                                  # Submit was never pressed
