"""Correct ONE existing Oracle education record from the candidate's sources and save it locally. Off every default path.

It opens the named card, reads its real editor, and touches nothing unless those values identify exactly the named source record. It
then enters that record's own values with the ordinary form reader and filler, requires the whole typed editor to read back as the
source, and presses that editor's own Save once. It never presses Cancel, nor the application's Submit, Add, Delete or Next, calls no
API or framework method, and takes no value from its caller: only source facts, including answers to the record-bound questions it
returns. An editor it opens only to read (nothing to change, or the check after Save) is LEFT OPEN: this portal's Cancel has been seen
to send a record request.

The result keeps apart what the UI read back, the HTTP statuses observed, whether the server operation succeeded and persistence
across navigation (storage and persistence are never established here; an explicit validation operation is reported separately). It grants nothing: no ready or trusted flag. A section holding another card
whose summary could be the same study is refused before anything is pressed; summaries are not proof that no duplicate exists.
"""
import hashlib
import re
from dataclasses import replace
from urllib.parse import urlsplit

from jobagent.filling import oracle_record_controller as C
from jobagent.filling.facts import Fact
from jobagent.tools import forms, oracle_backend, oracle_draft, oracle_validation
from jobagent.tools.portal_receipts import origin_of

KEYS = {role: key for key, role in C.EDITOR_KEYS["education"].items()}
ORDER = ("school", "degree", "field", "gpa", "graduated", "latest")
ASKED = {"school": "School", "degree": "Degree", "field": "Field of Study", "graduated": "graduated"}
SAVE_ITEMS = re.compile(r"/hcmRestApi/resources/(?:latest|\d{1,3}(?:\.\d{1,3}){1,4})/recruitingCECandidateEducationItems(/[^/]+)?")

_HOLD_ON = r"""() => {
  const w = window, p = HTMLFormElement.prototype;
  if (w.__jobagentWriteGuard || w.__jobagentRecordGuard) return null;
  const s = {attempts: [], submit: p.submit, request: p.requestSubmit};
  s.listener = e => { e.preventDefault(); e.stopImmediatePropagation(); s.attempts.push('submit event'); };
  w.addEventListener('submit', s.listener, true);
  s.own = function () { s.attempts.push('form.submit'); };
  s.ownRequest = function () { s.attempts.push('form.requestSubmit'); };
  p.submit = s.own; p.requestSubmit = s.ownRequest;
  w.__jobagentWriteGuard = s;
  return s;
}"""
_HOLD_OFF = r"""s => {
  const w = window, p = HTMLFormElement.prototype;
  const intact = w.__jobagentWriteGuard === s && p.submit === s.own && p.requestSubmit === s.ownRequest;
  w.removeEventListener('submit', s.listener, true);
  if (p.submit === s.own) p.submit = s.submit;
  if (p.requestSubmit === s.ownRequest) p.requestSubmit = s.request;
  if (w.__jobagentWriteGuard === s) delete w.__jobagentWriteGuard;
  return {attempts: s.attempts, intact};
}"""
_HOLD_OK = r"""s => window.__jobagentWriteGuard === s && HTMLFormElement.prototype.submit === s.own &&
  HTMLFormElement.prototype.requestSubmit === s.ownRequest && !s.attempts.length"""
_OWNED = r"""(e, [builder, id, radio]) => {
  if (!builder.isConnected || !builder.contains(e)) return false;
  if (!radio) return e.id === id;
  const groups = builder.querySelectorAll('ul[role=radiogroup]');
  return groups.length === 1 && groups[0].contains(e);
}"""
_SITE = r"""() => { const bases = Document.prototype.querySelectorAll.call(document, 'base');
  return bases.length ? Element.prototype.getAttribute.call(bases[0], 'data-sitenumber') : null; }"""
# Counts any input or change inside the held editor from the moment its values are read, and once there was one, stops any press of
# the held button before the portal acts: on the window ahead of later guards, and on the button itself after every window listener.
_TOUCH_ON = r"""([node, button]) => { const s = {count: 0, blocked: 0, node, button};
  s.seen = e => { if (e.target === s.node || (e.target instanceof Node && s.node.contains(e.target))) s.count++; };
  s.press = e => { if (s.count && e.composedPath().includes(s.button)) {
    e.preventDefault(); e.stopImmediatePropagation(); s.blocked++; } };
  for (const name of ['input', 'change']) window.addEventListener(name, s.seen, true);
  for (const name of ['pointerdown', 'mousedown', 'click']) {
    window.addEventListener(name, s.press, true); button.addEventListener(name, s.press, true); }
  return s; }"""
_TOUCH_OFF = r"""s => { for (const name of ['input', 'change']) window.removeEventListener(name, s.seen, true);
  for (const name of ['pointerdown', 'mousedown', 'click']) {
    window.removeEventListener(name, s.press, true); s.button.removeEventListener(name, s.press, true); }
  return s.count; }"""
_SECTIONS = r"""() => [...Document.prototype.querySelectorAll.call(document, 'apply-flow-block')]"""
_SECTION_TEXTS = r"""nodes => nodes.map(n => [Element.prototype.getAttribute.call(n, 'id') || '',
  (Object.getOwnPropertyDescriptor(Node.prototype, 'textContent').get.call(n) || '').replace(/\s+/g, ' ').trim()])"""
_SAME_NODES = r"""([a, b]) => a.length === b.length && a.every((n, i) => n === b[i] && n.isConnected)"""
_INVALID = r"""b => !!b.querySelector('[aria-invalid="true"], .input-row--invalid, .input-row--error')"""


# --- source questions -----------------------------------------------------------------------------------------------------------------

