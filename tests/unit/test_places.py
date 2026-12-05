import json

import pytest

from jobagent.tools import places


@pytest.mark.parametrize('label,city', [
    ('USA WILMINGTON, MA - HQ', 'WILMINGTON'),
    ('US Austin, TX', 'Austin'),
    ('United States of America Austin, TX', 'Austin'),
    ('U.S. Austin, TX', 'Austin'),
    ('USA, MA', ''),
    ('Usaquen, CA', 'Usaquen'),
])
def test_country_labels_are_not_part_of_a_us_city(label, city):
    assert places.written_place(label)['city'] == city


def test_written_places_are_kept_and_jargon_is_not_a_place():
    assert places.written_place("Austin, TX")["state"] == "Texas"
    assert places.written_place("Minneapolis, Minnesota, United States")["city"] == "Minneapolis"
    assert places.written_place("Corporate Headquarters, United States of America") is None
    assert places.JARGON.search("Corporate Headquarters") and places.JARGON.search("Main Campus")
    assert places.JARGON.search("HQ - San Francisco") and not places.JARGON.search("Tempe, AZ")


def test_jargon_resolves_to_the_profiles_headquarters_or_named_site(tmp_path, monkeypatch):
    settings = type("S", (), {"state_dir": tmp_path})()
    monkeypatch.setattr(places, "get_settings", lambda: settings)
    (tmp_path / "companies").mkdir()
    (tmp_path / "companies" / "acme.json").write_text(json.dumps({
        "name": "Acme", "headquarters": {"city": "Golden Valley", "state": "Minnesota", "country": "United States"},
        "sites": [{"name": "Innovation Center", "city": "Boise", "state": "Idaho", "country": "United States"}]}))
    monkeypatch.setattr(places, "lookup_headquarters", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no lookup")))
    jd = {"company": "Acme", "locations": ["Corporate Headquarters, United States of America",
                                           "Innovation Center (HQ campus)", "Austin, TX"]}
    got = places.resolve(jd, "acme", log=lambda m: None)
    assert (got[0]["city"], got[0]["state"]) == ("Golden Valley", "Minnesota")
    assert got[1]["city"] == "Boise" and got[2]["city"] == "Austin"
    assert jd["locations_resolved"] == got


def test_headquarters_lookup_is_job_scoped_and_preserves_research_pair(tmp_path, monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from jobagent.tools import research

    settings = SimpleNamespace(state_dir=tmp_path)
    monkeypatch.setattr(places, 'get_settings', lambda: settings)
    monkeypatch.setattr(research, 'get_settings', lambda: settings)
    profile = research.CompanyProfile(name='Acme', website='https://acme.example',
        what_they_do=[research.Claim(text='Builds software', sources=[1])],
        sources={1: {'kind': 'official', 'url': 'https://acme.example/about'}},
        researched_at=datetime.now(UTC).isoformat())
    path = tmp_path / 'companies' / 'acme.json'
    path.parent.mkdir()
    path.write_text(profile.model_dump_json())
    path.with_suffix('.md').write_text(research.render_md(profile))
    before = (path.read_bytes(), path.with_suffix('.md').read_bytes())
    monkeypatch.setattr(places, 'lookup_headquarters', lambda *a, **k: {
        'city': 'Austin', 'state': 'Texas', 'country': 'United States',
        'sources': ['https://acme.example/locations']})
    jd = {'company': 'Acme', 'locations': ['Corporate Headquarters']}
    got = places.resolve(jd, 'acme', log=lambda _: None)
    assert got[0]['city'] == 'Austin'
    assert 'https://acme.example/locations' in got[0]['how']
    assert (path.read_bytes(), path.with_suffix('.md').read_bytes()) == before
    assert research.validated_cached_markdown('Acme') == before[1].decode()


def test_a_cached_posting_gets_its_folder_back(tmp_path, monkeypatch):
    from jobagent import db
    from jobagent.tools import scrape as S
    settings = type("S", (), {"outputs_dir": tmp_path / "outputs", "state_dir": tmp_path, "chrome_channel": "",
                              "headless": True})()
    monkeypatch.setattr(S, "get_settings", lambda: settings)
    monkeypatch.setattr("jobagent.config.get_settings", lambda: settings)
    real = db.connect
    monkeypatch.setattr(db, "connect", lambda path=None: real(tmp_path / "jobs.sqlite"))  # one per thread
    jd = S.JobDescription(title="Sr Data Scientist", company="General Mills", locations=["Corporate Headquarters"])
    url = "https://genmills.wd1.myworkdayjobs.com/x/job/Sr-Data-Scientist_10129073"
    S.save(jd, url, "posting text")
    import shutil
    shutil.rmtree(tmp_path / "outputs")
    items = S.scrape_many([url], hitl=None, workers=1, log=lambda m: None)
    folder = tmp_path / "outputs" / "general-mills" / "10129073"
    assert items[0].cached and (folder / "jd.json").exists() and (folder / "jd.txt").read_text() == "posting text"
