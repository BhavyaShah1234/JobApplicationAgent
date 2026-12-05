"""Public provider discovery before marketing navigation; all HTTP is fake."""

import json
from datetime import UTC, datetime

import pytest

from jobagent.config import get_settings
from jobagent.tools import careers as C
from jobagent.tools import referrals

GH = 'https://boards-api.greenhouse.io/v1/boards/'
ROOT = 'https://careers.acme.test/'


class Response:
    def __init__(self, url, data=None, status=200, text=''):
        self.url, self.data, self.status_code, self.text = url, data, status, text

    def json(self):
        return self.data


@pytest.fixture(autouse=True)
def world(tmp_path, monkeypatch):
    for name in ('data', 'state', 'outputs'):
        folder = tmp_path / name
        folder.mkdir()
        monkeypatch.setenv(name.upper() + '_DIR', str(folder))
    get_settings.cache_clear()
    monkeypatch.setattr(C.httpx, 'get', lambda *a, **k: pytest.fail('Unstubbed external HTTP'))
    monkeypatch.setattr(C, '_get', lambda *a, **k: pytest.fail('Marketing root must remain unrequested'))
    monkeypatch.setattr(C, '_browser_html', lambda *a: pytest.fail('No browser expected'))
    monkeypatch.setattr(C.time, 'sleep', lambda _: None)
    yield tmp_path
    get_settings.cache_clear()


def install_http(monkeypatch, pages, calls):
    def get(url, **kwargs):
        calls.append((url, kwargs))
        value = pages.get(url, Response(url, status=404))
        if isinstance(value, BaseException):
            raise value
        return value
    monkeypatch.setattr(C.httpx, 'get', get)


def resolve(hits=None, company='Acme', **kwargs):
    return C.resolve(company, search=lambda *_: hits if hits is not None else [{'href': ROOT}],
                     pick_llm=None, log=lambda _: None, **kwargs)


def active_pages(token='acme', employer='Acme'):
    return {GH + token: Response(GH + token, {'name': employer}),
            GH + token + '/jobs': Response(GH + token + '/jobs', {'jobs': [
                {'id': 101, 'title': 'Software Engineer', 'absolute_url': ROOT + 'apply/101'}]})}


def test_active_public_board_avoids_unrequested_forbidden_marketing_root(monkeypatch):
    calls = []
    install_http(monkeypatch, active_pages(), calls)
    result = resolve()
    assert result['url'] == 'https://boards.greenhouse.io/acme'
    assert result['original_careers_url'] == ROOT
    assert result['board']['verified_employer'] == 'Acme'
    assert result['board']['active'] is True and result['blocked'] is False
    assert result['enumeration_complete'] is False
    assert [url for url, _ in calls] == [GH + 'acme', GH + 'acme/jobs']
    assert result['resolution_chain'][0] == {'kind': 'search', 'url': ROOT}
    assert [entry['url'] for entry in result['resolution_chain'][1:]] == [url for url, _ in calls]
    assert C.cached('Acme') == result
    assert all(options['follow_redirects'] is False and 0 < options['timeout'] <= 20 for _, options in calls)


def test_search_grounded_public_board_precedes_speculative_tokens_and_root(monkeypatch):
    calls = []
    install_http(monkeypatch, active_pages('recruitingteam', 'Acme Corporation'), calls)
    result = resolve([{'href': ROOT}, {'href': 'https://job-boards.greenhouse.io/recruitingteam/jobs/101',
                                      'title': 'Careers at Acme Corporation'}])
    assert result['board']['token'] == 'recruitingteam'
    assert [url for url, _ in calls] == [GH + 'recruitingteam', GH + 'recruitingteam/jobs']


@pytest.mark.parametrize('status', [401, 403, 429, 503])
def test_actual_provider_refusal_or_failure_stops_every_later_probe_and_root(monkeypatch, status):
    calls = []
    install_http(monkeypatch, {GH + 'acme': Response(GH + 'acme', status=status)}, calls)
    result = resolve()
    assert result['blocked'] and result['board'] is None
    assert result['resolution_status'] == ('refused' if status in (401, 403, 429) else 'indeterminate')
    assert len(calls) == 1 and C.cached('Acme') is None


