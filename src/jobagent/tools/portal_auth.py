"""Step 11: sign in to a job portal with the agent's email, creating the account the first time.

    ensure_account(page, url) -> PortalLogin

Credentials live in the vault as `portal:<host>` (email, password, platform, created, verified). With them the agent
signs in; without them it creates an account with a generated password (saved before the form is submitted, so a
crash can't lose it), confirms the email (the verification mail is matched by sender and time, used, then moved to
Trash with an audit row in verification_log), and signs in. A challenge (CAPTCHA, bot check) is handed to the user
in noVNC; nothing is solved automatically. Only the fields a person would fill are filled.

Platforms: Workday (per-employer tenants, e.g. adobe.wd5.myworkdayjobs.com). Others are added as adapters.
"""

import re
import hashlib
import secrets
import string
from functools import wraps
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urlparse

from playwright.sync_api import Page

from jobagent import db
from jobagent.tools import challenge
from jobagent.tools.hitl import Hitl
from jobagent.tools.memory import PortalMemory, portal_key
from jobagent.tools.vault import Vault


class PortalError(RuntimeError):
    pass


ICIMS_IDENTITY_HOSTS = frozenset({'login.icims.com', 'login.icims.eu'})


def icims_identifier_route(url: str) -> bool:
    """Recognize only the public iCIMS identity service's email-first route."""
    try:
        p=urlparse(url)
        return (p.scheme=='https' and p.hostname in ICIMS_IDENTITY_HOSTS and p.port in (None,443)
                and not p.username and not p.password and p.path.rstrip('/')=='/u/login/identifier')
    except ValueError:
        return False


@dataclass
class PortalLogin:
    host: str
    platform: str
    created: bool = False          # a new account was made in this run
    verified_mail: bool = False    # a verification mail was used (and trashed)
    reset: bool = False            # the password had to be reset
    signed_in: bool = False
    application_ready: bool = False  # the requested posting's own form is open; NOT a proven sign-in (tools/application_handoff.py)
    application_proof: str = ""
    notes: list[str] = field(default_factory=list)


def new_password(length: int = 18) -> str:
    """Upper, lower, digit and a common special character (portals' usual rules), no ambiguous characters."""
    pools = [string.ascii_uppercase, string.ascii_lowercase, string.digits, "!@#$%^*"]
    chars = [secrets.choice(p) for p in pools]
    alphabet = "".join(pools)
    chars += [secrets.choice(alphabet) for _ in range(length - len(chars))]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def platform_of(url: str) -> str:
    host = (urlparse(url).hostname or '').lower()
    if host in {'myworkdayjobs.com','myworkdaysite.com'} or host.endswith(('.myworkdayjobs.com','.myworkdaysite.com')):
        return "workday"
    if host in {'icims.com','icims.eu'} or host.endswith(('.icims.com','.icims.eu')):
        return "icims"
    return "unknown"


# --- Workday ---------------------------------------------------------------------------------------------------

def _wd_site(url: str) -> str:
    """The tenant's career site root: https://adobe.wd5.myworkdayjobs.com/en-US/external_experienced."""
    u = urlparse(url)
    path = u.path.split("/job/")[0].rstrip("/")
    return f"{u.scheme}://{u.netloc}{path}"


def _wd_click(page: Page, automation_id: str) -> None:
    """Workday covers its submit buttons with a 'click_filter' layer; click that layer within the button's wrapper."""
    btn = page.locator(f'[data-automation-id="{automation_id}"]').first
    layer = btn.locator("xpath=..").locator('[data-automation-id="click_filter"]')
    (layer.first if layer.count() else btn).click()


def _shot(page: Page, what: str) -> None:
    """A screenshot shortly after a submit, for the portal notes and debugging (state/logs/portal-<host>-<what>.png)."""
    from jobagent.tools.browser import screenshot
    page.wait_for_timeout(3000)
    screenshot(page, f"/app/state/logs/portal-{urlparse(page.url).netloc}-{what}.png")


