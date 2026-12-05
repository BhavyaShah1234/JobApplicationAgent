"""What an answer asks of ONE checkbox. Shared by the writer and the readback so they cannot disagree.

An answer the box cannot be shown to mean is never turned into "leave it empty": an unchecked box is a statement only when the
answer says so. A refusal to disclose is not a "No": the box may stay blank, recorded as declined, never as an answer about the
trait. Pure logic: no page access. Who may supply an answer (authority) is decided elsewhere.
"""
import re
from dataclasses import dataclass

TICK, CLEAR, DECLINED, UNRESOLVED = "tick", "clear", "declined", "unresolved"
AFFIRMATIVE = frozenset({"checked", "yes", "true", "agree", "i agree", "accept"})
NEGATIVE = frozenset({"", "unchecked", "no", "false"})


@dataclass(frozen=True)
class Box:
    """One checkbox as read: its own caption, the group it belongs to (same frame and same form / question; the caller's key) and
    whether it is required."""
    caption: str
    group: tuple = ()
    required: bool = False
    ident: str = ""
    trio: tuple = ()      # a wrapper of exactly three checkboxes: not a question boundary; only the exact CC-305 captions use it


@dataclass(frozen=True)
class Intent:
    """A requested checkbox action and its reason, distinct from a disclosure answer."""
    action: str            # TICK, CLEAR, DECLINED (leave blank by choice) or UNRESOLVED (ask; touch nothing)
    reason: str

    @property
    def checked(self) -> bool | None:
        """The box state this intent asks for; None when nothing may be done."""
        return None if self.action == UNRESOLVED else self.action == TICK

    def matches(self, checked: bool) -> bool:
        """Does the page show what was intended? Never true for an unresolved answer."""
        return self.action != UNRESOLVED and checked is self.checked


def _norm(text) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s+.]", " ", str(text or "").lower())).strip(" .")


def _refusal(text) -> bool:
    from jobagent.tools.forms import is_disclosure_refusal
    return bool(str(text or "").strip()) and is_disclosure_refusal(str(text))


def interpret(answer, box: Box, group=()) -> Intent:
    """`group`: the checkboxes read together with `box` (it may include `box` itself). Only those with the very same non-empty
    group key count as its siblings; boxes of another frame, form or question never explain an answer."""
    if answer is None:
        return Intent(UNRESOLVED, "no answer was given")          # a skipped question is never an instruction to clear
    said, own = _norm(answer), _norm(box.caption)
    siblings, skipped_self = [], False
    for other in group:
        if not skipped_self and (other is box or (box.ident and other.ident == box.ident)):
            skipped_self = True
            continue
        if box.group and other.group == box.group:
            siblings.append(other)
    captions = [_norm(s.caption) for s in siblings]

    if own and said == own:
        if own in captions:
            return Intent(UNRESOLVED, "two boxes of this group carry the same caption")
        return Intent(TICK, "the answer is this box's own caption")
    # the answer is exactly one sibling's caption: that box is the selection, this one stays empty. Before the generic words, or
    # "Yes" in a Yes / No pair would tick the "No" box too
    named = captions.count(said) if said else 0
    if named == 1:
        return Intent(CLEAR, "the answer is another box of this group")
    if named:
        return Intent(UNRESOLVED, "several boxes of this group carry the answer's caption")
    if said in AFFIRMATIVE:
        return Intent(TICK, "an affirmative answer")
    if said in NEGATIVE:
        return Intent(CLEAR, "an explicit negative or empty answer")
    if _refusal(answer):
        refusing = [s for s in siblings if _refusal(s.caption)]
        if _refusal(box.caption):
            if refusing:
                return Intent(UNRESOLVED, "several boxes of this group decline to answer")
            return Intent(TICK, "this box is the group's way to decline")
        if len(refusing) == 1:
            return Intent(CLEAR, "another box of this group is the way to decline")
        if refusing:
            return Intent(UNRESOLVED, "several boxes of this group decline to answer")
        if box.required:
            return Intent(UNRESOLVED, "a required box cannot express a refusal to disclose")
        return Intent(DECLINED, "optional disclosure left blank by choice")
    return Intent(UNRESOLVED, "the answer does not say whether this box should be ticked")
