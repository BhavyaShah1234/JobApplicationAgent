"""Exercise actual duplicate findings through the native repair dispatch path."""

from types import SimpleNamespace

import pytest

from jobagent.state import JobDescription
from jobagent.steps import multi_agent as M


def _case():
    """Compact version of the live repeated SSE duty across separate employers."""
    template = SimpleNamespace(tex='', skills=[], roles=[
        SimpleNamespace(title='Engineer', company=company, dates='2025', bullets=[])
        for company in ('First Employer', 'Second Employer')
    ])
    jd = JobDescription(title='Engineer', company='Target', responsibilities=[
        'Manage SSE pipelines with ClangTidy.', 'Deploy Docker containers.',
        'Build Grafana dashboards.', 'Diagnose deterministic failures with GDB.',
    ], technical_skills=['ClangTidy', 'Docker', 'Grafana', 'GDB'])
    repeated = 'Managed SSE pipelines with ClangTidy, cutting failed CI runs by 20%.'
    filled = M.T.Filled(summary='Engineer with production systems experience.', notes='', skills=[
        M.T.SkillLine(category=category, terms=[term])
        for category, term in [('Languages', 'Python'), ('Containers', 'Docker'), ('Debugging', 'GDB')]
    ], roles=[
        M.T.FillRole(role=0, bullets=[
            M.T.FillBullet(text=repeated, duties=[0], estimated=['20%']),
            M.T.FillBullet(text='Deployed Docker containers, reducing release failures by 25%.', duties=[1], estimated=['25%']),
        ]),
        M.T.FillRole(role=1, bullets=[
            M.T.FillBullet(text=repeated, duties=[0], estimated=['20%']),
            M.T.FillBullet(text='Built Grafana dashboards, reducing reporting time by 30%.', duties=[2], estimated=['30%']),
        ]),
    ])
    return template, jd, filled


@pytest.mark.parametrize('incremental', [False, True])
def test_real_duplicate_findings_allow_distinct_duty_repair(tmp_path, monkeypatch, incremental):
    """The producer's real wording must reach coverage-aware repair in both writers."""
    template, jd, filled = _case()
    findings = M.T.duplicates(template, filled, substantive=True)
    assert len(findings) == 1 and 'repeat each other' in findings[0]
    context = {'incremental': incremental, 'r': template, 'jd': jd, 'job_dir': tmp_path,
               'models': {'experience': 'unused-offline-model'}, 'log': lambda _: None}
    monkeypatch.setattr(M.llm, 'writer', lambda *args, **kwargs: object())
    monkeypatch.setattr(M.T, 'facts_block', lambda: 'Use authorized candidate drafting policy.')
    calls = []

    def invoke(ctx, agent, model, schema, messages, **kwargs):
        calls.append(schema)
        assert issubclass(schema, M.IncrementalRepair)
        assert 'ACROSS THE WHOLE EXPERIENCE SECTION' in messages[0].content
        assert 'jd_items' in messages[-1].content
        repair = schema.model_validate({'fixes': [{
            'role': 1, 'bullet': 1,
            'text': 'Diagnosed deterministic failures with GDB, reducing incident recovery to 12 min.',
            'duties': [3], 'estimated': ['12 min'],
        }]})
        kwargs['validator'](repair)
        return repair

    monkeypatch.setattr(M, '_invoke', invoke)
    agent, repair = M._run_agent(context, 'experience', filled, findings, '')
    assert agent == 'experience' and len(calls) == 1 and repair is not None
    corrected = M._merge(context, filled, {'experience': repair})
    assert M.T.duplicates(template, corrected, substantive=True) == []
    assert M.T.fill_checks(template, jd, corrected, 8)[0] == []
    assert M.T.quality(template, jd, corrected) == []
    assert corrected.roles[0] == filled.roles[0]
    assert filled.roles[1].bullets[0].duties == [0]  # Never mutate the retained draft.


@pytest.mark.parametrize('incremental', [False, True])
def test_local_result_finding_stays_wording_only(tmp_path, monkeypatch, incremental):
    """An ordinary quality fix must not gain permission to retag unrelated duties."""
    template, jd, filled = _case()
    filled.roles[1].bullets[0] = M.T.FillBullet(
        text='Diagnosed deterministic failures with GDB.', duties=[3])
    findings = M.T.quality(template, jd, filled)
    assert len(findings) == 1 and findings[0].endswith('states no result')
    context = {'incremental': incremental, 'r': template, 'jd': jd, 'job_dir': tmp_path,
               'models': {'experience': 'unused-offline-model'}, 'log': lambda _: None}
    monkeypatch.setattr(M.llm, 'writer', lambda *args, **kwargs: object())
    monkeypatch.setattr(M.T, 'facts_block', lambda: 'Use authorized candidate drafting policy.')

    def invoke(ctx, agent, model, schema, messages, **kwargs):
        assert schema is M.T.Repair
        assert 'wording-only repair' in messages[-1].content
        repair = schema.model_validate({'fixes': [{
            'role': 1, 'bullet': 1,
            'text': 'Diagnosed deterministic failures with GDB, reducing incident recovery to 12 min.',
            'estimated': ['12 min'],
        }]})
        kwargs['validator'](repair)
        return repair

    monkeypatch.setattr(M, '_invoke', invoke)
    _, repair = M._run_agent(context, 'experience', filled, findings, '')
    assert repair is not None and repair.fixes[0].duties == [3]
    corrected = M._merge(context, filled, {'experience': repair})
    assert M.T.quality(template, jd, corrected) == []
    assert corrected.roles[0] == filled.roles[0]
