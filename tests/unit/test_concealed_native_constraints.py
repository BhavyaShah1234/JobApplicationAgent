"""A concealed control that fails the browser's own validation blocks readiness and Next, without being read or written."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.filling.facts import Fact
from jobagent.filling.planned import PlannedFiller
from jobagent.steps import apply as A
from jobagent.steps import submit as S
from jobagent.tools import forms, shadow
from test_filling_strategy import SourceModel, world  # noqa: F401  (fixture)


@pytest.fixture
def page():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        context = browser.new_context()
        shadow.install(pw, context)
        yield context.new_page()
        browser.close()


EMAIL = '<label>Email<input id=e type=email></label>'
SEND = '<button>Submit Application</button>'
TRAP = '<div hidden><label>Hidden trap<input id=h name=deferred required></label></div>'


def form(inner, attributes='', buttons=SEND):
    return f'<form {attributes} onsubmit="window.sent=true;return false">{EMAIL}{inner}{buttons}</form>'


@pytest.mark.parametrize('html', [
    form(TRAP),
    form('<div style="display:none"><input name=a pattern="[0-9]+" value=abc></div>'),
    form('<div style="visibility:hidden"><select name=a required><option value="">Choose</option><option>x</option></select></div>'),
    form('<div aria-hidden=true><textarea name=a required></textarea></div>'),
    form('<div style="width:0;overflow:hidden"><input name=a required></div>'),
    form('<div hidden><input id=cv name=a></div>') + '<script>document.getElementById("cv").setCustomValidity("server rule")</script>',
    form('<div hidden><input type=checkbox name=a required></div>'),
    form('', 'id=f') + '<div hidden><input form=f name=a required></div>',
    form(TRAP + '<input type=hidden name=noValidate><input type=hidden name=elements>'),
    form(TRAP, buttons='<button formnovalidate>Save draft</button>' + SEND),
    form(TRAP, buttons='<button formnovalidate>Next</button><button aria-label=""></button>'),
    form(TRAP, buttons='<button>Next</button>'),
    form(TRAP, buttons='<button type=button>Submit Application</button>'),
], ids=['required', 'pattern', 'select', 'aria-hidden', 'clipped', 'custom', 'checkbox', 'external-owner', 'shadowed-form-properties',
        'draft-skips-validation-only', 'unnamed-validating-submitter', 'native-next', 'script-final-submit'])
def test_a_failing_concealed_constraint_of_the_active_form_is_counted(page, html):
    page.set_content(html)
    view = forms.read_page(page)
    assert view.native_invalid == 1
    assert forms.native_blockers(view)[0].startswith('1 concealed form control')
    assert view.coverage.complete                       # kept apart: visible answers may still change the control
    assert not any('Hidden trap' in f.label for f in view.fields)
    assert 'Hidden trap' not in forms.native_blockers(view)[0]


@pytest.mark.parametrize('html', [
    form('<div hidden><input name=a required value=ok></div>'),
    form('<div hidden><input name=a pattern="[0-9]+"></div>'),
    form(TRAP, 'novalidate'),
    form('<div hidden><input name=a required disabled></div>'),
    form('<div hidden><fieldset disabled><input name=a required></fieldset></div>'),
    form('<div hidden><input name=a required readonly></div>'),
    form('<input type=hidden name=a required>'),
    form(TRAP, buttons='<button formnovalidate>Submit Application</button>'),
    form(TRAP, buttons='<button type=button>Next</button>'),                   # the browser validates nothing on this step
    EMAIL + TRAP + SEND,                                                       # no native form owns it
    '<form role=search><div hidden><input name=a required></div><input name=q><button>Search</button></form>' + form(''),
    '<div hidden>' + form('<input name=a required>') + '</div>' + form(''),
    form('<div role=dialog style="display:none"><input name=a required></div>'),
    '<footer>' + form(TRAP) + '</footer>' + form(''),
    form('<div hidden><input form=other name=a required></div>') + '<form id=other novalidate></form>',
    form('<select class=select2-hidden-accessible aria-hidden=true name=a required><option selected>Chosen</option></select>'),
    form('<input type=radio name=r id=yes required style="display:none"><label for=yes>Yes</label>'
         '<input type=radio name=r id=no style="display:none"><label for=no>No</label>'),
    form('<div data-field-path=q><label>Authorized? *</label><div><button type=button aria-pressed=false>Yes</button>'
         '<button type=button aria-pressed=true>No</button></div><input type=checkbox required style="display:none"></div>'),
], ids=['filled', 'optional-pattern', 'novalidate', 'disabled', 'disabled-fieldset', 'readonly', 'type-hidden', 'formnovalidate',
        'script-intermediate-step', 'formless', 'utility-form', 'inactive-form', 'closed-dialog', 'footer-form', 'external-novalidate-owner', 'styled-select',
        'styled-radios', 'button-question-backing'])
def test_barred_inactive_and_represented_controls_are_not_counted(page, html):
    page.set_content(html)
    view = forms.read_page(page)
    assert view.native_invalid == 0 and forms.native_blockers(view) == []


def test_reading_the_constraints_dispatches_nothing_and_changes_nothing(page):
    page.set_content('<script>window.seen=[];for(const t of ["invalid","input","change","submit","click","focus"])'
                     'document.addEventListener(t,e=>window.seen.push(t),true)</script>' + form(TRAP))
    assert forms.read_page(page).native_invalid == 1
    assert forms.read_page(page).native_invalid == 1
    assert page.evaluate('window.seen') == [] and not page.evaluate('!!window.sent')
    assert page.locator('#h').input_value() == '' and page.locator('#h').is_hidden()


FACTS = [Fact('email', ['Email'], 'person@example.test', 'applicant'),
         Fact('trap', ['Hidden trap'], 'must not be typed', 'applicant')]


def filler(facts=FACTS):
    return PlannedFiller(list(facts), lambda q: pytest.fail('a concealed control is never asked about: ' + str(q)))


@pytest.mark.parametrize('advance', [True, False])
@pytest.mark.parametrize('button', ['<button>Submit Application</button>',
                                    '<button onclick="window.nexts=1">Next</button>'], ids=['submit', 'native-next'])
def test_the_filler_blocks_before_readiness_and_next_and_stays_blocked(page, button, advance):
    page.set_content(form(TRAP, buttons=button))
    agent = filler()
    for _ in range(2):
        result = agent.fill(page, advance_pages=advance)
        assert result['state'] == 'blocked' and not result['ready']
        assert result['blockers'] == forms.native_blockers(forms.read_page(page))
    assert page.locator('#e').input_value() == 'person@example.test' and page.locator('#h').input_value() == ''
    assert page.evaluate('[!!window.sent,!!window.nexts]') == [False, False]


def test_a_script_wizard_advances_past_hidden_later_steps_but_its_final_stage_is_judged(page):
    page.set_content('<form onsubmit="return false"><div id=p1>' + EMAIL +
                     '<button type=button onclick="p1.hidden=true;p2.hidden=false">Next</button></div>'
                     '<div id=p2 hidden><h2>Review</h2><button type=button onclick="window.sent=true">Submit application</button></div>'
                     + TRAP + '</form>')
    result = filler().fill(page)
    assert page.locator('#p2').is_visible()                                     # step 1 was not held back
    assert result['state'] == 'blocked' and result['blockers'][0].startswith('1 concealed form control')
    assert page.locator('#h').input_value() == '' and not page.evaluate('!!window.sent')


@pytest.mark.parametrize('attributes,field',[('novalidate', 'required'), ('', 'required disabled')], ids=['novalidate', 'disabled'])
def test_the_filler_is_ready_when_the_browser_would_not_enforce_the_constraint(page, attributes, field):
    page.set_content(form(f'<div hidden><input name=a {field}></div>', attributes))
    result = filler().fill(page)
    assert result['ready'], result['blockers']
    assert not page.evaluate('!!window.sent')


@pytest.mark.parametrize('effect', ['reveal', 'disable'])
def test_a_visible_known_answer_may_reveal_or_disable_the_control_before_the_final_check(page, effect):
    action = {'reveal': 'panel.hidden=false', 'disable': 'state.disabled=true'}[effect]
    page.set_content(form(f'<label>Country<select required onchange="{action}"><option value="">Choose</option>'
                          '<option>United States</option></select></label>'
                          '<div id=panel hidden><label>State<input id=state required></label></div>'))
    assert forms.read_page(page).native_invalid == 1
    facts = [*FACTS, Fact('country', ['Country'], 'United States', 'applicant'), Fact('state', ['State'], 'Texas', 'applicant')]
    result = filler(facts).fill(page)
    assert result['ready'], result['blockers']
    assert page.locator('#state').input_value() == ('Texas' if effect == 'reveal' else '')
    assert not page.evaluate('!!window.sent')


def test_a_later_fill_cannot_keep_readiness_after_the_concealed_value_is_lost(page):
    page.set_content(form('<div hidden><input id=h name=a required value=server></div>'))
    agent = filler()
    assert agent.fill(page, advance_pages=False)['state'] == 'page_complete'
    page.evaluate('document.getElementById("h").value=""')
    again = agent.fill(page, advance_pages=False)
    assert again['state'] == 'blocked' and again['blockers'][0].startswith('1 concealed form control')


def test_the_approval_recheck_catches_a_constraint_that_became_invalid(page):
    page.set_content(form('<div hidden><input id=h name=a required value=server></div>'))
    assert S.live_blockers(page, forms.read_page(page)) == []
    page.evaluate('document.getElementById("h").value=""')
    view = forms.read_page(page)
    assert S.live_blockers(page, view) == forms.native_blockers(view) != []
    assert not page.evaluate('!!window.sent')


@pytest.mark.parametrize('strategy', ['original', 'experimental'])
def test_the_apply_run_neither_advances_nor_offers_review(world, monkeypatch, strategy):  # noqa: F811
    world.setup('<h1>Application</h1>' + form(TRAP, buttons='<button onclick="window.nexts=1">Next</button>'))
    if strategy == 'original':      # a filler that reports completion without looking: the shared gate must still hold
        monkeypatch.setattr(A, 'fill_page', lambda page, *a, **k: (forms.read_page(page), {}))
    result = A.run(world.page, world.job, 'fixture', model=SourceModel(), filling_strategy=strategy, log=lambda _: None,
                   at_review=lambda *a: pytest.fail('no review may be offered'))
    assert result['state'] == 'blocked' and not result['ready_to_submit']
    assert 'concealed form control' in result['reason']
    assert world.page.evaluate('[!!window.sent,!!window.nexts]') == [False, False]


# Exercise the existing approval/attempt path with local HTML only: no dispatched submission.
from test_approval_uploads import env_for  # noqa: E402,F401 (fixture)


def test_a_concealed_constraint_invalidated_immediately_before_dispatch_cancels_approval(env_for, monkeypatch):
    env = env_for(form('<div hidden><input id=h name=a required value=server></div>'))
    real_click = S.click_submit

    def invalidate_then_check(page, view, approval):
        page.evaluate('document.getElementById("h").value=""')
        return real_click(page, view, approval)

    monkeypatch.setattr(S, 'click_submit', invalidate_then_check)
    outcome, _ = env.review([], ready=True, blockers=())
    assert outcome['state'] == 'not_ready'
    assert any('concealed form control' in b for b in outcome['blockers'])
    assert not env.sent() and env.page.locator('#h').input_value() == ''
    attempt = env.conn.execute('SELECT state, action_at, clicked_at FROM submission_attempts').fetchone()
    assert attempt['state'] == 'not_sent' and attempt['action_at'] is None and attempt['clicked_at'] is None
