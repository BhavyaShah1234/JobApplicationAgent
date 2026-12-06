"""Scrape a job posting into a JobDescription, learning per-portal notes as it goes.

Pipeline: navigate (backoff + challenge hand-off) → schema.org JobPosting JSON-LD if present → the main text
block (remembered selector first, then known candidates) → vision fallback if the text is too thin →
LLM extraction into JobDescription (copy facts, never invent) → jd.json / jd.md + a `jobs` row.
"""

import base64
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from html import unescape
from pathlib import Path
from urllib.parse import urljoin, urlparse

from langchain_core.messages import HumanMessage, SystemMessage
from playwright.sync_api import Page

from jobagent.log import with_context
from jobagent.clock import with_today
from jobagent import db, llm
from jobagent.config import get_settings
from jobagent.state import JobDescription, PayRange
from jobagent.tools import availability, challenge, jdtext
from jobagent.tools.hitl import Hitl
from jobagent.tools.memory import PortalMemory, portal_key

# Where the description usually lives, per portal family (tried after the remembered selector).
CANDIDATE_SELECTORS = [
    '.iCIMS_JobContent',                                  # iCIMS's published job document, often inside its branding shell
    '[data-automation-id="jobPostingDescription"]',        # Workday
    ".job__description", "#content .job-post", "#app_body",  # Greenhouse
    ".posting-page", ".section-wrapper.page-full-width",     # Lever
    '[class*="ashby-job-posting-right-pane"]', '[class*="_descriptionText"]',  # Ashby
    "#job-detail-body", ".job-detail", "#job-description", ".job-description", '[class*="jobDescription"]',
    "article", "main", '[role="main"]',
]
MIN_TEXT = 800          # below this, the page text is too thin to trust
MAX_LLM_CHARS = 24_000


def posting_document(page: Page, source_url: str):
    """Read the visible same-job iCIMS content frame rather than its branding shell.

    This only selects an already loaded, published document. It never navigates,
    opens an arbitrary iframe, or treats another requisition as this posting.
    A visible but mismatched/ambiguous content frame stops extraction rather
    than letting the model manufacture a description from the outer footer.
    """
    requested = re.search(r'/jobs?/(\d+)(?:/|$)', urlparse(source_url).path)
    if not requested:
        return page
    documents = []
    visible_content = 0
    for frame in getattr(page, 'frames', ()):
        if frame == getattr(page, 'main_frame', None):
            continue
        known_content = False
        try:
            known_content = frame.name == 'icims_content_iframe'
            element = frame.frame_element()
            known_content = known_content or element.get_attribute('id') == 'icims_content_iframe'
            if not known_content:
                continue
            if not element.is_visible():
                continue
            visible_content += 1
            parsed = urlparse(frame.url)
            host = (parsed.hostname or '').lower()
            actual = re.fullmatch(r'/jobs/(\d+)/(?:[^/]+/)?job/?', parsed.path)
            if (parsed.scheme == 'https' and (host == 'icims.com' or host.endswith('.icims.com')) and
                    actual and actual[1] == requested[1]):
                documents.append(frame)
        except Exception:
            if known_content:
                raise ValueError('The embedded posting document could not be read; extraction stopped') from None
            continue
    if len(documents) == 1 and visible_content == 1:
        return documents[0]
    if visible_content:
        raise ValueError('The embedded posting document is missing, mismatched or ambiguous; extraction stopped')
    return page

EXTRACT_PROMPT = """You extract job postings into a schema. Rules:
- Copy facts from the posting; never invent or infer pay, locations, sponsorship or requirements that aren't stated.
- Unknown → null or an empty list.
- title: use the exact posting heading, retaining seniority and level/grade numbers; do not shorten it to a generic title in the description.
- One list item per bullet/requirement, lightly trimmed, keeping the posting's wording.
- technical_skills: concrete technologies, languages, frameworks, tools and platforms named anywhere in the posting.
- Separate basic/minimum/required qualifications from preferred/nice-to-have ones as the posting does.
- A conditional duty ("if acting as ..., will ...") is a duty, not a preferred qualification.
- pay_range is the base pay range when the posting separates it from a total/combined one.
- responsibilities contain actual work, not recruiting introductions; put role descriptions in role_summary.
- Put motivational/culture statements in values, not qualifications just because they mention technologies.
- company: the employer's brand name as people know it ("NVIDIA", "General Mills"), never a legal entity,
  subsidiary code or payroll name ("2100 NVIDIA USA", "Genl Mills India P")."""


@dataclass
class ScrapeResult:
    jd: JobDescription
    job_id: str
    out_dir: Path
    portal: str
    used_memory: bool
    selector: str | None
    text_chars: int
    via_vision: bool


def _jsonld_jobposting(page: Page) -> dict | None:
    blocks = page.eval_on_selector_all('script[type="application/ld+json"]', "els => els.map(e => e.textContent)")
    for raw in blocks:
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue
        for item in data if isinstance(data, list) else [data, *data.get("@graph", [])] if isinstance(data, dict) else []:
            if isinstance(item, dict) and "JobPosting" in str(item.get("@type", "")):
                return item
    return None


def _jsonld_text(posting: dict) -> str:
    """Flatten the useful JSON-LD fields into text the LLM (and the length check) can use."""
    desc = re.sub(r"<[^>]+>", "\n", unescape(str(posting.get("description", ""))))
    desc = re.sub(r"\n\s*\n+", "\n", desc).strip()
    hints = {k: posting.get(k) for k in ("title", "datePosted", "validThrough", "employmentType", "identifier",
                                          "hiringOrganization", "jobLocation", "jobLocationType", "baseSalary",
                                          "applicantLocationRequirements") if posting.get(k)}
    return f"[schema.org JobPosting fields]\n{json.dumps(hints, default=str)[:3000]}\n\n[description]\n{desc}"


def jsonld_locations(posting: dict) -> list[str]:
    places = posting.get("jobLocation") or []
    out = []
    for place in places if isinstance(places, list) else [places]:
        addr = place.get("address", {}) if isinstance(place, dict) else {}
        if isinstance(addr, str):
            out.append(addr)
            continue
        parts = [addr.get(k) for k in ("addressLocality", "addressRegion", "addressCountry")]
        parts = [p.get("name") if isinstance(p, dict) else p for p in parts]
        if text := ", ".join(p for p in parts if p):
            out.append(text)
    if not out and "TELECOMMUTE" in str(posting.get("jobLocationType", "")).upper():
        out.append("Remote")
    return list(dict.fromkeys(out))


def _fill_from_jsonld(jd: JobDescription, posting: dict) -> None:
    if not jd.locations:
        jd.locations = jsonld_locations(posting)
    if not jd.title and posting.get("title"):
        jd.title = str(posting["title"])
    org = posting.get("hiringOrganization")
    if not jd.company and isinstance(org, dict) and org.get("name"):
        jd.company = str(org["name"])


