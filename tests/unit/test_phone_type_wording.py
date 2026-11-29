"""A personal mobile number matches offered cellular wording only in its field."""
import pytest

from jobagent.filling.facts import Fact, choice
from jobagent.filling.planned import PlannedFiller
from jobagent.tools.forms import Field


@pytest.mark.parametrize('kind', ['select', 'combobox', 'radio'])
def test_mobile_uses_the_only_offered_personal_cellular_type(kind):
    field = Field(0, kind, 'Phone Device Type *', required=True,
                  options=['Home', 'Home Cellular'], options_state='complete')
    assert choice(field, ['Mobile']) == 'Home Cellular'


@pytest.mark.parametrize('label', ['Address Type', 'Employment Type', 'Type', 'Headphone Type'])
def test_phone_aliases_do_not_apply_to_other_types(label):
    field = Field(0, 'select', label, options=['Home', 'Home Cellular'])
    assert choice(field, ['Mobile']) is None


@pytest.mark.parametrize('options,expected', [
    (['Home', 'Work'], None),
    (['Home', 'Work Mobile'], None),
    (['Home Cellular', 'Cellular'], None),
    (['Home Cellular', 'Mobile'], 'Mobile'),
    (['Home', 'Cellular'], 'Cellular'),
])
def test_ambiguous_or_different_phone_types_are_not_guessed(options, expected):
    assert choice(Field(0, 'select', 'Phone Device Type', options=options), ['Mobile']) == expected


def test_native_filler_uses_actual_lazy_menu_and_does_not_submit():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        try:
            page = browser.new_page()
            page.set_content('''<form onsubmit="event.preventDefault();window.sent=true">
              <label for=phone>Phone Device Type *</label>
              <button type=button id=phone aria-haspopup=listbox aria-expanded=false
                aria-controls=types onclick="document.querySelector('#types').hidden=false;
                this.setAttribute('aria-expanded','true')">Select One</button>
              <ul id=types role=listbox hidden>
                <li role=option onclick="pick(this)">Home</li>
                <li role=option onclick="pick(this)">Home Cellular</li>
              </ul><button>Submit Application</button></form>
              <script>function pick(e){document.querySelector('#phone').textContent=e.textContent;
                document.querySelector('#phone').setAttribute('aria-expanded','false');
                document.querySelector('#types').hidden=true}</script>''')
            filler = PlannedFiller([Fact('phone-type', ['Phone Device Type'], 'Mobile', 'applicant/phone')],
                                   lambda _: pytest.fail('The saved mobile type has an offered equivalent'))
            result = filler.fill(page, advance_pages=False)
            assert result['state'] == 'page_complete', result['blockers']
            assert page.locator('#phone').inner_text() == 'Home Cellular'
            assert page.evaluate('window.sent===true') is False
            assert filler.model_calls == filler.questions == 0
            row = next(r for r in result['records'] if r.get('fact_id') == 'phone-type')
            assert row['source'] == 'applicant/phone'
            assert row['chosen'] == row['readback'] == 'Home Cellular'
        finally:
            browser.close()
