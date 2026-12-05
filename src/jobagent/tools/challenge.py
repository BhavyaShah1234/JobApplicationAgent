"""Bot-protection challenges: detect them, hand them to the user, never solve them automatically.

`goto()` is the agent's navigation entry point: it backs off on 429/5xx responses and, when a
challenge page (Cloudflare, reCAPTCHA, hCaptcha, Google's "unusual traffic", PerimeterX, DataDome, …)
appears, captures it and waits for the user to resolve it in noVNC, then continues on its own.
"""

import random
import re
import time
import json
import os
import weakref
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from dataclasses import dataclass
from datetime import UTC, datetime

from playwright.sync_api import Page, Response
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from jobagent.tools.hitl import Hitl


def get_settings():
    from jobagent.config import get_settings as settings
    return settings()


def screenshot(page, path):
    from jobagent.tools.browser import screenshot as capture
    return capture(page, path)


def verification_location(page, *, desktop: bool = False) -> str:
    """Point a human to this session's browser rather than another display."""
    context = getattr(page, 'context', None)
    if desktop or getattr(context, 'jobagent_policy', None):
        return getattr(context, 'jobagent_desktop_view_url', '') or 'the dedicated desktop Chrome window'
    raw = os.environ.get('NOVNC_PORT', '6080')
    port = int(raw) if raw.isascii() and raw.isdigit() and len(raw) <= 5 else 6080
    if not 1 <= port <= 65535:
        port = 6080
    return f'http://127.0.0.1:{port}/vnc.html'


class Blocked(RuntimeError):
    """Navigation or application work stopped for a human challenge or access restriction."""
    pass


class DesktopFallback(Blocked):
    """The Docker application encountered a challenge and should open desktop Chrome."""


def safe_url(url):
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, p.path, "", ""))


def _url_or_blank(page) -> str:
    try:
        return safe_url(page.url)
    except Exception:
        return ""

# (name, text pattern on the page / title)
_TEXT_SIGNS = [
    ("cloudflare", re.compile(r"(?i)just a moment\.\.\.|checking (if the site connection is secure|your browser)|"
                              r"verify(ing)? you are (a )?human|performing security verification|cf-chl|ray id:.*cloudflare|performance & security by cloudflare")),
    # The portal has restricted this network for a while ("Access is temporarily restricted", DataDome / SmartRecruiters): there is
    # nothing to solve; further attempts only extend it. The run stops and the candidate waits.
    ("access-restricted", re.compile(r"(?i)access is temporarily restricted|temporarily (?:restricted|blocked) (?:your )?access")),
    ("google-unusual-traffic", re.compile(r"(?i)our systems have detected unusual traffic|/sorry/index")),
    ("human-verification", re.compile(r"(?is)\bverification required\b.{0,1800}\b(?:slide right to secure your access|"
                                       r"we detected unusual activity from your (?:device|network))\b")),
    ("perimeterx", re.compile(r"(?i)press (&|and) hold|px-captcha|please verify you are a human")),
    ("datadome", re.compile(r"(?i)datadome|captcha-delivery\.com")),
    ("access-denied", re.compile(r"(?i)^\s*access denied\b|you don.t have permission to access|request blocked|"
                                 r"blocked by .{0,40}security|are you a robot\??")),
]
# (name, CSS selector for an embedded challenge widget)
_WIDGET_SIGNS = [
    ("datadome", 'iframe[src*="captcha-delivery.com/captcha"]'),
    ("recaptcha", 'iframe[src*="recaptcha/"], iframe[title*="reCAPTCHA" i]'),
    ("hcaptcha", 'iframe[src*="hcaptcha.com"]'),
    ("turnstile", 'iframe[src*="challenges.cloudflare.com"], .cf-turnstile'),
    ("arkose", 'iframe[src*="arkoselabs"], iframe[src*="funcaptcha"]'),
]


# Is the element really shown: no ancestor hidden or (nearly) transparent, and inside the viewport horizontally
_SHOWN_JS = """e => { for (let n = e; n && n.nodeType === 1; n = n.parentElement) { const s = getComputedStyle(n);
  if (s.visibility === 'hidden' || s.display === 'none' || parseFloat(s.opacity) < 0.1) return false; }
  const r = e.getBoundingClientRect(); return r.right > 0 && r.left < innerWidth && r.top < innerHeight; }"""

