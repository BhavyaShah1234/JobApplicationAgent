"""Finish the ONE education card an interrupted creation left behind, after a runtime confirmation that this open card is it. Off every
default path.

The creator's intent file says that this application pressed Add once and never Save. It cannot say which card that Add made: the
portal renumbers its cards. So this opens the only Education card, holds it, and asks one yes/no question about what is open now. Only
a "Yes" to that very question, while the same document, card and editor are still held, lets the creator's typing, one Save and reopen
run on it. No answer is stored as permission; nothing is ever added, deleted, cancelled or submitted. Validation is not storage, and
persistence is never established here.

    with inspect_resume(page, facts, posting=..., source_record=..., intent_path=...) as session:
        if session.question:
            session.resume(session.question["id"], ask(session.question))
    session.result
"""
import json
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path

from jobagent.filling import oracle_education_create as A
from jobagent.filling import oracle_record_controller as C
from jobagent.filling import oracle_record_writer as W
from jobagent.tools import challenge, oracle_backend

ROLES = frozenset(("school", "degree", "field", "gpa", "graduated", "latest"))
# how a creation that pressed Add but never Save may have ended; a refused press made no card, and a finished one needs no resume
INTERRUPTED = frozenset(("request_blocked", "entry_failed", "draft_failed", "unrecognised_editor", "outcome_unknown", "stopped",
                         "guard_failed", "backend_changed"))


def read_intent(path: Path, source_record: str, posting: str) -> tuple[dict | None, str]:
    """(the creator's intent, "") when it records one Add and no Save for exactly this study and posting; else (None, why)."""
    try:
        if path.stat().st_size > 16384:
            return None, "the intent file is not an intent"
        intent = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, "there is no readable intent of an earlier Add"
    if not isinstance(intent, dict) or intent.get("source_record") != source_record or intent.get("posting") != challenge.safe_url(posting):
        return None, "the intent is for another study or posting"
    pressed = (intent.get("add_pressed"), intent.get("save_pressed"))
    if any(type(n) is not int for n in pressed) or pressed != (1, 0) or intent.get("state") not in INTERRUPTED:
        return None, "the intent does not record one interrupted Add without a Save"
    earlier = intent.get("resume")
    if earlier is not None and (not isinstance(earlier, dict) or earlier.get("save_pressed") != 0):
        return None, "an earlier resume pressed, or may have pressed, Save"
    return intent, ""


def conflicts(values: dict, record: dict, is_latest: bool) -> list[str]:
    """Roles whose card already holds something the intended source record does not say. Blanks and unticked defaults are not."""
    wrong = []
    for role in ("school", "degree", "field"):
        same = {"degree": C._degree_same, "school": C._school_same}.get(role, C._same)
        if values.get(role, "").strip() and not (role in record and same(values[role], record[role])):
            wrong.append(role)
    shown = values.get("gpa", "").strip()
    if shown:
        try:
            equal = "gpa" in record and float(shown) == float(record["gpa"].value)
        except ValueError:
            equal = C._same(shown, record["gpa"])
        if not equal:
            wrong.append("gpa")
    if values.get("graduated") == "checked" and C._text(record["graduated"].value) not in C._YES:
        wrong.append("graduated")
    if values.get("latest", "").strip() and C._text(values["latest"]) != ("yes" if is_latest else "no"):
        wrong.append("latest")
    return wrong


