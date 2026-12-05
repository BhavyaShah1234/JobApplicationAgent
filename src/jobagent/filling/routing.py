"""Question classification and evidence routing, before answer generation.

Source entity identity and UI row identity are separate. Sensitive predicates
must match their exact purpose; sharing a boolean value proves nothing.
"""
from dataclasses import dataclass,asdict,replace
import json,re
from urllib.parse import urlsplit
from rapidfuzz import fuzz
from jobagent.tools import forms
from .facts import norm,Decision,Fact,from_fact,choice,entity_scope,loose_entity_scope,ENTITY_COMPONENTS,scope_allows,owner_only,expanded_immigration_support,key
from .education import STUDY_COMPONENTS
from . import language_proficiency,service_predicates

DECLARATIONS=frozenset({'government_referral','government_relationship','ethics_ack',
                        'outside_activity','employer_personal_ties','immigration_support','ip_ownership'}) | service_predicates.EXACT_ONLY
PURPOSE_BOUND=DECLARATIONS | {'owner_identifier','work_documentation','government_employment',
    'age_threshold','work_restrictions','citizenship_countries','citizenship_status','visa_history','veteran',
    'enterprise_software_experience','technical_skill_possession','opt_participation',
    'stem_opt_extension','nonimmigrant_employment','termination_history','relocation_origin','job_locality',
    'work_authorization','experience_declaration',language_proficiency.FAMILY}
DETERMINISTIC_BOUND=PURPOSE_BOUND | STUDY_COMPONENTS.keys() | {'education_summary','read_ack','residency','posting_title','application_date','current_title','current_employer'}

GOVERNMENT_HISTORY=frozenset({'current or former government employee',
    'are you a current or former government employee',
    'have you ever been a government employee', 'have you ever worked for the government'})


def government_employment_question(text):
    """Recognize employment by government while excluding questions about relatives.

    Args:
        text: The complete question caption to classify.

    Returns:
        Whether its wording asks about the applicant's government employment.
    """
    q=norm(text)
    if q in GOVERNMENT_HISTORY:return True
    if re.search(r'\b(?:relative|family|spouse|partner|parent|child|referred|related|married)\b',q):return False
    subject=r'\b(?:(?:are|were) you|have you (?:ever )?been)\s+'
    modifiers=r'(?:(?:a|an|current|former|currently|previously|or|federal|state|local|us|united|states)\s+)*'
    agency=r'(?:government|(?:us |united states )?department of defense|dod)\b'
    return bool(re.search(subject+modifiers+r'(?:employee|employed) (?:of|by|with|at) (?:the )?'+agency,q) or
                re.search(subject+modifiers+agency+r'\s+(?:employee|worker)\b',q))


# Owning, controlling or having an economic interest in IP is a personal declaration, recognised by its QUESTION shape.
# Leading agreement/acknowledgement statements are not ownership declarations; help text or an "outside an assignment
# agreement" qualifier does not stop a real ownership question from being one.
IP_OWNERSHIP=re.compile(
    r'^(?:\d+[a-z]? )?'
    r'(?!i (?:agree|acknowledge|understand|consent|certify|confirm|accept|assign)\b)'
    r'(?!(?:do|will|would|can) you (?:agree|acknowledge|understand|consent|certify|confirm|accept|assign)\b)'
    r'(?=.*\b(?:intellectual property|patents?|trademarks?|copyrights?)\b)'
    r'(?=.*(?:\b(?:do|does|did) you\b.{0,25}\b(?:own|hold|control)\b|\bhave you (?:ever )?(?:owned|held|controlled)\b'
    r'|\b(?:economic|financial|ownership|beneficial) interest\b))')

# Employer support to obtain or maintain work rights can include OPT paperwork,
# not just visa sponsorship. Legal authorization alone proves neither need.
EMPLOYER_SUPPORT=re.compile(
    r'\b(?:require|requires|need|needs)\b.{0,40}\b(?:support|assistance|help)\b.{0,30}'
    r'\b(?:obtain|maintain|secure|get|keep|renew|extend|acquire)\b.{0,60}'
    r'\b(?:work (?:authori[sz]ation|permit|visa)|authori[sz]ation to work|employment authori[sz]ation|work permit|visa)\b')


def employer_support_question(text):
    """Recognize a request for help obtaining or maintaining work permission."""
    q=norm(text)
    if re.search(r'\b(?:upload|uploading|uploaded|attach|attaching|attached|download)\b',q) and re.search(
            r'\b(?:this|the|your) (?:job )?application\b',q):
        return False
    return bool(EMPLOYER_SUPPORT.search(q))


def _profile_platforms(field):
    """Return named applicant-link alternatives in caption order, never a survey."""
    if field.kind not in ('text','url') or entity_scope(field.section):return []
    if contact_party(field.label+' '+field.section+' '+field.help)!='applicant':return []
    q=norm(field.label)
    if re.search(r'\b(?:employer|company|recruiter|recommender|spouse|partner|friend|colleague|coworker|another person|someone else|their|his|her)\b',
                 norm(field.label+' '+field.section+' '+field.help)):return []
    if re.search(r'\b(?:how did|hear about|do you have|have you|did you|does your)\b',q):return []
    if re.search(r'\b(?:password|passcode|user ?name|handle|id|number|describe|tell|explain|summarize|summarise|highlight|why|how)\b',q):return []
    platforms=re.findall(r'\blinkedin\b|\bgithub\b|\bpersonal website\b|\bportfolio\b',q)
    if not platforms:return []
    if not (re.search(r'\b(?:link|url|profile|website|portfolio)\b',q) or
            re.fullmatch(r'(?:your )?(?:linkedin|github)(?: optional| required)?',q) or
            re.fullmatch(r'(?:your )?(?:linkedin|github)(?: or (?:linkedin|github))+(?: optional| required)?',q)):return []
    return list(dict.fromkeys(platforms))


def _profile_url_key(value,platform):
    """Validate a saved URL and compare harmless duplicate profile spellings."""
    try:
        p=urlsplit(value)
        if p.scheme not in ('http','https') or not p.hostname or p.username or p.password:return None
        if p.port not in (None,80 if p.scheme=='http' else 443) or re.search(r'\s',value):return None
        host=p.hostname.lower().removeprefix('www.')
        expected={'linkedin':'linkedin.com','github':'github.com'}.get(platform)
        if expected and host!=expected and not (platform=='linkedin' and host.endswith('.linkedin.com')):return None
        if platform=='linkedin':host='linkedin.com'
        return (host,p.path.rstrip('/'),p.query,p.fragment)
    except ValueError:
        return None


def _platform_alias(alias,platform):
    """A saved caption such as Portfolio / website can name a link alternative."""
    return platform in _profile_platforms(forms.Field(0,'url',alias))


def _explicit_profile_clear(field,fact):
    """An exact applicant-link instruction can clear that field, including a stale saved default."""
    return bool(fact.authority=='owner' and not fact.record and scope_allows(field,fact) and
        norm(field.label) in map(norm,fact.aliases) and
        contact_party(' '.join(fact.aliases)+' '+fact.section)=='applicant' and
        re.fullmatch(r'\s*(?:leave|keep)\s+(?:it\s+)?(?:blank|empty)\.?\s*',fact.instructions,re.I))


def _without_boolean_suffix(text):
    """Ignore a trailing answer legend while preserving negation in the question."""
    return re.sub(r'\s+yes (?:or )?no$', '', norm(text))


def _employment_immigration_case(text):
    """Recognize a prospective employer immigration filing about the applicant.

    Args:
        text: The question caption, including any definition of the filing.

    Returns:
        Whether it asks the employer to start an employment immigration case.
    """
    q=_without_boolean_suffix(text)
    return bool(re.match(r'^(?:will|do|would) you\b',q)
        and not re.search(r'\b(?:not|never|without|no|ever|past|previous|formerly|prior|spouse|partner|relative)\b',q)
        and re.search(r'\b(?:require|need)\b.{0,100}\bto (?:commence|initiate|file|start) an? immigration (?:case|petition)\b',q)
        and re.search(r'\b(?:in order to employ you|to employ you|employment based)\b',q))


