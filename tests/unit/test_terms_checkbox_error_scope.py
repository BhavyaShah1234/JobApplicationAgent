"""A recovered click error must not expand which dialog may be accepted."""
import pytest
from playwright.sync_api import ElementHandle, TimeoutError as PlaywrightTimeoutError

from jobagent.tools import forms
from test_terms_checkbox import fixture, page


@pytest.mark.parametrize('change', ['two_dialogs', 'another_route'])
def test_a_post_dispatch_error_never_accepts_an_ambiguous_or_changed_context(page,monkeypatch,change):
    view,target=fixture(page)
    native=ElementHandle.click
    count=0

    def click(control,*args,**kwargs):
        nonlocal count
        is_label=control.evaluate("e=>e.tagName==='LABEL' && e.id==='owner'")
        result=native(control,*args,**kwargs)
        if is_label:
            count+=1
            if change=='two_dialogs':
                page.evaluate("()=>{const d=document.createElement('div');d.role='dialog';d.textContent='Another agreement';document.body.append(d)}")
            else:
                page.evaluate("()=>history.pushState({},'', '#another-application')")
            raise PlaywrightTimeoutError('Synthetic timeout after the owned label opened its modal')
        return result

    monkeypatch.setattr(ElementHandle,'click',click)
    with pytest.raises(Exception):
        forms.fill_field(page,view,target,'checked',{})
    assert count==1 and page.evaluate('window.accepts')==0
    assert not page.locator('#terms').is_checked() and not page.evaluate('!!window.sent')
