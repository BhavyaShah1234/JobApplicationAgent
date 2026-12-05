"""The real group completion producer must satisfy the coordinator consumer."""

from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
import json

import pytest

from jobagent.execution import artifacts as A, group as G, store as S
from test_execution_coordinator_independent import managed, owner


def test_real_group_completion_envelope_is_accepted_by_real_coordinator(managed, monkeypatch):
    supervisor, conn, run, snapshot = managed
    group, attempt, scope = owner(managed)
    A.prepare_attempt(scope, snapshot)
    directory = scope.private_outputs / 'acme/1'
    directory.mkdir(parents=True)
    (directory / 'jd.json').write_text(json.dumps({'source_url': 'https://jobs.test/acme/1', 'company': 'Acme'}))
    A.build_receipt(scope, input_fingerprint='a' * 64)
    body = {'version': 1, **{key: str(value) if isinstance(value, Path) else value for key, value in asdict(scope).items()}}
    scope_path = scope.runtime_root / 'scope.json'
    G.write_private(scope_path, body)
    descriptor = scope.runtime_root / 'command.json'
    G.write_private(descriptor, {'version': 1, 'scope_file': str(scope_path)})
    G.write_private(group['root'] / 'commands' / (attempt['id'] + '.json'),
                    {'version': 1, 'descriptor': str(descriptor)})
    manifest = group['root'] / 'group.json'
    G.write_private(manifest, {'version': 1, 'group_id': group['id'], 'generation': group['generation'],
                              'group_root': str(group['root']), 'state_root': str(scope.state_root)})
    G.write_private(scope.runtime_root / 'stopped.json', {'version': 1, 'attempt_id': scope.attempt_id,
        'token': scope.token, 'group_id': scope.group_id, 'generation': scope.generation,
        'exit_code': 0, 'children_reaped': True})
    monkeypatch.setattr(G.subprocess, 'Popen', lambda *a, **k: SimpleNamespace(poll=lambda: 0))
    def one_iteration(_):
        raise KeyboardInterrupt
    monkeypatch.setattr(G.time, 'sleep', one_iteration)
    with pytest.raises(KeyboardInterrupt):
        G.serve(manifest)
    produced = G.read_private(group['root'] / 'completed' / (attempt['id'] + '.json'))
    assert produced['group_id'] == scope.group_id
    assert produced['generation'] == scope.generation
    assert produced['stopped'] is True
    supervisor._collect(conn, run, [group], snapshot)
    assert S.get_task(conn, scope.task_id)['state'] == 'succeeded'
    assert S.get_attempt(conn, scope.attempt_id)['stopped_at'] is not None
    assert conn.execute('SELECT COUNT(*) FROM applications').fetchone()[0] == 0
