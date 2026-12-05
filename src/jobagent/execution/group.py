"""Bounded group controller and per-attempt Linux descendant reaper.

The host supervisor launches this constant module inside an enclosing memory
scope. Each phase has its own subreaper; success is acknowledged only after the
phase and every adopted child have exited. A missing acknowledgment requires
stopping the complete enclosing group before resources can be released.
"""

import argparse
import ctypes
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import time
from uuid import UUID

from jobagent.execution import PROTOCOL


def read_private(path: Path, root: Path | None = None) -> dict:
    """Read one bounded private descriptor through non-symlink components.

    Args:
        path: Supervisor-owned descriptor file, readable with mode 0400 or 0600.
        root: Optional lexical containment boundary; symlink traversal is never allowed.

    Returns:
        Strict version-one JSON object.

    Raises:
        ValueError: Ownership, path, size, concurrent bytes or JSON is invalid.
    """
    path = Path(os.path.abspath(path))
    if root is not None and not path.is_relative_to(Path(os.path.abspath(root))):
        raise ValueError('Managed descriptor is outside its owned directory')
    descriptor = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=descriptor)
        with os.fdopen(fd, 'rb') as stream:
            before = os.fstat(stream.fileno())
            if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid()
                    or before.st_mode & 0o077 or before.st_size > 65536):
                raise ValueError('Managed descriptor is not a bounded private regular file')
            raw = stream.read(65537)
            after = os.fstat(stream.fileno())
            if len(raw) > 65536 or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError('Managed descriptor changed while reading')
    except OSError:
        raise ValueError('Managed descriptor path is missing or indirect') from None
    finally:
        os.close(descriptor)
    def unique(pairs):
        """Reject duplicate JSON keys before interpreting a trusted descriptor."""
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate managed descriptor field')
            result[key] = value
        return result
    try:
        body = json.loads(raw, object_pairs_hook=unique,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Invalid JSON number')))
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError('Managed descriptor is not strict bounded JSON') from None
    if not isinstance(body, dict) or type(body.get('version')) is not int or body['version'] != 1:
        raise ValueError('Unsupported managed descriptor version')
    return body


def write_private(path: Path, body: dict) -> None:
    """Atomically expose a complete private descriptor or acknowledgment."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(path.name + '.' + str(os.getpid()) + '.tmp')
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'w') as handle:
        json.dump(body, handle, allow_nan=False)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def process_table() -> dict:
    """Read PID, parent and incarnation data without process command arguments."""
    table = {}
    for path in Path('/proc').glob('[0-9]*/stat'):
        try:
            fields = path.read_text().rsplit(')', 1)[1].split()
            table[int(path.parent.name)] = (int(fields[1]), int(fields[19]))
        except (OSError, ValueError, IndexError):
            continue
    return table


def descendants(table: dict, parent: int) -> dict:
    """Return only descendants of this still-live subreaper incarnation."""
    selected, frontier = {}, {parent}
    while frontier:
        children = {pid for pid, (ppid, _) in table.items() if ppid in frontier and pid not in selected}
        selected.update({pid: table[pid][1] for pid in children})
        frontier = children
    return selected


def _signal_owned(pid, incarnation, sig):
    """Signal a pinned incarnation only while it is still this reaper's child."""
    if not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'):
        return False
    try:
        descriptor = os.pidfd_open(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    try:
        if descendants(process_table(), os.getpid()).get(pid) != incarnation:
            return True
        try:
            signal.pidfd_send_signal(descriptor, sig)
        except ProcessLookupError:
            pass
        return True
    except OSError:
        return False
    finally:
        os.close(descriptor)


def reap_children(timeout: float = 8) -> bool:
    """Terminate descendants and return true only after waitpid reports ECHILD."""
    started = time.monotonic()
    while True:
        while True:
            try:
                pid, _ = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                return True
            if pid == 0:
                break
        table = process_table()
        owned = descendants(table, os.getpid())
        sig = signal.SIGTERM if time.monotonic() - started < 1 else signal.SIGKILL
        for pid, incarnation in owned.items():
            if not _signal_owned(pid, incarnation, sig):
                return False
        if time.monotonic() - started >= timeout:
            return False
        time.sleep(.05)


def attempt(descriptor: Path) -> int:
    """Run one phase and prove all of its adopted children stopped before ack."""
    body = read_private(descriptor)
    scope_path = Path(body['scope_file'])
    scope = read_private(scope_path)
    root = Path(scope['runtime_root']).resolve()
    state = Path(scope['state_root']).resolve()
    if (root == state or not root.is_relative_to(state) or not descriptor.resolve().is_relative_to(root)
            or read_private(scope_path, root) != scope):
        raise ValueError('Attempt command is outside its private runtime')
    identifier = str(UUID(scope['attempt_id']))
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
        raise RuntimeError('Cannot establish attempt descendant ownership')
    env = {**os.environ, 'JOBAGENT_MANAGED_SCOPE': str(scope_path),
           'STATE_DIR': str(root / 'state'), 'DATA_DIR': str(root / 'data'),
           'OUTPUTS_DIR': str(root / 'outputs'), 'CONFIG_DIR': str(root / 'config')}
    child = subprocess.Popen([sys.executable, '-I', '-m', 'jobagent.execution.worker', '--descriptor', str(descriptor)],
                             cwd=root, env=env)
    code = child.wait()
    if not reap_children():
        # No stopped receipt; the supervisor must kill/reconcile the whole group.
        return 125
    from jobagent.execution.temp_space import cleanup
    try:
        temporary_cleaned = cleanup(root, identifier, scope['token'])
    except (OSError, ValueError, RuntimeError):
        temporary_cleaned = False
    write_private(root / 'stopped.json', {'version': 1, 'attempt_id': identifier,
        'token': scope['token'], 'group_id': scope['group_id'], 'generation': scope['generation'],
        'exit_code': code, 'children_reaped': True, 'temporary_cleaned': temporary_cleaned, 'finished_at': time.time()})
    return code


def serve(manifest: Path) -> None:
    """Watch trusted command files and keep each child's full stop receipt."""
    body = read_private(manifest)
    group_id = str(UUID(body['group_id']))
    root = Path(body['group_root']).resolve()
    state = Path(body['state_root']).resolve()
    if not root.is_relative_to(state) or not manifest.resolve().is_relative_to(root):
        raise ValueError('Group manifest is outside its managed state')
    commands, completed = root / 'commands', root / 'completed'
    commands.mkdir(exist_ok=True); completed.mkdir(exist_ok=True)
    children, seen = {}, set()
    write_private(root / 'ready.json', {'version': 1, 'group_id': group_id, 'generation': body['generation']})
    try:
        while True:
            for path in sorted(commands.glob('*.json')):
                identifier = str(UUID(path.stem))
                if identifier in seen:
                    continue
                command = read_private(path, root)
                descriptor = Path(command['descriptor'])
                task = read_private(descriptor, state)
                scope = read_private(Path(task['scope_file']), state)
                if (scope['attempt_id'] != identifier or scope['group_id'] != group_id
                        or scope['generation'] != body['generation']):
                    raise ValueError('Command targets another group incarnation')
                seen.add(identifier)
                log = (Path(scope['runtime_root']) / 'worker.log').open('ab')
                process = subprocess.Popen([sys.executable, '-I', '-m', 'jobagent.execution.group', '--attempt', str(descriptor)],
                    cwd=root, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                log.close()
                children[identifier] = (process, scope)
            for identifier, (process, scope) in list(children.items()):
                code = process.poll()
                if code is None:
                    continue
                proof = Path(scope['runtime_root']) / 'stopped.json'
                acknowledgment = read_private(proof) if proof.exists() else None
                write_private(completed / (identifier + '.json'), {'version': 1,
                    'attempt_id': identifier, 'token': scope['token'], 'exit_code': code,
                    'group_id': group_id, 'generation': body['generation'],
                    'stopped': bool(acknowledgment and acknowledgment.get('children_reaped') is True
                                    and acknowledgment.get('attempt_id') == identifier
                                    and acknowledgment.get('token') == scope['token']
                                    and acknowledgment.get('group_id') == group_id
                                    and acknowledgment.get('generation') == body['generation'])})
                del children[identifier]
            time.sleep(.1)
    finally:
        # Deliberately no success/stop acknowledgments here: only runtime cgroup
        # shutdown can reconcile children if the controller itself is interrupted.
        owned = descendants(process_table(), os.getpid())
        for process, _ in children.values():
            if process.poll() is None:
                if process.pid in owned:
                    _signal_owned(process.pid, owned[process.pid], signal.SIGTERM)


def main():
    """Start the constant group controller or one descendant-reaping attempt."""
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--manifest', type=Path)
    group.add_argument('--attempt', type=Path)
    args = parser.parse_args()
    if args.attempt:
        raise SystemExit(attempt(args.attempt))
    serve(args.manifest)


if __name__ == '__main__':
    main()
