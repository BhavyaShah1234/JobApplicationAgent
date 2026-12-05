"""Transaction-safe execution ownership, physical-stop recovery and resource reservations.

This module launches nothing and publishes no canonical job/application results.
Lease expiry records an orphan; explicit physical-stop acknowledgment and, where
necessary, remote-action reconciliation precede retry. Artifact receipts become
accepted prerequisites only through the coordinator's explicit acceptance API.
"""

from contextlib import contextmanager
from datetime import UTC, datetime
import hashlib
import json
import re
import sqlite3
import time
from urllib.parse import urlsplit
from uuid import UUID, uuid4


MODES = {'single', 'multi-container', 'multi-phase', 'hybrid'}
BACKENDS = {'container', 'process'}
KINDS = {'discovery', 'prepare', 'documents', 'apply', 'full'}
OBSERVED = {'queued', 'starting', 'running', 'waiting', 'paused', 'draining', 'blocked',
            'completed', 'failed', 'cancelled', 'drained'}
TERMINAL = {'completed', 'failed', 'cancelled', 'drained'}
RESOURCE_LIMITS = {'llm': 2, 'browser': 2, 'latex': 1}
MEMORY_LIMIT_MB = 8192


class Conflict(ValueError):
    """A request, revision, dependency or live owner conflicts with durable state."""


class StaleOwner(Conflict):
    """The supplied attempt token no longer owns the task."""


class CapacityUnavailable(Conflict):
    """A live admitted owner must wait for a finite resource pool or named lock."""


class PacingDeferred(Conflict):
    """An opening has not acquired its verified employer's pacing reservation."""


class PacingIdentityConflict(Conflict):
    """A reserved employer identity differs from the canonical opening."""


_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS execution_runs (
      id TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE, request_sha256 TEXT NOT NULL,
      request_json TEXT NOT NULL, mode TEXT NOT NULL, backend TEXT NOT NULL, replicas INTEGER NOT NULL,
      through_stage TEXT NOT NULL, opening_limit INTEGER NOT NULL, requested_state TEXT NOT NULL DEFAULT 'running',
      observed_state TEXT NOT NULL DEFAULT 'queued', revision INTEGER NOT NULL DEFAULT 0,
      created_at REAL NOT NULL DEFAULT (unixepoch()), updated_at REAL NOT NULL DEFAULT (unixepoch()))""",
    """CREATE TABLE IF NOT EXISTS execution_commands (
      id TEXT PRIMARY KEY, execution_id TEXT NOT NULL REFERENCES execution_runs(id) ON DELETE RESTRICT,
      fingerprint TEXT NOT NULL, result_json TEXT NOT NULL, created_at REAL NOT NULL DEFAULT (unixepoch()))""",
    """CREATE TABLE IF NOT EXISTS execution_groups (
      id TEXT PRIMARY KEY, execution_id TEXT NOT NULL REFERENCES execution_runs(id) ON DELETE RESTRICT,
      group_key TEXT NOT NULL, generation INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'reserved',
      runtime_identity TEXT, reserved_mb INTEGER NOT NULL CHECK(reserved_mb>=0),
      requested_mb INTEGER NOT NULL CHECK(requested_mb>=0), stopped_at REAL,
      capacity_revision INTEGER NOT NULL DEFAULT 0, capacity_operation_id TEXT,
      capacity_pending INTEGER NOT NULL DEFAULT 0,
      UNIQUE(execution_id,group_key,generation))""",
    """CREATE TABLE IF NOT EXISTS execution_capacity_ops (
      id TEXT PRIMARY KEY, group_id TEXT NOT NULL REFERENCES execution_groups(id) ON DELETE RESTRICT,
      fingerprint TEXT NOT NULL, revision INTEGER NOT NULL, requested_mb INTEGER NOT NULL,
      state TEXT NOT NULL DEFAULT 'pending', evidence TEXT NOT NULL DEFAULT '',
      UNIQUE(group_id,revision))""",
    """CREATE TABLE IF NOT EXISTS execution_tasks (
      id TEXT PRIMARY KEY, execution_id TEXT NOT NULL REFERENCES execution_runs(id) ON DELETE RESTRICT,
      kind TEXT NOT NULL, job_id INTEGER REFERENCES jobs(id) ON DELETE RESTRICT,
      company_id INTEGER REFERENCES companies(id) ON DELETE RESTRICT,
      discovery_request_id INTEGER REFERENCES queue_requests(id) ON DELETE RESTRICT,
      state TEXT NOT NULL DEFAULT 'pending', waiting_reason TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
      input_fingerprint TEXT NOT NULL DEFAULT '', current_attempt_id TEXT, token INTEGER NOT NULL DEFAULT 0,
      worker_id TEXT, group_id TEXT REFERENCES execution_groups(id) ON DELETE RESTRICT,
      accepted_manifest_ref TEXT, accepted_manifest_sha256 TEXT,
      created_at REAL NOT NULL DEFAULT (unixepoch()), updated_at REAL NOT NULL DEFAULT (unixepoch()),
      CHECK((kind='discovery' AND company_id IS NOT NULL AND job_id IS NULL AND discovery_request_id IS NOT NULL)
         OR (kind!='discovery' AND job_id IS NOT NULL AND company_id IS NULL AND discovery_request_id IS NULL)))""",
    "CREATE UNIQUE INDEX IF NOT EXISTS execution_task_job_stage ON execution_tasks(execution_id,job_id,kind) WHERE job_id IS NOT NULL",
    "CREATE UNIQUE INDEX IF NOT EXISTS execution_task_discovery_cycle ON execution_tasks(execution_id,discovery_request_id) WHERE discovery_request_id IS NOT NULL",
    """CREATE TABLE IF NOT EXISTS execution_dependencies (
      task_id TEXT NOT NULL REFERENCES execution_tasks(id) ON DELETE RESTRICT,
      prerequisite_id TEXT NOT NULL REFERENCES execution_tasks(id) ON DELETE RESTRICT,
      PRIMARY KEY(task_id,prerequisite_id), CHECK(task_id!=prerequisite_id))""",
    """CREATE TABLE IF NOT EXISTS execution_attempts (
      id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES execution_tasks(id) ON DELETE RESTRICT,
      token INTEGER NOT NULL, worker_id TEXT NOT NULL, group_id TEXT REFERENCES execution_groups(id) ON DELETE RESTRICT,
      group_generation INTEGER, state TEXT NOT NULL DEFAULT 'claimed', runtime_identity TEXT,
      lease_until REAL NOT NULL, receipt_ref TEXT, receipt_sha256 TEXT,
      entered_application INTEGER NOT NULL DEFAULT 0, remote_uncertain INTEGER NOT NULL DEFAULT 0,
      reconciliation_required INTEGER NOT NULL DEFAULT 0, reconciliation_note TEXT NOT NULL DEFAULT '',
      stopped_at REAL, stop_evidence TEXT, note TEXT NOT NULL DEFAULT '',
      created_at REAL NOT NULL DEFAULT (unixepoch()), finished_at REAL,
      UNIQUE(task_id,token))""",
    """CREATE TABLE IF NOT EXISTS execution_admissions (
      execution_id TEXT NOT NULL REFERENCES execution_runs(id) ON DELETE RESTRICT,
      job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE RESTRICT,
      pacing_captured INTEGER NOT NULL DEFAULT 0,
      pacing_company_id INTEGER REFERENCES companies(id) ON DELETE RESTRICT,
      pacing_max_per_company INTEGER, pacing_window_days INTEGER,
      pacing_status TEXT NOT NULL DEFAULT 'uncaptured', pacing_note TEXT NOT NULL DEFAULT '',
      PRIMARY KEY(execution_id,job_id))""",
    """CREATE TABLE IF NOT EXISTS execution_permits (
      id TEXT PRIMARY KEY, attempt_id TEXT NOT NULL REFERENCES execution_attempts(id) ON DELETE RESTRICT,
      token INTEGER NOT NULL, resource TEXT NOT NULL, units INTEGER NOT NULL CHECK(units>0),
      charged_units INTEGER NOT NULL CHECK(charged_units>=0),
      parent_id TEXT REFERENCES execution_permits(id) ON DELETE RESTRICT,
      state TEXT NOT NULL DEFAULT 'held', released_at REAL)""",
    """CREATE TABLE IF NOT EXISTS execution_resource_waits (
      id TEXT PRIMARY KEY, attempt_id TEXT NOT NULL REFERENCES execution_attempts(id), token INTEGER NOT NULL,
      resource TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'waiting', created_at REAL NOT NULL,
      acquired_at REAL, released_at REAL, permit_id TEXT REFERENCES execution_permits(id))""",
    """CREATE TABLE IF NOT EXISTS execution_group_observations (
      group_id TEXT PRIMARY KEY REFERENCES execution_groups(id), observed_at REAL NOT NULL,
      memory_bytes INTEGER, peak_memory_bytes INTEGER, cpu_usage_usec INTEGER,
      io_read_bytes INTEGER, io_write_bytes INTEGER, oom_killed INTEGER NOT NULL DEFAULT 0)""",
)


@contextmanager
def _atomic(conn):
    own = not conn.in_transaction
    name = 'execution_' + uuid4().hex
    conn.execute('BEGIN IMMEDIATE' if own else 'SAVEPOINT ' + name)
    try:
        yield
    except BaseException:
        if own:
            conn.rollback()
        else:
            conn.execute('ROLLBACK TO ' + name)
            conn.execute('RELEASE ' + name)
        raise
    else:
        conn.commit() if own else conn.execute('RELEASE ' + name)


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _hash(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _uuid(value, field='id'):
    if not isinstance(value, str):
        raise ValueError(field + ' must be a UUID string')
    try:
        return str(UUID(value))
    except ValueError:
        raise ValueError(field + ' must be a UUID string') from None


def _int(value, field, low=1, high=500):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{field} must be an integer from {low} through {high}')
    return value


def _text(value, field, limit=200):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f'{field} must be nonempty text of at most {limit} characters')
    return value.strip()


def _reference(ref, digest):
    return _text(ref, 'artifact reference', 2000), _digest(digest)


def _digest(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value):
        raise ValueError('artifact hash must be a lowercase SHA-256 hex string')
    return value


def _row(conn, table, identifier):
    cursor = conn.execute(f'SELECT * FROM {table} WHERE id=?', (identifier,))
    row = cursor.fetchone()
    if row is None:
        raise ValueError('no such ' + table)
    return dict(zip((column[0] for column in cursor.description), row))


def _now(conn, value=None):
    if value is None:
        return float(conn.execute('SELECT unixepoch()').fetchone()[0])
    if type(value) not in (int, float) or not 0 <= value < 1e12:
        raise ValueError('time must be a finite nonnegative epoch number')
    return float(value)


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create explicit additive execution state without committing caller work.

    Args:
        conn: Coordinator-owned writable database with jobs/companies already migrated.
    """
    for table in ('jobs', 'companies', 'queue_requests'):
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is None:
            raise ValueError('canonical jobs, companies and queue requests must be initialized first')
    with _atomic(conn):
        for statement in _SCHEMA:
            conn.execute(statement)
        columns = {row[1] for row in conn.execute('PRAGMA table_info(execution_groups)')}
        for name, declaration in (('capacity_revision', 'INTEGER NOT NULL DEFAULT 0'),
                                  ('capacity_operation_id', 'TEXT'),
                                  ('capacity_pending', 'INTEGER NOT NULL DEFAULT 0')):
            if name not in columns:
                conn.execute(f'ALTER TABLE execution_groups ADD COLUMN {name} {declaration}')
        columns = {row[1] for row in conn.execute('PRAGMA table_info(execution_admissions)')}
        for name, declaration in (('pacing_captured', 'INTEGER NOT NULL DEFAULT 0'),
                                  ('pacing_company_id', 'INTEGER REFERENCES companies(id) ON DELETE RESTRICT'),
                                  ('pacing_max_per_company', 'INTEGER'), ('pacing_window_days', 'INTEGER'),
                                  ('pacing_status', "TEXT NOT NULL DEFAULT 'uncaptured'"),
                                  ('pacing_note', "TEXT NOT NULL DEFAULT ''")):
            if name not in columns:
                conn.execute(f'ALTER TABLE execution_admissions ADD COLUMN {name} {declaration}')


