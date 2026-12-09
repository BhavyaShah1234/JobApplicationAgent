"""A blank application parent must not hide a visible provider restriction."""
from types import SimpleNamespace
import json

import pytest
from playwright.sync_api import sync_playwright

from jobagent.tools import challenge


@pytest.fixture
def page():
    """Real local Chrome; route every request to fixture HTML, with no network."""
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        yield browser.new_page()
        browser.close()


def load(page, text, *, hidden=False):
    """Load a body containing only the provider frame, as in the observed portal."""
    source = 'https://jobs.example.test/application'
    provider = 'https://geo.captcha-delivery.com/captcha/?fixture=private'
    style = 'display:none' if hidden else 'width:360px;height:260px'
    page.route('**/*', lambda route: route.fulfill(status=200, content_type='text/html',
        body=f'<iframe src="{provider}" style="{style}"></iframe>' if route.request.url == source
        else f'<h1>{text}</h1>'))
    page.goto(source)
    assert page.locator('body').inner_text() == ''
    return next(f for f in page.frames if f.url == provider)


def test_visible_restriction_in_a_blank_parent_is_not_a_puzzle(page):
    load(page, 'Access is temporarily restricted')
    assert challenge.detect(page).kind == 'access-restricted'


def test_blank_parent_with_an_actual_puzzle_still_requests_a_human(page):
    load(page, 'Slide right to secure your access')
    assert challenge.detect(page).kind == 'datadome'


def test_hidden_provider_restriction_is_not_reported_as_a_visible_restriction(page):
    load(page, 'Access is temporarily restricted', hidden=True)
    # A hidden provider frame under a blank parent is neither a visible provider puzzle nor a
    # visible network-restriction finding: detection stays conservative as 'unknown' (see
    # test_challenge_frame_visibility), never 'clear'.
    assert challenge.detect(page).kind == 'unknown'


def test_blank_puzzle_turning_into_restriction_interrupts_the_first_human_wait(page, tmp_path, monkeypatch):
    frame = load(page, 'Slide right to secure your access')
    initial = challenge.detect(page)
    assert initial.kind == 'datadome'
    calls = []

    def ask(*args, **kwargs):
        calls.append(1)
        frame.locator('body').evaluate("e => e.textContent='Access is temporarily restricted'")
        kwargs['done_when']()
        pytest.fail('The restriction must stop the wait before a second question')

    monkeypatch.setattr(challenge, 'screenshot', lambda *args: None)
    controller = challenge.Controller(SimpleNamespace(ask=ask), lambda _: True, tmp_path, lambda _: None)
    with pytest.raises(challenge.Blocked, match='temporarily restricted'):
        controller.wait(page, initial)
    assert calls == [1]
    diagnostic = json.loads(next(tmp_path.glob('*.json')).read_text())
    assert diagnostic['state'] == 'blocked'
