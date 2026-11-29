"""Step 7 audit (2026-11-29): extracted lists stay faithful to the posting's own text.

Pinned cases come from the audited 2026-11-22 captures (claude-jd-audit/REPORT.md): Everpure 8331163 duties turned into
preferred qualifications, Amazon 10608286 EEO boilerplate and unsupported values, Coram a6ceee18 "staff" from "Member of
Technical Staff", literal bullet prefixes. Positives protect page-labelled lists, headless/unknown-heading qualification prose,
duty lines that state a requirement, minimum/bonus clauses and supported values.
"""
import json

import pytest

from jobagent.state import JobDescription
from jobagent.tools import jdtext
from jobagent.tools.scrape import extraction_source, ground_lists, provenance

# Everpure 8331163 jd.txt L14, L15 (duties) and L21 (a real qualification)
EVERPURE_DUTY_14 = ("Assist in Drafting Emergent Architectural Standards: Working with engineering teams, co-create technical "
                    "guidelines, checklists, and guardrails for copilots and agentic workflows, ensuring rapid innovation without "
                    "sacrificing data security or regulatory compliance.")
EVERPURE_DUTY_15 = ("Integrate & Scale the AI Ecosystem: Accelerate company-wide capability by connecting frontier models and tools "
                    "(such as Claude, Gemini, Glean, and AWS Bedrock) with Everpure's core enterprise platforms- including "
                    "Salesforce, SAP, NetSuite, Workday, and ServiceNow.")
EVERPURE_QUAL_21 = ("Generative AI & LLM Systems Fluency: Strong practical mastery of modern AI engineering patterns, including "
                    "Retrieval-Augmented Generation (RAG), agentic workflows, prompt engineering, and automated model guardrails.")
INVENTED_1 = "Experience in establishing emergent architectural standards and guardrails for copilots and agentic workflows."
INVENTED_2 = "Experience with frontier models and tools such as Claude, Gemini, Glean, and AWS Bedrock."


def everpure(preferred):
    secs = [jdtext.Section("What you'll do", [EVERPURE_DUTY_14, EVERPURE_DUTY_15]),
            jdtext.Section("What you'll bring", [EVERPURE_QUAL_21])]
    labels = {0: "responsibilities", 1: "basic_qualifications"}
    jd = JobDescription(title="AI Enablement Engineer", company="Everpure", responsibilities=[EVERPURE_DUTY_14, EVERPURE_DUTY_15],
                        basic_qualifications=[EVERPURE_QUAL_21], preferred_qualifications=preferred)
    return jd, secs, labels


def test_everpure_duties_never_become_preferred_qualifications():
    jd, secs, labels = everpure([INVENTED_1, INVENTED_2])
    removed = ground_lists(jd, secs, labels, "\n".join([EVERPURE_DUTY_14, EVERPURE_DUTY_15, EVERPURE_QUAL_21]))
    assert jd.preferred_qualifications == []
    assert len([r for r in removed if "converted from a duty" in r]) == 2
    assert jd.responsibilities == [EVERPURE_DUTY_14, EVERPURE_DUTY_15] and jd.basic_qualifications == [EVERPURE_QUAL_21]


def test_a_model_qualification_with_a_qualification_source_is_kept():
    jd, secs, labels = everpure(["Mastery of RAG, agentic workflows, prompt engineering and model guardrails."])
    ground_lists(jd, secs, labels, "")
    assert jd.preferred_qualifications == ["Mastery of RAG, agentic workflows, prompt engineering and model guardrails."]


def test_a_page_labelled_qualification_list_is_never_trimmed():
    duty = "Build Kubernetes operators for the data platform."
    secs = [jdtext.Section("Responsibilities", [duty]), jdtext.Section("Nice to have", ["Build Kubernetes operators for the data platform."])]
    labels = {0: "responsibilities", 1: "preferred_qualifications"}
    jd = JobDescription(title="E", company="X", responsibilities=[duty], preferred_qualifications=[duty])
    ground_lists(jd, secs, labels, "")
    assert jd.preferred_qualifications == [duty]


