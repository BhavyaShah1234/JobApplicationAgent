"""Purpose-bound evidence for two declarations that used to borrow a neighbouring answer.

1. Owning, controlling or having an economic interest in intellectual property (Intel Q5 cited "Potential conflict of
   interest?" = No). Only the owner's answer to that same question proves it; a different timeframe ("ever") or narrower
   scope ("outside an assignment agreement") is a different question. Agreements/acknowledgements are not ownership questions.
2. Employer support to obtain or maintain work authorization (NVIDIA cited "Are you legally authorized to work?" = Yes). That is
   a support question: visa sponsorship No does not exclude OPT paperwork; use an explicit support declaration.
"""
import pytest

from jobagent.filling.facts import Fact
from jobagent.filling.routing import family, resolve_routed, route
from jobagent.tools.forms import Field

Q5 = ("5) * Do you own, control, or have an economic interest in any intellectual property rights "
      "(patents, trademarks, or copyrights)? *")
SUPPORT = "Will you require employer support to obtain or maintain authorization to work in that country? e.g. (work permit) *"


def field(label, options=("Yes", "No"), help_text=""):
    return Field(id=5, kind="radio", label=label, options=list(options), required=True, section="Application Questions",
                 help=help_text)


def owner(ident, aliases, value):
    return Fact(ident, aliases, value, ident)


CONFLICT = owner("applicant/employer_history/Potential conflict of interest?/answer",
                 ["Potential conflict of interest?", "Do you have a potential conflict of interest"], "No")
NONCOMPETE = owner("applicant/employer_history/Non-compete/answer", ["Are you bound by a non-compete agreement?"], "No")
RESUME_PATENT = Fact("resume/projects/0", ["Projects"], "Filed a provisional patent for a path-planning method", "resume",
                     record=True, authority="resume")
IP_AGREEMENT = owner("applicant/employer_history/IP agreement/answer",
                     ["Have you signed an intellectual property or invention assignment agreement with a current or previous employer?"],
                     "Yes")
Q5_NO = owner("applicant/employer_history/IP ownership/answer", [Q5], "No")
AUTHORIZED = owner("applicant/work_authorization/Are you legally authorized to work in the United States?/answer",
                   ["Are you legally authorized to work in the United States?"], "Yes")


def now(value):
    return owner("applicant/work_authorization/Will you now require sponsorship?/answer", ["Will you now require sponsorship?"], value)


def future(value):
    return owner("applicant/work_authorization/Will you in the future require sponsorship for employment visa status?/answer",
                 ["Will you in the future require sponsorship for employment visa status?"], value)


def resolve(label, facts, **kw):
    f = field(label, **kw)
    r = route(f, facts)
    return r, resolve_routed(f, facts, r)


# --- 1. IP ownership ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("label", [
    Q5,
    "Do you own any patents, trademarks or copyrights?",
    "Do you hold any patents?",
    "Have you ever owned patents?",
    "Do you have a financial interest in any intellectual property?",
    "Do you own intellectual property outside an assignment agreement?",            # qualifier, still an ownership question
    "Do you own any intellectual property that is confidential to a former employer?",
])
def test_ownership_questions_are_their_own_family(label):
    assert family(label) == "ip_ownership"


@pytest.mark.parametrize("label", [
    "I agree to assign to the Company all intellectual property I create during employment",
    "I acknowledge the Company's intellectual property policy",
    "I certify that I have no financial interest in any intellectual property of a competitor",
    "Do you agree to assign all intellectual property created during employment to the Company?",
    "Do you understand that patents filed during employment belong to the Company?",
    "Have you signed an intellectual property or invention assignment agreement with a current or previous employer?",
    "Do you have a potential conflict of interest",
    "Are you bound by a non-compete agreement?",
])
def test_agreements_acknowledgements_and_other_declarations_are_not_ownership(label):
    assert family(label) != "ip_ownership"


@pytest.mark.parametrize("facts", [[CONFLICT], [NONCOMPETE], [RESUME_PATENT], [IP_AGREEMENT], [CONFLICT, NONCOMPETE, RESUME_PATENT]])
def test_unrelated_answers_never_answer_ownership(facts):
    r, d = resolve(Q5, facts)
    assert r.family == "ip_ownership" and d.value is None
    assert "Potential conflict of interest" not in (d.fact_id or "")


@pytest.mark.parametrize("value", ["No", "Yes"])
def test_the_owners_answer_to_the_same_question_is_used(value):
    own = owner("applicant/employer_history/IP ownership/answer", [Q5], value)
    r, d = resolve(Q5, [CONFLICT, NONCOMPETE, own])
    assert d.value == value and d.fact_id == own.id


def test_help_text_mentioning_an_assignment_agreement_does_not_change_the_question():
    r, d = resolve(Q5, [CONFLICT, Q5_NO], help_text="Inventions assigned to an employer under an agreement are excluded.")
    assert r.family == "ip_ownership" and d.value == "No" and d.fact_id == Q5_NO.id


