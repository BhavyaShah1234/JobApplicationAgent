"""Spoken-language proficiency questions, answered only from the owner's saved Languages rows.

A language's NAME says nothing about how well it is read, written or spoken, and neither does nationality, a degree or
``native: false``. An answer therefore binds the whole row (language identity and its levels), or the question is asked.
"""
import json
import re

from .facts import Decision, choice, declaration_notes_only, entity_scope, norm, scope_allows

FAMILY = 'language_proficiency'
_KINDS = {'text', 'textarea', 'select', 'combobox', 'radio', 'buttons'}
_CORE = ('reading', 'writing', 'speaking')
_OVERALL_KEYS = ('overall', 'proficiency', 'level')
_MODALITIES = {
    'reading': r'\bread(?:ing)?\b',
    'writing': r'\bwrit(?:e|ing|ten)\b',
    'speaking': r'\bspeak(?:ing)?\b|\bspoken\b|\boral\b|\bverbal\b',
    'listening': r'\blisten(?:ing)?\b|\bcomprehension\b',
}
# Programming languages, durations, tests and credentials are different questions.
_ANOTHER_SUBJECT = (r'\b(?:programming|coding|scripting|markup|query|modell?ing) languages?\b|\b(?:years?|months?)\b|'
                    r'\b(?:test|exam|score|certificat\w*|certified|degree|major|processing)\b')
_EXPLICIT = (r'\blanguages? (?:skills? )?(?:proficiency|fluency|level)\b|'
             r'\b(?:proficiency|fluency) (?:level )?(?:in|of) (?:(?:a|the|this|each|your|any) )?(?:\w+ )?languages?\b')
_STRONG_CUE = r'\bproficien\w*|\bfluen(?:t|tly|cy)\b|\bhow well\b|\bcommand of\b'
# Words that can qualify "proficiency" without naming a language.
_GENERIC = {'a', 'an', 'and', 'or', 'of', 'the', 'this', 'your', 'my', 'please', 'rate', 'language', 'languages',
            'proficiency', 'level', 'overall', 'spoken', 'written', 'reading', 'writing', 'speaking', 'listening',
            'verbal', 'oral', 'business', 'professional', 'working', 'conversational', 'current', 'self', 'assessed',
            'required', 'minimum'}


def _row(fact):
    """The saved Languages row held by a record fact, or None for any other fact."""
    if not (fact.record and fact.aliases and fact.aliases[0] == 'Languages' and fact.authority == 'owner'):
        return None
    try:
        row = json.loads(fact.value)
    except ValueError:
        return None
    return row if isinstance(row, dict) and isinstance(row.get('language'), str) and norm(row['language']) else None


def _weak_cue(question, name):
    """"Level" and "rate" count only when they are attached to the named language or one of its skills."""
    name = re.escape(name)
    return re.search(rf'\blevel (?:of|in) (?:your )?(?:(?:spoken|written) )?{name}\b|'
                     rf'\b{name} (?:language )?(?:skills? )?(?:level|rating)\b|'
                     rf'\b(?:rate|rating of) (?:your )?(?:(?:spoken|written) )?{name}\b|'
                     rf'\b{name}\b.*\b(?:language|reading|writing|speaking) level\b', question)


def _saved_reply(field, facts):
    """An answer saved for exactly this question keeps its precedence over a projection from the profile rows."""
    question = norm(field.label)
    for fact in facts:
        if not scope_allows(field, fact):
            continue
        # Only a parsed exact owner answer overrides the language record. A
        # mention in a whole answer sheet or a document is not such an answer.
        if (fact.authority == 'owner' and not fact.record and
                '/Languages/answer' not in fact.id and question in map(norm, fact.aliases)):
            return True
    return False


def records(field, facts, family):
    """The rows that may answer this proficiency question.

    Args:
        field: The owned control.
        facts: All compiled facts.
        family: The control's family before this classification; only otherwise unclassified or language captions qualify.

    Returns:
        None when this is not a spoken-language proficiency question. Otherwise the saved rows of every profile language
        the question names, which is empty when it names none of them.
    """
    if family not in ('other', 'languages') or field.kind not in _KINDS or entity_scope(field.section):
        return None
    question = norm(field.label)
    if re.search(_ANOTHER_SUBJECT, question) or re.search(
            r'\b(?:their|his|her|spouse|relative|references?|referrer)\b', question + ' ' + norm(field.section)):
        return None
    named = [fact for fact in facts if (row := _row(fact)) and scope_allows(field, fact)
             and re.search(rf'\b{re.escape(norm(row["language"]))}\b', question)]
    names = {norm(_row(fact)['language']) for fact in named}
    cued = names and (re.search(_STRONG_CUE, question) or any(_weak_cue(question, name) for name in names))
    if not (cued or re.search(_EXPLICIT, question)) or _saved_reply(field, facts):
        return None
    return named


