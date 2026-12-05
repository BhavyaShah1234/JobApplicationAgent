"""Recoverable final canonical pointers for coordinator-accepted phase versions.

An intent journal precedes filesystem changes. A canonical pointer is verified
before the database transaction records a filled draft and its commit marker.
Old directories are archived, never deleted. This module submits nothing.
"""

import ctypes
from datetime import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
from uuid import uuid4

from jobagent import db
from jobagent.execution import artifacts as A, store


class PublicationError(A.ArtifactError):
    """A canonical exposure could not be proved safe or requires reconciliation."""


def _fsync(directory):
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write_intent(path, body):
    temporary = path.with_name(path.name + '.' + uuid4().hex + '.tmp')
    A._write(temporary, body)
    os.replace(temporary, path)
    _fsync(path.parent)


def _directories(path):
    missing, parent = [], path
    while not parent.exists():
        missing.append(parent)
        parent = parent.parent
    A._root(parent)
    for child in reversed(missing):
        try:
            child.mkdir(mode=0o700)
        except FileExistsError:
            pass  # Another job can create the same employer/history parent.
        A._root(child)
        _fsync(child)
        _fsync(child.parent)


def _exchange(source, destination):
    library = ctypes.CDLL(None, use_errno=True)
    rename = getattr(library, 'renameat2', None)
    if rename is None:
        raise PublicationError('Atomic directory exchange is unavailable')
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(source), -100, os.fsencode(destination), 2):
        raise PublicationError('Atomic canonical directory exchange failed')
    _fsync(destination.parent)


def _at_pointer(target, version):
    try:
        return target.is_symlink() and target.resolve(strict=True) == version
    except OSError:
        return False


def _prior(target, state_root):
    if target.is_symlink():
        old = target.resolve(strict=True)
        if not old.is_relative_to(state_root) or not old.is_dir():
            raise PublicationError('Existing canonical pointer escapes managed versions')
        A._root(old)
        return {'kind': 'link', 'link': os.readlink(target)}
    if target.exists():
        info = target.lstat()
        if not stat.S_ISDIR(info.st_mode):
            raise PublicationError('Existing canonical artifact is not a job directory')
        return {'kind': 'directory', 'dev': info.st_dev, 'ino': info.st_ino}
    return {'kind': 'absent'}


def _same_prior(path, previous):
    if previous['kind'] == 'absent':
        return not path.exists() and not path.is_symlink()
    if previous['kind'] == 'link':
        return path.is_symlink() and os.readlink(path) == previous['link']
    if path.is_symlink() or not path.is_dir():
        return False
    info = path.lstat()
    return (info.st_dev, info.st_ino) == (previous['dev'], previous['ino'])


def _move_history(temporary, archive, previous):
    if archive.exists() or archive.is_symlink():
        if not _same_prior(archive, previous):
            raise PublicationError('Canonical history conflicts with the publication intent')
        return
    if not _same_prior(temporary, previous):
        raise PublicationError('Previous canonical directory could not be identified')
    A._rename_new(temporary, archive)
    _fsync(temporary.parent)


def _install(target, version, intent):
    previous = intent['previous']
    temporary, archive = Path(intent['temporary']), Path(intent['archive'])
    if _at_pointer(target, version):
        if previous['kind'] == 'directory':
            _move_history(temporary, archive, previous)
        return
    if not _same_prior(target, previous):
        raise PublicationError('Canonical artifacts changed since publication was authorized')
    if previous['kind'] == 'link' and not (archive.exists() or archive.is_symlink()):
        os.symlink(os.path.relpath((target.parent / previous['link']).resolve(strict=True), archive.parent), archive)
        _fsync(archive.parent)
    if not temporary.is_symlink():
        if temporary.exists():
            raise PublicationError('Publication staging path is not the expected symlink')
        os.symlink(os.path.relpath(version, target.parent), temporary)
        _fsync(temporary.parent)
    if temporary.resolve(strict=True) != version:
        raise PublicationError('Publication staging symlink targets another version')
    if previous['kind'] == 'directory':
        _exchange(temporary, target)
        _move_history(temporary, archive, previous)
    elif previous['kind'] == 'absent':
        A._rename_new(temporary, target)
    else:
        os.replace(temporary, target)
        _fsync(target.parent)
    if not _at_pointer(target, version):
        raise PublicationError('Canonical artifact pointer was not installed')


