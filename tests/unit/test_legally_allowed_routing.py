"""'Are you legally allowed to work in the US?' (observed on a live form) is the work-authorization question, for the United States only.
Pure source-router tests: no browser, model or network."""
import pytest

from jobagent.filling.facts import Fact
from jobagent.filling.routing import family, resolve_routed
from jobagent.tools import forms

AUTH = Fact("applicant/auth", ["Are you legally authorized to work in the United States?"], "Yes", "applicant/auth")
SPONSOR = Fact("applicant/sponsor", ["Will you now or in the future require sponsorship?"], "Yes", "applicant/sponsor")


def field(label):
    return forms.Field(1, "radio", label, required=True, options=["Yes", "No"])


US = ["Are you legally allowed to work in the US?", "Are you legally allowed to work in the US? *", "Are you legally allowed to work in the U.S.?",
      "Are you legally allowed to work in the USA?", "Are you legally allowed to work in the United States?",
      "Are you legally allowed to work in the United States of America?", "Are you legally allowed to work in US?"]


@pytest.mark.parametrize("label", US)
def test_the_observed_wording_is_the_us_work_authorization_question(label):
    assert family(label) == "work_authorization", label
    answer = resolve_routed(field(label), [AUTH, SPONSOR])
    assert answer is not None and answer.value == "Yes" and answer.fact_id == AUTH.id, (label, answer)


def test_it_answers_from_the_authorization_declaration_only():
    label = US[0]
    negative = Fact("applicant/auth-no", AUTH.aliases, "No", "applicant/auth-no")
    assert resolve_routed(field(label), [negative, SPONSOR]).value == "No"
    answer = resolve_routed(field(label), [SPONSOR])                                    # sponsorship never implies authorization
    assert answer is None or answer.value is None


@pytest.mark.parametrize("label", [
    "Are you legally allowed to work in Canada?", "Are you legally allowed to work in the United Kingdom?", "Are you legally allowed to work in India?",
    "Are you legally allowed to work in the EU?", "Are you legally allowed to work in the US or Canada?",
    "Are you legally allowed to work in the United Arab Emirates?", "Are you legally allowed to work in the US territory of Guam?",
    "Is your spouse legally allowed to work in the US?", "Are you legally allowed to work remotely from Mexico for a US company?",
])
def test_other_places_and_parties_do_not_use_the_us_declaration_through_this_wording(label):
    assert family(label) != "work_authorization", label
    answer = resolve_routed(field(label), [AUTH, SPONSOR])
    assert answer is None or answer.value is None, (label, answer)


@pytest.mark.parametrize("label,expected", [
    ("Are you legally allowed to work in the US without sponsorship?", "sponsorship"),
    ("Are you legally allowed to work in the US without requiring sponsorship now or in the future?", "sponsorship"),
    ("Will you require sponsorship in the future?", "sponsorship"),
    ("Are you eligible to obtain a security clearance?", "clearance_eligibility"),
    ("Do you hold an active security clearance?", "clearance_held"),
    ("Are you a US citizen?", "citizenship_status"),
    ("Are you legally authorized to work in the United States?", "work_authorization"),
])
def test_neighbouring_questions_keep_their_own_family(label, expected):
    assert family(label) == expected, label


@pytest.mark.parametrize("label", ["Are you legally allowed to work in the US without sponsorship?", "Are you eligible to obtain a security clearance?",
                                   "Are you a US citizen?"])
def test_neighbouring_questions_do_not_borrow_the_authorization_answer(label):
    answer = resolve_routed(field(label), [AUTH])
    assert answer is None or answer.value is None, (label, answer)


# --- jurisdiction: a declaration about one country never answers for another -------------------------------------------------------

from jobagent.filling.routing import binding_valid, route

CANADA = Fact("applicant/auth-ca", ["Are you legally authorized to work in Canada?"], "No", "applicant/auth-ca")
OWNER_JOB = Fact("applicant/auth", ["Are you legally authorized to work in the United States?",
                                    "Are you legally authorized to work in the country for which you are applying?"], "Yes", "applicant/auth")