def family(text):
    q=norm(text)
    if IP_OWNERSHIP.search(q):return 'ip_ownership'
    if employer_support_question(text):return 'immigration_support'
    if government_employment_question(text):return 'government_employment'
    if expanded_immigration_support(text):return 'immigration_support'
    if _employment_immigration_case(text):return 'immigration_support'
    if boundary:=service_predicates.classify(text):return boundary
    from .locality import question as locality_question
    if locality_question(text):return 'job_locality'
    rules=[
      ('nonimmigrant_employment',r'\bnon immigrant status\b|\bnonimmigrant status\b'),
      ('opt_participation',r'^(?:are|have|do|is|currently)\b(?=.*\b(?:currently|receiving|process)\b)(?=.*(?:(?<!stem )\bopt\b|\bcpt\b))'),
      ('stem_opt_extension',r'\bstem opt\b.*\bextension\b|\b(?:currently|already)\b.*\bstem opt\b'),
      ('visa_status',r'^(?:current )?visa status$|^what (?:is|s) your current visa status$|'
                     r'^(?:please )?(?:select|choose|indicate|specify|provide|enter)\b(?!.*\b(?:sponsor\w*|requir\w*|need\w*|ever|held|hold|previous\w*|past|history|'
                     r'document\w*|proof|copy|upload\w*|attach\w*|expir\w*|date|number|renew\w*|extend\w*|extension|applying|applied|applications?|willing|authori[sz]\w*)\b).*\bcurrent visa status$'),
      ('termination_history',r'^have you ever been (?:terminated|dismissed)|^have you ever.*(?:asked to resign|resigned.{0,30}terminat)'),
      ('relocation_origin',r'\brelocat\w* from\b|^relocation origin$'),
      ('salary',r'\b(?:desired|expected|expectations|expect|target|requested|anticipated)\b.{0,45}\b(?:salary|compensation|pay)\b|\b(?:salary|compensation|pay)\b.{0,35}\b(?:expectations|expect|desired)\b'),
      ('gpa',r'\bgpa\b|grade point'),
      ('age_threshold',r'\bage (?:of )?\d+\b|\b\d+ years? (?:of age|old)\b'),
      ('work_restrictions',r'\bnon (?:compete|competition|disclosure|solicitation)\b|\bnoncompete\b|restrictive covenant|(?:contract|agreement).*?(?:restrict|impact|interfere|prevent|limit).*?(?:work|employ|colleague)'),
      ('visa_history',r'(?:in the past|\bever\b|previously|formerly|have you (?:been|held|had)).*?(?:\bvisas?\b|exchange visitor)'),
      ('citizenship_countries',r'\b(?:country|countries|nationality)\b.*?(?:citizen|national|permanent residen)|\bcitizenship\b.*?\bcountr(?:y|ies)\b|^nationality$'),
      ('government_referral',r'(?:were you|have you been|are you) referred.*government|government.*(?:were you|have you been|are you) referred'),
      ('government_relationship',r'are you related.*government|do you have.*(?:relatives|family members).*government'),
      ('ethics_ack',r'(?:please acknowledge|do you acknowledge|confirm your understanding).*?(?:ethics|code of conduct)|(?:ethics|code of conduct).*?(?:please acknowledge|do you acknowledge|confirm your understanding)'),
      ('employer_personal_ties',r'(?:close|intimate) personal relationships|shared financial interests|personal or business ties'),
      ('outside_activity',r'(?:do you|will you|are you).*?(?:second job|outside business|secondary employment)'),
      ('external_sharing',r'(?:shar|send|forward|disclos).*?(?:external|partner|third part)'),
      ('clearance_eligibility',r'(?:eligible|eligibility|obtain).*clearance'),
      ('clearance_held',r'(?:hold|have|possess|active).*clearance'),
      ('arbitration',r'arbitration'),
      ('read_ack',r'confirm i have read the above|^i (?:understand|acknowledge) (?:that|the|this|these|how)\b'),
      ('ai_consent',r'ai (?:notetaker|transcri)|use ai.*transcri'),
      ('ai_policy_ack',r'\bai (?:use |usage )?polic(?:y|ies)\b'),
      ('demographic_consent',r'demographic (?:data )?survey|voluntary (?:demographic|self identification)'),
      ('phone',r'^(?:sms(?: text)?|text) country code\b'),
      ('sms_consent',r'sms|whatsapp|text messages'),
      ('future_contact',r'future (?:job |employment )?opportunit|talent community'),
      ('privacy_consent',r'privacy|data processing'),
      ('on_site',r'on site|onsite|work (?:from|in|at).*office'),
      ('work_documentation',r'\b(?:can|could|will|would) you (?:provide|present|produce|supply|furnish|show)\b.*\b(?:documentation|documents?|proof|evidence)\b.*\b(?:identity|identification|right to work|eligibility to work|work eligibility|employment eligibility|work authorization)\b'),
      ('sponsorship',r'sponsor'),('work_authorization',r'legally authorized|eligible to work|authorized to work|valid (?:work|employment) authori[sz]ation|authori[sz]ation to work|'
                            r'^are you legally allowed to work in (?:the )?(?:us|u s|usa|u s a|united states(?: of america)?)$'),   # United States only: no other place
      ('citizenship_status',r'\bcitizen(?:ship)?\b|\bnational\b|permanent resident|\brefugee\b|\basylee\b'),
      ('residency',r'(?:resident|reside|live) (?:of|in) (?:the )?(?:state|california|arizona|new york|texas|united states)|resident of|'
                   r'\b(?:located|based|reside|live)\b.*\b(?:east coast|west coast|time ?zones?)\b|'
                   r'\b(?:east coast|west coast|time ?zones?)\b.*\b(?:located|based|reside|live)\b'),
      ('offer_deadline',r'offer.*deadline|competing.*deadline'),
      ('office_preferences',r'location preference|office.*preference|locations.*(?:work|open|placed)'),
      ('pronouns',r'\bpronouns\b'),('gender',r'gender|^sex$'),('race',r'\brace\b|ethnicity'),
      ('veteran',r'veteran'),('disability',r'disability'),('hispanic',r'hispanic|latino|latinx'),
      ('technical_interests',r'technical (?:area|domain)|engineering (?:organization|preference)|engineer profile'),
      ('why_company',r'why.*(?:work|join|interest)|why (?:this|our) company|motivat.*(?:work|join|appl|position|role|locat|resid)|(?:let (?:the company|us) know|tell (?:the company|the hiring team|us)).*\byour interest\b.*\b(?:work|working|join|joining)\b'),
      ('enterprise_software_experience',r'^(?!.*\b(?:years?|months?)\b)(?:(?:have you (?:ever )?(?:worked|been employed)|do you have (?:any )?experience|experience)\b.*\benterprise (?:software|saas) environment\b|enterprise (?:software|saas) environment$)'),
      ('technical_skill_possession',r'^(?!.*\b(?:years?|months?|degree|certification|licen[cs]e)\b)(?:do you (?:have|possess)|have you|are you (?:experienced|proficient))\b.*\b(?:technical skills|tech(?:nology)? stack|programming languages?|specific language)\b'),
      ('experience_declaration',r'^(?!.*\b(?:years?|months?)\b)do you have (?:(?:any|professional|hands on|previous|prior|practical|direct|relevant|commercial|industry|paid|real world|demonstrated) )*experience\b'),
      ('technical_experience',r'describe.*experience|technical experience question'),
      ('project',r'favorite project|favourite project|proudest|accomplishment'),
      ('owner_identifier',r'\b(?:program|employee|applicant|candidate|referral|referrer|membership|registration|identification|passport|tax|social security)\b.{0,32}\b(?:code|id|number|identifier)\b|\bssn\b'),
      ('experience_years',r'\b(?:how many (?:years?|months?)|(?:years|months) of|\d+ (?:years?|months?) of)\b.*experience'),
      ('account_status',r'currently.*client|(?:opened|have) an? account'),
      ('event_history',r'conferences?.*(?:attend|planning)|gatherings.*attend'),
      ('test_score',r'\b(?:sat|act|gre|gmat|toefl|ielts)\b.*(?:score|result)|(?:score|result).*\b(?:sat|act|gre|gmat|toefl|ielts)\b'),
      ('current_employer',r'^(?:\d+[a-z]? )?(?:(?:(?:what|who) (?:is|was) |(?:please )?(?:provide|enter|state) |name of )?(?:your )?(?:current (?:or (?:previous|most recent) )?(?:company|employer)|employer name|employer))(?: optional)?$'),
      ('current_title',r'^(?:\d+[a-z]? )?(?:(?:what is|which is|(?:please )?(?:provide|enter|state)) )?(?:your )?(?:current(?: or (?:most recent|previous))?|most recent) (?:job |position )?title(?: optional)?$'),
      ('languages',r'language skill|^languages$|^language$'),
      ('education_summary',r'(?=.*\bhighest\b)(?=.*\b(?:degree|education)\b)(?=.*\b(?:field of study|major|subject)\b)'),
      ('education_level',r'highest.*(?:education|degree)'),
      ('education_completion',r'level of completion|current education status'),
      ('study_region',r'where (?:did|do) you study.*region'),
      ('study_country',r'where (?:did|do) you study.*country'),
      ('study_school',r'where (?:did|do) you study.*(?:school|university|institution)'),
      ('discipline',r'(?:please specify|what is).*degree field of study'),
      ('school',r'school|university|institute'),('degree',r'\bdegree\b'),
      ('discipline',r'discipline|(?:field|area) of study|\bmajor\b'),
      ('gpa',r'\bgpa\b|grade point'),
      ('skills',r'^(?:type to add |add |technical |your )?skills(?: optional)?$'),
      ('country',r'country.*(?:resid|live)|country where'),
      ('start_date',r'when can you start|earliest start|available start|date available|available to start|'
                    r'when (?:are you (?:looking|available|able)|would you like) to start '
                    r'(?:a |the |your )?(?:new |next )?(?:position|role|job)\b'),
      ('signature_date',r'^(?:\d+[a-z]? )?(?:date|signature date|date signed|(?:please )?(?:enter )?today s date)(?: mm dd yyyy| yyyy mm dd)?$'),
      ('portfolio_link',r'portfolio|(?:personal|other) website|^website$'),('email',r'\bemail\b|e mail'),
      ('phone',forms.PHONE_CODE_Q.pattern+r'|\bphone\b|telephone|\bmobile\b'),
      ('preferred_name',r'preferred name|what.*call you|nickname'),
      ('legal_name',r'legal name|^full name$|^name$|^typed signature$|^electronic signature$'),
      ('location',r'^location$|current location|where.*(?:located|based)|location city|city.*state.*resid'),
    ]
    return next((kind for kind,pat in rules if re.search(pat,q)), 'other')


@dataclass
class Route:
    field_id:int
    family:str
    sources:list[str]
    fact_ids:list[str]
    reason:str=''


def hiring_message(field):
    """Recognize an applicant's open message to the hiring team, not a declaration about it."""
    if field.kind not in ('text', 'textarea'):
        return False
    caption = norm(field.label)
    return bool(re.match(r'^(?:your )?(?:message|note) (?:to|for) (?:the )?(?:hiring team|hiring manager|recruiter)\b', caption) or
                re.match(r'^(?:let (?:the company|us) know|tell (?:the company|the hiring team|us))\b.*\byour interest\b.*\b(?:working|work|joining|join)\b', caption))


