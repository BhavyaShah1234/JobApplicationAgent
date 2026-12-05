"""Keep legacy writers separate from managed runtimes, including after a crash."""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import fcntl
from pathlib import Path
import sqlite3

from jobagent.execution.context import current

_HELD = ContextVar('execution_admission_held', default=None)


class ExecutionBusy(ValueError):
    """Another execution authority owns this state; add inputs or wait."""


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