def _wd_signed_in(page: Page) -> bool:
    """No Sign In button, and the header shows the account (its email, Candidate Home or Settings)."""
    if page.locator('[data-automation-id="utilityButtonSignIn"]').filter(visible=True).count():
        return False
    bar = page.locator('[data-automation-id="utilityButtonBar"], header').first
    text = bar.inner_text() if bar.count() else ""
    return bool(re.search(r"(?i)@|candidate home|settings|sign out", text))


def _wd_open_email_form(page: Page) -> None:
    page.get_by_role("button", name=re.compile(r"^sign in$", re.I)).filter(visible=True).first.click()
    page.wait_for_timeout(2500)
    by_email = page.get_by_role("button", name=re.compile(r"sign in with email", re.I))
    if by_email.count():
        by_email.first.click()
        page.wait_for_timeout(2000)
    page.locator('[data-automation-id="email"]').first.wait_for(timeout=15000)


def _wd_error(page: Page) -> str:
    """Error text inside the sign-in / create-account dialog (the page's own live region says things like
    'Search for Jobs page is loaded', which is not an error)."""
    box = page.locator('[data-automation-id="signInContent"]')
    if not box.count():
        return ""
    errs = box.first.locator('[data-automation-id="errorMessage"], [data-automation-id*="Alert" i], [role="alert"], '
                             '[data-automation-id*="error" i]')
    return " ".join(t for e in errs.filter(visible=True).all() if (t := e.inner_text().strip()))[:300]


def _wd_sign_in(page: Page, email: str, password: str) -> str:
    """'' if signed in, else the page's error text."""
    _wd_open_email_form(page)
    page.locator('[data-automation-id="email"]').first.fill(email)
    page.locator('[data-automation-id="password"]').first.fill(password)
    try:
        _wd_click(page, "signInSubmitButton")
        _shot(page, "signin")
        for _ in range(20):
            page.wait_for_timeout(1000)
            if _wd_signed_in(page):
                return ""
            if err := _wd_error(page):
                return err
    except Exception as exc:
        # The credential action may already have reached the server. A generic
        # agent must not replay it just because readback or a screenshot failed.
        raise PortalError('Workday sign-in outcome is unconfirmed; no automatic replay was started') from exc
    return "no result after signing in"


def _wd_create(page: Page, email: str, password: str) -> str:
    """Submit Create Account; '' when accepted, else the error text."""
    _wd_open_email_form(page)
    page.locator('[data-automation-id="createAccountLink"]').first.click()
    page.locator('[data-automation-id="verifyPassword"]').first.wait_for(timeout=15000)
    page.locator('[data-automation-id="email"]').first.fill(email)
    page.locator('[data-automation-id="password"]').first.fill(password)
    page.locator('[data-automation-id="verifyPassword"]').first.fill(password)
    box = page.locator('[data-automation-id="createAccountCheckbox"]')  # some tenants ask to accept terms
    if box.count() and box.first.is_visible() and not box.first.is_checked():
        box.first.check()
    try:
        _wd_click(page, "createAccountSubmitButton")
        for _ in range(15):
            page.wait_for_timeout(1000)
            if _wd_signed_in(page):
                return ""
            dialog = page.locator('[data-automation-id="signInContent"]')
            text = dialog.first.inner_text() if dialog.count() else ""
            # accepted: Workday goes back to the sign-in choices (and mails a verification link) or says so
            if not dialog.count() or re.search(r"(?i)sign in with email|verif(y|ication).{0,60}(email|account)|"
                                               r"check your (e-?mail|inbox)", text):
                _shot(page, "create")
                return ""
            if err := _wd_error(page):
                return err
        _shot(page, "create")
    except Exception as exc:
        raise PortalError('Workday account creation is unconfirmed; no automatic registration replay was started') from exc
    return "no result after creating the account"


# --- the flow (platform-independent) --------------------------------------------------------------------------

ADAPTERS = {"workday": (_wd_site, _wd_sign_in, _wd_create, _wd_signed_in)}


