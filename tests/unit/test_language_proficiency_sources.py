"""A language's name is not evidence of how well it is spoken.

The captured SmartRecruiters caption was answered "Fluent" while citing only the saved language NAME. The answer
happened to match the profile's reading/writing/speaking levels, which neither the mapper nor the checker was shown.
Expected levels below are independent of any model: the stand-in model claims "Fluent" and accepts its own claim.
"""
import json

import pytest

from jobagent.filling.facts import Fact, compile_facts
from jobagent.filling.planned import Mapping, Mappings, PlannedFiller, Supported
from jobagent.filling.routing import Route, binding_valid, resolve_routed, route
from jobagent.tools import forms
from test_filling_strategy import world  # noqa: F401

CAPTION = ("SAP's language is English and we therefore require a certain level of English language proficiency from our "
           'Employees. Please rate your proficiency level.')
FAMILY = 'language_proficiency'
ROW = 'applicant/experience/Languages/answer/{}'


def row(language='English', reading='Fluent', writing=None, speaking=None, **extra):
    return {'language': language, 'native': False, 'reading': reading, 'writing': writing or reading,
            'speaking': speaking or reading, **extra}


def profile(*rows):
    return compile_facts({'experience': [{'question': 'Languages', 'answer': list(rows)}]}, '')


def question(label=CAPTION, kind='combobox', **extra):
    if kind in ('select', 'combobox', 'radio', 'buttons'):
        extra.setdefault('options', ['Basic', 'Beginner', 'Intermediate', 'Fluent', 'Native'])
        extra.setdefault('options_state', 'complete')
    return forms.Field(id=0, kind=kind, label=label, section=extra.pop('section', 'Preliminary questions'),
                       required=True, **extra)


def claims(value='Fluent', fact_id=ROW.format(0) + '/language', **extra):
    """A mapper that asserts ``value`` and a checker that supports whatever it is shown."""
    seen = []

    def invoke(schema, messages, **_):
        request = json.loads(messages[1].content)
        seen.append(schema)
        if schema is Supported:
            return Supported(supported_ids=[p['field']['id'] for p in request['proposals']])
        return Mappings(mappings=[Mapping(field_id=asked['id'], fact_id=fact_id, value=value, **extra)
                                  for asked in request['fields']])

    return invoke, seen


def plan(facts, field, invoke, **options):
    asked = []

    def ask(questions):
        asked.append(questions)
        return {}

    filler = PlannedFiller(facts, ask, model=object(), **options)
    filler.invoke = invoke
    return filler.plan([field])[0], asked


def test_the_captured_caption_cites_the_whole_language_row():
    facts = profile(row())
    field = question()
    routed = route(field, facts)
    assert routed.family == FAMILY and routed.fact_ids == [ROW.format(0)]
    decision = resolve_routed(field, facts, routed)
    assert (decision.value, decision.fact_id, decision.source) == ('Fluent', ROW.format(0), ROW.format(0))
    bound = [f for f in facts if f.id == decision.fact_id]
    assert json.loads(bound[0].value)['speaking'] == 'Fluent'
    assert binding_valid(field, bound, 'Fluent', routed)
    assert not binding_valid(field, bound, 'Native', routed)


@pytest.mark.parametrize('level', ['Beginner', 'Intermediate', 'Native'])
def test_the_saved_level_wins_over_a_model_claim(level):
    invoke, _ = claims('Fluent')
    decision, asked = plan(profile(row(reading=level)), question(), invoke)
    assert decision.value == level and decision.fact_id == ROW.format(0) and not asked


@pytest.mark.parametrize('saved', [
    {'language': 'English', 'native': False},
    {'language': 'English', 'native': True},
    {'language': 'English', 'reading': 'Fluent', 'writing': 'Fluent'},
    row(writing='Intermediate'),
])
def test_a_name_or_incomplete_or_mixed_levels_ask_even_when_the_model_says_fluent(saved):
    facts = profile(saved)
    field = question()
    invoke, _ = claims('Fluent')
    decision, asked = plan(facts, field, invoke)
    assert decision.value is None and len(asked) == 1
    routed = route(field, facts)
    name = [f for f in facts if f.id == ROW.format(0) + '/language']
    assert not binding_valid(field, name, 'Fluent', routed)
    # Even a route that offered the name leaf cannot turn it into a level.
    assert not binding_valid(field, name, 'Fluent', Route(0, FAMILY, ['owner'], [name[0].id]))
    assert not binding_valid(field, [f for f in facts if f.id == ROW.format(0)], 'Fluent', routed)


