"""Company research with sources: what the company does, mission, products, values, recent news.

Sources (no browser): web search for the official site, the site's own home / about / mission / values pages,
Wikipedia's summary API, and news search. The fast model writes the profile from those sources only; every claim
carries the ids of the sources it came from, and claims citing nothing (or a source that wasn't fetched) are
dropped. Profiles are cached in state/companies/<slug>.json/.md for CACHE_DAYS.

A company website is accepted either because its domain spells the employer's name exactly, or because that domain's
own home page identifies the employer (see `_site_evidence`). An applicant-tracking host is never a company website.
Caches written before these rules whose sources cannot be audited (uncited places, unbound alternate or third-party
citations) are refused; `jobagent research "<company>" --refresh` rebuilds them.
"""

import html
import json
import os
import re
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse

import httpx
from pydantic import BaseModel, Field

from jobagent.log import with_context
from jobagent.clock import with_today
from jobagent import db
from jobagent.config import get_settings

CACHE_DAYS = 7
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0 Safari/537.36"}
NOT_OFFICIAL = re.compile(
    r"(?i)(wikipedia|linkedin|glassdoor|indeed|ziprecruiter|crunchbase|bloomberg|facebook|instagram|twitter|x\.com|"
    r"youtube|reddit|yelp|zoominfo|dnb\.com|builtin|levels\.fyi|comparably|simplyhired|monster|careerbuilder|"
    r"wellfound|angel\.co|craft\.co|owler|forbes|reuters|yahoo|msn|cnbc|wsj|nytimes|bbb\.org|mapquest|"
    r"myworkdayjobs|greenhouse|lever\.co|ashbyhq|icims|ultipro|taleo|smartrecruiters)\."
)
ABOUT_LINK = re.compile(r"(?i)about|mission|values|who[- ]we[- ]are|our[- ]story|purpose|company|culture")
MAX_SOURCE_CHARS = 3500
RESEARCH_IDENTITY_VERSION = 2
RESEARCH_VALIDATION_VERSION = RESEARCH_IDENTITY_VERSION


class Claim(BaseModel):
    text: str = Field(description="One factual statement, in plain words")
    sources: list[int] = Field(description="Ids of the sources that state it")


class NewsItem(BaseModel):
    title: str
    date: str | None = None
    summary: str = Field(description="One sentence")
    sources: list[int]


class Cited(BaseModel):
    text: str = Field(max_length=200, description="One short factual sentence")
    sources: list[int] = Field(min_length=1, max_length=4, description="Ids of the sources that state it")


class Place(BaseModel):
    """A company location as its sources name it, resolved to a city."""
    name: str = Field(default="", max_length=80, description="What the company calls it: 'Corporate Headquarters', "
                                                           "'Main Campus', 'Innovation Center'; '' for the HQ itself")
    city: str = Field(max_length=60)
    state: str = Field(default="", max_length=40, description="State / province, e.g. 'Minnesota'")
    country: str = Field(default="", max_length=60)
    sources: list[int] = Field(default_factory=list, max_length=4, description="Ids of the sources that state it")


class ProfileDraft(BaseModel):
    """What the model fills in. Sent as an enforced JSON schema: maxItems/maxLength stop the fast model's repetition
    loops, and `sources` (minItems 1) makes citations structural — trailing '[n]' markers were sometimes forgotten."""

    name: str = Field(max_length=120, description="The company's brand name")
    what_they_do: list[Cited] = Field(min_length=1, max_length=4, description="What the company does / its business")
    mission: list[Cited] = Field(default_factory=list, max_length=4, description="Mission / purpose as they state it")
    products: list[Cited] = Field(min_length=1, max_length=6, description="Main products, services, brands")
    values: list[Cited] = Field(default_factory=list, max_length=6, description="Stated values / culture")
    facts: list[Cited] = Field(default_factory=list, max_length=6,
                               description="Only what fits nowhere above: HQ, size, founding year, locations")
    recent_news: list[Cited] = Field(default_factory=list, max_length=5,
                                     description="'YYYY-MM-DD title — one sentence', newest first, from (news) sources only")
    headquarters: Place | None = Field(None, description="Where the headquarters is (city, state, country), only "
                                                         "as a source states it")
    sites: list[Place] = Field(default_factory=list, max_length=6,
                               description="Other named sites (campus, R&D center, main office) with their city")


class StoredProfile(BaseModel):
    name: str
    what_they_do: list[Claim] = Field(default_factory=list)
    mission: list[Claim] = Field(default_factory=list)
    products: list[Claim] = Field(default_factory=list)
    values: list[Claim] = Field(default_factory=list)
    facts: list[Claim] = Field(default_factory=list)
    recent_news: list[NewsItem] = Field(default_factory=list)
    headquarters: Place | None = None
    sites: list[Place] = Field(default_factory=list)


class CompanyProfile(StoredProfile):
    """Stored profile: the draft plus what the code fills in."""

    website: str | None = None
    sources: dict[int, dict] = Field(default_factory=dict)
    researched_at: str = ""


def core_name(name: str) -> str:
    """'Cafe Valley, Inc.' → 'Cafe Valley'; 'KPMG LLP' → 'KPMG'."""
    return re.sub(r"(?i)[,.]?\s*\b(inc|llc|ltd|corp|corporation|co|company|plc|llp|lp|technologies)\b\.?", "", name).strip(" ,.")