def _stated(role, fact) -> bool:
    if fact is None or not str(fact.value).strip():
        return False
    return role != "graduated" or C._text(fact.value) in C._YES | C._NO


def prepare(facts) -> dict:
    """What is missing before any browser action, for every sourced study: {"records", "questions", "problems", "latest"}.
    A question is bound to one source record and one role. Contradictory sources are problems; no question can settle them."""
    records, problems = C.source_records(facts, "education")
    questions = []
    for ident, row in records.items():
        name = " at ".join(row[r].value for r in ("degree", "school") if _stated(r, row.get(r))) or ident.rsplit("/", 2)[-1]
        for role in ASKED:
            if _stated(role, row.get(role)) or any(p.startswith(ident + ":") and f" {role} " in p for p in problems):
                continue
            ask = f"Did you complete {name}?" if role == "graduated" else f"What is the {ASKED[role].lower()} of this study ({name})?"
            questions.append({"id": f"{ident}/{role}", "record": ident, "role": role, "question": ask,
                              "options": ["Yes", "No"] if role == "graduated" else []})
    return {"records": sorted(records), "questions": questions, "problems": problems, "latest": C._latest(records)}


def answered(facts, spec: dict, answer: str) -> list:
    """The facts with the candidate's own answer to one question from `prepare`, bound to that record. A stated source value is
    never overridden. The answer is not written to any profile."""
    ident, role, text = spec.get("record"), spec.get("role"), str(answer).strip()
    records, _ = C.source_records(facts, "education")
    if role not in ASKED or ident not in records or spec.get("id") != f"{ident}/{role}":
        raise ValueError("not a question about a sourced study")
    if not text or "\n" in text or (role == "graduated" and text not in ("Yes", "No")):
        raise ValueError("not an answer to this question")
    if _stated(role, records[ident].get(role)):
        raise ValueError("the sources already state this")
    own = [f for f in facts if f.id.rpartition("/")[0] == ident]
    alias = ASKED[role].casefold()
    kept = [f for f in facts if not (f in own and not f.record and alias in {C._text(a) for a in f.aliases})]
    return kept + [Fact(f"{ident}/{role}", [ASKED[role]], text, "human", section=next(f.section for f in own if f.section))]


def _could_be(card, record, others) -> bool:
    """Whether another card's summary (title, subtitle; either may be shortened) could stand for this same study."""
    title, below = (C._text(card[1]).rstrip(" .\u2026"), C._text(card[2]).rstrip(" .\u2026"))

    def values(row, role):
        """Return normalized primary and variant values for a sourced field role."""
        fact = row.get(role)
        return [C._text(v) for v in [fact.value, *fact.variants] if C._text(v)] if fact else []

    def stands(shown, wanted):
        # whole words only ("ms" is not inside "systems"); a shortened summary counts when it is long enough to say something
        """Recognize whole sourced wording or a sufficiently long shortened caption."""
        return bool(shown) and any(re.search(r"(?<!\w)" + re.escape(w) + r"(?!\w)", shown) or (len(shown) >= 8 and w.startswith(shown))
                                   for w in wanted)
    school = stands(below, values(record, "school")) or stands(title, values(record, "school"))
    major = bool(title) and stands(title, values(record, "field"))
    degree = any(stands(x, values(record, "degree")) for x in (title, below) if x)
    if school:
        elsewhere = any(title in values(row, "field") and stands(below, values(row, "school")) for row in others)
        return major or degree or not elsewhere
    return not below and (major or degree)


def _operation(entry, hints, items=SAVE_ITEMS) -> bool:
    """An update of existing education items as documented: PATCH of one item, or POST of the collection in explicit upsert mode.
    A plain create, any other flag or an unreadable header stays unknown."""
    found = items.fullmatch(entry["path"])
    if not found:
        return False
    if entry["method"] == "PATCH":
        return bool(found[1]) and not hints
    return entry["method"] == "POST" and not found[1] and hints == {"upsert_mode": "true"}


def _validation_operation(entry, hints, items=SAVE_ITEMS) -> bool:
    """The site's own education validation mode, not permission for a create.

    The exact declared backend, request ownership and full response marker are
    checked separately. Unknown flags and method overrides stay refused.
    """
    found = items.fullmatch(entry["path"])
    return bool(found and hints == {"validation_mode": "Y"} and
                ((entry["method"] == "POST" and not found[1]) or (entry["method"] == "PATCH" and found[1])))


# --- the transaction ------------------------------------------------------------------------------------------------------------------

class _Halt(Exception):
    def __init__(self, state, reason):
        super().__init__(reason)
        self.state = state


