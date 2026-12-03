"""Did Next move the application to a new step? (F16)

A wizard step can keep the same heading and the same address while its fields change, and a page can change its heading
while the same step is still showing. So progress is judged from several signals together, never from headings alone:

1. the ADDRESS (path, query and fragment) - a wizard that routes each step changes it;
2. the active STEP marker the page itself exposes (`aria-current`, the selected tab, a progress bar, "Step 2 of 4");
3. the FIELD SCHEMA - which questions are on the page. A new step replaces most of them; a conditional question that
   appears (or disappears) inside the same step leaves most of them in place;
4. the buttons - only to tell a review page (no questions, Submit) from a page still loading.

Headings are not evidence of movement by themselves: a changed heading over identical fields and buttons is the same step.
"""

import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit

from jobagent.tools import forms

# the share of the questions that were on the page before and are gone now above which the wizard has moved to a new step
GONE_SHARE = 0.5

ICIMS_STEP_JS = r"""() => {
  const nodes=[...document.querySelectorAll('li[id^="Step_"]')];
  const steps=nodes.map(e=>{
    const text=e.innerText.replace(/\s+/g,' ').trim();
    const m=text.match(/^Step\s+(\d+)\s+of\s+(\d+)\.\s*(.+?)\s*\(/i);
    return m?{current:Number(m[1]),total:Number(m[2]),label:m[3].trim(),
      active:e.classList.contains('iCIMS_Steps_Current')}:null;
  });
  if(!steps.length||steps.some(s=>!s)||steps.filter(s=>s.active).length!==1)return null;
  const total=steps[0].total;
  if(total<1||total>20||steps.length!==total||steps.some(s=>s.total!==total)||
     new Set(steps.map(s=>s.current)).size!==total||steps.some(s=>s.current<1||s.current>total))return null;
  const current=steps.find(s=>s.active),last=steps.find(s=>s.current===total);
  return {...current,final_label:last.label,
    profile_continuation:/^candidate profile$/i.test(current.label)&&steps.some(s=>
      s.current>current.current&&/^(?:(?:candidate|job specific|application) questions|eeo)$/i.test(s.label)),
    early_questions:/^(?:candidate questions|eeo)$/i.test(current.label)&&steps.some(s=>
      s.current>current.current&&/^job specific questions$/i.test(s.label)),
    final_confirmation:/^(?:confirm|review)(?: your| my| the)? application$/i.test(last.label)};
}"""


ICIMS_SAVE_JS = '(button)=>{const step=('+ICIMS_STEP_JS+r''')();
  if(!step||step.current>=step.total)return false;
  const caption=(button.innerText||button.value||'').trim();
  if(!step.final_confirmation&&!(step.profile_continuation&&
    /^(?:update|submit) profile$/i.test(caption))&&!(step.early_questions&&
    /^submit(?: answers| questions)?$/i.test(caption)))return false;
  const form=button.form;
  if(!form||(form.getAttribute('method')||'get').toLowerCase()!=='post'||button.hasAttribute('formaction')||
     button.hasAttribute('formtarget')||button.hasAttribute('formmethod')||
     !['','_self'].includes(form.getAttribute('target')||''))return false;
  const action=new URL(form.getAttribute('action')||location.href,document.baseURI),here=new URL(location.href);
  return action.protocol==='https:'&&action.origin===here.origin&&
    action.pathname===here.pathname&&/^\/jobs\/\d+(?:\/|$)/.test(here.pathname);
}'''


# tracker nodes that did not parse: iCIMS's own class tells them from another site's elements that merely share the id prefix
ICIMS_TRACKER_NODES_JS = r"""() => {
  const nodes=[...document.querySelectorAll('li[id^="Step_"]')];
  return {nodes:nodes.length,marked:nodes.some(e=>/(^|\s)iCIMS_Steps_/.test(e.getAttribute('class')||''))};
}"""


@dataclass(frozen=True)
class IcimsTracker:
    """Three different answers, which a bare None would merge: no tracker (both fields empty: a login or email page, or
    another portal), one consistent tracker (`step`), or an iCIMS tracker that cannot be trusted (`problem`)."""
    step: dict | None = None
    problem: str = ''


