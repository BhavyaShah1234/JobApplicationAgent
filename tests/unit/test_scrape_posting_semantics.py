"""Posting semantics: required technologies stay indexed, conditional duties ask nothing, pay keeps its basis.

The fixture is a trimmed, renamed excerpt of a captured public posting: its duties arrive as one paragraph, its required
technologies as bare bullets, and it states a base range and a higher combined target range. No model or browser.
"""
import pytest

from jobagent.state import JobDescription
from jobagent.tools import jdtext
from jobagent.tools import scrape
from jobagent.tools.scrape import apply_labeled, ground_lists

DUTIES = ("Analyze and solve issues in existing and new code. Have proficient overall product knowledge and share domain "
          "expertise within team. If acting as Scrum Master in the LEAN context, will be responsible for `promoting and "
          "supporting Scrum by helping everyone understand Scrum theory, practices, rules, and values. Scrum Master is a "
          "‘servant-leader’ for the Product Owner and the Development Team. Facilitate Scrum Events on request or "
          "as required. Coach the Development Team in self-organization. Remove impediments to the Development Team’s "
          "progress.")
THREE = "Experience must include three (3) years involving each of the following"
ONE = "Experience must include one (1) year involving each of the following"
THREE_ITEMS = ["Java;", "Spring Boot;", "HTML, CSS3, JSON, and XML;", "JavaScript;", "AWS;", "Microservice; and", "Rest API."]
ONE_ITEMS = ["Angular;", "Node and Node.js;", "Mongodb; and", "Angular state management framework (NGRX)."]
SKILLS = ["Java", "Spring Boot", "HTML", "CSS3", "JSON", "XML", "JavaScript", "AWS", "Microservice", "Rest API", "Angular",
          "Node", "Node.js", "Mongodb", "NGRX"]
BASE = "Compensation Range Transparency: The annual base salary range for this position is $169,576 - $206,460."
LEAD = ("Example Co provides the annualized compensation range inclusive of base salary and variable incentive target for "
        "the career level applicable to the posted role.")
COMBINED = "The targeted combined range for this position is $169,576 - $229,400."
SCRUM_RECASTS = [
    "Experience with Scrum Master responsibilities in a LEAN context",
    "Experience promoting and supporting Scrum theory, practices, rules, and values",
    "Experience as a 'servant-leader' for the Product Owner and the Development Team",
    "Experience facilitating Scrum Events",
    "Experience coaching the Development Team in self-organization",
    "Experience removing impediments to the Development Team’s progress",
]


def job(**fields):
    return JobDescription(title="Developer", company="Example Co", locations=["City, State"], **fields)


def extracted(low, high, **more):
    return {"min": low, "max": high, "currency": "USD", "period": "year", "raw": f"${low:,} - ${high:,}"} | more


def test_required_technology_bullets_do_not_erase_the_skill_index():
    sections = [jdtext.Section(THREE, THREE_ITEMS), jdtext.Section(ONE, ONE_ITEMS)]
    jd = job(technical_skills=list(SKILLS))
    apply_labeled(jd, sections, {0: "basic_qualifications", 1: "basic_qualifications"})
    assert jd.technical_skills == SKILLS
    assert all(item in jd.basic_qualifications for item in [THREE, *THREE_ITEMS, ONE, *ONE_ITEMS])


def test_a_skill_the_extraction_missed_is_not_synthesised():
    jd = job(technical_skills=["AWS"])
    apply_labeled(jd, [jdtext.Section(THREE, THREE_ITEMS)], {0: "basic_qualifications"})
    assert jd.technical_skills == ["AWS"]


def test_other_lists_still_lose_items_that_belong_to_another_section():
    jd = job(values=["Java;"], preferred_qualifications=["Spring Boot;"])
    apply_labeled(jd, [jdtext.Section(THREE, THREE_ITEMS)], {0: "basic_qualifications"})
    assert jd.values == [] and jd.preferred_qualifications == []


@pytest.mark.parametrize("label", ["responsibilities", "other", None])
def test_the_conditional_sentence_supports_no_preference(label):
    jd = job(preferred_qualifications=SCRUM_RECASTS[:2])
    ground_lists(jd, [jdtext.Section("Expectations and Tasks", [], [DUTIES])], {0: label} if label else {}, DUTIES)
    assert jd.preferred_qualifications == []


def test_an_unrelated_proficiency_sentence_does_not_protect_conditional_or_following_duties():
    jd = job(responsibilities=[DUTIES], preferred_qualifications=list(SCRUM_RECASTS))
    ground_lists(jd, [jdtext.Section("Expectations and Tasks", [], [DUTIES])], {0: "responsibilities"}, DUTIES)
    assert jd.preferred_qualifications == [] and jd.responsibilities == [DUTIES]


