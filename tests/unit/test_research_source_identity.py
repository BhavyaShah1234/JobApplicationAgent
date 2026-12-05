"""Source identity gates using real profile/cache code and offline source fixtures."""

from datetime import UTC, datetime
import hashlib
import json
from types import SimpleNamespace

import pytest

from jobagent.tools import research as R


@pytest.fixture(autouse=True)
def no_external_sources(monkeypatch):
    """An unintended source request must fail, not silently use host networking."""
    def forbidden(*args, **kwargs):
        pytest.fail('Unexpected external source request')
    monkeypatch.setattr(R.httpx, 'get', forbidden)
    monkeypatch.setattr(R, '_search', forbidden)
    monkeypatch.setattr(R, '_news', lambda *args, **kwargs: [])
    monkeypatch.setattr(R, '_wikipedia', lambda *args, **kwargs: None)


def profile(name='Acme', website='https://acme.example', sources=None, mission=None):
    """Create a structurally valid legacy primary-domain cache."""
    return R.CompanyProfile(name=name, website=website,
        what_they_do=[R.Claim(text='Builds software', sources=[1])],
        products=[R.Claim(text='Development tools', sources=[1])], mission=mission or [],
        sources=sources or {1: {'kind': 'official', 'url': website + '/about'}},
        researched_at=datetime.now(UTC).isoformat())


def store_profile(tmp_path, monkeypatch, value, *, markdown=None):
    """Use an actual disk pair without replacing its content-validation logic."""
    monkeypatch.setattr(R, 'get_settings', lambda: SimpleNamespace(state_dir=tmp_path))
    path=tmp_path/'companies'/(R.slug(value.name)+'.json');path.parent.mkdir(exist_ok=True)
    path.write_text(value.model_dump_json())
    path.with_suffix('.md').write_text(R.render_md(value) if markdown is None else markdown)
    return path


@pytest.mark.parametrize('company,url', [
    ('Acme', 'https://docs.acme.example/about'),
    ('100 Chip Corporation', 'https://www.chip.example/about'),
    ('2100 Compute USA', 'https://compute.example'),
    ('Multi Media', 'https://multimediallc.example'),
    ('Coram AI', 'https://coram.ai'),
])
def test_exact_brand_legal_labels_and_subdomains(company, url):
    """Exact decorations preserve valid legal employers without substring guessing."""
    assert R._primary_matches(company, url)


@pytest.mark.parametrize('company,url', [
    ('Arrive Logistics', 'https://arrive.com/en/about/about-us'),
    ('Arrive Logistics', 'https://arriveai.com/about'),
    ('Acme', 'https://notacme.example/about'),
    ('Acme', 'https://directory.example/companies/acme'),
    ('AI', 'https://unrelated.ai/about'),
    ('Acme', 'https://acme.example.evil.test/about'),
    ('Acme', 'https://user:password@acme.example/about'),
])
def test_fragments_paths_suffixes_and_credentials_do_not_prove_primary(company, url):
    """A shared name fragment or suffix is not the employer's web identity."""
    assert not R._primary_matches(company, url)


def test_find_website_skips_shorter_brand_hits_before_exact_company(monkeypatch):
    """The actual Arrive collision must not become the initial website either."""
    monkeypatch.setattr(R, '_search', lambda *args, **kwargs: [
        {'href':'https://arrive.com/about'}, {'href':'https://arriveai.com/about'},
        {'href':'https://www.arrivelogistics.com/about'}])
    assert R.find_website('Arrive Logistics') == 'https://www.arrivelogistics.com'


def test_explicit_same_company_alias_preserves_parent_brand_domain(monkeypatch):
    """Only the existing verified alias relationship permits a different label."""
    from jobagent.tools import referrals
    monkeypatch.setattr(referrals,'company_keys',lambda value: {'oldbrand','newbrand'} if value in {'Old Brand','New Brand'} else {value.lower().replace(' ','')})
    assert R._primary_matches('Old Brand','https://newbrand.example')
    assert not R._primary_matches('Other Brand','https://newbrand.example')