def _posting_headings(page: Page) -> list[str]:
    """Read visible primary headings outside a description-only selector.

    Nested secondary headings (often locations) are separate context, not part
    of the title. This does not alter the verbatim description saved in jd.txt.
    """
    return page.eval_on_selector_all('h1,[role=heading][aria-level="1"]', r'''es=>[
      ...new Set(es.filter(e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);
        return r.width>0&&r.height>0&&s.display!=='none'&&s.visibility!=='hidden'&&s.opacity!=='0';}).map(e=>{
        const text=(n,root=false)=>{
          if(n.nodeType===Node.TEXT_NODE)return n.textContent;
          if(n.nodeType!==Node.ELEMENT_NODE || (!root&&n.matches('h2,h3,h4,h5,h6,[role=heading]')))return '';
          const s=getComputedStyle(n);
          if(n.hidden||n.getAttribute('aria-hidden')==='true'||s.display==='none'||s.visibility==='hidden'||s.opacity==='0')return '';
          return [...n.childNodes].map(c=>text(c)).join(' ');
        };
        return text(e,true).replace(/\s+/g,' ').trim().slice(0,500);
      }).filter(Boolean))].slice(0,8)''')


def _retain_heading_grade(jd: JobDescription, headings: list[str]) -> None:
    """Restore an explicitly displayed grade when extraction kept only its base title."""
    normalize=lambda text:re.sub(r'\s+',' ',str(text)).strip().casefold()
    base=normalize(jd.title)
    if not base:return
    compatible=[h for h in headings if re.fullmatch(re.escape(base)+r'\s+(?:[1-9]\d*|i{1,3}|iv|v|vi{1,3}|ix|x)',normalize(h))]
    if len(compatible)==1:jd.title=compatible[0]


def _best_text(page: Page, remembered: str | None) -> tuple[str | None, str]:
    """Return (selector, text) of the richest visible block, trying the remembered selector first."""
    # This published layout keeps recommendations beside the complete posting.
    # A cached broad container must not make rotating other-job cards part of
    # extraction context or exact-text ATS fingerprint. Require the own headings.
    own='#job-detail-body .content'
    try:
        narrow=page.locator(own)
        if (narrow.count()==1 and narrow.is_visible() and
                not narrow.evaluate("e=>!!e.closest('[hidden],[aria-hidden=true]')")):
            headings={h.strip().casefold() for h in narrow.locator('h2,h3').all_text_contents()}
            text=narrow.inner_text(timeout=3000).strip()
            if ('description' in headings and {'basic qualifications','preferred qualifications'} & headings
                    and len(text)>=MIN_TEXT):
                return own,text
    except Exception:
        pass  # an absent/changed layout falls back to the ordinary selector search
    tried = ([remembered] if remembered else []) + [s for s in CANDIDATE_SELECTORS if s != remembered]
    best: tuple[str | None, str] = (None, "")
    for sel in tried:
        loc = page.locator(sel)
        if not loc.count():
            continue
        try:
            text = loc.first.inner_text(timeout=3_000).strip()
        except Exception:
            continue
        if sel == remembered and len(text) >= MIN_TEXT:
            return sel, text  # the notes still hold: no need to search
        if len(text) > len(best[1]) * 1.15:  # prefer the earlier (more specific) selector unless clearly richer
            best = (sel, text)
    if len(best[1]) < MIN_TEXT:
        body = page.locator("body").inner_text(timeout=5_000).strip()
        if len(body) > len(best[1]):
            best = ("body", body)
    return best


# A mandatory experience heading establishes requirement strength even when its
# following bullets are technology names and a model calls the section a stack.
EXPERIENCE_SCOPE = (r'\bexperience(?:\s+(?:described|outlined|listed|mentioned)\s+above)?\s+'
                    r'must\s+(?:be\s+in|include|involve)\b')

# Heading → JD list. First match wins; order matters ("preferred qualifications" before "qualifications").
SECTION_RULES = [
    ("preferred_qualifications", re.compile(r"(?i)prefer|nice[- ]to[- ]have|bonus|plus\b|ideal(ly)?|desired|stand out|"
                                            r"thrive|(great|good|strong) fit")),
    ("basic_qualifications", re.compile(r"(?i)minimum|basic|require|must[- ]have|qualifications|need to see|" + EXPERIENCE_SCOPE + r"|"
                                        r"what you('ll)? (need|bring)|you (have|bring)|skills (and|&) experience")),
    ("responsibilities", re.compile(r"(?i)responsib|what you('ll| will)? (be )?do(ing)?\b|your role|the role|in this role|"
                                    r"day[- ]to[- ]day|you will|key duties|duties|what you('ll| will) work on")),
    ("benefits", re.compile(r"(?i)benefit|perks|we offer|compensation (and|&) benefits|what we offer|you('ll)? enjoy")),
    ("technical_skills", re.compile(r"(?i)technolog(y|ies)( we use)?|tech stack|our stack|tools (we use|and technologies)")),
    ("values", re.compile(r"(?i)who you are|about you|we('re| are) looking for|what we look for|our values|"
                          r"what we value|traits")),
]


def classify_heading(heading: str) -> str | None:
    heading = heading.replace("\u2019", "'").replace("\u2018", "'")  # "What you’ll be doing"
    for field_name, pattern in SECTION_RULES:
        if pattern.search(heading):
            return field_name
    return None


def _section_item_category(category: str | None, heading: str, text: str) -> str | None:
    """Retain explicit candidate qualifications under a mixed, personal heading.

    Recruiting headings such as "who you are" also introduce experience and
    skills. Their culture label must not erase those verbatim requirements.
    Motivational items and explicit company-values sections keep their label.
    """
    heading = heading.casefold().replace('\u2019', "'")
    if category in ('responsibilities', 'basic_qualifications', 'preferred_qualifications') and jdtext.success_milestone(text):
        return 'values'
    if category != 'values' or not re.search(
            r"\b(?:who you are|about you|we(?:'re| are) looking for|what we look for)\b", heading):
        return category
    if jdtext.non_experience_category(text) in ('values', 'benefits', 'role_summary'):
        return category
    capability = re.search(
        r"(?i)^\s*(?:(?:you\s+)?(?:have|has)\s+(?:led|built|shipped|launched|maintained)\b|"
        r"(?:(?:you\s+)?are|is)\s+comfortable\s+(?:working|building|developing|with)\b|"
        r"(?:has|have)\s+(?:excellent|strong|effective)\s+(?:written\s+and\s+verbal\s+)?communication\s+skills\b)", text)
    if not (_states_qualification(text, 'basic_qualifications') or capability):
        return category
    return 'preferred_qualifications' if _MIXED.search(text) else 'basic_qualifications'