def _name_keys(company: str) -> set[str]:
    """Exact brand/legal spellings, including explicit same-company aliases."""
    if not isinstance(company, str):
        return set()
    key = lambda value: re.sub(r'[^a-z0-9]', '', value.casefold())
    names = [company, core_name(company)]
    # Public ATS legal entities sometimes prefix a numeric accounting ID and
    # append a jurisdiction. These are label decorations, not parent-company
    # guesses or permission to merge histories.
    if re.match(r'^\s*\d+\s+', company):
        plain = re.sub(r'^\s*\d+\s+', '', company)
        plain = re.sub(r'(?i)\s+(?:USA|US|United States(?: of America)?)\s*$', '', plain)
        names += [plain, core_name(plain)]
    keys = {key(value) for value in names if value.strip()}
    try:
        from jobagent.tools.referrals import company_keys
        keys |= company_keys(company)
    except (AttributeError, OSError, ValueError):
        pass
    return keys - {''}


def _url_domain(url: str) -> str:
    """Return a credential-free public web URL's registrable identity."""
    try:
        parsed = urlparse(url)
        if parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username or parsed.password:
            return ''
        parsed.port
        return db.registrable_domain(parsed.hostname)
    except (AttributeError, TypeError, ValueError):
        return ''


def _primary_matches(company: str, website: str) -> bool:
    """Match a whole domain brand or literal brand-domain, never a substring."""
    domain = _url_domain(website)
    if not domain:
        return False
    stem = re.sub(r'[^a-z0-9]', '', domain.split('.')[0])
    literal = re.sub(r'[^a-z0-9]', '', domain)
    keys = _name_keys(company)
    legal = {key + suffix for key in keys for suffix in ('inc', 'llc', 'ltd', 'corp', 'corporation')}
    return stem in keys | legal or literal in keys


ATS_HOSTS = re.compile(
    r"(?i)(^|\.)(greenhouse\.io|lever\.co|ashbyhq\.com|myworkdayjobs\.com|myworkdaysite\.com|workday\.com|workable\.com|"
    r"smartrecruiters\.com|icims\.com|successfactors\.com|successfactors\.eu|oraclecloud\.com|taleo\.net|jobvite\.com|"
    r"bamboohr\.com|ultipro\.com|ukg\.com|dayforcehcm\.com|eightfold\.ai|paylocity\.com|recruitee\.com|breezy\.hr|"
    r"rippling\.com|applytojob\.com)$")
_HOME_PATH = re.compile(r"(?i)^/?(?:[a-z]{2}(?:[-_][a-z]{2})?/?){0,2}$")      # "/", "/en/", "/us/en"
MAX_SITE_CHECKS = 4
MAX_HOME_CHARS = 1_000_000


def _third_party_host(url: str) -> bool:
    """A directory, news or applicant-tracking host: never a company website on its own page's say-so."""
    host = (urlparse(url).hostname or '').lower()
    return not host or bool(ATS_HOSTS.search(host) or NOT_OFFICIAL.search(host))


def _home_url(url: str) -> bool:
    """A site's own front page, with at most locale path segments."""
    if not _url_domain(url):
        return False
    parsed = urlparse(url)
    return not parsed.query and bool(_HOME_PATH.match(parsed.path))


def _organizations(markup: str) -> list[dict]:
    """The Organization objects in a page's JSON-LD, read within fixed bounds."""
    remaining = [256]

    def walk(value, depth=0):
        """Yield organization objects within the shared node budget and maximum nesting depth."""
        if depth > 6 or remaining[0] <= 0:
            return
        remaining[0] -= 1
        if isinstance(value, list):
            for child in value[:100]:
                yield from walk(child, depth + 1)
        elif isinstance(value, dict):
            kinds = value.get('@type', [])
            kinds = [kinds] if isinstance(kinds, str) else kinds
            if isinstance(kinds, list) and any(kind in ('Organization', 'Corporation') for kind in kinds):
                yield value
            yield from walk(value.get('@graph', []), depth + 1)

    found = []
    for encoded in re.findall(r'<script\b[^>]*type=[\"\']application/ld\+json[\"\'][^>]*>(.*?)</script\s*>', markup, re.I | re.S)[:8]:
        if len(encoded) > 100_000:
            continue
        try:
            found += list(walk(json.loads(encoded)))
        except (ValueError, TypeError, RecursionError):
            continue
    return found


def _meta(markup: str, name: str) -> str:
    """The content of one <meta property=...> tag, in either attribute order."""
    for tag in re.findall(r'(?i)<meta\b[^>]{0,2000}>', markup):
        if re.search(rf'(?i)\b(?:property|name)\s*=\s*["\']{re.escape(name)}["\']', tag):
            found = re.search(r'(?is)\bcontent\s*=\s*(["\'])(.*?)\1', tag)
            return html.unescape(found[2]).strip() if found else ''
    return ''


def _same_name(company: str, label) -> bool:
    """The label is the employer's own name (or an explicit alias), not merely part of it."""
    return isinstance(label, str) and bool(_name_keys(company).intersection(_name_keys(label)))


