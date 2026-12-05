"""Audit Oracle's saved Education / Experience / Skills records against the candidate's source records. AUDIT ONLY, not wired.

For each saved record it presses that record's own Edit, reads the editor through `oracle_record_view`, and presses that editor's own
Cancel. It never types, saves, adds, deletes, advances or submits, calls no framework code and fetches nothing. Both presses are the
portal's submit-typed buttons, so each runs under a guard that cancels any form submission and records the attempt.

`audit()` returns what it saw: readings, differences, unknowns, blockers, and every non-GET request seen around its presses with the
status of its response when one arrived in time. Opening or cancelling a record is NOT assumed to write nothing: after the first
unclassified request nothing more is pressed. One known analytics call of another company (see `_external_telemetry`) is labelled
`external_telemetry`: it stays listed, it is not called write-free and it says nothing about any record. The result
describes that moment in that document. Nothing here accepts a result, a receipt or a flag as permission, and `trusted` only means this
one run saw no reason to doubt: a caller that wants to rely on records has to audit again.
"""
import calendar
import hashlib
import json
import re
import time
from contextlib import contextmanager
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

from jobagent.filling import oracle_record_view, sdk_records
from jobagent.tools import application_handoff, challenge, forms

SECTIONS = {"Education": "education", "Experience": "experience"}
EDITOR_KEYS = {
    "skills": {"skills": "name", "yearsOfExperience": "years"},
    "experience": {"employerName": "company", "jobTitle": "title", "startDate": "start", "endDate": "end", "currentJobFlag": "current"},
    "education": {"educationalEstablishment": "school", "contentItemId": "degree", "major": "field", "gpa": "gpa",
                  "graduatedFlag": "graduated", "trmnlDegDiscpFlag": "latest"},
}
_YES, _NO = {"yes", "true", "checked", "y"}, {"no", "false", "unchecked", "n"}
_DIALOGS = "dialog[open], [role=dialog], [role=alertdialog], [aria-modal=true]"
# the one reading an editor may still grow out of: its yes/no pills are shown before the component has set their state
_HYDRATING = "the editor radio group has an ambiguous option catalogue or selection"

_NODE = r"""([blockId, tileId, kind]) => {
  const all = (n, s) => [...(n === document ? Document.prototype.querySelectorAll : Element.prototype.querySelectorAll).call(n, s)];
  const attr = (e, n) => Element.prototype.getAttribute.call(e, n);
  const blocks = all(document, 'apply-flow-block').filter(b => attr(b, 'id') === blockId);
  if (blocks.length !== 1) return null;
  if (kind === 'cancel' || kind === 'save') {
    const found = all(blocks[0], 'div.standard-apply-flow-profile-item > div.profile-item-footer > div.app-dialog__buttons-bar > button.' + kind + '-btn');
    return found.length === 1 ? found[0] : null;
  }
  if (kind === 'editor') {
    const found = all(blocks[0], 'div.standard-apply-flow-profile-item > div.profile-item-content > div.profile-item-content--form > form-builder');
    return found.length === 1 ? found[0] : null;
  }
  const tiles = all(blocks[0], 'article.apply-flow-profile-item-tile').filter(a => attr(a, 'id') === tileId);
  if (tiles.length !== 1) return null;
  if (kind === 'tile') return tiles[0];
  const edit = all(tiles[0], 'button.apply-flow-profile-item-tile__edit-item-icon');
  return edit.length === 1 ? edit[0] : null;
}"""

_EDITOR_FINGERPRINT = r"""e => JSON.stringify([...e.querySelectorAll('input,textarea,select,[role=radio]')].map(c =>
  [c.tagName,c.id,c.getAttribute('name'),c.getAttribute('type'),c.value??null,!!c.checked,!!c.disabled,c.getAttribute('aria-checked')]))"""

_ACTION_CHECK = r"""s => {
  const [button, card, editor, doc, address, kind, expectedBind, expectedType, fingerprint] = s;
  const attr = (e,n) => Element.prototype.getAttribute.call(e,n);
  const all = (e,q) => [...Element.prototype.querySelectorAll.call(e,q)];
  const up = (e,q) => Element.prototype.closest.call(e,q);
  if (document !== doc || location.href !== address || !button.isConnected || !card.isConnected)
    return 'the document or owned action changed';
  const form = up(card,'form.apply-flow__content-form'), block = up(card,'apply-flow-block');
  if (!form || !block || Object.getOwnPropertyDescriptor(HTMLButtonElement.prototype,'form').get.call(button) !== form)
    return 'the action left its application form';
  const bind=(attr(button,'data-bind')||'').replace(/\s+/g,' ').trim();
  const known={edit:'click: $parent.editProfileItem.bind($parent)', save:'click: save, disable: isValidationInProgress',
    cancel:'click: cancel, event: { mousedown: preventBlurOnCancel }, clickBubble: false'}[kind];
  const named=kind==='save'?'Save':'Cancel';
  const editLabel=", i18nAttr: {'title': 'candidate-self-service.communication-channel.edit', 'aria-label' : {key: 'candidate-self-service.communication-channel.edit'}}";
  const authored=kind==='edit'?(bind===known||bind===known+editLabel):bind===known;
  const type=Object.getOwnPropertyDescriptor(HTMLButtonElement.prototype,'type').get.call(button);
  if (!authored || !(type==='button'||(type==='submit'&&attr(button,'type')===null)) ||
      ['form','formaction','formmethod','formtarget'].some(n=>Element.prototype.hasAttribute.call(button,n)) ||
      attr(button,'type') !== expectedType || bind !== expectedBind ||
      Object.getOwnPropertyDescriptor(HTMLButtonElement.prototype,'disabled').get.call(button) || attr(button,'aria-disabled')==='true')
    return 'the action binding, type or state changed';
  if (kind==='edit') {
    if (!Node.prototype.contains.call(card,button) ||
        all(card,'button.apply-flow-profile-item-tile__edit-item-icon').length!==1 ||
        all(card,'button.apply-flow-profile-item-tile__edit-item-icon')[0]!==button)
      return 'the Edit left its own card';
  } else {
    const active=all(block,'article.apply-flow-profile-item-tile--active');
    const builders=all(block,'div.standard-apply-flow-profile-item > div.profile-item-content > div.profile-item-content--form > form-builder');
    const cancels=all(block,'div.standard-apply-flow-profile-item > div.profile-item-footer > div.app-dialog__buttons-bar > button.'+(kind==='save'?'save':'cancel')+'-btn');
    if (!editor || !editor.isConnected || active.length!==1 || active[0]!==card ||
        builders.length!==1 || builders[0]!==editor || cancels.length!==1 || cancels[0]!==button)
      return 'the editor or its ' + named + ' was replaced';
    if ((__FINGERPRINT__)(editor)!==fingerprint) return 'the editor values changed before ' + named;
    if (kind==='cancel') {
      // The portal REMOVES a record it still holds as new when its editor is cancelled, and labels that editor's Save with the Add
      // caption. Only one authored, visible Save reading exactly "Save" lets Cancel through. This is a reason to refuse, never proof.
      const saves=all(block,'button.save-btn');
      const own=all(block,'div.standard-apply-flow-profile-item > div.profile-item-footer > div.app-dialog__buttons-bar > button.save-btn');
      const save=saves.length===1 && own.length===1 && saves[0]===own[0] ? own[0] : null;
      const plain=!!save && save instanceof HTMLButtonElement &&
        (attr(save,'data-bind')||'').replace(/\s+/g,' ').trim()==='click: save, disable: isValidationInProgress' &&
        Object.getOwnPropertyDescriptor(HTMLButtonElement.prototype,'form').get.call(save)===form &&
        (attr(save,'type')==='button' || attr(save,'type')===null) &&
        !['form','formaction','formmethod','formtarget'].some(n=>Element.prototype.hasAttribute.call(save,n)) &&
        Element.prototype.getClientRects.call(save).length>0 && getComputedStyle(save).visibility==='visible' &&
        (Object.getOwnPropertyDescriptor(Node.prototype,'textContent').get.call(save)||'').replace(/\s+/g,' ').trim()==='Save';
      if (!plain) return 'the editor does not offer one plain Save; Cancel could remove a new record';
    }
  }
  return '';
}""".replace('__FINGERPRINT__', _EDITOR_FINGERPRINT)