def _assigned_jd(conn, job_id, jd):
    if not isinstance(jd, dict):
        raise PublicationError('Published JD is not an object')
    found = False
    for key in ('source_url', 'apply_url', 'url'):
        url = jd.get(key)
        if url:
            row = db.job_for_urls(conn, url)
            if row is not None and row['id'] != job_id:
                raise PublicationError('Published JD resolves to another canonical opening')
            found = found or row is not None
    if not found:
        raise PublicationError('Published JD has no assigned canonical URL identity')


def _review_gate(directory, application):
    from jobagent.steps.apply import blockers_of, coverage_blockers
    if (not isinstance(application, dict) or application.get('state') != 'review'
            or application.get('ready_to_submit') is not True or application.get('extraction_complete') is not True
            or application.get('blockers') != [] or application.get('borrowed_documents')):
        raise PublicationError('Application has not reached a complete unsubmitted review')
    if (application.get('submission') or {}).get('state') in {'submission_in_progress', 'submission_unknown', 'submitted', 'confirmed'}:
        raise PublicationError('Managed publication cannot represent a submission')
    fields, pages = application.get('fields'), application.get('pages')
    if not isinstance(fields, list) or not fields or not isinstance(pages, list) or not pages:
        raise PublicationError('Application review lacks native field/page evidence')
    for entry in fields:
        if not isinstance(entry, dict) or type(entry.get('required')) is not bool:
            raise PublicationError('Application field requirements are malformed')
        if entry['required'] and (entry.get('verified') is not True or entry.get('outcome', 'verified') != 'verified'):
            raise PublicationError('A required application answer has not been verified')
    if blockers_of(fields) or coverage_blockers(pages) or any(
            not isinstance(page, dict) or (page.get('extraction') or {}).get('complete') is not True for page in pages):
        raise PublicationError('Native application coverage or readback has blockers')