def _site_proof_ok(company: str, website: str, proof) -> bool:
    """Recheck stored evidence that a differently spelled domain is the employer's own website."""
    domain = _url_domain(website)
    if (not isinstance(proof, dict) or not domain or _third_party_host(website)
            or _url_domain(proof.get('source_url', '')) != domain
            or not isinstance(proof.get('document_sha256'), str)
            or not re.fullmatch(r'[0-9a-f]{64}', proof['document_sha256'])):
        return False
    claimed = proof.get('claimed_url', '')
    return (proof.get('kind') in ('organization_self', 'site_name_self') and _same_name(company, proof.get('name'))
            and _url_domain(claimed) == domain and _home_url(claimed))


def _site_evidence(company: str, url: str) -> dict | None:
    """Read a candidate domain's own front page and return proof that it is the employer's website, or None.

    Accepted: its Organization data or og:site_name names the employer exactly and gives this domain's front page as
    its URL. A page that merely mentions or links the company proves nothing, and neither does a redirect to another
    domain.
    """
    import hashlib
    domain = _url_domain(url)
    if not domain or _third_party_host(url):
        return None
    try:
        r = httpx.get(f"https://{urlparse(url).hostname}/", headers=UA, follow_redirects=True, timeout=20)
        final, markup, status = str(r.url), r.text[:MAX_HOME_CHARS], r.status_code
    except Exception:
        return None
    if status >= 400 or _url_domain(final) != domain:
        return None
    base = {'source_url': final, 'document_sha256': hashlib.sha256(markup.encode()).hexdigest()}
    candidates = [{'kind': 'organization_self', 'name': node.get('name'), 'claimed_url': node.get('url'), **base}
                  for node in _organizations(markup)]
    candidates.append({'kind': 'site_name_self', 'name': _meta(markup, 'og:site_name'), 'claimed_url': _meta(markup, 'og:url'), **base})
    return next((proof for proof in candidates
                 if isinstance(proof.get('claimed_url', ''), str) and _site_proof_ok(company, f"https://{urlparse(url).hostname}", proof)),
                None)


class _Website(str):
    """A website address, with the evidence that established it when its spelling alone does not."""

    def __new__(cls, value: str, proof: dict | None = None):
        made = super().__new__(cls, value)
        made.proof = proof
        return made


class _OfficialLinks(list):
    """Normal about links plus first-party structured alternate-domain evidence."""

    def __init__(self, values=(), evidence=()):
        super().__init__(values)
        self.evidence = list(evidence)


def _alternates(links, company: str, website: str) -> dict:
    """Trust alternate domains only when the primary identifies the organization."""
    anchor = _url_domain(website)
    result = {}
    for proof in getattr(links, 'evidence', ()):
        if (not isinstance(proof, dict) or proof.get('kind') != 'organization_same_as'
                or not _name_keys(company).intersection(_name_keys(proof.get('name', '')))
                or _url_domain(proof.get('source_url', '')) != anchor
                or _url_domain(proof.get('organization_url', '')) != anchor
                or not isinstance(proof.get('document_sha256'), str)
                or not re.fullmatch(r'[0-9a-f]{64}', proof.get('document_sha256', ''))):
            continue
        domain = _url_domain(proof.get('target_url', ''))
        if domain and domain != anchor:
            result[domain] = proof
    return result


def _official_identity(company: str, website: str, url: str, alternates=None, site_proof=None) -> dict | None:
    """Bind an official URL to the employer's primary website or an explicitly evidenced alternate."""
    domain, anchor = _url_domain(url), _url_domain(website)
    if not domain or not anchor:
        return None
    lexical = _primary_matches(company, website)
    if not lexical and not _site_proof_ok(company, website, site_proof):
        return None
    base = {'version': RESEARCH_IDENTITY_VERSION, 'company_keys': sorted(_name_keys(company)), 'anchor': str(website),
            **({} if lexical else {'anchor_proof': dict(site_proof)})}
    if domain == anchor:
        return {**base, 'via': 'primary_domain' if lexical else 'verified_primary'}
    proof = (alternates or {}).get(domain)
    if proof and domain in _alternates(_OfficialLinks(evidence=[proof]), company, website):
        return {**base, 'via': 'verified_alternate', 'proof': proof}
    return None


def _source_identity(company: str, website: str, source: dict) -> bool:
    """Recheck cited provenance, including old same-domain cache records."""
    if not isinstance(source, dict) or not _url_domain(source.get('url', '')):
        return False
    identity = source.get('identity') or {}
    if identity and (not isinstance(identity, dict)
                     or not isinstance(identity.get('company_keys'), list)
                     or any(not isinstance(value, str) for value in identity['company_keys'])
                     or not _name_keys(company).intersection(identity['company_keys'])):
        return False
    if source.get('kind') == 'official':
        if identity.get('via') == 'employer_posting':
            return (identity.get('version') == RESEARCH_IDENTITY_VERSION
                    and identity.get('posting_url') == source['url']
                    and isinstance(identity.get('text_sha256'), str)
                    and bool(re.fullmatch(r'[0-9a-f]{64}', identity.get('text_sha256', ''))))
        proof = identity.get('proof')
        alternate = {_url_domain(source['url']): proof} if proof else {}
        return _official_identity(company, website, source['url'], alternate, identity.get('anchor_proof')) is not None
    if source.get('kind') in {'news', 'wikipedia'}:
        return (identity.get('version') == RESEARCH_IDENTITY_VERSION
                and identity.get('via') == 'named_third_party'
                and identity.get('source_url') == source['url']
                and isinstance(identity.get('text_sha256'), str)
                and bool(re.fullmatch(r'[0-9a-f]{64}', identity.get('text_sha256', ''))))
    return False