_GUARD_ON = r"""spec => {
  const w = window, proto = HTMLFormElement.prototype;
  if (w.__jobagentRecordGuard) return null;
  const check = (__CHECK__);
  const state = {attempts: [], rejected: [], dispatch: [], submit: proto.submit, request: proto.requestSubmit};
  // What a refused event looked like, from fixed vocabularies only: no text, id, class, address, coordinate or value.
  const tags = ['A','ARTICLE','BODY','BUTTON','DIV','FORM','HTML','INPUT','LABEL','LI','SPAN','SVG','TEXTAREA','UL'];
  const describe = (e, why) => {
    try {
      const path = e.composedPath(), target = path[0], element = target instanceof Element;
      const tag = element ? String(Object.getOwnPropertyDescriptor(Element.prototype, 'tagName').get.call(target)).toUpperCase() : '';
      const inside = owner => !!owner && element && Node.prototype.contains.call(owner, target);
      return {event: ['pointerdown','mousedown','click'].includes(e.type) ? e.type : 'other', trusted: e.isTrusted === true,
              own_button_in_path: path.includes(spec[0]), target: tags.includes(tag) ? tag : 'other',
              in_card: inside(spec[1]), in_editor: inside(spec[2]), reason: why || 'another action received the click'};
    } catch (x) { return {event: 'other', trusted: false, own_button_in_path: false, target: 'other', in_card: false,
                          in_editor: false, reason: why || 'another action received the click'}; }
  };
  state.check = () => check(spec);
  state.listener = e => { e.preventDefault(); e.stopImmediatePropagation(); state.attempts.push('submit event'); };
  state.before = e => {
    const why = state.check();
    if (why || !e.composedPath().includes(spec[0])) {
      if (state.dispatch.length < 8) state.dispatch.push(describe(e, why));
      e.preventDefault(); e.stopImmediatePropagation(); state.rejected.push(why || 'another action received the click');
    }
  };
  w.addEventListener('submit', state.listener, true);
  for (const name of ['pointerdown','mousedown','click']) w.addEventListener(name,state.before,true);
  state.ownSubmit = function () { state.attempts.push('form.submit'); };
  state.ownRequest = function () { state.attempts.push('form.requestSubmit'); };
  proto.submit = state.ownSubmit; proto.requestSubmit = state.ownRequest;
  w.__jobagentRecordGuard = state;
  return state;
}""".replace('__CHECK__', _ACTION_CHECK)
_GUARD_OFF = r"""s => {
  const w = window;
  if (!s) return {attempts:[],rejected:[],intact:false};
  const proto = HTMLFormElement.prototype;
  const intact=w.__jobagentRecordGuard===s && proto.submit===s.ownSubmit && proto.requestSubmit===s.ownRequest;
  w.removeEventListener('submit', s.listener, true);
  for (const name of ['pointerdown','mousedown','click']) w.removeEventListener(name,s.before,true);
  if (proto.submit===s.ownSubmit) proto.submit=s.submit;
  if (proto.requestSubmit===s.ownRequest) proto.requestSubmit=s.request;
  if (w.__jobagentRecordGuard===s) delete w.__jobagentRecordGuard;
  return {attempts:s.attempts,rejected:s.rejected,dispatch:s.dispatch,intact};
}"""


# --- the source records -------------------------------------------------------------------------------------------------------------

def _text(value) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip()).casefold()


def _same(shown, fact) -> bool:
    """Exactly the sourced wording (or one of that record's own declared variants)."""
    return fact is not None and _text(shown) in {_text(v) for v in [fact.value, *fact.variants] if _text(v)}



def _school_same(shown, fact) -> bool:
    """Exact sourced school wording, optionally followed by its own computed initialism. Never discard campus qualifiers."""
    if _same(shown, fact):
        return True
    match = re.fullmatch(r"(.+?)\s+\(([A-Z][A-Z.]{1,11})\)", str(shown).strip())
    if not match or not _same(match[1], fact):
        return False
    words = re.findall(r"[A-Za-z]+", match[1])
    initials = "".join(w[0].upper() for w in words if w.casefold() not in {"of", "the", "and", "in", "at"})
    code = match[2].replace(".", "")
    return 2 <= len(initials) <= 10 and initials == code