def normalize_request(request: dict) -> dict:
    """Validate and normalize the immutable dashboard/CLI execution request.

    Args:
        request: Mode, backend, replicas, through, limit, scope and typed options.

    Returns:
        Canonical defaults and sorted unique scope IDs suitable for fingerprinting.

    Raises:
        ValueError: Fields, values or the explicit scope are invalid.
    """
    if not isinstance(request, dict) or set(request) - {'mode', 'backend', 'replicas', 'through', 'limit', 'scope', 'options'}:
        raise ValueError('unknown execution request fields')
    mode, backend = request.get('mode', 'single'), request.get('backend', 'container')
    through = request.get('through', 'apply')
    if (not isinstance(mode, str) or not isinstance(backend, str) or not isinstance(through, str)
            or mode not in MODES or backend not in BACKENDS or through not in {'scrape', 'tailor', 'apply'}):
        raise ValueError('invalid mode, backend or terminal stage')
    replicas = _int(request.get('replicas', 1 if mode in {'single', 'multi-phase'} else 2), 'replicas', 1, 2)
    if mode in {'single', 'multi-phase'} and replicas != 1:
        raise ValueError('single and multi-phase require one replica')
    scope = request.get('scope')
    if not isinstance(scope, dict) or len(scope) != 1 or set(scope) - {'company_ids', 'job_ids', 'all_queued'}:
        raise ValueError('choose exactly one explicit execution scope')
    key, values = next(iter(scope.items()))
    if key == 'all_queued':
        if values is not True:
            raise ValueError('all_queued must be true')
    else:
        if not isinstance(values, list) or not values or len(values) > 500:
            raise ValueError('scope IDs must be a nonempty list of at most 500 integers')
        values = sorted({_int(value, 'scope ID', 1, 2**63-1) for value in values})
    options = request.get('options', {})
    if not isinstance(options, dict) or set(options) - {'no_ats', 'force', 'filling_strategy', 'document_strategy', 'ats_refine'}:
        raise ValueError('unknown execution options')
    normalized = {name: options.get(name, False) for name in ('no_ats', 'force', 'ats_refine')}
    if any(type(value) is not bool for value in normalized.values()):
        raise ValueError('execution switches must be booleans')
    for name, allowed in (('filling_strategy', {'original', 'experimental', 'adaptive'}),
                          ('document_strategy', {'current', 'incremental'})):
        if name in options:
            if not isinstance(options[name], str) or options[name] not in allowed:
                raise ValueError('invalid ' + name)
            normalized[name] = options[name]
    if normalized['ats_refine'] and (normalized['no_ats'] or normalized.get('document_strategy') != 'incremental'):
        raise ValueError('ats_refine requires incremental documents with ATS enabled')
    return {'mode': mode, 'backend': backend, 'replicas': replicas, 'through': through,
            'limit': _int(request.get('limit', 5), 'limit'), 'scope': {key: values}, 'options': normalized}


def create_execution(conn, request_id: str, request: dict) -> dict:
    """Idempotently create a validated execution, retaining canonical job identities.

    Args:
        conn: Coordinator database connection.
        request_id: Client-generated UUID retained across transport retries.
        request: Immutable execution configuration and explicit scope.

    Returns:
        Existing matching or newly created execution row.
    """
    request_id, request = _uuid(request_id, 'request_id'), normalize_request(request)
    fingerprint = _hash(request)
    with _atomic(conn):
        old = conn.execute('SELECT id,request_sha256 FROM execution_runs WHERE request_id=?', (request_id,)).fetchone()
        if old:
            if old[1] != fingerprint:
                raise Conflict('request_id already names a different execution request')
            return get_execution(conn, old[0])
        scope = request['scope']
        for name, table in (('company_ids', 'companies'), ('job_ids', 'jobs')):
            for identifier in scope.get(name, []):
                _row(conn, table, identifier)
        ident = str(uuid4())
        conn.execute('INSERT INTO execution_runs(id,request_id,request_sha256,request_json,mode,backend,replicas,through_stage,opening_limit) VALUES (?,?,?,?,?,?,?,?,?)',
                     (ident, request_id, fingerprint, _json(request), request['mode'], request['backend'], request['replicas'], request['through'], request['limit']))
        return get_execution(conn, ident)


def get_execution(conn, execution_id: str) -> dict:
    """Read one execution and its normalized immutable request.

    Args:
        conn: Open database connection.
        execution_id: Execution UUID.

    Returns:
        Execution row, including parsed request data.
    """
    row = _row(conn, 'execution_runs', _uuid(execution_id))
    row['request'] = json.loads(row['request_json'])
    return row


def command_execution(conn, execution_id, command_id, expected_revision, command) -> dict:
    """Apply an optimistic, idempotent desired-state command.

    Args:
        conn: Coordinator connection.
        execution_id: Execution UUID.
        command_id: Command UUID retained across transport retries.
        expected_revision: Last requested-state revision observed by the caller.
        command: pause, resume, drain or cancel.

    Returns:
        The original command result, including its resulting revision.
    """
    execution_id, command_id = _uuid(execution_id), _uuid(command_id)
    _int(expected_revision, 'revision', 0, 2**63-1)
    desired = {'pause': 'paused', 'resume': 'running', 'drain': 'draining', 'cancel': 'cancelled'}
    if not isinstance(command, str) or command not in desired:
        raise ValueError('invalid execution command')
    fingerprint = _hash([execution_id, expected_revision, command])
    with _atomic(conn):
        old = conn.execute('SELECT fingerprint,result_json FROM execution_commands WHERE id=?', (command_id,)).fetchone()
        if old:
            if old[0] != fingerprint:
                raise Conflict('command_id already names another command')
            return json.loads(old[1])
        run = get_execution(conn, execution_id)
        if run['revision'] != expected_revision:
            raise Conflict('execution revision changed')
        if run['observed_state'] in TERMINAL or run['requested_state'] == 'cancelled':
            raise Conflict('execution is terminal or cancellation was requested')
        if run['requested_state'] == 'draining' and command in {'pause', 'resume'}:
            raise Conflict('a draining execution cannot resume')
        result = {'id': execution_id, 'requested_state': desired[command], 'revision': expected_revision + 1}
        conn.execute('UPDATE execution_runs SET requested_state=?,revision=revision+1,updated_at=unixepoch() WHERE id=?', (desired[command], execution_id))
        conn.execute('INSERT INTO execution_commands(id,execution_id,fingerprint,result_json) VALUES (?,?,?,?)',
                     (command_id, execution_id, fingerprint, _json(result)))
        return result


def set_observed_state(conn, execution_id, state) -> dict:
    """Record supervisor observations independently of requested-state revisions.

    Args:
        conn: Coordinator connection.
        execution_id: Execution UUID.
        state: Public observed execution state.

    Returns:
        Updated execution row.
    """
    if not isinstance(state, str) or state not in OBSERVED:
        raise ValueError('invalid observed execution state')
    with _atomic(conn):
        run = get_execution(conn, execution_id)
        if run['observed_state'] in TERMINAL and state != run['observed_state']:
            raise Conflict('terminal execution observations cannot be reversed')
        if state in TERMINAL:
            # An explicit cancel may close a run whose runtimes are all stopped while remote actions remain unresolved.
            # Their tasks, reconciliation flags, named locks and pacing holds stay exactly as they are.
            closing = int(state == 'cancelled' and run['requested_state'] == 'cancelled')
            if conn.execute('SELECT 1 FROM execution_attempts a JOIN execution_tasks t ON t.id=a.task_id WHERE t.execution_id=? AND a.stopped_at IS NULL', (run['id'],)).fetchone():
                raise Conflict('execution still has an unacknowledged runtime scope')
            if conn.execute("SELECT 1 FROM execution_groups WHERE execution_id=? AND state!='stopped'", (run['id'],)).fetchone():
                raise Conflict('execution still owns runtime capacity')
            retained = ','.join('?' for _ in RESOURCE_LIMITS)
            if conn.execute(f"""SELECT 1 FROM execution_permits p JOIN execution_attempts a ON a.id=p.attempt_id
                    JOIN execution_tasks t ON t.id=a.task_id WHERE t.execution_id=? AND p.state='held'
                    AND NOT (? AND a.reconciliation_required=1 AND p.resource NOT IN ({retained}))""",
                    (run['id'], closing, *RESOURCE_LIMITS)).fetchone():
                raise Conflict('execution still owns resource permits')
            if conn.execute("""SELECT 1 FROM execution_tasks t LEFT JOIN execution_attempts a ON a.id=t.current_attempt_id
                    WHERE t.execution_id=? AND t.state IN ('orphaned','reconciliation_required')
                    AND NOT (? AND t.state='reconciliation_required' AND COALESCE(a.reconciliation_required,0)=1)""",
                    (run['id'], closing)).fetchone():
                raise Conflict('execution still requires reconciliation')
            if closing:
                # the legacy queue knows nothing of managed holds: a held opening must not stay in line there
                conn.execute("""UPDATE jobs SET status='needs_attention',claimed_by=NULL,lease_until=NULL,
                        notes='A managed application needs reconciliation before this opening is worked again'
                    WHERE status IN ('queued','running','scraped','tailored') AND id IN (
                        SELECT t.job_id FROM execution_tasks t JOIN execution_attempts a ON a.id=t.current_attempt_id
                        WHERE t.execution_id=? AND a.reconciliation_required=1)""", (run['id'],))
            if state == 'completed' and conn.execute("SELECT 1 FROM execution_tasks WHERE execution_id=? AND state NOT IN ('succeeded','cancelled')", (run['id'],)).fetchone():
                raise Conflict('execution has unfinished tasks')
        conn.execute('UPDATE execution_runs SET observed_state=?,updated_at=unixepoch() WHERE id=?', (state, run['id']))
        return get_execution(conn, run['id'])


