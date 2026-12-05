"""Receipt-bound candidate learning with validation isolation and conflict checks."""

from datetime import date
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
from uuid import UUID, uuid4

import yaml

from jobagent.execution import artifacts as A, store
from jobagent.execution.group import read_private


EVENT_FILE = 'outputs/execution-learned-events.jsonl'
MAX_EVENTS = 512
MAX_BYTES = 1024 * 1024
_SECRET = re.compile(
    r'(?i)\b(?:password|passcode|otp|security[ -]code|verification[ -]code|authentication[ -]code|'
    r'one[- ]time (?:code|password)|api[_ -]?key|access[_ -]?token|refresh[_ -]?token)\b|'
    r'\b(?:[4-9]|four|five|six|seven|eight|nine)[ -]digit(?:[ -]\w+){0,2}[ -]code\b|'
    r'\bcode\b.{0,60}\b(?:sent|emailed|texted|e[- ]?mail|sms)\b')
_SECRET_VALUE = re.compile(r'(?i)\b(?:obl_[a-f0-9]{24,}|sk-[A-Za-z0-9_-]{20,}|Bearer\s+\S+)')


def authentication_material(arguments):
    """Detect auth labels or recognized credential values, including options.

    Numeric answers alone are not secrets: salaries, GPA and experience remain
    ordinary candidate facts. The question must identify an authentication code,
    or an argument must carry a recognizable credential prefix.
    """
    if _SECRET.search(arguments.get('question', '')):
        return True
    strings = [value for value in arguments.values() if isinstance(value, str)]
    strings.extend(option for option in arguments.get('options', []) if isinstance(option, str))
    return any(_SECRET_VALUE.search(value) for value in strings)



class LearningError(A.ArtifactError):
    """Candidate learning could not be proved safe to retain or promote."""


def _arguments(value):
    names = {'question', 'options', 'answer', 'company', 'portal', 'rule', 'policy_context'}
    if not isinstance(value, dict) or set(value) != names:
        raise LearningError('Learning arguments do not match the candidate-answer contract')
    if any(not isinstance(value[key], str) or len(value[key]) > 16384 for key in names - {'options'}):
        raise LearningError('Learning text is not bounded')
    if (not value['question'].strip() or not isinstance(value['options'], list) or len(value['options']) > 1000
            or any(not isinstance(option, str) or len(option) > 4096 for option in value['options'])):
        raise LearningError('Learning question/options are malformed')
    if authentication_material(value):
        raise LearningError('Authentication secrets cannot enter learned-answer events')
    return value


def _event(value, scope):
    if (not isinstance(value, dict) or set(value) != {'version', 'event_id', 'identity', 'learned_on', 'arguments'}
            or type(value['version']) is not int or value['version'] != 1 or value['identity'] != A._identity(scope)):
        raise LearningError('Learning event identity does not match its accepted attempt')
    try:
        if str(UUID(value['event_id'])) != value['event_id'] or date.fromisoformat(value['learned_on']).isoformat() != value['learned_on']:
            raise ValueError
    except (TypeError, ValueError):
        raise LearningError('Learning event identifier/date is invalid') from None
    _arguments(value['arguments'])
    from jobagent.tools import learned
    _, entry = learned.apply_event([], value['arguments'], learned_on=value['learned_on'])
    if entry.get('stored') is False:
        raise LearningError('Application-only attestations cannot be promoted')
    return value


def record_event(scope, arguments, *, learned_on=None):
    """Append an exact delta only after the original private learned write succeeds.

    No provider output, default answer or complete personal-data file is copied.
    The caller is the existing candidate-answer add path; authentication fields
    are rejected. The resulting output is covered by the phase artifact receipt.
    """
    scope.assert_live()
    event = _event({'version': 1, 'event_id': str(uuid4()), 'identity': A._identity(scope),
                    'learned_on': learned_on or date.today().isoformat(), 'arguments': arguments}, scope)
    root = A._root(scope.private_outputs)
    raw = A._json(event) + b'\n'
    fd = os.open(root / Path(EVENT_FILE).name, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'ab') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        if os.fstat(stream.fileno()).st_size + len(raw) > MAX_BYTES:
            raise LearningError('Learning events exceed their byte budget')
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return event['event_id']


def _events(conn, scope, published):
    attempt, task = A._ownership(conn, scope, publish=True)
    if attempt['state'] != 'succeeded' or task['state'] != 'succeeded':
        raise LearningError('Learning requires coordinator-accepted stopped success')
    root = A._root(published['root'])
    state = A._root(scope.state_root)
    if root == state or not root.is_relative_to(state) or root.is_relative_to(A._root(scope.runtime_root)):
        raise LearningError('Learning publication root is not a separate immutable version')
    path = root / 'manifest.json'
    if (Path(published['path']) != path or task['accepted_manifest_ref'] != str(path)
            or task['accepted_manifest_sha256'] != published['sha256']):
        raise LearningError('Learning version is not the coordinator-accepted manifest')
    manifest, raw = A._read_json(path, root)
    A._manifest_data(manifest)
    if (hashlib.sha256(raw).hexdigest() != published['sha256'] or manifest['identity'] != A._identity(scope)
            or manifest['input_fingerprint'] != task['input_fingerprint']):
        raise LearningError('Learning manifest fingerprint or identity changed')
    present = False
    for entry in manifest['files']:
        if A._file(root, entry['path']) != entry:
            raise LearningError('Accepted learning artifacts changed')
        present |= entry['path'] == EVENT_FILE
    if not present:
        return []
    with A._open(root, EVENT_FILE) as (stream, info):
        if info.st_size > MAX_BYTES:
            raise LearningError('Learning events exceed their byte budget')
        lines = stream.read(MAX_BYTES + 1).splitlines()
    if len(lines) > MAX_EVENTS:
        raise LearningError('Too many learned-answer events')
    try:
        return [_event(json.loads(line), scope) for line in lines]
    except (ValueError, UnicodeError, RecursionError):
        raise LearningError('Learning output contains an invalid event') from None


