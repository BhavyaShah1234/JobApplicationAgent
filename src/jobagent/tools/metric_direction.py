"""Obvious engineering metric-direction contradictions in generated achievement text.

A drafted bullet such as "Built scalable systems, increasing API response time by 28%" reports a regression as a benefit. This module flags only the
clear case: a change verb governing, inside ONE clause, a common engineering metric whose good direction is unambiguous (lower latency, response time,
error rate, downtime, cost; higher throughput, uptime, availability, accuracy). It is deliberately small and high precision. Ambiguous quantities
(CPU utilization, cache size, resource allocation, headcount) have no direction here, and nothing is ever rewritten. Explicit trade-offs,
fault-injection/testing and honest regression observations are allowed, and so are negated or prevented changes ("without increasing latency").
Not covered: numeric from/to inversions, synonyms outside the table, and any metric not listed.

Also a hard arithmetic check: a CLAIMED percentage reduction of an engineering duration (computation/run/execution/processing/response/load/
build time, latency, runtime, duration, downtime) above 100% is impossible, since a nonnegative duration cannot fall by more than all of it
("reducing computation time by 300%"). "300% faster" or a 300% throughput gain is a legitimate unbounded speed-up and is not matched. Neither an
estimate flag nor the same digits in a source waives it. Scope: English wordings "<reduce-verb> [the] <duration> by N%", "<duration> was reduced by
N%", "N% reduction in <duration>" and "N% <duration> reduction"; not every phrasing.
"""
import re

# metric name -> (regex of its wordings, which direction is better)
METRICS: dict[str, tuple[str, str]] = {
    "latency": (r"(?:p\d{2,3}\s+|tail\s+)?latenc(?:y|ies)", "down"),
    "response time": (r"response[\s-]times?", "down"),
    "load time": (r"(?:page|load|startup|cold[\s-]start)[\s-](?:load[\s-])?times?", "down"),
    "error rate": (r"(?:error|failure|defect|crash|bug)[\s-]rates?", "down"),
    "downtime": (r"downtime", "down"),
    "recovery time": (r"mttr|mean[\s-]time[\s-]to[\s-](?:recover(?:y)?|resolv(?:e|ution)|repair|restor(?:e|ation))", "down"),
    "cycle time": (r"(?:cycle|build|deploy(?:ment)?|processing|query|inference|turnaround|lead)[\s-]times?", "down"),
    "cost": (r"(?:(?:cloud|infrastructure|operating|operational|compute|hosting)\s+)?costs?(?![-\w])"
             r"(?!\s+(?:savings?|reductions?|efficien\w*|optimi\w*|avoidance))", "down"),
    "throughput": (r"throughput", "up"),
    "uptime": (r"uptime|availability", "up"),
    "reliability": (r"reliability", "up"),
    "accuracy": (r"accuracy", "up"),
    "success rate": (r"(?:success|conversion|cache[\s-]hit|hit)[\s-]rates?", "up"),
    "coverage": (r"(?:test|code)\s+coverage", "up"),
    "yield": (r"(?:first[\s-]pass\s+)?yield|oee", "up"),
    "request rate": (r"(?:requests|queries|transactions)\s+per\s+second|qps|tps", "up"),
}
_UP = (r"increas(?:e|es|ed|ing)|rais(?:e|es|ed|ing)|boost(?:s|ed|ing)?|grow(?:s|n|th|ing)?|grew|rose|rise|rising|climb(?:s|ed|ing)?|"
       r"spik(?:e|es|ed|ing)|jump(?:s|ed|ing)?|surg(?:e|es|ed|ing)|inflat(?:e|es|ed|ing)|elevat(?:e|es|ed|ing)|escalat(?:e|es|ed|ing)")
_DOWN = (r"reduc(?:e|es|ed|ing|tion|tions)|cut|cuts|cutting|lower(?:s|ed|ing)?|decreas(?:e|es|ed|ing)|declin(?:e|es|ed|ing)|"
         r"drop(?:s|ped|ping)?|slash(?:es|ed|ing)?|shr(?:ank|unk|ink|inking)|diminish(?:es|ed|ing)?|degrad(?:e|es|ed|ing|ation)")
_CHANGE = re.compile(rf"(?i)\b(?:(?P<up>{_UP})|(?P<down>{_DOWN}))\b")
# A change that is negated, prevented or itself reduced is not a claimed move of the metric.
_GUARD = re.compile(r"(?i)\b(?:without|not|never|no|avoid\w*|prevent\w*|mitigat\w*|limit\w*|minimi[sz]\w*|eliminat\w*|offset\w*|curb\w*|stop\w*|"
                    r"halt\w*|resolv\w*|fix\w*|reduc\w*|cut|cutting|lower\w*|decreas\w*|instead|rather|than)\b")
