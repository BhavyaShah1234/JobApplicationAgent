"""Project explicit nondisclosure onto the three separate CC-305 checkboxes."""
from collections import defaultdict

from jobagent.tools import forms
from .facts import Fact,key,norm


YES='yes i have a disability or have had one in the past'
NO='no i do not have a disability and have not had one in the past'


def checkbox_facts(fields,facts):
    """Bind control states only when the complete, unambiguous CC-305 group exists."""
    from .routing import fact_family
    owner=[f for f in facts if f.authority=='owner' and f.source.startswith('applicant/') and
           not f.record and not f.instructions and fact_family(f)=='disability' and f.target_key is None]
    if not owner or not all(forms.is_disclosure_refusal(f.value) for f in owner):return []
    groups=defaultdict(list)
    for field in fields:
        if field.kind=='checkbox':groups[(field.frame_identity or field.frame,field.section)].append(field)
    result=[]
    for group in groups.values():
        if len(group)!=3:continue
        labels={norm(f.label) for f in group}
        refusal=[f for f in group if forms.is_disclosure_refusal(f.label)]
        if not {YES,NO}<=labels or len(refusal)!=1:continue
        for f in group:
            result.append(Fact('privacy.checkbox:'+repr(key(f)),[f.label],'Yes' if f is refusal[0] else 'No',
                '; '.join(x.source for x in owner),f.section,authority='owner',target_key=key(f),
                policy_fact_id=','.join(x.id for x in owner),policy_context='CC-305 nondisclosure control state; no trait inferred'))
    return result