def test_a_duty_line_that_states_a_requirement_still_yields_its_qualification():
    duty = "Operate our Kubernetes clusters; 3+ years of Kubernetes experience required."
    secs = [jdtext.Section("What you'll do", [duty])]
    jd = JobDescription(title="E", company="X", responsibilities=[duty],
                        basic_qualifications=["3+ years of Kubernetes experience operating clusters"])
    ground_lists(jd, secs, {0: "responsibilities"}, duty)
    assert jd.basic_qualifications == ["3+ years of Kubernetes experience operating clusters"]


@pytest.mark.parametrize("label", [None, "other", "role_summary"])
def test_headless_or_unknown_heading_qualification_prose_is_kept(label):
    prose = "Candidates should bring a Bachelor's degree and five years building distributed Go services."
    duty = "Build distributed Go services for payments."
    secs = [jdtext.Section("", [], [prose]), jdtext.Section("Responsibilities", [duty])]
    labels = {1: "responsibilities"} | ({0: label} if label else {})
    jd = JobDescription(title="E", company="X", responsibilities=[duty],
                        basic_qualifications=["Bachelor's degree and five years building distributed Go services"])
    ground_lists(jd, secs, labels, "\n".join([prose, duty]))
    assert jd.basic_qualifications == ["Bachelor's degree and five years building distributed Go services"]


def test_minimum_and_bonus_clauses_survive():
    secs = [jdtext.Section("Minimum qualifications", ["Minimum 5 years of C++"]), jdtext.Section("Bonus points", ["Bonus: experience with Rust"])]
    labels = {0: "basic_qualifications", 1: "preferred_qualifications"}
    jd = JobDescription(title="E", company="X", basic_qualifications=["- Minimum 5 years of C++"],
                        preferred_qualifications=["Bonus: experience with Rust"])
    ground_lists(jd, secs, labels, "Minimum 5 years of C++\nBonus: experience with Rust")
    assert jd.basic_qualifications == ["Minimum 5 years of C++"] and jd.preferred_qualifications == ["Bonus: experience with Rust"]


# Amazon 10608286: preferred list ended with the EEO statement and items kept "- " prefixes. Its values ARE all supported
# (jd.txt L4 "... an entrepreneurial spirit and commitment to engineering excellence", L14 "passionate group of innovators ...
# responsible and intelligent AI technologies"), so grounding must keep them. (The 2026-11-29 audit wrongly called two of them
# invented after reading lines cut at 220 characters; this test pins the correction.)
AMAZON_EEO = ("Amazon is an equal opportunity employer and does not discriminate on the basis of protected veteran status, disability, "
              "or other legally protected status.")
AMAZON_TEXT = "\n".join([
    "You'll use GenAI-powered development tools to enhance code quality and ship faster in a highly motivated, fast-paced, and "
    "collaborative team with an entrepreneurial spirit and commitment to engineering excellence.",
    "- Design and execute experiments to evaluate software solutions, ensuring data-driven optimization and measurable impact",
    "We are a passionate group of innovators dedicated to developing responsible and intelligent AI technologies.",
    "Our inclusive culture empowers Amazonians to deliver the best results for our customers.",
    AMAZON_EEO])
AMAZON_VALUES = ["Inclusive culture", "Entrepreneurial spirit", "Commitment to engineering excellence", "Passion for innovation",
                 "Responsible and intelligent AI technologies", "Collaboration", "Data-driven optimization"]