# A page that has CRASHED or been CLOSED is a technical failure of the browser, not a verification for a person to solve: asking
# someone to "solve" a blank, dead page wastes the run. Only a confirmed state counts (closed, a crash/close event, or the browser's own
# error text); a slow or unresponsive page that is still alive stays an ordinary 'unknown' inspection failure.
_PAGE_GONE = re.compile(r"(?i)page crashed|target crashed|\bpage closed\b|\btarget closed\b|browser has been closed|"
                        r"(?:page|target|context|browser)[^.\n]{0,40}\b(?:has been|was|is) (?:closed|crashed)\b")
_gone_pages = weakref.WeakSet()           # pages whose real 'crash' or 'close' event fired in a session


def _page_gone(page, exc=None) -> bool:
    try:
        if page.is_closed():
            return True
    except Exception:
        pass
    try:
        if page in _gone_pages:
            return True
    except TypeError:
        pass
    return bool(exc is not None and _PAGE_GONE.search(f"{type(exc).__name__}: {exc}"))


def _frame_active(frame, known: dict | None = None) -> bool:
    """Is this frame really rendered? Every iframe element from this frame up to the top-level page must have a box, be visible and not
    be hidden or transparent. Hidden/inactive frames and identified optional social-profile buttons are not inspected. If that cannot be determined (a page double
    without these APIs, a transitional frame) the answer is True: look, exactly as before, and an inspection failure there stays an
    'unknown' challenge rather than silently clearing."""
    if known is None:
        known = {}
    from .profile_frames import optional_social_button
    if optional_social_button(frame):return False
    chain = []
    try:
        main = frame.page.main_frame
        current = frame
        while current is not None and current is not main and len(chain) < 20:
            chain.append(current)
            current = current.parent_frame
    except Exception:
        return True
    for item in chain:
        if item in known:
            if not known[item]:
                return False
            continue
        element, shown = None, True
        try:
            if item.is_detached():
                shown = False
            else:
                element = item.frame_element()
                box = element.bounding_box()
                shown = bool(box and box["width"] >= 8 and box["height"] >= 8 and element.is_visible() and element.evaluate(_SHOWN_JS))   # an iframe keeps a 2px border: a 0x0 one still measures 4x4
        except Exception:
            shown = True                      # cannot tell: inspect, as before
        finally:
            if element is not None:
                try:
                    element.dispose()
                except Exception:
                    pass
        known[item] = shown
        if not shown:
            return False
    return True


# This notice can appear below a long job description only after Submit. It
# requires human action in the same attempt, rather than another automatic click.
_APPLICATION_EMAIL_CODE = re.compile(
    r"(?is)\b(?:verification|security) code (?:was|has been) sent\b.{0,400}"
    r"\bto (?:submit|complete) (?:your|the) application\b.{0,200}\benter\b.{0,100}\bcode\b"
)


@dataclass
class Challenge:
    kind: str
    url: str
    excerpt: str


# A blank page whose only content is a verification provider's frame (SmartRecruiters shows DataDome's slider from
# geo.captcha-delivery.com in an iframe, with an empty top-level body): named by the frame's address.
_FRAME_KINDS = [
    ("datadome", re.compile(r"(?i)captcha-delivery\.com/captcha")),
    ("hcaptcha", re.compile(r"(?i)hcaptcha\.com/captcha")),
    ("cloudflare", re.compile(r"(?i)challenges\.cloudflare\.com/cdn-cgi/challenge-platform/.*/(?:turnstile|orchestrate)|/cdn-cgi/challenge-platform/h/[bg]/orchestrate")),
]


def _verification_frame(page: Page) -> str | None:
    try:
        known: dict = {}
        urls = [f.url for f in page.frames if f.url and f is not page.main_frame and _frame_active(f, known)]
    except Exception:
        return None
    for kind, pattern in _FRAME_KINDS:
        if any(pattern.search(u) for u in urls):
            return kind
    return None


