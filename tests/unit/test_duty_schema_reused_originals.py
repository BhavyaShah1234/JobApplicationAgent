"""Compact experience schema: `duties` may be empty only for a reused original; NEW bullets still need a valid JD item.

Contract (not a claim about the historical Zoox values, which were not retained): the draft schema used to require min 1 duty on
EVERY bullet, while FillBullet says "empty for a reused original" and the prompt asks for original bullets in Pass 2.
"""
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from jobagent.state import JobDescription
from jobagent.steps import multi_agent as M
from jobagent.tools import tailor as T

JD = JobDescription(company='Fixture', title='Engineer', responsibilities=['Build Python APIs.', 'Test Java services.'])
NO_ITEMS = JobDescription(company='Fixture', title='Engineer')
ROLE = SimpleNamespace(title='Engineer', company='Fixture')
NEW = {'text': 'Built Python APIs, reducing latency by 20%.', 'duties': [1]}
ORIGINAL_TEXT = 'Built the original data pipeline for the team.'
REUSED = {'text': ORIGINAL_TEXT, 'duties': [], 'original': 0}


def _draft(jd, *bullets):
    schema = M.experience_schema(SimpleNamespace(roles=[ROLE]), compact=True, jd=jd)
    # Supply a valid full role so a negative case fails for its target bullet,
    # rather than accidentally passing because the role has too few bullets.
    padding = {**NEW, 'duties': [0] if jd is None or T.jd_items(jd) else []}
    complete = list(bullets) + [padding] * max(0, T.MIN_BULLETS - len(bullets))
    return schema.model_validate({'role_0': complete, 'notes': ''})


def _fill(jd, *bullets):
    with pytest.raises(ValidationError) as failure:
        _draft(jd, *bullets)
    assert not any(e['loc'] == ('role_0',) and e['type'] == 'too_short' for e in failure.value.errors())


def test_the_fixture_has_two_numbered_items():
    assert len(T.jd_items(JD)) == 2 and T.jd_items(NO_ITEMS) == []


# --- posting with numbered items ---------------------------------------------------------------------------------------

def test_reused_original_zero_with_empty_duties_is_valid_and_zero_counts_as_a_reuse():
    out = _draft(JD, REUSED, NEW)
    assert out.role_0[0].original == 0 and out.role_0[0].duties == []         # original=0 is falsy but is a reuse


def test_reused_original_may_also_carry_duties():
    assert _draft(JD, {**REUSED, 'duties': [0]}, NEW).role_0[0].duties == [0]


@pytest.mark.parametrize('bullet', [{'text': NEW['text'], 'duties': []},
                                    {'text': NEW['text'], 'duties': [], 'original': None}])
def test_new_bullet_with_empty_duties_is_rejected_with_a_clear_reason(bullet):
    with pytest.raises(ValidationError, match='NEW bullet'):
        _draft(JD, bullet, NEW)


@pytest.mark.parametrize('bad', [True, '1', -1, 2, 1.0])
def test_duty_references_stay_strict_integers_inside_the_posting_range(bad):
    _fill(JD, {**NEW, 'duties': [bad]}, NEW)
    _fill(JD, {**REUSED, 'duties': [bad]}, NEW)                                  # a reused original is not exempt from the range


def test_duty_count_ceiling_is_unchanged():
    _fill(JD, {**NEW, 'duties': [0, 1, 0, 1]}, NEW)
    assert T.ITEMS_PER_BULLET == 3


def test_text_budget_is_not_relaxed_for_a_new_bullet_or_a_tagged_original():
    long_text = 'Built ' + 'x' * (T.BULLET_MAX + 5) + '.'
    _fill(JD, {'text': long_text, 'duties': [0]}, NEW)
    _fill(JD, {'text': long_text, 'duties': [], 'original': 0}, NEW)             # compact text ceiling applies to a tagged one too


