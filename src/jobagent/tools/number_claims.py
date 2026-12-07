"""Metric figures ("30%", "10x", "80 ms", "$40k", "2M", "tenfold", "tripled") in generated text, and where the owner wrote them.

A bare digit string says little: "5" is also in "5+ years" and "10" in "10% travel". A generated result such as "cut latency by 5%" is the
candidate's own figure only when the owner's own text carries that figure. Counted quantities ("12 API endpoints", "40 engineers", "6 weeks") are figures
of the same kind (`quantity_spans`). Technology versions ("Python 3.11", "CUDA 12", "ISO 26262") and other bare numbers are not metrics and stay as
they were: they are matched by their digits.
"""
import re
from decimal import Decimal, localcontext

_NUM = r"\d[\d,]*(?:\.\d+)?"
METRIC = re.compile(
    rf"(?<![\w.$])(?:\$\s?{_NUM}\s?[kKmMbB]?(?![\w])"                       # $40k, $1.2M, $300
    rf"|{_NUM}\s?(?:%|percent\b)"                                              # 30%, 30 percent
    rf"|{_NUM}\s?[x×](?![\w])"                                                 # 10x
    rf"|{_NUM}[\s-]?fold\b|{_NUM}\s?times\b"                                   # 3-fold, 3 times
    rf"|{_NUM}\s?(?:ms|milliseconds?)\b"                                       # 80 ms
    rf"|{_NUM}[kKmMbB]\b\+?)", re.I)                                           # 2M, 40k
WORDS = re.compile(
    r"(?i)\b(?:(doubl|tripl|quadrupl)(?:e|ed|es|ing)|(halv)(?:e|ed|es|ing)|"
    r"((?:two|three|four|five|six|seven|eight|nine|ten|twenty|hundred|thousand|million)[- ]?(?:fold|times))|"
    r"((?:an? )?order of magnitude))\b")


_ONES = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_WORD_NUMBER = {w: i for i, w in enumerate(_ONES, 1)} | {w: 10 * i for i, w in enumerate(_TENS, 2)} | {"hundred": 100}
WORD_PERCENT = re.compile(rf"(?i)\b((?:{'|'.join(_TENS)})(?:[- ](?:{'|'.join(_ONES[:9])}))?|{'|'.join(_ONES)}|zero|(?:one )?hundred)\s+percent\b")


# A counted quantity: "12 API endpoints", "3 services", "40 engineers", "2 TB", "five million events". Versions and standards ("Python 3.11", "WCAG 2.1",
# "ISO 27001") and "one of the services" are not accomplishments and never match; "years" is handled by `claimed_years`.
_COUNTED = ("endpoints?|services?|microservices?|users?|customers?|clients?|records?|events?|requests?|queries|transactions?|tests?|test cases?|pipelines?|dashboards?|"
            "models?|engineers?|developers?|technicians?|teams?|repositories|repos?|jobs?|tickets?|datasets?|stations?|systems?|applications?|apps?|integrations?|workflows?|"
            "APIs?|sensors?|devices?|machines?|documents?|images?|files?|rows|messages|alerts?|incidents?|releases?|features?|modules?|components?|environments?|clusters?|"
            "nodes?|containers?|problems?|issues?|updates?|samples?|reports?|defects?|bugs?|errors?|failures?|outages?|seconds?|minutes?|hours?|days?|weeks?|months?|GB|TB|MB|PB|secs?|mins?|hrs?|wks?|s|h|(?-i:w)")