def test_each_question_binds_only_the_named_language():
    facts = profile(row('English', 'Basic'), row('French', 'Fluent'))
    english = resolve_routed(question('Please rate your English proficiency.'), facts)
    french = resolve_routed(question('What is your level of French?'), facts)
    assert (english.value, english.fact_id) == ('Basic', ROW.format(0))
    assert (french.value, french.fact_id) == ('Fluent', ROW.format(1))
    both = question('Please rate your proficiency in English and French.')
    assert route(both, facts).fact_ids == [ROW.format(0), ROW.format(1)]
    assert resolve_routed(both, facts).value is None


@pytest.mark.parametrize('label', [
    'Please rate your German language proficiency.',
    'Please rate your proficiency in English and German.',
    'Language proficiency',
    'Rate your proficiency in a language other than English.',
])
def test_a_language_without_a_saved_row_is_asked(label):
    facts = profile(row())
    field = question(label)
    assert route(field, facts).family == FAMILY
    assert resolve_routed(field, facts).value is None
    invoke, _ = claims('Fluent', ROW.format(0))
    decision, asked = plan(facts, field, invoke)
    assert decision.value is None and len(asked) == 1


def test_conflicting_duplicate_rows_ask_and_agreeing_ones_are_cited_together():
    field = question()
    assert resolve_routed(field, profile(row(), row(reading='Beginner'))).value is None
    facts = profile(row(), row())
    decision = resolve_routed(field, facts)
    assert decision.value == 'Fluent' and decision.fact_id == ROW.format(0) + ',' + ROW.format(1)
    routed = route(field, facts)
    assert not binding_valid(field, [f for f in facts if f.id == ROW.format(0)], 'Fluent', routed)


@pytest.mark.parametrize('label,expected', [
    ('How would you rate your spoken English?', 'Intermediate'),
    ('English reading proficiency', 'Fluent'),
    ('English writing proficiency', 'Basic'),
    ('Rate your written and spoken English proficiency.', None),
    ('Rate your English listening proficiency.', None),
    ('Overall English proficiency', None),
])
def test_a_specific_skill_uses_that_property(label, expected):
    facts = profile(row(reading='Fluent', writing='Basic', speaking='Intermediate'))
    decision = resolve_routed(question(label), facts)
    assert decision.value == expected
    assert decision.fact_id == ROW.format(0)


@pytest.mark.parametrize('label,kind,options,expected', [
    (CAPTION, 'select', ['Beginner', 'Fluent', 'Native'], 'Fluent'),
    (CAPTION, 'select', ['Beginner', 'Fluent (C1-C2)', 'Native'], 'Fluent (C1-C2)'),
    (CAPTION, 'select', ['A1', 'B2', 'C1', 'C2'], None),
    (CAPTION, 'select', ['Fluent - written', 'Fluent - spoken'], None),
    ('Are you fluent in English?', 'radio', ['Yes', 'No'], None),
])
def test_only_an_offered_rendering_of_the_saved_level_is_selected(label, kind, options, expected):
    facts = profile(row())
    field = question(label, kind, options=options, options_state='complete')
    assert resolve_routed(field, facts).value == expected
    if expected is None:
        routed = route(field, facts)
        bound = [f for f in facts if f.id == ROW.format(0)]
        assert not any(binding_valid(field, bound, option, routed) for option in options)


@pytest.mark.parametrize('unbound', [False, True])
def test_a_model_cannot_rank_a_partial_catalogue(unbound):
    facts = profile(row())
    field = question(options=['Elementary', 'Advanced'], options_state='partial')
    extra = {'fact_id': None, 'source': 'resume', 'quote': 'Advanced'} if unbound else {'fact_id': ROW.format(0)}
    invoke, seen = claims('Advanced', **extra)
    decision, _ = plan(facts, field, invoke, narrative_sources={'resume': 'Advanced'})
    assert Mappings in seen                                         # the rendering stage really was offered the claim
    assert decision.value == 'Fluent' and decision.fact_id == ROW.format(0)


