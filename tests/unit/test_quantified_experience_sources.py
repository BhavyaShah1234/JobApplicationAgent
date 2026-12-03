"""A per-technology duration ("How many months of experience do you have in X?") needs a source about THAT technology and unit.

Captured SAP screening run (sap-screening-cb6171f-fresh0550): ten optional month counts (36 x7, 12 x3) were bound to a generic "Years of relevant
experience" fact and an unrelated volunteering fact. `family()` only recognised "years", so month questions fell into the unclassified family where
`same_qualification` is always true and `binding_valid` accepts any candidate fact. These tests state the intended rule and are written to FAIL on
that behaviour; they are pure routing tests (no browser, no model)."""
import pytest

from jobagent.filling import routing
from jobagent.filling.facts import Fact
from jobagent.tools import forms

SAP_LABELS = [      # all ten month questions of the captured run, in page order
    'How many months of experience do you have in Java Technologies including JavaScript, Algorithms and Data Structures?',
    'How many months of experience do you have in HTML, CSS, JSP, JSF, DWR, UI5, and Figma?',
    'How many months of experience do you have in Blob storage technologies including Azure blob storage?',
    'How many months of experience do you have in Containerization and orchestration technologies with Docker and Kubernetes?',
    'How many months of experience do you have in Operation systems including Linux, bash, and Apache tomcat server?',
    'How many months of experience do you have in CI/CD pipeline automation using Jenkins, build tools including Maven and Gradle, and artifact management with JFrog Artifactory?',
    'How many months of experience do you have in Building APIs with OData, REST and Akamai API security?',
    'How many months of experience do you have in Performance monitoring and testing with Splunk and JMeter, and ITSM management and data analysis using ServiceNow?',
    'How many months of experience do you have in Building services on SAP BTP (Business Technology Platform)?',
    'How many months of experience do you have in Integrating data with SAP BDC (Business Data Cloud)?',
]
DOCKER = SAP_LABELS[3]
GENERIC_YEARS = Fact('owner.years', ['Years of relevant experience'], '5', 'applicant/experience/Years of relevant experience/answer')
VOLUNTEERING = Fact('owner.volunteering', ['Experience working or volunteering with Christian churches or non-profits'], 'Yes',
                    'applicant/volunteering/Experience working or volunteering with Christian churches or non-profits/answer')


def field(label, kind='text'):
    return forms.Field(1, kind, label, required=False)


@pytest.mark.parametrize('label', SAP_LABELS)
def test_month_duration_questions_are_experience_quantities(label):
    assert routing.family(label) == 'experience_years'


@pytest.mark.parametrize('label', ['How many months notice do you need to give your current employer?',
                                   'How many months have you lived at your current address?'])
def test_an_ordinary_months_question_is_not_swept_into_the_experience_family(label):
    assert routing.family(label) != 'experience_years'


@pytest.mark.parametrize('label', SAP_LABELS)
def test_no_generic_or_unrelated_fact_is_a_candidate_for_a_technology_duration(label):
    f = field(label)
    assert routing.candidates(f, [GENERIC_YEARS, VOLUNTEERING]) == []
    assert routing.route(f, [GENERIC_YEARS, VOLUNTEERING]).fact_ids == []


@pytest.mark.parametrize('alias,expected', [
    ('Months of experience with Docker and Kubernetes', False),                 # a different wording of the same technology still must match its signature
    (DOCKER, True),                                                             # the exact same question (owner answer, saved private-test answer)
    ('How many months of experience do you have in Containerization and orchestration technologies with Docker and Kubernetes?', True),
    ('How many years of experience do you have in Containerization and orchestration technologies with Docker and Kubernetes?', False),   # unit differs: no silent conversion
    ('Years of relevant experience', False),
    ('Experience working or volunteering with Christian churches or non-profits', False),
    ('How many months of experience do you have in Java Technologies including JavaScript, Algorithms and Data Structures?', False),       # another technology
])
def test_only_the_same_technology_in_the_same_unit_supports_a_duration(alias, expected):
    fact = Fact('f', [alias], '30', 'applicant/x')
    assert routing.same_qualification(field(DOCKER), fact) is expected


