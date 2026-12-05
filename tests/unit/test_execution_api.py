"""Durable execution HTTP contracts over private SQLite and loopback servers."""

import http.client
from concurrent.futures import ThreadPoolExecutor
import json
import os
import sqlite3
import threading
import time
from uuid import uuid4

import pytest

from jobagent.config import Settings, get_settings
from jobagent.dashboard import server as dashboard
from jobagent.execution import service, store
from jobagent.tools import queue_ingest


@pytest.fixture
def api(tmp_path, monkeypatch):
    settings = Settings(state_dir=tmp_path / 'state', data_dir=tmp_path / 'data', outputs_dir=tmp_path / 'outputs')
    for name in ('state', 'data', 'outputs'):
        getattr(settings, name + '_dir').mkdir()
        monkeypatch.setenv(name.upper() + '_DIR', str(getattr(settings, name + '_dir')))
    get_settings.cache_clear()
    servers = []
    monkeypatch.setattr(dashboard, '_launch', lambda *_a, **_k: pytest.fail('Web API must not launch a worker'))

    def start(read_only=False):
        instance = dashboard.make_server(settings, '127.0.0.1', 0, read_only=read_only)
        thread = threading.Thread(target=lambda: instance.serve_forever(poll_interval=.01), daemon=True)
        thread.start()
        servers.append((instance, thread))
        return instance

    def initialize():
        conn = queue_ingest.connect(settings)
        queue_ingest.add(conn, ['API Review Employer'])
        cid = conn.execute("SELECT id FROM companies WHERE company='API Review Employer'").fetchone()[0]
        with conn:
            job = conn.execute("INSERT INTO jobs(url,company,company_id,title,status,jd_text) VALUES(?,?,?,?,'queued',?)",
                ('https://careers.example.test/role', 'API Review Employer', cid, 'Software Engineer', 'PRIVATE_JD_SENTINEL')).lastrowid
        conn.close()
        return cid, job

    try:
        yield settings, start(), start, initialize
    finally:
        for instance, thread in servers:
            instance.shutdown()
            instance.server_close()
            thread.join(2)
        get_settings.cache_clear()


def request(server, path, body=None, *, authenticated=True, guard=True, origin=None, host=None):
    connection = http.client.HTTPConnection('127.0.0.1', server.server_address[1], timeout=3)
    headers = {'Cookie': 'jobagent_dashboard=' + server.token} if authenticated else {}
    if host:
        headers['Host'] = host
    method = 'GET' if body is None else 'POST'
    if body is not None:
        headers.update({'Content-Type': 'application/json', 'Origin': origin or f'http://127.0.0.1:{server.server_address[1]}'})
        if guard:
            headers['X-Dashboard'] = '1'
    try:
        connection.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        try:
            value = json.loads(raw)
        except ValueError:
            value = None
        return response.status, value
    finally:
        connection.close()


def lease(settings, **changes):
    value = {'version': 1, 'valid_until': time.time() + 20, 'available': True,
             'modes': {mode: {'implemented': True, 'validated': False, 'enabled': True, 'reason': 'Private controlled validation'} for mode in store.MODES},
             'backends': {backend: {'available': True, 'detail': 'Private test backend'} for backend in store.BACKENDS}, **changes}
    path = settings.state_dir / 'executions/capabilities.json'
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(value))
    path.chmod(0o600)
    return path


def payload(**changes):
    return {'request_id': str(uuid4()), 'mode': 'hybrid', 'backend': 'container', 'replicas': 2,
            'through': 'apply', 'limit': 5, 'scope': {'all_queued': True}, 'options': {'no_ats': False, 'force': False}, **changes}


def test_gets_on_fresh_or_legacy_state_do_not_initialize_execution_tables(api):
    settings, server, _start, initialize = api
    assert request(server, '/api/executions')[1]['items'] == []
    assert not (settings.state_dir / 'jobs.sqlite').exists()
    assert request(server, '/api/executions/capabilities')[1]['available'] is False
    initialize()
    with sqlite3.connect(settings.state_dir / 'jobs.sqlite') as conn:
        before = conn.execute('SELECT type,name,sql FROM sqlite_master ORDER BY name').fetchall()
    assert request(server, '/api/executions')[1]['items'] == []
    assert request(server, '/api/executions/' + str(uuid4()))[0] == 404
    with sqlite3.connect(settings.state_dir / 'jobs.sqlite') as conn:
        assert conn.execute('SELECT type,name,sql FROM sqlite_master ORDER BY name').fetchall() == before


