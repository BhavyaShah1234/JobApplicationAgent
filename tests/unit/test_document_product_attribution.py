"""Bind product-attribution review to real displayed roles without banning tool use."""

import json
from types import SimpleNamespace as NS

import pytest

from jobagent.state import JobDescription
from jobagent.steps import multi_agent as M
from jobagent.tools import document_review as R, incremental_documents as I, tailor as T


def _world(tmp_path, monkeypatch, text=None):
    monkeypatch.setattr(T, 'declared_claims', lambda: {'years_experience': 5})
    monkeypatch.setattr(I, 'review_model', lambda *args, **kwargs: object())
    template = NS(tex='', skills=[], roles=[
        NS(company='Logos Robotics Lab', title='Engineer', dates='2026', bullets=['Built Python APIs.']),
        NS(company='Other Employer LLC', title='Engineer', dates='2025', bullets=['Built Docker services.']),
    ])
    filled = T.Filled(summary='Engineer with reliable distributed systems experience.', notes='', skills=[
        T.SkillLine(category=c, terms=[v]) for c, v in
        [('Languages', 'Python'), ('Containers', 'Kubernetes'), ('Databases', 'MongoDB Atlas')]], roles=[
            T.FillRole(role=0, bullets=[
                T.FillBullet(text=text or 'Integrated Kubernetes with MongoDB Atlas, reducing deployment time by 20%.',
                             duties=[0], estimated=['20%']),
                T.FillBullet(text='Built Python APIs, reducing failed requests by 15%.', estimated=['15%']),
            ]),
            T.FillRole(role=1, bullets=[
                T.FillBullet(text='Deployed Docker services, cutting release time by 25%.', estimated=['25%']),
                T.FillBullet(text='Built Grafana dashboards to prevent missed alerts.'),
            ]),
    ])
    return {'r': template, 'job_dir': tmp_path,
            'jd': JobDescription(title='Engineer', company='MongoDB',
                                 responsibilities=['Build distributed systems.']),
            'models': {'router': 'offline'}, 'company': '', 'log': lambda _: None}, filled


def _finding(filled, issue='Review this exact generated accomplishment.'):
    return M.Finding(agent='experience', severity='error',
                     claim_quote=filled.roles[0].bullets[0].text, issue=issue)


@pytest.mark.parametrize('claim_id', ['experience', 'experience:0:1'])
@pytest.mark.parametrize('status', ['confirmed', 'uncertain', 'rejected'])
@pytest.mark.parametrize('text', [
    'Integrated Kubernetes with MongoDB Atlas, reducing deployment time by 20%.',
    'Built MongoDB Atlas product features in Java, reducing request failures by 20%.',
])
def test_role_evidence_cannot_borrow_an_unrelated_employer(tmp_path, monkeypatch, claim_id, status, text):
    # This tests binding for both propositions, not an LLM's semantic judgment.
    ctx, filled = _world(tmp_path, monkeypatch, text)
    finding = _finding(filled)

    def invoke(model, schema, messages, **kwargs):
        payload = json.loads(messages[-1].content)
        assert payload['code_verified']['finding_experience_targets'] == [
            {'finding': 0, 'claim_ids': ['experience:0:1']}]
        decision = {'finding': 0, 'claim_id': claim_id, 'source_id': 'role:1',
                    'status': status, 'reason': 'Read the exact role evidence.'}
        with pytest.raises(ValueError, match='exact owning role'):
            schema.model_validate({'verdicts': [decision]})
        decision['source_id'] = 'role:0'
        return schema.model_validate({'verdicts': [decision]})

    monkeypatch.setattr(R.llm, 'structured_invoke', invoke)
    kept = R.adjudicate(ctx, filled, [finding])
    assert len(kept) == (0 if status == 'rejected' else 1)


def test_explicit_bullet_id_cannot_select_another_bullet_with_a_section_wide_quote(tmp_path, monkeypatch):
    ctx, filled = _world(tmp_path, monkeypatch)

    def invoke(model, schema, messages, **kwargs):
        decision = {'finding': 0, 'claim_id': 'experience:1:1', 'source_id': 'role:1',
                    'status': 'confirmed', 'reason': 'Read its own role.'}
        with pytest.raises(ValueError, match='exact displayed claim'):
            schema.model_validate({'verdicts': [decision]})
        decision.update(claim_id='experience:0:1', source_id='role:0')
        return schema.model_validate({'verdicts': [decision]})

    monkeypatch.setattr(R.llm, 'structured_invoke', invoke)
    assert len(R.adjudicate(ctx, filled, [_finding(filled)])) == 1


