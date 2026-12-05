"""A verification code split over one labelled box per digit ("Enter verification code digit 1 of six.", Oracle).

The whole code never goes into one box, and it is distributed only over one complete, unambiguous group. Errors are fixed sentences or
exception type names: a code never reaches a message, a log or the history.
"""
import re
import secrets

_WORDS = ("one", "two", "three", "four", "five", "six", "seven", "eight")
# Shared by Python (labels of a form view) and the page script below: keep it valid in both.
DIGIT_LABEL = (r"\s*enter (?:the )?(?:verification|security|one[- ]time) code digit (\d) of (" + "|".join(_WORDS) + r"|\d)[\s.*:]*")
_DIGIT_LABEL = re.compile("(?i)" + DIGIT_LABEL)


def digit_box(label: str) -> tuple[int, int] | None:
    """(position, total) of one box of a split code, or None for any other label."""
    found = _DIGIT_LABEL.fullmatch(label or "")
    if not found:
        return None
    position, total = int(found[1]), found[2].casefold()
    count = int(total) if total.isdigit() else _WORDS.index(total) + 1
    return (position, count) if 4 <= count <= 8 and 1 <= position <= count else None


def complete_group(labels: list[str]) -> bool:
    """Are these labels, in this order, exactly the boxes 1..N of one N-digit code?"""
    parsed = [digit_box(x) for x in labels]
    return all(parsed) and [p for p, _ in parsed] == list(range(1, len(parsed) + 1)) and {n for _, n in parsed} == {len(parsed)}


_SCAN = r"""(target, args) => {
  const shape = new RegExp('^(?:' + args.pattern + ')$', 'i');
  const doc = target ? target.ownerDocument : document;
  const shown = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 2 && r.height > 2 && s.display !== 'none' && s.visibility !== 'hidden' && s.opacity !== '0'; };
  const label = e => e.getAttribute('aria-label') || [...(e.labels || [])].map(l => l.textContent).join(' ').trim();
  const boxes = [...doc.querySelectorAll('input')].filter(e => shown(e) && shape.test(label(e)));
  let group = false;
  if (boxes.length && (!target || boxes.includes(target)) &&
      boxes.every(e => !e.disabled && !e.readOnly && ['', 'text', 'tel', 'number'].includes((e.getAttribute('type') || '').toLowerCase()))) {
    let owner = boxes[0].parentElement;
    while (owner && !boxes.every(e => owner.contains(e))) owner = owner.parentElement;
    group = !!owner && ![...owner.querySelectorAll('input, select, textarea, [contenteditable=true]')]
      .some(e => !boxes.includes(e) && shown(e));
  }
  if (group) boxes.forEach((e, i) => e.setAttribute('data-jf-code-box', args.token + '-' + i));
  return {count: boxes.length, group, labels: boxes.map(label), values: group ? boxes.map(e => e.value) : []};
}"""


# The code screen's own action: searched outwards from the boxes, in their document only. Never "Continue", "Next" or "Submit".
_ACTION = r"""(token) => {
  const boxes = [...document.querySelectorAll('[data-jf-code-box^="' + token + '-"]')];
  if (!boxes.length) return null;
  const shown = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 2 && r.height > 2 && s.display !== 'none' && s.visibility !== 'hidden' && s.opacity !== '0'; };
  const own = /^\s*(?:verify(?: (?:the )?(?:code|e-?mail))?|confirm)\s*$/i;
  const name = e => (e.getAttribute('aria-label') || e.innerText || e.value || '').trim();
  let owner = boxes[0].parentElement;
  while (owner && !boxes.every(e => owner.contains(e))) owner = owner.parentElement;
  for (; owner; owner = owner.parentElement) {
    const found = [...owner.querySelectorAll('button, input[type=submit], input[type=button], [role=button]')]
      .filter(e => shown(e) && !e.disabled && e.getAttribute('aria-disabled') !== 'true' && own.test(name(e)));
    if (found.length) return found.length === 1 ? found[0] : null;
  }
  return null;
}"""


class CodeFillError(RuntimeError):
    """The code could not be entered into its own boxes; nothing more is pressed."""


def _scan(frame, token: str, target=None) -> dict:
    args = {"pattern": DIGIT_LABEL, "token": token}
    if target is not None:
        return target.evaluate(_SCAN, args)
    return frame.evaluate("args => (" + _SCAN + ")(null, args)", args)


def _owned(state: dict) -> bool:
    return bool(state["group"]) and complete_group(state["labels"])


def is_digit_box(target) -> bool:
    """Return whether the element has a recognized single-digit code-box label.

    Args:
        target: Browser element whose own label is inspected.

    Returns:
        False if the label does not match or the element cannot be inspected.
    """
    try:
        return digit_box(target.evaluate("e => e.getAttribute('aria-label') || [...(e.labels || [])].map(l => l.textContent).join(' ').trim()")) is not None
    except Exception:
        return False


def group_present(frame) -> bool:
    """Is a labelled code box still shown? Raises when that cannot be determined (never evidence that it is gone)."""
    return _scan(frame, "presence")["count"] > 0


def verify_action(frame):
    """A handle on the one Verify / Confirm control of the code screen, only while its complete group is shown. A handle belongs to
    that document: if the page moves on, clicking it fails instead of pressing something on the next page."""
    token = secrets.token_hex(6)
    if not _owned(_scan(frame, token)):
        return None
    return frame.evaluate_handle(_ACTION, token).as_element()


def fill(frame, target, code: str, before_last=None) -> str:
    """Enter `code` one character per box of the group `target` belongs to. Returns "filled" (every box read back) or "left" (the
    boxes disappeared right after the last character: the page submitted itself, so nothing else should be pressed)."""
    token = secrets.token_hex(6)
    try:
        state = _scan(frame, token, target)
        if not _owned(state):
            raise CodeFillError("the code boxes are not one complete, unambiguous group; nothing was typed")
        count = len(state["labels"])
        if len(code) != count or not code.isalnum():
            raise CodeFillError("the emailed code does not fit the number of boxes; nothing was typed")
        for index, character in enumerate(code):
            if index:
                state = _scan(frame, token)                      # a re-render can replace the boxes between two characters
                if not _owned(state) or len(state["labels"]) != count:
                    raise CodeFillError("the code boxes changed while the code was being entered")
            if index == count - 1:
                if state["values"][:index] != list(code[:index]):
                    raise CodeFillError("the code boxes did not keep what was entered")
                if before_last:
                    before_last()
            frame.locator(f'[data-jf-code-box="{token}-{index}"]').fill(character, timeout=5000)
        frame.page.wait_for_timeout(300)
        state = _scan(frame, token)
        if not state["count"]:
            return "left"
        if not _owned(state) or state["values"] != list(code):
            raise CodeFillError("the code boxes did not keep what was entered")
        return "filled"
    except CodeFillError:
        raise
    except Exception as exc:                                     # a Playwright message quotes the typed value
        raise CodeFillError(f"code entry failed ({type(exc).__name__})") from None
