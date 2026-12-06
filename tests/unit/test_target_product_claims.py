"""Making the employer's own product's features is a claim that needs the candidate's source; using it is not."""
import pytest

from jobagent.state import JobDescription
from jobagent.tools import target_claims as C

JD = JobDescription(title='Software Engineer 3, Atlas Clusters Platform', company='MongoDB',
                    responsibilities=['Build and design new features for MongoDB Atlas'])
SOURCE = 'Software Engineer Example Lab Built web services backed by a document database.'
SUMMARY = ('Software Engineer 3, Atlas Clusters Platform with 3+ years of professional software development experience, '
           'specializing in building and designing features for MongoDB Atlas.')
LETTER = ("Your mission to unleash the power of software and data resonates with my experience in building and designing "
          "features for MongoDB Atlas.")


@pytest.mark.parametrize('text', [
    SUMMARY, 'Built new features for MongoDB Atlas.', 'Designed the MongoDB Atlas control plane.',
    'Shipped MongoDB Atlas features to production.', 'Developed core capabilities of MongoDB Atlas.',
    'Passionate engineer who built features for MongoDB Atlas.',
])
def test_making_the_product_needs_support(text):
    assert C.unsupported(text, JD, SOURCE)


@pytest.mark.parametrize('text', [
    'Built React/TypeScript features for a MongoDB Atlas-integrated system, shipping 10+ updates.',
    'Built features for MongoDB Atlas customers.', 'Built search using MongoDB Atlas features.',
    'Integrated a reporting service with MongoDB Atlas.', 'Deployed services on MongoDB Atlas.',
    'Built data features on top of MongoDB Atlas.', 'Passionate about building features for MongoDB Atlas.',
    'Eager to build features for MongoDB Atlas.', 'Built web services backed by MongoDB.',
])
def test_using_integrating_and_wishing_are_ordinary(text):
    assert not C.unsupported(text, JD, SOURCE)


@pytest.mark.parametrize('source', [
    'Software Engineer Example Lab Built features for MongoDB Atlas.',
    'Consultant Example Lab Contracted for MongoDB on cluster tooling.',
    'Software Engineer, MongoDB Maintained clusters.',
])
def test_the_candidates_own_source_supports_the_claim(source):
    assert not C.unsupported('Built new features for MongoDB Atlas.', JD, source)


@pytest.mark.parametrize('text', [LETTER, 'I built features for MongoDB Atlas.',
                                  'In my current role, I design features for MongoDB Atlas.'])
def test_a_letter_may_not_state_it(text):
    assert any('MongoDB Atlas features' in issue for issue in C.letter_issues(text, JD, SOURCE))


@pytest.mark.parametrize('text', [
    'I am excited to apply for the role building features for MongoDB Atlas.',
    'I look forward to building features for MongoDB Atlas.',
    'Your team builds features for MongoDB Atlas, which matches my experience.',
    'I would build features for MongoDB Atlas.', 'I built dashboards on MongoDB Atlas.',
    'I admire that your team builds features for MongoDB Atlas.',
    'I read that MongoDB builds features for MongoDB Atlas.',
    'I admire how their engineers design features for MongoDB Atlas.',
])
def test_a_letter_may_speak_of_the_job_and_of_using_the_product(text):
    assert not C.letter_issues(text, JD, SOURCE)


@pytest.mark.parametrize('text', [
    'I admire that your team builds features for MongoDB Atlas, and I built features for MongoDB Atlas.',
    'I am proud that I built features for MongoDB Atlas.',
    'I use the MongoDB driver and built features for MongoDB Atlas.',
])
def test_another_subject_in_the_sentence_does_not_excuse_the_speakers_own_claim(text):
    assert C.letter_issues(text, JD, SOURCE)


def test_support_is_for_the_product_the_source_states_whatever_figures_it_carries():
    source = 'Software Engineer Example Lab Built 3 features for MongoDB Atlas, cutting setup by 12%.'
    claim = 'Built features for MongoDB Atlas, serving 40 teams.'
    assert not C.unsupported(claim, JD, source) and not C.letter_issues('I built features for MongoDB Atlas.', JD, source)
    other = 'Designed the MongoDB Realm control plane.'
    assert C.unsupported(other, JD, source) == ['MongoDB Realm features']
    assert not C.unsupported('Built features for MongoDB.', JD, source)