def _sections(page: Page, selector: str | None) -> list[dict]:
    """Bullets on the page, each with the nearest heading above it (h1-h6, or a bold/strong lead line)."""
    return page.evaluate(
        r"""(sel) => {
            const root = (sel && sel !== 'body' && sel !== 'vision' && document.querySelector(sel)) || document.body;
            const isHeading = el => /^H[1-6]$/.test(el.tagName) ||
                ((el.tagName === 'STRONG' || el.tagName === 'B') && (el.innerText || '').trim().length < 80) ||
                (el.tagName === 'P' && el.children.length === 1 && /^(STRONG|B)$/.test(el.children[0].tagName) &&
                 (el.innerText || '').trim().length < 80);
            const out = []; let heading = '';
            const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
            for (let el = walker.currentNode; el; el = walker.nextNode()) {
                if (isHeading(el) && !el.closest('li')) heading = (el.innerText || '').trim().replace(/:$/, '');
                else if (el.tagName === 'LI') {
                    const t = (el.innerText || '').trim().replace(/\s+/g, ' ');
                    if (t && !el.querySelector('li')) out.push({heading, text: t});
                }
            }
            return out;
        }""",
        selector,
    )


def apply_sections(jd: JobDescription, bullets: list[dict]) -> list[str]:
    """Replace JD lists with the page's own bullets wherever their heading is recognised. Returns unmapped headings."""
    grouped: dict[str, list[str]] = {}
    unmapped: list[str] = []
    for b in bullets:
        field_name = _section_item_category(
            classify_heading(b["heading"]) if b["heading"] else None, b["heading"], b["text"])
        if field_name:
            items = grouped.setdefault(field_name, [])
            if b["text"] not in items:
                items.append(b["text"])
        elif b["heading"] and b["heading"] not in unmapped:
            unmapped.append(b["heading"])
    for field_name, items in grouped.items():
        setattr(jd, field_name, items)
    # Lists the page didn't cover keep the model's version, minus items the model misfiled there that
    # are really page bullets of another list (e.g. Lever's "What We Value" also put under preferred).
    page_items = {_norm_item(t) for items in grouped.values() for t in items}
    for field_name in ("responsibilities", "basic_qualifications", "preferred_qualifications", "values", "benefits"):
        if field_name not in grouped:
            setattr(jd, field_name, [t for t in getattr(jd, field_name) if _norm_item(t) not in page_items])
    return unmapped


def completeness_problems(jd: JobDescription, secs: list, labels: dict[int, str], jd_text: str, page_text: str) -> list[str]:
    """Checks that don't trust the model's own labels."""
    problems = []
    reqs = len(jd.basic_qualifications) + len(jd.preferred_qualifications)
    labelled = sum(jdtext.non_experience_category(t) is None and not _BOILERPLATE.search(t)
                   for i, s in enumerate(secs) for t in s.items
                   if _section_item_category(labels.get(i) or classify_heading(s.heading), s.heading, t) in
                   ("basic_qualifications", "preferred_qualifications"))
    if labelled and reqs < labelled:
        problems.append("requirement items from the job description")
    # independent signal: heading rules see a requirements section, but nothing ended up in the lists
    if not reqs and any(classify_heading(s.heading) in ("basic_qualifications", "preferred_qualifications")
                        for s in secs if s.heading and s.items):
        problems.append("requirements (a requirements heading exists)")
    if not reqs and not jd.responsibilities:
        problems.append("both responsibilities and qualifications")
    if len(page_text) >= 2 * MIN_TEXT and len(jd_text) < 0.5 * len(page_text):
        problems.append(f"jd.txt looks short ({len(jd_text)} of {len(page_text)} page chars)")
    return problems


def _chars(blocks: list) -> int:
    return sum(len(b.text) for b in blocks)


def choose_source(dom: list, ld: list) -> list:
    """Pick the fuller copy of the job description. The page's own description element keeps the headings and
    is preferred unless it's clearly thinner: JSON-LD descriptions are often just an overview (Cafe Valley) or
    lose heading markup (Lever)."""
    if not ld:
        return dom
    if not dom:
        return ld
    dom_heads, ld_heads = sum(b.kind == "h" for b in dom), sum(b.kind == "h" for b in ld)
    if _chars(dom) >= 0.8 * _chars(ld) or (dom_heads > ld_heads and _chars(dom) >= 0.6 * _chars(ld)):
        return dom
    return ld


LIST_CATEGORIES = ("basic_qualifications", "preferred_qualifications", "responsibilities", "values", "benefits",
                   "technical_skills")


def apply_labeled(jd: JobDescription, secs: list, labels: dict[int, str]) -> None:
    """Fill JD lists with the items of the sections labelled for them, verbatim and in order. Lists no section
    covers keep the model's version, minus items that are really another section's (misfiled)."""
    grouped: dict[str, list[str]] = {}
    for i, sec in enumerate(secs):
        cat = labels.get(i)
        if (cat == 'technical_skills' or re.search(EXPERIENCE_SCOPE,sec.heading or '',re.I)) and (qualification := classify_heading(sec.heading or '')) in (
                'basic_qualifications','preferred_qualifications'):
            # Explicit qualifications do not stop being requirements because
            # their bullets name technologies. Keep the extracted stack too.
            if cat=='technical_skills':grouped.setdefault('technical_skills', [])
            cat = qualification
            labels[i]=cat  # grounding/completeness must see the same explicit heading decision
        if cat in LIST_CATEGORIES:
            grouped.setdefault(cat, [])
            items = ([sec.heading] if cat in ('basic_qualifications','preferred_qualifications') and
                     re.search(r'(?i)\bexperience must (?:include|involve)\b', sec.heading) else []) + sec.items
            for text in items:
                item_cat = _section_item_category(cat, sec.heading, text)
                corrected = (jdtext.non_experience_category(text) if cat in
                             ('responsibilities','basic_qualifications','preferred_qualifications') else None) or item_cat
                items = grouped.setdefault(corrected, [])
                if text not in items:items.append(text)
    if "technical_skills" in grouped:  # keep skills the model found elsewhere in the text too
        grouped["technical_skills"] += [s for s in jd.technical_skills if s not in grouped["technical_skills"]]
    for cat, items in grouped.items():
        if cat == 'role_summary':
            jd.role_summary = jd.role_summary or ' '.join(items)[:1500]
        else:setattr(jd, cat, items)
    page_items = {_norm_item(t) for items in grouped.values() for t in items}
    for cat in LIST_CATEGORIES:
        # technical_skills is an index over the whole posting: a skill that is also a requirement bullet
        # ("Java;") is not misfiled.
        if cat not in grouped and cat != 'technical_skills':
            setattr(jd, cat, [t for t in getattr(jd, cat) if _norm_item(t) not in page_items])
    if not jd.role_summary:
        summary = next((" ".join(s.paragraphs) for i, s in enumerate(secs) if labels.get(i) == "role_summary"), "")
        jd.role_summary = summary[:1500] or None


