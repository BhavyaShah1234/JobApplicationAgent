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


# --- an upload's question comes from its real caption, never from upload instructions ------------------------------------------------

def upload(caption, input_attrs='', before='', helper_in_box=''):
    """A Fabric upload box: an optional BodyText caption, the FileUpload component, and (optionally) a native label outside the box."""
    body = f'<p data-fabric-component=BodyText>{caption}</p>' if caption else ''
    return (f'{before}<div data-fabric-component=Flex>{body}{helper_in_box}<div data-fabric-component=FileUpload><div>'
            f'<button type=button>Choose File</button><input type=file aria-label=file-input {input_attrs}></div></div></div>')


def read_upload(page, html):
    page.set_content(html)
    view = forms.read_page(page)
    field = next(f for f in view.fields if f.kind == 'file')
    from jobagent.tools.fabric_widgets import UPLOAD_LABEL_JS
    return forms.locate(view, field).evaluate(UPLOAD_LABEL_JS), field


HELPERS = ['Accepted file types: pdf, doc', 'Supported formats: PDF, DOCX', 'Allowed file extensions .pdf .doc', 'Maximum file size 5MB',
           'Max. file size: 10 MB', 'File types: PDF', 'Drag and drop your file here', 'Drop files here', 'PDF, DOC or DOCX only',
           'PDF or DOCX files up to 5 MB', 'Up to 5MB', 'Upload a file', 'Choose File*', 'Attach']


@pytest.mark.parametrize('helper', HELPERS)
def test_a_helper_only_caption_is_never_taken_as_the_upload_question(page, helper):
    refused, field = read_upload(page, upload(helper))
    assert refused == ''                                                              # the Fabric path declines ...
    assert not field.label.startswith(helper.rstrip('*').strip()) or helper in ('Choose File*', 'Attach'), field.label    # ... and the reader does not take it as the question
    assert field.label.split(' / ')[0] != helper, field.label
    assert 'resume' not in field.label.lower() and 'cover' not in field.label.lower()  # no role is invented from instructions


def test_a_native_resume_label_wins_over_a_file_types_caption(page):
    refused, field = read_upload(page, upload('Accepted file types: pdf, doc', 'id=r required', before='<label for=r>Resume*</label>'))
    assert refused == ''
    assert field.label.split(' / ')[0] == 'Resume*' and field.required, field.label


def test_a_native_label_wins_even_over_a_real_looking_fabric_caption(page):
    refused, field = read_upload(page, upload('Resume*', 'id=r', before='<label for=r>Cover Letter</label>'))
    assert refused == '' and field.label.split(' / ')[0] == 'Cover Letter', field.label


def test_an_aria_labelledby_question_wins_over_the_caption(page):
    refused, field = read_upload(page, upload('Accepted file types: pdf', 'aria-labelledby=q', before='<span id=q>Transcript*</span>'))
    assert refused == '' and field.label.split(' / ')[0] == 'Transcript*' and field.required, field.label


def test_a_wrapping_label_with_its_own_text_is_a_native_question(page):
    html = ('<div data-fabric-component=Flex><p data-fabric-component=BodyText>Accepted file types: pdf</p>'
            '<div data-fabric-component=FileUpload><label>Cover Letter* <input type=file aria-label=file-input></label></div></div>')
    taken, field = read_upload(page, html)
    assert taken == 'Cover Letter*' and field.label == 'Cover Letter*' and field.required, (taken, field.label)


def test_a_wrapping_label_that_only_instructs_does_not_displace_the_fabric_question(page):
    html = ('<div data-fabric-component=Flex><p data-fabric-component=BodyText>Resume*</p>'
            '<div data-fabric-component=FileUpload><label>Choose a file <input type=file aria-label=file-input></label></div></div>')
    taken, field = read_upload(page, html)
    assert taken == 'Resume*' and field.label == 'Resume*', (taken, field.label)