def _confirm_email(page: Page, inbox, host: str, since: datetime, log, purpose: str, timeout_s: float = 300,
                   settle_s: float = 8) -> bool:
    """Use the portal's verification mail (a link opened in this browser, or a code typed into the page). The mail is the
    agent's, and trashed, only when the site is seen to ACCEPT it: affirmative evidence within `settle_s` seconds
    (tools/verification.outcome); an unchanged form, a pending request, a challenge or an error page is not acceptance."""
    from jobagent.tools import verification
    try:
        mail, v = inbox.wait_for_verification(f"https://{host}", since, kind="portal", timeout_s=timeout_s)
    except TimeoutError:
        log(f"portal {host}: no verification mail within 5 min")
        return False
    box = None
    if v.link:
        page.goto(v.link, wait_until="domcontentloaded")
        page.wait_for_timeout(4000)
    elif v.code:
        field = page.locator('input[autocomplete="one-time-code"], input[name*="code" i], input[id*="code" i]')
        if not field.count():
            log(f"portal {host}: got a code but found no field for it; the mail is left alone")
            return False
        box = field.first
        box.fill(v.code)
        page.keyboard.press("Enter")
        page.wait_for_timeout(1500)
    verdict = verification.outcome(page, (lambda: box.is_visible()) if box is not None else None, settle_s=settle_s)
    if verdict != "accepted":
        log(f"portal {host}: the site did not accept the code or link ({verdict}); the mail is left alone")
        return False
    inbox.mark_used(mail, f"{host} accepted it")             # only now is this mail the agent's
    cleanup = inbox.consume_and_trash(mail, purpose)
    log(f"portal {host}: email confirmed (the site accepted it); cleanup: {cleanup.status}"
        + ("" if cleanup.ok else f" ({cleanup.detail})"))
    return True


def portal_password(vault: Vault) -> str:
    """The password for every portal account: the vault's `portal_default` entry (the user's choice, so the agent
    always signs in on the first try), else a generated one."""
    return (vault.get("portal_default") or {}).get("password") or new_password()


NO_ACCOUNT = re.compile(r"(?i)no account|not (registered|found)|doesn.?t exist|does not exist|create an account|"
                        r"invalid (email|user)|wrong email|incorrect (email|user)|couldn.?t find")
EXISTS = re.compile(r"(?i)already (exists|in use|registered|have an account)|account with this email")


def _clear_site_cookies(page: Page, host: str) -> None:
    """Forget the site's session: cookies of its registrable domain and every subdomain (sign-in often lives on
    another subdomain, e.g. passport.amazon.jobs)."""
    base = db.registrable_domain(f"https://{host}")
    page.context.clear_cookies(domain=re.compile(rf"(^|\.){re.escape(base)}$"))


def candidate_values(email: str, password: str) -> dict:
    """What the general portal agent may type: the agent's email, the shared password, the user's name and phone."""
    from jobagent.tools import applicant
    name = applicant.name()
    return {"EMAIL": email, "PASSWORD": password, "FIRST_NAME": name["preferred_first"] or name["first"],
            "LEGAL_FIRST_NAME": name["first"], "LAST_NAME": name["last"],
            "ALT_PASSWORD": "",  # filled per portal by ensure_with_agent
            "PHONE": applicant.phone()}


def account_host(url: str, account_url: str | None = None) -> str:
    """Select the explicit shared endpoint or employer-scoped credential key."""
    host = (urlparse(url).hostname or '').lower()
    # The public Amazon.jobs frontend and its own passport service share one
    # candidate account. Keep it distinct from Amazon's retail/hourly accounts.
    if host in {'amazon.jobs','www.amazon.jobs','passport.amazon.jobs'}:
        return 'passport.amazon.jobs'
    account = urlparse(account_url or '')
    shared = host in ICIMS_IDENTITY_HOSTS or host.endswith(('.successfactors.com', '.successfactors.eu'))
    if shared and account.scheme == 'https' and account.hostname and account.hostname != host:
        return account.hostname.lower()
    return host


