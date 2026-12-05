"""Create ONE sourced education record in an empty or internally checked Oracle Education section. Off every default path.

Pressing the portal's Add already changes the application (its draft is saved on a timer), so everything is settled first: all source
and record-bound facts, an empty declared section, and a durable intent file written BEFORE the one Add. An existing intent file
refuses another Add whatever happened to the first: it prevents duplicates and is never permission to fill some later blank card.
The new editor must be the recognised one, alone and empty apart from the two yes/no defaults; it is typed with the writer's own entry
step and finished with the writer's own Save, validation and reopen step. It never presses Cancel, Delete, Next or the application's
Submit. The separate append_checked entry point first verifies and closes every existing, uniquely attributed study within the same
held transaction; only then can one missing study be added beside those retained cards. Both entry points report what they saw and
grant nothing: validation is not storage, and persistence is never established here.
"""
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from jobagent.filling import oracle_record_controller as C
from jobagent.filling import oracle_record_writer as W
from jobagent.tools import challenge, oracle_backend

ADD_BIND = ("enable: canAddProfileItem, attr: { id: addButtonId, 'data-qa': qaAttributeAdd, 'data-profile-item-invalid': "
            "$component.isNidBlock || $component.isCitizenshipBlock ? !$component.isValid() : !isRequiredValidation() || "
            "customJsValidation?.showMessage?.()}, click: addProfileItem")

_ADD_NODE = r"""blockId => {
  const blocks = [...Document.prototype.querySelectorAll.call(document, 'apply-flow-block')]
    .filter(b => Element.prototype.getAttribute.call(b, 'id') === blockId);
  if (blocks.length !== 1) return null;
  const found = Element.prototype.querySelectorAll.call(blocks[0],
    'div.standard-apply-flow-profile-item > div.profile-add-item > button.apply-flow-profile-item-tile__new-tile');
  return found.length === 1 ? found[0] : null;
}"""
# Armed only around the one Add press: rechecked at dispatch; anything else that receives the press is refused.
_ADD_GUARD_ON = r"""spec => {
  const [button, doc, address, bind, hold, retained = [], caption = "Add Education"] = spec, w = window;
  if (w.__jobagentAddGuard) return null;
  const attr = (e, n) => Element.prototype.getAttribute.call(e, n);
  const up = (e, q) => Element.prototype.closest.call(e, q);
  const ownedForm = up(button, 'form.apply-flow__content-form'), ownedBlock = up(button, 'apply-flow-block');
  const ownedWrap = up(button, 'div.profile-add-item');
  if (!ownedForm || !ownedBlock || !ownedWrap) return null;
  const check = () => {
    if (document !== doc || location.href !== address || !button.isConnected) return 'the document or the Add changed';
    if (document.activeElement !== button) return 'focus left the owned Add';
    if (w.__jobagentAddGuard !== state || w.__jobagentWriteGuard !== hold ||
        HTMLFormElement.prototype.submit !== hold.own || HTMLFormElement.prototype.requestSubmit !== hold.ownRequest || hold.attempts.length)
      return 'the transaction guard changed';
    const form = up(button, 'form.apply-flow__content-form'), block = up(button, 'apply-flow-block');
    const wrap = up(button, 'div.profile-add-item');
    if (form !== ownedForm || block !== ownedBlock || wrap !== ownedWrap || Object.getOwnPropertyDescriptor(HTMLButtonElement.prototype, 'form').get.call(button) !== form)
      return 'the Add left its application form';
    if (attr(button, 'type') !== 'button' || (attr(button, 'data-bind') || '').replace(/\s+/g, ' ').trim() !== bind ||
        ['form', 'formaction', 'formmethod', 'formtarget'].some(n => Element.prototype.hasAttribute.call(button, n)) ||
        Object.getOwnPropertyDescriptor(HTMLButtonElement.prototype, 'disabled').get.call(button) ||
        attr(button, 'aria-disabled') === 'true' || wrap.classList.contains('profile-add-item--disabled') ||
        button.textContent.replace(/\s+/g, ' ').trim() !== caption)
      return 'the Add binding, type, caption or state changed';
    const articles = [...Element.prototype.querySelectorAll.call(block, 'article')];
    if (articles.length !== retained.length || retained.some(([node, html, edit, del], i) =>
        articles[i] !== node || !node.isConnected ||
        Object.getOwnPropertyDescriptor(Element.prototype, 'outerHTML').get.call(node) !== html ||
        !node.contains(edit) || !node.contains(del))) return 'the verified cards changed';
    const allowed = [button, ...retained.flatMap(r => [r[2], r[3]])];
    if ([...Element.prototype.querySelectorAll.call(block, 'button,[role=button]')].some(b => !allowed.includes(b)) ||
        Element.prototype.querySelectorAll.call(block, 'button.apply-flow-profile-item-tile__new-tile').length !== 1)
      return 'the Add is no longer unique beside its verified cards';
    if (Element.prototype.querySelectorAll.call(block, 'form-builder,input,textarea,select,iframe,[contenteditable]').length)
      return 'an editor or another control appeared';
    return '';
  };
  const state = {rejected: [], check};
  state.before = e => {
    const why = check();
    if (why || !e.composedPath().includes(button)) {
      e.preventDefault(); e.stopImmediatePropagation(); state.rejected.push(why || 'another action received the click');
    }
  };
  for (const name of ['pointerdown', 'mousedown', 'click']) w.addEventListener(name, state.before, true);
  w.__jobagentAddGuard = state;
  return state;
}"""
_ADD_GUARD_OFF = r"""s => {
  for (const name of ['pointerdown', 'mousedown', 'click']) window.removeEventListener(name, s.before, true);
  if (window.__jobagentAddGuard === s) delete window.__jobagentAddGuard;
  return s.rejected;
}"""
_CARDS = r"""([blockId]) => [...document.querySelectorAll('apply-flow-block')].filter(b => b.getAttribute('id') === blockId)
  .flatMap(b => [...b.querySelectorAll('article.apply-flow-profile-item-tile')].map(a => a.getAttribute('id') || ''))"""


