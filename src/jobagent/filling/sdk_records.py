"""SAP SmartRecruiters SDK inline records: oc-experience / oc-education on any tenant.

Captured natively (editors opened and cancelled, nothing saved): each section has one `Add <entity> entry` component whose
inner native button opens ONE inline editor, not a dialog; the editor's controls belong to named components; its local
`Save <entity> entry` is a native type=button outside any form.

Sequence per source record: bind the record -> one Add -> pin the DOM node of the editor it opened, once it has settled
and holds nothing the record does not state -> fill that record's literal components one at a time, each read back -> one
guarded local Save -> wait for exactly one more saved entry to settle -> verify its card -> next record. A different editor
node in the same section is never touched.

Captured collapsed cards show years only. Owned Edit/Cancel inspections read full dates from the saved editor before a
record is adopted; a year is never treated as proof of a month. Unknown cards still block. Nothing here clicks Submit,
Next or a data-containing row's Delete. Once per section, an unbound editor that stays completely empty can be cancelled
when every source summary is already saved. The original set of recognized empty rows (left by that Cancel, or keeping the
completed section invalid) can be removed after source records are verified; those records are inspected again afterwards.
A Cancel is prevented if the editor's controls change before the click is delivered. No editor control reaches a model.
"""
import json
import re
import time
from collections import Counter
from datetime import datetime

from playwright.sync_api import Error as PlaywrightError

from jobagent.tools import forms
from jobagent.tools.shadow import field_element

from .facts import entity_scope, key, norm
from .sdk_cards import CardAudits, edit_target, empty_delete_target, summary_matches
from . import sdk_confirmation

ENTITIES = ('experience', 'education')          # the order in which sections are entered
SOURCE_GROUP = {'experience': 'employment', 'education': 'education'}
# editor component role -> the alias the compiled source record component carries
SOURCE_ALIASES = {
    'experience': {'title': 'Job Title', 'company': 'Company', 'location': 'location', 'start': 'Start Date',
                   'end': 'End Date', 'current': 'Currently work here', 'description': 'Description'},
    'education': {'school': 'School', 'field': 'Field of Study', 'degree': 'Degree', 'location': 'location',
                  'start': 'Start Date', 'end': 'End Date', 'current': 'Currently work here', 'description': 'Description'},
}
NOTE_ALIAS = 'instructions'     # a free-text note the owner attached to one record
IDENTITY = {'experience': ('title', 'company'), 'education': ('school',)}
# "current" first: it decides whether an end date applies at all.
FILL_ORDER = ('current', 'title', 'company', 'school', 'field', 'degree', 'location', 'start', 'end', 'description')
ONGOING = {'present', 'current', 'ongoing', 'now'}
RECORD_ID = re.compile(r'/answer/\d+$')
ACTION_TIMEOUT_S = 8.0
SETTLE_S = 1.0          # how long a newly opened editor, or the entries after a Save, must read the same
UNMAPPED = ('the saved entry has a card shape that has not been captured and mapped yet, so what it holds cannot be verified')
AUDITS_PER_RECORD = 3   # full inspections of one record per section, plus one more for every empty row removed there

# Whether a node still sits in the very editor that was pinned (reader node identity, not a section or a position).
SAME_EDITOR_JS = r'''(e, [entity, editor]) => {
  const registry = window.__jobagentFieldNodes;
  for (let a = e; a; a = a.parentElement || a.getRootNode()?.host)
    if (a.localName === 'oc-' + entity + '-edit-form')
      return !!registry && a.isConnected && registry.epoch + ':' + registry.ids.get(a) === editor;
  return false;
}'''
ACTION_CHECK_JS = r'''(e, [entity, kind, action, editor]) => {
  if (!e.isConnected || e.getAttribute('data-jf-sdk-action') !== action) return 'the control no longer carries its section identity';
  if (e.tagName !== 'BUTTON' || e.type !== 'button' || e.form) return 'the control is not a native button[type=button] outside any form';
  if (e.disabled || e.getAttribute('aria-disabled') === 'true') return 'the control is disabled';
  const host = e.getRootNode().host;
  const name = kind === 'add' ? 'Add ' + entity + ' entry' : kind === 'save' ? 'Save ' + entity + ' entry' : 'Cancel adding ' + entity + ' entry';
  const names=kind==='cancel'?[name,'Cancel editing '+entity+' entry']:[name];
  if (!host || host.localName !== 'spl-button' || !names.includes(host.getAttribute('aria-label')) || host.hasAttribute('disabled'))
    return 'the control is no longer inside the "' + name + '" component';
  const wrapper = host.parentElement;
  const test = kind === 'add' ? 'add-' + entity : entity + '-' + kind;
  if (!wrapper || wrapper.localName !== 'oc-button' || wrapper.getAttribute('data-test') !== test || !host.closest('oc-' + entity))
    return 'the control is outside its own section';
  if (kind !== 'add') {
    const form = host.closest('oc-' + entity + '-edit-form'), registry = window.__jobagentFieldNodes;
    if (!form) return 'the control is outside the open editor';
    if (!registry || registry.epoch + ':' + registry.ids.get(form) !== editor) return 'the open editor was replaced';
  }
  if (host.closest('form button, a')) return 'the control is nested inside another action';
  return '';
}'''
# Armed only around one owned click. `submit` does not cross shadow boundaries, so every root on the way up is watched.
GUARD_ON_JS = r'''e => {
  const w = window;
  const guard = {targets: [w], hit: false};
  for (let root = e.getRootNode(); root && root.host; root = root.host.getRootNode()) guard.targets.push(root);
  guard.fn = ev => { ev.preventDefault(); ev.stopImmediatePropagation(); guard.hit = true; };
  guard.targets.forEach(t => t.addEventListener('submit', guard.fn, true));
  w.__jobagentSdkGuard = guard;
}'''
GUARD_OFF_JS = r'''() => {
  const guard = window.__jobagentSdkGuard;
  if (!guard) return null;
  guard.targets.forEach(t => t.removeEventListener('submit', guard.fn, true));
  window.__jobagentSdkGuard = null;
  return guard.hit;
}'''

# Every native control of the pinned editor, through shadow roots, as one comparable string; null when the editor is no
# longer that node, or (blank) when a control the reader mapped holds anything. Unmapped internals (a closed date popup)
# are not assumed empty, only required to stay exactly as they were.
EDITOR_STATE_JS = r'''(e,[entity,editor,blank])=>{
  if(!e.isConnected||e.type!=='button'||e.form||e.disabled||e.getAttribute('aria-disabled')==='true')return null;
  const form=e.getRootNode().host?.closest('oc-'+entity+'-edit-form'),reg=window.__jobagentFieldNodes;
  if(!form||!reg||reg.epoch+':'+reg.ids.get(form)!==editor)return null;
  const found=[];let filled=false;
  const visit=n=>{
    if(n.matches('input,textarea,select,[contenteditable]')&&!['button','submit','reset','image'].includes(n.type)){
      const toggle=n.type==='checkbox'||n.type==='radio';
      const value=toggle?String(n.checked):n.matches('input,textarea,select')?String(n.value):String(n.textContent);
      if(n.hasAttribute('data-jf')&&(toggle?n.checked:value.trim()))filled=true;
      found.push([n.localName,n.type||'',value]);
    }
    const root=(window.__jobagentRoot&&window.__jobagentRoot(n))||n.shadowRoot;
    if(root)for(const child of root.children)visit(child);
    for(const child of n.children)visit(child);
  };
  visit(form);
  return blank&&filled?null:JSON.stringify(found);
}'''
CANCEL_GUARD_ON_JS = r'''(e,[entity,editor,blank,expected])=>{
  const read=(''' + EDITOR_STATE_JS + r''');
  const guard={element:e,blocked:false};
  guard.fn=event=>{
    if(guard.blocked||read(e,[entity,editor,blank])!==expected){
      guard.blocked=true;event.preventDefault();event.stopImmediatePropagation();
    }
  };
  for(const name of ['pointerdown','mousedown','pointerup','mouseup','click'])e.addEventListener(name,guard.fn,true);
  window.__jobagentCancelGuard=guard;
}'''
CANCEL_GUARD_OFF_JS = r'''()=>{
  const guard=window.__jobagentCancelGuard;if(!guard)return null;
  for(const name of ['pointerdown','mousedown','pointerup','mouseup','click'])guard.element.removeEventListener(name,guard.fn,true);
  window.__jobagentCancelGuard=null;return guard.blocked;
}'''

