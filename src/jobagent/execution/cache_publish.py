"""Audited accepted-cache publication without candidate-ownership promotion.

One supervisor lock precedes the existing skill-graph lock. No SQL transaction
is held while copying caches or saving a graph. Receipt-bound versions and a
private intent make interrupted research-pair writes replayable.
"""

from copy import deepcopy
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
from urllib.parse import urlsplit
from uuid import uuid4

from jobagent.execution import artifacts as A, store
from jobagent.tools import skillgraph as SG


class CachePublicationError(A.ArtifactError):
    """Cache bytes, graph identity or accepted ownership cannot be verified."""


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def _bytes(root, relative):
    with A._open(root, relative) as (stream, _):
        return stream.read(A.MAX_FILE_BYTES + 1)


def _json(root, relative):
    def unique(pairs):
        """Decode a cache object only when its field names are unique."""
        value = {}
        for key, item in pairs:
            if key in value:
                raise CachePublicationError('Duplicate cache JSON fields')
            value[key] = item
        return value
    try:
        return json.loads(_bytes(root, relative), object_pairs_hook=unique,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (UnicodeError, ValueError, RecursionError):
        raise CachePublicationError('Cache JSON is invalid') from None


def _fsync(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _mkdir(path):
    missing, parent = [], path
    while not parent.exists():
        missing.append(parent)
        parent = parent.parent
    A._root(parent)
    for directory in reversed(missing):
        directory.mkdir(mode=0o700, exist_ok=True)
        _fsync(directory.parent)
    A._root(path)


def _atomic(path, raw):
    _mkdir(path.parent)
    temporary = path.with_name('.' + path.name + '.' + uuid4().hex + '.tmp')
    try:
        with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'wb') as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        if path.is_symlink():
            raise CachePublicationError('Canonical cache is indirect')
        os.replace(temporary, path)
        _fsync(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def _current(state, relative):
    path = state / relative
    if path.is_symlink():
        raise CachePublicationError('Canonical cache is indirect')
    if not path.exists():
        # Check existing ancestors even for an absent leaf.
        A._root(path, exists=False)
        return None
    return _hash(_bytes(state, relative))


def _validated(conn, scope, published, settings):
    if conn.in_transaction:
        raise CachePublicationError('Cache publication requires no caller write transaction')
    attempt, task = A._ownership(conn, scope, publish=True)
    if attempt['state'] != 'succeeded' or task['state'] != 'succeeded':
        raise CachePublicationError('Cache publication requires accepted success')
    state = A._root(settings.state_dir)
    root = A._root(published['root'])
    if (state != A._root(scope.state_root) or root == state or not root.is_relative_to(state)
            or root.is_relative_to(A._root(scope.runtime_root))):
        raise CachePublicationError('Cache publication roots are outside canonical state')
    path = root / 'manifest.json'
    if (str(path) != task['accepted_manifest_ref'] or str(path) != published['path']
            or published['sha256'] != task['accepted_manifest_sha256']):
        raise CachePublicationError('Cache manifest is not the accepted task version')
    manifest, raw = A._read_json(path, root)
    A._manifest_data(manifest)
    if (_hash(raw) != published['sha256'] or manifest['identity'] != A._identity(scope)
            or manifest['input_fingerprint'] != task['input_fingerprint']):
        raise CachePublicationError('Accepted cache identity or fingerprint changed')
    for entry in manifest['files']:
        if A._file(root, entry['path']) != entry:
            raise CachePublicationError('Accepted cache bytes changed')
    snapshot = A._root(scope.snapshot_root)
    frozen, _ = A._read_json(snapshot / 'snapshot.json', snapshot)
    if not isinstance(frozen, dict) or type(frozen.get('version')) is not int or frozen['version'] != 1:
        raise CachePublicationError('Frozen cache baseline is malformed')
    files = A._inventory(frozen.get('files'))
    if frozen.get('type') != 'execution-inputs' or frozen.get('fingerprint') != A._sha(A._json(files)):
        raise CachePublicationError('Frozen cache baseline is invalid')
    return state, root, manifest, {entry['path']: entry for entry in files}


def _graph(data):
    if not isinstance(data, dict) or set(data) != {'version', 'nodes', 'edges', 'postings'}:
        raise CachePublicationError('Graph schema is invalid')
    if type(data['version']) is not int or data['version'] < 0:
        raise CachePublicationError('Graph version is invalid')
    if any(not isinstance(data[key], dict) for key in ('nodes', 'edges', 'postings')):
        raise CachePublicationError('Graph inventories are invalid')
    graph = SG.Graph(deepcopy(data))
    aliases = {}
    for identifier, node in graph.nodes.items():
        if (not isinstance(node, dict) or node.get('id') != identifier or node.get('kind') not in {'role', 'duty', 'skill'}
                or not isinstance(node.get('name'), str) or not node['name'].strip()
                or not isinstance(node.get('aliases'), list) or not isinstance(node.get('sources'), list)
                or not identifier.startswith(node['kind'] + ':')):
            raise CachePublicationError('Graph node identity is malformed')
        for value in node['aliases'] + node['sources']:
            if not isinstance(value, str) or not value:
                raise CachePublicationError('Graph node provenance is invalid')
        for name in [node['name'], *node['aliases']]:
            key = (node['kind'], SG.norm(name))
            if key in aliases and aliases[key] != identifier:
                raise CachePublicationError('Graph aliases identify multiple nodes')
            aliases[key] = identifier
    for key, posting in graph.postings.items():
        if (not isinstance(key, str) or not isinstance(posting, dict)
                or not isinstance(posting.get('role'), str) or not posting['role']
                or (posting.get('fp') is not None and not isinstance(posting['fp'], str))):
            raise CachePublicationError('Graph posting identity is malformed')
    for key, edge in graph.edges.items():
        if (not isinstance(edge, dict) or edge.get('src') not in graph.nodes or edge.get('dst') not in graph.nodes
                or key != edge['src'] + '>' + edge['dst'] or not isinstance(edge.get('postings'), list)
                or not edge['postings'] or any(not isinstance(p, str) or p not in graph.postings for p in edge['postings'])):
            raise CachePublicationError('Graph support edge is malformed')
        if type(edge.get('weight')) is not int or edge['weight'] != len(set(edge['postings'])):
            raise CachePublicationError('Graph support weight is invalid')
        kinds = (graph.nodes[edge['src']]['kind'], graph.nodes[edge['dst']]['kind'])
        if kinds not in {('role', 'duty'), ('duty', 'skill')}:
            raise CachePublicationError('Graph edge violates role/duty/skill topology')
        for posting in edge['postings']:
            role = 'role:' + graph.postings[posting]['role']
            if kinds[0] == 'role' and edge['src'] != role:
                raise CachePublicationError('Graph support belongs to another role')
            if kinds[0] == 'duty' and posting not in graph.edges.get(role + '>' + edge['src'], {}).get('postings', []):
                raise CachePublicationError('Graph skill support has no matching posting duty')
    return graph


def _view(graph, posting):
    if posting not in graph.postings:
        return None
    edges = sorted((edge['src'], edge['dst']) for edge in graph.edges.values() if posting in edge['postings'])
    return {'posting': graph.postings[posting], 'edges': edges}


def _merge_graph(base, incoming, current, allowed):
    changed = {key for key in set(base.postings) | set(incoming.postings) if _view(base, key) != _view(incoming, key)}
    if changed - allowed:
        raise CachePublicationError('Graph changes are not grounded in this receipt assigned JD')
    conflicts = [key for key in sorted(changed) if _view(current, key) not in (_view(base, key), _view(incoming, key))]
    pending = {key for key in changed - set(conflicts) if _view(current, key) != _view(incoming, key)}
    result = _graph(current.to_dict())
    # Check aliases before removing any support, including collisions with an
    # unrelated current posting. Never infer candidate ownership from a node.
    index = {(node['kind'], SG.norm(name)): identifier for identifier, node in result.nodes.items()
             for name in [node['name'], *node['aliases']]}
    needed = {value for edge in incoming.edges.values() if pending.intersection(edge['postings'])
              for value in (edge['src'], edge['dst'])}
    for posting in pending:
        if posting in incoming.postings:
            needed.add('role:' + incoming.postings[posting]['role'])
    for identifier in needed:
        if identifier not in incoming.nodes:
            raise CachePublicationError('Changed posting has no matching role node')
        node = incoming.nodes[identifier]
        old = result.nodes.get(identifier)
        if old and old['kind'] != node['kind']:
            raise CachePublicationError('Graph node kind changed')
        if node['kind'] == 'skill':
            if not old and identifier != SG.Graph.node_id('skill', node['name']):
                raise CachePublicationError('New skill identifier does not match its technology name')
            # Skill aliases participate directly in owned_with_evidence. A new
            # spelling must never turn unrelated personal prose into ownership.
            known = set(old.get('aliases', [])) if old else set()
            permitted = {SG.norm(name) for name in known}
            permitted.add(SG.norm(node['name']))
            if any(SG.norm(alias) not in permitted for alias in node['aliases']):
                raise CachePublicationError('Unproved skill aliases cannot expand candidate ownership')
        for name in [node['name'], *node['aliases']]:
            other = index.get((node['kind'], SG.norm(name)))
            if other is not None and other != identifier:
                raise CachePublicationError('Graph node alias conflicts with canonical identity')
        if old and node['kind'] != 'role':
            previous = {SG.norm(name) for name in [old['name'], *old['aliases']]}
            if not previous.intersection(SG.norm(name) for name in [node['name'], *node['aliases']]):
                raise CachePublicationError('Graph node identifier was repurposed')
    for node in result.nodes.values():
        node['sources'] = sorted(set(node['sources']) - pending)
    for posting in pending:
        result.retract(posting)
        result.postings.pop(posting, None)
    for identifier in sorted(needed):
        node = incoming.nodes[identifier]
        target = result.nodes.setdefault(identifier, {'id': identifier, 'kind': node['kind'], 'name': node['name'],
            'aliases': [], 'category': node.get('category', ''), 'sources': []})
        target['aliases'] = sorted(set(target['aliases']) | set(node['aliases']))
        target['sources'] = sorted(set(target['sources']) | (set(node['sources']) & pending))
    for posting in sorted(pending):
        if posting in incoming.postings:
            result.postings[posting] = deepcopy(incoming.postings[posting])
    for edge in incoming.edges.values():
        for posting in sorted(pending.intersection(edge['postings'])):
            result.link(edge['src'], edge['dst'], posting)
            for identifier in (edge['src'], edge['dst']):
                result.nodes[identifier]['sources'] = sorted(set(result.nodes[identifier]['sources']) | {posting})
    for edge in result.edges.values():
        edge['postings'] = sorted(set(edge['postings']))
        edge['weight'] = len(edge['postings'])
    return result, sorted(changed), conflicts


def _allowed_postings(conn, scope, root, manifest):
    from jobagent.execution.publication import _assigned_jd
    allowed = set()
    if scope.job_id is None:
        return allowed
    for entry in manifest['files']:
        if entry['path'].startswith('outputs/') and entry['path'].endswith('/jd.json'):
            jd = _json(root, entry['path'])
            _assigned_jd(conn, scope.job_id, jd)
            allowed.add(SG.jd_key(jd))
    return allowed


def _plan_files(state, root, manifest, baseline):
    groups = {}
    excluded = []
    for entry in manifest['files']:
        path = entry['path']
        allowed = ((path.startswith('state/companies/') and len(PurePosixPath(path).parts) == 3
                    and PurePosixPath(path).suffix in {'.json', '.md'})
                   or (path.startswith('state/github/') and PurePosixPath(path).suffix == '.json'))
        if not allowed:
            if path.startswith('state/') and path != 'state/skills/graph.json':
                excluded.append(path)
            continue
        if baseline.get(path, {}).get('sha256') == entry['sha256']:
            continue
        relative = path.removeprefix('state/')
        group = str(PurePosixPath(relative).with_suffix('')) if path.startswith('state/companies/') else relative
        groups.setdefault(group, []).append({'path': relative, 'source': path,
            'before': baseline.get(path, {}).get('sha256'), 'after': entry['sha256']})
    # A research document is a pair. Refuse a changed singleton rather than
    # quietly mixing one accepted representation with another global version.
    paths = {entry['path']: entry for entry in manifest['files']}
    for key, entries in list(groups.items()):
        if not key.startswith('companies/'):
            continue
        for suffix in ('.json', '.md'):
            path = 'state/' + key + suffix
            if path not in paths:
                raise CachePublicationError('Research cache pair is not fully receipt-bound')
            if not any(item['source'] == path for item in entries):
                entries.append({'path': key + suffix, 'source': path,
                    'before': baseline.get(path, {}).get('sha256'), 'after': paths[path]['sha256']})
    return groups, sorted(excluded)


def _repo(value):
    if not isinstance(value, dict) or type(value.get('owned')) is not bool:
        return None
    name, url = value.get('full_name'), value.get('url')
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', name) or not isinstance(url, str):
        return None
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or parsed.netloc != 'github.com' or parsed.query or parsed.fragment
            or parsed.path.strip('/').casefold() != name.casefold()):
        return None
    return name.casefold(), value['owned']


def _github_evidence(scope, root, manifest, baseline):
    frozen, accepted, users = {}, {}, set()
    template = 'data/templates/resume.tex'
    if template in baseline:
        if A._file(scope.snapshot_root, template) != baseline[template]:
            raise CachePublicationError('Frozen GitHub identity changed')
        text = _bytes(scope.snapshot_root, template).decode('utf-8')
        users = {name.casefold() for name in re.findall(r'github\.com/([A-Za-z0-9-]+)(?=[}\s)])', text)}
    for path, entry in baseline.items():
        if path.startswith('state/github/') and path.endswith('.json'):
            if A._file(scope.snapshot_root, path) != entry:
                raise CachePublicationError('Frozen repository provenance changed')
            data = _json(scope.snapshot_root, path)
            for value in data.get('repos', []) if isinstance(data, dict) and 'repos' in data else [data]:
                item = _repo(value)
                if item:
                    if item[0] in frozen and frozen[item[0]] != item[1]:
                        raise CachePublicationError('Frozen repository ownership is ambiguous')
                    frozen[item[0]] = item[1]
    for entry in manifest['files']:
        path = entry['path']
        if path.startswith('state/github/') and path.endswith('.json'):
            data = _json(root, path)
            if isinstance(data, dict) and isinstance(data.get('repos'), list):
                for value in data['repos']:
                    item = _repo(value)
                    if item and ((item[0] in frozen and frozen[item[0]] == item[1])
                                 or (item[1] is True and item[0].split('/')[0] in users)):
                        accepted[item[0]] = item[1]
    return frozen, accepted


def _audit_group(conn, scope, key, entries, root, frozen_repos, accepted_repos):
    for item in entries:
        A._no_credentials(root, item['source'])
    if key.startswith('companies/'):
        from jobagent.tools import company_queue as CQ, referrals
        from jobagent.tools.jobqueue import employer_key
        from jobagent.tools.research import CompanyProfile, render_md, usable_profile
        parsed = next(item for item in entries if item['source'].endswith('.json'))
        markdown = next(item for item in entries if item['source'].endswith('.md'))
        try:
            profile = CompanyProfile.model_validate(_json(root, parsed['source']))
            valid = usable_profile(profile) and _bytes(root, markdown['source']).decode('utf-8') == render_md(profile)
            owner = (store._company(conn, store._row(conn, 'jobs', scope.job_id)) if scope.job_id is not None
                     else store._row(conn, 'companies', scope.company_id))
            if owner is None:
                valid = False
            else:
                keys = CQ._alias_keys(owner['company']) | {referrals.company_key(owner['company']),
                                                          referrals.company_key(employer_key(owner['company']))}
                resolved = CQ.resolve_company(conn, profile.name)
                valid = (valid and referrals.company_key(profile.name) in keys
                         and referrals.company_key(PurePosixPath(key).name) in keys
                         and (resolved is None or resolved['id'] == owner['id']))
        except (ValueError, UnicodeError):
            valid = False
        return None if valid else 'research JSON/Markdown, cache filename and assigned employer do not identify one supported profile'
    data = _json(root, entries[0]['source'])
    rows = data.get('repos') if isinstance(data, dict) and 'repos' in data else [data]
    if not isinstance(rows, list):
        return 'repository cache inventory is malformed'
    for value in rows:
        item = _repo(value)
        if item is None or (item[0] in frozen_repos and frozen_repos[item[0]] != item[1]):
            return 'repository ownership classification changed or is malformed'
        if accepted_repos.get(item[0]) != item[1] and frozen_repos.get(item[0]) != item[1]:
            return 'repository ownership/contribution has no frozen or official inventory provenance'
    return None


def publish_caches(conn, scope, published, settings) -> dict:
    """Merge audited accepted cache changes while preserving newer global work.

    Args:
        conn: Canonical coordinator SQLite connection, outside a write transaction.
        scope: Successful accepted attempt with verified descendant shutdown.
        published: Immutable receipt version returned by artifacts.publish_receipt.
        settings: Canonical state settings; candidate data is never written.

    Returns:
        Published cache paths, preserved conflicts, graph update details, ignored
        ownership/vector files and whether this receipt was already processed.

    Raises:
        CachePublicationError: Identity, bytes, graph or replay intent is invalid.
    """
    state, root, manifest, baseline = _validated(conn, scope, published, settings)
    marker = 'execution-cache:' + scope.attempt_id + ':' + str(scope.token)
    lock_root = state / 'executions'
    _mkdir(lock_root)
    lock = os.open(lock_root / 'cache-publish.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        done = conn.execute('SELECT value FROM kv WHERE key=?', (marker,)).fetchone()
        if done:
            body = json.loads(done[0])
            if body.get('sha256') != published['sha256']:
                raise CachePublicationError('Cache completion marker names another manifest')
            return {**body['result'], 'idempotent': True}
        journal = lock_root / 'cache-publications'
        _mkdir(journal)
        intent_path = journal / (scope.attempt_id + '-t' + str(scope.token) + '.json')
        groups, excluded = _plan_files(state, root, manifest, baseline)
        frozen_repos, accepted_repos = _github_evidence(scope, root, manifest, baseline)
        identity = {'identity': A._identity(scope), 'sha256': published['sha256'], 'groups': groups}
        if intent_path.exists():
            intent, _ = A._read_json(intent_path, journal)
            if any(intent.get(key) != value for key, value in identity.items()):
                raise CachePublicationError('Cache replay intent identity changed')
        else:
            intent = {'version': 1, **identity, 'completed': [], 'conflicts': []}
            _atomic(intent_path, A._json(intent))
        result = {'published': [], 'conflicts': list(intent['conflicts']), 'graph': {'changed_postings': [], 'updated': False},
                  'excluded': excluded, 'idempotent': False}
        for key, entries in groups.items():
            if key in intent['completed']:
                result['published'].extend(item['path'] for item in entries)
                continue
            if any(item.get('group') == key for item in intent['conflicts']):
                continue
            invalid = _audit_group(conn, scope, key, entries, root, frozen_repos, accepted_repos)
            if invalid or any(_current(state, item['path']) not in {item['before'], item['after']} for item in entries):
                conflict = {'group': key, 'reason': invalid or 'canonical cache changed since the frozen baseline'}
                intent['conflicts'].append(conflict)
                result['conflicts'].append(conflict)
                _atomic(intent_path, A._json(intent))
                continue
            for item in entries:
                if _current(state, item['path']) != item['after']:
                    _atomic(state / item['path'], _bytes(root, item['source']))
            if any(_current(state, item['path']) != item['after'] for item in entries):
                raise CachePublicationError('Research/cache group was not completely published')
            intent['completed'].append(key)
            _atomic(intent_path, A._json(intent))
            result['published'].extend(item['path'] for item in entries)
        graph_path = 'state/skills/graph.json'
        if any(item['path'] == graph_path for item in manifest['files']):
            incoming = _graph(_json(root, graph_path))
            if graph_path in baseline:
                if A._file(scope.snapshot_root, graph_path) != baseline[graph_path]:
                    raise CachePublicationError('Frozen graph baseline changed')
                base = _graph(_json(scope.snapshot_root, graph_path))
            else:
                base = SG.Graph()
            allowed = _allowed_postings(conn, scope, root, manifest)
            _mkdir(state / 'skills')
            with SG.locked(settings):
                current = _graph(_json(state, 'skills/graph.json')) if (state / 'skills/graph.json').exists() else SG.Graph()
                merged, changed, conflicts = _merge_graph(base, incoming, current, allowed)
                before = current.content_hash()
                updated = False
                if merged.content_hash() != before:
                    updated = SG.save(merged, marker, before, settings)
                if updated:
                    for name in ('graph.json', 'history.jsonl'):
                        _fsync(state / 'skills' / name)
                    _fsync(state / 'skills')
                result['graph'] = {'changed_postings': changed, 'updated': updated}
                result['conflicts'].extend({'posting': key, 'reason': 'canonical posting changed since the frozen baseline'} for key in conflicts)
        with store._atomic(conn):
            A._ownership(conn, scope, publish=True)
            conn.execute('INSERT INTO kv(key,value) VALUES(?,?)', (marker, json.dumps({'sha256': published['sha256'], 'result': result}, sort_keys=True)))
        return result
    finally:
        os.close(lock)