# --- grounding the extracted lists in the posting's own text (step 7 audit, 2026-11-29) ------------------------------------

_BULLET = re.compile(r"^\s*(?:[-\u2013\u2014\u2022*\u00b7\u25aa\u25cf\u25e6]|\(?\d{1,2}[.)])\s+")
# Legal-disclaimer SENTENCE shapes only. Real duties that mention the same topics ("Implement E-Verify compliance checks",
# "Build pay transparency reporting") are work, not boilerplate, and stay.
_BOILERPLATE = re.compile(
    r"(?i)\b(?:is|are|as) an? (?:proud )?(?:equal (?:employment )?opportunity|eeo|affirmative action)"
    r"(?:\s*(?:/|and)\s*(?:affirmative action|equal opportunity))? employer\b|"
    r"\b(?:does|do|will) not discriminate (?:against|on the basis|based on|in employment)\b|"
    r"\ball qualified applicants (?:will )?receive consideration\b|"
    r"\bwithout regard to (?:their )?(?:race|colou?r|religion|creed|sex|age|national origin|disability|veteran)\b|"
    r"\bparticipates? in (?:the )?e-?verify\b|"
    r"\bpay transparency non-?discrimination (?:provision|policy)\b|"
    r"\bif you (?:have a disability and )?(?:need|require) (?:an? )?(?:reasonable |workplace )?accommodation\b|"
    r"\bknow your rights\b")
_NEGATION = re.compile(r"(?i)\b(?:not|never|no|without|don't|doesn't|isn't|aren't|won't|do not|does not|is not|are not)\b")
_MIXED = re.compile(r"(?i)\b(?:preferred|nice[- ]to[- ]have|(?:is |are )?a plus|bonus|desired|ideally)\b")
# Wording that makes a sentence a requirement even when the posting lists it among duties.
_QUAL_CUE = re.compile(
    r"(?i)\b(?:\d+(?:\.\d+)?\+?\s*(?:years?|yrs)|experience[ds]?|proficien\w*|expertise|knowledge of|familiar\w*|degree|"
    r"bachelor\w*|master\w*|ph\.?\s?d|certif\w*|must|required|requirement|ability to|skilled|fluen\w*|understanding of)\b")
# "If acting as Scrum Master, will be responsible for ..." assigns a duty to some holders of the job; it asks nothing
# of an applicant.
_CONDITIONAL_DUTY = re.compile(
    r"(?i)^\W*(?:if|when)\s+(?:you(?:['’]re| are)?\s+)?(?:also\s+)?(?:acting|serving|working|assigned|selected)\s+"
    r"(?:as|to)\b[^.!?]{0,120}?,\s*(?:(?:you|they|the \w+)\s+)?(?:will|would|may|shall|must)\b")
_DUTY_PREFERENCE = re.compile(
    r"(?i)\b(?:preferred|nice[- ]to[- ]have|(?:is |are |would be )a (?:strong |big )?plus|a plus|bonus points|ideally)\b")
_AS_NEEDED = re.compile(r"(?i)\b(?:as|when|if|where) (?:required|requested|needed|necessary)\b")
# "Scrum Master" is a role and "master the codebase" a verb; "Master's", "Master of" and "master degree" stay cues.
_NOT_A_DEGREE = re.compile(r"(?i)\bscrum[ -]?masters?\b|\bmaster\b(?!['’]s| of\b| degree)")
_STOP = {"the", "and", "for", "with", "such", "including", "experience", "ability", "strong", "knowledge", "working",
         "work", "using", "use", "tools", "years", "year", "our", "your", "you", "are", "will", "have", "has", "who",
         "that", "this", "into", "from", "their", "them", "its", "other", "related", "relevant", "skills", "skill",
         "establishing", "developing", "building", "excellent", "good", "great", "proven", "solid", "deep", "hands",
         "practical", "demonstrated", "plus", "preferred", "required", "etc"}


def _words(text: str) -> set[str]:
    """Content words, cut to 7 characters so 'workflows' meets 'workflow' and 'collaborating' meets 'collaboration';
    a plural 's' is dropped first so 'ships' meets 'ship'."""
    words = (re.sub(r"(?<=[a-z]{3})s$", "", w) if not w.endswith("ss") else w for w in re.findall(r"[a-z0-9+#]+", text.lower()))
    return {w[:7] for w in words if len(w) > 2 and w not in _STOP}


def _support(item: str, source: str) -> float:
    """Share of the item's content words that the source sentence contains."""
    words = _words(item)
    return len(words & _words(source)) / len(words) if words else 0.0


def _full_norm(text: str) -> str:
    """Like _norm_item without its 120-character cut: for membership in a whole posting."""
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _affirms(value: str, line: str) -> bool:
    """The posting line supports this value, and does not negate it ("we do not value …")."""
    phrase, text = _full_norm(value), _full_norm(line)
    if phrase and phrase in text:
        before = text[:text.index(phrase)].split()[-5:]
        return not _NEGATION.search(" ".join(before))
    if _support(value, line) < 0.6:
        return False
    first = min((i for i, w in enumerate(text.split()) if w[:7] in _words(value)), default=0)
    return not _NEGATION.search(" ".join(text.split()[max(0, first - 5):first]))


def _states_qualification(sentence: str, category: str) -> bool:
    """This duty sentence itself asks something of the applicant ("as required" does not)."""
    text = _NOT_A_DEGREE.sub("", _AS_NEEDED.sub("", sentence))
    return bool(_QUAL_CUE.search(text) or category == "preferred_qualifications" and _DUTY_PREFERENCE.search(text))


def _same_pay(first: jdtext.StatedPay, second: jdtext.StatedPay) -> bool:
    return (first.low, first.high) == (second.low, second.high) and all(
        a is None or b is None or a == b for a, b in
        ((first.basis, second.basis), (first.currency, second.currency), (first.period, second.period)))


