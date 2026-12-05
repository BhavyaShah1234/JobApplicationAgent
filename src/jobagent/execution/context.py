"""Validated managed-worker context and cross-process resource ownership.

An invalid managed context raises rather than falling back to legacy execution.
Workers use private state/data/artifact overlays and the one canonical work
database. Opening that database never performs migrations or backfills.
"""

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
from uuid import UUID

from jobagent.execution.store import PacingDeferred


ENVIRONMENT = 'JOBAGENT_MANAGED_SCOPE'
_SEEN: dict[int, tuple[str, str, 'Scope']] = {}
_LOCK = threading.Lock()


class ManagedContextError(RuntimeError):
    """Managed ownership or configuration is invalid; do not use legacy paths."""


class ManagedIdentityConflict(ManagedContextError):
    """A stage tried to bind another canonical opening or employer."""


@dataclass(frozen=True)
class Scope:
    """One immutable phase attempt, supplied by the trusted host supervisor."""

    execution_id: str
    task_id: str
    attempt_id: str
    token: int
    group_id: str
    generation: int
    kind: str
    state_root: Path
    runtime_root: Path
    snapshot_root: Path
    canonical_outputs: Path
    job_id: int | None
    company_id: int | None

    @property
    def database(self) -> Path:
        """The sole shared job/task database, never an attempt-local clone."""
        return self.state_root / 'jobs.sqlite'

    @property
    def private_state(self) -> Path:
        """Mutable private caches and browser runtime for this attempt."""
        return self.runtime_root / 'state'

    @property
    def private_data(self) -> Path:
        """Personal-data overlay; frozen execution inputs remain unchanged."""
        return self.runtime_root / 'data'

    @property
    def private_outputs(self) -> Path:
        """Attempt artifacts awaiting coordinator validation and publication."""
        return self.runtime_root / 'outputs'

    def connect(self, *, validate: bool = True) -> sqlite3.Connection:
        """Open an existing canonical database without schema or journal writes.

        Args:
            validate: Verify current attempt ownership before returning it.

        Returns:
            Named-row connection with foreign keys enabled and no migrations.

        Raises:
            ManagedContextError: Schema, journal mode or ownership is invalid.
        """
        conn = sqlite3.connect(self.database.as_uri() + '?mode=rw', uri=True, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute('PRAGMA foreign_keys=ON')
            if conn.execute('PRAGMA journal_mode').fetchone()[0] != 'wal':
                raise ManagedContextError('Managed workers require an initialized WAL database')
            required = {'jobs', 'companies', 'execution_runs', 'execution_groups',
                        'execution_tasks', 'execution_attempts', 'execution_permits', 'execution_resource_waits'}
            present = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not required <= present:
                raise ManagedContextError('Managed database schema is not initialized')
            if validate:
                self.assert_live(conn)
            # Legacy identity lookups use this function; registration has no
            # database side effects and does not enter db.connect recursively.
            from jobagent.db import job_key
            conn.create_function('jobagent_job_key', 1, job_key, deterministic=True)
            return conn
        except BaseException:
            conn.close()
            raise

    def assert_live(self, conn: sqlite3.Connection | None = None) -> None:
        """Require the current physical owner's active, unexpired attempt.

        Args:
            conn: Optional already-open canonical connection.

        Raises:
            ManagedContextError: Ownership changed, expired or stopped.
        """
        if conn is None:
            owned = self.connect(validate=False)
            try:
                self.assert_live(owned)
            finally:
                owned.close()
            return
        row = conn.execute('''SELECT a.token,a.state,a.stopped_at,a.lease_until,
                a.group_id,a.group_generation,t.current_attempt_id,t.token AS current_token,
                t.execution_id,t.id AS task_id,t.kind,t.job_id,t.company_id,t.state AS task_state,
                g.generation,g.state AS group_state,j.company_cancel_requested,c.status AS company_status,
                r.requested_state AS execution_request
            FROM execution_attempts a JOIN execution_tasks t ON t.id=a.task_id
            JOIN execution_groups g ON g.id=a.group_id LEFT JOIN jobs j ON j.id=t.job_id
            LEFT JOIN companies c ON c.id=COALESCE(t.company_id,j.company_id)
            JOIN execution_runs r ON r.id=t.execution_id
            WHERE a.id=?''', (self.attempt_id,)).fetchone()
        if (row is None or row['token'] != self.token or row['current_token'] != self.token
                or row['current_attempt_id'] != self.attempt_id or row['task_id'] != self.task_id
                or row['execution_id'] != self.execution_id or row['kind'] != self.kind
                or row['job_id'] != self.job_id or row['company_id'] != self.company_id
                or row['group_id'] != self.group_id or row['generation'] != self.generation
                or row['group_generation'] != self.generation or row['group_state'] != 'running'
                or row['company_cancel_requested'] or row['company_status'] == 'removed'
                or row['execution_request'] == 'cancelled'
                or row['state'] != 'running' or row['task_state'] != 'running' or row['stopped_at'] is not None
                or row['lease_until'] < time.time()):
            raise ManagedContextError('Managed attempt ownership is no longer active')

    def assert_job(self, conn: sqlite3.Connection, identifier: int) -> None:
        """Reject cross-opening writes before a legacy helper changes data.

        Args:
            conn: Canonical connection used for the upcoming operation.
            identifier: Resolved canonical opening ID.

        Raises:
            ManagedIdentityConflict: The row is outside this attempt's scope.
        """
        self.assert_live(conn)
        if self.job_id is None or identifier != self.job_id:
            raise ManagedIdentityConflict('Managed stage resolved a different canonical opening')

    def assert_company(self, conn: sqlite3.Connection, identifier: int) -> None:
        """Constrain company-scoped discovery to its assigned identity.

        Args:
            conn: Canonical database connection.
            identifier: Canonical company being written.

        Raises:
            ManagedIdentityConflict: A discovery stage targets another company.
        """
        self.assert_live(conn)
        expected = self.company_id
        if self.job_id is not None:
            row = conn.execute('SELECT company_id FROM jobs WHERE id=?', (self.job_id,)).fetchone()
            expected = row['company_id'] if row else None
        if expected is not None and identifier != expected:
            raise ManagedIdentityConflict('Managed stage resolved a different employer')

    def require_company_reservation(self, conn: sqlite3.Connection | None = None) -> dict:
        """Require the frozen pacing reservation before work beyond identity resolution.

        Args:
            conn: Optional canonical connection, with caller transactions untouched.

        Returns:
            The verified, matching employer reservation.

        Raises:
            PacingDeferred: The employer, quota or older admission policy is unconfirmed.
            ManagedIdentityConflict: The canonical employer differs from its reservation.
            ManagedContextError: The attempt is no longer its live physical owner.
        """
        from jobagent.execution import store
        owned = conn is None
        connection = self.connect() if owned else conn
        try:
            self.assert_live(connection)
            try:
                return store.require_company_reservation(connection, self.attempt_id, self.token)
            except store.PacingIdentityConflict as exc:
                raise ManagedIdentityConflict(str(exc)) from exc
        finally:
            if owned:
                connection.close()

    @contextmanager
    def resource(self, name: str, *, timeout: float = 600, retain_until_stopped: bool = False,
                 cancel_check=None):
        """Own a global request/browser/compiler permit or a scoped named lock.

        Args:
            name: Store resource name, including named account/cache locks.
            timeout: Maximum resource-queue wait, separate from provider latency.
            retain_until_stopped: Let the coordinator release profile ownership
                after physical cleanup instead of releasing it in this callback.
            cancel_check: Optional callback raising when the requesting operation
                is cancelled. Checked during admission and before dispatch.

        Yields:
            The durable permit identifier.

        Raises:
            ManagedContextError: Ownership expires or capacity wait times out.
        """
        from jobagent.execution import store
        deadline = time.monotonic() + timeout
        permit = None
        conn = self.connect()
        try:
            ticket = store.begin_resource_wait(conn, self.attempt_id, self.token, name)
        finally:
            conn.close()
        entered = False
        try:
            while permit is None:
                if cancel_check is not None:
                    cancel_check()
                conn = self.connect()
                try:
                    try:
                        permit = store.acquire_resource(conn, self.attempt_id, self.token, name)
                    except store.CapacityUnavailable:
                        pass
                    if permit is not None:
                        store.complete_resource_wait(conn, ticket, self.attempt_id, self.token, permit_id=permit['id'])
                finally:
                    conn.close()
                if permit is not None:
                    break
                if time.monotonic() >= deadline:
                    raise ManagedContextError('Timed out waiting for a managed resource')
                time.sleep(.1)
            if cancel_check is not None:
                cancel_check()
            entered = True
            yield permit['id']
        finally:
            if permit is None:
                conn = self.connect(validate=False)
                try:
                    store.complete_resource_wait(conn, ticket, self.attempt_id, self.token)
                finally:
                    conn.close()
            elif not retain_until_stopped or not entered:
                conn = self.connect(validate=False)
                try:
                    # Failed/uncertain owners cannot release through an expired
                    # context; the coordinator must reconcile their scope.
                    self.assert_live(conn)
                    store.release_resource(conn, permit['id'], self.attempt_id, self.token)
                finally:
                    conn.close()

    def stage_application_record(self, payload: dict) -> None:
        """Retain a result privately instead of publishing an early filled state.

        Args:
            payload: Legacy application-record arguments without credentials.
        """
        self.assert_live()
        self.private_outputs.mkdir(parents=True, exist_ok=True)
        path = self.private_outputs / 'execution-application-record.json'
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False))
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)


