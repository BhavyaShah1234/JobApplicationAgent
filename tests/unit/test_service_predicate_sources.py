"""A relative, another named employer and an unfunded move each need their own owner evidence."""
import json

import pytest

from jobagent.filling import service_predicates as P
from jobagent.filling.adaptive import AdaptiveFiller
from jobagent.filling.facts import Fact, compile_facts
from jobagent.filling.planned import Mapping, Mappings, PlannedFiller, Supported
from jobagent.filling.routing import Route, binding_valid, personal_facts, resolve_routed, route
from jobagent.tools.forms import Field


FAMILY_GOV = ('D. Within the past 5 years, has a member of your Immediate Family (spouse or child ONLY) ever been an '
              'employee of a federal, state, local, municipal, provincial or quasi-governmental entity in the U.S. or '
              'any other country?')
NAMED = 'Are you currently employed or have you ever been employed by Otherfirm?'
EXPENSE = 'If you selected Yes, would you consider relocating at your own expense?'
BASE = 'If applicable, would you consider relocating for a role with Examplesoft?*'
TARGET = ('Have you ever worked at Examplesoft in any capacity, e.g., full-time/part-time employee, independent '
          'contractor or temporary worker?')
PROBE = 'Describe the weekend rota arrangement'

DECORATED = 'No, I have not been employed by Otherfirm'

HISTORY = 'applicant/employer_history/'
STATE = 'applicant/address/Current address/answer/state'
COUNTRY = 'applicant/address/Current address/answer/country'
RELATIVES = HISTORY + 'Relatives working at the company?/answer'
GOVERNMENT = HISTORY + ('Within the past 3 years, have you been a direct employee of a government entity or publicly '
                        'funded institution, including ASU?/answer')
THIS_COMPANY = HISTORY + 'Have you worked for this company before?/answer'
CONTRACTOR = HISTORY + 'Provided services to the employer as a contractor or contingent worker?/answer'
RELOCATE = 'applicant/preferences/Willing to relocate?/answer'


def profile(company='Examplesoft'):
    data = {
        'address': [{'question': 'Current address', 'answer': {'state': 'Arizona', 'country': 'United States'}}],
        'employer_history': [
            {'question': 'Have you worked for this company before?',
             'seen': ['Have you been employed by <company> in the past?', 'Have you worked at <company>?'],
             'answer': False, 'instructions': 'Yes only if the company is an employer on the resume.'},
            {'question': 'Relatives working at the company?',
             'seen': ['Do you have relatives employed by', 'related to an employee'], 'answer': False},
            {'question': 'Within the past 3 years, have you been a direct employee of a government entity or publicly '
                         'funded institution, including ASU?', 'answer': False},
            {'question': 'Provided services to the employer as a contractor or contingent worker?',
             'seen': ['Have you ever worked for us as a contractor'], 'answer': False},
        ],
        'preferences': [{'question': 'Willing to relocate?', 'seen': ['Are you willing to relocate?'], 'answer': True}],
    }
    return compile_facts(data, '') + personal_facts({'_jd': {'company': company}})


def radio(ident, label, options=('Yes', 'No'), kind='radio'):
    return Field(ident, kind, label, required=True, options=list(options), options_state='complete')


CAPTURED = [
    (radio(0, FAMILY_GOV), 'No', [STATE, COUNTRY]),
    (radio(0, NAMED, (DECORATED, 'Yes, I have been employed by Otherfirm'), 'combobox'), DECORATED,
     [THIS_COMPANY]),
    (radio(0, EXPENSE), 'Yes', [RELOCATE]),
]


def rigged(engine, facts, mappings, ask):
    """A real filler whose mapper proposes the given bindings and whose checker accepts every proposal."""
    filler = engine(facts, ask, model=object())

    def invoke(schema, messages, **_):
        if schema is Mappings:
            return Mappings(mappings=mappings(filler))
        assert schema is Supported
        request = json.loads(messages[1].content)
        return Supported(supported_ids=[p['field']['id'] for p in request['proposals']])

    filler.invoke = invoke
    return filler


@pytest.mark.parametrize('engine', [PlannedFiller, AdaptiveFiller])
@pytest.mark.parametrize('field,value,borrowed', CAPTURED, ids=['family', 'named', 'expense'])
def test_captured_predicates_ask_even_when_both_models_accept_unrelated_facts(engine, field, value, borrowed):
    facts = profile()
    assert set(borrowed) <= {x.id for x in facts}
    asked = []

    def ask(questions):
        asked.extend(q['label'] for q in questions)
        return {}

    # The probe keeps the mapper running, so the rigged proposal for the boundary question is really offered.
    filler = rigged(engine, facts, lambda _: [Mapping(field_id=0, value=value, fact_ids=borrowed)], ask)
    decision = filler.plan([field, Field(1, 'text', PROBE, required=True)])[0]
    assert decision.value is None and field.label in asked
    assert not binding_valid(field, [x for x in facts if x.id in borrowed], value, route(field, facts))


