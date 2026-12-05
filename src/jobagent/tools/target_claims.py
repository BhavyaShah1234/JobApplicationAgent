"""One narrow check on text that states the candidate's own work.

A team, group or organisation that the posting introduces as the employer's own (and the initials the posting itself
uses for it) is not something the candidate has worked on or in, unless the candidate's own source for that text says
so. Nothing is rewritten: callers report findings to the ordinary repair loop and final validation. Vendor tools and
products, generic duties and tagged estimates are outside it. How well a statement hangs together is a matter for the
drafting and review policy, not for this module.
"""
import re

_ORG = r"(?:[Tt]eam|[Gg]roup|[Oo]rgani[sz]ation)"
_NAME = r"[A-Z][A-Za-z0-9]*(?:\s+(?:(?:and|of|&)\s+)?[A-Z][A-Za-z0-9]*){1,5}"
_NAMED_TEAM = re.compile(rf"\b(?:The|the|Our|our)\s+({_NAME})\s+{_ORG}\b")
_ABBREVIATED = re.compile(rf"\b({_NAME})\s*\(([A-Z]{{3,6}})\)(\s+{_ORG}\b)?")
# initials that name a discipline or technology wherever they appear, whatever a posting's team happens to be called
_COMMON = frozenset("API SDK SRE MLP NLP HPC IOT SWE SDE GPU CPU DBA SEO CRM ERP AWS GCP SQL ETL LLM CAD PCB RTL FPGA DSP OOP "
                    "ASR QAE UXR".split())

# what an organisation owns: initials followed by one of these speak of that organisation's work, not of a technology
_OWNED = r"(?:teams?|groups?|organi[sz]ation|pipelines?|ecosystem|infrastructure|tooling|platform|suite|checkers|codebase|stack)"
_OWN_WORK = re.compile(
    r"\bI\s+(?:(?:have|had|also|currently|now|previously|recently)\s+)*(?:own|owned|led|lead|built|build|maintain|maintained|manage|"
    r"managed|run|ran|develop|developed|design|designed|deploy|deployed|drove|drive|work|worked|am|was|served|support|supported)\b"
    r"(?!\s+(?:eager|excited|keen|interested|writing|applying|confident|drawn|looking|enthusiastic|thrilled))"
    r"|\b[Mm]y\s+(?:current\s+)?(?:work|role|team)\b")


def _posting_text(jd) -> str:
    parts = [getattr(jd, 'role_summary', None), getattr(jd, 'company_description', None)]
    for field in ('responsibilities', 'basic_qualifications', 'preferred_qualifications'):
        parts += getattr(jd, field, None) or []
    return '\n'.join(str(part) for part in parts if part)


def _organisations(jd) -> tuple[set[str], dict[str, set[str]]]:
    """`(<Name> team phrases, {initials the posting uses: the team phrases they stand for})`."""
    text = _posting_text(jd)
    found: set[str] = set()
    initials: dict[str, set[str]] = {}
    for match in _NAMED_TEAM.finditer(text):
        name = ' '.join(match[1].split())
        found.add(f'{name} team')
        short = ''.join(word[0] for word in name.split() if word[0].isupper())
        if re.search(rf'(?<![\w-]){short}(?!\w)', text):                      # only when the posting itself uses them
            initials.setdefault(short, set()).add(f'{name} team')
    for match in _ABBREVIATED.finditer(text):
        words = match[1].split()
        # the name is the shortest tail of the capitalised run that the initials spell ("Part of Data Center Group (DCG)")
        name = next((' '.join(words[start:]) for start in range(len(words) - 1, -1, -1)
                     if ''.join(word[0] for word in words[start:] if word[0].isupper()) == match[2]), '')
        if name and (match[3] or re.search(rf'{_ORG}$', name)):
            full = name if re.search(rf'{_ORG}$', name) else f'{name} team'
            found.add(full)
            initials.setdefault(match[2], set()).add(full)
    return found, {short: teams for short, teams in initials.items() if len(short) >= 3 and short not in _COMMON}


def identities(jd) -> set[str]:
    """The employer's own organisational names in this posting: `<Name> team` phrases and the initials the posting uses.
    The posting's skill list does not excuse them: it is read from the same posting and is not the candidate's evidence."""
    teams, initials = _organisations(jd)
    return teams | set(initials)


def _named(name: str, text: str) -> bool:
    """Case-sensitive: the lower-case words of a generic team name are ordinary English."""
    if name.endswith(' team'):
        return re.search(rf'(?<![\w-]){re.escape(name[:-5])}\s+{_ORG}\b', text) is not None
    return re.search(rf'(?<![\w-]){re.escape(name)}(?!\w)', text) is not None


def _owning(name: str, text: str) -> bool:
    """The initials are used for the organisation or what it owns: `SSE pipelines`, `the SSE team`, `SSE's tooling`."""
    return re.search(rf"(?<![\w-]){re.escape(name)}(?:'s)?\s+(?:[a-z-]+\s+)?{_OWNED}\b", text) is not None


def _expanded(initials: str, text: str) -> bool:
    """`text` spells the initials out as something, such as Server-Sent Events for SSE."""
    words = r'[\s-]+'.join(rf'{letter}[A-Za-z]+' for letter in initials)
    return re.search(rf'(?<![\w-])(?i:{words})(?!\w)', text) is not None


def _unclaimed(name: str, text: str, source: str) -> bool:
    if not _named(name, text):
        return False
    if name.endswith(' team') or not name.isupper():
        return not _named(name, source)
    if _owning(name, text):
        # the organisation's work needs the source to speak of it that way; the same letters meaning a technology do not
        return not _owning(name, source)
    return not (_named(name, source) or _expanded(name, source))


def unsupported(text: str, jd, source: str) -> list[str]:
    """Names of the employer's own organisation that `text` uses and the candidate's `source` for it does not support."""
    teams, initials = _organisations(jd)
    # a source that names the whole team also supports the initials that stand for it
    supported = {short for short, full in initials.items() if any(_named(team, source) for team in full)}
    return sorted(name for name in teams | set(initials) if name not in supported and _unclaimed(name, text, source))


def letter_issues(paragraph: str, jd, owner_source: str) -> list[str]:
    """Findings for one cover-letter paragraph; only sentences stating the candidate's own work are judged. A mention
    spoken of as the reader's (`your SSE team`) is the target's: that mention alone is set aside, never the sentence."""
    found = []
    company = re.escape(getattr(jd, 'company', None) or '')
    theirs = r'\b(?:[Yy]our|[Tt]heir' + (rf'|{company}\'s' if company else '') + r')\s+'
    names = sorted((name[:-5] if name.endswith(' team') else name for name in identities(jd)), key=len, reverse=True)
    for sentence in re.split(r'(?<=[.!?])\s+', paragraph):
        if not _OWN_WORK.search(sentence):
            continue
        rest = re.sub(theirs + '(?:' + '|'.join(map(re.escape, names)) + r')(?!\w)', 'the reader', sentence) if names else sentence
        found += [f'claims the target employer\'s own "{name}" as the candidate\'s work, which the owner\'s resume never '
                  'does; describe the transferable work without that name' for name in unsupported(rest, jd, owner_source)]
    return found
