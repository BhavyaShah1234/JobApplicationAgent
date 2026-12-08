"""L09: a claimed percentage REDUCTION of a nonnegative duration above 100% is impossible; a speed-up above 100% is not.

Observed (Quantic, installed 8f02653): generated "Designed B-Star path planning algorithm, reducing computation time by 300% compared to
A-Star." (original=null, estimated=["300%"]) while the owner template says "... a path planning algorithm 300% faster than A-Star ...".
Scope is honest: the supported English wordings are listed in metric_direction's docstring, not every phrasing."""
import re
from types import SimpleNamespace

import pytest

from jobagent.state import JobDescription
from jobagent.tools import cover_letter as CL
from jobagent.tools import metric_direction as MD
from jobagent.tools import tailor as T

OBSERVED = "Designed B-Star path planning algorithm, reducing computation time by 300% compared to A-Star."
OWNER = "Designed B-Star, a path planning algorithm 300% faster than A-Star, for autonomous boats."
JD = JobDescription(title="Software Engineer", company="Example", responsibilities=["Build backend services"], technical_skills=["Python"])


def template(original=None):
    return SimpleNamespace(skills=[], tex="", roles=[SimpleNamespace(company="Example Lab", title="Engineer", dates="2024",
                                                                      bullets=[original] if original else [])])


def filled(*texts, original=None, estimated=True):
    texts = (*texts, "Built Python event handlers, reducing processing latency by 10%.") if len(texts) < 2 else texts
    bullets = [T.FillBullet(text=t, estimated=re.findall(r"[\d,.]+%", t) if estimated else [], duties=[0],
                            original=original if t == texts[0] else None) for t in texts]
    return T.Filled(summary="Software Engineer with Python experience.", roles=[T.FillRole(role=0, bullets=bullets)],
                    skills=[T.SkillLine(category="Languages", terms=["Python"]), T.SkillLine(category="Databases", terms=["SQL"]),
                            T.SkillLine(category="Cloud", terms=["AWS"])], notes="n")


def impossible(text):
    return [w for w in MD.contradictions(text) if "impossible duration reduction" in w]


@pytest.mark.parametrize("text", [
    OBSERVED, "Cut runtime by 150%.", "Reduced latency by 100.1%.", "Cut response time by 1,200%.", "Lowered the overall build time by 250 percent.",
    "Build time was reduced by 250 percent.", "Achieved a 300% reduction in processing time.", "Delivered a 400% execution time reduction.",
    "Reduced load time by 300% in a stress test.",                  # a test/trade-off word never excuses impossible arithmetic
    "Accepted a trade-off while reducing query latency by 500%.",
    "Reduced downtime by 120%, observed in production.",
    "Shipped with no outages, reducing runtime by 300%.",             # a negation in ANOTHER clause does not excuse the claim
    # parent review: an unrelated negative word or a quotation mark never waives an ASSERTED impossible result
    "Optimized deployment without downtime and reduced computation time by 300%.",
    "Not only reduced computation time by 300%, but also improved throughput.",
    "Solved a previously impossible scheduling problem by reducing runtime by 300%.",
    'Delivered a "300% reduction in runtime" for the service.',
    "Prevented rollbacks by reducing runtime by 300%.",              # 'prevented' governs rollbacks, not this reduction
    "Rejected claims about slowness and reduced runtime by 300%.",   # a new asserted action after a coordinator
    "Reduced runtime 300%.",
])
def test_impossible_duration_reductions_fail(text):
    assert impossible(text), text


@pytest.mark.parametrize("text", [
    OWNER, "Built a path planner 300% faster than A-Star.", "Increased speed by 300%.", "Cut runtime by 75%.", "Reduced latency by 100%.",
    "Reduced computation time by 99.9%.", "Cut latency from 300ms to 100ms.", "Reduced latency from 3,000 ms to 100 ms, a 96.7% drop.",
    "Achieved a 30% computation time reduction, followed by a 300% throughput gain.",
    "Reduced the overall computation time by 40% and raised throughput 300%.",
    "Improved throughput by 300%, reducing cost by 30%.",
    "Reduced runtime to 200% of the target from 400%.",              # percent OF a reference, never a reduction BY 200%
    "Reduced latency by 75% and improved throughput by 300%.",
])
def test_speedups_and_possible_reductions_are_allowed(text):
    assert not impossible(text), text


@pytest.mark.parametrize("text", [
    "Avoided reducing latency by 300%, which is impossible.",
    "Rejected the claim of \"reducing latency by 300%\".",
    "Reducing runtime by 300% is impossible, so the report was corrected.",
    "Prevented a bad report that said we were reducing response time by 400%.",      # restored in full: reported speech that is rejected
    "Prevented reports of reducing response time by 400%.",
    "Rejected a claim that response time was reduced by 400%.",
    'Documented why "reduced runtime by 300%" is impossible.',
    "Never claimed that processing time was reduced by 300%.",
])
def test_negated_rejected_or_quoted_references_are_not_claims(text):
    assert not impossible(text), text


def test_direction_semantics_are_unchanged():
    assert MD.contradictions("Built scalable systems, increasing API response time by 28%.")
    assert not MD.contradictions("Built Python event handlers, reducing processing latency by 10%.")
    assert MD.contradictions("Reduced throughput by 20% in Python services.")


def test_tailor_quality_rejects_the_observed_generated_bullet_even_when_estimated_and_the_source_has_300_percent_faster():
    issues = T.quality(template(OWNER), JD, filled(OBSERVED, estimated=True))
    assert any("impossible duration reduction" in i for i in issues), issues
    assert any("impossible duration reduction" in i for i in T.quality(template(OWNER), JD, filled(OBSERVED, estimated=False)))


def test_tailor_quality_accepts_the_owner_wording_and_a_correct_generated_speedup():
    assert not any("impossible duration" in i for i in T.quality(template(), JD, filled("Designed B-Star, a path planning algorithm 300% faster than A-Star.")))


def test_owner_verbatim_bullet_is_not_judged_here():
    # a template original is the owner's own recorded wording: never judged or flipped by this generated-text check
    f = filled(OBSERVED, original=0)
    assert not any("impossible duration" in i for i in T.quality(template(OBSERVED), JD, f))
    assert any("impossible duration" in i for i in T.quality(template(), JD, filled(OBSERVED, original=0)))   # claimed original that is not one


RESUME = "Jane Doe. Designed B-Star, a path planning algorithm 300% faster than A-Star. Built Python services, reducing computation time by 300%."


def letter(*s):
    return CL.Letter(salutation="Dear Team,", closing="Sincerely", paragraphs=[
        CL.Paragraph(text="I am excited to apply.", evidence=["x"]), CL.Paragraph(text=" ".join(s), evidence=["x"]),
        CL.Paragraph(text="Thank you for your time.", evidence=["x"])])


def test_first_person_letter_claim_is_rejected_even_when_the_resume_carries_the_same_digits():
    issues = CL.consistency(letter("I reduced computation time by 300% in my path planning work."), RESUME, JD, "")
    assert any("impossible duration reduction" in i for i in issues), issues


def test_letter_speedup_and_possible_reduction_pass_this_check():
    for s in ("I built a path planner 300% faster than A-Star.", "I reduced computation time by 75% in Python."):
        assert not any("impossible duration" in i for i in CL.consistency(letter(s), RESUME, JD, "")), s
