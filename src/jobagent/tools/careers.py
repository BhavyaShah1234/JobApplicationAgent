"""Find a company's careers page and the applicant-tracking board behind it (step 14a).

1. Search for "<company> careers" and prefer an employer-verified public ATS
   catalog before requesting a marketing root. Public probes share one bounded
   request/time budget and stop on refusals or indeterminate results.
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
    r"(?i)(?:^|\.)(?:wikipedia|linkedin|glassdoor|indeed|ziprecruiter|crunchbase|bloomberg|facebook|instagram|twitter|x\.com|"
    r"youtube|reddit|yelp|zoominfo|dnb\.com|builtin|levels\.fyi|comparably|simplyhired|monster|careerbuilder|"
    r"wellfound|angel\.co|owler|forbes|reuters|yahoo|msn|cnbc|wsj|nytimes|bbb\.org|mapquest|jooble|talent\.com|"
    r"adzuna|learn4good|jobrapido|joblist|snagajob|salary\.com|payscale|tiktok|pinterest|medium\.com)(?:\.|$)")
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
        """Yield JobPosting objects from JSON-LD lists and nested @graph containers."""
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


def pick_from_search(hits: list[dict], company: str, website: str | None = None) -> dict | None:
    """Find a careers result whose domain or ATS token identifies the employer.

    Args:
        hits: Search results containing href and optional title fields.
        company: Employer identity to match, including verified aliases.
        website: Optional supplied official website domain.

    Returns:
        The first owned careers destination, or None. A company name appearing
        only in an unrelated site's path never establishes ownership.
    """
    for hit in hits:
        url = hit.get("href", "")
        p = urlparse(url)
        host = p.netloc.lower()
        if not host or AGGREGATORS.search(host):
            continue
        own = _owned_model_destination(url, company, website)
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


class _ProbeStopped(Exception):
    """A public-provider refusal, temporary failure or exhausted shared budget."""

    def __init__(self, kind: str, reason: str):
        super().__init__(reason)
        self.kind = kind


class _PublicProbe:
    """Shared request/admission budget with remaining per-I/O HTTP timeouts.

    New requests stop after the elapsed budget. A synchronous response can finish
    later if data keeps arriving; late responses are discarded, never trusted.
    """

    def __init__(self, get=None, max_requests=10, timeout_s=20):
        self.get_override = get
        self.max_requests = max_requests
        self.deadline = time.monotonic() + timeout_s
        self.requests = 0
        self.chain = []

    def get(self, url):
        """Fetch one public endpoint within the remaining shared budget.

        Args:
            url: Public provider endpoint proposed by the resolver.

        Returns:
            The HTTP response, without automatically following redirects.

        Raises:
            _ProbeStopped: The lookup fails or its request/time budget expires.
        """
        remaining = self.deadline - time.monotonic()
        if self.requests >= self.max_requests or remaining <= 0:
            raise _ProbeStopped('indeterminate', 'Public ATS lookup exhausted its request/time budget')
        self.requests += 1
        entry = {'kind': 'public_provider', 'url': url}
        self.chain.append(entry)
        try:
            response = (self.get_override(url) if self.get_override else
                        httpx.get(url, headers=UA, timeout=remaining, follow_redirects=False))
        except Exception as exc:
            entry['outcome'] = 'indeterminate'
            raise _ProbeStopped('indeterminate', f'Public ATS lookup failed ({type(exc).__name__})') from None
        entry['status'] = response.status_code
        if time.monotonic() > self.deadline:
            entry['outcome'] = 'indeterminate'
            raise _ProbeStopped('indeterminate', 'Public ATS lookup exhausted its request/time budget')
        return response


def _provider_response(get, url):
    """Read only the requested HTTPS provider endpoint; absence differs from refusal."""
    response = get(url)
    status = response.status_code
    body = str(getattr(response, 'text', ''))[:6000]
    html_response = body.lstrip().lower().startswith(('<!doctype', '<html', '<head', '<body'))
    if status in (401, 403, 429) or (html_response and CHALLENGE.search(body)):
        raise _ProbeStopped('refused', f'Public ATS endpoint returned a refusal (HTTP {status})')
    expected, final = urlparse(url), urlparse(str(getattr(response, 'url', '')))
    try:
        port = final.port
    except ValueError:
        raise _ProbeStopped('indeterminate', 'Public ATS endpoint returned an invalid destination') from None
    if (final.scheme != 'https' or final.hostname != expected.hostname or final.username or final.password
            or port not in (None, 443) or final.path.rstrip('/') != expected.path.rstrip('/')
            or parse_qs(final.query) != parse_qs(expected.query) or final.fragment):
        raise _ProbeStopped('indeterminate', 'Public ATS endpoint redirected away from its requested resource')
    if status in (404, 410):
        return None
    if status != 200:
        raise _ProbeStopped('indeterminate', f'Public ATS endpoint returned HTTP {status}')
    return response


def _employer_matches(name: str, company: str) -> bool:
    from jobagent.tools.referrals import company_key, company_keys

    return isinstance(name, str) and bool(company_key(name)) and company_key(name) in company_keys(company)


def _board_candidates(company: str, website: str = '') -> list[str]:
    """Conservative ASCII spellings; candidates never establish employer ownership."""
    from jobagent import db
    from jobagent.tools.referrals import company_key, company_keys

    if not company.isascii() or not company_key(company):
        return []
    flat = re.sub(r'[^a-z0-9]', '', company.lower())
    values = [flat, re.sub(r'[^a-z0-9]+', '-', company.lower()).strip('-'), company_key(company)]
    values += sorted(company_keys(company) - {company_key(company)})
    parsed = urlparse(website)
    if parsed.scheme in ('http', 'https') and parsed.hostname and not parsed.username and not parsed.password:
        label = db.registrable_domain(parsed.hostname).split('.')[0]
        if label and re.fullmatch(r'[a-z0-9-]+', label):
            values.append(label)
    values += [flat + 'usa', flat + 'inc']
    return list(dict.fromkeys(x for x in values if x))


def _greenhouse_metadata(company, token, get):
    url = f'https://boards-api.greenhouse.io/v1/boards/{token}'
    response = _provider_response(get, url)
    if response is None:
        return None
    try:
        data = response.json()
    except (ValueError, TypeError):
        raise _ProbeStopped('indeterminate', 'Greenhouse metadata returned an unexpected format') from None
    if not isinstance(data, dict) or not isinstance(data.get('name'), str) or not data['name'].strip():
        raise _ProbeStopped('indeterminate', 'Greenhouse metadata returned an unexpected format')
    if not _employer_matches(data['name'], company):
        return None
    return {'family': 'greenhouse', 'token': token, 'url': f'https://boards.greenhouse.io/{token}',
            'verified_employer': data['name']}


def guess_greenhouse(company: str, website: str = '', get=None, issues: list[str] | None = None) -> dict | None:
    """Verify guessed Greenhouse metadata against the employer's exact identity.

    Args:
        company: Employer name, with explicitly verified aliases allowed.
        website: Optional official website used to propose a board token.
        get: Optional HTTP stand-in accepting one URL.
        issues: Receives refusal or indeterminate explanations.

    Returns:
        Verified board metadata, or None when absent or provisional.
    """
    get = get or _PublicProbe().get
    issues = issues if issues is not None else []
    try:
        for token in _board_candidates(company, website):
            if board := _greenhouse_metadata(company, token, get):
                return board
    except _ProbeStopped as exc:
        issues.append(str(exc))
    return None


def _active_greenhouse(board, get):
    response = _provider_response(get, f"https://boards-api.greenhouse.io/v1/boards/{board['token']}/jobs")
    if response is None:
        raise _ProbeStopped('indeterminate', 'Verified Greenhouse board has no readable public feed')
    try:
        data = response.json()
    except (ValueError, TypeError):
        raise _ProbeStopped('indeterminate', 'Greenhouse jobs returned an unexpected format') from None
    jobs = data.get('jobs') if isinstance(data, dict) else None
    if not isinstance(jobs, list) or any(not isinstance(job, dict) or not job.get('id')
            or not isinstance(job.get('title'), str) or not job['title'].strip()
            or not _posting_url(job.get('absolute_url')) for job in jobs):
        raise _ProbeStopped('indeterminate', 'Greenhouse jobs returned an unexpected format')
    # Company-hosted absolute_url values are legitimate. Identity comes from the
    # verified metadata and exact API endpoint, not a guessed posting hostname.
    return {**board, 'active': bool(jobs)}


def _posting_url(value):
    """Validate a public posting URL without assuming the ATS owns its hostname."""
    if not isinstance(value, str):
        return False
    try:
        parsed = urlparse(value)
        _ = parsed.port  # Reject malformed/out-of-range ports.
        return bool(parsed.scheme in ('http', 'https') and parsed.hostname
                    and not parsed.username and not parsed.password)
    except ValueError:
        return False


def _active_lever(company, token, get):
    feed = _provider_response(get, f'https://api.lever.co/v0/postings/{token}?mode=json')
    if feed is None:
        return None
    try:
        jobs = feed.json()
    except (ValueError, TypeError):
        raise _ProbeStopped('indeterminate', 'Lever feed returned an unexpected format') from None
    if not isinstance(jobs, list):
        raise _ProbeStopped('indeterminate', 'Lever feed returned an unexpected format')
    if not jobs:
        return None
    for job in jobs:
        if (not isinstance(job, dict) or not job.get('id')
                or not isinstance(job.get('text'), str) or not job['text'].strip()
                or not _posting_url(job.get('hostedUrl'))):
            raise _ProbeStopped('indeterminate', 'Lever feed returned an unexpected posting format')
        hosted = urlparse(str(job.get('hostedUrl', '')))
        if (hosted.scheme != 'https' or hosted.hostname != 'jobs.lever.co' or hosted.port not in (None, 443)
                or hosted.username or hosted.password
                or hosted.path.split('/')[1:2] != [token]):
            return None
    board_url = f'https://jobs.lever.co/{token}'
    board = _provider_response(get, board_url)
    if board is None:
        raise _ProbeStopped('indeterminate', 'Active Lever feed has no readable employer board')
    try:
        titles = lh.fromstring(board.text).xpath('//title/text()')
    except (ValueError, lh.etree.ParserError):
        raise _ProbeStopped('indeterminate', 'Lever board returned an unexpected format') from None
    if len(titles) != 1 or not _employer_matches(titles[0], company):
        return None
    return {'family': 'lever', 'token': token, 'url': board_url, 'active': True,
            'verified_employer': titles[0]}


def guess_lever(company: str, get=None, issues: list[str] | None = None) -> dict | None:
    """Verify an active Lever feed and its hosted board's exact employer name.

    Args:
        company: Employer name, with explicitly verified aliases allowed.
        get: Optional HTTP stand-in accepting one URL.
        issues: Receives refusal or indeterminate explanations.

    Returns:
        A verified active board, or None when absent or provisional.
    """
    from jobagent.tools.referrals import company_key, company_keys

    if not company.isascii() or not company_key(company):
        return None
    get = get or _PublicProbe().get
    issues = issues if issues is not None else []
    tokens = list(dict.fromkeys([re.sub(r'[^a-z0-9]', '', company.lower()),
                                re.sub(r'[^a-z0-9]+', '-', company.lower()).strip('-'),
                                company_key(company), *sorted(company_keys(company))]))
    try:
        for token in tokens:
            if board := _active_lever(company, token, get):
                return board
    except _ProbeStopped as exc:
        issues.append(str(exc))
    return None


def guess_active_board(company: str, website: str = '', issues: list[str] | None = None, *,
                       candidates=(), get=None, diagnostics: dict | None = None) -> dict | None:
    """Find an employer-verified active board under one public-provider budget.

    Args:
        company: Exact employer name or an explicitly verified alias.
        website: Optional official website used only to propose a token.
        issues: Destination for provisional/refusal explanations.
        candidates: Search-linked Greenhouse/Lever board dictionaries, checked first.
        get: Optional HTTP stand-in accepting one URL.
        diagnostics: Receives status, reason and the actual public request chain.

    Returns:
        A verified active board, a provisional/empty verified Greenhouse board,
        or None. Any reported issue stops all remaining probes and root fallback.
    """
    issues = issues if issues is not None else []
    diagnostics = diagnostics if diagnostics is not None else {}
    probe = _PublicProbe(get)
    diagnostics.update(status='absent', resolution_chain=probe.chain)
    visited = set()
    guessed = None
    from jobagent.tools.referrals import company_key, company_keys

    if not company.isascii() or not company_key(company):
        return None
    lever_tokens = list(dict.fromkeys([re.sub(r'[^a-z0-9]', '', company.lower()),
                                      re.sub(r'[^a-z0-9]+', '-', company.lower()).strip('-'),
                                      company_key(company), *sorted(company_keys(company))]))
    proposed = [*candidates,
                *({'family': 'greenhouse', 'token': token} for token in _board_candidates(company, website)),
                *({'family': 'lever', 'token': token} for token in lever_tokens)]
    try:
        for candidate in proposed:
            family, token = candidate.get('family'), candidate.get('token', '')
            if family not in ('greenhouse', 'lever') or not re.fullmatch(r'[A-Za-z0-9_-]+', token):
                continue
            identity = (family, token)
            if identity in visited:
                continue
            visited.add(identity)
            if family == 'greenhouse':
                metadata = _greenhouse_metadata(company, token, probe.get)
                if not metadata:
                    continue
                guessed = {**metadata, 'active': None}
                board = _active_greenhouse(metadata, probe.get)
                guessed = board
            else:
                board = _active_lever(company, token, probe.get)
            if board and board.get('active') is True:
                diagnostics['status'] = 'verified'
                return board
    except _ProbeStopped as exc:
        issues.append(str(exc))
        diagnostics.update(status=exc.kind, reason=str(exc))
    return guessed


def _cache_path(company: str):
    from jobagent.tools.jobqueue import slug

    return get_settings().state_dir / "companies" / f"{slug(company)}.careers.json"


def _namespace_only(data: dict) -> bool:
    """Identify provisional search locators, including the old cached shape."""
    return (data.get('resolution_status') == 'search_locator_unverified'
            or (data.get('how') == 'search-linked ATS (matched namespace)'
                and not (data.get('board') or {}).get('verified_employer')
                and all(entry.get('kind') == 'search_provider' for entry in data.get('resolution_chain', []))))


def cached(company: str) -> dict | None:
    p = _cache_path(company)
    try:
        data = json.loads(p.read_text())
        if _namespace_only(data):
            return None
        # Older misses on UKG/KPMG predate their adapters. Refresh those unknown boards once.
        board=data.get('board') or {}
        version=data.get('resolver_version',0)
        current=(version>=5 or bool(version>=3 and board) or bool(board and board.get('family')!='greenhouse'))
        current=current and ('active' not in board or board['active'] is True)
        if board.get('family') in ('greenhouse', 'lever'):
            verified = _employer_matches(board.get('verified_employer', ''), company)
            source = data.get('original_careers_url') or data.get('url', '')
            if version < 5 and not verified and not _owned_model_destination(source, company):
                current = False
            if version >= 5 and board.get('verified_employer') and not verified:
                current = False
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
    """Require an exact employer domain/token or a supplied official website domain."""
    from jobagent import db
    from jobagent.tools.referrals import company_key, company_keys

    p = urlparse(url)
    if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password or AGGREGATORS.search(p.hostname):
        return False
    keys = company_keys(company)
    if board := board_of(url):
        return company_key(board['token'].split('/')[0]) in keys
    domain = db.registrable_domain(p.hostname)
    if website:
        official = urlparse(website)
        if (official.scheme in ('http', 'https') and official.hostname and not official.username and not official.password
                and domain == db.registrable_domain(official.hostname)):
            return True
    literal = company.strip().casefold()
    if re.fullmatch(r'[a-z0-9-]+(?:\.[a-z0-9-]+)+', literal):
        return p.hostname == literal or p.hostname.endswith('.' + literal)
    stem = domain.split('.')[0].lower()
    generic = {'systems', 'solutions', 'services', 'technology', 'technologies', 'global', 'group'}
    from jobagent.tools.jobqueue import employer_key
    distinctive = set(employer_key(company).split('-')) - generic
    # A sole distinctive brand such as "Example" in "Example Systems" may
    # identify its domain. Never accept either word of "Pure Storage" alone.
    domain_keys = keys | distinctive if len(distinctive) == 1 else keys
    return any(company_key(stem) in (key, key + 'jobs', key + 'careers') for key in domain_keys if key)


def _search_public_candidates(hits, company, website):
    """Only probe search boards with plausible tokens or explicit employer titles."""
    plausible = {re.sub(r'[^a-z0-9]', '', token.casefold()) for token in _board_candidates(company, website or '')}
    candidates = []
    for hit in hits:
        board = board_of(hit.get('href', ''))
        if not board or board['family'] not in ('greenhouse', 'lever'):
            continue
        token = re.sub(r'[^a-z0-9]', '', board['token'].casefold())
        title = str(hit.get('title', '')).strip()
        title = re.sub(r'(?i)^(?:careers|jobs|open roles|open positions)\s+(?:at|with)\s+', '', title)
        title = re.sub(r'(?i)(?:\s+[|–—-]\s*|\s+)(?:careers|jobs|job openings|open roles|open positions)\s*$', '', title).strip()
        if token in plausible or _employer_matches(title, company):
            candidates.append(board)
    return candidates


def resolve(company: str, website: str | None = None, log=print, refresh: bool = False, search=None,
            pick_llm=llm_pick) -> dict:
    """Resolve a public employer catalog before navigating marketing pages.

    Args:
        company: Employer name to resolve.
        website: Optional official website used for ownership and footer lookup.
        log: Progress-message callback.
        refresh: Ignore an existing usable resolution cache.
        search: Optional search-result provider.
        pick_llm: Optional last-resort selector; its destination must pass ownership checks.

    Returns:
        Catalog URL, board identity, provenance and blocked/provisional state.
        Resolution alone never establishes complete catalog enumeration.
    """
    if not refresh and (c := cached(company)):
        return c
    if search is None:
        from jobagent.tools.research import _search as search
    hits = search(f"{company} careers", 8)
    if not hits:  # an empty answer is usually rate limiting: once more after a pause
        time.sleep(8)
        hits = search(f"{company} careers", 8)
    found = pick_from_search(hits, company, website)
    how = "search"
    probe_issues: list[str] = []
    probe_details: dict = {}
    # A search namespace is weaker than an employer-verified active catalog.
    # Probe once before falling through to a direct Ashby/Workday API locator;
    # neither path needs a marketing-page request.
    linked_other = next((hit for hit in hits if
                         (board := board_of(hit.get('href', '')))
                         and board['family'] not in ('greenhouse', 'lever')
                         and _owned_model_destination(hit.get('href', ''), company, website)), None)
    candidates = _search_public_candidates(hits, company, website)
    public_guess = guess_active_board(company, website or '', issues=probe_issues,
                                      candidates=candidates, diagnostics=probe_details)
    active = public_guess and public_guess.get('active') is True
    if active or probe_issues or probe_details.get('status') in ('refused', 'indeterminate'):
        root = found['url'] if found else website or ''
        chain = ([{'kind': 'search', 'url': root}] if root else []) + probe_details.get('resolution_chain', [])
        result = {'company': company, 'url': public_guess['url'] if public_guess else
                  (root or next((entry['url'] for entry in chain), '')),
                  'original_careers_url': root, 'how': 'public ATS (verified employer)' if active else 'public ATS (provisional)',
                  'board': public_guess, 'blocked': not bool(active), 'resolver_version': 5,
                  'resolution_status': probe_details.get('status', 'verified' if active else 'indeterminate'),
                  'resolution_chain': chain, 'enumeration_complete': False,
                  'resolved_at': datetime.now(UTC).isoformat(timespec='seconds')}
        if not active:
            result['reason'] = probe_details.get('reason') or '; '.join(probe_issues)
        for issue in probe_issues:
            log(f'careers: {company}: {issue}; provisional lookup will not be cached')
        if active and not probe_issues:
            path = _cache_path(company)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(result, indent=2))
        return result
    if linked_other:
        # An uncorroborated search namespace is a locator, not proof that an
        # empty response describes this employer's current catalog. Do not cache it.
        # Let listings.collect make the provider request; opening its HTML first
        # is unnecessary and can encounter a separate marketing/browser check.
        result = {'company': company, 'url': linked_other['href'],
                  'original_careers_url': found['url'] if found else linked_other['href'],
                  'how': 'search-linked ATS (matched namespace)', 'board': board_of(linked_other['href']),
                  'blocked': False, 'resolver_version': 5, 'enumeration_complete': False,
                  'resolution_status': 'search_locator_unverified',
                  'resolution_chain': probe_details.get('resolution_chain', []) +
                      [{'kind': 'search_provider', 'url': linked_other['href']}],
                  'resolved_at': datetime.now(UTC).isoformat(timespec='seconds')}
        return result
    if not found:
        site = website
        if not site:
            from jobagent.tools.research import find_website
            site = find_website(company)
            if site and not _owned_model_destination(site, company):
                log(f'careers: {company}: inferred website excluded; employer ownership is unverified')
                site = None
        links: list[str] = []
        if site:
            final, markup, status, refused = _get(site)
            if refused or status in (401, 403, 429) or CHALLENGE.search(markup[:6000]):
                return {'company': company, 'url': final or site, 'original_careers_url': site, 'how': 'footer',
                        'board': None, 'blocked': True, 'reason': 'Official website refused careers discovery',
                        'resolver_version': 5, 'enumeration_complete': False,
                        'resolution_chain': [{'kind': 'website', 'url': site, 'final_url': final, 'status': status}],
                        'resolved_at': datetime.now(UTC).isoformat(timespec='seconds')}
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
                            'resolver_version':5,'resolved_at':datetime.now(UTC).isoformat(timespec='seconds')}
                found, how = {"url": pick["href"], "title": pick.get("title", "")}, "llm (flagged: check it)"
                log(f"careers: {company}: chosen by the model, please check: {found['url']}")
        except Exception as e:
            log(f"careers: {company}: model pick failed ({type(e).__name__})")
    result = {"company": company, "url": "", "how": "none", "board": None, "blocked": False, "resolver_version": 5,
              "resolved_at": datetime.now(UTC).isoformat(timespec="seconds")}
    if found:
        final, markup, status, blocked = _get(found["url"])
        result.update(original_careers_url=found['url'], url=final if status and status < 400 else found['url'], how=how,
                      resolution_chain=[{'kind': 'careers', 'url': found['url'], 'final_url': final, 'status': status}])
        # Retain trusted board resolution behaviour; refusal handling inside the
        # new catalog traversal never triggers extra probes or alternate routes.
        board = board_of(final) or (scan_for_board(markup, final) if markup else None)
        refused = blocked or status in (401, 403, 429) or bool(CHALLENGE.search(markup[:6000]))
        result.update(board=board, blocked=bool(refused))
        root_rendered = False
        if not board and not markup and not result['blocked']:
            # Preserve the existing empty-response JS fallback, but share its
            # browser budget with catalog traversal rather than rendering twice.
            root_rendered = True
            markup = _browser_html(found['url'])
            result['resolution_chain'].append({'kind': 'careers_render', 'url': found['url']})
            if CHALLENGE.search(markup[:6000]):
                result['blocked'] = True
            else:
                result['board'] = scan_for_board(markup, final)
        if not result['board'] and not result['blocked'] and 200 <= status < 400:
            followed = follow_official_catalog(markup, final, render_already_used=root_rendered)
            result.update(url=followed['url'], board=followed['board'], blocked=followed['blocked'],
                          resolution_chain=result['resolution_chain'] + followed['resolution_chain'][1:],
                          catalog_probe_complete=followed['catalog_probe_complete'])
        if not result['board'] and not result['blocked']:
            result['board'] = public_guess  # Never repeat provider probes after root navigation.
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