_COUNT_END = r"(?![\w\-\u2010\u2011])"
_COUNT_MODIFIER = r"[A-Za-z][\w/\-\u2010\u2011]*"
# Absolute quality/availability outcomes are quantities even when written as
# "zero defects" or "no downtime". Keep the nouns/modifiers bounded: zero-shot,
# zero-trust and zero-day are technical names, not candidate outcome figures.
ZERO_OUTCOME = re.compile(
    r"(?i)(?<![\w\-\u2010-\u2015\u2212])(?:zero|no|0)"
    rf"(?:\s+|[-\u2010\u2011](?=(?:defects?|bugs?|errors?|failures?|outages?|incidents?|downtime){_COUNT_END}))"
    r"(?!(?:shot|trust|day)\b)"
    rf"(?P<modifiers>(?:(?!(?:defects?|bugs?|errors?|failures?|outages?|incidents?|downtime){_COUNT_END}){_COUNT_MODIFIER}\s+){{0,3}})"
    rf"(?P<noun>defects?|bugs?|errors?|failures?|outages?|incidents?|downtime){_COUNT_END}"
    r"(?:(?:\s*/\s*|\s+per\s+|\s+(?:a|an|each)\s+)(?P<rate>day|hour|minute|second|week|month|sprint|release)s?\b|"
    r"\s+(?P<frequency>daily|hourly|weekly|monthly|yearly|annually)\b)?")
_QUALITY_NOUN = re.compile(r"(?i)^(?:defects?|bugs?|errors?|failures?|outages?|incidents?|downtime)$")
_NONZERO_BEFORE = re.compile(r"(?i)\bnon[\s\-\u2010-\u2015\u2212]+$")
_SIZE_OR_TIME = re.compile(r"(?i)^(?:seconds?|minutes?|hours?|days?|weeks?|months?|GB|TB|MB|PB|s|secs?|mins?|hrs?|h|(?-i:w)|wks?)$")
# Compact durations written without a space: "1.5s", "40s", "10min", "2hrs". "1990s"/"in the 90s" are decades, not durations. Milliseconds ("40ms") are METRIC's.
COMPACT_TIME = re.compile(rf"(?<![\w.$])({_NUM})(s|secs?|mins?|hrs?|h|(?-i:w)|wks?|weeks?)\b", re.I)
COMPACT_SIZE = re.compile(rf"(?<![\w.$])({_NUM})(GB|TB|MB|PB)\b", re.I)
_DECADE_BEFORE = re.compile(r"(?i)(?:\b(?:the|early|late|mid)\s+|['\u2019])$")
_VERSIONED_BEFORE = re.compile(r"(?i)(?:version|v|python|java|node|react|angular|vue|spring|django|ios|android|ubuntu|windows|iso|iec|wcag|soc|section|rfc|top|tls|http|ipv|cuda|c\+\+|ros|gpt|llama)[ /-]*$")
# A worded magnitude of counted things: "millions of events per day", "thousands of requests". It is as much a claimed quantity as "2M events".
# Only counted nouns qualify, so "millions of people worldwide" (a company's audience) and "dozens of ideas" are not figures.
WORDED_SCALE = re.compile(
    rf"(?<![\w.$])(?P<scale>tens of thousands|hundreds of thousands|hundreds of millions|millions|billions|thousands|hundreds|dozens)\s+of\s+"
    rf"(?P<modifiers>(?:(?!(?:{_COUNTED}){_COUNT_END}){_COUNT_MODIFIER}\s+){{0,2}})(?P<nouns>(?:{_COUNTED}){_COUNT_END}(?:\s+(?:{_COUNTED}){_COUNT_END})*)"
    rf"(?:(?:\s*/\s*|\s+per\s+|\s+(?:a|an|each)\s+)(?P<rate>day|hour|minute|second|week|month|sprint|release)s?\b|\s+(?P<frequency>daily|hourly|weekly|monthly|yearly|annually)\b)?", re.I)
QUANTITY = re.compile(
    rf"(?<![\w.$])(?P<number>{_NUM}\s?[kKmMbB]?\+?(?:\s(?:hundred|thousand|million))?|(?:{'|'.join(sorted(set(_ONES[1:] + _TENS), key=len, reverse=True))})(?:[- ](?:{'|'.join(_ONES[:9])}))?(?:\s(?:hundred|thousand|million))?)"
    rf"\s+(?P<modifiers>(?:(?!(?:{_COUNTED}){_COUNT_END}){_COUNT_MODIFIER}\s+){{0,2}})(?P<nouns>(?:{_COUNTED}){_COUNT_END}(?:\s+(?:{_COUNTED}){_COUNT_END})*)"
    rf"(?:(?:\s*/\s*|\s+per\s+|\s+(?:a|an|each)\s+)(?P<rate>day|hour|minute|second|week|month|sprint|release)s?\b|\s+(?P<frequency>daily|hourly|weekly|monthly|yearly|annually)\b)?", re.I)
