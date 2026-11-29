"""Owner rule: never pick Employee Referral without a real referrer on file (live FinThrive 6502 defect D1, 2026-11-29).

FinThrive had no row in asu_contacts.csv, yet its source question was answered "Employee Referral" from the saved
referral policy while the adjacent details box said "Company careers website". Without a named referrer the policy now
chooses the offered careers-site option, else the offered Other, else leaves the question unresolved; a referrer on file
keeps the referral preference and the referrer's details.
"""
import pytest

from jobagent.filling.facts import Fact
from jobagent.filling.planned import PlannedFiller
from jobagent.tools import referrals
from jobagent.tools.forms import Field

FINTHRIVE_Q = 'How did you hear about this role with FinThrive?'
CONTACT = {'name': 'Pat Example', 'first_name': 'Pat', 'last_name': 'Example', 'email': 'pat.example@amphenol.com'}


def source(options, label=FINTHRIVE_Q, kind='combobox', state='complete'):
    return Field(id=0, kind=kind, label=label, required=True, options=list(options), options_state=state,
                 section='Personal Information')


def saved(company, question, value):
    """A learned company answer confirmed under the current sourcing policy (as adapter.py stamps it)."""
    ident = f'learned:{company}:{question}'
    return Fact(ident, [question], value, ident, policy_context=referrals.SOURCE_POLICY)


def filler(company, contact, facts=()):
    return PlannedFiller(list(facts), lambda *_: pytest.fail('no human question expected'),
                         referral_context={'company': company, 'contact': contact})


def test_no_contact_prefers_the_offered_company_careers_site():
    f = source(['Employee Referral', 'FinThrive Careers Site', 'LinkedIn', 'Other'])
    assert referrals.answer_for(f, {}, 'FinThrive')['value'] == 'FinThrive Careers Site'
    assert filler('FinThrive', {}).plan([f])[0].value == 'FinThrive Careers Site'


def test_no_contact_without_a_careers_choice_uses_other_and_consistent_details():
    parent = source(['Employee Referral', 'LinkedIn', 'Indeed', 'Other'])
    assert referrals.answer_for(parent, {}, 'FinThrive')['value'] == 'Other'
    parent.value = 'Other'
    child = Field(id=1, kind='text', label='If Other, please specify', required=True, section='Personal Information')
    referrals.contextualize([parent, child])
    detail = referrals.answer_for(child, {}, 'FinThrive')
    assert detail['value'] == 'Company careers website' and 'referr' not in detail['value'].lower()


def test_no_contact_and_unknown_combobox_options_stay_unresolved():
    f = source([], state='partial')
    got = referrals.answer_for(f, {}, 'FinThrive')
    assert got['value'] == '' and got['ask_human'] and 'referr' not in got['value'].lower()


def test_no_contact_text_source_is_not_referred_by_employee():
    f = Field(id=0, kind='text', label='How did you hear about us?', required=True)
    got = referrals.answer_for(f, {}, 'FinThrive')['value']
    assert got == 'Company careers website' and 'referr' not in got.lower()


def test_a_named_referrer_keeps_employee_referral_and_real_details():
    parent = source(['Employee Referral', 'Amphenol Careers Site', 'Other'], label='How did you hear about this job?')
    assert referrals.answer_for(parent, CONTACT, 'Amphenol')['value'] == 'Employee Referral'
    name = Field(id=1, kind='text', label='Referrer full name', required=True)
    email = Field(id=2, kind='email', label='Referrer email', required=True)
    assert referrals.answer_for(name, CONTACT, 'Amphenol')['value'] == 'Pat Example'
    assert referrals.answer_for(email, CONTACT, 'Amphenol')['value'] == 'pat.example@amphenol.com'
    assert filler('Amphenol', CONTACT).plan([parent])[0].value == 'Employee Referral'


def test_amphenol_with_contacts_is_unchanged_and_its_unstamped_other_row_is_not_a_fallback():
    # The real Amphenol learned row ("Other", no policy_context) stays in learned.yaml; with a contact on file
    # the referral preference still wins, and without an offered referral option Other remains the choice.
    other = Fact('learned:amphenol:How did you hear about this job?', ['How did you hear about this job?'], 'Other',
                 'learned:amphenol:How did you hear about this job?')
    agent = filler('Amphenol', CONTACT, [other])
    assert agent.plan([source(['Employee Referral', 'Indeed', 'Other'], label='How did you hear about this job?')])[0].value == 'Employee Referral'
    assert referrals.answer_for(source(['Indeed', 'Other'], label='How did you hear about this job?'), CONTACT, 'Amphenol')['value'] == 'Other'


def test_a_saved_employee_referral_never_resurrects_a_missing_contact():
    q = 'How did you hear about us?'
    agent = filler('Example', {}, [saved('example', q, 'Employee Referral')])
    decision = agent.plan([source(['Employee Referral', 'Other'], label=q)])[0]
    assert decision.value == 'Other' and decision.source == 'saved referral policy'


def test_saved_sas_source_beats_the_generic_choice_when_no_referrer_is_on_file():
    # Real SAS learned row (careers-sas.icims.com, policy employee-referral-v2): SAS offers an employee-referral
    # choice, but with no SAS contact that choice is unavailable, so the owner's saved offered answer applies.
    q = 'How did you hear about SAS?'
    options = ['— Make a Selection —', 'Agency', 'Job Advertisement', 'SAS Employee Referral', 'SAS Recruiter Outreach',
               'Social Media', 'University Outreach or Emerging Careers Events']
    agent = filler('SAS', {}, [saved('sas', q, 'University Outreach or Emerging Careers Events')])
    decision = agent.plan([source(options, label=q)])[0]
    assert decision.value == 'University Outreach or Emerging Careers Events'
    assert decision.source.startswith('learned:sas:')


def test_saved_company_source_beats_an_offered_careers_site_without_a_referrer():
    # Real Pantex learned row: the owner's saved "Company Recruiter" outranks the generic careers-site default.
    q = 'How did you hear about this position?'
    options = ['No Selection', 'Agency', 'Company Recruiter', 'Company Website', 'Google Ad', 'Job Fair', 'Job Posting']
    agent = filler('Pantex', {}, [saved('pantex', q, 'Company Recruiter')])
    assert agent.plan([source(options, label=q)])[0].value == 'Company Recruiter'


def test_only_employee_referral_offered_invents_no_source():
    f = source(['Employee Referral'])
    got = referrals.answer_for(f, {}, 'FinThrive')
    assert got['value'] == '' and got['ask_human']
    assert filler('FinThrive', {}).plan([f], allow_human=False)[0].value is None


@pytest.mark.parametrize('option', ['Career Fair', 'Job Fair', 'Job Board', 'Indeed'])
def test_fairs_and_boards_are_not_the_careers_site(option):
    assert referrals._careers_option([option], 'FinThrive') == ''


@pytest.mark.parametrize('option', ['FinThrive Careers Site', 'Company Website', 'Careers Page', 'Online > Company Web Site',
                                    "FinThrive's website", 'Corporate Website'])
def test_careers_site_spellings(option):
    assert referrals._careers_option(['LinkedIn', option], 'FinThrive') == option


def test_legacy_enforcer_and_planned_filler_agree_through_answer_for():
    f = source(['Employee Referral', 'Company Website', 'Other'])
    policy = referrals.answer_for(f, {}, 'FinThrive')
    decision = filler('FinThrive', {}).plan([f])[0]
    assert policy['value'] == decision.value == 'Company Website'
    agent = filler('FinThrive', {})
    assert agent.can_execute(f, f, decision)
