"""Step 11, any portal without a dedicated adapter (iCIMS, Oracle Cloud, a company's own careers site, ...): a small
agent signs in, or registers when the portal has no account for the email.

Each step it lists the page's visible fields and buttons (main page and iframes; hidden fields are never listed, so
never filled), a model picks one action, and code performs it. Values are placeholders the code fills in: {EMAIL},
{PASSWORD} (the shared portal password), {FIRST_NAME}, {LAST_NAME}, {PHONE}, {CODE} (a verification code read from
the inbox). A verification link is opened in the same browser; the used mail is trashed with an audit row. A
challenge (CAPTCHA, bot check) is handed to the user. What worked is kept in the portal's notes for the next visit.
"""

import json
import re
import time
from urllib.parse import unquote, urlparse
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from langchain_core.messages import HumanMessage, SystemMessage
from playwright.sync_api import Error as PlaywrightError, Page, TimeoutError as PlaywrightTimeoutError
from pydantic import BaseModel, Field

from jobagent import db, llm
from jobagent.tools import email_code, verification
from jobagent.tools import portal_receipts
from jobagent.tools.portal_routes import shared_credential_refusal as account_route_refusal
from jobagent.tools import challenge
from jobagent.tools.form_scope import UTILITY_CONTROL_JS

MAX_STEPS = 30
MAX_UNCHANGED_WAITS = 4
PRE_ACTION_MS = 2000          # how long any look at an observed control may wait before the observation counts as gone
# The control's own facts, read from one pinned element in one go: nothing here waits for a replacement to appear.
TARGET_FACTS_JS = """e => ({connected: e.isConnected, tag: e.tagName, type: e.getAttribute('type'), href: e.getAttribute('href'),
    filled: 'value' in e && !!e.value,
    options: e.tagName === 'SELECT' ? [...e.options].map(o => o.text.trim()).filter(Boolean) : []})"""
_GONE = ('execution context was destroyed', 'frame was detached', 'frame has been detached', 'element is not attached',
         'element was detached', 'can be evaluated only in the context', 'cannot find context')


def _target_gone(exc: Exception) -> bool:
    """A wait that ran out, or the observed control's document or element going away. Anything else (a closed browser, a script
    error) stays an error."""
    return isinstance(exc, PlaywrightTimeoutError) or any(reason in str(exc).lower() for reason in _GONE)


def _still_connected(pinned) -> bool:
    try:
        return bool(pinned.evaluate("e => e.isConnected"))
    except PlaywrightError as exc:
        if _target_gone(exc):
            return False
        raise
CAPTCHA_FRAME = re.compile(r"(?i)hcaptcha|recaptcha|google\.com/recaptcha|challenges\.cloudflare|arkoselabs|funcaptcha")

AUTH_LABEL_JS = r"""e => {
    const password = e.type === 'password' || /password/i.test(e.getAttribute('autocomplete') || '');
    const otp = e.getAttribute('autocomplete') === 'one-time-code' ||
      /^(?:otp|code|verification[-_]?code|one[-_]?time[-_]?code)$/i.test(e.name || e.id || '');
    const secret = password || otp;
    if (!secret && e.matches('button,a,[role=button],[role=link],input[type=button],input[type=submit],input[type=reset],input[type=image]')) {
      const labelled = (e.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
        .map(id => document.getElementById(id)?.innerText || '').join(' ').trim();
      return (labelled || e.getAttribute('aria-label') || e.title || e.innerText ||
        e.querySelector('img[alt]')?.alt || e.value || e.name || e.id || '').trim();
    }
    if (e.id) { const l = document.querySelector(`label[for="${CSS.escape(e.id)}"]`); if (l) return l.innerText.trim(); }
    const l = e.closest('label'); if (l) return l.innerText.trim();
    return (e.getAttribute('aria-label') || e.title || e.placeholder || e.name || e.innerText || (!secret && e.value) ||
            (secret ? (password ? 'Password' : 'Verification code') : '') ||
            e.querySelector('img[alt]')?.alt || e.id || '').trim(); };
"""

AUTH_SCOPE_JS = r"""() => {
  const dialogs = [...document.querySelectorAll('dialog[open],[role=dialog],[role=alertdialog]')].filter(e => {
    const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 2 && r.height > 2 && s.visibility !== 'hidden' && s.display !== 'none' &&
      s.opacity !== '0' && e.getAttribute('aria-hidden') !== 'true';
  });
  return dialogs.at(-1) || document;
}"""

SNAPSHOT_JS = r"""(epoch) => {
  const utility = (__JOBAGENT_UTILITY__);
  const scope = (__AUTH_SCOPE__)();
  const vis = e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 2 && r.height > 2 && s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0'; };
  const label = (__JOBAGENT_AUTH_LABEL__);
  const out = [];
  scope.querySelectorAll('input, select, textarea, button, a[href], [role=button], [role=checkbox], [role=link]').forEach(e => {
    if (!vis(e) || e.disabled || utility(e)) return;
    const t = (e.getAttribute('type') || '').toLowerCase();
    if (t === 'hidden') return;
    const r = e.getBoundingClientRect();
    const top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
    const blocked = top && !e.contains(top) ? (label(top) || top.id || top.tagName).slice(0, 100) : '';
    if (epoch) e.setAttribute('data-agent-auth-ref', epoch + ':' + out.length);
    out.push({tag: e.tagName.toLowerCase(), type: t, label: label(e).slice(0, 80), blocked_by: blocked,
              id: e.id || '', name: e.name || '', href: e.getAttribute('href') || '',
              checked: e.checked === true, value_set: !!(e.value && t !== 'checkbox' && t !== 'radio' && t !== 'submit'),
              options: e.tagName === 'SELECT' ? [...e.options].map(o => o.text.trim()).filter(Boolean).slice(0, 40) : null,
              chosen: e.tagName === 'SELECT' && e.selectedIndex >= 0 ? e.options[e.selectedIndex].text.trim() : null});
  });
  const priorityText =
    [...document.querySelectorAll('h1, h2, h3, [role=alert], [aria-live], .error, [class*=error i], ' +
      '[id*=error i], [data-testid*=error i], [class*=hint i], [class*=helper i], [id*=hint i], p')]
      .filter(vis).map(e => e.innerText.trim()).filter(Boolean).join(' | ').slice(0, 900);
  // Account headers often use ordinary div/span text. Omitting that text hid
  // the candidate's visible identity and made the model reopen My details.
  // Keep errors/headings too; an active dialog still exclusively owns the view.
  const text = scope !== document ? ('ACTIVE_DIALOG: ' + scope.innerText.trim()).slice(0, 900) :
    'PAGE START: ' + (document.body?.innerText || '').trim().slice(0, 600) +
    '\nHEADINGS AND NOTICES: ' + priorityText;
  const pw = [...scope.querySelectorAll('input[type=password]')].filter(vis).length;
  return {items: out.slice(0, 80), text, pw};
}""".replace('__JOBAGENT_UTILITY__', UTILITY_CONTROL_JS).replace('__JOBAGENT_AUTH_LABEL__', AUTH_LABEL_JS.rstrip(';\n')).replace('__AUTH_SCOPE__', AUTH_SCOPE_JS)

TARGET_MATCH_JS = r"""(e, expected) => {
  const utility = (__JOBAGENT_UTILITY__), label = (__JOBAGENT_AUTH_LABEL__);
  const scope = (__AUTH_SCOPE__)();
  if (scope !== document && !scope.contains(e)) return false;
  if (utility(e) || e.tagName.toLowerCase() !== expected.tag ||
      (e.getAttribute('type') || '').toLowerCase() !== expected.type || label(e).slice(0, 80) !== expected.label ||
      (e.id || '') !== expected.id || (e.name || '') !== expected.name || (e.getAttribute('href') || '') !== expected.href)
    return false;
  e.setAttribute('data-agent-target', '1');
  return true;
}""".replace('__JOBAGENT_UTILITY__', UTILITY_CONTROL_JS).replace('__JOBAGENT_AUTH_LABEL__', AUTH_LABEL_JS.rstrip(';\n')).replace('__AUTH_SCOPE__', AUTH_SCOPE_JS)

ACTION_JS = r"""([i, kind, value]) => {
  const utility = (__JOBAGENT_UTILITY__);
  const scope = (__AUTH_SCOPE__)();
  const vis = e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 2 && r.height > 2 && s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0'; };
  const els = [...scope.querySelectorAll('input, select, textarea, button, a[href], [role=button], [role=checkbox], [role=link]')]
      .filter(e => vis(e) && !e.disabled && !utility(e) && (e.getAttribute('type') || '').toLowerCase() !== 'hidden');
  const e = els[i]; if (!e) return 'no such element';
  e.setAttribute('data-agent-target', '1');
  return 'ok';
}""".replace('__JOBAGENT_UTILITY__', UTILITY_CONTROL_JS).replace('__AUTH_SCOPE__', AUTH_SCOPE_JS)


class AuthAction(BaseModel):
    """One bounded model-selected authentication action referring to a captured frame and element."""
    thought: str = Field(max_length=300, description="What the page shows and why this action")
    action: Literal["fill", "click", "check", "select", "press_enter", "wait", "signed_in", "signed_out", "code_sent",
                    "link_sent", "no_account_needed", "need_human", "failed"]
    element: int | None = Field(None, description="F<frame>:<index> is given as two numbers: use the index in the "
                                                  "frame named by `frame`")
    frame: int = Field(0, description="Frame number of the element (0 = main page)")
    value: str = Field("", max_length=120, description="For fill/select: a placeholder like {EMAIL} or literal text")
    registered: bool = Field(False, description="True once a create-account / sign-up form was submitted")


