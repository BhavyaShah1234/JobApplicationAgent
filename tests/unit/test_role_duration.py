"""Real accepted duration contradictions and conservative negative controls."""
import pytest

from jobagent.tools import role_duration as D


@pytest.mark.parametrize('text,dates', [
    ('In 12 months, designed new features and became a go-to expert.', 'August 2023 – May 2024'),
    ('Deployed forecasting models as services using Azure DevOps pipelines in 6 months.', 'May 2026 – August 2026'),
])
def test_live_elapsed_completion_exceeds_locked_role_dates(text, dates):
    assert D.contradictions(text, dates)


@pytest.mark.parametrize('text,dates', [
    ('Deployed forecasting models using Python in 4 months.', 'May 2026 – August 2026'),
    ('Shipped Python pipelines in 3 months.', 'May 2025 – May 2026'),
    ('Built models predicting demand in 12 months.', 'May 2026 – August 2026'),
    ('Built forecasting horizons in 12 months.', 'May 2026 – August 2026'),
    ('Designed a schedule that retires legacy servers in 24 months.', 'May 2026 – August 2026'),
    ('Developed a churn model that flags cancellations in 12 months.', 'May 2026 – August 2026'),
    ('Built Python models for 12 months of historical data.', 'May 2026 – August 2026'),
    ('The company shipped its product in 12 months.', 'May 2026 – August 2026'),
    ('In 12 months, you will design new features.', 'May 2026 – August 2026'),
    ('In 12 months, designed new features.', '2023 – 2024'),
    ('In 12 months, designed new features.', ''),
])
def test_valid_or_ambiguous_durations_are_not_deterministically_rejected(text, dates):
    assert not D.contradictions(text, dates)


def test_current_role_uses_local_date_and_inclusive_bound(monkeypatch):
    from datetime import date
    import jobagent.clock
    monkeypatch.setattr(jobagent.clock, 'today', lambda: date(2026, 12, 5))
    assert not D.contradictions('Built Python services in 12 months.', 'January 2026 – Present')
    assert D.contradictions('Built Python services in 13 months.', 'January 2026 – Present')


def test_public_quality_gate_rejects_new_contradiction_but_preserves_original():
    from types import SimpleNamespace
    from jobagent.state import JobDescription
    from jobagent.tools import tailor as T
    text = 'Deployed Python forecasting services using Azure in 6 months.'
    role = T.Role('', 'Engineer', 'Example', ['Built Python forecasting services.'], (0, 0),
                  dates='May 2026 – August 2026')
    resume = SimpleNamespace(tex='', skills=[], roles=[role])
    bullet = T.FillBullet.model_construct(text=text, duties=[], original=None, estimated=['6 months'])
    filled = T.Filled.model_construct(summary='', skills=[], notes='', roles=[
        T.FillRole.model_construct(role=0, bullets=[bullet])])
    jd = JobDescription(title='Engineer', company='Target', technical_skills=['Python', 'Azure'])
    assert any('exceeding even the inclusive 4-month' in issue for issue in T.quality(resume, jd, filled))
    role.bullets = [text]
    bullet.original = 0
    assert not any('inclusive 4-month' in issue for issue in T.quality(resume, jd, filled))
