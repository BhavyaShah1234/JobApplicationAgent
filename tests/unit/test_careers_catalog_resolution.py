"""Bounded official careers/catalog traversal with fake HTTP and rendering only."""

import json
from datetime import UTC,datetime

import pytest

from jobagent.config import get_settings
from jobagent.tools import careers as C

ROOT='https://careers.example.test/'
CATALOG=ROOT+'job-search-results/'
DETAIL=ROOT+'job/9ac55b31-df46-4acb-b305-2c0b7ed56027/account-director/'
ROOT_HTML='<a href="/job-search-results/">Search Jobs</a>'
# Minimal structural reproduction: title is a DIV; the anchor contains location.
CARDS='''<div class="row job"><div class="link">Account Director</div><div class="team">Services</div>
<div class="region">United States</div><div class="location"><a href="/job/9ac55b31-df46-4acb-b305-2c0b7ed56027/account-director/">Lyndhurst, NJ</a></div></div>'''
DETAIL_HTML='<h1>Account Director</h1><a href="https://jobs.lever.co/example/9ac55b31-df46-4acb-b305-2c0b7ed56027/apply">Apply Now</a>'


def fake_get(pages,calls):
    def get(url):
        calls.append(url)
        assert url in pages,f'unexpected fetch: {url}'
        value=pages[url]
        return value if isinstance(value,tuple) else (url,value,200,False)
    return get


def no_render(_):
    pytest.fail('static cards must not start a browser')


def test_official_search_to_location_link_card_to_grounded_apply_board():
    calls=[]
    result=C.follow_official_catalog(ROOT_HTML,ROOT,get=fake_get({CATALOG:CARDS,DETAIL:DETAIL_HTML},calls),render=no_render)
    assert calls==[CATALOG,DETAIL]
    assert result['board']=={'family':'lever','token':'example','url':'https://jobs.lever.co/example'}
    assert result['url']==CATALOG and not result['enumeration_complete']
    assert [r['kind'] for r in result['resolution_chain']]==['careers','catalog','job_detail']


def test_first_working_catalog_avoids_unnecessary_second_catalog_request():
    calls=[]
    html=ROOT_HTML+'<a href="/other-openings">View Open Positions</a>'
    result=C.follow_official_catalog(html,ROOT,get=fake_get({CATALOG:CARDS,DETAIL:DETAIL_HTML},calls),render=no_render)
    assert result['board'] and calls==[CATALOG,DETAIL]


def test_render_catalog_once_only_when_static_has_no_cards():
    calls=[];renders=[]
    def render(url):renders.append(url);return CARDS
    result=C.follow_official_catalog(ROOT_HTML,ROOT,get=fake_get({CATALOG:'<div id="jobs"></div>',DETAIL:DETAIL_HTML},calls),render=render)
    assert result['board'] and renders==[CATALOG] and calls==[CATALOG,DETAIL]


def test_catalog_passed_directly_can_render_without_refetching_it():
    calls=[];renders=[]
    result=C.follow_official_catalog('<div id="jobs"></div>',CATALOG,get=fake_get({DETAIL:DETAIL_HTML},calls),render=lambda u:renders.append(u) or CARDS)
    assert result['board'] and calls==[DETAIL] and renders==[CATALOG]


@pytest.mark.parametrize('refusal',[401,403,429])
def test_refused_catalog_stops_before_render_detail_or_alternate(refusal):
    calls=[]
    html=ROOT_HTML+'<a href="/alternate">View Jobs</a>'
    result=C.follow_official_catalog(html,ROOT,get=fake_get({CATALOG:(CATALOG,'Access denied',refusal,True)},calls),render=no_render)
    assert result['blocked'] and calls==[CATALOG] and result['board'] is None


def test_refused_detail_stops_before_another_detail_or_catalog():
    calls=[]
    cards=CARDS+CARDS.replace('9ac55b31-df46-4acb-b305-2c0b7ed56027','another-job')
    html=ROOT_HTML+'<a href="/alternate">View Jobs</a>'
    result=C.follow_official_catalog(html,ROOT,get=fake_get({CATALOG:cards,DETAIL:(DETAIL,'Forbidden',403,True)},calls),render=no_render)
    assert result['blocked'] and calls==[CATALOG,DETAIL]


