"""Listing completeness and DOM-source regressions; no live sites or model calls."""

from types import SimpleNamespace

import pytest

from jobagent import db
from jobagent.config import get_settings
from jobagent.tools import discovery as D, jobqueue as Q, listings as L
from jobagent.tools import multi_input as M, queue_ingest as I


CONFIG = {"semantic_threshold": 0.9, "global_exclude_patterns": [], "roles": [
    {"id": "swe", "title": "Software Engineer", "patterns": [r"(?i)software engineer"], "description": "software engineering", "priority": 3}
]}
FOUND = {"url": "https://careers.example.test", "how": "fixture", "board": {"family": "greenhouse", "token": "acme"}}


def listing(number=1):
    """Create a public US posting for deterministic regex matching."""
    return Q.Listing("Acme", "Software Engineer", f"https://careers.example.test/job/{number}", ["Austin, TX"], req_id=str(number), portal="greenhouse")


def test_collection_preserves_list_behaviour_and_nonempty_partial_metadata():
    rows = L.Collection([listing()], complete=False, note="catalog page budget reached")
    assert isinstance(rows, list) and len(rows) == 1 and list(rows)[0].req_id == "1"
    assert rows.complete is False and rows.note == "catalog page budget reached"
    assert L.Collection().complete is True


def discover(conn, rows, **kwargs):
    """Exercise real discovery while replacing only public collection/resolution."""
    return D.discover("Acme", CONFIG, conn, resolver=lambda *_a, **_k: FOUND,
                      collector=lambda *_a, **_k: rows, judge=None, embed=None,
                      log=lambda _m: None, **kwargs)


def test_discovery_keeps_nonempty_partial_collection_incomplete_and_retains_rows(tmp_path):
    conn = db.connect(tmp_path / "jobs.sqlite")
    try:
        result = discover(conn, L.Collection([listing()], complete=False, note="catalog page budget reached"))
        assert result.enumeration_complete is False
        assert result.listings == 1 and result.counts.get("queued") == 1
        assert "catalog page budget reached" in result.note
        assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
    finally:
        conn.close()


def test_complete_empty_feed_is_a_legitimate_zero_match_result(tmp_path):
    conn = db.connect(tmp_path / "jobs.sqlite")
    try:
        result = discover(conn, L.Collection())
        assert result.enumeration_complete is True and result.listings == 0 and not result.note
    finally:
        conn.close()


@pytest.mark.parametrize('active',[False,None])
def test_provisional_empty_board_guess_is_not_a_completed_company_search(tmp_path,active):
    conn=db.connect(tmp_path/'provisional.sqlite')
    try:
        found={**FOUND,'board':{**FOUND['board'],'active':active}}
        result=D.discover('Acme',CONFIG,conn,resolver=lambda *_a,**_k:found,collector=lambda *_a,**_k:pytest.fail('provisional board must not be collected as definitive'),log=lambda _:None)
        assert not result.enumeration_complete and result.listings==0 and 'provisional' in result.note
    finally:conn.close()


def test_discovery_explicit_truncation_cannot_claim_full_enumeration(tmp_path):
    conn = db.connect(tmp_path / "jobs.sqlite")
    try:
        result = discover(conn, L.Collection([listing(1), listing(2)]), limit=1)
        assert result.listings == 1 and result.enumeration_complete is False
        assert result.note
    finally:
        conn.close()