def detect(page: Page, *, include_application_email: bool = True) -> Challenge | None:
    """Return the challenge on the page, if any. Visible widgets count; hidden/invisible reCAPTCHA badges don't."""
    try:
        title = page.title()
        text = page.locator("body").inner_text(timeout=5_000)
    except Exception as exc:
        if _page_gone(page, exc):
            return Challenge("page-crashed", _url_or_blank(page), "The browser page crashed or was closed")
        return Challenge("unknown", safe_url(page.url), "Page inspection failed")
    if not text.strip():
        # SmartRecruiters can put the entire restriction inside DataDome's
        # frame, leaving the parent body empty. Check that visible frame before
        # the URL-only puzzle fallback, or the human is asked to solve a ban.
        for frame in getattr(page, 'frames', ()):
            if frame is getattr(page, 'main_frame', None) or not any(kind == 'datadome' and pattern.search(frame.url)
                                                  for kind, pattern in _FRAME_KINDS):
                continue
            element = None
            try:
                element = frame.frame_element()
                box = element.bounding_box()
                if not (box and box['width'] >= 100 and box['height'] >= 60 and element.is_visible()
                        and element.evaluate(_SHOWN_JS) and box['y'] + box['height'] > 0):
                    continue
                frame_text = frame.locator('body').inner_text(timeout=1500)
                if any(kind == 'access-restricted' and pattern.search(frame_text)
                       for kind, pattern in _TEXT_SIGNS):
                    return Challenge('access-restricted', safe_url(page.url), 'Restriction in verification frame')
            except Exception:
                # Minimal page fakes and transitional/detached frames retain
                # the existing conservative URL-only fallback below.
                continue
            finally:
                if element is not None:
                    element.dispose()
        if kind := _verification_frame(page):
            return Challenge(kind, safe_url(page.url), "Verification frame on a blank page")
        return Challenge("unknown", safe_url(page.url), "Page is blank or transitioning")
    if include_application_email and _APPLICATION_EMAIL_CODE.search(text):
        return Challenge("application-email-code", safe_url(page.url), "Application requires an emailed security code")
    blob = f"{title}\n{text[:4000]}\n{page.url}"
    for kind, pattern in _TEXT_SIGNS:
        if pattern.search(blob):
            return Challenge(kind, safe_url(page.url), "Verification detected")
    # Widgets can sit inside a portal's own iframe (iCIMS puts hCaptcha there): look in every frame.
    active: dict = {}
    for frame in page.frames:
        if not _frame_active(frame, active):
            continue                # a hidden or inactive frame is not inspected: its document is never queried
        for kind, selector in _WIDGET_SIGNS:
            try:
                response = frame.locator('input[name="cf-turnstile-response"], textarea[name="g-recaptcha-response"], textarea[name="h-captcha-response"]')
                if kind != 'datadome' and response.count() and any(response.nth(i).input_value() for i in range(response.count())):
                    continue  # presence only, never log or export the response token
                widget = frame.locator(selector)
                for i in range(min(widget.count(), 3)):
                    el = widget.nth(i)
                    if kind == 'recaptcha' and el.evaluate("e => !!e.closest('.grecaptcha-badge')"):
                        # The provider's branding badge can contain a 256x60 frame
                        # mostly outside the viewport. It is not an interactive
                        # challenge; the actual checkbox/challenge frames remain
                        # subject to the visibility checks below.
                        continue
                    box = el.bounding_box()
                    # Invisible reCAPTCHA v3 / badge-only frames are tiny or off-screen, and portals pre-load a
                    # full-size challenge frame kept hidden (opacity 0) until it's needed: neither is a challenge.
                    if box and box["width"] >= 100 and box["height"] >= 60 and el.is_visible() and \
                            el.evaluate(_SHOWN_JS) and box["y"] + box["height"] > 0:
                        if kind == 'datadome':
                            try:
                                frame_text = el.content_frame.locator('body').inner_text(timeout=1500)
                            except Exception:
                                frame_text = ''
                            if any(name == 'access-restricted' and pattern.search(frame_text)
                                   for name, pattern in _TEXT_SIGNS):
                                return Challenge('access-restricted', safe_url(page.url), 'Restriction in verification frame')
                        return Challenge(kind, safe_url(page.url), "Visible verification widget")
            except Exception as exc:
                if _page_gone(page, exc):
                    return Challenge("page-crashed", _url_or_blank(page), "The browser page crashed or was closed")
                return Challenge("unknown", safe_url(page.url), "Frame inspection failed")
    return None