# --- the durable intent -------------------------------------------------------------------------------------------------------------

def _write_synced(descriptor, data: dict) -> None:
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(data, handle, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())


def _sync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def record_intent(path: Path, data: dict) -> None:
    """Create the intent file, or raise FileExistsError: never overwritten here. Durable before this returns."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_synced(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), data)
    _sync_directory(path.parent)


def update_intent(path: Path, data: dict) -> None:
    """Replace the recorded state of an existing intent atomically."""
    temporary = path.with_name(path.name + ".tmp")
    _write_synced(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), data)
    os.replace(temporary, path)
    _sync_directory(path.parent)


# --- the transaction ----------------------------------------------------------------------------------------------------------------

class _Create(W._Write):
    @property
    def add_caption(self):
        """Return the page-authored Add caption expected for this collection."""
        return "Add Skill" if self.entity == "skills" else "Add " + self.title

    def preserved(self, others: dict) -> None:
        """Every other section holds the very same cards with the same text."""
        blocks = {b["block_id"]: b for b in self.audit.mapped()["blocks"]}
        for block_id, cards in others.items():
            if block_id not in blocks or self.audit.cards(blocks[block_id]) != cards:
                raise W._Halt("stopped", "another section changed; nothing more is done")
            for ident, _, _ in cards:
                self.audit.pinned(block_id, ident)

    def finish(self, guard, block_id, record, records, source_record, latest, result):
        """Education retains the established open-after-readback behaviour; a policy may close inside this same held transaction."""

    def new_roles(self, record):
        """Return required new-study roles, including GPA only when sourced."""
        return {"school", "degree", "field", "graduated", "latest"} | ({"gpa"} if "gpa" in record else set())

    def new_editor(self, block_id: str, facts_of_record: dict, before=()):
        """(tile id, editor node) of the one new card and its recognised, still empty editor."""
        audit = self.audit
        block = audit.block(block_id)
        editor = block["editor"]
        if not editor or not editor["pinned"] or block["problems"] or not editor["active_tile_id"]:
            raise W._Halt("unrecognised_editor", "Add did not open the one recognised editor; it is left as it is: "
                                                  + "; ".join(block["problems"])[:200])
        tile = editor["active_tile_id"]
        old_ids = [c[0] for c in before]
        actual = audit.frame.evaluate(_CARDS, [block_id])
        shown = [r["tile_id"] for r in block["records"]]
        if tile in old_ids or len(actual) != len(old_ids) + 1 or set(actual) != set(old_ids + [tile]) or any(i not in actual for i in shown):
            raise W._Halt("unrecognised_editor", "the section does not hold exactly the one new card")
        roles = [C.EDITOR_KEYS[self.entity].get(f["key"]) for f in editor["fields"]]
        needed = self.new_roles(facts_of_record)
        if None in roles or len(set(roles)) != len(roles) or not needed <= set(roles):
            raise W._Halt("unrecognised_editor", "the new editor does not show exactly the known fields")
        for role, field in zip(roles, editor["fields"]):
            filled = field.get("checked") if field["kind"] == "checkbox" else field["value"] if field["kind"] != "radio" else ""
            if field["kind"] == "month_year":
                filled = any(part["value"] for part in field["parts"])
            if filled or field["disabled"]:
                raise W._Halt("unrecognised_editor", f"the new editor is not empty and usable ({role}); nothing is typed over it")
        audit.nodes[(block_id, tile)] = audit.node(block_id, tile, "tile")
        node, _ = audit.hold_editor(block_id, editor)
        return tile, node

    def focus_add(self, block_id, transaction_guard):
        """Focus the owned Add control and recheck the transaction before entry.

        Args:
            block_id: Identifier of the pinned collection block.
            transaction_guard: Live handle holding the transaction's submit guard.

        Returns:
            The single owned Add element after focus has been verified.

        Raises:
            W._Halt: Ownership, focus, guard, or request accounting no longer holds.
        """
        button = self.audit.frame.evaluate_handle(_ADD_NODE, block_id).as_element()
        if button is None:
            raise W._Halt('refused', 'there is no single owned Add to focus')
        button.focus()
        self.page.wait_for_timeout(150)
        self.audit.gate()
        self.intact(transaction_guard)
        if self.foreign():
            raise W._Halt('request_blocked', 'an unaccounted request followed focusing Add')
        if not button.evaluate('(e)=>e.isConnected&&e.ownerDocument.activeElement===e'):
            raise W._Halt('refused', 'the owned Add did not retain focus')
        return button

    def add(self, block_id: str, transaction_guard, retained=()):
        """The one native Add press, rechecked at dispatch."""
        audit = self.audit
        button = audit.frame.evaluate_handle(_ADD_NODE, block_id).as_element()
        if button is None:
            raise W._Halt("refused", "the section does not hold exactly its one Add")
        if not retained:
            button = self.focus_add(block_id, transaction_guard)
        guard = audit.frame.evaluate_handle(_ADD_GUARD_ON, [button, audit.document, audit.frame_address, ADD_BIND, transaction_guard, list(retained), self.add_caption])
        if not guard.evaluate("s => !!s"):
            raise W._Halt("refused", "another guard is already installed")
        try:
            why = guard.evaluate("s => s.check()")
            if why:
                raise W._Halt("refused", "the Add is not the authored one: " + why)
            audit.gate()
            self.intact(transaction_guard)
            if self.foreign():
                raise W._Halt("request_blocked", "an unaccounted request preceded Add; nothing is pressed")
            self.phase = "add"
            audit.result["presses"]["add"] += 1
            audit.result["editor_left_open"] = True
            self.page.keyboard.press('Enter')
            if guard.evaluate("s => s.rejected.length"):
                why = guard.evaluate('s=>s.rejected[0]')
                raise W._Halt("add_refused", "the Add press was refused at dispatch: " + why)
            audit.wait(block_id, lambda b: b["editor"] is not None)
            self.page.wait_for_timeout(400)
        finally:
            try:
                rejected = audit.frame.evaluate(_ADD_GUARD_OFF, guard)
            except Exception:
                rejected = ["the document changed"]
        if rejected:
            raise W._Halt("add_refused", "the Add press was refused at dispatch: " + rejected[0])

    def create(self, facts, source_record, intent_path, intent, result):
        """Add one sourced record to a declared empty, required collection.

        Args:
            facts: Compiled candidate facts from which the record is reconstructed.
            source_record: ID of the source record to create.
            intent_path: File that must durably record intent before the Add press.
            intent: Initial intent metadata persisted before the action.
            result: Mutable report updated with the created tile and guard outcomes.

        Raises:
            W._Halt: A source, ownership, intent, or validation check refuses progress.
        """
        audit = self.audit
        records, _ = C.source_records(facts, self.entity)
        record, latest = records[source_record], self.latest(records)
        blocks = audit.bind()
        found = [b for b in blocks if b["entity"] == self.title]
        if (len(found) != 1 or found[0]["variant"] != self.variant or not found[0].get("empty_declared") or not found[0]["required"] or
                found[0]["records"] or found[0]["editor"] or found[0]["problems"]):
            raise W._Halt("refused", "there is no single, cleanly declared empty Education section")
        block_id = found[0]["block_id"]
        others = {b["block_id"]: audit.cards(b) for b in blocks if b["block_id"] != block_id}
        try:
            self.backend = oracle_backend.bind(audit.frame, self.posting)
        except oracle_backend.Error:
            raise W._Halt("refused", "the page's API-base declaration is malformed or does not belong to this application") from None
        result["backend_origin"] = self.backend.origin if self.backend is not None else None
        guard = audit.frame.evaluate_handle(W._HOLD_ON)
        if not guard.evaluate("s => !!s"):
            raise W._Halt("refused", "another guard is already installed")
        self.transaction_guard = guard
        try:
            audit.gate()
            if not audit.block(block_id).get("empty_declared"):
                raise W._Halt("refused", "the section is no longer declared empty")
            self.intact(guard)
            try:
                record_intent(intent_path, intent)                               # durable BEFORE the press
            except FileExistsError:
                raise W._Halt("intent_exists", "an Add was already intended for this application; nothing is pressed") from None
            result["intent"] = "recorded"
            self.add(block_id, guard)
            self.intact(guard)
            if self.foreign():
                raise W._Halt("request_blocked", "a request other than a read followed Add; the new editor is left as it is")
            tile, node = self.new_editor(block_id, record)
            result["tile_id"] = tile
            update_intent(intent_path, {**intent, "state": "card_opened", "tile_id": tile})
            self.preserved(others)
            wanted = self.wanted(record, source_record, latest)
            self.phase = "typing"
            for role in self.order:
                if role in wanted:
                    self.intact(guard)
                    self.enter(block_id, tile, node, role, record.get(role), wanted[role])
                    self.intact(guard)
                    if self.foreign():
                        raise W._Halt("request_blocked", "a request other than a read was sent while typing; nothing is saved")
            self.preserved(others)
            self.commit(guard, block_id, tile, node, record, records, source_record, latest, result, [(tile, "", "")],
                        require=("validation_passed",))
            self.finish(guard, block_id, record, records, source_record, latest, result)
            self.preserved(others)
        finally:
            try:
                state = audit.frame.evaluate(W._HOLD_OFF, guard)
            except Exception:
                state = {"attempts": ["unreadable: the document changed"], "intact": False}
            result["submit_attempts"] += state["attempts"] + ([] if state["intact"] else ["the transaction guard changed"])


class _Append(_Create):
    """One transaction: inspect/close attributed old studies, then append one missing sourced study."""
    append_missing = True
    def __init__(self, *args):
        super().__init__(*args)
        self.accounted = []                 # actual completed validation objects, never caller receipts

    def foreign(self):
        """Return requests excluding validations already accounted for by this run."""
        return [r for r in super().foreign() if not any(r is old for old in self.accounted)]

    def retained_unchanged(self, retained):
        """Require each retained card to remain connected with identical markup.

        Args:
            retained: Held card nodes, original HTML, and their action handles.

        Raises:
            W._Halt: A previously verified card was replaced or changed.
        """
        for held, html, _, _ in retained:
            if not held.evaluate("(n, html) => n.isConnected && n.outerHTML === html", html):
                raise W._Halt("stopped", "a previously verified card changed; nothing more is entered or saved")

    def create(self, facts, source_record, intent_path, intent, result):
        """Verify existing cards, then optionally append one absent sourced record.

        Args:
            facts: Compiled candidate facts for the collection.
            source_record: ID of the source record to append when append mode allows.
            intent_path: Durable intent path for the sole permitted Add action.
            intent: Metadata recorded before adding a missing record.
            result: Mutable report receiving inspections, state, and guard outcomes.

        Raises:
            W._Halt: Attribution, closed-card preservation, or a guarded action fails.
        """
        audit = self.audit
        records, _ = C.source_records(facts, self.entity)
        record, latest = records[source_record], self.latest(records)
        blocks = audit.bind()
        found = [b for b in blocks if b["entity"] == self.title]
        if (len(found) != 1 or found[0]["variant"] != self.variant or not found[0].get("add") or
                found[0]["editor"] or found[0]["problems"] or not found[0]["records"]):
            raise W._Halt("refused", "there is no single closed nonempty Education section with its own Add")
        section = found[0]
        if any(r["invalid"] or r["read_only"] or r["active"] for r in section["records"]):
            raise W._Halt("refused", "an existing study is invalid, read-only or active")
        block_id, before, assignments = section["block_id"], audit.cards(section), []
        for card in before:
            candidates = [ident for ident, row in records.items()
                          if self.could_be(card, row, [other for key, other in records.items() if key != ident])]
            if len(candidates) != 1:
                raise W._Halt("refused", "an existing card cannot be attributed to one source study")
            assignments.append((card[0], candidates[0]))
        if self.append_missing and source_record in [ident for _, ident in assignments]:
            raise W._Halt("already_present", "a card could already be this study; no Add is intended")
        if len({ident for _, ident in assignments}) != len(assignments):
            raise W._Halt("refused", "multiple existing cards could be the same source study")
        if not self.append_missing and {ident for _, ident in assignments} != set(records):
            raise W._Halt("missing_records", "the section does not contain exactly all source records")
        try:
            self.backend = oracle_backend.bind(audit.frame, self.posting)
        except oracle_backend.Error:
            raise W._Halt("refused", "the API-base declaration is malformed or belongs to another application") from None
        result["backend_origin"] = self.backend.origin if self.backend is not None else None
        snapshot = self.sections(block_id)
        guard = audit.frame.evaluate_handle(W._HOLD_ON)
        if not guard.evaluate("s => !!s"):
            snapshot["nodes"].dispose()
            raise W._Halt("refused", "another guard is already installed")
        self.transaction_guard = guard
        retained = []
        try:
            for tile, ident in assignments:
                self.intact(guard)
                self.unchanged(snapshot, block_id, "before")
                current = audit.block(block_id)
                if current["problems"] or current["editor"] or audit.cards(current) != before:
                    raise W._Halt("refused", "the closed Education cards changed before inspection")
                for old, *_ in before:
                    audit.pinned(block_id, old)
                editor, halt = self.own_edit(block_id, tile, before, guard)
                self.intact(guard)
                if halt or self.foreign():
                    raise W._Halt("request_blocked", halt or "an unaccounted request followed Edit")
                node, _ = audit.hold_editor(block_id, editor)
                if (editor["active_tile_id"] != tile or node.evaluate(W._INVALID) or
                        not self.reading(editor, records[ident], latest == ident, result, records, ident)):
                    raise W._Halt("refused", "the existing editor does not fully match its one source study; it is left open")
                self.close_matching(guard, block_id, tile, node, records[ident], records, ident, latest, result, current, snapshot)
                # close_matching requires exactly one completed bound validation. Retain its object identity, not a flag supplied
                # by a caller. Subsequent checks still see every new/unknown request; all observations remain in the result.
                accepted = self.foreign()
                if len(accepted) != 1 or accepted[0].get("validation_result") != "validation_passed":
                    raise W._Halt("request_blocked", "the closed study has no single accounted validation")
                self.accounted.extend(accepted)
                audit.settled = len(audit.result["requests"])
                result["checked_existing"].append({"tile_id": tile, "source_record": ident, "ui_readback": "matched_before_cancel"})
            if not self.append_missing:
                result.update(state="all_existing_matched_closed", ui_readback="all_matched_before_cancel")
                return
            result.update(state="stopped", ui_readback="not_attempted")
            self.intact(guard)
            self.unchanged(snapshot, block_id, "before")
            current = audit.block(block_id)
            if current["problems"] or current["editor"] or audit.cards(current) != before or not current.get("add"):
                raise W._Halt("refused", "the verified closed section changed before Add")
            # Focus/scroll can update hover presentation on the last skill pill.
            # Do it BEFORE retaining the exact closed-card markup, then activate
            # the held Add with Enter so a moving pointer cannot hit a pill.
            self.focus_add(block_id, guard)
            self.unchanged(snapshot, block_id, 'before')
            current = audit.block(block_id)
            if current['problems'] or current['editor'] or audit.cards(current) != before:
                raise W._Halt('refused', 'the records changed while Add was focused')
            for tile, *_ in before:
                node = audit.pinned(block_id, tile)
                delete = node.evaluate_handle("n => { const a = Element.prototype.querySelectorAll.call(n, 'button.apply-flow-profile-item-tile__delete-icon'); return a.length === 1 ? a[0] : null; }").as_element()
                if delete is None:
                    raise W._Halt("refused", "an existing card has no single owned Delete control")
                retained.append([node, node.evaluate("n => n.outerHTML"), audit.node(block_id, tile, "edit"), delete])
            if self.foreign():
                raise W._Halt("request_blocked", "an unaccounted request preceded Add")
            try:
                record_intent(intent_path, intent)
            except FileExistsError:
                raise W._Halt("intent_exists", "an Add was already intended; nothing is added") from None
            result["intent"] = "recorded"
            self.add(block_id, guard, retained)
            self.intact(guard)
            if self.foreign():
                raise W._Halt("request_blocked", "an unaccounted request followed Add")
            tile, node = self.new_editor(block_id, record, before)
            result["tile_id"] = tile
            self.retained_unchanged(retained)
            self.unchanged(snapshot, block_id, "before")
            update_intent(intent_path, {**intent, "state": "card_opened", "tile_id": tile})
            wanted = self.wanted(record, source_record, latest)
            self.phase = "typing"
            for role in self.order:
                if role in wanted:
                    self.intact(guard)
                    self.retained_unchanged(retained)
                    self.unchanged(snapshot, block_id, "before")
                    self.enter(block_id, tile, node, role, record.get(role), wanted[role])
                    self.intact(guard)
                    if self.foreign():
                        raise W._Halt("request_blocked", "an unaccounted request followed source entry")
            self.unchanged(snapshot, block_id, "before")
            self.retained_unchanged(retained)
            self.commit(guard, block_id, tile, node, record, records, source_record, latest, result,
                        before + [(tile, "", "")], require=("validation_passed",))
            self.finish(guard, block_id, record, records, source_record, latest, result)
            self.retained_unchanged(retained)
            self.unchanged(snapshot, block_id, "after")
        finally:
            try:
                state = audit.frame.evaluate(W._HOLD_OFF, guard)
            except Exception:
                state = {"attempts": ["unreadable: the document changed"], "intact": False}
            result["submit_attempts"] += state["attempts"] + ([] if state["intact"] else ["the transaction guard changed"])
            try:
                snapshot["nodes"].dispose()
            except Exception:
                pass


def append_checked(page, facts, *, posting: str, source_record: str, intent_path, timeout_s: float = 8.0) -> dict:
    """OFF DEFAULT: inspect and close every existing sourced study, then append one missing study. No submit or default authority.

    Existing rows must identify distinct source records and fully match all exposed fields. One transaction holds their actual nodes
    across inspection, Add, entry, validation and reopen. A durable intent precedes the sole Add; it is never automatically retried.
    """
    return _run(page, facts, posting=posting, source_record=source_record, intent_path=intent_path, timeout_s=timeout_s, append=True)


def create(page, facts, *, posting: str, source_record: str, intent_path, timeout_s: float = 8.0) -> dict:
    """Add, type, validate and reopen the education record `source_record` in an empty declared section. Returns a private diagnostic.

    ``state`` is needs_source, refused, intent_exists, add_refused, unrecognised_editor, request_blocked, entry_failed, guard_failed,
    backend_changed, save_not_accepted, save_response_failed, save_response_unknown, save_not_validated, saved_unverified,
    readback_mismatch, readback_matched_but_request_followed, saved_reopen_matched_editor_open, outcome_unknown or stopped. Once
    ``intent`` is recorded another call with the same ``intent_path`` does nothing, whatever this one ended with.
    """
    return _run(page, facts, posting=posting, source_record=source_record, intent_path=intent_path, timeout_s=timeout_s)


def _run(page, facts, *, posting, source_record, intent_path, timeout_s, append=False, creator_type=None, source_preparer=None):
    factory = creator_type or (_Append if append else _Create)
    requires_intent = getattr(factory, "append_missing", True)
    if requires_intent and intent_path is None:
        raise ValueError("record creation requires an intent path")
    intent_path = Path(intent_path) if intent_path is not None else None
    result = {"state": "stopped", "reason": "", "source_record": source_record, "intent": "none", "tile_id": None,
              "saved_tile_id": None, "questions": [], "differences": [], "unknown": [], "ui_readback": "not_attempted",
              "server": "not_observed", "server_operation": "not_established", "persistence": "not_established",
              "presses": {"add": 0, "edit": 0, "save": 0, "cancel": 0}, "editor_left_open": False, "requests": [],
              "submit_attempts": []}
    if append:
        result["checked_existing"] = []
    ready = (source_preparer or W.prepare)(facts)
    result["questions"] = ready["questions"]
    if source_record not in ready["records"]:
        result.update(state="refused", reason="that is not a sourced study")
    elif any(append or q["record"] == source_record for q in ready["questions"]):
        result.update(state="needs_source", reason="the sources do not state every component of this study")
    elif any(append or p.startswith(source_record + ":") for p in ready["problems"]):
        result.update(state="refused", reason="the sources of this study contradict each other")
    elif (creator_type or _Create).entity == "education" and ready["latest"] is None:
        result.update(state="refused", reason="the source dates do not settle which study is most recent")
    elif requires_intent and intent_path.exists():
        result.update(state="intent_exists", reason="an Add was already intended for this application; nothing is pressed")
    if result["reason"]:
        return result
    write = factory(page, posting, timeout_s)
    write.audit.result["presses"]["add"] = 0
    intent = {"source_record": source_record, "posting": challenge.safe_url(posting), "state": "add_pending",
              "created": datetime.now(timezone.utc).isoformat()}
    hooks = (("request", write.seen), ("response", write.answered), ("requestfinished", write.finished),
             ("requestfailed", write.broke))
    for name, hook in hooks:
        page.on(name, hook)
    try:
        write.create(facts, source_record, intent_path, intent, result)
    except W._Halt as halt:
        result.update(state=halt.state, reason=str(halt))
    except C._Stop as stop:
        result.update(state="outcome_unknown" if write.audit.result["presses"]["add"] else "stopped", reason=str(stop))
    except Exception as exc:
        result.update(state="outcome_unknown" if write.audit.result["presses"]["add"] else "stopped",
                      reason=f"the creation failed ({type(exc).__name__})")
    finally:
        for name, hook in hooks:
            page.remove_listener(name, hook)
        if write.backend is not None:
            write.backend.close()
        if write.audit.result["presses"]["save"] and result["server"] == "not_observed":
            result["server"] = write.verdict()
            if result["server"] == "validation_passed":
                result["server_operation"] = "validation_only"
        result["presses"] = dict(write.audit.result["presses"])
        result["editor_left_open"] = write.audit.result["editor_left_open"]
        result["action_dispatch_rejections"] = write.audit.result.get("action_dispatch_rejections", [])
        if write.audit.result.get('blocked_action'):
            result['blocked_action'] = write.audit.result['blocked_action']
        result["submit_attempts"] += write.audit.result["submit_attempts"]
        if result["submit_attempts"] and result["state"] != "guard_failed":
            result.update(state="guard_failed", reason="a form submission was attempted, or a submit hold was lost: "
                                                       + (result["reason"] or result["state"]))
        result["requests"] = write.requests
        if result["intent"] == "recorded":
            try:
                update_intent(intent_path, {**intent, "state": result["state"], "tile_id": result["tile_id"],
                                            "add_pressed": result["presses"]["add"], "save_pressed": result["presses"]["save"]})
            except OSError:
                result["intent"] = "recorded; its final state could not be written"
    return result