def test_an_overall_months_question_accepts_an_overall_months_fact_and_refuses_an_overall_years_fact():
    overall = field('How many months of relevant experience do you have in total?')
    assert routing.same_qualification(overall, Fact('m', ['Months of relevant experience'], '60', 'applicant/x')) is True
    assert routing.same_qualification(overall, GENERIC_YEARS) is False


def test_an_exact_same_question_answer_is_a_candidate():
    f = field(DOCKER)
    exact = Fact('application.answer.4', [DOCKER], '30', 'human')
    assert exact in routing.candidates(f, [GENERIC_YEARS, VOLUNTEERING, exact])


def test_the_model_cannot_cite_the_wrong_facts_or_an_unsupported_number():
    f = field(DOCKER)
    exact = Fact('application.answer.4', [DOCKER], '30', 'human')
    bad_route = routing.Route(f.id, 'experience_years', ['owner', 'learned'], [GENERIC_YEARS.id, VOLUNTEERING.id])
    assert routing.binding_valid(f, [GENERIC_YEARS, VOLUNTEERING], '36', bad_route) is False
    good_route = routing.Route(f.id, 'experience_years', ['owner', 'learned'], [exact.id])
    assert routing.binding_valid(f, [exact], '30', good_route) is True
    assert routing.binding_valid(f, [exact], '36', good_route) is False        # a number no bound fact states


DOCKER_YEARS = 'How many years of experience do you have in Containerization and orchestration technologies with Docker and Kubernetes?'


def route_for(f, *facts):
    return routing.Route(f.id, 'experience_years', ['owner', 'learned'], [x.id for x in facts])


def test_one_alias_must_match_both_the_subject_and_the_unit_not_one_criterion_per_alias():
    mixed = Fact('mixed', [DOCKER_YEARS, 'Months of relevant experience'], '30', 'applicant/x')     # right subject/wrong unit + wrong subject/right unit
    assert routing.same_qualification(field(DOCKER), mixed) is False
    assert routing.same_qualification(field(DOCKER_YEARS), mixed) is True                          # the same fact does serve its own years question
    both = Fact('both', [DOCKER_YEARS, DOCKER], '30', 'applicant/x')                                # one alias per unit, each complete: fine
    assert routing.same_qualification(field(DOCKER), both) is True


def test_established_generic_years_handling_is_unchanged():
    overall = field('How many years of experience do you have?')
    assert routing.family(overall.label) == 'experience_years'
    assert routing.same_qualification(overall, GENERIC_YEARS) is True
    legacy = Fact('legacy', ['Relevant experience'], '5', 'applicant/x')                           # an alias without a unit keeps its years meaning
    assert routing.same_qualification(overall, legacy) is True
    assert routing.same_qualification(field('How many months of relevant experience do you have in total?'), legacy) is False
    assert routing.binding_valid(overall, [GENERIC_YEARS], '5', route_for(overall, GENERIC_YEARS)) is True
    assert routing.binding_valid(overall, [GENERIC_YEARS], '9', route_for(overall, GENERIC_YEARS)) is False


@pytest.mark.parametrize('value,expected', [('30', True), ('30 months', True), ('36', False), ('12', False), ('30 or 36', False)])
def test_a_typed_duration_must_be_stated_by_a_bound_fact(value, expected):
    f = field(DOCKER)
    exact = Fact('application.answer.4', [DOCKER], '30', 'human')
    assert routing.binding_valid(f, [exact], value, route_for(f, exact)) is expected


@pytest.mark.parametrize('value,expected', [('4', True), ('4.6', True), ('7', False)])
def test_whole_year_completion_of_a_decimal_fact_is_still_supported(value, expected):
    f = field(DOCKER_YEARS)
    stated = Fact('owner.docker', [DOCKER_YEARS], '4.6', 'applicant/x')
    assert routing.binding_valid(f, [stated], value, route_for(f, stated)) is expected


def test_a_range_option_chosen_from_a_stated_number_is_not_rejected_as_an_unstated_number():
    f = forms.Field(1, 'select', DOCKER_YEARS, options=['0-1 years', '2-4 years', '5+ years'])
    stated = Fact('owner.docker', [DOCKER_YEARS], '4', 'applicant/x')
    assert routing.binding_valid(f, [stated], '2-4 years', route_for(f, stated)) is True