SOCIAL = re.compile(r"(?i)(^|\.)(x|twitter|facebook|instagram|tiktok|reddit|threads)\.(com|net)$")


def mentions(company: str, text: str) -> bool:
    """An exact employer/core/verified-alias name appears as whole words."""
    names = {company, core_name(company), *_name_keys(company)}
    patterns = [r'[\W_]*'.join(re.escape(word) for word in re.findall(r'\w+', name)) for name in names if name]
    return any(pattern and re.search(rf"(?<![\w@]){pattern}(?!\w)", text, re.I) is not None for pattern in patterns)


def slug(name: str) -> str:
    base = re.sub(r"(?i)[,.]?\s*\b(inc|llc|ltd|corp|corporation|co|company|plc|llp|lp)\b\.?", "", name)
    return re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-") or "unknown"


def _search(query: str, n: int = 8) -> list[dict]:
    from ddgs import DDGS

    for attempt in range(3):
        try:
            with DDGS() as d:
                return list(d.text(query, max_results=n))
        except Exception:
            time.sleep(2 * (attempt + 1))
    return []


def _news(query: str, n: int = 8) -> list[dict]:
    from ddgs import DDGS

    for attempt in range(3):
        try:
            with DDGS() as d:
                return list(d.news(query, max_results=n, timelimit="y"))
        except Exception:
            time.sleep(2 * (attempt + 1))
    return []


MIN_PAGE_TEXT = 300
MAX_PDF_BYTES = 8 * 1024 * 1024
_BOILERPLATE = re.compile(r"(?i)cookie|consent|privacy (policy|preferences|settings|signal)|do not sell|opt[- ]out|"
                          r"tracking technolog|ad targeting|targeted advertising|accept all|reject all|manage preferences|"
                          r"device visits|traffic sources|third[- ]party (providers|cookies|partners)|aggregated data|"
                          r"personal (data|information)|your (browser|device) (settings|preferences)")
CONSENT_REMOVE_JS = """() => document.querySelectorAll(
    '#onetrust-consent-sdk, #onetrust-banner-sdk, #truste-consent-track, #CybotCookiebotDialog, #usercentrics-root,' +
    '[id*="cookie" i], [class*="cookie" i], [id*="consent" i], [class*="consent" i], [aria-label*="cookie" i],' +
    '[aria-label*="privacy" i], [role="dialog"]').forEach(e => e.remove())"""


def strip_boilerplate(text: str) -> str:
    """Drop cookie / consent / privacy-banner lines (rendered pages include the consent pop-up)."""
    return "\n".join(line for line in text.splitlines() if not _BOILERPLATE.search(line)).strip()


def _pdf_text(content: bytes) -> str:
    """Read at most eight PDF pages without launching a browser PDF viewer."""
    import subprocess
    import tempfile

    if len(content)>MAX_PDF_BYTES or b'%PDF-' not in content[:1024]:return ''
    try:
        with tempfile.NamedTemporaryFile(suffix='.pdf') as file:
            file.write(content);file.flush()
            result=subprocess.run(['pdftotext','-f','1','-l','8','-layout',file.name,'-'],
                                  capture_output=True,text=True,errors='replace',timeout=15)
        return strip_boilerplate(result.stdout).strip() if result.returncode==0 else ''
    except (OSError,subprocess.TimeoutExpired):return ''


def _fetch(url: str) -> tuple[str, str]:
    """(final url, readable text) of a page; '' if it can't be fetched. JS-heavy or bot-shy sites (Intel, OpenAI)
    return little to a plain request, so those are loaded in a throwaway headless Chrome session instead."""
    import trafilatura

    final, text = url, ""
    try:
        r = httpx.get(url, headers=UA, follow_redirects=True, timeout=20)
        if r.status_code < 400:
            final=str(r.url)
            content=getattr(r,'content',b'')
            if ('application/pdf' in getattr(r,'headers',{}).get('content-type','').lower() or
                    b'%PDF-' in content[:1024] or urlparse(final).path.lower().endswith('.pdf')):
                return final,_pdf_text(content)
            text = trafilatura.extract(r.text, include_links=False) or ""
    except Exception:
        pass
    if urlparse(url).path.lower().endswith('.pdf'):return final,''
    text = strip_boilerplate(text)
    if len(text) >= MIN_PAGE_TEXT:
        return final, text
    browser_final, browser_text = _fetch_browser(url)
    browser_text = strip_boilerplate(browser_text)
    return (browser_final, browser_text) if len(browser_text) > len(text) else (final, text)


def _fetch_browser(url: str) -> tuple[str, str]:
    import trafilatura
    from playwright.sync_api import sync_playwright

    from jobagent.config import get_settings

    s = get_settings()
    try:
        with sync_playwright() as pw:  # per call/thread: Playwright's sync API is bound to its thread
            browser = pw.chromium.launch(channel=s.chrome_channel or None, headless=True)
            try:
                page = browser.new_context(user_agent=UA["User-Agent"]).new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                try:
                    page.wait_for_load_state("networkidle", timeout=8_000)
                except Exception:
                    pass
                page.evaluate(CONSENT_REMOVE_JS)  # the rendered page includes the consent pop-up's text
                html = page.content()
                return page.url, trafilatura.extract(html, include_links=False) or ""
            finally:
                browser.close()
    except Exception:
        return url, ""