PROMPT = """You operate a job portal in a browser for the candidate, to get SIGNED IN to their account on this
careers site. Each turn you see the visible fields and buttons (by frame and index) and the page text, and you choose
ONE action. Rules:
- A field/button marked BLOCKED_BY is covered by another element. For a blocking COOKIE NOTICE, prefer its
  Close button (including an icon labelled by its title, image or ID), or Reject optional cookies. Do not repeatedly
  click a covered control or accept optional tracking/marketing cookies. A required account terms/privacy dialog
  is different: read its text and use its Acknowledge/Accept control when needed to create the account; closing
  and reopening it does not acknowledge it. Never apply this rule to an optional marketing/sharing consent.
- Sign in FIRST with {EMAIL} and {PASSWORD}. Only if the site clearly says there is no account for this email (or the
  sign-in fails as "user not found" / "no account" and the site offers a create-account / sign-up path) REGISTER a new
  account with {EMAIL}, {PASSWORD} (and confirm-password {PASSWORD}), {FIRST_NAME}, {LAST_NAME}, {PHONE} where asked
  ({LEGAL_FIRST_NAME} when the field asks for the legal first name);
  tick only checkboxes that accept terms or privacy needed to continue. Set registered=true when you submit it.
- Some portals (UKG / UltiPro) answer "Invalid credentials" both for a wrong password and for an email that has no account. When that
  is ALL the page says and it offers "Sign up" / "Create an account", use that route once (register with {EMAIL}, {PASSWORD}, names,
  phone); if the site then says the account already exists, answer failed. Never use "Continue with Google" on ultipro.com, icims.com or icims.eu.
- Never use "forgot / reset password". If {PASSWORD} is rejected ("wrong username or password") and the site offers
  "Continue / Sign in with Google", click that instead: the browser is signed in to Google as {EMAIL}, and an account
  made with Google has no password. Otherwise, if {PASSWORD} is rejected for an existing account, answer failed.
- If, while CREATING an account or setting a NEW password, the site rejects {PASSWORD} as too weak, too common or
  not meeting its rules, use {ALT_PASSWORD} in every password and confirm field from then on (it's stored for
  this portal).
- A field already filled (value_set) needs no refill unless it's wrong.
- A radio marked (checked) is already selected; do not click or check it again to clear an error.
  A registration validation banner can stay visible until Create Account is retried. After the required choice is
  selected, complete any other missing required fields and retry Create Account instead of reselecting that radio.
- When the page asks for a verification code sent by email, answer code_sent (the code will be read from the inbox and
  given to you as {CODE}; for a code split over one-character boxes, fill {CODE} into the FIRST box only);
  when it says a confirmation link was emailed, answer link_sent.
- An account menu, "My career", "My profile", "My applications" or "Sign out" can be shown to SIGNED-OUT visitors.
  Opening that menu is NOT proof of sign-in. Open its actual Profile/Account/Applications link and complete any login
  it requests. Do not repeatedly toggle the menu when its profile link is already visible.
- Answer signed_in only when the current page establishes the candidate's own email/name on their account/profile,
  or shows their authenticated application identity with no login requested. If identity verification rejects your
  claim, use the offered profile link rather than claiming success from the same public menu again.
  Answer no_account_needed only when the actual posting's application form is open and needs no account (e.g. Lever,
  Greenhouse); a careers home page or a list of jobs is not an application form.
- need_human only for something a person must do that is VISIBLE on the page (a phone/SMS check, a puzzle shown
  to you); CAPTCHAs are checked separately, so never answer need_human just because a CAPTCHA script exists.
  failed when stuck.
- Registration forms that REQUIRE more (SuccessFactors asks for citizenship, address and country of residence) may use only these placeholders,
  and only for a field that is required and empty: {CITIZENSHIP}, {ADDRESS_LINE1}, {CITY}, {STATE}, {POSTAL_CODE}, {COUNTY},
  {COUNTRY_OF_RESIDENCE}. Never type your own value for them. Never fill fields that ask for anything else beyond the candidate's identity
  and contact (no answers, no resumes)."""


REGISTER_PROMPT = PROMPT + """

THIS RUN'S GOAL OVERRIDES THE SIGN-IN-FIRST RULE: the candidate requested registration, so CREATE it now if no account exists.
Never try to sign in and never type a password into a login form. Go straight to the page's own Sign up / Create account route and
register with {EMAIL}, {PASSWORD} (and a confirm field if shown), then any names/phone it asks. COMPLETE every step the site requires
after that: a verification code sent by email (answer code_sent), a confirmation link (answer link_sent), terms it needs accepted to
continue. If the site says the account already exists, answer failed and say so (never reset the password). Answer signed_in only when
the page shows the candidate signed in or the application form itself."""

SIGN_OUT_PROMPT = """You operate a job portal in a browser for the candidate, to SIGN THEM OUT of their account on
this careers site. Each turn you see the visible fields and buttons (by frame and index) and the page text; choose ONE
action. Open the account / profile / "My career" menu if needed, then click "Sign out" / "Log out". Answer
signed_out when the page shows a sign-in link and no account; failed when stuck. Never fill anything."""


RESET_PROMPT = """You operate a job portal in a browser for the candidate. The user approved ONE password reset for this
portal's existing account (its password is unknown). Each turn you see the visible fields and buttons (by frame and
index) and the page text; choose ONE action:
- Enter {EMAIL} where asked and follow "Forgot / Reset your password".
- When the page says a reset link or code was emailed, answer link_sent or code_sent (it's read from the inbox).
- A request form saying "enter your email and we'll send a link" is NOT confirmation. Submit its Continue/Send
  control first. Only report delivery after the page acknowledges it; never resend an already acknowledged request.
- On the set-new-password form, fill {PASSWORD} into the new and confirm fields and submit (if the site refuses it
  as too weak or common, use {ALT_PASSWORD} in both).
- Then sign in with {EMAIL} and the new password, and answer signed_in when the page shows the account.
Never change anything else (profile, email, security settings); failed when stuck."""


class _AuthFrames(dict):
    """Frames and the control identities actually shown to the model on this turn."""

    def __init__(self):
        super().__init__()
        self.epochs = {}
        self.items_by_frame = {}
        self.text_by_frame = {}


def _frame_in_auth_scope(frame) -> bool:
    """Keep background iframes out of a parent document's active dialog."""
    while getattr(frame, 'parent_frame', None) is not None:
        try:
            element = frame.frame_element()
            if not element.is_visible() or not element.evaluate(
                    'e => {const scope = (' + AUTH_SCOPE_JS + ')(); return scope === document || scope.contains(e);} '):
                return False
        except PlaywrightError:
            return False
        frame = frame.parent_frame
    return True


def snapshot(page: Page) -> tuple[str, dict]:
    # CAPTCHA providers' frames are left out: invisible ones sit on many sign-in pages; a visible challenge is caught
    # by challenge.detect() and handed to the user before the model is asked anything
    """Read authentication controls and text with frame-local epoch identities.

    Args:
        page: Browser page whose authentication frames are inspected.

    Returns:
        Model-facing text and the retained frames/control snapshots used to bind actions.
        CAPTCHA frames and frames outside the authentication scope are omitted.
    """
    frames = [page.main_frame] + [f for f in page.frames if f != page.main_frame and f.url.startswith("http")
                                  and not CAPTCHA_FRAME.search(f.url)]
    parts, kept = [], _AuthFrames()
    for n, f in enumerate(frames):
        if not _frame_in_auth_scope(f):
            continue
        epoch = uuid4().hex
        try:
            snap = f.evaluate(SNAPSHOT_JS, epoch)
        except Exception:
            continue
        if not snap["items"] and not snap["text"]:
            continue
        kept[n] = f
        kept.epochs[n] = epoch
        kept.items_by_frame[n] = snap['items']
        kept.text_by_frame[n] = snap['text']
        items = "\n".join(f"  [{i}] {x['tag']}{'/' + x['type'] if x['type'] else ''} \"{x['label']}\""
                          f"{' (checked)' if x['checked'] else ''}{' (filled)' if x['value_set'] else ''}"
                          + (f" BLOCKED_BY={x['blocked_by']!r}" if x.get('blocked_by') else "")
                          + (f" CHOICES={x['options']} (use action select with one of them; now: {x['chosen']!r})" if x.get("options") else "")
                          for i, x in enumerate(snap["items"]))
        parts.append(f"FRAME {n} {challenge.safe_url(f.url)[:100]}\nTEXT: {snap['text']}\nELEMENTS:\n{items}")
        if snap.get("pw", 0) >= 2:
            parts.append("NEW_PASSWORD_FORM")  # marker for the code: a set/confirm-password form is showing
    return "\n\n".join(parts), kept


def recovery_delivery_refusal(view: str, frames: dict) -> str | None:
    """An existing reset request form is not evidence that email was sent.

    Use the current snapshot's actual page text, never model thoughts or button
    captions. Another frame's confirmation cannot complete this frame's request.
    Genuine confirmation/resend and emailed-code pages remain eligible for the
    inbox wait; this check never clicks a request or sends another email.
    """
    items_by_frame = getattr(frames, 'items_by_frame', {})
    if any(sum(x.get('type') == 'password' for x in items) >= 2 for items in items_by_frame.values()):
        return 'The new-password form is already open; fill it instead of waiting for another email'
    texts = getattr(frames, 'text_by_frame', {})
    if not texts:
        texts = dict(enumerate(re.findall(r'TEXT:\s*(.*?)(?:\nELEMENTS:|\Z)', view, re.S)))
    confirmed = False
    for number, text in texts.items():
        failed = re.search(r"(?i)\b(?:not|never) (?:yet )?(?:been )?sent\b|"
                           r"\bno (?:reset |verification )?(?:e-?mail|link|code) (?:was |has been |is )?sent\b|"
                           r"\b(?:could not|couldn't|unable to|failed to) send\b|\bdelivery failed\b", text)
        if failed:
            return 'The page reports that email delivery failed; no delivery confirmation is present'
        sent = bool(re.search(
            r"(?i)\bwe(?: have|'ve|\u2019ve)?\s+(?:just\s+)?(?:sent|emailed)\b|"
            r"\b(?:e-?mail|link|code)\s+(?:(?:has|have)\s+been|was|is)\s+(?:successfully\s+)?sent\b|"
            r"\b(?:e-?mail|reset link|verification code) sent\b", text))
        items = items_by_frame.get(number, [])
        identifier = any(x.get('tag') == 'input' and x.get('type') != 'password' and
                         (x.get('type') == 'email' or re.search(r'(?i)\b(?:e-?mail|username)\b', x.get('label', '')))
                         for x in items)
        submit = any(x.get('tag') in ('button', 'input') and re.fullmatch(
            r'(?i)\s*(?:continue|next|submit|send(?:\s+.{1,60})?|request(?:\s+.{1,60})?)\s*',
            x.get('label', '')) for x in items)
        if identifier and submit and not sent:
            return 'No delivery confirmation: this is still the email request form; submit its Continue/Send control first'
        confirmed |= sent or bool(re.search(r'(?i)\bcheck (?:your |the )?(?:inbox|e-?mail)(?!\s+address)', text))
    return None if confirmed else 'No visible confirmation that the recovery email was sent; read the current request form'


REJECTED = re.compile(r"(?i)wrong (username|email|e-mail) or password|incorrect (username|email|password)|"
                      r"invalid (username|email|credentials|password)|invalid email address or password")
