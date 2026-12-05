"""Find a company's careers page and the applicant-tracking board behind it (step 14a).

1. Web search for exactly "<company> careers"; take the first result on the company's own domain (or its ATS board)
   whose host starts with / contains careers, or whose path contains /careers.
2. Fallback: the company's official homepage; links in its footer (or the last 15% of the page) whose text or href
   says careers / jobs / join us / work with us. If the page needs JavaScript, a throwaway headless Chrome loads it.
3. Last resort: the fast model picks among the search results by the company's domain; the choice is flagged.

The page is then followed (redirects, links, iframes, scripts) to the ATS board it uses (Workday, Greenhouse, Lever,
Ashby, ...), which `listings.py` reads. A page behind a bot check is reported as `blocked`: it is the candidate's to
open, never worked around. The result is cached 30 days in state/companies/<slug>.careers.json.
"""

import json
import re
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urljoin, urlparse

import httpx
from lxml import html as lh

from jobagent.config import get_settings

UA = {"User-Agent": "Mozilla/5.0 (compatible; JobApplicationAgent/0.1; personal job search)"}
TTL = timedelta(days=30)

AGGREGATORS = re.compile(
    r"(?i)(wikipedia|linkedin|glassdoor|indeed|ziprecruiter|crunchbase|bloomberg|facebook|instagram|twitter|x\.com|"
    r"youtube|reddit|yelp|zoominfo|dnb\.com|builtin|levels\.fyi|comparably|simplyhired|monster|careerbuilder|"
    r"wellfound|angel\.co|owler|forbes|reuters|yahoo|msn|cnbc|wsj|nytimes|bbb\.org|mapquest|jooble|talent\.com|"
    r"adzuna|learn4good|jobrapido|joblist|snagajob|salary\.com|payscale|tiktok|pinterest|medium\.com)\.?")
CAREERS_HOST = re.compile(r"(?i)(^|[.\-])(careers?|jobs?|join)([.\-]|$)|career|jobs")
CAREERS_PATH = re.compile(r"(?i)/(careers?|jobs?|join(-us|-our-team)?|work-(with|at)-us|opportunities|open-roles)(/|$)")
FOOTER_TEXT = re.compile(r"(?i)^\s*(careers?|jobs?|join (us|our team)|work (with|at) us|we['’]?re hiring|"
                         r"opportunities|open (roles|positions)|search jobs|view jobs)\s*$")
FOOTER_HREF = re.compile(r"(?i)/(careers?|jobs?|join-us|work-with-us|work-at)(/|$|\?)|careers?\.|/en/careers")
CHALLENGE = re.compile(r"(?i)just a moment|cf-chl|performing security verification|verify you are human|"
                       r"checking your browser|access denied|px-captcha|datadome")

ATS = [("workday", r"(^|\.)myworkdayjobs\.com$|(^|\.)myworkdaysite\.com$"), ("greenhouse", r"(^|\.)greenhouse\.io$"),
       ("lever", r"(^|\.)lever\.co$"), ("ashby", r"(^|\.)ashbyhq\.com$"),
       ("smartrecruiters", r"(^|\.)smartrecruiters\.com$"), ("icims", r"(^|\.)icims\.com$"),
       ("ultipro", r"(^|\.)ultipro\.com$|(^|\.)ukg\.com$"), ("oracle", r"(^|\.)oraclecloud\.com$"),
       ("taleo", r"(^|\.)taleo\.net$"), ("bamboohr", r"(^|\.)bamboohr\.com$"), ("workable", r"(^|\.)workable\.com$"),
       ("jobvite", r"(^|\.)jobvite\.com$"), ("breezy", r"(^|\.)breezy\.hr$"),
       ("kpmg", r"(^|\.)kpmguscareers\.com$")]


def ats_of(url: str) -> str:
    host = urlparse(url).netloc.lower().split(":")[0]
    return next((name for name, pat in ATS if re.search(pat, host)), "")


