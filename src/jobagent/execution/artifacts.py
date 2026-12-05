"""Private frozen inputs, copied attempt overlays and fenced immutable phase outputs.

No work database is copied and no canonical job/application row is published.
Only the coordinator accepts a verified version through execution.store afterward.
"""

from contextlib import contextmanager
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile


MAX_FILES = 2048
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
_CACHE_ROOTS = ('state/companies', 'state/github', 'state/skills')
_CREDENTIAL = re.compile(r'(?i)^(?:(?:openai|voyager|aws|azure|google|client)[_-])?(?:api[_-]?key|access[_-]?token|refresh[_-]?token|app[_-]?password|password|secret|client[_-]?secret|vault[_-]?key|authorization)$')


class ArtifactError(ValueError):
    """An input, receipt, identity or filesystem publication cannot be verified."""


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()


def _sha(value):
    return hashlib.sha256(value).hexdigest()


def _digest(value):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value):
        raise ArtifactError('Expected a lowercase SHA-256 fingerprint')
    return value


def _relative(value):
    if not isinstance(value, str) or not value or '\\' in value:
        raise ArtifactError('Expected an unambiguous relative artifact path')
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in ('', '.', '..') for part in value.split('/')):
        raise ArtifactError('Artifact path escapes its declared root')
    return path.as_posix()


def _root(path, *, exists=True):
    path = Path(os.path.abspath(path))
    if path == Path('/'):
        raise ArtifactError('A private bounded root is required')
    for parent in [*reversed(path.parents), path]:
        if parent.is_symlink():
            raise ArtifactError('Indirect filesystem roots are not allowed')
    return path.resolve(strict=exists)


def _artifact_path(value):
    relative = _relative(value)
    if not (relative.startswith('outputs/') or any(relative.startswith(root + '/') for root in _CACHE_ROOTS)):
        raise ArtifactError('Only output files and explicitly approved private caches may be published')
    return relative


@contextmanager
def _open(root, relative):
    """Traverse each component with O_NOFOLLOW, including intermediate directories."""
    parts = PurePosixPath(_relative(relative)).parts
    try:
        descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        raise ArtifactError('Artifact root is missing, indirect or unreadable') from None
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        file = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=descriptor)
        with os.fdopen(file, 'rb') as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_FILE_BYTES:
                raise ArtifactError('Artifact is not a bounded regular file')
            yield stream, before
            after = os.fstat(stream.fileno())
            if (before.st_ino, before.st_dev, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_dev, after.st_size, after.st_mtime_ns):
                raise ArtifactError('Source changed while its bytes were being read')
    except OSError:
        raise ArtifactError('Artifact path is missing, indirect or unreadable') from None
    finally:
        os.close(descriptor)


def _file(root, relative, destination=None, *, durable=True):
    digest, count = hashlib.sha256(), 0
    with _open(root, relative) as (source, _):
        target = None
        try:
            if destination is not None:
                destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                target = os.fdopen(os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'wb')
            for block in iter(lambda: source.read(1024 * 1024), b''):
                count += len(block)
                if count > MAX_FILE_BYTES:
                    raise ArtifactError('Artifact exceeds its byte budget')
                digest.update(block)
                if target:
                    target.write(block)
            if target:
                target.flush()
                if durable:
                    os.fsync(target.fileno())
        finally:
            if target:
                target.close()
    return {'path': relative, 'size': count, 'sha256': digest.hexdigest()}


def _read_json(path, root):
    relative = path.relative_to(root).as_posix()
    with _open(root, relative) as (stream, info):
        if info.st_size > MAX_MANIFEST_BYTES:
            raise ArtifactError('Manifest exceeds its byte budget')
        raw = stream.read(MAX_MANIFEST_BYTES + 1)
    def unique(pairs):
        """Decode JSON pairs while rejecting ambiguous duplicate field names."""
        out = {}
        for key, value in pairs:
            if key in out:
                raise ArtifactError('Manifest contains duplicate fields')
            out[key] = value
        return out
    try:
        parsed = json.loads(raw, object_pairs_hook=unique,
                            parse_constant=lambda _: (_ for _ in ()).throw(ArtifactError('Non-finite manifest value')))
    except (ValueError, UnicodeError, RecursionError):
        raise ArtifactError('Manifest is not valid bounded JSON') from None
    return parsed, raw


