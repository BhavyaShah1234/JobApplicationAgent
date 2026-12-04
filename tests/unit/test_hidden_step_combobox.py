"""Concealed future menus wait for their step; active native constraints stay enforced."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.filling.discovery import Discovery
from jobagent.filling.facts import Fact
from jobagent.filling.planned import PlannedFiller
from jobagent.tools import forms


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as pw:
        instance = pw.chromium.launch(channel='chrome', headless=True)
        yield instance
        instance.close()


@pytest.fixture
def page(browser):
    value = browser.new_page()
    value.context.jobagent_policy = lambda _: None
    yield value
    value.close()


def inventory(page):
    observer = Discovery(page)
    try:
        return observer.inventory()['fields']
    finally:
        observer.close()


@pytest.mark.parametrize('conceal', ['hidden', 'style="display:none"', 'aria-hidden=true'])
def test_hidden_future_menu_is_reinventoried_when_its_step_appears(page, conceal):
    page.set_content(f'''<h1>Application</h1><form onsubmit="window.sent=true;return false">
      <section id=current><label>Email<input type=email></label>
      <button type=button onclick="current.hidden=true;future.hidden=false;future.removeAttribute('style');future.removeAttribute('aria-hidden')">Next</button></section>
      <section id=future {conceal}><label>Gender<select role=combobox aria-label=Gender aria-required=true>
      <option value="">Choose</option><option>Prefer not to say</option></select></label>
      <button type=submit>Submit Application</button></section></form>''')
    assert [x['label'] for x in inventory(page)] == ['Email']
    agent = PlannedFiller([
        Fact('email', ['Email'], 'person@example.test', 'applicant/contact'),
        Fact('gender', ['Gender'], 'Prefer not to say', 'applicant/demographics'),
    ], lambda _: pytest.fail('Known visible answers need no assistance'))
    result = agent.fill(page)
    assert result['state'] == 'review', result['blockers']
    assert page.locator('select').input_value() == 'Prefer not to say'
    assert [x['label'] for x in inventory(page)] == ['Gender']
    assert not page.evaluate('!!window.sent')


@pytest.mark.parametrize('control', [
    '<input role=combobox required>',
    '<select role=combobox required><option value="">Choose</option><option>Value</option></select>',
])
def test_hidden_invalid_menu_still_blocks_the_active_native_form(page, control):
    page.set_content('<h1>Application</h1><form onsubmit="window.sent=true;return false">'
                     '<label>Email<input type=email></label><div hidden><label>Deferred menu'
                     + control + '</label></div><button type=submit>Submit Application</button></form>')
    result = PlannedFiller([Fact('email', ['Email'], 'person@example.test', 'applicant/contact')],
                          lambda _: pytest.fail('Never answer concealed fields')).fill(page)
    assert result['state'] == 'blocked'
    assert any('concealed form control' in value for value in result['blockers'])
    assert forms.read_page(page).native_invalid == 1
    assert not page.evaluate('!!window.sent')


def test_hidden_menu_is_never_typed_or_focused_during_current_step(page):
    page.set_content('''<h1>Application</h1><form><label>Email<input type=email></label>
      <section hidden><label>Gender<input role=combobox aria-required=true
      oninput="window.touched=true" onfocus="window.touched=true"></label></section>
      <button type=button>Next</button></form>''')
    result = PlannedFiller([Fact('email', ['Email'], 'person@example.test', 'applicant/contact')],
                          lambda _: pytest.fail('Future menu is not a current question')).fill(page, advance_pages=False)
    assert result['state'] == 'page_complete', result['blockers']
    assert page.locator('[role=combobox]').input_value() == ''
    assert not page.evaluate('!!window.touched')


def test_visible_offscreen_menu_is_still_inventoried(page):
    page.set_content('<form><label style="display:block;margin-top:3000px">Gender'
                     '<input role=combobox aria-required=true></label></form>')
    items = inventory(page)
    assert len(items) == 1 and items[0]['label'] == 'Gender'
    assert items[0]['visible'] and items[0]['required']
