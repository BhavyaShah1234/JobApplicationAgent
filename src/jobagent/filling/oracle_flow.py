"""Run Oracle's guarded collection writers inside the normal apply command.

Serialized reports are evidence only. A live, document-bound receipt expires
when any collection node, card or editor changes. Unknown sections still block.
"""
import json
from pathlib import Path

from . import oracle_records, oracle_record_controller as C, oracle_record_writer as W
from . import oracle_collections, oracle_experience_writer
from .facts import compile_facts
from jobagent.tools import forms


# Remote validation can finish after the editor closes. Keep a bounded network
# budget without repeating its action or treating a missing response as success.
RECORD_RESPONSE_TIMEOUT_S = 30


_HOLD = r"""() => {
 const blocks=[...document.querySelectorAll('apply-flow-block')].filter(b=>b.querySelector('.standard-apply-flow-profile-item'));
 const captions=n=>[...n.querySelectorAll('.apply-flow-profile-item-tile__summary-title,.apply-flow-profile-item-tile__summary-subtitle,span[data-bind="text: form[$parent.inlineFormInfo.itemKey]"]')]
   .map(e=>[e,e.textContent.replace(/\s+/g,' ').trim(),e.getAttribute('data-bind')]);
 const state=n=>['active','invalid','readonly'].map(s=>n.classList.contains('apply-flow-profile-item-tile--'+s));
 const shape=b=>[...b.querySelectorAll('article.apply-flow-profile-item-tile')].map(n=>[
   n,state(n),captions(n),
   [...n.querySelectorAll('button')].map(e=>[e,e.getAttribute('data-bind'),e.disabled,e.getAttribute('type')]),
   [...n.querySelectorAll('[data-profile-item-invalid]')].map(e=>[e,e.getAttribute('data-profile-item-invalid')])]);
 return {doc:document,address:location.href,blocks,rows:blocks.map(shape)};
}"""
_VALID = r"""s => {
 if(document!==s.doc||location.href!==s.address)return 'document_or_address_changed';
 const clean=t=>(t||'').replace(/\s+/g,' ').trim();
 const blocks=[...document.querySelectorAll('apply-flow-block')].filter(b=>b.querySelector('.standard-apply-flow-profile-item'));
 if(blocks.length!==s.blocks.length)return 'collection_count_changed';
 for(const [i,b] of blocks.entries()){
   if(b!==s.blocks[i])return 'collection_node_replaced';
   if(b.querySelector('form-builder'))return 'record_editor_present';
   const rows=[...b.querySelectorAll('article.apply-flow-profile-item-tile')];
   if(rows.length!==s.rows[i].length)return 'record_count_changed';
   for(const [j,n] of rows.entries()){
     const old=s.rows[i][j],buttons=[...n.querySelectorAll('button')];
     const captions=[...n.querySelectorAll('.apply-flow-profile-item-tile__summary-title,.apply-flow-profile-item-tile__summary-subtitle,span[data-bind="text: form[$parent.inlineFormInfo.itemKey]"]')];
     const invalid=[...n.querySelectorAll('[data-profile-item-invalid]')];
     if(n!==old[0])return 'record_node_replaced';
     if(!['active','invalid','readonly'].every((x,k)=>n.classList.contains('apply-flow-profile-item-tile--'+x)===old[1][k]))return 'record_state_changed';
     if(captions.length!==old[2].length||!captions.every((e,k)=>e===old[2][k][0]&&clean(e.textContent)===old[2][k][1]&&e.getAttribute('data-bind')===old[2][k][2]))return 'source_caption_changed';
     if(invalid.length!==old[4].length||!invalid.every((e,k)=>e===old[4][k][0]&&e.getAttribute('data-profile-item-invalid')===old[4][k][1]))return 'record_validity_changed';
     if(buttons.length!==old[3].length||!buttons.every((e,k)=>e===old[3][k][0]&&
         e.getAttribute('data-bind')===old[3][k][1]&&e.disabled===old[3][k][2]&&e.getAttribute('type')===old[3][k][3]))return 'record_actions_changed';
   }
 }
 return true;
}"""


class _Receipt:
    def __init__(self, frame, entities):
        self.frame, self.entities = frame, frozenset(entities)
        self.handle = frame.evaluate_handle(_HOLD)

    def valid(self, entity):
        """Recheck the held document and collection nodes for one verified entity.

        Args:
            entity: Collection title whose live receipt is being checked.

        Returns:
            True only while the entity and captured structure still match; failures
            also update last_rejection with a bounded diagnostic.
        """
        try:
            result = self.frame.evaluate(_VALID, self.handle) if entity in self.entities else 'entity_not_verified'
            self.last_rejection = None if result is True else result
            return result is True
        except Exception as exc:
            self.last_rejection = 'inspection_failed_' + type(exc).__name__
            return False