def page_ready(page):
    return page.locator('input:visible:not([type=hidden]):not([type=password]), button:visible, a[href]:visible').count() > 0


class Controller:
    def __init__(self, hitl, ready=page_ready, out_dir=None, log=print, policy=None, desktop_fallback=False):
        self.hitl, self.ready, self.out_dir, self.log = hitl, ready, out_dir, log
        self.cycles = 0
        self.policy = policy
        self.desktop_fallback = desktop_fallback

    def wait(self, page, block, timeout_s=900):
        from jobagent.tools.hitl import HitlTimeout
        if block.kind == 'page-crashed':
            # A technical failure, not a verification: no question, no screenshot, no desktop fallback. The caller's Blocked handling keeps
            # its checkpoint, so the application resumes from the last saved state.
            raise Blocked("technical: the browser page crashed or was closed; nothing is waiting for a person. "
                          "Rerun the application to resume from its checkpoint.")
        if block.kind == 'access-restricted':
            raise Blocked(f"{block.url}: the portal has temporarily restricted this network ('Access is temporarily restricted'). "
                          "Do not retry now: wait (usually an hour or more), then run the application once.")
        if self.desktop_fallback and block.kind != 'unknown':
            raise DesktopFallback(f'{block.kind} detected in Docker; opening the desktop application')
        if self.cycles >= 2 or self.hitl is None:
            raise Blocked("Human verification is unresolved; resolution limit reached or no human channel")
        self.cycles += 1
        out = Path(self.out_dir or get_settings().state_dir / "logs")
        out.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime('%Y%m%d-%H%M%S-%f')
        shot = out / f"challenge-{stamp}.png"
        if not getattr(getattr(page,'context',None),'jobagent_background',False):
            page.bring_to_front()
        screenshot(page, str(shot))
        # Persist only diagnostic identifiers, never page bodies, tokens or cookie values.
        try:
            text = page.locator("body").inner_text(timeout=5000) if block.kind != "unknown" else ""
        except Exception:
            text = ""
        ray = re.search(r"(?i)ray id\s*:?\s*([a-f0-9]{8,32})", text)
        code = re.search(r"(?i)error(?: code)?\s*:?\s*(\d{3,6})", text)
        diagnostic = {"state": "awaiting_human", "kind": block.kind, "url": safe_url(page.url),
                      "cycle": self.cycles, "screenshot": shot.name, "at": stamp,
                      "ray_id": ray[1] if ray else None, "error_code": code[1] if code else None}
        path = out / f"challenge-{stamp}.json"
        path.write_text(json.dumps(diagnostic, indent=2))
        deadline = time.monotonic() + (900 if timeout_s is None else timeout_s)
        last_deadline = deadline + 90
        stable, last = 0, float('-inf')

        def resolved():
            nonlocal stable, last
            now = time.monotonic()
            if now >= deadline:
                return False
            if now - last < 2:
                return False
            last = now
            try:
                if self.policy:
                    self.policy(page)
                current = detect(page)
                if current is not None and current.kind == 'access-restricted':
                    raise Blocked('The portal has temporarily restricted access while waiting for verification. '
                                  'Do not retry now; wait before another attempt.')
                if current is not None and current.kind == 'page-crashed':
                    raise Blocked('technical: the browser page crashed or was closed while waiting; the wait is over.')
                ok = current is None and self.ready(page)
            except Blocked:
                raise
            except Exception:
                ok = False
            stable = stable + 1 if ok else 0
            return stable >= 3

        try:
            while time.monotonic() < deadline:
                instructions = ("Enter the emailed security code and complete the verification on the page at "
                                if block.kind == 'application-email-code' else "Solve it in ")
                answer = self.hitl.ask(
                    f"{block.kind} verification at {safe_url(page.url)}. " + instructions
                    + verification_location(page, desktop=bool(self.policy)) + ". "
                    + "'done' checks readiness; 'skip' stops safely.",
                    done_when=resolved, timeout_s=max(0, deadline-time.monotonic()), poll_s=2,
                )
                if answer.strip().lower() == "skip":
                    raise Blocked("Human skipped verification")
                # A person who answered 'done' just before the shared deadline still gets time for the three spaced readiness
                # checks (SAP: 'done' came 30 s before expiry, the re-ask had 23 s left and the run ended blocked).
                deadline = max(deadline, min(last_deadline, time.monotonic() + 90))
                for _ in range(3):
                    if resolved():
                        diagnostic['state'] = 'ready'
                        path.write_text(json.dumps(diagnostic, indent=2))
                        self.log("challenge: expected page verified ready")
                        return
                    page.wait_for_timeout(2000)
            raise HitlTimeout("Verification deadline expired")
        except (HitlTimeout, Blocked) as exc:
            diagnostic.update(state="blocked", reason=str(exc))
            path.write_text(json.dumps(diagnostic, indent=2))
            raise Blocked(str(exc)) from exc