def test_a_recast_of_the_sentence_that_states_proficiency_is_kept():
    item = "Proficient overall product knowledge and domain expertise"
    jd = job(basic_qualifications=[item])
    ground_lists(jd, [jdtext.Section("Tasks", [], [DUTIES])], {0: "responsibilities"}, DUTIES)
    assert jd.basic_qualifications == [item]


@pytest.mark.parametrize("duty,item", [
    ("Build services. Experience with Rust is a plus.", "Experience with Rust"),
    ("If acting as team lead, will mentor interns; Kubernetes mentoring is a plus.", "Kubernetes mentoring for interns"),
    ("Maintain pipelines. Terraform modules are ideally familiar to you.", "Familiar with Terraform modules"),
])
def test_a_stated_preference_inside_duties_survives(duty, item):
    jd = job(preferred_qualifications=[item])
    ground_lists(jd, [jdtext.Section("What you'll do", [duty])], {0: "responsibilities"}, duty)
    assert jd.preferred_qualifications == [item]


def test_a_real_preferred_section_is_untouched():
    items = ["Experience facilitating Scrum Events"]
    sections = [jdtext.Section("Tasks", [], [DUTIES]), jdtext.Section("Preferred Qualifications", items)]
    jd = job(preferred_qualifications=list(items))
    ground_lists(jd, sections, {0: "responsibilities", 1: "preferred_qualifications"}, DUTIES)
    assert jd.preferred_qualifications == items


def test_a_conditional_requirement_is_not_a_preference_and_a_basic_copy_is_flagged():
    duty = "If serving as release lead, you will need release management experience."
    jd = job(preferred_qualifications=["Release management experience"], basic_qualifications=["Release management experience"])
    changes = ground_lists(jd, [jdtext.Section("Tasks", [duty])], {0: "responsibilities"}, duty)
    assert jd.preferred_qualifications == [] and jd.basic_qualifications == ["Release management experience"]
    assert any(c.startswith("flag: conditional requirement") for c in changes)


def test_sentences_keep_semicolons_and_abbreviations():
    assert jdtext.sentences("Operate clusters; experience required. Use tools, e.g. Helm. Done.") == [
        "Operate clusters; experience required.", "Use tools, e.g. Helm.", "Done."]


@pytest.mark.parametrize("order", [[BASE, LEAD, COMBINED], [LEAD, COMBINED, BASE]])
@pytest.mark.parametrize("model_high", [229400, 206460])
def test_base_is_primary_and_the_combined_range_is_preserved(order, model_high):
    text = " ".join(order)
    jd = job(pay_range=extracted(169576, model_high))
    changes = ground_lists(jd, [], {}, text)
    pay = jd.pay_range
    assert (pay.min,pay.max)==(169576,206460)
    assert (pay.min, pay.max, pay.basis, pay.currency, pay.period) == (169576, 206460, "base", "USD", "year")
    assert pay.raw == "$169,576 - $206,460" and pay.raw in text
    assert [(p.min, p.max, p.basis, p.raw) for p in jd.other_pay_ranges] == [
        (169576, 229400, "total", "$169,576 - $229,400")]
    assert any(c.startswith("flag: pay:") for c in changes)


@pytest.mark.parametrize("text", [
    "The base salary range is $100,000 - $120,000, and the total compensation range is $100,000 - $150,000.",
    "Pay: $100,000 - $120,000 base, $100,000 - $150,000 total compensation.",
    "The base salary range is $100,000 - $120,000. On-target earnings are $100,000 - $150,000.",
    "The total compensation range is $100,000 - $150,000; the base salary range is $100,000 - $120,000.",
])
def test_each_range_takes_the_basis_of_its_own_words(text):
    jd = job()
    scrape.ground_pay(jd, text)
    assert (jd.pay_range.max, jd.pay_range.basis) == (120000, "base")
    assert [(p.max, p.basis) for p in jd.other_pay_ranges] == [(150000, "total")]
    assert jd.pay_range.currency is None            # a bare "$" and no extraction: not guessed


def test_a_total_only_range_stays_labelled_total():
    jd = job(pay_range=extracted(100000, 150000, basis="base"))
    changes = scrape.ground_pay(jd, "The total compensation range is $100,000 - $150,000.")
    assert (jd.pay_range.max, jd.pay_range.basis) == (150000, "total") and jd.other_pay_ranges == []
    assert any("not base pay" in c for c in changes)


