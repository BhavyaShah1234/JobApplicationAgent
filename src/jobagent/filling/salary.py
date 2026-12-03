"""Salary answers are amounts supported by saved answers or actual pay evidence."""
import re
from decimal import Decimal


_NUMBER=r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?(?:[kK]\b|[mM](?![A-Za-z]))?'
_AMOUNT=r'(?:(?:USD|CAD|GBP|EUR|US\$|[$£€])\s*)?'+_NUMBER
_VALUE=re.compile(_AMOUNT+r'(?:\s*(?:[-–—]|to)\s*'+_AMOUNT+r')?'
                  r'(?:\s*(?:USD|CAD|GBP|EUR))?(?:\s*(?:/|per |a |an )?\s*(?:year|yr|annum|annually|hour|hr|month|monthly|mo))?',re.I)


def amounts(value):
    """Parse numbers for evidence comparison; keep the submitted literal intact."""
    out=[]
    for hit in re.finditer(_NUMBER,str(value)):
        text=hit[0].strip().lower();scale=1000 if text.endswith('k') else 1000000 if text.endswith('m') else 1
        out.append(Decimal(text.rstrip('km').replace(',','').strip())*scale)
    return tuple(out)


def valid_value(value):
    """Accept a whole amount/range, not an LLM explanation containing an amount."""
    if not isinstance(value,str) or not _VALUE.fullmatch(value.strip()):return False
    parsed=amounts(value)
    return len(parsed)==1 or len(parsed)==2 and parsed[0]<=parsed[1]


def _currency(text):
    codes=set(re.findall(r'\b(?:USD|CAD|GBP|EUR)\b',text.upper()))
    if '£' in text:codes.add('GBP')
    if '€' in text:codes.add('EUR')
    return codes


def _period(text):
    for period,pattern in [('year',r'\b(?:annual|annually|year|yearly|yr|annum)\b'),
                           ('month',r'\b(?:month|monthly|mo)\b'),('hour',r'\b(?:hour|hourly|hr)\b')]:
        if re.search(pattern,text,re.I):return period
    return ''


def instruction_value(fact):
    """Return an amount established by an unconditional owner instruction, never by a lookup rule.

    Reuse the common closed instruction interpreter; a conditional rule or prose
    without an actual whole amount remains unresolved.
    """
    if fact.authority!='owner' or fact.record or not fact.instructions:return None
    from .facts import from_fact
    from jobagent.tools.forms import Field
    value=from_fact(Field(0,'text','Desired salary'),fact).value
    return value if valid_value(value) else None


def supported(value,bound,field=None):
    """A rule alone cannot supply a salary number that was never researched."""
    if not valid_value(value):return False
    numbers=amounts(value)
    if len(_currency(value))>1:return False
    expected=_period(field.label+' '+field.help) if field else ''
    total_requested=bool(field and not re.search(r'\bbase\b',field.label,re.I) and
        not re.search(r'\b(?:not|exclude|excluding|without|rather than)\b.{0,25}\b(?:total|combined|ote)\b',field.label,re.I) and
        re.search(r'\b(?:(?:total|combined) (?:compensation|cash|pay|salary)|on[- ]target earnings|ote)\b',field.label,re.I))
    def compatible(fact):
        """Check declared currency and pay period against the requested field."""
        basis=getattr(fact,'pay_basis','')
        if basis=='total' and not total_requested:return False
        if basis=='base' and total_requested:return False
        currency=_currency(fact.value);period=_period(fact.value)
        if currency and _currency(value) and currency!=_currency(value):return False
        if expected and period and expected!=period:return False
        return not (_period(value) and period and _period(value)!=period)
    literals=[f for f in bound if f.authority=='owner' and not f.instructions and not f.record and valid_value(f.value)]
    if literals:return all(compatible(f) and amounts(f.value)==numbers for f in literals)
    from dataclasses import replace
    explicit=[replace(f,value=v,instructions='') for f in bound if (v:=instruction_value(f)) is not None]
    if explicit:
        return (len(explicit)==len(bound) and all(compatible(f) and amounts(f.value)==numbers for f in explicit))
    rules=[f for f in bound if f.authority=='owner' and f.instructions]
    if not rules:return False
    for fact in bound:
        if not compatible(fact):continue
        if fact.id=='jd.job.pay_range' and fact.authority=='document':
            if amounts(fact.value)==numbers:return True
        if fact.authority=='lookup' and fact.id.startswith('lookup:'):
            seen=set(amounts(fact.value))
            if all(n in seen for n in numbers):return True
    return False