@pytest.mark.parametrize('engine', [PlannedFiller, AdaptiveFiller])
@pytest.mark.parametrize('field,value', [(f, v) for f, v, _ in CAPTURED], ids=['family', 'named', 'expense'])
@pytest.mark.parametrize('ident', ['learned:any:exact', 'application.answer.1'])
def test_an_exact_saved_owner_answer_is_reused_without_asking(engine, field, value, ident):
    exact = Fact(ident, [field.label], value, ident)
    filler = engine([*profile(), exact], lambda questions: pytest.fail(str(questions)))
    decision = filler.plan([field])[0]
    assert decision.value == value and decision.fact_id == ident


@pytest.mark.parametrize('label,saved', [
    (FAMILY_GOV, FAMILY_GOV.replace('past 5 years', 'past 3 years')),
    (FAMILY_GOV, FAMILY_GOV.replace('spouse or child ONLY', 'parent or sibling')),
    (FAMILY_GOV, 'Current or former government employee?'),
    (NAMED, 'Have you ever been employed by Thirdfirm?'),
    (NAMED, 'Are you currently employed by Otherfirm?'),
    (EXPENSE, 'Would you consider relocating for this role?'),
])
def test_a_different_actor_window_employer_or_cost_is_not_equivalent(label, saved):
    field = radio(0, label)
    fact = Fact('saved', [saved], 'No', 'learned:any:saved')
    assert resolve_routed(field, [fact]).value is None
    assert not binding_valid(field, [fact], 'No', route(field, [fact]))


@pytest.mark.parametrize('engine', [PlannedFiller, AdaptiveFiller])
def test_standing_this_employer_history_still_answers_a_question_naming_the_target(engine):
    facts = profile()
    field = radio(0, TARGET)
    found = route(field, facts)
    assert found.family == P.CURRENT_TARGET
    assert set(found.fact_ids) == {THIS_COMPANY, CONTRACTOR}
    filler = rigged(engine, facts, lambda _: [Mapping(field_id=0, value='No', fact_ids=[THIS_COMPANY, CONTRACTOR])],
                    lambda questions: pytest.fail(str(questions)))
    assert filler.plan([field])[0].value == 'No'


@pytest.mark.parametrize('label,company', [
    (NAMED, 'Examplesoft'),
    ('Have you ever worked for Examplesoft or Otherfirm?', 'Examplesoft'),
    (TARGET, ''),
])
def test_standing_history_does_not_cover_another_or_an_unidentified_employer(label, company):
    facts = profile(company)
    field = radio(0, label)
    assert route(field, facts).family == P.NAMED_EMPLOYER
    assert resolve_routed(field, facts).value is None
    assert not binding_valid(field, [x for x in facts if x.id == THIS_COMPANY], 'No', route(field, facts))


def test_a_source_quote_without_owner_facts_cannot_answer_target_history():
    quote = 'Software engineer at a different business.'
    asked = []
    filler = rigged(PlannedFiller, personal_facts({'_jd': {'company': 'Examplesoft'}}),
                    lambda _: [Mapping(field_id=0, value='No', source='resume', quote=quote)],
                    lambda questions: asked.extend(questions) or {})
    filler.narrative_sources = {'resume': quote}
    assert filler.plan([radio(0, TARGET)])[0].value is None and len(asked) == 1


@pytest.mark.parametrize('engine', [PlannedFiller, AdaptiveFiller])
def test_a_live_relocation_reply_leads_to_a_second_question_about_own_expense(engine):
    base = radio(0, BASE, kind='combobox')
    followup = radio(1, EXPENSE)
    probe = Field(2, 'text', PROBE, required=True)
    batches = []

    def ask(questions):
        batches.append([q['label'] for q in questions])
        replies = {BASE: 'Yes', EXPENSE: 'No'}
        return {str(q['id']): replies[q['label']] for q in questions if q['label'] in replies}

    def borrow(filler):
        return [Mapping(field_id=1, value='Yes', fact_ids=list(filler.session_facts))] if filler.session_facts else []

    filler = rigged(engine, profile(), borrow, ask)
    first = filler.plan([base])[0]
    assert first.value == 'Yes' and first.source == 'human'
    second = filler.plan([base, followup, probe])
    assert EXPENSE in batches[-1] and BASE not in batches[-1] and len(batches) == 2
    assert second[0].value == 'Yes' and second[0].source == 'human'
    assert second[1].value == 'No' and second[1].source == 'human'
    assert second[1].fact_id != second[0].fact_id


def test_model_reuse_of_another_questions_human_reply_is_not_labelled_a_human_reply():
    asked_first = Field(0, 'text', 'Which weekend rota pattern suits you?', required=True)
    reworded = Field(1, 'text', 'Select the weekend rota pattern for this team', required=True)

    def borrow(filler):
        return [Mapping(field_id=1, value='Alternate weekends', fact_ids=list(filler.session_facts))]

    def ask(questions):
        assert [q['id'] for q in questions] == [0]
        return {'0': 'Alternate weekends'}

    filler = rigged(PlannedFiller, [], borrow, ask)
    direct = filler.plan([asked_first])[0]
    assert direct.source == 'human'
    derived = filler.plan([reworded])[1]
    assert derived.value == 'Alternate weekends' and derived.fact_id == direct.fact_id
    assert derived.source == 'model-mapped:human'