def test_about_search_rejects_arrive_and_arriveai_without_first_party_evidence(monkeypatch):
    """Even readable about pages cannot self-declare another domain official."""
    monkeypatch.setattr(R, '_search', lambda *args, **kwargs: [
        {'href':'https://arrive.com/en/about/about-us','title':'Arrive about us'},
        {'href':'https://arriveai.com/about','title':'Arrive AI about'},
        {'href':'https://news.arrivelogistics.com/about','title':'About us'}])
    assert R.about_pages('Arrive Logistics','https://www.arrivelogistics.com') == ['https://news.arrivelogistics.com/about']


def test_grounded_same_as_alternate_is_usable_and_cache_proof_bound(monkeypatch):
    """A legitimate alternate needs exact first-party organization evidence."""
    html='<a href="/about">About</a><script type="application/ld+json">'+json.dumps({
        '@type':'Organization','name':'Acme','url':'https://www.acme.example',
        'sameAs':['https://aboutacme.example/about']})+'</script>'
    monkeypatch.setattr(R.httpx,'get',lambda *a,**k:SimpleNamespace(status_code=200,url='https://www.acme.example',text=html))
    linked=R._links('https://www.acme.example');verified=R._alternates(linked,'Acme','https://www.acme.example')
    monkeypatch.setattr(R,'_search',lambda *a,**k:[{'href':'https://aboutacme.example/about','title':'About Acme'}])
    assert R.about_pages('Acme','https://www.acme.example',verified_domains=verified)==['https://aboutacme.example/about']
    identity=R._official_identity('Acme','https://www.acme.example','https://aboutacme.example/about',verified)
    value=profile(website='https://www.acme.example',sources={
        1:{'kind':'official','url':'https://www.acme.example'},
        2:{'kind':'official','url':'https://aboutacme.example/about','identity':identity}},
        mission=[R.Claim(text='Make tools useful',sources=[2])])
    assert R.usable_profile(value,'Acme')
    value.sources[2]['identity']['proof']['organization_url']='https://another.example'
    assert not R.usable_profile(value,'Acme')


def test_wrong_named_organization_or_redirect_cannot_prove_alternate(monkeypatch):
    """Only the correct employer on the original primary can bind sameAs."""
    html='<script type="application/ld+json">'+json.dumps({'@type':'Organization',
        'name':'Different Company','url':'https://acme.example','sameAs':['https://aboutacme.example']})+'</script>'
    monkeypatch.setattr(R.httpx,'get',lambda *a,**k:SimpleNamespace(status_code=200,url='https://acme.example',text=html))
    assert R._alternates(R._links('https://acme.example'),'Acme','https://acme.example') == {}
    monkeypatch.setattr(R.httpx,'get',lambda *a,**k:SimpleNamespace(status_code=200,url='https://unrelated.example',text=html))
    assert R._links('https://acme.example') == []


def test_final_official_redirect_to_unowned_domain_is_dropped(monkeypatch):
    """A same-domain requested path does not authorize its final destination."""
    monkeypatch.setattr(R,'find_website',lambda *a:'https://acme.example')
    monkeypatch.setattr(R,'_links',lambda *a:['https://acme.example/about'])
    monkeypatch.setattr(R,'about_pages',lambda *a:[])
    calls=[]
    def fetch(url):
        calls.append(url)
        return (url,'Acme makes tools.') if url.endswith('.example') else ('https://wrong.example/about','Wrong company mission')
    monkeypatch.setattr(R,'_fetch',fetch)
    _,sources=R.gather_sources('Acme')
    assert [s['url'] for s in sources]==['https://acme.example']
    assert calls==['https://acme.example','https://acme.example/about']


def test_mixed_legacy_cache_rechecks_every_cited_source():
    """One good official source cannot launder an unrelated mission citation."""
    value=profile('Arrive Logistics','https://arrivelogistics.com',sources={
        1:{'kind':'official','url':'https://arrivelogistics.com/about'},
        2:{'kind':'official','url':'https://arrive.com/en/about/about-us'}},
        mission=[R.Claim(text='Make cities livable',sources=[2])])
    assert not R.usable_profile(value)
    value.sources[2]['url']='https://arriveai.com/about'
    assert not R.usable_profile(value)
    del value.sources[2];value.mission=[]
    assert R.usable_profile(value)
    assert not R.usable_profile(value,'Different Company')