def _write(path, value):
    raw = _json(value)
    if len(raw) > MAX_MANIFEST_BYTES:
        raise ArtifactError('Manifest exceeds its byte budget')
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'wb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return _sha(raw)


def _skip(path):
    name = path.name.casefold()
    return (any(part.startswith('.') for part in path.parts) or name.endswith(('.key', '.pem', '.enc', '.sqlite', '.sqlite3', '.db', '-wal', '-shm', '-journal', '.lock'))
            or '.example.' in name or '.sample.' in name or name in {'credentials.json', 'token.json', 'tokens.json'})


def _walk(root, *, inputs=False):
    files = []
    for directory, dirs, names in os.walk(root, followlinks=False):
        for name in list(dirs):
            path = Path(directory) / name
            if path.is_symlink():
                if not inputs:
                    raise ArtifactError('Attempt outputs contain an indirect directory')
                dirs.remove(name)
            elif _skip(path.relative_to(root)):
                dirs.remove(name)
        for name in names:
            path = Path(directory) / name
            relative = path.relative_to(root)
            if path.is_symlink():
                if inputs:
                    continue
                raise ArtifactError('Attempt outputs contain an indirect file')
            if not _skip(relative):
                files.append(relative.as_posix())
    if len(files) > MAX_FILES:
        raise ArtifactError('Artifact inventory exceeds its file budget')
    return sorted(files)