def fill_new_account_passwords(page, view, vault, email: str, account_url: str, log=print) -> bool:
    """Fill a declared new-password/confirmation pair in a combined profile form; never submit it.

    Credentials stay out of planning, records and prompts. Existing/current
    password fields and recovery forms are outside this narrowly scoped helper.
    """
    from jobagent.tools import forms, portal_agent
    fields = [f for f in view.fields if f.kind == 'password']
    if len(fields) != 2 or any(forms.has_value(f) for f in fields):
        return False
    labels = [re.sub(r'\s+', ' ', f.label).strip(' *:').lower() for f in fields]
    if any(re.search(r'\b(?:current|old|existing)\b', label) for label in labels):
        return False
    confirm = [i for i, label in enumerate(labels) if re.search(r'(?:re[- ]?(?:enter|type)|confirm|repeat).{0,25}password', label)
               or re.fullmatch(r'(?:new )?password\s*\((?:re[- ]?(?:enter|type)|confirm|repeat)\)', label)]
    if len(confirm) != 1 or not re.fullmatch(r'(?:(?:choose|create|set|enter) (?:a |your )?)?(?:new )?password', labels[1-confirm[0]]):
        return False
    if portal_agent.recovery_refusal('register', ' '.join(view.headings), page.url):
        return False
    host = account_host(page.url, account_url)
    if urlparse(account_url).scheme != 'https' or not host:
        return False
    key = f'portal:{host}'
    creds = vault.get(key) or {}
    if creds.get('account'):
        return False  # a new-password pair on an existing account could change its password
    password = creds.get('password') or portal_password(vault)
    if not creds:
        vault.set(key, email=email, password=password, platform=platform_of(page.url), verified=False,
                  attempted=datetime.now(UTC).isoformat())
    # Save before filling, and revalidate each actual control's type. This does
    # not mark the account created: only the portal can confirm registration.
    for field in fields:
        control = forms.locate(view, field)
        if control.get_attribute('type') != 'password' or not control.is_visible() or control.is_disabled():
            return False
    for field in fields:
        forms.locate(view, field).fill(password)
    if not all(forms.locate(view, field).evaluate('(element, expected) => element.value === expected', password)
               for field in fields):
        raise PortalError('The registration fields did not retain the saved credential; application stopped without submitting')
    log('portal: filled the new-account password and confirmation from the vault; no account/application action clicked')
    return True


def observe_account(page, vault, email: str, account_url: str, log=print) -> bool:
    """Record an employer-hosted iCIMS account from immutable authenticated identity.

    Only an exact employer origin, matching vault identity, server-owned email
    control and account navigation qualify. Guest input, a name, a generic 2xx,
    another iCIMS tenant and a sign-out link alone do not establish an account.
    """
    try:
        expected=urlparse(account_url);current=urlparse(page.url)
        if (expected.scheme!='https' or current.scheme!='https' or not expected.hostname
                or expected.hostname!=current.hostname or expected.port not in (None,443)
                or current.port not in (None,443) or expected.username or expected.password
                or current.username or current.password):return False
        host=expected.hostname.lower()
        # Shared identity services and path/query-tenanted providers need their
        # own tenant proof; do not generalize an iCIMS employer-host observation.
        if platform_of(account_url)!='icims' or host in ICIMS_IDENTITY_HOSTS:return False
        key=f'portal:{host}';old=vault.get(key) or {}
        if old.get('account') or not old.get('password') or str(old.get('email','')).casefold()!=email.casefold():return False
        seen=False
        for frame in page.frames:
            origin=urlparse(frame.url)
            if (origin.scheme,origin.hostname,origin.port)!=(current.scheme,current.hostname,current.port):continue
            seen=bool(frame.evaluate(r'''email=>{
                const visible=e=>!!e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden'&&
                    getComputedStyle(e).display!=='none'&&getComputedStyle(e).opacity!=='0'&&!e.closest('[hidden],[aria-hidden="true"]');
                const shown=s=>[...document.querySelectorAll(s)].filter(visible);
                if(document.querySelector('input[type=password]'))return false;
                const identity=shown('input[type=email],input[name*=email i],input[id*=email i]').some(e=>
                    e.type!=='hidden'&&(e.readOnly||e.disabled)&&e.value.trim().toLowerCase()===email.toLowerCase());
                const heading=shown('h1,h2,h3,[role=heading]').some(e=>
                    /^(?:(?:my|candidate|applicant)\s+(?:profile|questions)|profile\s+information|personal\s+information|contact(?:\s+information|\s+details)?)$/i.test(e.innerText.trim()));
                const actions=shown('a,button,[role=button]');
                const signout=actions.some(e=>/^(?:sign|log)\s*out$/i.test(e.innerText.trim()));
                const nav=shown('a[href]').filter(e=>{try{return new URL(e.href,location.href).origin===location.origin}catch{return false}});
                const profile=nav.some(e=>/^(?:(?:my|candidate|applicant)\s+)?profile$/i.test(e.innerText.trim())&&/profile|my-?account/i.test(new URL(e.href).pathname));
                const applications=nav.some(e=>/^(?:(?:my|job)\s+)?applications$|^dashboard$|^candidate home$/i.test(e.innerText.trim())&&/applications|dashboard|candidate/i.test(new URL(e.href).pathname));
                return identity&&heading&&signout&&profile&&applications;
            }''',email))
            if seen:break
        if not seen:return False
        vault.set(key,**{**old,'account':True,'account_evidence':{
            'kind':'readonly_authenticated_profile','host':host,'path':current.path,
            'at':datetime.now(UTC).isoformat()}})
        log(f'portal {host}: observed the saved identity on an authenticated page; password verification unchanged')
        return True
    except Exception as exc:
        log(f'portal: account observation unavailable ({type(exc).__name__}); account metadata unchanged')
        return False


