"""An optional LinkedIn popup must not replace the job application's working tab."""
import pytest
from playwright.sync_api import sync_playwright
from jobagent.tools import forms


@pytest.mark.parametrize('destination,follow', [
    ('https://www.linkedin.com/login', False),
    ('https://linkedin.com/uas/login', False),
    ('https://application.example.test/apply/123', True),
])
def test_next_keeps_the_real_form_when_an_optional_social_widget_opens(destination, follow):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        ctx = browser.new_context()
        ctx.route('**/*', lambda r: r.fulfill(status=200, content_type='text/html',
                  body='<h1>Candidate destination</h1><label>Email<input type=email></label>'))
        page = ctx.new_page()
        page.goto('https://jobs.example.test/apply/123')
        page.set_content('''<h1>Personal information</h1><label>First name<input value=Fixture></label>
        <button type=button id=next>Next</button><script>
        document.getElementById('next').onclick=()=>{
          window.open(''' + repr(destination) + ''','_blank');
          document.body.innerHTML='<h1>Additional questions</h1><label>Expected salary<input></label><button type=button>Submit Application</button>';
        };</script>''')
        view = forms.read_page(page)
        assert forms.advance(page, view) == 'Next'
        assert len(ctx.pages) == 1
        if follow:
            assert page.url == destination
            assert page.get_by_role('heading', name='Candidate destination').is_visible()
        else:
            assert page.url == 'https://jobs.example.test/apply/123'
            assert page.get_by_role('heading', name='Additional questions').is_visible()
            assert forms.read_page(page).fields[0].label == 'Expected salary'
        browser.close()