_BREAK = re.compile(r"(?i)[,;:()]|\s(?:and|but|while|whereas|then|which|yet|so)\s")
# A sentence that deliberately describes a trade-off, a test/injection or an honest observed regression.
_EXEMPT = re.compile(r"(?i)\btrade-?offs?\b|\btrade off\b|\baccept(?:ed|ing|s)?\b|\bat the (?:cost|expense|price) of\b|\bin exchange\b|\bdespite\b|"
                     r"\balthough\b|\bregress(?:ion|ions|ed|ing)?\b|\binject(?:ed|ing|s|ion)?\b|\bfault[\s-]|\bchaos\b|"
                     r"\b(?:stress|load|soak|failure|resilience)[\s-]test\w*|\bto test\b|\bfor testing\b|\bsimulat\w*|\bdeliberate\w*|"
                     r"\bintentional\w*|\bobserv(?:ed|ing)\b|\bnoted\b")
_COMPOUND = r"(?![\w-])(?!\s+(?:loss|losses|variance|variability|spikes?|gaps?|overhead|incidents?|errors?|failures?|regressions?|degradation|alerts?|tickets?))"
_FILLER = r"(?:\s+(?:the|its|our|an?|overall|average|mean|median|total|[\w/+#.'-]+)){0,4}?"          # a few unrelated words between verb and metric
_AFTER = {k: re.compile(rf"(?i){_FILLER}\s+(?:{p}){_COMPOUND}") for k, (p, _) in METRICS.items()}
_NOUN = {k: re.compile(rf"(?i)\b(?:{p}){_COMPOUND}\s*(?:(?:was|were|has|have|had|is|are|also|then)\s+)?(?:(?P<up>{_UP})|(?P<down>{_DOWN}))\b")
         for k, (p, _) in METRICS.items()}
_SENTENCES = re.compile(r"(?<=[.!?])\s+")

_DURATION = (r"(?:(?:[a-z][\w-]*)[\s-]){0,2}?(?:times?|latenc(?:y|ies)|runtimes?|run[\s-]times?|durations?|downtime|wall[\s-]clock)"
             r"(?![\w-])(?!\s+(?:loss|savings?))")
_NUMBER = r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s?(?:%|percent\b)"
_REDUCE = r"(?:reduc(?:e|es|ed|ing)|cut(?:s|ting)?|lower(?:s|ed|ing)?|decreas(?:e|es|ed|ing)|shorten(?:s|ed|ing)?|slash(?:es|ed|ing)?|trimm?(?:s|ed|ing)?|shr(?:ank|unk|ink|inking))"
_FILL = r"(?:\s+(?:the|its|our|an?|overall|average|mean|median|total|[\w/+#.'-]+)){0,3}?"
# The magnitude is always a reduction BY N%: only "by" (optionally "by up to/nearly/about/over/more than/a total of") or a bare number follows
# the duration. "to 200% of the target" or "of ..." is a percent-of-reference state, never a reduction by that amount.
_BY = r"(?:by\s+(?:up\s+to\s+|nearly\s+|about\s+|over\s+|more\s+than\s+|a\s+(?:total\s+)?(?:of\s+)?|~\s*)?|~\s*)?"
_BARE_OK = r"(?!\s+of\b)"
_DURATION_CLAIMS = (
    re.compile(rf"(?i)\b{_REDUCE}{_FILL}\s+(?P<what>{_DURATION})\s+{_BY}{_NUMBER}{_BARE_OK}"),
    re.compile(rf"(?i)\b(?P<what>{_DURATION})\s+(?:was|were|had been|has been|is|are|also|then)?\s*{_REDUCE}\s+by\s+(?:a\s+(?:total\s+of\s+)?)?{_NUMBER}{_BARE_OK}"),
    re.compile(rf"(?i)\b{_NUMBER}\s+(?:reduction|decrease|cut|drop)\s+(?:in|of)\s+(?:the\s+|its\s+|our\s+|overall\s+|average\s+)*(?P<what>{_DURATION})"),
    re.compile(rf"(?i)\b{_NUMBER}\s+(?P<what>{_DURATION})\s+(?:reduction|decrease|cut|drop)\b"),
)
# A claim is a non-claim ONLY when its own governing clause says so, by structure rather than by a nearby word:
# (a) a negator directly governs the reduction (only closed filler words between: "without reducing", "avoided ever reducing", "did not achieve a",
#     "never claimed that ... was reduced"); "not only" is emphasis, not negation; or
# (b) a rejecting/documenting verb heads the clause and a report marker (claim, report, said, why, that, an opening quote...) follows it, with at most
#     three plain words between the marker and the claim and no coordinator ("and/but/then") that would start a new, asserted action.
# Words such as "without downtime and", "a previously impossible problem" or a quotation mark alone never exempt an asserted achievement.
_NEGATOR = re.compile(r"(?i)(?:\b(?:without|avoid(?:ed|ing|s)?|prevent(?:ed|ing|s)?|never|cannot|can'?t|couldn'?t|didn'?t|did\s+not|does\s+not|do\s+not|"
                      r"not(?!\s+only)|no)|n't)\s+(?:(?:ever|once|have|has|had|be|been|being|actually|really|also|achiev\w*|deliver\w*|claim\w*|"
                      r"report\w*|an?|the|that)\s+){0,3}$")
