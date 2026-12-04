"""Create ONE sourced education record in an Oracle Education section the page itself declares empty. Off every default path.

Pressing the portal's Add already changes the application (its draft is saved on a timer), so everything is settled first: all source
and record-bound facts, an empty declared section, and a durable intent file written BEFORE the one Add. An existing intent file
refuses another Add whatever happened to the first: it prevents duplicates and is never permission to fill some later blank card.
The new editor must be the recognised one, alone and empty apart from the two yes/no defaults; it is typed with the writer's own entry
step and finished with the writer's own Save, validation and reopen step. It never presses Cancel, Delete, Next or the application's
Submit. It reports what it saw and grants nothing: validation is not storage, and persistence is never established here.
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
  const [button, doc, address, bind, hold] = spec, w = window;
  if (w.__jobagentAddGuard) return null;
  const attr = (e, n) => Element.prototype.getAttribute.call(e, n);
  const up = (e, q) => Element.prototype.closest.call(e, q);
  const ownedForm = up(button, 'form.apply-flow__content-form'), ownedBlock = up(button, 'apply-flow-block');
  const ownedWrap = up(button, 'div.profile-add-item');
  if (!ownedForm || !ownedBlock || !ownedWrap) return null;
  const check = () => {
    if (document !== doc || location.href !== address || !button.isConnected) return 'the document or the Add changed';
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
        button.textContent.replace(/\s+/g, ' ').trim() !== 'Add Education')
      return 'the Add binding, type, caption or state changed';
    if ([...Element.prototype.querySelectorAll.call(block, 'button,[role=button]')].some(b => b !== button) ||
        Element.prototype.querySelectorAll.call(block, 'button.apply-flow-profile-item-tile__new-tile').length !== 1)
      return 'the Add is no longer unique in its section';
    if (Element.prototype.querySelectorAll.call(block, 'article,form-builder,input,textarea,select,iframe,[contenteditable]').length)
      return 'the section is no longer empty';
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
    def preserved(self, others: dict) -> None:
        """Every other section holds the very same cards with the same text."""
        blocks = {b["block_id"]: b for b in self.audit.mapped()["blocks"]}
        for block_id, cards in others.items():
            if block_id not in blocks or self.audit.cards(blocks[block_id]) != cards:
                raise W._Halt("stopped", "another section changed; nothing more is done")
            for ident, _, _ in cards:
                self.audit.pinned(block_id, ident)

    def new_editor(self, block_id: str, facts_of_record: dict):
        """(tile id, editor node) of the one new card and its recognised, still empty editor."""
        audit = self.audit
        block = audit.block(block_id)
        editor = block["editor"]
        if not editor or not editor["pinned"] or block["problems"] or not editor["active_tile_id"]:
            raise W._Halt("unrecognised_editor", "Add did not open the one recognised editor; it is left as it is: "
                                                  + "; ".join(block["problems"])[:200])
        tile = editor["active_tile_id"]
        if audit.frame.evaluate(_CARDS, [block_id]) != [tile] or [r["tile_id"] for r in block["records"]] not in ([], [tile]):
            raise W._Halt("unrecognised_editor", "the section does not hold exactly the one new card")
        roles = [C.EDITOR_KEYS["education"].get(f["key"]) for f in editor["fields"]]
        needed = {"school", "degree", "field", "graduated", "latest"} | ({"gpa"} if "gpa" in facts_of_record else set())
        if None in roles or len(set(roles)) != len(roles) or not needed <= set(roles):
            raise W._Halt("unrecognised_editor", "the new editor does not show exactly the known fields")
        for role, field in zip(roles, editor["fields"]):
            filled = field.get("checked") if field["kind"] == "checkbox" else field["value"] if field["kind"] != "radio" else ""
            if filled or field["disabled"]:
                raise W._Halt("unrecognised_editor", f"the new editor is not empty and usable ({role}); nothing is typed over it")
        audit.nodes[(block_id, tile)] = audit.node(block_id, tile, "tile")
        node, _ = audit.hold_editor(block_id, editor)
        return tile, node

    def add(self, block_id: str, transaction_guard):
        """The one native Add press, rechecked at dispatch."""
        audit = self.audit
        button = audit.frame.evaluate_handle(_ADD_NODE, block_id).as_element()
        if button is None:
            raise W._Halt("refused", "the section does not hold exactly its one Add")
        guard = audit.frame.evaluate_handle(_ADD_GUARD_ON, [button, audit.document, audit.frame_address, ADD_BIND, transaction_guard])
        if not guard.evaluate("s => !!s"):
            raise W._Halt("refused", "another guard is already installed")
        try:
            if guard.evaluate("s => s.check()"):
                raise W._Halt("refused", "the Add is not the authored one")
            audit.gate()
            self.phase = "add"
            audit.result["presses"]["add"] += 1
            audit.result["editor_left_open"] = True
            button.click(timeout=5000)
            if guard.evaluate("s => s.rejected.length"):
                raise W._Halt("add_refused", "the Add press was refused at dispatch")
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
        audit = self.audit
        records, _ = C.source_records(facts, "education")
        record, latest = records[source_record], C._latest(records)
        blocks = audit.bind()
        found = [b for b in blocks if b["entity"] == "Education"]
        if (len(found) != 1 or found[0]["variant"] != "tiles" or not found[0].get("empty_declared") or not found[0]["required"] or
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
            wanted = {r: record[r].value for r in ("school", "degree", "field", "gpa") if r in record}
            wanted["graduated"] = "Yes" if C._text(record["graduated"].value) in C._YES else "No"
            wanted["latest"] = "Yes" if latest == source_record else "No"
            self.phase = "typing"
            for role in W.ORDER:
                if role in wanted:
                    self.intact(guard)
                    self.enter(block_id, tile, node, role, record.get(role), wanted[role])
                    self.intact(guard)
                    if self.foreign():
                        raise W._Halt("request_blocked", "a request other than a read was sent while typing; nothing is saved")
            self.preserved(others)
            self.commit(guard, block_id, tile, node, record, records, source_record, latest, result, [(tile, "", "")],
                        require=("validation_passed",))
            self.preserved(others)
        finally:
            try:
                state = audit.frame.evaluate(W._HOLD_OFF, guard)
            except Exception:
                state = {"attempts": ["unreadable: the document changed"], "intact": False}
            result["submit_attempts"] += state["attempts"] + ([] if state["intact"] else ["the transaction guard changed"])


def create(page, facts, *, posting: str, source_record: str, intent_path, timeout_s: float = 8.0) -> dict:
    """Add, type, validate and reopen the education record `source_record` in an empty declared section. Returns a private diagnostic.

    ``state`` is needs_source, refused, intent_exists, add_refused, unrecognised_editor, request_blocked, entry_failed, guard_failed,
    backend_changed, save_not_accepted, save_response_failed, save_response_unknown, save_not_validated, saved_unverified,
    readback_mismatch, readback_matched_but_request_followed, saved_reopen_matched_editor_open, outcome_unknown or stopped. Once
    ``intent`` is recorded another call with the same ``intent_path`` does nothing, whatever this one ended with.
    """
    intent_path = Path(intent_path)
    result = {"state": "stopped", "reason": "", "source_record": source_record, "intent": "none", "tile_id": None,
              "saved_tile_id": None, "questions": [], "differences": [], "unknown": [], "ui_readback": "not_attempted",
              "server": "not_observed", "server_operation": "not_established", "persistence": "not_established",
              "presses": {"add": 0, "edit": 0, "save": 0, "cancel": 0}, "editor_left_open": False, "requests": [],
              "submit_attempts": []}
    ready = W.prepare(facts)
    result["questions"] = ready["questions"]
    if source_record not in ready["records"]:
        result.update(state="refused", reason="that is not a sourced study")
    elif any(q["record"] == source_record for q in ready["questions"]):
        result.update(state="needs_source", reason="the sources do not state every component of this study")
    elif any(p.startswith(source_record + ":") for p in ready["problems"]):
        result.update(state="refused", reason="the sources of this study contradict each other")
    elif ready["latest"] is None:
        result.update(state="refused", reason="the source dates do not settle which study is most recent")
    elif intent_path.exists():
        result.update(state="intent_exists", reason="an Add was already intended for this application; nothing is pressed")
    if result["reason"]:
        return result
    write = _Create(page, posting, timeout_s)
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