def _no_credentials(root, relative):
    path = PurePosixPath(relative)
    if path.suffix.casefold() not in {'.json', '.yaml', '.yml'}:
        return
    with _open(root, relative) as (stream, _):
        raw = stream.read(MAX_FILE_BYTES + 1)
    try:
        if path.suffix.casefold() == '.json':
            # Embedding caches contain large numeric arrays. Parsing JSON as
            # YAML spends substantial CPU constructing scalar syntax nodes.
            # Its native parser preserves the same recursive credential check.
            def unique(pairs):
                """Reject duplicate keys before inspecting structured input."""
                result = {}
                for key, value in pairs:
                    if key in result:
                        raise ValueError('Duplicate structured input key')
                    result[key] = value
                return result
            data = json.loads(raw, object_pairs_hook=unique,
                              parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Invalid JSON number')))
        else:
            import yaml
            data = yaml.safe_load(raw)
    except Exception:
        raise ArtifactError('Structured execution input cannot be safely parsed') from None
    seen = set()
    def inspect(value):
        """Recursively reject literal credentials in structured frozen inputs.

        Args:
            value: Parsed YAML/JSON scalar or container; cycles are visited once.
        """
        if isinstance(value, (dict, list)):
            if id(value) in seen:
                return
            seen.add(id(value))
        if isinstance(value, dict):
            for key, item in value.items():
                if _CREDENTIAL.fullmatch(str(key)) and item not in (None, ''):
                    if not (isinstance(item, str) and re.fullmatch(r'(?:env:[A-Z][A-Z0-9_]*|\$\{[A-Z][A-Z0-9_]*\})', item)):
                        raise ArtifactError('Execution inputs contain a credential field; keep secrets in the vault/environment')
                inspect(item)
        elif isinstance(value, list):
            for item in value:
                inspect(item)
    inspect(data)


def _freeze(root):
    for directory, dirs, files in os.walk(root):
        for name in files:
            os.chmod(Path(directory) / name, 0o400)
        os.chmod(directory, 0o500)


def _cleanup(root):
    if root.exists():
        for directory, dirs, files in os.walk(root):
            os.chmod(directory, 0o700)
        shutil.rmtree(root)


def _rename_new(source, destination):
    """Linux atomic directory publication with no replacement, even in a race."""
    library = ctypes.CDLL(None, use_errno=True)
    rename = getattr(library, 'renameat2', None)
    if rename is None:
        raise ArtifactError('Atomic non-overwriting directory publication is unavailable')
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(source), -100, os.fsencode(destination), 1):
        code = ctypes.get_errno()
        if code == errno.EEXIST:
            raise ArtifactError('An immutable destination already exists')
        raise ArtifactError('Atomic directory publication failed')
    descriptor = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def snapshot_inputs(destination, sources: dict, *, trusted_roots) -> dict:
    """Freeze authoritative files without environment, vault, database or symlink copies.

    Args:
        destination: New private snapshot directory, separate from every source.
        sources: Relative destination labels mapping to trusted files/directories,
            normally data, config and contacts/asu_contacts.csv.
        trusted_roots: Explicit existing directories allowed to supply inputs.

    Returns:
        Root, content fingerprint and hash inventory. An identical snapshot is reusable.
    """
    destination = _root(destination, exists=False)
    roots = [_root(value) for value in trusted_roots]
    if not roots or not isinstance(sources, dict) or not sources:
        raise ArtifactError('Explicit trusted roots and execution inputs are required')
    selected, directories = {}, {}
    for label, value in sources.items():
        label, source = _relative(label), _root(value)
        if not (label in {'data', 'config', 'contacts', 'asu_contacts.csv', *_CACHE_ROOTS}
                or label.startswith(('data/', 'config/', 'contacts/'))
                or any(label.startswith(root + '/') for root in _CACHE_ROOTS)):
            raise ArtifactError('Execution input label is outside the approved overlay roots')
        if label == 'snapshot.json' or not any(source.is_relative_to(root) for root in roots):
            raise ArtifactError('Execution input is outside its trusted roots')
        if source.is_dir() and destination.is_relative_to(source):
            raise ArtifactError('Snapshot cannot recursively include its own destination')
        paths = _walk(source, inputs=True) if source.is_dir() else [source.name]
        if source.is_dir():
            directories[source] = paths
        base = source if source.is_dir() else source.parent
        if source.is_file() and _skip(Path(source.name)):
            raise ArtifactError('Explicit execution input is a secret/runtime file')
        for relative in paths:
            target = (PurePosixPath(label) / relative).as_posix() if source.is_dir() else label
            if target in selected:
                raise ArtifactError('Execution input labels overlap')
            _no_credentials(base, relative)
            selected[target] = (base, relative)
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.snapshot-', dir=destination.parent))
    try:
        inventory, total = [], 0
        for target, (base, relative) in sorted(selected.items()):
            entry = _file(base, relative, stage / target)
            entry['path'] = target
            inventory.append(entry)
            total += entry['size']
            if total > MAX_TOTAL_BYTES or len(inventory) > MAX_FILES:
                raise ArtifactError('Execution inputs exceed their inventory budget')
        # Check every source again so edits during copying do not silently freeze
        # a different version from the bytes whose fingerprint was published.
        for entry in inventory:
            base, relative = selected[entry['path']]
            current = _file(base, relative)
            if (current['size'], current['sha256']) != (entry['size'], entry['sha256']):
                raise ArtifactError('Execution inputs changed during snapshot creation')
        if any(_walk(root, inputs=True) != files for root, files in directories.items()):
            raise ArtifactError('Execution input inventory changed during snapshot creation')
        manifest = {'version': 1, 'type': 'execution-inputs', 'files': inventory, 'fingerprint': _sha(_json(inventory))}
        _write(stage / 'snapshot.json', manifest)
        if destination.exists():
            old, _ = _read_json(destination / 'snapshot.json', destination)
            if old != manifest:
                raise ArtifactError('Snapshot already exists with different inputs')
            for entry in inventory:
                if _file(destination, entry['path']) != entry:
                    raise ArtifactError('Existing frozen snapshot bytes changed')
        else:
            _freeze(stage)
            _rename_new(stage, destination)
        return {'root': str(destination), **manifest}
    finally:
        _cleanup(stage)