@pytest.mark.parametrize('case', ['missing', 'expired', 'long_lease', 'public_mode', 'symlink', 'malformed', 'bool_version'])
def test_capabilities_require_a_short_private_regular_supervisor_lease(api, case):
    settings, server, _start, _initialize = api
    if case != 'missing':
        changes = {'valid_until': time.time() - 1} if case == 'expired' else {'valid_until': time.time() + 60} if case == 'long_lease' else {'version': True} if case == 'bool_version' else {}
        path = lease(settings, **changes)
        if case == 'public_mode':
            path.chmod(0o644)
        elif case == 'symlink':
            target = path.with_suffix('.private')
            path.rename(target)
            path.symlink_to(target)
        elif case == 'malformed':
            path.write_text('{invalid')
    status, body = request(server, '/api/executions/capabilities')
    assert status == 200 and body['default_mode'] == 'single' and body['available'] is False
    assert body['limits']['memory_bytes'] == 8 * 1024**3 and body['limits']['headroom_bytes'] == 4 * 1024**3
    assert not (settings.state_dir / 'jobs.sqlite').exists()


def test_untrusted_lease_owner_cannot_enable_workers(api, monkeypatch):
    settings, _server, _start, _initialize = api
    lease(settings)
    owner = os.getuid()
    monkeypatch.setattr(service.os, 'getuid', lambda: owner + 1)
    assert service.capabilities(settings)['available'] is False


def test_create_and_reconciliation_are_idempotent_even_after_capability_expiry(api):
    settings, server, _start, initialize = api
    cid, _job = initialize()
    path = lease(settings)
    body = payload(scope={'company_ids': [cid, cid]})
    status, first = request(server, '/api/executions', body)
    assert status == 202
    execution = first['execution']
    assert execution['request_id'] == body['request_id'] and execution['scope'] == {'company_ids': [cid]}
    assert execution['state'] == 'queued' and execution['requested_state'] == 'running'
    assert execution['summary']['requested_workers'] == 6 and execution['summary']['admitted_workers'] == 0
    path.unlink()
    status, again = request(server, '/api/executions', body)
    assert status == 200 and again['execution']['id'] == execution['id']
    status, found = request(server, '/api/executions?request_id=' + body['request_id'])
    assert status == 200 and [row['id'] for row in found['items']] == [execution['id']]
    assert request(server, '/api/executions', {**body, 'limit': 4})[0] == 409
    assert request(server, '/api/executions', payload())[0] == 409
    with sqlite3.connect(settings.state_dir / 'jobs.sqlite') as conn:
        assert conn.execute('SELECT COUNT(*) FROM execution_runs').fetchone()[0] == 1
        assert conn.execute('SELECT COUNT(*) FROM execution_attempts').fetchone()[0] == 0


def test_concurrent_http_retries_create_one_durable_execution(api):
    settings, server, _start, initialize = api
    initialize()
    lease(settings)
    body = payload()
    barrier = threading.Barrier(2)
    def submit(_index):
        barrier.wait(timeout=2)
        return request(server, '/api/executions', body)
    with ThreadPoolExecutor(max_workers=2) as workers:
        receipts = list(workers.map(submit, (1, 2)))
    assert sorted(status for status, _body in receipts) == [200, 202]
    assert len({item['execution']['id'] for _status, item in receipts}) == 1


def test_bounded_projection_keeps_active_execution_visible_and_reports_task_total(api):
    settings, server, _start, initialize = api
    cid, first_job = initialize()
    lease(settings)
    active = request(server, '/api/executions', payload())[1]['execution']
    conn = queue_ingest.connect(settings)
    for _ in range(101):
        historical = store.create_execution(conn, str(uuid4()), {'scope': {'all_queued': True}})
        store.set_observed_state(conn, historical['id'], 'completed')
    ids = [first_job]
    with conn:
        for index in range(100):
            ids.append(conn.execute("INSERT INTO jobs(url,company,company_id,title) VALUES(?,?,?,?)",
                (f'https://careers.example.test/bounded/{index}', 'API Review Employer', cid, f'Role {index}')).lastrowid)
    for job in ids:
        store.add_task(conn, active['id'], 'full', job_id=job)
    conn.close()
    status, listing = request(server, '/api/executions')
    assert status == 200 and listing['total'] == 102 and listing['truncated'] is True
    assert len(listing['items']) == 100 and listing['items'][0]['id'] == active['id']
    status, detail = request(server, '/api/executions/' + active['id'])
    assert status == 200 and detail['task_total'] == 101 and len(detail['tasks']) == 100