def ensure_with_agent(page: Page, url: str, vault: Vault, inbox, hitl: Hitl, email: str, log=print,
                      fresh: bool = False, already_open: bool = False, register_only: bool = False,
                      account_url: str | None = None) -> PortalLogin:
    """Any portal without an adapter: the general agent (tools/portal_agent.py) signs in or registers."""
    from jobagent.tools import portal_agent
    if already_open and not fresh and page.url != url:
        raise PortalError("The open sign-in page no longer matches the requested portal URL")
    auth_host = urlparse(url).netloc.lower()
    # iCIMS authenticates through one universal host, but the accounts and their
    # passwords/rejection limits belong to the employer tenant, not every tenant.
    host = account_host(url, account_url)
    key = f"portal:{host}"
    res = PortalLogin(host, platform_of(account_url or url))
    mem = PortalMemory(portal_key(url))
    db.record_agent_domain(inbox.conn, f"https://{auth_host}", "portal")
    creds = vault.get(key) or {}
    if not creds and host == 'passport.amazon.jobs':
        for legacy in ('portal:www.amazon.jobs', 'portal:amazon.jobs'):
            if previous := vault.get(legacy):
                creds = previous
                vault.set(key, **previous)
                break  # preserve a legacy account before preparing any new credential
    email = creds.get("email") or email
    password = creds.get("password") or portal_password(vault)
    if not creds:
        vault.set(key, email=email, password=password, platform=res.platform,
                  attempted=datetime.now(UTC).isoformat(), verified=False)  # saved before anything is submitted
    if fresh:
        _clear_site_cookies(page, auth_host)
    if already_open and not fresh:
        challenge.guard(page)              # preserve POST-backed login state and the browser's current form
    else:
        challenge.goto(page, url, hitl, log=log)
    # A portal that rejects the shared password as weak/common gets its own strong one, saved before it's typed
    alt = (vault.get(key) or {}).get("alt_password") or new_password()
    vault.set(key, **{**(vault.get(key) or {}), "alt_password": alt})
    values = {**candidate_values(email, password), "ALT_PASSWORD": alt}
    out = portal_agent.run(page, url, values, inbox, hitl, host, log=log, notes=mem.data.get("notes", []),
                           goal="register" if register_only else "sign_in")
    # The agent records each observed credential rejection at its actual
    # submission. A challenge, missing email or navigation failure is not an
    # additional wrong-password attempt.
    if out.get("alt_password_used"):
        old = vault.get(key) or {}
        vault.set(key, **{**old, "password": alt, "note": "this portal rejected the shared password; its own "
                                                        "password is stored here"})
        log(f"portal {host}: rejected the shared password; its own strong password is saved in the vault")
    res.created = bool(out["registered"] and out["state"] == "signed_in")
    res.verified_mail = out["verified_mail"]
    res.signed_in = out["state"] in ("signed_in", "no_account_needed")
    if out["state"] == "application_open":       # judged again against the posting that was asked for, not only the sign-in address
        from jobagent.tools import application_handoff
        res.application_ready, why = application_handoff.open_application(page, url, account_url)
        res.application_proof = why[:200] if res.application_ready else ""
        if not res.application_ready:
            log(f"portal {host}: the open application could not be bound to the requested posting ({why})")
    res.notes = out["steps"][-8:]
    if out["state"] == "no_account_needed":
        res.notes.append("no account needed: the posting's form takes applications directly")
    at_application = out["state"] == "application_open"
    if not at_application:             # an open application says nothing about the account: its recorded state stays as it was
        old = vault.get(key) or {}
        vault.set(key, **{**old, "account": old.get("account") or (res.signed_in and out["state"] == "signed_in"),
                          "verified": res.signed_in, "no_account": out["state"] == "no_account_needed",
                          **({"created": datetime.now(UTC).isoformat()} if res.created else {})})
    mem.note(f"{out['state']}: " + " > ".join(s[:40] for s in out["steps"][-6:]))
    if not at_application:
        mem.record_visit(url, res.signed_in, platform=res.platform)
    log(f"portal {host}: state={out['state']} signed in={res.signed_in} registered={res.created} "
        f"verified_mail={res.verified_mail}")
    return res