def _in_scope(conn, run, job_id=None, company_id=None):
    scope = run['request']['scope']
    if job_id is not None:
        job = _row(conn, 'jobs', job_id)
        owner = _company(conn, job)
        return bool(scope.get('all_queued') or job_id in scope.get('job_ids', [])
                    or (owner and owner['id'] in scope.get('company_ids', [])))
    _row(conn, 'companies', company_id)
    return bool(scope.get('all_queued') or company_id in scope.get('company_ids', []))


def _company(conn, job):
    if job.get('company_id') is not None:
        return _row(conn, 'companies', job['company_id'])
    from jobagent.tools.company_queue import resolve_company
    found = resolve_company(conn, job.get('company') or '')
    return dict(found) if found is not None else None


def _paused_continuation(conn, task, admitted):
    if not admitted or task['kind'] not in {'documents', 'apply'}:
        return False
    dependencies = conn.execute('''SELECT p.state,p.accepted_manifest_ref,p.accepted_manifest_sha256
        FROM execution_dependencies d JOIN execution_tasks p ON p.id=d.prerequisite_id
        WHERE d.task_id=?''', (task['id'],)).fetchall()
    return bool(dependencies) and all(row['state'] == 'succeeded' and row['accepted_manifest_ref']
                                      and row['accepted_manifest_sha256'] for row in dependencies)


def _reservation(conn, execution_id, job_id):
    """Read one admission's frozen policy and durable company reservation."""
    row = conn.execute('SELECT * FROM execution_admissions WHERE execution_id=? AND job_id=?',
                       (execution_id, job_id)).fetchone()
    return dict(row) if row is not None else None


def _reservation_result(conn, execution_id, job_id):
    """Describe a reservation without repairing or weakening older state.

    Args:
        conn: Canonical reader or caller-owned transaction.
        execution_id: The execution whose opening admission is inspected.
        job_id: Canonical opening ID.

    Returns:
        A confirmation flag, status, reserved company and ordinary deferred reason.

    Raises:
        PacingIdentityConflict: A previously reserved employer no longer matches.
    """
    reservation = _reservation(conn, execution_id, job_id)
    if (not reservation or reservation['pacing_captured'] != 1
            or type(reservation['pacing_max_per_company']) is not int
            or reservation['pacing_max_per_company'] < 0
            or type(reservation['pacing_window_days']) is not int
            or reservation['pacing_window_days'] < 1):
        return {'confirmed': False, 'status': 'uncaptured', 'company_id': None,
                'reason': 'Company pacing policy was not captured for this older admission; after stopping and reconciling this execution, start a new execution with the current coordinator.'}
    job = _row(conn, 'jobs', job_id)
    owner = _company(conn, job)
    reserved = reservation['pacing_company_id']
    if reserved is not None and (owner is None or owner['id'] != reserved):
        raise PacingIdentityConflict('The opening employer differs from its durable company pacing reservation')
    confirmed = reservation['pacing_status'] == 'verified' and reserved is not None
    return {'confirmed': confirmed, 'status': reservation['pacing_status'], 'company_id': reserved,
            'reason': '' if confirmed else reservation['pacing_note'] or
                'Company identity must be resolved and its pacing reservation confirmed before continuing.'}


def require_company_reservation(conn, attempt_id, token) -> dict:
    """Require a captured, verified employer reservation without changing state.

    Args:
        conn: Existing canonical connection; its transaction is left unchanged.
        attempt_id: Current physical owner's attempt UUID.
        token: Current fencing token.

    Returns:
        The matching confirmed reservation summary.

    Raises:
        PacingDeferred: Identity, quota or an older uncaptured policy needs resolution.
        PacingIdentityConflict: The canonical employer changed after reservation.
        StaleOwner: This attempt no longer owns its task.
    """
    attempt, task = _owned(conn, attempt_id, token)
    if attempt['state'] not in {'claimed', 'running'} or attempt['stopped_at'] is not None:
        raise StaleOwner('Company reservation requires a current live attempt')
    if task['job_id'] is None:
        raise PacingIdentityConflict('Discovery tasks do not own an opening reservation')
    result = _reservation_result(conn, task['execution_id'], task['job_id'])
    if not result['confirmed']:
        raise PacingDeferred(result['reason'])
    return result


def canonical_commit(conn, job_id, attempt_id, token, manifest_sha256) -> bool:
    """Whether exactly this accepted result reached the canonical record.

    True only for the publication marker of this attempt and token whose value names this opening, this accepted
    manifest and a filled application, together with the application row it was committed with. A marker that is
    missing, unreadable or different in any of these proves nothing.
    """
    if not manifest_sha256 or job_id is None:
        return False
    row = conn.execute('SELECT value FROM kv WHERE key=?', (f'execution-publication:{attempt_id}:{token}',)).fetchone()
    if row is None:
        return False
    try:
        value = json.loads(row[0])
    except (TypeError, ValueError):
        return False
    if (not isinstance(value, dict) or set(value) != {'job_id', 'manifest_sha256', 'relative', 'state'}
            or value['job_id'] != job_id or value['manifest_sha256'] != manifest_sha256 or value['state'] != 'filled'
            or not isinstance(value['relative'], str)):
        return False
    relative = value['relative']
    parts = relative.split('/')
    if len(parts) != 2 or any(not part or part.startswith('.') for part in parts):         # company/opening, nothing else
        return False
    # `db.job_key` stores `outputs/<company>/<opening>` for the usual root and the absolute folder for a configured one;
    # readers here do not share the publisher's settings, so the opening's own folder is matched under either spelling.
    return any(folder == 'outputs/' + relative or (str(folder).startswith('/') and str(folder).endswith('/' + relative))
               for folder, in (tuple(found) for found in
                               conn.execute('SELECT job_dir FROM applications WHERE job_id=?', (job_id,))))


def unpublished_applications(conn) -> list[dict]:
    """Applications that were entered and ended in a stopped success which has not reached the canonical record.

    Derived from durable rows, so it protects the opening and its account even if nothing ever runs again; no lock is
    taken back for it. The account hosts are those the attempt held a lock for, released or not.

    Returns:
        `{'job_id', 'attempt_id', 'execution_id', 'hosts'}` per such attempt.
    """
    found = []
    for row in conn.execute("""SELECT t.job_id,t.execution_id,t.accepted_manifest_sha256,a.id,a.token FROM execution_tasks t
            JOIN execution_attempts a ON a.id=t.current_attempt_id
            WHERE t.kind IN ('apply','full') AND a.entered_application=1 AND a.stopped_at IS NOT NULL
            AND a.reconciliation_required=0 AND a.state IN ('awaiting_acceptance','succeeded')""").fetchall():
        job_id, execution_id, manifest, attempt_id, token = tuple(row)
        if canonical_commit(conn, job_id, attempt_id, token, manifest):
            continue
        hosts = sorted({permit[0].split(':', 1)[1] for permit in conn.execute(
            "SELECT resource FROM execution_permits WHERE attempt_id=? AND resource LIKE 'account:%'", (attempt_id,))})
        found.append({'job_id': job_id, 'attempt_id': attempt_id, 'execution_id': execution_id, 'hosts': hosts})
    return found


def opening_hold(conn, job_id, *, excluding=None) -> dict | None:
    """The unresolved remote action on an opening, in any execution but `excluding`.

    Args:
        conn: Canonical connection.
        job_id: Canonical opening ID.
        excluding: An execution whose own tasks are not reported.

    Returns:
        `{'attempt_id', 'execution_id'}` of an attempt awaiting reconciliation, or None.
    """
    row = conn.execute("""SELECT a.id AS attempt_id,t.execution_id FROM execution_tasks t
        JOIN execution_attempts a ON a.id=t.current_attempt_id
        WHERE t.job_id=? AND a.reconciliation_required=1 AND t.execution_id!=? LIMIT 1""", (job_id, excluding or '')).fetchone()
    if row is not None:
        return {'attempt_id': row[0], 'execution_id': row[1]}
    return next(({'attempt_id': item['attempt_id'], 'execution_id': item['execution_id']} for item in unpublished_applications(conn)
                 if item['job_id'] == job_id and item['execution_id'] != (excluding or '')), None)


def account_hold(conn, url) -> dict | None:
    """The unresolved remote action still holding the account lock of this posting's host, or None.

    Args:
        conn: Canonical connection.
        url: Canonical posting address.

    Returns:
        `{'attempt_id', 'execution_id'}` of the attempt that keeps the lock until it is reconciled.
    """
    host = urlsplit(url or '').hostname
    if not host:
        return None
    row = conn.execute("""SELECT a.id,t.execution_id FROM execution_permits p JOIN execution_attempts a ON a.id=p.attempt_id
        JOIN execution_tasks t ON t.id=a.task_id WHERE p.resource=? AND a.reconciliation_required=1 LIMIT 1""",
                       ('account:' + host.casefold(),)).fetchone()
    if row is not None:
        return {'attempt_id': row[0], 'execution_id': row[1]}
    return next(({'attempt_id': item['attempt_id'], 'execution_id': item['execution_id']} for item in unpublished_applications(conn)
                 if host.casefold() in item['hosts']), None)