def ground_pay(jd: JobDescription, jd_text: str) -> list[str]:
    """Label the pay range from the posting's own sentences and keep every other stated range.

    A single stated base range becomes pay_range. Differing base ranges (by location or level) leave pay_range empty
    rather than choosing. A total/combined range is only ever pay_range with basis "total". Ranges without a basis
    leave the extracted pay_range alone. Currency and period come from the posting, or from an extraction that
    agrees with it; otherwise they stay unknown.

    Args:
        jd: The extracted description; pay_range and other_pay_ranges are updated.
        jd_text: The posting text. Without it nothing changes.

    Returns:
        Review flags ("flag: ...").
    """
    if not jd_text.strip():
        return []
    extracted = jd.pay_range
    if extracted:
        extracted.basis = None      # only the posting's text establishes it
    jd.other_pay_ranges = []
    stated: list[jdtext.StatedPay] = []
    for found in jdtext.pay_ranges(jd_text):
        if same := next((s for s in stated if _same_pay(s, found)), None):
            same.basis, same.currency, same.period = (same.basis or found.basis, same.currency or found.currency,
                                                      same.period or found.period)
        else:
            stated.append(found)
    if not stated:
        return []

    def agrees(pay) -> bool:
        """Whether there is an extracted range with the same bounds as this stated one."""
        return bool(extracted) and (extracted.min, extracted.max) == (pay.low, pay.high)

    dollar_agreed = bool(extracted and extracted.currency in ("USD", "CAD", "AUD")
                         and any(s.dollar and agrees(s) for s in stated))

    def as_range(pay, primary: bool = False) -> PayRange:
        """Convert a stated range, filling an unstated currency or period from the extraction only where allowed.

        Args:
            pay: A range read from the posting's text.
            primary: Whether it is the range chosen as pay_range.

        Returns:
            The range. A bare dollar amount takes the extracted dollar currency only if some stated dollar range
            matches the extraction's bounds and this one either matches too or is primary. An unstated period is
            taken only from an extraction with the same bounds.
        """
        currency = pay.currency
        if not currency and pay.dollar and (agrees(pay) and dollar_agreed or primary and dollar_agreed):
            currency = extracted.currency
        return PayRange(min=pay.low, max=pay.high, currency=currency,
                        period=pay.period or (extracted.period if agrees(pay) else None), raw=pay.raw, basis=pay.basis)

    def listed(ranges) -> str:
        """The ranges as one line for a review flag: each one's posting wording and basis."""
        return "; ".join(f"{s.raw} ({s.basis or 'basis not stated'})" for s in ranges)

    bases = [s for s in stated if s.basis == "base"]
    totals = [s for s in stated if s.basis == "total"]
    unlabelled = [s for s in stated if s.basis is None]
    chosen = None
    if bases:
        if len(bases) == 1 and not any((s.low,s.high)!=(bases[0].low,bases[0].high) for s in unlabelled):
            chosen = bases[0]
            reason = "base pay range used; the posting also states"
        else:
            jd.pay_range = None
            reason = "several base or ambiguous pay ranges, none chosen"
    elif totals:
        if len(totals) == 1 and not unlabelled:
            chosen = totals[0]
            reason = "only a total range is labelled, it is not base pay"
        else:
            jd.pay_range = None
            reason = "total pay ranges without a base range, none chosen"
    else:
        if extracted and not any(agrees(s) for s in stated):
            jd.pay_range = None
            jd.other_pay_ranges = [as_range(s) for s in stated]
            return [f"flag: pay: extracted amount does not match a stated range, none chosen: {listed(stated)}"]
        jd.other_pay_ranges = [as_range(s) for s in stated if not agrees(s)]
        if len(stated) > 1:
            return [f"flag: pay: several pay ranges are stated, check the extracted one: {listed(stated)}"]
        return []
    if chosen:
        jd.pay_range = as_range(chosen, primary=True)
    jd.other_pay_ranges = [as_range(s) for s in stated if s is not chosen]
    if chosen and chosen.basis == "base":
        rest = [s for s in stated if s is not chosen]
        return [f"flag: pay: {reason}: {listed(rest)}"] if rest else []
    return [f"flag: pay: {reason}: {listed(stated)}"]


def ground_lists(jd: JobDescription, secs: list, labels: dict[int, str], jd_text: str) -> list[str]:
    """Keep the extracted lists faithful to the posting; returns what was removed or changed, for the portal notes.

    - Literal bullet markers ("- ", "• ", "1. ") are removed from every list item.
    - Legal/EEO boilerplate never stays in a qualification or duty list.
    - A qualification the MODEL supplied (no page section was labelled for that list) is dropped when its only real source
      is a responsibility bullet that reads as work, not as a requirement: a duty is not a qualification.
      The test applies to the supporting sentences, not the whole paragraph around them, and a conditional duty
      ("if acting as ..., will ...") supports no preference.
    - Pay is labelled base or total from the posting's sentences, and further ranges are kept (ground_pay).
    - A value is kept only when one line of the posting supports it; company personality is not inferred.
    - "Member of Technical Staff" alone is a generic title, not a staff seniority.
    - A basic qualification that also says "preferred" / "a plus" is kept as written and flagged ("flag: …") for review.
    Page-labelled items, headless/unknown-heading text and duty lines that state a requirement are never removed.
    """
    removed: list[str] = []
    for cat in LIST_CATEGORIES:
        items = [_BULLET.sub("", t).strip() for t in getattr(jd, cat)]
        setattr(jd, cat, [t for t in dict.fromkeys(items) if t])
    for cat in ("basic_qualifications", "preferred_qualifications", "responsibilities"):
        # a list the model supplied may still hold the posting's success measures
        for t in [t for t in getattr(jd, cat) if jdtext.success_milestone(t)]:
            setattr(jd, cat, [other for other in getattr(jd, cat) if other != t])
            jd.values = list(dict.fromkeys([*jd.values, t]))
            removed.append(f"{cat}: success measure moved to values {t[:60]!r}")
        kept = [t for t in getattr(jd, cat) if not _BOILERPLATE.search(t) and
                not (cat!='responsibilities' and jdtext.non_experience_category(t)=='benefits')]
        removed += [f"{cat}: boilerplate {t[:60]!r}" for t in getattr(jd, cat) if t not in kept]
        setattr(jd, cat, kept)
    page_lists = {labels.get(i) for i, s in enumerate(secs) if s.items}
    sources = [(labels.get(i), text) for i, s in enumerate(secs) for text in s.items]
    for cat in ("basic_qualifications", "preferred_qualifications"):
        if cat in page_lists:
            continue          # verbatim page bullets: already the posting's own qualifications
        kept = []
        for item in getattr(jd, cat):
            duty, other, conditional = [], False, []
            for label, text in sources:
                if _support(item, text) < 0.6:
                    continue
                matched = [s for s in jdtext.sentences(text) if _support(item, s) >= 0.6]
                units = matched or [text]       # no single sentence carries it: judge the item as a whole
                hypothetical = [s for s in matched if _CONDITIONAL_DUTY.search(s)]
                conditional += hypothetical
                if cat == "preferred_qualifications" and hypothetical:
                    units = [s for s in units if s not in hypothetical or _DUTY_PREFERENCE.search(s)]
                    if not units:
                        continue
                if label == "responsibilities":
                    duty += units
                else:
                    other = True
            dropped_condition = cat == "preferred_qualifications" and bool(conditional)
            if (duty or dropped_condition) and not other and not any(_states_qualification(s, cat) for s in duty):
                removed.append(f"{cat}: converted from a duty {item[:60]!r}")
                continue
            if cat == "basic_qualifications" and conditional and not other:
                removed.append(f"flag: conditional requirement kept for review {item[:80]!r}")
            kept.append(item)
        setattr(jd, cat, kept)
    lines = [ln for ln in jd_text.splitlines() if ln.strip()]
    if lines and jd.values:
        kept = [v for v in jd.values if jdtext.non_experience_category(v)!='benefits' and
                any(_affirms(v, ln) for ln in lines)]
        removed += [f"values: unsupported {v[:60]!r}" for v in jd.values if v not in kept]
        jd.values = kept
    for item in jd.basic_qualifications:
        if _MIXED.search(item):
            # The posting mixes a requirement with a preference in one line (Arrive: "... C#/.Net and React experience
            # preferred"). Keep its wording as written; flag it so nobody reads the preferred part as required.
            removed.append(f"flag: mixed required/preferred wording kept for review {item[:80]!r}")
    title = re.sub(r"(?i)\bmember of (?:the )?technical staff\b", "", jd.title or "")
    if (str(jd.seniority or "").strip().lower() == "staff" and title != (jd.title or "")
            and not re.search(r"(?i)\bstaff\b", title)
            and not re.search(r"(?i)\bstaff[- ](?:level|engineer|software|scientist)\b", jd_text)):
        removed.append("seniority: 'staff' was only the generic title Member of Technical Staff")
        jd.seniority = None
    # Keep degree-dependent experience paths intact. A shorthand such as
    # "3 to 5 years" loses which degree requires which minimum. Only reuse
    # qualifications present in the captured source, never a model-only claim.
    alternatives = [item for item in jd.basic_qualifications
                    if re.search(r"(?i)\bbachelor\w*\b", item) and re.search(r"(?i)\bmaster\w*\b", item)
                    and re.search(r"(?i)\byears?\b", item)
                    and re.search(r"(?i)\b(?:alternatively|either|instead|or)\b", item)
                    and _full_norm(item) in _full_norm(jd_text)]
    if alternatives and jd.years_experience != "\n".join(alternatives):
        jd.years_experience = "\n".join(alternatives)
        removed.append("experience summary: retained the source degree-dependent alternatives")
    return removed + ground_pay(jd, jd_text)