def _authentication_admission(fn):
    """Serialize same-mailbox authentication while allowing independent form filling."""
    @wraps(fn)
    def wrapped(page, url, vault, inbox, hitl, email, *args, **kwargs):
        """Invoke authentication under this managed candidate's mailbox lease.

        Args:
            page: Current portal page.
            url: Requested portal address.
            vault: Shared credential store.
            inbox: Candidate inbox used for verification.
            hitl: Human challenge handler.
            email: Account identity whose authentication is serialized.
            *args: Remaining original authentication arguments.
            **kwargs: Original authentication options.
        """
        from contextlib import nullcontext
        from jobagent.config import get_settings
        from jobagent.execution.admission import account_refusal, resource_refusal
        from jobagent.execution.context import current
        scope = current()
        name = 'authentication:' + hashlib.sha256(str(email or '').strip().casefold().encode()).hexdigest()
        # A sign-in that an unresolved managed application never finished keeps this lock: nobody else signs in with the
        # account until it is reconciled. Refused at once here rather than after waiting for the lock.
        root = scope.state_root if scope else get_settings().state_dir
        if why := resource_refusal(root, name):
            raise PortalError(why)
        # signing in, registering and resetting all change the account: none of them while an application holds it
        if why := account_refusal(root, url, account_host(url, kwargs.get('account_url')), account_host):
            raise PortalError(why)
        resource = scope.resource(name) if scope else nullcontext()
        with resource:
            return fn(page, url, vault, inbox, hitl, email, *args, **kwargs)
    return wrapped


@_authentication_admission
def ensure_account(page: Page, url: str, vault: Vault, inbox, hitl: Hitl, email: str, log=print,
                   fresh: bool = False, already_open: bool = False, register_only: bool = False,
                   account_url: str | None = None) -> PortalLogin:
    """Signed in to the portal of `url` with the agent's account: sign in first (stored or shared password); register
    only when the portal has no account for the email; never a password reset. Workday has its own adapter; every
    other portal goes to the general agent."""
    from jobagent.tools.portal_routes import shared_credential_refusal
    if why := shared_credential_refusal(url) or shared_credential_refusal(getattr(page, 'url', '')):
        raise PortalError(why)
    platform = platform_of(url)
    if register_only or platform not in ADAPTERS:
        return ensure_with_agent(page, url, vault, inbox, hitl, email, log=log, fresh=fresh, already_open=already_open,
                                 register_only=register_only, account_url=account_url)
    try:
        return _ensure_with_adapter(page, url, vault, inbox, hitl, email, log=log, fresh=fresh)
    except (PortalError, challenge.Blocked):
        # A human-verification stop or desktop handoff is a workflow decision,
        # never permission for a second agent to navigate and retry the site.
        raise
    except Exception as e:  # the adapter's elements weren't there (a redesigned page): the general agent takes over
        log(f"portal {urlparse(url).netloc}: {platform} adapter failed ({type(e).__name__}: {str(e)[:100]}); "
            "handing over to the general agent")
        return ensure_with_agent(page, url, vault, inbox, hitl, email, log=log, fresh=False, account_url=account_url)


