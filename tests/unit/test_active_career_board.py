"""An empty guessed board cannot hide a verified active public board."""
import json
from datetime import UTC,datetime
from types import SimpleNamespace
import pytest
from jobagent.config import get_settings
from jobagent.tools import careers as C

class Response:
    def __init__(self, url, data=None, text='', status=200):
        self.url,self.data,self.text,self.status_code=url,data,text,status
    def json(self):return self.data

@pytest.fixture(autouse=True)
def isolated(tmp_path,monkeypatch):
    monkeypatch.setenv('STATE_DIR',str(tmp_path));get_settings.cache_clear()
    monkeypatch.setattr(C,'_browser_html',lambda _: '')
    monkeypatch.setattr(C.httpx,'get',lambda *a,**k:pytest.fail('External lookup must be stubbed'))
    yield
    get_settings.cache_clear()


def lever_get(url):
    if url=='https://api.lever.co/v0/postings/acme?mode=json':
        return Response(url,[{'id':'job-1234','text':'Software Engineer','hostedUrl':'https://jobs.lever.co/acme/job-1234'}])
    if url=='https://jobs.lever.co/acme':return Response(url,text='<title>Acme Corporation</title>')
    return Response(url,status=404)


def test_empty_guessed_greenhouse_uses_active_lever_with_matching_board_title(monkeypatch):
    home='https://www.acme.test/careers'
    monkeypatch.setattr(C,'_get',lambda u:(u,'<h1>Careers</h1>',200,False))
    def get(url,**kwargs):
        if url=='https://boards-api.greenhouse.io/v1/boards/acme':return Response(url,{'name':'Acme'})
        if url=='https://boards-api.greenhouse.io/v1/boards/acme/jobs':return Response(url,{'jobs':[]})
        return lever_get(url)
    monkeypatch.setattr(C.httpx,'get',get)
    got=C.resolve('Acme',search=lambda *a:[{'href':home}],pick_llm=None,log=lambda _:None)
    assert got['board']['family']=='lever'
    assert got['board']['token']=='acme'
    assert C.cached('Acme')['board']['family']=='lever'


def test_a_lever_board_requires_both_an_active_feed_and_its_own_matching_name():
    assert C.guess_lever('Acme',get=lever_get)['family']=='lever'
    def other(url):
        r=lever_get(url)
        if url=='https://jobs.lever.co/acme':r.text='<title>Acme Dental</title>'
        return r
    assert C.guess_lever('Acme Airlines',get=other) is None
    assert C.guess_lever('Acme',get=other) is None


@pytest.mark.parametrize('bad',['empty','wrong_org','failed_feed','redirected_board','failed_board'])
def test_a_candidate_does_not_qualify_on_partial_or_unrelated_evidence(bad):
    def get(url):
        r=lever_get(url)
        if 'api.lever.co/' in url:
            if bad=='empty':r.data=[]
            if bad=='wrong_org' and r.data:r.data[0]['hostedUrl']='https://jobs.lever.co/other/job-1234'
            if bad=='failed_feed':r.status_code=403
        elif url=='https://jobs.lever.co/acme':
            if bad=='redirected_board':r.url='https://other.test/login'
            if bad=='failed_board':r.status_code=403
        return r
    assert C.guess_lever('Acme',get=get) is None


@pytest.mark.parametrize('version,board,expected',[
    (2,{'family':'greenhouse','token':'acme'},False),
    (2,None,False),
    (1,{'family':'lever','token':'acme'},True),
    (3,{'family':'greenhouse','token':'acme','active':True},True),
    (3,{'family':'greenhouse','token':'acme','active':False},False),
])
def test_legacy_possible_guesses_refresh_but_known_boards_remain_cached(version,board,expected):
    path=C._cache_path('Acme');path.parent.mkdir(parents=True)
    path.write_text(json.dumps({'company':'Acme','url':'https://acme.test/careers','board':board,'resolver_version':version,'resolved_at':datetime.now(UTC).isoformat()}))
    assert (C.cached('Acme') is not None)==expected


@pytest.mark.parametrize('failure', [429, 503, 'timeout', 'malformed'])
def test_indeterminate_lever_probe_stops_and_is_not_cached(monkeypatch, failure):
    monkeypatch.setattr(C, '_get', lambda u: (u, '<h1>Careers</h1>', 200, False))
    calls = []
    logs = []
    def get(url, **kwargs):
        calls.append(url)
        if 'boards-api.greenhouse.io' in url:
            return Response(url, status=404)
        if failure == 'timeout':
            raise TimeoutError('private URL should not be logged')
        return Response(url, data={} if failure == 'malformed' else None,
                        status=failure if isinstance(failure, int) else 200)
    monkeypatch.setattr(C.httpx, 'get', get)
    got = C.resolve('Acme Corporation', search=lambda *a: [{'href': 'https://acme.test/careers'}],
                    pick_llm=None, log=logs.append)
    assert got['board'] is None
    assert len([url for url in calls if 'api.lever.co' in url]) == 1
    assert not C._cache_path('Acme Corporation').exists()
    assert any('will not be cached' in line for line in logs)
    assert not any('private URL' in line for line in logs)


@pytest.mark.parametrize('company', ['中文公司', 'Café', '!!!'])
def test_non_ascii_or_empty_company_identity_is_not_guessed(company):
    calls = []
    assert C.guess_lever(company, get=lambda url: calls.append(url)) is None
    assert calls == []


@pytest.mark.parametrize('jobs, status, expected', [([], 200, False), ([{'id': 1, 'title': 'Engineer', 'absolute_url': 'https://acme.test/jobs/1'}], 200, True),
                                                   ([{'id': 1}], 200, None),
                                                   ([], 503, None), (None, 200, None)])
def test_greenhouse_activity_controls_fallback_and_cache(monkeypatch, jobs, status, expected):
    calls = []
    roots = []
    monkeypatch.setattr(C, '_get', lambda u: roots.append(u) or (u, '<h1>Careers</h1>', 200, False))
    def get(url, **kwargs):
        calls.append(url)
        if url == 'https://boards-api.greenhouse.io/v1/boards/acme':
            return Response(url, {'name': 'Acme'})
        if url == 'https://boards-api.greenhouse.io/v1/boards/acme/jobs':
            return Response(url, {'jobs': jobs}, status=status)
        return Response(url, status=404)
    monkeypatch.setattr(C.httpx, 'get', get)
    got=C.resolve('Acme', search=lambda *a: [{'href': 'https://acme.test/careers'}],
                    pick_llm=None, log=lambda _: None)
    assert got['board']['active'] is expected
    assert any('api.lever.co' in url for url in calls) is (expected is False)
    assert bool(roots) is (expected is False)
    assert C._cache_path('Acme').exists() is (expected is True)
