"""Is an actual job application open for a candidate who needs no account? A deterministic, conservative predicate.

The account agent may be told ``no_account_needed`` by a model. That claim ends the account step as a success, so it is checked against the
page instead of being believed: this module answers "is a guest application form really open here?". It never navigates, clicks, types,
asks a model, uses credentials or reads mail. It makes one fresh ``forms.read_page`` (whose own ``data-jf`` markers are the only DOM
writes) and two read-only ``evaluate`` calls per frame that holds candidate fields (form ownership, and the shared sign-in/code-form guard).
Ownership is the HTML form owner (a ``form="id"`` attribute beats the visual ancestor; a control naming a missing or different form is never
attributed to the form it merely sits inside). A visible password or one-time-code field, or a prompt for a code, in a frame that holds the
candidate fields refuses the page (``portal_receipts.account_form_refusal``; postal or country code fields are not one-time codes).

The question is ownership, not presence. A careers home with an Apply link beside a newsletter box, a search field and a resume-matching
upload does not "have" an application; a profile or talent-network sign-up with a resume slot is not a guest application either. So the
rule needs ONE form container (nearest ``<form>`` or ``[role=form]``, one frame) that owns the candidate's name and email fields AND an
application anchor (a document slot, or a button naming the application), and that is not a utility, search, sign-up or profile form.
A verification (CAPTCHA) frame on the page is NOT evidence either way: a real account-free application can keep one, the caller's challenge
controller owns it, and this module never reads or touches a provider frame. Anything it cannot establish (fields outside a ``<form>``,
inside a shadow root, an unreadable frame, an unreliable read) is refused:
a wrong "yes" ends the account step as a success, a wrong "no" only makes the caller look at the page again.
"""
from __future__ import annotations

import re

from jobagent.tools import challenge, portal_receipts
from jobagent.tools.form_scope import FORM_OWNER_JS

_NAME = re.compile(r"(?i)\b(?:first|last|given|family|full|legal|sur)[\s_-]*name\b|\bsurname\b|^\s*(?:your\s+)?name\s*[*:]?\s*$")
_EMAIL = re.compile(r"(?i)\be-?mail\b")
_DOC = re.compile(r"(?i)resume|r[eé]sum[eé]|\bcv\b|curriculum|cover[\s-]*letter|document|attach|upload|\bfile\b")
_NOT_DOC = re.compile(r"(?i)photo|avatar|logo|picture|image|headshot|banner")
_APPLY_ACTION = re.compile(r"(?i)\bapplication\b|\bapply\b")
# A form that is for something else (its own headings, buttons, legend and attributes; never the labels of its fields).
_UTILITY = re.compile(
    r"(?i)subscribe|newsletter|sign[\s-]*up|register|create\s+(?:an?\s+|your\s+)?(?:account|profile)|talent\s+(?:network|community|pool)|"
    r"join\s+(?:our|the|us)|job\s+alerts?|stay\s+(?:in\s+touch|updated|connected)|notify\s+me|contact\s+us|get\s+in\s+touch|"
    r"request\s+a\s+(?:demo|call)|\b(?:my|edit|candidate)\s+profile\b|profile\s+information|account\s+settings|"
    r"\b(?:resume|cv)\b.{0,60}\b(?:match|score|check|assessment)\b|"
    r"\b(?:match|score|check|assess)\b.{0,60}\b(?:resume|cv)\b")
# A page headed as an account, profile or talent-network page is not a guest application, whatever else it holds.
_AUTH_HEADING = re.compile(r"(?i)^\s*(?:(?:log|sign)[\s-]*in\b|create\s+(?:an?\s+|your\s+)?(?:account|profile)|sign[\s-]*up\b|register\b|"
                           r"(?:my|edit|candidate)\s+profile\b|profile\s+information|account\s+settings|join\s+(?:our|the)\s+talent\b|talent\s+(?:network|community|pool)\b)")

_OWNERS = r"""(items) => {
  const formOwner = (__FORM_OWNER__);
  const nativeElements = Object.getOwnPropertyDescriptor(HTMLFormElement.prototype, 'elements').get;
  const shown = (e) => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const text = (e) => ((e.innerText || e.value || e.getAttribute('aria-label') || '') + '').replace(/\s+/g, ' ').trim().slice(0, 80);
  // The HTML form owner (a form="id" attribute beats the visual ancestor, DOM-clobbered form properties are ignored). A control whose form
  // attribute names a missing or different form is NOT attributed to the form it merely sits inside. role=form is used only for controls
  // with no form attribute and no real <form> around them.
  const ownerOf = (el) => {
    if (!el) return null;
    const declared = el.getAttribute ? el.getAttribute('form') : null;
    let form = null;
    try { form = formOwner(el); } catch (e) { form = null; }
    if (declared !== null) return form && form.id === declared ? form : null;
    return form || el.closest('[role=form]');
  };
  const keys = new Map(), fields = [];
  for (const [id, role] of items) {
    const form = ownerOf(document.querySelector('[data-jf="' + id + '"]'));
    if (!form) { fields.push({id, role, form: -1}); continue; }
    if (!keys.has(form)) keys.set(form, keys.size);
    fields.push({id, role, form: keys.get(form)});
  }
  const BUTTONS = 'button,[role=button],input[type=submit],input[type=button]';
  const forms = [...keys.entries()].map(([f, k]) => {
    let owned = [];
    try { owned = [...nativeElements.call(f)]; } catch (e) { owned = []; }          // includes controls associated from outside by form="id"
    const inside = [...f.querySelectorAll(BUTTONS)].filter(e => ownerOf(e) === f || (f.tagName !== 'FORM' && !e.hasAttribute('form')));
    return {
      form: k,
      password: owned.concat([...f.querySelectorAll('input')]).some(e => e.type === 'password' && ownerOf(e) === f) || !!(f.tagName !== 'FORM' && f.querySelector('input[type=password]')),
      search: f.matches('[role=search]') || !!f.closest('[role=search]') || !!f.querySelector('input[type=search],[role=search]'),
      actions: [...new Set(owned.filter(e => e.matches(BUTTONS)).concat(inside))].filter(shown).map(text).filter(Boolean).slice(0, 40),
      links: [...f.querySelectorAll('a[href]')].filter(shown).map(text).filter(Boolean).slice(0, 20),
      marks: [...f.querySelectorAll('h1,h2,h3,h4,h5,h6,legend,[role=heading]')].filter(shown).map(text).concat(
        [f.getAttribute('aria-label'), f.id, f.className, f.getAttribute('name'), f.getAttribute('action')].filter(x => typeof x === 'string' && x)),
    };
  });
  return {fields, forms};
}""".replace('__FORM_OWNER__', FORM_OWNER_JS)