ACCOUNT_EXISTS = re.compile(r"(?i)already (exists?|registered|in use|have an account|been taken)|account (with this email )?exists|"
                            r"email (address )?(is )?(already )?(taken|in use|registered)")
EXISTING_ACCOUNT_ERROR = re.compile(r'(?i)\b(?:account|user)\b.{0,100}\balready exists?\b|'
                                    r'\be-?mail(?: address)?\b.{0,100}\balready (?:registered|in use|taken)\b')
NAV_REGISTER = re.compile(r"(?i)create (an? )?(new )?account|new (user|account)|sign\s?up|register")
NAV_LOGIN = re.compile(r"(?i)^(sign|log)\s?in$|already (have|registered)|existing (user|account)|back to (sign|log)\s?in")
MAX_TOGGLES = 4


def is_registration(view: str) -> bool:
    """Is a NEW account (or a new password) being set up on this page, as opposed to signing in to an existing one? A set/confirm
    password pair, a 'confirm password' field, or name fields beside a password field. A sign-in page that merely LINKS to
    'Create account' is not one (F27)."""
    elements = view.split("ELEMENTS:", 1)[-1]
    return "NEW_PASSWORD_FORM" in view or bool(re.search(r"(?i)(confirm|re-?enter|retype|repeat)\W+(new\W+)?password", elements)) or (
        bool(re.search(r"(?i)\b(first|last|given|family)\s*name\b", elements)) and bool(re.search(r"(?i)password", elements)))


REJECTION_WINDOW_S = 6 * 3600
MAX_RECENT_REJECTIONS = 2


def _rejections_file(host: str):
    from jobagent.config import get_settings
    return get_settings().state_dir / "portal-rejections" / (re.sub(r"[^a-z0-9.-]", "_", host.lower()) + ".json")


def recent_rejections(host: str, now: float | None = None) -> list[float]:
    """Times (epoch seconds) a password was rejected at this host in the last few hours, across runs: the per-run limit alone let
    five reruns send the same rejected password about ten times and lock the account (UKG, 2026-11-24)."""
    import time
    now = time.time() if now is None else now
    try:
        stamps = json.loads(_rejections_file(host).read_text())
    except (OSError, ValueError):
        return []
    return [t for t in stamps if isinstance(t, (int, float)) and now - t < REJECTION_WINDOW_S]


def record_rejection(host: str, now: float | None = None) -> None:
    """Persist a timestamp for a rejected credential attempt on this portal."""
    import time
    now = time.time() if now is None else now
    path = _rejections_file(host)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps([*recent_rejections(host, now), now]))
    except OSError:
        pass


def too_many_recent_rejections(host: str) -> str | None:
    """Refuse additional password attempts after the portal rejection budget is exhausted."""
    n = len(recent_rejections(host))
    if n >= MAX_RECENT_REJECTIONS:
        return (f"{host}: the stored password was rejected {n} times in the last {REJECTION_WINDOW_S // 3600} hours; another attempt risks "
                "locking the account. Wait, or reset the password yourself and store the new one with "
                f"`jobagent vault set portal:{host} password`")
    return None


def _lockout_file(host: str):
    from jobagent.config import get_settings
    return get_settings().state_dir / 'portal-lockouts' / (re.sub(r'[^a-z0-9.-]', '_', host.lower()) + '.json')


def record_lockout(host: str, now: float | None = None, seconds: float = REJECTION_WINDOW_S) -> None:
    """Remember an explicit server restriction separately from a wrong-password count."""
    import time
    now = time.time() if now is None else now
    path = _lockout_file(host)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.' + uuid4().hex + '.tmp')
    try:
        temporary.write_text(json.dumps({'observed': now, 'until': now + seconds}))
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def recent_lockout(host: str, now: float | None = None) -> str | None:
    """Return an active portal lockout without assuming its expiry proves server readiness."""
    import time
    now = time.time() if now is None else now
    try:
        until = float(json.loads(_lockout_file(host).read_text())['until'])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if now < until:
        stamp = datetime.fromtimestamp(until, UTC).strftime('%Y-%m-%d %H:%M:%S UTC')
        return f'{host}: the portal reported a lockout/restriction; no sign-in or registration retry before {stamp}'
    return None


TOO_MANY = re.compile(r"(?i)too many (?:incorrect |failed |login |sign[- ]?in )?attempts|try again later|account (?:is|has been) locked|temporarily (?:locked|blocked)")


def notes_for_prompt(notes, url: str) -> list[str]:
    """The portal notes the model gets: every standing RULE, plus the last few visits. A failed visit that went through Google is left out
    where Google is a dead end (the model read 'chose <account> in Google' as the way in and repeated it)."""
    dead_google = social_login_refusal(url, "Continue with Google") is not None
    rules = [n for n in notes if "RULE:" in n]
    visits = [n for n in notes if "RULE:" not in n and not (dead_google and re.search(r"(?i)\bgoogle\b", n))]
    return [*rules[-3:], *visits[-4:]]


def lockout_in_view(view: str) -> bool:
    """The portal itself says the network or account has made too many attempts or is locked: nothing the agent can do helps."""
    return bool(TOO_MANY.search(view.split("ELEMENTS:", 1)[0]))


def is_create_account_page(view: str) -> bool:
    """A page whose own heading or text says it creates an account ('Create your account', 'Create an account', 'Sign up' with an
    'Already have an account? Log in' link), even when it asks only for an email and a password (UKG)."""
    text = view.split("ELEMENTS:", 1)[0]
    return bool(re.search(r"(?i)create\s+(?:your|an?)\s+account|already have an account", text))


def _settle_unknown(page: Page, seconds: int = 20):
    """An 'unknown' challenge is a page that is blank, loading or mid-navigation, not a puzzle: wait for it to become an ordinary page
    (or a real challenge) before anyone is asked for help."""
    c = challenge.detect(page)
    for _ in range(seconds):
        if c is None or c.kind != "unknown":
            return c
        page.wait_for_timeout(1000)
        c = challenge.detect(page)
    return c


def _target(frames: dict, a: AuthAction):
    f = frames.get(a.frame)
    if f is None or a.element is None or not _frame_in_auth_scope(f):
        return None
    try:
        if isinstance(frames, _AuthFrames):
            # A redirect or SPA render while the model is thinking invalidates its
            # old index. Never apply that index to the replacement page's controls.
            if not 0 <= a.element < len(frames.items_by_frame[a.frame]):
                return None
            ref = f'{frames.epochs[a.frame]}:{a.element}'
            loc = f.locator(f'[data-agent-auth-ref="{ref}"]')
            if loc.count() != 1 or not loc.is_visible() or loc.is_disabled(timeout=PRE_ACTION_MS):
                return None
            if not loc.evaluate(TARGET_MATCH_JS, frames.items_by_frame[a.frame][a.element], timeout=PRE_ACTION_MS):
                return None
            return loc
        if f.evaluate(ACTION_JS, [a.element, a.action, a.value]) != "ok":
            return None
        return f.locator('[data-agent-target="1"]').last
    except PlaywrightError as exc:
        if _target_gone(exc):
            return None          # next turn reads the destination instead of crashing
        raise


def recovery_refusal(goal: str, label: str = '', url: str = '') -> str | None:
    """Recovery changes an existing account; only the explicit reset command permits it."""
    if goal == 'reset_password':
        return None
    path = unquote(urlparse(url).path).lower()
    recovery_path = re.search(r'(?:^|[/_-])(?:reset[-_]?password|password[-_]?reset|forgot[-_]?password|account[-_]?recovery)(?:[/_.-]|$)', path)
    recovery_label = re.search(r'(?i)\b(?:reset\b.{0,30}\bpassword|forgot(?:ten)?\b.{0,30}\bpassword|password\s+(?:reset|recovery)|recover\b.{0,30}\b(?:account|password))\b', label)
    if recovery_path or recovery_label:
        return 'Password recovery/reset is outside this registration/sign-in task; no recovery action was performed'
    return None


def credential_fill_refusal(value: str, field_type: str) -> str | None:
    """Require saved-password placeholders only inside masked password controls."""
    if field_type == 'password' and value not in ('{PASSWORD}', '{ALT_PASSWORD}'):
        return 'refused: a password field requires an exact saved-password placeholder'
    if 'PASSWORD}' in value and field_type != 'password':
        return 'refused: saved-password placeholders may only go into masked password fields'
    return None


def application_action_refusal(loc) -> str | None:
    """Account setup has no authority to send an application or a combined profile."""
    application = loc.evaluate(r'''e => {
      const label = (e.innerText || e.getAttribute('aria-label') || e.value || '').trim();
      const sendsApplication = text => /^(?:apply(?: now| for this (?:job|position))?|(?:submit|send|complete|finish)\s+(?:(?:your|my|the)\s+)?(?:application|profile))\s*[.!]*$/i.test(text);
      if (sendsApplication(label)) return true;
      const form = e.form || e.closest('form');
      if (!form) return false;
      return !!form.querySelector('input[type=file]') || [...form.querySelectorAll('button,input[type=submit]')]
        .some(button => sendsApplication((button.innerText || button.value || button.getAttribute('aria-label') || '').trim()));
    }''')
    return ('Account setup reached an application/profile action; no application was sent. '
            'Continue through the application filler with submission disabled.') if application is True else None


def open_account_menu_choices(toggle) -> list[str]:
    """Read the published choices of this already-open menu, without closing it."""
    return toggle.evaluate(r'''e => {
      const shown=n=>{const r=n.getBoundingClientRect();return r.width>0&&r.height>0&&
        n.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})};
      const trigger=e.hasAttribute('aria-expanded')||e.hasAttribute('aria-haspopup')||
        e.matches('.dropdown-toggle,.menu-toggle,[role=menu]');
      if(!trigger)return [];
      const controlled=(e.getAttribute('aria-controls')||'').split(/\s+/).filter(Boolean)
        .map(id=>e.getRootNode().getElementById(id)).filter(Boolean);
      const siblings=[...(e.parentElement?.children||[])].filter(n=>n!==e&&
        n.matches('[role=menu],.dropdown-menu'));
      const owners=[...new Set([...controlled,...siblings])].filter(shown);
      if(owners.length!==1)return [];
      const labels=[...owners[0].querySelectorAll('a[href],button,[role=menuitem]')]
        .filter(n=>n!==e&&shown(n)&&!n.matches(':disabled,[aria-disabled=true]'))
        .map(n=>(n.innerText||n.getAttribute('aria-label')||'').replace(/\s+/g,' ').trim())
        .filter(t=>t&&!/\b(?:sign|log)[\s-]*(?:out|up)\b|delete|reset|password/i.test(t));
      return [...new Set(labels)].slice(0,8);
    }''')