def board_of(url: str) -> dict | None:
    """The ATS family and board token of a URL: {'family': 'greenhouse', 'token': 'carvana', 'url': ...}."""
    p = urlparse(url)
    family = ats_of(url)
    if not family:
        return None
    parts = [x for x in p.path.split("/") if x]
    q = parse_qs(p.query)
    token = ""
    if family == "greenhouse":
        token = (q.get("for") or q.get("board") or [""])[0] or next(
            (x for x in parts if x not in ("embed", "v1", "boards", "job_board", "jobs", "job_app")), "")
    elif family in ("lever", "ashby", "smartrecruiters", "workable", "breezy"):
        token = parts[0] if parts else ""
    elif family == "workday":
        host = p.netloc.lower()
        site = next((x for x in parts if not re.fullmatch(r"[a-z]{2}[-_][A-Za-z]{2}", x)), "")
        token = f"{host.split('.')[0]}/{host.split('.')[1] if host.count('.') >= 2 else ''}/{site}"
    elif family == "ultipro":
        if len(parts) >= 3 and parts[1].lower() == "jobboard" and re.fullmatch(r"[\da-fA-F-]{36}", parts[2]):
            token = "/".join(parts[:3])
    elif family == "kpmg":
        token = "us"
    if not token:
        return None
    path = '/' + token if family == "ultipro" else ('/' + parts[0] if parts else '')
    return {"family": family, "token": token, "url": f"{p.scheme}://{p.netloc}{path}"}


def scan_for_board(markup: str, base: str) -> dict | None:
    """The first ATS board linked, framed or scripted in a careers page."""
    try:
        doc = lh.fromstring(markup)
    except Exception:
        return None
    urls = [urljoin(base, u) for u in doc.xpath("//a/@href | //iframe/@src | //script/@src | //link/@href")]
    urls += [urljoin(base, m) for m in re.findall(r"https?://[^\s\"'<>]+", markup)]
    for u in urls:
        if ats_of(u) and (b := board_of(u)):
            return b
    return None



CATALOG_TEXT = re.compile(
    r"(?i)^\s*(?:(?:search|view|see|browse|explore|find)(?:\s+(?:all|our|open|current|available))*\s+"
    r"(?:jobs|positions|openings|opportunities|roles)|job search|open (?:positions|roles|jobs)|current openings)\s*[»→>›]?\s*$"
)
DETAIL_PATH = re.compile(r"(?i)/(?:jobs?|positions?|openings?|requisitions?)/[^/?#]+")
CARD_CLASS = re.compile(r"(?i)^(?:job|posting|job[-_]?(?:card|listing|result|item)|posting[-_]?(?:card|item))$")
APPLY_TEXT = re.compile(r"(?i)^\s*apply(?:\s+(?:now|for (?:this|the) (?:job|position|role)))?\s*$")


def _same_origin_link(value: str, base: str) -> str | None:
    """Return a credential-free HTTP(S) link on the already selected official origin."""
    url = urljoin(base, value)
    p, origin = urlparse(url), urlparse(base)
    if p.scheme not in ('http', 'https') or p.username or p.password or not p.hostname:
        return None
    if (p.scheme, p.netloc.lower()) != (origin.scheme, origin.netloc.lower()):
        return None
    return p._replace(fragment='').geturl()


def _catalog_candidates(markup: str, base: str) -> list[str]:
    try:
        doc = lh.fromstring(markup)
    except (ValueError, lh.etree.ParserError):
        return []
    out = []
    for anchor in doc.xpath('//a[@href]'):
        text = ' '.join(anchor.text_content().split()) or anchor.get('aria-label', '')
        if CATALOG_TEXT.fullmatch(text) and (url := _same_origin_link(anchor.get('href'), base)):
            if url not in out:
                out.append(url)
    return out


def _strong_detail_links(markup: str, base: str) -> list[str]:
    """Accept a job-shaped link only inside an actual job card, never a news slug."""
    try:
        doc = lh.fromstring(markup)
    except (ValueError, lh.etree.ParserError):
        return []
    out = []
    for anchor in doc.xpath('//a[@href]'):
        url = _same_origin_link(anchor.get('href'), base)
        if not url or not DETAIL_PATH.search(urlparse(url).path):
            continue
        for depth, ancestor in enumerate(anchor.iterancestors()):
            if depth > 4:
                break
            classes = ancestor.get('class', '').split()
            if any(CARD_CLASS.fullmatch(token) for token in classes):
                # One card may repeat a location/title link, but must identify
                # exactly one distinct job. A whole jobs container is not a card.
                links = {_same_origin_link(a.get('href'), base) for a in ancestor.xpath('.//a[@href]')
                         if DETAIL_PATH.search(urlparse(urljoin(base, a.get('href'))).path)}
                if links == {url} and url not in out:
                    out.append(url)
                break
    return out