class _Write:
    entity = "education"
    variant = "tiles"
    title = "Education"
    keys = KEYS
    order = ORDER
    save_items = SAVE_ITEMS
    items_kind = "education_items"
    validation_kind = "education_validation"
    classify_validation = staticmethod(oracle_validation.classify_education)

    def latest(self, records):
        """Return the uniquely most recent sourced study, or None when unsettled."""
        return C._latest(records)

    def could_be(self, card, record, others):
        """Check whether a closed card's captions could identify this sourced study."""
        return _could_be(card, record, others)

    def wanted(self, record, source_record, latest):
        """Build sourced study values with explicit graduated and latest selections."""
        values = {r: record[r].value for r in ("school", "degree", "field", "gpa") if r in record}
        values["graduated"] = "Yes" if C._text(record["graduated"].value) in C._YES else "No"
        values["latest"] = "Yes" if latest == source_record else "No"
        return values

    def changes(self, differences, wanted, operation, invalid):
        """Select differing roles and reselect school and degree catalogue entries."""
        return {d["role"] for d in differences} | {"school", "degree"}

    def __init__(self, page, posting, timeout_s):
        self.audit = C._Audit(page, posting, timeout_s, edit_activation="keyboard")
        self.audit.result["presses"]["save"] = 0
        self.page, self.posting, self.phase = page, posting, "edit"
        self.requests, self.objects, self.responses, self.completed = [], [], [], []
        self.backend = None
        self.draft_identity, self._site = None, ()

    # passive record of every non-read request of the whole transaction, also outside the short press windows
    def seen(self, request):
        """Observe a non-read request and classify only bound known operations.

        Args:
            request: Browser request emitted during this transaction. Its bounded
                shape and operation hints are recorded without retaining its body.
        """
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return
        hints = C._operation_hints(request)
        try:
            mode = request.headers.get("ora-irc-validation-mode")
            if mode is not None:
                hints["validation_mode"] = mode if mode in ("Y", "N") else "unrecognised"
        except Exception:
            hints["operation_hints_unavailable"] = True
        entry = {"phase": self.phase, "method": request.method, "resource": request.resource_type, **C._shape(request.url),
                 "body_keys": C._body_keys(request), **hints, "status": None, "failed": False}
        # Binding validation reads the DOM through Playwright. That call can
        # dispatch a fast response/failure callback before seen() returns.
        self.requests.append(entry)
        self.objects.append(request)
        self.responses.append(None)
        self.completed.append(False)
        if C._external_telemetry(request, hints, self.posting):
            entry["classification"] = "external_telemetry"
        elif _operation(entry, hints, self.save_items) or _validation_operation(entry, hints, self.save_items):
            # The exact API base is read and held from this document, never
            # inferred from a request, an asset URL or an Oraclecloud wildcard.
            expected = self.backend.origin if self.backend is not None else origin_of(self.page.url)
            current = self.backend is None or self.backend.valid()
            if current and origin_of(request.url) == expected:
                entry["classification"] = self.validation_kind if _validation_operation(entry, hints, self.save_items) else self.items_kind
        elif request.method == "PATCH" and not hints and "recruitingCEJobApplicationDrafts" in entry["path"]:
            self.recognise_draft(request, entry)

    # the application's own timed draft save
    def declared_site(self):
        """The BASE element's site number of the bound document; None when it declares none. Read once."""
        if self._site == ():
            self._site = (self.audit.frame.evaluate(_SITE),)
        return self._site[0]

    def recognise_draft(self, request, entry):
        """Label this request as the application draft only if its whole captured shape and one unchanging identity hold."""
        try:
            if self.backend is not None and not self.backend.valid():
                return
            expected = self.backend.origin if self.backend is not None else origin_of(self.page.url)
            posting = re.search(r"/job/([A-Za-z0-9_-]+)(?:/|$)", urlsplit(self.posting).path)
            shape = oracle_draft.read_draft_request(request.url, request.method, request.resource_type, request.post_data,
                                                    origin=expected, posting_id=posting[1] if posting else "")
            if shape is None:
                return
            declared = self.declared_site()
            if declared and shape["site"] != declared:
                return
            identity = hashlib.sha256(repr((shape["item"], shape["submission"], shape["flow"], shape["site"])).encode()).hexdigest()
            if self.draft_identity not in (None, identity):
                return
            self.draft_identity = identity
            entry["draft"] = {"identity_sha256": identity, "education_count": shape["education_count"]}
            entry["classification"] = "application_draft"
        except Exception:
            return                                       # stays unknown, and unknown blocks

    def _state_of(self, entry) -> str:
        """pending, accepted (finished with 2xx) or broken, for a recognised draft."""
        index = next(i for i, r in enumerate(self.requests) if r is entry)
        status = entry["status"]
        if entry["failed"] or status is not None and not 200 <= status < 300:
            return "broken"
        return "accepted" if status is not None and self.completed[index] else "pending"

    def drafts(self, *states) -> list:
        """Return recognised draft observations in one of the requested completion states."""
        return [r for r in self.requests if r.get("classification") == "application_draft" and self._state_of(r) in states]

    def await_drafts(self):
        """Wait, reading nothing and pressing nothing, for every recognised draft to be accepted; otherwise halt."""
        for _ in range(int(self.audit.timeout_s * 10)):
            if self.drafts("broken") or not self.drafts("pending"):
                break
            self.page.wait_for_timeout(100)
        if self.drafts("broken", "pending"):
            raise _Halt("draft_failed", "an application draft save failed or never finished; nothing more is done")

    def own_edit(self, block_id, tile_id, before, guard):
        """The audit's own Edit press. Its halt is lifted only when everything it saw was an accepted draft or telemetry."""
        audit = self.audit
        sent, seen = len(self.requests), len(audit.result["requests"])
        presses = audit.result['presses']['edit']
        try:
            editor, halt = audit.open_editor(block_id, tile_id, before)
        except C._Stop as stop:
            # Focusing the button can coincide with Oracle's timed draft save.
            # This particular stop occurs BEFORE Enter. Wait for our own fully
            # bound draft, then rebind/recheck the action once, without replaying
            # any Edit. Unknown requests and failed/pending drafts still stop.
            focus_write = str(stop) == 'focusing the Edit sent a request other than a read; Enter was not pressed'
            transient_action = str(stop) == 'the mapped action is no longer the authored one'
            if (not (focus_write or transient_action) or
                    audit.result['presses']['edit'] != presses):
                raise
            self.page.wait_for_timeout(150)
            self.intact(guard)
            new_writes = [r for r in self.requests[sent:] if r.get('classification') != 'external_telemetry']
            if ((focus_write or new_writes) and not self.only_completed_drafts(sent, seen)):
                raise
            editor, halt = audit.open_editor(block_id, tile_id, before)
        if not halt:
            return editor, halt
        self.intact(guard)                                                       # waits for the drafts, then rechecks the hold
        if not self.only_completed_drafts(sent, seen):
            return editor, halt
        audit.gate()
        editor = audit.block(block_id)["editor"]
        if not editor or not editor["pinned"] or editor["active_tile_id"] != tile_id:
            raise _Halt("stopped", "the editor changed while its draft save was awaited")
        audit.pinned(block_id, tile_id)
        audit.settled = len(audit.result["requests"])
        return editor, ""

    def only_completed_drafts(self, sent, seen):
        """Check that recent non-telemetry writes are accepted bound draft saves.

        Args:
            sent: Starting index in this writer's passive request observations.
            seen: Starting index in the audit's guarded request observations.

        Returns:
            Whether at least one matching draft finished successfully and all observed
            guarded writes can be accounted for by those draft PATCH requests.
        """
        audit = self.audit
        mine = [r for r in self.requests[sent:] if r.get("classification") != "external_telemetry"]
        watched = [r for r in audit.result["requests"][seen:] if r.get("classification") != "external_telemetry"]
        return bool(mine and all(r.get('classification') == 'application_draft' and self._state_of(r) == 'accepted' for r in mine)
                    and len(watched) <= len(mine) and all(r['method'] == 'PATCH' for r in watched))

    def answered(self, response):
        """Attach status and response handles to this transaction's observed requests."""
        for index, (request, entry) in enumerate(zip(self.objects, self.requests)):
            if response.request == request:
                entry["status"] = response.status
                self.responses[index] = response

    def finished(self, done):
        """The request's response body has fully arrived. Only a flag: nothing is read inside the callback."""
        for index, request in enumerate(self.objects):
            if done == request:
                self.completed[index] = True

    def unfinished_validation(self, entry) -> bool:
        """Whether this tracked validation is still waiting for its response body."""
        index = next(i for i, r in enumerate(self.requests) if r is entry)
        return entry.get("classification") == self.validation_kind and not self.completed[index] and not entry["failed"]

    def broke(self, failed):
        """Mark an observed browser request as failed without treating it as accepted."""
        for request, entry in zip(self.objects, self.requests):
            if failed == request:
                entry["failed"] = True

    def foreign(self):
        """Everything not accounted for. A recognised draft leaves this list only once it has finished with a 2xx status."""
        return [r for r in self.requests if r.get("classification") != "external_telemetry" and not (
            r.get("classification") == "application_draft" and self._state_of(r) == "accepted")]

    def verdict(self, phase: str = "save") -> str:
        """Separate Oracle's explicit validation response from an actual HTTP update.

        Bodies are read only after dispatch has settled, never inside a response
        callback. A validation marker grants no storage or persistence proof.
        """
        mine = [r for r in self.foreign() if r["phase"] == phase]
        if any(r.get("classification") not in (self.items_kind, self.validation_kind) for r in mine):
            return "unknown"
        if any(r["failed"] for r in mine):
            return "failed"
        validations = [r for r in mine if r.get("classification") == self.validation_kind]
        if validations:
            if len(mine) != 1:
                return "unknown"
            entry = validations[0]
            response = self.responses[next(i for i, r in enumerate(self.requests) if r is entry)]
            if response is None or self.unfinished_validation(entry):       # an unfinished body is never read: that could not end
                return "unknown"
            try:
                verdict = self.classify_validation(entry.get("validation_mode"), entry["status"], response.text())
            except Exception as exc:
                entry["validation_body_error"] = type(exc).__name__
                return "unknown"
            entry["validation_result"] = verdict
            return "validation_passed" if verdict == "validation_passed" else "failed" if verdict == "rejected" else "unknown"
        if any((r["status"] or 0) >= 400 for r in mine):
            return "failed"
        if any(not r["status"] or not 200 <= r["status"] < 300 for r in mine):
            return "unknown"
        return "http_2xx" if mine else "none_observed"

    def settle(self):
        """Wait within the audit budget for pending writes and a quiet request interval."""
        until, quiet, count = self.audit.timeout_s * 10, 0, -1
        for _ in range(int(until)):
            pending = [r for r in self.foreign() if r["status"] is None and not r["failed"] or self.unfinished_validation(r)
                       or r.get("classification") == "application_draft" and self._state_of(r) == "pending"]
            quiet = quiet + 1 if not pending and len(self.requests) == count else 0
            count = len(self.requests)
            if quiet >= 10:
                return
            self.page.wait_for_timeout(100)

    # the held editor
    def held(self, block_id, tile_id, node):
        """Revalidate the application, pinned card, and exact live editor node.

        Args:
            block_id: Identifier of the pinned collection.
            tile_id: Identifier of the pinned record card.
            node: Original held editor element handle.

        Returns:
            The current mapper description of the same active editor.

        Raises:
            _Halt: The editor is absent, belongs to another record, or was replaced.
        """
        self.audit.gate()
        self.audit.pinned(block_id, tile_id)
        editor = self.audit.block(block_id)["editor"]
        if not editor or not editor["pinned"] or editor["active_tile_id"] != tile_id:
            raise _Halt("stopped", "the editor changed, or is no longer the pinned editor of this card")
        if not self.audit.frame.evaluate("([a, b]) => a === b && a.isConnected", [node, self.audit.node(block_id, tile_id, "editor")]):
            raise _Halt("stopped", "the editor was replaced")
        return editor

    def control(self, editor, node, role):
        """(view, reader field) of the one control the held editor declares for this role."""
        declared = [f for f in editor["fields"] if f["key"] == self.keys[role]]
        if len(declared) != 1 or declared[0]["disabled"]:
            raise _Halt("entry_failed", f"the editor has no single usable {role} control")
        view, found = forms.read_page(self.page), []
        for f in view.fields:
            if view.frames[f.frame] != self.audit.frame:
                continue
            try:
                if forms.locate(view, f).first.evaluate(_OWNED, [node, declared[0]["id"], declared[0]["kind"] == "radio"], timeout=2000):
                    found.append(f)
            except Exception:
                continue
        if len(found) != 1:
            raise _Halt("entry_failed", f"the form reader does not see exactly one {role} control in this editor ({len(found)})")
        return view, found[0]

    def intact(self, guard):
        """No draft save is outstanding, the transaction's submit hold is still ours and nothing has tried to submit."""
        self.await_drafts()
        try:
            ok = self.audit.frame.evaluate(_HOLD_OK, guard) and not self.audit.result["submit_attempts"]
        except Exception:
            ok = False
        if not ok:
            raise _Halt("guard_failed", "a form submission was attempted, or the submit hold was lost; nothing more is done")
        if self.backend is not None and not self.backend.valid():
            raise _Halt("backend_changed", "the pinned API-base declaration changed; nothing more is done")

    def reading(self, editor, record, is_latest, result, records, source_record):
        """Compare editor values with source facts and require unique attribution.

        Args:
            editor: Current mapped editor and its declared fields.
            record: Source facts expected in this editor.
            is_latest: Whether this is the latest sourced study, or None if unknown.
            result: Mutable report receiving differences and unreadable-role details.
            records: All source records used to check unique attribution.
            source_record: Expected source-record ID.

        Returns:
            Whether every readable role matches and identifies only this source record.
        """
        values, unreadable = C.readback(self.entity, editor["fields"])
        differences, unknown = C.compare(self.entity, values, record, is_latest)
        result["differences"], result["unknown"] = differences, unknown + unreadable
        return (not differences and not unknown and not unreadable and
                [i for i, row in records.items() if C._identifies(self.entity, values, row)] == [source_record])

    def enter(self, block_id, tile_id, node, role, fact, want):
        """Fill one owned field, resolving school and degree from sourced wording.

        Args:
            block_id: Pinned collection identifier.
            tile_id: Pinned record-card identifier.
            node: Held editor node used to bind the control.
            role: Field role to fill.
            fact: Source fact and declared variants for catalogue resolution.
            want: Desired sourced field value.

        Raises:
            _Halt: The field cannot be uniquely located or safely filled.
        """
        view, f = self.control(self.held(block_id, tile_id, node), node, role)
        extra = {}
        if role in ("school", "degree"):
            same = C._degree_same if role == "degree" else C._school_same

            def resolve(options):
                """Choose one primary source option before trying its declared variants."""
                for source in (replace(fact, variants=[]), fact):          # the primary wording first, then declared variants
                    hits = [o for o in options if same(o, source)]
                    if len(hits) == 1:
                        return hits[0]
                    if hits:
                        return None
                return None
            f = replace(f, value="", invalid=False)                        # a shown caption proves no catalogue choice: pick again
            extra = {"alternatives": tuple(fact.variants), "option_resolver": resolve}
        try:
            forms.fill_field(self.page, view, f, want, {}, strict=True, **extra)
        except Exception as exc:
            raise _Halt("entry_failed", f"{role} could not be entered ({type(exc).__name__})")
        self.page.wait_for_timeout(150)

    def run(self, facts, tile_id, source_record, result, operation="correct"):
        """``operation``: correct, force_save (re-pick and Save even when matching), check (never change) or close (check, then
        one Cancel of a source-matching editor)."""
        audit = self.audit
        records, _ = C.source_records(facts, self.entity)
        record, latest = records[source_record], self.latest(records)
        blocks = [b for b in audit.bind() if b["entity"] == self.title and b["variant"] == self.variant]
        if len(blocks) != 1 or blocks[0]["problems"] or tile_id not in [r["tile_id"] for r in blocks[0]["records"]]:
            raise _Halt("refused", "that card is not in one clean Education section")
        block_id, before = blocks[0]["block_id"], audit.cards(blocks[0])
        others = [row for ident, row in records.items() if ident != source_record]
        if any(card[0] != tile_id and self.could_be(card, record, others) for card in before):
            raise _Halt("ambiguous_cards", "another card in this section could be the same study; nothing is pressed")
        invalid_card = next(r["invalid"] for r in blocks[0]["records"] if r["tile_id"] == tile_id)
        try:
            self.backend = oracle_backend.bind(audit.frame, self.posting)
        except oracle_backend.Error:
            raise _Halt("refused", "the page's API-base declaration is malformed or does not belong to this application") from None
        result["backend_origin"] = self.backend.origin if self.backend is not None else None
        guard = audit.frame.evaluate_handle(_HOLD_ON)
        if not guard.evaluate("s => !!s"):
            raise _Halt("refused", "another guard is already installed")
        self.transaction_guard = guard
        snapshot = None
        try:
            snapshot = self.sections(block_id) if operation in ("close", "repair_close") else None
            editor, halt = self.own_edit(block_id, tile_id, before, guard)
            self.intact(guard)  # a draft can start after Edit's short watcher has closed
            if halt or self.foreign():
                raise _Halt("request_blocked", halt or "a request other than a read followed Edit")
            if editor["active_tile_id"] != tile_id:
                raise _Halt("refused", "another record's editor opened; nothing was typed and it is left open")
            node, _ = audit.hold_editor(block_id, editor)
            values, unreadable = C.readback(self.entity, editor["fields"])
            if [i for i, row in records.items() if C._identifies(self.entity, values, row)] != [source_record]:
                raise _Halt("refused", "the saved record does not identify exactly that source record; nothing was typed, "
                                       "and the editor is left open")
            differences, unknown = C.compare(self.entity, values, record, latest == source_record)
            unknown += [u for u in unreadable if u.startswith("unrecognised")]
            result["differences"], result["unknown"] = differences, unknown
            if unknown:
                raise _Halt("refused", "the editor holds something the sources cannot settle; nothing was typed")
            if operation in ("check", "close") and (differences or invalid_card):
                self.held(block_id, tile_id, node)
                self.intact(guard)
                result.update(state="differences_found_editor_open", ui_readback="different_or_invalid",
                              reason="the check-only inspection found differences or an invalid card; nothing was typed or saved")
                return
            if operation == "close" or operation == "repair_close" and not differences and not invalid_card:
                if unreadable:
                    raise _Halt("refused", "the editor holds something the sources cannot settle; nothing was typed")
                self.close_matching(guard, block_id, tile_id, node, record, records, source_record, latest, result, blocks[0], snapshot)
                return
            if not differences and not invalid_card and operation != "force_save":
                self.held(block_id, tile_id, node)
                self.intact(guard)
                result.update(state="matching_editor_open", ui_readback="matched_in_open_editor")
                return
            wanted = self.wanted(record, source_record, latest)
            changed = self.changes(differences, wanted, operation, invalid_card)
            self.phase = "typing"
            for role in self.order:
                if role in changed and role in wanted:
                    self.intact(guard)
                    self.enter(block_id, tile_id, node, role, record.get(role), wanted[role])
                    self.intact(guard)
                    if self.foreign():
                        raise _Halt("request_blocked", "a request other than a read was sent while typing; nothing is saved")
            self.commit(guard, block_id, tile_id, node, record, records, source_record, latest, result, before)
            if operation == "repair_close":
                self.finish(guard, block_id, record, records, source_record, latest, result)
                self.unchanged(snapshot, block_id, "after")
        finally:
            try:
                state = audit.frame.evaluate(_HOLD_OFF, guard)
            except Exception:
                state = {"attempts": ["unreadable: the document changed"], "intact": False}
            result["submit_attempts"] += state["attempts"] + ([] if state["intact"] else ["the transaction guard changed"])
            if not state["intact"] or state["attempts"]:
                result["guard_lost_or_submission_attempted"] = True
            if snapshot is not None:
                try:
                    snapshot["nodes"].dispose()
                except Exception:
                    pass

    def sections(self, target: str) -> dict:
        """Every section node on the page and, for all but the target, what is observed in it: its text and its mapped shape.
        Observation only: it says nothing about whether an unrecognised section is right or stored."""
        audit = self.audit
        nodes = audit.frame.evaluate_handle(_SECTIONS)
        texts = audit.frame.evaluate(_SECTION_TEXTS, nodes)
        mapped = {b["block_id"]: (b["entity"], b["variant"], b["required"], bool(b.get("empty_declared")), b["editor"] is None,
                                  tuple(b["problems"]), tuple((r["tile_id"], r["title"], r["subtitle"], r["invalid"]) for r in b["records"]))
                  for b in audit.mapped()["blocks"]}
        return {"nodes": nodes, "ids": [i for i, _ in texts], "texts": [t for i, t in texts if i != target],
                "mapped": {k: v for k, v in mapped.items() if k != target}, "listed": sorted(mapped)}

    def unchanged(self, snapshot: dict, target: str, when: str):
        """Halt unless every section node is the same one and every other section is observed exactly as before."""
        now = self.sections(target)
        try:
            same = (self.audit.frame.evaluate(_SAME_NODES, [snapshot["nodes"], now["nodes"]]) and
                    all(now[k] == snapshot[k] for k in ("ids", "texts", "mapped", "listed")))
        finally:
            now["nodes"].dispose()
        for block_id, shape in snapshot["mapped"].items():
            if same:
                for ident, *_ in shape[-1]:
                    self.audit.pinned(block_id, ident)
        if not same:
            raise _Halt("request_blocked" if when == "before" else "close_outcome_unknown",
                        "another section changed, appeared or disappeared; " +
                        ("Cancel was not pressed" if when == "before" else "Cancel was pressed once and nothing more is"))

    def close_matching(self, guard, block_id, tile_id, node, record, records, source_record, latest, result, section, snapshot):
        """One Cancel of the held editor, only after reading it again as exactly the source record with nothing touched since.
        Success needs the editor gone, every card unchanged and exactly one completed validation reply for that Cancel."""
        audit = self.audit
        before = audit.cards(section)
        invalid = {r["tile_id"]: r["invalid"] for r in section["records"]}
        _, fingerprint = audit.hold_editor(block_id, self.held(block_id, tile_id, node))
        button = audit.node(block_id, tile_id, "cancel")
        touched = audit.frame.evaluate_handle(_TOUCH_ON, [node, button])
        try:
            editor = self.held(block_id, tile_id, node)
            held_node, now = audit.hold_editor(block_id, editor)
            if now != fingerprint or not self.reading(editor, record, latest == source_record, result, records, source_record):
                raise _Halt("close_refused", "the editor no longer reads as the source record; Cancel was not pressed")
            if node.evaluate(_INVALID):
                raise _Halt("close_refused", "a field is marked invalid; Cancel was not pressed")
            result["ui_readback"] = "matched_before_cancel"
            audit.pinned(block_id, tile_id)
            self.unchanged(snapshot, block_id, "before")
            self.intact(guard)
            if self.foreign():
                raise _Halt("request_blocked", "a request other than a read was sent before Cancel; Cancel was not pressed")
            if touched.evaluate("s => s.count"):
                raise _Halt("close_refused", "something was typed or changed in the editor after it was read; Cancel was not pressed")
            self.phase = "cancel"
            try:
                after = audit.press_footer("cancel", block_id, editor, held_node, now)
            except C._Stop as stop:
                self.untouched_press(touched, result)
                state = "close_outcome_unknown" if audit.result["presses"]["cancel"] else "close_refused"
                raise _Halt(state, str(stop))
            self.untouched_press(touched, result)
            self.settle()
            result["close_server"] = self.verdict("cancel")
            self.intact(guard)
            if result["close_server"] == "failed":
                raise _Halt("close_failed", "Cancel was pressed once, but its observed reply does not accept it; nothing more is pressed")
            if result["close_server"] != "validation_passed" or len(self.foreign()) != 1:
                raise _Halt("close_outcome_unknown", "Cancel was pressed once without exactly one matching validation reply")
            if after["editor"] is not None:
                raise _Halt("close_outcome_unknown", "the editor did not close after its Cancel; it was not pressed again")
            closed = audit.wait(block_id, lambda b: not b["editor"] and len(b["records"]) == len(before))
            if (closed["editor"] or closed["problems"] or audit.cards(closed) != before or
                    {r["tile_id"]: r["invalid"] for r in closed["records"]} != invalid):
                raise _Halt("close_outcome_unknown", "after Cancel the record cards are not exactly as they were")
            for ident, _, _ in before:
                audit.pinned(block_id, ident)
            self.unchanged(snapshot, block_id, "after")
            self.untouched_press(touched, result)
            result["state"] = "matching_editor_closed"
        finally:
            try:
                touched.evaluate(_TOUCH_OFF)
            except Exception:
                pass

    def untouched_press(self, touched, result):
        """Nothing was typed or changed in the held editor while or after Cancel was pressed; otherwise no unchanged close is
        claimed (a press that followed such a change was stopped before the portal acted on it)."""
        try:
            count = touched.evaluate("s => s.count")
        except Exception:
            raise _Halt("close_outcome_unknown", "whether the editor was touched during Cancel can no longer be read") from None
        if count:
            result["ui_readback"] = "touched_during_cancel"
            raise _Halt("close_outcome_unknown", "something was typed or changed in the editor while Cancel was pressed; nothing "
                                                 "unchanged is claimed")

    def commit(self, guard, block_id, tile_id, node, record, records, source_record, latest, result, before, require=()):
        """From a fully typed editor: read it all back, press its own Save once, then reopen and read the saved card once.
        ``require`` names the only server verdicts after which the card is reopened (any accepted one when empty)."""
        audit = self.audit
        editor = self.held(block_id, tile_id, node)
        node_now, fingerprint = audit.hold_editor(block_id, editor)
        values, unreadable = C.readback(self.entity, editor["fields"])
        differences, unknown = C.compare(self.entity, values, record, latest == source_record)
        result["differences"], result["unknown"] = differences, unknown + unreadable
        if differences or unknown or unreadable or node_now.evaluate(_INVALID):
            raise _Halt("entry_failed", "the typed editor does not read back as the source record, or a field is invalid; "
                                        "Save was not pressed")
        self.intact(guard)
        if self.foreign():
            raise _Halt("request_blocked", "a request was sent before Save; Save was not pressed")
        self.held(block_id, tile_id, node)
        self.intact(guard)
        self.phase = "save"
        after = audit.press_footer("save", block_id, editor, node_now, fingerprint)
        self.settle()
        result["server"] = self.verdict()
        if result["server"] == "validation_passed":
            result["server_operation"] = "validation_only"
        self.intact(guard)
        if after["editor"] is not None:
            raise _Halt("save_not_accepted", "the editor did not close after one Save; it was not pressed again")
        if result["server"] in ("failed", "unknown"):
            raise _Halt("save_response_" + result["server"], "the editor closed, but the observed server response does not "
                                                              "accept the change; nothing is reopened or pressed again")
        if require and result["server"] not in require:
            raise _Halt("save_not_validated", "the editor closed without the required validation answer; nothing is reopened")
        saved = self.saved_card(block_id, tile_id, before)
        self.saved_closed_section = self.audit.block(block_id)   # this transaction's actual closed cards, before the owned reopen
        result["saved_tile_id"] = saved
        audit.settled = len(audit.result["requests"])
        self.phase = "readback"
        sent = len(self.requests)
        editor, halt = self.own_edit(block_id, saved, audit.cards(audit.block(block_id)), guard)
        if editor["active_tile_id"] != saved:
            raise _Halt("readback_mismatch", "another record's editor opened for the check; it is left open")
        if not halt:
            node, _ = audit.hold_editor(block_id, editor)
            self.held(block_id, saved, node)
        matched = self.reading(editor, record, latest == source_record, result, records, source_record)
        result["ui_readback"] = "matched_on_reopen" if matched else "mismatch_on_reopen"
        self.settle()
        self.intact(guard)
        if not matched:
            raise _Halt("readback_mismatch", "the reopened record is not the source record; it is left open")
        if halt or any(r is later for r in self.foreign() for later in self.requests[sent:]):
            raise _Halt("readback_matched_but_request_followed", "the record read back as the source, but reopening it sent "
                                                                 "a request other than a read")
        result["state"] = "saved_reopen_matched_editor_open"

    def saved_card(self, block_id, tile_id, before):
        """The one card that now stands for the saved record; every other card must be the same node with the same text."""
        block = self.audit.wait(block_id, lambda b: not b["editor"] and len(b["records"]) == len(before))
        now = self.audit.cards(block)
        others = [c for c in before if c[0] != tile_id]
        new = [c[0] for c in now if c[0] not in {o[0] for o in others}]
        if block["editor"] or block["problems"] or len(now) != len(before) or any(c not in now for c in others) or len(new) != 1:
            raise _Halt("saved_unverified", "after Save the other records are not exactly as before with one attributable card")
        for ident, _, _ in others:
            self.audit.pinned(block_id, ident)
        if next(r["invalid"] for r in block["records"] if r["tile_id"] == new[0]):
            raise _Halt("saved_unverified", "the portal marks the saved card as invalid")
        self.audit.nodes[(block_id, new[0])] = self.audit.node(block_id, new[0], "tile")
        return new[0]


