"""Observed Fabric fields retain their own question, requirement and menu."""
import pytest
from playwright.sync_api import sync_playwright
from jobagent.tools import forms
from jobagent.filling.live_view import LiveView

SELECT='''<div class=fab-Select data-fabric-component=Select>
 <button type=button class=fab-SelectToggle aria-haspopup=listbox aria-label="State –Select–" data-menu-id=state-menu
 onclick="document.querySelector('#state-menu').hidden=false">
 <div class=fab-SelectToggle__placeholder>–Select–</div></button>
 <select required readonly aria-hidden=true style="position:absolute;width:0;height:0;opacity:0"><option value=""></option><option value=AZ>Arizona</option></select></div>
 <div id=state-menu role=listbox hidden><div role=option tabindex=0 onclick="const b=document.querySelector('.fab-SelectToggle');b.setAttribute('aria-label','State Arizona');b.firstElementChild.className='fab-SelectToggle__content';b.firstElementChild.textContent='Arizona';document.querySelector('select').value='AZ';this.parentElement.hidden=true">Arizona</div></div>'''

@pytest.fixture
def page():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        try:yield browser.new_page()
        finally:browser.close()


def test_selection_does_not_change_the_question_or_lose_incremental_readback(page):
    page.set_content(SELECT)
    view=forms.read_page(page);assert len(view.fields)==1
    field=view.fields[0]
    assert field.kind=='combobox' and field.label=='State' and field.required and field.value==''
    live=LiveView(page,forms.read_page);live.capture()
    assert forms.fill_field(page,view,field,'Arizona',{}) == 'Arizona'
    actual=live.refresh(field)
    assert actual is not None and actual.value=='Arizona' and actual.label=='State'
    updated=forms.read_page(page).fields[0]
    assert (updated.identity,updated.label,updated.value,updated.required)==(field.identity,'State','Arizona',True)
    assert forms.locate(view,field).evaluate(forms.WIDGET_VALUE_JS)=='Arizona'


def test_published_fabric_menu_identity_does_not_adopt_another_open_list(page):
    page.set_content(SELECT+'<div role=listbox><div role=option>Alaska</div></div>')
    view=forms.read_page(page);field=view.fields[0];loc=forms.locate(view,field)
    assert forms._open_options(page.main_frame,loc,page)==['Arizona']
    assert forms._owned_options(loc)==['Arizona']

@pytest.mark.parametrize('caption', ['Resume*','Cover Letter','Transcript*'])
def test_generic_file_input_uses_only_its_owned_fabric_caption(page,caption):
    page.set_content('<div data-fabric-component=Flex><p data-fabric-component=BodyText>'+caption+'''</p>
      <div data-fabric-component=FileUpload><div><button>Choose File*</button>
      <input type=file required aria-label=file-input></div><input type=hidden name=resumeFileId></div></div>''')
    fields=forms.read_page(page).fields
    assert len(fields)==1 and caption in fields[0].label and fields[0].required

@pytest.mark.parametrize('defect', ['two_files','other_field','two_captions','explicit_caption'])
def test_the_fabric_helper_declines_an_unattributed_or_explicit_caption(page,defect):
    extra='<input type=file>' if defect=='two_files' else '<input placeholder=Name>' if defect=='other_field' else '<p data-fabric-component=BodyText>Other caption</p>' if defect=='two_captions' else ''
    aria='Transcript' if defect=='explicit_caption' else 'file-input'
    page.set_content('<div><p data-fabric-component=BodyText>Resume*</p><div data-fabric-component=FileUpload>'
                     f'<input type=file aria-label="{aria}"></div>'+extra+'</div>')
    field=next(f for f in forms.read_page(page).fields if f.kind=='file')
    from jobagent.tools.fabric_widgets import UPLOAD_LABEL_JS
    loc=forms.locate(forms.read_page(page),field)
    assert loc.evaluate(UPLOAD_LABEL_JS)==''
    if defect=='explicit_caption':assert field.label.startswith('Transcript')