_UNIT_STEM = {"s": "second", "sec": "second", "secs": "second", "second": "second", "seconds": "second", "min": "minute", "mins": "minute", "minute": "minute",
              "minutes": "minute", "h": "hour", "hr": "hour", "hrs": "hour", "hour": "hour", "hours": "hour",
              "w": "week", "wk": "week", "wks": "week", "week": "week", "weeks": "week"}
_FREQUENCY = {"daily": "day", "hourly": "hour", "weekly": "week", "monthly": "month", "yearly": "year", "annually": "year"}


def _stem(word: str) -> str:
    """One spelling per noun or time unit: `endpoints` -> endpoint, `queries` -> query, `secs`/`s` -> second, `hrs` -> hour; sizes stay as written."""
    w = word.lower()
    if w in _UNIT_STEM:
        return _UNIT_STEM[w]
    if w.upper() in {"GB", "TB", "MB", "PB"}:
        return w
    return re.sub(r"s$", "", re.sub(r"ies$", "y", w))


def _quantity_basis(noun, modifiers, rate, frequency, *, zero=False):
    """Keep cadence and zero-quality qualifiers; critical-only is not all errors."""
    words = re.sub(r'[\u2010\u2011]', '-', modifiers.lower()).split()
    rates = [_FREQUENCY[word] for word in words if word in _FREQUENCY]
    if rate:
        rates.append(_stem(rate))
    if frequency:
        rates.append(_FREQUENCY[frequency.lower()])
    basis = ''.join('/' + item for item in dict.fromkeys(rates))
    if zero and _QUALITY_NOUN.fullmatch(noun):
        qualifiers = sorted({word for word in words if word not in _FREQUENCY})
        if qualifiers:
            basis += '/scope:' + '+'.join(qualifiers)
    return basis


def quantity_spans(text: str) -> dict[str, str]:
    """Counted quantities in `text` as `{normalised token: wording as written}`: `12 API endpoints` -> `{'12endpoint': '12 API endpoints'}`."""
    found: dict[str, str] = {}
    for _, _, token, written in _quantity_matches(text):
        found.setdefault(token, written)
    return found


def without_quantity_magnitude_suffixes(text: str) -> str:
    """Remove count suffixes only for a named-tool scan, preserving tool names.

    Args:
        text: Original prose whose recognized counted quantities may use K/M/B.

    Returns:
        Scan text with each quantity's leading magnitude suffix removed. This
        is not provenance text: numbers, nouns and rates must still be checked
        against the original. Numeric suffixes inside tool names stay intact.
    """
    result = text or ''
    spans = {(start, end) for start, end, _, _ in _quantity_matches(result)}
    for start, end in sorted(spans, reverse=True):
        written = result[start:end]
        scanned = re.sub(r'^(\d[\d,]*(?:\.\d+)?)\s?[kKmMbB]\+?(?=\s)', r'\1', written, count=1)
        result = result[:start] + scanned + result[end:]
    return result


