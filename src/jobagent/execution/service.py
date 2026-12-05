"""Authenticated dashboard DTOs and durable intents; never a runtime launcher.

Read routes open existing SQLite state without initialization. New executions
require a short-lived capability lease written by the trusted supervisor. A lost
creation receipt remains recoverable after that lease expires.
"""

import json
import math
import os
import re
import sqlite3
import stat
import time

from jobagent.execution import store


LIMITS = {'llm': 2, 'browsers': 2, 'latex': 1, 'memory_bytes': 8 * 1024**3, 'headroom_bytes': 4 * 1024**3}
MAX_ROWS = 100
_TABLES = {'jobs', 'companies', 'execution_runs', 'execution_groups', 'execution_tasks', 'execution_attempts', 'execution_permits'}


class KnownNotCreated(store.Conflict):
    """A serialized UUID lookup proved no execution existed or was created."""

    def __init__(self, request_id, message):
        """Bind a definitive transaction rejection to the exact requested UUID."""
        super().__init__(message)
        self.request_id = request_id


def _public_text(value):
    text = str(value or '')
    if re.search(r'(?i)bearer\s|password\s*[:=]|api[_ -]?key\s*[:=]|secret\s*[:=]|token\s*[:=]|devtools|remote-debugging', text):
        return 'Private diagnostic omitted'
    text = re.sub(r'(?:https?|wss?)://\S+', '[private link omitted]', text, flags=re.I)
    return re.sub(r'(?<!\w)/(?:home|app|tmp|var|run|state|outputs)/\S+', '[private path omitted]', text)[:500]


def capabilities(settings) -> dict:
    """Read an owner-only supervisor lease, failing closed without writing files."""
    modes = {mode: {'implemented': mode == 'single', 'validated': mode == 'single', 'enabled': False,
                    'reason': 'Use the existing Single queue runner.' if mode == 'single' else 'Supervisor capability lease unavailable.'}
             for mode in sorted(store.MODES)}
    result = {'default_mode': 'single', 'available': False, 'reason': 'Supervisor capability lease unavailable or expired.',
              'modes': modes, 'backends': {name: {'available': False, 'detail': 'Supervisor has not admitted this backend.'}
                                         for name in sorted(store.BACKENDS)}, 'limits': dict(LIMITS)}
    descriptor = None
    try:
        path = settings.state_dir / 'executions/capabilities.json'
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid() or stat.S_IMODE(before.st_mode) != 0o600:
            return result
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        actual = os.fstat(descriptor)
        if ((actual.st_dev, actual.st_ino) != (before.st_dev, before.st_ino)
                or not stat.S_ISREG(actual.st_mode) or actual.st_uid != os.getuid()
                or stat.S_IMODE(actual.st_mode) != 0o600 or actual.st_size > 64000):
            return result
        with os.fdopen(descriptor, 'rb') as stream:
            descriptor = None
            payload = stream.read(64001)
        if len(payload) > 64000:
            return result
        lease = json.loads(payload)
        now = time.time()
        until = lease.get('valid_until') if isinstance(lease, dict) else None
        if (not isinstance(lease, dict) or type(lease.get('version')) is not int or lease['version'] != 1
                or type(until) not in (int, float) or not math.isfinite(until) or not now < until <= now + 30
                or type(lease.get('available')) is not bool or not isinstance(lease.get('modes'), dict)
                or not isinstance(lease.get('backends'), dict)):
            return result
        for name, value in lease['modes'].items():
            if name not in modes:
                continue
            if not isinstance(value, dict) or any(type(value.get(key)) is not bool for key in ('implemented', 'validated', 'enabled')):
                return result
        for name, value in lease['backends'].items():
            if name in store.BACKENDS and (not isinstance(value, dict) or type(value.get('available')) is not bool):
                return result
        for name in modes:
            if name in lease['modes']:
                value = lease['modes'][name]
                result['modes'][name] = {key: value[key] for key in ('implemented', 'validated', 'enabled')}
                result['modes'][name]['reason'] = _public_text(value.get('reason'))
        for name in store.BACKENDS:
            if name in lease['backends']:
                value = lease['backends'][name]
                result['backends'][name] = {'available': value['available'], 'detail': _public_text(value.get('detail'))}
        result.update(available=lease['available'], reason=_public_text(lease.get('reason')))
        return result
    except (OSError, ValueError, TypeError, OverflowError):
        return result
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _reader(settings):
    path = settings.state_dir / 'jobs.sqlite'
    if not path.is_file():
        return None
    conn = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not _TABLES <= tables:
        conn.close()
        return None
    conn.execute('BEGIN')  # Counts and resource observations share one WAL read snapshot.
    return conn


