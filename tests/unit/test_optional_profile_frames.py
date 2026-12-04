"""An optional profile-import button is outside application and challenge reading."""
import pytest
from playwright.sync_api import sync_playwright
from jobagent.tools import forms,challenge


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as pw:
        b=pw.chromium.launch(channel='chrome',headless=True)
        yield b
        b.close()


@pytest.fixture
def page(browser):
    p=browser.new_page()
    p.route('https://www.linkedin.com/**',lambda r:r.fulfill(content_type='text/html',body='<button>Apply With LinkedIn</button>'))
    yield p
    p.close()


def widget(page,*,heading='Social Profile (optional)',help='Use this option if you want to share your full LinkedIn profile in addition to your resume.',
           height=48,width=224,title='LinkedIn Embedded Content',classes='IN-widget',url='https://www.linkedin.com/embed/awli',extra=''):
    page.set_content(f'''<h1>Job Application</h1><input aria-label="First Name" required>
      <section><h3>{heading}</h3><p>{help}</p>{extra}<div><span>
      <iframe class="{classes}" title="{title}" src="{url}" style="width:{width}px;height:{height}px"></iframe>
      </span></div></section><button>Next</button>''')
    frame=page.frames[1];frame.wait_for_load_state()
    return frame


def test_optional_social_button_document_is_never_inspected(page,monkeypatch):
    frame=widget(page)
    original=type(frame).locator;calls=[]
    def watched(self,*a,**kw):
        if self is frame:
            calls.append(a[0]);raise AssertionError('Do not query an optional provider document')
        return original(self,*a,**kw)
    monkeypatch.setattr(type(frame),'locator',watched)
    read,human=forms.classify_frames(page)
    assert frame not in read and frame not in human
    assert challenge.detect(page) is None
    assert calls==[]
    view=forms.read_page(page)
    assert [f.label for f in view.fields]==['First Name']
    assert view.coverage.complete


@pytest.mark.parametrize('change',[
    {'heading':'Social Profile'}, {'heading':'Social Profile (required)'},
    {'help':'Sign in with your required LinkedIn profile.'},
    {'height':400},{'width':900},{'title':'Application Questions'},
    {'classes':'application-frame'},
    {'extra':'<input aria-label="Required information" required>'},
    {'url':'https://www.linkedin.com/checkpoint/challenge'},
    {'url':'https://www.linkedin.com/uas/login'},
    {'url':'https://www.linkedin.com/uas/%6Cogin'},
    {'url':'https://www.linkedin.com/oauth/v2/authorization'},
])
def test_required_expanded_auth_or_ambiguous_frames_remain_in_scope(page,change):
    frame=widget(page,**change)
    read,human=forms.classify_frames(page)
    assert frame in read or frame in human
    assert challenge._frame_active(frame)


def test_an_unrelated_embedded_application_and_main_page_are_never_omitted(page):
    page.set_content('<h1>Application</h1><iframe srcdoc=\'<input aria-label="Application answer" required>\'></iframe>')
    frame=page.frames[1];frame.wait_for_load_state()
    read,_=forms.classify_frames(page)
    assert page.main_frame in read and frame in read
    assert challenge._frame_active(page.main_frame)
    assert challenge._frame_active(frame)


def test_an_actual_human_widget_stays_visible_to_challenge_detection(page):
    page.route('https://hcaptcha.com/**',lambda r:r.fulfill(content_type='text/html',body='Human challenge'))
    frame=widget(page,url='https://hcaptcha.com/captcha')
    _,human=forms.classify_frames(page)
    assert frame in human
    assert challenge._frame_active(frame)


def test_unknown_frame_metadata_is_not_an_exclusion():
    class MinimalFrame:pass
    assert challenge._frame_active(MinimalFrame())
