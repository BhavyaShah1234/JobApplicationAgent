"""Observed disclosure and split-pane posting layouts exercised in real Chrome."""
from playwright.sync_api import sync_playwright

from jobagent.filling.facts import Fact
from jobagent.filling.planned import PlannedFiller
from jobagent.filling.privacy import checkbox_facts
from jobagent.tools.scrape import _header_text,extraction_source


def test_separate_cc305_checkboxes_fill_the_saved_refusal_without_assistance_or_submit():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page()
        try:
            page.set_content('''<h1>Voluntary Self-Identification of Disability</h1><form onsubmit="window.sent=true;return false">
            <h2>Please check one of the boxes below:</h2>
            <label><input id=y name=yes type=checkbox>Yes, I have a disability, or have had one in the past</label>
            <label><input id=n name=no type=checkbox>No, I do not have a disability and have not had one in the past</label>
            <label><input id=d name=decline type=checkbox>I do not want to answer</label>
            <button>Submit Application</button></form>''')
            owner=Fact('preference',['Disability status'],'Prefer not to say','applicant/self_identification/Disability status/answer')
            def forbidden(*a,**kw):raise AssertionError('The owner has already chosen nondisclosure')
            filler=PlannedFiller([owner],forbidden,model=object());filler.invoke=forbidden
            filler.prepare_sources=lambda fields:[owner,*checkbox_facts(fields,[owner])]
            result=filler.fill(page,advance_pages=False)
            assert result['state']=='page_complete'
            assert page.locator('#d').is_checked() and not page.locator('#y').is_checked() and not page.locator('#n').is_checked()
            assert not page.evaluate('window.sent===true')
            assert filler.model_calls==filler.questions==0
        finally:browser.close()


def test_only_visible_ashby_header_metadata_reaches_extraction_input():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page()
        try:
            page.set_content('''<div class=ashby-job-posting-left-pane><h1>Platform Engineer</h1>
            <p>Sunnyvale, California</p><p>$120,000 - $150,000</p></div>
            <div hidden><div class=ashby-job-posting-left-pane>Wrong hidden job</div></div>
            <div style="display:none" class=posting-headline>Hidden role</div>
            <div class=ashby-job-posting-right-pane>Build services.</div>''')
            header=_header_text(page)
            assert len(header)==1 and 'Wrong hidden' not in str(header) and 'Hidden role' not in str(header)
            source=extraction_source(['Platform Engineer'],header,None,'Build services.')
            assert 'Sunnyvale, California' in source and '$120,000 - $150,000' in source
            assert source.endswith('[job description]\nBuild services.')
        finally:browser.close()
