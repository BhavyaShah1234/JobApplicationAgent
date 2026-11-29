"""A human verification handoff belongs inside the wait for a page transition."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.tools import challenge, forms, wizard


@pytest.fixture
def page():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page()
        page.set_content('<h1>Candidate Profile</h1><label>Email<input value="owner@example.test"></label>'
                         '<button disabled>Submit Profile</button>')
        yield page
        browser.close()


def test_transition_wait_hands_verification_to_the_native_handler_before_exhausting_its_budget(page, monkeypatch):
    before = wizard.state_of(page, forms.read_page(page))
    calls = []

    def human_handler(current):
        assert current is page
        calls.append('guard')
        if len(calls) == 1:
            # Stand in for the owner taking longer than the ordinary polling budget.
            # No CAPTCHA widget is clicked or answered by this fixture.
            page.wait_for_timeout(100)
            page.evaluate('''() => setTimeout(() => {
                document.body.innerHTML = '<h1>EEO</h1><label>Disclosure<select><option>Prefer not to say</option></select></label><button>Submit Application</button>';
            }, 35)''')
            return True
        return False

    monkeypatch.setattr(challenge, 'guard', human_handler)
    verdict, view, _, _ = wizard.wait_for_progress(page, before, attempts=4, wait_ms=20, settle_ms=0)
    assert verdict == 'advanced'
    assert calls
    assert view.fields[0].label == 'Disclosure'
    assert page.get_by_role('button', name='Submit Application').count() == 1


def test_transition_wait_propagates_an_unresolved_human_verification_without_any_retry_click(page, monkeypatch):
    before = wizard.state_of(page, forms.read_page(page))

    def unavailable(_):
        raise challenge.Blocked('Owner unavailable')

    monkeypatch.setattr(challenge, 'guard', unavailable)
    with pytest.raises(challenge.Blocked, match='Owner unavailable'):
        wizard.wait_for_progress(page, before, attempts=1, wait_ms=1, settle_ms=0)
    assert page.get_by_role('button', name='Submit Profile').is_disabled()
