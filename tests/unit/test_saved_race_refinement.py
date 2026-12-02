"""Explicit saved subgroup answers may refine an unavailable broad category."""
import pytest

from jobagent.filling.facts import Fact
from jobagent.filling.routing import resolve_routed
from jobagent.tools import forms


LABEL = 'Race (Please select one option that best describes how you identify)'
OPTIONS = ['Asian: East Asian', 'Asian: South Asian', 'Prefer not to say']


def profile(value):
    return Fact('profile-race', ['Race / ethnicity', 'Race', LABEL], value,
                'applicant/EEO/answer/0', authority='owner')


def saved(value='Asian: South Asian', *, ident='learned:fixture:1', **kwargs):
    return Fact(ident, [LABEL], value, 'learned:fixture:answer', authority='owner', **kwargs)


def answer(current, *history, options=OPTIONS):
    return resolve_routed(forms.Field(1, 'select', LABEL, options=options, options_state='complete'),
                          [profile(current), *history])


def test_saved_offered_subgroup_is_used_without_inventing_it():
    result = answer('Asian', saved())
    assert result.value == 'Asian: South Asian'
    assert result.fact_id == 'learned:fixture:1'


@pytest.mark.parametrize('value', ['Prefer not to say', 'White', 'Black'])
def test_refusals_and_different_identities_are_never_replaced(value):
    result = answer(value, saved())
    assert result.value == ('Prefer not to say' if value == 'Prefer not to say' else None)


def test_offered_broad_category_keeps_current_profile_precedence():
    result = answer('Asian', saved(), options=['Asian', *OPTIONS])
    assert result.value == 'Asian' and result.fact_id == 'profile-race'


def test_subgroup_requires_one_explicit_unconditional_saved_answer():
    assert answer('Asian').value not in OPTIONS[:2]
    assert answer('Asian', saved(instructions='Only if employed there')).value not in OPTIONS[:2]
    conflict = answer('Asian', saved(), saved('Asian: East Asian', ident='learned:fixture:2'))
    assert conflict is None or conflict.value is None


def test_a_learned_answer_for_another_question_does_not_refine_race():
    old = Fact('old', ['Nationality'], 'Asian: South Asian', 'learned:fixture:answer', authority='owner')
    assert answer('Asian', old).value not in OPTIONS[:2]