def test_a_mixed_set_of_cited_facts_is_refused_even_when_one_of_them_fits():
    f = field(DOCKER)
    exact = Fact('application.answer.4', [DOCKER], '30', 'human')
    assert routing.binding_valid(f, [exact, GENERIC_YEARS], '30', route_for(f, exact, GENERIC_YEARS)) is False
    assert routing.binding_valid(f, [], '30', route_for(f)) is False


@pytest.mark.parametrize('value', ['4.1', '4.9', '5', 'dozens'])
def test_a_shared_integer_part_does_not_authorize_a_different_duration(value):
    f=field(DOCKER_YEARS)
    stated=Fact('owner.docker',[DOCKER_YEARS],'4.6','applicant/x')
    assert routing.binding_valid(f,[stated],value,route_for(f,stated)) is False


@pytest.mark.parametrize('value,expected', [('0-1 years',False),('2-4 years',True),('5+ years',False)])
def test_a_duration_option_must_actually_contain_the_bound_amount(value,expected):
    f=forms.Field(1,'select',DOCKER_YEARS,options=['0-1 years','2-4 years','5+ years'])
    stated=Fact('owner.docker',[DOCKER_YEARS],'4','applicant/x')
    assert routing.binding_valid(f,[stated],value,route_for(f,stated)) is expected


def test_over_a_threshold_does_not_include_the_threshold_itself():
    f=forms.Field(1,'select',DOCKER_YEARS,options=['Over 4 years','4 years'])
    stated=Fact('owner.docker',[DOCKER_YEARS],'4','applicant/x')
    assert not routing.binding_valid(f,[stated],'Over 4 years',route_for(f,stated))
    assert routing.binding_valid(f,[stated],'4 years',route_for(f,stated))


def test_a_model_cannot_change_the_sign_of_a_stated_duration():
    f=field(DOCKER_YEARS)
    stated=Fact('owner.docker',[DOCKER_YEARS],'4','applicant/x')
    assert not routing.binding_valid(f,[stated],'-4',route_for(f,stated))


def test_a_contradictory_explicit_unit_in_the_fact_value_is_not_silently_relabelled():
    f=field(DOCKER)
    stated=Fact('owner.docker',[DOCKER],'3 years','applicant/x')
    assert not routing.binding_valid(f,[stated],'3',route_for(f,stated))


@pytest.mark.parametrize('value', ['30 days','30 weeks','over 30','30+','less than 30'])
def test_a_model_cannot_change_a_stated_duration_qualifier(value):
    f=field(DOCKER)
    stated=Fact('owner.docker',[DOCKER],'30','applicant/x')
    assert not routing.binding_valid(f,[stated],value,route_for(f,stated))


def test_direct_resolution_refuses_a_value_with_a_conflicting_unit():
    f=field(DOCKER)
    stated=Fact('owner.docker',[DOCKER],'3 years','applicant/x')
    decision=routing.resolve_routed(f,[stated])
    assert decision is None or decision.value is None


def test_exact_saved_threshold_option_remains_usable():
    f=forms.Field(1,'select',DOCKER_YEARS,options=['0-1 years','Over 5 years'])
    stated=Fact('application.answer.7',[DOCKER_YEARS],'Over 5 years','human')
    assert routing.binding_valid(f,[stated],'Over 5 years',route_for(f,stated))


def test_numeric_range_matching_cannot_authorize_a_negated_option():
    f=forms.Field(1,'select',DOCKER_YEARS,options=['No, I do not have 3+ years','3+ years'])
    stated=Fact('owner.docker',[DOCKER_YEARS],'5','applicant/x')
    assert not routing.binding_valid(f,[stated],f.options[0],route_for(f,stated))


@pytest.mark.parametrize('label', ['Which year did you start your first experience?',
    'Which month did your relevant experience begin?',
    'In the past 12 months have you had any experience with Docker?'])
def test_non_duration_questions_are_not_experience_quantities(label):
    assert routing.family(label)!='experience_years'



def test_month_counts_do_not_inherit_completed_whole_year_rounding():
    f=forms.Field(1,'select',DOCKER,options=['30','31'])
    stated=Fact('owner.docker',[DOCKER],'30.5','applicant/x')
    assert not routing.binding_valid(f,[stated],'30',route_for(f,stated))
