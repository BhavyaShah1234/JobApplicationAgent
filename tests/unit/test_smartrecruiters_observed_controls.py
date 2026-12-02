"""Regressions shaped from SAP's inspected SmartRecruiters controls, not a live acceptance test."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.tools import forms, shadow
from jobagent.filling.facts import Fact
from jobagent.filling.routing import route, resolve_routed, binding_valid


@pytest.fixture(params=['open', 'closed'])
def page(request):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        ctx = browser.new_context()
        shadow.install(pw, ctx)
        p = ctx.new_page()
        p.set_content('''<spl-select value="US">
          <span slot="triggerPrefix">+ 1</span>
          <spl-select-option value="US" label="United States">United States <span>+ 1</span></spl-select-option>
          <spl-select-option value="CA" label="Canada">Canada <span>+ 1</span></spl-select-option>
        </spl-select><script>
        customElements.define('spl-select', class extends HTMLElement {
          connectedCallback(){this.attachShadow({mode:MODE}).innerHTML=`
            <spl-internal-form-field><spl-dropdown>
              <button type="button" role="combobox" aria-label="Country code" aria-haspopup="listbox">
                <slot name="triggerPrefix"></slot>
              </button>
            </spl-dropdown></spl-internal-form-field>`}
        });</script>'''.replace('MODE', repr(request.param)))
        shadow.prepare(p.main_frame)
        yield p
        browser.close()


def test_country_readback_uses_owned_selected_option_not_the_shared_dial_prefix(page):
    country = next(f for f in forms.read_page(page).fields if f.label == 'Country code')
    assert country.value == 'United States +1'
    assert forms.phone_code_option('United States +1', [country.value]) == country.value
    page.evaluate("document.querySelector('spl-select').setAttribute('value','CA')")
    country = next(f for f in forms.read_page(page).fields if f.label == 'Country code')
    assert country.value == 'Canada +1'
    assert forms.phone_code_option('United States +1', [country.value]) is None


@pytest.mark.parametrize('label', [
    'Let the company know about your interest working there',
    'Let us know about your interest in working here',
    'Tell the hiring team about your interest in joining us',
])
def test_hiring_message_is_narrative_and_cannot_use_an_unrelated_company_no(label):
    field = forms.Field(id=1, kind='textarea', label=label)
    relative = Fact('relatives', ['Relatives working at the company?'], 'No', 'applicant')
    current = Fact('employer', ['Current company'], 'Current Lab', 'applicant')
    routed = route(field, [relative, current])
    assert routed.family == 'why_company'
    assert resolve_routed(field, [relative, current], routed).value is None
    assert not binding_valid(field, [relative, current], 'No', routed)


def test_shadow_upload_reads_only_its_owned_resume_heading_and_required_marker(page):
    from jobagent.steps.apply import upload_role
    mode = page.evaluate("document.querySelector('spl-select').shadowRoot ? 'open' : 'closed'")
    page.set_content('''<div><h2>Cover Letter</h2><input type=file id=letter></div>
      <div class=form-section><spl-typography-title>Resume <span>*</span></spl-typography-title>
        <spl-form-field><x-dropzone></x-dropzone></spl-form-field></div>
      <script>customElements.define('x-dropzone',class extends HTMLElement {
        connectedCallback(){this.attachShadow({mode:MODE}).innerHTML=`<div>
          <label for=file>Choose a file or drop it here</label>
          <input id=file type=file style="opacity:0"><button>Choose a file</button></div>`}
      });</script>'''.replace('MODE', repr(mode)))
    from jobagent.filling.planned import read_view
    fields = [f for f in read_view(page).fields if f.kind == 'file']
    resume = next(f for f in fields if 'Choose a file' in f.label)
    letter = next(f for f in fields if f.identity == 'id:letter')
    assert upload_role(getattr(resume, 'upload_caption', resume.label), resume.section) == 'resume'
    assert resume.required
    assert 'Cover Letter' not in resume.label
    assert upload_role(letter.label, letter.section) == 'cover_letter'
    assert not letter.required


@pytest.mark.parametrize('value', ['null', 'undefined', "''"])
def test_cleared_selection_does_not_reuse_the_stale_us_attribute(page, value):
    page.evaluate("document.querySelector('spl-select').value="+value)
    field = next(f for f in forms.read_page(page).fields if f.label == 'Country code')
    assert field.value == ''


def test_country_search_box_does_not_inherit_the_selected_country(page):
    page.evaluate("document.querySelector('spl-select').insertAdjacentHTML('beforeend', '<input role=combobox slot=search aria-label=Search>')")
    assert page.locator('input[slot=search]').evaluate(forms.WIDGET_VALUE_JS) is None


def test_conflict_of_interest_declaration_is_not_a_hiring_message():
    from jobagent.filling.routing import family
    assert family('Let us know of any conflict of interest with companies you work with') != 'why_company'


@pytest.mark.parametrize('shape', ['two', 'own-cover', 'own-coverfile', 'own-transcriptfile', 'own-image', 'transcript-wrapped', 'transcript-direct'])
def test_an_outer_resume_heading_never_overrides_other_upload_ownership(page, shape):
    from jobagent.steps.apply import upload_role
    mode = page.evaluate("document.querySelector('spl-select').shadowRoot ? 'open' : 'closed'")
    content = {
        'two': '<div><label for=a>Choose a file</label><input type=file id=a></div><div><label for=b>Cover letter</label><input type=file id=b></div>',
        'own-cover': '<div><label for=a>Cover letter</label><input type=file id=a></div>',
        'own-coverfile': '<div><label for=a>Upload your cover letter file</label><input type=file id=a></div>',
        'own-transcriptfile': '<div><label for=a>Upload transcript file</label><input type=file id=a></div>',
        'own-image': '<div><label for=a>Upload profile image</label><input type=file id=a accept=".png,.jpg"></div>',
        'transcript-wrapped': '<div><h3>Transcript</h3><div><label for=a>Choose a file</label><input type=file id=a></div></div>',
        'transcript-direct': '<h3>Transcript</h3><div><label for=a>Choose a file</label><input type=file id=a></div>',
    }[shape]
    import json
    page.set_content('<div><h2>Resume</h2><x-owned-upload></x-owned-upload></div><script>'+ 
        "customElements.define('x-owned-upload',class extends HTMLElement {connectedCallback(){this.attachShadow({mode:"+json.dumps(mode)+"}).innerHTML="+json.dumps(content)+"}});</script>")
    fields = [f for f in forms.read_page(page).fields if f.kind == 'file']
    assert fields, 'The inputs must be discovered, not silently dropped'
    assert all(upload_role(f.label, f.section) != 'resume' for f in fields)
    if shape in ('two', 'own-cover'):
        assert any(upload_role(f.label, f.section) == 'cover_letter' for f in fields)