def _counts(conn, execution_id):
    counts = dict(conn.execute('SELECT state,COUNT(*) FROM execution_tasks WHERE execution_id=? GROUP BY state', (execution_id,)))
    waiting = conn.execute("SELECT COUNT(*) FROM execution_tasks WHERE execution_id=? AND waiting_reason!=''", (execution_id,)).fetchone()[0]
    return {'running_tasks': counts.get('running', 0), 'pending_tasks': counts.get('pending', 0),
            'waiting_tasks': waiting, 'succeeded_tasks': counts.get('succeeded', 0), 'failed_tasks': counts.get('failed', 0)}


def _dto(conn, row):
    raw = dict(row)
    request = json.loads(raw['request_json'])
    slots = request['replicas'] * (3 if request['mode'] in {'multi-phase', 'hybrid'} else 1)
    admitted = conn.execute('''SELECT COUNT(*) FROM execution_attempts a JOIN execution_tasks t ON t.id=a.task_id
        WHERE t.execution_id=? AND t.current_attempt_id=a.id AND a.stopped_at IS NULL''', (raw['id'],)).fetchone()[0]
    active_groups = conn.execute("SELECT COUNT(*) FROM execution_groups WHERE execution_id=? AND state!='stopped'", (raw['id'],)).fetchone()[0]
    held = conn.execute('''SELECT COUNT(*) FROM execution_attempts a JOIN execution_tasks t ON t.current_attempt_id=a.id
        WHERE t.execution_id=? AND a.reconciliation_required=1''', (raw['id'],)).fetchone()[0]
    note = 'Awaiting supervisor observation.' if raw['observed_state'] == 'queued' else ''
    if held:
        note = (f'{held} application(s) need reconciliation and stay held: `jobagent execution reconcile ATTEMPT --note ...`'
                + ('.' if raw['observed_state'] in store.TERMINAL else ', or cancel this execution to close it with the holds kept.'))
    return {'id': raw['id'], 'request_id': raw['request_id'],
            **{key: request[key] for key in ('mode', 'backend', 'replicas', 'through', 'limit', 'scope', 'options')},
            'requested_state': raw['requested_state'], 'state': raw['observed_state'], 'revision': raw['revision'],
            'note': note,
            'summary': {**_counts(conn, raw['id']), 'requested_workers': slots, 'admitted_workers': admitted,
                        'desired_groups': request['replicas'], 'active_groups': active_groups}}


def list_executions(settings, request_id=None) -> dict:
    """Read bounded durable execution receipts, optionally reconciling one request UUID."""
    if request_id is not None:
        request_id = store._uuid(request_id, 'request_id')
    conn = _reader(settings)
    if conn is None:
        return {'items': [], 'total': 0, 'truncated': False}
    try:
        where, args = (' WHERE request_id=?', (request_id,)) if request_id else ('', ())
        total = conn.execute('SELECT COUNT(*) FROM execution_runs' + where, args).fetchone()[0]
        rows = conn.execute('SELECT * FROM execution_runs' + where
            + " ORDER BY observed_state IN ('completed','failed','cancelled','drained'),created_at DESC,rowid DESC LIMIT ?", (*args, MAX_ROWS))
        return {'items': [_dto(conn, row) for row in rows], 'total': total, 'truncated': total > MAX_ROWS}
    finally:
        conn.close()