def test_probe_limits_are_two_catalogs_one_render_and_one_job_detail():
    calls=[];renders=[]
    second=ROOT+'openings';third=ROOT+'more-jobs'
    html=ROOT_HTML+'<a href="/openings">View Jobs</a><a href="/more-jobs">See Open Roles</a>'
    result=C.follow_official_catalog(html,ROOT,get=fake_get({CATALOG:CARDS,DETAIL:'<h1>Job</h1>',second:'<div>No known cards</div>'},calls),render=lambda u:renders.append(u) or '')
    assert not result['board'] and not result['enumeration_complete']
    assert calls==[CATALOG,DETAIL,second] and third not in calls and len(renders)<=1


def test_external_search_links_news_year_urls_and_noncard_job_links_are_not_followed():
    calls=[]
    html='''<a href="https://external.example/jobs/2025">Search Jobs</a>
<a href="https://news.example/ranking-2025">Best employers ranking 2025</a>
<a href="/news/ranking-2025">Company news</a><a href="/job/123/">A footer link</a>'''
    result=C.follow_official_catalog(html,ROOT,get=fake_get({},calls),render=no_render)
    assert calls==[] and result['board'] is None


def test_valid_numeric_job_identity_in_a_card_is_not_mistaken_for_news_year():
    calls=[];url=ROOT+'jobs/2025'
    html='<article class="job-card"><a href="/jobs/2025">Graduate Engineer 2025</a></article>'
    result=C.follow_official_catalog(html,ROOT,get=fake_get({url:DETAIL_HTML},calls),render=no_render)
    assert result['board'] and calls==[url]


def test_same_url_loops_do_not_repeat_requests():
    calls=[]
    html='<a href="/">Search Jobs</a>'
    result=C.follow_official_catalog(html,ROOT,get=fake_get({},calls),render=lambda _:html)
    assert calls==[] and result['board'] is None


def test_arbitrary_detail_script_does_not_establish_ats_identity():
    html='<script src="https://jobs.lever.co/unrelated/script.js"></script>'
    assert C._grounded_apply_board(html,DETAIL) is None
    assert C._grounded_apply_board('<a href="https://jobs.lever.co/unrelated">Privacy</a>',DETAIL) is None


def test_jobposting_applyaction_can_establish_board_without_generic_script_scan():
    data={'@type':'JobPosting','title':'Engineer','potentialAction':{'@type':'ApplyAction','target':{'@type':'EntryPoint','urlTemplate':'https://jobs.lever.co/example/position/apply'}}}
    html='<script type="application/ld+json">'+json.dumps(data)+'</script>'
    assert C._grounded_apply_board(html,DETAIL)['token']=='example'


@pytest.fixture
def resolver_world(tmp_path,monkeypatch):
    for name in ('state','data','outputs'):
        path=tmp_path/name;path.mkdir();monkeypatch.setenv(name.upper()+'_DIR',str(path))
    get_settings.cache_clear()
    monkeypatch.setattr(C,'guess_active_board',lambda *args,**kwargs:None)
    yield get_settings()
    get_settings.cache_clear()


def test_resolve_retains_root_and_chain_and_invalidates_old_no_board_cache(resolver_world,monkeypatch):
    path=C._cache_path('Example');path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({'company':'Example','url':ROOT,'board':None,'resolver_version':3,'resolved_at':datetime.now(UTC).isoformat()}))
    assert C.cached('Example') is None
    calls=[]
    monkeypatch.setattr(C,'_get',fake_get({ROOT:ROOT_HTML,CATALOG:CARDS,DETAIL:DETAIL_HTML},calls))
    monkeypatch.setattr(C,'_browser_html',no_render)
    result=C.resolve('Example',search=lambda *args:[{'href':ROOT,'title':'Example careers'}],pick_llm=None,log=lambda _:None)
    assert result['original_careers_url']==ROOT and result['url']==CATALOG
    assert result['board']['token']=='example' and result['resolver_version']==5
    assert calls==[ROOT,CATALOG,DETAIL]
    assert C.cached('Example')['resolution_chain']==result['resolution_chain']


def test_dom_only_or_empty_catalog_is_not_cached_as_definitive(resolver_world,monkeypatch):
    calls=[]
    monkeypatch.setattr(C,'_get',fake_get({ROOT:ROOT_HTML,CATALOG:CARDS,DETAIL:'<h1>Job without known board</h1>'},calls))
    monkeypatch.setattr(C,'_browser_html',no_render)
    result=C.resolve('Example',search=lambda *args:[{'href':ROOT,'title':'Example careers'}],pick_llm=None,log=lambda _:None)
    assert result['board'] is None and not result['enumeration_complete']
    assert not C._cache_path('Example').exists()