@_authentication_admission
def reset_once(page: Page, url: str, vault: Vault, inbox, hitl: Hitl, email: str, log=print,
               *, already_open: bool = False, account_url: str | None = None) -> PortalLogin:
    """User-approved, one time: reset the existing account's unknown password to the shared one (or the portal's own
    strong one if it refuses that), then sign in. Recorded in the vault so it is never repeated."""
    from jobagent.tools import portal_agent
    host = account_host(url, account_url)
    key = f"portal:{host}"
    res = PortalLogin(host, platform_of(url))
    db.record_agent_domain(inbox.conn, f"https://{host}", "portal")
    db.record_agent_domain(inbox.conn, "https://login.icims.com", "portal") if res.platform == "icims" else None
    old = vault.get(key) or {}
    if old.get("reset_done"):
        raise PortalError(f"{host}: the one approved reset was already done ({old['reset_done']})")
    password = portal_password(vault)
    alt = old.get("alt_password") or new_password()
    vault.set(key, **{**old, "email": email, "reset_candidate_password": password, "alt_password": alt, "platform": res.platform,
                      "reset_started": datetime.now(UTC).isoformat()})  # saved before anything is submitted
    if already_open:
        challenge.guard(page)
    else:
        challenge.goto(page, url, hitl, log=log)
    values = {**candidate_values(email, password), "ALT_PASSWORD": alt}
    out = portal_agent.run(page, url, values, inbox, hitl, host, log=log, goal="reset_password")
    res.signed_in = out["state"] == "signed_in"
    res.reset, res.verified_mail = res.signed_in, out["verified_mail"]
    res.notes = out.get('steps', [])[-8:]
    final = alt if out.get("alt_password_used") else password
    if res.signed_in:
        vault.set(key, **{**(vault.get(key) or {}), "password": final, "account": True, "verified": True,
                          "reset_unconfirmed": None, "reset_candidate_password": None,
                          "reset_done": datetime.now(UTC).isoformat(),
                          **({"note": "this portal refused the shared password; its own password is stored here"}
                             if out.get("alt_password_used") else {})})
    else:
        vault.set(key, reset_unconfirmed=datetime.now(UTC).isoformat(), reset_candidate_password=final)
    log(f"portal {host}: reset {out['state']}; signed in={res.signed_in}")
    return res


def sign_out(page: Page, url: str, vault: Vault, inbox, hitl: Hitl, email: str, log=print) -> bool:
    """Sign the agent out of the portal of `url`; True once the site no longer shows the account."""
    from jobagent.tools import portal_agent
    host = urlparse(url).netloc.lower()
    challenge.goto(page, url, hitl, log=log)
    page.wait_for_timeout(5000)  # many portals draw their header (with the account) after the page loads
    values = candidate_values(email, "")
    if not portal_agent.signed_in_evidence(page, values):
        log(f"portal {host}: already signed out")
        return True
    challenge.goto(page, url, hitl, log=log)  # back from the profile page the check may have opened
    out = portal_agent.run(page, url, values, inbox, hitl, host, log=log, goal="sign_out")
    log(f"portal {host}: sign-out {out['state']}")
    return out["state"] == "signed_out"