def test_amazon_boilerplate_and_bullets_are_removed_and_its_supported_values_kept():
    jd = JobDescription(title="Software Development Engineer", company="Amazon",
                        basic_qualifications=["- 3+ years of non-internship professional software development experience"],
                        preferred_qualifications=["- Bachelor's degree in computer science or equivalent", AMAZON_EEO],
                        values=list(AMAZON_VALUES))
    secs = [jdtext.Section("Basic Qualifications", ["- 3+ years of non-internship professional software development experience"]),
            jdtext.Section("Preferred Qualifications", ["- Bachelor's degree in computer science or equivalent", AMAZON_EEO])]
    removed = ground_lists(jd, secs, {0: "basic_qualifications", 1: "preferred_qualifications"}, AMAZON_TEXT)
    assert jd.basic_qualifications == ["3+ years of non-internship professional software development experience"]
    assert jd.preferred_qualifications == ["Bachelor's degree in computer science or equivalent"]
    assert jd.values == AMAZON_VALUES and any("boilerplate" in r for r in removed)


def test_an_unsupported_value_is_dropped():
    """Synthetic: nothing in the posting supports these, so they are not kept as the employer's values."""
    jd = JobDescription(title="E", company="X", values=["Customer obsession", "Radical candor", "Ownership"])
    ground_lists(jd, [], {}, "We build payments infrastructure.\nYou will own the ledger service end to end.")
    assert jd.values == []


def test_a_plural_in_the_posting_supports_a_singular_value():
    """Coram a6ceee18 jd.txt: 'Every person here has a voice, ships meaningful work, ...'"""
    jd = JobDescription(title="E", company="X", values=["ship meaningful work"])
    ground_lists(jd, [], {}, "Every person here has a voice, ships meaningful work, and helps shape how AI can make the world safer.")
    assert jd.values == ["ship meaningful work"]


def test_without_posting_text_values_are_left_alone():
    jd = JobDescription(title="E", company="X", values=["Curiosity"])
    ground_lists(jd, [], {}, "")
    assert jd.values == ["Curiosity"]


# Coram a6ceee18: "staff" was derived from the generic title "Member of Technical Staff"
@pytest.mark.parametrize("title,text,expected", [
    ("Member of Technical Staff, Full Stack", "At Coram AI, we're reimagining video security.", None),
    ("Staff Software Engineer", "", "staff"),
    ("Member of Technical Staff, Full Stack", "This is a staff-level position leading the platform.", "staff"),
])
def test_staff_seniority_needs_more_than_member_of_technical_staff(title, text, expected):
    jd = JobDescription(title=title, company="X", seniority="staff")
    ground_lists(jd, [], {}, text)
    assert jd.seniority == expected