EMPTY_CLICK_ON_JS = r'''(e,entity)=>{
  const guard={element:e,blocked:false};
  guard.fn=event=>{
    const host=e.getRootNode().host,entry=host?.closest('oc-'+entity+'-entry');
    if(!e.isConnected||e.type!=='button'||e.form||e.disabled||e.getAttribute('aria-disabled')==='true'||
        !entry||!('''+forms.SDK_EMPTY_ENTRY_JS+r''')(entry,entity,'oc-'+entity+'-entry')){
      guard.blocked=true;event.preventDefault();event.stopImmediatePropagation();
    }
  };
  for(const name of ['pointerdown','mousedown','click'])e.addEventListener(name,guard.fn,true);
  window.__jobagentEmptyClickGuard=guard;
}'''
EMPTY_CLICK_OFF_JS = r'''()=>{
  const guard=window.__jobagentEmptyClickGuard;if(!guard)return null;
  for(const name of ['pointerdown','mousedown','click'])guard.element.removeEventListener(name,guard.fn,true);
  window.__jobagentEmptyClickGuard=null;return guard.blocked;
}'''


def unmapped_cards(page, view, info):
    """The saved cards of a section: [] when it holds none, None when it holds any (their shape is not mapped yet)."""
    return None if info['saved'] else []


def _title(entity):
    return entity.title()


def bind(page, view):
    """Attach the controller's current record binding to each open SDK editor.

    A bound editor's fields name the record in their section; an editor nobody here opened stays "(unbound)". Neither section
    is a numbered entity row, so no other source can be projected onto or reordered by these controls.
    """
    bindings = getattr(page, '_jobagent_sdk_bindings', None) or {}
    counts = Counter(info['key'] for info in view.sdk)
    for info in view.sdk:
        bound = bindings.get(info['key']) if counts[info['key']] == 1 else None
        if bound and (not bound[2] or bound[2] != info['editor_id']):
            bound = None                # the record belongs to one editor node, not to whatever the section now shows
        info['bound_record'] = bound[0] if bound else None
        if not bound:
            continue
        for f in view.fields:
            if f.sdk == info['key'] and f.frame == info['frame']:
                f.section = f'{_title(info["entity"])} SDK editor (record {bound[1]})'


def history_records(facts, entity):
    """The sourced history records of one section, in source order.

    Records are identified by their source record id, never by a row number that a portal projection may reassign.

    Args:
        facts: The filler's current facts (owner profile and the job's tailored resume).
        entity: 'experience' or 'education'.

    Returns:
        {record id: {role: [Fact, ...]}}.
    """
    records = {}
    for fact in facts:
        scope = entity_scope(fact.section)
        if not scope or scope[0] != SOURCE_GROUP[entity] or fact.record or fact.authority not in ('owner', 'resume'):
            continue
        record_id = fact.id.rpartition('/')[0]
        if not RECORD_ID.search(record_id):
            continue
        row = records.setdefault(record_id, {})
        for role, alias in (*SOURCE_ALIASES[entity].items(), ('note', NOTE_ALIAS)):
            if alias in fact.aliases:
                row.setdefault(role, []).append(fact)
    return records


def _month(text):
    month = forms.month_of(text)
    if month:
        return month
    for fmt in ('%Y-%m-%d', '%m/%d/%Y', '%B %d, %Y'):
        try:
            return datetime.strptime(str(text).strip(), fmt).strftime('%Y-%m')
        except ValueError:
            pass
    return None


def record_values(entity, row):
    """What each editor component of one source record must hold.

    Args:
        entity: 'experience' or 'education'.
        row: {role: [Fact, ...]} from `history_records`.

    Returns:
        ({role: value}, [problems]). '' means the source leaves that component blank; an ongoing record has an empty end and
        'checked' for current. Any problem means nothing of this section may be entered.
    """
    problems, facts = [], {}
    for role, found in row.items():
        if role == 'note':
            continue                    # reported by the controller, never typed and never used to change a value
        if len(found) != 1:
            problems.append(f'several source values for {role}')
        elif found[0].instructions:
            problems.append(f'the source {role} carries a conditional rule')
        else:
            facts[role] = found[0]
    text = {role: fact.value.strip() for role, fact in facts.items()}
    values = {role: text.get(role, '') for role in SOURCE_ALIASES[entity]}
    for role in (*IDENTITY[entity], 'start', 'end'):
        if not text.get(role):
            problems.append(f'no source {role}')
    ongoing = norm(text.get('end', '')) in ONGOING
    stated = norm(text.get('current', ''))
    if stated and (stated in ('true', 'yes', 'checked')) != ongoing:
        problems.append('the source current flag contradicts its end date')
    values['current'] = 'checked' if ongoing else ''
    months = {}
    for role in ('start', 'end'):
        values[role] = ''
        if not text.get(role) or role == 'end' and ongoing:
            continue
        months[role] = _month(text[role])
        if months[role] is None:
            problems.append(f'the source {role} does not state a month and year')
        else:
            values[role] = months[role][5:] + '/' + months[role][:4]
    if len(months) == 2 and all(months.values()) and months['start'] > months['end']:
        problems.append('the source start is after its end')
    return values, problems


def _literal(text):
    return re.sub(r'\s+', ' ', str(text or '').strip()).casefold()


def holds(role, shown, want):
    """Whether a control or card component holds exactly the sourced value."""
    if role == 'current':
        return (shown == 'checked') == (want == 'checked')
    if role in ('start', 'end') and want:
        return forms.component_month_of(shown) == forms.month_of(want)
    return _literal(shown) == _literal(want)


def card_matches(card, values):
    """Whether a mapped card ({role: shown value}) is exactly the record `values`; unknown or missing components are not."""
    if set(card) - set(values):
        return False
    for role, want in values.items():
        if role == 'current':
            if 'current' in card and not holds(role, card[role], want):
                return False
        elif role == 'end' and values['current']:
            if norm(card.get('end', '')) not in ONGOING:
                return False
        elif role in ('description', 'location'):
            if role in card and not holds(role, card[role], want):
                return False
        elif not holds(role, card.get(role, ''), want):
            return False
    return True


