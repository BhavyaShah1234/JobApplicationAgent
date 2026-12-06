"""The posting's job description exactly as written (jd.txt), and its sections.

`blocks()` turns the posting's HTML (JSON-LD description or the page's description element) into an ordered list
of heading / bullet / paragraph blocks — no LLM, no rewriting. `render()` writes them as plain text; `sections()`
groups them under their headings; `classify_sections()` asks the fast model what each section is (basic
requirements, preferred, duties, …), falling back to heading rules if the model is unavailable.
"""

import io
import re
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field
from playwright.sync_api import Page

_BLOCKS_JS = r"""
(arg) => {
  const root = arg.html !== null
    ? new DOMParser().parseFromString(arg.html, 'text/html').body
    : (arg.sel && document.querySelector(arg.sel)) || document.body;
  const live = arg.html === null;
  const clean = s => (s || '').replace(/ /g, ' ').replace(/\s+/g, ' ').trim();
  const textOf = n => clean(live ? n.innerText : n.textContent);
  const SKIP = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'SVG', 'BUTTON', 'NAV', 'FORM', 'IFRAME', 'TEMPLATE', 'SELECT']);
  const BLOCK = /^(P|DIV|SECTION|ARTICLE|UL|OL|TABLE|TBODY|TR|TD|MAIN|HEADER|FOOTER|BLOCKQUOTE|DL|DD|DT|SPAN|FONT|CENTER)$/;
  const out = [];
  const isBold = el => /^(STRONG|B)$/.test(el.tagName) ||
    (live && parseInt(getComputedStyle(el).fontWeight || '400', 10) >= 600);
  const isLeadHeading = n => {  // <p><strong>Minimum requirements</strong></p>, <p><span><b>What you'll do:</b></span></p>
    if (!/^(P|DIV|SPAN)$/.test(n.tagName) || n.querySelector('li,ul,ol,p,br,h1,h2,h3,h4,h5,h6')) return false;
    const t = textOf(n);
    if (!t || t.length >= 120) return false;
    if (live && isBold(n)) return true;
    // all of its text sits inside bold elements, however deeply nested
    const boldText = clean([...n.querySelectorAll('strong,b')].filter(b => !b.parentElement.closest('strong,b') ||
                           !n.contains(b.parentElement.closest('strong,b'))).map(b => b.textContent).join(' '));
    return boldText.length > 0 && boldText.replace(/\s/g, '') === t.replace(/\s/g, '');
  };
  const walk = el => {
    for (const n of el.childNodes) {
      if (n.nodeType === 3) { const t = clean(n.textContent); if (t) out.push({k: 'p', t}); continue; }
      if (n.nodeType !== 1 || SKIP.has(n.tagName)) continue;
      if (n.hasAttribute('hidden') || /display\s*:\s*none|visibility\s*:\s*hidden/i.test(n.getAttribute('style') || '')) continue;
      if (live) { const cs = getComputedStyle(n); if (cs.display === 'none' || cs.visibility === 'hidden') continue; }
      const tag = n.tagName, t = textOf(n);
      if (!t) continue;
      if (/^H[1-6]$/.test(tag) || isLeadHeading(n)) { out.push({k: 'h', t: t.replace(/:$/, '')}); continue; }
      if (tag === 'LI') {
        if (n.querySelector('li')) { const own = clean([...n.childNodes].filter(c => c.nodeType === 3).map(c => c.textContent).join(' ')); if (own) out.push({k: 'li', t: own}); walk(n); }
        else out.push({k: 'li', t});
        continue;
      }
      if (tag === 'BR') continue;
      if (tag === 'P' && !n.querySelector('p,div,ul,ol,li,h1,h2,h3,h4,h5,h6,table')) {
        // <p><b>Requirements:</b><br>line<br>line</p> → heading + its lines (line structure kept)
        const raw = live ? n.innerText : [...n.childNodes].map(c => c.nodeName === 'BR' ? '\n' : c.textContent).join('');
        const lines = raw.split(/\n+/).map(clean).filter(Boolean);
        const lead = n.firstElementChild, leadText = lead ? clean(lead.textContent) : '';
        const startsBold = lead && /^(STRONG|B|U)$/.test(lead.tagName) && lines.length > 1 && lines[0] === leadText &&
                           clean(n.textContent).startsWith(leadText) && leadText.length < 120;
        lines.forEach((line, i) => out.push({k: i === 0 && startsBold ? 'h' : 'p', t: i === 0 && startsBold ? line.replace(/:$/, '') : line}));
        continue;
      }
      if (BLOCK.test(tag) || n.children.length) walk(n); else out.push({k: 'p', t});
    }
  };
  walk(root);
  // merge consecutive identical blocks (some pages repeat hidden mobile/desktop copies)
  return out.filter((b, i) => i === 0 || b.t !== out[i - 1].t || b.k !== out[i - 1].k);
}
"""


