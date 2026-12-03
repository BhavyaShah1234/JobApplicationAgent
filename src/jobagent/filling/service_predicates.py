"""Predicates whose actor, named employer or cost qualifier a neighbouring answer cannot supply.

A relative's government job is not the applicant's, history with this employer says nothing about another named one,
and willingness to relocate is not willingness to pay for the move.
"""
import re

from .facts import norm, scope_allows

FAMILY_GOVERNMENT = 'family_government_employment'
NAMED_EMPLOYER = 'named_employer_history'
CURRENT_TARGET = 'target_employer_history'
OWN_EXPENSE = 'relocation_own_expense'
# Answerable only from an owner declaration saved for exactly this question.
EXACT_ONLY = frozenset({FAMILY_GOVERNMENT, NAMED_EMPLOYER, OWN_EXPENSE})
HIRING_COMPANY_ID = 'jd.job.company'

_MOVE = r'\brelocat\w*|\bmove\b|\bmoving\b'
_UNFUNDED = (
    r'\bown (?:expenses?|costs?)\b|\bat your (?:expense|cost)\b|\byour own (?:relocation|move|moving)\b|'
    r'\brelocat\w* on your own\b|\bself (?:fund|financ|pa[iy])\w*|'
    r'\b(?:without|no) (?:\w+ ){0,3}?(?:assistance|reimbursement|package|stipend|allowance|financial support|relocation support)\b|'
    r'\b(?:assistance|reimbursement|package|support|benefits?) (?:is |are |will )?not (?:be )?(?:provided|offered|available)\b|'
    r'\b(?:you|yourself) (?:(?:are|be|would|will|can|willing|able|prepared|need|have|to) ){0,4}(?:pay|cover|bear|fund)\w*'
)

_RELATIVE = (r'\b(?:immediate family|family members?|members? of (?:your )?(?:immediate )?family|married to|'
             r'(?:a|any|any of your) relatives?|your (?:\w+ )?(?:family|relatives?|spouse|child|children|partner|parents?|siblings?))\b')
_EMPLOYMENT = r'\b(?:employee|employed|employment|works?|working|worked|serves?|served|serving)\b'
_GOVERNMENT = r'\b(?:government\w*|federal)\b'

# Verbs that take an employer. "Worked with" is left out: it usually names a technology.
_EMPLOYER_VERB = (r'(?i:\b(?:employed\s+(?:by|at|with)|work(?:ed|ing)\s+(?:for|at)|did\s+you\s+(?:ever\s+)?work\s+(?:for|at)|'
                  r'employee\s+(?:of|at))(?:\s*(?:/|\bor\b)\s*(?:by|at|for|with)\b)?\s+(?:the\s+)?)')
# Willingness, availability and eligibility to work somewhere are not employment history.
_NOT_HISTORY = r'\b(?:willing|open to|able to|comfortable|interested|available|consider\w*|authori[sz]ed|eligible|legally)\b'
_NAME = r"[A-Z0-9][\w&.'’-]*(?:\s+(?:&\s+)?[A-Z][\w&.'’-]*){0,4}"
_NOT_A_NAME = {'this', 'that', 'these', 'our', 'the', 'a', 'an', 'any', 'us', 'your', 'my', 'company', 'organization',
               'organisation', 'employer', 'firm', 'business', 'least', 'home', 'one', 'all', 'either'}
_PUBLIC_BODY = r'\b(?:government\w*|federal|military|agency|department)\b'
_LEGAL_SUFFIX = {'inc', 'incorporated', 'llc', 'llp', 'ltd', 'limited', 'corp', 'corporation', 'co', 'company', 'plc', 'gmbh'}

_THIS_EMPLOYER = (r'\b(?:this (?:company|employer|organization)|(?:the|our) (?:company|employer)|company before|'
                  r'(?:worked (?:for|at)|employed by) company|(?:work|worked) for us|previous worker|worked here)\b')
_HISTORY = (r'\b(?:worked|been employed|been an? employee|employment history|provided (?:any )?services|'
            r'performed (?:any )?services|contractor|contingent)\b|'
            r'\b(?:previous|prior|former) (?:workers?|employ\w*|contractors?)\b')
_NOT_HISTORY_EVIDENCE = (r'\b(?:sponsor\w*|visa|immigration|authori[sz]\w*|eligib\w*|consent\w*|acknowledg\w*|'
                         r'agree\w*|polic(?:y|ies)|privacy|government\w*|federal)\b|\bright to work\b')
_ANOTHER_PERSON = r'\b(?:relatives?|family|spouse|partner|related|friend|referr\w*|refer)\b'