def _validate(conn, scope, published, settings):
    attempt, task = A._ownership(conn, scope, publish=True)
    if attempt['state'] != 'succeeded' or task['state'] != 'succeeded':
        raise PublicationError('Canonical exposure requires coordinator-accepted success')
    run = store.get_execution(conn, scope.execution_id)
    through = run['request']['through']
    terminal = scope.kind == 'full' or (scope.kind, through) in {('prepare', 'scrape'), ('documents', 'tailor'), ('apply', 'apply')}
    if not terminal:
        return None
    root = A._root(published['root'])
    state = A._root(scope.state_root)
    if root == state or not root.is_relative_to(state) or root.is_relative_to(A._root(scope.runtime_root)):
        raise PublicationError('Published version is outside its separate immutable root')
    manifest_path = root / 'manifest.json'
    if (Path(published['path']) != manifest_path or task['accepted_manifest_ref'] != str(manifest_path)
            or task['accepted_manifest_sha256'] != published['sha256']):
        raise PublicationError('Published version is not the task accepted by the coordinator')
    manifest, raw = A._read_json(manifest_path, root)
    A._manifest_data(manifest)
    if (hashlib.sha256(raw).hexdigest() != published['sha256'] or manifest['identity'] != A._identity(scope)
            or manifest['input_fingerprint'] != task['input_fingerprint']):
        raise PublicationError('Accepted manifest identity or prerequisite fingerprint changed')
    for entry in manifest['files']:
        if A._file(root, entry['path']) != entry:
            raise PublicationError('Published immutable artifact bytes changed')
    for directory in (root, *root.parents):
        _fsync(directory)
        if directory == state:
            break
    paths = {entry['path'] for entry in manifest['files']}
    def read(relative):
        """Read required evidence only when the accepted manifest binds it."""
        if relative not in paths:
            raise PublicationError('Required final-phase evidence is not receipt-bound')
        return A._read_json(root / relative, root)[0]
    result = read('outputs/execution-phase-result.json')
    if (not isinstance(result, dict) or type(result.get('code')) is not int or result['code'] != 0
            or result.get('version') != 1 or result.get('task_id') != scope.task_id
            or result.get('attempt_id') != scope.attempt_id or result.get('kind') != scope.kind):
        raise PublicationError('Final native phase result is unsuccessful or belongs to another attempt')
    relative = A._relative(result.get('job_dir'))
    parts = PurePosixPath(relative).parts
    job = store._row(conn, 'jobs', scope.job_id)
    from jobagent.tools.scrape import _slug
    expected = (_slug(job['company'] or 'unknown'), str(job['job_id'] or ''))
    if len(parts) != 2 or tuple(parts) != expected or any(part.startswith('.') for part in parts):
        raise PublicationError('Phase result does not name its assigned company/opening directory')
    directory = A._root(root / 'outputs' / relative)
    jd = read('outputs/' + relative + '/jd.json')
    _assigned_jd(conn, scope.job_id, jd)
    filled = through == 'apply'
    if filled:
        if result.get('state') not in {'filled', 'review', 'ready'}:
            raise PublicationError('Final phase did not reach review')
        application = read('outputs/' + relative + '/application/application.json')
        _review_gate(directory, application)
        staged = read('outputs/execution-application-record.json')
        if not isinstance(staged, dict) or set(staged) != {'job_dir', 'jd', 'fields'} or staged['jd'] != jd:
            raise PublicationError('Staged application identity differs from its published JD')
        if os.path.abspath(staged['job_dir']) != str(scope.private_outputs / relative):
            raise PublicationError('Staged application names another private job directory')
        fields = staged['fields']
        if not isinstance(fields, dict) or set(fields) != {'state', 'filled_at'} or fields['state'] != 'filled':
            raise PublicationError('Staged application contains unauthorized database fields')
        if not isinstance(fields['filled_at'], str):
            raise PublicationError('Staged application time is missing')
        datetime.fromisoformat(fields['filled_at'].replace('Z', '+00:00'))
    else:
        fields = {}
        if ('outputs/execution-application-record.json' in paths
                or 'outputs/' + relative + '/application/application.json' in paths):
            raise PublicationError('A nonapplication phase cannot expose an application draft')
        if result.get('state') not in ({'scraped', 'prepared'} if through == 'scrape' else {'tailored'}):
            raise PublicationError('Final phase state differs from requested completion stage')
    if through in {'tailor', 'apply'}:
        from jobagent.tools import documents
        if not documents.verify(directory, settings.ats_shortfall)['ok']:
            raise PublicationError('Published documents fail the existing verification gate')
    outputs = A._root(settings.outputs_dir)
    if outputs != A._root(scope.canonical_outputs):
        raise PublicationError('Coordinator outputs differ from assigned canonical outputs')
    return {'relative': relative, 'version': directory, 'outputs': outputs, 'jd': jd, 'fields': fields,
            'state': 'filled' if filled else 'tailored' if through == 'tailor' else 'scraped'}


def _protected(conn, job_id, key):
    if conn.execute('SELECT 1 FROM applications WHERE job_dir=? AND job_id IS NOT ? LIMIT 1', (key, job_id)).fetchone():
        raise PublicationError('Canonical job directory belongs to another application identity')
    if conn.execute("SELECT 1 FROM jobs WHERE id=? AND status IN ('closed','applied','already_applied')", (job_id,)).fetchone():
        return True
    return conn.execute("SELECT 1 FROM applications WHERE (job_id=? OR job_dir=?) AND state IN "
        "('filled','approved','submission_in_progress','submission_unknown','submitted','confirmed') LIMIT 1", (job_id, key)).fetchone() is not None


def _commit(conn, scope, target, validated, marker, value):
    if not _at_pointer(target, validated['version']):
        raise PublicationError('Canonical pointer changed before final database commit')
    if validated['state'] == 'filled':
        jd, fields = validated['jd'], validated['fields']
        key = db.job_key(target)
        if _protected(conn, scope.job_id, key):
            raise PublicationError('A protected application already exists; history was preserved')
        conn.execute("INSERT INTO applications(job_id,job_dir,company,title,url,portal,state,filled_at) VALUES(?,?,?,?,?,?,'filled',?) "
            "ON CONFLICT(job_dir) DO UPDATE SET job_id=excluded.job_id,state='filled',filled_at=excluded.filled_at",
            (scope.job_id, key, jd.get('company'), jd.get('title'), jd.get('apply_url') or jd.get('source_url'), jd.get('portal'), fields['filled_at']))
    conn.execute('UPDATE jobs SET status=?,updated_at=CURRENT_TIMESTAMP WHERE id=?', (validated['state'], scope.job_id))
    conn.execute('INSERT INTO kv(key,value) VALUES(?,?)', (marker, json.dumps(value, sort_keys=True)))


