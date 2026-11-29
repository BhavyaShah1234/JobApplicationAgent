"""CC-305's generic caption must not hide the current nondisclosure preference."""
import pytest

from jobagent.filling.facts import compile_facts, Fact
from jobagent.filling.routing import field_family, resolve_routed
from jobagent.tools import forms
from jobagent.steps import apply
from test_filling_strategy import world, SourceModel

OPTIONS = ['Yes, I have a disability, or have had one in the past',
           'No, I do not have a disability and have not had one in the past',
           'I do not want to answer']
LABEL = 'Please check one of the boxes below: *'
SECTION = 'How do you know if you have a disability?'


def test_offered_cc305_status_options_disambiguate_the_generic_caption():
    f = forms.Field(0, 'checkboxes', LABEL, section=SECTION, options=OPTIONS, required=True)
    assert field_family(f) == 'disability'
    facts = compile_facts({'privacy': [{'question': 'Disability status', 'answer': 'Prefer not to say'}]}, '')
    facts.append(Fact('learned:intel:old', [LABEL], OPTIONS[1], 'learned:intel:old'))
    decision = resolve_routed(f, facts)
    assert decision.value == OPTIONS[2]
    assert decision.source.startswith('applicant/')


@pytest.mark.parametrize('label,kind,options', [
    ('Can you perform the essential functions with or without reasonable accommodation?', 'radio', ['Yes', 'No']),
    ('Name *', 'text', []),
    (LABEL, 'checkboxes', ['I agree', 'I do not want to answer']),
    (LABEL, 'checkboxes', ['Yes', 'No', 'I do not want to answer']),
])
def test_disability_section_alone_does_not_turn_unrelated_fields_into_status(label, kind, options):
    f = forms.Field(0, kind, label, section=SECTION, options=options)
    assert field_family(f) != 'disability'


@pytest.mark.parametrize('strategy', ['experimental', 'adaptive'])
def test_native_cc305_replaces_a_stale_learned_answer_with_current_privacy(world, strategy):
    world.data['privacy'] = [{'question': 'Disability status', 'answer': 'Prefer not to say'}]
    from jobagent.tools import learned
    learned.add(LABEL, OPTIONS, OPTIONS[1], 'fixture', 'fixture.test')
    world.setup('<h1>Self Identify</h1><h2>'+SECTION+'</h2><fieldset><legend>'+LABEL+'</legend>' +
        ''.join('<label><input type=checkbox name=status '+('checked' if i==1 else '')+'>'+o+'</label>'
                for i,o in enumerate(OPTIONS)) + '</fieldset><button>Submit Application</button>')
    result = apply.run(world.page, world.job, 'fixture', model=SourceModel(), filling_strategy=strategy, log=lambda _: None)
    assert result['state'] == 'review', result.get('blockers')
    assert [world.page.locator('input').nth(i).is_checked() for i in range(3)] == [False, False, True]


@pytest.mark.parametrize('source,expected', [('learned', OPTIONS[2]), ('human', OPTIONS[1])])
def test_original_policy_refreshes_stale_learned_privacy_but_preserves_a_fresh_human_reply(source, expected):
    field = forms.Field(0, 'checkboxes', LABEL, section=SECTION, options=OPTIONS, required=True)
    ctx = {'_applicant': {'privacy': [{'question': 'Disability status', 'answer': 'Prefer not to say'}]},
           '_jd': {'company': 'Fixture'}, 'REFERRAL': {}}
    answers = {0: apply.Answer(id=0, value=OPTIONS[1], source=source)}
    apply.enforce([field], answers, ctx, lambda _: None)
    assert answers[0].value == expected


def test_explicit_current_application_answer_still_precedes_a_global_disclosure_preference():
    field = forms.Field(0, 'checkboxes', LABEL, section=SECTION, options=OPTIONS, required=True)
    facts = compile_facts({'privacy': [{'question': 'Disability status', 'answer': 'Prefer not to say'}]}, '')
    facts.append(Fact('application.answer.1', [LABEL], OPTIONS[1], 'applicant/application/answers.md'))
    assert resolve_routed(field, facts).value == OPTIONS[1]