@dataclass
class Block:
    kind: Literal["h", "li", "p"]
    text: str


@dataclass
class Section:
    heading: str
    bullets: list[str] = field(default_factory=list)
    paragraphs: list[str] = field(default_factory=list)

    @property
    def items(self) -> list[str]:
        return self.bullets or self.paragraphs


# "In 3 months, you'll have shipped ...": an outcome expected of whoever is hired, counted from joining.
_HORIZON = (r"(?:(?:in|within|by|after)\s+(?:(?:the|your)\s+)?(?:first\s+)?(?:\d{1,3}|one|two|three|six|nine|twelve|eighteen)"
            r"[\s-]+(?:days?|weeks?|months?|years?)"
            r"|(?:in|within|after|by(?:\s+the\s+end\s+of)?)\s+your\s+first\s+(?:week|month|quarter|year)"
            r"|by\s+(?:the\s+end\s+of\s+)?(?:day|week|month|year)\s+\d{1,3})")
_MILESTONE = re.compile(
    rf"^\W*{_HORIZON}\b[^.!?]{{0,40}}?\byou(?:'ll| will| should)\s+(?:also\s+)?have\s+(?!to\b)(?:\w+ly\s+)?"
    r"(?:\w{2,}(?:ed|en)|built|led|made|become|begun|run|met|set|grown)\b")


def success_milestone(text: str) -> bool:
    """Whether a posting item is a success measure for the future hire rather than a duty or requirement.

    Only the time-from-joining plus "you'll have <done>" form counts. Duties that merely mention a period, and
    measures written any other way, are left where they are.

    Args:
        text: One original posting item.

    Returns:
        True for such a measure; it stays in the posting text but is nothing the candidate can have done.
    """
    return _MILESTONE.search(' '.join(text.casefold().replace('\u2019', "'").split())) is not None


def non_experience_category(text: str) -> str | None:
    """Identify explicit recruiting or motivational prose without dropping hard requirements.

    Text remains in the original posting and its summary/values. This narrow
    correction does not reclassify actual duties just because they mention people.

    Args:
        text: One original posting item, unchanged by this classification.

    Returns:
        The appropriate non-experience category, or None to retain the original.
    """
    low = ' '.join(text.casefold().replace('’', "'").split())
    if success_milestone(text):
        return 'values'
    # Employer compensation notices can mention experience as a pay factor;
    # that does not make the notice an applicant qualification.
    if re.match(r'(?:(?:the|our) )?(?:base )?(?:salary|pay|compensation) range (?:for|is|of)\b',low):
        return 'benefits'
    if re.search(r'\b(?:\d+(?:\.\d+)?\+?\s+years?|experience\s+(?:with|in|developing)|'
                 r'proficien\w*|expertise|must\b|certif\w*|bachelor\w*|master\w*|degree|knowledge of)\b', low):
        return None
    if (len(low)<=180 and re.fullmatch(
            r'(?:[a-z0-9 .,()/\-]+?\s*[-–:]\s*)?[$£€]?\d[\d,.]*k?\s*[-–]\s*'
            r'[$£€]?\d[\d,.]*k?\s*(?:usd|cad|aud|gbp|eur)\s*'
            r'(?:annually|yearly|hourly|per (?:year|hour)|a (?:year|hour))\.?',low)):
        return 'benefits'
    if re.match(r'(?:we|the company) (?:offer|offers|provide|provides)\b.{0,100}\bbenefits\b',low):
        return 'benefits'
    if re.fullmatch(r'(?:see|visit) .{0,100}\bbenefits\b.{0,60}\bfor (?:more )?(?:details|information)[.!]?',low):
        return 'benefits'
    if re.match(r'(?:champion|embody|uphold|embrace|exemplify|role model)\b', low) and re.search(
            r'\b(?:cultural principles|(?:company|corporate|organizational|core) values)\b', low):
        # Recruiting values are not evidence of work at the target employer.
        # Retain a mixed item that also assigns actual technical work.
        if not re.search(r'\b(?:implement|deploy|debug|test|automate|maintain)\w*\b', low):
            return 'values'
    if re.match(r"we(?:'re| are)\s+(?:hiring|seeking|looking for)\b", low) or (
            low.startswith('if you ') and re.search(r'\bwe want to hear from you\b', low)):
        if re.search(r"\b(?:who(?: will| can)?|to|you(?:'ll| will))\s+"
                     r"(?:build|design|develop|test|deploy|implement|architect|maintain|automate|debug|optimi[sz]e|ship|operate)\b", low):
            return None
        return 'role_summary'
    if re.match(r"you\s+(?:want to\b|believe\b|are\s+(?:a\s+)?(?:life[- ]long learner|team player)\b|"
                r"are passionate\b|care deeply\b)", low):
        return 'values'
    return None


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_ABBREVIATION = re.compile(r"(?i)(?:\be\.g\.|\bi\.e\.|\bvs\.|\bapprox\.)$|\bu\.s\.$")


