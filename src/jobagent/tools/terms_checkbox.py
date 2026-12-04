"""Complete a terms dialog opened by an explicitly requested checkbox check.

This executes an existing checked intent; it does not grant consent, handle a
pre-existing dialog or advance an application. Only light-DOM dialogs are supported; unknown
shapes, nested web components and discoverable shadow roots stay blocked.
"""
import re
from dataclasses import dataclass


_DIALOGS = "dialog[open], [role=dialog], [role=alertdialog], [aria-modal=true]"
_SHOWN = "e=>e.isConnected && !!e.getClientRects().length && getComputedStyle(e).visibility!=='hidden' && getComputedStyle(e).display!=='none'"
_LABEL = re.compile(r'^i (?:have read and )?agree (?:with|to) (?:the )?terms and conditions[ .*!]*$', re.I)


class TermsError(RuntimeError):
    """An explicit terms check could not be completed without further action."""


@dataclass(frozen=True)
class Intent:
    url: str


def begin(control, label: str, checked: bool):
    """Record that no dialog preceded this exact positive native check."""
    if not checked or not _LABEL.fullmatch(' '.join(label.split())):
        return None
    okay = control.evaluate(r"""(e,args)=>{
      const shown=SHOWN;
      return e.matches('input[type=checkbox]') && !e.checked &&
        ![...e.ownerDocument.querySelectorAll(args)].some(shown);
    }""".replace('SHOWN', _SHOWN), _DIALOGS)
    return Intent(control.evaluate('e=>e.ownerDocument.URL')) if okay else None


def finish(control, intent):
    """Accept only the new matching, control-free dialog, then verify the box.

    Return False if checking completed directly. Raise on an unexpected overlay
    or a failed checked readback; never retry the background checkbox through it.
    """
    if intent is None:
        return False
    # The label click can return during the dialog's opening animation.
    for _ in range(20):
        state = control.evaluate(r"""(e,args)=>{
          const shown=SHOWN;
          if(!e.isConnected || e.ownerDocument.URL!==args.url)return 'changed';
          if([...e.ownerDocument.querySelectorAll(args.dialogs)].some(shown))return 'dialog';
          return e.checked?'checked':'waiting';
        }""".replace('SHOWN', _SHOWN), {'url':intent.url, 'dialogs':_DIALOGS})
        if state != 'waiting':
            break
        control.evaluate("() => new Promise(resolve => setTimeout(resolve, 100))")
    if state == 'checked':
        return False
    if state != 'dialog':
        raise TermsError('Terms checkbox did not retain the requested checked state')
    handle = control.evaluate_handle(r"""(e,args)=>{
      const shown=SHOWN, clean=t=>(t||'').replace(/\s+/g,' ').trim();
      if(!e.isConnected || e.ownerDocument.URL!==args.url)return null;
      const dialogs=[...e.ownerDocument.querySelectorAll(args.dialogs)].filter(shown);
      if(dialogs.length!==1)return null;
      const d=dialogs[0];
      const title=clean(d.getAttribute('aria-label') ||
        (d.getAttribute('aria-labelledby')||'').split(/\s+/).map(id=>e.ownerDocument.getElementById(id)?.textContent||'').join(' ') ||
        d.querySelector('h1,h2,h3,[role=heading]')?.textContent);
      if(!/^terms and conditions$/i.test(title))return null;
      if([d,...d.querySelectorAll('*')].some(n=>n.shadowRoot || window.__jobagentRoot?.(n)) ||
         [...d.querySelectorAll('*')].some(n=>n.localName.includes('-')) ||
         d.querySelector('input,select,textarea,iframe,[contenteditable=true]') ||
         /captcha|verify you are human|human verification|not a robot/i.test(d.textContent))return null;
      const buttons=[...d.querySelectorAll('button')].filter(shown).filter(b=>/^agree$/i.test(clean(b.innerText)));
      if(buttons.length!==1)return null;
      const b=buttons[0];
      // A default-type button outside any form (Oracle) sends no form.
      if(b.disabled || b.getAttribute('aria-disabled')==='true' || b.form && b.type!=='button')return null;
      return b;
    }""".replace('SHOWN', _SHOWN), {'url':intent.url, 'dialogs':_DIALOGS})
    button = handle.as_element()
    try:
        if button is None:
            raise TermsError('Terms checkbox opened an unsupported dialog; acceptance left untouched')
        button.click(timeout=3000)
        for _ in range(20):
            if control.evaluate(r"""(e,args)=>{
              const shown=SHOWN;
              return e.isConnected && e.ownerDocument.URL===args.url && e.checked &&
                ![...e.ownerDocument.querySelectorAll(args.dialogs)].some(shown);
            }""".replace('SHOWN', _SHOWN), {'url':intent.url, 'dialogs':_DIALOGS}):
                return True
            control.evaluate("() => new Promise(resolve => setTimeout(resolve, 100))")
        raise TermsError('Terms acceptance did not close its dialog and check the original control')
    finally:
        handle.dispose()
