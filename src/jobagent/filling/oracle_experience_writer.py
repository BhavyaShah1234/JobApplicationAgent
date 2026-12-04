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
        return None

    def could_be(self, card, record, others):
        # Summaries cannot disambiguate repeated roles at the same company by dates; refuse rather than assume which is which.
        title, company = (C._text(v).rstrip(" .\u2026") for v in card[1:])
        def summary(shown, fact):
            return bool(shown and fact) and any(
                shown == C._text(v) or len(shown) >= 8 and C._text(v).startswith(shown) or
                bool(C._text(v) and re.search(r"(?<!\w)" + re.escape(C._text(v)) + r"(?!\w)", shown))
                for v in [fact.value, *fact.variants])
        return summary(company, record.get("company")) and summary(title, record.get("title"))

    def wanted(self, record, source_record, latest):
        ongoing = C._text(record["end"].value) in C.sdk_records.ONGOING
        values = {role: record[role].value for role in ("company", "title", "start")}
        values["current"] = "Yes" if ongoing else "No"
        if not ongoing:
            values["end"] = record["end"].value
        return values

    def changes(self, differences, wanted, operation, invalid):
        return set(wanted) if operation == "force_save" or invalid else {d["role"] for d in differences}

    def part_control(self, block_id, tile_id, node, role, part):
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
