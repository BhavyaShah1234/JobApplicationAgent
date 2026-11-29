"""No-submit holds the last trusted iCIMS step even without a Review label."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.tools import forms


@pytest.mark.browser
@pytest.mark.parametrize('final_label', ['Portal Specific Forms', 'Voluntary Disclosure Forms', 'Job Specific Questions'])
@pytest.mark.parametrize('caption', ['Continue', 'Next', 'Submit'])
def test_final_numbered_step_never_advances_under_a_generic_caption(final_label, caption):
    labels = ['Candidate Profile', 'Candidate Questions', final_label]
    tracker = ''.join(f'<li id="Step_{i}" class="iCIMS_Steps_{"Current" if i==3 else "NotCurrent"}">'
        f'Step {i} of 3. {label}({"Current" if i==3 else "Completed"} Step)</li>'
        for i,label in enumerate(labels,1))
    html = f'<ol>{tracker}</ol><form method=post><label>Signature<input value="Owner Name"></label><button>{caption}</button></form>'
    html += '<script>document.querySelector("form").onsubmit=e=>{e.preventDefault();window.sent=true}</script>'
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page()
        try:
            page.route('**/*', lambda r: r.fulfill(content_type='text/html', body=html))
            page.goto('https://portal.example.test/jobs/42/role/forms')
            assert forms.advance(page, forms.read_page(page)) is None
            assert page.evaluate('window.sent===true') is False
        finally:
            browser.close()
