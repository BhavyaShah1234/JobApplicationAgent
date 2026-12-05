"""Captured candidate-list shapes must survive section labelling without model calls."""

import pytest

from jobagent.state import JobDescription
from jobagent.tools import jdtext, scrape


REQUIREMENTS = [
    'Has at least 3 years of professional software development experience',
    'Is skilled at writing large-scale, distributed backend systems in a compiled language (Java, C#, Go, etc.)',
    'Is comfortable working across the stack of a modern web application (e.g. React, TypeScript, Kubernetes)',
    'Has experience with at least one major cloud provider technology (AWS, Azure, GCP)',
    'Has led the launch of a new feature and maintained it in production',
    'Has excellent communication skills',
]
TRAITS = ['Is eager to solve tough problems', 'Is curious, collaborative, and motivated']


@pytest.mark.parametrize('heading', ["We’re looking for someone who", 'Who you are', 'About you'])
def test_explicit_candidate_requirements_are_not_erased_by_a_values_heading(heading):
    jd = JobDescription(title='Engineer', company='Example', locations=['New York City'],
                        responsibilities=['Build and design new features'], basic_qualifications=REQUIREMENTS[:])
    sections = [jdtext.Section(heading, REQUIREMENTS + TRAITS)]
    labels = {0: 'values'}
    scrape.apply_labeled(jd, sections, labels)
    scrape.ground_lists(jd, sections, labels, '\n'.join(REQUIREMENTS + TRAITS))
    assert jd.basic_qualifications == REQUIREMENTS
    assert jd.values == TRAITS
    assert not jd.preferred_qualifications


def test_missing_candidate_requirements_are_a_completeness_failure_even_with_duties():
    jd = JobDescription(title='Engineer', company='Example', locations=['New York City'],
                        responsibilities=['Build services'])
    sections = [jdtext.Section("We're looking for someone who", REQUIREMENTS + TRAITS)]
    text = '\n'.join(REQUIREMENTS + TRAITS)
    assert 'requirement items from the job description' in scrape.completeness_problems(
        jd, sections, {0: 'values'}, text, text)


def test_motivational_text_and_explicit_company_values_are_not_promoted():
    items = ['You want to build great software', 'You are passionate about software', 'Has a passion for learning']
    jd = JobDescription(title='Engineer', company='Example')
    scrape.apply_labeled(jd, [jdtext.Section('Who you are', items),
                              jdtext.Section('Our values', ['Experience matters to our customers'])],
                         {0: 'values', 1: 'values'})
    assert not jd.basic_qualifications
    assert jd.values == items + ['Experience matters to our customers']


def test_explicit_preference_keeps_its_strength_in_a_mixed_candidate_list():
    item = 'Experience with Rust is preferred'
    jd = JobDescription(title='Engineer', company='Example')
    scrape.apply_labeled(jd, [jdtext.Section('Who you are', [item])], {0: 'values'})
    assert jd.preferred_qualifications == [item]
    assert not jd.basic_qualifications


def test_inline_minimum_and_preferred_lists_keep_separate_items_and_degree_alternatives():
    degree = ("Bachelor's degree with 12+ years OR a Master's degree with 8+ years OR a PhD "
              'with 6+ years of experience in GPU software development')
    minimum = [degree, 'Proficiency in Python, C++, and Java.', 'Experience in safety-critical software.']
    preferred = ['Familiarity with GPU architecture.', 'Strong communication skills.']
    text = 'Minimum Qualifications - ' + ' - '.join(minimum) + ' Preferred Qualifications - ' + ' - '.join(preferred)
    blocks = [jdtext.Block('p', text)]
    captured = jdtext.render(blocks)
    sections = jdtext.sections(blocks)
    jd = JobDescription(title='Engineer', company='Example')
    labels = {i: scrape.classify_heading(s.heading) for i, s in enumerate(sections)}
    scrape.apply_labeled(jd, sections, labels)
    scrape.ground_lists(jd, sections, labels, captured)
    assert jd.basic_qualifications == minimum
    assert jd.preferred_qualifications == preferred
    assert jd.years_experience == degree
    assert jdtext.render(blocks) == captured
    assert blocks == [jdtext.Block('p', text)]


@pytest.mark.parametrize('text', [
    'Discuss minimum qualifications - coordinate with recruiting.',
    'Minimum Qualifications include safety-critical work and C++11-C++17.',
    'We describe Preferred Qualifications - this is a reference, not a section.',
])
def test_ordinary_paragraphs_are_not_split_into_inline_lists(text):
    assert jdtext.sections([jdtext.Block('p', text)]) == [jdtext.Section('', paragraphs=[text])]


@pytest.mark.parametrize('degree', [
    "Bachelor's degree in CS - or equivalent practical experience",
    "Bachelor's degree in CS or - equivalent practical experience",
    "Master's degree - alternatively, a Bachelor's degree and two years of experience",
])
def test_inline_degree_alternative_continuations_remain_one_requirement(degree):
    text = f'Minimum Qualifications - {degree} - 3+ years of Python experience'
    sections = jdtext.sections([jdtext.Block('p', text)])
    assert sections == [jdtext.Section('Minimum Qualifications', [degree, '3+ years of Python experience'])]