class ResumeSession:
    """One held card and the one question about it. Close it (or leave the ``with`` block) however the question ends."""

    def __init__(self, page, facts, posting: str, source_record: str, intent_path: Path, timeout_s: float):
        self.question = None
        self.result = {"state": "stopped", "reason": "", "source_record": source_record, "tile_id": None, "saved_tile_id": None,
                       "questions": [], "differences": [], "unknown": [], "ui_readback": "not_attempted", "server": "not_observed",
                       "server_operation": "not_established", "persistence": "not_established",
                       "presses": {"add": 0, "edit": 0, "save": 0, "cancel": 0}, "editor_left_open": False, "requests": [],
                       "submit_attempts": [], "intent": "unchanged"}
        self._page, self._facts, self._posting, self._record_id = page, facts, posting, source_record
        self._path, self._write, self._guard, self._hooks, self._closed, self._intent = intent_path, None, None, (), False, None
        self._timeout = timeout_s
        self._lock_path = intent_path.with_name(intent_path.name + ".resume-lock")
        self._lock_identity = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    # --- opening and asking -----------------------------------------------------------------------------------------------------
    def _open(self):
        result = self.result
        ready = W.prepare(self._facts)
        result["questions"] = ready["questions"]
        if self._record_id not in ready["records"]:
            return result.update(state="refused", reason="that is not a sourced study")
        if any(q["record"] == self._record_id for q in ready["questions"]):
            return result.update(state="needs_source", reason="the sources do not state every component of this study")
        if any(p.startswith(self._record_id + ":") for p in ready["problems"]) or ready["latest"] is None:
            return result.update(state="refused", reason="the sources contradict each other or do not settle recency")
        # One recovery actor per intent for the entire held-question lifetime.
        # An abandoned lock is deliberately not stolen after a process crash.
        try:
            fd = os.open(self._lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except OSError:
            return result.update(state="refused", reason="another recovery holds this intent, or its lock cannot be created")
        try:
            stat = os.fstat(fd)
            self._lock_identity = (stat.st_dev, stat.st_ino)
        finally:
            os.close(fd)
        self._intent, why = read_intent(self._path, self._record_id, self._posting)
        if why:
            return result.update(state="refused", reason=why)
        write = self._write = A._Create(self._page, self._posting, self._timeout)
        write.audit.result["presses"]["add"] = 0
        self._hooks = (("request", write.seen), ("response", write.answered), ("requestfinished", write.finished),
                       ("requestfailed", write.broke))
        for name, hook in self._hooks:
            self._page.on(name, hook)
        audit = write.audit
        records, _ = C.source_records(self._facts, "education")
        self._records, self._latest = records, ready["latest"]
        blocks = audit.bind()
        found = [b for b in blocks if b["entity"] == "Education"]
        if (len(found) != 1 or found[0]["variant"] != "tiles" or found[0]["problems"] or found[0]["editor"] or
                len(found[0]["records"]) != 1):
            raise W._Halt("refused", "there is not exactly one cleanly shown Education card")
        self._block, self._tile = found[0]["block_id"], found[0]["records"][0]["tile_id"]
        result["tile_id"] = self._tile
        self._others = {b["block_id"]: audit.cards(b) for b in blocks if b["block_id"] != self._block}
        try:
            write.backend = oracle_backend.bind(audit.frame, self._posting)
        except oracle_backend.Error:
            raise W._Halt("refused", "the page's API-base declaration is malformed or does not belong to this application") from None
        result["backend_origin"] = write.backend.origin if write.backend is not None else None
        self._guard = audit.frame.evaluate_handle(W._HOLD_ON)
        if not self._guard.evaluate("s => !!s"):
            self._guard = None
            raise W._Halt("refused", "another guard is already installed")
        write.intact(self._guard)
        editor, halt = write.own_edit(self._block, self._tile, audit.cards(found[0]), self._guard)
        write.intact(self._guard)
        if halt or write.foreign():
            raise W._Halt("request_blocked", halt or "a request other than a read followed Edit")
        if editor["active_tile_id"] != self._tile:
            raise W._Halt("refused", "another record's editor opened; nothing is typed and it is left open")
        self._node, self._fingerprint = audit.hold_editor(self._block, editor)
        values, unreadable = C.readback("education", editor["fields"])
        roles = [C.EDITOR_KEYS["education"].get(f["key"]) for f in editor["fields"]]
        if len(roles) != len(ROLES) or set(roles) != ROLES or any(f["disabled"] for f in editor["fields"]) or \
                any(u.startswith("unrecognised") for u in unreadable):
            raise W._Halt("unrecognised_editor", "the card's editor does not show exactly the six known fields")
        record = records[self._record_id]
        wrong = conflicts(values, record, self._latest == self._record_id)
        if wrong:
            raise W._Halt("refused", "the card already holds something else than the intended study: " + ", ".join(wrong))
        write.preserved(self._others)
        self.question = {"id": secrets.token_hex(16), "options": ["Yes", "No"],
                         "prompt": (f"The one education entry now open shows school {values.get('school') or '(blank)'!r}, degree "
                                    f"{values.get('degree') or '(blank)'!r}, major {values.get('field') or '(blank)'!r}. Is it the entry "
                                    f"this agent added for {record['degree'].value} at {record['school'].value}, to be completed now?")}
        result["state"] = "awaiting_confirmation"

    # --- the confirmed completion -----------------------------------------------------------------------------------------------
    def resume(self, question_id: str, answer: str) -> dict:
        """Complete the held card if ``question_id`` is this session's open question and ``answer`` is exactly "Yes". One time only."""
        if self._closed or self.question is None:
            raise ValueError("there is no open question in this session")
        question, self.question = self.question, None
        if question_id != question["id"]:
            self.result.update(state="refused", reason="that is not the question about the held card; nothing is typed")
        elif answer != "Yes":
            self.result.update(state="declined", reason="the card was not confirmed; nothing is typed")
        else:
            self.result.update(state="stopped", reason="")
            self._guarded(self._complete)
        self.close()
        return self.result

    def _complete(self):
        write, audit = self._write, self._write.audit
        audit.gate()
        write.intact(self._guard)
        editor = write.held(self._block, self._tile, self._node)
        if self._node.evaluate(C._EDITOR_FINGERPRINT) != self._fingerprint:
            raise W._Halt("stopped", "the held editor changed while the question was open")
        write.preserved(self._others)
        if write.foreign():
            raise W._Halt("request_blocked", "a request other than a read was sent while the question was open")
        if read_intent(self._path, self._record_id, self._posting)[0] != self._intent:
            raise W._Halt("refused", "the intent changed while the question was open")
        record, latest = self._records[self._record_id], self._latest == self._record_id
        wanted = {r: record[r].value for r in ("school", "degree", "field", "gpa") if r in record}
        wanted["graduated"] = "Yes" if C._text(record["graduated"].value) in C._YES else "No"
        wanted["latest"] = "Yes" if latest else "No"
        write.phase = "typing"
        for role in W.ORDER:
            if role in wanted:
                write.intact(self._guard)
                write.enter(self._block, self._tile, self._node, role, record.get(role), wanted[role])
                write.intact(self._guard)
                if write.foreign():
                    raise W._Halt("request_blocked", "a request other than a read was sent while typing; nothing is saved")
        write.preserved(self._others)
        self._record_resume("saving", None)                          # durable before Save: a crash after it is never resumed
        write.commit(self._guard, self._block, self._tile, self._node, record, self._records, self._record_id, self._latest,
                     self.result, [(self._tile, "", "")], require=("validation_passed",))
        write.preserved(self._others)

    # --- outcomes ----------------------------------------------------------------------------------------------------------------
    def _guarded(self, step):
        try:
            step()
        except W._Halt as halt:
            self.result.update(state=halt.state, reason=str(halt))
        except C._Stop as stop:
            self.result.update(state=self._unknown(), reason=str(stop))
        except Exception as exc:
            self.result.update(state=self._unknown(), reason=f"the resume failed ({type(exc).__name__})")

    def _unknown(self) -> str:
        return "outcome_unknown" if self._write and self._write.audit.result["presses"]["save"] else "stopped"

    def _record_resume(self, state: str, save_pressed):
        # A refusal must not erase another writer's newer/uncertain Save record.
        # Compare again at every write, including cleanup, rather than relying
        # only on the check made before typing.
        try:
            lock = self._lock_path.stat()
            if (lock.st_dev, lock.st_ino) != self._lock_identity:
                raise OSError("the recovery lock changed")
            current = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise OSError("the intent became unreadable; it was not replaced") from None
        if current != self._intent:
            raise OSError("the intent changed; it was not replaced")
        entry = {"state": state, "save_pressed": save_pressed, "at": datetime.now(timezone.utc).isoformat(),
                 "edit_pressed": self._write.audit.result["presses"]["edit"]}
        updated = {**self._intent, "resume": entry}
        A.update_intent(self._path, updated)        # the original record of the Add stays as it was
        self._intent = updated

    def close(self):
        """Clean up the live transaction, then release only this session's lock."""
        try:
            self._close()
        finally:
            if self._lock_identity is not None:
                try:
                    lock = self._lock_path.stat()
                    if (lock.st_dev, lock.st_ino) == self._lock_identity:
                        self._lock_path.unlink()
                except OSError:
                    pass
                self._lock_identity = None

    def _close(self):
        """Remove hooks and guards, and record how this resume ended beside the original intent."""
        if self._closed:
            return
        self._closed = True
        result, write = self.result, self._write
        if self.question is not None:
            self.question = None
            result.update(state="unanswered", reason="the question about the held card was not answered; nothing is typed")
        if write is None:
            return
        for name, hook in self._hooks:
            self._page.remove_listener(name, hook)
        if self._guard is not None:
            try:
                state = write.audit.frame.evaluate(W._HOLD_OFF, self._guard)
            except Exception:
                state = {"attempts": ["unreadable: the document changed"], "intact": False}
            result["submit_attempts"] += state["attempts"] + ([] if state["intact"] else ["the transaction guard changed"])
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
        if result["presses"]["edit"]:
            try:
                self._record_resume(result["state"], result["presses"]["save"])
                result["intent"] = "resume_recorded"
            except OSError:
                result["intent"] = "the resume outcome could not be written"


def inspect_resume(page, facts, *, posting: str, source_record: str, intent_path, timeout_s: float = 8.0) -> ResumeSession:
    """Open the one Education card and return a session holding it, with ``question`` set only when it may be completed.

    ``result["state"]`` is needs_source, refused, request_blocked, unrecognised_editor, draft_failed, guard_failed, backend_changed,
    stopped or awaiting_confirmation here; after ``resume`` it is declined, refused, unanswered, or any state of the writer's Save and
    reopen step. A session without a question is already closed.
    """
    session = ResumeSession(page, facts, posting, source_record, Path(intent_path), timeout_s)
    try:
        session._guarded(session._open)
    except BaseException:
        session.close()
        raise
    if session.question is None:
        session.close()
    return session