def _load(path):
    p = Path(path)
    if p.is_symlink() or not p.is_file():
        raise ManagedContextError('Managed scope file is missing or indirect')
    stat = p.stat()
    if stat.st_uid != os.getuid() or stat.st_mode & 0o077:
        raise ManagedContextError('Managed scope file permissions are not private')
    raw = p.read_bytes()
    try:
        data = json.loads(raw)
        if type(data['version']) is not int or data['version'] != 1:
            raise ValueError('version')
        for key in ('execution_id', 'task_id', 'attempt_id', 'group_id'):
            UUID(data[key])
        for key in ('token', 'generation'):
            if type(data[key]) is not int or data[key] < 1:
                raise ValueError(key)
        if data['kind'] not in {'discovery', 'prepare', 'documents', 'apply', 'full'}:
            raise ValueError('kind')
        paths = {key: Path(data[key]).resolve() for key in
                 ('state_root', 'runtime_root', 'snapshot_root', 'canonical_outputs')}
        state = paths['state_root']
        if state == Path('/') or not p.resolve().is_relative_to(state):
            raise ValueError('scope location')
        if any(not paths[key].is_relative_to(state) for key in ('runtime_root', 'snapshot_root')):
            raise ValueError('private paths')
        if paths['runtime_root'] == state or paths['snapshot_root'] == state:
            raise ValueError('private root')
        runtime, snapshot = paths['runtime_root'], paths['snapshot_root']
        if (runtime.is_relative_to(snapshot) or snapshot.is_relative_to(runtime)
                or not p.resolve().is_relative_to(runtime)
                or paths['canonical_outputs'] in {Path('/'), state, runtime, snapshot}
                or paths['canonical_outputs'].is_relative_to(runtime)
                or paths['canonical_outputs'].is_relative_to(snapshot)):
            raise ValueError('overlapping private roots')
        for key in ('job_id', 'company_id'):
            if data.get(key) is not None and (type(data[key]) is not int or data[key] < 1):
                raise ValueError(key)
        if ((data['kind'] == 'discovery') != (data.get('company_id') is not None)
                or (data['kind'] == 'discovery') == (data.get('job_id') is not None)):
            raise ValueError('identity scope')
        return hashlib.sha256(raw).hexdigest(), Scope(
            **{key: data[key] for key in ('execution_id', 'task_id', 'attempt_id', 'token',
                                         'group_id', 'generation', 'kind')},
            **paths, job_id=data.get('job_id'), company_id=data.get('company_id'))
    except (KeyError, TypeError, ValueError):
        raise ManagedContextError('Managed scope content is invalid') from None