def _degree_same(shown, fact) -> bool:
    """Recognise an authored abbreviation/name wrapper, without equating different awards."""
    if _same(shown, fact):
        return True
    match = re.fullmatch(r"([A-Za-z][A-Za-z.]{0,7})\s*-\s*(.+)", str(shown).strip())
    if not match:
        return False
    code = match[1].replace('.', '').casefold()
    words = [w.casefold() for w in re.findall(r"[A-Za-z]+", match[2]) if w.casefold() not in {'of', 'the', 'and', 'in'}]

    def prefixes(left, remaining):
        """Check whether successive word prefixes exactly consume an award code."""
        if not remaining:
            return not left
        return any(left.startswith(remaining[0][:n]) and prefixes(left[n:], remaining[1:])
                   for n in range(1, min(len(left), len(remaining[0])) + 1))
    # MS/MA must distinguish Science/Arts; an arbitrary subsequence of the
    # whole name would incorrectly find the S of "Master" in Master of Arts.
    return bool(words and len(words) <= 6 and prefixes(code, words) and
                (_same(match[2], fact) or _same(match[1], fact)))


def _month(value) -> str | None:
    return forms.month_of(str(value or "")) or sdk_records._month(value) if str(value or "").strip() else None


def source_records(facts, entity: str) -> tuple[dict, list[str]]:
    """({record id: {role: Fact, "_authority", "_also": [record ids]}}, problems) for 'education' or 'experience', through the same
    compiled-record contract the other record controllers use. A resume record that states the same job or study as an owner record,
    without contradicting it, is the same record; contradicting or repeated records stay separate (and so stay ambiguous)."""
    if entity == "skills":
        from .facts import Fact
        records = {}
        for fact in facts:
            if not fact.record or fact.authority not in ("owner", "resume") or "skills" not in {_text(a) for a in fact.aliases}:
                continue
            try:
                names = json.loads(fact.value)
            except ValueError:
                continue
            if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
                continue
            for name in names:
                if not _text(name):
                    continue
                ident = "skill/" + hashlib.sha256(_text(name).encode()).hexdigest()[:24]
                records.setdefault(ident, {
                    "name": Fact(fact.id + "/" + ident, ["Skill"], name, fact.source, authority=fact.authority),
                    "years": Fact(ident + "/years", ["Years of Experience"], "", "optional duration left blank; no duration asserted", authority=fact.authority),
                    "_authority": fact.authority, "_also": []})
        return records, [] if records else ["no sourced skill list"]
    records, problems = {}, []
    grouped = sdk_records.history_records(facts, entity)
    for record_id, row in grouped.items():
        entry, authority = {}, "owner"
        for role, found in row.items():
            if role == "note":
                continue
            if len(found) != 1 or found[0].instructions:
                problems.append(f"{record_id}: the source {role} is not one plain value")
                continue
            entry[role] = found[0]
        for role, authorities in (("gpa", {"owner", "resume"}), ("graduated", {"owner"})):
            extra = [f for f in facts if f.id.rpartition("/")[0] == record_id and not f.record
                     and role in {_text(a) for a in f.aliases} and f.authority in authorities]
            if len(extra) == 1 and not extra[0].instructions:
                entry[role] = extra[0]
            elif extra:
                problems.append(f"{record_id}: the source {role} is not one plain owner value")
        start, end, current = entry.get("start"), entry.get("end"), entry.get("current")
        if current is not None and _text(current.value):
            stated = _text(current.value)
            if stated not in _YES | _NO or end is None or (stated in _YES) != (_text(end.value) in sdk_records.ONGOING):
                problems.append(f"{record_id}: the source current flag contradicts or cannot establish its end date")
        if start is not None and end is not None:
            a, b = _month(start.value), _month(end.value)
            if a and b and a > b:
                problems.append(f"{record_id}: the source start is after its end")
        if any(f.authority == "resume" for f in entry.values()):
            authority = "resume"
        records[record_id] = {**entry, "_authority": authority, "_also": []}
    identity = ("company", "title", "start") if entity == "experience" else ("school", "degree", "field")

    def agrees(a, b):
        """Compare shared source values and require compatible record identity roles."""
        shared = [r for r in a if r in b and not r.startswith("_")]
        return all((_month(a[r].value) == _month(b[r].value)) if r in ("start", "end") and _month(a[r].value) else
                   _text(a[r].value) == _text(b[r].value) for r in shared) and all(r in a and r in b for r in identity if r in a or r in b)
    for resume_id in [i for i, r in records.items() if r["_authority"] == "resume"]:
        twins = [i for i, r in records.items() if r["_authority"] == "owner" and agrees(r, records[resume_id])]
        if len(twins) == 1:
            records[twins[0]]["_also"].append(resume_id)
            del records[resume_id]
    return records, problems


def allowed_skills(facts) -> set[str] | None:
    """The skill names the candidate's own or resume records list; None when no such list exists."""
    names, found = set(), False
    for fact in facts:
        if not fact.record or fact.authority not in ("owner", "resume") or "skills" not in {_text(a) for a in fact.aliases}:
            continue
        try:
            value = json.loads(fact.value)
        except ValueError:
            continue
        if isinstance(value, list) and all(isinstance(v, str) for v in value):
            found = True
            names |= {_text(v) for v in value if _text(v)}
    return names if found else None


def _latest(records) -> str | None:
    """The one education record that is provably the most recent, from every record's own end date; None when that is not settled."""
    ends = {}
    for ident, row in records.items():
        end = row.get("end")
        if end is None:
            return None
        key = "9999-99" if _text(end.value) in sdk_records.ONGOING else _month(end.value)
        if key is None:
            return None
        ends[ident] = key
    if not ends:
        return None
    top = max(ends.values())
    holders = [i for i, k in ends.items() if k == top]
    return holders[0] if len(holders) == 1 else None


# --- reading an editor ----------------------------------------------------------------------------------------------------------------

def _pair(field) -> str:
    """'MM/YYYY' of a month and year pair; '' when both are blank; '?' when it is not a readable month and year."""
    parts = {p["part"]: p["value"].strip() for p in field.get("parts", [])}
    month, year = parts.get("month", ""), parts.get("year", "")
    if not month and not year:
        return ""
    names = {n.casefold(): i for i, n in enumerate(calendar.month_name) if n}
    names.update({n.casefold(): i for i, n in enumerate(calendar.month_abbr) if n})
    number = int(month) if month.isdigit() else names.get(month.casefold().rstrip("."), 0)
    return f"{number:02d}/{year}" if 1 <= number <= 12 and re.fullmatch(r"\d{4}", year) else "?"


