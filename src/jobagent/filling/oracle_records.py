"""Oracle's saved Education / Experience / Skills entries are not read or verified yet: say so instead of passing them.

A temporary guard (stage A). It reads only; it never presses Add, Edit, Delete, Save, Next or Submit, takes nothing from a card as a
fact, and grants nothing. The recognised engine is Oracle's own declared upload component on an application route of one posting, not
an employer's hostname. A bounded, sanitised sample of each blocked section is returned for capturing the editor lifecycle.
"""
from jobagent.tools import application_handoff
from jobagent.tools.form_scope import CONCEALED_CONTROL_JS

_INSPECT = r"""() => {
  const specs = {'RESUME-UPLOAD-BUTTON':'model:resumeUploadButtonViewModel',
                 'COVER-LETTER-UPLOAD-BUTTON':'model:coverLetterUploadButtonViewModel'};
  const component = [...document.querySelectorAll('resume-upload-button,cover-letter-upload-button')].some(h =>
    specs[h.tagName] === (h.getAttribute('params') || '').replace(/\s+/g, ''));
  if (!component) return null;
  const concealed = (__CONCEALED__);
  const shown = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.opacity !== '0' && !concealed(e); };
  const words = e => (e.getAttribute('aria-label') || e.textContent || '').replace(/\s+/g, ' ').trim();
  const add = /^\+?\s*add\s+(?:another\s+)?(education|experience|skills?|licen[cs]es?(?:\s+(?:and|or)\s+certificat\w+)?)$/i;
  const controls = [...document.querySelectorAll('button,[role=button],a')];
  const adds = controls.filter(e => !e.matches('button.save-btn') && add.test(words(e)) &&
    (shown(e) || !!e.closest('apply-flow-block') && shown(e.closest('apply-flow-block'))));
  const sample = node => {
    const copy = node.cloneNode(true);
    copy.querySelectorAll('script,style,svg,noscript').forEach(x => x.remove());
    for (const x of [copy, ...copy.querySelectorAll('*')]) {
      if (x.matches('input,textarea,option')) { x.removeAttribute('value'); if (x.matches('textarea')) x.textContent = ''; }
      for (const name of ['href', 'src', 'action', 'formaction', 'data-url'])
        if (x.hasAttribute(name)) x.setAttribute(name, x.getAttribute(name).split(/[?#]/)[0].slice(0, 120));
    }
    return copy.outerHTML.replace(/<!--[\s\S]*?-->/g, '').replace(/\s+/g, ' ').slice(0, 6000);
  };
  return adds.map(button => {
    const kind = add.exec(words(button))[1].toLowerCase();
    const entity = kind.startsWith('educ') ? 'Education' : kind.startsWith('exper') ? 'Experience' : kind.startsWith('skill') ? 'Skills' : 'Licenses';
    let section = button.parentElement;                     // the widest wrapper that holds no other section's Add control
    while (section && section.parentElement && !section.parentElement.matches('form,body,html') &&
           !adds.some(other => other !== button && section.parentElement.contains(other))) section = section.parentElement;
    const entries = [...section.querySelectorAll('button,[role=button]')].filter(e => e !== button && shown(e) &&
      /^(?:delete|edit|remove)\b/i.test(words(e)) && !e.closest('resume-upload-button,cover-letter-upload-button,attachment-upload-button')).length;
    const ancestors = [];
    for (let a = section, n = 0; a && n < 7; a = a.parentElement, n++)
      ancestors.push({tag: a.tagName.toLowerCase(), class: String(a.getAttribute('class') || '').slice(0, 100), role: a.getAttribute('role'),
                      label: (a.getAttribute('aria-label') || '').slice(0, 80), bind: (a.getAttribute('data-bind') || '').slice(0, 160),
                      params: (a.getAttribute('params') || '').slice(0, 160)});
    return {entity, entries, ancestors, html: sample(section)};
  });
}""".replace('__CONCEALED__', CONCEALED_CONTROL_JS)


def _message(entity: str) -> str:
    return f"saved {entity} entries on this page cannot be verified yet; review them in the browser (nothing was changed)"


def unverified_sections(view) -> list[dict]:
    """Visible record sections of an Oracle application page that nothing here can verify. An optional Licenses section counts only
    when it holds entries; Education, Experience and Skills count whenever their Add control is shown."""
    found = []
    for frame in view.frames.values():
        url = getattr(frame, "url", "")
        if not application_handoff.same_application(url, url):             # an application route of one posting
            continue
        try:
            sections = frame.evaluate(_INSPECT)
        except Exception as exc:
            found.append({"entity": "record", "reason": _message("record"), "error": type(exc).__name__})
            continue
        for section in sections or []:
            if section["entity"] == "Licenses" and not section["entries"]:
                continue
            from .oracle_flow import verified
            if verified(frame, section["entity"]):
                continue
            receipt = getattr(frame, '_jobagent_oracle_collections', None)
            if rejection := getattr(receipt, 'last_rejection', None):
                section['verification_invalidated'] = rejection
            found.append({**section, "reason": _message(section["entity"])})
    return found


def blockers(view) -> list[str]:
    """Return distinct reasons that visible Oracle record sections remain unverified.

    Args:
        view: Form-reader view containing the application's browser frames.

    Returns:
        Human-readable blockers, including live receipt invalidation reasons.
    """
    return list(dict.fromkeys(s["reason"] + (" (" + s['verification_invalidated'] + ")" if s.get('verification_invalidated') else "")
                             for s in unverified_sections(view)))
