"""Keep legacy writers separate from managed runtimes, including after a crash."""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import fcntl
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

from jobagent.execution.context import current

_HELD = ContextVar('execution_admission_held', default=None)


class ExecutionBusy(ValueError):
    """Another execution authority owns this state; add inputs or wait."""


class HoldsUnreadable(ExecutionBusy):
    """The record of unresolved managed applications cannot be read, so nothing may assume there is none."""


_OWNERSHIP = ('execution_runs', 'execution_tasks', 'execution_attempts', 'execution_permits')


def account_host(url: str) -> str:
    """The host an application's account lock is named after (`account:<host>`), or ''."""
    return (urlsplit(url or '').hostname or '').casefold()


def _has_ownership(conn) -> bool:
    """False for a database that never had managed execution; an incomplete record is refused."""
    present = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}.intersection(_OWNERSHIP)
    if present and len(present) != len(_OWNERSHIP):
        raise HoldsUnreadable('The managed ownership record is incomplete; repair it before working any application')
    return bool(present)


def retained_holds(conn) -> tuple[dict, dict]:
    """What unresolved managed applications still hold. Read only: nothing is created, migrated or cleared.

    Args:
        conn: Canonical database connection.

    Returns:
        `({job id: attempt id}, {account host: attempt id})` for attempts awaiting reconciliation. Both are empty for a
        database that has never had managed execution.

    Raises:
        HoldsUnreadable: Only part of the ownership record exists, or it cannot be queried.
    """
    try:
        if not _has_ownership(conn):
            return {}, {}
        openings = {row[0]: row[1] for row in conn.execute("""SELECT t.job_id,a.id FROM execution_tasks t
            JOIN execution_attempts a ON a.id=t.current_attempt_id WHERE t.job_id IS NOT NULL AND a.reconciliation_required=1""")}
        hosts = {row[0].split(':', 1)[1]: row[1] for row in conn.execute("""SELECT p.resource,a.id FROM execution_permits p
            JOIN execution_attempts a ON a.id=p.attempt_id
            WHERE a.reconciliation_required=1 AND p.resource LIKE 'account:%'""")}
        # a finished application that has not reached the canonical record is protected the same way, from the rows alone
        from jobagent.execution import store
        for item in store.unpublished_applications(conn):
            openings.setdefault(item['job_id'], item['attempt_id'])
            for host in item['hosts']:
                hosts.setdefault(host, item['attempt_id'])
    except sqlite3.Error as exc:
        raise HoldsUnreadable(f'The managed ownership record cannot be read ({type(exc).__name__})') from exc
    return openings, hosts


@contextmanager
def _reading(state_root: Path):
    """The canonical database opened read only, or None when there is none; any trouble reading it is `HoldsUnreadable`."""
    path = Path(state_root) / 'jobs.sqlite'
    if not path.exists():
        yield None
        return
    try:
        conn = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
        try:
            yield conn
        finally:
            conn.close()
    except sqlite3.Error as exc:
        raise HoldsUnreadable(f'The managed ownership record cannot be read ({type(exc).__name__})') from exc


def resource_refusal(state_root: Path, resource: str) -> str:
    """Why work needing exactly this named lock must not start, or ''. Only a lock still held for an attempt awaiting
    reconciliation refuses; the lock's name (which may identify a mailbox) is not repeated in the answer."""
    with _reading(state_root) as conn:
        if conn is None or not _has_ownership(conn):
            return ''
        row = conn.execute("""SELECT a.id FROM execution_permits p JOIN execution_attempts a ON a.id=p.attempt_id
            WHERE p.resource=? AND p.state='held' AND a.reconciliation_required=1 LIMIT 1""", (resource,)).fetchone()
    return '' if row is None else _held_message('Sign-in with this account', row[0])


def _held_message(what: str, attempt: str) -> str:
    return (f'{what} is held by an unresolved managed application (attempt {attempt}). Check the portal, then record it with '
            f'`jobagent execution reconcile {attempt} --note "..." [--safe-to-retry]`.')


def _addresses(conn, urls) -> set[str]:
    """Posting addresses as given, in canonical form, and every recorded alias of them in either direction (the identity
    `db.job_for_urls` follows). Nothing is inferred: only recorded aliases connect two hosts."""
    from jobagent.tools.jobqueue import canonical_url
    seen = {value for url in urls if url for value in (url, canonical_url(url))}
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='url_aliases'").fetchone() is None:
        return seen
    frontier = set(seen)
    while frontier:
        marks = ','.join('?' * len(frontier))
        found = {row[0] for row in conn.execute(f'SELECT canonical FROM url_aliases WHERE alias IN ({marks})', tuple(frontier))}
        found |= {row[0] for row in conn.execute(f'SELECT alias FROM url_aliases WHERE canonical IN ({marks})', tuple(frontier))}
        frontier = found - seen
        seen |= found
    return seen


