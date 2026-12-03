"""Read SDK history dates through an owned local Edit/Cancel inspection.

The captured collapsed cards show years, not months. Their summaries identify
which source record may be inspected; only a reopened editor supplies full dates.
Nothing here types, saves a record, deletes one or submits an application.
"""
import json
import re

from jobagent.tools import forms
from jobagent.tools.shadow import field_element


def summary_matches(entity, summary, values):
    """Match named summary components and year boundaries, without asserting months.

    Args:
        entity: Experience or education section type.
        summary: Named components read from the current collapsed card.
        values: One source record's expected editor values.

    Returns:
        Whether this summary uniquely could represent that source record.
    """
    roles = {'experience': {'title':'title', 'company':'company', 'description':'description'},
             'education': {'institution':'school', 'major':'field', 'degree':'degree', 'description':'description'}}[entity]
    clean = lambda s: re.sub(r'\s+', ' ', str(s or '')).strip().casefold()
    if set(summary) != {*roles, 'date'}:
        return False
    if any(clean(summary[k]) != clean(values.get(role)) for k, role in roles.items()):
        return False
    start = forms.month_of(values.get('start', ''))
    end = forms.month_of(values.get('end', ''))
    if not start or not (end or values.get('current') == 'checked'):
        return False
    want = start[:4] + ' - ' + ('Present' if values.get('current') == 'checked' else end[:4])
    return clean(summary['date']) == clean(want)


def edit_target(view, info, card):
    """Return exactly the live native Edit button belonging to this saved card.

    Args:
        view: Current form extraction, including its frame objects.
        info: Owned SDK section metadata.
        card: One recognized collapsed card and its DOM identity.

    Returns:
        The verified native button's element handle.

    Raises:
        forms.FillError: The action is missing, ambiguous or no longer owned.
    """
    frame = view.frames[info['frame']]
    loc = field_element(frame, '[data-jf-sdk-edit='+json.dumps(card['id'])+']')
    if loc.count() != 1:
        raise forms.FillError('The saved card has no single owned Edit button')
    handle = loc.element_handle(timeout=2000)
    ok = handle.evaluate(r'''(e,[entity,id])=>{
      if(!e.isConnected || e.tagName!=='BUTTON' || e.type!=='button' || e.form || e.disabled || e.getAttribute('aria-disabled')==='true' ||
          e.getAttribute('data-jf-sdk-edit')!==id)return false;
      const host=e.getRootNode().host, entry=host?.closest('oc-'+entity+'-entry'), reg=window.__jobagentFieldNodes;
      return !!host && host.localName==='spl-button' && host.getAttribute('data-test')===entity+'-entry-edit' &&
        (host.getAttribute('splarialabel')||'').startsWith('Edit '+entity+' ') && !host.hasAttribute('disabled') && host.getAttribute('aria-disabled')!=='true' &&
        !!entry && entry.closest('oc-'+entity)?.getAttribute('data-jf-sdk-owner')==='sdk:'+entity &&
        !!reg && reg.epoch+':'+reg.ids.get(entry)===id && !entry.querySelector('oc-'+entity+'-edit-form');
    }''', [info['entity'], card['id']])
    if not ok:
        raise forms.FillError('The saved card Edit action changed; nothing was clicked')
    return handle


def empty_delete_target(view, info, card):
    """Return the local Delete button only while its captured row is still empty.

    Args:
        view: Current form extraction and frames.
        info: The owned SDK history section.
        card: The recognized empty row's identity and action metadata.

    Returns:
        The revalidated native button handle.

    Raises:
        forms.FillError: The row or local control changed or contains data.
    """
    loc=field_element(view.frames[info['frame']], '[data-jf-sdk-delete-empty='+json.dumps(card['id'])+']')
    if loc.count()!=1:raise forms.FillError('The empty row has no single local Delete')
    handle=loc.element_handle(timeout=2000)
    ok=handle.evaluate(r'''(e,[entity,id])=>{
      const host=e.getRootNode().host,entry=host?.closest('oc-'+entity+'-entry'),reg=window.__jobagentFieldNodes;
      if(!e.isConnected||e.tagName!=='BUTTON'||e.type!=='button'||e.form||e.disabled||e.getAttribute('aria-disabled')==='true'||
         e.getAttribute('data-jf-sdk-delete-empty')!==id||!host||host.localName!=='spl-button'||
         host.getAttribute('data-test')!==entity+'-entry-delete'||host.hasAttribute('disabled')||host.getAttribute('aria-disabled')==='true'||
         host.getAttribute('splarialabel')!=='Delete '+entity+' , ,'||!entry||
         entry.closest('oc-'+entity)?.getAttribute('data-jf-sdk-owner')!=='sdk:'+entity||
         !reg||reg.epoch+':'+reg.ids.get(entry)!==id)return false;
      return ('''+forms.SDK_EMPTY_ENTRY_JS+r''')(entry,entity,'oc-'+entity+'-entry');
    }''',[info['entity'],card['id']])
    if not ok:raise forms.FillError('The empty row or its Delete control changed; not clicked')
    return handle


class CardAudits:
    """Per-run full-editor readings, retained only for the unchanged current card."""

    def __init__(self):
        self.open = {}
        self.readings = {}

    def cached(self, ident, card):
        """Return the last full readback only for the same node and exact summary."""
        held = self.readings.get((ident, card['id']))
        return dict(held['values']) if held and held['summary'] == card['summary'] and card['known'] else None

    def observe(self, ident, info):
        """Permanently drop readings whose card is now absent, changed or unrecognised among the closed cards.

        A card seen in edit state (or gone) may come back as the same node with the same year-only summary but another
        month, so its earlier full-date reading is never revived.
        """
        current = {c['id']: c for c in info.get('cards', [])}
        for held in [k for k in self.readings if k[0] == ident]:
            card = current.get(held[1])
            if card is None or not card['known'] or card['summary'] != self.readings[held]['summary']:
                del self.readings[held]

    def cards(self, ident, info):
        """Read every saved entry; one missing or changed card invalidates the set."""
        cards = info.get('cards', [])
        if len(cards) != len(info['saved']):
            return None
        found = [self.cached(ident, c) for c in cards]
        return found if all(c is not None for c in found) else None
