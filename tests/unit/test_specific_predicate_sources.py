"""Observed portal predicates must not borrow a nearby answer's boolean."""
import pytest

from jobagent.tools import forms
from jobagent.filling.facts import Fact, Decision
from jobagent.filling.routing import route, resolve_routed, binding_valid
from jobagent.filling.planned import PlannedFiller
from jobagent.filling.adaptive import AdaptiveFiller


@pytest.mark.parametrize('filler_type', [PlannedFiller, AdaptiveFiller])
def test_valid_work_authorization_is_not_the_country_where_the_job_is_located(filler_type):
    field = forms.Field(0, 'select',
        'Do you have valid work authorization in the country where this position is located?',
        required=True, options=['Yes', 'No'])
    country = Fact('address.country', ['Country'], 'United States', 'applicant/address/country')
    assert route(field, [country]).family == 'work_authorization'
    assert resolve_routed(field, [country]).value is None
    assert not binding_valid(field, [country], 'Yes', route(field, [country]))
    asked = []
    def ask(questions):
        asked.extend(questions)
        return {}
    filler = filler_type([country], ask,
        source_resolver=lambda fields, answers: {0: Decision('Yes', country.source, country.id)})
    assert filler.plan([field])[0].value is None
    assert len(asked) == 1
    authorization = Fact('authorization', ['Are you legally authorized to work in the United States?'],
        'Yes', 'applicant/work_authorization')
    # A question about the job's unnamed country takes no other wording's answer (jurisdiction binding)...
    assert resolve_routed(field, [country, authorization]).value is None
    # ...only the owner's declaration for this exact wording.
    exact = Fact('authorization-exact', [field.label], 'Yes', 'applicant/work_authorization')
    decision = resolve_routed(field, [country, authorization, exact])
    assert decision.value == 'Yes' and decision.fact_id == exact.id


@pytest.mark.parametrize('filler_type', [PlannedFiller, AdaptiveFiller])
def test_professional_java_experience_cannot_borrow_generic_agile_experience(filler_type):
    label = 'Do you have professional experience developing or customizing enterprise software solutions using Java?'
    field = forms.Field(0, 'select', label, required=True, options=['Yes', 'No'])
    agile = Fact('agile', ['Experience developing software in an Agile environment'], 'Yes', 'applicant/experience')
    spoken = Fact('spoken', ['Languages'], 'English', 'applicant/languages')
    skill = Fact('technical', ['Do you possess the technical skills required for this job?'], 'Yes', 'applicant/experience')
    facts = [agile, spoken, skill]
    assert route(field, facts).family == 'experience_declaration'
    assert resolve_routed(field, facts).value is None
    assert not binding_valid(field, [agile], 'Yes', route(field, facts))
    asked = []
    def ask(questions):
        asked.extend(questions)
        return {}
    filler = filler_type(facts, ask,
        source_resolver=lambda fields, answers: {0: Decision('Yes', agile.source, agile.id)})
    assert filler.plan([field])[0].value is None
    assert len(asked) == 1
    exact = Fact('explicit', [label], 'Yes', 'learned:company:confirmed-experience')
    decision = resolve_routed(field, [*facts, exact])
    assert decision.value == 'Yes' and decision.fact_id == exact.id


@pytest.mark.parametrize('label', [
    'Do you have hands-on experience with an enterprise content management platform?',
    'Do you have previous experience working directly with external customers?',
    'Do you have experience developing embedded firmware?',
])
def test_different_experience_predicates_need_their_own_declaration(label):
    field = forms.Field(0, 'select', label, required=True, options=['Yes', 'No'])
    other = Fact('other', ['Do you have experience developing web services?'], 'Yes', 'applicant/experience')
    assert route(field, [other]).family == 'experience_declaration'
    assert resolve_routed(field, [other]).value is None


@pytest.mark.parametrize('label, expected', [
    ('Do you possess the technical skills required for this job?', 'technical_skill_possession'),
    ('Have you worked in an enterprise software environment before?', 'enterprise_software_experience'),
    ('Do you have 5 years of professional experience with this tech stack?', 'experience_years'),
    ('Describe your experience developing software.', 'technical_experience'),
    ('Do you have valid work authorization?', 'work_authorization'),
])
def test_existing_distinct_predicates_keep_their_scope(label, expected):
    assert route(forms.Field(0, 'text', label), []).family == expected


@pytest.mark.browser
@pytest.mark.parametrize('filler_type', [PlannedFiller, AdaptiveFiller])
def test_native_filler_uses_authorization_and_exact_experience_without_submitting(filler_type):
    from playwright.sync_api import sync_playwright
    authorization = 'Do you have valid work authorization in the country where this position is located?'
    experience = 'Do you have professional experience developing or customizing enterprise software solutions using Java?'
    facts = [
        Fact('country', ['Country'], 'United States', 'applicant/address'),
        Fact('agile', ['Experience developing software in an Agile environment'], 'No', 'applicant/experience'),
        Fact('authorization', [authorization], 'Yes', 'applicant/work_authorization'),
        Fact('java', [experience], 'Yes', 'learned:company:confirmed-experience'),
    ]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page()
        try:
            html = '<h1>Application</h1><form>' + ''.join(
                f'<label>{label}<select id="q{i}" required><option></option><option>Yes</option><option>No</option></select></label>'
                for i, label in enumerate((authorization, experience))) + '<button>Submit Application</button></form>'
            html += '<script>document.querySelector("form").onsubmit=e=>{e.preventDefault();window.submitted=true}</script>'
            page.route('**/*', lambda r: r.fulfill(content_type='text/html', body=html))
            page.goto('https://portal.example.test/application')
            def ask(_):
                pytest.fail('Exact owner experience and legal authorization are already supplied')
            result = filler_type(facts, ask).fill(page)
            assert result['state'] == 'review'
            assert page.locator('#q0').input_value() == 'Yes'
            assert page.locator('#q1').input_value() == 'Yes'
            assert page.evaluate('window.submitted===true') is False
        finally:
            browser.close()
