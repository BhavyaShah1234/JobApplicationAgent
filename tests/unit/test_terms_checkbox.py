"""A requested agreement checkbox may open its own acceptance dialog."""
import pytest
from playwright.sync_api import ElementHandle, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from jobagent.tools import forms


@pytest.fixture
def page():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        try:
            page = browser.new_page()
            page.context.jobagent_policy = lambda _: None
            yield page
        finally:
            browser.close()


def fixture(page, *, heading='Terms and Conditions', action='Agree', preexisting=False,
            extra='', accept_changes=True, label='I agree with the terms and conditions', button_type='button'):
    page.set_content(f'''<form onsubmit="window.sent=true;return false">
      <label id=owner>{label}<input id=terms type=checkbox style="opacity:0" required></label>
      <button type=submit>Submit Application</button>
      <div role=dialog aria-label="{heading}" {'style="display:none"' if not preexisting else ''}>
        <p>Please read these terms before agreeing.</p>{extra}
        <button id=accept type={button_type}>{action}</button>
      </div></form><script>
      window.accepts=0;
      owner.onclick=e=>{{e.preventDefault();document.querySelector('[role=dialog]').style.display='block'}};
      accept.onclick=e=>{{e.preventDefault();window.accepts++; {'terms.checked=true;' if accept_changes else ''}
        document.querySelector('[role=dialog]').style.display='none'}};
      </script>''')
    view=forms.read_page(page)
    return view,next(f for f in view.fields if f.kind=='checkbox')


def test_explicit_checked_intent_completes_its_new_terms_dialog(page):
    view,target=fixture(page)
    assert forms.fill_field(page,view,target,'checked',{})=='checked'
    assert page.locator('#terms').is_checked()
    assert page.evaluate('window.accepts')==1
    assert not page.evaluate('!!window.sent')


@pytest.mark.parametrize('changes', [
    {'heading':'Arbitration Agreement'}, {'action':'Submit Application'},
    {'extra':'<input type=password>'}, {'extra':'<input type=file>'},
    {'extra':'<iframe title="Human verification"></iframe>'},
    {'extra':'<p>Verify you are human</p>'}, {'button_type':'submit'},
    {'extra':'<button type=button>Agree</button>'},
])
def test_different_subject_submission_or_additional_controls_are_never_accepted(page,changes):
    view,target=fixture(page,**changes)
    try: forms.fill_field(page,view,target,'checked',{})
    except Exception: pass
    assert page.evaluate('window.accepts')==0
    assert not page.locator('#terms').is_checked()
    assert not page.evaluate('!!window.sent')


def test_an_already_open_dialog_is_not_attributed_to_the_checkbox(page):
    view,target=fixture(page,preexisting=True)
    try: forms.fill_field(page,view,target,'checked',{})
    except Exception: pass
    assert page.evaluate('window.accepts')==0
    assert not page.evaluate('!!window.sent')


def test_actual_checked_readback_is_required_after_agree(page):
    view,target=fixture(page,accept_changes=False)
    with pytest.raises(forms.FillError,match='acceptance did not close'): forms.fill_field(page,view,target,'checked',{})
    assert not page.locator('#terms').is_checked()
    assert page.evaluate('window.accepts')==1


def test_negative_intent_does_not_open_or_accept_dialog(page):
    view,target=fixture(page)
    assert forms.fill_field(page,view,target,'',{})==''
    assert page.evaluate('window.accepts')==0


def test_unrelated_checkbox_does_not_accept_terms(page):
    view,target=fixture(page,label='Subscribe to our newsletter')
    try: forms.fill_field(page,view,target,'checked',{})
    except Exception: pass
    assert page.evaluate('window.accepts')==0


def test_ordinary_agreement_checkbox_still_checks_directly(page):
    page.set_content('<label>I agree to the terms and conditions<input type=checkbox></label>')
    view=forms.read_page(page)
    forms.fill_field(page,view,view.fields[0],'checked',{})
    assert page.locator('input').is_checked()


def test_default_type_agree_button_outside_a_form_sends_no_application(page):
    view,target=fixture(page)
    # Observed Oracle markup: portal moves the dialog outside the form; its
    # untyped Agree button has type=submit but no associated form to submit.
    page.locator('[role=dialog]').evaluate("d=>{document.body.append(d);d.querySelector('#accept').removeAttribute('type')}")
    assert page.locator('#accept').evaluate('e=>e.type')=='submit'
    assert page.locator('#accept').evaluate('e=>e.form===null')
    assert forms.fill_field(page,view,target,'checked',{})=='checked'
    assert page.locator('#terms').is_checked()
    assert not page.evaluate('!!window.sent')