def field_family(field):
    """Disambiguate generic captions from their own guidance and offered choices.

    Args:
        field: The owned control's caption, section, help and offered options.

    Returns:
        Its question family; contextual status recognition requires the actual
        status choices, rather than a demographic heading alone.
    """
    if hiring_message(field):return 'why_company'
    if _profile_platforms(field):return 'portfolio_link'
    caption=norm(field.label)
    guidance=norm(field.help)
    if (field.kind in ('text','textarea') and
            (caption in ('full address','complete address','mailing address') or
             caption=='address' and re.search(r'\bcity\b',guidance) and
             re.search(r'\b(?:state|region|province)\b',guidance) and re.search(r'\bcountry\b',guidance))):
        return 'postal_address'
    if field.kind in ('text','url') and family(field.label)=='portfolio_link' and re.search(
            r'\b(?:password|passcode|user ?name|handle|id|number|describe|tell|explain|summarize|summarise|highlight|why|how)\b',norm(field.label)):
        return 'other'
    options={norm(o) for o in field.options}
    if (family(field.label)=='other' and field.kind in ('radio','checkboxes','select','combobox')
            and 'disability' in norm(field.section+' '+field.help)
            and {'yes i have a disability or have had one in the past',
                 'no i do not have a disability and have not had one in the past'} <= options
            and any(forms.is_disclosure_refusal(o) for o in field.options)):
        return 'disability'
    if norm(field.section)=='position details':
        if norm(field.label)=='position title':return 'posting_title'
        if re.fullmatch(r'application date (?:month|day|year)',norm(field.label)):return 'application_date'
    if not entity_scope(field.section) and norm(field.label)=='location' and re.search(
            r'\boffice\b|\b(?:job|position|preferred work) locations?\b',
            norm(field.section+' '+field.help)):
        return 'office_preferences'
    return family(field.label)


def fact_family(fact):
    primary=family(fact.aliases[0] if fact.aliases else fact.id)
    if primary!='other':return primary
    observed={family(a) for a in fact.aliases[1:]}-{'other'}
    return next(iter(observed)) if len(observed)==1 else primary


def degree_level(value):
    """An education level, not an assertion that two different degrees are equivalent."""
    q=norm(value)
    for level,pattern in [(4,r'\b(?:phd|ph d|doctorate|doctoral)\b'),
                          (3,r'\b(?:master|masters|ms|msc|m sc)\b'),
                          (2,r'\b(?:bachelor|bachelors|btech|b tech|bs|bsc)\b'),
                          (1,r'\bassociate\b'),(0,r'\bhigh school\b')]:
        if re.search(pattern,q):return level
    return None


def education_query_facts(field,facts,kind):
    """Explicit global degree questions can read the named owner record outside a UI row."""
    if kind=='education_summary':
        if entity_scope(field.section):return []
        exact=[x for x in facts if x.authority=='owner' and not x.record and
               x.id.startswith('application.answer.') and norm(field.label) in map(norm,x.aliases)]
        if exact:return exact
        return [x for x in facts if x.authority=='owner' and not x.record and not x.instructions and
                (entity_scope(x.section) or ('',))[0]=='education' and
                any(a in x.aliases for a in ('Degree','Field of Study','End Date'))]
    if kind in STUDY_COMPONENTS:
        component=STUDY_COMPONENTS[kind]
        exact=[x for x in facts if x.authority=='owner' and not x.record and
               x.id.startswith('application.answer.') and norm(field.label) in map(norm,x.aliases)]
        if exact:return exact
        if entity_scope(field.section):
            return [x for x in facts if x.authority=='owner' and not x.record and
                    component in x.aliases and scope_allows(field,x)]
        context=[x for x in facts if x.id.startswith('form.education.selection:') and x.target_key==key(field)]
        if len(context)!=1:return []
        data=json.loads(context[0].value)
        if data.get('pending'):return context
        return context+[x for x in facts if x.authority=='owner' and
            (x.id==data['degree_id'] or (x.section==data['section'] and component in x.aliases and not x.record))]
    degrees=[x for x in facts if x.authority=='owner' and not x.record and
             (entity_scope(x.section) or ('',))[0]=='education' and 'Degree' in x.aliases]
    if entity_scope(field.section):degrees=[x for x in degrees if scope_allows(field,x)]
    if kind=='education_level':return degrees
    q=norm(field.label)
    requested=degree_level(q)
    if requested is None or kind not in ('degree','discipline'):return None
    groups={x.section for x in degrees if degree_level(x.value)==requested}
    # Degree qualifications need their own degree AND subject, not another
    # record's field. A field-of-study question needs only that named field.
    return [x for x in facts if x.authority=='owner' and x.section in groups and
            (('Field of Study' in x.aliases and not x.record) if kind=='discipline' else True)]



def qualification_signature(text,kind):
    """Parameters matter: a related question family is not the same claim."""
    q=norm(text.replace('C++','cpp').replace('c++','cpp').replace('C#','csharp').replace('c#','csharp'))
    if kind=='age_threshold':
        age=re.search(r'\bage (?:of )?(\d+)\b|\b(\d+) years? (?:of age|old)\b',q)
        comparison=('lt' if re.search(r'under|younger than|less than',q) else
                    'le' if re.search(r'or younger|and under',q) else
                    'gt' if re.search(r'(?:over|older than|more than) (?:the )?(?:age (?:of )?)?\d+',q) else 'ge')
        extras=tuple(w for w in ('authorized','experience','citizen','convicted','not') if re.search(r'\b'+w+r'\b',q))
        return (int(age[1] or age[2]) if age else None,comparison,extras)
    if kind=='citizenship_countries':
        return (bool(re.search(r'citizen|nationality',q)),bool(re.search(r'permanent residen',q)),
                bool(re.search(r'\bbirth\b|\bborn\b',q)),
                bool(re.search(r'\b(?:previous|previously|former|formerly|past|ever)\b',q)),
                bool(re.search(r'\b(?:not|no|never)\b',re.sub(r'^.*?please specify','',q))),
                bool(re.search(r'\bwhen\b|\b(?:date|year|obtained|acquired|acquisition)\b',q)))
    if kind=='work_documentation':
        # Identity documents and work-eligibility documents are distinct. A
        # combined question needs an owner declaration covering both purposes.
        return (bool(re.search(r'\bidentity\b|\bidentification\b',q)),
                bool(re.search(r'right to work|eligibility to work|work eligibility|employment eligibility|work authorization',q)))
    if kind.startswith('clearance_'):
        levels=[]
        for name,pattern in [('ts sci',r'\bts sci\b|top secret.*sci'),('top secret',r'\btop secret\b'),
                             ('secret',r'(?<!top )\bsecret\b'),('public trust',r'\bpublic trust\b'),
                             ('q',r'\bq clearance\b'),('l',r'\bl clearance\b')]:
            if re.search(pattern,q):levels.append(name)
        if 'ts sci' in levels:levels=['ts sci']
        timeframe='past' if re.search(r'\bever\b|\bprevious(?:ly)?\b|\bformerly\b|\bhad\b',q) else 'current'
        return tuple(sorted(levels)),timeframe
    if kind=='experience_years':
        generic={'how','many','years','year','of','relevant','industry','professional','work','working','experience','do','you',
                 'have','in','a','an','the','total','your','overall','full','time','post','college','graduate','postgraduate',
                 'non','internship','noninternship','required','at','least','over','more','than','or','and','please','number',
                 'minimum','combined','related','with','to','is','are','month','months'}
        return tuple(sorted(set(q.split())-generic-{w for w in q.split() if w.replace('.','',1).isdigit()}))
    return ()


def experience_unit(text):
    """The unit an experience-quantity question or alias counts in: 'months', 'years', or '' when it names neither.

    A question naming both ("years or months") keeps the long-standing 'years' reading. There is no conversion between units."""
    q=norm(text)
    if re.search(r'\bmonths?\b',q) and not re.search(r'\byears?\b',q):return 'months'
    return 'years' if re.search(r'\byears?\b',q) else ''


def same_qualification(field,fact):
    kind=family(field.label)
    if kind in ('nonimmigrant_employment','opt_participation','stem_opt_extension'):
        return any(norm(alias)==norm(field.label) for alias in fact.aliases)
    if kind in ('age_threshold','citizenship_countries'):
        return any(family(alias)==kind and qualification_signature(alias,kind)==
                   qualification_signature(field.label,kind) for alias in fact.aliases)
    if kind in ('citizenship_status','work_restrictions','visa_history'):
        # These predicates include parties, history windows and legal scope.
        # Only an explicit matching owner declaration (or saved alias) proves
        # them; a shared visa class or agreement type is insufficient.
        return any(norm(alias)==norm(field.label) for alias in fact.aliases)
    if kind=='government_employment':
        if entity_scope(field.section) and not fact.section:return False
        if any(norm(alias)==norm(field.label) for alias in fact.aliases):return True
        if re.search(r'\bcontract\w*|\bconsult\w*',norm(field.label)):return False
        # Only an explicit all-history negative entails a narrower agency or
        # date window. A broad Yes or current-only No proves neither.
        return (not entity_scope(field.section) and fact.authority=='owner' and not fact.record and
                not fact.instructions and norm(fact.value) in {'no','false'} and
                any(norm(alias) in GOVERNMENT_HISTORY for alias in fact.aliases))
    if kind=='work_documentation':
        return any(family(alias)==kind and qualification_signature(alias,kind)==
                   qualification_signature(field.label,kind) for alias in fact.aliases)
    if kind=='owner_identifier':
        return any(identifier_key(alias)==identifier_key(field.label) for alias in fact.aliases
                   if family(alias)==kind)
    if kind in DECLARATIONS or kind=='experience_declaration':
        # These declarations have different subjects and potentially lengthy
        # definitions. A similar neighbouring Yes/No is not supporting evidence.
        return any(norm(alias)==norm(field.label) for alias in fact.aliases)
    if kind not in ('experience_years','clearance_held','clearance_eligibility'):return True
    target=qualification_signature(field.label,kind)
    if kind=='experience_years':
        unit=experience_unit(field.label) or 'years'
        stated_units=set(re.findall(r'\b(years?|months?|weeks?|days?)\b',norm(fact.value)))
        if any(word.rstrip('s')!=unit.rstrip('s') for word in stated_units):return False
        return any(qualification_signature(alias,kind)==target and (experience_unit(alias) or 'years')==unit for alias in fact.aliases)
    return any(qualification_signature(alias,kind)==target for alias in fact.aliases)


def identifier_key(text):
    """Keep the named identifier's subject, including employer/program qualifiers."""
    words=norm(text).split()
    noise={'please','provide','enter','specify','what','is','your','the','a','an','optional'}
    return tuple('id' if w in {'code','number','identifier'} else w for w in words if w not in noise)