def _quantity_matches(text: str):
    """Yield source spans with exact decimal count, noun and rate identities.

    Keeping spans lets metric_spans avoid treating a counted magnitude such as
    ``10K users`` as both an unqualified scalar and an employer-owned user count.
    """
    for m in QUANTITY.finditer(text or ""):
        number, noun = m['number'].strip(), m['nouns'].lower().split()[-1]  # "API endpoints" counts endpoints
        if number.lower() == "one" or _VERSIONED_BEFORE.search(text[max(0, m.start() - 14):m.start()]):
            continue
        scaled = re.search(r"\d\s?[kmb]\+?(?:\s|$)", number, re.I)
        if "." in number and not scaled and not _SIZE_OR_TIME.match(noun):
            continue                                                           # 3.11 services is a version, 1.5 TB a size
        scale = {"hundred": 100, "thousand": 1000, "million": 10**6}.get(number.lower().split()[-1], 1)
        base = number.rsplit(" ", 1)[0] if scale > 1 else number
        if number[:1].isdigit():
            numeric = re.fullmatch(r"(\d+(?:\.\d+)?)([kmb]?)", re.sub(r"[,+\s]", "", base.lower()))
            if numeric is None:
                continue
            with localcontext() as context:
                context.prec = max(28, len(numeric[1]) + len(str(scale)) + 10)
                value = Decimal(numeric[1]) * {"": 1, "k": 1000, "m": 10**6, "b": 10**9}[numeric[2]] * scale
            digits_ = format(value, 'f')
            if '.' in digits_:
                digits_ = digits_.rstrip('0').rstrip('.')
        else:
            digits_ = str(_word_number(base) * scale)
        if digits_ == '0' and _NONZERO_BEFORE.search(text[max(0, m.start() - 12):m.start()]):
            continue
        # Conflicting bases stay distinct, rather than silently matching one.
        basis = _quantity_basis(noun, m['modifiers'], m['rate'], m['frequency'], zero=digits_ == '0')
        yield m.start(), m.end(), digits_ + _stem(noun) + basis, m.group(0).strip()
    for m in COMPACT_TIME.finditer(text or ""):
        number, unit = m.group(1), m.group(2)
        before = (text or "")[max(0, m.start() - 12):m.start()]
        if _VERSIONED_BEFORE.search(before) or (unit.lower() == "s" and "." not in number and (len(number.replace(",", "")) >= 4 or _DECADE_BEFORE.search(before))):
            continue
        yield m.start(), m.end(), re.sub(r"[,]", "", number) + _stem(unit), m.group(0).strip()
    for m in COMPACT_SIZE.finditer(text or ""):
        if _VERSIONED_BEFORE.search(text[max(0, m.start() - 14):m.start()]):
            continue
        yield m.start(), m.end(), m[1].replace(',', '') + _stem(m[2]), m[0]
    for m in WORDED_SCALE.finditer(text or ""):
        noun = m['nouns'].lower().split()[-1]
        basis = _quantity_basis(noun, m['modifiers'], m['rate'], m['frequency'])
        yield m.start(), m.end(), m['scale'].lower().replace(' ', '') + _stem(noun) + basis, m.group(0).strip()
    for m in ZERO_OUTCOME.finditer(text or ""):
        if _NONZERO_BEFORE.search(text[max(0, m.start() - 12):m.start()]):
            continue
        basis = _quantity_basis(m['noun'], m['modifiers'], m['rate'], m['frequency'], zero=True)
        yield m.start(), m.end(), '0' + _stem(m['noun']) + basis, m.group(0).strip()


def _word_number(words: str) -> int:
    """`twenty-five` -> 25, `one hundred` -> 100."""
    low = words.lower().strip()
    return 100 if low.endswith("hundred") else sum(_WORD_NUMBER.get(w, 0) for w in re.split(r"[-\s]+", low))


def _norm(token: str) -> str:
    token = token.lower().replace("×", "x").replace("percent", "%")
    token = re.sub(r"[\s,]", "", token)
    return re.sub(r"(?<=\d)-?fold$", "fold", re.sub(r"milliseconds?$", "ms", token))


def metric_tokens(text: str) -> dict[str, str] | set[str]:
    """Metric figures in `text`, in a spelling-independent form.

    Args:
        text: Plain text (LaTeX already removed).

    Returns:
        A set of normalised tokens (`30%`, `10x`, `80ms`, `$40k`, `2m`, `tripl`, `tenfold`); use `metric_spans` for the wording as written.
    """
    return set(metric_spans(text))