def test_named_news_and_wikipedia_survive_without_whitelisting_their_domains(monkeypatch):
    """Third-party text is allowed when it explicitly names the exact employer."""
    monkeypatch.setattr(R,'find_website',lambda *a:'https://acme.example')
    monkeypatch.setattr(R,'_fetch',lambda url:(url,'Acme makes tools.'))
    monkeypatch.setattr(R,'_links',lambda *a:[]);monkeypatch.setattr(R,'about_pages',lambda *a:[])
    monkeypatch.setattr(R,'_wikipedia',lambda *a:('https://en.wikipedia.org/wiki/Acme','Acme builds software.'))
    monkeypatch.setattr(R,'_news',lambda *a:[{'url':'https://publisher.example/article','title':'Acme opens a facility','body':'Acme grows.'},
        {'url':'https://publisher.example/other','title':'NotAcme wins','body':'Other employer'}])
    website,sources=R.gather_sources('Acme')
    assert [s['kind'] for s in sources]==['official','wikipedia','news']
    value=profile(website=website,sources={i:{k:v for k,v in source.items() if k!='text'} for i,source in enumerate(sources,1)},
        mission=[R.Claim(text='Reported expansion',sources=[2,3])])
    assert R.usable_profile(value)
    value.sources[3]['url']='https://publisher.example/different'
    assert not R.usable_profile(value)


def test_legacy_thirdparty_without_identity_requires_refresh():
    """Do not silently bless old cache evidence that cannot identify its subject."""
    value=profile(sources={1:{'kind':'official','url':'https://acme.example'},
        2:{'kind':'news','url':'https://publisher.example/article'}},mission=[R.Claim(text='Expansion',sources=[2])])
    assert not R.usable_profile(value)


@pytest.mark.parametrize('uncited', ['what_they_do','products','values','facts','mission', 'headquarters', 'site', 'news'])
def test_every_rendered_claim_and_place_needs_its_own_citations(uncited):
    """A good about claim must not launder an uncited legacy field or geocode."""
    value=profile()
    if uncited in {'what_they_do','products','values','facts','mission'}:setattr(value,uncited,[R.Claim(text='Uncited statement',sources=[])])
    elif uncited=='headquarters':value.headquarters=R.Place(city='Somewhere',sources=[])
    elif uncited=='site':value.sites=[R.Place(city='Somewhere',sources=[])]
    else:value.recent_news=[R.NewsItem(title='Expansion',summary='Uncited news',sources=[])]
    assert not R.usable_profile(value)


def test_unknown_citation_is_not_laundered_by_an_existing_official_source():
    """Every cited identifier, not just one official source, must resolve."""
    value=profile(mission=[R.Claim(text='Unknown provenance',sources=[1,99])])
    assert not R.usable_profile(value)


def test_unsafe_cache_refetched_once_and_repaired_pair_reused(tmp_path,monkeypatch):
    """Normal research migrates unsafe provenance; later safe reads avoid models."""
    from jobagent import llm
    bad=profile(mission=[R.Claim(text='Other company mission',sources=[2])],sources={
        1:{'kind':'official','url':'https://acme.example'},2:{'kind':'official','url':'https://acmeai.example/about'}})
    path=store_profile(tmp_path,monkeypatch,bad);calls=[]
    monkeypatch.setattr(R,'gather_sources',lambda *a:('https://acme.example',[
        {'kind':'official','url':'https://acme.example/about','text':'Acme makes development tools.'}]))
    draft=R.ProfileDraft(name='Acme',what_they_do=[R.Cited(text='Makes tools',sources=[1])],products=[R.Cited(text='Tools',sources=[1])])
    def structured(*a,**k):
        calls.append(1);return SimpleNamespace(invoke=lambda _:draft)
    monkeypatch.setattr(llm,'structured',structured)
    assert R.usable_profile(R.research('Acme',log=lambda _:None)) and calls==[1]
    path.with_suffix('.md').write_text('stale Markdown')
    assert R.research('Acme',log=lambda _:None).mission==[] and calls==[1]
    assert R.validated_cached_markdown('Acme')==R.render_md(R.CompanyProfile.model_validate_json(path.read_text()))
    assert all('text' not in source for source in json.loads(path.read_text())['sources'].values())


def test_readonly_markdown_rejects_bad_pair_and_wrong_employer(tmp_path,monkeypatch):
    """A direct consumer must not hide a refresh or repair its source files."""
    path=store_profile(tmp_path,monkeypatch,profile(),markdown='wrong Markdown');before=path.with_suffix('.md').read_bytes()
    with pytest.raises(ValueError,match='refreshed'):R.validated_cached_markdown('Acme')
    assert path.with_suffix('.md').read_bytes()==before
    with pytest.raises(ValueError,match='identify this employer'):R.validated_cached_markdown('Other',expected_slug='acme')


