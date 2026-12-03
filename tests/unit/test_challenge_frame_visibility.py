"""challenge.detect must not run selectors inside hidden or inactive frames, must still see every visible verification frame (nested, or
under a blank parent), and a crashed or closed page is a technical stop, never a question for a person.

Real headless Chrome on private routed pages (nothing leaves the machine). A spy on ``Frame.locator`` records which frame documents are
queried and can forbid one: the hidden frames' documents are never touched. Every hidden variant has a control that differs only by being
visible; the control is detected, so the guard is what makes the difference."""
import time
from types import SimpleNamespace

import pytest
from playwright.sync_api import Frame, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from jobagent.tools import challenge
from jobagent.tools.hitl import HitlTimeout
from page_fakes import EventPage

PORTAL = "https://portal.example.test/apply"
OUTER = "https://portal.example.test/outer"
ADS = "https://ads.example.test/inner"
PROVIDER = "https://newassets.hcaptcha.com/captcha/v1/abc/static/hcaptcha.html"
DATADOME = "https://geo.captcha-delivery.com/captcha/?initialCid=AHr"
HC = f'<iframe src="{PROVIDER}" width="300" height="120"></iframe>'
TEXT = "<h1>Apply for Platform Engineer</h1><p>Fill in your details.</p>"


def doc(body):
    return f"<!doctype html><html><body>{body}</body></html>"


class Site:
    def __init__(self):
        self.html = {}

    def handler(self, route):
        url = route.request.url
        if url in self.html:
            return route.fulfill(status=200, content_type="text/html", body=self.html[url])
        route.fulfill(status=200, content_type="text/html", body=doc("<p>provider</p>"))


@pytest.fixture(scope="module")
def chrome():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        yield browser
        browser.close()


@pytest.fixture
def site(chrome):
    context = chrome.new_context(viewport={"width": 1280, "height": 800})
    pages = Site()
    context.route("**/*", pages.handler)
    pages.context = context
    yield pages
    context.close()


def open_page(site, main_body, **frames):
    site.html[PORTAL] = doc(main_body)
    for url, body in frames.items():
        site.html[url] = doc(body)
    page = site.context.new_page()
    page.goto(PORTAL)
    page.wait_for_load_state("load")
    page.wait_for_timeout(300)
    return page


@pytest.fixture
def spy(monkeypatch):
    """Records every frame document that detect() queries; forbid= raises on those, fail= makes them fail like a real inspection error."""
    seen, forbid, fail = [], [], []
    real = Frame.locator

    def locator(self, *args, **kwargs):
        seen.append(self.url)
        if any(self.url.startswith(p) for p in forbid):
            raise AssertionError(f"a hidden frame's document was queried: {self.url}")
        if any(self.url.startswith(p) for p in fail):
            raise RuntimeError("inspection failed")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Frame, "locator", locator)
    return SimpleNamespace(seen=seen, forbid=forbid, fail=fail, queried=lambda prefix: any(u.startswith(prefix) for u in seen))


# --- hidden or inactive frames are never queried -------------------------------------------------------------------------------------

def ads(style):
    return f'<iframe src="{ADS}" {style}></iframe>'


HIDDEN = {
    "display none": (ads('style="display:none"'), ads('style="display:block" width="400" height="300"')),
    "zero size": (ads('width="0" height="0"'), ads('width="400" height="300"')),
    "visibility hidden": (ads('style="visibility:hidden" width="400" height="300"'), ads('style="visibility:visible" width="400" height="300"')),
    "transparent": (ads('style="opacity:0" width="400" height="300"'), ads('style="opacity:1" width="400" height="300"')),
    "far off to the left": (ads('style="position:absolute;left:-9999px" width="400" height="300"'), ads('style="position:absolute;left:10px" width="400" height="300"')),
    "inside a hidden ancestor": (f'<div style="display:none">{ads("width=400 height=300")}</div>', f'<div>{ads("width=400 height=300")}</div>'),
}


@pytest.mark.parametrize("name", HIDDEN)
def test_a_hidden_or_inactive_frame_is_never_queried_and_its_widget_is_not_a_challenge(site, spy, name):
    hidden, visible = HIDDEN[name]
    spy.forbid.append("https://ads.example.test/")
    page = open_page(site, TEXT + hidden, **{ADS: HC})
    assert challenge.detect(page) is None, name
    assert not spy.queried("https://ads.example.test/"), name                       # the guard would have raised, and detect would not be None
    spy.forbid.clear()
    spy.seen.clear()
    page = open_page(site, TEXT + visible, **{ADS: HC})                              # the control: the same frame, shown
    block = challenge.detect(page)
    assert block is not None and block.kind == "hcaptcha", name
    assert spy.queried("https://ads.example.test/"), name


