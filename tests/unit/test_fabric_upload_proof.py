"""A Fabric upload's cleared FileList still needs own-widget byte evidence."""
import pytest
from playwright.sync_api import sync_playwright
from jobagent.tools import forms
from jobagent.filling.uploads import UploadProof

HTML='''<form onsubmit="window.sent=true;return false">
 <div><p data-fabric-component=BodyText>Resume*</p>
  <div id=resume data-fabric-component=FileUpload><div>
   <button type=button>Choose File*</button><p class=filename>No file selected</p>
   <input type=file aria-label=file-input required></div><input type=hidden name=resumeFileId></div></div>
 <div><p data-fabric-component=BodyText>Cover Letter</p>
  <div id=cover data-fabric-component=FileUpload><div><button type=button>Choose File</button>
   <p class=filename>No file selected</p><input type=file aria-label=file-input></div></div></div>
 <button>Submit Application</button></form>
 <script>window.uploads=0;window.mode='own';
 document.querySelector('#resume input[type=file]').onchange=e=>{
  window.uploads++;const name=e.target.files[0].name;e.target.value='';
  if(window.mode!=='silent')document.querySelector(window.mode==='neighbor'?'#cover .filename':'#resume .filename').textContent=name;
  if(window.mode==='error'){const p=document.createElement('p');p.role='alert';p.textContent='File upload failed';document.getElementById('resume').append(p)}
  if(window.mode==='root_invalid')document.getElementById('resume').setAttribute('aria-invalid','true');
  if(window.mode==='root_busy')document.getElementById('resume').setAttribute('aria-busy','true');
  if(window.mode==='removed')document.getElementById('resume').remove();
 };</script>'''

@pytest.fixture
def env(tmp_path):
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        try:
            page=browser.new_page();page.set_content(HTML)
            wait=page.wait_for_timeout;page.wait_for_timeout=lambda ms:wait(min(ms,5))
            expected=tmp_path/'resume.pdf';expected.write_bytes(b'%PDF-1.4 expected owner bytes')
            yield page,expected,tmp_path
        finally:browser.close()


def test_cleared_filelist_is_verified_by_exact_bytes_and_its_own_fresh_ack(env):
    page,path,_=env;view=forms.read_page(page);field=next(f for f in view.fields if f.kind=='file' and 'Resume' in f.label)
    assert field.label=='Resume*'
    proof=UploadProof(path,forms.locate(view,field))
    try:
        assert proof.widget is not None and proof.widget.get_attribute('id')=='resume'
        forms.fill_field(page,view,field,str(path),{},before_upload=proof.bind,upload_confirmation=proof.verify)
        assert proof.verify() and proof.dispatched_bytes_verified
        assert proof.method=='dispatched bytes and widget acknowledgement'
        fresh=next(f for f in forms.read_page(page).fields if f.kind=='file' and 'Resume' in f.label)
        assert fresh.label==field.label
        assert page.locator('#resume input[type=file]').evaluate('e=>e.files.length')==0
        assert page.evaluate('window.uploads')==1 and not page.evaluate('!!window.sent')
    finally:proof.close()

@pytest.mark.parametrize('mode', ['silent','neighbor','error','removed','wrong_bytes','root_invalid','root_busy'])
def test_a_filename_elsewhere_error_removal_or_different_bytes_cannot_prove_resume(env,mode):
    page,path,tmp=env;page.evaluate('mode=>window.mode=mode',mode)
    view=forms.read_page(page);field=next(f for f in view.fields if f.kind=='file' and 'Resume' in f.label)
    proof=UploadProof(path,forms.locate(view,field))
    actual=path
    if mode=='wrong_bytes':
        folder=tmp/'other';folder.mkdir();actual=folder/'resume.pdf';actual.write_bytes(b'%PDF-1.4 different content')
    try:
        with pytest.raises(forms.FillError,match='never showed it'):
            forms.fill_field(page,view,field,str(actual),{},before_upload=proof.bind,upload_confirmation=proof.verify)
        assert not proof.verify()
        assert page.evaluate('window.uploads')==1 and not page.evaluate('!!window.sent')
    finally:proof.close()