def _links(url: str) -> list[str]:
    try:
        r = httpx.get(url, headers=UA, follow_redirects=True, timeout=20)
    except Exception:
        return []
    if r.status_code >= 400 or _url_domain(str(r.url)) != _url_domain(url):
        return []
    hrefs = re.findall(r'href="([^"#]+)"', r.text)
    host = urlparse(str(r.url)).netloc
    out = []
    for h in hrefs:
        full = urljoin(str(r.url), h)
        p = urlparse(full)
        if p.netloc == host and ABOUT_LINK.search(p.path) and not re.search(r"(?i)\.(pdf|jpg|png)$|/(careers?|jobs?)/", p.path):
            out.append(full.split("?")[0].rstrip("/"))
    import hashlib
    evidence = []
    for node in _organizations(r.text):
        same_as = node.get('sameAs', [])
        if isinstance(same_as, str):
            same_as = [same_as]
        if not isinstance(same_as, list):
            continue
        for target in same_as[:20]:
            if not isinstance(target, str):
                continue
            evidence.append({'kind': 'organization_same_as', 'name': node.get('name', ''),
                'organization_url': node.get('url', ''), 'source_url': str(r.url), 'target_url': target,
                'document_sha256': hashlib.sha256(r.text.encode()).hexdigest()})
    return _OfficialLinks(dict.fromkeys(out), evidence)


def find_website(company: str, hint_text: str = "") -> str | None:
    """The company's website: a search hit whose domain spells the name exactly, otherwise one whose own front page
    identifies the employer. `hint_text` establishes nothing."""
    hits = _search(f"{company} official site") + _search(company)
    for hit in hits:
        url = hit.get("href", "")
        host = urlparse(url).netloc.lower()
        if not host or NOT_OFFICIAL.search(host):
            continue
        if _primary_matches(company, url):
            return _Website(f"https://{host}")
    seen = set()
    for hit in hits:
        url = hit.get("href", "")
        domain = _url_domain(url)
        if not domain or domain in seen or _third_party_host(url):
            continue
        seen.add(domain)
        if proof := _site_evidence(company, url):
            return _Website(f"https://{urlparse(url).hostname}", proof)
        if len(seen) >= MAX_SITE_CHECKS:
            break
    return None


def _wikipedia(company: str) -> tuple[str, str] | None:
    try:
        hits = httpx.get("https://en.wikipedia.org/w/api.php", headers=UA, timeout=20, params={
            "action": "opensearch", "search": company, "limit": 1, "namespace": 0, "format": "json"}).json()
        if not hits[1]:
            return None
        title = hits[1][0]
        s = httpx.get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(title.replace(' ', '_'))}",
                      headers=UA, timeout=20).json()
        if s.get("type") == "disambiguation":
            return None
        return s.get("content_urls", {}).get("desktop", {}).get("page", ""), s.get("extract", "")
    except Exception:
        return None


def about_pages(company: str, website: str, *, verified_domains: dict | None = None, site_proof: dict | None = None) -> list[str]:
    """Find primary-site pages and explicitly evidenced alternate-domain pages.

    Args:
        company: Requested employer name, including verified name aliases.
        website: Previously identified primary website.
        verified_domains: First-party organization sameAs proof keyed by domain.
        site_proof: Evidence for a primary website whose domain does not spell the name.

    Returns:
        At most three owned about/mission/values URLs from the search results.
    """
    out = []
    for hit in _search(f"{core_name(company)} about us mission values", n=8):
        url = hit.get("href", "")
        host = urlparse(url).netloc.lower()
        if not host or NOT_OFFICIAL.search(host) or re.search(r"(?i)/(careers?|jobs?)/", url):
            continue
        if (_official_identity(company, website, url, verified_domains, site_proof)
                and ABOUT_LINK.search(url + " " + hit.get("title", ""))):
            out.append(url.split("?")[0].rstrip("/"))
    return list(dict.fromkeys(u for u in out if u.rstrip("/") != website.rstrip("/")))[:3]


def gather_sources(company: str, hint_text: str = "") -> tuple[str | None, list[dict]]:
    import hashlib
    sources: list[dict] = []
    website = find_website(company, hint_text)
    if website:
        proof = getattr(website, 'proof', None)
        url, text = _fetch(website)
        if text and (identity := _official_identity(company, website, url, site_proof=proof)):
            sources.append({"kind": "official", "url": url, "text": text, "identity": identity})
        linked = _links(website)
        alternate = _alternates(linked, company, website)
        searched = about_pages(company, website, **({'verified_domains': alternate} if alternate else {}),
                               **({'site_proof': proof} if proof else {}))
        for link in (linked[:4] + searched)[:6]:
            if not _official_identity(company, website, link, alternate, proof):
                continue
            url, text = _fetch(link)
            if text and all(s["url"] != url for s in sources) and (identity := _official_identity(company, website, url, alternate, proof)):
                sources.append({"kind": "official", "url": url, "text": text, "identity": identity})
    wiki = _wikipedia(company)
    if wiki and wiki[1] and mentions(company, wiki[1]):
        sources.append({"kind": "wikipedia", "url": wiki[0], "text": wiki[1],
            "identity": {"version": RESEARCH_IDENTITY_VERSION, "company_keys": sorted(_name_keys(company)),
                         "via": "named_third_party", "source_url": wiki[0],
                         "text_sha256": hashlib.sha256(wiki[1].encode()).hexdigest()}})
    cutoff = datetime.now(UTC) - timedelta(days=365)
    for n in _news(company):
        date = n.get("date", "")
        try:
            if date and datetime.fromisoformat(date.replace("Z", "+00:00")) < cutoff:
                continue
        except ValueError:
            pass
        if not mentions(company, f"{n.get('title', '')} {n.get('body', '')}") or SOCIAL.search(urlparse(n.get("url", "")).netloc):
            continue  # must name the company as a word ("DOWL", not "@PJ_Dowl"/"DLW1DOWL"); no social posts
        news_text = f"{n.get('title', '')} ({n.get('source', '')}, {date[:10]}): {n.get('body', '')}"
        sources.append({"kind": "news", "url": n.get("url", ""), "date": date[:10], "text": news_text,
            "identity": {"version": RESEARCH_IDENTITY_VERSION, "company_keys": sorted(_name_keys(company)),
                         "via": "named_third_party", "source_url": n.get('url', ''),
                         "text_sha256": hashlib.sha256(news_text.encode()).hexdigest()}})
    return website, sources[:14]