def correct(page, facts, *, posting: str, tile_id: str, source_record: str, timeout_s: float = 8.0,
            save_matching: bool = False, check_only: bool = False) -> dict:
    """Correct the education card `tile_id` to the source record `source_record`; neither id grants anything by itself.

    ``save_matching`` explicitly requests catalogue re-selection and one local
    Save even when the visible values already match. It grants no authority:
    source identity, complete facts, ownership and all dispatch guards still
    apply. False keeps a matching editor read-only and open.

    ``check_only`` opens and inspects the held record but never changes answers
    or presses Save, including when differences or an invalid card are found.
    It cannot be combined with ``save_matching``.

    Returns a private result: ``state`` is one of needs_source, refused, ambiguous_cards, matching_editor_open, entry_failed,
    request_blocked, guard_failed, backend_changed, save_not_accepted, save_response_failed, save_response_unknown, saved_unverified,
    readback_mismatch, readback_matched_but_request_followed, saved_reopen_matched_editor_open, save_outcome_unknown, differences_found_editor_open or stopped.
    ``server`` is not_observed, none_observed, http_2xx, validation_passed, failed or unknown. ``server_operation`` is
    validation_only for the exact Oracle validation marker, otherwise not_established. ``persistence`` is always not_established. Save is pressed at most once per call; Cancel never (only `inspect_and_close` presses it).
    """
    if check_only and save_matching:
        raise ValueError("check_only cannot be combined with save_matching")
    operation = "check" if check_only else "force_save" if save_matching else "correct"
    return _operate(page, facts, posting, tile_id, source_record, timeout_s, operation)


