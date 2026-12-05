"""Managed HITL browser links require live SQLite ownership and private endpoints."""

from dataclasses import asdict
import json
from pathlib import Path
from uuid import uuid4

import pytest

from jobagent.dashboard import data
from jobagent.execution import browser_endpoint as B
from jobagent.execution.group import write_private
from jobagent.tools.hitl import Request
from test_execution_artifacts import world as artifact_world


URL = 'http://127.0.0.1:43127/vnc.html?autoconnect=1&resize=scale'


@pytest.fixture
def endpoint(artifact_world):
    scope, conn, _ = artifact_world
    root = scope.state_root / 'executions' / scope.execution_id / 'attempts' / scope.attempt_id
    path = root / 'display/endpoint.json'
    body = {'version': 1, 'attempt_id': scope.attempt_id, 'token': scope.token,
            'group_id': scope.group_id, 'generation': scope.generation, 'url': URL}
    write_private(path, body)
    metadata = {'managed': True, 'execution_id': scope.execution_id, 'task_id': scope.task_id,
                'attempt_id': scope.attempt_id, 'attempt_token': scope.token, 'group_id': scope.group_id,
                'browser_url': 'https://untrusted.example.test/ignored'}
    return scope, conn, path, body, metadata


def verified(endpoint):
    scope, _, _, _, metadata = endpoint
    return B.verified_browser_url(scope.state_root, metadata)


def test_live_endpoint_comes_from_private_descriptor_not_request_url(endpoint):
    assert verified(endpoint) == URL
    endpoint[-1]['browser_url'] = 'http://127.0.0.1:9999/arbitrary-route'
    assert verified(endpoint) == URL


@pytest.mark.parametrize('mutation', ['token', 'task', 'group', 'generation', 'stopped', 'expired', 'cancelled'])
def test_stale_or_mismatched_canonical_ownership_hides_browser_link(endpoint, mutation):
    scope, conn, _, _, metadata = endpoint
    with conn:
        if mutation == 'token':
            metadata['attempt_token'] += 1
        elif mutation in ('task', 'group'):
            metadata[mutation + '_id'] = str(uuid4())
        elif mutation == 'generation':
            conn.execute('UPDATE execution_groups SET generation=generation+1 WHERE id=?', (scope.group_id,))
        elif mutation == 'stopped':
            conn.execute("UPDATE execution_groups SET state='stopped',stopped_at=unixepoch() WHERE id=?", (scope.group_id,))
        elif mutation == 'expired':
            conn.execute('UPDATE execution_attempts SET lease_until=0 WHERE id=?', (scope.attempt_id,))
        else:
            conn.execute("UPDATE execution_runs SET requested_state='cancelled' WHERE id=?", (scope.execution_id,))
    assert verified(endpoint) == ''


@pytest.mark.parametrize('mutation', ['public', 'readonly_mode', 'symlink', 'wrong_identity', 'missing', 'malformed'])
def test_endpoint_descriptor_is_exact_private_regular_current_attempt_file(endpoint, mutation):
    _, _, path, body, _ = endpoint
    if mutation == 'public':
        path.chmod(0o644)
    elif mutation == 'readonly_mode':
        path.chmod(0o400)
    elif mutation == 'symlink':
        target = path.with_name('other.json'); path.rename(target); path.symlink_to(target)
    elif mutation == 'wrong_identity':
        write_private(path, {**body, 'attempt_id': str(uuid4())})
    elif mutation == 'missing':
        path.unlink()
    else:
        path.write_text('{}')
    assert verified(endpoint) == ''


@pytest.mark.parametrize('url', [
    'https://127.0.0.1:43127/vnc.html?autoconnect=1&resize=scale',
    'http://localhost:43127/vnc.html?autoconnect=1&resize=scale',
    'http://127.0.0.1.evil.test:43127/vnc.html?autoconnect=1&resize=scale',
    'http://127.0.0.1:43127@evil.test/vnc.html?autoconnect=1&resize=scale',
    'http://user@127.0.0.1:43127/vnc.html?autoconnect=1&resize=scale',
    'http://127.0.0.1:80/vnc.html?autoconnect=1&resize=scale',
    'http://127.0.0.1:43127/admin?autoconnect=1&resize=scale',
    'http://127.0.0.1:43127/vnc.html?autoconnect=1&resize=scale&host=evil.test',
    'http://127.0.0.1:43127/vnc.html?autoconnect=1&autoconnect=1',
    'http://127.0.0.1:43127/vnc.html?autoconnect=1&resize=scale#unexpected',
])
def test_nonlocal_or_unexpected_endpoint_url_never_becomes_clickable(endpoint, url):
    _, _, path, body, _ = endpoint
    write_private(path, {**body, 'url': url})
    assert verified(endpoint) == ''


def test_missing_database_is_pure_read_and_metadata_cannot_select_a_descriptor(tmp_path):
    metadata = {'managed': True, 'execution_id': str(uuid4()), 'task_id': str(uuid4()),
                'attempt_id': str(uuid4()), 'group_id': str(uuid4()), 'attempt_token': 1,
                'browser_url': URL, 'endpoint': '/arbitrary/private/path'}
    assert B.verified_browser_url(tmp_path, metadata) == ''
    assert list(tmp_path.iterdir()) == []


def test_dashboard_exposes_verified_browser_for_normal_captcha_and_hides_stale_question(endpoint):
    from types import SimpleNamespace
    scope, conn, _, _, metadata = endpoint
    pending = scope.state_root / 'hitl/pending'
    pending.mkdir(parents=True)
    req = Request(id='captcha', prompt='Please complete the visible CAPTCHA', context=metadata)
    request_path = pending / 'captcha.json'
    request_path.write_text(json.dumps(asdict(req)))
    settings = SimpleNamespace(state_dir=scope.state_root)
    rows = data.hitl_pending(settings)
    assert len(rows) == 1 and rows[0]['browser_url'] == URL and not rows[0]['action_only']
    with conn:
        conn.execute('UPDATE execution_attempts SET stopped_at=unixepoch() WHERE id=?', (scope.attempt_id,))
    assert data.hitl_pending(settings) == []
    assert request_path.exists(), 'Dashboard reads must not prune worker-owned request files'


def test_legacy_chrome_action_keeps_only_exact_known_6083_link(tmp_path):
    from types import SimpleNamespace
    pending = tmp_path / 'hitl/pending'
    pending.mkdir(parents=True)
    context = {'human_action': 'chrome_connection_approval', 'browser_url': 'http://127.0.0.1:6083/vnc.html'}
    path = pending / 'legacy.json'
    path.write_text(json.dumps(asdict(Request(id='legacy', prompt='Click Allow', context=context))))
    assert data.hitl_pending(SimpleNamespace(state_dir=tmp_path))[0]['browser_url'] == context['browser_url']
    context['browser_url'] = URL
    path.write_text(json.dumps(asdict(Request(id='legacy', prompt='Click Allow', context=context))))
    assert data.hitl_pending(SimpleNamespace(state_dir=tmp_path))[0]['browser_url'] == ''