def _unsaved_language(label, names):
    """Whether the caption also names a proficiency subject absent from the bound language rows."""
    words = re.findall(r'\b([A-Z]\w+)(?:\s+[Ll]anguage)?\s+(?=[Pp]roficiency\b|[Ff]luency\b)', label, re.I)
    for found in re.findall(r'\b(?i:proficiency|proficient|fluency|fluent|level)\s+(?:(?i:level)\s+)?(?i:in|of|with)\s+'
                            r'(?:(?i:the|your|spoken|written)\s+)*([A-Z]\w+)(?:\s*(?:,|/|&|\band\b|\bor\b)\s*([A-Z]\w+))?',
                            label, re.I):
        words.extend(word for word in found if word)
    known = _GENERIC | {part for name in names for part in name.split()}
    return any(norm(word) not in known for word in words)


def _stated_levels(row, requested):
    """The saved strings that must agree for this row: the requested skills, or an overall level."""
    if requested:
        return [row.get(skill) for skill in requested]
    overall = [row[name] for name in _OVERALL_KEYS if name in row]
    if overall:
        return overall + [row[skill] for skill in (*_CORE, 'listening') if row.get(skill)]
    return [row.get(skill) for skill in _CORE] + ([row['listening']] if row.get('listening') else [])


def decide(field, bound):
    """Render the one level that every bound row states for what the question asks, or ask.

    Args:
        field: The owned control and its offered options.
        bound: The saved row facts selected for this question.

    Returns:
        A decision citing those rows; its value is None when a row or level is missing, the rows or skills disagree,
        or the saved level is not an offered choice. No ranking or equivalence between level names is assumed.
    """
    rows = [_row(fact) for fact in bound]
    if not rows or not all(rows):
        return Decision(None, reason='no saved language row for the named language')
    source, ident = '; '.join(fact.source for fact in bound), ','.join(fact.id for fact in bound)

    def ask(reason):
        """A decision without a value that still cites the bound rows.

        Args:
            reason: Why no level can be rendered.

        Returns:
            The unanswered decision.
        """
        return Decision(None, source, ident, reason)

    question = norm(field.label)
    names = {norm(row['language']) for row in rows}
    if re.search(r'\b(?:other than|besides|except|apart from|in addition to|not)\b', question):
        return ask('question excludes or negates a language')
    if _unsaved_language(field.label, names):
        return ask('question also names a language without a saved row')
    if any(fact.instructions and not declaration_notes_only(fact.instructions) for fact in bound):
        return ask('conditional source rule requires validation')
    requested = [skill for skill, pattern in _MODALITIES.items() if re.search(pattern, question)]
    stated = [value for row in rows for value in _stated_levels(row, requested)]
    if not all(isinstance(value, str) and value.strip() for value in stated):
        return ask('saved proficiency level is missing')
    if len({norm(value) for value in stated}) != 1:
        return ask('saved proficiency levels differ')
    level = stated[0].strip()
    value = choice(field, [level])
    if value is None:
        # The same level name followed by its own description, such as "Fluent (C1)".
        described = [option for option in field.options
                     if re.match(rf'(?i)\s*{re.escape(level)}\s*(?:\(|:|\s[-–—]\s)', option)
                     and not re.search(r'(?i)\bnot\b|\bnon\b', option)]
        value = described[0] if len(described) == 1 else None
    return Decision(value, source, ident, 'saved language proficiency' if value is not None else
                    'saved language level is not offered')


def supports(field, bound, value, route_info):
    """Accept a proposed answer only when it cites every routed row and states what those rows render to."""
    if {fact.id for fact in bound} != set(route_info.fact_ids):
        return False
    decision = decide(field, bound)
    return decision.value is not None and str(value).strip().casefold() == decision.value.strip().casefold()
