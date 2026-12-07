"""A worded scale of counted things (\"millions of events per day\") joins the estimate inventory, bound to its role and bullet."""
from types import SimpleNamespace

import pytest

from jobagent.state import JobDescription
from jobagent.tools import number_claims as NC, tailor as T


@pytest.mark.parametrize('text,token', [
    ('Worked with AWS to deploy and scale applications, handling millions of events per day.', 'millionsevent/day'),
    ('Served thousands of requests daily.', 'thousandsrequest/day'),
    ('Handled hundreds of thousands of users.', 'hundredsofthousandsuser'),
    ('Millions of events per day were streamed.', 'millionsevent/day'),
])
def test_a_worded_magnitude_of_counted_things_is_a_figure(text, token):
    assert token in NC.metric_tokens(text)


@pytest.mark.parametrize('text', [
    'The platform is used by millions of people around the world.',
    'Reviewed dozens of ideas with the team.',
    'Thousands of lines of code were refactored.',
    'One of the many services.',
])
def test_audience_idioms_and_uncounted_nouns_are_not_figures(text):
    assert not NC.metric_tokens(text)


def test_the_worded_figure_is_distinct_from_the_digit_one_and_keeps_its_rate():
    assert NC.metric_tokens('millions of events per day') != NC.metric_tokens('2M events per day')
    assert NC.metric_tokens('millions of events per day') != NC.metric_tokens('millions of events per month')


def reconcile(text, own=('Built Python services.',), tags=()):
    resume = SimpleNamespace(tex=' '.join(own), roles=[T.Role('', 'Engineer', 'Owner', list(own), (0, 0))])
    bullet = T.FillBullet.model_construct(text=text, duties=[], original=None, estimated=list(tags))
    filled = T.Filled.model_construct(summary='', skills=[], notes='', roles=[T.FillRole.model_construct(role=0, bullets=[bullet])])
    T.fill_checks(resume, JobDescription(title='Engineer', company='Target', technical_skills=['Python']), filled)
    return bullet.estimated


def test_the_inventory_lists_an_untagged_worded_scale_and_keeps_it_stable():
    text = 'Worked with AWS to deploy and scale applications, handling millions of events per day.'
    first = reconcile(text)
    assert any('millions of events' in tag for tag in first)
    assert reconcile(text, tags=first) == first


def test_a_posting_audience_sentence_does_not_excuse_the_candidates_scale():
    jd = JobDescription(title='Engineer', company='Target', responsibilities=['reach millions of people'], technical_skills=['AWS'])
    resume = SimpleNamespace(tex='', roles=[T.Role('', 'Engineer', 'Owner', ['Built services.'], (0, 0))])
    bullet = T.FillBullet.model_construct(text='Handled millions of events per day on AWS.', duties=[], original=None, estimated=[])
    filled = T.Filled.model_construct(summary='', skills=[], notes='', roles=[T.FillRole.model_construct(role=0, bullets=[bullet])])
    T.fill_checks(resume, jd, filled)
    assert bullet.estimated


def test_the_owners_own_same_role_worded_scale_is_not_an_estimate():
    own = ('Handled millions of events per day on AWS.',)
    assert reconcile('Handled millions of events per day on AWS.', own=own) == []


def test_other_bullets_of_the_same_role_and_other_roles_do_not_excuse_a_new_worded_scale():
    resume = SimpleNamespace(tex='', roles=[
        T.Role('', 'Engineer', 'Owner', ['Built services.', 'Handled millions of events per day.'], (0, 0)),
        T.Role('', 'Engineer', 'Other', ['Handled millions of events per day on AWS.'], (0, 0))])
    text = 'Scaled AWS services, handling millions of events per day.'
    bullet = T.FillBullet.model_construct(text=text, duties=[], original=None, estimated=[])
    filled = T.Filled.model_construct(summary='', skills=[], notes='', roles=[T.FillRole.model_construct(role=0, bullets=[bullet])])
    T.fill_checks(resume, JobDescription(title='Engineer', company='Target', technical_skills=['AWS']), filled)
    # the owner's same-role wording with the SAME figure and rate does establish it; only the other role's must not
    assert bullet.estimated == []
    resume.roles[0].bullets = ['Built services.']
    T.fill_checks(resume, JobDescription(title='Engineer', company='Target', technical_skills=['AWS']), filled)
    assert any('millions of events' in tag for tag in bullet.estimated)