def test_refused_traversal_does_not_fall_back_to_board_guesses(resolver_world,monkeypatch):
    calls=[]
    events=[]
    pages=fake_get({ROOT:ROOT_HTML,CATALOG:(CATALOG,'Denied',403,True)},calls)
    def get(url):
        events.append(url)
        return pages(url)
    monkeypatch.setattr(C,'_get',get)
    monkeypatch.setattr(C,'guess_active_board',lambda *a,**k:events.append('public_probe') or None)
    result=C.resolve('Example',search=lambda *args:[{'href':ROOT,'title':'Example careers'}],pick_llm=None,log=lambda _:None)
    assert result['blocked'] and calls==[ROOT,CATALOG]
    assert events==['public_probe',ROOT,CATALOG]


def test_existing_trusted_board_resolution_is_retained(resolver_world,monkeypatch):
    url='https://jobs.lever.co/example'
    monkeypatch.setattr(C,'_get',fake_get({url:(url,'',403,True)},[]))
    result=C.resolve('Example',search=lambda *args:[{'href':url,'title':'Example careers'}],pick_llm=None,log=lambda _:None)
    assert result['board']['family']=='lever'
    assert result['resolution_chain'][0]['url']==url
    assert result['blocked'] and not C._cache_path('Example').exists()


def test_legacy_empty_root_response_keeps_its_browser_board_fallback(resolver_world,monkeypatch):
    renders=[]
    monkeypatch.setattr(C,'_get',fake_get({ROOT:''},[]))
    monkeypatch.setattr(C,'_browser_html',lambda url:renders.append(url) or '<a href="https://jobs.lever.co/example">Open roles</a>')
    result=C.resolve('Example',search=lambda *args:[{'href':ROOT,'title':'Example careers'}],pick_llm=None,log=lambda _:None)
    assert result['board']['token']=='example' and renders==[ROOT]


def test_root_and_catalog_share_one_browser_render_budget(resolver_world,monkeypatch):
    calls=[];renders=[]
    monkeypatch.setattr(C,'_get',fake_get({ROOT:'',CATALOG:'<div id="jobs"></div>'},calls))
    monkeypatch.setattr(C,'_browser_html',lambda url:renders.append(url) or ROOT_HTML)
    result=C.resolve('Example',search=lambda *args:[{'href':ROOT,'title':'Example careers'}],pick_llm=None,log=lambda _:None)
    assert result['board'] is None and not result['enumeration_complete']
    assert renders==[ROOT] and calls==[ROOT,CATALOG]


def test_valid_v3_known_greenhouse_cache_is_not_an_unknown_board_miss(resolver_world):
    path=C._cache_path('Example');path.parent.mkdir(exist_ok=True)
    data={'company':'Example','url':ROOT,'board':{'family':'greenhouse','token':'example','active':True},'resolver_version':3,'resolved_at':datetime.now(UTC).isoformat()}
    path.write_text(json.dumps(data))
    assert C.cached('Example')==data


def test_rendered_official_catalog_can_reveal_a_direct_public_board():
    calls=[];renders=[]
    result=C.follow_official_catalog(ROOT_HTML,ROOT,get=fake_get({CATALOG:'<div id="jobs"></div>'},calls),render=lambda url:renders.append(url) or '<a href="https://jobs.lever.co/example/job-id">Software Engineer</a>')
    assert calls==[CATALOG] and renders==[CATALOG]
    assert result['board']['token']=='example'


def test_model_cannot_establish_company_ownership_from_a_wiki_path():
    assert not C._owned_model_destination('https://grokipedia.com/page/Amazonjobs','Amazon')
    assert not C._owned_model_destination('https://jobs.lever.co/another/Amazon-cloud-engineer','Amazon')
    assert C._owned_model_destination('https://www.amazon.jobs/unusual-route','Amazon')
    assert C._owned_model_destination('https://jobs.lever.co/example/job-id','Example Inc.')


def test_rejected_model_destination_is_not_fetched_or_cached(resolver_world,monkeypatch):
    monkeypatch.setattr('jobagent.tools.research.find_website',lambda *_:None)
    monkeypatch.setattr(C,'_get',lambda *_:pytest.fail('unverified model destination must not be fetched'))
    hit={'href':'https://grokipedia.com/page/Amazonjobs','title':'Amazon jobs'}
    result=C.resolve('Amazon',search=lambda *_:[hit],pick_llm=lambda *_:hit,log=lambda _:None)
    assert result['blocked'] and 'ownership unverified' in result['how']
    assert not C._cache_path('Amazon').exists()