RESEARCH_PROMPT = """Write a company profile using ONLY the numbered sources below.
- Each item is one short sentence plus `sources`: the ids of the sources that state it. Anything no source states
  is left out.
- At most 6 items per list, each at most 25 words. Keep the company's own wording for mission and values.
  No speculation, no marketing fluff.
- Fields: what_they_do = the business itself; mission = their stated mission/purpose; products = concrete
  products, services or brands (not slogans); values = stated values/culture; facts = only things that fit
  nowhere else.
- Ignore cookie, privacy, legal and site-navigation text.
- Prefer relevant official sources for core facts, mission and values. At least one supported company fact must
  cite an official source; never attach an unrelated citation just to satisfy this requirement.
- recent_news: up to 5 items taken ONLY from sources marked (news), about events in the last 12 months, newest
  first; leave out items describing older events; none if there are none.
- headquarters: the HQ's city, state and country as a source states it (null if none does); sites: other named
  locations (a campus, an R&D center) with their city, each with the sources that state it.
/no_think"""

_CITE = re.compile(r"\[(\d+)\]")


def parse_cited(items: list[str], ids: set[int]) -> list[Claim]:
    """'Text [2][3]' → Claim(text, sources); items citing nothing valid are dropped."""
    out = []
    for item in items:
        sources = [int(n) for n in _CITE.findall(item) if int(n) in ids]
        text = _CITE.sub("", item).strip().rstrip(".").strip()
        if sources and text:
            out.append(Claim(text=text, sources=list(dict.fromkeys(sources))))
    return out


def parse_news(items: list[str], ids: set[int], source_dates: dict[int, str] | None = None) -> list[NewsItem]:
    out = []
    for claim in parse_cited(items, ids):
        m = re.match(r"\(?(\d{4}-\d{2}-\d{2})\)?\s+(.*)", claim.text)
        date, rest = (m.group(1), m.group(2)) if m else (None, claim.text)
        title, _, summary = rest.partition(" — ")
        date = date or next((source_dates.get(i) for i in claim.sources if (source_dates or {}).get(i)), None)
        out.append(NewsItem(title=title.strip(), date=date, summary=summary.strip() if summary.strip() != title.strip() else "",
                            sources=claim.sources))
    return sorted(out, key=lambda n: n.date or "", reverse=True)


def _valid(claims: list, ids: set[int]) -> list:
    out = []
    for c in claims:  # (kept for stored claims)
        c.sources = [i for i in c.sources if i in ids]
        if c.sources:
            out.append(c)
    return out


def usable_profile(profile: CompanyProfile, company: str | None = None) -> bool:
    """Revalidate every cited source and the requested employer before reuse.

    Args:
        profile: Stored/newly generated profile with compact source provenance.
        company: Expected employer when a caller already knows the assigned JD.

    Returns:
        Whether required content and all cited provenance identify this employer.
        Without a verified website only the employer's own posting can be the
        official source. Legacy primary-domain sources remain usable; unauditable
        alternate or third-party legacy citations require normal bounded re-research.
    """
    expected = company or profile.name
    if not profile.what_they_do or not _name_keys(expected).intersection(_name_keys(profile.name)):
        return False
    factual = [claim for field in ('what_they_do', 'mission', 'products', 'values', 'facts', 'recent_news')
               for claim in getattr(profile, field)]
    factual += [place for place in [profile.headquarters, *profile.sites] if place]
    if any(not item.sources for item in factual):
        return False
    cited = {i for item in factual for i in item.sources}
    if not cited or not cited <= set(profile.sources):
        return False
    return (all(_source_identity(expected, profile.website, profile.sources[i]) for i in cited)
            and any(profile.sources[i].get('kind') == 'official' for i in cited))