def icims_tracker(page) -> IcimsTracker:
    """Inspect every job document of the page, including embedded forms.

    A failed inspection counts only for a frame known to be iCIMS: an iCIMS host, its `in_iframe=1` form address, or an
    origin whose tracker this page has already shown. Another portal's `/jobs/<id>` frame stays without a tracker."""
    found,problems=[],[]
    seen=getattr(page,'_jobagent_icims_origins',None)
    seen=set(seen) if isinstance(seen,set) else set()
    for frame in getattr(page,'frames',()):
        try:
            url=urlsplit(frame.url)
            if not re.match(r'^/jobs/\d+(?:/|$)',url.path):continue
        except Exception:continue
        detached=getattr(frame,'is_detached',lambda:False)
        if detached():continue                      # a navigation removed this iframe: it is no longer part of the page
        host=bool(re.search(r'(?:^|\.)icims\.(?:com|eu)$',url.hostname or '',re.I))
        origin=f'{url.scheme}://{url.netloc}'.lower()
        known=host or origin in seen or ('in_iframe','1') in parse_qsl(url.query)
        step,nodes,failed=None,None,False
        try:step=frame.evaluate(ICIMS_STEP_JS)
        except Exception:failed=True
        if step:
            found.append(step);seen.add(origin)
            continue
        try:nodes=frame.evaluate(ICIMS_TRACKER_NODES_JS)
        except Exception:failed=True
        if detached():continue
        if nodes and (nodes.get('marked') or ((host or origin in seen) and nodes.get('nodes'))):
            problems.append('its step list is inconsistent');seen.add(origin)
        elif failed and known:
            problems.append('an iCIMS job frame could not be inspected')
    if seen:
        try:page._jobagent_icims_origins=seen
        except Exception:pass
    if len(found)>1:problems.append('more than one frame shows a step list')
    if problems:return IcimsTracker(problem='; '.join(dict.fromkeys(problems)))
    return IcimsTracker(step=found[0] if found else None)


def icims_step(page):
    """The one consistent iCIMS step, else None. None does not say the page is safe to advance: see `icims_tracker`."""
    return icims_tracker(page).step


def icims_holds_advance(tracker: IcimsTracker) -> bool:
    """True when no control on this page may be clicked to move on.

    That is: an untrusted tracker; the last numbered step (Continue can finalize it as well as Submit); and job specific
    questions in a flow without a proven later questionnaire or Confirm/Review Application, where nothing shows that Next
    or Continue is any less final than Submit. Remaining disclosure or portal forms are not that proof."""
    if tracker.problem:return True
    step=tracker.step
    if not step:return False
    if step['current']>=step['total']:return True
    questions = re.fullmatch(r'(?:candidate|application|job[ -]specific) questions', step['label'], re.I)
    return bool(questions) and not (step.get('final_confirmation') or step.get('early_questions'))


def icims_declined_outcome(page, view) -> tuple[str, str] | None:
    """What a page is after `forms.advance` clicked nothing: ('blocked', reason), ('review', ''), or None when iCIMS
    evidence does not decide it and the caller's ordinary rules apply."""
    tracker=icims_tracker(page)
    if tracker.problem:
        return 'blocked',f'iCIMS step tracker cannot be trusted ({tracker.problem}); not the final application review'
    step=tracker.step
    if not step:return None
    if step['current']<step['total']:
        return 'blocked',(f"Nonterminal wizard step {step['current']}/{step['total']} "
                          f"({step['label']}) has no verified continuation; not the final application review")
    if any(forms.NEXT.search(b) or forms.SUBMIT.search(b) for b in view.buttons):return 'review',''
    return None


def _pending_icims_profile_save(page):
    """Observe a disabled, owned profile POST; never click or infer completion."""
    step=icims_step(page)
    if not step or not step.get('profile_continuation'):return False
    script=r'''() => [...document.querySelectorAll('button,input[type=submit]')].some(button => {
      const r=button.getBoundingClientRect();
      return button.matches(':disabled')&&r.width>0&&r.height>0&&
        /^(?:update|submit) profile$/i.test((button.innerText||button.value||'').trim())&&
        ('''+ICIMS_SAVE_JS+''')(button);
    })'''
    for frame in getattr(page,'frames',()):
        try:
            if re.match(r'^/jobs/\d+(?:/|$)',urlsplit(frame.url).path) and frame.evaluate(script):return True
        except Exception:continue
    return False


def advance_icims_intermediate(page, view):
    """Save an explicitly nonterminal iCIMS step; never click the final confirmation action.

    Generic Submit requires a later Confirm/Review Application or job-specific
    questionnaire. A narrowly named profile save can precede candidate questions or EEO.
    Disclosure forms alone do not prove that Submit is an intermediate save.
    The control must post to this same job document, without overrides.
    """
    from jobagent.tools import challenge
    challenge.guard(page)
    for text in view.buttons:
        if not re.fullmatch(r'(?:update profile|submit profile|submit(?: answers| questions)?)',text.strip(),re.I):continue
        for button in forms._visible_buttons(view,text):
            try:
                safe=button.evaluate(ICIMS_SAVE_JS)
                if safe:
                    forms._press(page,button)
                    return text
            except challenge.Blocked:raise
            except Exception:continue
    return None