@pytest.mark.parametrize('value', [TimeoutError('private error content'), {}, {'name': ''}, []])
def test_indeterminate_metadata_is_not_absence_or_cacheable(monkeypatch, value):
    calls = []
    response = value if isinstance(value, BaseException) else Response(GH + 'acme', value)
    install_http(monkeypatch, {GH + 'acme': response}, calls)
    result = resolve()
    assert result['blocked'] and result['resolution_status'] == 'indeterminate'
    assert len(calls) == 1 and C.cached('Acme') is None
    assert 'private error' not in json.dumps(result)


@pytest.mark.parametrize('other', ['Acme Dental', 'Acme Labs', 'Ac', 'Acme Systems'])
def test_greenhouse_substring_names_do_not_establish_employer_identity(other):
    calls = []
    def get(url):
        calls.append(url)
        return Response(url, {'name': other}) if url == GH + 'acme' else Response(url, status=404)
    assert C.guess_greenhouse('Acme', get=get) is None
    assert not any(url.endswith('/jobs') for url in calls)


def test_explicit_unambiguous_alias_allows_exact_provider_name(world):
    (world / 'data/company_aliases.yaml').write_text('Acme:\n  aliases: [Acme Systems]\n')
    assert C.guess_greenhouse('Acme Systems', get=lambda url: Response(url, {'name': 'Acme'}))['verified_employer'] == 'Acme'


def test_ambiguous_alias_does_not_borrow_identity_from_either_group(world):
    (world / 'data/company_aliases.yaml').write_text('Acme:\n  aliases: [Shared Name]\nOther:\n  aliases: [Shared Name]\n')
    assert C.guess_greenhouse('Shared Name', get=lambda url: Response(url, {'name': 'Acme'})) is None


@pytest.mark.parametrize('destination', ['https://unrelated.test/v1/boards/acme',
    'http://boards-api.greenhouse.io/v1/boards/acme',
    'https://boards-api.greenhouse.io/v1/boards/other',
    'https://user@boards-api.greenhouse.io/v1/boards/acme',
    'https://boards-api.greenhouse.io:444/v1/boards/acme',
    'https://boards-api.greenhouse.io/v1/boards/acme?other=1'])
def test_redirected_provider_metadata_stops_without_being_trusted(destination):
    issues = []
    calls = []
    def get(url):
        calls.append(url)
        return Response(destination, {'name': 'Acme'})
    assert C.guess_greenhouse('Acme', get=get, issues=issues) is None
    assert len(calls) == 1 and 'redirected' in issues[0]


def test_search_provider_and_guessed_tokens_share_one_visit_set(monkeypatch):
    calls = []
    install_http(monkeypatch, {}, calls)
    root_calls = []
    monkeypatch.setattr(C, '_get', lambda url: root_calls.append(url) or (url, '<h1>Careers</h1>', 200, False))
    result = resolve([{'href': ROOT}, {'href': 'https://boards.greenhouse.io/acme/jobs/1'}])
    urls = [url for url, _ in calls]
    assert urls.count(GH + 'acme') == 1 and len(urls) == len(set(urls))
    assert root_calls == [ROOT] and not result['blocked'] and result['board'] is None


def test_absent_public_boards_fall_back_to_original_official_links(monkeypatch):
    calls = []
    install_http(monkeypatch, {}, calls)
    roots = []
    monkeypatch.setattr(C, '_get', lambda url: roots.append(url) or (
        url, '<iframe src="https://jobs.ashbyhq.com/acme"></iframe>', 200, False))
    result = resolve()
    assert result['board']['family'] == 'ashby' and roots == [ROOT]
    assert result['how'] == 'search'


def test_trusted_nonpublic_provider_search_link_preserves_direct_flow(monkeypatch):
    install_http(monkeypatch, {}, [])
    url = 'https://jobs.ashbyhq.com/acme/job-123'
    calls = []
    monkeypatch.setattr(C, '_get', lambda value: calls.append(value) or (value, '<h1>Jobs</h1>', 200, False))
    result = resolve([{'href': ROOT}, {'href': url}])
    assert calls == [] and result['board']['family'] == 'ashby'
    assert result['enumeration_complete'] is False


