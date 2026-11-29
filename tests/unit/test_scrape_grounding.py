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
from jobagent.tools.scrape import ground_lists, provenance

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


# Amazon 10608286: preferred list ended with the EEO statement; values were partly invented; items kept "- " prefixes
AMAZON_EEO = ("Amazon is an equal opportunity employer and does not discriminate on the basis of protected veteran status, disability, "
              "or other legally protected status.")
AMAZON_TEXT = "\n".join([
    "- Design and build robust, scalable software systems that enhance product experiences, collaborating closely with product managers",
    "- Design and execute experiments to evaluate software solutions, ensuring data-driven optimization and measurable impact",
    "- Contribute directly to critical system components, writing high-quality code that ensures engineering excellence",
    "Our inclusive culture empowers Amazonians to deliver the best results for our customers.",
    AMAZON_EEO])


def test_amazon_boilerplate_bullets_and_invented_values_are_removed():
    jd = JobDescription(title="Software Development Engineer", company="Amazon",
                        basic_qualifications=["- 3+ years of non-internship professional software development experience"],
                        preferred_qualifications=["- Bachelor's degree in computer science or equivalent", AMAZON_EEO],
                        values=["Inclusive culture", "Entrepreneurial spirit", "Commitment to engineering excellence",
                                "Passion for innovation", "Collaboration", "Data-driven optimization"])
    secs = [jdtext.Section("Basic Qualifications", ["- 3+ years of non-internship professional software development experience"]),
            jdtext.Section("Preferred Qualifications", ["- Bachelor's degree in computer science or equivalent", AMAZON_EEO])]
    removed = ground_lists(jd, secs, {0: "basic_qualifications", 1: "preferred_qualifications"}, AMAZON_TEXT)
    assert jd.basic_qualifications == ["3+ years of non-internship professional software development experience"]
    assert jd.preferred_qualifications == ["Bachelor's degree in computer science or equivalent"]
    assert jd.values == ["Inclusive culture", "Commitment to engineering excellence", "Collaboration", "Data-driven optimization"]
    assert any("boilerplate" in r for r in removed) and any("Entrepreneurial" in r for r in removed)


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