def contact_party(text):
    q=norm(text)
    for party,pattern in [('emergency',r'emergency contact'),('referrer',r'\breferr\w*|\brecommender\b'),
                          ('reference',r'\breferences?\b'),('supervisor',r'\bsupervisor\b|\bmanager\b'),
                          ('relative',r'\brelative\b|family member')]:
        if re.search(pattern,q):return party
    if re.search(r"\b(?:their|his|her|that person s)\b.{0,45}\b(?:name|email|e mail|phone|address|linkedin|github|profile|url|website|portfolio)\b",q):
        return 'third_party'
    if re.search(r'\b(?:friend|spouse|partner|colleague|coworker)\b.{0,45}\b(?:linkedin|github|profile|url|website|portfolio)\b',q):return 'third_party'
    return 'applicant'



def needs_entity_binding(label,section='',help_text='',kind=''):
    """A school/reference/employer literal needs its own record, not a global alias."""
    from jobagent.tools.forms import is_identity
    if not entity_scope(section) and kind in ('select','combobox','radio','buttons','checkbox','checkboxes') and \
            family(label) in DECLARATIONS:
        return False  # the candidate's declaration, not an officer/relative/manager's contact component
    return bool(entity_scope(section) or (loose_entity_scope(section) and norm(label) in ENTITY_COMPONENTS) or
                contact_party(label+' '+section+' '+help_text)!='applicant' or
                (is_identity(label) and family(label) not in ('current_employer','current_title')))


def _current_employment_candidates(field,facts,kind):
    """Select an explicit current role, or a uniquely dated most recent role.

    List position never establishes which employer is current. Preserve the
    original record IDs so a title cannot be justified by its company name.
    """
    from datetime import datetime

    if (kind not in ('current_title','current_employer') or entity_scope(field.section) or
            contact_party(field.label+' '+field.section+' '+field.help)!='applicant'):return None
    direct=[x for x in facts if x.authority in ('owner','resume') and not x.record and not x.section and x.value.strip() and
            (norm(field.label) in map(norm,x.aliases) or fact_family(x)==kind)]
    exact=[x for x in direct if x.id.startswith('application.answer.') and norm(field.label) in map(norm,x.aliases)]
    profile=[x for x in direct if not x.id.startswith('learned:')]
    if exact or profile:return exact or profile
    groups={entity_scope(x.section) for x in facts if x.authority in ('owner','resume') and
            (entity_scope(x.section) or ('',))[0]=='employment'}
    current=[];ranks={}
    for group in groups:
        row=[x for x in facts if x.authority in ('owner','resume') and not x.record and entity_scope(x.section)==group]
        flags={norm(x.value) for x in row if 'Current' in x.aliases}
        positive=bool(flags & {'true','yes','current','present'})
        negative=bool(flags & {'false','no','prior','previous'})
        ends={x.value.strip() for x in row if 'End Date' in x.aliases and x.value.strip()}
        ongoing=bool({norm(value) for value in ends} & {'present','current','ongoing'})
        if positive and negative or ongoing and negative or positive and ends and not ongoing:return []
        if positive or ongoing:current.append(group)
        if len(ends)==1 and not ongoing:
            end=next(iter(ends))
            for fmt in ('%B %Y','%b %Y','%Y-%m','%m/%Y','%Y-%m-%d','%m/%d/%Y'):
                try:
                    date=datetime.strptime(end,fmt);ranks[group]=(date.year,date.month);break
                except ValueError:pass
    if len(current)>1:return []
    if current:chosen=current[0]
    elif 'most recent' in norm(field.label) and groups and len(ranks)==len(groups):
        newest=max(ranks.values());latest=[g for g,rank in ranks.items() if rank==newest]
        if len(latest)!=1:return []
        chosen=latest[0]
    else:return direct
    component='Job Title' if kind=='current_title' else 'Company Name'
    return [x for x in facts if x.authority in ('owner','resume') and not x.record and x.value.strip() and
            entity_scope(x.section)==chosen and component in x.aliases]


# --- which country a work-authorization question is about -------------------------------------------------------------------------
# A declaration about one country must never answer for another. No country list and no inference (address, citizenship, "jobs are
# usually US"): the question's own words decide, and anything that cannot be established goes to the owner.
_US_MENTION = re.compile(r'(?i:\bunited states(?: of america)?\b)|\b[Uu]\.[Ss]\.(?:[Aa]\.)?|\bUSA\b|\bUS\b|\bU\.S\b')   # never the pronoun "us"
_PLACE_AFTER = re.compile(r'\b(?:work|working|employment|employed|authori[sz]ation|authori[sz]ed|eligible|allowed)(?: (?:legally|lawfully))?'
                          r'(?: (?:with|for) (?:any|all) employers?)? (?:in|within) (.*?)'
                          r'(?=$| (?:for|with|without|note|now|if|please|on|as|e g)\b)')       # deliberately not cut at "and" / "or"
_US_PLACE = re.compile(r'(?:the )?usjur(?: (?:permanently|currently|today|lawfully|legally))*')
# What may follow the place phrase without changing which country is asked about. Anything else (", if not, Canada", "as well as Canada",
# "for a role in Toronto") is not silently dropped: the question then goes to the owner.
_BENIGN_TAIL = re.compile(
    r'(?:\s*(?:for (?:any|all) employers?|for (?:this|our|the) (?:company|employer|role|position)|now|currently|today|'
    r'without (?:any )?restrictions?|on an? (?:unrestricted|permanent) basis|'
    r'note respond yes only if your work authorization is effective as of the date you complete this questionnaire))*'
    r'(?:\s*for (?!(?:a|an|the|our|this|any|all|role|position|office|remote|work)\b)[a-z0-9]+(?: (?:inc|llc|corp|company))?)?'     # "for Garmin"
    r'(?:\s*(?:now|currently|today))?\s*')


def work_jurisdiction(text):
    """('us'|'named'|'job'|'unspecified', places) for the wording of a work-authorization question or declaration."""
    q = norm(_US_MENTION.sub(' usjur ', str(text)))
    found = [m for m in _PLACE_AFTER.finditer(q) if m.group(1).strip()]
    places = [m.group(1).strip() for m in found]
    if not places:
        return 'unspecified', ()
    foreign = [p for p in places if not _US_PLACE.fullmatch(p)]
    if foreign and all(re.match(r'(?:(?:the|this|that) )?(?:country|location|region)\b', p) for p in foreign):
        return 'job', ()
    for index, match in enumerate(found):                       # the words after each place, up to the next place phrase
        tail = q[match.end(1):found[index + 1].start() if index + 1 < len(found) else len(q)]
        if not _BENIGN_TAIL.fullmatch(tail):
            return 'unspecified', ()
    if not foreign:
        return 'us', ()
    return 'named', tuple(sorted({re.sub(r'^the ', '', p) for p in places}))


# Permanent, unrestricted and any-employer rights are claims of their own: a general authorization does not prove them, and a "No" to them says nothing
# about ordinary current authorization.
_RIGHTS = (('permanent', r'\bpermanent(?:ly)?\b|\bindefinite(?:ly)?\b'),
           ('unrestricted', r'\bunrestricted\b|\bwithout (?:any )?restrictions?\b'),
           ('any_employer', r'\b(?:any|all) employers?\b'))


def rights_qualifiers(text):
    q = norm(text)
    return frozenset(name for name, pattern in _RIGHTS if re.search(pattern, q))


def jurisdiction_allows(field, fact):
    """May this declaration answer this work-authorization question? Only an owner's declaration: for the owner's exact wording, or
    otherwise only for the very jurisdiction the question names and the same rights qualifiers (permanence, restrictions and employer scope). A question about the job's (unnamed) country, or naming no place,
    takes no other wording's answer; a model's or a posting's wording is never authorization evidence."""
    if fact.authority != 'owner' or fact.record:
        return False
    if norm(field.label) in map(norm, fact.aliases):
        return True
    asked = work_jurisdiction(field.label)
    if asked[0] not in ('us', 'named'):
        return False
    qualified = rights_qualifiers(field.label)
    return any(work_jurisdiction(alias) == asked and rights_qualifiers(alias) == qualified for alias in fact.aliases)