def test_search_linked_workday_namespace_is_handed_to_the_catalog_adapter_without_html(monkeypatch):
    install_http(monkeypatch, {}, [])
    url = 'https://acme.wd1.myworkdayjobs.com/en-US/External'
    result = resolve([{'href': ROOT}, {'href': url}])
    assert result['board']['family'] == 'workday' and result['board']['token'] == 'acme/wd1/External'
    assert result['how'] == 'search-linked ATS (matched namespace)' and not result['blocked']
    assert result['enumeration_complete'] is False
    assert result['resolution_status'] == 'search_locator_unverified'
    assert C.cached('Acme') is None


@pytest.mark.parametrize('url', ['https://ev.careers/company/zoox',
                               'https://career.now/companies/zoox',
                               'https://news.example/zoox/careers'])
def test_company_path_on_an_unrelated_domain_does_not_establish_ownership(url):
    assert C.pick_from_search([{'href': url}], 'Zoox') is None


def test_domain_brand_must_not_be_an_arbitrary_component():
    assert not C._owned_model_destination('https://storage.com/careers', 'Pure Storage')
    assert C._owned_model_destination('https://careers.veeva.com/', 'Veeva Systems')


def test_request_budget_is_shared_and_stops_before_request_eleven(monkeypatch):
    calls = []
    candidates = [{'family': 'greenhouse', 'token': 'candidate' + str(i)} for i in range(20)]
    details, issues = {}, []
    result = C.guess_active_board('Acme', candidates=candidates,
        get=lambda url: calls.append(url) or Response(url, status=404), diagnostics=details, issues=issues)
    assert result is None and len(calls) == 10
    assert details['status'] == 'indeterminate' and 'budget' in issues[0]