def metric_spans(text: str) -> dict[str, str]:
    """Metric figures in `text` as `{normalised token: wording as written}` (the first occurrence of each)."""
    found: dict[str, str] = {}
    quantities = list(_quantity_matches(text))
    for m in METRIC.finditer(text or ""):
        if any(start <= m.start() and m.end() <= end for start, end, _, _ in quantities):
            continue  # The noun/rate-bound quantity is the complete figure.
        found.setdefault(_norm(m.group(0)), m.group(0).strip())
    for _, _, token, written in quantities:
        found.setdefault(token, written)                                       # counts and volumes are accomplishment figures too
    for m in WORD_PERCENT.finditer(text or ""):
        found.setdefault(f"{_word_number(m.group(1))}%", m.group(0).strip())      # "twenty percent" is the figure 20%
    for m in WORDS.finditer(text or ""):
        stem = (m.group(1) or m.group(2) or m.group(3) or m.group(4) or "").lower()
        found.setdefault(re.sub(r"[\s-]", "", stem), m.group(0).strip())
    return found


def digits(token: str) -> str:
    """The number inside a token (`30%` -> `30`), or the token itself for a word figure."""
    m = re.search(_NUM, token)
    return m.group(0).replace(",", "") if m else token


_WORDS = {w: i for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
                                      "eighteen nineteen twenty".split(), 1)} | {"thirty": 30, "forty": 40, "fifty": 50}
YEARS = re.compile(
    r"(?i)(?<![\w.])(?:(?P<a>an?)\s+(?P<au>decade)|(?P<n>\d+(?:\.\d+)?|" + "|".join(_WORDS) + r")\s*(?:\+|[-\s]?plus)?[\s-]*(?P<u>years?|yrs?|decades?))\b")


HORIZON_NOUNS = {"npv", "forecast", "forecasts", "forecasting", "projection", "projections", "projected", "model", "models", "modeling", "modelling", "simulation",
                 "simulations", "horizon", "lease", "leases", "loan", "loans", "bond", "bonds", "mortgage", "mortgages", "contract", "contracts", "warranty",
                 "warranties", "plan", "plans", "roadmap", "roadmaps", "return", "returns", "cycle", "cycles", "term", "period", "lifecycle", "retention", "archive",
                 "archives", "dataset", "datasets", "rolling", "window", "windows", "trend", "trends", "depreciation", "amortization", "payback", "discount", "moving"}
_AHEAD = re.compile(r"(?i)^\s*(?:ahead|forward|out|hence|from now|into the future|horizons?|projections?|forecasts?)\b")
_DATA = re.compile(r"(?i)^\s*of\s+(?:\w+\s+){0,2}(?:data|prices|records|logs|history|returns|observations|measurements|time series)\b")


def _is_technical_horizon(text: str, m: "re.Match") -> bool:
    """A duration that belongs to a model, contract or data span ("20-year NPV forecasting models", "10 years ahead", "25 years of market data"),
    not to the candidate's own career."""
    rest = text[m.end():]
    if text[max(0, m.start("u") - 1):m.start("u")] in "-\u2011\u2013":              # "20-year X": the duration describes X
        nxt = re.findall(r"[A-Za-z]+", rest)[:2]
        return any(w.lower() in HORIZON_NOUNS for w in nxt)
    data_span = _DATA.match(rest)
    # "Years of data engineering" describes a career; "years of market data"
    # describes the dataset. Do not discard the former as a technical horizon.
    career = data_span and re.match(
        r"(?i)^\s+(?:engineering|science|analytics|analysis|platform|infrastructure|"
        r"architecture|management|experience|work|career|expertise)\b", rest[data_span.end():])
    return bool(_AHEAD.match(rest) or (data_span and not career))


def claimed_years(text: str) -> list[float]:
    """Years of experience a text claims: `5 years`, `10+ yrs`, `a 10-year record`, `ten years`, `ten-plus years`, `a decade`, `two decades`.

    A duration that describes a technical horizon ("a 20-year NPV forecasting model", "10 years ahead", "25 years of market data") is not
    the candidate's tenure and is ignored.

    Args:
        text: A summary or other prose.

    Returns:
        Every duration found, in years (a decade counts as ten).
    """
    out = []
    for m in YEARS.finditer(text or ""):
        if _is_technical_horizon(text, m):
            continue
        if m.group("a"):
            out.append(10.0)
            continue
        n = m.group("n").lower()
        value = float(n) if n[0].isdigit() else float(_WORDS[n])
        out.append(value * (10 if m.group("u").lower().startswith("decade") else 1))
    return out