def candidates(field,facts):
    kind=field_family(field)
    current=_current_employment_candidates(field,facts,kind)
    if current is not None:return current
    projected=education_query_facts(field,facts,kind)
    if projected is not None:return projected
    allowed=[x for x in facts if scope_allows(field,x) and
             (kind=='postal_address' or not x.id.endswith('/Current address/answer/formatted'))]
    if kind=='work_authorization':
        allowed=[x for x in allowed if jurisdiction_allows(field,x)]
    if kind=='postal_address':
        context=norm(field.label+' '+field.help)
        third_party=re.search(r'\b(?:school|university|employer|company)(?: s)? (?:address|location|city|region|country)\b|'
            r'\baddress (?:of|for) (?:your |the )?(?:school|university|employer|company)\b',context)
        if (entity_scope(field.section) or loose_entity_scope(field.section) or
                third_party or contact_party(field.label+' '+field.section+' '+field.help)!='applicant'):
            return []
        explicit=[x for x in allowed if x.id.startswith('application.answer.') and
                  norm(field.label) in map(norm,x.aliases)]
        return explicit or [x for x in allowed if x.authority in ('owner','lookup') and not x.record and
                             x.id.endswith('/Current address/answer/formatted')]
    privacy=[x for x in allowed if x.id.startswith('privacy.checkbox:') and x.target_key==key(field)]
    if privacy:return privacy
    if platforms:=_profile_platforms(field):
        exact=[x for x in allowed if x.authority=='owner' and not x.record and
               norm(field.label) in map(norm,x.aliases)]
        if exact:return exact
        return [x for x in allowed if x.authority=='owner' and not x.record and not x.instructions and
                contact_party(' '.join(x.aliases)+' '+x.section)=='applicant' and
                any(_platform_alias(a,p) and _profile_url_key(x.value,p) is not None for a in x.aliases for p in platforms)]
    if kind=='job_locality':
        from .locality import POLICY_ID
        return [x for x in allowed if x.authority=='owner' and not x.record and
                (x.id==POLICY_ID or norm(field.label) in map(norm,x.aliases))]
    if kind=='posting_title':return [x for x in allowed if x.id=='jd.job.title']
    if kind=='application_date':return [x for x in allowed if x.id.startswith('portal.application_date.') and x.target_key==key(field)]
    if kind=='why_company' and re.search(r'\blocati?on\b|\bresid\w*|\brelocat\w*',norm(field.label)):
        exact=[x for x in allowed if norm(field.label) in map(norm,x.aliases)]
        if exact:return exact
        return [x for x in allowed if x.authority=='owner' and not x.record and any(
            re.search(r'\bwilling to relocate\b|\bable to work on site\b',norm(a)) for a in x.aliases)]
    if kind in ('relocation_origin','salary'):
        explicit=[x for x in allowed if x.id.startswith('application.answer.') and norm(field.label) in map(norm,x.aliases)]
        if explicit:return explicit
        if kind=='relocation_origin':return [x for x in allowed if x.id in ('owner.residence.location','jd.job.location')]
        from .salary import valid_value
        literal=[x for x in allowed if x.authority=='owner' and not x.record and not x.instructions and valid_value(x.value)
                 and fact_family(x)=='salary' and (x.source.startswith('applicant/') or
                     x.source.startswith('learned:') and not x.source.startswith('learned:any:') and norm(field.label) in map(norm,x.aliases))]
        profile=[x for x in literal if x.source.startswith('applicant/')]
        if profile:return profile
        rules=[x for x in allowed if x.authority=='owner' and fact_family(x)=='salary' and x.instructions]
        profile_rules=[x for x in rules if x.source.startswith('applicant/')]
        if rules:return (profile_rules or rules)+[x for x in allowed if x.id=='jd.job.pay_range']
        if literal:return literal
    if kind=='owner_identifier':
        return [x for x in allowed if x.authority=='owner' and not x.record and same_qualification(field,x)]
    party=contact_party(field.label+' '+field.section+' '+field.help)
    if kind in ('email','phone','legal_name','preferred_name','portfolio_link','current_employer','current_title','country','location','languages','residency','clearance_held','clearance_eligibility','experience_years','work_authorization','sponsorship','pronouns','gender','race','hispanic','veteran','disability'):
        allowed=[x for x in allowed if contact_party(' '.join(x.aliases)+' '+x.section)==party]
    if party!='applicant':
        components={'country':{'country'},'current_title':{'job title','title'},
                    'current_employer':{'company name','employer','company'},
                    'location':{'city','state','country','location','address'}}
        if kind in components:
            return [x for x in allowed if not x.record and any(norm(a) in components[kind] for a in x.aliases)]
    if kind in ('country','location') and (group:=entity_scope(field.section)):
        components={'country'} if kind=='country' else {'city','state','country','location','address'}
        return [x for x in allowed if entity_scope(x.section)==group and
                (x.record or any(norm(a) in components for a in x.aliases))]
    if kind=='current_title':
        values=[x for x in allowed if x.section=='Work Experience 1' and not x.record and any(norm(a)=='job title' for a in x.aliases)]
        if values:return values
    if kind=='country':
        if re.search(r'\bresiden\w*\b|\blive\b',norm(field.label)):
            return [x for x in allowed if x.id=='owner.residence.country']
        return [x for x in allowed if x.id.endswith('/Current address/answer/country')]
    if entity_scope(field.section) and re.search(r'\b(start|from|end|to)\b',norm(field.label)):
        end=bool(re.search(r'\b(end|to)\b',norm(field.label)))
        date_facts=[x for x in allowed if x.id.endswith(('/end','/to') if end else ('/start','/from'))]
        if date_facts:return date_facts
    exact=[x for x in allowed if norm(field.label) in [norm(a) for a in x.aliases]]
    sheet=[x for x in exact if x.id.startswith('application.answer.')]
    if sheet:return sheet
    if kind in ('gender','race','veteran','disability','hispanic'):
        current=[x for x in allowed if x.source.startswith('applicant/') and not x.record
                 and fact_family(x)==kind and same_qualification(field,x)]
        if current:
            # Reuse an explicitly saved subgroup only when the profile's broad
            # category is absent. A privacy refusal or contradictory identity
            # is never refined, and nationality never supplies the subgroup.
            if (kind=='race' and field.options and all(not x.instructions and
                    not forms.is_disclosure_refusal(x.value) and
                    forms.strict_option(x.value,field.options) is None for x in current)):
                refinement=[x for x in allowed if x.authority=='owner' and not x.record and not x.instructions
                            and x.source.startswith('learned:') and same_qualification(field,x)
                            and norm(field.label) in map(norm,x.aliases)
                            and forms.strict_option(x.value,field.options) is not None
                            and all(norm(p.value) and norm(x.value).startswith(norm(p.value)+' ') for p in current)]
                if refinement:
                    return refinement
            # An old exact-caption learned reply must not hide the current
            # same-purpose profile preference, including an explicit opt-out.
            return current
    if exact:
        if kind in PURPOSE_BOUND:
            # An observed alias is not permission to hide a conflicting global
            # declaration covering exactly the same predicate and parameters.
            return [x for x in allowed if x in exact or (fact_family(x)==kind and same_qualification(field,x))]
        return exact
    if kind=='read_ack':
        # A contact address or acknowledgement of a different statement cannot
        # prove this declaration, including any actions it says were completed.
        return []
    if kind=='location' and party=='applicant' and not entity_scope(field.section):
        city=[x for x in allowed if not x.record and any(
            norm(a)=='current location city' for a in x.aliases)]
        if city:return city
    if kind=='phone' and forms.PHONE_CODE_Q.search(field.label):
        # Reworded dial-code questions need the code component, not the phone
        # number/device/extension or the entire record. Its variants retain
        # the country from that same phone record for shared prefixes like +1.
        codes=[x for x in allowed if not x.record and any(
            forms.PHONE_CODE_Q.search(a) and re.search(r'(?i)\bcode\b',a) for a in x.aliases)]
        profile=[x for x in codes if x.source.startswith('applicant/')]
        return profile or codes
    sheets=[x for x in allowed if x.id=='application.answers' and norm(field.label) in norm(x.value)]
    if sheets:return sheets
    typed=[x for x in allowed if fact_family(x)==kind and same_qualification(field,x)] if kind!='other' else []
    if kind=='on_site':typed=[x for x in typed if not x.record and not any(w in norm(x.aliases[0]) for w in ('remote','hybrid'))]
    if typed or kind!='other':return typed
    noise={'what','your','the','is','are','you','a','an','of','in','to','for','do','have','please','information','additional','details','optional','part','share','provide','application','candidate','candidates','us','about','any','other','this','our','we'}
    words=set(norm(field.label).split())-noise
    ranked=[]
    for fact in allowed:
        if not fact.aliases:continue
        score=max(fuzz.token_set_ratio(norm(field.label),norm(a)) for a in fact.aliases)
        alias_words=set(norm(' '.join(fact.aliases)).split())-noise
        overlap=words & alias_words
        if alias_words and overlap and (len(overlap)>=2 or len(alias_words)==1) and score>=65:ranked.append((score,fact))
    return [x for _,x in sorted(ranked,key=lambda item:-item[0])[:6]]


def route(field,facts):
    kind=field_family(field)
    if (contact_party(field.label+' '+field.section+' '+field.help)=='applicant' and
            (rows:=language_proficiency.records(field,facts,kind)) is not None):
        return Route(field.id,language_proficiency.FAMILY,['owner'],[x.id for x in rows])
    if kind==service_predicates.NAMED_EMPLOYER and service_predicates.targets_current_employer(field.label,facts):
        # The owner's standing this-employer history applies when the caption names only the employer applied to.
        return Route(field.id,service_predicates.CURRENT_TARGET,['owner'],
                     [x.id for x in service_predicates.current_employer_facts(field,facts)])
    found=[x for x in candidates(field,facts) if same_qualification(field,x)]
    # A portal may call a country selector simply 'location'. Its actual
    # catalogue disambiguates the answer type before choosing a source.
    catalogue={norm(o) for o in field.options}
    if kind in ('other','location') and re.search(r'(?i)location|located',field.label) and {'canada','india','japan'}<=catalogue:
        kind='country';found=candidates(replace(field,label='Country where you reside'),facts)
    if kind in ('posting_title','application_date'):
        sources=['jd'] if kind=='posting_title' else ['portal']
    elif kind=='skills':
        sources=['resume','owner_rules','jd']
    elif kind=='relocation_origin':
        sources=['owner','jd']
    elif kind in ('why_company','project','technical_experience','technical_interests','salary'):
        sources=['owner_rules','resume','jd','company']
    elif kind in ('start_date','signature_date'):sources=['owner_rules','clock']
    elif kind=='job_locality':
        sources=['owner_rules','application_address']
    elif kind in PURPOSE_BOUND or kind in ('external_sharing','privacy_consent','future_contact','ai_consent','demographic_consent','ai_policy_ack','sms_consent','arbitration','read_ack','event_history','account_status','clearance_eligibility','clearance_held','sponsorship','work_authorization','residency'):
        # A different owner's answer with the same boolean value is not evidence.
        found=[x for x in found if fact_family(x)==kind or (kind in ('arbitration','read_ack') and x.id.startswith('application.answer.'))]
        sources=['owner']
    else:sources=['owner','learned']
    return Route(field.id,kind,sources,[x.id for x in found])