def test_elapsed_budget_uses_remaining_timeout_and_discards_late_response(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(C.time, 'monotonic', lambda: clock[0])
    calls = []
    def get(url, **kwargs):
        calls.append((url, kwargs['timeout']))
        clock[0] += 11
        return Response(url, status=404)
    monkeypatch.setattr(C.httpx, 'get', get)
    details, issues = {}, []
    assert C.guess_active_board('Acme', diagnostics=details, issues=issues) is None
    assert calls == [(GH + 'acme', 20), (GH + 'acmeusa', 9)]
    assert details['status'] == 'indeterminate' and 'budget' in issues[0]


def test_failed_verified_feed_keeps_provisional_identity_and_stops(monkeypatch):
    calls = []
    pages = active_pages()
    pages[GH + 'acme/jobs'] = Response(GH + 'acme/jobs', status=429)
    install_http(monkeypatch, pages, calls)
    result = resolve()
    assert result['blocked'] and result['board']['active'] is None
    assert result['resolution_status'] == 'refused' and len(calls) == 2
    assert not C._cache_path('Acme').exists()


def test_empty_feed_does_not_hide_a_verified_active_search_lever_board(monkeypatch):
    feed = 'https://api.lever.co/v0/postings/acme?mode=json'
    hosted = 'https://jobs.lever.co/acme'
    calls = []
    pages = active_pages()
    pages[GH + 'acme/jobs'] = Response(GH + 'acme/jobs', {'jobs': []})
    pages[feed] = Response(feed, [{'id': 'one', 'text': 'Software Engineer', 'hostedUrl': hosted + '/one'}])
    pages[hosted] = Response(hosted, text='<title>Acme Corporation</title>')
    install_http(monkeypatch, pages, calls)
    result = resolve([{'href': ROOT}, {'href': 'https://boards.greenhouse.io/acme'}, {'href': hosted}])
    assert result['board']['family'] == 'lever' and result['board']['active'] is True
    assert [url for url, _ in calls] == [GH + 'acme', GH + 'acme/jobs', feed, hosted]


def test_literal_domain_company_reaches_its_official_ashby_links(monkeypatch):
    root = 'https://www.coram.ai/careers'
    assert C.pick_from_search([{'href': root}], 'Coram.ai')['url'] == root
    assert not C._owned_model_destination('https://coramai.com/careers', 'Coram.ai')
    assert not C._owned_model_destination('https://other.test/coram.ai/careers', 'Coram.ai')
    calls = []
    install_http(monkeypatch, {}, calls)
    roots = []
    monkeypatch.setattr(C, '_get', lambda value: roots.append(value) or (
        value, '<a href="https://jobs.ashbyhq.com/coram">Open roles</a>', 200, False))
    result = resolve([{'href': root}], company='Coram.ai')
    assert roots == [root] and result['board']['family'] == 'ashby' and not result['blocked']


def test_full_hyphenated_brand_domain_is_an_exact_spelling():
    assert C._owned_model_destination('https://careers.a-lign.com/', 'A-LIGN')
    assert not C._owned_model_destination('https://careers.lign.com/', 'A-LIGN')


@pytest.mark.parametrize('company,url', [('Dropbox', 'https://www.dropbox.com/careers'),
                                        ('Zoox', 'https://careers.zoox.com/')])
def test_x_com_aggregator_rule_does_not_reject_official_brand_endings(company, url):
    assert C.pick_from_search([{'href': url}], company)['url'] == url
    assert C._owned_model_destination(url, company)


@pytest.mark.parametrize('host', ['x.com', 'www.x.com', 'careers.x.com', 'www.wikipedia.org'])
def test_actual_aggregator_domains_and_their_subdomains_stay_excluded(host):
    assert C.AGGREGATORS.search(host)
    assert not C._owned_model_destination('https://' + host + '/careers', 'X')


def test_inferred_website_cannot_reintroduce_an_unrelated_company_word(monkeypatch):
    install_http(monkeypatch, {}, [])
    monkeypatch.setattr('jobagent.tools.research.find_website', lambda *_: 'https://storage.com/')
    result = resolve([{'href': 'https://news.test/purestorage/careers'}], company='Pure Storage')
    assert result['url'] == '' and result['board'] is None


@pytest.mark.parametrize('title', ['', 'Jobs at Other', 'Acme Dental Careers', 'AcmeJobs'])
def test_unrelated_search_board_refusal_cannot_poison_the_employer(monkeypatch, title):
    calls = []
    pages = active_pages()
    pages[GH + 'unrelated'] = Response(GH + 'unrelated', status=403)
    install_http(monkeypatch, pages, calls)
    result = resolve([{'href': 'https://boards.greenhouse.io/unrelated', 'title': title}, {'href': ROOT}])
    assert not result['blocked'] and result['board']['token'] == 'acme'
    assert not any('unrelated' in url for url, _ in calls)


@pytest.mark.parametrize('job', [
    {'id': 101},
    {'id': 101, 'title': '', 'absolute_url': ROOT + 'apply/101'},
    {'id': 101, 'title': 'Engineer', 'absolute_url': 'javascript:alert(1)'},
    {'id': 101, 'title': 'Engineer', 'absolute_url': 'https://user:password@acme.test/jobs/101'},
    {'id': 101, 'title': 'Engineer', 'absolute_url': 'https://acme.test:bad/jobs/101'},
])
def test_incomplete_posting_cannot_establish_activity_or_be_cached(monkeypatch, job):
    pages = active_pages()
    pages[GH + 'acme/jobs'] = Response(GH + 'acme/jobs', {'jobs': [job]})
    calls = []
    install_http(monkeypatch, pages, calls)
    result = resolve()
    assert result['blocked'] and result['board']['active'] is None
    assert result['resolution_status'] == 'indeterminate' and len(calls) == 2
    assert C.cached('Acme') is None


def test_company_hosted_valid_posting_port_remains_supported(monkeypatch):
    pages = active_pages()
    pages[GH + 'acme/jobs'].data['jobs'][0]['absolute_url'] = 'https://careers.acme.test:8443/jobs/101'
    install_http(monkeypatch, pages, [])
    assert resolve()['board']['active'] is True


@pytest.mark.parametrize('change', [{'text': ''}, {'hostedUrl': 'https://jobs.lever.co:444/acme/one'}])
def test_lever_posting_requires_title_and_default_https_scope(change):
    calls = []
    def get(url):
        calls.append(url)
        if 'api.lever.co' in url:
            return Response(url, [{'id': 'one', 'text': 'Engineer',
                'hostedUrl': 'https://jobs.lever.co/acme/one', **change}])
        return Response(url, text='<title>Acme</title>')
    assert C.guess_lever('Acme', get=get) is None
    assert not any(url == 'https://jobs.lever.co/acme' for url in calls)


def test_legacy_aggregator_probe_cache_requires_reverification():
    path = C._cache_path('Acme')
    path.parent.mkdir(parents=True)
    data = {'company': 'Acme', 'url': 'https://career.now/companies/acme',
        'original_careers_url': 'https://career.now/companies/acme',
        'board': {'family': 'greenhouse', 'token': 'acme', 'active': True},
        'resolver_version': 4, 'resolved_at': datetime.now(UTC).isoformat()}
    path.write_text(json.dumps(data))
    assert C.cached('Acme') is None
    data['url'] = data['original_careers_url'] = ROOT
    path.write_text(json.dumps(data))
    assert C.cached('Acme') == data


def test_current_cache_respects_removed_verified_alias(world):
    aliases = world / 'data/company_aliases.yaml'
    aliases.write_text('Acme:\n  aliases: [Shared Name]\n')
    path = C._cache_path('Shared Name')
    path.parent.mkdir(parents=True)
    data = {'company': 'Shared Name', 'url': 'https://boards.greenhouse.io/acme',
        'board': {'family': 'greenhouse', 'token': 'acme', 'active': True, 'verified_employer': 'Acme'},
        'resolver_version': 5, 'resolved_at': datetime.now(UTC).isoformat()}
    path.write_text(json.dumps(data))
    assert C.cached('Shared Name') == data
    aliases.unlink()
    assert C.cached('Shared Name') is None


def test_verified_active_public_board_wins_over_competing_search_namespace(monkeypatch):
    calls = []
    install_http(monkeypatch, active_pages(), calls)
    result = resolve([{'href': ROOT}, {'href': 'https://jobs.ashbyhq.com/acme'}])
    assert result['board']['family'] == 'greenhouse' and result['board']['active'] is True
    assert [url for url, _ in calls] == [GH + 'acme', GH + 'acme/jobs']
    assert C.cached('Acme')['board']['family'] == 'greenhouse'


@pytest.mark.parametrize('status', [403, 429, 503])
def test_competing_namespace_does_not_enable_fallback_after_provider_refusal(monkeypatch, status):
    calls = []
    install_http(monkeypatch, {GH + 'acme': Response(GH + 'acme', status=status)}, calls)
    result = resolve([{'href': ROOT}, {'href': 'https://jobs.ashbyhq.com/acme'}])
    assert result['blocked'] and result['board'] is None and len(calls) == 1
    assert C.cached('Acme') is None


def test_namespace_fallback_is_uncached_after_one_definitively_absent_probe_chain(monkeypatch):
    calls = []
    install_http(monkeypatch, {}, calls)
    result = resolve([{'href': ROOT}, {'href': 'https://jobs.ashbyhq.com/acme'}])
    assert result['board']['family'] == 'ashby' and not result['blocked']
    assert result['resolution_status'] == 'search_locator_unverified'
    assert C.cached('Acme') is None
    urls = [url for url, _ in calls]
    assert urls and len(urls) == len(set(urls))
    assert all(entry['kind'] == 'public_provider' for entry in result['resolution_chain'][:-1])
    assert result['resolution_chain'][-1]['kind'] == 'search_provider'


def test_old_namespace_only_cache_requires_resolution_again():
    path = C._cache_path('Acme')
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({'company': 'Acme', 'url': 'https://jobs.ashbyhq.com/acme',
        'how': 'search-linked ATS (matched namespace)', 'board': {'family': 'ashby', 'token': 'acme'},
        'resolver_version': 5, 'resolved_at': datetime.now(UTC).isoformat(),
        'resolution_chain': [{'kind': 'search_provider', 'url': 'https://jobs.ashbyhq.com/acme'}]}))
    assert C.cached('Acme') is None


def test_owned_legacy_board_cache_is_preserved_instead_of_blanket_invalidating_ashby():
    path = C._cache_path('Acme')
    path.parent.mkdir(parents=True)
    data = {'company': 'Acme', 'url': ROOT, 'how': 'search',
        'board': {'family': 'ashby', 'token': 'acme'}, 'resolver_version': 3,
        'resolved_at': datetime.now(UTC).isoformat(),
        'resolution_chain': [{'kind': 'careers', 'url': ROOT, 'status': 200}]}
    path.write_text(json.dumps(data))
    assert C.cached('Acme') == data