def provenance(url: str, posting: dict | None, headings: list[str], header_text: list[str], jd_text: str,
               selector: str | None, review_flags: list[str] | None = None) -> dict:
    """What the structured fields can be checked against besides jd.txt: the page's JSON-LD JobPosting, its visible
    primary headings and the header/side panes some boards keep outside the description (Ashby's left pane: title,
    location, compensation). Saved as jd.source.json; jd.txt itself stays exactly the posting text."""
    import hashlib
    from datetime import UTC, datetime
    return {"source_url": url, "captured_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "content_selector": selector, "jd_txt_sha256": hashlib.sha256(jd_text.encode()).hexdigest(),
            "visible_headings": headings, "header_text": [t[:4000] for t in header_text if t.strip()][:6],
            "jsonld_jobposting": posting, "review_flags": review_flags or []}


def extraction_source(headings: list[str], header_text: list[str], posting: dict | None, jd_text: str) -> str:
    """What the extraction model reads: the posting's visible headings and header/side panes (title, location, pay that a
    description-only selector leaves out) as separate public metadata, then JSON-LD hints, then the posting text.
    jd.txt stays the posting text alone."""
    parts = []
    if headings:
        parts.append("[visible primary headings]\n" + json.dumps(headings))
    header = [t[:4000] for t in header_text if t.strip()][:6]
    if header:
        # capped so the posting text is never pushed past MAX_LLM_CHARS; the full capture is in jd.source.json
        parts.append("[visible posting header (public metadata, not part of the description)]\n" + "\n---\n".join(header)[:3000])
    if posting:
        parts.append(_jsonld_text(posting).split("[description]")[0].rstrip())
    parts.append(f"[job description]\n{jd_text}")
    return "\n\n".join(parts)


HEADER_PANES = ['[class*="ashby-job-posting-left-pane"]', ".posting-headline", ".posting-categories",
                '[data-automation-id="jobPostingHeader"]', '[data-automation-id="locations"]',
                '[data-automation-id="time"]', '#job-detail-body .sidebar .associations']


def _header_text(page: Page) -> list[str]:
    """Visible text of known header/side panes that a description-only selector leaves out (best effort). Hidden panes
    (no layout boxes, display:none, visibility:hidden, opacity 0, aria-hidden) are skipped."""
    out = []
    for sel in HEADER_PANES:
        try:
            text = page.eval_on_selector_all(sel, r"""es => es.filter(e => {
                if (!e.getClientRects().length || e.closest('[aria-hidden="true"],[hidden]')) return false;
                const s = getComputedStyle(e);
                return s.display !== 'none' && s.visibility !== 'hidden' && s.opacity !== '0';
              }).map(e => (e.innerText || '').trim()).filter(Boolean)""")
        except Exception:
            continue
        out += [re.sub(r"[ \t]+", " ", t) for t in text]
    return list(dict.fromkeys(out))


def _norm_item(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()[:120]


def _vision_text(page: Page) -> str:
    shot = page.screenshot(full_page=True)
    msg = llm.chat("vision").invoke([HumanMessage(content=[
        {"type": "text", "text": "Transcribe all the job posting text in this screenshot, keeping headings and "
                                 "bullets. Output only the text."},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(shot).decode()}},
    ])])
    return str(msg.content)


_URL_IDS = [
    re.compile(r"[?&](?:gh_jid|jobId|job_id|jid|opportunityId|req(?:uisition)?Id|id)=([A-Za-z0-9-]+)", re.I),
    re.compile(r"_((?:JR|R|REQ)?\d{5,}(?:-\d+)?)(?:[/?#]|$)", re.I),   # Workday ..._JR2026744
    re.compile(r"/jobs?/(\d{4,})(?:[/?#-]|$)", re.I),                    # /jobs/8130881, /jobs/10585694/slug
    re.compile(r"/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:[/?#]|$)", re.I),  # Lever/Ashby
    re.compile(r"-(\d{5,})/?(?:[?#]|$)"),                                # cafevalleyjobs.com/...-179452/
]


def job_id_for(url: str, jd: JobDescription | None = None) -> str:
    """A stable folder id from the URL (never from the model, whose req id can vary between runs)."""
    for pattern in _URL_IDS:
        if m := pattern.search(url):
            return m.group(1)[:60]
    return hashlib.sha1(url.encode()).hexdigest()[:10]


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "unknown"


def _pay_text(pay: PayRange) -> str:
    return f"{pay.raw} ({pay.basis} pay)" if pay.basis else str(pay.raw)