def resolve_routed(field,facts,route_info=None):
    r=route_info or route(field,facts);bank={x.id:x for x in facts};selected=[bank[i] for i in r.fact_ids]
    if r.family==language_proficiency.FAMILY:return language_proficiency.decide(field,selected)
    owner=[x for x in selected if x.authority=='owner']
    q=_without_boolean_suffix(field.label)
    if r.family=='postal_address':
        addresses=[x for x in selected if x.authority in ('owner','lookup')]
        if len(addresses)==1:return from_fact(field,addresses[0])
        return Decision(None,reason='missing or conflicting complete address')
    if r.family=='salary':
        from .salary import valid_value,amounts
        literals=[x for x in owner if not x.record and not x.instructions]
        if literals:
            if (not all(valid_value(x.value) for x in literals)
                    or len({amounts(x.value) for x in literals})!=1):
                return Decision(None,reason='missing or conflicting salary amount')
            decision=from_fact(field,literals[0])
            from .salary import supported
            return decision if decision.value is not None and supported(decision.value,literals,field) else Decision(
                None,reason='salary amount has incompatible format, currency or period')
        from .salary import instruction_value,supported
        explicit=[(x,v) for x in owner if (v:=instruction_value(x)) is not None]
        if explicit:
            if len(explicit)!=len(owner) or len({v.strip() for _,v in explicit})!=1:
                return Decision(None,reason='conflicting salary instructions')
            decision=from_fact(field,replace(explicit[0][0],value=explicit[0][1],instructions=''))
            if decision.value is not None and supported(decision.value,owner,field):
                return Decision(decision.value,'; '.join(x.source for x in owner),
                                ','.join(x.id for x in owner),'explicit owner amount instruction')
            return Decision(None,reason='salary instruction has incompatible format, currency or period')
        standard='the job description s range if none the median for this role in the job s county'
        rules=[x for x in owner if norm(x.instructions)==standard]
        pay=[x for x in selected if x.id=='jd.job.pay_range' and x.authority=='document']
        if len(rules)==1 and len(pay)==1:
            from .salary import supported
            for value in [*pay[0].variants,pay[0].value]:
                if not valid_value(value):continue
                decision=from_fact(field,replace(pay[0],value=value))
                if decision.value is not None and supported(decision.value,[rules[0],pay[0]],field):
                    return Decision(decision.value,'; '.join(x.source for x in [rules[0],pay[0]]),
                                    ','.join(x.id for x in [rules[0],pay[0]]),'published pay under the explicit owner range rule')
        # A rule can authorize using published/researched pay; it cannot
        # establish a number on its own. The model may request its allowed lookup.
        return Decision(None,reason='salary rule requires published or researched pay evidence')
    if (r.family=='immigration_support' and not owner
            and ('sponsor' in q or _employment_immigration_case(field.label))
            and re.search(r'\bnow\b.*\bor\b.*\bfuture\b',q)
            and not re.search(r'\b(?:not|never|without|no)\b',q)
            and not expanded_immigration_support(field.label)
            and not (_employment_immigration_case(field.label) and re.search(r'\b(?:opt|cpt)\b',q))):
        # A visa need proves SOME employer support is needed in this combined
        # period. A visa No cannot exclude OPT paperwork. Exact support answers
        # above retain precedence; narrower periods require their own evidence.
        timed={}
        for fact in facts:
            name=_without_boolean_suffix(fact.aliases[0]) if fact.aliases else ''
            if (fact.authority!='owner' or fact.record or fact.instructions or entity_scope(fact.section)
                    or not fact.source.startswith('applicant/') or fact_family(fact)!='sponsorship'
                    or not re.search(r'\b(?:will|do|would) you\b',name)
                    or re.search(r'\b(?:not|never|without|no|ever|past|previous|formerly|prior|ago)\b',name)
                    or expanded_immigration_support(name) or norm(fact.value) not in {'yes','no','true','false'}):continue
            period=('now' in name.split(),'future' in name.split())
            if any(period):timed.setdefault(period,[]).append(fact)
        if any(len({norm(f.value) in {'yes','true'} for f in group})>1 for group in timed.values()):
            return Decision(None,reason='conflicting owner declarations')
        periods={p:norm(group[0].value) in {'yes','true'} for p,group in timed.items()}
        if ((periods.get((True,True)) is False and any(v for p,v in periods.items() if p!=(True,True)))
                or (periods.get((True,True)) is True and periods.get((True,False)) is False
                    and periods.get((False,True)) is False)):
            return Decision(None,reason='conflicting owner declarations')
        positive=[f for group in timed.values() for f in group if norm(f.value) in {'yes','true'}]
        if positive:
            return Decision(choice(field,['Yes']),'; '.join(f.source for f in positive),
                            ','.join(f.id for f in positive),'owner sponsorship Yes entails named now-or-future support')
    if r.family=='job_locality':
        from .locality import POLICY_ID,DECLARATION_PREFIX
        policy=any(x.id==POLICY_ID and x.value=='selected_application_address' for x in owner)
        declarations=[x for x in owner if x.id.startswith(DECLARATION_PREFIX)]
        if policy:
            return from_fact(field,declarations[0]) if len(declarations)==1 else Decision(None,reason='explicit matching application locality address required')
        exact=[x for x in owner if norm(field.label) in map(norm,x.aliases)]
        return from_fact(field,exact[0]) if len(exact)==1 else Decision(None,reason='explicit job locality declaration missing')
    if r.family in ('current_title','current_employer'):
        employment=[x for x in selected if x.authority in ('owner','resume')]
        if len(employment)!=1:return Decision(None,reason='explicit current employment evidence missing or ambiguous')
        return from_fact(field,employment[0])
    if r.family in ('posting_title','application_date'):
        return from_fact(field,selected[0]) if len(selected)==1 else Decision(None,reason='explicit portal metadata missing')
    if r.family=='opt_participation' and not owner:
        # A stated current OPT/CPT status proves participation. "No STEM
        # extension" and legal work authorization do not prove its negation.
        q=norm(field.label)
        requested={program for program,pattern in [('opt',r'(?<!stem )\bopt\b'),('cpt',r'\bcpt\b'),('stem',r'\bstem opt\b')]
                   if re.search(pattern,q)}
        union=(len(requested)==1 or re.search(r'\bor\b|/',field.label,re.I)) and not re.search(r'\b(?:not|never)\b',q)
        def participating(fact):
            """Require the stated program to satisfy the question's explicit union."""
            value=norm(fact.value)
            actual='stem' if 'stem opt' in value else 'opt' if re.search(r'\bopt\b',value) else 'cpt' if re.search(r'\bcpt\b',value) else None
            return union and (actual in requested or actual=='stem' and 'opt' in requested and 'initial' not in q)
        statuses=[x for x in facts if x.authority=='owner' and not x.record and not x.instructions
                  and fact_family(x)=='visa_status' and participating(x)
                  and not re.search(r'\b(?:no|not|never|former|previous|eligible|future|planned|pending|awaiting)\b',norm(x.value))]
        if len(statuses)==1:
            fact=statuses[0]
            return Decision(choice(field,['Yes']),fact.source,fact.id,'explicit current OPT/CPT status')
    if r.family=='relocation_origin':
        explicit=[x for x in owner if x.id.startswith('application.answer.')]
        if len(explicit)==1:return from_fact(field,explicit[0])
        origins=[x for x in owner if x.id=='owner.residence.location']
        if len(origins)!=1:return Decision(None,reason='explicit residency evidence missing')
        job=next((x for x in selected if x.id=='jd.job.location'),None)
        def location_key(value):
            """Compare a sourced city/state pair without changing its displayed wording."""
            parts=value.rsplit(',',1)
            if len(parts)!=2:return None
            state=forms.US_STATES.get(norm(parts[1]),norm(parts[1]).upper())
            return norm(parts[0]),state
        origin=origins[0]
        if job and location_key(origin.value)==location_key(job.value) and re.search(r'\bna\b|not applicable',norm(field.label)):
            return Decision('NA',origin.source+'; '+job.source,origin.id+','+job.id,'same recorded residence and job city')
        return from_fact(field,origin)
    if r.family in ('why_company','project','technical_experience','technical_interests'):
        if hiring_message(field):
            return Decision(None, reason='compose a personalized hiring-team message for this job')
        exact=[x for x in owner if not x.record and not x.instructions and norm(field.label) in map(norm,x.aliases)]
        if len(exact)==1:return from_fact(field,exact[0])
        return Decision(None,reason='contextual narrative composition required')
    if r.family=='education_summary':
        from .education import highest_completed_summary
        return highest_completed_summary(field,owner)
    if r.family=='skills':
        projected=[x for x in selected if not x.record and x.id.endswith('/Skills/answer/selected')]
        if len(projected)==1:
            fact=projected[0];values=fact.value.split('; ')
            selectors=('select','combobox','radio','buttons','checkboxes')
            if field.kind in selectors and field.options_state=='complete':
                values=list(dict.fromkeys(hit for value in values if (hit:=forms.strict_option(value,field.options)) is not None))
                if not values:return Decision(None if field.required else '',fact.source,fact.id,'No sourced skills are offered')
            if field.kind in selectors and field.kind!='checkboxes' and not field.multiple:values=values[:1]
            return from_fact(field,replace(fact,value='; '.join(values)))
    if r.family in STUDY_COMPONENTS:
        exact=[x for x in owner if x.id.startswith('application.answer.')]
        context=[x for x in selected if x.id.startswith('form.education.selection:')]
        if context and json.loads(context[0].value).get('pending'):
            return Decision(None,reason='waiting for selected education record')
        component=STUDY_COMPONENTS[r.family]
        values=exact or [x for x in owner if component in x.aliases and not x.record]
        if len(values)!=1:return Decision(None,reason='explicit education evidence missing')
        result=from_fact(field,values[0])
        if result.value is None and r.family=='study_country':
            value,score=forms.match_option(values[0].value,field.options)
            if value is not None and score>=95:result=Decision(value)
        if result.value is None:return result
        bound=values if exact else selected
        return Decision(result.value,'; '.join(x.source for x in bound),','.join(x.id for x in bound),
                        'study component of the selected owner degree')
    if r.family=='education_level' and owner:
        levels=[degree_level(x.value) for x in owner]
        if any(level is None for level in levels):return Decision(None,reason='unknown degree level')
        highest=max(levels);top=[x for x in owner if degree_level(x.value)==highest]
        options=[o for o in field.options if degree_level(o)==highest]
        if len(options)==1:
            return Decision(options[0],'; '.join(x.source for x in top),','.join(x.id for x in top),'highest named owner degree')
    if r.family=='education_completion' and len(owner)==1 and norm(owner[0].value) in {
            'completed a graduate degree','completed an undergraduate degree','graduated','completed'}:
        options=[o for o in field.options if norm(o) in {'graduated','completed'}]
        if len(options)==1:return Decision(options[0],owner[0].source,owner[0].id,'explicit completed education status')
    if r.family=='legal_name':
        full=[x for x in owner if x.id.endswith('/full') and not x.record and not x.instructions]
        if len(full)==1:return from_fact(field,full[0])
    if r.family in PURPOSE_BOUND:
        # A current-job answer sheet takes precedence over reusable sources.
        # Equivalent duplicate facts are fine; conflicting declarations are not.
        scoped=[x for x in owner if x.id.startswith('application.answer.')]
        declared=[from_fact(field,x) for x in (scoped or owner) if not x.record]
        values={norm(x.value) for x in declared if x.value is not None}
        if len(values)==1 and all(x.value is not None for x in declared):return declared[0]
        return Decision(None,reason='explicit owner evidence missing' if not declared else 'conflicting owner declarations')
    if r.family in ('email','phone','preferred_name','legal_name','work_authorization','portfolio_link','pronouns','gender','race','veteran','disability','hispanic'):selected=owner
    if r.family=='external_sharing' and not owner:
        return Decision(choice(field,['No']),'policy:external-sharing-opt-out',reason='No purpose-specific permission; do not opt in to external sharing')
    if r.family in ('government_referral','government_relationship','ethics_ack','clearance_eligibility','arbitration','read_ack','event_history','account_status','privacy_consent','future_contact','sms_consent','ai_consent','demographic_consent','ai_policy_ack') and not owner:
        return Decision(None,reason='explicit owner evidence missing')
    if r.family=='clearance_held' and len(selected)==1 and norm(selected[0].value) in ('none','no','false'):
        return Decision(choice(field,['No']),selected[0].source,selected[0].id)
    if r.family=='residency':
        exact=[x for x in owner if norm(field.label) in [norm(a) for a in x.aliases]]
        if len(exact)==1:return from_fact(field,exact[0])
        if re.search(r'\bever\b|\bpast\b|\blast \d|\bprevious|\bformerly\b|\blegal\b|\bpermanent\b|\btax\b|\bfor \d+ years',norm(field.label)):
            return Decision(None,reason='explicit residency evidence missing')
        from jobagent.tools.forms import US_STATES
        stated=[code for name,code in US_STATES.items() if re.search(r'\b'+re.escape(name)+r'\b',norm(field.label))]
        party=contact_party(field.label+' '+field.section+' '+field.help)
        if party=='applicant':
            state=[x for x in facts if x.id=='owner.residence.state'] or [x for x in facts if x.authority=='owner' and x.id.endswith('/state') and '/Current address/' in x.id and not x.section]
        else:
            state=[x for x in facts if scope_allows(field,x) and contact_party(' '.join(x.aliases)+' '+x.section)==party and any(norm(a)=='state' for a in x.aliases)]
        if len(set(stated))==1 and len(state)==1:
            actual=US_STATES.get(norm(state[0].value),norm(state[0].value))
            if actual not in set(US_STATES.values()):return Decision(None,reason='state evidence unavailable')
            value=actual==stated[0]
            if re.search(r'\bnot (?:a )?resident\b|\bnot reside\b',norm(field.label)):value=not value
            return Decision(choice(field,['Yes' if value else 'No']),state[0].source,state[0].id)
        return Decision(None,reason='explicit residency evidence missing')
    if platforms:=_profile_platforms(field):
        clears=[x for x in owner if _explicit_profile_clear(field,x)]
        if clears:
            if field.required or len(clears)!=len(owner):
                return Decision(None,reason='clear instruction conflicts with a required field or another saved link')
            return Decision('','; '.join(x.source for x in clears),','.join(x.id for x in clears),'explicit owner clear rule')
        # The question explicitly accepts alternative links. Keep its stated
        # order and use a saved literal, never a discovered lookalike profile.
        for platform in platforms:
            matches=[x for x in owner if not x.record and not x.instructions and
                any(_platform_alias(a,platform) or norm(a)==norm(field.label) for a in x.aliases) and _profile_url_key(x.value,platform) is not None]
            if matches and len({_profile_url_key(x.value,platform) for x in matches})==1:
                return Decision(matches[0].value,matches[0].source,matches[0].id)
            if matches:return Decision(None,reason='conflicting saved platform links')
        return Decision(None,reason='saved applicant profile link missing or invalid')
    if r.family=='languages':
        values=[];bound=[]
        for x in facts:
            if x.record and x.aliases and x.aliases[0]=='Languages' and scope_allows(field,x):
                try:value=json.loads(x.value).get('language')
                except (ValueError,AttributeError):continue
                if value:values.append(value);bound.append(x)
        if values:
            from jobagent.tools.forms import strict_option
            picks=[strict_option(v,field.options) for v in values]
            if all(picks):return Decision('; '.join(picks),'; '.join(x.source for x in bound),','.join(x.id for x in bound))
    # Typed personal questions can use an unambiguous same-purpose source even
    # when the portal rewords it. Records still require a checked transformation.
    scalar=[x for x in selected if not x.record]
    if (r.family in {'gender','race','veteran','disability','hispanic'} and len(scalar)>1 and
            all(x.authority=='owner' and not x.instructions and forms.is_disclosure_refusal(x.value) for x in scalar)):
        # Several same-purpose sources may share an explicit privacy preference
        # (e.g. gender and transgender identity). This is not factual inference.
        result=from_fact(field,scalar[0])
        return Decision(result.value,'; '.join(x.source for x in scalar),','.join(x.id for x in scalar),
                        'all same-purpose owner declarations explicitly decline disclosure')
    if len(scalar)==1:
        fact=scalar[0]
        if r.family=='email' and re.fullmatch(r"On portals with an account the form shows the account's email \(the agent's Gmail\): keep that\.",fact.instructions):
            # A resume parser can prefill an unrelated/stale email. Presence
            # alone does not establish account identity or owner approval.
            # Retain only an explicit owner email/variant; otherwise use the
            # saved address rather than relabelling UI data as owner evidence.
            prefill=field.value.strip()
            approved=[fact.value,*fact.variants]
            value=prefill if any(prefill.casefold()==str(v).strip().casefold() for v in approved) else fact.value
            if re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',value):
                return from_fact(field,replace(fact,value=value,instructions=''))
        if r.family=='experience_years' and fact.value.replace('.','',1).isdigit() and re.fullmatch(r"For 'over N years' questions compare with it\.",fact.instructions):
            threshold=re.search(r'\bover (\d+(?:\.\d+)?) years\b',norm(field.label))
            if threshold:
                return Decision(choice(field,['Yes' if float(fact.value)>float(threshold[1]) else 'No']),fact.source,fact.id)
            if re.search(r'how many years|years of .*experience',norm(field.label)):
                fact=replace(fact,instructions='')
        if r.family=='experience_years' and fact.value.replace('.','',1).isdigit() and field.options:
            whole=str(int(float(fact.value)))
            if whole in field.options:return Decision(whole,fact.source,fact.id,'completed whole years')
        if re.search(r'\byear\b',norm(field.label)) and entity_scope(field.section):
            return from_fact(replace(field,format='YYYY'),fact)
        if r.family in ('government_referral','government_relationship','ethics_ack','school','degree','discipline','current_employer','current_title','country','on_site','offer_deadline','portfolio_link','pronouns','languages','gender','race','veteran','disability','hispanic','experience_years','clearance_eligibility','clearance_held','start_date','signature_date','email','phone','preferred_name','legal_name','location','gpa','work_authorization','external_sharing','privacy_consent','future_contact','sms_consent','ai_consent','demographic_consent','ai_policy_ack','arbitration','read_ack','salary'):
            return from_fact(field,fact)
    return None


