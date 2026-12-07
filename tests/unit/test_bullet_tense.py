"""Mixed-tense generated bullets are findings; correct tense is never touched."""
from types import SimpleNamespace

import pytest

from jobagent.state import JobDescription
from jobagent.tools import bullet_tense as BT, tailor as T

ENDED = 'May 2025 – May 2026'
CURRENT = 'January 2026 – Present'


@pytest.mark.parametrize('text,dates', [
    ('Benchmark foundation models using PyTorch and built segmentation pipelines with OpenCV, improving explainability scores by 25%.', ENDED),
    ('Benchmark AI models and built OpenCL segmentation pipelines, improving decision accuracy by 12%.', ENDED),
    ('Benchmark AI models and shipped OpenCL segmentation pipelines.', ENDED),
    ('Build backend services and shipped releases weekly.', CURRENT),
    ('Benchmark models that were trained remotely and built pipelines.', ENDED),
    ('Build backend services with Go.', ENDED),
    ('Design systems and built tools.', CURRENT),
])
def test_the_exact_bad_verb_sequences_are_flagged(text, dates):
    assert BT.contradictions(text, dates)


@pytest.mark.parametrize('text,dates', [
    ('Benchmarked foundation models using PyTorch and built segmentation pipelines.', ENDED),
    ('Reduced build time by 30% and improved deployment speed.', ENDED),
    ('Build backend services and ship releases weekly.', CURRENT),
    ('Build backend services with Go.', CURRENT),
    ('Test automation framework designed for the lab.', ENDED),
    ('Benchmark suites were reviewed and approved by the team.', ENDED),
    ('Build inference services and distributed storage systems.', CURRENT),
    ('Build inference services and managed Kubernetes clusters.', CURRENT),
    ('Develop navigation software and improved diagnostics.', CURRENT),
    ('Develop navigation software and embedded systems.', CURRENT),
    ('Benchmark suites and improved diagnostics accelerated incident response.', ENDED),
    ('Led a team that built and deployed services.', ENDED),
    ('', ENDED),
])
def test_correct_past_tense_and_consistent_current_role_present_tense_are_allowed(text, dates):
    assert not BT.contradictions(text, dates)


def test_the_check_only_reports_and_never_rewrites():
    text = 'Benchmark models and built tools.'
    BT.contradictions(text, ENDED)
    assert text == 'Benchmark models and built tools.'


def _quality(text, dates, original=None, own=('Built Python services.',)):
    role = T.Role('', 'Engineer', 'Example', list(own), (0, 0), dates=dates)
    resume = SimpleNamespace(tex='', skills=[], roles=[role])
    bullet = T.FillBullet.model_construct(text=text, duties=[], original=original, estimated=[])
    filled = T.Filled.model_construct(summary='', skills=[], notes='', roles=[T.FillRole.model_construct(role=0, bullets=[bullet])])
    jd = JobDescription(title='Engineer', company='Target', technical_skills=['Python'])
    return resume, role, T.quality(resume, jd, filled)


def test_the_public_quality_gate_reports_a_mixed_bullet_but_not_a_verbatim_original():
    text = 'Benchmark Python models and built segmentation pipelines, improving accuracy by 12%.'
    _, _, issues = _quality(text, ENDED)
    assert any('mixes tenses' in issue for issue in issues)
    _, _, issues = _quality(text, ENDED, original=0, own=(text,))
    assert not any('mixes tenses' in issue for issue in issues)
