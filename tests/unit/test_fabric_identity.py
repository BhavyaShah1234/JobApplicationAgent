"""Generated Fabric IDs must not restart already verified questions on render."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.tools import forms
from jobagent.filling.facts import Fact
from jobagent.filling.planned import PlannedFiller


@pytest.fixture
def page():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        try:
            page = browser.new_page()
            page.context.jobagent_policy = lambda _: None
            yield page
        finally:
            browser.close()


def test_native_filler_does_not_refill_retained_city_when_fabric_changes_its_id(page, monkeypatch):
    page.set_content('''<h1>Application</h1><form>
      <label id=caption for=FabricTextField-91>City</label>
      <input id=FabricTextField-91 name=city required>
      <button type=submit onclick="window.sent=true;return false">Submit Application</button>
      </form><script>
      window.writes=0;
      document.querySelector('input').addEventListener('input',e=>{
        window.writes++;
        e.target.id='FabricTextField-'+(91+window.writes);
        document.getElementById('caption').htmlFor=e.target.id;
      });</script>''')
    fills = []
    native_fill = forms.fill_field

    def counted_fill(*args, **kwargs):
        fills.append(args[2].label)
        return native_fill(*args, **kwargs)

    monkeypatch.setattr(forms, 'fill_field', counted_fill)
    filler = PlannedFiller([Fact('city', ['City'], 'Tempe', 'owner')],
                           lambda _: pytest.fail('The saved city does not need HITL'))
    result = filler.fill(page, max_rounds=3, advance_pages=False)
    assert result['state'] == 'page_complete'
    assert page.locator('input').input_value() == 'Tempe'
    assert fills == ['City']
    assert page.evaluate('window.writes') > 0
    assert not page.evaluate('!!window.sent')


def test_regenerated_id_preserves_question_but_not_a_replaced_node_reference(page):
    page.set_content('<h1>Application</h1><label>City<input id=FabricTextField-91></label>')
    before = forms.read_page(page).fields[0]
    page.locator('input').evaluate("e=>e.outerHTML='<input id=FabricTextField-140>'")
    after = forms.read_page(page).fields[0]
    assert before.identity == after.identity
    assert before.locator_ref != after.locator_ref


def test_duplicate_questions_keep_distinct_field_identities(page):
    page.set_content('<h1>Application</h1><label>City<input id=FabricTextField-91></label>'
                     '<label>City<input id=FabricTextField-92></label>')
    fields = forms.read_page(page).fields
    assert len(fields) == 2
    assert fields[0].identity != fields[1].identity


def test_changed_question_and_author_defined_id_are_not_conflated(page):
    page.set_content('<h1>Application</h1><label>City<input id=FabricTextField-91></label>')
    before = forms.read_page(page).fields[0]
    page.locator('label').evaluate("e=>e.firstChild.textContent='Previous City'")
    after = forms.read_page(page).fields[0]
    assert before.identity != after.identity
    page.set_content('<label>City<input id=city></label>')
    assert forms.read_page(page).fields[0].identity == 'id:city'
