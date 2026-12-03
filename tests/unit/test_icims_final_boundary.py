"""No-submit holds the last trusted iCIMS step, any untrusted tracker, and unproven job-question steps."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.steps import apply as A
from jobagent.tools import forms, wizard
from test_filling_strategy import SourceModel, world  # noqa: F401  (browser fixture)

CUSTOM = 'https://portal.example.test/jobs/42/role/questions'
ICIMS = 'https://careers-fixture.icims.com/jobs/42/role/questions'
EARLY = ['Candidate Profile', 'Candidate Questions', 'Job Specific Questions', 'Voluntary Disclosure Forms']
UNPROVEN = ['Candidate Profile', 'EEO', 'Job Specific Questions', 'Portal Specific Forms']
CONFIRMED = ['Candidate Profile', 'Job Specific Questions', 'Confirm Application']
FIELDS = ('<label>Given Name<input required></label><label>Family Name<input required></label>'
          '<label>Email<input type=email required></label>')
# both the step reader and the node probe fail, as in a document that cannot be inspected
BREAK = ('<script>window.breakTracker=()=>{const q=document.querySelectorAll.bind(document);'
         'document.querySelectorAll=s=>{if(String(s).includes("Step_"))throw new Error("unreadable");return q(s)}}</script>')


def tracker(labels, current):
    return '<ol>' + ''.join(
        f'<li id="Step_{i}" class="iCIMS_Steps_{"Current" if i == current else "NotCurrent"}">'
        f'Step {i} of {len(labels)}. {label}({"Current" if i == current else "Incomplete"} Step)</li>'
        for i, label in enumerate(labels, 1)) + '</ol>'


def form(caption):
    return (f'<form method=post>{FIELDS}<button id=go onclick="window.sent=true;return false">'
            f'{caption}</button></form>')


def untrusted(kind, caption):
    """(address, {path suffix: html}) for a page whose tracker cannot be trusted. Without the fault, Submit would be an
    early-questions save and Continue an ordinary Next."""
    html = tracker(EARLY, 2) + form(caption)
    if kind == 'two_active':
        html = html.replace('id="Step_3" class="iCIMS_Steps_NotCurrent"', 'id="Step_3" class="iCIMS_Steps_Current"')
    if kind == 'inconsistent_total':
        html = html.replace('Step 3 of 4', 'Step 3 of 5')
    if kind == 'evaluation_error':
        return ICIMS, {'': html + BREAK + '<script>breakTracker()</script>'}
    if kind == 'duplicate_frames':
        frames = ''.join(f'<iframe title="Application {n}" style="width:900px;height:600px" '
                         f'src="{CUSTOM}?copy={n}"></iframe>' for n in (1, 2))
        return CUSTOM.replace('questions', 'shell'), {'shell': frames, '': html}
    return CUSTOM, {'': html}


def serve(page, url, pages):
    def route(r):
        path = r.request.url.split('?')[0]
        body = next((html for suffix, html in pages.items() if suffix and path.endswith(suffix)), pages[''])
        r.fulfill(content_type='text/html', body=body)
    page.route('**/*', route)
    page.goto(url)


def clicked(page):
    return any(frame.evaluate('window.sent===true') for frame in page.frames)


@pytest.fixture                       # per test: `world` starts its own Playwright, and two cannot be open in one thread
def chrome():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        yield browser
        browser.close()


@pytest.fixture
def page(chrome):
    tab = chrome.new_page()
    yield tab
    tab.close()


@pytest.mark.browser
@pytest.mark.parametrize('final_label', ['Portal Specific Forms', 'Voluntary Disclosure Forms', 'Job Specific Questions'])
@pytest.mark.parametrize('caption', ['Continue', 'Next', 'Submit'])
def test_final_numbered_step_never_advances_under_a_generic_caption(page, final_label, caption):
    serve(page, CUSTOM, {'': tracker(['Candidate Profile', 'Candidate Questions', final_label], 3) + form(caption)})
    view = forms.read_page(page)
    assert forms.advance(page, view) is None
    assert not clicked(page)
    assert wizard.icims_declined_outcome(page, view) == ('review', '')


@pytest.mark.parametrize('kind', ['two_active', 'inconsistent_total', 'duplicate_frames', 'evaluation_error'])
@pytest.mark.parametrize('caption', ['Continue', 'Submit'])
def test_untrusted_tracker_is_never_clicked_and_never_review(world, monkeypatch, kind, caption):  # noqa: F811
    url, pages = untrusted(kind, caption)

    def start(page, *_args, **_kwargs):
        serve(page, url, pages)
        return forms.read_page(page)
    monkeypatch.setattr(A, '_start', start)
    result = A.run(world.page, world.job, 'fixture', model=SourceModel(), filling_strategy='experimental',
                   at_review=lambda *a: pytest.fail('an untrusted tracker is not a review'), log=lambda _: None)
    assert not clicked(world.page)
    assert result['state'] == 'blocked' and not result['ready_to_submit']
    assert ('tracker cannot be trusted' in result['reason'] or
            (kind == 'duplicate_frames' and result['reason'].startswith('Human verification is unresolved;')))
    assert wizard.icims_tracker(world.page).problem
    assert wizard.icims_step(world.page) is None
    # The outer verification guard can stop duplicate frames first. Prove the
    # wizard's own guard also refuses them, independently of that earlier stop.
    assert forms.advance(world.page, forms.read_page(world.page)) is None
    assert not clicked(world.page)


@pytest.mark.parametrize('labels,current,caption,state', [
    (CONFIRMED, 3, 'Continue', 'review'),
    (UNPROVEN, 3, 'Submit', 'blocked'),
    (UNPROVEN, 3, 'Continue', 'blocked'),
])
def test_production_run_classifies_a_held_trusted_step(world, monkeypatch, labels, current, caption, state):  # noqa: F811
    def start(page, *_args, **_kwargs):
        serve(page, CUSTOM, {'': tracker(labels, current) + form(caption)})
        return forms.read_page(page)
    monkeypatch.setattr(A, '_start', start)
    result = A.run(world.page, world.job, 'fixture', model=SourceModel(), filling_strategy='experimental',
                   log=lambda _: None)
    assert not clicked(world.page)
    assert result['state'] == state
    if state == 'blocked':
        assert 'Nonterminal wizard step 3/4' in result['reason']


@pytest.mark.browser
@pytest.mark.parametrize('caption', ['Next', 'Continue', 'Save and Continue', 'Submit'])
def test_job_questions_without_a_later_confirmation_are_held(page, caption):
    serve(page, CUSTOM, {'': tracker(UNPROVEN, 3) + form(caption)})
    view = forms.read_page(page)
    assert forms.advance(page, view) is None
    assert not clicked(page)
    assert wizard.icims_declined_outcome(page, view)[0] == 'blocked'


@pytest.mark.browser
@pytest.mark.parametrize('labels,current,caption', [
    (CONFIRMED, 2, 'Next'), (CONFIRMED, 2, 'Continue'),
    (UNPROVEN, 1, 'Continue'), (UNPROVEN, 2, 'Continue'),
])
def test_other_nonterminal_next_controls_still_advance(page, labels, current, caption):
    serve(page, CUSTOM, {'': tracker(labels, current) + form(caption)})
    assert forms.advance(page, forms.read_page(page)) == caption
    assert clicked(page)


@pytest.mark.browser
@pytest.mark.parametrize('case', ['icims_email_entry', 'another_site_step_ids', 'another_site_unreadable'])
def test_a_page_without_an_icims_tracker_keeps_ordinary_next(page, case):
    html = form('Next')
    if case == 'another_site_step_ids':
        html = '<ul><li id="Step_1" class="active">Account</li></ul>' + html
    if case == 'another_site_unreadable':
        html += BREAK + '<script>breakTracker()</script>'
    serve(page, ICIMS.replace('questions', 'login') if case == 'icims_email_entry' else CUSTOM, {'': html})
    view = forms.read_page(page)
    assert wizard.icims_tracker(page) == wizard.IcimsTracker()
    assert wizard.icims_declined_outcome(page, view) is None
    assert forms.advance(page, view) == 'Next'
    assert clicked(page)


@pytest.mark.browser
def test_a_custom_domain_that_showed_a_tracker_fails_closed_when_it_stops_being_readable(page):
    serve(page, CUSTOM, {'': tracker(CONFIRMED, 2) + form('Continue') + BREAK})
    assert wizard.icims_step(page)['current'] == 2
    page.evaluate('breakTracker()')
    view = forms.read_page(page)
    assert forms.advance(page, view) is None
    assert not clicked(page)
    assert wizard.icims_declined_outcome(page, view)[0] == 'blocked'