def test_a_hidden_frame_inside_a_visible_one_is_skipped_while_its_visible_parent_is_inspected(site, spy):
    spy.forbid.append("https://ads.example.test/")
    page = open_page(site, TEXT + f'<iframe src="{OUTER}" width="600" height="400"></iframe>',
                     **{OUTER: '<p>Portal form</p><iframe src="%s" style="display:none"></iframe>' % ADS, ADS: HC})
    assert challenge.detect(page) is None
    assert spy.queried(OUTER) and not spy.queried("https://ads.example.test/")


# --- visible verification frames are still detected ----------------------------------------------------------------------------------

def test_a_visible_verification_widget_is_detected(site, spy):
    page = open_page(site, TEXT + HC)
    assert challenge.detect(page).kind == "hcaptcha"


def test_a_visible_widget_inside_a_visible_portal_frame_is_detected(site, spy):
    """iCIMS puts the hCaptcha inside its own iframe."""
    page = open_page(site, TEXT + f'<iframe src="{OUTER}" width="700" height="500"></iframe>', **{OUTER: "<p>Portal form</p>" + HC})
    block = challenge.detect(page)
    assert block is not None and block.kind == "hcaptcha" and spy.queried(OUTER)


def test_a_visible_provider_frame_under_a_blank_parent_names_the_challenge(site, spy):
    page = open_page(site, f'<iframe src="{OUTER}" width="700" height="500"></iframe>', **{OUTER: "<p>Portal form</p>" + HC})
    page.evaluate("document.body.firstChild && 0")
    assert page.locator("body").inner_text().strip() == ""                           # the parent really is blank
    block = challenge.detect(page)
    assert block is not None and block.kind == "hcaptcha"


def test_a_hidden_provider_frame_under_a_blank_parent_is_not_called_a_visible_challenge(site, spy):
    page = open_page(site, f'<iframe src="{DATADOME}" style="display:none"></iframe>')
    assert page.locator("body").inner_text().strip() == ""
    block = challenge.detect(page)
    assert block is not None and block.kind == "unknown"                              # blank or transitioning, but not a provider's puzzle
    page = open_page(site, f'<iframe src="{DATADOME}" width="400" height="300"></iframe>')
    assert challenge.detect(page).kind == "datadome"                                  # the control: shown


def test_an_inspection_failure_in_an_active_frame_stays_unknown_never_clear(site, spy):
    spy.fail.append(OUTER)
    page = open_page(site, TEXT + f'<iframe src="{OUTER}" width="700" height="500"></iframe>', **{OUTER: "<p>Portal form</p>" + HC})
    block = challenge.detect(page)
    assert block is not None and block.kind == "unknown" and "Frame inspection failed" in block.excerpt


def test_other_hidden_frames_do_not_hide_a_visible_challenge(site, spy):
    spy.forbid.append("https://ads.example.test/")
    page = open_page(site, TEXT + ads('style="display:none"') + HC, **{ADS: HC})
    assert challenge.detect(page).kind == "hcaptcha"
    assert not spy.queried("https://ads.example.test/")


# --- frame activity on page doubles ---------------------------------------------------------------------------------------------------

class Dbl:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def test_frame_activity_cannot_be_told_on_a_double_so_the_frame_is_inspected_as_before():
    main = Dbl()
    frame = Dbl(page=Dbl(main_frame=main), parent_frame=main, url="https://x.test/f")
    assert challenge._frame_active(frame) is True                                     # no frame_element(): cannot tell, so look
    assert challenge._frame_active(Dbl(url="https://x.test/g")) is True               # no page at all
    assert challenge._frame_active(main) is True


def test_a_detached_frame_is_inactive_and_a_failing_frame_element_is_active():
    main = Dbl()
    detached = Dbl(page=Dbl(main_frame=main), parent_frame=main, is_detached=lambda: True)
    assert challenge._frame_active(detached) is False

    def broken():
        raise RuntimeError("transitional")
    unknown = Dbl(page=Dbl(main_frame=main), parent_frame=main, is_detached=lambda: False, frame_element=broken)
    assert challenge._frame_active(unknown) is True


# --- a crashed or closed page is a technical stop ----------------------------------------------------------------------------------

class Ask:
    """A hitl that must never be asked."""
    def __init__(self):
        self.calls = []

    def ask(self, *args, **kwargs):
        self.calls.append(args)
        raise AssertionError("a person was asked about a dead page")