def finalize(conn, scope, published, settings) -> dict:
    """Expose one accepted terminal-phase version and recover safely after a crash.

    Args:
        conn: Coordinator connection to the canonical database, outside a transaction.
        scope: Exact physically stopped, successful and accepted phase identity.
        published: Immutable publication returned by ``artifacts.publish_receipt``.
        settings: Coordinator settings naming canonical outputs and ATS policy.

    Returns:
        Whether this was terminal/finalized, its canonical folder and retained intent.
    """
    if conn.in_transaction:
        raise PublicationError('Final publication requires its own short commit transaction')
    validated = _validate(conn, scope, published, settings)
    if validated is None:
        return {'finalized': False, 'reason': 'Not the requested terminal phase'}
    state = A._root(scope.state_root)
    journal = state / 'executions/publications'
    A._root(journal, exists=False)
    _directories(journal)
    lock_path = journal / (str(scope.job_id) + '.lock')
    lock = os.open(lock_path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        target = validated['outputs'] / validated['relative']
        A._root(target.parent, exists=False)
        _directories(target.parent)
        history = validated['outputs'] / '.execution-history'
        A._root(history, exists=False)
        _directories(history)
        intent_path = journal / (scope.attempt_id + '-t' + str(scope.token) + '.json')
        value = {'job_id': scope.job_id, 'manifest_sha256': published['sha256'], 'relative': validated['relative'], 'state': validated['state']}
        marker = 'execution-publication:' + scope.attempt_id + ':' + str(scope.token)
        old_marker = conn.execute('SELECT value FROM kv WHERE key=?', (marker,)).fetchone()
        if old_marker:
            if json.loads(old_marker[0]) != value or not _at_pointer(target, validated['version']):
                raise PublicationError('Completed publication differs from current canonical artifacts')
            if intent_path.exists():
                intent, _ = A._read_json(intent_path, journal)
                intent['status'] = 'complete'
                _write_intent(intent_path, intent)
            return {'finalized': True, 'idempotent': True, 'job_dir': str(target), 'state': validated['state']}
        if intent_path.exists():
            intent, _ = A._read_json(intent_path, journal)
            if intent.get('identity') != A._identity(scope) or intent.get('value') != value or intent.get('version_root') != str(validated['version']):
                raise PublicationError('Publication intent differs from accepted artifacts')
            archive = Path(intent.get('archive', ''))
            if (intent.get('temporary') != str(target.with_name('.publication-' + scope.attempt_id))
                    or archive.parent != history or archive.name != store._uuid(archive.name)):
                raise PublicationError('Publication intent paths escape their assigned history')
        else:
            if _protected(conn, scope.job_id, db.job_key(target)):
                raise PublicationError('Protected application prevents canonical artifact replacement')
            previous = _prior(target, state)
            if target.exists() and (target / 'jd.json').exists():
                prior_root = A._root(target.resolve(strict=True))
                _assigned_jd(conn, scope.job_id, A._read_json(prior_root / 'jd.json', prior_root)[0])
            intent = {'version': 1, 'identity': A._identity(scope), 'value': value, 'version_root': str(validated['version']),
                      'previous': previous, 'temporary': str(target.with_name('.publication-' + scope.attempt_id)),
                      'archive': str(history / str(uuid4())), 'status': 'pending'}
            _write_intent(intent_path, intent)
        # Local pointer/DB writes share writer serialization; no network/model/browser work occurs here.
        conn.execute('BEGIN IMMEDIATE')
        try:
            A._ownership(conn, scope, publish=True)
            if _protected(conn, scope.job_id, db.job_key(target)):
                raise PublicationError('Application became protected before publication')
            _install(target, validated['version'], intent)
            _commit(conn, scope, target, validated, marker, value)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        intent['status'] = 'complete'
        _write_intent(intent_path, intent)
        return {'finalized': True, 'idempotent': False, 'job_dir': str(target), 'state': validated['state'], 'intent': str(intent_path)}
    finally:
        os.close(lock)