def _baseline(scope, record):
    root = A._root(scope.snapshot_root)
    manifest, _ = A._read_json(root / 'snapshot.json', root)
    if (manifest.get('type') != 'execution-inputs' or manifest.get('fingerprint') != A._sha(A._json(manifest.get('files')))
            or manifest['fingerprint'] != record.get('snapshot_fingerprint')):
        raise LearningError('Frozen learning baseline does not match execution inputs')
    selected = [entry for entry in manifest['files'] if entry['path'] == 'data/learned.yaml']
    if not selected:
        return []
    if len(selected) != 1 or A._file(root, selected[0]['path']) != selected[0]:
        raise LearningError('Frozen learned answers changed')
    with A._open(root, selected[0]['path']) as (stream, _):
        entries = yaml.safe_load(stream.read()) or []
    if not isinstance(entries, list) or any(not isinstance(entry, dict) or not entry.get('question') for entry in entries):
        raise LearningError('Frozen learned answers are malformed')
    return entries


def _key(entry):
    return entry['question'], entry.get('company')


def publish_learning(conn, scope, published, settings):
    """Merge accepted production deltas without overwriting post-snapshot edits.

    Validation runs are audited and skipped. Each receipt and exact event has a
    durable marker; a crash after the YAML update is recognized by exact entry
    equality on replay. Canonical locking covers read/merge/write/marker commit.
    """
    if conn.in_transaction:
        raise LearningError('Learning publication requires its own database transaction')
    events = _events(conn, scope, published)
    record = read_private(scope.state_root / 'executions' / scope.execution_id / 'execution.json')
    if type(record.get('validation')) is not bool:
        raise LearningError('Execution does not explicitly classify validation answers')
    root_value = record.get('canonical_data_root')
    if not isinstance(root_value, str) or not Path(root_value).is_absolute():
        raise LearningError('Execution has no frozen canonical data root')
    data = A._root(root_value)
    if data != A._root(settings.data_dir):
        raise LearningError('Canonical learned-answer destination changed')
    marker = 'execution_learning_receipt:' + published['sha256']
    old = conn.execute('SELECT value FROM kv WHERE key=?', (marker,)).fetchone()
    if old is not None:
        return json.loads(old[0])
    summary = {'promoted': 0, 'already_present': 0, 'conflicts': 0, 'skipped_validation': len(events) if record['validation'] else 0}
    if record['validation'] or not events:
        with conn:
            conn.execute('INSERT OR IGNORE INTO kv(key,value) VALUES(?,?)', (marker, json.dumps(summary, sort_keys=True)))
        return summary
    baseline = _baseline(scope, record)
    from jobagent.tools import learned
    for destination in (learned.path(data), learned.path(data).with_suffix('.lock')):
        if destination.is_symlink():
            raise LearningError('Canonical learned-answer paths must not be indirect')
    with learned._locked(data):
        # Recheck after the cross-process canonical lock is acquired.
        old = conn.execute('SELECT value FROM kv WHERE key=?', (marker,)).fetchone()
        if old is not None:
            return json.loads(old[0])
        canonical = learned.path(data)
        payload = yaml.safe_load(canonical.read_text()) if canonical.exists() else []
        if payload is not None and (not isinstance(payload, list) or any(not isinstance(entry, dict) or not entry.get('question') for entry in payload)):
            raise LearningError('Canonical learned answers are malformed; preserve them for review')
        entries = learned.load(data)
        expected = {_key(entry): entry for entry in baseline}
        last = {}
        for event in events:
            _, item = learned.apply_event([], event['arguments'], learned_on=event['learned_on'])
            last[_key(item)] = item
        current = {_key(entry): entry for entry in entries}
        recovered = {key for key, item in last.items() if current.get(key) == item}
        audits = []
        changed = False
        for event in events:
            fingerprint = A._sha(A._json(event))
            event_marker = 'execution_learning_event:' + fingerprint
            _, item = learned.apply_event([], event['arguments'], learned_on=event['learned_on'])
            key = _key(item)
            prior = conn.execute('SELECT value FROM kv WHERE key=?', (event_marker,)).fetchone()
            if prior is not None:
                status = json.loads(prior[0])['status']
                if status in {'promoted', 'already_present'}:
                    expected[key] = item
                continue
            if key in recovered or current.get(key) == item:
                status = 'already_present'
            elif current.get(key) != expected.get(key):
                status = 'conflicts'
            else:
                entries, item = learned.apply_event(entries, event['arguments'], learned_on=event['learned_on'])
                current[key] = item
                changed = True
                status = 'promoted'
            if status != 'conflicts':
                expected[key] = item
            summary[status] += 1
            audits.append((event_marker, json.dumps({'status': status, 'receipt': published['sha256']}, sort_keys=True)))
        if changed:
            learned._write(entries, data_root=data, state_root=scope.state_root)
        with conn:
            for key, value in audits:
                conn.execute('INSERT OR IGNORE INTO kv(key,value) VALUES(?,?)', (key, value))
            conn.execute('INSERT INTO kv(key,value) VALUES(?,?)', (marker, json.dumps(summary, sort_keys=True)))
    return summary