def _body_has_code(body: str, code: str) -> bool:
    """Compare a transient request's form/JSON values; never keep its body or code."""
    if not code or len(body) > 100_000:
        return False
    from urllib.parse import parse_qsl
    def contains(value, depth=0):
        """Search bounded JSON values for the selected code without retaining its contents."""
        if depth > 8:
            return False
        if isinstance(value, str):
            return value == code
        if isinstance(value, dict):
            return any(contains(v, depth + 1) for v in list(value.values())[:100])
        if isinstance(value, list):
            return any(contains(v, depth + 1) for v in value[:100])
        return isinstance(value, int) and not isinstance(value, bool) and str(value) == code
    try:
        return contains(json.loads(body))
    except (ValueError, RecursionError):
        try:
            return any(value == code for _, value in parse_qsl(body, max_num_fields=200))
        except ValueError:
            return False


class _ReceiptWatch:
    """Ephemeral request/navigation binding for one actually submitted OTP."""
    def __init__(self):
        self.receipt = None
        self.code = ''
        self.started = 0.0
        self.origin = ''
        self.transitions = []
        self.invalid = ''
        self.dispatching = False
        self.receipt_reason = ''

    def clear(self, reason):
        """Invalidate a pending receipt and erase the transient selected code."""
        if self.receipt is not None:
            self.receipt.invalidate(reason)
        self.receipt = None
        self.code = ''
        self.dispatching = False
        self.invalid = reason

    def begin(self, code, url):
        """Start a fresh code-submission window bound to this page's origin."""
        self.clear('another code submission')
        self.code, self.started, self.origin = code, time.monotonic(), portal_receipts.origin_of(url)
        self.transitions, self.invalid = [], ''

    def navigation(self, frame):
        """Record main-frame origin changes and invalidate receipts that leave their origin."""
        if frame.parent_frame is not None:
            return
        if self.code:
            self.transitions.append(portal_receipts.origin_of(frame.url))
        if self.receipt is not None:
            self.receipt.note_navigation(frame.url)

    def finish(self, mail, verdict, recipient, posts):
        """Create deferred proof only for one completed, identity-bound code POST.

        Args:
            mail: Exact verification message whose code was submitted.
            verdict: Immediate verification result; only unproven can need deferred proof.
            recipient: Candidate address to bind to the message.
            posts: Request metadata observed during this code submission.

        Returns:
            None; updates the pending receipt or its fixed refusal reason.
        """
        self.code = ''
        self.dispatching = False
        self.receipt_reason = ''
        candidates = [p for p in posts if p.get('selected_code')]
        if verdict != 'unproven' or self.invalid or len(candidates) != 1:
            self.receipt_reason = self.invalid or 'no unique actually submitted code POST requiring deferred proof'
            return
        post = candidates[0]
        same_page_posts = [p for p in posts if p.get('method') == 'POST' and p.get('origin') == self.origin and
                           p.get('kind') in ('xhr', 'fetch', 'document')]
        if len(same_page_posts) != 1 or same_page_posts[0] is not post:
            if post['origin'] != self.origin:
                self.receipt_reason = ('the code was sent to a different origin than the page; deferred proof is not supported '
                                       'for a separate API origin')
            elif post.get('method') != 'POST' or post.get('kind') not in ('xhr', 'fetch', 'document'):
                self.receipt_reason = 'the selected code request did not use a supported POST transport'
            else:
                self.receipt_reason = 'another same-origin POST made the verification request ambiguous'
            return  # telemetry or another auth request makes the causal binding ambiguous
        if (not post.get('completed') or not 200 <= post.get('status', 0) < 400 or
                post.get('kind') not in ('xhr', 'fetch', 'document')):
            self.receipt_reason = 'the code POST did not complete with a successful HTTP response'
            return
        if any(p['credentials'] for p in posts):
            self.receipt_reason = 'a credential-bearing request interrupted code verification'
            return
        if not portal_receipts.same_origin(post['origin'], self.origin):
            self.receipt_reason = 'the code was sent to a different origin than the page; deferred proof is not supported for a separate API origin'
            return
        submission = portal_receipts.Submission(post['origin'], post['method'], True, self.started)
        self.receipt = portal_receipts.new_receipt(mail, submission, recipient)
        if self.receipt is None:
            self.receipt_reason = 'the exact verification message identity could not be retained'
        if self.receipt is not None:
            for origin in self.transitions:
                self.receipt.note_navigation(origin)


def run(page: Page, url: str, values: dict, inbox, hitl, host: str, log=print, model: str | None = None,
        notes: list[str] = (), goal: str = "sign_in") -> dict:
    """Drive the portal until signed in (or no account needed). Returns {"state", "registered", "verified_mail",
    "steps": [what was done]}. Requests that send data (POST and the like) are watched so that a rejected login is counted only
    against a real credential submission."""
    posts: list[dict] = []
    secrets = [s for s in (values.get("PASSWORD"), values.get("ALT_PASSWORD")) if s]
    watch = _ReceiptWatch()
    requests = {}

    def listener(r) -> None:
        """Remember data-sending requests and ONLY whether each carried the password (never the password or the body)."""
        if r.method in ("GET", "HEAD", "OPTIONS"):
            return
        try:
            body = r.post_data or ""
        except Exception:
            body = ""
        from urllib.parse import quote, quote_plus
        carries = any(s in body or quote(s, safe="") in body or quote_plus(s) in body for s in secrets)
        if carries and watch.receipt is not None:
            watch.clear('another credential-bearing request')
        kind = r.resource_type
        selected = (watch.dispatching and r.method == 'POST' and kind in ('xhr', 'fetch', 'document') and
                    _body_has_code(body, watch.code))
        record = {"credentials": carries, "selected_code": selected, "kind": kind,
                  "origin": portal_receipts.origin_of(r.url), "method": r.method, "completed": False, "status": 0}
        posts.append(record)
        if selected:
            requests[r] = record
    def response_received(response):
        """Attach the observed HTTP status to an owned code-submission request."""
        if record := requests.get(response.request):
            record['status'] = response.status
    def request_finished(request):
        """Mark an owned request complete and stop tracking its browser request object."""
        if record := requests.pop(request, None):
            record['completed'] = True
    def request_failed(request):
        """Drop a failed request so it cannot count as completed code verification."""
        requests.pop(request, None)
    def interrupt(*_):
        """Invalidate deferred code proof when a popup, download or dialog intervenes."""
        watch.clear('a popup, download or dialog interrupted authentication')
    def dialog_opened(dialog):
        """Invalidate code proof and preserve Playwright's normal dialog dismissal behavior."""
        interrupt()
        try:
            dialog.dismiss()  # preserve Playwright's default without a listener
        except PlaywrightError:
            pass
    page.on("request", listener)
    page.on('response', response_received)
    page.on('requestfinished', request_finished)
    page.on('requestfailed', request_failed)
    page.on('framenavigated', watch.navigation)
    for event in ('popup', 'download'):
        page.on(event, interrupt)
    page.on('dialog', dialog_opened)
    try:
        return _run(page, url, values, inbox, hitl, host, log, model, notes, goal, posts, watch)
    finally:
        page.remove_listener("request", listener)
        page.remove_listener('response', response_received)
        page.remove_listener('requestfinished', request_finished)
        page.remove_listener('requestfailed', request_failed)
        page.remove_listener('framenavigated', watch.navigation)
        for event in ('popup', 'download'):
            page.remove_listener(event, interrupt)
        page.remove_listener('dialog', dialog_opened)
        watch.clear('authentication run ended')


SUBMIT_LABEL = re.compile(r"(?i)\b(sign\s?in|log\s?in|login|submit|continue|next|verify|proceed|go)\b")
NOT_A_SUBMIT = re.compile(r"(?i)\b(show|hide|reveal|toggle|eye|visible|view|forgot|reset|create|register|sign\s?up|cancel|back|help)\b")


