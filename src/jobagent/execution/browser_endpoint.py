"""Verify a live managed worker's local browser endpoint for human assistance."""

import os
from pathlib import Path
import sqlite3
import stat
from urllib.parse import parse_qsl, urlsplit, urlencode, urlunsplit
from uuid import UUID

from jobagent.execution.context import pending_owner_active
from jobagent.execution.group import read_private


def _uuid(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError('Invalid managed browser identity')
    return value


def _url(value):
    if not isinstance(value, str) or not value.startswith('http://127.0.0.1:'):
        raise ValueError('Managed browser endpoint is not local HTTP')
    parsed = urlsplit(value)
    if (parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or parsed.username is not None
            or parsed.password is not None or parsed.path != '/vnc.html' or parsed.fragment
            or parsed.port is None or not 1024 <= parsed.port <= 65535
            or parsed.netloc != '127.0.0.1:' + str(parsed.port)):
        raise ValueError('Invalid managed browser endpoint')
    pairs = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
    if len(pairs) != 2 or dict(pairs) != {'autoconnect': '1', 'resize': 'scale'}:
        raise ValueError('Unexpected managed browser options')
    return urlunsplit(('http', '127.0.0.1:' + str(parsed.port), '/vnc.html',
                       urlencode({'autoconnect': '1', 'resize': 'scale'}), ''))


def verified_browser_url(state_root, metadata):
    """Return only an endpoint bound to the current live attempt and group.

    Request metadata never authorizes a URL or a filesystem path. The private
    descriptor is selected from canonical UUIDs, checked against the shared
    database without migrations, then reduced to the fixed local noVNC route.
    Missing, stale or unsafe state yields no link; dashboard reads remain safe.
    """
    if not isinstance(metadata, dict) or metadata.get('managed') is not True:
        return ''
    try:
        execution, task, attempt, group = (_uuid(metadata.get(name)) for name in
            ('execution_id', 'task_id', 'attempt_id', 'group_id'))
        token = metadata.get('attempt_token')
        if type(token) is not int or token < 1:
            return ''
        state = Path(state_root).absolute()
        if state == Path('/') or not pending_owner_active(state, metadata):
            return ''
        with sqlite3.connect((state / 'jobs.sqlite').as_uri() + '?mode=ro', uri=True, timeout=5) as conn:
            row = conn.execute("""SELECT a.group_generation FROM execution_attempts a
                JOIN execution_tasks t ON t.id=a.task_id
                JOIN execution_groups g ON g.id=a.group_id
                JOIN execution_runs r ON r.id=t.execution_id
                WHERE a.id=? AND a.task_id=? AND t.execution_id=? AND t.current_attempt_id=a.id
                  AND a.token=? AND t.token=a.token AND a.group_id=? AND t.group_id=g.id
                  AND g.execution_id=t.execution_id AND g.generation=a.group_generation
                  AND g.state='running' AND g.stopped_at IS NULL
                  AND r.requested_state!='cancelled'
                  AND r.observed_state NOT IN ('completed','failed','cancelled','drained')""",
                (attempt, task, execution, token, group)).fetchone()
        if row is None:
            return ''
        root = state / 'executions' / execution / 'attempts' / attempt
        path = root / 'display' / 'endpoint.json'
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
            return ''
        endpoint = read_private(path, root)
        after = path.lstat()
        if (stat.S_IMODE(after.st_mode) != 0o600 or after.st_uid != os.getuid() or
                (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size) != (
                after.st_dev, after.st_ino, after.st_mtime_ns, after.st_size)):
            return ''
        if (set(endpoint) != {'version', 'attempt_id', 'token', 'group_id', 'generation', 'url'}
                or endpoint['attempt_id'] != attempt or type(endpoint['token']) is not int or endpoint['token'] != token
                or endpoint['group_id'] != group or type(endpoint['generation']) is not int or endpoint['generation'] != row[0]):
            return ''
        # Recheck liveness after reading the descriptor so an already stopped
        # worker cannot leave a stale browser link visible after shutdown.
        if not pending_owner_active(state, metadata):
            return ''
        return _url(endpoint['url'])
    except (OSError, ValueError, TypeError, sqlite3.Error):
        return ''
