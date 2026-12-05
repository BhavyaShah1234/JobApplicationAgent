"""Live MongoDB quantity paraphrases retain their employer, unit and cadence."""

import pytest

from jobagent.state import JobDescription
from jobagent.tools import cover_letter as C, letter_attribution as A, number_claims as N


def _letter(*paragraphs):
    return C.Letter(salutation='Dear Hiring Team,', closing='Sincerely', paragraphs=[
        C.Paragraph(text=text, evidence=[]) for text in
        [*paragraphs, *(['Thank you.'] * (3 - len(paragraphs)))]]
    )


def _bank(source):
    return {'employment:0': {'entity': 'Logos Robotics Lab', 'kind': 'employment', 'text': source},
            'employment:1': {'entity': 'Other Employer LLC', 'kind': 'employment',
                             'text': 'Built Docker services, cutting latency by 25%.'}}


@pytest.mark.parametrize('source,claim', [
    ('Reduced iteration time by 2w.', 'I reduced iteration time by two weeks.'),
    ('Reduced iteration time by two weeks.', 'I reduced iteration time by 2w.'),
    ('Enabled real-time data processing for 10K+ daily users.',
     'I enabled real-time data processing for over 10,000 daily users.'),
    ('Enabled real-time data processing for over 10,000 daily users.',
     'I enabled real-time data processing for 10K+ daily users.'),
    ('Built reporting systems handling 500K+ records daily with 99.9% uptime.',
     'I built reporting systems handling over 500,000 records daily with 99.9% uptime.'),
    ('Built reporting systems handling over 500,000 records daily with 99.9% uptime.',
     'I built reporting systems handling 500K+ records daily with 99.9% uptime.'),
    ('Served 1.5K users per day.', 'I served 1,500 daily users.'),
    ('Served 1,500 daily users.', 'I served 1.5K users per day.'),
])
def test_equivalent_quantities_pass_full_consistency_in_both_directions(source, claim):
    bank = _bank(source)
    letter = _letter('At Logos Robotics Lab, ' + claim)
    assert A.paragraph_metric_issues(letter, bank) == []
    resume = '\n'.join(value['entity'] + '\n' + value['text'] for value in bank.values())
    assert C.consistency(letter, resume, JobDescription(title='Engineer', company='Target'),
                         '', source_bank=bank) == []


def test_saved_three_employer_letter_paraphrases_pass_without_moving_figures():
    """Actual failing spellings from the retained native MongoDB packet."""
    bank = {
        'employment:0': {'entity': 'Logos Robotics Lab', 'kind': 'employment',
                         'text': 'Collaborated using Figma and React, reducing iteration time by 2w.'},
        'employment:1': {'entity': 'Translational Genomics Research Institute', 'kind': 'employment',
                         'text': 'Deployed REST APIs using TypeScript and React for 10K+ daily users.'},
        'employment:2': {'entity': 'Anton Intelligence LLC', 'kind': 'employment',
                         'text': 'Built Pydantic reporting systems handling 500K+ records daily with 99.9% uptime.'},
    }
    letter = _letter(
        'At Logos Robotics Lab, I collaborated using Figma and React, reducing iteration time by two weeks.',
        'At Translational Genomics Research Institute, I deployed REST APIs using TypeScript and React '
        'for over 10,000 daily users.',
        'At Anton Intelligence LLC, I built Pydantic reporting systems handling over 500,000 records daily '
        'with 99.9% uptime.',
    )
    assert A.paragraph_metric_issues(letter, bank) == []
    # Changing only the visible employer must still fail, despite every figure
    # being somewhere in the overall resume.
    wrong = letter.model_copy(deep=True)
    wrong.paragraphs[1].text = wrong.paragraphs[1].text.replace(
        'Translational Genomics Research Institute', 'Logos Robotics Lab')
    assert any('Logos Robotics Lab' in issue for issue in A.paragraph_metric_issues(wrong, bank))


@pytest.mark.parametrize('source,claim', [
    ('Served 10K users per day.', 'I served 100,000 users per day.'),
    ('Served 10,000 records per day.', 'I served 10K users per day.'),
    ('Served 10K users per day.', 'I served 10,000 users per hour.'),
    ('Served 10K daily users.', 'I served 10,000 hourly users.'),
    ('Served 10K users daily.', 'I served 10,000 users hourly.'),
    ('Reduced iteration time by 2w.', 'I reduced iteration time by two hours.'),
    ('Served 1.5K users per day.', 'I served 150 users per day.'),
    ('Reduced power consumption by 2W.', 'I reduced iteration time by two weeks.'),
])
def test_wrong_magnitude_unit_and_rate_remain_unsupported(source, claim):
    bank = _bank(source)
    assert A.paragraph_metric_issues(_letter('At Logos Robotics Lab, ' + claim), bank)


@pytest.mark.parametrize('compact,expanded,token', [
    ('1.5K users', '1,500 users', '1500user'),
    ('1.25M records', '1,250,000 records', '1250000record'),
    ('9007199254740993K records', '9007199254740993000 records', '9007199254740993000record'),
    ('123456789012345678901234567891K records', '123456789012345678901234567891000 records',
     '123456789012345678901234567891000record'),
    ('2wk', 'two weeks', '2week'),
])
def test_decimal_quantities_are_exact_and_scalar_tokens_do_not_lose_the_noun(compact, expanded, token):
    assert N.metric_tokens(compact) == N.metric_tokens(expanded) == {token}


@pytest.mark.parametrize('text', [
    'Used Python 3.11 services.', 'Moved to version 2w.', 'Built v2w tooling.',
    'Record ID A10K users.', 'Used 1e3 services.', 'Reduced power by 2W.', 'Reduced power by 2 W.',
])
def test_versions_and_embedded_identifiers_do_not_become_counts(text):
    assert N.quantity_spans(text) == {}


def test_standalone_magnitude_and_other_metrics_remain_detected():
    assert N.metric_tokens('Scaled to 2M; cut costs by 30% and saved $40k.') == {'2m', '30%', '$40k'}


def test_quantity_suffix_filter_does_not_hide_an_unsupported_tool():
    bank = _bank('Built 10,000 services per day.')
    letter = _letter('At Logos Robotics Lab, I built 10K+ FastAPI services per day.')
    resume = '\n'.join(value['entity'] + '\n' + value['text'] for value in bank.values())
    issues = C.consistency(letter, resume, JobDescription(title='Engineer', company='Target'),
                           '', source_bank=bank)
    assert any("'FastAPI'" in issue for issue in issues)
    assert not any("'K+'" in issue for issue in issues)


def test_quantity_suffix_filter_preserves_numeric_suffix_inside_tool_name():
    bank = _bank('Built 10,000 services per day using AllowedTool2.')
    letter = _letter('At Logos Robotics Lab, I built 10K+ AllowedTool2M services per day.')
    resume = '\n'.join(value['entity'] + '\n' + value['text'] for value in bank.values())
    issues = C.consistency(letter, resume, JobDescription(title='Engineer', company='Target'),
                           '', source_bank=bank)
    assert any("'AllowedTool2M'" in issue for issue in issues)


def test_every_quantity_spelling_is_scanned_even_when_canonical_counts_repeat():
    bank = _bank('Served 10,000 daily users.')
    letter = _letter('At Logos Robotics Lab, I served 10K+ daily users. '
                     'I supported 10 K daily users.')
    resume = '\n'.join(value['entity'] + '\n' + value['text'] for value in bank.values())
    assert C.consistency(letter, resume, JobDescription(title='Engineer', company='Target'),
                         '', source_bank=bank) == []