def test_trusted_posting_fallback_keeps_assigned_employer_without_corporate_fetch(tmp_path,monkeypatch):
    """An ATS-hosted employer blurb is distinct from a guessed alternate website."""
    from jobagent import llm
    monkeypatch.setattr(R,'get_settings',lambda:SimpleNamespace(state_dir=tmp_path))
    monkeypatch.setattr(R,'gather_sources',lambda *a:('https://acme.example',[]))
    draft=R.ProfileDraft(name='Acme',what_they_do=[R.Cited(text='Makes tools',sources=[1])],products=[R.Cited(text='Tools',sources=[1])])
    monkeypatch.setattr(llm,'structured',lambda *a,**k:SimpleNamespace(invoke=lambda _:draft))
    posting={'url':'https://careers-acme.icims.com/jobs/123/job','text':'Acme designs production tools for engineers and businesses across many industries around the world. '*2}
    value=R.research('Acme',posting=posting,log=lambda _:None)
    assert R.usable_profile(value,'Acme') and value.sources[1]['identity']['via']=='employer_posting'
    assert R.validated_cached_markdown('Acme')==R.render_md(value)


def test_pathological_jsonld_is_bounded_and_does_not_fail_research_links(monkeypatch):
    """Public JSON nesting is never an unbounded recursive parsing contract."""
    html='<a href="/about">About</a><script type="application/ld+json">'+ '['*1200+'0'+']'*1200+'</script>'
    monkeypatch.setattr(R.httpx,'get',lambda *a,**k:SimpleNamespace(status_code=200,url='https://acme.example',text=html))
    assert R._links('https://acme.example')==['https://acme.example/about']


@pytest.mark.parametrize('malformed', [None, 17, [], {}])
@pytest.mark.parametrize('kind', ['posting', 'news', 'wikipedia', 'alternate'])
def test_malformed_identity_hashes_are_rejected_as_false(malformed, kind):
    """Malformed cached metadata cannot escape the pure bool contract as TypeError."""
    identity = {'version': R.RESEARCH_IDENTITY_VERSION, 'company_keys': ['acme']}
    if kind == 'alternate':
        proof = {'kind': 'organization_same_as', 'name': 'Acme',
                 'source_url': 'https://acme.example', 'organization_url': 'https://acme.example',
                 'target_url': 'https://aboutacme.example', 'document_sha256': malformed}
        identity.update(via='verified_alternate', proof=proof)
        source = {'kind': 'official', 'url': 'https://aboutacme.example', 'identity': identity}
    else:
        url = 'https://posting.example/jobs/1' if kind == 'posting' else 'https://publisher.example/acme'
        identity.update(via='employer_posting' if kind == 'posting' else 'named_third_party',
                        text_sha256=malformed, posting_url=url, source_url=url)
        source = {'kind': 'official' if kind == 'posting' else kind, 'url': url, 'identity': identity}
    assert R._source_identity('Acme', 'https://acme.example', source) is False


# --- websites whose domain does not spell the name, the employer's own name, citations and cache reads ----------------------

def organization(name, url):
    return '<script type="application/ld+json">' + json.dumps({'@type': 'Organization', 'name': name, 'url': url}) + '</script>'


def site_name(name, url):
    return f'<meta content="{name}" property="og:site_name"><meta property="og:url" content="{url}">'


def serve(monkeypatch, pages, hits):
    """Front pages by requested URL; anything else is unreachable."""
    asked = []

    def get(url, *a, **k):
        asked.append(url)
        if url not in pages:
            raise OSError('unreachable')
        value = pages[url]
        final, text = value if isinstance(value, tuple) else (url, value)
        return SimpleNamespace(status_code=200, url=final, text=text)
    monkeypatch.setattr(R.httpx, 'get', get)
    monkeypatch.setattr(R, '_search', lambda *a, **k: [{'href': hit} for hit in hits])
    return asked