def save(jd: JobDescription, url: str,jd_text: str = "", source: dict | None = None) -> tuple[str, Path]:
    s = get_settings()
    from jobagent.execution.context import current
    scope = current()
    if scope is not None:
        # Resolve before touching artifacts or accepting an extracted redirect.
        # The managed task already owns its stable canonical posting row.
        with db.connect() as owned:
            db.ensure_job(owned, {**jd.model_dump(), 'source_url': url}, '')
    job_id = job_id_for(url, jd)
    out = s.outputs_dir / _slug(jd.company) / job_id
    out.mkdir(parents=True, exist_ok=True)
    (out / "jd.json").write_text(jd.model_dump_json(indent=2))
    if jd_text:  # the posting text exactly as written: what the ATS step submits
        (out / "jd.txt").write_text(jd_text)
    if source is not None:  # where the metadata fields came from (JSON-LD, headings, header panes); never merged into jd.txt
        (out / "jd.source.json").write_text(json.dumps(source, ensure_ascii=False, indent=1, default=str))
    md = [f"# {jd.title} — {jd.company}", "", f"- URL: {url}", f"- Locations: {', '.join(jd.locations) or '—'}",
          f"- Workplace / type / seniority: {jd.workplace_type or '—'} / {jd.employment_type or '—'} / {jd.seniority or '—'}",
          f"- Pay: {_pay_text(jd.pay_range) if jd.pay_range and jd.pay_range.raw else '—'}",
          *([f"- Other stated pay: {'; '.join(_pay_text(p) for p in jd.other_pay_ranges)}"] if jd.other_pay_ranges else []),
          f"- Sponsorship: {jd.visa_sponsorship or '—'}", "", jd.role_summary or "", ""]
    for title, items in (("Responsibilities", jd.responsibilities), ("Basic qualifications", jd.basic_qualifications),
                         ("Preferred qualifications", jd.preferred_qualifications),
                         ("Technical skills", jd.technical_skills), ("What they look for", jd.values)):
        if items:
            md += [f"## {title}", ""] + [f"- {i}" for i in items] + [""]
    (out / "jd.md").write_text("\n".join(md))
    conn = db.connect()
    confirmation = None
    with conn:
        from jobagent.tools import company_queue as C
        from jobagent.tools.jobqueue import employer_key
        cid = C.identity(conn, jd.company) if employer_key(jd.company or '') != 'unknown' else None
        if scope is not None:
            scope.assert_job(conn, db.ensure_job(conn, {**jd.model_dump(), 'source_url': url}, ''))
            if cid is not None:
                scope.assert_company(conn, cid)
            conn.execute("""UPDATE jobs SET job_id=?,company=?,title=?,location=?,portal=?,jd_json=?,jd_text=?,
                company_id=?,company_work_started=1,updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now')
                WHERE id=?""", (job_id,jd.company,jd.title,'; '.join(jd.locations),jd.portal,
                jd.model_dump_json(),jd_text,cid,scope.job_id))
            from jobagent.execution import store
            confirmation = store.confirm_company_reservation(conn, scope.attempt_id, scope.token, cid)
        else:
            conn.execute(
            "INSERT INTO jobs (url, job_id, company, title, location, portal, jd_json, jd_text, status, company_id, company_work_started) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'scraped', ?, 1) ON CONFLICT(url) DO UPDATE SET job_id=excluded.job_id, company_id=excluded.company_id, company_work_started=1, "
            "company=excluded.company, title=excluded.title, location=excluded.location, portal=excluded.portal, "
            "jd_json=excluded.jd_json, jd_text=excluded.jd_text, updated_at=strftime('%Y-%m-%dT%H:%M:%SZ', 'now')",
            (url, job_id, jd.company, jd.title, "; ".join(jd.locations), jd.portal, jd.model_dump_json(), jd_text, cid),
            )
    conn.close()
    if confirmation is not None:
        # An ordinary quota denial must not roll back the newly resolved
        # company/JD. Callers enforce require_company_reservation after save.
        (out / 'company-pacing.json').write_text(json.dumps({'version': 1, **confirmation}, indent=2))
    return job_id, out


def grounded_apply_url(page: Page, proposed: str | None, source_url: str) -> str:
    """Retain a deep application URL only when the posting actually exposes it.

    Extraction models can truncate a numeric requisition ID. The source posting
    is always a valid navigation starting point; the apply harness follows its
    real controls when no extracted link can be grounded.
    """
    base = getattr(page, 'url', '') or source_url
    allowed = {source_url, base}
    try:
        allowed.update(page.eval_on_selector_all('a[href]', r'''els => els.filter(a =>
          /^\s*(?:apply\b|start (?:your |an? )?application\b|i['’]?m interested\b)/i.test(
            (a.innerText || a.getAttribute('aria-label') || a.title || '').trim())
          ).map(a => a.href).filter(h => /^https:\/\//i.test(h))'''))
    except Exception:
        pass  # absent DOM evidence is not permission to trust a model's URL
    candidate = urljoin(base, proposed or '')
    return candidate if urlparse(candidate).scheme == 'https' and candidate in allowed else source_url