def _ensure_with_adapter(page: Page, url: str, vault: Vault, inbox, hitl: Hitl, email: str, log=print,
                         fresh: bool = False) -> PortalLogin:
    from jobagent.tools import portal_agent
    platform = platform_of(url)
    site, sign_in, create, signed_in = ADAPTERS[platform]
    host = urlparse(url).netloc.lower()
    key = f"portal:{host}"
    res = PortalLogin(host, platform)
    if why := portal_agent.recent_lockout(host) or portal_agent.too_many_recent_rejections(host):
        raise PortalError(why)
    mem = PortalMemory(portal_key(url))
    db.record_agent_domain(inbox.conn, f"https://{host}", "portal")  # its mail is the agent's from now on

    def visit():
        challenge.goto(page, site(url), hitl, log=log)
        page.wait_for_timeout(3000)
        if (c := challenge.detect(page)) is not None:
            challenge.wait_for_user(page, c, hitl, log=log)

    def save(password: str, **extra):
        old = vault.get(key) or {}
        vault.set(key, **{**old, "email": email, "password": password, "platform": platform, **extra})

    def attempt_sign_in():
        """Share the generic agent's credential rejection budget across runs."""
        if why := portal_agent.recent_lockout(host) or portal_agent.too_many_recent_rejections(host):
            raise PortalError(why)
        error = sign_in(page, email, password)
        if error and portal_agent.REJECTED.search(error):
            portal_agent.record_rejection(host)
        if error and portal_agent.TOO_MANY.search(error):
            portal_agent.record_lockout(host)
            raise PortalError(f'{host}: the portal reports a lockout; no further sign-in or registration attempted')
        return error

    creds = vault.get(key) or {}
    email = creds.get('email') or email
    if fresh:  # test a real sign-in: forget this portal's session first
        _clear_site_cookies(page, host)
    visit()
    if signed_in(page):
        res.signed_in = True
        res.notes.append("session still signed in")
    password = creds.get("password") or portal_password(vault)
    err = ""
    if not res.signed_in:  # 1. sign in (an account made for another posting at this employer is reused)
        err = attempt_sign_in()
        if not err:
            res.signed_in = True
            save(password, verified=True, account=True)
        elif creds.get("attempted") or creds.get("account"):
            # registered earlier but the email isn't confirmed yet (Workday then says "wrong email or password or
            # your account might be locked"): use that verification mail before ever registering again
            stamp = creds.get('created') or creds.get('attempted')
            try:
                since = datetime.fromisoformat(stamp) if stamp else None
            except (TypeError, ValueError):
                since = None
            # A verified existing account cannot be repaired by consuming old
            # activation mail, and legacy vault entries may have no timestamp.
            if (since is not None and not creds.get('verified') and
                    _confirm_email(page, inbox, host, since, log, "portal_verify", timeout_s=90)):
                res.verified_mail = True
                for _ in range(2):  # Workday can take a moment after activation
                    visit()
                    if signed_in(page) or not attempt_sign_in():
                        res.signed_in = True
                        break
                    page.wait_for_timeout(10000)
            # a used verification mail proves the account exists: never register again
            save(password, verified=res.signed_in,
                 account=bool(creds.get('account') or res.verified_mail or res.signed_in))
            creds = vault.get(key) or {}
    if not res.signed_in and not creds.get("account"):  # 2. register (only if no account is known to exist)
        if creds.get('attempted'):
            raise PortalError(f'{host}: a previous registration is unconfirmed; no duplicate account request was sent')
        if why := portal_agent.recent_lockout(host) or portal_agent.too_many_recent_rejections(host):
            raise PortalError(why)
        since = datetime.now(UTC)
        save(password, attempted=since.isoformat(), verified=False)  # saved before submitting
        log(f"portal {host}: no account yet (sign-in said: {err or 'nothing'}); registering {email}")
        visit()
        cerr = create(page, email, password)
        if cerr and EXISTS.search(cerr):
            res.notes.append("an account already existed with another password")
            raise PortalError(f"{host}: an account for {email} exists with a different password; reset it once "
                              "(or set it to the shared password) and run again")
        if cerr:
            raise PortalError(f"account creation failed: {cerr}")
        res.created = True
        save(password, account=True, created=since.isoformat())
        if not signed_in(page):
            if _confirm_email(page, inbox, host, since, log, "portal_verify"):
                res.verified_mail = True
            visit()
            serr = attempt_sign_in()
            res.signed_in = not serr
            if serr:
                res.notes.append(f"sign-in after creation: {serr}")
        else:
            res.signed_in = True
        save(password, verified=res.signed_in)
    if not res.signed_in:
        raise PortalError(f"{host}: could not sign in ({err or 'unknown'})")
    mem.note(f"{platform} account for {email}: signed in")
    mem.record_visit(url, res.signed_in, platform=platform)
    log(f"portal {host}: signed in={res.signed_in} created={res.created} verified_mail={res.verified_mail}")
    return res