@pytest.mark.parametrize("text", [
    "The base salary range in Washington is $100,000 - $120,000. The base salary range in Texas is $90,000 - $110,000.",
    "The base salary range is $100,000 - $120,000 in Washington and $90,000 - $110,000 in Texas.",
])
def test_differing_base_ranges_are_all_kept_and_none_is_chosen(text):
    jd = job(pay_range=extracted(100000, 120000))
    changes = scrape.ground_pay(jd, text)
    assert jd.pay_range is None
    assert [(p.min, p.max, p.basis) for p in jd.other_pay_ranges] == [(100000, 120000, "base"), (90000, 110000, "base")]
    assert all(p.raw in text for p in jd.other_pay_ranges) and any("none chosen" in c for c in changes)


def test_a_basis_is_not_carried_from_another_sentence_or_line():
    jd = job(pay_range=extracted(100000, 120000))
    scrape.ground_pay(jd, "We publish base salary information.\nThe pay range is $100,000 - $120,000.")
    assert jd.pay_range.basis is None and jd.pay_range.max == 120000 and jd.other_pay_ranges == []


@pytest.mark.parametrize("text", [
    "Experience must include 3 - 5 years of Java. Travel: 10 - 20%.",
    "You will manage budgets of $1 - $5 million.",
    "Our customers process $10,000 - $20,000 per order.",
    "",
])
def test_numbers_that_are_not_a_pay_range_change_nothing(text):
    jd = job(pay_range=extracted(100000, 120000))
    assert scrape.ground_pay(jd, text) == []
    assert jd.pay_range.model_dump() == extracted(100000, 120000, basis=None) and jd.other_pay_ranges == []


@pytest.mark.parametrize("text,expected", [
    ("Base pay: USD 150K - 220K annually.", (150000, 220000, "USD", "year")),
    ("The base pay range is $50 - $60 per hour.", (50, 60, None, "hour")),
    ("The base salary range is between £60,000 and £70,000.", (60000, 70000, "GBP", None)),
])
def test_amount_forms_take_only_stated_currency_and_period(text, expected):
    jd = job()
    scrape.ground_pay(jd, text)
    pay = jd.pay_range
    assert (pay.min, pay.max, pay.currency, pay.period) == expected and pay.basis == "base"


def test_a_saved_description_without_the_new_fields_still_loads():
    jd = JobDescription.model_validate({"title": "E", "company": "X", "pay_range": {"min": 1, "max": 2}})
    assert jd.pay_range.basis is None and jd.other_pay_ranges == []



def test_an_unstated_model_amount_cannot_survive_beside_the_only_total_range():
    jd=job(pay_range=extracted(120000,180000))
    changes=scrape.ground_pay(jd,'The total compensation range is $100,000 - $150,000.')
    assert jd.pay_range is None or (jd.pay_range.min,jd.pay_range.max,jd.pay_range.basis)==(100000,150000,'total')
    assert any(c.startswith('flag: pay:') for c in changes)


def test_a_separate_unlabelled_location_range_prevents_a_false_single_base_choice():
    jd=job(pay_range=extracted(100000,120000))
    changes=scrape.ground_pay(jd,'The base salary range in Washington is $100,000 - $120,000. In Texas the pay range is $90,000 - $110,000.')
    assert jd.pay_range is None
    assert {(p.min,p.max) for p in jd.other_pay_ranges}=={(100000,120000),(90000,110000)}
    assert any(c.startswith('flag: pay:') for c in changes)


def test_an_unstated_model_amount_is_not_preserved_for_an_unlabelled_pay_range():
    jd=job(pay_range=extracted(120000,180000))
    changes=scrape.ground_pay(jd,'The pay range is $100,000 - $150,000 per year.')
    assert jd.pay_range is None
    assert [(p.min,p.max) for p in jd.other_pay_ranges]==[(100000,150000)]
    assert any(c.startswith('flag: pay:') for c in changes)


DEGREE_PATHS = ("Bachelor's degree and five (5) years of progressive post-baccalaureate experience. "
                "Alternatively, a Master's degree and three (3) years of experience.")


@pytest.mark.parametrize('summary', ['3 to 5 years', None])
def test_degree_dependent_experience_is_preserved_from_the_actual_source(summary):
    jd=job(basic_qualifications=[DEGREE_PATHS],years_experience=summary)
    ground_lists(jd,[],{},DEGREE_PATHS)
    assert jd.years_experience==DEGREE_PATHS


def test_a_model_only_degree_alternative_is_not_promoted_into_the_experience_summary():
    jd=job(basic_qualifications=[DEGREE_PATHS],years_experience='5 years')
    ground_lists(jd,[],{},"A Bachelor's degree and five years of experience are required.")
    assert jd.years_experience=='5 years'
