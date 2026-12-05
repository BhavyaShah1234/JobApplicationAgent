"""One existing Oracle Experience record, using the shared guarded writer. Off default; no Add, Cancel, Next or Submit."""
import calendar
import re
from dataclasses import replace

from jobagent.filling import oracle_record_controller as C
from jobagent.filling import oracle_record_writer as W
from jobagent.tools import forms, oracle_validation

ITEMS = re.compile(r"/hcmRestApi/resources/(?:latest|\d{1,3}(?:\.\d{1,3}){1,4})/recruitingCECandidatePreviousExpItems(/[^/]+)?")


def prepare(facts):
    """Source records and missing required facts before any UI action. Dates need months/years; current follows the sourced end."""
    records, problems = C.source_records(facts, "experience")
    questions = []
    for ident, row in records.items():
        for role in ("company", "title", "start", "end"):
            fact = row.get(role)
            value = str(fact.value).strip() if fact is not None else ""
            ongoing = role == "end" and C._text(value) in C.sdk_records.ONGOING
            if not value or role in ("start", "end") and not ongoing and C._month(value) is None:
                questions.append({"id": ident + "/" + role, "record": ident, "role": role,
                                  "question": "Provide the sourced " + role + " for this employment record", "options": []})
    return {"records": sorted(records), "questions": questions, "problems": problems, "latest": None}


class _Experience(W._Write):
    entity = "experience"
    title = "Experience"
    keys = {role: key for key, role in C.EDITOR_KEYS["experience"].items()}
    order = ("company", "title", "current", "start", "end")
    save_items = ITEMS
    items_kind = "experience_items"
    validation_kind = "experience_validation"
    classify_validation = staticmethod(oracle_validation.classify_experience)

    def latest(self, records):
        """Return None because employment records do not use a latest-study flag."""
        return None

    def could_be(self, card, record, others):
        # Summaries cannot disambiguate repeated roles at the same company by dates; refuse rather than assume which is which.
        """Check whether both employment captions fit this record's source text.

        Args:
            card: Tile ID, displayed job title, and displayed company caption.
            record: Sourced employment facts, including company and title.
            others: Other source records, unused by this caption-only policy.

        Returns:
            Whether both captions match sourced wording or an allowed truncation.
        """
        title, company = (C._text(v).rstrip(" .\u2026") for v in card[1:])
        def summary(shown, fact):
            """Match a nonempty caption to a sourced value or its declared variants."""
            return bool(shown and fact) and any(
                shown == C._text(v) or len(shown) >= 8 and C._text(v).startswith(shown) or
                bool(C._text(v) and re.search(r"(?<!\w)" + re.escape(C._text(v)) + r"(?!\w)", shown))
                for v in [fact.value, *fact.variants])
        return summary(company, record.get("company")) and summary(title, record.get("title"))

    def wanted(self, record, source_record, latest):
        """Build employment values, deriving current status only from the sourced end.

        Args:
            record: Sourced company, title, start, and end facts.
            source_record: Source ID accepted for writer-policy compatibility.
            latest: Unused latest-study marker accepted by the shared writer.

        Returns:
            Field values with an end date only when the job is not ongoing.
        """
        ongoing = C._text(record["end"].value) in C.sdk_records.ONGOING
        values = {role: record[role].value for role in ("company", "title", "start")}
        values["current"] = "Yes" if ongoing else "No"
        if not ongoing:
            values["end"] = record["end"].value
        return values

    def changes(self, differences, wanted, operation, invalid):
        """Select all roles for forced or invalid saves, otherwise differing roles."""
        return set(wanted) if operation == "force_save" or invalid else {d["role"] for d in differences}

    def part_control(self, block_id, tile_id, node, role, part):
        """Find one usable native month or year control in the held date field.

        Args:
            block_id: Pinned Experience collection identifier.
            tile_id: Pinned employment card identifier.
            node: Held editor node used to verify field ownership.
            role: Start or end date role.
            part: Month or year component to locate.

        Returns:
            The current form view and its uniquely owned component field.

        Raises:
            W._Halt: The authored date pair or reader control is ambiguous or unusable.
        """
        editor = self.held(block_id, tile_id, node)
        declared = [f for f in editor["fields"] if f["key"] == self.keys[role] and f["kind"] == "month_year"]
        if len(declared) != 1:
            raise W._Halt("entry_failed", "the date is not one authored month/year pair")
        selected = [p for p in declared[0]["parts"] if p["part"] == part and not p["disabled"]]
        if len(selected) != 1:
            raise W._Halt("entry_failed", "the date has no single usable " + part)
        view = forms.read_page(self.page)
        found = []
        for field in view.fields:
            if view.frames[field.frame] != self.audit.frame:
                continue
            try:
                owned = forms.locate(view, field).first.evaluate(W._OWNED, [node, selected[0]["id"], False], timeout=2000)
            except Exception:
                continue
            if owned:
                found.append(field)
        if len(found) != 1:
            raise W._Halt("entry_failed", "the reader has no single bound " + part + " control")
        return view, found[0]

    def enter(self, block_id, tile_id, node, role, fact, want):
        """Enter a sourced value, selecting both native components for date pairs.

        Args:
            block_id: Pinned Experience collection identifier.
            tile_id: Pinned employment card identifier.
            node: Held editor node whose identity must remain unchanged.
            role: Employment field role being entered.
            fact: Source fact used by the shared writer for non-date roles.
            want: Desired sourced field value, including a parseable month/year date.

        Raises:
            W._Halt: Source parsing, control selection, or request accounting fails.
        """
        if role not in ("start", "end"):
            return super().enter(block_id, tile_id, node, role, fact, want)
        parsed = C._month(want)
        if parsed is None:
            raise W._Halt("entry_failed", "a source date has no valid month/year")
        values = {"year": parsed[:4], "month": calendar.month_name[int(parsed[5:])]}
        for part in ("year", "month"):
            self.intact(self.transaction_guard)
            if self.foreign():
                raise W._Halt("request_blocked", "an unaccounted request preceded a date part")
            view, field = self.part_control(block_id, tile_id, node, role, part)
            # Entry of a date pair must select both native catalogue values; displayed text alone proves no selection.
            field = replace(field, value="", invalid=False)
            try:
                forms.fill_field(self.page, view, field, values[part], {}, strict=True)
            except Exception as exc:
                raise W._Halt("entry_failed", part + " could not be selected (" + type(exc).__name__ + ")") from None
            self.page.wait_for_timeout(150)
            self.held(block_id, tile_id, node)
            self.intact(self.transaction_guard)
            if self.foreign():
                raise W._Halt("request_blocked", "an unaccounted request followed a date part")


