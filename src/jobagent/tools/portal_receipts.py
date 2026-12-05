"""Deferred proof that a portal accepted a one-time code that was already submitted.

Some portals accept a code but answer the submission with a page that does not yet say so (an application dashboard without the address,
an account page that only names the user after one more click). The immediate check then returns "unproven" and the mail used to be left
in the inbox even though the account was in fact verified. This module lets the caller keep a narrow, short-lived *receipt* for the code
that was actually submitted, and consume the mail only when the receipt is later proven by a fresh, identity-bound look at the account.

What it deliberately does not do:
  * it never sees or stores the code, the password or a request body (the caller records only metadata: origin, method, whether the body
    carried the selected code, and the monotonic time the submission began);
  * it never treats a generic "verified" sentence, a model's claim or a prefilled login form as proof;
  * it never clicks, types or navigates. :func:`Receipt.allow_profile_action` only says whether the agent's OWN ordinary click on a
    read-only, same-origin, published profile/account/details link may go ahead (at most two such clicks in all, never a button, a form
    control, a link that leaves the origin, or anything that could sign out, reset, apply or confirm); :func:`prove` only looks;
  * it never searches the mailbox. The caller's existing ``mark_used`` / ``consume_and_trash`` runs only on the exact message
    :func:`authorise_consume` re-reads and re-validates (same Message-ID, same non-empty UIDVALIDITY, same recipient);
  * it keeps no module-level state: a :class:`Receipt` lives in the caller's run and is never serialised.

A receipt is permanently invalidated by an explicit rejection, a new mail request, a human hand-off, a new credential-bearing request, any
action other than a wait or an allowed anchor, a pop-up, a navigation off the origin, or the end of its lifetime.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, replace
from urllib.parse import parse_qsl, urlsplit

from jobagent.tools import verification as V

TTL_S = 120.0                 # lifetime counted from just BEFORE the code was submitted
POLL_S = 3.0                  # how long a look at the page may wait for the account view to render (never past the lifetime)
MAX_HOPS = 2                  # published profile/account/details links the agent may click, in all, while a receipt is pending
LOOPBACK = {"127.0.0.1", "localhost", "[::1]", "::1"}
# Origins that are one portal under two names. Everything else must match exactly on scheme, host and port: no inference from mail families.
ALIASES = (frozenset({"https://passport.amazon.jobs", "https://www.amazon.jobs"}),)

_ALLOW_PATH = re.compile(r"(?i)(^|/)(profile|account|my-?details|mydetails|details)(/|$|\.)")
_ALLOW_LABEL = re.compile(r"(?i)^\s*(my\s+)?(profile|account|details)\s*$")
_DENY = re.compile(r"(?i)log\s?-?\s?(out|in)|sign\s?-?\s?(out|in|up)|signoff|logout|reset|forgot|password|delete|remove|cancel|withdraw|"
                   r"\bapply\b|submit|unsubscribe|token|confirm|verify|resend")
_DENY_QUERY = {"action", "token", "code", "otp", "key", "session", "csrf", "auth", "ticket", "redirect", "next", "return", "returnurl"}
_SIGN_OUT = re.compile(r"(?i)^\s*(sign|log)[\s-]?out\b")
_CODE_FIELD = re.compile(r"(?i)(one[\s-]?time|verification|security|\botp\b|pass[\s-]?code|\bcode\b)")
_VERIFY_BUTTON = re.compile(r"(?i)\b(verify|resend)\b")


# --- origins --------------------------------------------------------------------------------------------------------------------

def origin_of(url: str) -> str:
    """scheme://host[:port] in lower case with default ports dropped; '' when the URL has no usable origin."""
    try:
        parts = urlsplit(str(url or ""))
        port = parts.port
    except ValueError:
        return ""
    scheme, host = (parts.scheme or "").lower(), (parts.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        return ""
    if ":" in host:
        host = f"[{host}]"
    default = {"http": 80, "https": 443}[scheme]
    return f"{scheme}://{host}" + (f":{port}" if port not in (None, default) else "")


def same_origin(a: str, b: str) -> bool:
    """Exact origin equality, plus only the explicitly listed aliases of one portal."""
    oa, ob = origin_of(a), origin_of(b)
    if not oa or not ob:
        return False
    return oa == ob or any(oa in group and ob in group for group in ALIASES)


def _secure(origin: str) -> bool:
    """https, or plain http to the loopback host (private fixtures only)."""
    if origin.startswith("https://"):
        return True
    host = urlsplit(origin).hostname or ""
    return origin.startswith("http://") and (host in LOOPBACK or f"[{host}]" in LOOPBACK)


# --- the receipt ----------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Submission:
    """What the request watcher knows about one credential-bearing request. Metadata only: no body, code or password."""
    origin: str
    method: str
    carries_selected_code: bool
    started: float                # monotonic time BEFORE the request began (conservative: earlier than the response)


@dataclass(frozen=True)
class Proof:
    """Read-only verification outcome, its explanation and the number of allowed profile hops."""
    accepted: bool
    reason: str
    hops: int = 0


class Receipt:
    """The one unproven-but-actually-submitted code. Local to a run; never serialised."""

    def __init__(self, *, uid: str, message_id: str, uidvalidity: str, folder: str, recipient: str, origin: str, started: float,
                 ttl_s: float = TTL_S, clock=time.monotonic, action_id: int | None = None):
        self.uid, self.message_id, self.uidvalidity, self.folder = uid, message_id, uidvalidity, folder
        self.recipient, self.origin, self.started, self.ttl_s, self.clock = recipient.lower(), origin, started, ttl_s, clock
        self.hops = 0
        self.reason = ""                  # why it is no longer eligible ('' while live)
        self.proven = False
        self.spent = False
        self.action_id = action_id

    def expired(self) -> bool:
        """Return whether the monotonic lifetime exceeds this receipt's time budget."""
        return self.clock() - self.started > self.ttl_s

    def live(self) -> bool:
        """Return whether the receipt is unspent, uninvalidated and within its lifetime."""
        return not self.reason and not self.spent and not self.expired()

    def invalidate(self, reason: str) -> None:
        """Permanently ineligible. The first reason is kept."""
        if not self.reason:
            self.reason = reason or "invalidated"
        self.proven = False

    def rejected(self) -> None:
        """The site explicitly rejected this code at submission: it is never eligible, however the run ends."""
        self.invalidate("the site rejected the code")

    def allow_profile_action(self, link, current_url: str) -> bool:
        """May the agent's own ordinary click on ``link`` go ahead? ``link`` is a Playwright locator for the element or the dict
        :func:`allowed_anchor` takes. Call it BEFORE dispatching the click. A refusal (not a plain read-only profile/account/details anchor, a
        third click, a spent receipt) invalidates the receipt: the run is doing something this proof does not cover. An allowed click counts
        against the budget of MAX_HOPS shared with the agent's own navigation; this module never performs it."""
        if not self.live():
            return False
        if self.hops >= MAX_HOPS:
            self.invalidate("more than two account links followed")
            return False
        try:
            candidate, modal = _candidate(link)
            ok, why = allowed_anchor(candidate, self, current_url, modal)
        except Exception as e:
            ok, why = False, f"the element could not be inspected ({type(e).__name__})"
        if not ok:
            self.invalidate(f"disallowed action: {why}")
            return False
        self.hops += 1
        return True

    def note_navigation(self, url: str) -> None:
        """Permanently invalidate the receipt when navigation leaves its permitted origin."""
        if not same_origin(url, self.origin):
            self.invalidate(f"left the origin ({origin_of(url) or 'unknown'})")


def new_receipt(mail, submission: Submission, recipient: str, *, folder: str = "INBOX", ttl_s: float = TTL_S, clock=time.monotonic) -> Receipt | None:
    """A receipt for the code in ``mail`` that was ACTUALLY submitted, or None. A code that was only retrieved, a body that did not carry the
    selected code, a GET, an insecure origin, or a mail we cannot name for good (no Message-ID, no UIDVALIDITY, not addressed to
    ``recipient``) never becomes pending."""
    origin = origin_of(submission.origin)
    if not (submission.carries_selected_code is True and str(submission.method).upper() == "POST" and origin and _secure(origin)):
        return None
    if not (mail and mail.uid and mail.message_id and mail.uidvalidity and recipient):
        return None
    if recipient.lower() not in {str(r).lower() for r in (mail.recipients or ())}:
        return None
    return Receipt(uid=str(mail.uid), message_id=mail.message_id, uidvalidity=str(mail.uidvalidity), folder=folder, recipient=recipient,
                   origin=origin, started=submission.started, ttl_s=ttl_s, clock=clock, action_id=getattr(mail, 'action_id', None))


# --- looking at the page --------------------------------------------------------------------------------------------------------

_LOOK = r"""() => {
  const W = innerWidth, H = innerHeight;
  // present(): the conservative test used for NEGATIVE signals (a password or code field, a verify button, rejection text). It asks only for
  // a box and no hiding ancestor, never for the viewport, so a field below the fold or one with an odd overlay still blocks the proof.
  const present = (e) => {
    const r = e.getBoundingClientRect(); if (r.width <= 0 || r.height <= 0) return false;
    for (let a = e; a; a = a.parentElement) {
      const s = getComputedStyle(a);
      if (a.hidden || a.inert || a.getAttribute('aria-hidden') === 'true' || s.visibility === 'hidden' ||
          s.visibility === 'collapse' || s.display === 'none' || Number(s.opacity) === 0) return false;
    }
    return true;
  };
  // The strict tests below are for the two POSITIVE signals only (a sign-out control, the account's own address): they must be really
  // seen. Passive: nothing is scrolled, clicked or focused.
  const blocker = (() => {                       // a fixed layer that covers most of the viewport (a veil over the whole page)
    const t = document.elementFromPoint(W / 2, H / 2);
    for (let a = t; a && a !== document.body && a !== document.documentElement; a = a.parentElement) {
      if (getComputedStyle(a).position === 'fixed') { const r = a.getBoundingClientRect(); if (r.width * r.height >= 0.8 * W * H) return a; }
    }
    return null;
  })();
  const clipped = (start, r, own) => {           // an ancestor that hides the box: clip-path, clip, or overflow hidden with no overlap
    for (let a = start; a && a !== document.body && a !== document.documentElement; a = a.parentElement) {
      const s = getComputedStyle(a);
      if (s.clip !== 'auto') return true;
      if (a === start && !own) continue;
      const hx = s.overflowX === 'hidden' || s.overflowX === 'clip', hy = s.overflowY === 'hidden' || s.overflowY === 'clip';
      if (hx || hy) {
        const b = a.getBoundingClientRect(), L = b.left + a.clientLeft, T = b.top + a.clientTop, R = L + a.clientWidth, B = T + a.clientHeight;
        if (hx && Math.min(r.right, R) - Math.max(r.left, L) < 4) return true;
        if (hy && Math.min(r.bottom, B) - Math.max(r.top, T) < 4) return true;
      }
    }
    return false;
  };
  const clipPathed = (start) => {                // below the fold nothing can be hit-tested, so any clip-path on the way up is distrusted
    for (let a = start; a && a !== document.documentElement; a = a.parentElement) if (getComputedStyle(a).clipPath !== 'none') return true;
    return false;
  };
  const probe = (target, r) => {                 // true: something else is on top; false: the target is hit; null: below the fold, untestable
    const x0 = Math.max(r.left, 0), x1 = Math.min(r.right, W), y0 = Math.max(r.top, 0), y1 = Math.min(r.bottom, H);
    if (x1 - x0 < 2 || y1 - y0 < 2) return null;
    const root = target.getRootNode(), h = (root.elementFromPoint ? root : document).elementFromPoint((x0 + x1) / 2, (y0 + y1) / 2);
    if (!h) return null;
    if (getComputedStyle(target).pointerEvents === 'none') return null;   // pointer-events:none targets are never hit: this test cannot judge them
    return !(h === target || target.contains(h));                       // the hit must be the target or part of it, never an ancestor or a sibling
  };
  const onScreen = (target, rects, own) => {     // some client rect of the target is on the page, unclipped and not under another element
    for (const r of rects) {
      if (r.width < 4 || r.height < 4 || r.right <= 0 || r.left >= W || r.bottom + scrollY <= 0) continue;
      if (clipped(target, r, own)) continue;
      const covered = probe(target, r);
      if (covered === false) return true;
      if (covered === null && !clipPathed(target) && (!blocker || blocker.contains(target))) return true;
    }
    return false;
  };
  const rendered = (e) => typeof e.checkVisibility !== 'function' ||
    e.checkVisibility({checkOpacity: true, checkVisibilityCSS: true, contentVisibilityAuto: true});
  const strict = (e) => present(e) && rendered(e) && onScreen(e, [...e.getClientRects()], false);

  const label = (e) => [e.getAttribute('aria-label'), e.getAttribute('title'), e.value, e.innerText, e.textContent].filter(Boolean).join(' ').trim();
  const fields = [...document.querySelectorAll('input,textarea')].filter(present);
  const inputs = fields.filter(e => !['hidden','checkbox','radio','submit','button','image','reset','file'].includes((e.type || '').toLowerCase()));
  const named = (e) => [e.name, e.id, e.placeholder, e.getAttribute('aria-label'), e.autocomplete,
    ...[...(e.labels || [])].map(l => l.innerText)].join(' ');
  const enabled = (e) => !e.matches(':disabled') && !e.closest('[aria-disabled=true]');
  const controls = [...document.querySelectorAll('a[href],button,[role=button],[role=link],input[type=submit],input[type=button]')]
    .filter(e => present(e) && enabled(e));
  const words = [], seen = [];
  const walker = document.createTreeWalker(document.body || document, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(), count = 0, size = 0; n && count < 5000 && size < 20000; n = walker.nextNode(), count++) {
    const parent = n.parentElement;
    if (!n.textContent.trim() || !parent || parent.closest('script,style,noscript') || !present(parent)) continue;
    words.push(n.textContent); size += n.textContent.length;
    if (rendered(parent)) {
      const range = document.createRange(); range.selectNodeContents(n);
      if (onScreen(parent, [...range.getClientRects()], true)) seen.push(n.textContent);
    }
  }
  const plain = inputs.filter(e => (e.type || '').toLowerCase() !== 'password');
  return {
    text: words.join(' '),
    values: plain.map(e => e.value || ''),
    password: inputs.some(e => (e.type || '').toLowerCase() === 'password'),
    code_fields: inputs.map(e => [(e.autocomplete || '').toLowerCase() === 'one-time-code', named(e)]),
    labels: controls.map(label),
    strict_text: seen.join(' '),
    strict_values: plain.filter(strict).map(e => e.value || ''),
    strict_labels: controls.filter(strict).map(label),
    modal: [...document.querySelectorAll('[role=dialog],[aria-modal=true],dialog[open]')].some(present),
  };
}"""


def _token(address: str) -> re.Pattern:
    """The whole address as a bounded token: not the tail or head of a longer address."""
    return re.compile(rf"(?<![A-Za-z0-9._%+-]){re.escape(address)}(?![A-Za-z0-9_%+-]|\.[A-Za-z0-9])", re.I)


def judge(snapshot: dict, receipt: Receipt) -> tuple[bool, str]:
    """Is this snapshot of the page positive proof of the account that owns the receipt? Pure: no page, no clock."""
    body = (snapshot.get("text") or "")[:20000]
    if snapshot.get('modal'):
        return False, 'a dialog is still open'
    if snapshot.get("password"):
        return False, "a password field is visible (a sign-in form)"
    if any(otp or _CODE_FIELD.search(name or "") for otp, name in snapshot.get("code_fields") or []):
        return False, "a code field is still visible"
    labels = snapshot.get("labels") or []
    if any(_VERIFY_BUTTON.search(x or "") for x in labels):
        return False, "a verify or resend control is visible"
    if V.REJECTED.search(body) or V.PROMPT.search(body) or V.contradicts(body):
        return False, "the page carries verification or rejection text"
    if not has_sign_out(snapshot):
        return False, "no visible sign-out control"                  # positive signals use only what is really on screen (strict_*)
    shown = (snapshot.get("strict_text") or "")[:20000] + "\n" + "\n".join(snapshot.get("strict_values") or [])
    if not _token(receipt.recipient).search(shown):
        return False, "the receipt's own address is not shown"
    return True, "the receipt's own address and a sign-out control are visible"


# Benign "code" fields on a signed-in profile page (a postal or country code is not a one-time code).
_PLAIN_CODE = re.compile(r"(?i)\b(?:postal|post|zip|area|country|dial(?:ing)?|promo(?:tion)?|referral|source|state|currency|language|stock|sort)[\s_-]*codes?\b")


def has_sign_out(snapshot: dict) -> bool:
    """A genuine, currently visible sign-out control from the strict snapshot."""
    return any(_SIGN_OUT.search(label or '') for label in snapshot.get('strict_labels') or [])


def account_form_refusal(snapshot: dict) -> str:
    """Why an active sign-in or code-entry form rules the page out as a signed-in account, or '' when none is showing. Pure; independent of
    any identity text, so every identity route (the page text, a profile input, a read-only application field) can ask it first: an address
    shown only inside a field of a form that still wants a password or a code is not a signed-in account. Exactly the guards (X1) a visible
    password field, (X2) a visible one-time-code field (a postal, country or similar code field is not one) and (X3) code-entry or
    "we have sent" prompt text. Pending, contradicted or rejection text and open dialogs are NOT checked: those are mail-cleanup rules."""
    if snapshot.get("password"):
        return "a password field is visible (a sign-in form)"
    for otp, name in snapshot.get("code_fields") or []:
        if otp or _CODE_FIELD.search(_PLAIN_CODE.sub("", name or "")):
            return "a one-time-code field is visible"
    if V.PROMPT.search((snapshot.get("text") or "")[:20000]):
        return "the page asks for or announces a verification code"
    return ""


def account_view(snapshot: dict, email: str, *, code_accepted: bool = False) -> tuple[bool, str]:
    """Does this snapshot show the account that owns ``email`` as signed in? Pure: no page, no clock, no receipt. For ORDINARY sign-in
    claims, not for mail cleanup (``judge`` is the strict proof for that and is unchanged).

    Needs all of: (P1) the exact address as a bounded token in the strict (really on screen) TEXT: not an input value, not a longer
    address, not phantom text; (P2) a visible genuine sign-out control in the strict control list, or ``code_accepted``: the site has
    just accepted the code, which stands in for P2 ONLY and never for the identity or the guards below. And none of: (X1) a visible
    password field, (X2) a visible one-time-code field (a postal or country code field is not one), (X3) code-entry or "we have sent"
    prompt text. Pending, contradicted or rejection text and an open dialog do NOT count against it: they matter to the mail-cleanup
    proof, not to whether the page is the signed-in account. The first name is never evidence here. Returns (accepted, reason)."""
    if not email:
        return False, "no address to look for"
    if why := account_form_refusal(snapshot):
        return False, why
    if not _token(email).search((snapshot.get("strict_text") or "")[:20000]):
        return False, "the account's address is not shown as text"
    if not (code_accepted or has_sign_out(snapshot)):
        return False, "no visible sign-out control"
    return True, "the account's address is shown with " + ("the site's acceptance of the code" if code_accepted else "a sign-out control")


def allowed_anchor(candidate: dict, receipt: Receipt, page_url: str, modal_open: bool = False) -> tuple[bool, str]:
    """May this link be followed? Pure. ``candidate``: href (absolute), text, aria, title, target, download, in_form, in_modal."""
    href = str(candidate.get("href") or "")
    if modal_open or candidate.get("in_modal"):
        return False, "a dialog is open"
    if candidate.get("in_form"):
        return False, "the link sits inside a form"
    if candidate.get("download"):
        return False, "a download link"
    if (candidate.get("target") or "_self").lower() not in ("", "_self"):
        return False, "the link opens another window"
    if not (same_origin(href, receipt.origin) and same_origin(page_url, receipt.origin)):
        return False, "off the origin"
    parts = urlsplit(href)
    label = " ".join(str(candidate.get(k) or "") for k in ("text", "aria", "title"))
    if _DENY.search(href) or _DENY.search(label):
        return False, "a link that could sign out, reset, apply or confirm"
    if any(k.lower() in _DENY_QUERY for k, _ in parse_qsl(parts.query, keep_blank_values=True)):
        return False, "the link carries an action or token in its query"
    if not (_ALLOW_PATH.search(parts.path) or _ALLOW_LABEL.search(str(candidate.get("text") or "").strip())):
        return False, "not a profile, account or details link"
    return True, "a published profile, account or details link"


_CANDIDATE = r"""(a) => {
  const vis = (e) => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && !e.closest('[hidden],[aria-hidden=true],[inert]'); };
  return {anchor: a.tagName === 'A' && a.hasAttribute('href'), visible: vis(a), href: a.href || '', text: (a.innerText || '').trim(),
    aria: a.getAttribute('aria-label') || '', title: a.getAttribute('title') || '', target: a.getAttribute('target') || '',
    download: a.hasAttribute('download'), in_form: !!a.closest('form'), in_modal: !!a.closest('[role=dialog],[aria-modal=true],dialog'),
    modal: [...document.querySelectorAll('[role=dialog],[aria-modal=true],dialog[open]')].some(vis)};
}"""


def _candidate(link) -> tuple[dict, bool]:
    """The facts :func:`allowed_anchor` needs about an element, read from the page (a locator) or taken as given (a dict)."""
    if isinstance(link, dict):
        return link, bool(link.get("modal"))
    found = link.evaluate(_CANDIDATE)
    if not found.get("anchor") or not found.get("visible"):          # a button, a script control, or something not on screen: never followed
        return {"href": ""}, False
    return found, bool(found.get("modal"))


def prove(page, receipt: Receipt, *, poll_s: float = POLL_S) -> Proof:
    """Look at ``page`` afresh and say whether the account that owns ``receipt`` is signed in. PASSIVE: it never clicks, types or navigates.
    Accepted only on positive, identity-bound evidence (see :func:`judge`) while the receipt is live and the page is on its origin. It
    re-reads the page for up to ``poll_s`` seconds (never past the receipt's lifetime) so a view that renders late can still be seen."""
    why = "not looked at"
    deadline = receipt.clock() + poll_s
    ceiling = time.monotonic() + poll_s              # real time, independent of receipt.clock: a frozen or injected clock can never make this wait forever
    while True:
        if not receipt.live():
            return Proof(False, receipt.reason or "the receipt expired", receipt.hops)
        receipt.note_navigation(page.url)                 # the page the agent actually ended on, after any redirects
        if not receipt.live():
            return Proof(False, receipt.reason, receipt.hops)
        try:
            ok, why = judge(page.evaluate(_LOOK), receipt)
        except Exception as e:
            ok, why = False, f"the page could not be read ({type(e).__name__})"
        if ok:
            if not receipt.live():                        # the lifetime ended while looking
                return Proof(False, receipt.reason or "the receipt expired", receipt.hops)
            receipt.proven = True
            return Proof(True, why, receipt.hops)
        if receipt.clock() >= deadline or time.monotonic() >= ceiling:
            return Proof(False, why, receipt.hops)
        page.wait_for_timeout(250)


# --- the mail -------------------------------------------------------------------------------------------------------------------

def authorise_consume(inbox, receipt: Receipt) -> object | None:
    """The exact mail the caller may now pass to its existing mark_used / consume_and_trash, or None. Needs a proven, live receipt and a
    FRESH header read of the stored UID that still has the same Message-ID, the same non-empty UIDVALIDITY and the receipt's recipient.
    Any error, mismatch or missing message means None; the mailbox is never searched and no other message is ever substituted. A receipt
    authorises one consume."""
    if not (receipt.proven and receipt.live()) or type(receipt.action_id) is not int or receipt.action_id <= 0:
        return None
    try:
        fresh = inbox.fetch_headers(receipt.uid, receipt.folder)
    except Exception:
        return None
    if not (fresh and fresh.message_id and fresh.message_id == receipt.message_id):
        return None
    if not (fresh.uidvalidity and str(fresh.uidvalidity) == receipt.uidvalidity):
        return None
    if receipt.recipient not in {str(r).lower() for r in (fresh.recipients or ())}:
        return None
    receipt.spent = True
    return replace(fresh, action_id=receipt.action_id)