def _policy_allows(conn, run, task, worker_id, *, already_running=False):
    if run['observed_state'] in TERMINAL or run['requested_state'] == 'cancelled':
        return False
    admitted = (conn.execute('SELECT 1 FROM execution_admissions WHERE execution_id=? AND job_id=?',
                             (run['id'], task['job_id'])).fetchone() if task['job_id'] is not None else None)
    if not already_running and run['requested_state'] != 'running':
        if run['requested_state'] != 'draining' or not admitted:
            return False
    if task['group_id']:
        group = _row(conn, 'execution_groups', task['group_id'])
        if (group['state'] not in {'reserved', 'running'} or group['reserved_mb'] <= 0
                or (group['capacity_pending'] and not already_running)):
            return False
    if task['job_id'] is None:
        company = _row(conn, 'companies', task['company_id'])
        work = _row(conn, 'queue_requests', task['discovery_request_id'])
        return (company['status'] != 'removed' and (already_running or not company.get('paused'))
                and work['status'] in {'pending', 'running'})
    job = _row(conn, 'jobs', task['job_id'])
    company = _company(conn, job)
    if opening_hold(conn, job['id'], excluding=run['id']) is not None:
        return False
    # an application that would have to wait on an unresolved account is not started at all, in this run or a new one
    if run['through_stage'] == 'apply' and account_hold(conn, job['url']) is not None:
        return False
    if task['kind'] in {'documents', 'apply'}:
        try:
            if not _reservation_result(conn, run['id'], task['job_id'])['confirmed']:
                return False
        except PacingIdentityConflict:
            return False
    if company and (company['status'] == 'removed' or (company.get('paused') and not already_running
                                                      and not _paused_continuation(conn, task, admitted))):
        return False
    if job.get('company_cancel_requested'):
        return False
    if (not admitted and job['status'] != 'queued') or (admitted and job['status'] not in {'queued', 'running', 'scraped', 'tailored', 'failed', 'blocked', 'needs_attention'}):
        return False
    if job.get('claimed_by') and (not admitted or job['claimed_by'] != worker_id):
        return False
    protected = ('filled', 'approved', 'submission_in_progress', 'submission_unknown', 'submitted', 'confirmed')
    if conn.execute(f"SELECT 1 FROM applications WHERE (job_id=? OR url=?) AND state IN ({','.join('?' for _ in protected)}) LIMIT 1", (job['id'], job['url'], *protected)).fetchone():
        return False
    return True


def get_task(conn, task_id) -> dict:
    """Read a durable task without changing admission or ownership.

    Args:
        conn: Open database connection.
        task_id: Task UUID.

    Returns:
        Task row.
    """
    return _row(conn, 'execution_tasks', _uuid(task_id))


def get_attempt(conn, attempt_id) -> dict:
    """Read retained attempt history without renewing its lease.

    Args:
        conn: Open database connection.
        attempt_id: Attempt UUID.

    Returns:
        Attempt row.
    """
    return _row(conn, 'execution_attempts', _uuid(attempt_id))


def add_task(conn, execution_id, kind, *, job_id=None, company_id=None, discovery_request_id=None,
             depends_on=(), input_fingerprint='') -> dict:
    """Idempotently add one scoped task and immutable same-execution dependencies.

    Args:
        conn: Coordinator connection.
        execution_id: Execution UUID.
        kind: discovery, prepare, documents, apply or full.
        job_id: Canonical opening ID for every kind except discovery.
        company_id: Canonical employer ID for discovery only.
        discovery_request_id: Durable queue_requests work-cycle ID for discovery only.
        depends_on: Existing prerequisite task UUIDs in this execution.
        input_fingerprint: Optional immutable input SHA-256.

    Returns:
        Existing identical or newly created task row.
    """
    if not isinstance(kind, str) or kind not in KINDS or ((kind == 'discovery') != (company_id is not None)) or ((kind != 'discovery') != (job_id is not None)):
        raise ValueError('task kind and exactly one target must agree')
    target = _int(company_id if kind == 'discovery' else job_id, 'target ID', 1, 2**63-1)
    if kind == 'discovery':
        _int(discovery_request_id, 'discovery_request_id', 1, 2**63-1)
    elif discovery_request_id is not None:
        raise ValueError('only discovery tasks name a company request cycle')
    if input_fingerprint:
        _digest(input_fingerprint)
    deps = sorted({_uuid(value, 'dependency') for value in depends_on})
    with _atomic(conn):
        run = get_execution(conn, execution_id)
        if (run['observed_state'] in TERMINAL or run['requested_state'] == 'cancelled'
                or (run['requested_state'] == 'draining' and (job_id is None or not conn.execute(
                    'SELECT 1 FROM execution_admissions WHERE execution_id=? AND job_id=?', (run['id'], job_id)).fetchone()))):
            raise Conflict('execution no longer admits tasks')
        if not _in_scope(conn, run, job_id, company_id):
            raise Conflict('task target is outside the explicit execution scope')
        if kind == 'discovery':
            work = _row(conn, 'queue_requests', discovery_request_id)
            if work.get('company_id') != company_id:
                raise Conflict('discovery request belongs to another or unresolved company')
        if (kind == 'apply' and run['through_stage'] != 'apply') or (kind == 'documents' and run['through_stage'] == 'scrape'):
            raise Conflict('task exceeds the requested terminal stage')
        prior_kinds = set()
        for dependency in deps:
            previous = _row(conn, 'execution_tasks', dependency)
            prior_kinds.add(previous['kind'])
            if previous['execution_id'] != run['id']:
                raise Conflict('prerequisite belongs to another execution')
            if previous['job_id'] is not None and previous['job_id'] != job_id:
                raise Conflict('prerequisite belongs to another opening')
            if previous['company_id'] is not None and job_id is not None:
                owner = _company(conn, _row(conn, 'jobs', job_id))
                if owner is None or owner['id'] != previous['company_id']:
                    raise Conflict('discovery prerequisite belongs to another employer')
        allowed = {'discovery': set(), 'prepare': {'discovery'}, 'documents': {'prepare'},
                   'apply': {'prepare', 'documents'}, 'full': {'discovery'}}[kind]
        if prior_kinds - allowed or (kind == 'documents' and 'prepare' not in prior_kinds) or (kind == 'apply' and 'documents' not in prior_kinds):
            raise Conflict('task prerequisites do not establish the required phase order')
        column = 'discovery_request_id' if kind == 'discovery' else 'job_id'
        target = discovery_request_id if kind == 'discovery' else target
        old = conn.execute(f'SELECT id,input_fingerprint FROM execution_tasks WHERE execution_id=? AND kind=? AND {column}=?', (run['id'], kind, target)).fetchone()
        if old:
            old_deps = sorted(row[0] for row in conn.execute('SELECT prerequisite_id FROM execution_dependencies WHERE task_id=?', (old[0],)))
            if old[1] != input_fingerprint or old_deps != deps:
                raise Conflict('task already exists with different inputs/dependencies')
            return _row(conn, 'execution_tasks', old[0])
        ident = str(uuid4())
        conn.execute('INSERT INTO execution_tasks(id,execution_id,kind,job_id,company_id,discovery_request_id,input_fingerprint) VALUES (?,?,?,?,?,?,?)',
                     (ident, run['id'], kind, job_id, company_id, discovery_request_id, input_fingerprint))
        for dependency in deps:
            conn.execute('INSERT INTO execution_dependencies VALUES (?,?)', (ident, dependency))
        return _row(conn, 'execution_tasks', ident)


def _pacing_policy(value):
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {'max_per_company', 'window_days'}:
        raise ValueError('pacing requires exactly max_per_company and window_days')
    maximum = _int(value['max_per_company'], 'max_per_company', 0, 2**63 - 1)
    days = _int(value['window_days'], 'window_days', 1, 36500)
    return maximum, days


def _admission_holds_pacing(conn, execution_id, job_id):
    tasks = conn.execute('SELECT * FROM execution_tasks WHERE execution_id=? AND job_id=?',
                         (execution_id, job_id)).fetchall()
    if not tasks:
        return True
    if any(item['execution_id'] == execution_id and item['job_id'] == job_id for item in unpublished_applications(conn)):
        return True
    for row in tasks:
        if row['state'] in {'orphaned', 'reconciliation_required'}:
            return True
        attempts = conn.execute('SELECT * FROM execution_attempts WHERE task_id=?', (row['id'],)).fetchall()
        for attempt in attempts:
            if attempt['stopped_at'] is None or attempt['reconciliation_required'] or attempt['remote_uncertain']:
                return True
            if conn.execute("SELECT 1 FROM execution_permits WHERE attempt_id=? AND state='held' LIMIT 1", (attempt['id'],)).fetchone():
                return True
    run = get_execution(conn, execution_id)
    if run['observed_state'] in TERMINAL:
        return False
    if all(task['state'] in {'succeeded', 'failed', 'cancelled'} for task in tasks):
        if any(task['state'] in {'failed', 'cancelled'} for task in tasks):
            return False
        endpoint = {'scrape': 'prepare', 'tailor': 'documents', 'apply': 'apply'}[run['through_stage']]
        if any(task['kind'] in {endpoint, 'full'} for task in tasks):
            return False
    # Accepted preparation alone is not completion when downstream tasks are
    # created lazily. Its opening still reserves one pacing slot.
    return True


def _pacing_allows(conn, job, policy, stamp, *, exclude_job_id=None):
    """Check company capacity, ignoring only an explicit confirmation's own hold.

    Args:
        conn: Canonical connection, inside a writer transaction for admission.
        job: Current canonical posting dictionary.
        policy: Frozen maximum/window tuple, or None for explicit off.
        stamp: Epoch time used for the historical application window.
        exclude_job_id: Opening whose provisional reservation is being confirmed.

    Returns:
        Whether there is capacity, or provisional identity work is permitted.
    """
    if policy is None or policy[0] == 0:
        return True
    from jobagent.tools import pacing as P
    maximum, days = policy
    now = datetime.fromtimestamp(stamp, UTC)
    owner = _company(conn, job)
    key = owner['company_key'] if owner else P._company_key(conn, job.get('company_slug') or job.get('company') or '', {})
    if key == 'unknown':
        # Unrelated raw URLs have no common employer. Their admission permits
        # identity-producing preparation only; binding must reserve the real CID.
        return True
    recent = P.recent_counts(conn, days, now)
    legacy = P.active_counts(conn, days, now)
    count = recent.get(key, 0) + legacy.get(key, 0)
    if count >= maximum:
        return False
    floor = P._floor(days, now)
    marks = ','.join('?' for _ in P.COUNTED)
    held = set()
    keys = {}
    for admission in conn.execute('''SELECT a.execution_id,a.pacing_captured,a.pacing_company_id,
            a.pacing_status,j.* FROM execution_admissions a
            JOIN jobs j ON j.id=a.job_id''').fetchall():
        admitted = dict(admission)
        if admitted['id'] in held or admitted['id'] == exclude_job_id:
            continue
        if admitted['pacing_captured'] == 1:
            if admitted['pacing_status'] != 'verified' or admitted['pacing_company_id'] is None:
                continue
            company = _row(conn, 'companies', admitted['pacing_company_id'])
        else:
            # Old active rows retain a conservative hold, but no new worker can
            # treat their absent frozen policy as an unlimited reservation.
            company = _company(conn, admitted)
        admitted_key = company['company_key'] if company else P._company_key(
            conn, admitted.get('company_slug') or admitted.get('company') or '', keys)
        if admitted_key != key:
            continue
        counted_name = (_row(conn, 'companies', admitted['company_id'])['company_key']
                        if admitted.get('company_id') is not None else
                        admitted.get('company_slug') or admitted.get('company') or '')
        counted_key = P._company_key(conn, counted_name, keys)
        # Existing application/legacy reservations are already included above.
        # Deduplicate only under that SAME employer. A conflicting mutable job
        # identity cannot move or silently discharge a durable reservation.
        if counted_key == admitted_key and conn.execute(f'''SELECT 1 FROM applications WHERE (job_id=? OR url=?)
                AND state IN ({marks}) AND COALESCE(submitted_at,decided_at,filled_at)>=? LIMIT 1''',
                (admitted['id'], admitted['url'], *P.COUNTED, floor)).fetchone():
            continue
        if counted_key == admitted_key and admitted['status'] == 'running' and admitted.get('claimed_by'):
            continue
        if _admission_holds_pacing(conn, admitted['execution_id'], admitted['id']):
            held.add(admitted['id'])
    return count + len(held) < maximum