def correct(page, facts, *, posting, tile_id, source_record, timeout_s=8.0, save_matching=False, check_only=False):
    """Correct/read one currently source-identifiable employment card. One Save and reopen at most; never creates a record.

    check_only permits only Edit/read and leaves the editor open, even if values differ. No existing editor or old result is authority.
    """
    if check_only and save_matching:
        raise ValueError("check_only cannot force Save")
    operation = "check" if check_only else "force_save" if save_matching else "correct"
    return W._operate(page, facts, posting, tile_id, source_record, timeout_s, operation,
                      writer_type=_Experience, source_preparer=prepare)


# Reuse the same one-Add intent and old-card preservation machinery; field entry is the Experience policy above.
from jobagent.filling import oracle_education_create as A


class _CreateExperience(A._Create, _Experience):
    def __init__(self, *args):
        super().__init__(*args)
        self.saved_validations = []

    def foreign(self):
        """Return requests not accounted for by this instance's saved validations."""
        return [r for r in super().foreign() if not any(r is old for old in self.saved_validations)]

    def finish(self, guard, block_id, record, records, source_record, latest, result):
        # No old dictionary grants permission: this same instance just validated, reopened and source-matched its own new row.
        """Close a newly saved record only after matched reopen and validation.

        Args:
            guard: Live transaction submit guard.
            block_id: Pinned collection containing the newly saved record.
            record: Source facts for the new employment record.
            records: All source records used to disambiguate readback.
            source_record: ID of the new record's source.
            latest: Shared writer's latest-record marker.
            result: Mutable operation report containing the saved tile and readback.

        Raises:
            W._Halt: The sole Save validation or matched reopen cannot be proved.
        """
        pending = self.foreign()
        if (result.get("state") != "saved_reopen_matched_editor_open" or len(pending) != 1 or
                pending[0].get("validation_result") != "validation_passed" or pending[0]["phase"] != "save"):
            raise W._Halt("close_refused", "the new job did not complete its one matched Save and reopen")
        self.saved_validations.extend(pending)
        self.audit.settled = len(self.audit.result["requests"])
        tile = result["saved_tile_id"]
        editor = self.audit.block(block_id)["editor"]
        node, _ = self.audit.hold_editor(block_id, editor)
        snapshot = self.sections(block_id)
        try:
            self.close_matching(guard, block_id, tile, node, record, records, source_record, latest,
                                result, self.saved_closed_section, snapshot)
            result["state"] = "saved_reopened_matched_then_closed"
        finally:
            snapshot["nodes"].dispose()

    def new_roles(self, record):
        """Require employment identity, start and current roles, plus a sourced end."""
        return {"company", "title", "start", "current"} | ({"end"} if C._text(record["end"].value) not in C.sdk_records.ONGOING else set())


class _AppendExperience(A._Append, _CreateExperience):
    pass


def create(page, facts, *, posting, source_record, intent_path, timeout_s=8.0):
    """OFF DEFAULT: one sourced employment entry in a page-declared empty Experience section, one intended Add/Save at most."""
    return A._run(page, facts, posting=posting, source_record=source_record, intent_path=intent_path, timeout_s=timeout_s,
                  creator_type=_CreateExperience, source_preparer=prepare)