@pytest.fixture
def queue_world(tmp_path, monkeypatch):
    """Private settings retain the shared cached getter used by imported modules."""
    for key in ("state", "data", "outputs"):
        path = tmp_path / key
        path.mkdir()
        monkeypatch.setenv(key.upper() + "_DIR", str(path))
    monkeypatch.setenv("PACING_MAX_PER_COMPANY", "100")
    get_settings.cache_clear()
    settings = get_settings()

    class Pipeline:
        def __init__(self, conn=None, settings=None, log=print):
            pass

        def run(self, *args, **kwargs):
            pytest.fail("No opening was queued by this discovery-outcome fixture")

    monkeypatch.setattr("jobagent.tools.pipeline.Pipeline", Pipeline)
    conn = I.connect(settings)
    conn.close()
    try:
        yield settings, Pipeline()
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize("caller", ["queue_process", "durable_run"])
@pytest.mark.parametrize("complete", [False, True])
def test_both_durable_callers_preserve_nonempty_partial_status(queue_world, caller, complete):
    settings, pipeline = queue_world
    note = "limited catalog pages" if not complete else ""

    def collect(names):
        return [SimpleNamespace(company=n, listings=1, counts={"skipped": 1}, note=note,
                                enumeration_complete=complete) for n in names]

    if caller == "queue_process":
        conn = I.connect(settings)
        try:
            I.add(conn, ["Acme"])
        finally:
            conn.close()
        result = I.process(settings, through="scrape", limit=1, pipeline=pipeline, discover=collect, log=lambda _m: None)
        assert result["companies"][0]["status"] == ("done" if complete else "failed")
    else:
        result = M.run_inputs(["Acme"], through="scrape", limit=1, discover=collect, log=lambda _m: None)
        company = next(r for r in result if r.kind == "company" and r.state in ("discovered", "failed"))
        assert company.state == ("discovered" if complete else "failed")
        assert bool(M.exit_code(result)) is (not complete)
    conn = I.connect(settings)
    try:
        assert conn.execute("SELECT status FROM companies WHERE company_key='acme'").fetchone()[0] == ("done" if complete else "failed")
        if not complete:
            assert "limited catalog pages" in conn.execute("SELECT note FROM companies WHERE company_key='acme'").fetchone()[0]
    finally:
        conn.close()


@pytest.mark.parametrize("caller", ["queue_process", "durable_run"])
def test_complete_zero_is_done_in_both_durable_callers(queue_world, caller):
    settings, pipeline = queue_world
    results = lambda names: [SimpleNamespace(company=n, listings=0, counts={}, note="", enumeration_complete=True) for n in names]
    if caller == "queue_process":
        conn = I.connect(settings)
        try:
            I.add(conn, ["Acme"])
        finally:
            conn.close()
        result = I.process(settings, through="scrape", limit=1, pipeline=pipeline, discover=results, log=lambda _m: None)
        assert result["companies"][0]["status"] == "done"
    else:
        result = M.run_inputs(["Acme"], through="scrape", limit=1, discover=results, log=lambda _m: None)
        assert next(r for r in result if r.kind == "company" and r.state == "discovered").code == 0
        assert M.exit_code(result) == 0


def test_unsupported_empty_collection_does_not_claim_exhaustive_enumeration():
    rows = L.collect({"url": "https://careers.example.test", "board": {"family": "unsupported", "token": "acme"}}, "Acme", log=lambda _m: None,
                     get_json=lambda *_a, **_k: pytest.fail("Unsupported board must not request an invented endpoint"))
    assert not rows and rows.complete is False and rows.note


@pytest.mark.parametrize("family,payload", [("greenhouse", {"jobs": []}), ("lever", []), ("ashby", {"jobs": []})])
def test_known_full_feed_with_explicit_empty_array_is_complete(family, payload):
    rows = L.collect({"url": "https://careers.example.test", "board": {"family": family, "token": "acme"}}, "Acme",
                     get_json=lambda *_a, **_k: payload, log=lambda _m: None)
    assert not rows and rows.complete is True


@pytest.mark.parametrize("payload", [None, {"error": "unavailable"}])
def test_failed_or_malformed_known_feed_is_not_a_complete_empty_feed(payload):
    rows = L.collect({"url": "https://careers.example.test", "board": {"family": "greenhouse", "token": "acme"}}, "Acme",
                     get_json=lambda *_a, **_k: payload, log=lambda _m: None)
    assert not rows and rows.complete is False and rows.note


def test_dom_collection_is_explicitly_best_effort_even_when_it_finds_a_job():
    rows = L.collect({"url": "https://careers.example.test/search"}, "Acme", get_html=lambda _url: '<a href="/job/2025">Software Engineer</a>', log=lambda _m: None)
    assert len(rows) == 1 and rows.complete is False and rows.note