def inspect_and_close(page, facts, *, posting: str, tile_id: str, source_record: str, timeout_s: float = 8.0) -> dict:
    """OFF EVERY DEFAULT PATH: open the education card `tile_id` and, only when it reads completely as `source_record`, close it
    with its own Cancel, once. Nothing is typed, saved, added or deleted, and no earlier result is accepted as permission.

    Besides the states of a check: close_refused, close_failed, close_outcome_unknown and matching_editor_closed. ``close_server``
    is the verdict on Cancel's own validation reply and never counts as a Save; ``ui_readback`` is matched_before_cancel because
    nothing is read again afterwards. Other sections are only observed to be preserved, not judged. The portal's real Cancel
    protocol is not yet established by this code.
    """
    return _operate(page, facts, posting, tile_id, source_record, timeout_s, "close")


def _operate(page, facts, posting, tile_id, source_record, timeout_s, operation, *, writer_type=None, source_preparer=None) -> dict:
    result = {"state": "stopped", "reason": "", "source_record": source_record, "tile_id": tile_id, "saved_tile_id": None,
              "questions": [], "differences": [], "unknown": [], "ui_readback": "not_attempted", "server": "not_observed",
              "server_operation": "not_established", "persistence": "not_established", "presses": {"edit": 0, "save": 0, "cancel": 0}, "editor_left_open": False,
              "requests": [], "responses_note": "status is null when none arrived while observing", "submit_attempts": []}
    ready = (source_preparer or prepare)(facts)
    result["questions"] = ready["questions"]
    if source_record not in ready["records"]:
        result.update(state="refused", reason="that is not a sourced study")
    elif any(q["record"] == source_record for q in ready["questions"]):
        result.update(state="needs_source", reason="the sources do not state every component of this study")
    elif any(p.startswith(source_record + ":") for p in ready["problems"]):
        result.update(state="refused", reason="the sources of this study contradict each other")
    elif (writer_type or _Write).entity == "education" and ready["latest"] is None:
        result.update(state="refused", reason="the source dates do not settle which study is most recent")
    if result["reason"]:
        return result
    if operation == "close":
        result["close_server"] = "not_observed"
    write = (writer_type or _Write)(page, posting, timeout_s)
    page.on("request", write.seen)
    page.on("response", write.answered)
    page.on("requestfinished", write.finished)
    page.on("requestfailed", write.broke)
    try:
        write.run(facts, tile_id, source_record, result, operation=operation)
    except _Halt as halt:
        result.update(state=halt.state, reason=str(halt))
    except C._Stop as stop:
        result.update(state="save_outcome_unknown" if write.audit.result["presses"]["save"] else "stopped", reason=str(stop))
    except Exception as exc:
        result.update(state="save_outcome_unknown" if write.audit.result["presses"]["save"] else "stopped",
                      reason=f"the correction failed ({type(exc).__name__})")
    finally:
        page.remove_listener("request", write.seen)
        page.remove_listener("response", write.answered)
        page.remove_listener("requestfinished", write.finished)
        page.remove_listener("requestfailed", write.broke)
        if write.backend is not None:
            write.backend.close()
        if write.audit.result["presses"]["cancel"] and result.get("close_server") == "not_observed":
            result["close_server"] = write.verdict("cancel")
        if write.audit.result["presses"]["cancel"] and result["state"] in ("stopped", "save_outcome_unknown"):
            result["state"] = "close_outcome_unknown"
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
        if result.pop("guard_lost_or_submission_attempted", False) or write.audit.result["submit_attempts"]:
            if result["state"] != "guard_failed":                         # no readback outweighs a lost hold or an attempt
                result.update(state="guard_failed", reason="a form submission was attempted, or a submit hold was lost: "
                                                           + (result["reason"] or result["state"]))
        result["requests"] = write.requests
    return result