US_OBSERVED = [
    "Are you legally authorized to work in the United States?",
    "Are you legally authorized to work in the United States? ✱",
    "Are you legally eligible to work in the U.S.?",
    "<br>Are you currently eligible to work in the United States?",
    "Are you legally authorized to work in the U.S. for Garmin? *",
    "10) * Are you currently authorized to work in the U.S.? NOTE: Respond Yes only if your work authorization is effective as of the date you "
    "complete this questionnaire .",
    "Are you legally allowed to work in the US? *",
]
FOREIGN = [
    "Are you legally authorized to work in Canada?", "Are you legally authorized to work in the United Kingdom?", "Are you authorized to work in India?",
    "Are you eligible to work in the EU?", "Are you authorized to work in the US or Canada?", "Are you authorized to work in the United States and Canada?",
    "Are you authorized to work in the US, Canada, or Mexico?", "Are you legally authorized to work in the US territory of Guam?",
    "Are you authorized to work in the US? If not, are you authorized to work in Canada?", "Are you legally authorized to work in Australia for any employer?",
    "Are you legally authorized to work remotely from Mexico for a US company?", "Are you authorized to work in the US, if not, Canada?", "Are you authorized to work in the US as well as Canada?",
    "Are you authorized to work in the US for a role in Toronto?", "Are you authorized to work in the US now or in Canada?",
    "Are you authorized to work in the US with a Canadian work permit?",
]
UNBOUND = [
    "Are you authorized to work in the country you are applying to work in?*", "Do you have valid work authorization in the country where this position is located?",
    "Are you legally authorized to work?", "Do you have valid work authorization?",
    "Are you legally authorized to work for us?",
]


@pytest.mark.parametrize("label", US_OBSERVED)
def test_every_observed_united_states_wording_is_still_answered(label):
    assert family(label) == "work_authorization", label
    answer = resolve_routed(field(label), [OWNER_JOB, SPONSOR])
    assert answer is not None and answer.value == "Yes" and answer.fact_id == OWNER_JOB.id, (label, answer)


@pytest.mark.parametrize("label", FOREIGN + UNBOUND)
def test_the_united_states_declaration_never_answers_elsewhere_or_for_an_unnamed_job_country(label):
    assert family(label) == "work_authorization", label                           # so the refusal below is the jurisdiction rule's
    f = field(label)
    answer = resolve_routed(f, [OWNER_JOB, SPONSOR])
    assert answer is None or answer.value is None, (label, answer)
    chosen = route(f, [OWNER_JOB, SPONSOR])                                       # nor may a model bind it
    assert OWNER_JOB.id not in chosen.fact_ids, (label, chosen.fact_ids)
    assert not binding_valid(f, [OWNER_JOB], "Yes", chosen)


# Wordings the router gives to another family: they must not borrow the authorization answer either.
OTHER_FAMILIES = [
    ("Do you have Canadian or US work authorization?", "other"),
    ("Are you authorized to work in the US for our Canada office?", "on_site"),
    ("Are you currently legally authorized to work in the country in which this job is based (e.g. you are a citizen, you have a visa, etc.)? *",
     "citizenship_countries"),
    ("Are you age 18 or over and authorized to work?", "age_threshold"),
]


@pytest.mark.parametrize("label,expected", OTHER_FAMILIES)
def test_neighbouring_families_take_nothing_from_the_authorization_declaration(label, expected):
    assert family(label) == expected, label
    answer = resolve_routed(field(label), [OWNER_JOB, SPONSOR])
    assert answer is None or answer.value is None, (label, answer)


# --- permanent and unrestricted rights are claims of their own, in both directions --------------------------------------------------

PLAIN = "Are you legally authorized to work in the United States?"
QUALIFIED = [
    "Are you currently authorized to work in the US for any employer?",
    "Are you legally authorized to work in the United States for any employer?",
    "Are you authorized to work with any employers in the US?",
    "Are you authorized to work with any employers in the US now? ✱",

    "Are you legally authorized to work in the United States permanently?", "Are you permanently authorized to work in the US?",
    "Are you legally authorized to work in the US on a permanent basis?", "Are you authorized to work in the US on an unrestricted basis?",
    "Are you authorized to work in the United States without restriction?", "Do you have unrestricted authorization to work in the US?",
    "Are you authorized to work in the US without any restrictions?", "Are you indefinitely authorized to work in the United States?",
]


@pytest.mark.parametrize("label", QUALIFIED)
def test_a_general_authorization_does_not_prove_permanent_or_unrestricted_rights(label):
    assert family(label) == "work_authorization", label
    answer = resolve_routed(field(label), [OWNER_JOB])
    assert answer is None or answer.value is None, (label, answer)
    assert OWNER_JOB.id not in route(field(label), [OWNER_JOB]).fact_ids


@pytest.mark.parametrize("qualified", [QUALIFIED[0], "Are you authorized to work in the US on an unrestricted basis?"])
def test_a_no_to_permanent_or_unrestricted_rights_says_nothing_about_current_authorization(qualified):
    narrow = Fact("applicant/auth-narrow", [qualified], "No", "applicant/auth-narrow")
    assert resolve_routed(field(qualified), [narrow]).value == "No"                              # its own exact wording
    answer = resolve_routed(field(PLAIN), [narrow])
    assert answer is None or answer.value is None, answer
    assert resolve_routed(field(PLAIN), [narrow, OWNER_JOB]).value == "Yes"                      # each answers its own question
    assert resolve_routed(field(qualified), [narrow, OWNER_JOB]).value == "No"