@pytest.mark.parametrize("href", ["https://www.newsweek.com/rankings/most-trustworthy-companies-2025", "/news/most-trustworthy-companies-2025"])
def test_dom_rejects_ranking_news_even_when_path_ends_in_a_year(href):
    markup = f'<a href="{href}">Most trustworthy companies</a>'
    assert L.parse_dom(markup, "https://careers.example.test/search", "Acme") == []


def test_dom_preserves_real_job_year_and_comma_title():
    markup = '<a href="/job/2025">Software Engineer, Applied AI</a>'
    rows = L.parse_dom(markup, "https://careers.example.test/search", "Acme")
    assert len(rows) == 1 and rows[0].title == "Software Engineer, Applied AI"
    assert rows[0].url == "https://careers.example.test/job/2025"


def test_dom_does_not_promote_location_only_anchor_into_job_title():
    assert L.parse_dom('<a href="/job/1234">Cary, NC</a>', "https://careers.example.test/search", "Acme") == []


def test_dom_duplicate_href_uses_heading_title_and_card_location():
    markup = '''<ul><li class="job-card">
      <a href="/job/2025"><span class="location">Cary, NC</span></a>
      <h3><a href="/job/2025">Software Engineer, Cloud</a></h3>
      <span class="location">Cary, NC</span>
    </li></ul>'''
    rows = L.parse_dom(markup, "https://careers.example.test/search", "Acme")
    assert len(rows) == 1 and rows[0].title == "Software Engineer, Cloud"
    assert rows[0].locations == ["Cary, NC"]


def test_dom_structured_card_can_supply_title_instead_of_generic_link_caption():
    markup = '<article class="job-card"><h2>Software Engineer</h2><a href="/details?id=123">View position</a><div class="location">Austin, TX</div></article>'
    rows = L.parse_dom(markup, "https://careers.example.test/search", "Acme")
    assert len(rows) == 1 and rows[0].title == "Software Engineer"
    assert rows[0].locations == ["Austin, TX"]


def test_dom_accepts_supported_external_ats_job_link_but_not_other_external_jobs():
    markup = '<a href="https://boards.greenhouse.io/acme/jobs/123">Software Engineer</a><a href="https://unrelated.example.org/jobs/456">Software Engineer</a>'
    rows = L.parse_dom(markup, "https://careers.example.test/search", "Acme")
    assert [r.url for r in rows] == ["https://boards.greenhouse.io/acme/jobs/123"]


def test_discovery_result_legacy_injected_default_remains_complete():
    assert D.Result("Legacy injected company").enumeration_complete is True


def test_smartrecruiters_reported_total_larger_than_returned_page_is_partial():
    payload = {"content": [{"id": "job-1", "name": "Software Engineer", "location": {"city": "Austin", "region": "TX", "country": "us"}}], "totalFound": 2}
    rows = L.collect({"url": "https://jobs.smartrecruiters.com/Acme", "board": {"family": "smartrecruiters", "token": "Acme"}}, "Acme",
                     get_json=lambda *_a, **_k: payload, log=lambda _m: None)
    assert len(rows) == 1 and rows.complete is False and rows.note


def test_workday_page_budget_cannot_claim_catalog_enumeration_complete(monkeypatch):
    monkeypatch.setattr(L, "WORKDAY_PAGES", 2)
    monkeypatch.setattr(L.time, "sleep", lambda _seconds: None)
    offsets = []

    def feed(_url, _method, body):
        offset = body["offset"]
        offsets.append(offset)
        return {"total": 200, "jobPostings": [{"title": "Software Engineer", "externalPath": f"/job/Engineer_REQ{offset+i}", "locationsText": "Austin, TX"} for i in range(20)]}

    rows = L.collect({"url": "https://acme.wd5.myworkdayjobs.com/External", "board": {"family": "workday", "token": "acme/wd5/External"}}, "Acme",
                     queries=["Software Engineer"], get_json=feed, log=lambda _m: None)
    assert offsets == [0, 20]
    assert len(rows) == 40 and rows.complete is False and rows.note