def confirm_company_reservation(conn, attempt_id, token, company_id) -> dict:
    """Atomically reserve a newly resolved employer using the admission's policy.

    Args:
        conn: Canonical writer connection. May own the surrounding scrape-bind transaction.
        attempt_id: Current identity-producing attempt UUID.
        token: Current fencing token.
        company_id: Verified canonical employer just bound to this opening, or None.

    Returns:
        Confirmation status and a deferred reason. Ordinary quota denial is a
        return value so the caller can commit resolved JD/company metadata.

    Raises:
        Conflict: The owner is stale or the canonical identity is inconsistent.
    """
    if company_id is not None:
        _int(company_id, 'company_id', 1, 2**63 - 1)
    with _atomic(conn):
        attempt, task = _owned(conn, attempt_id, token)
        if attempt['state'] != 'running' or attempt['stopped_at'] is not None or task['job_id'] is None:
            raise StaleOwner('Only the live opening owner can confirm its employer')
        if not _policy_allows(conn, get_execution(conn, task['execution_id']), task, attempt['worker_id'], already_running=True):
            raise Conflict('Canonical execution policy no longer permits company binding')
        job = _row(conn, 'jobs', task['job_id'])
        owner = _company(conn, job)
        if company_id is not None and (owner is None or owner['id'] != company_id):
            raise PacingIdentityConflict('Resolved company does not match the canonical opening')
        result = _reservation_result(conn, task['execution_id'], task['job_id'])
        if result['confirmed'] or result['status'] == 'uncaptured':
            return result
        if company_id is None or owner is None:
            return result
        from jobagent.tools.jobqueue import employer_key
        if employer_key(owner['company']) == 'unknown':
            return result
        reservation = _reservation(conn, task['execution_id'], task['job_id'])
        policy = (reservation['pacing_max_per_company'], reservation['pacing_window_days'])
        paused = bool(owner.get('paused'))
        allowed = not paused and _pacing_allows(conn, job, policy, _now(conn), exclude_job_id=job['id'])
        status = 'verified' if allowed else 'deferred'
        note = (f"Company {owner['company']} is paused; resume it before confirming this new opening."
                if paused else '' if allowed else
                f"Company pacing: {owner['company']} has no available slot in the frozen {policy[1]}-day window (maximum {policy[0]}).")
        conn.execute('''UPDATE execution_admissions SET pacing_company_id=?,pacing_status=?,pacing_note=?
            WHERE execution_id=? AND job_id=?''',
            (company_id if allowed else None, status, note, task['execution_id'], task['job_id']))
        return _reservation_result(conn, task['execution_id'], task['job_id'])


def claim_task(conn, execution_id, worker_id, *, kinds=None, lease_seconds=60, group_id=None, now=None,
               pacing=None, task_id=None) -> dict | None:
    """Atomically claim a ready task; expired owners never become claimable here.

    Args:
        conn: Coordinator connection.
        execution_id: Execution UUID.
        worker_id: Stable supervisor worker identity.
        kinds: Optional nonempty task-kind filter.
        lease_seconds: Positive bounded heartbeat interval.
        group_id: Optional already-reserved execution group.
        now: Optional epoch time for deterministic recovery checks.
        pacing: Optional frozen max_per_company/window_days policy. Zero maximum
            disables pacing; window_days is bounded to one hundred years.
        task_id: Optional exact advisory-selected task UUID. A blocked or absent
            selected row never falls through to another task.

    Returns:
        New attempt row with task data, or None when admission/dependencies block.
    """
    worker_id = _text(worker_id, 'worker_id')
    pacing = _pacing_policy(pacing)
    task_id = _uuid(task_id, 'task_id') if task_id is not None else None
    _int(lease_seconds, 'lease_seconds', 1, 3600)
    kinds = set(KINDS if kinds is None else kinds)
    if not kinds or kinds - KINDS:
        raise ValueError('invalid task-kind filter')
    with _atomic(conn):
        run = get_execution(conn, execution_id)
        if run['requested_state'] not in {'running', 'draining'} or run['observed_state'] in TERMINAL:
            return None
        group = _row(conn, 'execution_groups', group_id) if group_id is not None else None
        if group and (group['execution_id'] != run['id'] or group['state'] not in {'reserved', 'running'} or not group['reserved_mb']):
            raise Conflict('group has no admitted runtime capacity')
        stamp = _now(conn, now)
        for row in conn.execute("SELECT id FROM execution_tasks WHERE execution_id=? AND state='pending' ORDER BY rowid", (run['id'],)).fetchall():
            if task_id is not None and row[0] != task_id:
                continue
            task = _row(conn, 'execution_tasks', row[0])
            if task['kind'] not in kinds or not _in_scope(conn, run, task['job_id'], task['company_id']):
                continue
            # A prospective group is checked before the task row is assigned.
            candidate = {**task, 'group_id': group_id}
            if not _policy_allows(conn, run, candidate, worker_id):
                continue
            owner = (_row(conn, 'companies', task['company_id']) if task['company_id'] is not None
                     else _company(conn, _row(conn, 'jobs', task['job_id'])))
            # _policy_allows distinguishes a paused company's new opening from
            # accepted downstream work of an opening that was already active.
            if owner and owner['status'] == 'removed':
                continue
            if conn.execute("SELECT 1 FROM execution_dependencies d JOIN execution_tasks p ON p.id=d.prerequisite_id WHERE d.task_id=? AND (p.state!='succeeded' OR p.accepted_manifest_ref IS NULL OR p.accepted_manifest_sha256 IS NULL)", (task['id'],)).fetchone():
                continue
            if task['job_id'] is not None:
                conflict = conn.execute("SELECT 1 FROM execution_tasks t LEFT JOIN execution_attempts a ON a.id=t.current_attempt_id WHERE t.job_id=? AND t.id!=? AND (t.state IN ('running','awaiting_acceptance','orphaned','reconciliation_required') OR (a.id IS NOT NULL AND a.stopped_at IS NULL))", (task['job_id'], task['id'])).fetchone()
                if conflict:
                    continue
                admitted = conn.execute('SELECT 1 FROM execution_admissions WHERE execution_id=? AND job_id=?', (run['id'], task['job_id'])).fetchone()
                count = conn.execute('SELECT COUNT(*) FROM execution_admissions WHERE execution_id=?', (run['id'],)).fetchone()[0]
                if not admitted and count >= run['opening_limit']:
                    continue
                if not admitted and not _pacing_allows(conn, _row(conn, 'jobs', task['job_id']), pacing, stamp):
                    continue
                if not admitted:
                    job = _row(conn, 'jobs', task['job_id'])
                    company = _company(conn, job)
                    if company is None:
                        from jobagent.tools import company_queue as C
                        from jobagent.tools.jobqueue import employer_key
                        name = job.get('company') or job.get('company_slug') or ''
                        if employer_key(name) != 'unknown':
                            company = _row(conn, 'companies', C.identity(conn, name))
                    if company is not None:
                        from jobagent.tools.jobqueue import employer_key
                        if employer_key(company['company']) == 'unknown':
                            company = None
                    maximum, days = pacing if pacing is not None else (0, 7)
                    conn.execute('''INSERT INTO execution_admissions
                        (execution_id,job_id,pacing_captured,pacing_company_id,pacing_max_per_company,
                         pacing_window_days,pacing_status) VALUES (?,?,1,?,?,?,?)''',
                        (run['id'], task['job_id'], company['id'] if company else None,
                         maximum, days, 'verified' if company else 'provisional'))
            elif conn.execute("SELECT 1 FROM execution_tasks t LEFT JOIN execution_attempts a ON a.id=t.current_attempt_id WHERE t.company_id=? AND t.id!=? AND (t.state IN ('running','awaiting_acceptance','orphaned','reconciliation_required') OR (a.id IS NOT NULL AND a.stopped_at IS NULL))", (task['company_id'], task['id'])).fetchone():
                continue
            attempt, token = str(uuid4()), task['token'] + 1
            conn.execute('INSERT INTO execution_attempts(id,task_id,token,worker_id,group_id,group_generation,lease_until) VALUES (?,?,?,?,?,?,?)',
                         (attempt, task['id'], token, worker_id, group_id, group['generation'] if group else None, stamp + lease_seconds))
            conn.execute("UPDATE execution_tasks SET state='running',token=?,current_attempt_id=?,worker_id=?,group_id=?,waiting_reason='',updated_at=unixepoch() WHERE id=?", (token, attempt, worker_id, group_id, task['id']))
            result = _row(conn, 'execution_attempts', attempt)
            result['task'] = _row(conn, 'execution_tasks', task['id'])
            return result
        return None


def _owned(conn, attempt_id, token):
    _int(token, 'token', 1, 2**63-1)
    attempt = _row(conn, 'execution_attempts', _uuid(attempt_id, 'attempt_id'))
    task = _row(conn, 'execution_tasks', attempt['task_id'])
    if attempt['token'] != token or task['current_attempt_id'] != attempt['id'] or task['token'] != token:
        raise StaleOwner('attempt/token no longer owns the task')
    return attempt, task


def start_attempt(conn, attempt_id, token, runtime_identity) -> dict:
    """Bind an admitted attempt to its actual process/container identity.

    Args:
        conn: Coordinator connection.
        attempt_id: Claimed attempt UUID.
        token: Current task fencing token.
        runtime_identity: Supervisor-verified process start identity or container ID.

    Returns:
        Updated attempt row.
    """
    runtime_identity = _text(runtime_identity, 'runtime_identity', 500)
    with _atomic(conn):
        attempt, task = _owned(conn, attempt_id, token)
        if attempt['state'] not in {'claimed', 'running'} or attempt['stopped_at'] is not None:
            raise Conflict('attempt cannot start')
        if attempt['runtime_identity'] not in (None, runtime_identity):
            raise Conflict('attempt runtime identity changed')
        if attempt['state'] == 'claimed' and not _policy_allows(conn, get_execution(conn, task['execution_id']), task, attempt['worker_id']):
            raise Conflict('dispatch is no longer authorized by canonical execution policy')
        conn.execute("UPDATE execution_attempts SET state='running',runtime_identity=? WHERE id=?", (runtime_identity, attempt_id))
        return _row(conn, 'execution_attempts', attempt_id)