def sentences(text: str) -> list[str]:
    """The sentences of each line, as written. A semicolon does not end a sentence: it often joins a duty to the
    requirement that explains it.

    Args:
        text: Posting text or one posting item.

    Returns:
        The non-empty sentences in order.
    """
    out: list[str] = []
    for line in text.splitlines():
        parts: list[str] = []
        for part in _SENTENCE_END.split(line.strip()):
            previous = parts[-1] if parts else ''
            abbreviation = _ABBREVIATION.search(previous)
            # "U.S." can also end a sentence, so it only joins what visibly continues.
            if abbreviation and (abbreviation[0].lower() != 'u.s.' or re.match(r'[a-z0-9$£€]', part)):
                parts[-1] = f'{previous} {part}'
            elif part:
                parts.append(part)
        out += parts
    return out


# --- pay ranges ---------------------------------------------------------------------------------------------

_CURRENCY = r'(?:US\$|CA\$|C\$|AU\$|A\$|[$£€]|\b(?:USD|CAD|GBP|EUR|AUD)\b)'
_PAY_NUMBER = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?'
_PAY_RANGE = re.compile(
    rf'(?P<c1>{_CURRENCY}\s*)?(?P<lo>{_PAY_NUMBER})(?P<k1>[kK]\b)?(?P<s1>\s*{_CURRENCY})?'
    rf'(?P<sep>\s*(?:[-–—]|\bto\b|\band\b)\s*)'
    rf'(?P<c2>{_CURRENCY}\s*)?(?P<hi>{_PAY_NUMBER})(?P<k2>[kK]\b)?(?P<s2>\s*{_CURRENCY})?')
_TOTAL_PAY = re.compile(
    r'(?i)\b(?:total (?:target |annual |annualized )?(?:cash|compensation|comp|pay|earnings|salary)(?: compensation)?|'
    r'total rewards range|target total (?:cash|compensation|pay|earnings)|combined|on[- ]target (?:earnings|pay)|ote\b|'
    r'(?<!not )(?:inclusive of|including)\b[^.;]{0,60}?\b(?:variable|bonus|incentive|commission)\w*|'
    r'base(?: salary| pay)?\s*(?:\+|plus|and)\s*(?:target(?:ed)? )?(?:variable|bonus|commission|incentive)\w*)')
