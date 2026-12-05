"""Real-browser keyboard entry and selected-route visibility on the built dashboard."""

import threading

import pytest
from playwright.sync_api import sync_playwright

from jobagent.config import Settings
from jobagent.dashboard.server import make_server


@pytest.mark.browser
@pytest.mark.parametrize("width", [360, 768, 1280])
def test_deep_links_preserve_skip_link_and_keep_selected_route_visible(tmp_path, width):
    """Automatic navigation scrolling must preserve the first keyboard stop.

    Args:
        tmp_path: Private state root, unrelated to the live dashboard.
        width: Phone, tablet or desktop viewport width.
    """
    settings = Settings(state_dir=tmp_path / "state", outputs_dir=tmp_path / "outputs", data_dir=tmp_path / "data")
    server = make_server(settings, "127.0.0.1", 0, novnc_url="", read_only=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            try:
                context = browser.new_context(viewport={"width": width, "height": 900})
                context.add_cookies([{"name": "jobagent_dashboard", "value": server.token, "url": origin}])
                page = context.new_page()
                for route in ("overview", "jobs", "browser", "questions", "review", "queue", "runs", "outcomes"):
                    page.goto(f"{origin}/{route}")
                    selected = page.locator('nav[aria-label="Main"] a[aria-current="page"]')
                    selected.wait_for()
                    page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
                    assert selected.get_attribute("href") == f"/{route}"
                    assert selected.evaluate("""a => {
                        const link = a.getBoundingClientRect(), nav = a.closest('nav').getBoundingClientRect();
                        return link.left >= nav.left - 1 && link.right <= nav.right + 1;
                    }"""), f"Selected route is outside its navigation viewport: {route}, {width}"
                    page.keyboard.press("Tab")
                    skip = page.get_by_role("link", name="Skip to content")
                    assert skip.evaluate("a => a === document.activeElement"), f"First Tab skipped the skip link: {route}, {width}"
                    assert skip.evaluate("a => a.getBoundingClientRect().top >= 0")
                    page.keyboard.press("Enter")
                    assert page.locator("main").evaluate("e => e === document.activeElement")
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
