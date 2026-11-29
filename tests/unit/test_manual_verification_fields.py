"""Human participation checks must not be answered by automated field writers."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.tools import forms

INITIALS='To confirm that this application is being completed by a human, please enter your initials below.'


@pytest.fixture(scope='module')
def chrome():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        yield browser
        browser.close()


@pytest.mark.parametrize('label,kind,current,answer,allowed',[
    (INITIALS,'text','','BMS',False),
    (INITIALS,'text',' ','',False),
    (INITIALS,'text','Bhavya Minesh Shah','Bhavya Minesh Shah',True),
    (INITIALS,'text','BMS','Bhavya Minesh Shah',False),
    ('Verify you are human','text','','owner response',False),
    ('I am a human','checkbox','','checked',False),
    ('I am a human','checkbox','checked','checked',True),
    ('I am a human','checkbox','checked','',False),
    ('Full legal name','text','','Bhavya Minesh Shah',True),
    ('Signature acknowledging the agreement','text','','Bhavya Minesh Shah',True),
])
def test_human_check_allows_only_unchanged_manual_readback(chrome,label,kind,current,answer,allowed):
    page=chrome.new_page()
    try:
        checked=' checked' if kind=='checkbox' and current else ''
        page.set_content(f'<label for=answer>{label}</label><input id=answer type={kind}{checked}>')
        if kind=='text':page.locator('#answer').fill(current)
        page.evaluate('window.edits=0;document.querySelector("input").addEventListener("input",()=>window.edits++)')
        view=forms.read_page(page)
        field=next(f for f in view.fields if f.label==label)
        if allowed:assert forms.fill_field(page,view,field,answer,{})==answer
        else:
            with pytest.raises(forms.FillError,match='Human verification'):
                forms.fill_field(page,view,field,answer,{})
        if forms.HUMAN_CHECK.search(label):
            assert page.evaluate('window.edits')==0
            actual=('checked' if page.locator('#answer').is_checked() else '') if kind=='checkbox' else page.locator('#answer').input_value()
            assert actual==current
    finally:page.close()