_BASE_PAY = re.compile(r'(?i)\b(?:base[- ](?:annual )?(?:salary|pay|compensation|wage|rate|range)|(?:salary|pay) base)\b')
_OTHER_MONEY = re.compile(r'(?i)\b(?:bonus\w*|commission\w*|incentives?|equity|variable|allowance|stipend|total|budgets?|revenue)\b')
_PAY_WORD = re.compile(r'(?i)\b(?:salary|salaries|pay|compensation|wages?|earnings|ote|hourly rate)\b')
_PERIODS = (('year', r'\b(?:annual(?:ly|ized)?|yearly|per year|a year|per annum)\b|/\s*(?:year|yr)\b'),
            ('month', r'\b(?:monthly|per month|a month)\b|/\s*(?:month|mo)\b'),
            ('hour', r'\b(?:hourly|per hour|an hour)\b|/\s*(?:hour|hr)\b'))
# where the words after one range stop and the words leading to the next begin
_CLAUSE_BREAK = re.compile(r'(?i)[;,.]|\b(?:and|while|but|plus|with|or)\b')


@dataclass
class StatedPay:
    """One pay range as the posting writes it. Unknown currency, period or basis stays None."""

    low: float
    high: float
    raw: str
    currency: str | None
    period: str | None
    basis: Literal["base", "total"] | None
    dollar: bool  # written with a bare "$", which does not say which dollar


def _currency_code(mark: str) -> str | None:
    mark = mark.strip().upper()
    return {'US$': 'USD', 'CA$': 'CAD', 'C$': 'CAD', 'AU$': 'AUD', 'A$': 'AUD', '£': 'GBP', '€': 'EUR',
            'USD': 'USD', 'CAD': 'CAD', 'GBP': 'GBP', 'EUR': 'EUR', 'AUD': 'AUD'}.get(mark)


def _basis(context: str) -> str | None:
    """Which pay the words leading to a range name. Total wording that follows or covers "base" wins."""
    context = context.rsplit(';', 1)[-1]
    total = max((m.end() for m in _TOTAL_PAY.finditer(context)), default=None)
    base = max((m.start() for m in _BASE_PAY.finditer(context)), default=None)
    if total is not None and (base is None or total > base):
        return 'total'
    return 'base' if base is not None else None


def pay_ranges(text: str) -> list[StatedPay]:
    """Money ranges the text states as pay, each labelled only by the words of its own sentence.

    A range needs a currency mark, and either pay wording or a pay period near it. Nothing is carried from another
    sentence or line, and numbers in forms that cannot be read safely (millions, "50.000") are left out.

    Args:
        text: The posting text.

    Returns:
        Every such range in order, repeats included.
    """
    found: list[StatedPay] = []
    for sentence in sentences(text):
        hits = [m for m in _PAY_RANGE.finditer(sentence)
                if any(m[g] for g in ('c1', 's1', 'c2', 's2'))
                and (m['sep'].strip().lower() != 'and' or re.search(r'(?i)\bbetween\s*$', sentence[:m.start()]))]
        first_here = len(found)
        for i, m in enumerate(hits):
            raw = m[0].strip()
            after_all = sentence[m.end():]
            if (re.search(r'\d\.\d{3}(?!\d)', raw) or re.search(r'\d[ \xa0.,]$', sentence[:m.start()])
                    or re.match(r'(?i)(?:[ \xa0]\d{3}\b|[.,]\d|\s*(?:million|billion|mn|bn|m|b)\b)', after_all)):
                continue
            low, high = (float(m[g].replace(',', '')) for g in ('lo', 'hi'))
            if m['k1'] or (m['k2'] and low < 1000):
                low *= 1000
            if m['k2']:
                high *= 1000
            if not 0 < low <= high:
                continue
            between = sentence[hits[i - 1].end() if i else 0:m.start()]
            before = between
            if i and (first_break := _CLAUSE_BREAK.search(between)):
                before = between[first_break.end():]
            after = sentence[m.end():hits[i + 1].start() if i + 1 < len(hits) else len(sentence)]
            after = _CLAUSE_BREAK.split(after, maxsplit=1)[0]
            basis = _basis(before)
            if basis is None:  # "$1 - $2 base salary", "$1 - $3 total compensation"
                basis = ('total' if _TOTAL_PAY.search(after) else
                         'base' if _BASE_PAY.search(after) or re.match(r'(?i)\W*base\b', after) else None)
            # "base salary is $1 - $2 in one city and $3 - $4 in another": the same sentence lists ranges of one kind
            if (basis is None and len(found) > first_here and found[-1].basis
                    and not _OTHER_MONEY.search(f'{between} | {after}')):
                basis = found[-1].basis
            period = next((name for name, pattern in _PERIODS if re.search(pattern, f'{before} | {after}', re.I)), None)
            if basis is None and period is None and not _PAY_WORD.search(sentence):
                continue
            marks = [m[g].strip() for g in ('c1', 's1', 'c2', 's2') if m[g]]
            codes = {code for mark in marks if (code := _currency_code(mark))}
            if not codes and '$' in marks:  # a code the same sentence states for its "$"
                codes = set(re.findall(r'\b(?:USD|CAD|AUD)\b', sentence))
            if len(codes) > 1:
                currency = None
            else:
                currency = next(iter(codes), None)
            found.append(StatedPay(low, high, raw, currency, period, basis, '$' in marks))
    return found