def validated_cached_markdown(company: str, *, expected_slug: str | None = None, require_fresh: bool = True) -> str:
    """Read an exact company JSON/Markdown pair without hidden refresh.

    Args:
        company: Employer from the assigned JD.
        expected_slug: Explicit caller-selected plain basename, if different from
            the default. The profile read from it must identify this employer.
        require_fresh: False for work already bound to this research (filling,
            submitting, finishing a generation); identity, pairing and source
            checks apply either way.

    Returns:
        Stored Markdown whose JSON, provenance and employer agree.

    Raises:
        ValueError: Missing, torn, mismatched, unsupported or (when required) old
            research; the message names the command that rebuilds it.
    """
    selected = expected_slug if expected_slug is not None else slug(company)
    if not isinstance(selected, str) or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', selected):
        raise ValueError(f'Company research basename {selected!r} is not a plain company slug')
    path = get_settings().state_dir / 'companies' / (selected + '.json')
    reason = ''
    for attempt in range(3):                    # a concurrent writer replaces the two files one after the other
        if attempt:
            time.sleep(0.05)
        try:
            raw = path.read_bytes()
            text = path.with_suffix('.md').read_text()
            if path.read_bytes() != raw:
                reason = 'the profile changed while it was read'
                continue
            profile = CompanyProfile.model_validate_json(raw)
            if not usable_profile(profile, company):
                reason = f'{path.name} does not identify this employer with auditable sources'
                break
            if require_fresh and datetime.fromisoformat(profile.researched_at) <= datetime.now(UTC) - timedelta(days=CACHE_DAYS):
                reason = f'it is older than {CACHE_DAYS} days'
                break
            if text == render_md(profile):
                return text
            reason = 'its JSON and Markdown differ'
        except (OSError, ValueError, TypeError) as exc:
            reason = f'it cannot be read ({type(exc).__name__})'
    rewrite = (f'it writes {slug(company)}.json and .md' if selected == slug(company) else
               f'it writes {slug(company)}.json and .md, not {selected}.json: then pass {slug(company)!r} as the company')
    raise ValueError(f'Company research for {company!r} must be refreshed before use: {reason}. '
                     f'Run: jobagent research "{company}" --refresh ({rewrite})')


