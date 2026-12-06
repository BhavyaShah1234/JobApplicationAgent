"""Live MongoDB counterexamples: numeric coincidences cannot establish outcomes."""
from types import SimpleNamespace

import pytest

from jobagent.state import JobDescription
from jobagent.tools import number_claims as NC, tailor as T


def estimates(text, *, own="Built Python services.", other="", posted=(), tags=()):
    """Use the public reconciliation path with separate employer evidence."""
    resume = SimpleNamespace(tex=own + " " + other, roles=[
        T.Role("", "Engineer", "Owner role", [own], (0, 0)),
        T.Role("", "Engineer", "Other role", [other], (0, 0))])
    bullet = T.FillBullet.model_construct(text=text, duties=[], original=None, estimated=list(tags))
    filled = T.Filled.model_construct(summary="", skills=[], notes="", roles=[
        T.FillRole.model_construct(role=0, bullets=[bullet])])
    jd = JobDescription(title="Engineer", company="Target", responsibilities=list(posted),
                        technical_skills=["Python 3.11", "CUDA 12", "ISO 27001"])
    T.fill_checks(resume, jd, filled)
    return bullet.estimated


@pytest.mark.parametrize("text,token", [
    ("Resolved 15+ customer-reported issues using Python.", "15issue"),
    ("Migrated 2TB of files to Azure Blob Storage.", "2tb"),
    ("Shipped Python pipelines to production in 3 months.", "3month"),
    ("Processed 10K+ samples using Python.", "10000sample"),
    ("Generated 50+ daily reports using Python.", "50report/day"),
])
def test_live_unlisted_figures_become_role_bound_review_items(text, token):
    tags = estimates(text, other="Wrote 15 reports and migrated 2 TB.",
                     posted=["Resolve 15 issues; move 2 TB; deliver in 3 months; 50 reports."])
    assert token in {t for tag in tags for t in NC.metric_tokens(tag)}, tags


@pytest.mark.parametrize("text", [
    "Resolved 15+ customer-reported issues using Python.",
    "Migrated 2TB of files to Azure Blob Storage, cutting latency to 100ms.",
])
def test_same_role_own_figures_are_not_estimates(text):
    assert estimates(text, own=text) == []


def test_one_tag_does_not_hide_another_figure_in_the_same_bullet():
    tags = estimates("Migrated 2TB of files to Azure Blob Storage, cutting latency to 100ms.", tags=["100ms"])
    assert {"2tb", "100ms"} <= {t for tag in tags for t in NC.metric_tokens(tag)}
    assert len(tags) == 2


def test_unknown_count_cannot_borrow_the_postings_or_another_roles_digits():
    assert estimates("Calibrated 17 widgets with Python.", other="Configured 17 services.",
                     posted=["17 widgets are installed in the target's factory."])


@pytest.mark.parametrize("text", [
    "Used Python 3.11 with CUDA 12 and ISO 27001.",
    "Deployed YOLOv8 to EC2 using S3 and HTTP/2.",
    "Maintained C++17 services with TLS 1.3 and SOC 2 controls.",
])
def test_versions_identifiers_and_standards_are_not_outcome_estimates(text):
    assert estimates(text) == []


@pytest.mark.parametrize("compact,spaced", [("2TB", "2 TB"), ("1.5GB", "1.5 GB"), ("400MB", "400 MB")])
def test_compact_storage_size_is_the_same_measurement(compact, spaced):
    assert NC.metric_tokens("Moved " + compact) == NC.metric_tokens("Moved " + spaced)
    assert NC.metric_tokens("Moved " + compact)


def test_reconciliation_is_idempotent_and_keeps_both_quantities():
    text = "Resolved 15+ customer-reported issues and moved 2TB using Python."
    first = estimates(text)
    assert estimates(text, tags=first) == first
    assert len(first) == 2


@pytest.mark.parametrize('text,expected', [
    ('Cut open defects from 40 to 3.', {'40', '3'}),
    ('Grew the record set to 1,000.', {'1000'}),
    ('Raised the detector to 0.92 F1 score.', {'0.92'}),
    ('Improved the rating from 3.2 to 4.8.', {'3.2', '4.8'}),
])
def test_terminal_and_decimal_result_figures_do_not_disappear(text, expected):
    assert expected <= set(estimates(text))


@pytest.mark.parametrize('text', [
    'Built ROS 2 nodes for the system.',
    'Used GPT-4 and Llama 3 to explain results.',
    'Updated the library to version 1.2.3.',
])
def test_explicit_tool_version_syntax_is_not_an_outcome(text):
    assert estimates(text) == []