def blocks(page: Page, *, html: str | None = None, selector: str | None = None) -> list[Block]:
    raw = page.evaluate(_BLOCKS_JS, {"html": html, "sel": selector})
    return promote_colon_headings([Block(b["k"], b["t"]) for b in raw])


def promote_colon_headings(bs: list[Block]) -> list[Block]:
    """A short line ending in ':' right before a bullet list is a heading ("What we need to see:")."""
    out = []
    for i, b in enumerate(bs):
        nxt = bs[i + 1] if i + 1 < len(bs) else None
        if b.kind == "p" and b.text.endswith(":") and len(b.text) <= 100 and nxt is not None and nxt.kind == "li":
            out.append(Block("h", b.text[:-1].strip()))
        else:
            out.append(b)
    return out


def render(bs: list[Block]) -> str:
    lines: list[str] = []
    for b in bs:
        if b.kind == "h":
            if lines and lines[-1] != "":
                lines.append("")
            lines += [b.text, ""]
        elif b.kind == "li":
            lines.append(f"- {b.text}")
        else:
            lines.append(b.text)
    return "\n".join(lines).strip() + "\n"


def sections(bs: list[Block]) -> list[Section]:
    """Group source blocks, recovering explicitly marked inline qualification lists.

    Some postings put their minimum and preferred lists in one paragraph. This
    classification view splits its written headings and spaced bullet markers;
    the captured blocks and verbatim text produced by render remain unchanged.
    """
    out = [Section("")]
    for b in bs:
        inline = list(re.finditer(
            r'(?i)\b((?:minimum|basic|required|preferred)\s+(?:qualifications|requirements))'
            r'\s*:?\s+(?=[-\u2022]\s+)', b.text)) if b.kind == 'p' else []
        if inline and not b.text[:inline[0].start()].strip():
            for i, match in enumerate(inline):
                stop = inline[i + 1].start() if i + 1 < len(inline) else len(b.text)
                body = b.text[match.end():stop].strip()
                parts = re.split(r'(\s+[-\u2022]\s+)', body[1:].strip())
                items = parts[:1]
                for separator, item in zip(parts[1::2], parts[2::2]):
                    if re.match(r'(?i)(?:or|alternatively|instead)\b', item) or re.search(r'(?i)\bor\s*$', items[-1]):
                        items[-1] += separator + item
                    else:
                        items.append(item)
                out.append(Section(match[1], [item.strip() for item in items if item.strip()]))
            continue
        if b.kind == "h":
            out.append(Section(b.text))
        elif b.kind == "li":
            out[-1].bullets.append(b.text)
        else:
            out[-1].paragraphs.append(b.text)
    return [s for s in out if s.heading or s.items]


# --- attachments --------------------------------------------------------------------------------------------

_ATTACH_HREF = re.compile(r"\.(pdf|docx?)(\?|#|$)", re.I)
_ATTACH_JD = re.compile(r"(?i)(job|position|role)[\s_-]*(description|posting|profile|spec)|\bjd\b|description")
_ATTACH_NOT = re.compile(r"(?i)terms|privacy|policy|eeo|equal[\s_-]*opportunity|benefit|handbook|cookie|accessib")


