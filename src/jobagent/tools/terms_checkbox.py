"""Complete a terms dialog opened by an explicitly requested checkbox check.

This executes an existing checked intent; it does not grant consent, handle a
pre-existing dialog or advance an application. Only light-DOM dialogs are supported; unknown
shapes, nested web components and discoverable shadow roots stay blocked.
"""
import re
from dataclasses import dataclass

from playwright.sync_api import Error as PlaywrightError


_DIALOGS = "dialog[open], [role=dialog], [role=alertdialog], [aria-modal=true]"
_SHOWN = "e=>e.isConnected && !!e.getClientRects().length && getComputedStyle(e).visibility!=='hidden' && getComputedStyle(e).display!=='none'"
_LABEL = re.compile(r'^i (?:have read and )?agree (?:with|to) (?:the )?terms and conditions[ .*!]*$', re.I)


class TermsError(RuntimeError):
    """An explicit terms check could not be completed without further action. ``code`` names the unmet condition (no page text)."""

    def __init__(self, message, code=''):
        super().__init__(message + (f' [{code}]' if code else ''))
        self.code = code


# What may still be rendering in a dialog that has only just appeared. Everything else is a refusal the moment it is seen.
_NOT_YET = ('title_missing', 'agree_missing')
BUDGET_STEPS, STEP_MS = 20, 100                   # one budget of about two seconds for the dialog to appear and finish rendering


@dataclass(frozen=True)
class Intent:
    """The owning document URL captured before an explicitly requested terms checkbox check."""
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


_WATCH = r"""(e,args)=>{
  const shown=SHOWN;
  if(!e.isConnected || e.ownerDocument.URL!==args.url)return 'changed';
  if([...e.ownerDocument.querySelectorAll(args.dialogs)].some(shown))return 'dialog';
  return e.checked?'checked':'waiting';
}""".replace('SHOWN', _SHOWN)

_ONLY = r"""(e,args)=>{
  const shown=SHOWN;
  const found=[...e.ownerDocument.querySelectorAll(args.dialogs)].filter(shown);
  return found.length===1?found[0]:null;
}""".replace('SHOWN', _SHOWN)

# Judge the one dialog that was first seen. Unsafe shapes are decided before anything that could still be loading.
_JUDGE = r"""(e,args)=>{
  const shown=SHOWN, clean=t=>(t||'').replace(/\s+/g,' ').trim();
  const no=code=>({code,button:null});
  if(!e.isConnected || e.ownerDocument.URL!==args.url)return no('changed');
  const dialogs=[...e.ownerDocument.querySelectorAll(args.dialogs)].filter(shown);
  const d=args.pinned;
  if(!d.isConnected || !dialogs.includes(d))return no('dialog_replaced');
  if(dialogs.length!==1)return no('several_dialogs');
  if([d,...d.querySelectorAll('*')].some(n=>n.shadowRoot || window.__jobagentRoot?.(n)))return no('shadow_root');
  if([...d.querySelectorAll('*')].some(n=>n.localName.includes('-')))return no('custom_element');
  if(d.querySelector('input,select,textarea,iframe,[contenteditable=true]'))return no('control_present');
  if(/captcha|verify you are human|human verification|not a robot/i.test(d.textContent))return no('human_verification');
  const buttons=[...d.querySelectorAll('button')].filter(shown).filter(b=>/^agree$/i.test(clean(b.innerText)));
  if(buttons.length>1)return no('several_agree');
  const b=buttons[0];
  if(b && (b.disabled || b.getAttribute('aria-disabled')==='true'))return no('agree_disabled');
  // A default-type button outside any form (Oracle) sends no form.
  if(b && b.form && b.type!=='button')return no('agree_in_form');
  const title=clean(d.getAttribute('aria-label') ||
    (d.getAttribute('aria-labelledby')||'').split(/\s+/).map(id=>e.ownerDocument.getElementById(id)?.textContent||'').join(' ') ||
    d.querySelector('h1,h2,h3,[role=heading]')?.textContent);
  if(!title)return no('title_missing');
  if(!/^terms and conditions$/i.test(title))return no('other_title');
  if(!b)return no('agree_missing');
  return {code:'ready',button:b};
}""".replace('SHOWN', _SHOWN)

_DONE = r"""(e,args)=>{
  const shown=SHOWN;
  return e.isConnected && e.ownerDocument.URL===args.url && e.checked &&
    ![...e.ownerDocument.querySelectorAll(args.dialogs)].some(shown);
}""".replace('SHOWN', _SHOWN)

_PAUSE = "(e,ms) => new Promise(resolve => setTimeout(resolve, ms))"


def _unsupported(code):
    return TermsError('Terms checkbox opened an unsupported dialog; acceptance left untouched', code)


def _judge(control, args, dialog):
    """(code, the Agree button when ready) for the originally seen dialog, from one fresh and complete query."""
    found = control.evaluate_handle(_JUDGE, {**args, 'pinned': dialog})
    code_handle = found.get_property('code')
    try:
        code = code_handle.json_value()
        button = found.get_property('button') if code == 'ready' else None
        return code, button.as_element() if button is not None else None
    finally:
        code_handle.dispose()
        found.dispose()


def finish(control, intent):
    """Accept only the new matching, control-free dialog, then verify the box.

    The first dialog seen is held; its title and Agree button get what is left of one short budget to finish rendering. It is never
    exchanged for another, and every unsafe shape refuses at once. Return False if checking completed directly. Raise on an
    unexpected overlay or a failed checked readback; never retry the background checkbox through it.
    """
    if intent is None:
        return False
    args = {'url': intent.url, 'dialogs': _DIALOGS}
    dialog = held = None
    owned_control = hasattr(control, 'element_handle')
    caller_control = control
    buttons = []
    try:
        control = control.element_handle(timeout=2000) if owned_control else control
        steps = 0
        # The label click can return during the dialog's opening animation.
        while True:
            state = control.evaluate(_WATCH, args)
            if state != 'waiting' or steps >= BUDGET_STEPS:
                break
            steps += 1
            control.evaluate(_PAUSE, STEP_MS)
        if state == 'checked':
            return False
        if state != 'dialog':
            raise TermsError('Terms checkbox did not retain the requested checked state', 'changed' if state == 'changed' else 'no_dialog')
        held = control.evaluate_handle(_ONLY, args)
        dialog = held.as_element()
        if dialog is None:
            raise _unsupported('several_dialogs')
        while True:
            code, button = _judge(control, args, dialog)
            if button is not None:
                buttons.append(button)
            if code not in _NOT_YET or steps >= BUDGET_STEPS:
                break
            steps += 1
            control.evaluate(_PAUSE, STEP_MS)
        if code != 'ready':
            raise _unsupported(code)
        code, fresh = _judge(control, args, dialog)               # once more, in full, immediately before the click
        if fresh is not None:
            buttons.append(fresh)
        if code != 'ready' or not control.evaluate('(e,pair) => pair[0] === pair[1]', [button, fresh]):
            raise _unsupported(code if code != 'ready' else 'agree_replaced')
        fresh.click(timeout=3000)
        for _ in range(BUDGET_STEPS):
            if control.evaluate(_DONE, args):
                return True
            control.evaluate(_PAUSE, STEP_MS)
        raise TermsError('Terms acceptance did not close its dialog and check the original control', 'not_completed')
    except PlaywrightError as exc:
        raise TermsError('Terms acceptance could not be completed on the original page', type(exc).__name__) from exc
    finally:
        for button in buttons:
            button.dispose()
        if held is not None:
            held.dispose()
        if owned_control and control is not None and control is not caller_control:
            control.dispose()
