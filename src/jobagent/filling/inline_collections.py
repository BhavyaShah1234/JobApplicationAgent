"""Inline single-editor collections: one Add opens ONE editor, its local Update saves it as an owned summary card.

Observed on Workable's Education: an explicit `Add Education` control beside the collection's own caption opens a single
editor (School, Field of study, Degree, Start/End date as MM/YYYY). Add is disabled while that editor is open. The local
Update (type=button, never the application submit) collapses the editor into an owned UL>LI summary card of DL/DT/DD
components with Edit/Delete actions; Add is re-enabled for the next record. The OPEN editor is itself an LI of that same
list (native 10da0f4 capture), so only control-free LI rows with DL components count as saved cards. This is not a directly repeated row
(Workday/Dayforce keep their own Add path).

Sequence per source record: Add -> bind the open editor to the actual `Education N` source record -> ordinary source-bound
field filling and readback -> every typed value checked against the CURRENT `Education N` component -> owned Update ->
independent card readback against the source -> receipt -> next Add.

Every action is re-verified at dispatch on the live element (native button[type=button], still inside its owner, still
the expected Add/Update), located with a quoted selector, and clicked inside a short submit guard; it is clicked at most
once per record. Ambiguity, a changed or submitting action, an editor that does not open or close, a card that does not
match, or saved cards that cannot be attributed are blockers, never repaired by clicking again, editing or deleting.
"""
import json
import re
import time
from playwright.sync_api import Error as PlaywrightError
from collections import Counter
from datetime import datetime

from .facts import entity_scope, key, norm

ENTITY_SECTION = {'education': 'Education'}
UNBOUND = ' (unbound inline editor)'
# The summary card's own component captions -> source record components.
CARD_COMPONENTS = {'school': 'school', 'field of study': 'field', 'degree': 'degree', 'period': 'period'}
SOURCE_COMPONENTS = {'school': 'School', 'field': 'Field of Study', 'degree': 'Degree', 'start': 'Start Date', 'end': 'End Date'}
# Editor control captions -> source record components.
EDITOR_ROLES = {'school': 'school', 'field of study': 'field', 'degree': 'degree', 'start date': 'start', 'end date': 'end'}
ROLE_LABELS = {'school': 'School', 'field': 'Field of study', 'degree': 'Degree', 'start': 'Start date', 'end': 'End date'}
ONGOING = {'present', 'current', 'ongoing', 'now'}
PERIOD = re.compile(r'(?i)^\s*([a-z]+\.?\s+\d{4})\s*[-–—]\s*([a-z]+\.?\s+\d{4}|present|current|now)\b')
ADD_TIMEOUT_S = 8.0
COMMIT_TIMEOUT_S = 8.0

# Re-checked on the live element immediately before a click; a stale capture is never trusted.
ACTION_CHECK_JS = r'''(e, [kind, ownerKey, attr]) => {
  const clean = t => (t || '').replace(/\s+/g, ' ').trim();
  if (!e.isConnected || e.getAttribute(attr) !== ownerKey) return 'the control no longer carries its collection identity';
  if (e.tagName !== 'BUTTON' || e.type !== 'button') return 'the control is not a native button[type=button]';
  if (e.disabled || e.getAttribute('aria-disabled') === 'true') return 'the control is disabled';
  const owner = e.closest('[data-jf-collection-owner]');
  if (!owner || owner.getAttribute('data-jf-collection-owner') !== ownerKey) return 'the control is outside its collection owner';
  const row=e.closest('li');
  if (row && row.querySelector('dl') && !row.querySelector('input:not([type=hidden]),select,textarea,[role=combobox],[aria-haspopup=listbox]'))
    return 'the control belongs to a saved card';
  if (kind === 'add') {
    if (!/^add education$/i.test(clean(e.getAttribute('aria-label'))) || !/^\+?\s*add$/i.test(clean(e.innerText)))
      return 'the control is no longer the Add Education action';
  } else if (!/^(?:update|save)$/i.test(clean(e.innerText || e.getAttribute('aria-label')))) {
    return 'the control is no longer the local Update action';
  }
  return '';
}'''
# Armed only around one owned click: any form submission it would cause is cancelled and reported.
GUARD_ON_JS = r'''() => {
  const w = window;
  if (w.__jobagentInlineGuardFn) w.removeEventListener('submit', w.__jobagentInlineGuardFn, true);
  w.__jobagentInlineSubmitted = false;
  w.__jobagentInlineGuardFn = ev => { ev.preventDefault(); ev.stopImmediatePropagation(); w.__jobagentInlineSubmitted = true; };
  w.addEventListener('submit', w.__jobagentInlineGuardFn, true);
}'''
GUARD_OFF_JS = r'''() => {
  const w = window;
  if (w.__jobagentInlineGuardFn) w.removeEventListener('submit', w.__jobagentInlineGuardFn, true);
  w.__jobagentInlineGuardFn = null;
  return !!w.__jobagentInlineSubmitted;
}'''