def append_checked(page, facts, *, posting, source_record, intent_path, timeout_s=8.0):
    """OFF DEFAULT: validate/close each distinct sourced existing job before one missing employment entry is added."""
    return A._run(page, facts, posting=posting, source_record=source_record, intent_path=intent_path, timeout_s=timeout_s,
                  append=True, creator_type=_AppendExperience, source_preparer=prepare)


class _VerifyExperience(_AppendExperience):
    append_missing = False


def inspect_all(page, facts, *, posting, timeout_s=8.0):
    """Read and close every distinct sourced Experience record in one held transaction; no typing, Save or Add."""
    ready = prepare(facts)
    if not ready["records"]:
        return {"state": "needs_source", "reason": "no sourced employment history", "questions": ready["questions"]}
    return A._run(page, facts, posting=posting, source_record=ready["records"][0], intent_path=None, timeout_s=timeout_s,
                  append=True, creator_type=_VerifyExperience, source_preparer=prepare)


def fill_missing(page, facts, *, posting, intent_dir, timeout_s=8.0, _policy=None, recover_refused=False):
    """OFF DEFAULT: fill sourced missing jobs serially in one browser session, then inspect all of them. Never proceeds on uncertainty."""
    import hashlib
    from pathlib import Path
    policy = _policy or {"writer": _Experience, "repair": _CreateExperience, "prepare": prepare, "create": create,
                         "append": append_checked, "inspect": inspect_all}
    writer = policy["writer"]
    ready = policy["prepare"](facts)
    if ready["questions"] or ready["problems"] or not ready["records"]:
        return {"state": "needs_source", "questions": ready["questions"], "problems": ready["problems"], "records": []}
    source_rows, _ = C.source_records(facts, writer.entity)
    outcomes = []
    for ident in ready["records"]:
        audit = C._Audit(page, posting, timeout_s)
        try:
            blocks = audit.bind()
            found = [b for b in blocks if b["entity"] == writer.title and b["variant"] == writer.variant]
            if len(found) != 1 or found[0]["problems"]:
                return {"state": "blocked", "reason": "no single known Experience section", "records": outcomes}
            matches = [r for r in found[0]["records"] if writer.could_be(
                None, (r["tile_id"], r["title"], r["subtitle"]), source_rows[ident], [])]
            if matches:
                if len(matches) != 1:
                    return {"state": "blocked", "reason": "ambiguous existing source record", "records": outcomes}
                checked = W._operate(page, facts, posting, matches[0]["tile_id"], ident, timeout_s, "repair_close",
                                     writer_type=policy["repair"], source_preparer=policy["prepare"])
                outcomes.append(checked)
                if checked['state'] not in ('matching_editor_closed', 'saved_reopened_matched_then_closed'):
                    return {'state': 'blocked', 'reason': checked.get('reason') or checked['state'], 'records': outcomes}
                continue
            intent = Path(intent_dir) / (hashlib.sha256(ident.encode()).hexdigest()[:24] + ".json")
            if recover_refused and intent.exists():
                import json
                from jobagent.tools import challenge
                old = json.loads(intent.read_text())
                retry = intent.with_name(intent.stem + '.retry-1.json')
                if (old.get('state') == 'add_refused' and old.get('source_record') == ident and
                        old.get('posting') == challenge.safe_url(posting) and old.get('tile_id') is None and
                        old.get('save_pressed') == 0 and not retry.exists()):
                    # The target is absent in this fresh closed inventory. The
                    # appender still inspects EVERY existing source row before
                    # one new attempt; blank/unknown/duplicate rows refuse it.
                    # Preserve the original ledger and allow only one retry.
                    evidence = retry.with_suffix('.prior.json')
                    evidence.parent.mkdir(parents=True, exist_ok=True)
                    evidence.write_text(json.dumps({'prior_intent_sha256': hashlib.sha256(intent.read_bytes()).hexdigest(),
                        'prior_intent': intent.name, 'source_record': ident, 'reason': 'reconcile refused Add against fresh source-bound inventory'}))
                    intent = retry
            method = policy["append"] if found[0]["records"] else policy["create"]
            result = method(page, facts, posting=posting, source_record=ident, intent_path=intent, timeout_s=timeout_s)
        except C._Stop as stop:
            return {"state": "blocked", "reason": str(stop), "records": outcomes}
        outcomes.append(result)
        if result["state"] not in ("saved_reopened_matched_then_closed", "already_present"):
            return {"state": "blocked", "reason": result["reason"], "records": outcomes}
    final = policy["inspect"](page, facts, posting=posting, timeout_s=timeout_s)
    return {"state": "all_source_records_matched_closed" if final["state"] == "all_existing_matched_closed" else "blocked",
            "records": outcomes, "verification": final, "reason": final.get("reason", "")}
