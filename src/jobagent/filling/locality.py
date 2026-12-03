"""Owner-directed job-locality declarations, separate from personal history."""
import hashlib
import re

from .facts import Fact, entity_scope, norm, key

POLICY_ID='owner.policy.job_locality_basis'
DECLARATION_PREFIX='application.locality.'


def enabled(ctx):
    """Check the owner's explicit opt-in for the application-address locality basis.

    Args:
        ctx: Application context containing the owner's application policies.

    Returns:
        Whether the selected application address may support locality answers.
    """
    policies=(ctx.get('_applicant') or {}).get('application_policies') or {}
    return isinstance(policies,dict) and policies.get('job_locality_basis')=='selected_application_address'


def question(label):
    """Recognize current locality questions without reclassifying protected history.

    Args:
        label: The original question caption.

    Returns:
        Whether the caption asks about being local or within commuting distance.
    """
    q=norm(label)
    if re.search(r'\b(?:ever|previously|formerly|tax|legal residence|permanent residence|permanent residency|citizenship|citizen|nationality|passport|sponsor|visa|born|authorized|authorization|clearance|criminal|felony|disability)\b|\bpast \d|\blast \d',q):return False
    return bool(re.search(r'\bare you (?:currently |presently |already |now )?local to\b|'
        r'^are you (?:currently|presently) (?:located|based) in (?:the )?[^?]+\barea\b|'
        r'\bdo you (?:currently )?(?:live|reside) within\b.{0,30}\bcommut|'
        r'\bare you (?:currently )?(?:(?:located|based) )?within\b.{0,30}\bcommut',q))


def applies(field):
    """Restrict locality policy to supported controls about the applicant.

    Args:
        field: The discovered form field and its section and help context.

    Returns:
        Whether the field is an applicant locality declaration outside history rows.
    """
    from .routing import contact_party
    return (field.kind in ('select','combobox','radio','buttons','text') and
            not entity_scope(field.section) and
            contact_party(field.label+' '+field.section+' '+field.help)=='applicant' and question(field.label))


def _matches(field,address,target):
    q=norm(field.label);city=norm(address.get('city',''));state=norm(address.get('state',''))
    if not city or not state:return False
    # Do not answer unrelated conditions merely because the location matches.
    if re.search(r'\b(?:weekends?|overnight|shifts?|clearance|licen[cs]e|years?|months?|lift|pounds|travel|certification)\b',q):return False
    clause=re.search(r'(?:\blocal to|\bcommut(?:able|ing) distance|'
                     r'^are you (?:currently|presently) (?:located|based) in)(.*)',q)
    if clause and ' and ' in clause[1]:
        extra=clause[1].split(' and ',1)[1]
        if not re.fullmatch(r'(?:are you )?(?:able|willing) to work (?:in |at |from )?(?:this |the |an? |our )?(?:hybrid|on site|onsite|office)(?: (?:capacity|arrangement|model))?',extra):return False
    from jobagent.tools.forms import US_STATES
    code=US_STATES.get(state,state.lower())
    if code not in US_STATES.values():return False
    without_city=re.sub(r'\b'+re.escape(city)+r'\b','',q)
    stated={v for name,v in US_STATES.items() if re.search(r'\b'+re.escape(name)+r'\b',without_city)}
    if stated and stated!={code}:return False
    if re.search(r'\b'+re.escape(city)+r'\b',q):
        following=re.search(r'\b'+re.escape(city)+r'\s+([a-z]{2})\b',q)
        if following and following[1].lower() in US_STATES.values() and following[1].lower()!=code:return False
        return not bool(re.search(r'\bnot (?:currently )?local to\b',q))
    # A generic office reference needs the selected address's actual JD target.
    generic=re.search(r'\blocal to (?:this|the|our) (?:job|position|role|office|headquarters|hq|location)|\bcommut(?:able|ing) distance (?:of|to|from) (?:the|this|our) (?:office|workplace|job|location)',q)
    named=re.search(r'\b(?:located|based|office|headquarters|position|role) (?:is )?in\b',q)
    return bool(generic and not named and norm(target.get('city',''))==city and norm(target.get('state',''))==state)


def _arrangement_allowed(ctx,field):
    q=norm(field.label)
    if not re.search(r'\b(?:able|willing) to work\b',q):return True
    from jobagent.tools.applicant import entries
    data={e['question']:e.get('answer') for _,e in entries(ctx.get('_applicant') or {})}
    onsite=data.get("Able to work on site in the job's location?") in (True,'Yes','yes')
    arrangement=data.get('Remote / hybrid / on-site')
    return onsite and ('hybrid' not in q or isinstance(arrangement,dict) and arrangement.get('hybrid') is True)


def declarations(ctx,fields):
    """Project only the opted-in owner's policy onto matching current questions."""
    if not enabled(ctx):return []
    result=[Fact(POLICY_ID,['Job locality address basis'],'selected_application_address',
                 'applicant/application_policies/job_locality_basis',authority='owner')]
    selected=ctx.get('_application_address') or {};address=selected.get('address') or {}
    if not isinstance(address,dict):return result
    for field in fields:
        if not applies(field) or not _matches(field,address,selected.get('target') or {}) or not _arrangement_allowed(ctx,field):continue
        ident=hashlib.sha256(repr((field.label,field.section,field.kind,address['city'],address['state'])).encode()).hexdigest()[:24]
        result.append(Fact(DECLARATION_PREFIX+ident,[field.label],'Yes',
            'owner job-locality policy; selected application address: '+address['city']+', '+address['state'],
            authority='owner',target_key=key(field),policy_context='selected-application-address-locality-v1'))
    return result