def bind(page, view):
    """Bind each open inline editor's controls to the source record the controller opened it for.

    Without a controller intent (an editor that was already open, or one opened by someone else) the controls keep an
    unscoped section, so no `Education N` fact can ever bind to them.

    Args:
        page: The page whose `_jobagent_inline_bindings` hold the controller's current intents.
        view: A freshly read PageView; its fields' sections and collections' `bound_section` are updated in place.
    """
    bindings = getattr(page, '_jobagent_inline_bindings', None) or {}
    counts = Counter(c['key'] for c in view.collections)
    for c in view.collections:
        c['bound_section'] = bindings.get(c['key']) if counts[c['key']] == 1 else None
    for f in view.fields:
        if not getattr(f, 'collection', ''):
            continue
        owners = [c for c in view.collections if c['key'] == f.collection and c['frame'] == f.frame]
        bound = owners[0]['bound_section'] if len(owners) == 1 else None
        entity = f.collection.split(':')[1] if f.collection.count(':') >= 2 else ''
        f.section = bound or ENTITY_SECTION.get(entity, entity.title()) + UNBOUND


def _month(text):
    for fmt in ('%B %Y', '%b %Y', '%b. %Y', '%m/%Y', '%Y-%m', '%m-%Y'):
        try:
            return datetime.strptime(str(text).strip(), fmt).strftime('%Y-%m')
        except ValueError:
            pass
    return None


def _role(label):
    return EDITOR_ROLES.get(norm(re.sub(r'(?i)\((?:optional|required)\)', '', label or '')))


def source_records(facts, entity):
    """The owner's source records for one collection entity.

    Args:
        facts: The filler's current facts.
        entity: The collection entity, e.g. 'education'.

    Returns:
        {N: {component: Fact}} for each `<Entity> N` record, in record order; None for a record whose components are
        ambiguous. Human, learned, lookup, condition and form facts are never source records.
    """
    found = {}
    for fact in facts:
        scope = entity_scope(fact.section)
        if not scope or scope[0] != entity or scope[1] is None or fact.record or fact.authority != 'owner':
            continue
        if fact.id.startswith(('human', 'condition:', 'learned:', 'lookup:', 'form.')):
            continue
        row = found.setdefault(scope[1], {})
        for component, alias in SOURCE_COMPONENTS.items():
            if alias in fact.aliases:
                row.setdefault(component, []).append(fact)
    return {n: (None if any(len(v) != 1 for v in row.values()) else {c: v[0] for c, v in row.items()})
            for n, row in sorted(found.items())}


def card_values(card):
    """A saved card's components by source role, or None when the card has unknown, duplicated or malformed content."""
    if card.get('malformed'):
        return None
    values = {}
    for item in card.get('components', []):
        role = CARD_COMPONENTS.get(norm(item['label']))
        if role is None or role in values:
            return None
        values[role] = item['value']
    return values


