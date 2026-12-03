"""A decorative ARIA choice and its labelled native input are one answer."""
import pytest
from playwright.sync_api import sync_playwright
from jobagent.tools import forms


@pytest.fixture
def page():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        yield browser.new_page()
        browser.close()


@pytest.mark.parametrize('kind', ['checkbox', 'radio'])
@pytest.mark.parametrize('explicit_for', [False, True])
def test_choice_proxies_do_not_create_bare_yes_no_questions_or_cross_groups(page, kind, explicit_for):
    html = ''
    for n, title in enumerate(('Do you require sponsorship?', 'Have you worked here before?')):
        html += '<fieldset><legend>' + title + '*</legend>'
        for i, option in enumerate(('Yes', 'No')):
            for_attr = f'for="f{n}-{i}"' if explicit_for else ''
            html += f'''<label class=jv-input-group-row {for_attr}>
              <i role={kind} tabindex=0 aria-checked=false style="display:inline-block;width:16px;height:16px"></i>
              <input id="f{n}-{i}" name="repeated-option-name" type={kind} value="{option}" style="display:none" required>
              {option}</label>'''
        html += '</fieldset>'
    page.set_content(html)
    view = forms.read_page(page)
    assert len(view.fields) == 2
    assert [f.options for f in view.fields] == [['Yes', 'No'], ['Yes', 'No']]
    assert all(f.required for f in view.fields)
    assert 'sponsorship' in view.fields[0].label and 'worked' in view.fields[1].label
    # The two radio groups must have independent browser names as well as reader
    # scopes to retain different selections; checkbox groups share a name safely.
    if kind == 'radio':
        page.locator('fieldset').nth(1).locator('input').evaluate_all("es=>es.forEach(e=>e.name='second')")
    for f, answer in zip(view.fields, ('Yes', 'No')):
        forms.fill_field(page, view, f, answer, {})
    after = forms.read_page(page)
    assert [f.value for f in after.fields] == ['Yes', 'No']


def test_a_role_only_checkbox_without_native_owner_remains_a_question(page):
    page.set_content('<label>Consent <span role=checkbox aria-checked=false tabindex=0 style="display:inline-block;width:20px;height:20px"></span></label>')
    view = forms.read_page(page)
    assert len(view.fields) == 1 and view.fields[0].kind == 'checkbox'
    assert view.fields[0].label == 'Consent'


def test_a_native_input_in_another_label_does_not_suppress_a_standalone_aria_choice(page):
    page.set_content('''<label for=elsewhere>Standalone consent<span role=checkbox aria-checked=false
       style="display:inline-block;width:20px;height:20px"></span></label>
       <fieldset><legend>Other question</legend><label><input id=elsewhere type=checkbox>Other answer</label></fieldset>''')
    view = forms.read_page(page)
    assert len(view.fields) == 2
    assert any(f.label == 'Standalone consent' for f in view.fields)


def test_hidden_choices_never_click_through_an_unrelated_overlay(page):
    from playwright.sync_api import TimeoutError
    page.set_content('''<fieldset><legend>Choose a preference</legend>
      <label><input id=one name=p type=checkbox style="display:none">Yes</label>
      <label><input id=two name=p type=checkbox style="display:none">No</label></fieldset>
      <div style="position:fixed;inset:0;background:white;z-index:100"></div>''')
    view = forms.read_page(page)
    with pytest.raises(TimeoutError):
        forms.fill_field(page, view, view.fields[0], 'Yes', {})
    assert page.locator('input').evaluate_all('es=>es.every(e=>!e.checked)')


def test_a_timeout_after_the_native_choice_changes_does_not_toggle_it_back(page, monkeypatch):
    from playwright.sync_api import Locator, TimeoutError
    page.set_content('''<fieldset><legend>Choose a preference</legend>
      <label><input name=p type=checkbox onchange="window.changes=(window.changes||0)+1">Yes</label>
      <label><input name=p type=checkbox>No</label></fieldset>''')
    native = Locator.set_checked
    def uncertain(self, checked, **kwargs):
        native(self, checked, **kwargs)
        raise TimeoutError('Transport timed out after the choice took effect')
    monkeypatch.setattr(Locator, 'set_checked', uncertain)
    view = forms.read_page(page)
    forms.fill_field(page, view, view.fields[0], 'Yes', {})
    assert forms.read_page(page).fields[0].value == 'Yes'
    assert page.evaluate('window.changes') == 1