def attachment_links(page: Page, selector: str | None) -> list[tuple[str, str]]:
    """(absolute URL, link text) of job-description files linked from the posting."""
    links = page.evaluate(
        """(sel) => [...((sel && document.querySelector(sel)) || document).querySelectorAll('a[href]')]
                     .map(a => [a.href, (a.innerText || a.getAttribute('aria-label') || '').trim()])""",
        selector if selector not in (None, "body", "vision") else None,
    )
    out = []
    for href, text in links:
        name = f"{text} {href.rsplit('/', 1)[-1]}"
        if _ATTACH_HREF.search(href) and _ATTACH_JD.search(name) and not _ATTACH_NOT.search(name):
            out.append((href, text or href.rsplit("/", 1)[-1]))
    return list(dict.fromkeys(out))


def attachment_text(data: bytes, url: str) -> str:
    """Text of a PDF/DOCX/DOC as-is (layout kept for PDFs)."""
    if data[:4] == b"%PDF":
        with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
            f.write(data)
            f.flush()
            return subprocess.run(["pdftotext", "-layout", f.name, "-"], capture_output=True, text=True,
                                  timeout=60).stdout.strip()
    if data[:2] == b"PK":  # docx
        xml = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode("utf-8", "replace")
        xml = re.sub(r"</w:p>", "\n", xml)
        return re.sub(r"<[^>]+>", "", xml).strip()
    return ""  # legacy .doc and others: not converted (reported by the caller)


# --- section classification -----------------------------------------------------------------------------------

Category = Literal["basic_qualifications", "preferred_qualifications", "responsibilities", "values", "benefits",
                   "technical_skills", "role_summary", "company", "compensation", "other"]


class SectionLabel(BaseModel):
    index: int
    category: Category = Field(description="What this section of the job description is")


class SectionLabels(BaseModel):
    labels: list[SectionLabel]


CLASSIFY_PROMPT = """Label each section of a job description by what it contains (judge by the content, not only the
heading — companies use creative headings):
- basic_qualifications: required / minimum qualifications, "what you'll need", "you must have"
- preferred_qualifications: nice-to-have, preferred, bonus, "you might thrive if", "ideal candidate" extras
- responsibilities: duties, what you'll do, the role's day-to-day work
- values: traits, culture, "who you are", what they value (not hard requirements)
- benefits: perks, benefits, what they offer
- technical_skills: a list of technologies / tools / stack
- role_summary: overview/recruiting introduction in prose (including 'we are hiring' introductions);
  company: about the company; compensation: pay / salary text
- Motivational 'you want to ...' or 'you are a team player' text is values, even when it mentions software.
  Actual experience, qualifications and day-to-day duties retain their appropriate categories.
- other: anything else (legal/EEO text, how to apply, location notes)"""


def classify_sections(secs: list[Section], log=print) -> dict[int, str]:
    """index → category. Headings the rules recognise get fixed, repeatable labels; only the rest (creative
    headings, headless blocks with bullets) go to the fast model, which judges them by content."""
    from langchain_core.messages import HumanMessage, SystemMessage

    from jobagent import llm
    from jobagent.tools.scrape import classify_heading

    labels: dict[int, str] = {}
    ask: list[int] = []
    for i, s in enumerate(secs):
        rule = classify_heading(s.heading) if s.heading else None
        # prose-only sections under list-type headings ("Your role" paragraphs) go to the model instead
        if rule in ("responsibilities", "values", "basic_qualifications", "preferred_qualifications") and not s.bullets:
            rule = None
        if rule:
            labels[i] = rule
        elif s.bullets or (s.heading and s.items):
            ask.append(i)
        else:
            labels[i] = "other"
    if not ask:
        return labels
    lines = [f"{i}. heading: {secs[i].heading or '(none)'} — {len(secs[i].bullets)} bullets — sample: "
             f"{' | '.join(secs[i].items[:3])[:300]}" for i in ask]
    try:
        out = llm.structured(SectionLabels, "fast").invoke(
            [SystemMessage(CLASSIFY_PROMPT), HumanMessage("Sections:\n" + "\n".join(lines))])
        labels.update({l.index: l.category for l in out.labels if l.index in ask})
    except Exception as e:
        log(f"jd sections: model labelling failed ({type(e).__name__}); unlabelled sections kept as 'other'")
    for i in ask:
        labels.setdefault(i, "other")
    return labels
