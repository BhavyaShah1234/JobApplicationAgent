"""A long branding shell must not replace the visible, same-job iCIMS posting."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.state import JobDescription
from jobagent.tools import scrape, jdtext
from jobagent.tools.hitl import Hitl

SOURCE = 'https://careers.example.test/jobs/5102/role/job'
CHILD = 'https://careers-demo.icims.com/jobs/5102/role/job?in_iframe=1'
DESCRIPTION = ('<h1>Embedded Audio Engineer</h1><p>Niles, Illinois. Hybrid.</p>'
    '<h2>Responsibilities</h2><ul><li>Build real-time embedded Linux software. ' + 'Maintain audio pipelines. ' * 35 + '</li></ul>'
    '<h2>Qualifications</h2><ul><li>Strong C++ development skills.</li></ul>'
    '<p>The base salary ranges from $129,700 to $207,600.</p><a href="/jobs/5102/role/login">Apply</a>')


@pytest.fixture
def page():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page()
        yield page
        browser.close()


def load(page, case='valid'):
    child = CHILD.replace('/5102/', '/9999/') if case == 'wrong_job' else CHILD.replace('careers-demo.icims.com', 'unrelated.example.test') if case == 'wrong_host' else CHILD
    iframe = f'<iframe id="icims_content_iframe" name="icims_content_iframe" style="width:1000px;height:800px" src="{child}"></iframe>'
    if case == 'ambiguous':
        iframe += iframe.replace('id="icims_content_iframe"', 'id="second"')
    if case == 'hidden_neighbor':
        iframe += f'<iframe name="icims_content_iframe" style="display:none" src="{CHILD.replace("/5102/", "/9999/")}"></iframe>'
    if case == 'visible_wrong_neighbor':
        iframe += f'<iframe name="icims_content_iframe" style="width:1000px;height:800px" src="{CHILD.replace("/5102/", "/9999/")}"></iframe>'
    shell = '<main><p>' + 'Where to buy. Products. Newsletter. Privacy. ' * 100 + '</p></main>' + iframe
    def route(r):
        r.fulfill(content_type='text/html', body=shell if r.request.url == SOURCE else '<div class="iCIMS_JobContent">'+DESCRIPTION+'</div>')
    page.route('**/*', route)
    page.goto(SOURCE)


def test_native_scrape_sends_embedded_description_not_branding_to_the_model(page, tmp_path, monkeypatch):
    from jobagent.config import get_settings
    monkeypatch.setenv('STATE_DIR', str(tmp_path/'state'))
    monkeypatch.setenv('OUTPUTS_DIR', str(tmp_path/'outputs'))
    get_settings.cache_clear()
    load(page)
    monkeypatch.setattr(scrape.challenge, 'goto', lambda *a, **kw: None)
    seen = []
    class Extractor:
        def invoke(self, messages):
            text = messages[-1].content
            seen.append(text)
            assert 'Build real-time embedded Linux software.' in text
            assert '$129,700 to $207,600' in text
            assert 'Newsletter' not in text
            return JobDescription(title='Embedded Audio Engineer', company='Acme', locations=['Niles, IL'],
                apply_url='https://careers-demo.icims.com/jobs/5102/role/login',
                responsibilities=['Build real-time embedded Linux software.'], basic_qualifications=['Strong C++ development skills.'])
    monkeypatch.setattr(scrape.llm, 'structured', lambda *a, **kw: Extractor())
    monkeypatch.setattr(jdtext, 'classify_sections', lambda secs, log: {i: scrape.classify_heading(s.heading) or 'other' for i,s in enumerate(secs)})
    try:
        result = scrape.scrape(page, SOURCE, Hitl(tmp_path/'hitl', notify=lambda _: None), log=lambda _: None)
        text = (result.out_dir/'jd.txt').read_text()
        assert seen and '$129,700 to $207,600' in text
        assert 'Newsletter' not in text
        assert result.jd.source_url == SOURCE
        assert result.jd.apply_url == 'https://careers-demo.icims.com/jobs/5102/role/login'
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize('case', ['valid', 'hidden_neighbor'])
def test_one_visible_same_job_vendor_frame_is_selected(page, case):
    load(page, case)
    doc = scrape.posting_document(page, SOURCE)
    assert doc is not page
    assert scrape._posting_headings(doc) == ['Embedded Audio Engineer']
    assert 'embedded Linux software' in scrape._best_text(doc, None)[1]


@pytest.mark.parametrize('case', ['wrong_job', 'wrong_host', 'ambiguous', 'visible_wrong_neighbor'])
def test_wrong_job_unrelated_and_ambiguous_posting_frames_stop_before_extraction(page, case):
    load(page, case)
    with pytest.raises(ValueError, match='embedded posting'):
        scrape.posting_document(page, SOURCE)


def test_ordinary_top_level_posting_keeps_its_document(page):
    page.route('**/*', lambda r: r.fulfill(content_type='text/html', body=DESCRIPTION))
    page.goto(SOURCE)
    assert scrape.posting_document(page, SOURCE) is page


def test_unreadable_named_content_frame_does_not_fall_back_to_branding():
    from types import SimpleNamespace
    def unavailable():
        raise RuntimeError('frame detached')
    frame = SimpleNamespace(name='icims_content_iframe', frame_element=unavailable)
    with pytest.raises(ValueError, match='embedded posting'):
        scrape.posting_document(SimpleNamespace(frames=[frame]), SOURCE)
