"""Mixed-tense resume bullets, reported as findings only.

The observed defect is a generated bullet that opens with a base-form verb and coordinates one clearly past-tense verb:
"Benchmark foundation models using PyTorch and built segmentation pipelines". This module recognises that shape and a short
list of near relatives, nothing wider: it is not a grammar checker. Nothing is rewritten; callers add the finding to the ordinary
repair loop.

Supported shapes (everything else is left alone):
- opener: the first word is a base-form resume verb (listed below);
- evidence: exactly ONE verb from a tiny closed list of unambiguous past-tense verbs (built, wrote, ran, drove, shipped, launched, delivered) appears after the opener, directly after "and", "then" or "while";
- not a passive coordination ("were reviewed and approved").
A bullet with several past-tense verbs is ambiguous and skipped (for example "Benchmark suites and improved diagnostics accelerated ...").
A role that has ended also flags an unambiguous base-form opener on its own; a current role may use the present tense throughout.
"""
import re

# Opener verbs that are clearly verbs in base form. Words that are also common nouns are only used with a coordinated past verb.
_UNAMBIGUOUS = frozenset("""build develop deploy implement optimize optimise create migrate integrate automate analyze analyse write train
package synchronize synchronise debug resolve refactor configure architect orchestrate containerize containerise provision streamline
accelerate deliver ship launch maintain improve reduce increase coordinate collaborate establish evaluate validate modernize modernise
redesign rewrite""".split())
_AMBIGUOUS = frozenset("design test report support benchmark lead plan review release document process study monitor manage engineer extend".split())
_BASE = _UNAMBIGUOUS | _AMBIGUOUS
# Past-tense verbs accepted as evidence: only forms that are not ordinary adjectives or participles of nouns ("managed clusters",
# "improved diagnostics", "distributed systems", "embedded software" are therefore never evidence). Deliberately tiny: the observed defect
# is "... and built ...".
_PAST = frozenset("built wrote ran drove shipped launched delivered".split())
_COORDINATED = re.compile(r"\b(?:and|then|while)\s+(?:also\s+)?([a-z][a-z-]*)\b")
_AFTER_AUX = re.compile(r"\b(?:was|were|is|are|been|be|being)\s+(?:also\s+)?([a-z-]+)\b")
_PASSIVE_PAIR = re.compile(r"\b(?:was|were|is|are|been|be)\s+[a-z-]+\s+and\s+([a-z-]+)\b")
_CURRENT = re.compile(r"(?i)\b(?:present|current|now)\b")


def contradictions(text: str, dates: str = "") -> list[str]:
    """Findings for one generated bullet's verb tense.

    Args:
        text: The bullet as plain text.
        dates: The owner's locked date range of its role; "Present" or "Current" marks a role that is still held.

    Returns:
        Zero or one finding. Mixed tense is reported when the bullet opens with a base-form verb and exactly one closed-list past
        verb follows a coordinating word (not as a passive coordination). An unambiguous base-form opener alone is reported for
        a role that has ended. Consistent present tense in a current role and all-past bullets are never reported.
    """
    words = re.findall(r"[A-Za-z][A-Za-z-]*", text or "")
    if not words or words[0].lower() not in _BASE:
        return []
    first = words[0].lower()
    lowered = (text or "").lower()
    rest = [w.lower() for w in words[1:]]
    participles = {m[1] for m in _AFTER_AUX.finditer(lowered)}      # "were trained": a passive participle is not a finite past verb
    past_words = [w for w in rest if w in _PAST and w not in participles]
    passive_partners = {m[1] for m in _PASSIVE_PAIR.finditer(lowered)}
    coordinated = [m[1] for m in _COORDINATED.finditer(lowered) if m[1] in _PAST and m[1] not in passive_partners]
    if len(past_words) == 1 and coordinated:
        return [f'mixes tenses: it opens with the base-form verb "{words[0]}" but later says "{coordinated[0]}"; '
                "write every verb in the same tense (past for an ended role) and keep the claim unchanged"]
    if first in _UNAMBIGUOUS and dates and not _CURRENT.search(dates) and not past_words:
        return [f'opens with the base-form verb "{words[0]}" for a role that has ended; use past tense and keep the claim unchanged']
    return []
