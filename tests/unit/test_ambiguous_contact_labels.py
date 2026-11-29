"""Two controls captioned Type do not share an applicant fact or learned reply."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.tools import forms, learned
from jobagent.filling.facts import Fact
from jobagent.filling.planned import PlannedFiller


@pytest.mark.parametrize('identity,label,expected', [
    ('PersonProfileFields.PhoneType', 'Type', 'Phone Device Type'),
    ('PersonProfileFields.AddressType', 'Type', 'Address Type'),
    ('PersonProfileFields.PhoneNumber', 'Number', 'Phone Number'),
    ('phone_type', 'Type', 'Phone Device Type'),
    ('HeadphoneType', 'Type', 'Type'),
    ('other_type', 'Type', 'Type'),
])
def test_reader_uses_explicit_control_semantics_for_opaque_contact_captions(identity, label, expected):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page()
        try:
            page.set_content(f'<label for="{identity}">{label}</label><select id="{identity}"><option>Home</option><option>Mobile</option></select>')
            assert forms.read_page(page).fields[0].label == expected
        finally:
            browser.close()


def test_native_filler_distinguishes_phone_and_address_type_with_legacy_opaque_fact():
    facts = [Fact('phone', ['Phone Device Type'], 'Mobile', 'applicant/phone'),
        Fact('address', ['Address Type'], 'Home', 'owner/address-type-test-choice'),
        Fact('old', ['Type'], 'Home', 'learned:fixture:Type')]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page()
        try:
            page.set_content('<form><label for="PhoneType">Type</label><select id="PhoneType" required><option>Home</option><option>Mobile</option></select>'
                '<label for="AddressType">Type</label><select id="AddressType" required><option>Work</option><option>Home</option></select>'
                '<button>Submit Application</button></form><script>document.querySelector("form").onsubmit=e=>{e.preventDefault();window.sent=true}</script>')
            result = PlannedFiller(facts, lambda _: pytest.fail('Both distinct facts are supplied')).fill(page, advance_pages=False)
            assert result['state'] == 'page_complete'
            assert page.locator('#PhoneType').input_value() == 'Mobile'
            assert page.locator('#AddressType').input_value() == 'Home'
            assert page.evaluate('window.sent===true') is False
        finally:
            browser.close()


@pytest.mark.parametrize('label', ['Type', 'Number'])
def test_opaque_literals_are_not_reused_or_promoted_to_company_wide_answers(tmp_path, monkeypatch, label):
    from jobagent.config import get_settings
    monkeypatch.setenv('DATA_DIR', str(tmp_path))
    get_settings.cache_clear()
    try:
        assert not learned.reusable({'question': label, 'answer': 'Home'})
        saved = learned.add(label, ['Work', 'Home'], 'Home', 'fixture', 'portal')
        assert saved.get('stored') is False
        assert learned.load() == []
        assert learned.reusable({'question': 'Phone Device Type', 'answer': 'Mobile'})
        assert learned.reusable({'question': label, 'instructions': 'Use Mobile only for phone device type.'})
    finally:
        get_settings.cache_clear()