@pytest.mark.parametrize('company,host,markup', [
    ('West Pharmaceutical Services', 'www.westpharma.com',
     organization('West Pharmaceutical Services, Inc.', 'https://www.westpharma.com')),
    ('Veeva Systems', 'www.veeva.com', site_name('Veeva Systems', 'https://www.veeva.com/')),
    ('dbt Labs', 'www.getdbt.com', organization('dbt Labs', 'https://www.getdbt.com/')),
])
def test_a_differently_spelled_domain_is_accepted_on_its_own_front_page_evidence(monkeypatch, company, host, markup):
    serve(monkeypatch, {f'https://{host}/': markup}, [f'https://{host}/company'])
    website = R.find_website(company)
    assert website == f'https://{host}' and R._site_proof_ok(company, website, website.proof)
    identity = R._official_identity(company, website, f'https://{host}/about', site_proof=website.proof)
    assert identity['via'] == 'verified_primary'
    source = {'kind': 'official', 'url': f'https://{host}/about', 'identity': identity}
    assert R._source_identity(company, str(website), source) and not R._source_identity('Different Company', str(website), source)
    source['identity']['anchor_proof'] = {**website.proof, 'document_sha256': 'x'}
    assert not R._source_identity(company, str(website), source)


@pytest.mark.parametrize('host,markup', [
    ('arrive.com', organization('Arrive', 'https://arrive.com')),
    ('arriveai.com', organization('Arrive AI', 'https://arriveai.com') + '<title>Arrive Logistics news</title>'),
    ('directory.example', organization('Arrive Logistics', 'https://directory.example/companies/arrive-logistics')),
    ('directory.example', organization('Arrive Logistics', 'https://www.arrivelogistics.example')),
    ('directory.example', site_name('Arrive Logistics', 'https://directory.example/c/arrive')),
    ('blog.example', '<title>Arrive Logistics review</title>'),
])
def test_a_page_about_the_company_elsewhere_proves_nothing(monkeypatch, host, markup):
    serve(monkeypatch, {f'https://{host}/': markup}, [f'https://{host}/arrive'])
    assert R.find_website('Arrive Logistics') is None


def test_redirects_and_applicant_tracking_hosts_prove_nothing(monkeypatch):
    markup = organization('West Pharmaceutical Services', 'https://www.westpharma.com')
    asked = serve(monkeypatch, {'https://old.example/': ('https://www.westpharma.com/', markup)},
                  ['https://old.example/', 'https://job-boards.greenhouse.io/west', 'https://west.wd1.myworkdayjobs.com/x'])
    assert R.find_website('West Pharmaceutical Services') is None and asked == ['https://old.example/']


@pytest.mark.parametrize('host', ['partner.example', 'news.example'])
def test_a_partner_or_news_page_naming_the_employer_in_its_title_proves_nothing(monkeypatch, host):
    asked = serve(monkeypatch, {f'https://{host}/': '<title>West Pharmaceutical Services partnership</title>'},
                  [f'https://{host}/west'])
    hint = f'https://job-boards.greenhouse.io/west/jobs/1 See https://{host}/west'
    assert R.find_website('West Pharmaceutical Services', hint) is None and asked == [f'https://{host}/']
    proof = {'kind': 'posting_link', 'name': 'West Pharmaceutical Services', 'source_url': f'https://{host}/',
             'linked_url': f'https://{host}/', 'posting_url': 'https://job-boards.greenhouse.io/west/jobs/1',
             'document_sha256': '1' * 64}
    assert not R._site_proof_ok('West Pharmaceutical Services', f'https://{host}', proof)


def model(monkeypatch, **draft):
    from jobagent import llm
    value = R.ProfileDraft(**{'name': 'Acme', 'what_they_do': [R.Cited(text='Makes tools', sources=[1])],
                              'products': [R.Cited(text='Tools', sources=[1])], **draft})
    monkeypatch.setattr(llm, 'structured', lambda *a, **k: SimpleNamespace(invoke=lambda _: value))


@pytest.mark.parametrize('requested,brand,kept', [
    ('Veeva Systems', 'Veeva', 'Veeva Systems'), ('Micron Technology', 'Micron', 'Micron Technology'),
    ('Acme Inc', 'Acme', 'Acme'),
])
def test_the_profile_is_bound_to_the_requested_employer_not_the_models_label(tmp_path, monkeypatch, requested, brand, kept):
    monkeypatch.setattr(R, 'get_settings', lambda: SimpleNamespace(state_dir=tmp_path))
    website = 'https://' + R.slug(requested).replace('-', '') + '.example'
    monkeypatch.setattr(R, 'gather_sources', lambda *a: (website, [{'kind': 'official', 'url': website + '/about', 'text': 'Makes tools.'}]))
    model(monkeypatch, name=brand)
    value = R.research(requested, log=lambda _: None)
    assert value.name == kept and R.validated_cached_markdown(requested) == R.render_md(value)


