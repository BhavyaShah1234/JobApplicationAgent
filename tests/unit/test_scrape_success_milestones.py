"""Success measures for the future hire are not duties the candidate can claim."""
import pytest

from jobagent.state import JobDescription
from jobagent.tools import jdtext, scrape, tailor as T

MEASURES = [
    "In 3 months, you'll have shipped code into production and collaborated with the team to solve tough problems",
    "In 6 months, you'll have contributed to a large project",
    "In 12 months, you\u2019ll have designed new features, led development work, and become a go-to expert on parts of the system",
    "Within your first year you will have become the owner of a service",
    "By the end of month 6, you should have successfully launched a feature",
]
DUTIES = [
    "Build and design new features for MongoDB Atlas",
    "Deliver releases in 6 months cycles",
    "In 3 months, you will own the on-call rotation for our Kafka clusters",
    "Within 30 days you'll have to complete security training",
    "In 2 sprints we migrate services; you maintain them",
    "Has led the launch of a new feature and maintained it in production",
]


@pytest.mark.parametrize('text', MEASURES)
def test_a_measure_counted_from_joining_is_recognised(text):
    assert jdtext.success_milestone(text) and jdtext.non_experience_category(text) == 'values'


@pytest.mark.parametrize('text', DUTIES)
def test_duties_and_requirements_that_mention_a_period_are_kept(text):
    assert not jdtext.success_milestone(text)


def sections():
    return [jdtext.Section('What you will do', bullets=[DUTIES[0], 'Work with support engineers to fix customer issues']),
            jdtext.Section('Success Measures', bullets=MEASURES[:3])]


@pytest.mark.parametrize('label', ['responsibilities', 'basic_qualifications'])
def test_labelled_sections_keep_duties_and_set_measures_aside_verbatim(label):
    jd = JobDescription(title='Engineer', company='MongoDB')
    scrape.apply_labeled(jd, sections(), {0: 'responsibilities', 1: label})
    assert jd.responsibilities == sections()[0].bullets
    assert jd.values == MEASURES[:3] and not jd.basic_qualifications


def test_heading_rules_path_sets_measures_aside():
    jd = JobDescription(title='Engineer', company='MongoDB')
    bullets = [{'heading': 'Responsibilities', 'text': t} for t in [DUTIES[0], MEASURES[2]]]
    scrape.apply_sections(jd, bullets)
    assert jd.responsibilities == [DUTIES[0]] and jd.values == [MEASURES[2]]


def test_an_already_captured_posting_no_longer_asks_the_resume_to_cover_a_measure():
    jd = JobDescription(title='Engineer', company='MongoDB', responsibilities=[DUTIES[0], *MEASURES[:3]])
    wanted = ' '.join(item[1] for item in T.jd_items(jd))
    assert 'MongoDB Atlas' in wanted and 'months' not in wanted


def test_a_measure_in_a_list_the_model_supplied_moves_to_values_in_grounding():
    jd = JobDescription(title='Engineer', company='MongoDB', responsibilities=[DUTIES[0], MEASURES[2]])
    changes = scrape.ground_lists(jd, [], {}, '\n'.join([DUTIES[0], MEASURES[2]]))
    assert jd.responsibilities == [DUTIES[0]] and MEASURES[2] in jd.values
    assert any('success measure' in change for change in changes)
