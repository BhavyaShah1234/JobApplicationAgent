"""An empty Oracle upload becomes its same declared filled component; exact Download bytes remain mandatory."""
import json
import pytest
from jobagent.filling.uploads import UploadProof
from jobagent.tools import forms
from test_slot_attachment import site, browser, component, cover, page_html, PDF  # noqa: F401


def empty(tag='resume-upload-button', params='model: resumeUploadButtonViewModel', label='Upload Resume'):
    return f'''<{tag} params="{params}"><div class="attachment-upload-button" role="application">
    <div class="attachment-upload-button__container"><input type="file" id="attachment-upload-4" name="attachment-upload"
    aria-label="{label}"></div></div></{tag}>'''


def transition(filled,replace=False):
    return '<script>document.querySelector("input[type=file]").addEventListener("change",e=>{const h=e.target.closest("resume-upload-button,cover-letter-upload-button");const d=document.createElement("div");d.innerHTML='+json.dumps(filled)+';'+('h.replaceWith(d.firstElementChild)' if replace else 'h.innerHTML=d.firstElementChild.innerHTML')+';});</script>'


@pytest.mark.parametrize('role',['resume','cover_letter'])
def test_normal_file_fill_verifies_the_same_component_after_its_input_disappears(site,role):
    tag='resume-upload-button' if role=='resume' else 'cover-letter-upload-button'
    params='model: resumeUploadButtonViewModel' if role=='resume' else 'model: coverLetterUploadButtonViewModel'
    label='Upload Resume' if role=='resume' else 'Upload Cover Letter'
    name=role+'.pdf';path=site.resume.with_name(name);path.write_bytes(PDF)
    filled=component(name=name) if role=='resume' else cover(name)
    page=site.show(page_html(empty(tag,params,label))+transition(filled))
    view=forms.read_page(page);field=next(f for f in view.fields if f.kind=='file')
    assert forms.fill_field(page,view,field,role,{role:str(path)})==str(path)
    assert page.locator('input[type=file]').count()==0 and page.evaluate('downloads')>=1
    assert not page.evaluate('removed') and not page.evaluate('window.sent||false')


@pytest.mark.parametrize('replace,held',[(True,PDF),(False,b'%PDF-1.4 different bytes')])
def test_a_replaced_host_or_wrong_download_never_proves_the_upload(site,replace,held):
    page=site.show(page_html(empty())+transition(component(),replace),held=held)
    native=page.locator('input[type=file]');proof=UploadProof(site.resume,native)
    proof.bind(native);native.set_input_files(str(site.resume))
    try:assert not proof.verify()
    finally:proof.close()
    assert not page.evaluate('removed') and not page.evaluate('window.sent||false')