@pytest.mark.parametrize('value,accepted', [
    ('No', False), ('No, I have not done that', False), ('Yes - I have', False), ('No preference', True),
])
def test_a_decorated_boolean_cannot_borrow_a_typed_neighbour(value, accepted):
    field = radio(0, 'Have you operated a forklift?', (value, 'Other'))
    neighbour = Fact('government', ['Current or former government employee?'], 'No', 'applicant/history')
    assert binding_valid(field, [neighbour], value, Route(0, 'other', ['owner'], [neighbour.id])) is accepted


def test_an_ordinary_unclassified_skill_boolean_keeps_its_supporting_fact():
    field = radio(0, 'Have you used a torque wrench on assembly lines?')
    fact = Fact('torque', ['Torque wrench assembly experience'], 'Yes', 'applicant/experience')
    filler = rigged(PlannedFiller, [fact], lambda _: [Mapping(field_id=0, value='Yes', fact_ids=['torque'])],
                    lambda questions: pytest.fail(str(questions)))
    assert filler.plan([field])[0].value == 'Yes'


@pytest.mark.parametrize('label,expected', [
    ('Are you able to relocate without relocation assistance?', P.OWN_EXPENSE),
    ('Relocation assistance is not provided. Will you move for this role?', P.OWN_EXPENSE),
    ('Is any member of your immediate family currently employed by a government entity?', P.FAMILY_GOVERNMENT),
    ('Are you married to a government employee?', P.FAMILY_GOVERNMENT),
    ('Are you a previous Employee of PayPal or any of its subsidiaries? *', P.NAMED_EMPLOYER),
    ('Did you ever work for Otherfirm?', P.NAMED_EMPLOYER),
    ('Are you willing to relocate?', None),
    ('Have you worked with Python before?', None),
    ('Are you comfortable working at Austin?', None),
    ('Have you been employed by this company before?', None),
    ('Have you worked at <company>?', None),
    ('Do you have relatives employed by this company or one of its customers?', None),
    ('Have you ever been an employee of the U.S. Federal Government?', None),
])
def test_boundaries_are_recognised_by_actor_employer_and_cost(label, expected):
    assert P.classify(label) == expected


@pytest.mark.parametrize('label', [
    'Have you ever worked for Examplesoft or otherfirm?',
    'Are you currently employed or have you ever been employed by otherfirm?',
])
def test_lowercase_other_employer_cannot_inherit_current_target_policy(label):
    facts = profile()
    field = radio(0, label)
    assert route(field, facts).family == P.NAMED_EMPLOYER
    assert resolve_routed(field, facts).value is None


def test_adaptive_model_render_preserves_the_original_human_literal():
    field = radio(0, 'Which weekend rota pattern suits you?',
                  ('Every other weekend', 'Every weekend'), 'combobox')
    batches = []

    def ask(questions):
        batches.append(questions)
        return {'0': 'Alternate weekends'}

    def render(filler):
        return [Mapping(field_id=0, value='Every other weekend', fact_ids=list(filler.session_facts))] if filler.session_facts else []

    filler = rigged(AdaptiveFiller, [], render, ask)
    initial = filler.plan([field])[0]
    assert initial.value is None  # the human's wording is not an offered label yet
    original = initial.fact_id
    assert filler.session_facts[original].value == 'Alternate weekends'
    rendered = filler.plan([field])[0]
    assert rendered.value == 'Every other weekend'
    assert rendered.source == 'model-mapped:human'
    assert rendered.fact_id == original
    assert filler.session_facts[original].value == 'Alternate weekends'
    assert len(batches) == 1


def test_target_history_excludes_sponsorship_and_policy_aliases():
    sponsor = Fact('sponsor', ['Will you in the future require sponsorship for employment visa status?',
                             'Will you require sponsorship to work for our company?'], 'True', 'applicant/work_authorization')
    policy = Fact('policy', ["Acknowledgement of the employer's AI policy for interviewers",
                           "I agree to the employer's AI policy for its hiring work"], 'True', 'applicant/acknowledgements')
    facts = [*profile(), sponsor, policy]
    field = radio(0, TARGET)
    routed = route(field, facts)
    assert routed.family == P.CURRENT_TARGET
    assert set(routed.fact_ids) == {THIS_COMPANY, CONTRACTOR}
    asked = []
    filler = rigged(PlannedFiller, facts,
                    lambda _: [Mapping(field_id=0, value='Yes', fact_ids=['sponsor', 'policy'])],
                    lambda questions: asked.extend(questions) or {})
    assert filler.plan([field])[0].value is None
    assert asked and asked[0]['label'] == TARGET
