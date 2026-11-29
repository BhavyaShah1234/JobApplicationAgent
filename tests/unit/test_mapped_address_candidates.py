"""A nearby first result must not hide a complete address in the requested city."""
from copy import deepcopy

import pytest

from jobagent.tools import application_address as A, lookup

TARGET = {'city': 'Niles', 'state': 'Illinois', 'state_code': 'IL'}
GOOD = {'osm_type': 'way', 'osm_id': 42, 'address': {'house_number': '6960',
    'road': 'West Oakton Street', 'town': 'Niles', 'municipality': 'Niles Township',
    'state': 'Illinois', 'postcode': '60714', 'country_code': 'us'}}


@pytest.fixture
def candidates(monkeypatch):
    neighbor = deepcopy(GOOD)
    neighbor['address'].update(town='Skokie', house_number='5215', postcode='60077')
    incomplete = deepcopy(GOOD)
    incomplete['address'].pop('house_number')
    hits = [neighbor, incomplete, deepcopy(GOOD)]
    monkeypatch.setattr(A.random.SystemRandom, 'shuffle', lambda self, values: None)
    monkeypatch.setattr(lookup, 'geocode_candidates', lambda query, **kwargs: hits, raising=False)
    monkeypatch.setattr(lookup, 'geocode', lambda query: deepcopy(GOOD) if query.startswith('6960 ') else neighbor)
    return hits


def test_mapped_fallback_checks_more_than_the_nearby_first_result(candidates):
    selected = A._mapped_address(TARGET, ['US-IL-Niles'], log=lambda _: None)
    assert selected is not None
    assert selected['address']['line1'] == '6960 West Oakton Street'
    assert selected['address']['city'] == 'Niles'
    assert selected['address']['postal_code'] == '60714'
    assert selected['source_url'] == 'https://www.openstreetmap.org/way/42'


@pytest.mark.parametrize('change', [
    {'town': 'Skokie'}, {'state': 'Michigan'}, {'country_code': 'ca'},
    {'house_number': ''}, {'postcode': 'unknown'}, {'road': ''},
])
def test_multiple_candidates_never_weaken_geographic_or_complete_address_checks(candidates, change):
    candidates[:] = [deepcopy(GOOD)]
    candidates[0]['address'].update(change)
    assert A._mapped_address(TARGET, ['US-IL-Niles'], log=lambda _: None) is None


@pytest.mark.parametrize('change', [{'town': 'Skokie'}, {'postcode': '60077'}, {'road': 'Another Street'}])
def test_selected_hit_still_requires_full_address_revalidation(candidates, monkeypatch, change):
    changed = deepcopy(GOOD)
    changed['address'].update(change)
    monkeypatch.setattr(lookup, 'geocode', lambda _: changed)
    assert A._mapped_address(TARGET, ['US-IL-Niles'], log=lambda _: None) is None


def test_bounded_candidate_lookup_and_existing_single_result_api_share_rate_limit(monkeypatch):
    calls = []
    sleeps = []
    class Response:
        def raise_for_status(self): pass
        def json(self): return [deepcopy(GOOD), {'second': True}]
    def get(url, **kwargs):
        calls.append((url, kwargs))
        return Response()
    monkeypatch.setattr(lookup.httpx, 'get', get)
    monkeypatch.setattr(lookup.time, 'monotonic', lambda: 10.0)
    monkeypatch.setattr(lookup.time, 'sleep', sleeps.append)
    monkeypatch.setattr(lookup, '_last', [0.0])
    assert len(lookup.geocode_candidates('library in Niles, Illinois, USA', limit=5)) == 2
    assert lookup.geocode('Niles, Illinois, USA') == GOOD
    assert [c[1]['params']['limit'] for c in calls] == [5, 1]
    assert sleeps == [pytest.approx(1.1)]
    assert all(c[1]['headers'] == lookup.UA and c[1]['params']['addressdetails'] == 1 for c in calls)


@pytest.mark.parametrize('limit', [0, 6, True, 1.5, '5'])
def test_candidate_limit_is_small_and_validated_before_network(limit, monkeypatch):
    monkeypatch.setattr(lookup.httpx, 'get', lambda *a, **kw: pytest.fail('Invalid limit must not request'))
    with pytest.raises(ValueError):
        lookup.geocode_candidates('Niles', limit=limit)
