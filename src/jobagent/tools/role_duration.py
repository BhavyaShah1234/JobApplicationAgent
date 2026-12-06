"""Clear elapsed-completion contradictions against a role's locked month dates.

This is intentionally narrow: numeric ``in N months`` completion statements,
not forecasts, dataset windows, tenure inferred from a skill, or unknown dates.
The inclusive month bound is generous because a month-only source omits days.
"""
import re

_MONTHS = {name.casefold(): index for index, name in enumerate((
    'January', 'February', 'March', 'April', 'May', 'June', 'July',
    'August', 'September', 'October', 'November', 'December'), 1)}
_MONTH_NAMES = '|'.join(_MONTHS)
_DATES = re.compile(
    rf'^\s*({_MONTH_NAMES})\s+(\d{{4}})\s*(?:--?|[–—]|to)\s*'
    rf'(?:(?P<end_month>{_MONTH_NAMES})\s+(?P<end_year>\d{{4}})|(?P<current>Present|Current))\s*$', re.I)
_ACTION = r'(?:built|designed|deployed|delivered|shipped|completed|migrated|resolved|implemented|released|finished|developed|led)'
_ELAPSED = re.compile(r'\bin\s+(\d+(?:\.\d+)?)\s+months?\b', re.I)
_HORIZON = re.compile(r'\b(?:predict\w*|projections?|future|npv|(?:forecast(?:ing)?|planning|simulation)\s+horizons?)\b', re.I)


def contradictions(text: str, dates: str) -> list[str]:
    """Report only explicit completion times exceeding a known role span.

    Args:
        text: One generated Experience bullet, excluding verbatim originals.
        dates: The same role's locked month/year range from the owner template.

    Returns:
        Findings for narrow, unambiguous numeric completion statements. Other
        wordings and unparseable dates remain for content/owner review.
    """
    span = _DATES.fullmatch(dates or '')
    if span is None:
        return []
    start = int(span[2]) * 12 + _MONTHS[span[1].casefold()]
    if span['current']:
        from jobagent.clock import today
        end_date = today()
        end = end_date.year * 12 + end_date.month
    else:
        end = int(span['end_year']) * 12 + _MONTHS[span['end_month'].casefold()]
    if end < start:
        return []
    maximum = end - start + 1
    found = []
    for sentence in re.split(r'(?<=[.!?])\s+', text):
        if _HORIZON.search(sentence):
            continue
        for match in _ELAPSED.finditer(sentence):
            before, after = sentence[:match.start()].strip(), sentence[match.end():].strip()
            leading = not before and re.match(rf'^,\s*{_ACTION}\b', after, re.I)
            trailing = (re.match(rf'^{_ACTION}\b', before, re.I) and re.fullmatch(r'[.!;]?', after)
                        and not re.search(r'\b(?:that|which|will)\b', before, re.I))
            if (leading or trailing) and float(match[1]) > maximum:
                found.append(f'claims completion {match[0]!r}, exceeding even the inclusive {maximum}-month '
                             f'bound of this role ({dates}); remove the unsupported elapsed-time claim')
    return found