def heartbeat(conn, attempt_id, token, *, lease_seconds=60, now=None) -> bool:
    """Renew only a live, unexpired current owner; never revive an orphan.

    Args:
        conn: Coordinator connection.
        attempt_id: Current attempt UUID.
        token: Current task token.
        lease_seconds: Positive bounded renewal interval.
        now: Optional epoch time.

    Returns:
        True when renewed; False when expired or no longer live.
    """
    _int(lease_seconds, 'lease_seconds', 1, 3600)
    with _atomic(conn):
        attempt, _ = _owned(conn, attempt_id, token)
        stamp = _now(conn, now)
        if attempt['state'] not in {'claimed', 'running'} or attempt['lease_until'] <= stamp:
            return False
        conn.execute('UPDATE execution_attempts SET lease_until=? WHERE id=?', (stamp + lease_seconds, attempt_id))
        return True


def finish_attempt(conn, attempt_id, token, *, outcome, receipt_ref=None, receipt_sha256=None, note='') -> dict:
    """Record a worker result without accepting its manifest or publishing a job.

    Args:
        conn: Coordinator connection.
        attempt_id: Current attempt UUID.
        token: Current task token.
        outcome: succeeded or failed.
        receipt_ref: Immutable proposed result-receipt reference on success.
        receipt_sha256: SHA-256 of that receipt.
        note: Bounded diagnostic, never a credential.

    Returns:
        Updated attempt; success still requires physical stop and acceptance.
    """
    if not isinstance(outcome, str) or outcome not in {'succeeded', 'failed'}:
        raise ValueError('invalid attempt outcome')
    if outcome == 'succeeded':
        receipt_ref, receipt_sha256 = _reference(receipt_ref, receipt_sha256)
    elif receipt_ref is not None or receipt_sha256 is not None:
        receipt_ref, receipt_sha256 = _reference(receipt_ref, receipt_sha256)
    with _atomic(conn):
        attempt, _ = _owned(conn, attempt_id, token)
        if attempt['state'] not in {'claimed', 'running'} or attempt['stopped_at'] is not None:
            raise Conflict('only a live owner can finish an attempt')
        state = 'awaiting_acceptance' if outcome == 'succeeded' else 'failed'
        conn.execute('UPDATE execution_attempts SET state=?,receipt_ref=?,receipt_sha256=?,note=?,finished_at=unixepoch() WHERE id=?',
                     (state, receipt_ref, receipt_sha256, str(note)[:1000], attempt_id))
        conn.execute('UPDATE execution_tasks SET state=?,note=?,updated_at=unixepoch() WHERE id=?', (state, str(note)[:1000], attempt['task_id']))
        return _row(conn, 'execution_attempts', attempt_id)


def mark_application_entered(conn, attempt_id, token, *, uncertain=False) -> None:
    """Record entry into remote application/account actions before dispatch.

    Args:
        conn: Coordinator connection.
        attempt_id: Current live attempt UUID.
        token: Current task token.
        uncertain: Whether an external action's result needs reconciliation.
    """
    if type(uncertain) is not bool:
        raise ValueError('uncertain must be boolean')
    with _atomic(conn):
        attempt, task = _owned(conn, attempt_id, token)
        if attempt['state'] not in {'claimed', 'running'}:
            raise Conflict('remote action requires a live attempt')
        if not _policy_allows(conn, get_execution(conn, task['execution_id']), task, attempt['worker_id'],
                              already_running=attempt['state'] == 'running'):
            raise Conflict('remote action is no longer authorized by canonical execution policy')
        require_company_reservation(conn, attempt_id, token)
        conn.execute('UPDATE execution_attempts SET entered_application=1,remote_uncertain=MAX(remote_uncertain,?) WHERE id=?', (int(uncertain), attempt_id))


def expire_attempts(conn, *, now=None) -> list[str]:
    """Mark expired live attempts orphaned, retaining ownership and all permits.

    Args:
        conn: Coordinator connection.
        now: Optional epoch time.

    Returns:
        Attempt UUIDs requiring supervisor reconciliation, never takeover.
    """
    with _atomic(conn):
        ids = [row[0] for row in conn.execute("SELECT id FROM execution_attempts WHERE state IN ('claimed','running') AND lease_until<=?", (_now(conn, now),))]
        for ident in ids:
            attempt = _row(conn, 'execution_attempts', ident)
            conn.execute("UPDATE execution_attempts SET state='orphaned' WHERE id=?", (ident,))
            conn.execute("UPDATE execution_tasks SET state='orphaned',waiting_reason='physical stop must be confirmed',updated_at=unixepoch() WHERE id=? AND current_attempt_id=?", (attempt['task_id'], ident))
        return ids


def acknowledge_stopped(conn, attempt_id, token, runtime_identity, *, evidence='supervisor confirmed stopped') -> dict:
    """Acknowledge physical stop without automatically retrying or releasing locks.

    Args:
        conn: Coordinator connection.
        attempt_id: Current attempt UUID.
        token: Current task token.
        runtime_identity: Recorded runtime identity, or not_launched for an unstarted claim.
        evidence: Supervisor stop receipt reference/diagnostic.

    Returns:
        Updated attempt with any required remote-action reconciliation hold.
    """
    evidence = _text(evidence, 'stop evidence', 2000)
    with _atomic(conn):
        attempt, task = _owned(conn, attempt_id, token)
        group = _row(conn, 'execution_groups', attempt['group_id']) if attempt['group_id'] else None
        expected = attempt['runtime_identity'] or (group['runtime_identity'] if group else None) or 'not_launched'
        if runtime_identity != expected:
            raise Conflict('stop acknowledgment names another runtime')
        if attempt['stopped_at'] is not None:
            return attempt
        uncertain = bool(attempt['remote_uncertain'] or (task['kind'] in {'apply', 'full'} and attempt['entered_application'] and attempt['state'] != 'awaiting_acceptance'))
        state = 'reconciliation_required' if uncertain else attempt['state']
        if state in {'claimed', 'running'}:
            state = 'failed'
        conn.execute('UPDATE execution_attempts SET stopped_at=unixepoch(),stop_evidence=?,state=?,reconciliation_required=? WHERE id=?',
                     (evidence, state, int(uncertain), attempt_id))
        conn.execute('UPDATE execution_tasks SET state=?,updated_at=unixepoch() WHERE id=?', (state, task['id']))
        conn.execute("UPDATE execution_resource_waits SET state='cancelled',released_at=? WHERE attempt_id=? AND state='waiting'", (time.time(), attempt_id))
        return _row(conn, 'execution_attempts', attempt_id)


def reconcile_attempt(conn, attempt_id, token, *, safe_to_retry, note) -> dict:
    """Record explicit remote-action reconciliation after physical stop.

    Args:
        conn: Coordinator connection.
        attempt_id: Current stopped attempt UUID.
        token: Current task token.
        safe_to_retry: Explicit confirmation that retry cannot duplicate remote effects.
        note: Reconciliation evidence reference/diagnostic.

    Returns:
        Updated attempt. A negative resolution preserves its hold.
    """
    if type(safe_to_retry) is not bool:
        raise ValueError('safe_to_retry must be boolean')
    note = _text(note, 'reconciliation note', 2000)
    with _atomic(conn):
        attempt, task = _owned(conn, attempt_id, token)
        # a finished execution can no longer publish: what it left unpublished is settled here, like any other hold
        orphaned = (get_execution(conn, task['execution_id'])['observed_state'] in TERMINAL
                    and any(item['attempt_id'] == attempt['id'] for item in unpublished_applications(conn)))
        if orphaned:
            conn.execute("""UPDATE execution_attempts SET state='reconciliation_required',reconciliation_required=1,remote_uncertain=1
                WHERE id=?""", (attempt_id,))
            conn.execute("UPDATE execution_tasks SET state='reconciliation_required' WHERE id=?", (task['id'],))
        elif attempt['stopped_at'] is None or not attempt['reconciliation_required']:
            raise Conflict('attempt is not a stopped reconciliation hold')
        conn.execute('UPDATE execution_attempts SET reconciliation_note=? WHERE id=?', (note, attempt_id))
        if safe_to_retry:
            conn.execute("UPDATE execution_attempts SET reconciliation_required=0,remote_uncertain=0,state='failed' WHERE id=?", (attempt_id,))
            # the runtime is stopped and the remote state is settled: the locks kept for this question are free again
            conn.execute("UPDATE execution_permits SET state='released',released_at=unixepoch() WHERE attempt_id=? AND state='held'", (attempt_id,))
            conn.execute("UPDATE execution_resource_waits SET state='released',released_at=? WHERE attempt_id=? AND state='acquired'", (time.time(), attempt_id))
            conn.execute("UPDATE execution_tasks SET state='failed',updated_at=unixepoch() WHERE id=?", (task['id'],))
        return _row(conn, 'execution_attempts', attempt_id)


def accept_manifest(conn, attempt_id, token, manifest_ref, manifest_sha256) -> dict:
    """Accept a coordinator-verified immutable manifest after the child stopped.

    Args:
        conn: Coordinator connection.
        attempt_id: Current successful attempt UUID.
        token: Current task token.
        manifest_ref: Reference independently checked by the publication adapter.
        manifest_sha256: Verified immutable manifest hash.

    Returns:
        Succeeded task, now eligible to satisfy dependency checks.
    """
    manifest_ref, manifest_sha256 = _reference(manifest_ref, manifest_sha256)
    with _atomic(conn):
        attempt, task = _owned(conn, attempt_id, token)
        if task['state'] == 'succeeded':
            if (task['accepted_manifest_ref'], task['accepted_manifest_sha256']) != (manifest_ref, manifest_sha256):
                raise Conflict('accepted task manifest is immutable')
            return task
        if attempt['state'] != 'awaiting_acceptance' or attempt['stopped_at'] is None or attempt['reconciliation_required']:
            raise Conflict('only a stopped, reconciled success can be accepted')
        if not attempt['receipt_ref'] or not attempt['receipt_sha256']:
            raise Conflict('success has no result receipt')
        conn.execute("UPDATE execution_attempts SET state='succeeded' WHERE id=?", (attempt_id,))
        conn.execute("UPDATE execution_tasks SET state='succeeded',accepted_manifest_ref=?,accepted_manifest_sha256=?,updated_at=unixepoch() WHERE id=?", (manifest_ref, manifest_sha256, task['id']))
        return _row(conn, 'execution_tasks', task['id'])


