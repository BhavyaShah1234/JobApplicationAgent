"""The real Select/File shape keeps Jobvite document slots and bytes separate."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.tools import forms


HTML = '''<form onsubmit="window.sent=true;return false"><h1>Application</h1>
<h3 id=resumeTitle>Add Resume*</h3>
<div class="jv-apply-section jv-apply-with" id=resume>
 <div><button type=button jv-add-attachment attachment-label=Resume aria-haspopup=true
  aria-labelledby=resumeTitle aria-required=true aria-expanded=false>Select</button></div>
 <ul class=jv-file-list></ul>
</div>
<div class="jv-apply-section jv-additional-files" id=cover>
 <span><button type=button jv-add-attachment attachment-label="Cover Letter" aria-haspopup=true
  aria-label="Add Cover Letter" aria-expanded=false>Add Cover Letter</button></span>
 <ul class=jv-file-list></ul>
</div><button type=submit>Submit Application</button></form>
<div role=dialog aria-label="Attachment Options" hidden id=menuResume>
 <div><label jv-file-input for=resumeFile><span role=button>File</span></label>
 <input id=resumeFile type=file style="position:absolute;width:1px;height:1px;clip:rect(0,0,0,0)"></div>
 <div hidden><textarea aria-label="Type or Paste Resume"></textarea></div>
</div>
<div role=dialog aria-label="Attachment Options" hidden id=menuCover>
 <div><label jv-file-input for=coverFile><span role=button>File</span></label>
 <input id=coverFile type=file style="position:absolute;width:1px;height:1px;clip:rect(0,0,0,0)"></div>
</div>
<script>
window.sent=false;window.target='own';window.mode='normal';
for(const [slot,menu,input] of [['resume','menuResume','resumeFile'],['cover','menuCover','coverFile']]){
 const b=document.querySelector('#'+slot+' button'),d=document.getElementById(menu),f=document.getElementById(input);
 b.onclick=()=>{if(window.mode==='no_menu')return;d.hidden=false;b.setAttribute('aria-expanded','true')};
 f.onchange=()=>{if(window.mode==='swallow')return;
  const box=document.getElementById(window.target==='other'?(slot==='resume'?'cover':'resume'):slot);
  box.querySelector('ul').innerHTML='<li><a>'+f.files[0].name+'</a></li>';
  b.parentElement.hidden=true;d.hidden=true;b.setAttribute('aria-expanded','false');
 };
}
</script>'''


@pytest.fixture
def env(tmp_path):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page()
        page.set_content(HTML)
        wait = page.wait_for_timeout
        page.wait_for_timeout = lambda ms: wait(min(ms, 15))
        paths = {}
        for role in ('resume', 'cover_letter'):
            path = tmp_path / (role + '.pdf')
            path.write_bytes(('%PDF-1.4 distinct ' + role).encode())
            paths[role] = str(path)
        yield page, paths
        for proof in getattr(page, '_jobagent_upload_proofs', []):
            proof.close()
        browser.close()


def field(page, role):
    return next(f for f in forms.read_page(page).fields if f.kind == 'file' and
                (('cover' in f.label.lower()) == (role == 'cover_letter')))


def test_required_select_and_optional_cover_are_distinct_document_fields(env):
    page, paths = env
    uploads = [f for f in forms.read_page(page).fields if f.kind == 'file']
    assert len(uploads) == 2
    assert field(page, 'resume').required and not field(page, 'cover_letter').required
    # The source inputs are hidden; they are not unrelated applicant fields.
    assert not any('resumeFile' in f.label or 'coverFile' in f.label for f in uploads)
    for role in ('cover_letter', 'resume'):
        view = forms.read_page(page)
        forms.fill_field(page, view, field(page, role), role, paths)
        assert page._jobagent_upload_proofs[-1].verify()
    assert page.locator('#resume li').inner_text() == 'resume.pdf'
    assert page.locator('#cover li').inner_text() == 'cover_letter.pdf'
    assert len([f for f in forms.read_page(page).fields if f.kind == 'file']) == 2
    assert not page.evaluate('window.sent')


@pytest.mark.parametrize('mode', ['swallow', 'other'])
def test_a_filename_elsewhere_does_not_acknowledge_the_owned_slot(env, mode):
    page, paths = env
    page.evaluate('(m)=>{window.mode=m;window.target=m}', mode)
    with pytest.raises(forms.FillError, match='never showed'):
        forms.fill_field(page, forms.read_page(page), field(page, 'resume'), 'resume', paths)
    assert not page._jobagent_upload_proofs[-1].verify()
    assert not page.evaluate('window.sent')


@pytest.mark.parametrize('defect', ['two_inputs', 'other_fields', 'unlabelled', 'disabled', 'wrong_label', 'already_open'])
def test_ambiguous_or_unrelated_attachment_source_never_receives_file(env, defect):
    page, paths = env
    page.evaluate('''d=>{
      const menu=document.getElementById('menuResume'),file=document.getElementById('resumeFile');
      if(d==='two_inputs')menu.insertAdjacentHTML('beforeend','<input type=file>');
      if(d==='other_fields')menu.insertAdjacentHTML('beforeend','<input aria-label="Candidate email">');
      if(d==='unlabelled')menu.querySelector('label').htmlFor='coverFile';
      if(d==='disabled')file.disabled=true;
      if(d==='wrong_label')menu.querySelector('label').textContent='Photo';
      if(d==='already_open')document.getElementById('menuCover').hidden=false;
    }''', defect)
    with pytest.raises((forms.FillError, ValueError)):
        forms.fill_field(page, forms.read_page(page), field(page, 'resume'), 'resume', paths)
    assert page.locator('input[type=file]').evaluate_all('es=>es.every(e=>e.files.length===0)')
    assert not page.evaluate('window.sent')


def test_an_unrelated_select_button_is_not_an_upload(env):
    page, _ = env
    page.locator('#resume button').evaluate("e=>e.removeAttribute('attachment-label')")
    assert len([f for f in forms.read_page(page).fields if f.kind == 'file']) == 1