def test_json_schema_still_advertises_the_posting_range_and_names_the_empty_exception():
    schema = M.experience_schema(SimpleNamespace(roles=[ROLE]), compact=True, jd=JD).model_json_schema()
    duties = schema['$defs']['PostingDraftBullet']['properties']['duties']
    assert duties['items']['minimum'] == 0 and duties['items']['exclusiveMaximum'] == 2
    assert duties['maxItems'] == T.ITEMS_PER_BULLET and 'minItems' not in duties
    assert 'reused original' in duties['description']


# --- no numbered items / no posting context / patches ------------------------------------------------------------------

def test_posting_without_numbered_items_still_requires_empty_references():
    assert _draft(NO_ITEMS, {'text': NEW['text'], 'duties': []}, REUSED).role_0[0].duties == []
    _fill(NO_ITEMS, {'text': NEW['text'], 'duties': [0]}, REUSED)                 # never an invented index


def test_without_posting_context_the_new_bullet_minimum_is_kept_and_a_reused_original_may_be_empty():
    assert _draft(None, REUSED, {**NEW, 'duties': [3]}).role_0[0].duties == []
    _fill(None, {'text': NEW['text'], 'duties': []}, NEW)
    _fill(None, {**NEW, 'duties': [-1]}, NEW)
    schema = M.experience_schema(SimpleNamespace(roles=[ROLE]), compact=True).model_json_schema()
    assert 'CompactFillBullet' in schema['$defs']                                 # definition name other tests rely on


def test_in_place_repair_patch_still_requires_a_duty_because_it_has_no_original():
    patch = M.incremental_repair_schema(JD)
    with pytest.raises(ValidationError):
        patch.model_validate({'fixes': [{'role': 0, 'bullet': 1, 'text': NEW['text'], 'duties': []}]})
    assert patch.model_validate({'fixes': [{'role': 0, 'bullet': 1, **NEW}]}).fixes[0].duties == [1]


# --- end to end: the original tag cannot launder required coverage -----------------------------------------------------

def _template():
    other = 'Maintained the Java test harness for the platform team.'
    roles = [T.Role(header='', title='Engineer', company='Acme', bullets=[ORIGINAL_TEXT], span=(0, 0)),
             T.Role(header='', title='Tester', company='Other', bullets=[other], span=(0, 0))]
    return SimpleNamespace(roles=roles, skills=[], tex=''), other


def _merged(jd, template, *bullets):
    """Schema-validate, then do what the merge does: build Filled content, normalize originals, run the coverage check."""
    out = _draft(jd, *bullets)
    f = type('F', (), {})()
    f.summary, f.skills = '', []
    f.roles = [T.FillRole(role=0, bullets=[T.FillBullet(**b.model_dump()) for b in out.role_0])]
    T.normalize_originals(template, f)
    return f, T.fill_checks(template, jd, f)[0]


def test_genuine_reuse_keeps_its_tag_but_never_counts_as_coverage():
    template, _ = _template()
    f, uncovered = _merged(JD, template, REUSED, NEW, NEW)
    assert f.roles[0].bullets[0].original == 0 and uncovered == [0]               # item 1 covered by NEW; item 0 still required


def test_new_bullet_covering_the_item_closes_it():
    template, _ = _template()
    assert _merged(JD, template, REUSED, {**NEW, 'duties': [0]}, NEW)[1] == []


@pytest.mark.parametrize('label', ['changed text, tagged original 0', 'other role text, tagged original 0',
                                   'own text, tagged out-of-range original'])
def test_changed_or_foreign_original_tag_cannot_evade_required_coverage(label):
    template, other = _template()
    laundering = {
        'changed text, tagged original 0': {'text': 'Rewrote the pipeline with Python, cutting delays by 20%.', 'duties': [], 'original': 0},
        'other role text, tagged original 0': {'text': other, 'duties': [], 'original': 0},
        'own text, tagged out-of-range original': {'text': ORIGINAL_TEXT, 'duties': [], 'original': 7},
    }[label]
    f, uncovered = _merged(JD, template, laundering, NEW, NEW)
    assert f.roles[0].bullets[0].original is None                                 # the claim was stripped: it is NEW text now
    assert uncovered == [0]                                                       # and it covers nothing, so item 0 is still required