def _resources(conn):
    requests = [json.loads(row[0]) for row in conn.execute(
        "SELECT request_json FROM execution_runs WHERE observed_state NOT IN ('completed','failed','cancelled','drained')")]
    requested = sum(row['replicas'] * (3 if row['mode'] in {'multi-phase', 'hybrid'} else 1) for row in requests)
    admitted = conn.execute('''SELECT COUNT(*) FROM execution_attempts a JOIN execution_tasks t ON t.id=a.task_id
        WHERE a.stopped_at IS NULL AND t.current_attempt_id=a.id''').fetchone()[0]
    reserved = conn.execute('SELECT COALESCE(SUM(reserved_mb),0) FROM execution_groups').fetchone()[0] * 1024**2
    result = {'workers': {'requested': requested, 'admitted': admitted},
              'memory': {'capacity_bytes': LIMITS['memory_bytes'], 'reserved_bytes': reserved,
                         'waiting': conn.execute("SELECT COUNT(*) FROM execution_tasks WHERE waiting_reason LIKE '%memory%'").fetchone()[0]}}
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='execution_group_observations'").fetchone():
        rows = conn.execute("""SELECT o.memory_bytes,o.observed_at FROM execution_groups g
            LEFT JOIN execution_group_observations o ON o.group_id=g.id WHERE g.state='running'""").fetchall()
        if rows and all(row[0] is not None and row[1] >= time.time() - 5 for row in rows):
            result['memory']['observed_bytes'] = sum(row[0] for row in rows)
    for resource, capacity in store.RESOURCE_LIMITS.items():
        used = conn.execute("SELECT COALESCE(SUM(charged_units),0) FROM execution_permits WHERE resource=? AND state='held'", (resource,)).fetchone()[0]
        has_waits = conn.execute("SELECT 1 FROM sqlite_master WHERE name='execution_resource_waits'").fetchone()
        waiting = (conn.execute("""SELECT COUNT(*) FROM execution_resource_waits w
            JOIN execution_attempts a ON a.id=w.attempt_id WHERE w.resource=? AND w.state='waiting'
            AND a.stopped_at IS NULL AND a.state='running' AND a.lease_until>=?""", (resource, time.time())).fetchone()[0]
            if has_waits else 0)
        result[resource] = {'capacity': capacity, 'in_use': used, 'waiting': waiting}
    return result


def execution_detail(settings, execution_id) -> dict:
    """Project one execution's bounded tasks/groups and globally shared resource use."""
    execution_id = store._uuid(execution_id, 'execution_id')
    conn = _reader(settings)
    if conn is None:
        raise LookupError('No such execution')
    try:
        run = conn.execute('SELECT * FROM execution_runs WHERE id=?', (execution_id,)).fetchone()
        if run is None:
            raise LookupError('No such execution')
        groups = [{'id': row['id'], 'generation': row['generation'], 'state': row['state'],
                   'reserved_memory_bytes': row['reserved_mb'] * 1024**2, 'requested_memory_bytes': row['requested_mb'] * 1024**2}
                  for row in conn.execute('SELECT * FROM execution_groups WHERE execution_id=? ORDER BY rowid DESC LIMIT ?', (execution_id, MAX_ROWS))]
        tasks = []
        for row in conn.execute('''SELECT t.*,COALESCE(j.company,c.company) AS company,j.title FROM execution_tasks t
            LEFT JOIN jobs j ON j.id=t.job_id LEFT JOIN companies c ON c.id=t.company_id
            WHERE execution_id=? ORDER BY t.rowid LIMIT ?''', (execution_id, MAX_ROWS)):
            tasks.append({**{key: row[key] for key in ('id', 'kind', 'job_id', 'company_id', 'state', 'group_id')},
                'worker_id': row['worker_id'] if re.fullmatch(r'[A-Za-z0-9_.:-]{1,200}', row['worker_id'] or '') else None,
                'attempt_id': row['current_attempt_id'], 'company': _public_text(row['company']), 'title': _public_text(row['title']),
                'waiting_reason': _public_text(row['waiting_reason']), 'note': _public_text(row['note'])})
        return {'execution': _dto(conn, run), 'groups': groups, 'tasks': tasks, 'resources': _resources(conn),
                'task_total': conn.execute('SELECT COUNT(*) FROM execution_tasks WHERE execution_id=?', (execution_id,)).fetchone()[0],
                'group_total': conn.execute('SELECT COUNT(*) FROM execution_groups WHERE execution_id=?', (execution_id,)).fetchone()[0]}
    finally:
        conn.close()