def _run(page: Page, url: str, values: dict, inbox, hitl, host: str, log, model, notes, goal, posts: list,
         receipt_watch=None) -> dict:
    receipt_watch = receipt_watch or _ReceiptWatch()
    history: list[str] = []
    state = {"state": "failed", "registered": False, "verified_mail": False, "steps": history}
    accepted_identity_url, accepted_identity_step = '', -10
    code_mail, accepted_mail = None, None      # the candidate whose code {CODE} holds / the one the site was seen to accept
    since = datetime.now(UTC)
    code, challenges, repeats, last_action, pw_submitted, wrong_pw = "", 0, 0, None, False, 0
    state["alt_password_used"] = False
    if why := account_route_refusal(url) or account_route_refusal(page.url):
        state['reason'] = why
        return state
    if goal in ('sign_in', 'register'):
        for scope in dict.fromkeys([host, urlparse(url).hostname, urlparse(page.url).hostname]):
            if scope and (why := recent_lockout(scope)):
                state['reason'] = why
                log(f'portal {host}: {why}')
                return state
    if goal == "sign_in" and (why := too_many_recent_rejections(host)):
        state["state"], state["reason"] = "failed", why          # never type a rejected password into the same site again and again
        log(f"portal {host}: {why}")
        return state
    agent = llm.writer(3000, timeout=240, model=model)
    _extras = None           # the registration profile, loaded the first time a form asks for it
    came_from = url          # the last portal page before any Google page
    last_create_hint_url = ""
    login_candidate, register_attempted, toggles, last_nav = None, False, 0, None
    unconfirmed_claims: dict[str, int] = {}
    unchanged_waits,last_wait_view=0,None
    for step in range(MAX_STEPS):
        page.wait_for_timeout(2500)
        if why := account_route_refusal(page.url):
            receipt_watch.clear('authentication left the employer portal for a social account')
            state['reason'] = why
            history.append(why)
            break
        if why := recovery_refusal(goal, url=page.url):
            state['reason'] = why
            history.append(why)
            log(f'portal {host}: {why}')
            break
        from jobagent.tools.notices import dismiss_cookie_overlay
        if dismiss_cookie_overlay(page):
            receipt_watch.clear('a cookie notice required another action')
            history.append('dismissed the blocking cookie notice through its native control')
        if (c := _settle_unknown(page)) is not None:
            receipt_watch.clear('a human challenge interrupted authentication')
            # A puzzle can close by itself (timeout) without being solved; then the next submit brings a new one.
            # So the user says when it's solved, and a puzzle that keeps coming back stops the run.
            challenges += 1
            if challenges > 2:
                log(f"portal {host}: {c.kind} keeps coming back; stopping")
                state["state"] = "failed"
                history.append(f"{c.kind} challenge came back {challenges} times")
                break
            if c.kind == 'access-restricted':
                record_lockout(urlparse(page.url).hostname or host, seconds=3600)
            # Reuse application policy: hard restrictions STOP, desktop challenges
            # name the right window, and 'done' alone never proves resolution.
            challenge.wait_for_user(page, c, hitl, log=log)
            history.append(f"the {c.kind} challenge cleared and the destination was verified ready")
        if urlparse(page.url).netloc == "accounts.google.com" and (why := social_login_refusal(came_from, "Continue with Google")):
            # a click whose label gave nothing away still landed on Google, from a portal where that is a dead end: go back
            history.append(why)
            log(f"portal {host}: {why}")
            try:
                page.go_back(wait_until="domcontentloaded", timeout=15000)
            except Exception:
                try:
                    page.goto(url, wait_until="domcontentloaded")          # the stored login link is single-use: start from the posting
                except Exception as exc:
                    state["state"], state["reason"] = "failed", f"could not return from Google ({type(exc).__name__})"
                    break
            continue
        if urlparse(page.url).netloc != "accounts.google.com":
            came_from = page.url
        if urlparse(page.url).netloc == "accounts.google.com":  # Google's own pages: handled by code, not the model
            receipt_watch.clear('authentication moved to another identity provider')
            note = _google_step(page, values.get("EMAIL", ""))
            history.append(note)
            log(f"portal {host}: google sign-in: {note}")
            if note.startswith("blocked"):
                state["state"] = "failed"
                break
            continue
        view, frames = snapshot(page)
        if goal in ("sign_in", "register") and lockout_in_view(view):
            record_lockout(host)
            if re.search(r'(?i)\bnetwork\b', view.split('ELEMENTS:', 1)[0]):
                record_lockout(urlparse(page.url).hostname or host)
            record_rejection(host)
            record_rejection(host)         # two strikes at once: the next run is refused until the window passes
            state["state"], state["reason"] = "failed", "the portal says there were too many attempts or the account is locked; wait before trying again"
            log(f"portal {host}: {state['reason']}")
            break
        if goal == 'register' and EXISTING_ACCOUNT_ERROR.search(view.split('ELEMENTS:', 1)[0]):
            state['reason'] = 'The portal reports an existing account; registration stopped without a login retry or password reset'
            history.append(state['reason'])
            log(f"portal {host}: {state['reason']}")
            break
        if wrong_pw >= 1 and is_create_account_page(view) and page.url != last_create_hint_url:
            # the model read "the user already has an account" from its own failed login and clicked Log in, then Sign up, in a loop
            last_create_hint_url = page.url
            history.append("this page CREATES an account (its heading says so): fill {EMAIL} and {PASSWORD} (and any other required "
                           "field it shows), then click its Continue / Create button. Do NOT click 'Log in' or Google here")
        if unchanged_waits>=MAX_UNCHANGED_WAITS and view==last_wait_view:
            state['reason']=f'The portal remained unchanged after {MAX_UNCHANGED_WAITS} loading waits; sign-in is unconfirmed.'
            history.append(state['reason'])
            from jobagent.tools.browser import screenshot
            screenshot(page,f'/app/state/logs/portal-stuck-{host}.png')
            log(f"portal {host}: {state['reason']}")
            break
        shown_text = view.split("ELEMENTS:")[0]
        if login_candidate is not None:
            cand, login_candidate = login_candidate, None
            # a request is evidence of a credential submission only if IT CARRIED THE CREDENTIALS: analytics, autosave and other page
            # traffic proves nothing about authentication, whatever its response
            request_seen = any(q["credentials"] for q in posts[cand["posts"]:])
            # ONE rejection per genuine credential submission: a credential-bearing request, or (when the site hides its traffic, e.g.
            # hashing in the page) a submit action made while no error was showing; an error already on the page counts again only
            # when a credential-bearing request proves a new attempt reached the server
            genuine = request_seen or (cand["submit_like"] and not cand["banner_before"])
        else:
            genuine = False
        if REJECTED.search(shown_text) and genuine:
            wrong_pw += 1
            record_rejection(host)
            if (hint := signup_link_hint(frames)):
                history.append(hint)
            if wrong_pw >= 2 and "PASSWORD REJECTED" not in " ".join(history[-2:]):
                history.append("PASSWORD REJECTED twice: never type a password again here (lockout risk). If the "
                               "site has a create-account, sign-up or forgot-password route use that; do NOT use social logins "
                               "(Continue with Google, Microsoft, LinkedIn, Indeed, Corporate Login): they only work for an account "
                               "already linked to them; otherwise answer failed")
                log(f"portal {host}: the password was rejected twice; no more password attempts")
        if register_attempted and ACCOUNT_EXISTS.search(shown_text) and wrong_pw >= 1:
            state["state"] = "failed"
            state["reason"] = (f"an account for {values.get('EMAIL', 'this email')} already exists but the shared password was rejected, "
                               "so its credentials are unknown: the candidate must sign in or reset it (not done automatically)")
            history.append(state["reason"])
            log(f"portal {host}: {state['reason']}")
            break
        if ("NEW_PASSWORD_FORM" in view and pw_submitted and not state["alt_password_used"]
                and re.search(r"(?i)password.{0,80}(?:too weak|too common|does not meet|doesn't meet|"
                              r"not meet|not strong|rejected)|(?:weak|invalid|unacceptable) password", shown_text)):
            # Other required-field errors can keep this form open; that does not reject its password.
            history.append("the site reports a password-strength problem with {PASSWORD}: fill "
                           "{ALT_PASSWORD} into BOTH password fields and submit")
            log(f"portal {host}: the shared password was refused; switching to this portal's own password")
            pw_submitted = False
        # submitted = {PASSWORD} was typed and then a button was clicked / Enter pressed on the set-password form
        recent = history[-4:]
        typed = [i for i, h in enumerate(recent) if "{PASSWORD}" in h and h.startswith("fill")]
        if "NEW_PASSWORD_FORM" in view and typed and not state["alt_password_used"] and \
                any(h.startswith(("click", "press_enter")) for h in recent[typed[-1] + 1:]):
            pw_submitted = True
        # After an actual credential/code dispatch, the next screen may already
        # be the application. Do not ask an account model to fill its fields or
        # wait for it to choose Next before handing it to the application agent.
        # This is application evidence only: account/mail proof stays separate.
        if goal=='sign_in' and any(p.get('credentials') is True or p.get('selected_code') is True for p in posts):
            from jobagent.tools import application_handoff
            opened, proof=application_handoff.wait_for_open_application(page,url)
            if opened:
                state['state'],state['application_proof']='application_open',proof
                history.append('The requested application is open after an authentication dispatch; no application field was answered by the account agent')
                log(f'portal {host}: the requested application is open; handing it to the application filler without another account-model call')
                break
            if proof == application_handoff.WAIT_INTERRUPTED:
                continue  # the normal challenge controller owns the newly appeared check
            if proof == application_handoff.WAIT_EXPIRED:
                state['reason'] = proof
                history.append(proof)
                log(f'portal {host}: {proof}; no authentication action was repeated')
                break
        msgs = [SystemMessage({"sign_in": PROMPT, "register": REGISTER_PROMPT, "sign_out": SIGN_OUT_PROMPT, "reset_password": RESET_PROMPT}[goal]),
                HumanMessage(f"PORTAL: {host}\nURL: {page.url[:150]}\n"
                             + (f"NOTES FROM EARLIER VISITS: {notes_for_prompt(notes, page.url)}\n" if notes else "")
                             + (f"A verification code is available as {{CODE}}.\n" if code else "")
                             + "DONE SO FAR:\n" + ("\n".join(history[-12:]) or "(nothing)") + "\n\n" + view)]
        try:
            a = llm.structured_invoke(agent, AuthAction, msgs, first="function_calling", log=log)
        except Exception as e:
            log(f"portal {host}: model error {type(e).__name__}")
            continue
        state["registered"] |= a.registered
        if a.action!='wait':unchanged_waits,last_wait_view=0,None
        log(f"portal {host} step {step}: {a.action} F{a.frame}[{a.element}] {a.value!r} - {a.thought[:120]}")
        if a.action == "signed_out":
            # judged on the page the site lands on: visiting its profile page again can sign a remembered browser
            # straight back in (amazon.jobs' sign-in service does)
            if goal == "sign_out" and not _shows_account_loose(page, values):
                state["state"] = "signed_out"
                break
            history.append("CLAIMED signed out but the account still shows: find the Sign out / Log out control")
            continue
        if a.action in ("signed_in", "no_account_needed", "need_human", "failed"):
            if a.action == "need_human":
                receipt_watch.clear('a human handoff interrupted authentication')
                hitl.ask(f"{host}: {a.thought} Please handle it in {challenge.verification_location(page)}, then answer 'done'.")
                history.append(f"user handled: {a.thought[:80]}")
                continue
            if a.action == 'no_account_needed':
                from jobagent.tools.guest_application import application_evidence
                guest, why = application_evidence(page)
                if goal not in ('sign_in', 'register') or not guest:
                    unconfirmed_claims[view] = unconfirmed_claims.get(view, 0) + 1
                    history.append('No-account claim refused: ' + why +
                                   '; open the actual application or continue account setup')
                    if unconfirmed_claims[view] >= 3:
                        state['reason'] = 'No guest application was proven after three no-account claims: ' + why
                        log(f"portal {host}: {state['reason']}")
                        break
                    continue
            if a.action == 'failed' and goal in ('sign_in','register') and _verified_profile_identity(page, values.get('EMAIL','')):
                # Registration can land on a signed-in profile while the model
                # calls the now-unnecessary registration task a failure.
                state['state']='signed_in'
                history.append('Model reported failure, but the current same-origin profile independently verified the saved email and signed-in controls')
                log(f'portal {host}: current profile identity verified; continuing as signed in')
                break
            identity = False
            if a.action == 'signed_in':
                identity = (accepted_mail is not None and page.url == accepted_identity_url and
                            step <= accepted_identity_step + 2 and _shows_account(page, values, code_accepted=True))
                if receipt_watch.receipt is not None and receipt_watch.receipt.live():
                    # A pending receipt permits passive current-page proof only.
                    identity = identity or _shows_account(page, values) or portal_receipts.prove(
                        page, receipt_watch.receipt, poll_s=0).accepted
                elif not identity:
                    identity = signed_in_evidence(page, values)
            if a.action == "signed_in" and not identity:
                unconfirmed_claims[view] = unconfirmed_claims.get(view, 0) + 1
                if unconfirmed_claims[view] >= 3:
                    state['reason'] = 'The same page failed account-identity verification three times; account sign-in is unconfirmed.'
                    history.append(state['reason'])
                    log(f"portal {host}: {state['reason']}")
                    break
                history.append("CLAIMED signed in but the current page does not establish the account identity: open the "
                               "profile / account page (it shows the email when signed in) and sign in if it asks")
                log(f"portal {host}: 'signed in' not confirmed by the page; continuing")
                continue
            state["state"] = a.action
            break
        if a.action != 'wait':
            accepted_identity_url = ''  # another action ends the one-page acceptance corroboration
        if a.action in ("code_sent", "link_sent"):
            receipt_watch.clear('another verification email was requested')
            if goal == 'reset_password' and (why := recovery_delivery_refusal(view, frames)):
                unconfirmed_claims[view] = unconfirmed_claims.get(view, 0) + 1
                history.append(why)
                log(f'portal {host}: {why}')
                if unconfirmed_claims[view] >= 3:
                    state['reason'] = 'The page did not confirm that a recovery email was sent after three claims; no inbox wait was started'
                    break
                continue
            log(f"portal {host}: waiting for the requested account email")
            if re.search(r'(?i)"(send|get|email|resend)( me)?( a| the)?( verification)? (code|otp)"|"send code"|'
                         r'"send verification', view) and not any("send-code button" in h for h in history[-3:]):
                history.append("the page has a send-code button: click it so the code is actually sent, then "
                               "answer code_sent")
                log(f"portal {host}: a send-code button is on the page; clicking it first")
                continue
            try:
                mail, v = inbox.wait_for_verification(f"https://{host}", since, kind="portal", timeout_s=300)
            except TimeoutError:
                history.append("no verification mail arrived within 5 minutes")
                if goal == 'reset_password':
                    state['reason'] = 'No recovery email arrived within five minutes; reset is unconfirmed and no further request was made'
                else:
                    state['reason'] = 'No verification email arrived within five minutes; sign-in/registration is unconfirmed and no further email request was made'
                log(f"portal {host}: {state['reason']}")
                break
            if why := recovery_refusal(goal, label=mail.subject or '', url=v.link or ''):
                state['reason'] = why
                history.append(why + '; the recovery email was left untouched')
                log(f'portal {host}: {why}; recovery email left untouched')
                break
            if v.link and (a.action == "link_sent" or not v.code):
                page.goto(v.link, wait_until="domcontentloaded")
                history.append("opened the emailed confirmation link")
                if verification.outcome(page, None, settle_s=6, email=values.get("EMAIL", "")) == "accepted":
                    accepted_mail = mail        # this very link, seen to work
                    accepted_identity_url, accepted_identity_step = page.url, step
            else:
                code = v.code or ""
                code_mail = mail                # selected, not used: a newer candidate supersedes it
                history.append("the emailed code is now available as {CODE}")
            log(f"portal {host}: verification mail found; it is trashed only if the site accepts it")
            continue
        if a.action == "wait":                  # the page is loading or answering: look again (bounded by MAX_STEPS)
            unchanged_waits=unchanged_waits+1 if view==last_wait_view else 1
            last_wait_view=view
            history.append("waited for the page")
            page.wait_for_timeout(1500)
            continue
        key = (a.action, a.frame, a.element, a.value)
        repeats = repeats + 1 if key == last_action else 0
        last_action = key
        if repeats >= 2:  # the same action three times: the page isn't moving; stop and say what it shows
            from jobagent.tools.browser import screenshot
            shot = f"/app/state/logs/portal-stuck-{host}.png"
            screenshot(page, shot)
            log(f"portal {host}: stuck repeating {a.action}; page says: {view.split('ELEMENTS:')[0][-400:]} ({shot})")
            history.append("stuck: the same action three times")
            break
        if "{ALT_PASSWORD}" in a.value:
            state["alt_password_used"] = True
        if a.action == "fill" and history and history[-1].startswith(f"fill {a.value}") and \
                re.search(r"(?i)click|continue|next|submit|proceed", a.thought):
            # the model said "click Continue" but re-sent the same fill: submit the form from that field instead
            a = a.model_copy(update={"action": "press_enter"})
        loc = _target(frames, a)
        if loc is None:
            history.append(f"{a.action} on F{a.frame}[{a.element}] discarded: the observed control is no longer available; read the page again")
            continue
        changed = f"{a.action} on F{a.frame}[{a.element}] discarded: the observed control changed before it could be used; read the page again"
        try:                    # one pinned element: a page that moves on now costs this action, never the run
            pinned = loc.element_handle(timeout=PRE_ACTION_MS)
            facts = pinned.evaluate(TARGET_FACTS_JS)
            sends_application = application_action_refusal(pinned) if a.action in ('click', 'press_enter') else None
        except PlaywrightError as exc:
            if not _target_gone(exc):
                raise
            history.append(changed)
            continue
        if not facts['connected']:
            history.append(changed)
            continue
        if why := sends_application:
            state['reason'] = why
            history.append(why)
            log(f'portal {host}: {why}')
            if goal == 'sign_in':
                from jobagent.tools import application_handoff
                found, proof = application_handoff.open_application(page, url)
                if found:       # the requested posting's own form is open: fillable, but no account sign-in or mail is proven
                    state['state'], state['application_proof'] = 'application_open', proof
                    log(f'portal {host}: the requested application is open; account sign-in stays unconfirmed')
            break
        if a.action in ('click', 'press_enter') and (why := recovery_refusal(
                goal, label=_label(frames, a), url=facts['href'] or '')):
            state['reason'] = why
            history.append(why)
            log(f'portal {host}: {why}')
            break
        if a.action in ("click", "press_enter") and (why := social_login_refusal(page.url, _label(frames, a))):
            history.append(why)
            log(f"portal {host}: {why}")
            continue
        if a.action == "fill" and (why := literal_fill_refusal(a.value, _label(frames, a))):
            history.append(why)
            log(f"portal {host}: {why}")
            continue
        value = re.sub(r"\{CODE\[(\d+)\]\}", lambda m: code[int(m.group(1))] if int(m.group(1)) < len(code) else "",
                       a.value)  # one digit of a code split over several boxes (0-based)
        if any("{" + k + "}" in a.value for k in REGISTRATION_KEYS):
            if _extras is None:
                _extras = registration_extras(log)
            missing = [k for k in REGISTRATION_KEYS if "{" + k + "}" in a.value and k not in _extras]
            if missing:
                history.append(f"refused: no value is available for {missing}; answer need_human if the form requires it")
                continue
            values = {**values, **_extras}
        for k, v in {**values, "CODE": code}.items():
            value = value.replace("{" + k + "}", v or "")
        if a.action == "fill" and "PASSWORD}" in a.value and wrong_pw >= 2 and goal == "sign_in" and not is_registration(view):
            # the ban protects LOGIN attempts against an existing account; setting a new password on a registration form is not one
            history.append("refused: the password was already rejected twice on sign-in (lockout risk); on a create-account form "
                           "it may still be used to set a NEW password")
            continue
        if a.action == 'fill' and 'PASSWORD}' in a.value and goal == 'register' and not (
                is_registration(view) or is_create_account_page(view)):
            state['reason'] = 'Registration reached an existing-account password screen without a create-account form; no login password was entered'
            history.append(state['reason'])
            log(f"portal {host}: {state['reason']}")
            break
        if a.action == "fill" and facts['tag'] == "SELECT":
            # a native list is chosen from, not typed into (e.g. a phone country code): pick the matching option
            from jobagent.tools import forms
            options = facts['options']
            opt, _ = forms.match_option(value, options)
            if opt is None:
                history.append(f"refused: \"{_label(frames, a)}\" is a list; use action select with one of {options[:20]}")
                continue
            a = a.model_copy(update={"action": "select", "value": opt})
            value = opt
        if a.action == "fill" and not a.value and facts['filled']:
            history.append(f"refused: an empty fill would clear \"{_label(frames, a)}\"; click the button instead")
            continue
        if a.action == 'fill' and (why := credential_fill_refusal(a.value, (facts['type'] or '').lower())):
            history.append(why)
            continue
        if a.action == "click":
            nav_label = _label(frames, a)
            try:
                choices = open_account_menu_choices(pinned) if goal in ('sign_in', 'register') else []
            except PlaywrightError:
                history.append('Account menu changed before inspection; read its current controls again')
                continue
            if choices:
                history.append(f'refused: "{nav_label}" is an already-open account menu; '
                               f'choose one of its visible options {choices}, rather than toggling it closed')
                continue
            if goal != "sign_out" and re.search(r"(?i)\b(?:sign|log)[\s-]*out\b", nav_label):
                history.append("refused: signing out is outside this task; verify the existing account without ending its session")
                continue
            pw_just_typed = any("{PASSWORD}" in h for h in history[-3:] if h.startswith("fill"))
            nav = "register" if NAV_REGISTER.search(nav_label) else "login" if NAV_LOGIN.search(nav_label.strip()) else None
            if nav and not pw_just_typed:
                toggles += nav != last_nav and last_nav is not None
                last_nav = nav
                if toggles > MAX_TOGGLES:
                    state["state"] = "failed"
                    state["reason"] = ("the portal keeps alternating between its sign-in and create-account forms without getting "
                                       "anywhere: the account's status is unclear, so the candidate needs to look at it")
                    history.append(state["reason"])
                    log(f"portal {host}: {state['reason']}")
                    break
        if a.action in ("click", "press_enter") and any("{PASSWORD}" in h for h in history[-3:] if h.startswith("fill")):
            if is_registration(view):
                register_attempted = True
            else:
                label_now = _label(frames, a) if a.action == "click" else ""
                login_candidate = {"posts": len(posts), "banner_before": bool(REJECTED.search(shown_text)),
                                   "submit_like": a.action == "press_enter" or (
                                       bool(SUBMIT_LABEL.search(label_now)) and not NOT_A_SUBMIT.search(label_now))}
        # one labelled box per digit: the code is distributed over the whole group, whether {CODE} or {CODE[n]} was asked for
        split = bool(a.action == 'fill' and code and re.fullmatch(r"\{CODE(?:\[\d+\])?\}", a.value) and email_code.is_digit_box(pinned))
        if not _still_connected(pinned):          # before any receipt, code or dispatch bookkeeping
            history.append(changed)
            continue
        if receipt_watch.receipt is not None:
            if a.action == 'click':
                receipt_watch.receipt.allow_profile_action(pinned, page.url)
            else:
                receipt_watch.clear('a non-profile action followed the code submission')
        submitting_code = a.action == 'fill' and code and '{CODE' in a.value
        code_posts = len(posts)
        if submitting_code:
            receipt_watch.begin(code, page.url)
        entered = ""
        try:
            if split:
                entered = email_code.fill(frames[a.frame], loc, code,
                                          before_last=lambda: setattr(receipt_watch, 'dispatching', True))
            elif a.action == "fill" and code and value == code and loc.get_attribute("maxlength") == "1":
                # a code split over one-character boxes: type it; such boxes move to the next box by themselves
                loc.click()
                page.keyboard.type(code, delay=120)
            elif a.action == "fill" and (loc.get_attribute("role") or "").lower() == "combobox":
                picked = pick_combobox_option(page, loc, value)      # a search-and-click picklist (SuccessFactors citizenship, country, ...)
                if picked is None:
                    history.append(f"refused: \"{_label(frames, a)}\" is a list and offers no entry '{value}'")
                    continue
            elif a.action == "fill":
                loc.fill(value)
            elif a.action == "click":
                label = _label(frames, a)
                loc.click(timeout=10000)
                if goal == "sign_out" and re.search(r"(?i)\b(sign|log)\s?out\b", label):
                    page.wait_for_timeout(4000)
                    if not _shows_account_loose(page, values):  # the site took the sign-out; its landing page is clear
                        history.append(f"clicked \"{label}\"; the account no longer shows")
                        state["state"] = "signed_out"
                        break
            elif a.action == "check":
                loc.check(timeout=10000)
            elif a.action == "select":
                loc.select_option(label=value) if value else None
            elif a.action == "press_enter":
                loc.press("Enter")
            history.append(f"{a.action} {a.value or ''} on \"{_label(frames, a)}\"".strip())
            if a.action == "fill" and code and "{CODE" in a.value:
                # a code is entered: submit it (models tend to re-type it instead of pressing Verify)
                if split:
                    history.append(_submit_split_code(page, frames[a.frame], entered, posts, code_posts, receipt_watch))
                else:
                    btn = frames[a.frame].get_by_role("button", name=re.compile(
                        r"^\s*(verify|submit|confirm|continue|next|sign in)\b", re.I)).filter(visible=True)
                    if btn.count():
                        receipt_watch.dispatching = True
                        btn.first.click()
                        history.append("submitted the code (clicked the verify button)")
                    else:
                        receipt_watch.dispatching = True
                        page.keyboard.press("Enter")
                        history.append("submitted the code (Enter)")
                # this candidate's code was entered: it counts only if the site is then seen to accept it
                still_there = (lambda: email_code.group_present(frames[a.frame])) if split else (lambda: loc.is_visible())
                verdict = verification.outcome(page, still_there, settle_s=6, email=values.get("EMAIL", ""))
                if verdict == "accepted":
                    accepted_mail = code_mail
                    accepted_identity_url, accepted_identity_step = page.url, step
                else:
                    history.append("the site did not accept that code yet")
                receipt_watch.finish(code_mail, verdict, values.get('EMAIL', ''), posts[code_posts:])
                if receipt_watch.receipt is not None:
                    log(f'portal {host}: retaining a submitted-code receipt for up to 120 seconds; email is not consumed yet')
                elif verdict == 'unproven':
                    log(f'portal {host}: deferred verification unavailable ({receipt_watch.receipt_reason}); email left untouched')
        except Exception as e:
            if submitting_code:
                receipt_watch.clear('the code submission could not be confirmed')
            # an error raised while a code is typed can quote it: only our own fixed sentences or the type are kept
            detail = str(e)[:80] if isinstance(e, email_code.CodeFillError) or not submitting_code else "while the code was being entered"
            history.append(f"{a.action} failed: {type(e).__name__}: {detail}")
        finally:
            try:
                frames[a.frame].evaluate("() => document.querySelectorAll('[data-agent-target]')"
                                         ".forEach(e => e.removeAttribute('data-agent-target'))")
            except Exception:
                pass
    delayed = False
    pending = receipt_watch.receipt
    if accepted_mail is None and state['state'] == 'signed_in' and pending is not None:
        proof = portal_receipts.prove(page, pending)
        if proof.accepted:
            accepted_mail = portal_receipts.authorise_consume(inbox, pending)
            delayed = accepted_mail is not None
            if accepted_mail is None:
                log(f'portal {host}: deferred verification mail identity could not be revalidated; left untouched')
        else:
            log(f'portal {host}: deferred verification not proven ({proof.reason}); email left untouched')
    if accepted_mail is not None and state["state"] == "signed_in":
        # only the one candidate whose code or link the site was seen to accept becomes the agent's; a superseded, rejected
        # or unused candidate does not, however the run eventually signed in
        inbox.mark_used(accepted_mail, f"{host} accepted it and the account is signed in")
        cleanup = inbox.consume_and_trash(accepted_mail, "portal_verify")
        state["verified_mail"] = cleanup.ok
        mode = 'delayed identity proof' if delayed else 'immediate proof'
        log(f"portal {host}: verification mail accepted by the site ({mode}); cleanup {cleanup.status}")
    return state