def _period(text):
    match = PERIOD.match(text or '')
    if not match:
        return None
    end = 'present' if norm(match[2]) in ONGOING else _month(match[2])
    start = _month(match[1])
    return (start, end) if start and end else None


def _source_values(fact):
    return {norm(x) for x in [fact.value, *fact.variants] if str(x).strip()}


def typed_problems(typed, record):
    """Mismatches between the values verified in an open editor and the CURRENT source record, before it is saved.

    Args:
        typed: {component: value read back from the editor}; '' for a component the source explicitly leaves blank.
        record: {component: Fact} for the record the editor was opened for.

    Returns:
        A list of problems; [] when every typed component is exactly that record's own component.
    """
    problems = []
    for role in SOURCE_COMPONENTS:
        fact = record.get(role)
        value = (typed.get(role) or '').strip()
        known = bool(fact and fact.value.strip())
        if known and not value:
            problems.append(f'{role}: the known source value was not entered')
        elif value and not known:
            problems.append(f'{role}: {value!r} was entered although the source record has no {role}')
        elif value and role in ('start', 'end'):
            want = 'present' if norm(fact.value) in ONGOING else _month(fact.value)
            if want is None or _month(value) != want:
                problems.append(f'{role}: {value!r} is not the source month {fact.value!r}')
        elif value and norm(value) not in _source_values(fact):
            problems.append(f'{role}: {value!r} is not the source {role} {fact.value!r}')
    return problems


def compare(card, record, typed=None):
    """Mismatches between a saved card and one source record ([] when it saves exactly that record).

    Args:
        card: A saved card as read by the reader (components, actions, malformed).
        record: {component: Fact} of the source record.
        typed: Optional values verified in the editor; a component typed blank must then be absent from the card.

    Returns:
        A list of problems. Dates are compared as ordered month boundaries from the source record itself, never from the
        card's duration suffix.
    """
    values = card_values(card)
    if values is None:
        return ['the saved card has unrecognised or malformed components']
    problems = []
    for role in ('school', 'field', 'degree'):
        fact = record.get(role)
        expected = [x for x in ([fact.value, *fact.variants] if fact else []) if str(x).strip()]
        if typed is not None and role in typed:
            expected = [typed[role]] if typed[role].strip() else []
        shown = values.get(role)
        if not expected:
            if shown:
                problems.append(f'{role}: the card shows {shown!r} although no value was entered')
            continue
        if shown is None:
            problems.append(f'{role}: missing from the saved card')
        elif norm(shown) not in {norm(x) for x in expected}:
            problems.append(f'{role}: the card shows {shown!r}, the source record is {expected[0]!r}')
    start, end = record.get('start'), record.get('end')
    if start or end:
        if not (start and end):
            problems.append('period: the source record has only one date boundary; not verifiable from the card')
        else:
            want = (_month(start.value), 'present' if norm(end.value) in ONGOING else _month(end.value))
            got = _period(values.get('period', ''))
            if None in want:
                problems.append('period: the source dates are not month-precise')
            elif got != want:
                problems.append(f"period: the card shows {values.get('period')!r}, the source is {start.value} - {end.value}")
    elif values.get('period'):
        problems.append('period: the card shows dates although the source record has none')
    return problems


def _signature(card):
    return tuple(sorted((norm(i['label']), norm(i['value'])) for i in card.get('components', [])))


def _selector(attr, value):
    """A CSS attribute selector whose value is a quoted string literal; page-controlled text never becomes selector code."""
    return f'[{attr}={json.dumps(value, ensure_ascii=False)}]'


