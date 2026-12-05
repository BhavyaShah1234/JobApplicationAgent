"""Project the candidate's disability declaration (Yes, No or nondisclosure) onto the three separate CC-305 checkboxes."""
from collections import defaultdict
import json

from jobagent.tools import forms
from .facts import Fact,key,norm


YES='yes i have a disability or have had one in the past'
NO='no i do not have a disability and have not had one in the past'


def _declared(owner):
    """Which of the three boxes the owner declarations select: 'yes', 'no' or 'refusal'; None when they do not agree on one."""
    said=set()
    for f in owner:
        value=norm(f.value)
        said.add('refusal' if forms.is_disclosure_refusal(f.value) else 'yes' if value in ('yes',YES) else
                 'no' if value in ('no',NO) else None)
    return said.pop() if len(said)==1 else None


def checkbox_facts(fields,facts,boxes=None):
    """Bind control states only when the complete, unambiguous CC-305 group exists. ``boxes`` (forms.checkbox_boxes of the live
    view) groups the controls by their real frame, form and question; a box without such a group binds nothing."""
    from .routing import fact_family
    owner=[f for f in facts if f.authority=='owner' and f.source.startswith('applicant/') and
           not f.record and not f.instructions and fact_family(f)=='disability' and f.target_key is None]
    declared=_declared(owner) if owner else None
    if declared is None:return []
    groups=defaultdict(list)
    for field in fields:
        if field.kind!='checkbox':continue
        if boxes is None:groups[(field.frame_identity or field.frame,field.section)].append(field)
        elif field.id in boxes and (owned:=boxes[field.id].group or boxes[field.id].trio):groups[owned].append(field)
    result=[]
    for group in groups.values():
        if len(group)!=3:continue
        labels={norm(f.label) for f in group}
        refusal=[f for f in group if forms.is_disclosure_refusal(f.label)]
        if not {YES,NO}<=labels or len(refusal)!=1:continue
        selected=refusal[0] if declared=='refusal' else next(f for f in group if norm(f.label)==(YES if declared=='yes' else NO))
        for f in group:
            result.append(Fact('privacy.checkbox:'+repr(key(f)),[f.label],'Yes' if f is selected else 'No',
                '; '.join(x.source for x in owner),f.section,authority='owner',target_key=key(f),
                policy_fact_id=','.join(x.id for x in owner),
                policy_context=('CC-305 nondisclosure control state; no trait inferred' if declared=='refusal'
                                else 'CC-305 control state of the candidate\'s own declaration')))
    return result


def declined_blockers(view, records):
    """Recheck an existing optional nondisclosure against its actual current control.

    The most recent record of the exact frame/control/question owns the intent.
    A same-caption box elsewhere cannot borrow it, and a later explicit answer
    supersedes it. JSON-loaded records use lists where in-memory keys use tuples.
    """
    def identity(value):
        """Normalize tuple/list field keys to the same JSON identity; reject other shapes."""
        return json.dumps(value, ensure_ascii=False) if isinstance(value, (tuple, list)) else None
    current = {}
    for row in records:
        if row.get('kind') == 'checkbox' and (bound := identity(row.get('field_key'))) is not None:
            current[bound] = row
    out = []
    for field in view.fields:
        if field.kind != 'checkbox':
            continue
        row = current.get(identity(key(field)))
        if row and row.get('outcome') == 'declined' and forms.has_value(field):
            out.append(f'{field.label[:60]}: declined disclosure is now checked; recheck before review')
    return out