SELF_SUBMIT_WAIT_S = 1.5


def _submit_split_code(page, frame, entered: str, posts: list, since: int, watch) -> str:
    """After a split code was entered: give the page a moment to submit it by itself; otherwise press only the code screen's own
    Verify / Confirm while its boxes are still shown. Nothing on a following page is ever pressed. Returns the history line."""
    itself = "submitted the code (the code boxes submitted themselves)"
    deadline = time.monotonic() + SELF_SUBMIT_WAIT_S
    while entered != "left":
        if any(p.get("selected_code") for p in posts[since:]):      # the code is already on its way: never send it twice
            return itself
        if time.monotonic() >= deadline:
            break
        page.wait_for_timeout(100)
        try:
            if not email_code.group_present(frame):
                return itself
        except Exception:
            return "the code screen could not be read after the code was entered; nothing was pressed"
    if entered == "left":
        return itself
    try:
        button = email_code.verify_action(frame)
        if button is None:
            return "the code was entered; no single Verify action belongs to the code boxes, so nothing was pressed"
        watch.dispatching = True
        button.click(timeout=3000)
    except Exception as exc:
        return f"the code screen changed before Verify could be pressed ({type(exc).__name__}); nothing else was pressed"
    return "submitted the code (clicked the verify button)"


SOCIAL_LOGIN = re.compile(r"(?i)\b(?:continue|sign\s*in|log\s*in|login|sign\s*up)\s+with\s+(?:google|microsoft|apple|facebook|linkedin|indeed|github)\b|corporate login|single sign[- ]on")