@pytest.mark.parametrize("label", ["Have you ever owned patents?",
                                   "Do you own intellectual property outside an assignment agreement?"])
def test_a_current_ownership_answer_does_not_answer_another_timeframe_or_scope(label):
    r, d = resolve(label, [Q5_NO, CONFLICT])
    assert d.value is None


def test_an_ownership_answer_does_not_answer_an_ip_agreement_question():
    r, d = resolve("Have you signed an intellectual property or invention assignment agreement with a current or previous employer?",
                   [Q5_NO])
    assert d is None or Q5_NO.id not in (d.fact_id or "")         # no decision at all, or one that does not cite the ownership answer


# --- 2. employer support for work authorization = sponsorship ---------------------------------------------------------------

def test_employer_support_to_obtain_or_maintain_work_authorization_is_immigration_support():
    assert family(SUPPORT) == "immigration_support"


@pytest.mark.parametrize("label", [
    "Will you require a reasonable accommodation to complete the interview process?",
    "Do you require technical support to complete this application?",
    "Are you legally authorized to work in that country?",
    "Can you provide documents that allow the employer to verify your eligibility to work (Form I-9)?",
])
def test_accommodation_technical_support_authorization_and_document_checks_are_not_sponsorship(label):
    assert family(label) not in {"sponsorship", "immigration_support"}


def test_being_legally_authorized_alone_does_not_answer_employer_support():
    r, d = resolve(SUPPORT, [AUTHORIZED])
    assert d.value is None and AUTHORIZED.id not in (d.fact_id or "")


def test_visa_sponsorship_no_does_not_exclude_opt_paperwork_support():
    r, d = resolve(SUPPORT, [AUTHORIZED, now("No"), future("No")])
    assert d.value is None


@pytest.mark.parametrize("now_value,future_value", [("Yes", "Yes"), ("No", "Yes"), ("Yes", "No")])
def test_related_visa_declarations_do_not_replace_the_explicit_support_question(now_value, future_value):
    r, d = resolve(SUPPORT, [AUTHORIZED, now(now_value), future(future_value)])
    assert d.value is None


@pytest.mark.parametrize('value', ['Yes','No'])
def test_explicit_support_answer_uses_its_own_evidence(value):
    support = owner('owner.support', [SUPPORT], value)
    _, d = resolve(SUPPORT, [AUTHORIZED, now('No'), future('No'), support])
    assert d.value == value and d.fact_id == support.id


@pytest.mark.parametrize('source', ['applicant','learned'])
@pytest.mark.parametrize('question,wrong', [(Q5,CONFLICT),(SUPPORT,AUTHORIZED)])
def test_original_enforcer_rejects_a_neighboring_boolean(question, wrong, source):
    from jobagent.steps.apply import Answer, enforce
    profile = {'test': [{'question': wrong.aliases[0], 'answer': wrong.value}],
               'address': [{'question':'Current address','answer':{'city':'Tempe'}}]}
    f=field(question);answers={f.id:Answer(id=f.id,value='Yes' if question==SUPPORT else 'No',source=source)}
    enforce([f], answers, {'_applicant':profile,'_jd':{'company':'fixture'}}, lambda _:None)
    assert answers[f.id].ask_human and answers[f.id].value==''


@pytest.mark.parametrize('question', [Q5,SUPPORT])
@pytest.mark.parametrize('value', ['Yes','No'])
def test_original_enforcer_keeps_same_question_owner_declaration(question, value):
    from jobagent.steps.apply import Answer, enforce
    profile={'test':[{'question':question,'answer':value}],
             'address':[{'question':'Current address','answer':{'city':'Tempe'}}]}
    f=field(question);answers={f.id:Answer(id=f.id,value='No' if value=='Yes' else 'Yes',source='applicant')}
    enforce([f], answers, {'_applicant':profile,'_jd':{'company':'fixture'}}, lambda _:None)
    assert answers[f.id].value==value and not answers[f.id].ask_human


def test_original_combined_visa_fallback_cannot_override_broader_support_yes():
    from jobagent.steps.apply import Answer, enforce
    q='Will you now or in the future require employer support to obtain work authorization, including visa sponsorship?'
    profile={'test':[{'question':q,'answer':True},
                     {'question':'Will you now require sponsorship?','answer':False},
                     {'question':'Will you in the future require sponsorship?','answer':False}]}
    f=field(q);answers={f.id:Answer(id=f.id,value='No',source='applicant')}
    enforce([f], answers, {'_applicant':profile,'_jd':{'company':'fixture'}}, lambda _:None)
    assert answers[f.id].value=='Yes' and not answers[f.id].ask_human


@pytest.mark.parametrize('question', [Q5,SUPPORT])
def test_original_keeps_actual_human_reply(question):
    from jobagent.steps.apply import Answer, enforce
    f=field(question);answers={f.id:Answer(id=f.id,value='No',source='human')}
    enforce([f], answers, {'_applicant':{},'_jd':{'company':'fixture'}}, lambda _:None)
    assert answers[f.id].value=='No' and answers[f.id].source=='human'