def _grounded_apply_board(markup: str, base: str) -> dict | None:
    """Read ATS identity from an official job's Apply link or JobPosting metadata."""
    try:
        doc = lh.fromstring(markup)
    except (ValueError, lh.etree.ParserError):
        return None
    for anchor in doc.xpath('//a[@href]'):
        text = ' '.join(anchor.text_content().split()) or anchor.get('aria-label', '')
        url = urljoin(base, anchor.get('href'))
        p = urlparse(url)
        if APPLY_TEXT.fullmatch(text) and p.scheme in ('http', 'https') and not p.username and not p.password:
            if board := board_of(url):
                return board

    def postings(value):
        if isinstance(value, list):
            for child in value:
                yield from postings(child)
        elif isinstance(value, dict):
            types = value.get('@type', [])
            if types == 'JobPosting' or isinstance(types, list) and 'JobPosting' in types:
                yield value
            yield from postings(value.get('@graph', []))

    for script in doc.xpath('//script[@type="application/ld+json"]'):
        try:
            data = json.loads(script.text or '')
        except (ValueError, TypeError):
            continue
        for posting in postings(data):
            candidates = [posting.get('url')]
            actions = posting.get('potentialAction') or []
            if isinstance(actions, dict):
                actions = [actions]
            if isinstance(actions, list):
                for action in actions:
                    if not isinstance(action, dict) or action.get('@type') != 'ApplyAction':
                        continue
                    target = action.get('target')
                    candidates.append(target.get('urlTemplate') if isinstance(target, dict) else target)
            for value in candidates:
                if not isinstance(value, str):
                    continue
                url = urljoin(base, value)
                p = urlparse(url)
                if p.scheme in ('http', 'https') and not p.username and not p.password and (board := board_of(url)):
                    return board
    return None


def follow_official_catalog(markup: str, base: str, *, get=None, render=None, render_already_used: bool = False) -> dict:
    """Follow bounded official catalog/detail links to a grounded public ATS board.

    Args:
        markup: Already fetched official careers-page HTML.
        base: Its final official URL.
        get: Optional HTTP stand-in returning final URL, HTML, status and refusal.
        render: Optional catalog renderer; called at most once when cards are absent.
        render_already_used: The legacy empty-root fallback consumed the browser budget.

    Returns:
        Board or catalog URL, refusal/completeness state and the observed chain.
        DOM-only catalogs never establish complete enumeration here.
    """
    get, render = get or _get, render or _browser_html
    chain = [{'kind': 'careers', 'url': base}]
    visited = {base}
    result = {'url': base, 'board': None, 'blocked': False, 'enumeration_complete': False,
              'resolution_chain': chain, 'catalog_probe_complete': False}
    targets = _catalog_candidates(markup, base)
    is_catalog = bool(_strong_detail_links(markup, base)) or base in targets or bool(
        re.search(r'(?i)/(?:job[-_]search|search[-_]jobs|jobs|positions|openings)(?:[-_/]|$)', urlparse(base).path))
    candidates = ([(base, markup)] if is_catalog else []) + [(url, None) for url in targets[:2] if url != base]
    rendered = render_already_used
    detail_used = False
    fetched_catalogs = 0
    for target, initial_content in candidates:
        if initial_content is not None:
            catalog, content = target, initial_content
        else:
            if target in visited or fetched_catalogs >= 2:
                continue
            fetched_catalogs += 1
            visited.add(target)
            final, content, status, blocked = get(target)
            chain.append({'kind': 'catalog', 'url': target, 'final_url': final, 'status': status})
            if blocked or status in (401, 403, 429) or CHALLENGE.search(content[:6000]):
                return {**result, 'blocked': True, 'url': final or target}
            if status < 200 or status >= 400:
                continue
            if board := board_of(final):
                return {**result, 'url': final, 'board': board, 'catalog_probe_complete': True}
            if not _same_origin_link(final, base):
                continue
            catalog = final
            visited.add(final)
        result['url'] = catalog
        details = _strong_detail_links(content, catalog)
        if not details and not rendered:
            rendered = True
            content = render(catalog) or ''
            chain.append({'kind': 'catalog_render', 'url': catalog})
            if CHALLENGE.search(content[:6000]):
                return {**result, 'blocked': True}
            if board := scan_for_board(content,catalog):
                return {**result,'board':board,'catalog_probe_complete':True}
            details = _strong_detail_links(content, catalog)
        for detail in details:
            if detail in visited or detail_used:
                continue
            detail_used = True
            visited.add(detail)
            final, content, status, blocked = get(detail)
            chain.append({'kind': 'job_detail', 'url': detail, 'final_url': final, 'status': status})
            if blocked or status in (401, 403, 429) or CHALLENGE.search(content[:6000]):
                return {**result, 'blocked': True}
            if not 200 <= status < 400:
                continue
            board = board_of(final) or (_grounded_apply_board(content, final) if _same_origin_link(final, base) else None)
            if board:
                return {**result, 'board': board, 'catalog_probe_complete': True}
    return result