def test_repeated_quote_requires_explicit_role_or_global_policy(tmp_path, monkeypatch):
    ctx, filled = _world(tmp_path, monkeypatch)
    filled.roles[1].bullets[0] = filled.roles[0].bullets[0].model_copy(deep=True)

    def invoke(model, schema, messages, **kwargs):
        decision = {'finding': 0, 'claim_id': 'experience', 'source_id': 'role:0',
                    'status': 'confirmed', 'reason': 'The displayed duties repeat across roles.'}
        with pytest.raises(ValueError, match='multiple role owners'):
            schema.model_validate({'verdicts': [decision]})
        # A global policy decision may discuss the section without inventing one owner.
        assert schema.model_validate({'verdicts': [{**decision, 'source_id': 'owner_policy'}]})
        return schema.model_validate({'verdicts': [{**decision, 'claim_id': 'experience:0:1'}]})

    monkeypatch.setattr(R.llm, 'structured_invoke', invoke)
    kept = R.adjudicate(ctx, filled, [_finding(filled, 'These displayed duties repeat.')])
    assert len(kept) == 1 and not M._finding_task(filled, kept[0]).startswith('role_')


def test_original_affirmative_product_work_can_still_support_rejection(tmp_path, monkeypatch):
    text='Implemented MongoDB Atlas product features in Java, reducing request failures by 20%.'
    ctx, filled = _world(tmp_path, monkeypatch, text)
    ctx['r'].roles[0].bullets = [text]

    def invoke(model, schema, messages, **kwargs):
        payload = json.loads(messages[-1].content)
        assert payload['sources']['role:0']['original_bullets'] == [text]
        return schema.model_validate({'verdicts': [{'finding': 0, 'claim_id': 'experience:0:1',
            'source_id': 'role:0', 'status': 'rejected',
            'reason': 'The exact original role source affirmatively establishes this product work.'}]})

    monkeypatch.setattr(R.llm, 'structured_invoke', invoke)
    assert R.adjudicate(ctx, filled, [_finding(filled)]) == []


def test_legacy_general_findings_and_protected_headers_keep_their_paths(tmp_path, monkeypatch):
    ctx, filled = _world(tmp_path, monkeypatch)
    general = M.Finding(agent='experience', severity='error', issue='Review section-wide source attribution.')
    header = M.Finding(agent='experience', severity='error', claim_quote='Logos Robotics Lab',
                       issue='Review the original employer identity.')

    def invoke(model, schema, messages, **kwargs):
        return schema.model_validate({'verdicts': [
            {'finding': 0, 'claim_id': 'experience', 'source_id': 'role:1',
             'status': 'rejected', 'reason': 'General section evidence is consistent.'},
            {'finding': 1, 'claim_id': 'role-header:0', 'source_id': 'role:0',
             'status': 'confirmed', 'reason': 'This concerns the original input header.'},
        ]})

    monkeypatch.setattr(R.llm, 'structured_invoke', invoke)
    kept = R.adjudicate(ctx, filled, [general, header])
    assert len(kept) == 1 and kept[0].severity == 'suggestion'


def test_tagged_estimate_permission_is_preserved_with_exact_bullet_ids(tmp_path, monkeypatch):
    ctx, filled = _world(tmp_path, monkeypatch)
    finding = _finding(filled, 'The claim mentions reducing deployment time by 20%, but lacks original corroboration.')

    def invoke(model, schema, messages, **kwargs):
        decision = {'finding': 0, 'claim_id': 'experience:0:1', 'source_id': 'owner_policy',
                    'status': 'confirmed', 'reason': finding.issue}
        with pytest.raises(ValueError, match='explicitly permits'):
            schema.model_validate({'verdicts': [decision]})
        decision.update(status='rejected', reason='The exact same-bullet estimate tag is permitted for this draft.')
        return schema.model_validate({'verdicts': [decision]})

    monkeypatch.setattr(R.llm, 'structured_invoke', invoke)
    assert R.adjudicate(ctx, filled, [finding]) == []
