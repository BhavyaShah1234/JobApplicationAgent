"""An intentional blank on a self-identification choice is flagged as withheld, never presented as an answer."""
from types import SimpleNamespace

import pytest

from jobagent.steps import apply as A


def field(kind='radio'):
    return SimpleNamespace(kind=kind)


@pytest.mark.parametrize('kind', ['radio', 'select', 'combobox', 'checkboxes'])
def test_a_deliberate_blank_on_a_self_identification_choice_is_flagged(kind):
    flag = A.withheld_flag({'source': 'applicant/self_identification/Veteran status/answer'}, field(kind), True)
    assert flag == A.WITHHELD_FLAG and 'not an answer of No' in flag


@pytest.mark.parametrize('entry,f,blank', [
    ({'source': 'applicant/self_identification/Veteran status/answer'}, field('radio'), False),   # not blank
    ({'source': 'applicant/self_identification/Gender/answer'}, field('text'), True),            # free text, not a choice
    ({'source': 'applicant/address/Current address/answer/line2'}, field('radio'), True),        # AddressLine2-type clear
    ({'source': 'none'}, field('select'), True),
    ({}, field('select'), True),
])
def test_other_blanks_are_not_flagged_and_address_line_clears_are_untouched(entry, f, blank):
    assert A.withheld_flag(entry, f, blank) == ''


def test_the_outcome_vocabulary_and_blocking_set_are_unchanged():
    assert A.outcome_of({'filled': '', 'answer': '', 'verified': True, 'clear': True, 'required': False}, field('radio')) == 'verified'
    assert 'left empty (optional)' not in A.BLOCKING