def evidence_allows(field,fact,route_info):
    if scope_allows(field,fact):return True
    if (fact.target_key is None and not entity_scope(field.section) and fact.authority in ('owner','resume') and
            (entity_scope(fact.section) or ('',))[0]=='employment' and
            route_info.family in ('current_title','current_employer') and fact.id in route_info.fact_ids):
        return True  # selected from explicit current markers or unique sourced end dates
    # Explicitly named global degree questions are the sole cross-row
    # projection here. Their candidates were selected from that degree above.
    return bool(fact.target_key is None and not entity_scope(field.section) and fact.authority=='owner' and
        (entity_scope(fact.section) or ('',))[0]=='education' and route_info.family in {'degree','discipline','education_level'} and
        degree_level(field.label) is not None and fact.id in route_info.fact_ids)


def _quantity_stated(value,bound,unit=''):
    """Preserve an explicit literal or render a single duration in the same unit."""
    literal=lambda v:str(v).strip().casefold()
    units=lambda v:set(re.findall(r'\b(years?|months?|weeks?|days?)\b',norm(v)))
    compatible=lambda v:all(word.rstrip('s')==unit.rstrip('s') for word in units(v))
    if unit and not compatible(value):return False
    values=[v for x in bound for v in [x.value,*x.variants] if not unit or compatible(v)]
    if any(literal(value)==literal(v) for v in values):return True
    pattern=r'\s*([+]?\d+(?:\.\d+)?)\s*(years?|months?)?\s*'
    proposed=re.fullmatch(pattern,str(value),re.I)
    if not proposed or (proposed[2] and experience_unit(proposed[2])!=unit):return False
    n=float(proposed[1])
    for text in values:
        stated=re.fullmatch(pattern,str(text),re.I)
        if not stated or (stated[2] and experience_unit(stated[2])!=unit):continue
        m=float(stated[1])
        if n==m or (unit=='years' and n.is_integer() and n==int(m)):return True
    return False