def unexpected_values(drafts, values):
    """Captions of controls in a newly opened editor that hold something its bound record does not state.

    A new editor is expected blank. A default is tolerated only when it is exactly the record's own value for that component,
    so that entering the record overwrites nothing.
    """
    found = []
    for f in drafts:
        want = values.get(f.sdk_role, '')
        if f.sdk_role == 'current':
            bad = f.value == 'checked' and want != 'checked'
        else:
            bad = bool(f.value.strip()) and not (want and holds(f.sdk_role, f.value, want))
        if bad:
            found.append(f.label)
    return found


def editor_contents(view, info):
    """A comparable reading of a section's single open editor, or None when there is not exactly one."""
    if info['editors'] != 1 or not info['editor_id']:
        return None
    return (info['editor_id'], tuple((f.sdk_role, f.value, bool(f.invalid)) for f in view.fields
                                     if f.sdk == info['key'] and f.frame == info['frame']),
            tuple(info['missing_roles']), info['unread_editor_controls'])


def blank_editor(view, info, editor):
    """Whether the section's only editor is that node, fully mapped, cancellable and empty in every role control."""
    if info['editors'] != 1 or not editor or info['editor_id'] != editor:
        return False
    if info['problems'] or info['unread_editor_controls'] or info['missing_roles']:
        return False
    drafts = [f for f in view.fields if f.sdk == info['key'] and f.frame == info['frame']]
    if not drafts or len({f.sdk_role for f in drafts}) != len(drafts) or any(f.value for f in drafts):
        return False
    return bool(info.get('cancel_safe') and info.get('cancel_enabled'))


def sources_summarised(info, targets):
    """Whether the closed cards are, one to one by year-only summary, all the source records (not a full-date proof)."""
    cards = info.get('cards', [])
    if not targets or len(cards) != len(info['saved']):
        return False
    candidates = []
    for card in cards:
        hits = [rid for rid, values in targets.items()
                if card['known'] and summary_matches(info['entity'], card['summary'], values)]
        if len(hits) != 1:
            return False
        candidates.extend(hits)
    return len(candidates) == len(set(candidates)) and set(candidates) == set(targets)


def attribute(cards, targets):
    """The record ids the saved cards hold, or None when a card matches no record, several, or one already accounted for."""
    held = set()
    for card in cards:
        matches = [ident for ident, values in targets.items() if card_matches(card, values)]
        if len(matches) != 1 or matches[0] in held:
            return None
        held.add(matches[0])
    return held