def _identity(name):
    words = norm(name).split()
    while words and words[-1] in _LEGAL_SUFFIX:
        words.pop()
    if words[:1] == ['the']:
        words = words[1:]
    return ''.join(words)


def named_employers(text):
    """The proper-noun employers a question about the applicant's own work history names, with their original casing."""
    text = re.sub(r'<[^<>]*>', ' ', str(text))
    question = norm(text)
    if not re.search(r'\b(?:are|were|have|had|did) you\b', question):
        return []
    if re.search(_NOT_HISTORY, question) or re.search(
            r'\bhow (?:many|long)\b|\b(?:relatives?|family|spouse|partner|friend|anyone|someone|referr\w*)\b', question):
        return []
    found = []
    for match in re.finditer(_EMPLOYER_VERB + rf'({_NAME})(?:\s*(?:,|/|\bor\b|\band\b)\s*(?:(?:by|at|for)\s+)?({_NAME}))?', text):
        for name in match.groups():
            if not name:
                continue
            name = re.sub(r"['’]s$", '', name.rstrip(".'’-"))
            words = norm(name).split()
            if not words or words[0] in _NOT_A_NAME or re.search(_PUBLIC_BODY, norm(name)):
                continue
            if _identity(name) and name not in found:
                found.append(name)
        tail = re.match(r"\s*(?:,|/|or\b|and\b)\s*(?:(?:by|at|for)\s+)?([a-z][\w&.'’-]*)", text[match.end():])
        if tail and norm(tail[1]) not in _NOT_A_NAME:
            found.append(tail[1])
    # Lower-case brands after an explicit employment verb still name an employer.
    if not found:
        for match in re.finditer(r"(?i:\bemployed\s+(?:by|at|with)\s+(?:the\s+)?)" + r"([a-z][\w&.'’-]*)", text):
            if norm(match[1]) not in _NOT_A_NAME and not re.search(_PUBLIC_BODY, norm(match[1])):
                found.append(match[1])
    return found


def classify(text):
    """The boundary a caption falls under, or None when this module does not own it."""
    question = norm(text)
    if re.search(_MOVE, question) and re.search(_UNFUNDED, question):
        return OWN_EXPENSE
    if (re.search(_RELATIVE, question) and not re.search(r'\breferr\w*|\bare you related\b', question) and
            not re.search(r'\bdo you have\b.*\b(?:relatives|family members)\b.*\bgovernment', question) and
            (re.search(_EMPLOYMENT + r'.{0,160}?' + _GOVERNMENT, question) or
             re.search(_GOVERNMENT + r'(?: \w+){0,3}? (?:employee|employment|worker)\b', question))):
        return FAMILY_GOVERNMENT
    if named_employers(text):
        return NAMED_EMPLOYER
    return None


def targets_current_employer(text, facts):
    """Whether every employer the caption names is the one this application is for."""
    targets = {_identity(fact.value) for fact in facts if fact.id == HIRING_COMPANY_ID and fact.authority == 'document'}
    names = named_employers(text)
    return bool(names) and len(targets) == 1 and all(_identity(name) in targets for name in names)


def current_employer_facts(field, facts):
    """Owner evidence about the applicant's history with the employer being applied to.

    Args:
        field: The owned control, already known to name only the current employer.
        facts: All compiled facts.

    Returns:
        This application's exact answers when present; otherwise exact owner answers and the owner's standing
        this-company history entries, including ones that name this same employer.
    """
    label = norm(field.label)
    targets = {_identity(name) for name in named_employers(field.label)}
    allowed = [fact for fact in facts if fact.authority == 'owner' and not fact.record and scope_allows(field, fact)]
    sheet = [fact for fact in allowed if fact.id.startswith('application.answer.') and label in map(norm, fact.aliases)]
    if sheet:
        return sheet

    def standing(alias):
        """Whether a saved wording records the applicant's own history with the employer this field asks about.

        Args:
            alias: One wording of an owner fact.

        Returns:
            True for a history wording about no other person that either names only employers the field names, or
            has no employer name detected and refers to this company.
        """
        text = norm(alias)
        if not re.search(_HISTORY, text) or re.search(_ANOTHER_PERSON, text):
            return False
        names = named_employers(alias)
        if names:
            return all(_identity(name) in targets for name in names)
        return bool(re.search(_THIS_EMPLOYER, text))

    exact = [fact for fact in allowed if label in map(norm, fact.aliases)]
    # A permissive observed alias must not turn the source's actual sponsorship
    # or policy declaration into employment-history evidence.
    return exact + [fact for fact in allowed if fact not in exact and fact.aliases and
                    not re.search(_NOT_HISTORY_EVIDENCE, norm(fact.aliases[0])) and
                    any(map(standing, fact.aliases))]