def _words(company: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", company.lower()) if w not in {"inc", "llc", "corp", "the", "company",
                                                                                  "corporation", "ltd", "llp", "group"}}


def pick_from_search(hits: list[dict], company: str) -> dict | None:
    """First result on the company's own domain or ATS board that looks like a careers page."""
    words = _words(company)
    for hit in hits:
        url = hit.get("href", "")
        p = urlparse(url)
        host = p.netloc.lower()
        if not host or AGGREGATORS.search(host):
            continue
        name = re.sub(r"[^a-z0-9]", "", host + p.path.lower())
        own = any(w in name for w in words) or any(w in re.sub(r"[^a-z0-9]", "", company.lower()) for w in
                                                    [host.split(".")[-2] if host.count(".") else host])
        if own and (CAREERS_HOST.search(host) or CAREERS_PATH.search(p.path) or ats_of(url)):
            return {"url": url, "title": hit.get("title", "")}
    return None


def footer_links(markup: str, base: str) -> list[str]:
    """Careers links in the page's footer (or its last 15% of links), best first: careers host / path before the rest."""
    try:
        doc = lh.fromstring(markup)
    except Exception:
        return []
    anchors = doc.xpath("//footer//a[@href] | //*[@role='contentinfo']//a[@href]")
    if not anchors:
        every = doc.xpath("//a[@href]")
        anchors = every[int(len(every) * 0.85):]
    out = []
    for a in anchors:
        href = urljoin(base, a.get("href"))
        text = " ".join(a.text_content().split())
        if href.startswith("http") and (FOOTER_TEXT.match(text) or FOOTER_HREF.search(href)):
            out.append((0 if CAREERS_HOST.search(urlparse(href).netloc) else 1 if CAREERS_PATH.search(urlparse(href).path)
                        else 2, href))
    return list(dict.fromkeys(h for _, h in sorted(out, key=lambda x: x[0])))


def _get(url: str, timeout: int = 20) -> tuple[str, str, int, bool]:
    """(final url, html, status, blocked). `blocked`: a bot check or an outright refusal answered."""
    try:
        r = httpx.get(url, headers=UA, follow_redirects=True, timeout=timeout)
    except Exception:
        return url, "", 0, False
    blocked = r.status_code in (403, 429, 503) and bool(CHALLENGE.search(r.text[:6000])) or \
        r.status_code == 403
    return str(r.url), r.text, r.status_code, blocked


def _browser_html(url: str) -> str:
    """The page after JavaScript and a scroll to the bottom (lazy footers), in a throwaway headless Chrome."""
    from playwright.sync_api import sync_playwright

    s = get_settings()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel=s.chrome_channel or None, headless=True)
            try:
                page = browser.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                try:
                    page.wait_for_load_state("networkidle", timeout=8_000)
                except Exception:
                    pass
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(1500)
                return page.content()
            finally:
                browser.close()
    except Exception:
        return ""