REGISTRATION_KEYS = ("CITIZENSHIP", "ADDRESS_LINE1", "CITY", "STATE", "POSTAL_CODE", "COUNTY", "COUNTRY_OF_RESIDENCE")
_REGISTRATION_PROFILE = None            # set by `apply`: a callable returning the facts a registration form may ask for


def set_registration_profile(provider) -> None:
    """The facts a registration form can require beyond identity (SuccessFactors asks for citizenship, address and country of
    residence): citizenship from the applicant file and the address the application uses for THIS job (the job-city logic).
    Loaded lazily, only when a form actually asks, and never invented by the model."""
    global _REGISTRATION_PROFILE
    _REGISTRATION_PROFILE = provider


def registration_extras(log=print) -> dict:
    """Read only supported, nonempty values from the registration profile provider."""
    if _REGISTRATION_PROFILE is None:
        return {}
    try:
        return {k: str(v) for k, v in (_REGISTRATION_PROFILE() or {}).items() if k in REGISTRATION_KEYS and v}
    except Exception as exc:
        log(f"portal: the registration profile could not be prepared ({type(exc).__name__}: {str(exc)[:120]})")
        return {}


PLACEHOLDER = re.compile(r"\{[A-Z_]+(?:\[\d+\])?\}")


def pick_combobox_option(page: Page, loc, value: str) -> str | None:
    """A combobox that filters on key events and is chosen by CLICKING an entry (SAP SuccessFactors' picklists): type the value with
    key events, wait for the list, click the entry that equals it (never a longer entry that merely contains it). The chosen entry's
    text, or None when the list offers no such entry."""
    want = re.sub(r"\s+", " ", value or "").strip().lower()
    if not want:
        return None
    loc.click()
    try:
        loc.press("Control+a")
        loc.press("Delete")
    except Exception:
        pass
    loc.press_sequentially(value, delay=70)
    page.wait_for_timeout(1200)
    lid = loc.get_attribute("aria-controls") or ""
    scope = page.locator(f"[id='{lid}']") if lid else page
    entries = scope.locator("[role=option], li").filter(visible=True)
    texts = []
    for i in range(min(entries.count(), 60)):
        t = re.sub(r"\s+", " ", entries.nth(i).inner_text() or "").strip()
        texts.append(t)
        if t.lower() == want:
            entries.nth(i).click(timeout=5000)
            page.wait_for_timeout(500)
            return t
    # A nationality list ("Indian" for the country "India"): the ONE entry that is the typed value plus at most two letters.
    near = [i for i, t in enumerate(texts) if t.lower().startswith(want) and 0 < len(t) - len(want) <= 2]
    if len(near) == 1 and len(texts) == 1:
        entries.nth(near[0]).click(timeout=5000)
        page.wait_for_timeout(500)
        return texts[near[0]]
    try:
        loc.press("Escape")
    except Exception:
        pass
    return None


SIGNUP_LABEL = re.compile(r"(?i)^\s*(?:sign\s*up|create\s+(?:an?\s+|your\s+)?account|register|join now)\s*$")


def signup_link_hint(frames: dict) -> str | None:
    """After a rejected password: where the page's own Sign up / Create account control is, by NAME (the model's index choices drift when
    an error banner shifts the list and one drifted pick landed on 'Continue with Google'). None when the page has no such control."""
    for fid, frame in frames.items():
        try:
            items = frame.evaluate(SNAPSHOT_JS)["items"]
        except Exception:
            continue
        for i, item in enumerate(items):
            if SIGNUP_LABEL.search(item.get("label", "") or ""):
                return (f"the page's own Sign up / Create account control is F{fid}[{i}] ('{item['label'][:30]}'): if a rejected password may "
                        "only mean there is no account, use THAT element (never Continue with Google)")
    return None


def literal_fill_refusal(value: str, label: str) -> str | None:
    """Why a typed value is refused (None when allowed). The sign-in agent may type only the approved placeholders (email, password,
    names, phone, code). A literal it composed itself is a made-up fact: on the Ericsson SuccessFactors registration the model typed
    'New York', '10001' and 'United States' (as the citizenship), none of which came from the candidate."""
    if value and not PLACEHOLDER.search(value):
        return (f"refused: \"{label}\" needs a fact about the candidate that was not given to you; never invent a value "
                "(address, citizenship, dates, anything). If the form cannot be completed with the given placeholders answer need_human")
    return None