def verified(frame, entity):
    """Check that this frame still owns a valid live receipt for the entity.

    Args:
        frame: Browser frame holding the application collections.
        entity: Collection title to verify, such as Education or Experience.

    Returns:
        Whether a receipt bound to this exact frame still passes its live checks.
    """
    receipt = getattr(frame, '_jobagent_oracle_collections', None)
    return isinstance(receipt, _Receipt) and receipt.frame is frame and receipt.valid(entity)


def managed_add(view, button):
    """Exclude a verified collection's owned Add from the generic row-adding path."""
    import re
    match = re.fullmatch(r'(?i)\s*Add\s+(Education|Experience|Skills?)\s*', button.get('text', ''))
    frame = view.frames.get(button.get('frame'))
    if not match or frame is None:
        return False
    entity = 'Skills' if match[1].lower().startswith('skill') else match[1].title()
    if not verified(frame, entity):
        return False
    ident = str(button.get('id', ''))
    if not ident.isdigit():
        return False
    try:
        element = frame.locator('[data-jf-add="' + ident + '"]')
        return element.count() == 1 and element.evaluate(
            '(e,s)=>s.blocks.includes(e.closest("apply-flow-block"))', frame._jobagent_oracle_collections.handle)
    except Exception:
        return False


def fill(page, ctx, files, env, log):
    """Fill source-backed collections, then bind their current closed nodes. Never advances or submits."""
    view = forms.read_page(page)
    pending = oracle_records.unverified_sections(view)
    if not pending:
        return None
    if any(s['entity'] not in {'Education', 'Experience', 'Skills'} for s in pending):
        return {'state': 'blocked', 'reason': 'unsupported Oracle record section'}
    out = Path(env['out_dir'])
    out.mkdir(parents=True, exist_ok=True)
    # Upload before writing records: the site's parser may replace the entire
    # collection. Use the regular byte-verifying upload path, never set a file
    # input or click the importer from a separate test helper.
    from jobagent.steps.apply import upload_role
    for role, path in files.items():
        current = forms.read_page(page)
        matches = [f for f in current.fields if f.kind == 'file' and
                   upload_role(getattr(f, 'upload_caption', f.label), f.section) == role]
        if len(matches) > 1:
            return {'state': 'blocked', 'reason': 'ambiguous Oracle ' + role + ' upload'}
        if matches:
            log('apply: Oracle verifying ' + role + ' before collection filling')
            try:
                forms.fill_field(page, current, matches[0], role, files, strict=True)
            except forms.FillError as exc:
                return {'state': 'blocked', 'reason': 'Oracle ' + role + ' upload: ' + str(exc)[:300]}
    facts = list(ctx.get('_oracle_record_facts') or compile_facts(ctx.get('_applicant') or {}, ctx.get('_jd_text', ''), ctx.get('TODAY', '')))
    # Missing completion statements are record-bound questions through the
    # native HITL channel, never inferred from an end date or another degree.
    for question in W.prepare(facts)['questions']:
        log('apply: Oracle needs source detail: ' + question['question'])
        answer = env['hitl'].ask(question['question'] + ' Options: ' + ' | '.join(question['options']), timeout_s=env.get('ask_s', 1800))
        facts = W.answered(facts, question, answer)
    ctx['_oracle_record_facts'] = facts
    results = []
    posting = ctx['_jd'].get('source_url') or ctx['_jd'].get('apply_url')
    for entity in ('education', 'experience', 'skills'):
        title = entity.title()
        current = oracle_records.unverified_sections(forms.read_page(page))
        if not any(s['entity'] == title for s in current):
            continue
        log('apply: Oracle filling and checking sourced ' + entity + ' records')
        writer = oracle_experience_writer if entity == 'experience' else oracle_collections
        extra = {} if entity == 'experience' else {'entity': entity}
        result = writer.fill_missing(page, facts, posting=posting, intent_dir=out/'oracle-intents'/entity,
                                     timeout_s=RECORD_RESPONSE_TIMEOUT_S, recover_refused=True, **extra)
        results.append({'entity': title, **result})
        (out/'oracle-collections.json').write_text(json.dumps(results, indent=2))
        if result['state'] != 'all_source_records_matched_closed':
            return {'state': 'blocked', 'reason': title + ': ' + (result.get('reason') or result['state']), 'records': results}
    # Validate the mapper again in the current document, including unsupported
    # or newly added sections, before attaching a nonserializable live receipt.
    audit = C._Audit(page, posting, 8)
    blocks = audit.bind()
    titles = {r['entity'] for r in results}
    if any(b['problems'] or b['editor'] or (b['records'] and b['entity'] not in titles) for b in blocks):
        return {'state': 'blocked', 'reason': 'collection changed or an unsupported saved section remains', 'records': results}
    audit.frame._jobagent_oracle_collections = _Receipt(audit.frame, titles)
    return {'state': 'verified', 'records': results}