class SdkRecords:
    """State of one filler's SDK record sections; at most one Add and one Save are ever dispatched per record."""

    def __init__(self, card_reader=unmapped_cards, timeout_s=ACTION_TIMEOUT_S, settle_s=SETTLE_S):
        self.card_reader = card_reader
        self.timeout_s = timeout_s
        self.settle_s = settle_s
        self.intent = {}        # (step, key) -> (record id, source position, node id of the editor pinned after Add)
        self.failed = {}        # (step, key) -> why nothing more happens in that section
        self.attempts = Counter()
        self.places = {}        # (step, key, record id) -> the location the strict picker accepted, or '' when left blank
        self.noted = set()
        self.receipts = {}      # (step, key) -> record ids whose saved card was verified
        self.actions = 0        # fills and clicks; extends the filler's round budget
        self.audits = CardAudits()
        self.blank_cancelled = set()    # (step, key): one empty-editor Cancel per section, whatever node appears later
        self.empty_original = {}        # (step, key) -> node ids of the first set of empty rows eligible for removal
        self.empty_deleted = {}         # (step, key) -> node ids a Delete was dispatched for
        self.saved_once = {}            # (step, key) -> record ids whose one Save produced one more entry
        self.audit_counts = Counter()   # (step, key, record id) -> inspections opened
        self.unconfirmed_steps = set()  # a local mutation's effect is unknown: do not act on another SDK section
        self.dismissed_confirmations = set()

    @staticmethod
    def excluded(f):
        """SDK editor controls are only ever filled from their bound record here, never by the planner or a model."""
        return bool(f.sdk)

    @staticmethod
    def label(ident):
        """The name a section is reported under, from its (step, key)."""
        return _title(ident[1].partition(':')[2]) + ' (SDK inline records)'

    def _bindings(self, page, step):
        page._jobagent_sdk_bindings = {k: v for (at, k), v in self.intent.items() if at == step}
        page._jobagent_sdk_bindings.update({k:(v['record'],v['position'],v['editor'])
            for (at,k),v in self.audits.open.items() if at==step and v.get('editor')})

    def _targets(self, ident, checked):
        """Record values as entered: an optional location holds what its strict picker accepted, or nothing."""
        return {r: {**values, 'location': self.places[(*ident, r)]} if (*ident, r) in self.places else dict(values)
                for r, (values, _) in checked.items()}

    def _cards(self, page, view, info):
        """(cards or None, error text). A mapper that raises or returns something else never counts as a reading."""
        try:
            cards = self.card_reader(page, view, info)
            if cards is None and self.card_reader is unmapped_cards:
                cards = self.audits.cards((getattr(self, '_step', 0), info['key']), info)
        except Exception as exc:
            return None, f'the saved-card reader failed ({type(exc).__name__})'
        if cards is not None and (not isinstance(cards, list) or len(cards) != len(info['saved'])
                                  or not all(isinstance(c, dict) for c in cards)):
            return None, 'the saved-card reader did not account for exactly the saved entries'
        return cards, ''

    def _fail(self, filler, ident, reason):
        self.failed[ident] = reason
        filler.events.append({'event': 'sdk_records_blocked', 'section': ident[1], 'reason': reason})
        return False

    def step(self, filler, page, live, view, rows, pending_resume):
        """Advance one owned section, with bounded local actions and readback.

        Args:
            filler: The PlannedFiller (facts, step, events, record_state).
            page: The page.
            live: Its LiveView, re-captured while waiting for the portal.
            view: The current view.
            rows: The filler's field records; a verified editor control is appended to it.
            pending_resume: True while a resume upload is unverified (a parser can add or replace entries).

        Returns:
            True when the page changed and must be re-read.
        """
        self._bindings(page, filler.step)
        self._step = filler.step
        self._observe(view)
        if filler.step in self.unconfirmed_steps:
            return False
        # An interrupted run may leave the provider's deletion dialog open. No
        # is a bounded recovery; a fresh owned Delete is required before any Yes.
        for frame in {i['frame'] for i in view.sdk}:
            try:
                dialog = sdk_confirmation.read(view, frame)
            except (PlaywrightError, forms.FillError):
                info = next(i for i in view.sdk if i['frame'] == frame)
                self.unconfirmed_steps.add(filler.step)
                return self._fail(filler, (filler.step, info['key']), 'an unrecognized SDK dialog is open; nothing was clicked')
            if dialog:
                matches = [i for i in view.sdk if i['frame'] == frame and i['entity'] == dialog['entity']]
                if len(matches) != 1:
                    info = next(i for i in view.sdk if i['frame'] == frame)
                    self.unconfirmed_steps.add(filler.step)
                    return self._fail(filler, (filler.step, info['key']), 'an unrelated or ambiguous dialog is open; nothing was clicked')
                return self._dismiss_confirmation(filler, page, live, view, matches[0], dialog)
        if pending_resume:
            return False
        counts = Counter(info['key'] for info in view.sdk)
        for info in sorted(view.sdk, key=lambda i: ENTITIES.index(i['entity'])):
            entity, ident = info['entity'], (filler.step, info['key'])
            if ident in self.failed:
                continue
            if counts[info['key']] != 1:
                self._fail(filler, ident, 'the section appears more than once; not choosing one')
                continue
            if info['problems']:
                self._fail(filler, ident, 'unrecognised section: ' + '; '.join(info['problems']))
                continue
            records = history_records(filler.facts, entity)
            checked = {r: record_values(entity, row) for r, row in records.items()}
            targets = self._targets(ident, checked)
            if ident in self.audits.open:
                if self._audit_step(filler,page,live,view,info,ident,targets):return True
                continue
            for n, (record_id, row) in enumerate(records.items(), 1):
                if row.get('note') and (ident, record_id) not in self.noted:
                    self.noted.add((ident, record_id))
                    filler.events.append({'event': 'sdk_record_note_not_applied', 'section': info['key'], 'record': n,
                                          'detail': 'the record carries an owner note; its primary source values are typed '
                                                    'unchanged and no other degree or subject is chosen or made up'})
            problems = [f'source record {n}: {", ".join(found)}'
                        for n, (_, found) in enumerate(checked.values(), 1) if found]
            intent = self.intent.get(ident)
            if info['editors']:
                if info['editors'] != 1 or intent is None:
                    if info['editors']==1 and intent is None and self._cancel_blank_editor(filler,page,live,view,info,ident,targets):
                        return True
                    if ident in self.failed:continue
                    self._fail(filler, ident, 'an inline editor is open that was not opened here for a known source record; '
                                              'it is not filled or saved')
                elif not intent[2] or info['editor_id'] != intent[2]:
                    self._fail(filler, ident, 'the open editor is not the one opened here for the bound record (it was '
                                              'replaced); nothing in it is changed or saved')
                elif problems or intent[0] not in targets:
                    self._fail(filler, ident, '; '.join(problems) or 'the bound source record is no longer available')
                elif self._advance(filler, page, live, view, info, ident, targets, rows):
                    return True
                continue
            if intent is not None:
                self._fail(filler, ident, 'the editor opened here closed without its Save')
                continue
            cards, error = self._cards(page, view, info)
            if error:
                self._fail(filler, ident, error + '; nothing was added')
                continue
            if cards is None:
                if any(other['editors'] for other in view.sdk if other['key']!=info['key']):continue
                if self._begin_audit(filler,page,live,view,info,ident,targets):return True
                if ident in self.failed:continue
                filler.events.append({'event': 'sdk_saved_entry_unmapped', 'section': info['key'],
                                      'saved_entry_structure': info['saved']})
                self._fail(filler, ident, f'the section already holds {len(info["saved"])} saved entr(y/ies): {UNMAPPED}; '
                                          'nothing was added, to avoid a duplicate')
                continue
            if not records:
                if info['required'] and not cards:
                    self._fail(filler, ident, 'this required history has no sourced record; none was invented')
                continue
            if problems:
                self._fail(filler, ident, '; '.join(problems) + '; no entry was added')
                continue
            held = attribute(cards, targets)
            if held is None:
                self._fail(filler, ident, 'the saved cards cannot each be attributed to one distinct source record')
                continue
            if self.saved_once.get(ident, set()) - held:
                self._fail(filler, ident, 'a record saved once here is not among the verified cards; it is not added again')
                continue
            self.receipts[ident] = held
            remaining = [r for r in targets if r not in held]
            original = self.empty_original.get(ident, set()) - self.empty_deleted.get(ident, set())
            pending = any(c['id'] in original for c in info.get('empty_cards', []))
            if (not remaining and info.get('empty_entries') and (info['validation_messages'] or pending)
                    and not any(i['editors'] for i in view.sdk)):
                if self._remove_empty(filler,page,live,view,info,ident):return True
                return False
            if not remaining or any(other['editors'] for other in view.sdk):
                continue                # complete, or another editor is open: one editor at a time
            if self._add(filler, page, live, info, ident, (remaining[0], list(targets).index(remaining[0]) + 1),
                         targets[remaining[0]]):
                return True
        return False

    def _cancel_blank_editor(self,filler,page,live,view,info,ident,targets):
        """Cancel an empty validation-expanded editor only when all source summaries already exist.

        The same editor must read empty for the settle period, again immediately before the click, and when the click is
        delivered. Returns False without a failure when the editor was never eligible.
        """
        editor = info['editor_id']

        def empty(view, now):
            """The unchanged-and-empty reading of this editor and its section's cards, or None."""
            if not blank_editor(view, now, editor) or not sources_summarised(now, targets):
                return None
            return repr((editor_contents(view, now), now['cards']))
        first = empty(view, info)
        if first is None:
            return False
        if ident in self.blank_cancelled:
            return self._fail(filler, ident, 'an empty editor in this section was already cancelled once; another is not '
                                             'cancelled')
        view, ready = self._wait(page, live, info, self._settled(empty))
        if ready is None:
            return self._fail(filler, ident, 'the unbound editor did not stay empty and unchanged; it was not cancelled')
        settled = empty(view, ready)
        baseline = self._editor_state(view, ready, editor, True)
        view = live.capture()
        now = self._current(view, ready)
        if baseline is None or now is None or empty(view, now) != settled:
            return self._fail(filler, ident, 'the unbound editor did not stay empty and unchanged; it was not cancelled')
        self.blank_cancelled.add(ident)
        before = [c['summary'] for c in now['cards']]
        if not self._dispatch(filler, ident, view, now, 'cancel', editor, unchanged=baseline, blank=True):
            return False
        _, closed = self._wait(page, live, info, self._settled(
            lambda _, i: repr((i['cards'], i['empty_cards'], i['saved'])) if not i['editors'] else None))
        if closed is None or [c['summary'] for c in closed['cards']] != before or len(closed['saved']) != len(before):
            return self._fail(filler, ident, 'the saved summaries changed while cancelling the empty editor; not retried')
        if closed['empty_cards']:
            # Eligible for removal even if the validation summary cleared; rows appearing later are not added to this set.
            self.empty_original.setdefault(ident, {c['id'] for c in closed['empty_cards']})
        filler.events.append({'event': 'sdk_empty_validation_editor_cancelled', 'section': info['key']})
        return True

    def _remove_empty(self,filler,page,live,view,info,ident):
        """Remove one row of the original verified-empty set, then invalidate full-date audits for a fresh check."""
        cards=info.get('empty_cards',[])
        original=self.empty_original.setdefault(ident,{c['id'] for c in cards})
        deleted=self.empty_deleted.setdefault(ident,set())
        pending=[c for c in cards if c['id'] in original-deleted]
        if not pending or len(cards)!=info['empty_entries']:
            return self._fail(filler,ident,'the invalid empty-row cleanup did not converge; nothing more was deleted')
        empty=pending[0]
        if not(empty['delete_safe'] and empty['delete_enabled']):
            return self._fail(filler,ident,'the invalid empty row has no owned local Delete; nothing was deleted')
        deleted.add(empty['id'])
        before=[c['summary'] for c in info.get('cards',[])];handle=None
        self.unconfirmed_steps.add(filler.step)
        try:
            if sdk_confirmation.read(view, info['frame']) is not None:
                return self._fail(filler, ident, 'a confirmation was already open before Delete; nothing was clicked')
            handle=empty_delete_target(view,info,empty);handle.evaluate(GUARD_ON_JS)
            handle.evaluate(EMPTY_CLICK_ON_JS,info['entity'])
            try:handle.click(timeout=3000)
            finally:
                changed=view.frames[info['frame']].evaluate(EMPTY_CLICK_OFF_JS)
                submitted=view.frames[info['frame']].evaluate(GUARD_OFF_JS)
            self.actions+=1
            if changed:return self._fail(filler,ident,'the empty row changed before the click; deletion was cancelled')
            if changed is None or submitted is None:raise forms.FillError('the cleanup guard result is unknown')
            if submitted:raise forms.FillError('the empty-row action attempted a submit; cancelled')
        except (PlaywrightError,forms.FillError) as exc:
            try:
                view.frames[info['frame']].evaluate(EMPTY_CLICK_OFF_JS)
                view.frames[info['frame']].evaluate(GUARD_OFF_JS)
            except PlaywrightError:pass
            return self._fail(filler,ident,f'empty-row cleanup stopped ({type(exc).__name__}); not retried')
        def removed(_,now):
            """Wait for one fewer empty row and exactly the same nonempty summaries."""
            if now['editors'] or now['empty_entries']!=info['empty_entries']-1:return None
            shown=[c['summary'] for c in now.get('cards',[])]
            return repr(shown) if shown==before else None
        pending = [None]
        settled = self._settled(removed)

        def outcome(snapshot, now):
            """Accept direct removal or a new, source-preserving provider confirmation."""
            dialog = sdk_confirmation.read(snapshot, info['frame'])
            if dialog:
                if (dialog['entity'] != info['entity'] or now['editors'] or
                        now['empty_entries'] != info['empty_entries'] or
                        [c['summary'] for c in now.get('cards', [])] != before):
                    raise forms.FillError('The deletion confirmation does not preserve the expected empty row and source cards')
                if dialog['confirm_enabled']:
                    pending[0] = dialog
                    return True
                return False
            return settled(snapshot, now)

        try:
            after_view,after=self._wait(page,live,info,outcome)
            if after is not None and pending[0] is not None:
                if not self._confirmation_click(filler, ident, after_view, after, pending[0], 'Yes', empty['id'], handle):
                    return False
                def closed_removed(snapshot, now):
                    """The original empty row must disappear and its modal must close."""
                    if sdk_confirmation.read(snapshot, info['frame']) is not None:return None
                    return removed(snapshot, now)
                _,after=self._wait(page,live,info,self._settled(closed_removed))
        except (PlaywrightError,forms.FillError) as exc:
            return self._fail(filler,ident,f'empty-row confirmation stopped ({type(exc).__name__}); not retried')
        if after is None:return self._fail(filler,ident,'the empty-row deletion did not preserve the saved summaries; not retried')
        for key in list(self.audits.readings):
            if key[0]==ident:self.audits.readings.pop(key)
        self.receipts.pop(ident,None)
        self.unconfirmed_steps.discard(filler.step)
        filler.events.append({'event':'sdk_empty_entry_removed','section':info['key'],
                              'source_records_preserved':len(before),'full_editor_recheck_required':True})
        return True

    def _confirmation_click(self, filler, ident, view, info, meta, choice, empty_id='', deleted_from=None):
        """Dispatch one exact dialog action with live and event-time ownership checks."""
        frame = view.frames[info['frame']]
        attempted = False
        try:
            handle, args = sdk_confirmation.target(view, info, meta, choice, empty_id, deleted_from)
            handle.evaluate(GUARD_ON_JS)
            handle.evaluate(sdk_confirmation.GUARD_ON_JS, args)
            attempted = True
            try:
                handle.click(timeout=3000)
            finally:
                changed = frame.evaluate(sdk_confirmation.GUARD_OFF_JS)
                submitted = frame.evaluate(GUARD_OFF_JS)
            if changed or submitted or changed is None or submitted is None:
                return self._fail(filler, ident, 'the confirmation changed or attempted a submit; action stopped, not retried')
        except (PlaywrightError, forms.FillError) as exc:
            try:
                frame.evaluate(sdk_confirmation.GUARD_OFF_JS)
                frame.evaluate(GUARD_OFF_JS)
            except PlaywrightError:
                pass
            return self._fail(filler, ident, f'deletion confirmation {choice} stopped ({type(exc).__name__}); not retried')
        finally:
            if attempted:self.actions += 1
        filler.events.append({'event':'sdk_empty_confirmation_action','section':info['key'],'choice':choice})
        return True

    def _dismiss_confirmation(self, filler, page, live, view, info, meta):
        """Cancel one leftover confirmation before resuming, preserving every saved summary."""
        ident = (filler.step, info['key'])
        records = history_records(filler.facts, info['entity'])
        checked = {r:record_values(info['entity'],row) for r,row in records.items()}
        targets = self._targets(ident, checked)
        self.unconfirmed_steps.add(filler.step)
        if (ident in self.failed or ident in self.dismissed_confirmations or info['editors'] or not info['empty_entries'] or
                any(problems for _,problems in checked.values()) or not sources_summarised(info, targets)):
            return self._fail(filler, ident, 'a leftover deletion dialog cannot be safely cancelled for this section')
        before = [c['summary'] for c in info.get('cards', [])]
        self.dismissed_confirmations.add(ident)
        if not self._confirmation_click(filler, ident, view, info, meta, 'No'):return False

        def preserved(snapshot, now):
            """No must close the dialog without changing the saved records or empty-row count."""
            if sdk_confirmation.read(snapshot, info['frame']) is not None:return None
            if (now['editors'] or now['empty_entries'] != info['empty_entries'] or
                    [c['summary'] for c in now.get('cards', [])] != before):return None
            return repr((now['cards'], now['empty_cards']))
        try:
            _,closed = self._wait(page, live, info, self._settled(preserved))
        except (PlaywrightError, forms.FillError):
            closed = None
        if closed is None:return self._fail(filler, ident, 'the leftover confirmation did not close with source records preserved')
        self.empty_original.setdefault(ident, {c['id'] for c in closed['empty_cards']})
        self.unconfirmed_steps.discard(filler.step)
        filler.events.append({'event':'sdk_stale_empty_confirmation_cancelled','section':info['key']})
        return True

    def _begin_audit(self, filler, page, live, view, info, ident, targets):
        """Open one uniquely source-matched saved card for full-date inspection."""
        if self.card_reader is not unmapped_cards or info['editors'] or any(i['editors'] for i in view.sdk):return False
        cards=info.get('cards',[])
        if len(cards)!=len(info['saved']):return False
        for card in cards:
            if self.audits.cached(ident,card) is not None:continue
            matches=[rid for rid,values in targets.items() if card['known'] and summary_matches(info['entity'],card['summary'],values)]
            if len(matches)!=1 or not(card['edit_safe'] and card['edit_enabled']):return False
            record=matches[0]
            if self.audit_counts[(*ident,record)]>=AUDITS_PER_RECORD+len(self.empty_deleted.get(ident,())):
                return self._fail(filler,ident,'a saved card kept losing its full reading; it is not inspected again')
            self.audit_counts[(*ident,record)]+=1
            held={'record':record,'position':list(targets).index(record)+1,'editor':'','summary':card['summary'],
                  'before':[(c['id'],c['summary']) for c in cards],'id':card['id']}
            self.audits.open[ident]=held  # one attempt, recorded before dispatch
            handle=None
            try:
                handle=edit_target(view,info,card);handle.evaluate(GUARD_ON_JS)
                try:handle.click(timeout=3000)
                finally:submitted=view.frames[info['frame']].evaluate(GUARD_OFF_JS)
                self.actions+=1
                if submitted:raise forms.FillError('the local Edit tried to submit; cancelled')
            except (PlaywrightError,forms.FillError) as exc:
                self._fail(filler,ident,f'the saved-card inspection could not open ({type(exc).__name__}); not retried')
                return False
            def loaded(view, now, values=targets[record]):
                """Wait for every nonempty sourced component, then require stable editor contents.

                An optional saved location may legitimately be empty; its strict
                source comparison and explicit limitation are handled by the audit.
                """
                shown = {f.sdk_role: f.value for f in view.fields if f.sdk == now['key'] and f.frame == now['frame']}
                needed = {role for role, value in values.items() if value and role != 'location'}
                if (now['problems'] or now['unread_editor_controls'] or not shown
                        or any(role not in shown or not shown[role].strip() for role in needed)):
                    return None
                return editor_contents(view, now)
            after,opened=self._wait(page,live,info,self._settled(loaded))
            if opened is None:
                self._fail(filler,ident,'no single saved editor with settled values appeared after Edit; nothing was typed, '
                                        'saved or clicked again');return False
            held['editor']=opened['editor_id'];self._bindings(page,filler.step)
            filler.events.append({'event':'sdk_card_inspection_opened','section':info['key'],'record':held['position']})
            return True
        return False

    def _audit_step(self, filler, page, live, view, info, ident, targets):
        """Read a reopened record, then Cancel once and retain only an unchanged card."""
        held=self.audits.open[ident]
        if info['editors']!=1 or info['editor_id']!=held['editor']:
            return self._fail(filler,ident,'the saved editor being inspected changed; nothing was typed or saved')
        drafts=[f for f in view.fields if f.sdk==info['key'] and f.frame==info['frame']]
        by_role={f.sdk_role:f for f in drafts};values=targets.get(held['record'],{})
        location=by_role.get('location')
        if location is not None and values.get('location'):
            if location.value and forms.strict_place(values['location'],[location.value])==location.value:
                self.places[(*ident,held['record'])]=location.value
                values['location']=location.value
            elif not location.value and not location.required:
                self._unplaced(filler,ident,(held['record'],held['position']),info,
                               'the saved optional location is empty')
                values['location']=''
        needed={k for k,v in values.items() if v and k!='current'}
        if values.get('current'):needed.discard('end')
        problems=[]
        if info['unread_editor_controls'] or len(drafts)!=len(by_role) or needed-set(by_role):
            problems.append('the saved editor does not expose every sourced component')
        if any(f.invalid or not holds(role,f.value,values.get(role,'')) for role,f in by_role.items()):
            problems.append('a saved editor component does not match its exact source value')
        if not(info.get('cancel_safe') and info.get('cancel_enabled')):
            return self._fail(filler,ident,'the inspected editor has no owned local Cancel; nothing was saved')
        readback={role:f.value for role,f in by_role.items()}
        if readback.get('current')=='checked':readback['end']='Present'
        # Cancel discards what the editor holds: pin its state, prove it still reads as above, and guard the click.
        baseline=self._editor_state(view,info,held['editor'],False)
        fresh=live.capture();now=self._current(fresh,info)
        if baseline is None or now is None or editor_contents(fresh,now)!=editor_contents(view,info):
            return self._fail(filler,ident,'the inspected editor changed while it was read; it was not cancelled')
        if not self._dispatch(filler,ident,fresh,now,'cancel',held['editor'],unchanged=baseline):return False
        after,closed=self._wait(page,live,info,self._settled(lambda _,i:repr(i.get('cards')) if not i['editors'] else None))
        if closed is None:return self._fail(filler,ident,'the saved editor did not close after one Cancel; not retried')
        cards=closed.get('cards',[])
        if [(c['id'],c['summary']) for c in cards]!=held['before']:
            problems.append('the saved cards changed during their read-only inspection')
        self.audits.open.pop(ident);self._bindings(page,filler.step)
        if problems:return self._fail(filler,ident,'; '.join(problems)+'; nothing was typed or saved during inspection')
        self.audits.readings[(ident,held['id'])]={'summary':held['summary'],'values':readback}
        filler.events.append({'event':'sdk_card_inspection_verified','section':info['key'],'record':held['position'],
                              'evidence':'full reopened editor readback; local Cancel; unchanged saved summary'})
        return True

    def _current(self, view, info):
        found = [i for i in view.sdk if i['key'] == info['key'] and i['frame'] == info['frame']]
        return found[0] if len(found) == 1 else None

    def _settled(self, state):
        """A wait condition: `state(view, section)` is not None and has read the same for the settle period."""
        seen = [None, 0.0]

        def ready(view, section):
            """Accept the current section only after its observed state stops changing."""
            value = state(view, section)
            if value is None or value != seen[0]:
                seen[:] = [value, time.monotonic()]
                return False
            return time.monotonic() - seen[1] >= self.settle_s
        return ready

    def _wait(self, page, live, info, ready):
        """Re-read until `ready(view, section)` holds; returns (view, section) or (view, None) at the timeout."""
        started = time.monotonic()
        while True:
            view = live.capture()
            self._observe(view)
            now = self._current(view, info)
            if now is not None and ready(view, now):
                return view, now
            if time.monotonic() - started >= self.timeout_s:
                return view, None
            page.wait_for_timeout(150)

    def _observe(self, view):
        """Invalidate cached full readings contradicted by what the sections show now."""
        for info in view.sdk:
            self.audits.observe((getattr(self, '_step', 0), info['key']), info)

    def _editor_state(self, view, info, editor, blank):
        """The live control state of the pinned editor through its owned Cancel, or None when it cannot be vouched for."""
        try:
            selector = f'[data-jf-sdk-action={json.dumps(info["key"] + ":cancel")}]'
            target = field_element(view.frames[info['frame']], selector)
            if target.count() != 1:
                return None
            return target.element_handle(timeout=2000).evaluate(EDITOR_STATE_JS, [info['entity'], editor, blank])
        except PlaywrightError:
            return None

    def _dispatch(self, filler, ident, view, info, kind, editor='', unchanged=None, blank=False):
        """Click one owned local action exactly once, re-verified on the live element and inside a submit guard.

        With `unchanged` (a Cancel), the editor's control state must still equal it before the click and at its delivery.
        """
        action = info['key'] + ':' + kind
        handle = None
        try:
            frame = view.frames[info['frame']]
            target = field_element(frame, f'[data-jf-sdk-action={json.dumps(action)}]')
            if target.count() != 1:
                return self._fail(filler, ident, f'the {kind} action is not exactly one control; nothing was clicked')
            handle = target.element_handle(timeout=2000)
            problem = handle.evaluate(ACTION_CHECK_JS, [info['entity'], kind, action, editor])
            if problem:
                return self._fail(filler, ident, f'{kind} was not clicked: {problem}')
            if unchanged is not None and handle.evaluate(EDITOR_STATE_JS, [info['entity'], editor, blank]) != unchanged:
                return self._fail(filler, ident, f'the editor changed before {kind}; nothing was clicked')
            handle.evaluate(GUARD_ON_JS)
            if unchanged is not None:
                handle.evaluate(CANCEL_GUARD_ON_JS, [info['entity'], editor, blank, unchanged])
        except PlaywrightError as exc:
            if handle is not None:
                try:
                    frame.evaluate(GUARD_OFF_JS)
                except PlaywrightError:
                    pass
            return self._fail(filler, ident, f'the {kind} action could not be prepared ({type(exc).__name__}); not clicked')
        error, prevented = None, False
        try:
            handle.click(timeout=3000)
        except PlaywrightError as exc:
            error = type(exc).__name__
        finally:
            if unchanged is not None:
                try:
                    prevented = frame.evaluate(CANCEL_GUARD_OFF_JS)
                except PlaywrightError:
                    prevented = None
            try:
                submitted = frame.evaluate(GUARD_OFF_JS)
            except PlaywrightError:
                submitted = None
        self.actions += 1               # even a failed click may have dispatched
        if submitted:
            return self._fail(filler, ident, f'the {kind} click tried to submit a form; the submission was cancelled')
        if prevented:
            return self._fail(filler, ident, f'the editor changed before the click; {kind} was prevented and nothing in it '
                                             'was discarded')
        if error or submitted is None or prevented is None:
            return self._fail(filler, ident, f'the effect of the {kind} click is unknown'
                                             f'{" (" + error + ")" if error else ""}; it was not retried')
        return True

    def _add(self, filler, page, live, info, ident, record, values):
        view, ready = self._wait(page, live, info, lambda _, i: i['add_safe'] and i['add_enabled'])
        if ready is None:
            return self._fail(filler, ident, 'there is no single enabled local Add control; nothing was added')
        if ready['saved'] != info['saved'] or any(other['editors'] for other in view.sdk):
            return True                 # the page moved on: decide again from a fresh view
        self.intent[ident] = (*record, '')      # recorded BEFORE the click: this record is never added twice
        self._bindings(page, filler.step)
        if not self._dispatch(filler, ident, view, ready, 'add'):
            return False

        def contents(view, i):
            """Fingerprint this editor node and its current field values during initial settling."""
            if i['editors'] != 1 or not i['editor_id']:
                return None
            return i['editor_id'], tuple((f.sdk_role, f.value) for f in view.fields
                                         if f.sdk == i['key'] and f.frame == i['frame'])
        after, opened = self._wait(page, live, info, self._settled(contents))
        if opened is None:
            return self._fail(filler, ident, 'no single settled editor appeared after one Add; it was not clicked again')
        extra = unexpected_values([f for f in after.fields if f.sdk == opened['key'] and f.frame == opened['frame']], values)
        if extra:
            return self._fail(filler, ident, 'the editor opened by Add already holds values the bound record does not state ('
                                             + ', '.join(extra) + '); nothing in it is overwritten or saved')
        self.intent[ident] = (*record, opened['editor_id'])
        self._bindings(page, filler.step)
        filler.events.append({'event': 'sdk_editor_opened', 'section': info['key'], 'record': record[1]})
        return True

    def _advance(self, filler, page, live, view, info, ident, targets, rows):
        """Fill the next component of the bound editor, or Save it once every component reads back."""
        entity, record = info['entity'], self.intent[ident]
        values = targets[record[0]]
        drafts = [f for f in view.fields if f.sdk == info['key'] and f.frame == info['frame']]
        by_role = {f.sdk_role: f for f in drafts}
        if info['unread_editor_controls'] or len(by_role) != len(drafts):
            return self._fail(filler, ident, 'the open editor has controls that cannot be attributed to one component')
        values = dict(values)
        if values.get('location') and 'location' not in by_role:
            self._unplaced(filler, ident, record, info, 'the editor offers no location control')
            values['location'] = targets[record[0]]['location'] = ''
        absent = [role for role in FILL_ORDER if values.get(role) and role not in by_role]
        if absent:
            return self._fail(filler, ident, 'the editor has no control for sourced ' + ', '.join(absent))
        for role, f in by_role.items():
            want = values.get(role, '')         # a component the record does not state must stay empty
            if f.required and not want and not (role == 'end' and values['current']):
                return self._fail(filler, ident, f'the required "{f.label}" has no sourced value; the record is not saved')
            if not want and role != 'current' and f.value.strip():
                return self._fail(filler, ident, f'"{f.label}" already holds a value the bound record does not state')
        for role in FILL_ORDER:
            f = by_role.get(role)
            if f is None:
                continue
            want = values.get(role, '')
            if holds(role, f.value, want) and not f.invalid:
                continue
            attempt = (ident, record[0], role)
            if not (want or role == 'current') or self.attempts[attempt] >= 2:
                return self._fail(filler, ident, f'"{f.label}" did not accept the sourced value; the record is not saved')
            self.attempts[attempt] += 1
            self.actions += 1
            try:
                if not forms.locate(view, f).evaluate(SAME_EDITOR_JS, [entity, record[2]]):
                    return self._fail(filler, ident, 'the open editor was replaced; nothing in it is changed or saved')
                chosen = forms.fill_field(page, view, f, want, {}, strict=True)
                if role == 'location':
                    self.places[(*ident, record[0])] = chosen
                    want = chosen
            except forms.FillError as exc:
                if role == 'location' and not f.required:
                    return self._leave_blank(filler, page, view, ident, record, info, f,
                                             'its strict catalogue does not offer the record\'s own location')
                reason = (str(exc).splitlines() or [''])[0][:160]
                return self._fail(filler, ident, f'"{f.label}" could not be entered ({type(exc).__name__}: {reason})')
            except PlaywrightError as exc:
                # A control can disappear during its own change handler (for
                # example, checking Current replaces the entire editor). Keep
                # that distinct from a rejected value in the editor we own.
                try:
                    current = self._current(live.capture(), info)
                except PlaywrightError:
                    current = None
                if current is None or current['editor_id'] != record[2]:
                    return self._fail(filler, ident, 'the open editor was replaced or is no longer available; '
                                                     'nothing in a replacement is changed or saved')
                reason = (str(exc).splitlines() or [''])[0][:160]
                return self._fail(filler, ident, f'"{f.label}" could not be entered ({type(exc).__name__}: {reason})')
            after = live.capture()
            now = [g for g in after.fields if g.sdk == info['key'] and g.sdk_role == role and g.frame == info['frame']]
            if len(now) == 1 and holds(role, now[0].value, want) and not now[0].invalid:
                self._record(filler, rows, now[0], record, entity, want)
            return True
        if not (info['save_safe'] and info['save_enabled']):
            return self._fail(filler, ident, 'the editor has no single enabled local Save control; the record is not saved')
        return self._save(filler, page, live, view, info, ident, targets)

    def _unplaced(self, filler, ident, record, info, why):
        self.places[(*ident, record[0])] = ''
        filler.events.append({'event': 'sdk_location_not_entered', 'section': info['key'], 'record': record[1], 'reason': why})
        log = getattr(filler, 'log', None)
        if log:
            log(f'apply: {self.label(ident)} record {record[1]}: optional location left blank, {why}')

    def _leave_blank(self, filler, page, view, ident, record, info, f, why):
        """Clear the search text an unmatched optional location picker may keep, and report the limitation."""
        try:
            loc = forms.locate(view, f)
            if loc.input_value():
                loc.fill('', timeout=5000)
            loc.press('Tab', timeout=5000)
            empty = not loc.input_value().strip()
        except PlaywrightError:
            empty = False
        if not empty:
            return self._fail(filler, ident, f'"{f.label}" kept unaccepted search text; the record is not saved')
        self._unplaced(filler, ident, record, info, why)
        return True

    def _record(self, filler, rows, f, record, entity, want):
        sources = history_records(filler.facts, entity)[record[0]]
        found = sources.get(f.sdk_role) or sources.get('end') or []
        row = {'step': filler.step, 'field_key': key(f), 'identity': f.identity, 'label': f.label, 'section': f.section,
               'frame': f.frame, 'kind': f.kind, 'slot': f.slot, 'required': f.required, 'before': '', 'answer': want,
               'chosen': f.value, 'readback': f.value, 'source': '; '.join(x.source for x in found),
               'fact_id': ','.join(x.id for x in found), 'outcome': 'verified', 'held_file_sha256': None,
               'upload_verification': None, 'replaced_attachment_count': 0}
        rows.append(row)
        filler.record_state[(filler.step, key(f))] = row

    def _save(self, filler, page, live, view, info, ident, targets):
        record, before = self.intent[ident], len(info['saved'])
        if not self._dispatch(filler, ident, view, info, 'save', record[2]):
            return False
        # The editor can close before its saved entry renders: wait for exactly one more entry, reading the same.
        after, closed = self._wait(page, live, info, self._settled(
            lambda _, i: repr(i['saved']) if not i['editors'] and len(i['saved']) == before + 1 else None))
        if closed is None:
            now = self._current(after, info)
            if now is None or now['editors']:
                messages = now['validation_messages'] if now else 0
                return self._fail(filler, ident, f'the editor did not close after one Save ({messages} validation '
                                                 'message(s)); it was not clicked again')
            filler.events.append({'event': 'sdk_saved_entry_unmapped', 'section': info['key'], 'record': record[1],
                                  'saved_entry_structure': now['saved']})
            return self._fail(filler, ident, f'record {record[1]}: one Save was dispatched but the section did not settle at '
                                             f'one more saved entry (from {before}, now {len(now["saved"])}); nothing is '
                                             'clicked again or added')
        self.intent.pop(ident)
        self.saved_once.setdefault(ident, set()).add(record[0])
        self._bindings(page, filler.step)
        cards, error = self._cards(page, after, closed)
        if cards is None:
            if not error and any(other['editors'] for other in after.sdk if other['key'] != closed['key']):
                # Not verified yet: step() inspects it once no other editor is open, and verify() blocks until then.
                filler.events.append({'event': 'sdk_post_save_inspection_deferred', 'section': info['key'],
                                      'record': record[1]})
                return True
            if not error and self._begin_audit(filler,page,live,after,closed,ident,targets):return True
            if ident in self.failed:return False
            filler.events.append({'event': 'sdk_saved_entry_unmapped', 'section': info['key'], 'record': record[1],
                                  'saved_entry_structure': closed['saved']})
            return self._fail(filler, ident, f'record {record[1]} was saved once, but {error or UNMAPPED}; '
                                             'nothing more is added here')
        held = attribute(cards, targets)
        if held is None or held != self.receipts.get(ident, set()) | {record[0]}:
            return self._fail(filler, ident, f'record {record[1]}: the saved card does not match exactly that source record')
        self.receipts[ident] = held
        filler.events.append({'event': 'sdk_record_verified', 'section': info['key'], 'record': record[1]})
        return True

    def verify(self, step, view, facts, page=None):
        """Blockers for the sections on this view: every sourced (or required) history must be saved and verified now.

        Returns:
            A list of blocker strings; [] only when each section's cards are exactly its distinct source records.
        """
        blockers = []
        self._step=step
        self._observe(view)
        for info in view.sdk:
            ident, entity = (step, info['key']), info['entity']
            name = self.label(ident)
            if ident in self.failed:
                blockers.append(f'{name}: {self.failed[ident]}')
                continue
            records = history_records(facts, entity)
            checked = [record_values(entity, row) for row in records.values()]
            targets = self._targets(ident, dict(zip(records, checked)))
            cards, error = (None, '') if info['problems'] else self._cards(page, view, info)
            if info['problems']:
                blockers.append(f'{name}: unrecognised section')
            elif info['editors']:
                blockers.append(f'{name}: an inline editor is still open')
            elif cards is None:
                blockers.append(f'{name}: {error or UNMAPPED}')
            elif any(problems for _, problems in checked):
                blockers.append(f'{name}: the source history is incomplete')
            elif not records:
                if info['required'] or cards:
                    blockers.append(f'{name}: no sourced record accounts for this history')
            elif attribute(cards, targets) != set(targets):
                blockers.append(f'{name}: the sourced records are not each saved exactly once')
        return list(dict.fromkeys(blockers))

    def report_rows(self, step, view, facts, page_no):
        """Report saved components using full reopened readbacks and the current card.

        A collapsed year is never reported as a verified month. A changed or
        unknown card remains a blocker even when it used to be verified. Each
        individually verified, uniquely attributed card is reported even while
        another card of its section is not; the blockers stay all-or-nothing.

        Args:
            step: The filler's current step identifier.
            view: Current extraction containing the owned saved cards.
            facts: Current sourced employment and education records.
            page_no: Application page number for report rows.

        Returns:
            Verified component rows and any incomplete-history blockers.
        """
        self._step=step
        blockers=self.verify(step,view,facts)
        rows=[]
        for info in view.sdk:
            ident=(step,info['key']);entity=info['entity']
            records=history_records(facts,entity)
            checked={rid:record_values(entity,row) for rid,row in records.items()}
            targets=self._targets(ident,checked)
            cards,error=self._cards(None,view,info)
            if error:continue
            unread=[]
            if cards is None:
                if self.card_reader is not unmapped_cards:continue
                readings=[(c,self.audits.cached(ident,c)) for c in info.get('cards',[])]
                cards=[values for _,values in readings if values is not None]
                unread=[c['summary'] for c,values in readings if values is None]
            hits=[[rid for rid,values in targets.items() if card_matches(card,values)] for card in cards]
            claimed=Counter(rid for matches in hits for rid in matches)
            for card,matches in zip(cards,hits):
                if len(matches)!=1 or claimed[matches[0]]!=1:continue
                rid=matches[0]
                # An uninspected card that could be the same record leaves the attribution ambiguous.
                if any(summary_matches(entity,summary,targets[rid]) for summary in unread):continue
                position=list(records).index(rid)+1
                for role,shown in card.items():
                    found=records[rid].get(role) or (records[rid].get('end') if role=='current' else []) or []
                    answer='Present' if role=='end' and targets[rid].get('current')=='checked' else targets[rid].get(role,'')
                    rows.append({'page':page_no,'section':f'{_title(entity)} SDK saved record {position}',
                        'label':SOURCE_ALIASES[entity].get(role,role),'kind':'checkbox' if role=='current' else 'text',
                        'required':role in (*IDENTITY[entity],'start'),'identity':f'sdk-saved:{info["key"]}:{rid}:{role}',
                        'field_key':('sdk-saved',info['key'],rid,role),'fact_id':','.join(f.id for f in found),
                        'source':'; '.join(f.source for f in found),'options':[],'before':'','answer':answer,
                        'why':'full saved editor readback and unchanged owned summary card','flag':'','filled':shown,
                        'error':'','answered':True,'verified':True,'outcome':'verified','frame':info['frame'],'slot':position,
                        'clear':not bool(answer),'readback':shown,'held_file_sha256':None,'upload_verification':None,
                        'replaced_attachment_count':0,'collection_receipt':{'kind':'sdk','source_record':rid,
                          'evidence':'guarded Edit; full control readbacks; Cancel; unchanged card with year summary'}})
        return rows,blockers