def _identity(scope):
    return {key: getattr(scope, key) for key in ('execution_id', 'task_id', 'attempt_id', 'token',
            'group_id', 'generation', 'kind', 'job_id', 'company_id')}


def _ownership(conn, scope, *, publish=False):
    from jobagent.execution import store
    actual = conn.execute('PRAGMA database_list').fetchone()[2]
    if not actual or _root(actual) != _root(scope.database):
        raise ArtifactError('Artifact ownership must use the canonical database')
    attempt, task = store._owned(conn, scope.attempt_id, scope.token)
    expected = {'execution_id': task['execution_id'], 'task_id': task['id'], 'attempt_id': attempt['id'],
                'token': attempt['token'], 'group_id': attempt['group_id'], 'generation': attempt['group_generation'],
                'kind': task['kind'], 'job_id': task['job_id'], 'company_id': task['company_id']}
    if expected != _identity(scope):
        raise ArtifactError('Artifact scope does not match its durable task identity')
    if publish:
        if (attempt['stopped_at'] is None or attempt['reconciliation_required']
                or attempt['state'] not in {'awaiting_acceptance', 'succeeded'}
                or task['state'] not in {'awaiting_acceptance', 'succeeded'}):
            raise ArtifactError('Only a stopped successful current owner may publish')
        run = store.get_execution(conn, scope.execution_id)
        # Acceptance is the commit point: a cancel stops new work and the acceptance of results, but the bytes already
        # accepted from a stopped, current attempt may still be written to their local canonical places.
        accepted = (attempt['state'] == 'succeeded' and task['state'] == 'succeeded'
                    and bool(task['accepted_manifest_ref']) and bool(task['accepted_manifest_sha256']))
        if run['observed_state'] in store.TERMINAL or (run['requested_state'] == 'cancelled' and not accepted):
            raise ArtifactError('Execution no longer authorizes publication')
        if scope.job_id is not None:
            job = store._row(conn, 'jobs', scope.job_id)
            company = store._company(conn, job)
            if job.get('company_cancel_requested') or (company and company['status'] == 'removed'):
                raise ArtifactError('Company removal cancelled this publication')
        elif store._row(conn, 'companies', scope.company_id)['status'] == 'removed':
            raise ArtifactError('Company removal cancelled this publication')
    elif attempt['state'] not in {'claimed', 'running'} or attempt['stopped_at'] is not None:
        raise ArtifactError('Attempt is no longer authorized to prepare artifacts')
    return attempt, task