@pytest.mark.parametrize('change', [
    {'request_id': 'not-a-uuid'}, {'replicas': True}, {'limit': 0}, {'scope': {}}, {'scope': {'all_queued': 1}},
    {'scope': {'company_ids': [999]}}, {'through': 'submit'}, {'options': {'command': 'arbitrary'}}, {'command': 'arbitrary'},
])
def test_bad_create_payloads_are_400_and_never_launch(api, change):
    settings, server, _start, initialize = api
    initialize()
    lease(settings)
    assert request(server, '/api/executions', payload(**change))[0] == 400


def test_disabled_mode_or_backend_rejects_a_fresh_request(api):
    settings, server, _start, initialize = api
    initialize()
    path = lease(settings)
    value = json.loads(path.read_text())
    value['modes']['hybrid']['implemented'] = False
    path.write_text(json.dumps(value))
    assert request(server, '/api/executions', payload())[0] == 409
    value['modes']['hybrid']['implemented'] = True
    value['backends']['container']['available'] = False
    path.write_text(json.dumps(value))
    assert request(server, '/api/executions', payload())[0] == 409


def test_new_execution_waits_for_observed_drain_and_commands_survive_lease_loss(api):
    settings, server, _start, initialize = api
    initialize()
    path = lease(settings)
    first = request(server, '/api/executions', payload())[1]['execution']
    assert request(server, '/api/executions', payload(mode='multi-phase', replicas=1))[0] == 409
    path.unlink()
    command = {'command_id': str(uuid4()), 'expected_revision': first['revision'], 'command': 'drain'}
    endpoint = '/api/executions/' + first['id'] + '/commands'
    status, drained = request(server, endpoint, command)
    assert status == 200 and drained['execution']['requested_state'] == 'draining'
    assert request(server, endpoint, command)[0] == 200
    assert request(server, endpoint, {**command, 'command_id': str(uuid4()), 'command': 'pause'})[0] == 409
    assert request(server, endpoint, {**command, 'command_id': str(uuid4()), 'expected_revision': 1, 'command': 'resume'})[0] == 409
    assert request(server, endpoint, {**command, 'arbitrary': True})[0] == 400
    lease(settings)
    assert request(server, '/api/executions', payload())[0] == 409
    conn = queue_ingest.connect(settings)
    store.set_observed_state(conn, first['id'], 'drained')
    conn.close()
    assert request(server, '/api/executions', payload(mode='multi-phase', replicas=1))[0] == 202


def test_detail_projects_safe_fields_and_reports_global_not_per_execution_permits(api):
    settings, server, _start, initialize = api
    _cid, job = initialize()
    lease(settings)
    first = request(server, '/api/executions', payload())[1]['execution']
    conn = queue_ingest.connect(settings)
    other = store.create_execution(conn, str(uuid4()), {'scope': {'all_queued': True}, 'mode': 'multi-container'})
    group = store.reserve_group(conn, other['id'], 'private-runtime-key', 4096)
    store.confirm_group_running(conn, group['id'], group['generation'], 'PRIVATE_RUNTIME_IDENTITY')
    task = store.add_task(conn, other['id'], 'full', job_id=job)
    attempt = store.claim_task(conn, other['id'], 'safe-worker', group_id=group['id'])
    store.acquire_resource(conn, attempt['id'], attempt['token'], 'llm')
    with conn:
        conn.execute("UPDATE execution_tasks SET note='password=PRIVATE_SECRET_SENTINEL https://private.invalid/?token=PRIVATE_TOKEN_SENTINEL' WHERE id=?", (task['id'],))
    conn.close()
    status, detail = request(server, '/api/executions/' + first['id'])
    assert status == 200 and detail['resources']['memory']['reserved_bytes'] == 4 * 1024**3
    assert detail['resources']['llm']['in_use'] == 1 and detail['resources']['workers']['admitted'] == 1
    assert 'observed_bytes' not in detail['resources']['memory']
    status, other_detail = request(server, '/api/executions/' + other['id'])
    assert status == 200 and other_detail['tasks'][0]['note'] == 'Private diagnostic omitted'
    serialized = json.dumps(other_detail)
    for private in ('PRIVATE_JD_SENTINEL', 'PRIVATE_SECRET_SENTINEL', 'PRIVATE_TOKEN_SENTINEL', 'PRIVATE_RUNTIME_IDENTITY', 'private-runtime-key'):
        assert private not in serialized
    assert other_detail['tasks'][0]['kind'] == 'full' and other_detail['tasks'][0]['worker_id'] == 'safe-worker'


