"""A read-only posting share box must not be planned as an applicant answer."""
import json
import pytest
from playwright.sync_api import sync_playwright
from jobagent.steps import apply
from jobagent.tools import forms

URL = 'https://employer.example.test/careers/118'

@pytest.mark.parametrize('tag', ['input', 'textarea'])
def test_share_box_does_not_block_opening_the_application(tag):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        try:
            page = browser.new_page()
            box = (f'<input readonly value="{URL}">' if tag == 'input' else
                   f'<textarea readonly>{URL}</textarea>')
            application = '<form><label>Name<input></label><label>Email<input type=email></label><label>Phone<input type=tel></label><button>Submit Application</button></form>'
            html = '<h1>Engineer</h1><label>Link to This Job' + box + '</label>' + (
                '<button type=button onclick=\'document.body.innerHTML=' + json.dumps(application) + '\'>Apply for This Job</button>')
            page.route(URL, lambda route: route.fulfill(content_type='text/html', body=html))
            page.goto(URL)
            assert forms.read_page(page).fields == []
            real_wait = page.wait_for_timeout
            page.wait_for_timeout = lambda ms: real_wait(min(ms, 10))
            result = apply._start(page, URL, None, lambda _: None, already_open=True)
            assert len(result.fields) == 3
            assert page.get_by_role('button', name='Submit Application').count() == 1
        finally:
            browser.close()

@pytest.mark.parametrize('box', [
    f'<label>Link to This Job<input value="{URL}"></label>',
    f'<form><label>Link to This Job<input readonly value="{URL}"></label></form>',
    '<label>Link to This Job<input readonly value="https://other.example.test/job"></label>',
    f'<label>Portfolio URL<input readonly value="{URL}"></label>',
    f'<label>Link to This Job<input readonly required value="{URL}"></label>',
    '<label>Link to This Job<input readonly value="javascript:alert(1)"></label>',
])
def test_editable_form_owned_or_unrelated_url_remains_a_field(box):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        try:
            page = browser.new_page()
            page.route(URL, lambda route: route.fulfill(content_type='text/html', body=box))
            page.goto(URL)
            assert len(forms.read_page(page).fields) == 1
        finally:
            browser.close()