_controllers = weakref.WeakKeyDictionary()


@contextmanager
def session(page, hitl, ready=page_ready, out_dir=None, log=print, policy=None, desktop_fallback=False):
    controller = Controller(hitl, ready, out_dir, log, policy, desktop_fallback)
    _controllers[page] = controller

    def gone(*_):
        try:
            _gone_pages.add(page)
        except TypeError:
            pass
    events = []
    if callable(getattr(page, 'on', None)):                  # the real Page lifecycle; lightweight page doubles need not have it
        for name in ('crash', 'close'):
            try:
                page.on(name, gone)
                events.append(name)
            except Exception:
                pass
    try:
        yield controller
    finally:
        _controllers.pop(page, None)
        for name in events:
            try:
                page.remove_listener(name, gone)
            except Exception:
                pass


def guard(page, *, ready=None):
    """Preserve the session policy and limits; optionally check a stage-specific
    destination (such as a receipt page) during this human handoff only."""
    controller = _controllers.get(page)
    if controller and controller.policy:
        controller.policy(page)
    if controller and (block := detect(page)):
        previous_ready = controller.ready
        if ready is not None:
            controller.ready = ready
        try:
            controller.wait(page, block)
        finally:
            controller.ready = previous_ready
        return True
    return False


def wait_for_user(page: Page, challenge: Challenge, hitl: Hitl, log=print, timeout_s: float | None = 900,
                  ready=page_ready) -> None:
    controller = _controllers.get(page) or Controller(hitl, ready, log=log)
    controller.wait(page, challenge, timeout_s)


def goto(page: Page, url: str, hitl: Hitl, log=print, attempts: int = 5, base_delay_s: float = 5.0,
         wait_until: str = "domcontentloaded") -> Response | None:
    """Navigate with exponential backoff (+ jitter) on 429/5xx and a user hand-off for challenges."""
    response = None
    for attempt in range(attempts):
        response = page.goto(url, wait_until=wait_until)
        page.wait_for_timeout(1500)
        block = detect(page)
        if block and block.kind != "unknown":
            wait_for_user(page, block, hitl, log)
            return response
        status = response.status if response else 0
        if status == 429 or 500 <= status < 600:
            retry_after = response.headers.get("retry-after", "") if response else ""
            delay = float(retry_after) if retry_after.isdigit() else base_delay_s * 2**attempt
            delay *= random.uniform(1.0, 1.3)
            log(f"navigate: {safe_url(url)} answered {status}; retrying in {delay:.0f}s ({attempt + 1}/{attempts})")
            time.sleep(delay)
            continue
        page.wait_for_timeout(1500)  # challenge interstitials often swap in right after load
        challenge = detect(page)
        if challenge:
            wait_for_user(page, challenge, hitl, log)
        return response
    raise RuntimeError(f"{safe_url(url)} kept answering {response.status if response else 'nothing'} after {attempts} attempts")