def readback(entity: str, fields: list) -> tuple[dict, list[str]]:
    """({role: shown value}, unknown editor fields) from the mapper's editor fields."""
    values, unknown = {}, []
    for field in fields:
        role = EDITOR_KEYS[entity].get(field.get("key"))
        if role is None:
            unknown.append(f"unrecognised editor field {field.get('key')!r}")
        elif field["kind"] == "month_year":
            values[role] = _pair(field)
        elif field["kind"] == "checkbox":
            values[role] = "checked" if field.get("checked") else ""
        else:
            values[role] = field.get("value", "")
        if role is not None and field.get("required") and (not values.get(role) or values.get(role) == "?"):
            unknown.append(f"required editor field {field.get('label') or role} is empty or unreadable")
    return values, unknown


def compare(entity: str, values: dict, record: dict, latest: bool | None) -> tuple[list, list]:
    """(differences, unknown roles) between one editor reading and one source record, over the roles this form shows."""
    differences, unknown = [], []

    def differs(role, expected):
        """Append the displayed and expected values for one differing field role."""
        differences.append({"role": role, "shown": values.get(role, ""), "expected": expected})
    if entity == "skills":
        if "name" not in values:
            unknown.append("the editor does not show the skill name")
        for role in ("name", "years"):
            if role in values and not _same(values[role], record.get(role)):
                if values[role] or record[role].value:
                    differs(role, record[role].value)
        return differences, unknown
    required = ("company", "title", "start", "current") if entity == "experience" else ("school", "degree", "field", "graduated", "latest")
    unknown += [f"the editor does not show {role}" for role in required if role not in values]
    if entity == "experience":
        end = record.get("end")
        ongoing = end is not None and _text(end.value) in sdk_records.ONGOING
        for role in ("company", "title"):
            if role in values and not _same(values[role], record.get(role)):
                differs(role, record[role].value if role in record else "")
        for role in ("start", "end"):
            if role == "end" and ongoing:
                if values.get("end", "") != "":
                    differs("end", "")
                continue
            fact = record.get(role)
            want = _month(fact.value) if fact else None
            if want is None:
                unknown.append(f"the source {role} does not state a month and year")
                continue
            if role not in values:
                differs(role, want[5:] + "/" + want[:4])
            elif not sdk_records.holds(role, values[role], want[5:] + "/" + want[:4]):
                differs(role, want[5:] + "/" + want[:4])
        if "current" in values and (values["current"] == "checked") != ongoing:
            differs("current", "checked" if ongoing else "")
        return differences, unknown
    for role in ("school", "degree", "field"):
        if role not in values:
            continue
        if role not in record:
            if values[role].strip():
                unknown.append(f"no source {role} for the shown value")
        elif not ({'degree': _degree_same, 'school': _school_same}.get(role, _same)(values[role], record[role])):
            differs(role, record[role].value)
    if "gpa" in values:
        fact, shown = record.get("gpa"), values["gpa"].strip()
        if fact is None or not str(fact.value).strip():
            if shown:
                unknown.append("no source GPA for the shown value")
        elif not shown:
            differs("gpa", fact.value)
        else:
            try:
                equal = float(shown) == float(fact.value)
            except ValueError:
                equal = _same(shown, fact)
            if not equal:
                differs("gpa", fact.value)
    if "graduated" in values:
        fact = record.get("graduated")
        if fact is None or _text(fact.value) not in _YES | _NO:
            unknown.append("whether this study was completed is not an explicit owner statement")
        elif (values["graduated"] == "checked") != (_text(fact.value) in _YES):
            differs("graduated", "checked" if _text(fact.value) in _YES else "")
    if "latest" in values:
        if latest is None:
            unknown.append("which study is most recent is not settled by the source dates")
        elif _text(values["latest"]) != ("yes" if latest else "no"):
            differs("latest", "Yes" if latest else "No")
    return differences, unknown


def _identifies(entity: str, values: dict, record: dict) -> bool:
    if entity == "skills":
        return _same(values.get("name"), record.get("name"))
    if entity == "experience":
        start = record.get("start")
        want = _month(start.value) if start else None
        return (_same(values.get("company"), record.get("company")) and _same(values.get("title"), record.get("title")) and
                bool(want) and sdk_records.holds("start", values.get("start", ""), want[5:] + "/" + want[:4]))
    return _school_same(values.get("school"), record.get("school")) and (
        _degree_same(values.get("degree"), record.get("degree")) or _same(values.get("field"), record.get("field")))


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# --- the page ------------------------------------------------------------------------------------------------------------------------

def _shape(url: str) -> dict:
    parts = urlsplit(url)
    segments = parts.path.split("/")
    # A public Oracle resource NAME, only in its own position; every identifier after it is still masked.
    public = (4 if len(segments) > 4 and segments[:3] == ["", "hcmRestApi", "resources"] and
              re.fullmatch(r"latest|\d{1,3}(?:\.\d{1,3}){1,4}", segments[3]) and
              re.fullmatch(r"recruitingCE[A-Za-z]{1,60}", segments[4]) else -1)
    path = "/".join("{id}" if i != public and (re.search(r"\d{3,}|@", s) or len(s) > 32 or re.fullmatch(r"[0-9A-Fa-f-]{12,}", s)) else s
                    for i, s in enumerate(segments))
    return {"origin": f"{parts.scheme}://{parts.hostname}" + (f":{parts.port}" if parts.port else ""), "path": path[:200]}


def _body_keys(request) -> list[str]:
    """Names of the root keys of a JSON or form body, only to classify a request; never a value."""
    try:
        body = request.post_data or ""
        kind = (request.headers.get("content-type") or "").lower()
        if "json" in kind:
            value = json.loads(body)
            names = list(value) if isinstance(value, dict) else []
        elif "x-www-form-urlencoded" in kind:
            names = [k for k, _ in parse_qsl(body, keep_blank_values=True)]
        else:
            return []
        return sorted({n for n in names if re.fullmatch(r"[A-Za-z0-9_.\[\]-]{1,40}", str(n))})[:80]
    except Exception:
        return []


def _operation_hints(request) -> dict:
    """Retain only documented operation enums, never arbitrary request headers or their values."""
    hints = {}
    try:
        headers = request.headers
    except Exception:
        return {'operation_hints_unavailable': True}
    for header, key, allowed in (
        ('upsert-mode', 'upsert_mode', {'true', 'false'}),
        ('x-http-method-override', 'method_override', {'get', 'post', 'put', 'patch', 'delete', 'head', 'options'}),
    ):
        value = headers.get(header)
        if value is not None:
            normal = value.strip().lower()
            hints[key] = normal if normal in allowed else 'unrecognised'
    return hints