def test_delayed_dialog_is_completed_without_another_background_click(page):
    view,target=fixture(page)
    page.locator('#owner').evaluate("e=>e.onclick=event=>{event.preventDefault();setTimeout(()=>document.querySelector('[role=dialog]').style.display='block',100)}")
    forms.fill_field(page,view,target,'checked',{})
    assert page.locator('#terms').is_checked()
    assert page.evaluate('window.accepts')==1


def test_second_visible_dialog_keeps_both_untouched(page):
    view,target=fixture(page)
    page.locator('#owner').evaluate("e=>e.addEventListener('click',()=>{const d=document.createElement('div');d.role='dialog';d.innerHTML='Other dialog';document.body.append(d)})")
    try: forms.fill_field(page,view,target,'checked',{})
    except Exception: pass
    assert page.evaluate('window.accepts')==0
    assert not page.evaluate('!!window.sent')


def test_delayed_dialog_close_verifies_the_original_checkbox(page):
    view,target=fixture(page)
    page.locator('#accept').evaluate("b=>b.onclick=e=>{e.preventDefault();window.accepts++;terms.checked=true;setTimeout(()=>document.querySelector('[role=dialog]').style.display='none',100)}")
    forms.fill_field(page,view,target,'checked',{})
    assert page.locator('#terms').is_checked()
    assert page.evaluate('window.accepts')==1


def test_preexisting_alertdialog_is_not_ignored(page):
    view,target=fixture(page)
    page.evaluate("()=>{const d=document.createElement('div');d.role='alertdialog';d.textContent='Unexpected error';document.body.append(d)}")
    try: forms.fill_field(page,view,target,'checked',{})
    except Exception: pass
    assert page.evaluate('window.accepts')==0


def test_alertdialog_after_agree_does_not_report_success(page):
    view,target=fixture(page)
    page.locator('#accept').evaluate("b=>b.addEventListener('click',()=>{const d=document.createElement('div');d.role='alertdialog';d.textContent='Unexpected error';document.body.append(d)})")
    with pytest.raises(forms.FillError): forms.fill_field(page,view,target,'checked',{})


def test_unknown_nested_component_is_not_assumed_to_be_a_policy_viewer(page):
    view,target=fixture(page,extra='<custom-verifier></custom-verifier>')
    with pytest.raises(forms.FillError): forms.fill_field(page,view,target,'checked',{})
    assert page.evaluate('window.accepts')==0


def failing_label_click(monkeypatch, dispatched=True):
    """The styled box's label click reports a timeout, after really clicking (or without clicking at all). Other clicks are real."""
    real, calls = ElementHandle.click, []

    def click(self, *args, **kwargs):
        if self.evaluate('e=>e.tagName') != 'LABEL':
            return real(self, *args, **kwargs)
        calls.append(1)
        if dispatched:
            real(self, *args, **kwargs)
        raise PlaywrightTimeoutError('synthetic label click timeout')
    monkeypatch.setattr(ElementHandle, 'click', click)
    return calls


def test_a_label_click_that_opens_its_terms_dialog_then_times_out_is_completed_once(page, monkeypatch):
    view,target=fixture(page)
    calls=failing_label_click(monkeypatch)
    assert forms.fill_field(page,view,target,'checked',{})=='checked'
    assert len(calls)==1 and page.evaluate('window.accepts')==1
    assert page.locator('#terms').is_checked()
    assert not page.evaluate('!!window.sent')


def test_a_label_click_that_times_out_before_any_dialog_accepts_nothing(page, monkeypatch):
    view,target=fixture(page)
    calls=failing_label_click(monkeypatch,dispatched=False)
    with pytest.raises(Exception): forms.fill_field(page,view,target,'checked',{})
    assert len(calls)==1 and page.evaluate('window.accepts')==0
    assert not page.locator('#terms').is_checked() and not page.locator('[role=dialog]').is_visible()
    assert not page.evaluate('!!window.sent')


def test_a_failing_label_click_never_accepts_an_unrelated_dialog(page, monkeypatch):
    view,target=fixture(page,heading='Arbitration Agreement')
    failing_label_click(monkeypatch)
    with pytest.raises(forms.FillError,match='unsupported dialog'): forms.fill_field(page,view,target,'checked',{})
    assert page.evaluate('window.accepts')==0
    assert not page.locator('#terms').is_checked()
    assert not page.evaluate('!!window.sent')


def test_a_failing_label_click_of_another_checkbox_keeps_its_error(page, monkeypatch):
    view,target=fixture(page,label='Subscribe to our newsletter')
    calls=failing_label_click(monkeypatch)
    with pytest.raises(Exception,match='synthetic label click timeout'): forms.fill_field(page,view,target,'checked',{})
    assert len(calls)==1 and page.evaluate('window.accepts')==0