def guess_greenhouse(company: str, website: str = "", get=None) -> dict | None:
    """A Greenhouse board named like the company, accepted only when the board's own name matches the company
    (a board token alone could be someone else's)."""
    get = get or (lambda u: httpx.get(u, headers=UA, timeout=15, follow_redirects=True))
    flat = re.sub(r"[^a-z0-9]", "", company.lower())
    label = urlparse(website).netloc.lower().split(".")[-2] if website.count(".") else ""
    words = _words(company)
    for token in dict.fromkeys(x for x in [flat, re.sub(r"[^a-z0-9]+", "-", company.lower()).strip("-"), label,
                                           flat + "usa", flat + "inc"] if x):
        try:
            r = get(f"https://boards-api.greenhouse.io/v1/boards/{token}")
        except Exception:
            continue
        if r.status_code != 200:
            continue
        name = re.sub(r"[^a-z0-9]", "", str(r.json().get("name", "")).lower())
        if name and (flat in name or name in flat or (words and all(w in name for w in words))):
            return {"family": "greenhouse", "token": token, "url": f"https://boards.greenhouse.io/{token}"}
    return None



def guess_lever(company: str, get=None, issues: list[str] | None = None) -> dict | None:
    """Require an active public feed and the hosted board's exact employer name.

    Guesses cannot establish identity after transliterating a company name. Report
    indeterminate requests separately so a temporary refusal never becomes a cached miss.
    """
    from jobagent.tools.jobqueue import employer_key

    if not re.search(r"[a-z0-9]", company.lower()) or not company.isascii():
        return None
    issues = issues if issues is not None else []
    get = get or (lambda u: httpx.get(u, headers=UA, timeout=15, follow_redirects=True))
    key = employer_key(company)
    flat = lambda text: re.sub(r"[^a-z0-9]", "", employer_key(text))
    candidates = dict.fromkeys([re.sub(r"[^a-z0-9]", "", company.lower()),
                               re.sub(r"[^a-z0-9]+", "-", company.lower()).strip("-"),
                               key.replace("-", ""), key])
    for token in candidates:
        if not token:
            continue
        feed_url = f"https://api.lever.co/v0/postings/{token}?mode=json"
        board_url = f"https://jobs.lever.co/{token}"
        try:
            feed = get(feed_url)
            if feed.status_code in (403, 429) or feed.status_code >= 500:
                issues.append(f"Lever feed returned HTTP {feed.status_code}")
                return None
            if feed.status_code != 200:
                continue
            data = feed.json()
            if not isinstance(data, list):
                issues.append("Lever feed returned an unexpected format")
                return None
            if not data:
                continue
            final = urlparse(str(feed.url))
            if (final.scheme != "https" or final.hostname != "api.lever.co" or
                    final.username or final.password or final.path != f"/v0/postings/{token}"):
                issues.append("Lever feed redirected away from its public board")
                return None

            def owned(job):
                """True only for postings hosted on this exact employer's board."""
                if not isinstance(job, dict):
                    return False
                u = urlparse(str(job.get("hostedUrl", "")))
                return bool(job.get("id") and u.scheme == "https" and u.hostname == "jobs.lever.co" and
                            not u.username and not u.password and u.path.split("/")[1:2] == [token])

            if not all(owned(job) for job in data):
                continue
            board = get(board_url)
            if board.status_code in (403, 429) or board.status_code >= 500:
                issues.append(f"Lever board returned HTTP {board.status_code}")
                return None
            if board.status_code != 200:
                continue
            final = urlparse(str(board.url))
            if (final.scheme != "https" or final.hostname != "jobs.lever.co" or final.username or
                    final.password or final.path.rstrip("/") != "/" + token):
                issues.append("Lever board redirected away from its public board")
                return None
            titles = lh.fromstring(board.text).xpath("//title/text()")
            if len(titles) != 1 or flat(titles[0]) != flat(company):
                continue
            return {"family": "lever", "token": token, "url": board_url, "active": True}
        except Exception as exc:
            issues.append(f"Lever lookup failed ({type(exc).__name__})")
            return None
    return None


