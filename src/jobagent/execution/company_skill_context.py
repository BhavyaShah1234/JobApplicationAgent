"""Publish advisory company demand only from stopped, accepted managed JD sources."""

from pathlib import Path
import yaml

from jobagent.execution import artifacts as A, store
from jobagent.tools import company_skill_context as context


class ContextPublicationError(A.ArtifactError):
    """Managed company-context provenance could not be verified."""


def _accepted_owner(conn, scope, published):
    """Require this stopped current owner's exact accepted manifest reference."""
    attempt, task = A._ownership(conn, scope, publish=True)
    if (attempt['state'] != 'succeeded' or task['state'] != 'succeeded'
            or task['accepted_manifest_ref'] != published['path']
            or task['accepted_manifest_sha256'] != published['sha256']):
        raise ContextPublicationError('Company context requires the exact accepted stopped task version')
    return attempt, task


def _read(root, relative, inventory):
    """Read only bounded regular files whose exact bytes the manifest binds."""
    if (relative not in inventory or inventory[relative]['size'] > context.MAX_BYTES
            or A._file(root, relative) != inventory[relative]):
        raise ContextPublicationError('Accepted company-context source is absent or changed')
    with A._open(root, relative) as (stream, _):
        raw = stream.read(context.MAX_BYTES + 1)
    if len(raw) > context.MAX_BYTES:
        raise ContextPublicationError('Accepted company-context source is too large')
    return raw


def _roles(scope):
    """Read optional frozen role patterns locally, with no semantic/model fallback."""
    root = A._root(scope.snapshot_root)
    manifest, _ = A._read_json(root / 'snapshot.json', root)
    files = A._inventory(manifest.get('files'))
    if (type(manifest.get('version')) is not int or manifest['version'] != 1 or manifest.get('type') != 'execution-inputs'
            or manifest.get('fingerprint') != A._sha(A._json(files))):
        raise ContextPublicationError('Frozen role context is not a valid execution snapshot')
    inventory = {entry['path']: entry for entry in files}
    relative = 'data/target_roles.yaml'
    if relative not in inventory:
        return {'roles': []}
    try:
        value = yaml.safe_load(_read(root, relative, inventory))
    except yaml.YAMLError as exc:
        raise ContextPublicationError('Frozen role context cannot be parsed') from exc
    if value is None:
        return {'roles': []}
    if not isinstance(value, dict) or not isinstance(value.get('roles', []), list):
        raise ContextPublicationError('Frozen role context does not contain role patterns')
    return value


def publish_company_context(conn, scope, published, settings) -> dict:
    """Record one accepted JD observation, never unaccepted worker-local sources.

    Args:
        conn: Explicitly initialized canonical coordinator connection, with no transaction.
        scope: Exact accepted attempt whose complete process tree has stopped.
        published: Immutable accepted manifest root, path and SHA-256.
        settings: Coordinator settings identifying canonical state.

    Returns:
        An insertion/idempotent result, or an explicit skip for legacy receipts
        without the new complete-extraction marker. No old markers are backfilled.

    Raises:
        ContextPublicationError: Identity, source hashes or accepted ownership changed.
    """
    if conn.in_transaction:
        raise ContextPublicationError('Company-context publication needs no caller transaction during source reads')
    attempt, task = _accepted_owner(conn, scope, published)
    if scope.job_id is None:
        return {'recorded': False, 'skipped': 'No assigned JD in a discovery receipt'}
    state, root = A._root(settings.state_dir), A._root(published['root'])
    if (state != A._root(scope.state_root) or root == state or not root.is_relative_to(state)
            or root.is_relative_to(A._root(scope.runtime_root))):
        raise ContextPublicationError('Company context is outside its separate canonical accepted version')
    path = root / 'manifest.json'
    if str(path) != published['path']:
        raise ContextPublicationError('Accepted manifest path differs from its immutable root')
    manifest, raw = A._read_json(path, root)
    A._manifest_data(manifest)
    if (A._sha(raw) != published['sha256'] or manifest['identity'] != A._identity(scope)
            or manifest['input_fingerprint'] != task['input_fingerprint']):
        raise ContextPublicationError('Accepted company-context manifest identity changed')
    inventory = {entry['path']: entry for entry in manifest['files']}
    job = store._row(conn, 'jobs', scope.job_id)
    from jobagent.tools.scrape import _slug
    prefix = 'outputs/' + _slug(job['company'] or 'unknown') + '/' + str(job['job_id'] or '') + '/'
    if len(Path(prefix).parts) != 3 or not job['job_id']:
        raise ContextPublicationError('Assigned JD directory is malformed')
    marker = prefix + context.MARKER
    if marker not in inventory:
        return {'recorded': False, 'skipped': 'No complete extraction marker; legacy JDs need a fresh accepted scrape'}
    sources = {name: _read(root, prefix + name, inventory) for name in
               ('jd.json', 'jd.source.json', 'jd.txt', context.MARKER)}
    roles = _roles(scope)
    def guard():
        """Recheck current stopped ownership after file reads, inside the SQL writer."""
        _accepted_owner(conn, scope, published)
    try:
        return context.record_accepted(conn, job_id=scope.job_id, jd_raw=sources['jd.json'], source_raw=sources['jd.source.json'],
            text_raw=sources['jd.txt'], marker_raw=sources[context.MARKER], source_kind='managed',
            source_ref=str(path), source_sha256=published['sha256'], accepted_at=attempt['finished_at'], roles=roles, guard=guard)
    except context.ContextError as exc:
        raise ContextPublicationError(str(exc)) from exc
