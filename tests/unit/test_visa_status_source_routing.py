"""A polite prompt whose subject is the CURRENT visa status uses the owner visa-status fact, and only that fact.

Captured SAP screening run: "Please select the option that best describes your current visa status:" was classified 'other' (the rule matched only the bare
captions "Visa status" / "Current visa status"), so its recorded sources also listed Veteran status, Race / ethnicity and Current education status. These
are pure routing tests (no browser, no model); option resolution is not touched."""
import pytest

from jobagent.filling import routing
from jobagent.filling.facts import Fact
from jobagent.tools import forms

CAPTION = 'Please select the option that best describes your current visa status:'
OPTIONS = ['Citizen or otherwise authorized to work without visa', 'Work Permit', 'Student Visa', 'Dependent Visa']
VISA = Fact('owner.visa', ['Visa status', 'Current visa status'], 'F-1 student status', 'applicant/work_authorization/Visa status / citizenship/answer/visa_status')
UNRELATED = [
    Fact('owner.veteran', ['Veteran status'], 'I prefer not to answer', 'applicant/self_identification/Veteran status/answer'),
    Fact('owner.race', ['Race / ethnicity'], 'Prefer not to answer', 'applicant/self_identification/Race / ethnicity/answer'),
    Fact('owner.education', ['Current education status'], 'Graduate student', 'applicant/education/Current education status/answer'),
    Fact('owner.nonimmigrant', ['Current nonimmigrant status'], 'F-1 post-completion status', 'applicant/employer_history/Current nonimmigrant status/answer'),
]
FACTS = [*UNRELATED, VISA]


def field(label):
    return forms.Field(1, 'combobox', label, required=True, options=list(OPTIONS))


@pytest.mark.parametrize('label', [
    CAPTION, 'Please select the option that applies to your current visa status', 'Please choose the option that describes your current visa status', 'Select your current visa status',
    'What is your current visa status?', 'Visa status', 'Current visa status',
])
def test_prompts_whose_subject_is_the_current_visa_status_are_classified_as_visa_status(label):
    assert routing.family(label) == 'visa_status'


@pytest.mark.parametrize('label', [
    'Does your visa status require sponsorship?',
    'Will you now or in the future require sponsorship for an employment visa?',
    'Have you ever held a visa status that has since expired?',
    'Please select the visa you have held in the past',
    'Please upload a copy of your current visa status document',
    'Please select your current visa status expiration date',
    'Please provide your current visa status number',
    'Please select the option that best describes your current visa status and whether you require sponsorship',
    'What is your visa status history?',
    'Please select the visa status you will need sponsorship for',
])
def test_sponsorship_history_and_document_requests_are_not_swallowed(label):
    assert routing.family(label) != 'visa_status'


@pytest.mark.parametrize('label', [CAPTION, 'Current visa status', 'What is your current visa status?'])
def test_only_the_matching_owner_visa_status_fact_is_a_candidate(label):
    f = field(label)
    assert routing.candidates(f, FACTS) == [VISA]
    assert routing.route(f, FACTS).fact_ids == [VISA.id]


def test_the_polite_caption_and_the_direct_caption_route_to_the_same_source():
    assert routing.route(field(CAPTION), FACTS).fact_ids == routing.route(field('Current visa status'), FACTS).fact_ids == [VISA.id]
    assert routing.route(field(CAPTION), FACTS).family == routing.route(field('Visa status'), FACTS).family == 'visa_status'


def test_unrelated_owner_facts_are_never_offered_for_it():
    offered = {x.id for x in routing.candidates(field(CAPTION), FACTS)}
    assert offered.isdisjoint({x.id for x in UNRELATED})


def test_without_a_visa_status_fact_nothing_is_offered():
    assert routing.candidates(field(CAPTION), UNRELATED) == []


def test_a_sponsorship_question_never_borrows_the_visa_status_fact():
    assert VISA not in routing.candidates(field('Does your visa status require sponsorship?'), FACTS)