def guess_active_board(company: str, website: str = "", issues: list[str] | None = None) -> dict | None:
    """Prefer a verified active provider over an empty speculative Greenhouse board."""
    issues = issues if issues is not None else []
    guessed = guess_greenhouse(company, website)
    if guessed:
        unknown = {**guessed, "active": None}
        try:
            response = httpx.get(f"https://boards-api.greenhouse.io/v1/boards/{guessed['token']}/jobs",
                                 headers=UA, timeout=15, follow_redirects=True)
            if response.status_code != 200:
                issues.append(f"Greenhouse jobs returned HTTP {response.status_code}")
                return unknown  # A refusal or failure does not establish an empty board.
            payload = response.json()
            jobs = payload.get("jobs") if isinstance(payload, dict) else None
            if not isinstance(jobs, list):
                issues.append("Greenhouse jobs returned an unexpected format")
                return unknown
            if jobs:
                return {**guessed, "active": True}
            guessed = {**guessed, "active": False}
        except Exception as exc:
            issues.append(f"Greenhouse jobs lookup failed ({type(exc).__name__})")
            return unknown
    return guess_lever(company, issues=issues) or guessed


def _cache_path(company: str):
    from jobagent.tools.jobqueue import slug

    return get_settings().state_dir / "companies" / f"{slug(company)}.careers.json"


def cached(company: str) -> dict | None:
    p = _cache_path(company)
    try:
        data = json.loads(p.read_text())
        # Older misses on UKG/KPMG predate their adapters. Refresh those unknown boards once.
        board=data.get('board') or {}
        version=data.get('resolver_version',0)
        current=(version>=4 or bool(version>=3 and board) or bool(board and board.get('family')!='greenhouse'))
        current=current and ('active' not in board or board['active'] is True)
        if current and datetime.now(UTC) - datetime.fromisoformat(data["resolved_at"]) < TTL:
            return data
    except Exception:
        pass
    return None


def llm_pick(company: str, hits: list[dict]):
    """Last resort: the fast model chooses the careers page among search results."""
    from langchain_core.messages import HumanMessage
    from pydantic import BaseModel, Field

    from jobagent import llm

    class Choice(BaseModel):
        index: int = Field(description="1-based index of the result that is the company's own careers / jobs page; "
                                       "0 if none is")

    text = "\n".join(f"[{i}] {h.get('title', '')} {h.get('href', '')}" for i, h in enumerate(hits, 1))
    out = llm.structured(Choice, "fast", timeout=60).invoke([HumanMessage(
        f"Which result is the official careers or jobs page of {company} (its own site or its applicant-tracking "
        f"board), not a job aggregator or news page?\n{text}")])
    return hits[out.index - 1] if 0 < out.index <= len(hits) else None


def _owned_model_destination(url, company, website=None):
    """A model-selected path mentioning the company does not prove site ownership."""
    from jobagent import db
    from jobagent.tools.jobqueue import employer_key
    p=urlparse(url)
    if p.scheme not in ('http','https') or not p.hostname or p.username or p.password or AGGREGATORS.search(p.hostname):
        return False
    brand=re.sub(r'[^a-z0-9]','',employer_key(company))
    words=_words(company)-{'systems','solutions','services','technology','technologies','global','group'}
    if board:=board_of(url):
        token=re.sub(r'[^a-z0-9]','',board['token'].split('/')[0].lower())
        return token==brand or token in words
    domain=db.registrable_domain(p.hostname)
    if website and domain==db.registrable_domain(urlparse(website).hostname or ''):
        return True
    stem=domain.split('.')[0].lower()
    return stem==brand or stem in words or any(stem==word+suffix for word in words for suffix in ('jobs','careers'))