def wrapped(inner, sibling='Resume*'):
    """A Fabric upload whose input sits inside a wrapping label, beside a sibling BodyText caption."""
    return (f'<div data-fabric-component=Flex><p data-fabric-component=BodyText>{sibling}</p>'
            f'<div data-fabric-component=FileUpload><label>{inner}</label></div></div>')


FILE = '<input type=file aria-label=file-input>'
CHROME = '<div><button type=button>Choose File</button><p class=filename>No file selected</p>' + FILE + '</div>'


@pytest.mark.parametrize('inner,label,required', [
    ('<span>Cover Letter</span>' + FILE, 'Cover Letter', False),
    ('<div><strong><span>Cover Letter</span></strong></div>' + FILE, 'Cover Letter', False),
    ('<span>Cover Letter</span><span>*</span>' + FILE, 'Cover Letter *', True),
    ('<span>Cover Letter</span>' + CHROME, 'Cover Letter', False),
    ('<div><span>Transcript</span>' + FILE + '</div>', 'Transcript', False),
])
def test_a_nested_native_caption_in_a_wrapping_label_wins_over_the_sibling_caption(page, inner, label, required):
    taken, field = read_upload(page, wrapped(inner))
    assert taken == label and field.label == label and field.required is required, (taken, field.label, field.required)
    assert 'Resume' not in field.label                                                # the sibling caption never overrides the native role


@pytest.mark.parametrize('inner', [
    '<span>Choose File</span>' + FILE,                                                # only an instruction
    CHROME,                                                                           # only the widget's own chrome
    '<span>No file selected</span>' + FILE,                                           # only a status line
    '<span style="display:none">Cover Letter</span>' + FILE,                          # a caption that is not shown
    '<span>Drag and drop your file here</span><span>PDF, DOC or DOCX only</span>' + FILE,
])
def test_a_wrapping_label_without_a_question_of_its_own_leaves_the_fabric_caption(page, inner):   # the paired controls
    taken, field = read_upload(page, wrapped(inner))
    assert taken == 'Resume*' and field.label == 'Resume*' and field.required, (taken, field.label)


def test_a_file_input_outside_any_fabric_upload_is_untouched_by_the_caption_rules(page):
    page.set_content('<label>Cover Letter <input type=file></label>')
    field = next(f for f in forms.read_page(page).fields if f.kind == 'file')
    from jobagent.tools.fabric_widgets import UPLOAD_LABEL_JS
    assert forms.locate(forms.read_page(page), field).evaluate(UPLOAD_LABEL_JS) == '' and 'Cover Letter' in field.label


@pytest.mark.parametrize('caption', ['Resume*', 'Resume (PDF only)*', 'PDF Resume*', 'Writing sample (max 5MB)', 'Supporting documents'])
def test_a_real_question_caption_is_still_the_fabric_label(page, caption):          # the control for every refusal above
    taken, field = read_upload(page, upload(caption, 'required'))
    assert taken == caption and field.label == caption and field.required, (taken, field.label)


def test_a_generic_native_label_does_not_displace_the_fabric_question(page):
    taken, field = read_upload(page, upload('Resume*', 'id=r', before='<label for=r>Choose File</label>'))
    assert taken == 'Resume*' and field.label == 'Resume*', (taken, field.label)


def test_every_generic_upload_caption_the_reader_knows_is_rejected_by_the_fabric_helper_too(page):
    """Parity with forms.GENERIC_UPLOAD_CAPTION: the helper keeps its own copy (forms imports this module, not the other way)."""
    samples = ['attach', 'Upload', 'browse', 'File:', 'Accepted file types: any', 'Choose a file', 'Select your files', 'Browse the file',
               'Drop files or drag and drop it here', 'Upload an file or drop them here', 'Attach file*']
    for sample in samples:
        assert forms.GENERIC_UPLOAD_CAPTION.match(sample), sample                     # the sample really is generic to the reader
        refused, _ = read_upload(page, upload(sample))
        assert refused == '', sample