def _external_telemetry(request, hints: dict, posting: str) -> bool:
    """Exactly LinkedIn's documented tracking call, seen from another portal: POST by fetch to https://www.linkedin.com/li/track (no
    user information, no other port) with no operation override, upsert or unreadable headers. It is analytics outside the portal:
    kept in the result, never evidence about a record. Everything else, and everything when the posting is LinkedIn's own, is unknown."""
    try:
        parts, own = urlsplit(request.url), (urlsplit(posting).hostname or "").rstrip(".")
        return (bool(own) and own != "linkedin.com" and not own.endswith(".linkedin.com") and parts.scheme == "https" and
                parts.netloc in ("www.linkedin.com", "www.linkedin.com:443") and parts.path == "/li/track" and
                request.method == "POST" and request.resource_type == "fetch" and not hints)
    except Exception:
        return False


class _Stop(Exception):
    pass


class _Audit:
    def __init__(self, page, posting, timeout_s, *, edit_activation="pointer"):
        if edit_activation not in ("pointer", "keyboard"):
            raise ValueError("edit_activation is pointer or keyboard")
        self.edit_activation = edit_activation
        self.page, self.posting, self.timeout_s = page, posting, timeout_s
        self.settled = 0                # requests before this index were accounted for by a caller that verified their responses
        self.result = {"posting": challenge.safe_url(posting), "trusted": False, "stopped": "", "blockers": [], "records": [], "unmatched_sources": [],
                       "skills": None, "unknown": [], "requests": [], "responses": [], "submit_attempts": [], "action_dispatch_rejections": [], "presses": {"edit": 0, "cancel": 0},
                       "editor_left_open": False}

    def view(self):
        """Return a form-reader view restricted to this posting's application frames."""
        return SimpleNamespace(frames={i: frame for i, frame in enumerate(self.page.frames)
                                      if application_handoff.same_application(frame.url, frame.url, self.posting)})

    def gate(self):
        """Refuse challenges, dialogs, or changes to the bound application document.

        Raises:
            _Stop: The route, challenge state, dialog state, or pinned document fails.
        """
        if not application_handoff.same_application(self.page.url, self.page.url, self.posting):
            raise _Stop("the open page is not an application route of the requested posting")
        if challenge.detect(self.page) is not None:
            raise _Stop("human verification is showing")
        if self.page.locator(_DIALOGS).filter(visible=True).count():
            raise _Stop("a dialog is open")
        if hasattr(self, "document"):
            if (not application_handoff.same_application(self.frame.url, self.frame.url, self.posting) or
                    self.frame.url != self.frame_address or self.page.url != self.address or
                    not self.frame.evaluate("old => document === old", self.document)):
                raise _Stop("the document or address changed")

    def mapped(self):
        """Return the sole recognized record frame, refusing zero or multiple frames."""
        frames = oracle_record_view.map_records(self.view())["frames"]
        if len(frames) != 1:
            raise _Stop(f"application frames holding records: {len(frames)}")
        return frames[0]

    def block(self, block_id):
        """Return the uniquely mapped collection with the requested block ID."""
        found = [b for b in self.mapped()["blocks"] if b["block_id"] == block_id]
        if len(found) != 1:
            raise _Stop("the record block is no longer exactly one block")
        return found[0]

    def node(self, block_id, tile_id, kind):
        """Return one owned tile, editor, or action node, refusing ambiguous nodes.

        Args:
            block_id: Identifier of the mapped collection block.
            tile_id: Identifier of the record card within that block.
            kind: Node kind understood by the record mapper.

        Returns:
            The uniquely identified browser element handle.

        Raises:
            _Stop: The requested node is missing or not unique.
        """
        handle = self.frame.evaluate_handle(_NODE, [block_id, tile_id, kind])
        element = handle.as_element()
        if element is None:
            raise _Stop(f"the record's {kind} node is not exactly one node")
        return element

    def pinned(self, block_id, tile_id):
        """The very article node bound at the start; a re-created look-alike is not it."""
        fresh = self.node(block_id, tile_id, "tile")
        if not self.frame.evaluate("([a, b]) => a === b && a.isConnected", [self.nodes[(block_id, tile_id)], fresh]):
            raise _Stop("a record card was replaced")
        return fresh

    @contextmanager
    def guarded(self, phase, button, block_id, tile_id, editor=None, fingerprint=None):
        """Hold an action-bound submit guard and observe non-read request metadata.

        Args:
            phase: Edit or footer action being performed.
            button: Authored action element whose identity is checked at dispatch.
            block_id: Collection containing the pinned record.
            tile_id: Record card receiving the action.
            editor: Held editor node when the action requires one.
            fingerprint: Optional editor fingerprint checked by the dispatch guard.

        Yields:
            The live guard handle for the caller's single owned action.

        Raises:
            _Stop: Ownership, action metadata, or the installed guard changes.
        """
        observed = []                                       # (request object, its index in result["requests"])

        def seen(request):
            """Record non-read request shape and classification without storing its body."""
            if request.method not in ("GET", "HEAD", "OPTIONS"):
                observed.append((request, len(self.result["requests"])))
                hints = _operation_hints(request)
                known = {"classification": "external_telemetry"} if _external_telemetry(request, hints, self.posting) else {}
                self.result["requests"].append({"phase": phase, "method": request.method, "resource": request.resource_type,
                                                **_shape(request.url), "body_keys": _body_keys(request), **hints, **known})

        def answered(response):                             # status only: never a body or header, nothing fetched again
            """Record response status only for requests observed in this guard window."""
            for request, index in observed:
                if response.request == request:
                    self.result["responses"].append({"request_index": index, "status": response.status})
        card = self.pinned(block_id, tile_id)
        block = self.block(block_id)
        metadata = (next(r for r in block['records'] if r['tile_id']==tile_id)['edit'] if phase=='edit'
                    else block['editor'][phase] if block['editor'] else {})
        if block['problems'] or not metadata.get('actionable_now'):
            self.result['blocked_action'] = {'kind': phase, 'problems': block['problems'],
                **{k: metadata.get(k) for k in ('count','shown','disabled','type','bind_matches','actionable_now')}}
            raise _Stop('the mapped action is no longer the authored one')
        bind = button.get_attribute('data-bind') or ''
        guard = self.frame.evaluate_handle(_GUARD_ON,
            [button,card,editor,self.document,self.frame_address,phase,re.sub(r'\s+',' ',bind).strip(),
             button.get_attribute('type'),fingerprint])
        if not guard.evaluate('s=>!!s'):
            raise _Stop("a submit guard is already installed")
        self.page.on("request", seen)
        self.page.on("response", answered)
        try:
            if why := guard.evaluate('s=>s.check()'):
                raise _Stop(why)
            yield guard
            self.page.wait_for_timeout(400)               # what the press starts a moment later is still seen and still guarded
        finally:
            self.page.remove_listener("request", seen)
            self.page.remove_listener("response", answered)
            try:
                state = self.frame.evaluate(_GUARD_OFF,guard)
            except Exception:
                state = {'attempts':['unreadable: the document changed'],'rejected':[],'intact':False}
            self.result["submit_attempts"] += [f"{phase}: {a}" for a in state['attempts']]
            room = 8 - len(self.result["action_dispatch_rejections"])
            self.result["action_dispatch_rejections"] += [{"phase": phase, **seen} for seen in state.get('dispatch', [])[:max(room, 0)]]
            if not state['intact']:
                self.result['submit_attempts'].append(phase+': the submit guard changed or disappeared')
                raise _Stop('the submit guard changed or disappeared')
            if state['rejected']:
                raise _Stop('the owned action was refused at dispatch: '+state['rejected'][0])

    def wait(self, block_id, ready, deadline=None):
        """Poll one collection until its predicate succeeds or the deadline expires.

        Args:
            block_id: Identifier of the collection to remap on each poll.
            ready: Predicate that accepts the latest mapped block.
            deadline: Optional monotonic deadline, otherwise the audit timeout applies.

        Returns:
            The last mapped block, which may still fail ready when time expires.
        """
        until = deadline if deadline is not None else time.monotonic() + self.timeout_s
        while True:
            block = self.block(block_id)
            if ready(block) or time.monotonic() >= until:
                return block
            self.page.wait_for_timeout(200)

    def note_if_closed(self, block_id):
        """Clear ``editor_left_open`` only on proof: the same document, read again cleanly, shows no editor in the section."""
        try:
            self.gate()
            frame = self.mapped()
            found = [b for b in frame["blocks"] if b["block_id"] == block_id]
            if not frame["problems"] and len(found) == 1 and found[0]["editor"] is None and not found[0]["problems"]:
                self.result["editor_left_open"] = False
        except Exception:
            pass                                            # unknown stays "left open"

    def unclassified(self) -> bool:
        """Report whether unsettled requests include anything except known telemetry."""
        return any(r.get("classification") != "external_telemetry" for r in self.result["requests"][self.settled:])

    def cards(self, block):
        """Return each mapped card's ID, title, and subtitle in display order."""
        return [(r["tile_id"], r["title"], r["subtitle"]) for r in block["records"]]

    def reveal_edit(self, block_id, tile_id, before):
        """Wait for the own hover action, optionally focusing its authored non-input summary; never force a hidden click."""
        article = self.pinned(block_id, tile_id)
        article.hover(timeout=5000)
        start = time.monotonic()
        until = start + min(self.timeout_s, 2.0)
        focused = False
        while True:
            self.gate()
            self.pinned(block_id, tile_id)
            block = self.block(block_id)
            if block['editor'] or block['problems'] or self.cards(block) != before:
                raise _Stop('the record section changed while revealing its Edit')
            record = next(r for r in block['records'] if r['tile_id'] == tile_id)
            if record['read_only'] or record['edit'].get('actionable_now'):
                return record
            now = time.monotonic()
            if now >= until:
                self.result['blocked_action'] = {'kind': 'edit', 'tile_id': tile_id,
                    **{k: record['edit'].get(k) for k in ('count', 'shown', 'disabled', 'type', 'bind_matches')}}
                return record
            if not focused and now - start >= 0.5:
                focused = True
                summaries = article.query_selector_all(':scope > div.apply-flow-profile-item-tile__summary[role=group][tabindex="0"]')
                if len(summaries) == 1:
                    summaries[0].focus()
                    self.result.setdefault('reveals', []).append({'tile_id': tile_id, 'action': 'focus own summary'})
            self.page.wait_for_timeout(100)

    def focus_for_enter(self, guard, button, block_id, tile_id, before, requests_before):
        """Focus the held Edit and prove, after whatever focusing started, that Enter would still reach exactly that action."""
        button.focus()
        self.page.wait_for_timeout(150)
        self.gate()
        self.pinned(block_id, tile_id)
        block = self.block(block_id)
        if block["editor"] or block["problems"] or self.cards(block) != before:
            raise _Stop("the record section changed when its Edit was focused; Enter was not pressed")
        record = next(r for r in block["records"] if r["tile_id"] == tile_id)
        if record["read_only"] or not record["edit"].get("actionable_now"):
            raise _Stop("the Edit is no longer usable after focusing it; Enter was not pressed")
        if not self.frame.evaluate("([a, b]) => a === b && a.isConnected && a.ownerDocument.activeElement === a",
                                   [button, self.node(block_id, tile_id, "edit")]):
            raise _Stop("the focus is not on the held Edit; Enter was not pressed")
        if why := guard.evaluate("s => s.check() || (s.rejected.length ? s.rejected[0] : '') || (s.attempts.length ? s.attempts[0] : '')"):
            raise _Stop("the guard no longer allows the held Edit; Enter was not pressed: " + why)
        if any(r.get("classification") != "external_telemetry" for r in self.result["requests"][requests_before:]):
            raise _Stop("focusing the Edit sent a request other than a read; Enter was not pressed")

    def settled_editor(self, block_id, tile_id, builder, before, deadline):
        """Read the SAME owned editor afresh until it is the recognised one. Presses and types nothing. Only the radio group that has
        not set its state yet is waited for, within what is left of the opening budget; anything else stops at once."""
        while True:
            self.gate()
            for ident, _, _ in before:
                self.pinned(block_id, ident)
            block = self.block(block_id)
            editor = block["editor"]
            if not editor or editor["active_tile_id"] != tile_id:
                raise _Stop("the editor closed or another record became active while it was read; it is left as it is")
            if not self.frame.evaluate("([a, b]) => a === b && a.isConnected", [builder, self.node(block_id, tile_id, "editor")]):
                raise _Stop("the editor was replaced while it was read; it is left as it is")
            if editor["pinned"] and not block["problems"]:
                return editor
            if set(block["problems"]) != {_HYDRATING} or time.monotonic() >= deadline:
                raise _Stop("the editor that appeared is not the recognised one; it is left open: " + "; ".join(block["problems"])[:200])
            self.page.wait_for_timeout(100)

    def open_editor(self, block_id, tile_id, before):
        """One guarded press of the pinned card's own Edit. Returns (the pinned editor, why nothing more may be pressed or "")."""
        self.gate()
        block = self.block(block_id)
        if block["editor"] or block["problems"] or self.cards(block) != before:
            raise _Stop("the section changed or is not clean before Edit")
        record = self.reveal_edit(block_id, tile_id, before)
        if record["read_only"] or not record["edit"].get("actionable_now"):
            raise _Stop("the card's own Edit is not usable")
        button = self.node(block_id, tile_id, "edit")
        pressed = False
        try:
            requests_before = len(self.result["requests"])
            with self.guarded("edit",button,block_id,tile_id) as guard:
                self.gate()
                self.pinned(block_id, tile_id)
                if self.edit_activation == "keyboard":
                    self.focus_for_enter(guard, button, block_id, tile_id, before, requests_before)
                self.result["presses"]["edit"] += 1
                self.result["editor_left_open"] = pressed = True
                deadline = time.monotonic() + self.timeout_s          # one budget for the editor to appear and to settle
                if self.edit_activation == "keyboard":
                    self.page.keyboard.press("Enter")     # ordinary activation of the focused button; every guard still applies
                else:
                    button.click(timeout=5000)
                block = self.wait(block_id, lambda b: b["editor"] is not None, deadline)
                own = block["editor"] is not None and block["editor"]["active_tile_id"] == tile_id
                builder = self.node(block_id, tile_id, "editor") if own else None       # the first owned editor, and no other
        finally:
            if pressed:
                self.note_if_closed(block_id)             # only proof of "no editor" clears it; unknown stays left open
        editor = block["editor"]
        followed = "a request other than a read followed Edit; nothing more was pressed and any editor is left open"
        if builder is not None:
            try:
                editor = self.settled_editor(block_id, tile_id, builder, before, deadline)   # never the reading taken before
            except _Stop:
                if self.unclassified():
                    raise _Stop(followed)
                raise
        if self.unclassified():
            if editor and editor["pinned"] and editor["active_tile_id"] == tile_id:
                return editor, followed                     # already on the page: reading it presses nothing
            raise _Stop(followed)
        if editor is None:
            raise _Stop("no editor appeared after Edit")
        self.gate()
        if not editor["pinned"]:
            raise _Stop("the editor that appeared is not the recognised one; it is left open: " + "; ".join(block["problems"])[:200])
        return editor, ""

    def hold_editor(self, block_id, editor):
        """(the very builder node, its value fingerprint) of an editor that did not change while it was read."""
        editor_node = self.node(block_id, editor['active_tile_id'], 'editor')
        fingerprint = editor_node.evaluate(_EDITOR_FINGERPRINT)
        fresh = self.block(block_id)
        if (not fresh['editor'] or not fresh['editor']['pinned'] or fresh['editor']['fields'] != editor['fields'] or
                fresh['editor']['active_tile_id'] != editor['active_tile_id'] or
                editor_node.evaluate(_EDITOR_FINGERPRINT) != fingerprint):
            raise _Stop('the editor changed while its values were read')
        return editor_node, fingerprint

    def press_footer(self, kind, block_id, editor, editor_node, fingerprint):
        """One guarded press of the held editor's own "cancel" or "save". Returns the section as read after waiting for it to close."""
        # Bind the actual editor before looking up its button. A later rerender
        # or a look-alike editor is not this inspected saved record.
        if not editor[kind].get("actionable_now"):
            raise _Stop(f"the editor's own {kind.title()} is not usable; it is left open")
        button = self.node(block_id, editor['active_tile_id'], kind)
        pressed = False
        try:
            with self.guarded(kind,button,block_id,editor['active_tile_id'],editor_node,fingerprint):
                self.gate()
                pressed = True
                self.result["presses"][kind] += 1
                button.click(timeout=5000)
                block = self.wait(block_id, lambda b: b["editor"] is None)
        finally:
            if pressed:
                self.note_if_closed(block_id)
        return block

    def open_and_read(self, block_id, tile_id, entity, before):
        """Edit -> read -> Cancel for one pinned card. Returns (editor fields, why nothing more may be pressed or "")."""
        editor, halt = self.open_editor(block_id, tile_id, before)
        if halt:
            return editor["fields"], halt
        wrong = editor["active_tile_id"] != tile_id
        fields = None if wrong else editor["fields"]
        editor_node, fingerprint = self.hold_editor(block_id, editor)
        block = self.press_footer("cancel", block_id, editor, editor_node, fingerprint)
        if block["editor"] is not None:
            raise _Stop("the editor did not close after its Cancel")
        self.gate()
        if self.cards(block) != before or block["problems"]:
            raise _Stop("Cancel did not leave the saved cards as they were")
        for ident, _, _ in before:
            self.pinned(block_id, ident)
        if wrong:
            raise _Stop("Edit opened another record's editor; it was cancelled")
        return fields, ("a request other than a read followed Cancel; nothing more was pressed" if self.unclassified() else "")

    def bind(self):
        """Pin the one application frame, document, address and every record card; returns the cleanly mapped sections."""
        self.gate()
        self.frame = None
        for frame in self.page.frames:
            if not application_handoff.same_application(frame.url, frame.url, self.posting):
                continue
            if oracle_record_view.map_records(SimpleNamespace(frames={0: frame}))["frames"]:
                if self.frame is not None:
                    raise _Stop("more than one application frame holds records")
                self.frame = frame
        if self.frame is None:
            raise _Stop("no recognised record page")
        self.document, self.address = self.frame.evaluate_handle("document"), self.page.url
        self.frame_address = self.frame.url
        first = self.mapped()
        if first["problems"]:
            raise _Stop("the record page is not clean: " + "; ".join(first["problems"]))
        blocks = first["blocks"]
        if any(b["editor"] for b in blocks):
            raise _Stop("a record editor is already open")
        self.nodes = {(b["block_id"], r["tile_id"]): self.node(b["block_id"], r["tile_id"], "tile") for b in blocks for r in b["records"]}
        return blocks

    def run(self, facts):
        """Audit supported collection shapes and record blockers in this report.

        Args:
            facts: Compiled candidate facts used to check saved history and skills.
        """
        blocks = self.bind()
        shown = {b["entity"] for b in blocks}
        for title, entity in SECTIONS.items():
            if title not in shown and source_records(facts, entity)[0]:
                self.result["blockers"].append(f"no {title} section is shown although source records exist")
        for block in blocks:
            title = block["entity"]
            if block["required"] and not block["records"]:
                self.result["blockers"].append(f"{title or 'untitled'}: the required record section is empty")
            if block["problems"]:
                self.result["blockers"].append(f"{title}: the section is not understood: " + "; ".join(block["problems"]))
            elif ((title in SECTIONS and block['variant'] != 'tiles') or
                  (title == 'Skills' and block['variant'] != 'skills')):
                self.result['blockers'].append(f'{title}: the section has an unsupported widget shape')
            elif title in SECTIONS and block["variant"] == "tiles":
                self.history(block, SECTIONS[title], facts)
            elif title == "Skills" and block["variant"] == "skills":
                self.skills(block, facts)
            elif block["records"]:
                self.result["blockers"].append(f"{title or 'untitled'}: saved records of a kind that cannot be audited")

    def skills(self, block, facts):
        """Compare saved skill names with source lists and record invalid duplicates.

        Args:
            block: Mapped Skills collection and its saved records.
            facts: Compiled candidate facts supplying allowed skill names.
        """
        allowed = allowed_skills(facts)
        names = [_text(r["title"]) for r in block["records"]]
        extra = [r["title"] for r in block["records"] if allowed is not None and _text(r["title"]) not in allowed]
        repeated = sorted({n for n in names if names.count(n) > 1})
        self.result["skills"] = {"shown": len(names), "not_in_source": extra, "repeated": repeated, "source_known": allowed is not None}
        if allowed is None and names:
            self.result["unknown"].append("Skills: no source skill list to compare with")
        if extra:
            self.result["blockers"].append(f"Skills: {len(extra)} saved skill(s) are not in the source lists")
        if repeated or any(not n or r["invalid"] for n, r in zip(names, block["records"])):
            self.result["blockers"].append("Skills: repeated, blank or invalid skill entries")

    def history(self, block, entity, facts):
        """Read saved history editors and attribute each to a unique source record.

        Args:
            block: Mapped Education or Experience collection.
            entity: Source-record entity name used for comparison.
            facts: Compiled candidate history facts.

        Raises:
            _Stop: Reading or closing an editor triggers an unsafe or unknown state.
        """
        title, block_id = block["entity"], block["block_id"]
        records, problems = source_records(facts, entity)
        self.result["unknown"] += [f"{title}: {p}" for p in problems]
        latest = _latest(records) if entity == "education" else None
        before, claimed = self.cards(block), {}
        for tile in list(block["records"]):
            fields, halt = self.open_and_read(block_id, tile["tile_id"], entity, before)
            values, unknown = readback(entity, fields)
            matches = [i for i, row in records.items() if _identifies(entity, values, row)]
            entry = {"entity": title, "block_id": block_id, "tile_id": tile["tile_id"], "title": tile["title"],
                     "subtitle": tile["subtitle"], "invalid_card": tile["invalid"], "readback": values,
                     "readback_sha256": _digest(values), "source_record": None, "source_also": [], "source_fact_ids": [],
                     "expected_sha256": None, "differences": [], "unknown": unknown, "candidates": []}
            self.result["records"].append(entry)
            if len(matches) != 1:
                anchor = "company" if entity == "experience" else "school"
                entry["candidates"] = matches or [i for i, row in records.items() if _same(values.get(anchor), row.get(anchor))]
                self.result["blockers"].append(f"{title}: a saved record " + ("fits several source records" if matches else
                                               "is blank or matches no source record"))
                if halt:
                    raise _Stop(halt)
                continue
            ident = matches[0]
            row = records[ident]
            claimed.setdefault(ident, []).append(entry)
            roles = {r: f for r, f in row.items() if not r.startswith("_")}
            differences, more = compare(entity, values, row, None if latest is None else ident == latest)
            entry.update(source_record=ident, source_also=row["_also"], source_fact_ids=sorted(f.id for f in roles.values()),
                         expected_sha256=_digest({r: f.value for r, f in roles.items()}), differences=differences, unknown=unknown + more,
                         not_shown=sorted(set(roles) - set(values) - ({"end"} if values.get("current") == "checked" else set())))
            if tile["invalid"]:
                self.result["blockers"].append(f"{title}: the portal marks a saved record as invalid")
            if halt:
                raise _Stop(halt)
        for ident, entries in claimed.items():
            if len(entries) > 1:
                self.result["blockers"].append(f"{title}: one source record is saved {len(entries)} times")
        missing = sorted(set(records) - set(claimed))
        self.result["unmatched_sources"] += missing
        if missing:
            self.result["blockers"].append(f"{title}: {len(missing)} source record(s) are not saved")


def audit(page, facts, *, posting: str, timeout_s: float = 8.0) -> dict:
    """Audit the saved records of the open application of `posting`. Always returns its readings; never raises for a portal surprise.

    The result holds the candidate's history: keep it private. `trusted` is True only when this run read every record, matched each to
    exactly one source record with no difference or unknown, saw no unclassified request but reads and no submit attempt, and left no editor open.
    """
    run = _Audit(page, posting, timeout_s)
    result = run.result
    try:
        run.run(facts)
    except _Stop as stop:
        result["stopped"] = str(stop)
    except Exception as exc:
        result["stopped"] = f"the audit failed ({type(exc).__name__})"
    if result["stopped"]:
        result["blockers"].append("saved records could not be audited: " + result["stopped"])
    if run.unclassified():
        result["blockers"].append("a request other than a read was seen around Edit or Cancel and is not classified")
    if result["submit_attempts"]:
        result["blockers"].append("a form submission was attempted around Edit or Cancel (it was cancelled)")
    result["blockers"] = list(dict.fromkeys(result["blockers"]))
    result["trusted"] = not (result["blockers"] or result["unknown"] or result["editor_left_open"] or
                             any(r["differences"] or r["unknown"] for r in result["records"]))
    return result