def test_provenance_records_metadata_sources_without_touching_the_posting_text(tmp_path, monkeypatch):
    from jobagent.config import get_settings
    from jobagent.tools import scrape
    monkeypatch.setenv("STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("OUTPUTS_DIR", str(tmp_path / "outputs"))
    get_settings.cache_clear()
    try:
        text = "At Coram AI, we're reimagining video security.\n"
        posting = {"@type": "JobPosting", "title": "Member of Technical Staff, Full Stack",
                   "jobLocation": {"address": {"addressLocality": "Sunnyvale", "addressRegion": "California"}}}
        src = provenance("https://jobs.ashbyhq.com/coram-ai/a6ceee18", posting, ["Member of Technical Staff, Full Stack"],
                         ["Location\nSunnyvale, California\nCompensation\n$150K - $220K"], text, '[class*="ashby-job-posting-right-pane"]')
        jd = JobDescription(title="Member of Technical Staff, Full Stack", company="Coram AI", locations=["Sunnyvale, California"])
        _, out = scrape.save(jd, "https://jobs.ashbyhq.com/coram-ai/a6ceee18", text, src)
        assert (out / "jd.txt").read_text() == text                        # the posting text, unchanged
        saved = json.loads((out / "jd.source.json").read_text())
        assert saved["jsonld_jobposting"]["title"] == "Member of Technical Staff, Full Stack"
        assert "Sunnyvale" in saved["header_text"][0] and saved["visible_headings"] == ["Member of Technical Staff, Full Stack"]
        import hashlib
        assert saved["jd_txt_sha256"] == hashlib.sha256(text.encode()).hexdigest()
    finally:
        get_settings.cache_clear()



# --- review amendments (Codex, 2026-11-29T07:31Z) ------------------------------------------------------------------------

@pytest.mark.parametrize("duty", [
    "Implement E-Verify compliance checks in our onboarding service.",
    "Build pay transparency reporting for the HR analytics team.",
    "Support equal employment opportunity compliance reporting and audits.",
    "Design the reasonable accommodation request workflow in our HR portal.",
])
def test_real_duties_that_mention_legal_topics_are_kept(duty):
    jd = JobDescription(title="HR Systems Engineer", company="X", responsibilities=[duty])
    ground_lists(jd, [jdtext.Section("Responsibilities", [duty])], {0: "responsibilities"}, duty)
    assert jd.responsibilities == [duty]


@pytest.mark.parametrize("sentence", [
    AMAZON_EEO,
    "We are an equal opportunity employer.",
    "Acme is an Equal Opportunity / Affirmative Action employer.",
    "All qualified applicants will receive consideration for employment without regard to race, color, religion or sex.",
    "We participate in E-Verify.",
    "If you need a reasonable accommodation during the application process, contact us.",
])
def test_legal_disclaimer_sentences_are_removed_from_qualifications(sentence):
    jd = JobDescription(title="E", company="X", preferred_qualifications=["Experience with Rust", sentence])
    secs = [jdtext.Section("Preferred", ["Experience with Rust", sentence])]
    ground_lists(jd, secs, {0: "preferred_qualifications"}, "")
    assert jd.preferred_qualifications == ["Experience with Rust"]


def test_values_are_checked_against_the_whole_posting_not_its_first_120_characters():
    text = ("A" * 200) + "\nWe care deeply about customer obsession in everything we build.\n"
    jd = JobDescription(title="E", company="X", values=["Customer obsession"])
    ground_lists(jd, [], {}, text)
    assert jd.values == ["Customer obsession"]


@pytest.mark.parametrize("line", ["We do not value entrepreneurial spirit over teamwork.",
                                  "This is not a role for an entrepreneurial spirit."])
def test_a_negated_mention_does_not_support_a_value(line):
    jd = JobDescription(title="E", company="X", values=["Entrepreneurial spirit"])
    ground_lists(jd, [], {}, line)
    assert jd.values == []


ARRIVE_BASIC = "3+ years of software engineering or other closely related experience working in C#/.Net and React experience preferred."


def test_a_mixed_required_and_preferred_line_is_kept_as_written_and_flagged():
    jd = JobDescription(title="Software Engineer", company="Arrive Logistics", basic_qualifications=[ARRIVE_BASIC],
                        preferred_qualifications=["C#/.Net and React experience preferred."])
    secs = [jdtext.Section("What you'll need", [ARRIVE_BASIC])]
    changes = ground_lists(jd, secs, {0: "basic_qualifications"}, ARRIVE_BASIC)
    assert jd.basic_qualifications == [ARRIVE_BASIC]                       # wording and qualifier untouched
    assert any(c.startswith("flag: mixed required/preferred") for c in changes)


def test_the_extraction_input_carries_the_visible_header_as_separate_metadata():
    header = ["Location\nSunnyvale, California\nEmployment Type\nFull time\nCompensation\n$150K \u2013 $220K"]
    text = "At Coram AI, we're reimagining video security.\n"
    source = extraction_source(["Member of Technical Staff, Full Stack"], header, {"title": "Member of Technical Staff, Full Stack"}, text)
    assert "[visible posting header" in source and "Sunnyvale, California" in source and "$150K" in source
    assert source.index("[visible posting header") < source.index("[job description]")
    assert source.endswith("[job description]\n" + text)                 # the posting text itself is unchanged
    assert "[visible posting header" not in extraction_source([], [], None, text)
    assert len(extraction_source([], ["x" * 20000], None, text)) < 3500   # a huge pane cannot push the posting out


def test_provenance_keeps_the_review_flags():
    src = provenance("https://x", None, [], [], "t", None, ["flag: mixed required/preferred wording kept for review 'x'"])
    assert src["review_flags"] == ["flag: mixed required/preferred wording kept for review 'x'"]
