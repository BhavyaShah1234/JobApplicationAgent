"""Independent authentication-secret and predecessor-event isolation regressions."""

from dataclasses import replace
from pathlib import Path

import pytest

from jobagent.execution import artifacts as A, learning as L, store as S
from test_execution_artifacts import world as artifact_world, overlay
from test_execution_learning import world as learning_world, accept, arguments, canonical, promote


@pytest.mark.parametrize('values', [
    {'question': 'OTP', 'answer': '123456'},
    {'question': 'Enter the 6-digit code sent to your email', 'answer': '123456'},
    {'question': 'Security code', 'answer': '123456'},
    {'question': 'Select account', 'answer': 'Personal', 'options': ['Personal', 'sk-' + 'a' * 24]},
    {'question': 'Select account', 'answer': 'Personal', 'options': ['Bearer fixture-secret-token', 'Personal']},
])
def test_authentication_material_cannot_become_a_learned_candidate_fact(learning_world, values):
    value = learning_world(validation=False)
    try:
        L.record_event(value.scope, arguments(**values), learned_on='2026-12-05')
    except L.LearningError:
        return
    accept(value)
    try:
        promote(value)
    except L.LearningError:
        pass
    assert canonical(value) == [], 'Authentication material reached canonical learned answers'


def test_downstream_phase_never_relabels_or_repromotes_predecessor_learning_events(artifact_world):
    scope, conn, _ = artifact_world
    overlay(artifact_world)
    L.record_event(scope, arguments(), learned_on='2026-12-05')
    receipt = A.build_receipt(scope, input_fingerprint='a' * 64)
    S.finish_attempt(conn, scope.attempt_id, scope.token, outcome='succeeded',
                     receipt_ref=receipt['path'], receipt_sha256=receipt['sha256'])
    S.acknowledge_stopped(conn, scope.attempt_id, scope.token, 'test-runtime')
    published = A.publish_receipt(conn, scope, receipt['path'], expected_fingerprint='a' * 64,
                                  publish_root=scope.state_root / 'versions')
    S.accept_manifest(conn, scope.attempt_id, scope.token, published['path'], published['sha256'])
    docs = S.add_task(conn, scope.execution_id, 'documents', job_id=scope.job_id, depends_on=[scope.task_id], input_fingerprint='b' * 64)
    attempt = S.claim_task(conn, scope.execution_id, 'two', group_id=scope.group_id, task_id=docs['id'])
    S.start_attempt(conn, attempt['id'], attempt['token'], 'test-runtime')
    runtime = scope.state_root / 'runtime' / attempt['id']
    runtime.mkdir()
    downstream = replace(scope, kind='documents', task_id=docs['id'], attempt_id=attempt['id'],
                         token=attempt['token'], runtime_root=runtime)
    A.prepare_attempt(downstream, scope.snapshot_root, accepted_inputs=[published['path']])
    next_receipt = A.build_receipt(downstream, input_fingerprint='b' * 64)
    S.finish_attempt(conn, downstream.attempt_id, downstream.token, outcome='succeeded',
                     receipt_ref=next_receipt['path'], receipt_sha256=next_receipt['sha256'])
    S.acknowledge_stopped(conn, downstream.attempt_id, downstream.token, 'test-runtime')
    next_published = A.publish_receipt(conn, downstream, next_receipt['path'], expected_fingerprint='b' * 64,
                                       publish_root=scope.state_root / 'versions')
    S.accept_manifest(conn, downstream.attempt_id, downstream.token, next_published['path'], next_published['sha256'])
    assert L._events(conn, downstream, next_published) == []