def prepare_attempt(scope, snapshot, *, accepted_inputs=()) -> dict:
    """Copy frozen input and accepted prerequisite bytes into private mutable trees.

    Args:
        scope: Managed context for the current claimed/running attempt.
        snapshot: Execution snapshot directory returned by snapshot_inputs.
        accepted_inputs: Accepted prerequisite manifest paths, or one such path.

    Returns:
        Overlay identity and input hashes. Existing mutable overlays are never overwritten.
    """
    runtime, frozen = _root(scope.runtime_root), _root(snapshot)
    if frozen != _root(scope.snapshot_root) or not runtime.is_relative_to(_root(scope.state_root)):
        raise ArtifactError('Attempt input roots do not match the managed context')
    manifest, _ = _read_json(frozen / 'snapshot.json', frozen)
    if (not isinstance(manifest, dict) or manifest.get('type') != 'execution-inputs'
            or manifest.get('fingerprint') != _sha(_json(manifest.get('files')))):
        raise ArtifactError('Execution snapshot fingerprint is invalid')
    conn = scope.connect(validate=False)
    stage = Path(tempfile.mkdtemp(prefix='.overlay-', dir=runtime))
    installed = []
    try:
        _ownership(conn, scope)
        for name in ('data', 'config', 'contacts', 'outputs', 'state'):
            (stage / name).mkdir(mode=0o700)
        for entry in _inventory(manifest['files']):
            # Mutable attempts are disposable after interruption. Their bytes
            # are verified before dispatch and never reused for recovery. Keep
            # durable syncs for snapshots, receipts and accepted publication.
            copied = _file(frozen, entry['path'], stage / entry['path'], durable=False)
            if copied != entry:
                raise ArtifactError('Frozen input bytes no longer match the snapshot')
        predecessors, inherited = [], set()
        if isinstance(accepted_inputs, (str, Path)):
            accepted_inputs = [accepted_inputs]
        for value in accepted_inputs:
            path = _root(value)
            accepted, raw = _read_json(path, path.parent)
            accepted = _manifest_data(accepted)
            previous = conn.execute('SELECT p.* FROM execution_tasks p JOIN execution_dependencies d ON d.prerequisite_id=p.id WHERE d.task_id=? AND p.id=?', (scope.task_id, accepted['identity']['task_id'])).fetchone()
            if (previous is None or previous['state'] != 'succeeded'
                    or previous['accepted_manifest_ref'] != str(path) or previous['accepted_manifest_sha256'] != _sha(raw)):
                raise ArtifactError('Prerequisite is not an accepted dependency of this task')
            prior_attempt = conn.execute('SELECT * FROM execution_attempts WHERE id=?',
                                         (previous['current_attempt_id'],)).fetchone()
            expected = {'execution_id': previous['execution_id'], 'task_id': previous['id'],
                        'attempt_id': previous['current_attempt_id'], 'token': previous['token'],
                        'group_id': prior_attempt['group_id'], 'generation': prior_attempt['group_generation'],
                        'kind': previous['kind'], 'job_id': previous['job_id'], 'company_id': previous['company_id']}
            if accepted['identity'] != expected:
                raise ArtifactError('Prerequisite identity does not match its accepted task')
            for entry in accepted['files']:
                _artifact_path(entry['path'])
                destination = stage / entry['path']
                actual = _file(path.parent, entry['path'])
                if actual != entry:
                    raise ArtifactError('Accepted prerequisite bytes changed')
                if entry['path'] in {'outputs/execution-phase-result.json',
                                      'outputs/execution-application-record.json',
                                      'outputs/execution-learned-events.jsonl'}:
                    # These remain verified in the predecessor's immutable
                    # receipt. They describe that attempt, not the next worker;
                    # inheriting them would forge or duplicate attempt-local work.
                    continue
                if destination.exists():
                    if _file(stage, entry['path']) != entry:
                        if entry['path'] in inherited or not entry['path'].startswith('state/'):
                            raise ArtifactError('Prerequisite output versions conflict')
                        destination.unlink()
                        _file(path.parent, entry['path'], destination, durable=False)
                else:
                    _file(path.parent, entry['path'], destination, durable=False)
                inherited.add(entry['path'])
            predecessors.append({'path': str(path), 'sha256': _sha(raw)})
        _ownership(conn, scope)
        overlay = {'identity': _identity(scope), 'snapshot': manifest['fingerprint'], 'prerequisites': predecessors}
        for child in list(stage.iterdir()):
            destination = runtime / child.name
            if destination.exists():
                raise ArtifactError('Attempt overlay already exists; use a fresh attempt directory')
        for child in list(stage.iterdir()):
            destination = runtime / child.name
            _rename_new(child, destination)
            installed.append(destination)
        _write(runtime / 'overlay.json', overlay)
        return overlay
    except BaseException:
        for path in installed:
            _cleanup(path)
        raise
    finally:
        conn.close()
        _cleanup(stage)


def _inventory(files):
    if not isinstance(files, list) or len(files) > MAX_FILES:
        raise ArtifactError('Invalid artifact inventory')
    seen, total = set(), 0
    for entry in files:
        if not isinstance(entry, dict) or set(entry) != {'path', 'size', 'sha256'}:
            raise ArtifactError('Invalid artifact file record')
        relative = _relative(entry['path'])
        if relative in seen or _skip(PurePosixPath(relative)):
            raise ArtifactError('Duplicate or runtime/secret artifact path')
        seen.add(relative)
        if type(entry['size']) is not int or not 0 <= entry['size'] <= MAX_FILE_BYTES:
            raise ArtifactError('Invalid artifact size')
        total += entry['size']
        _digest(entry['sha256'])
    if total > MAX_TOTAL_BYTES:
        raise ArtifactError('Artifacts exceed their total byte budget')
    return files