def scrape(page: Page, url: str, hitl: Hitl, log=print) -> ScrapeResult:
    portal = portal_key(url)
    memory = PortalMemory(portal)
    used_memory = memory.known
    if used_memory:
        log(f"scrape: {portal}: using notes (selector {memory.data['content_selector']!r}, "
            f"JSON-LD {memory.data['has_jsonld']}, settle {memory.data['settle_ms']} ms)")
    response = challenge.goto(page, url, hitl, log, wait_until="domcontentloaded")
    try:
        page.wait_for_load_state("networkidle", timeout=15_000)
    except Exception:
        pass
    page.wait_for_timeout(memory.data["settle_ms"])
    document = posting_document(page, url)
    if document is not page:
        log('scrape: reading the published same-job iCIMS content frame')
    posting = _jsonld_jobposting(document)
    # a closed / expired / removed posting stops here, before any model call (the caller records it)
    if gone := availability.check_page(document, response if hasattr(response, "status") else None, posting):
        gone.url = url
        raise gone
    selector, text = _best_text(document, memory.data["content_selector"])
    via_vision = False
    # jd.txt: the posting's description exactly as written (no model). The JSON-LD description is the cleanest
    # copy of the body when it's substantial; otherwise the page's description element.
    blocks = choose_source(
        dom=jdtext.blocks(document, selector=selector if selector not in (None, "vision") else "body") if text else [],
        ld=jdtext.blocks(document, html=unescape(str((posting or {}).get("description") or ""))) if posting else [],
    )
    jd_text = jdtext.render(blocks) if blocks else ""
    if len(jd_text) < MIN_TEXT and not posting:
        log(f"scrape: only {len(text)} chars of page text; reading the page with the vision model")
        text, selector, via_vision = _vision_text(page), "vision", True
        jd_text, blocks = text.strip() + "\n", []
        memory.note("page text too thin; needed the vision model")
    for href, label in jdtext.attachment_links(document, selector):
        try:
            got = page.request.get(href, timeout=60_000)
            attached = jdtext.attachment_text(got.body(), href) if got.ok else ""
        except Exception as e:
            attached, label = "", f"{label} (download failed: {type(e).__name__})"
        jd_text += f"\n[Attachment: {label}]\n{attached or '(could not convert this file to text)'}\n"
        if attached:
            blocks += [jdtext.Block("h", f"Attachment: {label}")] + [
                jdtext.Block("p", line.strip()) for line in attached.splitlines() if line.strip()]
        memory.note("postings can link the job description as a file")
    headings = _posting_headings(document)
    try:
        header = _header_text(document)
    except Exception:
        header = []
    source = extraction_source(headings, header, posting, jd_text)
    messages = [SystemMessage(with_today(EXTRACT_PROMPT)), HumanMessage(f"Posting URL: {url}\n\n{source[:MAX_LLM_CHARS]}")]
    # The fast model (~8x quicker, same quality in the benchmark) does the extraction; the large one is the
    # fallback when it errors or misses title/company/locations.
    try:
        jd = llm.structured(JobDescription, "fast").invoke(messages)
    except Exception as e:
        log(f"scrape: fast model failed ({type(e).__name__}); using the planner model")
        jd = None
    if jd is not None and posting:
        _fill_from_jsonld(jd, posting)  # cheap, exact fixes before paying for the large model
    if jd is None or not (jd.title and jd.company and jd.locations):
        jd = llm.structured(JobDescription, "planner").invoke(messages)
        memory.note("fast model missed core fields; planner model used")
    _retain_heading_grade(jd,headings)
    jd.source_url, jd.portal = url, portal
    proposed = jd.apply_url or (posting or {}).get('url') or url
    jd.apply_url = grounded_apply_url(document, proposed, url)
    if jd.apply_url != proposed:
        log('scrape: extracted application URL was not exposed by the posting; using the original posting URL')
    # Sections of jd.txt, labelled by the fast model (content, not just heading wording), fill the lists verbatim.
    secs = jdtext.sections(blocks)
    labels = jdtext.classify_sections(secs, log) if secs else {}
    apply_labeled(jd, secs, labels)
    grounding = ground_lists(jd, secs, labels, jd_text)
    for change in grounding:
        memory.note(f"grounding: {change}")
    unlabeled = [s.heading for i, s in enumerate(secs) if labels.get(i) == "other" and s.heading]
    if unlabeled:
        memory.note(f"sections labelled 'other': {', '.join(unlabeled[:5])}")
    missing = jd.missing_core() + completeness_problems(jd, secs, labels, jd_text, text)
    if missing:
        memory.note(f"extraction missed {', '.join(missing)} at {url}")
    if selector and selector not in ("body", "vision") and memory.data["content_selector"] != selector:
        memory.note(f"job description lives in `{selector}`")
    memory.record_visit(url, ok=not missing, content_selector=selector if selector not in ("vision",) else None,
                        has_jsonld=posting is not None)
    capture = provenance(url, posting, headings, header, jd_text, selector,
                         [c for c in grounding if c.startswith("flag:")])
    job_id, out = save(jd, url, jd_text, capture)
    if not missing:
        # Saving an incomplete/cached JD is not acceptance. Only this existing
        # complete-extraction boundary may stage new advisory source evidence.
        import sqlite3
        from jobagent.execution.context import current as managed_scope
        from jobagent.tools import company_skill_context
        try:
            company_skill_context.stage_accepted(out)
            if managed_scope() is None:
                company_skill_context.record_single(out)
        except (OSError, ValueError, sqlite3.Error) as exc:
            log(f"company skills: advisory source not recorded ({type(exc).__name__}); posting outcome is unchanged")
    log(f"scrape: {jd.title} @ {jd.company} → {out} ({'complete' if not missing else 'missing ' + ', '.join(missing)})")
    return ScrapeResult(jd, job_id, out, portal, used_memory, selector, len(jd_text), via_vision)


def already_scraped(url: str) -> JobDescription | None:
    row = db.connect().execute("SELECT jd_json FROM jobs WHERE url = ? AND jd_json IS NOT NULL", (url,)).fetchone()
    return JobDescription.model_validate_json(row[0]) if row else None


@dataclass
class BatchItem:
    url: str
    result: ScrapeResult | None = None
    cached: JobDescription | None = None
    error: str | None = None
    unavailable: str | None = None   # closed / expired / removed / already applied: skipped, not failed
    seconds: float = 0.0


def scrape_many(urls: list[str], hitl: Hitl, workers: int = 5, refresh: bool = False, log=print) -> list[BatchItem]:
    """Scrape postings in parallel. Public postings don't need the agent's signed-in profile, so each worker
    thread runs its own Chrome with a throwaway session (Playwright's sync API is per-thread). Postings already
    in the jobs table are skipped unless `refresh`."""
    import time
    from concurrent.futures import ThreadPoolExecutor

    from playwright.sync_api import sync_playwright

    from jobagent.config import get_settings

    s = get_settings()

    def one(url: str) -> BatchItem:
        # Browser opened and closed in this thread: Playwright's sync objects are bound to their thread.
        item, t0 = BatchItem(url), time.monotonic()
        try:
            if not refresh and (gone := availability.known(url)):
                item.unavailable = f"{gone.kind}: {gone.reason}"
                log(f"scrape: {url}: skipped, found unavailable before ({item.unavailable})")
            elif not refresh and (cached := already_scraped(url)):
                item.cached = cached
                folder = s.outputs_dir / _slug(cached.company) / job_id_for(url, cached)
                if not (folder / "jd.json").exists():
                    # read before, but its job folder is gone (deleted or moved): write it again from the jobs table
                    row = db.connect().execute("SELECT jd_text FROM jobs WHERE url = ?", (url,)).fetchone()
                    save(cached, url, (row[0] if row else "") or "")
                    log(f"scrape: {url}: already read; its folder was missing, written again to {folder}")
            else:
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(channel=s.chrome_channel or None, headless=s.headless,
                                                 args=["--window-size=1600,1000"])
                    try:
                        page = browser.new_context(viewport={"width": 1600, "height": 1000}).new_page()
                        item.result = scrape(page, url, hitl, log)
                    finally:
                        browser.close()
        except availability.Unavailable as gone:
            availability.mark(url, gone)
            item.unavailable = f"{gone.kind}: {gone.reason}"
            log(f"scrape: {url}: skipped, the posting can't be applied to ({item.unavailable})")
        except Exception as e:
            item.error = f"{type(e).__name__}: {str(e)[:200]}"
            log(f"scrape: {url} failed: {item.error}")
        item.seconds = time.monotonic() - t0
        return item

    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(urls)))) as pool:
        return list(pool.map(with_context(one), urls))
