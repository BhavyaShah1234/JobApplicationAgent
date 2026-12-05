"""Written zero-quality outcomes retain same-role quantitative review provenance."""
import pytest

from jobagent.state import JobDescription
from jobagent.tools import number_claims as NC
from jobagent.tools import tailor as T
from test_figure_provenance import TEX2, check


@pytest.mark.parametrize("text,token", [
    ("Executed large-scale projects using Azure DevOps, delivering on time with zero defects.", "0defect"),
    ("Shipped releases with 0 defects.", "0defect"),
    ("Deployed with no production defects.", "0defect/scope:production"),
    ("Delivered zero-downtime deployments.", "0downtime"),
    ("Reported zero critical errors.", "0error/scope:critical"),
    ("Completed migrations with no outages.", "0outage"),
    ("Shipped without regressions, with zero reported incidents.", "0incident/scope:reported"),
    ("Reduced failures by zero percent.", "0%"),
])
def test_zero_outcomes_are_noun_bound_quantitative_claims(text, token):
    assert token in NC.metric_tokens(text)


@pytest.mark.parametrize("text", [
    "Used zero-shot models with PyTorch.", "Designed zero trust systems.",
    "Adopted zero-trust services.", "Patched zero-day vulnerabilities.",
    "A non-zero error rate remains.", "Used Python 3.11 and ISO 27001.",
    "Wrote error handling and defect reports.",
])
def test_technical_zero_names_and_nonzero_are_not_zero_outcomes(text):
    assert not NC.metric_tokens(text)


def test_live_untracked_zero_defects_bullet_is_added_once_for_review():
    text = "Executed large-scale projects using Azure DevOps, delivering on time with zero defects."
    assert check(text, role=1) == ["zero defects"]
    assert check(text, role=1, estimated=["0 defects"]) == ["0 defects"]
    assert check(text, role=1, estimated=["zero defects"]) == ["zero defects"]


def test_zero_errors_does_not_vouch_for_zero_defects_or_one_defect():
    tags = check("Shipped with zero defects.", role=1, estimated=["zero errors", "1 defect"])
    assert tags == ["zero defects"]
    assert NC.metric_tokens("zero errors") != NC.metric_tokens("zero defects")
    assert NC.metric_tokens("zero defects") != NC.metric_tokens("1 defect")


def test_source_zero_is_bound_to_the_role_and_normalized_spelling():
    source = TEX2.replace("Built a PyTorch pipeline cutting latency 30\\%.", "Shipped releases with zero defects.")
    def tags(role):
        bullet = T.FillBullet.model_construct(text="Delivered with 0 defects.", duties=[], original=None, estimated=[])
        filled = T.Filled.model_construct(summary="Engineer", roles=[T.FillRole.model_construct(role=role, bullets=[bullet])], skills=[], notes="")
        T.fill_checks(T.parse(source), JobDescription(title="Engineer", company="Example"), filled)
        return bullet.estimated
    assert "zero defects" in source
    assert tags(0) == []
    assert tags(1) == ["0 defects"]