def _manifest_data(value):
    if not isinstance(value, dict) or set(value) != {'version', 'type', 'identity', 'input_fingerprint', 'files'}:
        raise ArtifactError('Invalid phase receipt fields')
    if type(value['version']) is not int or value['version'] != 1 or value['type'] != 'phase-receipt':
        raise ArtifactError('Invalid phase receipt format')
    _digest(value['input_fingerprint'])
    _inventory(value['files'])
    keys = {'execution_id', 'task_id', 'attempt_id', 'token', 'group_id', 'generation', 'kind', 'job_id', 'company_id'}
    if not isinstance(value['identity'], dict) or set(value['identity']) != keys:
        raise ArtifactError('Invalid artifact identity')
    for entry in value['files']:
        _artifact_path(entry['path'])
    return value


def phase_paths(scope) -> list[str]:
    """Select complete outputs and cumulative changed caches for a phase receipt.

    Args:
        scope: Current attempt with its immutable original execution snapshot.

    Returns:
        Runtime-relative files. Cache differences are measured against the
        original snapshot so inherited changes survive every downstream phase.
        Unchanged warm caches remain available from that snapshot and need not
        be copied into every durable accepted version again.
    """
    scope.assert_live()
    frozen = _root(scope.snapshot_root)
    manifest, _ = _read_json(frozen / 'snapshot.json', frozen)
    if (manifest.get('type') != 'execution-inputs'
            or manifest.get('fingerprint') != _sha(_json(manifest.get('files')))):
        raise ArtifactError('Execution snapshot fingerprint is invalid')
    baseline = {entry['path']: entry for entry in _inventory(manifest['files'])}
    paths = ['outputs/' + value for value in _walk(_root(scope.private_outputs))]
    runtime = _root(scope.runtime_root)
    for label in _CACHE_ROOTS:
        folder = runtime / label
        if not folder.is_dir():
            continue
        for relative in _walk(_root(folder)):
            path = label + '/' + relative
            if _file(runtime, path) != baseline.get(path):
                paths.append(path)
    selected = set(paths)
    # Research publication validates JSON and its rendered Markdown together.
    # A changed member must retain its unchanged counterpart in the receipt.
    for path in list(selected):
        item = PurePosixPath(path)
        if item.parent == PurePosixPath('state/companies') and item.suffix in {'.json', '.md'}:
            companion = item.with_suffix('.md' if item.suffix == '.json' else '.json').as_posix()
            if (runtime / companion).exists():
                _file(runtime, companion)
                selected.add(companion)
    return sorted(selected)


def build_receipt(scope, paths=None, *, input_fingerprint) -> dict:
    """Write one immutable bounded worker receipt for its private output bytes.

    Args:
        scope: Live managed attempt context.
        paths: Optional runtime-relative outputs/cache file list. Defaults to outputs.
        input_fingerprint: Frozen input/dependency fingerprint assigned to this task.

    Returns:
        Receipt path, SHA-256 and parsed manifest for finish_attempt.
    """
    scope.assert_live()
    _digest(input_fingerprint)
    root = _root(scope.runtime_root)
    files = (['outputs/' + value for value in _walk(_root(scope.private_outputs))] if paths is None
             else sorted(_artifact_path(value) for value in paths))
    inventory = _inventory([_file(root, relative) for relative in files])
    for entry in inventory:
        _no_credentials(root, entry['path'])
    manifest = {'version': 1, 'type': 'phase-receipt', 'identity': _identity(scope),
                'input_fingerprint': input_fingerprint, 'files': inventory}
    scope.assert_live()
    path = _root(scope.runtime_root) / 'receipt.json'
    if path.exists():
        old, raw = _read_json(path, path.parent)
        if old != manifest:
            raise ArtifactError('Existing phase receipt has different identity or bytes')
        digest = _sha(raw)
    else:
        digest = _write(path, manifest)
    return {'path': str(path), 'sha256': digest, 'manifest': manifest}