def _existing(conn, request_id, normalized):
    row = conn.execute('SELECT * FROM execution_runs WHERE request_id=?', (request_id,)).fetchone()
    if row is None:
        return None
    if json.loads(row['request_json']) != normalized:
        raise store.Conflict('request_id already names a different execution request')
    return _dto(conn, row)


def create(settings, body) -> tuple[dict, bool]:
    """Create an enabled durable request, or recover its immutable existing receipt."""
    if not isinstance(body, dict) or 'request_id' not in body:
        raise ValueError('Give a request_id UUID and explicit execution scope')
    request_id = store._uuid(body['request_id'], 'request_id')
    normalized = store.normalize_request({key: value for key, value in body.items() if key != 'request_id'})
    conn = _reader(settings)
    if conn is not None:
        try:
            old = _existing(conn, request_id, normalized)
            if old is not None:
                return old, False
        finally:
            conn.close()
    from jobagent.tools import queue_ingest
    conn = queue_ingest.connect(settings)
    try:
        store.ensure_schema(conn)
        conn.execute('BEGIN IMMEDIATE')
        try:
            old = _existing(conn, request_id, normalized)
            if old is not None:
                conn.commit()
                return old, False
            caps = capabilities(settings)
            mode, backend = caps['modes'][normalized['mode']], caps['backends'][normalized['backend']]
            if not caps['available'] or not mode['implemented'] or not mode['enabled'] or not backend['available']:
                raise KnownNotCreated(request_id, 'Execution mode or backend is not enabled by a current supervisor lease')
            if conn.execute("SELECT 1 FROM execution_runs WHERE observed_state NOT IN ('completed','failed','cancelled','drained') LIMIT 1").fetchone():
                raise KnownNotCreated(request_id, 'Drain the current execution before requesting another execution')
            for job_id in normalized['scope'].get('job_ids', []):
                job = conn.execute('SELECT url FROM jobs WHERE id=?', (job_id,)).fetchone()
                hold = store.opening_hold(conn, job_id) or (
                    job and normalized['through'] == 'apply' and store.account_hold(conn, job[0]))
                if hold:
                    raise KnownNotCreated(request_id, f"Opening {job_id} is held until attempt {hold['attempt_id']} is reconciled")
            run = store.create_execution(conn, request_id, normalized)
            receipt = _dto(conn, run)
            conn.commit()
            return receipt, True
        except BaseException:
            conn.rollback()
            raise
    finally:
        conn.close()


def command(settings, execution_id, body) -> dict:
    """Record a revision-bound command even when the supervisor lease has expired."""
    if not isinstance(body, dict) or set(body) != {'command_id', 'expected_revision', 'command'}:
        raise ValueError('Give only command_id, expected_revision and command')
    execution_id = store._uuid(execution_id, 'execution_id')
    from jobagent.tools import queue_ingest
    conn = queue_ingest.connect(settings)
    try:
        store.ensure_schema(conn)
        if conn.execute('SELECT 1 FROM execution_runs WHERE id=?', (execution_id,)).fetchone() is None:
            raise LookupError('No such execution')
        result = store.command_execution(conn, execution_id, body['command_id'], body['expected_revision'], body['command'])
        run = conn.execute('SELECT * FROM execution_runs WHERE id=?', (execution_id,)).fetchone()
        return {'execution': _dto(conn, run), 'command': {'command_id': store._uuid(body['command_id']), **result}}
    finally:
        conn.close()