def test_execution_routes_use_existing_authentication_cross_site_and_readonly_guards(api):
    settings, server, start, initialize = api
    initialize()
    lease(settings)
    body = payload()
    assert request(server, '/api/executions', authenticated=False)[0] == 401
    assert request(server, '/api/executions', body, authenticated=False)[0] == 401
    assert request(server, '/api/executions', body, guard=False)[0] == 403
    assert request(server, '/api/executions', body, origin='https://untrusted.invalid')[0] == 403
    assert request(server, '/api/executions', body, host='untrusted.invalid')[0] == 403
    readonly = start(True)
    assert request(readonly, '/api/executions/capabilities')[0] == 200
    assert request(readonly, '/api/executions', body)[0] == 403
    assert request(readonly, '/api/executions/' + str(uuid4()) + '/commands', {'command_id': str(uuid4()), 'expected_revision': 0, 'command': 'cancel'})[0] == 403


def test_bad_filter_or_command_types_and_unknown_execution_are_not_success(api):
    settings, server, _start, initialize = api
    initialize()
    lease(settings)
    assert request(server, '/api/executions?request_id=invalid')[0] == 400
    assert request(server, '/api/executions?request_id=' + str(uuid4()) + '&request_id=' + str(uuid4()))[0] == 400
    assert request(server, '/api/executions?arbitrary=true')[0] == 400
    assert request(server, '/api/executions/' + str(uuid4()))[0] == 404
    created = request(server, '/api/executions', payload())[1]['execution']
    endpoint = '/api/executions/' + created['id'] + '/commands'
    assert request(server, endpoint, {'command_id': str(uuid4()), 'expected_revision': True, 'command': 'pause'})[0] == 400
    assert request(server, endpoint, {'command_id': 'invalid', 'expected_revision': 0, 'command': 'pause'})[0] == 400
    assert request(server, endpoint, {'command_id': str(uuid4()), 'expected_revision': 0, 'command': 'execute shell'})[0] == 400


@pytest.mark.parametrize('reason', ['expired_lease', 'competing_execution'])
def test_definitive_no_write_rejection_identifies_absent_request_uuid(api, reason):
    settings, server, _start, initialize = api
    initialize()
    path = lease(settings)
    existing = None
    if reason == 'competing_execution':
        existing = request(server, '/api/executions', payload())[1]['execution']
    else:
        path.unlink()
    proposed = payload()
    status, response = request(server, '/api/executions', proposed)
    assert status == 409
    assert response['code'] == 'execution_not_created' and response['request_id'] == proposed['request_id']
    assert request(server, '/api/executions?request_id=' + proposed['request_id'])[1]['items'] == []
    with sqlite3.connect(settings.state_dir / 'jobs.sqlite') as connection:
        assert connection.execute('SELECT COUNT(*) FROM execution_runs WHERE request_id=?', (proposed['request_id'],)).fetchone()[0] == 0
        assert connection.execute('SELECT COUNT(*) FROM execution_runs').fetchone()[0] == bool(existing)


def test_existing_receipt_and_fingerprint_collision_never_claim_uuid_absence(api):
    settings, server, _start, initialize = api
    initialize()
    path = lease(settings)
    original = payload()
    first = request(server, '/api/executions', original)[1]['execution']
    path.unlink()
    status, recovered = request(server, '/api/executions', original)
    assert status == 200 and recovered['execution']['id'] == first['id']
    status, collision = request(server, '/api/executions', {**original, 'limit': original['limit'] + 1})
    assert status == 409 and 'code' not in collision and 'request_id' not in collision
    row = request(server, '/api/executions?request_id=' + original['request_id'])[1]['items'][0]
    assert row['id'] == first['id'] and row['limit'] == original['limit']