class InlineCollections:
    """Per-filler state: receipts of saved cards and the record each open editor belongs to."""

    def __init__(self):
        self.intent = {}        # (step, collection key) -> source record number currently in the editor
        self.receipts = {}      # (step, collection key) -> [receipt]
        self.failed = {}        # (step, collection key) -> reason; nothing is clicked for it again
        self.actions = 0        # Add/Update clicks taken in this filler's lifetime (a fill uses only its own increase)

    # --- state -------------------------------------------------------------------------------------------------------
    def _bindings(self, page, step):
        current = {k: f'{ENTITY_SECTION[k.split(":")[1]]} {n}' for (s, k), n in self.intent.items() if s == step}
        page._jobagent_inline_bindings = current

    def _fail(self, filler, ident, reason):
        self.failed.setdefault(ident, reason)
        filler.events.append({'event': 'inline_collection_failed', 'collection': ident[1], 'reason': reason})

    @staticmethod
    def label(collection_key):
        """The human-readable blocker prefix for a collection key, e.g. 'Education (inline collection)'."""
        entity = collection_key.split(':')[1] if collection_key.count(':') >= 2 else collection_key
        return f'{ENTITY_SECTION.get(entity, entity.title())} (inline collection)'

    @staticmethod
    def excluded(f):
        """Controls of an editor not bound to a known source record are never planned or filled."""
        return bool(getattr(f, 'collection', '')) and f.section.endswith(UNBOUND)

    def _match(self, cards, receipts):
        """Attribute every saved card: [(card, receipt or None, record number or None)], or a problem."""
        signatures = Counter(_signature(c) for c in cards)
        if any(n > 1 for n in signatures.values()):
            return None, 'two saved cards have identical content'
        used, out = set(), []
        for card in cards:
            owner = [r for r in receipts if r['signature'] == _signature(card)]
            if len(owner) == 1 and id(owner[0]) not in used:
                used.add(id(owner[0]))
                out.append((card, owner[0], owner[0]['record']))
                continue
            out.append((card, None, None))
        missing = [r for r in receipts if id(r) not in used]
        if missing:
            return None, 'a saved card verified earlier is no longer shown unchanged: ' + ', '.join(
                r['section'] for r in missing)
        return out, ''

    def _dispatch(self, filler, ident, page, view, c, kind):
        """Click one owned Add/Update action once, after re-verifying the LIVE element and inside a submit guard.

        Args:
            filler: The filler (for events/failures).
            ident: (step, collection key).
            page: The page.
            view: The view the collection was read from (its frames).
            c: The collection record.
            kind: 'add' or 'update'.

        Returns:
            True when the click happened without any form submission; False after recording a blocker (no click, or a
            submission attempt that was cancelled, or an uncertain action that must not be retried).
        """
        attr = 'data-jf-collection-add' if kind == 'add' else 'data-jf-collection-update'
        frame = view.frames[c['frame']]
        locator = frame.locator(_selector(attr, c['key']))
        handle = None
        try:
            try:
                if locator.count() != 1:
                    self._fail(filler, ident, f'the {kind} control is not exactly one owned control now; not clicked')
                    return False
                handle = locator.element_handle(timeout=1500)
                reason = handle.evaluate(ACTION_CHECK_JS, [kind, c['key'], attr]) if handle else 'the control disappeared'
            except PlaywrightError:
                self._fail(filler, ident, f'the control changed while re-verifying; the {kind} action was not clicked')
                return False
            if reason:
                self._fail(filler, ident, f'{reason}; the {kind} action was not clicked')
                return False
            try:
                frame.evaluate(GUARD_ON_JS)
            except PlaywrightError:
                # Installation might have happened before the response failed.
                # No click is attempted, and removal is still best-effort.
                try:
                    frame.evaluate(GUARD_OFF_JS)
                except PlaywrightError:
                    pass
                self._fail(filler, ident, f'the submit guard could not be confirmed; the {kind} action was not clicked')
                return False
            click_error = None
            try:
                handle.click(timeout=3000)
            except PlaywrightError as exc:
                click_error = type(exc).__name__
            finally:
                try:
                    submitted = frame.evaluate(GUARD_OFF_JS)
                except PlaywrightError:
                    submitted = None
            self.actions += 1  # even a failed click may already have dispatched
            if submitted:
                self._fail(filler, ident, f'the {kind} click tried to submit a form; the submission was cancelled')
                return False
            if click_error or submitted is None:
                self._fail(filler, ident, f'the {kind} click could not be confirmed'
                           f'{" (" + click_error + ")" if click_error else ""}; its effect is unknown, so it was not retried')
                return False
            return True
        finally:
            if handle is not None:
                try:
                    handle.dispose()
                except PlaywrightError:
                    pass

    # --- controller --------------------------------------------------------------------------------------------------
    def step(self, filler, page, live, view, todo, unchanged, pending_resume):
        """Advance at most one collection by one action.

        Args:
            filler: The PlannedFiller (facts, cache, record_state, step, events).
            page: The page.
            live: Its LiveView (re-captured while waiting for the portal's response).
            view: The current view.
            todo: Controls the ordinary loop still has to fill this round.
            unchanged: The loop's predicate for a control whose verified value still stands.
            pending_resume: True while a resume upload has not been verified (parsers can create or replace cards).

        Returns:
            True when the page changed and must be re-read; False otherwise.
        """
        self._bindings(page, filler.step)
        if pending_resume:
            return False
        counts = Counter(c['key'] for c in view.collections)
        for c in view.collections:
            ident = (filler.step, c['key'])
            if ident in self.failed or c['entity'] not in ENTITY_SECTION:
                continue
            if counts[c['key']] != 1:
                self._fail(filler, ident, 'several inline collections share one owner; not choosing one')
                continue
            records = source_records(filler.facts, c['entity'])
            if not records:
                continue
            if any(r is None for r in records.values()):
                self._fail(filler, ident, 'a source record has several values for one component')
                continue
            intent = self.intent.get(ident)
            if c['editor_open']:
                if intent is None:
                    self._fail(filler, ident, 'an inline editor is open that was not opened for a known source record; '
                                              'its row is not filled or saved')
                    continue
                drafts = [f for f in view.fields if f.collection == c['key']]
                if c['unread_editor_controls'] or not drafts:
                    self._fail(filler, ident, 'the open editor has controls the reader could not identify')
                    continue
                pending = [f for f in drafts if not unchanged(f)]
                if any(key(f) in {key(t) for t in todo} for f in pending):
                    continue        # the ordinary loop fills and reads back the bound draft first
                if pending or any(f.invalid for f in drafts):
                    self._fail(filler, ident, 'editor values were not all verified (' + ', '.join(f.label for f in pending) +
                               '); the row is not saved')
                    continue
                if c['update_count'] != 1 or c['update_submits']:
                    self._fail(filler, ident, 'the editor has no single local Update control (submitting or ambiguous); '
                                              'the row is not saved')
                    continue
                return self._commit(filler, page, live, view, c, ident, records, drafts)
            if intent is not None:
                self._fail(filler, ident, f'the editor for {ENTITY_SECTION[c["entity"]]} {intent} closed without the owned Update')
                continue
            matched, problem = self._match(c['cards'], self.receipts.get(ident, []))
            if matched is None:
                self._fail(filler, ident, problem)
                continue
            represented = {n for _, r, n in matched if n is not None}
            for card, receipt, _ in matched:
                if receipt is not None:
                    continue
                # A card the filler did not save (portal prefill or resume parser) is verified only as an exact, complete
                # copy of one source record that no other card represents; anything else is left untouched and reported.
                exact = [n for n, record in records.items() if n not in represented and not compare(card, record)]
                if len(exact) != 1:
                    self._fail(filler, ident, 'an existing saved card does not exactly match one unrepresented source record '
                                              '(incomplete, different or ambiguous); it is not edited or called verified')
                    break
                represented.add(exact[0])
                self.receipts.setdefault(ident, []).append(
                    self._receipt(c, card, exact[0], records[exact[0]], self._existing_rows(card, records[exact[0]]),
                                  'existing card'))
            if ident in self.failed:
                continue
            missing = [n for n in records if n not in represented]
            if not missing:
                continue
            if c['add_submits']:
                self._fail(filler, ident, 'the Add control would submit the application')
                continue
            return self._add(filler, page, live, view, c, ident, missing[0])
        return False

    def _add(self, filler, page, live, view, c, ident, record):
        started = time.monotonic()
        while not c.get('add_enabled'):
            # The portal re-enables Add after the previous row is saved; wait for that, never click it disabled.
            if time.monotonic() - started >= ADD_TIMEOUT_S:
                self._fail(filler, ident, f'Add stayed disabled; {ENTITY_SECTION[c["entity"]]} {record} was not opened')
                return False
            page.wait_for_timeout(150)
            view = live.capture()
            owners = [x for x in view.collections if x['key'] == c['key']]
            if len(owners) != 1 or owners[0]['editor_open']:
                return True     # the collection changed while waiting: re-read it from the top
            c = owners[0]
        self.intent[(ident)] = record
        self._bindings(page, filler.step)
        if not self._dispatch(filler, ident, page, view, c, 'add'):
            self.intent.pop(ident, None)
            self._bindings(page, filler.step)
            return True
        started = time.monotonic()
        while time.monotonic() - started < ADD_TIMEOUT_S:
            fresh = live.capture()
            owners = [x for x in fresh.collections if x['key'] == c['key']]
            if len(owners) == 1 and owners[0]['editor_open']:
                filler.events.append({'event': 'inline_editor_opened', 'collection': c['key'], 'record': record,
                                      'wait_s': round(time.monotonic() - started, 2)})
                return True
            page.wait_for_timeout(150)
        self.intent.pop(ident, None)
        self._bindings(page, filler.step)
        self._fail(filler, ident, f'Add did not open an editor for {ENTITY_SECTION[c["entity"]]} {record} (not clicked again)')
        return True

    def _commit(self, filler, page, live, view, c, ident, records, drafts):
        record = self.intent[ident]
        section = f'{ENTITY_SECTION[c["entity"]]} {record}'
        # Re-read the CURRENT source now: the records passed in may predate a source refresh while the editor was open.
        current = source_records(filler.facts, c['entity'])
        if current.get(record) is None:
            self._fail(filler, ident, f'{section}: the source record is gone or ambiguous now; the row is not saved')
            return False
        source = current[record]
        rows, typed = [], {}
        known = {x.id: x for x in [*filler.facts, *getattr(filler, 'session_facts', {}).values()]}
        for f in drafts:
            if f.section != section:
                self._fail(filler, ident, 'an editor control is bound to another record')
                return False
            row = filler.record_state.get((filler.step, key(f)))
            decision = filler.cache.get(key(f))
            role = _role(f.label)
            if row and row.get('outcome') == 'verified':
                ids = [x for x in (row.get('fact_id') or '').split(',') if x]
                if ids and not all(x in known and entity_scope(known[x].section) == entity_scope(section) for x in ids):
                    self._fail(filler, ident, f'{f.label}: its value is not bound to the source record {section}')
                    return False
                rows.append(dict(row))
                if role:
                    typed[role] = f.value
            elif decision is not None and decision.value is None and not f.required and not f.value.strip():
                if role:
                    typed[role] = ''        # an empty optional control left empty: nothing to verify
            else:
                # A skipped control that shows a value (prefill, autocomplete) is unverified: never saved as is.
                self._fail(filler, ident, f'{f.label}: no verified value; the row is not saved')
                return False
        problems = typed_problems(typed, source)
        if problems:
            self._fail(filler, ident, f'{section}: editor values differ from the current source record ('
                       + '; '.join(problems) + '); the row is not saved')
            return False
        before = [_signature(x) for x in c['cards']]
        if not self._dispatch(filler, ident, page, view, c, 'update'):
            return True
        started = time.monotonic()
        card = None
        while time.monotonic() - started < COMMIT_TIMEOUT_S:
            fresh = live.capture()
            owners = [x for x in fresh.collections if x['key'] == c['key']]
            if len(owners) == 1 and not owners[0]['editor_open']:
                remaining = Counter(before)
                new = []
                for x in owners[0]['cards']:
                    if remaining[_signature(x)]:
                        remaining[_signature(x)] -= 1
                    else:
                        new.append(x)
                if len(owners[0]['cards']) == len(before) + 1 and not +remaining and len(new) == 1:
                    card = new[0]
                    break
            page.wait_for_timeout(150)
        self.intent.pop(ident, None)
        self._bindings(page, filler.step)
        if card is None:
            self._fail(filler, ident, f'Update did not save exactly one new card for {section} (not clicked again)')
            return True
        problems = compare(card, source, typed)
        if problems:
            self._fail(filler, ident, f'the saved card for {section} does not match: ' + '; '.join(problems))
            return True
        receipt = self._receipt(c, card, record, source, rows, 'saved by owned Update')
        receipt['typed'] = typed
        self.receipts.setdefault(ident, []).append(receipt)
        filler.events.append({'event': 'inline_collection_committed', 'collection': c['key'], 'record': record,
                              'card': card, 'wait_s': round(time.monotonic() - started, 2)})
        return True

    @staticmethod
    def _existing_rows(card, record):
        """Report rows for an adopted existing card: the card's own shown value (or the source month) and its source."""
        values = card_values(card) or {}
        rows = []
        for role, fact in record.items():
            shown = values.get(role) if role in ('school', 'field', 'degree') else fact.value
            rows.append({'label': ROLE_LABELS[role], 'kind': 'text', 'answer': shown or '', 'chosen': shown or '',
                         'fact_id': fact.id, 'source': fact.source, 'identity': '', 'required': False})
        return rows

    def _receipt(self, c, card, record, source, rows, origin):
        return {'collection': c['key'], 'entity': c['entity'], 'record': record,
                'section': f'{ENTITY_SECTION[c["entity"]]} {record}', 'signature': _signature(card),
                'card': {'components': card['components'], 'actions': card['actions']}, 'origin': origin,
                'source_ids': {k: v.id for k, v in source.items()}, 'rows': rows}

    # --- verification ------------------------------------------------------------------------------------------------
    def verify(self, step, view, facts):
        """Re-read every inline collection of the current page step from its saved cards, against the CURRENT source.

        A collection whose whole owner vanished after this step saved rows or opened an editor is a blocker, never
        forgotten; earlier page steps are not re-presented.

        Args:
            step: The filler's current page step.
            view: The current view.
            facts: The current facts.

        Returns:
            (checks, blockers): checks are (receipt, card or None, problems); blockers are page blockers.
        """
        checks, blockers = [], []
        counts = Counter(c['key'] for c in view.collections)
        present = {c['key'] for c in view.collections}
        for (s, k) in sorted({*self.receipts, *self.intent}):
            if s != step or k in present:
                continue
            label = self.label(k)
            blockers.append(f'{label}: the collection is no longer on the page; its saved or open rows cannot be re-read')
            for receipt in self.receipts.get((s, k), []):
                checks.append((receipt, None, ['the collection is no longer on the page']))
        for c in view.collections:
            if c['entity'] not in ENTITY_SECTION:
                continue
            ident = (step, c['key'])
            records = source_records(facts, c['entity'])
            receipts = self.receipts.get(ident, [])
            if not records and not receipts:
                continue
            label = self.label(c['key'])
            if ident in self.failed:
                blockers.append(f'{label}: {self.failed[ident]}')
            if counts[c['key']] != 1:
                blockers.append(f'{label}: several inline collections share one owner')
                continue
            if c['editor_open']:
                blockers.append(f'{label}: an inline editor is still open (its row is not saved)')
            matched, problem = self._match(c['cards'], receipts)
            if matched is None:
                blockers.append(f'{label}: {problem}')
                for receipt in receipts:
                    checks.append((receipt, None, [problem]))
                continue
            for card, receipt, _ in matched:
                if receipt is None:
                    blockers.append(f'{label}: a saved card is not attributed to a source record')
                    continue
                record = records.get(receipt['record'])
                if not record:
                    problems = ['the source record is gone or ambiguous now']
                else:
                    typed = receipt.get('typed')
                    problems = compare(card, record, typed)
                    # The card must still be the CURRENT source: a value typed from an older source is not verified.
                    for role, value in (typed or {}).items():
                        fact = record.get(role)
                        if role in ('school', 'field', 'degree') and fact and value.strip() and \
                                norm(value) not in _source_values(fact):
                            problems.append(f'{role}: the source record changed since the card was saved')
                    if {k: v.id for k, v in record.items()} != receipt['source_ids']:
                        problems.append('the source record components changed')
                checks.append((receipt, card, problems))
                if problems:
                    blockers.append(f"{label}: {receipt['section']} " + '; '.join(problems))
            represented = {r['record'] for r in receipts}
            missing = [n for n in records if n not in represented]
            if missing and ident not in self.failed:
                blockers.append(f'{label}: ' + ', '.join(f'{ENTITY_SECTION[c["entity"]]} {n}' for n in missing) +
                                ' not entered')
        return checks, list(dict.fromkeys(blockers))

    def report_rows(self, step, view, facts, page_no):
        """Application report rows for every saved card's components, verified from the card on the current page.

        Args:
            step: The filler's current page step.
            view: The current view.
            facts: The current facts.
            page_no: The application page number for the rows.

        Returns:
            (rows, blockers): one row per entered/adopted component with the accepted answer, its source, the card's
            readback and a `collection_receipt`; and the same blockers as `verify`.
        """
        checks, blockers = self.verify(step, view, facts)
        out = []
        for receipt, card, problems in checks:
            values = (card_values(card) or {}) if card else {}
            ok = card is not None and not problems
            meta = {'collection': receipt['collection'], 'record': receipt['record'], 'origin': receipt['origin'],
                    'card': receipt['card'], 'source_ids': receipt['source_ids'], 'problems': problems,
                    'readback_evidence': 'saved summary card; dates verified as ordered month boundaries of its Period'}
            for row in receipt['rows']:
                role = _role(row.get('label', ''))
                shown = values.get('period' if role in ('start', 'end') else role, '') if role else ''
                answer = row.get('answer') or ''
                out.append({'page': page_no, 'section': receipt['section'], 'label': row.get('label', ''),
                            'kind': row.get('kind', 'text'), 'required': bool(row.get('required')),
                            'identity': row.get('identity', ''), 'field_key': row.get('field_key'),
                            'fact_id': row.get('fact_id', ''), 'options': [], 'before': row.get('before', ''),
                            'answer': answer, 'why': 'inline editor value saved and read back from its own summary card',
                            'source': row.get('source') or ('source record ' + receipt['section']),
                            'flag': '' if ok else 'saved card is not verified against the source record',
                            'filled': (row.get('chosen') or answer) if ok else '', 'error': '; '.join(problems),
                            'answered': ok, 'frame': row.get('frame'), 'slot': row.get('slot', 0), 'clear': False,
                            'readback': shown if card else '(collection or card gone)', 'verified': ok,
                            'outcome': 'verified' if ok else 'mismatch', 'held_file_sha256': None,
                            'upload_verification': None, 'replaced_attachment_count': 0,
                            'collection_receipt': meta})
        return out, blockers
