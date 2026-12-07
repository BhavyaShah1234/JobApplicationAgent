"""Document reliability followups from the f710 Zoox/Quantic failures.

Zoox: a 450-character, four-sentence Summary passed the writer schema (length only) and failed the later section validator,
so repair spent whole-resume rounds and a fresh draft. Quantic: the cover letter's "AI-driven solutions" was rejected as an
unknown technology although AI is named by the posting and the resume.
"""
import pytest
from pydantic import ValidationError

from jobagent.state import JobDescription
from jobagent.steps import multi_agent as M
from jobagent.tools import cover_letter as CL

GOOD = ("Platform engineer building Python and Kubernetes services for data pipelines. Improves CI reliability and release "
        "tooling across teams. Brings hands-on experience with observability and incident response.")
FOUR_SENTENCES_450 = ("Platform engineer building Python services for data pipelines. Improves CI reliability and release "
                      "tooling for many teams. Operates Kubernetes deployments with careful rollouts and clear runbooks. "
                      "Mentors engineers on testing practice and on-call habits across the whole organization every quarter.")
assert len(FOUR_SENTENCES_450) <= 450


@pytest.fixture(autouse=True)
def _declared_years(monkeypatch):
    monkeypatch.setattr(M.T, 'declared_claims', lambda: {'years_experience': 5})


# --- Summary shape ---------------------------------------------------------------------------------------------------

def test_hard_limits_are_450_characters_and_three_sentences_with_400_only_the_aim():
    assert (M.T.SUMMARY_TARGET, M.T.SUMMARY_MAX) == (400, 450)
    three_at_430 = ("A" * 140 + ". ") * 3
    three_at_430 = three_at_430.strip()[:430].rstrip('. ') + "."
    assert 400 < len(three_at_430) <= 450 and M.summary_shape_issue(three_at_430) is None   # over the aim is accepted
    assert M.summary_issues(three_at_430, False) == []


def test_four_sentences_within_450_names_the_sentence_limit_not_the_length():
    text = "One real sentence here. Two real sentences here. Three real sentences here. Four real sentences here."
    assert len(text) < 450
    issue = M.summary_shape_issue(text)
    assert issue and "4 sentences" in issue and "Broken limit: 4 sentences (write 2-3)" in issue
    assert "characters (never over" not in issue.split("Broken limit:")[1]      # length was not the broken limit
    assert "never over 450" in issue and "400" in issue                           # 400 is the aim, 450 the hard maximum


def test_over_450_characters_names_the_length_limit():
    text = "Platform engineer " + "building reliable systems " * 20 + "today."
    issue = M.summary_shape_issue(text)
    assert issue and f"{len(text)} characters (never over 450" in issue and "sentences (write" not in issue


@pytest.mark.parametrize('text', [
    "Engineer shipping JVM services, e.g. Kafka consumers on Python 3.11. Runs Node.js 20 and PostgreSQL 16 in production. "
    "Supports U.S. customers with on-call rotations.",
    "Sr. Engineer using Terraform vs. manual provisioning. Operates AWS and GCP. Reduces toil.",
])
def test_abbreviations_and_technology_versions_do_not_add_sentences(text):
    assert len(M.summary_sentences(text)) <= 3
    assert M.summary_shape_issue(text) is None


def test_a_real_fourth_sentence_after_a_company_style_abbreviation_is_still_counted():
    text = "Built services at Acme Inc. Improved reliability. Cut release time. Mentored engineers."
    assert len(M.summary_sentences(text)) == 4                                    # "Inc." can end a sentence: not exempted
    assert M.summary_shape_issue(text)


@pytest.mark.parametrize('country', ['U.S.', 'U.K.'])
def test_a_country_abbreviation_cannot_hide_a_real_fourth_sentence(country):
    text = f"Engineer supporting customers in the {country} Built reliable APIs. Reduced operational delays. Mentored teammates."
    assert len(M.summary_sentences(text)) == 4
    assert M.summary_shape_issue(text)


# --- the real section pipeline, fake model ---------------------------------------------------------------------------

class _Calls:
    def __init__(self, candidates):
        self.candidates, self.calls, self.errors = list(candidates), 0, []


def _fake_model_pipeline(monkeypatch, tmp_path, candidates):
    """Drive M._run_agent with a fake structured_invoke that retries like the real one: each candidate is validated through the
    schema the pipeline passed (so its bound validators run) and a rejection's message is the next attempt's feedback."""
    state = _Calls(candidates)

    def fake_invoke(model, schema, messages, **kwargs):
        state.calls += 1
        for text in state.candidates:
            try:
                return schema(summary=text)
            except ValidationError as exc:
                state.errors.append(str(exc))
        raise M.llm.StructuredError('every attempt rejected', 'validation')

    monkeypatch.setattr(M.llm, 'writer', lambda *a, **kw: object())
    monkeypatch.setattr(M.llm, 'structured_invoke', fake_invoke)
    monkeypatch.setattr(M, '_section_messages', lambda *a, **kw: [])
    return state, {'job_dir': tmp_path, 'models': {'summary': 'fixture'}, 'log': lambda _: None}


