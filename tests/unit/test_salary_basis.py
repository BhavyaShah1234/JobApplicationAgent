"""A published combined target cannot silently become a base-salary answer."""
import pytest

from jobagent.filling.facts import Fact
from jobagent.filling.routing import personal_facts, resolve_routed, route, binding_valid
from jobagent.tools.forms import Field


RULE=Fact('rule',['Desired salary'],'','applicant/preferences',
    instructions="The job description's range; if none, the median for this role in the job's county.",tools=['web_search'])


def pay_fact(basis):
    return next(f for f in personal_facts({'_jd':{'pay_range':{
        'min':100000,'max':150000,'currency':'USD','period':'year','basis':basis}}})
        if f.id=='jd.job.pay_range')


@pytest.mark.parametrize('label', ['What is your desired base salary?', 'Desired salary', 'Expected compensation',
    'Desired salary (not total compensation)', 'Salary excluding total compensation', 'Desired salary (base only)'])
def test_total_only_range_cannot_be_used_as_base_or_unspecified_salary(label):
    f=Field(0,'text',label);p=pay_fact('total')
    decision=resolve_routed(f,[RULE,p])
    assert decision is None or decision.value is None
    assert not binding_valid(f,[RULE,p],'USD 100000 - 150000 year',route(f,[RULE,p]))


def test_explicit_total_compensation_question_can_use_a_total_range():
    f=Field(0,'text','What is your expected total compensation?');p=pay_fact('total')
    assert p.pay_basis=='total'
    assert resolve_routed(f,[RULE,p]).value=='USD 100000 - 150000 year'
    assert binding_valid(f,[RULE,p],'USD 100000 - 150000 year',route(f,[RULE,p]))


def test_a_base_range_does_not_prove_a_total_compensation_answer():
    f=Field(0,'text','What is your expected total compensation?');p=pay_fact('base')
    assert resolve_routed(f,[RULE,p]).value is None


def test_help_mentioning_total_pay_does_not_override_an_explicit_base_question():
    f=Field(0,'text','Desired base salary',help='Total compensation also includes variable pay.')
    assert resolve_routed(f,[RULE,pay_fact('total')]).value is None


def test_legacy_unknown_basis_and_explicit_base_ranges_keep_existing_behavior():
    f=Field(0,'text','Desired salary')
    for basis in ('base',None):
        assert resolve_routed(f,[RULE,pay_fact(basis)]).value=='USD 100000 - 150000 year'