@pytest.mark.parametrize('label,kind,section', [
    ('Preferred language', 'select', 'Preliminary questions'),
    ('Language', 'select', 'Preliminary questions'),
    ('Language Skill(s) (Check all that apply)', 'checkboxes', 'Preliminary questions'),
    ('Rate your proficiency in programming languages.', 'select', 'Preliminary questions'),
    ('Rate your English programming language proficiency.', 'select', 'Preliminary questions'),
    ('Are you proficient in the technical skills for this English-speaking role?', 'radio', 'Preliminary questions'),
    ('How many years of experience do you have teaching English proficiency?', 'text', 'Preliminary questions'),
    ('English proficiency', 'select', 'Reference 1'),
])
def test_other_language_questions_keep_their_own_routing(label, kind, section):
    assert route(question(label, kind, section=section), profile(row())).family != FAMILY


def test_an_answer_saved_for_this_question_keeps_precedence_within_its_scope():
    saved = Fact('learned:sap:proficiency', [CAPTION], 'Intermediate', 'learned:sap:proficiency')
    invoke, _ = claims('Fluent')
    decision, asked = plan([*profile(row()), saved], question(), invoke)
    assert (decision.value, decision.fact_id) == ('Intermediate', saved.id) and not asked
    elsewhere = Fact(saved.id, [CAPTION], 'Intermediate', saved.source, section='Another application section')
    decision, _ = plan([*profile(row()), elsewhere], question(), invoke)
    assert (decision.value, decision.fact_id) == ('Fluent', ROW.format(0))


@pytest.mark.browser
def test_the_planned_filler_selects_the_saved_level_without_trusting_the_model(world):  # noqa: F811
    options = ''.join(f'<option>{level}</option>' for level in ('Beginner', 'Intermediate', 'Fluent'))
    world.setup(f'<h1>Application</h1><label for=level>{CAPTION}</label><select id=level required>'
                f'<option value="" disabled selected>Select...</option>{options}</select>'
                '<button type=button onclick="window.submitted=true">Submit</button><script>window.submitted=false</script>')
    world.page.goto('https://fixture.test/apply')
    invoke, _ = claims('Fluent')
    filler = PlannedFiller(profile(row(reading='Intermediate')), lambda asked: pytest.fail(f'unexpected: {asked}'),
                           model=object())
    filler.invoke = invoke
    result = filler.fill(world.page)
    assert result['state'] == 'review', result['blockers']
    assert world.page.locator('#level').input_value() == 'Intermediate'
    assert world.page.evaluate('window.submitted') is False


@pytest.mark.parametrize('label', [
    'Please rate your proficiency in English and german.',
    'Please rate your proficiency in english / german.',
    'Rate your English and german proficiency.',
])
def test_an_unsaved_second_language_is_not_hidden_by_lowercase(label):
    field = question(label)
    facts = profile(row())
    decision, asked = plan(facts, field, claims('Fluent', ROW.format(0))[0])
    assert decision.value is None and asked


def test_a_document_caption_or_unparsed_sheet_mention_cannot_override_owner_levels():
    for unrelated in [
        Fact('resume.note', [CAPTION], 'Fluent', 'resume', authority='document'),
        Fact('application.answers', [], 'Mentioned but unanswered: ' + CAPTION, 'answers.md', record=True),
    ]:
        facts = [*profile(row(reading='Beginner')), unrelated]
        routed = route(question(), facts)
        assert routed.family == FAMILY
        decision, asked = plan(facts, question(), claims()[0])
        assert decision.value == 'Beginner' and decision.fact_id == ROW.format(0) and not asked


def test_a_parsed_exact_answer_sheet_value_keeps_precedence():
    from jobagent.filling.routing import answer_sheet_facts
    facts = [*profile(row()), *answer_sheet_facts(f'| 1 | {CAPTION} | Intermediate |')]
    decision, asked = plan(facts, question(), claims()[0])
    assert decision.value == 'Intermediate' and decision.fact_id.startswith('application.answer.') and not asked


@pytest.mark.parametrize('label,section', [
    ("Rate your manager's English proficiency", 'Preliminary questions'),
    ('English proficiency', 'Emergency contact'),
])
def test_a_third_party_cannot_borrow_the_applicants_language_level(label, section):
    assert route(question(label, section=section), profile(row())).family != FAMILY