def social_login_refusal(url: str, label: str) -> str | None:
    """Why a click on a social or corporate login button is refused (None when it is allowed).

    On iCIMS a social button only signs in an account that was already linked to that provider ("Unable to log in with the social
    account. Please make sure your iCIMS account is connected to one"); for an email that has no iCIMS account it dead-ends, and the
    model repeated the click until the run stopped as stuck. The way in is the application's own sign-up, or the email's own login.
    """
    if not SOCIAL_LOGIN.search(label or ""):
        return None
    host = (urlparse(url).hostname or '').lower()
    if not any(host == suffix or host.endswith('.'+suffix) for suffix in ('icims.com','icims.eu','ultipro.com')):
        return None
    return ("refused: a social or corporate login only works here for an account already linked to it, and this email has no "
            "such link; use the email field (sign in, or the sign-up and verification-link route) or answer failed")


def _google_step(page: Page, email: str) -> str:
    """One step on accounts.google.com for 'Continue with Google': pick the agent's account, confirm consent."""
    from jobagent.tools.google_auth import BLOCKED
    body = page.locator("body").inner_text(timeout=10000)
    if BLOCKED.search(body):
        return "blocked: Google refused this browser"
    acc = page.get_by_text(email, exact=False)
    if acc.count() and re.search(r"(?i)choose an account|sign in with google|to continue to", body):
        acc.first.click()
        page.wait_for_timeout(3000)
        return f"chose {email} in Google's account chooser"
    btn = page.get_by_role("button", name=re.compile(r"^(continue|allow)$", re.I))
    if btn.count():
        btn.first.click()
        page.wait_for_timeout(3000)
        return "confirmed Google's consent screen"
    page.wait_for_timeout(3000)
    return "waited on a Google page"


def signed_in_evidence(page: Page, values: dict) -> bool:
    """Verify exact identity here or on the site's published same-origin profile/account link."""
    if _shows_account(page, values):
        return True
    original = page.url
    origin = urlparse(original)
    hrefs = page.evaluate("""() => [...document.querySelectorAll('a[href]')].map(a => a.href)
        .filter(h => /profile|user\\/details|my-?account|account-?info|candidate-?home|dashboard/i.test(h)
                     && !/logout|signout|sign-out|help|faq|privacy/i.test(h)).slice(0, 3)""")
    for href in hrefs:
        target = urlparse(href)
        if (target.scheme, target.netloc) != (origin.scheme, origin.netloc):
            continue  # a corporate/universal account is not evidence of this recruiting portal's session
        try:
            page.goto(href, wait_until="domcontentloaded")
            page.wait_for_timeout(4000)
            if (urlparse(page.url).scheme, urlparse(page.url).netloc) == (origin.scheme, origin.netloc) \
                    and _shows_account(page, values):
                return True
        except Exception:
            pass
        # A failed evidence probe must not strand the auth agent on another page or identity service.
        if page.url != original:
            try:
                page.go_back(wait_until="domcontentloaded")
                if page.url != original:
                    page.goto(original, wait_until="domcontentloaded")
            except Exception:
                return False
    return False


def _account_snapshots(page, *, exact_origin=False):
    """Read active documents belonging to this portal; contradictions veto all routes."""
    origin = urlparse(page.url)
    domain = db.registrable_domain(origin.hostname or '')
    found = []
    for frame in page.frames:
        current = urlparse(frame.url)
        if frame is not page.main_frame:
            if exact_origin:
                if (current.scheme,current.netloc)!=(origin.scheme,origin.netloc):continue
            elif not domain or current.scheme!=origin.scheme or db.registrable_domain(current.hostname or '')!=domain:
                continue
        if not challenge._frame_active(frame):continue
        try:snapshot=frame.evaluate(portal_receipts._LOOK)
        except Exception:return None
        if portal_receipts.account_form_refusal(snapshot):return None
        found.append((frame,snapshot))
    return found if any(frame is page.main_frame for frame,_ in found) else None


def _verified_profile_identity(page: Page, email: str) -> bool:
    """Read exact current profile identity without navigating or trusting a name alone."""
    origin=urlparse(page.url)
    if not email or origin.scheme!='https' or not origin.hostname:return False
    snapshots = _account_snapshots(page, exact_origin=True)
    if snapshots is None:return False
    if _readonly_application_identity(page,email):return True
    for frame,snapshot in snapshots:
        if not portal_receipts.has_sign_out(snapshot):continue
        try:
            if frame.evaluate(r'''email=>{
                const visible=e=>!!e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden';
                const shown=s=>[...document.querySelectorAll(s)].filter(visible);
                return !document.querySelector('input[type=password]') &&
                    shown('h1,h2,h3,[role=heading]').some(e=>/^(?:(?:my|candidate|applicant)\s+profile|profile\s+information)$/i.test(e.innerText.trim())) &&
                    shown('a,button,[role=button]').some(e=>/^(?:sign|log)\s*out$/i.test(e.innerText.trim())) &&
                    [...document.querySelectorAll('input[type=email],input[name*=email i],input[id*=email i]')].some(e=>
                        e.type!=='hidden'&&e.value.trim().toLowerCase()===email.toLowerCase());
            }''',email):return True
        except Exception:continue
    return False


def _readonly_application_identity(page: Page, email: str) -> bool:
    """An application may show its signed-in email only in a disabled/read-only contact input.

    Require the exact visible identity, a contact section and both account navigation links on this
    portal's registrable domain. An editable/hidden input or a sign-out link alone is not evidence.
    Only inspect the top-level application; a foreign embedded form cannot establish its identity.
    """
    origin = urlparse(page.url)
    if not email or origin.scheme != "https" or not origin.hostname:
        return False
    try:
        return bool(page.evaluate(r"""([email, domain]) => {
          const visible = e => !!(e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden');
          const els = s => [...document.querySelectorAll(s)].filter(visible);
          if (document.querySelector('input[type=password]')) return false;
          const identity = els('input[type=email],input[name*=email i],input[id*=email i]').some(e =>
            e.type !== 'hidden' && (e.disabled || e.readOnly) && e.value.trim().toLowerCase() === email.toLowerCase());
          if (!identity || !els('h1,h2,h3,[role=heading]').some(e =>
              /^(?:contact(?:\s+information|\s+details)?|personal information)$/i.test(e.innerText.split(/\r?\n/)[0].trim()))) return false;
          const links = els('a[href]').filter(e => {
            const u = new URL(e.href, location.href);
            return u.protocol === 'https:' && (u.hostname === domain || u.hostname.endsWith('.' + domain));
          });
          return links.some(e => /^(?:(?:my|candidate|applicant)\s+)?profile$/i.test(e.innerText.trim()) &&
              /profile|user\/details|my-?account/i.test(new URL(e.href).pathname)) &&
            links.some(e => /^(?:(?:my|job)\s+)?applications$/i.test(e.innerText.trim()) &&
              /applications|applicant|dashboard/i.test(new URL(e.href).pathname));
        }""", [email, db.registrable_domain(origin.hostname)]))
    except Exception:
        return False


def _shows_account(page: Page, values: dict, *, code_accepted: bool = False) -> bool:
    """Require exact current account identity; a menu, first name or code prompt is insufficient."""
    email = values.get('EMAIL', '')
    if not email:
        return False
    snapshots = _account_snapshots(page)
    if snapshots is None:return False
    for f,snapshot in snapshots:
        try:
            if portal_receipts.account_view(snapshot, email, code_accepted=code_accepted)[0]:
                return True
            if not portal_receipts.has_sign_out(snapshot):continue
            if f.evaluate(r"""email => {
                  const visible = e => !!(e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden');
                  const els = s => [...document.querySelectorAll(s)].filter(visible);
                  return !document.querySelector('input[type=password]') &&
                    els('h1,h2,h3,[role=heading]').some(e => /(?:my|candidate|applicant)\s+profile|^profile\s+information$/i.test(e.innerText.trim())) &&
                    els('a,button,[role=button]').some(e => /^(?:sign|log)\s*out$/i.test(e.innerText.trim())) &&
                    [...document.querySelectorAll('input[type=email],input[name*=email i],input[id*=email i]')].some(e =>
                      e.type !== 'hidden' && e.value.trim().toLowerCase() === email.toLowerCase());
                }""", values["EMAIL"]):
                return True
        except Exception:
            continue
    return _readonly_application_identity(page, email)


def _shows_account_loose(page: Page, values: dict) -> bool:
    """Conservative logout check: an identity cue can mean the session is still open."""
    keys = [values.get("EMAIL", ""), values.get("FIRST_NAME", "").split()[0] if values.get("FIRST_NAME") else ""]
    for f in page.frames:
        try:
            text = f.locator("body").inner_text(timeout=3000)
        except Exception:
            continue
        # a "Sign out" link alone isn't proof: amazon.jobs keeps it in its menu for signed-out visitors too
        if any(k and k.lower() in text.lower() for k in keys):
            return True
        # Profile values are omitted from body.innerText, including collapsed accordions. Require an exact email
        # in a real profile input, visible profile/sign-out UI and no password form; a hidden metadata input is insufficient.
        if values.get("EMAIL"):
            try:
                if f.evaluate(r"""email => {
                  const visible = e => !!(e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden');
                  const els = s => [...document.querySelectorAll(s)].filter(visible);
                  return !document.querySelector('input[type=password]') &&
                    els('h1,h2,h3,[role=heading]').some(e => /(?:my|candidate|applicant)\s+profile|^profile\s+information$/i.test(e.innerText.trim())) &&
                    els('a,button,[role=button]').some(e => /^(?:sign|log)\s*out$/i.test(e.innerText.trim())) &&
                    [...document.querySelectorAll('input[type=email],input[name*=email i],input[id*=email i]')].some(e =>
                      e.type !== 'hidden' && e.value.trim().toLowerCase() === email.toLowerCase());
                }""", values["EMAIL"]):
                    return True
            except Exception:
                pass
    return _readonly_application_identity(page, values.get("EMAIL", ""))


def _label(frames: dict, a: AuthAction) -> str:
    try:
        if isinstance(frames, _AuthFrames):
            return frames.items_by_frame[a.frame][a.element]['label'][:40]
        return frames[a.frame].evaluate(SNAPSHOT_JS)["items"][a.element]["label"][:40]
    except Exception:
        return "?"