def _held_posting(conn, openings: dict, hosts: dict, addresses: set, req_id: str = '') -> str:
    """The refusal for a posting known by these addresses, or ''."""
    for host in sorted({account_host(value) for value in addresses} - {''}):
        if host in hosts:
            return _held_message(f'The account at {host}', hosts[host])
    from jobagent.tools.earlier_postings import url_key
    keys = {url_key(value) for value in addresses}
    for job_id, attempt in openings.items():
        row = conn.execute('SELECT url,job_id FROM jobs WHERE id=?', (job_id,)).fetchone()
        if row and (row[0] in addresses or url_key(row[0]) in keys or
                    (req_id and row[1] == req_id and account_host(row[0]) in {account_host(value) for value in addresses})):
            return _held_message('This opening', attempt)
    return ''


def account_refusal(state_root: Path, url: str, routed: str, route) -> str:
    """Why automated sign-in, registration or password reset for this posting must not start, or ''.

    Args:
        state_root: Canonical state directory.
        url: The posting or portal address the work was asked for.
        routed: The account endpoint that address is signed in at, by the caller's own routing.
        route: That routing applied to an address, so a held host is compared at its account endpoint.
    """
    with _reading(state_root) as conn:
        if conn is None:
            return ''
        openings, hosts = retained_holds(conn)
        if not openings and not hosts:
            return ''
        for host, attempt in hosts.items():
            if routed and route('https://' + host) == routed:
                return _held_message(f'The account at {routed}', attempt)
        return _held_posting(conn, openings, hosts, _addresses(conn, [url]))


def entry_refusal(state_root: Path, jd: dict) -> str:
    """Why a direct apply or submit of this posting must not start, or ''.

    Args:
        state_root: Canonical state directory.
        jd: The job folder's posting record (empty when unreadable).

    Raises:
        HoldsUnreadable: The holds cannot be established.
    """
    with _reading(state_root) as conn:
        if conn is None:
            return ''
        openings, hosts = retained_holds(conn)
        if not openings and not hosts:
            return ''
        address = jd.get('source_url') or jd.get('apply_url') or ''           # the address progress.py names the lock after
        if not address:
            attempt = next(iter({**openings, **hosts}.values()))
            return _held_message('A folder that names no posting address cannot be told apart from what', attempt)
        return _held_posting(conn, openings, hosts, _addresses(conn, [jd.get('source_url'), jd.get('apply_url')]), jd.get('req_id') or '')


def guarded(function):
    """Protect a legacy writer entry point, including direct Python invocation."""
    @wraps(function)
    def wrapped(*args, **kwargs):
        """Invoke the original entry point while its state admission remains held."""
        from jobagent.config import get_settings
        with lease(get_settings().state_dir):
            return function(*args, **kwargs)
    return wrapped


def unresolved(state_root: Path) -> bool:
    """Read retained physical ownership without initializing or migrating storage."""
    path = Path(state_root) / 'jobs.sqlite'
    if not path.exists():
        return False
    conn = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'execution_groups' not in tables:
            return False
        return conn.execute("SELECT 1 FROM execution_groups WHERE state!='stopped' LIMIT 1").fetchone() is not None
    finally:
        conn.close()


@contextmanager
def lease(state_root: Path, *, supervisor: bool = False):
    """Hold shared legacy admission or the supervisor's exclusive physical lease.

    Args:
        state_root: The one canonical state directory.
        supervisor: Request exclusive authority to dispatch bounded groups.

    Yields:
        None once admission succeeds. Nested legacy commands reuse their lease.

    Raises:
        ExecutionBusy: A competing authority or unresolved physical group exists.
    """
    scope = current()
    if scope is not None:
        if supervisor:
            raise ExecutionBusy('A worker cannot become its own supervisor')
        scope.assert_live()
        yield
        return
    root = Path(state_root).resolve()
    previous = _HELD.get()
    if previous:
        if previous != (root, supervisor):
            raise ExecutionBusy('Cannot change execution authority inside a command')
        yield
        return
    root.mkdir(parents=True, exist_ok=True)
    with (root / 'execution-admission.lock').open('a') as handle:
        try:
            fcntl.flock(handle, (fcntl.LOCK_EX if supervisor else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ExecutionBusy('Managed execution is active; add inputs or drain it before running another command') from None
        token = _HELD.set((root, supervisor))
        try:
            # A dead supervisor loses flock. Its durable reservations still
            # prohibit legacy writes until physical shutdown is reconciled.
            if not supervisor and unresolved(root):
                raise ExecutionBusy('Managed runtime ownership is unresolved; reconcile it before legacy work')
            yield
        finally:
            _HELD.reset(token)
            fcntl.flock(handle, fcntl.LOCK_UN)