def validate_receipt(scope, path, *, expected_fingerprint) -> dict:
    """Rehash receipt-bound files without requiring a stopped worker to be live.

    Args:
        scope: Exact attempt identity being validated by the coordinator.
        path: Receipt file inside that attempt's private runtime directory.
        expected_fingerprint: Coordinator's frozen prerequisite fingerprint.

    Returns:
        Verified receipt path, raw SHA-256 and strict manifest data.
    """
    _digest(expected_fingerprint)
    root, path = _root(scope.runtime_root), _root(path)
    if not path.is_relative_to(root):
        raise ArtifactError('Receipt is outside this attempt')
    manifest, raw = _read_json(path, root)
    manifest = _manifest_data(manifest)
    if manifest['identity'] != _identity(scope) or manifest['input_fingerprint'] != expected_fingerprint:
        raise ArtifactError('Phase receipt identity or input fingerprint changed')
    for entry in manifest['files']:
        if _file(root, entry['path']) != entry:
            raise ArtifactError('Phase output bytes do not match their receipt')
    return {'path': str(path), 'sha256': _sha(raw), 'manifest': manifest}


def publish_receipt(conn, scope, path, *, expected_fingerprint, publish_root) -> dict:
    """Publish a stopped current attempt as a new immutable artifact directory.

    Args:
        conn: Canonical coordinator database; caller transactions are preserved.
        scope: Exact successful stopped attempt identity.
        path: Its recorded phase receipt.
        expected_fingerprint: Frozen task prerequisite fingerprint.
        publish_root: Trusted version directory inside managed state, outside this attempt.

    Returns:
        Published manifest path/hash/root for the parent's acceptance adapter.
        No current pointer, application or canonical job row is changed here.
    """
    from jobagent.execution import store
    attempt, task = _ownership(conn, scope, publish=True)
    checked = validate_receipt(scope, path, expected_fingerprint=expected_fingerprint)
    if (attempt['receipt_sha256'] != checked['sha256'] or attempt['receipt_ref'] != checked['path']
            or (task['input_fingerprint'] and task['input_fingerprint'] != expected_fingerprint)):
        raise ArtifactError('Worker result differs from the durable receipt/input reference')
    root = _root(publish_root, exists=False)
    if (root == _root(scope.state_root) or not root.is_relative_to(_root(scope.state_root))
            or root.is_relative_to(_root(scope.runtime_root))):
        raise ArtifactError('Publication root is not a separate managed version directory')
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    destination = root / (scope.attempt_id + '-t' + str(scope.token))
    stage = Path(tempfile.mkdtemp(prefix='.publish-', dir=root))
    try:
        for entry in checked['manifest']['files']:
            copied = _file(_root(scope.runtime_root), entry['path'], stage / entry['path'])
            if copied != entry:
                raise ArtifactError('Phase outputs changed while staging publication')
        digest = _write(stage / 'manifest.json', checked['manifest'])
        _freeze(stage)
        # Hashing/copying above is outside this short writer-serialization window.
        # The stopped child cannot write; this final check fences coordinator races.
        with store._atomic(conn):
            _ownership(conn, scope, publish=True)
            if destination.exists():
                old, raw = _read_json(destination / 'manifest.json', destination)
                if old != checked['manifest'] or _sha(raw) != digest:
                    raise ArtifactError('Published attempt already has a different immutable manifest')
                for entry in old['files']:
                    if _file(destination, entry['path']) != entry:
                        raise ArtifactError('Published immutable bytes changed')
            else:
                _rename_new(stage, destination)
        return {'root': str(destination), 'path': str(destination / 'manifest.json'),
                'sha256': digest, 'manifest': checked['manifest']}
    finally:
        _cleanup(stage)