def _replace_text(path: Path, text: str) -> None:
    """Replace one file atomically. The JSON/Markdown pair is not atomic as a pair; readers verify that they match."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.', suffix='.part')
    try:
        with os.fdopen(handle, 'w') as stream:
            stream.write(text)
        os.chmod(temporary, path.stat().st_mode & 0o777 if path.exists() else 0o644)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def posting_source(posting: dict | None) -> dict | None:
    """The employer's own posting as an official source: its company description, on the employer's own application site.

    Used only when the company's website cannot be read (bot protection answers a script with 403). The text is what the employer
    wrote about itself in the posting, so a claim citing it is the company's own statement; nothing else is added to it.
    """
    posting = posting or {}
    text, url = " ".join(str(posting.get("text") or "").split()), str(posting.get("url") or "")
    if len(text) < 80 or not _url_domain(url):
        return None
    return {"kind": "official", "url": url, "text": text}


def research(company: str, hint_text: str = "", refresh: bool = False, log=print, posting: dict | None = None) -> CompanyProfile:
    from langchain_core.messages import HumanMessage, SystemMessage

    from jobagent import llm

    s = get_settings()
    root = s.state_dir / "companies"
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{slug(company)}.json"
    if path.exists() and not refresh:
        try:
            cached = CompanyProfile.model_validate_json(path.read_text())
            if usable_profile(cached, company) and datetime.fromisoformat(cached.researched_at) > datetime.now(UTC) - timedelta(days=CACHE_DAYS):
                # A torn/stale Markdown member must not survive a successful
                # normal research stage. The read-only consumer helper never
                # repairs files; this explicit research call may regenerate it.
                markdown = render_md(cached)
                if not path.with_suffix('.md').exists() or path.with_suffix('.md').read_text() != markdown:
                    _replace_text(path.with_suffix('.md'), markdown)
                return cached
        except (OSError,ValueError,TypeError):pass
    website, sources = gather_sources(company, hint_text)
    if not any(source['kind'] == 'official' for source in sources) and (own := posting_source(posting)):
        import hashlib
        if not mentions(company, own['text']):
            own = None
        else:
            own['identity'] = {'version': RESEARCH_IDENTITY_VERSION, 'company_keys': sorted(_name_keys(company)),
                'via': 'employer_posting', 'posting_url': own['url'],
                'text_sha256': hashlib.sha256(own['text'].encode()).hexdigest()}
    else:
        own = None
    if own is not None:
        log(f"research: {company}'s website could not be read; using the employer's own posting as the official source ({own['url'][:80]})")
        sources.insert(0, own)       # the posting's host is not thereby the company's website
    if not sources:
        raise RuntimeError(f"no sources found for {company!r}")
    if not any(source['kind']=='official' for source in sources):
        raise RuntimeError(f'No readable official company source found for {company!r}; research is incomplete')
    sources = [source for source in sources if _source_identity(company, website, source)]
    if not any(source['kind'] == 'official' for source in sources):
        raise RuntimeError(f'No employer-bound official company source found for {company!r}; research is incomplete')
    numbered = {i + 1: src for i, src in enumerate(sources)}
    text = "\n\n".join(f"[{i}] ({src['kind']}) {src['url']}\n{src['text'][:MAX_SOURCE_CHARS]}" for i, src in numbered.items())
    messages = [SystemMessage(with_today(RESEARCH_PROMPT)), HumanMessage(f"Company: {company}\n\nSources:\n{text}")]
    draft = None
    try:
        draft = llm.structured(ProfileDraft, "fast", method="json_schema", timeout=90, max_tokens=3000).invoke(messages)
    except Exception as e:
        log(f"research: fast model failed ({type(e).__name__})")
    if draft is None:  # an error, or an answer cut off at the token cap (no parsable tool call)
        log("research: using the planner model")
        draft = llm.structured(ProfileDraft, "planner", method="json_schema", timeout=180, max_tokens=3000).invoke(messages)
    if draft is None:
        raise RuntimeError(f"no profile could be written for {company!r}")
    ids = set(numbered)
    def claims(items: list[Cited], allowed: set[int]) -> list[Claim]:
        out = []
        for it in items:
            srcs = list(dict.fromkeys(i for i in it.sources if i in allowed))
            if srcs and it.text.strip():
                out.append(Claim(text=_CITE.sub("", it.text).strip().rstrip("."), sources=srcs))
        return out

    news_ids = {i for i in ids if numbered[i]["kind"] == "news"}  # news must cite an actual news source
    dates = {i: numbered[i].get("date", "") for i in ids}
    profile = CompanyProfile(
        # identity is bound to the employer that was asked for; the model's brand label is kept only when it is that name
        name=draft.name if _same_name(company, draft.name) else company,
        **{f: claims(getattr(draft, f), ids) for f in ("what_they_do", "mission", "products", "values", "facts")},
        recent_news=parse_news([f"{c.text} " + "".join(f"[{i}]" for i in c.sources)
                                for c in claims(draft.recent_news, news_ids)], news_ids, dates),
    )
    for place in [draft.headquarters, *draft.sites]:
        if place is not None:                                           # an invented source id is dropped, not carried along
            place.sources = [i for i in dict.fromkeys(place.sources) if i in ids]
    place_ok = lambda pl: pl is not None and pl.city.strip() and bool(pl.sources)  # noqa: E731
    profile.headquarters = draft.headquarters if place_ok(draft.headquarters) else None
    hq = profile.headquarters
    same = lambda a, b: (a.city.lower(), a.state.lower()) == (b.city.lower(), b.state.lower())  # noqa: E731
    # a "site" that only repeats the headquarters (or names itself after its city) adds nothing
    profile.sites = [pl for pl in draft.sites if place_ok(pl)
                     and not (hq and same(pl, hq) and (not pl.name or pl.city.lower() in pl.name.lower()))]
    if hq and hq.city.lower() in hq.name.lower():
        hq.name = ""
    cited = {i for f in ("what_they_do", "mission", "products", "values", "facts", "recent_news")
             for c in getattr(profile, f) for i in c.sources}
    cited |= {i for pl in [profile.headquarters, *profile.sites] if pl for i in pl.sources}
    profile.website = str(website) if website else None
    profile.sources = {i: {k: v for k, v in numbered[i].items() if k != "text"} for i in sorted(cited)}
    profile.researched_at = datetime.now(UTC).isoformat(timespec="seconds")
    if not usable_profile(profile, company):
        raise RuntimeError(f'Company research for {company!r} did not cite a supported official source; profile not published')
    _replace_text(path, profile.model_dump_json(indent=2))
    _replace_text(path.with_suffix(".md"), render_md(profile))
    log(f"research: {profile.name}: {len(profile.sources)} sources cited → {path.with_suffix('.md')}")
    return profile


def render_md(p: CompanyProfile) -> str:
    def cite(ids):
        return " " + "".join(f"[{i}]" for i in ids)

    lines = [f"# {p.name}", "", f"- Website: {p.website or '—'}", f"- Researched: {p.researched_at}", ""]
    for title, items in (("What they do", p.what_they_do), ("Mission", p.mission), ("Products / services", p.products),
                         ("Values / culture", p.values), ("Facts", p.facts)):
        if items:
            lines += [f"## {title}", ""] + [f"- {c.text}{cite(c.sources)}" for c in items] + [""]
    places = ([("Headquarters", p.headquarters)] if p.headquarters else []) + [(pl.name or "Site", pl) for pl in p.sites]
    if places:
        lines += ["## Locations", ""] + [f"- {label}: {', '.join(x for x in (pl.city, pl.state, pl.country) if x)}"
                                          f"{cite(pl.sources)}" for label, pl in places] + [""]
    if p.recent_news:
        lines += ["## Recent news", ""] + [f"- {n.date + ' — ' if n.date else ''}{n.title}{': ' + n.summary if n.summary else ''}"
                                           f"{cite(n.sources)}" for n in p.recent_news] + [""]
    lines += ["## Sources", ""] + [f"{i}. ({s['kind']}{', ' + s['date'] if s.get('date') else ''}) {s['url']}"
                                    for i, s in sorted(p.sources.items())]
    return "\n".join(lines) + "\n"


def research_many(companies: list[str], workers: int = 5, refresh: bool = False, log=print,
                  postings: dict | None = None) -> list[tuple[str, CompanyProfile | None, str | None, float]]:
    from concurrent.futures import ThreadPoolExecutor

    def one(name):
        t0 = time.monotonic()
        try:
            return name, research(name, refresh=refresh, log=log, posting=(postings or {}).get(name)), None, time.monotonic() - t0
        except Exception as e:
            return name, None, f"{type(e).__name__}: {str(e)[:150]}", time.monotonic() - t0

    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(companies)))) as pool:
        return list(pool.map(with_context(one), companies))