def current() -> Scope | None:
    """Read this worker's immutable context, or None for untouched legacy callers.

    Returns:
        Managed scope when the supervisor supplied one.

    Raises:
        ManagedContextError: A managed worker loses or changes its context.
    """
    path, pid = os.environ.get(ENVIRONMENT), os.getpid()
    with _LOCK:
        previous = _SEEN.get(pid)
        if not path:
            if previous is not None:
                raise ManagedContextError('A managed process lost its ownership context')
            return None
        digest, scope = _load(path)
        if previous is not None and (path, digest) != previous[:2]:
            raise ManagedContextError('A managed process changed its ownership context')
        _SEEN[pid] = (path, digest, scope)
        return scope


def database_override(path: Path | None) -> sqlite3.Connection | None:
    """Route managed legacy job connections to the existing shared database.

    Args:
        path: Requested legacy database path, or its default.

    Returns:
        Managed canonical connection, or None when no managed context exists.

    Raises:
        ManagedContextError: A worker requests an unexpected job database.
    """
    scope = current()
    if scope is None:
        return None
    if path is not None:
        requested = Path(path).resolve()
        allowed = {scope.database, scope.private_state / 'jobs.sqlite'}
        if requested not in allowed:
            raise ManagedContextError('Managed stages cannot create another work database')
    return scope.connect()


def request_metadata() -> dict:
    """Bind a human request to its precise attempt and private browser display."""
    scope = current()
    if scope is None:
        return {}
    scope.assert_live()
    return {'managed': True, 'execution_id': scope.execution_id, 'task_id': scope.task_id,
            'attempt_id': scope.attempt_id, 'attempt_token': scope.token,
            'group_id': scope.group_id, 'browser_url': os.environ.get('JOBAGENT_BROWSER_URL', '')}


def pending_owner_active(state_root: Path, metadata: dict) -> bool:
    """Check a managed HITL owner from a dashboard without worker migrations."""
    if metadata.get('managed') is not True:
        return True
    if type(metadata.get('attempt_token')) is not int:
        return False
    try:
        path = (Path(state_root) / 'jobs.sqlite').resolve()
        with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=5) as conn:
            row = conn.execute('''SELECT 1 FROM execution_attempts a JOIN execution_tasks t ON t.id=a.task_id
                JOIN execution_groups g ON g.id=a.group_id JOIN execution_runs r ON r.id=t.execution_id
                WHERE a.id=? AND a.task_id=? AND t.execution_id=? AND t.current_attempt_id=a.id
                AND a.token=? AND t.token=a.token AND a.state='running' AND t.state='running'
                AND g.state='running' AND r.requested_state!='cancelled'
                AND a.stopped_at IS NULL AND a.lease_until>=?''',
                (metadata.get('attempt_id'), metadata.get('task_id'), metadata.get('execution_id'),
                 metadata['attempt_token'], time.time())).fetchone()
            return row is not None
    except sqlite3.Error:
        return False