def test_the_same_qualifier_in_other_words_is_the_same_claim_but_the_other_qualifier_is_not():
    permanent = Fact("applicant/permanent", ["Are you legally authorized to work in the United States permanently?"], "No", "applicant/permanent")
    assert resolve_routed(field("Are you permanently authorized to work in the US?"), [permanent, OWNER_JOB]).value == "No"
    other = resolve_routed(field("Are you authorized to work in the US on an unrestricted basis?"), [permanent, OWNER_JOB])
    assert other is None or other.value is None
    abroad = resolve_routed(field("Are you permanently authorized to work in Canada?"), [permanent, OWNER_JOB])
    assert abroad is None or abroad.value is None


def test_a_declaration_about_the_named_place_answers_that_place_only():
    canada = field("Are you legally authorized to work in Canada?")
    answer = resolve_routed(canada, [OWNER_JOB, CANADA])
    assert answer.value == "No" and answer.fact_id == CANADA.id
    assert resolve_routed(field("Are you authorized to work in Canada for this company?"), [OWNER_JOB, CANADA]).fact_id == CANADA.id
    us = resolve_routed(field("Are you authorized to work in the US?"), [OWNER_JOB, CANADA])
    assert us.value == "Yes" and us.fact_id == OWNER_JOB.id
    other = resolve_routed(field("Are you authorized to work in India?"), [OWNER_JOB, CANADA])
    assert other is None or other.value is None
    assert resolve_routed(field("Are you authorized to work in the US?"), [CANADA]).value is None      # and never the reverse


def test_an_exact_owner_wording_is_always_the_owners_own_answer():
    exact = "Are you legally authorized to work in the country for which you are applying?"
    answer = resolve_routed(field(exact), [OWNER_JOB])
    assert answer.value == "Yes" and answer.fact_id == OWNER_JOB.id
    saved = Fact("application.answer.3", ["Are you authorized to work in India?"], "No", "human")
    assert resolve_routed(field("Are you authorized to work in India?"), [OWNER_JOB, saved]).value == "No"


@pytest.mark.parametrize("label,expected", [
    ("Will you now or in the future require sponsorship to work in Canada?", "sponsorship"),
    ("Can you provide documents proving your identity and right to work?", "work_documentation"),
    ("Are you a citizen of Canada?", "citizenship_status"),
])
def test_the_jurisdiction_rule_leaves_other_families_alone(label, expected):
    assert family(label) == expected
    docs = Fact("applicant/docs", [label], "Yes", "applicant/docs")
    assert resolve_routed(field(label), [OWNER_JOB, docs]) is None or resolve_routed(field(label), [OWNER_JOB, docs]).fact_id in (docs.id, "")


def test_a_generic_declaration_without_a_country_never_answers_a_named_one():
    generic = Fact("applicant/auth-generic", ["Are you legally authorized to work?", "Work authorization"], "Yes", "applicant/auth-generic")
    for label in ("Are you legally authorized to work in Canada?", "Are you legally authorized to work in the United States?"):
        answer = resolve_routed(field(label), [generic])
        assert answer is None or answer.value is None, (label, answer)
    assert resolve_routed(field("Are you legally authorized to work?"), [generic]).value == "Yes"             # its own exact wording


@pytest.mark.parametrize("authority", ["document", "resume", "lookup", "model"])
def test_only_an_owner_declaration_is_authorization_evidence_even_with_the_exact_wording(authority):
    label = "Are you legally authorized to work in Canada?"
    derived = Fact("jd.job.claim", [label], "Yes", "jd", authority=authority)
    answer = resolve_routed(field(label), [derived, OWNER_JOB])
    assert answer is None or answer.value is None, (authority, answer)
    chosen = route(field(label), [derived, OWNER_JOB])
    assert derived.id not in chosen.fact_ids


def test_any_employer_declaration_has_its_own_scope_and_value():
    wording="Are you legally authorized to work in the US for any employer?"
    particular=Fact("applicant/employers",[wording],"No","owner")
    assert resolve_routed(field(wording),[particular,OWNER_JOB]).value=="No"
    assert resolve_routed(field(PLAIN),[particular,OWNER_JOB]).value=="Yes"
    only=resolve_routed(field(PLAIN),[particular])
    assert only is None or only.value is None
    same=resolve_routed(field("Are you authorized to work with all employers in the United States?"),[particular,OWNER_JOB])
    assert same.value=="No" and same.fact_id==particular.id