_REJECT = re.compile(r"(?i)\b(?:reject\w*|disput\w*|refut\w*|debunk\w*|disprov\w*|correct(?:ed|ing|s)?|flag(?:ged|ging|s)?|document(?:ed|ing|s)?|"
                     r"explain(?:ed|ing|s)?|prevent(?:ed|ing|s)?|block(?:ed|ing|s)?|caught|catch(?:es|ing)?|fix(?:ed|ing|es)?|"
                     r"retract(?:ed|ing|s)?|withdr[ae]w\w*|never\s+(?:claim|say|stat|assert|report)\w*)\b")
_MARKER = re.compile(r"(?i)\b(?:claims?|claimed|reports?|reported|said|saying|statements?|stated|assertions?|figures?|numbers?|why|whether|that)\b|[\"“]")
_DECLARED_IMPOSSIBLE = re.compile(r"(?i)^[\"”']?\s+(?:is|are|was|were|would\s+be)\s+(?:impossible|invalid|incorrect|wrong|false|not\s+possible|meaningless)\b")


def _non_claim(sentence: str, m: re.Match) -> bool:
    """True when the governing clause of the match negates it, or reports it only to reject/document it."""
    clause = re.split(r"[,;:()]", sentence[max(0, m.start() - 120):m.start()])[-1]
    # the clause may start inside an opening quote or after a report marker: look at the text since the last clause break only
    if _NEGATOR.search(clause):
        return True
    reject = _REJECT.search(clause)
    if reject:
        markers = list(_MARKER.finditer(clause, reject.end()))
        if markers:
            tail = clause[markers[-1].end():].split()
            if len(tail) <= 3 and not re.search(r"(?i)\b(?:and|but|then|while|so)\b", clause[reject.end():]):
                return True
    return bool(_DECLARED_IMPOSSIBLE.match(sentence[m.end():m.end() + 40]))      # '... by 300%" is impossible' / '... by 300% is impossible'


def duration_percent_claims(sentence: str) -> list[str]:
    """Impossible claimed duration reductions (> 100%) in `sentence`, as the offending wording."""
    sentence = (sentence or '').translate(str.maketrans({'’': "'", '‘': "'"}))
    out = []
    for rx in _DURATION_CLAIMS:
        for m in rx.finditer(sentence or ""):
            try:
                value = float(m["num"].replace(",", ""))
            except ValueError:
                continue
            if value > 100 and not _non_claim(sentence, m):
                out.append(m.group(0).strip())
    return out


def _guarded(before: str) -> bool:
    return bool(_GUARD.search(" ".join(before.split()[-3:])))


def _clause_claims(clause: str) -> list[tuple[str, str, str]]:
    found = []
    for change in _CHANGE.finditer(clause):                                   # "increasing [the] API response time"
        if _guarded(clause[:change.start()]):
            continue
        for key, rx in _AFTER.items():
            if (m := rx.match(clause, change.end())):
                found.append((key, "up" if change.group("up") else "down", clause[change.start():m.end()].strip()))
                break
    for key, rx in _NOUN.items():                                             # "response time increased"
        for m in rx.finditer(clause):
            if not _guarded(clause[:m.start()]):
                found.append((key, "up" if m.group("up") else "down", m.group(0).strip()))
    return found


def claims(sentence: str) -> list[tuple[str, str, str]]:
    """(metric, 'up' | 'down', wording) for each change verb that governs a listed metric within one clause of `sentence`."""
    out, last = [], 0
    pieces = []
    for m in _BREAK.finditer(sentence or ""):
        pieces.append(sentence[last:m.start()])
        last = m.end()
    pieces.append((sentence or "")[last:])
    for piece in pieces:
        out += _clause_claims(piece)
    return out


def contradictions(text: str) -> list[str]:
    """Clear contradictions: a change that makes a metric worse ("increasing response time", "cutting throughput"), outside an explicit trade-off, test or regression."""
    out = []
    for sentence in _SENTENCES.split(text or ""):
        # Arithmetic, not a trade-off: no test/regression/trade-off wording may excuse a duration falling by more than 100%.
        for wording in duration_percent_claims(sentence):
            out.append(f"\"{wording}\" is an impossible duration reduction (a time cannot fall by more than 100%): state it as a speed-up "
                       "(\"N% faster\", \"Nx faster\") or give the real reduction of at most 100%")
        if _EXEMPT.search(sentence):
            continue
        for key, direction, wording in claims(sentence):
            if direction != METRICS[key][1]:
                out.append(f"\"{wording}\" makes {key} worse, not better: state the result with the right direction "
                           f"({'lower' if METRICS[key][1] == 'down' else 'higher'} {key} is the benefit)")
    return out


def inversions(text: str, source: str) -> list[str]:
    """Claims in `text` that give the opposite direction for a metric that `source` (the final resume) states."""
    known: dict[str, set[str]] = {}
    for sentence in _SENTENCES.split(source or ""):
        for key, direction, _ in claims(sentence):
            known.setdefault(key, set()).add(direction)
    out = []
    for sentence in _SENTENCES.split(text or ""):
        if _EXEMPT.search(sentence):
            continue
        for key, direction, wording in claims(sentence):
            if key in known and direction not in known[key]:
                out.append(f"\"{wording}\" reverses the direction the resume gives for {key}")
    return out