def refuse_publication(conn, attempt_id, token, *, note) -> bool:
    """Settle a stopped result that a cancelled execution will never publish.

    An application that was entered and has no canonical record becomes a reconciliation hold, keeping its named locks
    and any accepted manifest for inspection. Anything else is settled without a hold and releases its named locks; an
    accepted result whose canonical record was already committed stays succeeded.

    Args:
        conn: Coordinator connection.
        attempt_id: Current stopped attempt UUID.
        token: Current task token.
        note: Why publication was refused.

    Returns:
        True when a reconciliation hold now protects the opening.
    """
    note = _text(note, 'refusal note', 1000)
    with _atomic(conn):
        attempt, task = _owned(conn, attempt_id, token)
        if (get_execution(conn, task['execution_id'])['requested_state'] != 'cancelled' or attempt['stopped_at'] is None
                or attempt['state'] not in {'awaiting_acceptance', 'succeeded'}):
            raise Conflict('only a stopped result of a cancelled execution can be refused')
        accepted_record = (attempt['state'] == 'succeeded'
                           and canonical_commit(conn, task['job_id'], attempt_id, token, task['accepted_manifest_sha256']))
        hold = bool(not accepted_record and task['kind'] in {'apply', 'full'} and attempt['entered_application'])
        if hold:
            conn.execute("""UPDATE execution_attempts SET state='reconciliation_required',reconciliation_required=1,remote_uncertain=1,
                note=? WHERE id=?""", (note, attempt_id))
            conn.execute("UPDATE execution_tasks SET state='reconciliation_required',note=?,updated_at=unixepoch() WHERE id=?",
                         (note, task['id']))
            return True
        if not accepted_record:
            conn.execute("UPDATE execution_attempts SET state='failed',note=? WHERE id=?", (note, attempt_id))
            conn.execute("UPDATE execution_tasks SET state='failed',note=?,updated_at=unixepoch() WHERE id=?", (note, task['id']))
        conn.execute("UPDATE execution_permits SET state='released',released_at=unixepoch() WHERE attempt_id=? AND state='held'",
                     (attempt_id,))
        return False


def retry_task(conn, task_id) -> dict:
    """Make a stopped, reconciled failed/orphaned task pending without erasing history.

    Args:
        conn: Coordinator connection.
        task_id: Task UUID.

    Returns:
        Pending task; its next claim obtains a new UUID and larger token.
    """
    with _atomic(conn):
        task = _row(conn, 'execution_tasks', _uuid(task_id))
        if task['state'] not in {'failed', 'orphaned'} or not task['current_attempt_id']:
            raise Conflict('task is not retryable')
        run = get_execution(conn, task['execution_id'])
        if run['observed_state'] in TERMINAL or run['requested_state'] == 'cancelled':
            ended = run['observed_state'] if run['observed_state'] in TERMINAL else 'being cancelled'
            again = (f"queue it again if it is not queued (`jobagent queue requeue {task['job_id']}`), then start a new execution "
                     f"(`jobagent execution start --job-id {task['job_id']} ...`)" if task['job_id'] is not None else
                     f"import the company again, then start a new execution (`jobagent execution start --company-id {task['company_id']} ...`)")
            raise Conflict(f"execution {run['id']} is {ended}: retry cannot reopen it. To work this again, {again}")
        attempt = _row(conn, 'execution_attempts', task['current_attempt_id'])
        if attempt['stopped_at'] is None or attempt['reconciliation_required']:
            raise Conflict('physical stop/reconciliation is required before retry')
        if conn.execute("SELECT 1 FROM execution_permits WHERE attempt_id=? AND state='held'", (attempt['id'],)).fetchone():
            raise Conflict('attempt still owns resource permits')
        conn.execute("UPDATE execution_tasks SET state='pending',worker_id=NULL,group_id=NULL,waiting_reason='',updated_at=unixepoch() WHERE id=?", (task_id,))
        return _row(conn, 'execution_tasks', task_id)


def reserve_group(conn, execution_id, group_key, memory_mb) -> dict:
    """Reserve group memory before launch, retaining prior generation history.

    Args:
        conn: Coordinator connection.
        execution_id: Execution UUID.
        group_key: Stable worker/group slot within this execution.
        memory_mb: Positive memory reservation in MiB (1024 squared bytes), capped at eight GiB.

    Returns:
        New generation row, still requiring runtime identity confirmation.
    """
    memory_mb = _int(memory_mb, 'memory_mb', 1, MEMORY_LIMIT_MB)
    group_key = _text(group_key, 'group_key')
    with _atomic(conn):
        run = get_execution(conn, execution_id)
        draining_work = run['requested_state'] == 'draining' and conn.execute('''
            SELECT 1 FROM execution_tasks t JOIN execution_admissions a
              ON a.execution_id=t.execution_id AND a.job_id=t.job_id
            WHERE t.execution_id=? AND t.kind!='discovery'
              AND t.state NOT IN ('succeeded','cancelled') LIMIT 1''', (run['id'],)).fetchone()
        if (run['requested_state'] != 'running' and not draining_work) or run['observed_state'] in TERMINAL:
            raise Conflict('execution does not admit runtime groups')
        previous = conn.execute('SELECT generation,state,reserved_mb FROM execution_groups WHERE execution_id=? AND group_key=? ORDER BY generation DESC LIMIT 1', (run['id'], group_key)).fetchone()
        if previous and (previous[1] != 'stopped' or previous[2]):
            raise Conflict('previous group generation is not confirmed stopped')
        active = conn.execute("SELECT COUNT(*) FROM execution_groups WHERE execution_id=? AND state!='stopped'", (run['id'],)).fetchone()[0]
        if active >= run['replicas']:
            raise Conflict('requested group count exceeds replica admission')
        total = conn.execute('SELECT COALESCE(SUM(reserved_mb),0) FROM execution_groups').fetchone()[0]
        if total + memory_mb > MEMORY_LIMIT_MB:
            raise Conflict('global worker memory capacity is exhausted')
        ident = str(uuid4())
        conn.execute('INSERT INTO execution_groups(id,execution_id,group_key,generation,reserved_mb,requested_mb) VALUES (?,?,?,?,?,?)',
                     (ident, run['id'], group_key, previous[0] + 1 if previous else 1, memory_mb, memory_mb))
        return _row(conn, 'execution_groups', ident)


def attach_group_identity(conn, group_id, generation, runtime_identity) -> dict:
    """Record a recovered runtime incarnation without asserting it is running.

    Args:
        conn: Coordinator connection.
        group_id: Existing reserved or stopping group UUID.
        generation: Expected durable group incarnation.
        runtime_identity: Independently verified container or native invocation ID.

    Returns:
        Unchanged lifecycle and capacity with the immutable recovered identity.
        Repeating the same identity on a running group is also safe.

    Raises:
        Conflict: The generation ended or already names another runtime.
    """
    _int(generation, 'generation', 1, 2**63 - 1)
    runtime_identity = _text(runtime_identity, 'runtime_identity', 500)
    with _atomic(conn):
        group = _row(conn, 'execution_groups', _uuid(group_id))
        if (group['generation'] != generation or group['state'] not in {'reserved', 'stopping', 'running'}
                or group['reserved_mb'] <= 0):
            raise Conflict('runtime identity has no unresolved reserved generation')
        if group['runtime_identity'] not in (None, runtime_identity):
            raise Conflict('group runtime identity changed')
        conn.execute('UPDATE execution_groups SET runtime_identity=? WHERE id=?', (runtime_identity, group_id))
        return _row(conn, 'execution_groups', group_id)


def confirm_group_running(conn, group_id, generation, runtime_identity) -> dict:
    """Confirm an actual runtime only after its capacity was reserved.

    Args:
        conn: Coordinator connection.
        group_id: Reserved group UUID.
        generation: Expected generation number.
        runtime_identity: Verified process/container identity.

    Returns:
        Running group row.
    """
    _int(generation, 'generation', 1, 2**63-1)
    runtime_identity = _text(runtime_identity, 'runtime_identity', 500)
    with _atomic(conn):
        group = _row(conn, 'execution_groups', _uuid(group_id))
        if group['generation'] != generation or group['state'] not in {'reserved', 'running'} or not group['reserved_mb']:
            raise Conflict('runtime generation has no reserved capacity')
        if group['runtime_identity'] not in (None, runtime_identity):
            raise Conflict('group runtime identity changed')
        conn.execute("UPDATE execution_groups SET state='running',runtime_identity=? WHERE id=?", (runtime_identity, group_id))
        return _row(conn, 'execution_groups', group_id)


def reserve_group_capacity(conn, group_id, generation, memory_mb, *, expected_revision, operation_id) -> dict:
    """Reserve one revision-bound resize before changing the actual runtime.

    Args:
        conn: Coordinator connection.
        group_id: Runtime group UUID.
        generation: Expected runtime generation.
        memory_mb: Requested limit in MiB (1024 squared bytes).
        expected_revision: Current capacity revision observed before the request.
        operation_id: UUID retained across retries of this exact resize.

    Returns:
        Incremented capacity revision and operation identity. Increases charge
        immediately; decreases retain the old charge until verified completion.
    """
    _int(generation, 'generation', 1, 2**63-1)
    _int(expected_revision, 'expected_revision', 0, 2**63-1)
    memory_mb = _int(memory_mb, 'memory_mb', 1, MEMORY_LIMIT_MB)
    operation_id = _uuid(operation_id, 'operation_id')
    fingerprint = _hash([group_id, generation, memory_mb, expected_revision])
    with _atomic(conn):
        group = _row(conn, 'execution_groups', _uuid(group_id))
        old = conn.execute('SELECT fingerprint FROM execution_capacity_ops WHERE id=?', (operation_id,)).fetchone()
        if old:
            if old[0] != fingerprint or group['capacity_operation_id'] != operation_id:
                raise Conflict('resize operation was changed or superseded')
            return group
        if (group['generation'] != generation or group['state'] not in {'reserved', 'running'}
                or group['capacity_revision'] != expected_revision or group['capacity_pending']):
            raise Conflict('group generation/revision already has another capacity operation')
        charge = max(group['reserved_mb'], memory_mb)
        total = conn.execute('SELECT COALESCE(SUM(reserved_mb),0) FROM execution_groups').fetchone()[0]
        if total - group['reserved_mb'] + charge > MEMORY_LIMIT_MB:
            raise Conflict('global worker memory capacity is exhausted')
        revision = expected_revision + 1
        conn.execute('INSERT INTO execution_capacity_ops(id,group_id,fingerprint,revision,requested_mb) VALUES (?,?,?,?,?)',
                     (operation_id, group_id, fingerprint, revision, memory_mb))
        conn.execute('UPDATE execution_groups SET requested_mb=?,reserved_mb=?,capacity_revision=?,capacity_operation_id=?,capacity_pending=1 WHERE id=?',
                     (memory_mb, charge, revision, operation_id, group_id))
        return _row(conn, 'execution_groups', group_id)