STEP_JS = """() => {
  const out = [], t = (e) => ((e.innerText || e.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ')).slice(0, 60);
  for (const e of document.querySelectorAll('[aria-current]:not([aria-current=false])')) {
    if (['step', 'page', 'true', 'location'].includes(e.getAttribute('aria-current'))) out.push('current:' + t(e));
  }
  for (const e of document.querySelectorAll('[role=tab][aria-selected=true]')) out.push('tab:' + t(e));
  for (const e of document.querySelectorAll('[role=progressbar]')) {
    out.push('progress:' + [e.getAttribute('aria-valuenow'), e.getAttribute('aria-valuemax'), e.getAttribute('aria-valuetext')].join('/'));
  }
  for (const e of document.querySelectorAll('[data-automation-id=progressBarActiveStep], [data-active-step]')) out.push('active:' + t(e));
  const m = (document.body ? document.body.innerText : '').slice(0, 6000).match(/\\b(?:step|page)\\s+(\\d+)\\s*(?:of|\\/)\\s*(\\d+)/i);
  if (m) out.push('count:' + m[1] + '/' + m[2]);
  return out;
}"""


@dataclass(frozen=True)
class PageState:
    url: str
    step: tuple
    fields: frozenset
    buttons: frozenset
    headings: tuple


def url_key(url: str) -> str:
    """The address as a wizard would route it: host, path (no trailing slash), sorted query, fragment."""
    p = urlsplit(url or "")
    return f"{p.netloc.lower()}{p.path.rstrip('/')}?{urlencode(sorted(parse_qsl(p.query, keep_blank_values=True)))}#{p.fragment}"


def field_key(f) -> tuple:
    """A question's identity on a page: what it asks and what kind of answer it takes (not its position or current value)."""
    label = re.sub(r"[\s*:]+", " ", (f.label or "").lower()).strip()
    return (f.kind, label, (f.section or "").lower().strip())


def step_marker(page) -> tuple:
    markers=[]
    try:
        markers.extend(page.evaluate(STEP_JS))
    except Exception:          # a page in the middle of navigation: no marker this time
        pass
    if stage:=icims_step(page):
        markers.append(f"icims:{stage['current']}/{stage['total']}:{stage['label']}")
    return tuple(sorted(markers))


def state_of(page, view) -> PageState:
    return PageState(url_key(page.url), step_marker(page), frozenset(field_key(f) for f in view.fields),
                     frozenset(b.lower().strip() for b in view.buttons),
                     tuple(h for h in view.headings if not re.search(r"(?i)^errors? found|^\d+ errors?|^error", h)))


def judge(before: PageState, after: PageState) -> tuple[str, str]:
    """("advanced" | "same" | "loading", why). 'loading': the page has no questions and no buttons yet - ask again."""
    if after.url != before.url:
        return "advanced", "the address changed"
    if after.step != before.step and (after.step or before.step):
        return "advanced", "the page's step marker changed"
    if before.fields and not after.fields:
        return ("advanced", "the questions are gone and a button remains (review)") if after.buttons else ("loading", "no questions or buttons yet")
    if not before.fields and after.fields:
        return "advanced", "questions appeared"
    if before.fields:
        gone = len(before.fields - after.fields) / len(before.fields)
        if gone >= GONE_SHARE:
            return "advanced", f"{gone:.0%} of the earlier questions were replaced"
        if after.fields != before.fields:
            return "same", "questions were added or removed inside the same step"
        return "same", "the same questions are still showing"
    if after.buttons != before.buttons:                      # neither side has questions (a review or confirmation page)
        return "advanced", "the buttons changed"
    return "same", "nothing changed"


def wait_for_progress(page, before: PageState, *, attempts: int = 10, wait_ms: int = 3000, settle_ms: int = 1500):
    """After clicking Next: wait for the next step to load (Workday shows a placeholder first). Returns
    (verdict, view, state, why); `verdict` is "advanced" or "same" (the site refused, or answered with an error banner)."""
    from jobagent.tools import challenge
    view, state, verdict, why = None, before, "same", "nothing changed"
    pending_waits=0
    for attempt in range(attempts+10 if attempts>0 else 0):
        page.wait_for_timeout(wait_ms)
        # A verification opened by Next must use the existing human handler
        # before the ordinary transition polling budget can expire.
        challenge.guard(page)
        view = forms.read_page(page)
        state = state_of(page, view)
        verdict, why = judge(before, state)
        if view.errors or (verdict == "advanced" and (view.fields or any(forms.NEXT.search(b) or forms.SUBMIT.search(b) for b in view.buttons))):
            break
        if attempt+1>=attempts:
            if pending_waits>=10 or not _pending_icims_profile_save(page):break
            pending_waits+=1  # bounded server/verification wait; never dispatch the save again
    page.wait_for_timeout(settle_ms)
    view = forms.read_page(page)
    state = state_of(page, view)
    verdict, why = judge(before, state)
    if verdict == "loading":
        verdict = "same"
    return verdict, view, state, why