def test_invented_place_citations_are_dropped_instead_of_failing_the_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(R, 'get_settings', lambda: SimpleNamespace(state_dir=tmp_path))
    monkeypatch.setattr(R, 'gather_sources', lambda *a: ('https://acme.example', [
        {'kind': 'official', 'url': 'https://acme.example/about', 'text': 'Makes tools.'}]))
    model(monkeypatch, headquarters=R.Place(city='Tempe', sources=[1, 99]),
          sites=[R.Place(name='Lab', city='Austin', sources=[98]), R.Place(name='Plant', city='Boise', sources=[97, 1])])
    value = R.research('Acme', log=lambda _: None)
    assert value.headquarters.sources == [1] and [(p.city, p.sources) for p in value.sites] == [('Boise', [1])]


def test_posting_only_research_does_not_call_the_tracking_host_the_company_website(tmp_path, monkeypatch):
    monkeypatch.setattr(R, 'get_settings', lambda: SimpleNamespace(state_dir=tmp_path))
    seen = []
    monkeypatch.setattr(R, 'gather_sources', lambda company, hint='': seen.append(hint) or (None, []))
    model(monkeypatch)
    posting = {'url': 'https://job-boards.greenhouse.io/acme/jobs/1',
               'text': 'Acme designs production tools for engineers and businesses across many industries around the world.'}
    value = R.research('Acme', posting=posting, log=lambda _: None)
    assert value.website is None and seen == [''] and '- Website: \u2014' in R.render_md(value)
    assert R.validated_cached_markdown('Acme') == R.render_md(value)
    value.sources[1] = {'kind': 'official', 'url': 'https://acme.example'}          # without a website only the posting counts
    assert not R.usable_profile(value, 'Acme')


def test_a_hand_chosen_basename_is_read_only_when_its_profile_identifies_the_employer(tmp_path, monkeypatch):
    path = store_profile(tmp_path, monkeypatch, profile())
    for suffix in ('.json', '.md'):
        path.with_suffix(suffix).rename(path.parent / ('brand-folder' + suffix))
    assert R.validated_cached_markdown('Acme', expected_slug='brand-folder')
    with pytest.raises(ValueError, match='identify this employer'):
        R.validated_cached_markdown('Other', expected_slug='brand-folder')
    for bad in ('../acme', '/etc/passwd', 'a/b', 'Acme', ''):
        with pytest.raises(ValueError, match='basename'):
            R.validated_cached_markdown('Acme', expected_slug=bad)


def test_age_only_matters_when_freshness_is_required_and_the_error_says_what_to_run(tmp_path, monkeypatch):
    old = profile()
    old.researched_at = '2020-01-01T00:00:00+00:00'
    path = store_profile(tmp_path, monkeypatch, old)
    with pytest.raises(ValueError, match='older than .*jobagent research "Acme" --refresh'):
        R.validated_cached_markdown('Acme')
    assert R.validated_cached_markdown('Acme', require_fresh=False) == R.render_md(old)
    path.with_suffix('.md').write_text('different')
    with pytest.raises(ValueError, match='differ'):
        R.validated_cached_markdown('Acme', require_fresh=False)


def test_a_pair_replaced_between_two_reads_is_read_again(tmp_path, monkeypatch):
    path = store_profile(tmp_path, monkeypatch, profile(), markdown='still being written')
    waits = []

    def finish(seconds):
        waits.append(seconds)
        path.with_suffix('.md').write_text(R.render_md(R.CompanyProfile.model_validate_json(path.read_text())))
    monkeypatch.setattr(R.time, 'sleep', finish)
    assert R.validated_cached_markdown('Acme').startswith('# Acme') and len(waits) == 1


def test_each_file_is_replaced_whole_and_no_temporary_remains(tmp_path):
    target = tmp_path / 'acme.json'
    target.write_text('old')
    target.chmod(0o600)
    R._replace_text(target, 'new')
    assert target.read_text() == 'new' and target.stat().st_mode & 0o777 == 0o600 and list(tmp_path.iterdir()) == [target]