def _experience_option_stated(field,value,bound):
    """Accept an offered duration only through a local projection or a containing numeric range."""
    if norm(value) not in {norm(o) for o in field.options}:return False
    unit=experience_unit(field.label) or 'years'
    if experience_unit(value) and experience_unit(value)!=unit:return False
    if any(str(value).strip().casefold()==str(v).strip().casefold() for x in bound for v in [x.value,*x.variants]):return True
    if re.search(r"\b(?:no|not|never|without|don['’]?t)\b",str(value),re.I):return False
    if re.fullmatch(r'\s*\d+(?:\.\d+)?\s*(?:years?|months?)?\s*',str(value),re.I):return _quantity_stated(value,bound,unit)
    for fact in bound:
        projected=resolve_routed(field,[fact])
        if projected is not None and projected.value is not None and norm(projected.value)==norm(value) and not re.search(r'\b(?:over|above|more than)\s*\d',str(value),re.I):return True
        for text in [fact.value,*fact.variants]:
            if experience_unit(text) and experience_unit(text)!=unit:continue
            number=re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*(?:years?|months?)?\s*',str(text),re.I)
            if not number:continue
            n=float(number[1])
            strict=re.search(r'\b(?:over|above|more than)\s*(\d+(?:\.\d+)?)',str(value),re.I)
            if strict and n<=float(strict[1]):continue
            if forms.in_range(value,n):return True
    return False


def binding_valid(field,bound,value,route_info):
    if any(x.id not in route_info.fact_ids for x in bound):return False
    if route_info.family==language_proficiency.FAMILY:
        return language_proficiency.supports(field,bound,value,route_info)
    if route_info.family==service_predicates.CURRENT_TARGET:
        return bool(bound) and all(x.authority=='owner' and scope_allows(field,x) for x in bound)
    if route_info.family=='experience_years':
        # A duration needs facts about THIS subject in THIS unit; JD minimums, an overall figure or an unrelated fact do not qualify, and a
        # typed number that no bound fact states is an estimate. Option labels (ranges, thresholds) are checked by the option projection.
        if not bound or not all(same_qualification(field,x) for x in bound):return False
        if field.options:
            if not _experience_option_stated(field,value,bound):return False
        elif not _quantity_stated(value,bound,experience_unit(field.label) or 'years'):return False
    if not all(evidence_allows(field,x,route_info) for x in bound):return False
    if route_info.family=='salary':
        from .salary import supported
        if not supported(value,bound,field):return False
    if route_info.family=='why_company' and field.kind in ('text','textarea') and len(re.findall(r'\b\w+\b',value))<5:
        return False
    # A choice such as "No, I have not ..." is the same predicate answer as a bare No.
    decorated=(field.kind in ('radio','checkbox','checkboxes','select','combobox','buttons') and
               re.match(r'(?i)\s*(?:yes|no)\s*(?:[,.;:(]|[-–—]\s|\s+i\b)',str(value)))
    if (route_info.family=='other' and (norm(value) in ('yes','no','true','false') or decorated) and
            not any(norm(field.label) in map(norm,x.aliases) for x in bound) and
            any(fact_family(x)!='other' for x in bound)):
        return False  # an unclassified predicate cannot borrow a typed neighbour's boolean
    protected=PURPOSE_BOUND | {'external_sharing','clearance_eligibility','clearance_held','arbitration','read_ack','privacy_consent','future_contact','sms_consent','ai_consent','demographic_consent','ai_policy_ack','sponsorship','work_authorization','residency'}
    if route_info.family in protected:
        if not bound or any(fact_family(x)!=route_info.family for x in bound):return False
        if any(x.authority!='owner' for x in bound):return False
    if owner_only(field) and not any(x.authority=='owner' and (x.instructions or fact_family(x)==route_info.family) for x in bound):return False
    if route_info.family=='portfolio_link' and value=='':
        if field.required or not bound or not all(_explicit_profile_clear(field,x) for x in bound):return False
    elif route_info.family in ('email','legal_name','preferred_name','phone','portfolio_link','postal_address'):
        if not any(norm(value)==norm(v) for x in bound for v in [x.value,*x.variants]):return False
    return True


def field_packet(field):
    out=asdict(field)
    if hiring_message(field):
        # A parser's old message is not evidence. Keep the DOM value for actual
        # readback, but do not feed it to the writer as a suggested answer.
        out.pop('value', None)
        out['has_prefilled_message'] = bool(field.value)
        out['writing_policy'] = (
            'Write a personalized message to this hiring team for the current role. '
            'Adapt the supplied current-job cover-letter body when present; otherwise compose from the current JD, '
            'company research and supported applicant/resume experience. Connect specific relevant work to the role '
            'and a concrete reason for this company. Include a concrete supported work example and explain how it relates '
            'to a named duty of this role, rather than only listing technologies. Preserve supplied facts; invent no achievements, figures or relationships. '
            'Use direct first-person prose, without postal headers or template placeholders. '
            'Use two short paragraphs when space permits; obey the field length and word limits. '
            'Compose afresh rather than copying the prefilled message. A generic enthusiasm/mission paragraph or a message '
            'reused for another role is insufficient; avoid stock openings and slogans.')
    # Exact factual matches are resolved locally. When a model is needed, it
    # receives the full available catalogue and its completeness state. A marker
    # asking for a catalogue search without an actual search tool is unusable.
    out['options_total']=len(out['options'])
    out.pop('option_values',None)
    return out


def word_limits(field,facts):
    texts=[field.label+' '+field.help,*[x.instructions for x in facts if x.instructions]]
    for text in texts:
        match=re.search(r'(\d+)\s*[-–]\s*(\d+)\s*words',text,re.I)
        if match:return int(match[1]),int(match[2])
    return None


def personal_facts(ctx):
    address=ctx.get('_personal_address')
    if address is None and not ctx.get('_application_address'):
        from jobagent.tools import applicant
        address=next((entry.get('answer') for _,entry in applicant.entries(ctx.get('_applicant') or {})
                      if entry.get('question')=='Current address'),None)
    result=[]
    if company:=(ctx.get('_jd') or {}).get('company'):
        # Identifies the employer applied to; its own section keeps it from answering any control.
        result.append(Fact(service_predicates.HIRING_COMPANY_ID,['Hiring company'],str(company),'jd/company',
                           'Position Details',authority='document'))
    pay=(ctx.get('_jd') or {}).get('pay_range') or {}
    if isinstance(pay,dict) and pay.get('min') is not None and pay.get('max') is not None:
        value=f"{pay.get('currency') or ''} {pay['min']} - {pay['max']} {pay.get('period') or ''}".strip()
        result.append(Fact('jd.job.pay_range',['Published pay range'],value,'jd/pay_range',authority='document',
                           variants=[pay['raw']] if pay.get('raw') else [],pay_basis=pay.get('basis') or ''))
    if isinstance(address,dict) and address.get('country'):
        result.append(Fact('owner.residence.country',['Country of residence','Current country of residence'],str(address['country']),'personal/address/country'))
    if isinstance(address,dict) and address.get('state'):
        result.append(Fact('owner.residence.state',['Actual residence state','State of residence'],str(address['state']),'personal/address/state'))
        if address.get('city'):
            result.append(Fact('owner.residence.city',['City of residence'],str(address['city']),'personal/address/city'))
            result.append(Fact('owner.residence.location',['Relocation origin'],f"{address['city']}, {address['state']}",'personal/address/city,state'))
    locations=(ctx.get('_jd') or {}).get('locations_resolved') or []
    if title:=(ctx.get('_jd') or {}).get('title'):
        result.append(Fact('jd.job.title',['Position Title'],str(title),'jd/title','Position Details',authority='document'))
    stated={(x.get('city'),x.get('state')) for x in locations if x.get('city') and x.get('state')}
    if len(stated)==1:
        city,state=next(iter(stated))
        result.append(Fact('jd.job.location',['Job location'],f'{city}, {state}','jd/locations_resolved',authority='document'))
    return result


def review_metadata_facts(view):
    """Bind the server's original application date, never learned employment dates.

    Args:
        view: The current form with original date defaults from its own controls.

    Returns:
        Three field-bound facts for a complete valid date, or no date evidence.
    """
    from datetime import datetime
    if view is None:return []
    fields=[f for f in view.fields if field_family(f)=='application_date']
    parts={norm(f.label).rsplit(' ',1)[-1]:f for f in fields}
    if len(fields)!=3 or set(parts)!={'month','day','year'} or len({f.frame for f in fields})!=1:return []
    if any(f.initial_value is None for f in fields):return []
    raw=' '.join(parts[p].initial_value for p in ('month','day','year'))
    for fmt in ('%b %d %Y','%B %d %Y','%m %d %Y'):
        try:datetime.strptime(raw,fmt);break
        except ValueError:continue
    else:return []
    return [Fact('portal.application_date.'+part,[f.label],f.initial_value,'portal/application-date/default',
                 f.section,authority='portal',target_key=key(f)) for part,f in parts.items()]


def unlisted_school(field,view,facts):
    target='school' if re.search(r'(?i)did not see.*(?:university|school)|school (?:is )?not listed',field.label) else (
        'discipline' if re.search(r'(?i)(?:field of study|major) is not listed',field.label) else None)
    if target is None:return None
    names=[];ids=[]
    for control in view.fields:
        if family(control.label)!=target or control.kind not in ('select','combobox') or not entity_scope(control.section):continue
        if entity_scope(field.section) and entity_scope(control.section)!=entity_scope(field.section):continue
        if not re.match(r'(?i)^other\b',control.value):continue
        selected=[x for x in facts if x.section==control.section and not x.record and fact_family(x)==target]
        if len(selected)==1:names.append(selected[0].value);ids.append(selected[0].id)
    return Decision('; '.join(dict.fromkeys(names)),'form:unlisted-school',','.join(ids),'Unlisted-school condition evaluated against selected education controls')


def answer_sheet_facts(sheet):
    if not sheet or sheet.strip()=='(none)':return []
    out=[Fact('application.answers',[],sheet,'applicant/application/answers.md',record=True)]
    for index,line in enumerate(sheet.splitlines()):
        cells=[x.strip() for x in line.strip().strip('|').split('|')]
        if len(cells)>=3 and cells[0].isdigit():
            value=cells[2]
            if value.lower().startswith(('yes;','no;')):value=value.split(';',1)[0]
            out.append(Fact(f'application.answer.{index}',[cells[1]],value,'applicant/application/answers.md'))
    return out