@pytest.mark.parametrize('legacy', [False, True])
def test_empty_search_namespace_feed_cannot_establish_company_zero(tmp_path, legacy):
    conn = db.connect(tmp_path / 'search-locator.sqlite')
    found = {'url': 'https://jobs.ashbyhq.com/acme',
             'board': {'family': 'ashby', 'token': 'acme'},
             'how': 'search-linked ATS (matched namespace)',
             'resolution_chain': [{'kind': 'search_provider', 'url': 'https://jobs.ashbyhq.com/acme'}]}
    if not legacy:
        found['resolution_status'] = 'search_locator_unverified'
    try:
        result = D.discover('Acme', CONFIG, conn, resolver=lambda *_a, **_k: found,
            collector=lambda value, company, *_a, **_k: L.collect(value, company,
                get_json=lambda *_a, **_k: {'jobs': []}, log=lambda _: None),
            judge=None, embed=None, log=lambda _: None)
        assert result.listings == 0 and result.enumeration_complete is False
        assert 'unverified search-linked' in result.note
        assert conn.execute('SELECT COUNT(*) FROM jobs').fetchone()[0] == 0
    finally:
        conn.close()


def test_nonempty_search_namespace_feed_retains_normal_catalog_completeness(tmp_path):
    conn = db.connect(tmp_path / 'active-search-locator.sqlite')
    found = {**FOUND, 'resolution_status': 'search_locator_unverified'}
    try:
        result = D.discover('Acme', CONFIG, conn, resolver=lambda *_a, **_k: found,
            collector=lambda *_a, **_k: L.Collection([listing()]), judge=None, embed=None, log=lambda _: None)
        assert result.enumeration_complete is True and result.listings == 1
        assert result.counts.get('queued') == 1
    finally:
        conn.close()


def test_owned_empty_ashby_feed_remains_a_complete_zero(tmp_path):
    conn = db.connect(tmp_path / 'owned-empty.sqlite')
    found = {**FOUND, 'board': {'family': 'ashby', 'token': 'acme'},
             'how': 'official careers Apply link',
             'resolution_chain': [{'kind': 'careers', 'url': FOUND['url'], 'status': 200}]}
    try:
        result = D.discover('Acme', CONFIG, conn, resolver=lambda *_a, **_k: found,
            collector=lambda value, company, *_a, **_k: L.collect(value, company,
                get_json=lambda *_a, **_k: {'jobs': []}, log=lambda _: None),
            judge=None, embed=None, log=lambda _: None)
        assert result.enumeration_complete is True and result.listings == 0 and not result.note
    finally:
        conn.close()


@pytest.mark.parametrize('caller', ['queue_process', 'durable_run'])
def test_unverified_empty_search_feed_is_failed_in_both_durable_callers(queue_world, caller):
    settings, pipeline = queue_world
    found = {'url': 'https://jobs.ashbyhq.com/acme', 'board': {'family': 'ashby', 'token': 'acme'},
             'how': 'search-linked ATS (matched namespace)', 'resolution_status': 'search_locator_unverified'}
    def collect(names):
        conn = db.connect(settings.state_dir / 'jobs.sqlite')
        try:
            return [D.discover(name, CONFIG, conn, resolver=lambda *_a, **_k: found,
                collector=lambda value, company, *_a, **_k: L.collect(value, company,
                    get_json=lambda *_a, **_k: {'jobs': []}, log=lambda _: None),
                judge=None, embed=None, log=lambda _: None) for name in names]
        finally:
            conn.close()
    if caller == 'queue_process':
        conn = I.connect(settings)
        try:
            I.add(conn, ['Acme'])
        finally:
            conn.close()
        result = I.process(settings, through='scrape', limit=1, pipeline=pipeline,
                           discover=collect, log=lambda _: None)
        assert result['companies'][0]['status'] == 'failed'
        assert 'unverified search-linked' in result['companies'][0]['note']
    else:
        result = M.run_inputs(['Acme'], through='scrape', limit=1, discover=collect, log=lambda _: None)
        assert next(row for row in result if row.kind == 'company' and row.state == 'failed').code == 1
        assert M.exit_code(result) == 1