def no_ui(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a screenshot of a dead page was attempted")
    monkeypatch.setattr(challenge, "screenshot", refuse)


def test_a_closed_page_is_a_technical_stop_with_no_question(site, monkeypatch, tmp_path):
    no_ui(monkeypatch)
    page = open_page(site, TEXT)
    assert challenge.detect(page) is None                                             # the control: alive and clear
    page.close()
    block = challenge.detect(page)
    assert block is not None and block.kind == "page-crashed"
    hitl = Ask()
    with pytest.raises(challenge.Blocked, match="technical"):
        challenge.Controller(hitl, out_dir=tmp_path).wait(page, block)
    assert hitl.calls == [] and list(tmp_path.iterdir()) == []                        # no diagnostic file either: nothing was waiting for a person


def test_a_really_crashed_renderer_is_a_technical_stop_and_guard_asks_nobody(site, monkeypatch, tmp_path):
    no_ui(monkeypatch)
    page = open_page(site, TEXT)
    hitl = Ask()
    with challenge.session(page, hitl, out_dir=tmp_path) as controller:
        try:
            page.goto("chrome://crash", timeout=8000)
        except Exception:
            pass
        page.wait_for_timeout(500)
        block = challenge.detect(page)
        assert block is not None and block.kind == "page-crashed", block
        assert page in challenge._gone_pages                                          # the real 'crash' event was seen by the session
        with pytest.raises(challenge.Blocked, match="technical"):
            challenge.guard(page)
    assert hitl.calls == [] and controller.cycles == 0


def test_a_slow_but_alive_page_is_not_called_a_crash():
    """A timeout is not a crash: it keeps the ordinary inspection-failure behaviour."""
    page = Dbl(url="https://portal.example.test/apply?x=1", is_closed=lambda: False, title=lambda: (_ for _ in ()).throw(PlaywrightTimeout("Timeout 5000ms exceeded.")),
               locator=lambda s: None)
    block = challenge.detect(page)
    assert block.kind == "unknown" and block.excerpt == "Page inspection failed"


@pytest.mark.parametrize("message", ["Page crashed", "Target page, context or browser has been closed", "Browser has been closed", "Target crashed"])
def test_the_browsers_own_crash_and_close_errors_count_but_other_errors_do_not(message):
    def gone():
        raise RuntimeError(message)
    page = Dbl(url="https://portal.example.test/apply", is_closed=lambda: False, title=gone, locator=lambda s: None)
    assert challenge.detect(page).kind == "page-crashed"
    other = Dbl(url="https://portal.example.test/apply", is_closed=lambda: False, title=lambda: (_ for _ in ()).throw(RuntimeError("element not found")),
                locator=lambda s: None)
    assert challenge.detect(other).kind == "unknown"


def test_a_page_that_dies_while_a_person_is_asked_ends_the_wait(monkeypatch, tmp_path):
    """The wait polls detect(); a page that is gone then stops the wait with a technical Blocked instead of waiting out the deadline."""
    page = EventPage()
    page.url = "https://portal.example.test/apply"
    page.bring_to_front = lambda: None
    page.wait_for_timeout = lambda ms: None
    page.locator = lambda selector: SimpleNamespace(inner_text=lambda timeout=None: "")
    monkeypatch.setattr(challenge, "screenshot", lambda *a: None)
    states = iter([challenge.Challenge("page-crashed", page.url, "gone")])
    monkeypatch.setattr(challenge, "detect", lambda p, **kw: next(states))
    asked = []

    class Hitl:
        def ask(self, prompt, done_when=None, timeout_s=0, poll_s=2):
            asked.append(prompt)
            done_when()                                                              # the poll: raises Blocked when the page is gone
            return "done"
    block = challenge.Challenge("cloudflare", page.url, "Verification detected")
    with pytest.raises(challenge.Blocked, match="technical"):
        challenge.Controller(Hitl(), out_dir=tmp_path).wait(page, block)
    assert len(asked) == 1                                                            # the person had been asked about a real challenge first


def test_the_session_only_uses_page_events_when_the_page_has_them():
    plain = Dbl(url="https://portal.example.test/apply")
    with challenge.session(plain, None) as controller:                                # a double with no .on() works unchanged
        assert controller is not None
    page = EventPage()
    with challenge.session(page, None):
        assert set(page.listeners) == {"crash", "close"}
    assert all(not callbacks for callbacks in page.listeners.values())                # and removes its listeners afterwards