def test_four_sentence_summary_is_corrected_inside_the_one_bounded_summary_call(monkeypatch, tmp_path):
    state, ctx = _fake_model_pipeline(monkeypatch, tmp_path, [FOUR_SENTENCES_450, GOOD])
    agent, out = M._run_agent(ctx, 'summary', None, [], '')
    assert agent == 'summary' and out.summary == GOOD
    assert state.calls == 1                                                          # no extra whole-section/fresh-draft round
    assert state.errors and "4 sentences" in state.errors[0] and "Broken limit" in state.errors[0]


def test_summary_that_never_meets_the_shape_is_not_returned_or_truncated(monkeypatch, tmp_path):
    state, ctx = _fake_model_pipeline(monkeypatch, tmp_path, [FOUR_SENTENCES_450])
    assert M._run_agent(ctx, 'summary', None, [], '') == ('summary', None)           # the previous Summary is kept; nothing invalid
    assert state.calls == 1 and state.errors


def test_valid_summary_with_abbreviation_and_versions_passes_the_pipeline_unchanged(monkeypatch, tmp_path):
    text = "Engineer shipping Kafka consumers, e.g. on Python 3.11 and Node.js 20. Supports U.S. customers on call."
    state, ctx = _fake_model_pipeline(monkeypatch, tmp_path, [text])
    assert M._run_agent(ctx, 'summary', None, [], '')[1].summary == text and not state.errors


def test_summary_repair_still_rejects_an_unchanged_answer_in_the_incremental_path(monkeypatch, tmp_path):
    """The new shape guard composes with, and does not replace, the existing unchanged-answer guard."""
    seen = {}

    def fake_invoke(ctx, stage, model, schema, messages, **kwargs):
        seen['validator'] = kwargs['validator']
        return schema(summary=GOOD)

    monkeypatch.setattr(M.llm, 'writer', lambda *a, **kw: object())
    monkeypatch.setattr(M, '_section_messages', lambda *a, **kw: [])
    monkeypatch.setattr(M, '_invoke', fake_invoke)
    f = type('F', (), {'summary': GOOD})()
    ctx = {'job_dir': tmp_path, 'models': {'summary': 'fixture'}, 'log': lambda _: None, 'incremental': True}
    M._run_agent(ctx, 'summary', f, ['Fix the unsupported claim.'], '')
    with pytest.raises(ValueError, match='unchanged'):
        seen['validator'](type('D', (), {'summary': GOOD})())
    with pytest.raises(ValueError, match='sentences'):
        seen['validator'](type('D', (), {'summary': FOUR_SENTENCES_450})())


# --- cover letter: grounded derived descriptors ------------------------------------------------------------------------

RESUME = r"""\begin{document}
\section{Summary}
\small{Software engineer building Python, React and PostgreSQL platforms and ML features.}
\section{Experience}
      \resumeItemListStart
        \resumeItem{Built Python services on AWS, cutting failed runs 45\%.}
      \resumeItemListEnd
\end{document}
"""
AI_COMPANY = "Acme's learning platform includes an AI Tutor and AI Advisor."
PLAIN_JD = JobDescription.model_validate({"title": "Software Engineer", "company": "Acme", "locations": ["Remote"], "req_id": "1"})


def _letter(sentence: str) -> CL.Letter:
    return CL.Letter(salutation="Dear Acme Hiring Team,", closing="Sincerely", paragraphs=[
        CL.Paragraph(text="Introduction.", evidence=[]), CL.Paragraph(text="Experience.", evidence=[]),
        CL.Paragraph(text=sentence, evidence=[])])                       # Letter requires at least three paragraphs


def _issues(sentence: str, jd=PLAIN_JD, resume=RESUME, company=AI_COMPANY):
    return CL.consistency(_letter(sentence), CL.resume_text(resume), jd, company)


def test_ai_driven_is_accepted_when_ai_is_grounded_in_the_sources():
    assert not [i for i in _issues("I enjoy scalable platforms and AI-driven solutions at Acme.") if 'AI-driven' in i]


def test_ai_driven_is_still_flagged_when_no_source_names_ai():
    resume = RESUME.replace(" and ML features", "")
    assert any('AI-driven' in i for i in _issues("I enjoy scalable platforms and AI-driven solutions at Acme.", PLAIN_JD, resume, ""))


@pytest.mark.parametrize('variant', ['AI-Driven', 'AI-Powered', 'AI-DRIVEN'])
def test_descriptor_suffix_case_variants_are_grounded_like_the_lowercase_form(variant):
    assert CL._grounded_descriptor(variant, 'python ai tutor')
    assert not CL._grounded_descriptor(variant, 'python')


@pytest.mark.parametrize('name', ['Kubernetes-native', 'Snowflake-based'])
def test_derived_descriptor_of_an_unknown_technology_is_still_flagged(name):
    assert any(name in i for i in _issues(f"I enjoy {name} platforms at Acme."))


def test_non_descriptor_suffix_is_still_flagged_even_with_a_grounded_base():
    assert any('AWS-certified' in i for i in _issues("I enjoy being an AWS-certified engineer at Acme."))
    assert not CL._grounded_descriptor('AWS-certified', 'aws python')
    assert CL._grounded_descriptor('AWS-based', 'aws python') and not CL._grounded_descriptor('AWS-based', 'python')


def test_aws_certified_claim_is_not_rescued_by_the_descriptor_rule():
    issues = _issues("As an AWS-certified engineer I build reliable services.")
    assert any('AWS-certified' in i or 'qualification' in i or 'certification' in i for i in issues)