def _capacity_operation(conn, group_id, generation, runtime_identity, revision, operation_id):
    _int(generation, 'generation', 1, 2**63-1)
    _int(revision, 'capacity_revision', 1, 2**63-1)
    operation_id = _uuid(operation_id, 'operation_id')
    group = _row(conn, 'execution_groups', _uuid(group_id))
    if (group['generation'] != generation or group['state'] != 'running'
            or group['runtime_identity'] != runtime_identity or group['capacity_revision'] != revision
            or group['capacity_operation_id'] != operation_id):
        raise Conflict('capacity acknowledgment names another runtime operation')
    return group, operation_id


def confirm_group_capacity(conn, group_id, generation, memory_mb, runtime_identity, *, capacity_revision, operation_id) -> dict:
    """Confirm the exact enforced resize, rejecting delayed ABA acknowledgments.

    Args:
        conn: Coordinator connection.
        group_id: Runtime group UUID.
        generation: Expected runtime generation.
        memory_mb: Verified actual limit in MiB (1024 squared bytes).
        runtime_identity: Exact inspected process/container incarnation.
        capacity_revision: Revision returned by reservation.
        operation_id: UUID returned by that same reservation.

    Returns:
        Updated group, releasing any verified decrease only once.
    """
    _int(memory_mb, 'memory_mb', 1, MEMORY_LIMIT_MB)
    with _atomic(conn):
        group, operation_id = _capacity_operation(conn, group_id, generation, runtime_identity, capacity_revision, operation_id)
        if group['requested_mb'] != memory_mb:
            raise Conflict('actual runtime capacity differs from the requested resize')
        conn.execute('UPDATE execution_groups SET reserved_mb=?,capacity_pending=0 WHERE id=?', (memory_mb, group_id))
        conn.execute("UPDATE execution_capacity_ops SET state='confirmed' WHERE id=?", (operation_id,))
        return _row(conn, 'execution_groups', group_id)


def reconcile_group_capacity(conn, group_id, generation, memory_mb, runtime_identity, *, capacity_revision, operation_id, evidence) -> dict:
    """Resolve an uncertain resize by inspecting the exact runtime operation.

    Args:
        conn: Coordinator connection.
        group_id: Runtime group UUID.
        generation: Expected runtime generation.
        memory_mb: Verified actual limit, at most the already reserved charge.
        runtime_identity: Inspected process/container incarnation.
        capacity_revision: Pending operation revision.
        operation_id: Pending operation UUID.
        evidence: Supervisor inspection receipt reference.

    Returns:
        Reconciled group; another resize may now reserve the next revision.
    """
    _int(memory_mb, 'memory_mb', 1, MEMORY_LIMIT_MB)
    evidence = _text(evidence, 'capacity reconciliation evidence', 2000)
    with _atomic(conn):
        group, operation_id = _capacity_operation(conn, group_id, generation, runtime_identity, capacity_revision, operation_id)
        if not group['capacity_pending'] or memory_mb > group['reserved_mb']:
            raise Conflict('capacity operation is not pending or exceeds its reservation')
        conn.execute('UPDATE execution_groups SET reserved_mb=?,requested_mb=?,capacity_pending=0 WHERE id=?', (memory_mb, memory_mb, group_id))
        conn.execute("UPDATE execution_capacity_ops SET state='reconciled',evidence=? WHERE id=?", (evidence, operation_id))
        return _row(conn, 'execution_groups', group_id)


def request_group_stop(conn, group_id, generation) -> dict:
    """Persist a stop intent before the supervisor terminates the runtime.

    Args:
        conn: Coordinator connection.
        group_id: Runtime group UUID.
        generation: Expected generation number.

    Returns:
        Stopping group, retaining its full capacity reservation.
    """
    _int(generation, 'generation', 1, 2**63-1)
    with _atomic(conn):
        group = _row(conn, 'execution_groups', _uuid(group_id))
        if group['generation'] != generation or group['state'] == 'stopped':
            raise Conflict('group generation cannot be stopped again')
        conn.execute("UPDATE execution_groups SET state='stopping' WHERE id=?", (group_id,))
        return _row(conn, 'execution_groups', group_id)


def confirm_group_stopped(conn, group_id, generation, runtime_identity) -> dict:
    """Release memory only after all child scopes and this exact runtime stopped.

    Args:
        conn: Coordinator connection.
        group_id: Runtime group UUID.
        generation: Expected generation.
        runtime_identity: Recorded identity, or not_launched for a reserved group.

    Returns:
        Stopped group with zero memory reservation; resource permits stay explicit.
    """
    _int(generation, 'generation', 1, 2**63-1)
    with _atomic(conn):
        group = _row(conn, 'execution_groups', _uuid(group_id))
        if group['generation'] != generation or runtime_identity != (group['runtime_identity'] or 'not_launched'):
            raise Conflict('stop acknowledgment names another runtime generation')
        if conn.execute('SELECT 1 FROM execution_attempts WHERE group_id=? AND stopped_at IS NULL', (group_id,)).fetchone():
            raise Conflict('group still has an unacknowledged child scope')
        if group['capacity_pending'] and group['capacity_operation_id']:
            conn.execute("UPDATE execution_capacity_ops SET state='stopped',evidence='runtime scope confirmed stopped' WHERE id=?", (group['capacity_operation_id'],))
        conn.execute("UPDATE execution_groups SET state='stopped',reserved_mb=0,requested_mb=0,capacity_pending=0,stopped_at=unixepoch() WHERE id=?", (group_id,))
        return _row(conn, 'execution_groups', group_id)


def acquire_resource(conn, attempt_id, token, resource, *, units=1, parent_permit_id=None) -> dict:
    """Reserve a fixed pool permit or exclusive named lock for a live attempt.

    Args:
        conn: Coordinator connection.
        attempt_id: Current live owner UUID.
        token: Current task token.
        resource: llm, browser, latex, or a scoped named lock such as account:host.
        units: Positive quantity; named locks have capacity one.
        parent_permit_id: Optional same-owner nesting reference to the SAME actual
            reservation. Independent model/browser requests require root permits.

    Returns:
        Held permit. Nested references do not double-charge an ancestor.
    """
    if (not isinstance(resource, str) or not re.fullmatch(r'[a-z][A-Za-z0-9:._/-]{0,199}', resource)
            or (resource not in RESOURCE_LIMITS and ':' not in resource)):
        raise ValueError('invalid resource name')
    limit = RESOURCE_LIMITS.get(resource, 1)
    units = _int(units, 'units', 1, limit)
    with _atomic(conn):
        attempt, _ = _owned(conn, attempt_id, token)
        if attempt['state'] not in {'claimed', 'running'} or attempt['stopped_at'] is not None:
            raise Conflict('resource admission requires a live attempt')
        charged = units
        if parent_permit_id is not None:
            parent = _row(conn, 'execution_permits', _uuid(parent_permit_id))
            if (parent['attempt_id'], parent['token'], parent['resource'], parent['state']) != (attempt_id, token, resource, 'held') or units > parent['units']:
                raise Conflict('nested permit must reference the same live owner reservation')
            charged = 0
        used = conn.execute("SELECT COALESCE(SUM(charged_units),0) FROM execution_permits WHERE resource=? AND state='held'", (resource,)).fetchone()[0]
        if used + charged > limit:
            raise CapacityUnavailable('resource capacity is exhausted')
        ident = str(uuid4())
        conn.execute('INSERT INTO execution_permits(id,attempt_id,token,resource,units,charged_units,parent_id) VALUES (?,?,?,?,?,?,?)',
                     (ident, attempt_id, token, resource, units, charged, parent_permit_id))
        return _row(conn, 'execution_permits', ident)


def begin_resource_wait(conn, attempt_id, token, resource) -> str:
    """Record one actual resource waiter without reserving capacity or holding SQL locks."""
    resource = _text(resource, 'resource', 200)
    with _atomic(conn):
        attempt, _ = _owned(conn, attempt_id, token)
        if attempt['state'] != 'running' or attempt['stopped_at'] is not None:
            raise StaleOwner('Stopped attempts cannot wait for resources')
        identifier = str(uuid4())
        conn.execute('INSERT INTO execution_resource_waits(id,attempt_id,token,resource,created_at) VALUES(?,?,?,?,?)',
                     (identifier, attempt_id, token, resource, time.time()))
        return identifier


def complete_resource_wait(conn, wait_id, attempt_id, token, *, permit_id=None) -> None:
    """Bind admission to its actual permit, or cancel only this precise waiting call."""
    with _atomic(conn):
        _owned(conn, attempt_id, token)
        row = _row(conn, 'execution_resource_waits', _uuid(wait_id))
        if (row['attempt_id'], row['token']) != (attempt_id, token):
            raise StaleOwner('Resource wait belongs to another attempt')
        if row['state'] != 'waiting':
            return
        if permit_id is None:
            conn.execute("UPDATE execution_resource_waits SET state='cancelled',released_at=? WHERE id=?", (time.time(), wait_id))
        else:
            permit = _row(conn, 'execution_permits', _uuid(permit_id))
            if (permit['attempt_id'], permit['token'], permit['resource']) != (attempt_id, token, row['resource']):
                raise StaleOwner('Resource admission names another permit')
            conn.execute("UPDATE execution_resource_waits SET state='acquired',acquired_at=?,permit_id=? WHERE id=?", (time.time(), permit_id, wait_id))


def release_resource(conn, permit_id, attempt_id, token) -> dict:
    """Release only an owned permit; failures require physical-stop acknowledgment.

    Args:
        conn: Coordinator connection.
        permit_id: Held permit UUID.
        attempt_id: Its current task owner UUID.
        token: Current fencing token.

    Returns:
        Released permit. Named locks remain held during remote reconciliation.
    """
    with _atomic(conn):
        attempt, _ = _owned(conn, attempt_id, token)
        permit = _row(conn, 'execution_permits', _uuid(permit_id))
        if (permit['attempt_id'], permit['token']) != (attempt_id, token):
            raise StaleOwner('permit belongs to another attempt')
        if permit['state'] == 'released':
            return permit
        if attempt['state'] not in {'claimed', 'running'} and attempt['stopped_at'] is None:
            raise Conflict('failed/finished attempt needs physical-stop acknowledgment')
        if (attempt['reconciliation_required'] or attempt['remote_uncertain']) and permit['resource'] not in RESOURCE_LIMITS:
            raise Conflict('named lock remains held until remote reconciliation')
        if conn.execute("SELECT 1 FROM execution_permits WHERE parent_id=? AND state='held'", (permit_id,)).fetchone():
            raise Conflict('release nested resource references first')
        conn.execute("UPDATE execution_permits SET state='released',released_at=unixepoch() WHERE id=?", (permit_id,))
        conn.execute("UPDATE execution_resource_waits SET state='released',released_at=? WHERE permit_id=? AND state='acquired'", (time.time(), permit_id))
        return _row(conn, 'execution_permits', permit_id)