def _role(field) -> str:
    """What a reader field is to the application question: its name, email or document slot (else '')."""
    label = (field.label or "").strip()
    if field.kind == "file":
        return "doc" if (_DOC.search(label) or not label) and not _NOT_DOC.search(label) else ""
    if field.kind == "email" or (field.kind in ("text", "") and _EMAIL.search(label)):
        return "email"
    if field.kind in ("text", "") and _NAME.search(label):
        return "name"
    return ""


def _decide(facts: dict, require_document: bool = False) -> tuple[bool, str]:
    """The rule on plain facts. ``facts``: page {complete, password, form_refusal, auth_heading} and forms [{names, emails, docs, password,
    search, actions, links, marks}] (one entry per form container that owns at least one candidate or document field)."""
    page = facts.get("page") or {}
    if not page.get("complete"):
        return False, "the page could not be read completely"
    if page.get("password"):
        return False, "a password field is visible: this is an account screen"
    if page.get("form_refusal"):
        return False, page["form_refusal"]                      # a sign-in or code-entry form in a frame that holds the candidate fields
    if page.get("auth_heading"):
        return False, "the page is headed as a sign-in, account, profile or talent-network page"
    owners = [f for f in facts.get("forms") or [] if f.get("names") and f.get("emails")]
    if not owners:
        return False, "no single form holds both the candidate's name and email fields"
    reasons = []
    for form in owners:
        if form.get("password"):
            reasons.append("the form that holds the candidate fields asks for a password")
            continue
        if form.get("search"):
            reasons.append("the form that holds the candidate fields is a search form")
            continue
        texts = list(form.get("marks") or []) + list(form.get("actions") or []) + list(form.get("links") or [])
        if any(_UTILITY.search(t) for t in texts):
            reasons.append("the form that holds the candidate fields is a sign-up, newsletter, contact or profile form")
            continue
        applies = any(_APPLY_ACTION.search(a) for a in form.get("actions") or [])
        if require_document and not form.get("docs"):
            reasons.append("the form that holds the candidate fields owns no resume or document slot")
            continue
        if not (form.get("docs") or applies):
            reasons.append("the form that holds the candidate fields has no resume slot and no application button")
            continue
        return True, "one form holds the candidate's name and email with an application anchor"
    return False, reasons[0]


def application_evidence(page, require_document: bool = False) -> tuple[bool, str]:
    """(open, reason): is a guest application form open on ``page``? Any failure to establish it is a refusal. With
    ``require_document`` the owning form must hold a document slot itself: an application-sounding button is not enough."""
    try:
        from jobagent.tools import forms
        view = forms.read_page(page)
        wanted: dict[int, list] = {}
        for field in view.fields:
            if role := _role(field):
                wanted.setdefault(field.frame, []).append((field.id, role))
        found, form_refusal = [], ""
        for key, items in wanted.items():
            frame = view.frames.get(key)
            if frame is None or (frame is not page.main_frame and not challenge._frame_active(frame)):
                continue
            found.append((key, frame.evaluate(_OWNERS, items)))
            form_refusal = form_refusal or portal_receipts.account_form_refusal(frame.evaluate(portal_receipts._LOOK))
        forms_facts = []
        for key, snap in found:
            roles = {}
            for owned in snap["fields"]:
                if owned["form"] >= 0:
                    roles.setdefault(owned["form"], []).append(owned["role"])
            for detail in snap["forms"]:
                mine = roles.get(detail["form"], [])
                forms_facts.append({"names": mine.count("name"), "emails": mine.count("email"), "docs": mine.count("doc"),
                                    "password": detail["password"], "search": detail["search"], "actions": detail["actions"],
                                    "links": detail["links"], "marks": detail["marks"]})
        facts = {"page": {"complete": bool(view.coverage.complete), "password": any(f.kind == "password" for f in view.fields), "form_refusal": form_refusal,
                          "auth_heading": any(_AUTH_HEADING.search(h or "") for h in view.headings)},
                 "forms": forms_facts}
        return _decide(facts, require_document)
    except Exception as exc:
        return False, f"the page could not be inspected ({type(exc).__name__})"


def is_open_application(page) -> bool:
    """True only when a guest application form is demonstrably open (see the module docstring); False means 'look again'."""
    return application_evidence(page)[0]
