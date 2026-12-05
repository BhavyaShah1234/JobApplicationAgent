"""Host-only execution supervisor; the HTTP service records intents and launches nothing."""

from dataclasses import asdict, replace
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import time
from uuid import uuid4

from jobagent.execution import admission, artifacts, context, runtime, scheduling, store
from jobagent.execution import PROTOCOL
from jobagent.execution.group import read_private, write_private


def _sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def available_memory_mb():
    """Read current available host memory, never treating an absent reading as zero use."""
    for line in Path('/proc/meminfo').read_text().splitlines():
        if line.startswith('MemAvailable:'):
            return int(line.split()[1]) // 1024
    raise runtime.RuntimeUnavailable('Host available memory is not reported')


class Supervisor:
    """Own canonical dispatch, process lifetimes and stopped artifact acceptance."""

    def __init__(self, settings, *, image_id=None, native_release=None, key_files=(), validation=False, log=print):
        """Bind trusted deployment paths; dashboard bodies cannot select these values.

        Args:
            settings: Canonical state/data/output settings.
            image_id: Immutable installed image SHA-256 for container workers.
            native_release: Immutable provisioned native release.json path.
            key_files: Optional private per-group provider key files.
            validation: Explicitly enable modes before their acceptance report.
            log: Host operator log, never provider credentials.
        """
        self.settings, self.log = settings, log
        self.state = settings.state_dir.resolve()
        self.root = self.state / 'executions'
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.image_id, self.validation = image_id, validation
        package = Path(__file__).resolve().parent.parent
        self.runtime_fingerprint = _sha({str(path.relative_to(package)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(package.rglob('*')) if path.is_file() and '__pycache__' not in path.parts
            and path.suffix != '.pyc'})
        if image_id is not None and not re.fullmatch(r'sha256:[0-9a-f]{64}', image_id):
            raise ValueError('Container workers require an immutable image SHA-256')
        self.native = read_private(Path(native_release)) if native_release else None
        if self.native:
            release_root = Path(native_release).resolve().parent
            inventory = release_root / self.native['inventory']
            if (inventory.parent != release_root or inventory.is_symlink()
                    or hashlib.sha256(inventory.read_bytes()).hexdigest() != self.native['inventory_sha256']):
                raise ValueError('Native release inventory changed')
            for relative, digest in json.loads(inventory.read_text()).items():
                path = release_root / relative
                if not path.resolve().is_relative_to(release_root) or path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                    raise ValueError('Native release bytes changed')
        self.keys = []
        for value in key_files:
            path = Path(value)
            if path.is_symlink() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077:
                raise ValueError('Provider key file must be owned and private')
            raw = path.read_text().strip()
            if not raw or len(raw) > 4096 or any(c.isspace() for c in raw):
                raise ValueError('Provider key file is invalid')
            self.keys.append(raw)
        self.backends = {}
        if image_id:
            self.backends['container'] = True
        if self.native:
            if not Path(self.native['python']).is_file():
                raise ValueError('Provisioned native interpreter is unavailable')
            if hashlib.sha256(Path(self.native['python']).read_bytes()).hexdigest() != self.native['python_sha256']:
                raise ValueError('Native interpreter bytes changed')
            self.backends['process'] = True
        if not self.backends:
            raise ValueError('Configure at least one verified runtime backend')
        self.active, self.cursor = None, None
        self.verified = False

    def verify_backends(self):
        """Check protocol/import provenance before advertising a runtime as available."""
        probe = ('import json,jobagent.execution.group as g;from pathlib import Path;'
                 'print(json.dumps({"protocol":g.PROTOCOL,"origin":str(Path(g.__file__).resolve())}))')
        commands = {}
        if self.image_id:
            commands['container'] = ['docker', 'run', '--rm', '--network', 'none', '--memory', '256m',
                '--entrypoint', 'python', self.image_id, '-I', '-c', probe]
        if self.native:
            commands['process'] = [self.native['python'], '-I', '-c', probe]
        for name, command in commands.items():
            try:
                result = subprocess.run(command, capture_output=True, text=True, timeout=30)
                data = json.loads(result.stdout) if result.returncode == 0 else {}
                valid = data.get('protocol') == PROTOCOL and Path(data.get('origin', '')).name == 'group.py'
                if name == 'process':
                    valid = valid and Path(data['origin']).is_relative_to(Path(self.native['python']).parent.parent)
                self.backends[name] = bool(valid)
            except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
                self.backends[name] = False
        if not any(self.backends.values()):
            raise runtime.RuntimeUnavailable('No configured runtime passed its installed protocol check')
        self.verified = True

    def connect(self):
        """Initialize coordinator-owned additive schema outside worker processes."""
        from jobagent.tools import queue_ingest, company_skill_context
        conn = queue_ingest.connect(self.settings)
        store.ensure_schema(conn)
        company_skill_context.ensure_schema(conn)
        return conn

    def capabilities(self):
        """Renew a short capability lease; it is not itself proof of acceptance."""
        accepted = {}
        acceptance = self.root / 'acceptance.json'
        if acceptance.is_file():
            report = read_private(acceptance)
            if (report.get('runtime_fingerprint') == self.runtime_fingerprint and report.get('image_id') == self.image_id
                    and report.get('native_revision') == (self.native.get('revision') if self.native else None)
                    and report.get('protocol') == PROTOCOL):
                accepted = report.get('modes', {})
        modes = {mode: {'implemented': True, 'validated': accepted.get(mode) is True,
                       'enabled': self.validation or accepted.get(mode) is True,
                       'reason': 'Private validation; acceptance is pending.' if self.validation and not accepted.get(mode) else ''}
                 for mode in store.MODES}
        write_private(self.root / 'capabilities.json', {'version': 1, 'available': self.verified and any(v['enabled'] for v in modes.values()),
            'valid_until': time.time() + 15, 'reason': 'Host supervisor is available.', 'modes': modes,
            'backends': {name: {'available': self.verified and self.backends.get(name) is True, 'detail': 'Verified installed runtime' if self.backends.get(name) else 'Unavailable or not provisioned'}
                         for name in store.BACKENDS}})

    def _execution_root(self, execution_id):
        return self.root / execution_id

    def _snapshot(self, run):
        root = self._execution_root(run['id'])
        snapshot = root / 'inputs'
        if not root.exists():
            initializing = Path(tempfile.mkdtemp(prefix='.initializing-', dir=self.root))
            from jobagent.config import config_dir, CONCERN
            sources = {'data': self.settings.data_dir.resolve()}
            config = config_dir().resolve()
            trusted = [self.settings.data_dir.resolve(), self.state]
            if config.is_dir():
                sources['config'] = config
                trusted.append(config)
            for name in ('companies', 'github', 'skills'):
                folder = self.state / name
                if folder.is_dir():
                    sources['state/' + name] = folder
            contacts = Path.cwd() / 'asu_contacts.csv'
            data_contacts = self.settings.data_dir / 'asu_contacts.csv'
            if data_contacts.is_symlink() and data_contacts.is_file():
                contacts = data_contacts.resolve()
            if (not data_contacts.exists() or data_contacts.is_symlink()) and contacts.is_file():
                sources['data/asu_contacts.csv'] = contacts
                trusted.append(contacts.parent)
            frozen = artifacts.snapshot_inputs(initializing / 'inputs', sources, trusted_roots=trusted)
            write_private(initializing / 'execution.json', {'version': 1, 'request': run['request'],
                'snapshot_fingerprint': frozen['fingerprint'], 'image_id': self.image_id,
                'native_revision': self.native.get('revision') if self.native else None,
                'runtime_fingerprint': self.runtime_fingerprint,
                'validation': self.validation, 'canonical_data_root': str(self.settings.data_dir.resolve()),
                'pacing': {'max_per_company': self.settings.pacing_max_per_company,
                           'window_days': self.settings.pacing_window_days},
                'environment': {name.upper(): str(getattr(self.settings, name))
                                for name in {key for names in CONCERN.values() for key in names}},
                'timezone': self.settings.timezone})
            # Both frozen bytes and their exact policy become visible together;
            # restart never reconstructs an old execution from current settings.
            os.rename(initializing, root)
        record = read_private(root / 'execution.json')
        if record['request'] != run['request']:
            raise artifacts.ArtifactError('Frozen execution request changed')
        return snapshot, record

    def _backend(self, run, snapshot):
        if run['backend'] == 'container':
            if not self.image_id:
                raise runtime.RuntimeUnavailable('Container backend is not configured')
            return runtime.ContainerBackend(self.image_id, self.state, snapshot)
        if not self.native:
            raise runtime.RuntimeUnavailable('Native backend is not configured')
        return runtime.ProcessBackend(Path(self.native['python']), self.state)

    def _seed(self, conn, run, snapshot_record):
        """Create bounded phase tasks; immutable dependencies authorize each handoff."""
        scope = run['request']['scope']
        root_fingerprint = snapshot_record['snapshot_fingerprint']
        pacing_policy = store._pacing_policy(snapshot_record['pacing'])
        if run['requested_state'] == 'running':
            # Readiness checks are advisory; claim_task rechecks and reserves
            # pacing under BEGIN IMMEDIATE. A paced, unadmitted candidate must
            # not consume the opening limit and starve a later employer.
            unadmitted = "state='pending' AND job_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM execution_admissions a WHERE a.execution_id=execution_tasks.execution_id AND a.job_id=execution_tasks.job_id)"
            admissions = conn.execute('SELECT COUNT(*) FROM execution_admissions WHERE execution_id=?', (run['id'],)).fetchone()[0]
            if admissions >= run['opening_limit']:
                with conn:
                    conn.execute(f"UPDATE execution_tasks SET state='cancelled',note='Opening limit filled by other openings' WHERE execution_id=? AND {unadmitted}", (run['id'],))
            paused = 0
            for pending in conn.execute("SELECT t.id AS task_id,j.* FROM execution_tasks t JOIN jobs j ON j.id=t.job_id WHERE t.execution_id=? AND t.state='pending' AND NOT EXISTS (SELECT 1 FROM execution_admissions a WHERE a.execution_id=t.execution_id AND a.job_id=t.job_id)", (run['id'],)).fetchall():
                candidate = store.get_task(conn, pending['task_id'])
                allowed = store._policy_allows(conn, run, candidate, 'coordinator-readiness')
                if not allowed and store._policy_allows(conn, run, candidate, 'coordinator-readiness', already_running=True):
                    # only the company's pause stands in the way: the opening keeps its place and waits, without
                    # using up the opening limit while others can be worked
                    paused += 1
                    continue
                if allowed and store._pacing_allows(conn, dict(pending), pacing_policy, time.time()):
                    continue
                note = 'Company pacing deferred new admission' if allowed else 'No longer admissible: removed, cancelled, protected, held or not queued'
                with conn:
                    conn.execute("UPDATE execution_tasks SET state='cancelled',note=? WHERE id=? AND state='pending'", (note, pending['task_id']))
            if 'job_ids' not in scope:
                query = "SELECT r.id,r.company_id FROM queue_requests r JOIN companies c ON c.id=r.company_id WHERE r.status='pending' AND c.paused=0 AND c.status!='removed'"
                args = []
                if 'company_ids' in scope:
                    query += ' AND c.id IN (' + ','.join('?' for _ in scope['company_ids']) + ')'
                    args = scope['company_ids']
                for work in conn.execute(query + ' ORDER BY r.id', args).fetchall():
                    store.add_task(conn, run['id'], 'discovery', company_id=work['company_id'], discovery_request_id=work['id'], input_fingerprint=root_fingerprint)
            from jobagent.tools import jobqueue
            jobs = list(jobqueue.pending(conn))
            selected = conn.execute("SELECT COUNT(DISTINCT t.job_id) FROM execution_tasks t WHERE t.execution_id=? AND t.job_id IS NOT NULL AND (t.state!='cancelled' OR EXISTS (SELECT 1 FROM execution_admissions a WHERE a.execution_id=t.execution_id AND a.job_id=t.job_id))", (run['id'],)).fetchone()[0]
            selected -= paused
            for job in jobs:
                if selected >= run['opening_limit']:
                    break
                if not store._in_scope(conn, run, job_id=job['id']):
                    continue
                if not store._pacing_allows(conn, dict(job), pacing_policy, time.time()):
                    continue
                kind = 'full' if run['mode'] in {'single', 'multi-container'} else 'prepare'
                candidate = {'id': None, 'kind': kind, 'job_id': job['id'], 'company_id': None,
                             'group_id': None, 'discovery_request_id': None}
                if not store._policy_allows(conn, run, candidate, 'coordinator-readiness'):
                    continue
                if conn.execute('SELECT 1 FROM execution_tasks WHERE execution_id=? AND job_id=?', (run['id'], job['id'])).fetchone():
                    continue
                store.add_task(conn, run['id'], kind, job_id=job['id'], input_fingerprint=root_fingerprint)
                selected += 1
        if run['mode'] in {'single', 'multi-container'} or run['requested_state'] not in {'running', 'draining'}:
            return
        previous = conn.execute("SELECT * FROM execution_tasks WHERE execution_id=? AND state='succeeded'", (run['id'],)).fetchall()
        for row in previous:
            next_kind = 'documents' if row['kind'] == 'prepare' and run['through_stage'] != 'scrape' else 'apply' if row['kind'] == 'documents' and run['through_stage'] == 'apply' else None
            if next_kind:
                store.add_task(conn, run['id'], next_kind, job_id=row['job_id'], depends_on=[row['id']],
                    input_fingerprint=_sha({'snapshot': root_fingerprint, 'predecessor': row['accepted_manifest_sha256']}))

    def _groups(self, conn, run, backend, snapshot):
        result = []
        frozen = read_private(self._execution_root(run['id']) / 'execution.json')
        for layout in scheduling.layouts(run['mode'], run['replicas']):
            row = conn.execute('SELECT * FROM execution_groups WHERE execution_id=? AND group_key=? ORDER BY generation DESC LIMIT 1', (run['id'], layout['key'])).fetchone()
            if row is None or row['state'] == 'stopped':
                if run['requested_state'] not in {'running', 'draining'}:
                    continue
                if run['requested_state'] == 'draining' and not conn.execute("""SELECT 1 FROM execution_tasks t
                    JOIN execution_admissions a ON a.execution_id=t.execution_id AND a.job_id=t.job_id
                    WHERE t.execution_id=? AND t.state NOT IN ('succeeded','failed','cancelled') LIMIT 1""", (run['id'],)).fetchone():
                    continue
                if available_memory_mb() < scheduling.HOST_HEADROOM_MB + scheduling.IDLE_MEMORY_MB:
                    continue
                group = store.reserve_group(conn, run['id'], layout['key'], scheduling.IDLE_MEMORY_MB)
                root = self._execution_root(run['id']) / 'groups' / group['id']
                root.mkdir(parents=True, mode=0o700)
                manifest = root / 'group.json'
                write_private(manifest, {'version': 1, 'group_id': group['id'], 'generation': group['generation'],
                    'group_root': str(root), 'state_root': str(self.state)})
                env = {**frozen['environment'], 'TIMEZONE': frozen['timezone'], 'PYTHONUNBUFFERED': '1', 'LANG': 'C.UTF-8'}
                # Secrets are inherited by name in runtime commands; never put
                # their values in manifests, process arguments or dashboard DTOs.
                index = int(layout['key'].rsplit('-', 1)[1]) - 1
                key = self.keys[index % len(self.keys)] if self.keys else self.settings.openai_api_key.get_secret_value()
                env.update(OPENAI_API_KEY=key, OPENAI_BASE_URL=frozen['environment'].get('OPENAI_BASE_URL', self.settings.openai_base_url),
                           VAULT_KEY=self.settings.vault_key.get_secret_value())
                ref = backend.start_group(group['id'], group['generation'], manifest, group['reserved_mb'], environment=env)
                store.attach_group_identity(conn, group['id'], group['generation'], ref.identity)
                write_private(root / 'runtime.json', {'version': 1, **asdict(ref)})
                observed = backend.inspect(ref)
                self._observe(conn, run, group, observed)
                if not observed.bounded or observed.memory_bytes != group['reserved_mb'] * 1024**2:
                    raise runtime.RuntimeUnavailable('Group did not acquire its reserved enclosing limit')
                ref = replace(ref, cgroup=observed.cgroup or ref.cgroup)
                write_private(root / 'runtime.json', {'version': 1, **asdict(ref)})
                store.confirm_group_running(conn, group['id'], group['generation'], ref.identity)
                group = dict(conn.execute('SELECT * FROM execution_groups WHERE id=?', (group['id'],)).fetchone())
            else:
                group = dict(row)
                root = self._execution_root(run['id']) / 'groups' / group['id']
                path = root / 'runtime.json'
                if path.is_file():
                    ref_data = read_private(path)
                    ref = runtime.RuntimeRef(**{k: v for k, v in ref_data.items() if k != 'version'})
                else:
                    # Recovery adopts only an existing fully verified identity.
                    # An absent/late launch never frees its reservation.
                    ref = backend.recover(group['id'], group['generation'])
                    store.attach_group_identity(conn, group['id'], group['generation'], ref.identity)
                    write_private(path, {'version': 1, **asdict(ref)})
                observed = backend.inspect(ref)
                self._observe(conn, run, group, observed)
                if not observed.bounded:
                    raise runtime.RuntimeUnavailable('Owned group unexpectedly stopped; reconcile before redispatch')
                if observed.memory_bytes != group['reserved_mb'] * 1024**2:
                    raise runtime.RuntimeUnavailable('Owned runtime memory cap differs from its durable reservation')
                if group['state'] == 'reserved':
                    group = store.confirm_group_running(conn, group['id'], group['generation'], ref.identity)
            pinned = replace(ref, cgroup=observed.cgroup or ref.cgroup)
            result.append({**group, 'root': root, 'ref': pinned, 'observed': observed})
        return result

    def _observe(self, conn, run, group, observed):
        """Retain actual enclosing-kernel counters, never invent missing measurements."""
        peak = cpu = read = written = None
        previous = conn.execute('SELECT oom_killed FROM execution_group_observations WHERE group_id=?',
                                (group['id'],)).fetchone()
        oom = bool(observed.oom_killed or (previous and previous[0]))
        if observed.cgroup:
            root = runtime._CGROUP_ROOT / observed.cgroup.lstrip('/')
            try:
                events = dict(line.split() for line in (root / 'memory.events').read_text().splitlines())
                oom = oom or int(events['oom_kill']) > 0
            except (OSError, ValueError, KeyError):
                pass
            try:
                peak = int((root / 'memory.peak').read_text().strip())
                counters = dict(line.split() for line in (root / 'cpu.stat').read_text().splitlines())
                cpu = int(counters['usage_usec'])
                lines = (root / 'io.stat').read_text().splitlines()
                read = written = 0
                for line in lines:
                    values = dict(value.split('=', 1) for value in line.split()[1:])
                    read += int(values.get('rbytes', 0)); written += int(values.get('wbytes', 0))
            except (OSError, ValueError, KeyError):
                # Partial counters retain their observed values; absent counters
                # remain null, never zero utilization or a claimed efficiency.
                pass
        values = {'group_id': group['id'], 'observed_at': time.time(), 'memory_bytes': observed.observed_bytes,
                  'peak_memory_bytes': peak, 'cpu_usage_usec': cpu, 'io_read_bytes': read,
                  'io_write_bytes': written, 'oom_killed': int(oom)}
        with conn:
            conn.execute('''INSERT INTO execution_group_observations VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(group_id) DO UPDATE SET observed_at=excluded.observed_at,memory_bytes=excluded.memory_bytes,
                peak_memory_bytes=excluded.peak_memory_bytes,cpu_usage_usec=excluded.cpu_usage_usec,
                io_read_bytes=excluded.io_read_bytes,io_write_bytes=excluded.io_write_bytes,oom_killed=excluded.oom_killed''', tuple(values.values()))
        path = self._execution_root(run['id']) / 'runtime-metrics.jsonl'
        descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            os.write(descriptor, (json.dumps(values) + '\n').encode())
        finally:
            os.close(descriptor)

    def _resize(self, conn, backend, group, amount):
        if amount == group['reserved_mb']:
            return group
        if amount < group['reserved_mb']:
            observed = backend.inspect(group['ref'])
            if observed.observed_bytes is None:
                return group
            # Cgroup accounting includes residual cache. Keep a verified finite
            # cap above current use instead of failing or crediting unfreed RAM.
            minimum = ((observed.observed_bytes // 1024**2 + 127) // 64) * 64
            amount = min(group['reserved_mb'], max(amount, minimum))
            if amount == group['reserved_mb']:
                return group
        operation = str(uuid4())
        pending = store.reserve_group_capacity(conn, group['id'], group['generation'], amount,
            expected_revision=group['capacity_revision'], operation_id=operation)
        status = backend.resize(group['ref'], amount)
        if not status.bounded or status.memory_bytes != amount * 1024**2:
            raise runtime.RuntimeUnavailable('Group resize limit was not established')
        confirmed = store.confirm_group_capacity(conn, group['id'], group['generation'], amount, group['ref'].identity,
            capacity_revision=pending['capacity_revision'], operation_id=operation)
        return {**group, **confirmed, 'ref': status.ref, 'observed': status}

    def _scope(self, run, task, attempt, group, snapshot):
        root = self._execution_root(run['id']) / 'attempts' / attempt['id']
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
        return context.Scope(run['id'], task['id'], attempt['id'], attempt['token'], group['id'], group['generation'],
            task['kind'], self.state, root, snapshot, self.settings.outputs_dir.resolve(), task['job_id'], task['company_id'])

    def _dispatch(self, conn, run, backend, groups, snapshot, frozen):
        tasks = [dict(row) for row in conn.execute('SELECT t.*,j.company_id AS owner_company FROM execution_tasks t LEFT JOIN jobs j ON j.id=t.job_id WHERE t.execution_id=? ORDER BY t.rowid', (run['id'],))]
        # A held task whose runtime is proved stopped occupies no slot: the opening and its locks stay held in the store.
        stopped = {row[0] for row in conn.execute("""SELECT t.id FROM execution_tasks t JOIN execution_attempts a ON a.id=t.current_attempt_id
            WHERE t.execution_id=? AND t.state IN ('orphaned','reconciliation_required') AND a.stopped_at IS NOT NULL""", (run['id'],))}
        tasks = [task for task in tasks if task['id'] not in stopped]
        for task in tasks:
            task['company_id'] = task['company_id'] or task['owner_company']
            task['ready'] = task['state'] == 'pending' and not conn.execute("SELECT 1 FROM execution_dependencies d JOIN execution_tasks p ON p.id=d.prerequisite_id WHERE d.task_id=? AND (p.state!='succeeded' OR p.accepted_manifest_ref IS NULL)", (task['id'],)).fetchone()
            if task['ready'] and not store._policy_allows(conn, run, task, 'coordinator-readiness'):
                task['ready'] = False
        plan = scheduling.plan_dispatch(run['mode'], run['replicas'], tasks, groups,
            through=run['through_stage'], mem_available_mb=available_memory_mb(), last_company_id=self.cursor)
        self.cursor = plan.get('last_company_id', self.cursor)
        # Lowering is verified before releasing its reservation; planned shrinks
        # cannot fund an increase in this same advisory plan.
        updated = {group['group_key']: group for group in groups}
        for key, amount in plan['memory_mb'].items():
            if key in updated:
                updated[key] = self._resize(conn, backend, updated[key], amount)
        for item in plan['dispatch']:
            group = updated[item['group_key']]
            task = store.get_task(conn, item['task_id'])
            # Claim by the selected kind alone can choose another pending row;
            # only dispatch the actual atomically returned identity below.
            attempt = store.claim_task(conn, run['id'], group['group_key'] + ':' + item['slot'], kinds=[task['kind']],
                group_id=group['id'], lease_seconds=120, pacing=frozen['pacing'], task_id=item['task_id'])
            if attempt is None:
                continue
            task = store.get_task(conn, attempt['task_id'])
            scope = self._scope(run, task, attempt, group, snapshot)
            dependencies = [row[0] for row in conn.execute('SELECT p.accepted_manifest_ref FROM execution_dependencies d JOIN execution_tasks p ON p.id=d.prerequisite_id WHERE d.task_id=?', (task['id'],))]
            artifacts.prepare_attempt(scope, snapshot, accepted_inputs=dependencies)
            scope_path = scope.runtime_root / 'scope.json'
            write_private(scope_path, {'version': 1, **{k: str(v) if isinstance(v, Path) else v for k, v in asdict(scope).items()}})
            descriptor = scope.runtime_root / 'command.json'
            write_private(descriptor, {'version': 1, 'scope_file': str(scope_path), 'request': run['request'],
                'input_fingerprint': task['input_fingerprint'],
                'native_tools': self.native['tools'] if run['backend'] == 'process' else None})
            store.start_attempt(conn, attempt['id'], attempt['token'], group['ref'].identity)
            if task['kind'] == 'discovery':
                with conn:
                    conn.execute("UPDATE queue_requests SET status='running',note='managed discovery' WHERE id=? AND status='pending'", (task['discovery_request_id'],))
            write_private(group['root'] / 'commands' / (attempt['id'] + '.json'), {'version': 1, 'descriptor': str(descriptor)})
        with conn:
            conn.execute("UPDATE execution_tasks SET waiting_reason='' WHERE execution_id=? AND state='pending'", (run['id'],))
            for blocked in plan['blocked']:
                conn.execute("UPDATE execution_tasks SET waiting_reason=? WHERE id=? AND state='pending'", (blocked['reason'], blocked['task_id']))
            conn.execute("""UPDATE execution_tasks SET waiting_reason='company is paused' WHERE execution_id=? AND state='pending'
                AND job_id IN (SELECT j.id FROM jobs j JOIN companies c ON c.id=j.company_id WHERE c.paused=1)
                AND NOT EXISTS (SELECT 1 FROM execution_admissions a WHERE a.execution_id=execution_tasks.execution_id
                                AND a.job_id=execution_tasks.job_id)""", (run['id'],))
        return plan

    def _release_stopped(self, conn, attempt):
        permits = conn.execute("SELECT * FROM execution_permits WHERE attempt_id=? AND state='held' ORDER BY parent_id IS NULL", (attempt['id'],)).fetchall()
        # A successful result keeps its named locks (the account above all) until it is published: if publication is
        # refused afterwards, the hold still owns them and nothing has to be taken back from a later worker.
        unpublished = attempt['state'] in {'awaiting_acceptance', 'succeeded'}
        for permit in permits:
            if unpublished and permit['resource'] not in store.RESOURCE_LIMITS:
                continue
            try:
                store.release_resource(conn, permit['id'], attempt['id'], attempt['token'])
            except store.Conflict:
                # Named remote locks intentionally survive uncertain actions.
                if permit['resource'] in store.RESOURCE_LIMITS:
                    raise

    def _record_discovery(self, conn, task, *, succeeded, note):
        if task['kind'] != 'discovery':
            return
        from jobagent.tools import company_queue
        with conn:
            conn.execute("UPDATE queue_requests SET status=?,note=?,updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=? AND status!='cancelled'",
                ('done' if succeeded else 'failed', note[:400], task['discovery_request_id']))
            company_queue.mark_discovery(conn, task['company_id'], 'done' if succeeded else 'failed', note[:400])

    def _release_published(self, conn, attempt_id):
        """Release the named locks a successful attempt kept until its publication was settled."""
        attempt = store.get_attempt(conn, attempt_id)
        if attempt['reconciliation_required']:
            return                                  # a hold keeps its locks until it is reconciled
        for permit in conn.execute("SELECT * FROM execution_permits WHERE attempt_id=? AND state='held' ORDER BY parent_id IS NULL", (attempt_id,)).fetchall():
            store.release_resource(conn, permit['id'], attempt['id'], attempt['token'])

    def _committed(self, conn, scope, published) -> bool:
        return store.canonical_commit(conn, scope.job_id, scope.attempt_id, scope.token, published['sha256'])

    def _complete_publication(self, conn, scope, published):
        """Finalize each accepted result once; replay only interrupted publication work."""
        from jobagent.execution.publication import finalize
        from jobagent.execution.learning import publish_learning
        from jobagent.execution.cache_publish import publish_caches
        from jobagent.execution.company_skill_context import ContextPublicationError, publish_company_context
        path = self._execution_root(scope.execution_id) / 'accepted' / (scope.attempt_id + '.json')
        expected = {'version': 1, 'task_id': scope.task_id, 'token': scope.token,
                    'manifest_sha256': published['sha256']}
        if path.is_file():
            old = read_private(path)
            if {key: old.get(key) for key in expected} != expected:
                raise artifacts.ArtifactError('Accepted publication acknowledgment changed')
            # a refusal record is never read as a publication: only the canonical record frees what it left
            if 'refused' not in old or self._committed(conn, scope, published):
                self._release_published(conn, scope.attempt_id)
            return
        final = finalize(conn, scope, published, self.settings)
        if self._committed(conn, scope, published):
            self._release_published(conn, scope.attempt_id)     # the account is free from the canonical commit on
        caches = publish_caches(conn, scope, published, self.settings)
        learning = publish_learning(conn, scope, published, self.settings)
        try:
            company_context = publish_company_context(conn, scope, published, self.settings)
        except (ContextPublicationError, sqlite3.Error) as exc:
            # Demand summaries are advisory. Existing publication/cache checks
            # above still enforce artifact identity and every accepted byte.
            company_context = {'recorded': False, 'error': type(exc).__name__, 'note': str(exc)[:400]}
            self.log('company skills: accepted application retained; advisory context not recorded ('
                     + type(exc).__name__ + ')')
        write_private(path, {**expected, 'final': final, 'caches': caches, 'learning': learning,
                             'company_context': company_context})
        self._release_published(conn, scope.attempt_id)

    def _collect(self, conn, run, groups, snapshot):
        """Accept only receipts followed by the native descendant-stop acknowledgment."""
        for group in groups:
            rows = conn.execute('SELECT a.* FROM execution_attempts a JOIN execution_tasks t ON t.id=a.task_id WHERE t.execution_id=? AND a.group_id=? AND a.stopped_at IS NULL', (run['id'], group['id'])).fetchall()
            for row in rows:
                attempt = dict(row)
                task = store.get_task(conn, attempt['task_id'])
                completed = group['root'] / 'completed' / (attempt['id'] + '.json')
                if not completed.exists():
                    if not (group['root'] / 'commands' / (attempt['id'] + '.json')).is_file():
                        # A dead coordinator may have claimed/prepared a phase
                        # before dispatch. Stop/reconcile the enclosing scope;
                        # do not renew a nonexistent worker indefinitely.
                        raise runtime.RuntimeUnavailable('Owned attempt has no durable dispatch command')
                    if not store.heartbeat(conn, attempt['id'], attempt['token'], lease_seconds=120):
                        raise runtime.RuntimeUnavailable('Attempt heartbeat lost; stop its enclosing group')
                    continue
                acknowledgment = read_private(completed, group['root'])
                if (acknowledgment.get('attempt_id') != attempt['id'] or acknowledgment.get('token') != attempt['token']
                        or acknowledgment.get('group_id') != group['id'] or acknowledgment.get('generation') != group['generation']
                        or acknowledgment.get('stopped') is not True):
                    raise runtime.RuntimeUnavailable('Attempt did not prove complete descendant shutdown')
                scope = self._scope(run, task, attempt, group, snapshot)
                receipt = scope.runtime_root / 'receipt.json'
                if acknowledgment.get('exit_code') != 0 or not receipt.is_file():
                    note = 'Native phase failed; see its private worker log'
                    # A deferred phase is not an accepted receipt. Retain its
                    # stopped/failure evidence and make the queue reason clear.
                    if acknowledgment.get('exit_code') == 4:
                        try:
                            result = read_private(scope.private_outputs / 'execution-phase-result.json', scope.runtime_root)
                            if (result.get('version') == 1 and result.get('task_id') == task['id']
                                    and result.get('attempt_id') == attempt['id'] and result.get('kind') == task['kind']
                                    and result.get('code') == 4 and result.get('state') == 'queued'):
                                note = 'Company reservation/pacing deferred this opening; it remains queued.'
                        except (OSError, ValueError):
                            pass  # Missing/malformed diagnostics cannot become successful publication.
                    store.finish_attempt(conn, attempt['id'], attempt['token'], outcome='failed', note=note)
                    stopped = store.acknowledge_stopped(conn, attempt['id'], attempt['token'], group['ref'].identity,
                        evidence=str(completed))
                    self._release_stopped(conn, stopped)
                    self._record_discovery(conn, task, succeeded=False, note='Managed discovery failed; see worker log')
                    continue
                checked = artifacts.validate_receipt(scope, receipt, expected_fingerprint=task['input_fingerprint'])
                if attempt['state'] == 'awaiting_acceptance':
                    if (attempt['receipt_ref'], attempt['receipt_sha256']) != (checked['path'], checked['sha256']):
                        raise artifacts.ArtifactError('Retained result receipt changed after coordinator interruption')
                else:
                    store.finish_attempt(conn, attempt['id'], attempt['token'], outcome='succeeded',
                        receipt_ref=checked['path'], receipt_sha256=checked['sha256'])
                stopped = store.acknowledge_stopped(conn, attempt['id'], attempt['token'], group['ref'].identity, evidence=str(completed))
                self._release_stopped(conn, stopped)
                published = artifacts.publish_receipt(conn, scope, receipt, expected_fingerprint=task['input_fingerprint'],
                    publish_root=self._execution_root(run['id']) / 'versions')
                store.accept_manifest(conn, attempt['id'], attempt['token'], published['path'], published['sha256'])
                self._complete_publication(conn, scope, published)
                self._record_discovery(conn, task, succeeded=True, note='Native discovery completed; immutable receipt accepted')

    def _replay_acceptance(self, conn, run, snapshot):
        """Repair coordinator death between successful stop, acceptance and publication."""
        rows = conn.execute("SELECT t.* FROM execution_tasks t JOIN execution_attempts a ON a.id=t.current_attempt_id WHERE t.execution_id=? AND a.stopped_at IS NOT NULL AND t.state IN ('awaiting_acceptance','succeeded')", (run['id'],)).fetchall()
        for row in rows:
            task = dict(row)
            attempt = store.get_attempt(conn, task['current_attempt_id'])
            group = dict(conn.execute('SELECT * FROM execution_groups WHERE id=?', (attempt['group_id'],)).fetchone())
            scope = self._scope(run, task, attempt, group, snapshot)
            if run['requested_state'] == 'cancelled':
                self._settle_cancelled(conn, scope, task, attempt)
                continue
            if task['state'] == 'awaiting_acceptance':
                published = artifacts.publish_receipt(conn, scope, attempt['receipt_ref'], expected_fingerprint=task['input_fingerprint'],
                    publish_root=self._execution_root(run['id']) / 'versions')
                store.accept_manifest(conn, attempt['id'], attempt['token'], published['path'], published['sha256'])
            else:
                published = self._accepted_version(task)
            self._complete_publication(conn, scope, published)

    def _accepted_version(self, task):
        path = Path(task['accepted_manifest_ref'])
        return {'root': str(path.parent), 'path': str(path), 'sha256': task['accepted_manifest_sha256'],
                'manifest': json.loads(path.read_text())}

    def _settle_cancelled(self, conn, scope, task, attempt):
        """Under cancel, finish publishing what was already accepted; settle durably whatever cannot be.

        A result that is wrong or no longer permitted is refused once and for all. Other operating-system and database
        errors say nothing about the result: they are raised, so the cancel is tried again.
        """
        path = self._execution_root(scope.execution_id) / 'accepted' / (scope.attempt_id + '.json')
        try:
            if path.is_file():
                old = read_private(path)
                if old.get('task_id') == task['id'] and old.get('token') == attempt['token']:
                    # settled earlier; a refusal record frees nothing unless the canonical record exists
                    if 'refused' not in old or self._committed(conn, scope, {'sha256': task['accepted_manifest_sha256']}):
                        self._release_published(conn, attempt['id'])
                    return
            if task['state'] == 'awaiting_acceptance':
                raise artifacts.ArtifactError('The result had not been accepted when cancel was requested')
            self._complete_publication(conn, scope, self._accepted_version(task))
        except (ValueError, FileNotFoundError, NotADirectoryError) as exc:
            note = f'Not published under cancel: {type(exc).__name__}: {str(exc)[:300]}'
            held = store.refuse_publication(conn, attempt['id'], attempt['token'], note=note)
            write_private(path, {'version': 1, 'task_id': task['id'], 'token': attempt['token'],
                                 'manifest_sha256': task['accepted_manifest_sha256'], 'refused': type(exc).__name__, 'held': held})
            self._record_discovery(conn, task, succeeded=False, note='Managed result refused under cancel')
            self.log(f"cancel: {task['kind']} result refused ({type(exc).__name__})"
                     + ('; the application needs reconciliation' if held else ''))

    def _stop_groups(self, conn, run, backend):
        """Stop exact enclosing runtimes before acknowledging interrupted attempts."""
        for row in conn.execute("SELECT * FROM execution_groups WHERE execution_id=? AND state!='stopped'", (run['id'],)).fetchall():
            group = dict(row)
            root = self._execution_root(run['id']) / 'groups' / group['id']
            path = root / 'runtime.json'
            if path.is_file():
                data = read_private(path)
                ref = runtime.RuntimeRef(**{k: v for k, v in data.items() if k != 'version'})
            else:
                ref = backend.recover(group['id'], group['generation'])
                store.attach_group_identity(conn, group['id'], group['generation'], ref.identity)
                write_private(path, {'version': 1, **asdict(ref)})
            store.request_group_stop(conn, group['id'], group['generation'])
            observed = backend.stop(ref)
            self._observe(conn, run, group, observed)
            if not observed.stopped:
                raise runtime.RuntimeUnavailable('Complete group shutdown was not established')
            attempts = conn.execute('SELECT * FROM execution_attempts WHERE group_id=? AND stopped_at IS NULL', (group['id'],)).fetchall()
            for attempt in attempts:
                if attempt['state'] in {'claimed', 'running'}:
                    store.finish_attempt(conn, attempt['id'], attempt['token'], outcome='failed', note='Enclosing runtime stopped before acceptance')
                stopped = store.acknowledge_stopped(conn, attempt['id'], attempt['token'], ref.identity,
                    evidence='Kernel-enforced enclosing scope confirmed stopped')
                self._release_stopped(conn, stopped)
                if run['backend'] == 'process':
                    from jobagent.execution.temp_space import cleanup
                    scratch = self._execution_root(run['id']) / 'attempts' / attempt['id']
                    try:
                        cleanup(scratch, attempt['id'], attempt['token'], backend='process')
                    except (OSError, ValueError, RuntimeError):
                        self.log('Stopped attempt scratch was retained because its ownership could not be verified')
            store.confirm_group_stopped(conn, group['id'], group['generation'], ref.identity)

    def _idle_result(self, conn, run):
        rows = [dict(row) for row in conn.execute('SELECT t.*,a.stopped_at FROM execution_tasks t LEFT JOIN execution_attempts a ON a.id=t.current_attempt_id WHERE t.execution_id=?', (run['id'],))]
        active = any(row['current_attempt_id'] and row['stopped_at'] is None for row in rows)
        held = any(row['state'] in {'orphaned', 'reconciliation_required'} for row in rows)
        # an explicit cancel closes a run once nothing is running, leaving unresolved openings held
        closing = run['requested_state'] == 'cancelled' and not active
        if held and not closing:
            return 'blocked'
        if active:
            return None
        if held:
            with conn:
                conn.execute("""UPDATE execution_tasks SET state='failed',note='Stopped without a remote action; closed by cancel'
                    WHERE execution_id=? AND state='orphaned'""", (run['id'],))
        if run['requested_state'] == 'paused':
            return 'paused'
        if run['requested_state'] in {'draining', 'cancelled'}:
            # Cancel only tasks that never acquired physical ownership. Jobs
            # stay queued and all task history remains attached to this run.
            with conn:
                sql = "UPDATE execution_tasks SET state='cancelled',note='No new admission after drain/cancel' WHERE execution_id=? AND state='pending'"
                if run['requested_state'] == 'draining':
                    sql += ' AND (job_id IS NULL OR job_id NOT IN (SELECT job_id FROM execution_admissions WHERE execution_id=?))'
                    conn.execute(sql, (run['id'], run['id']))
                else:
                    conn.execute(sql, (run['id'],))
            if run['requested_state'] == 'draining' and conn.execute("SELECT 1 FROM execution_tasks WHERE execution_id=? AND state='pending' LIMIT 1", (run['id'],)).fetchone():
                return 'waiting'
            return 'drained' if run['requested_state'] == 'draining' else 'cancelled'
        if not rows:
            return 'completed'
        if any(row['state'] in {'pending', 'awaiting_acceptance'} for row in rows):
            return 'waiting'
        return 'failed' if any(row['state'] == 'failed' for row in rows) else 'completed'

    def run_once(self, conn, run):
        """Advance one supervised observation without sleeping inside DB transactions."""
        snapshot, frozen = self._snapshot(run)
        backend = self._backend(run, snapshot)
        if run['requested_state'] == 'cancelled':
            # stop first: a publication that cannot be replayed must never leave a cancelled run's workers running
            self._stop_groups(conn, run, backend)
        self._replay_acceptance(conn, run, snapshot)
        if run['requested_state'] != 'cancelled' and conn.execute("SELECT 1 FROM execution_groups WHERE execution_id=? AND (state='stopping' OR capacity_pending=1) LIMIT 1", (run['id'],)).fetchone():
            self._stop_groups(conn, run, backend)
            store.set_observed_state(conn, run['id'], 'blocked')
            write_private(self.root / 'blocked' / (run['id'] + '.json'), {'version': 1,
                'revision': run['revision'], 'reason': 'Interrupted runtime operation reconciled by complete stop'})
            return
        if run['requested_state'] != 'cancelled':
            if run['requested_state'] in {'running', 'draining'}:
                self._seed(conn, run, frozen)
            groups = self._groups(conn, run, backend, snapshot)
            self._collect(conn, run, groups, snapshot)
            if run['requested_state'] in {'running', 'draining'}:
                # Acceptance above may have made the next phase eligible.
                self._seed(conn, run, frozen)
                self._dispatch(conn, run, backend, groups, snapshot, frozen)
        outcome = self._idle_result(conn, run)
        if outcome in store.TERMINAL:
            self._stop_groups(conn, run, backend)
        store.set_observed_state(conn, run['id'], outcome or ('draining' if run['requested_state'] == 'draining' else 'running'))

    def serve(self, *, once=False):
        """Actuate one durable execution at a time while preserving legacy Single admission."""
        import fcntl
        with (self.root / 'supervisor.lock').open('a') as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise admission.ExecutionBusy('Another host supervisor owns this state') from None
            conn = self.connect()
            failures = 0                                    # consecutive failed attempts to carry out a cancel
            try:
                self.verify_backends()
                while True:
                    self.capabilities()
                    row = conn.execute("SELECT id FROM execution_runs WHERE observed_state NOT IN ('completed','failed','cancelled','drained') ORDER BY created_at LIMIT 1").fetchone()
                    if row:
                        run = store.get_execution(conn, row['id'])
                        try:
                            # Held across this whole active execution. Releasing
                            # between ticks would permit unsafe legacy entry.
                            with admission.lease(self.state, supervisor=True):
                                while True:
                                    self.capabilities()
                                    run = store.get_execution(conn, run['id'])
                                    if run['observed_state'] in store.TERMINAL:
                                        break
                                    blocked = self.root / 'blocked' / (run['id'] + '.json')
                                    # A marker waits for the next command. A cancel is the last command there can be, and
                                    # stopping is safe to repeat, so it is retried (more slowly each time) instead.
                                    cancelling = run['requested_state'] == 'cancelled'
                                    if (not cancelling and blocked.is_file()
                                            and read_private(blocked).get('revision') == run['revision']):
                                        if once:
                                            return
                                        time.sleep(1)
                                        continue
                                    try:
                                        self.run_once(conn, run)
                                        failures = 0
                                    except (runtime.RuntimeUnavailable, artifacts.ArtifactError, store.Conflict, context.ManagedContextError) as exc:
                                        self.log('Execution blocked: ' + type(exc).__name__ + '; retained ownership requires reconciliation')
                                        try:
                                            self._stop_groups(conn, run, self._backend(run, self._execution_root(run['id']) / 'inputs'))
                                        except (runtime.RuntimeUnavailable, store.Conflict, OSError, ValueError):
                                            # Unknown launch/stop outcomes retain
                                            # their complete durable reservation.
                                            pass
                                        store.set_observed_state(conn, run['id'], 'blocked')
                                        write_private(blocked, {'version': 1, 'revision': run['revision'], 'reason': type(exc).__name__})
                                        # A failed actuation never frees capacity
                                        # or starts another attempt speculatively.
                                        if once:
                                            return
                                        failures = failures + 1 if cancelling else 0
                                        time.sleep(min(60, 2 ** max(1, failures)))
                                        continue
                                    if once:
                                        return
                                    time.sleep(.5)
                        except admission.ExecutionBusy:
                            self.log('Waiting for the legacy Single runner to finish')
                    if once:
                        return
                    time.sleep(1)
            finally:
                conn.close()
                # Invalidate rather than leave a briefly live control lease.
                (self.root / 'capabilities.json').unlink(missing_ok=True)