def resolve(company: str, website: str | None = None, log=print, refresh: bool = False, search=None,
            pick_llm=llm_pick) -> dict:
    """{'company', 'url', 'how', 'board', 'blocked', 'resolved_at'}; url is '' when nothing was found."""
    if not refresh and (c := cached(company)):
        return c
    if search is None:
        from jobagent.tools.research import _search as search
    hits = search(f"{company} careers", 8)
    if not hits:  # an empty answer is usually rate limiting: once more after a pause
        time.sleep(8)
        hits = search(f"{company} careers", 8)
    found = pick_from_search(hits, company)
    how = "search"
    if not found:
        site = website
        if not site:
            from jobagent.tools.research import find_website
            site = find_website(company)
        links: list[str] = []
        if site:
            final, markup, status, _ = _get(site)
            links = footer_links(markup, final) if markup else []
            if not links:  # JavaScript-built footer
                links = footer_links(_browser_html(site), site)
        if links:
            found, how = {"url": links[0], "title": "footer link"}, "footer"
            log(f"careers: {company}: no careers result in search; footer link {links[0]}")
    if not found and hits and pick_llm is not None:
        try:
            if pick := pick_llm(company, hits):
                if not _owned_model_destination(pick.get('href',''),company,website):
                    log(f'careers: {company}: model-selected source rejected; company ownership is unverified')
                    return {'company':company,'url':pick.get('href',''),'how':'llm (rejected: ownership unverified)',
                            'board':None,'blocked':True,'reason':'model-selected careers source is not verified as company-owned',
                            'resolver_version':4,'resolved_at':datetime.now(UTC).isoformat(timespec='seconds')}
                found, how = {"url": pick["href"], "title": pick.get("title", "")}, "llm (flagged: check it)"
                log(f"careers: {company}: chosen by the model, please check: {found['url']}")
        except Exception as e:
            log(f"careers: {company}: model pick failed ({type(e).__name__})")
    result = {"company": company, "url": "", "how": "none", "board": None, "blocked": False, "resolver_version": 4,
              "resolved_at": datetime.now(UTC).isoformat(timespec="seconds")}
    probe_issues: list[str] = []
    if found:
        final, markup, status, blocked = _get(found["url"])
        result.update(original_careers_url=found['url'], url=final if status and status < 400 else found['url'], how=how,
                      resolution_chain=[{'kind': 'careers', 'url': found['url'], 'final_url': final, 'status': status}])
        # Retain trusted board resolution behaviour; refusal handling inside the
        # new catalog traversal never triggers extra probes or alternate routes.
        board = board_of(final) or (scan_for_board(markup, final) if markup else None)
        refused = blocked or status in (401, 403, 429) or bool(CHALLENGE.search(markup[:6000]))
        result.update(board=board, blocked=bool(refused and not board))
        root_rendered = False
        if not board and not markup and not result['blocked']:
            # Preserve the existing empty-response JS fallback, but share its
            # browser budget with catalog traversal rather than rendering twice.
            root_rendered = True
            markup = _browser_html(found['url'])
            result['resolution_chain'].append({'kind': 'careers_render', 'url': found['url']})
            result['board'] = scan_for_board(markup, final)
            if not result['board'] and CHALLENGE.search(markup[:6000]):
                result['blocked'] = True
        if not result['board'] and not result['blocked'] and 200 <= status < 400:
            followed = follow_official_catalog(markup, final, render_already_used=root_rendered)
            result.update(url=followed['url'], board=followed['board'], blocked=followed['blocked'],
                          resolution_chain=result['resolution_chain'] + followed['resolution_chain'][1:],
                          catalog_probe_complete=followed['catalog_probe_complete'])
        if not result["board"] and not result['blocked']:
            result["board"] = guess_active_board(company, website or found["url"], issues=probe_issues)
            if result["board"] and result["board"].get("active") is True:
                log(f"careers: {company}: active {result['board']['family']} board guessed from the company name; "
                    "verified against its public postings and employer name")
        if blocked and not result["board"]:
            log(f"careers: {company}: {found['url']} answered with a bot check or refusal; open it yourself")
    for issue in probe_issues:
        log(f"careers: {company}: {issue}; provisional lookup will not be cached")
    board = result.get("board") or {}
    provisional = bool(probe_issues) or ("active" in board and board["active"] is not True)
    result['enumeration_complete'] = False  # resolution alone never enumerates a board
    if result["url"] and result.get('board') and not result['blocked'] and not provisional:
        p = _cache_path(company)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(result, indent=2))
    return result
