"""Supervisor-owned, bounded local runtimes for opt-in execution groups.

The dashboard never imports a Docker client or supplies commands to this module.
Only the host supervisor constructs these adapters from its trusted release
configuration. A reservation must exist before launch or an increase; callers
release it only after inspecting the resulting limit or complete shutdown.
"""

from dataclasses import dataclass, replace
import hashlib
import os
from pathlib import Path
import re
import subprocess
from typing import Callable
from uuid import UUID

_CGROUP_ROOT = Path('/sys/fs/cgroup')
_PROC_ROOT = Path('/proc')


class RuntimeUnavailable(RuntimeError):
    """Runtime state cannot be established; existing reservations must be held."""


class RuntimeIdentityChanged(RuntimeUnavailable):
    """A name now refers to a different runtime incarnation."""


@dataclass(frozen=True)
class RuntimeRef:
    """Stable identity of one supervisor-owned runtime incarnation."""

    backend: str
    name: str
    identity: str
    group_id: str
    generation: int
    cgroup: str | None = None


@dataclass(frozen=True)
class RuntimeStatus:
    """Observed lifecycle and limits; unavailable usage is never reported as zero."""

    ref: RuntimeRef
    running: bool
    stopped: bool
    memory_bytes: int | None
    swap_bytes: int | None
    observed_bytes: int | None
    oom_killed: bool
    cgroup: str | None

    @property
    def bounded(self) -> bool:
        """Whether the observed live scope has finite RAM and no additional swap."""
        return self.running and type(self.memory_bytes) is int and self.memory_bytes > 0 and self.swap_bytes == 0


def _mib(value):
    if type(value) is not int or not 64 <= value <= 8192:
        raise ValueError('Group memory must be an integer number of MiB between 64 and 8192')
    return value * 1024 * 1024


def _name(group_id, generation):
    identifier = UUID(str(group_id)).hex
    if type(generation) is not int or not 1 <= generation <= 999999:
        raise ValueError('Invalid runtime generation')
    return f'jobagent31-{identifier}-g{generation}'


def _validate_ref(ref, backend):
    suffix = '.service' if backend == 'process' else ''
    length = 32 if backend == 'process' else 64
    try:
        valid = (isinstance(ref, RuntimeRef) and ref.backend == backend
                 and ref.name == _name(ref.group_id, ref.generation) + suffix
                 and isinstance(ref.identity, str)
                 and re.fullmatch('[0-9a-f]{' + str(length) + '}', ref.identity))
    except (ValueError, TypeError, AttributeError):
        valid = False
    if not valid:
        raise RuntimeIdentityChanged('Invalid runtime ownership reference')
    if backend == 'process' and ref.cgroup:
        prefix = f'/user.slice/user-{os.getuid()}.slice/user@{os.getuid()}.service/'
        if (not isinstance(ref.cgroup, str) or not ref.cgroup.startswith(prefix) or '..' in Path(ref.cgroup).parts
                or Path(ref.cgroup).name != ref.name):
            raise RuntimeIdentityChanged('Invalid native cgroup ownership reference')
    if backend == 'container' and ref.cgroup:
        if (not isinstance(ref.cgroup, str) or not ref.cgroup.startswith('/') or '..' in Path(ref.cgroup).parts
                or not any(part in (ref.identity, f'docker-{ref.identity}.scope') for part in Path(ref.cgroup).parts)):
            raise RuntimeIdentityChanged('Invalid container cgroup ownership reference')


def _worker_environment(environment):
    if not isinstance(environment, dict) or any(
            not isinstance(key, str) or not re.fullmatch(r'[A-Z][A-Z0-9_]*', key)
            or not isinstance(value, str) or '\0' in value for key, value in environment.items()):
        raise ValueError('Worker environment must contain valid names and string values')
    return {**os.environ, **environment}


def _command(runner, args, *, env=None, timeout=30, missing=False):
    try:
        result = runner(args, env=env, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeUnavailable(f'{args[0]} runtime operation unavailable ({type(exc).__name__})') from None
    if result.returncode and not missing:
        # Runtime errors can include supplied environment values. Do not expose
        # command output or the environment in dashboard exceptions/logs.
        raise RuntimeUnavailable(f'{args[0]} runtime operation exited {result.returncode}')
    return result


def _group_memory(path):
    if not path or not path.startswith('/') or '..' in Path(path).parts:
        raise RuntimeUnavailable('Runtime did not expose a valid cgroup')
    root = _CGROUP_ROOT / path.lstrip('/')
    try:
        limit = (root / 'memory.max').read_text().strip()
        swap = (root / 'memory.swap.max').read_text().strip()
        current = int((root / 'memory.current').read_text().strip())
        events = [line.split() for line in (root / 'cgroup.events').read_text().splitlines()]
        populated = [fields[1] for fields in events if len(fields) == 2 and fields[0] == 'populated']
        if len(populated) != 1 or populated[0] not in ('0', '1'):
            raise ValueError('missing populated state')
        limit = None if limit == 'max' else int(limit)
        swap = None if swap == 'max' else int(swap)
        if (limit is not None and limit <= 0) or (swap is not None and swap < 0) or current < 0:
            raise ValueError('invalid cgroup memory value')
    except (OSError, ValueError):
        raise RuntimeUnavailable('Runtime cgroup memory limits are not readable') from None
    return limit, swap, current, populated[0] == '1'


def _manifest(path, state_root):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(state_root):
        raise ValueError('Group manifest must be an owned file inside the managed state directory')
    return str(path.resolve())


class ContainerBackend:
    """Launch immutable images without a Docker socket inside the dashboard."""

    def __init__(self, image_id: str, state_root: Path, snapshot_root: Path,
                 *, runner: Callable = subprocess.run):
        """Bind the adapter to a trusted image digest and private directories.

        Args:
            image_id: Immutable local Docker image SHA-256 identifier.
            state_root: Managed state directory, mounted at the same absolute path.
            snapshot_root: Frozen inputs below state_root, mounted read-only.
            runner: Command transport, injectable for local unit tests.
        """
        if not re.fullmatch(r'sha256:[0-9a-f]{64}', image_id):
            raise ValueError('An immutable image ID is required')
        self.image_id, self.runner = image_id, runner
        self.state_root, self.snapshot_root = state_root.resolve(), snapshot_root.resolve()
        if self.state_root == Path('/') or not self.state_root.is_dir():
            raise ValueError('A private managed state directory is required')
        if not self.snapshot_root.is_dir() or not self.snapshot_root.is_relative_to(self.state_root):
            raise ValueError('Frozen inputs must be inside managed state')
        if ':' in str(self.state_root):
            raise ValueError('Docker bind paths cannot contain a colon')

    def start_group(self, group_id: str, generation: int, manifest: Path,
                    memory_mib: int, *, environment: dict[str, str]) -> RuntimeRef:
        """Launch a reserved group; secrets are passed by environment name only.

        Args:
            group_id: Durable group UUID.
            generation: Increasing group incarnation.
            manifest: Validated supervisor-owned manifest below managed state.
            memory_mib: Previously reserved enclosing limit, including overhead.
            environment: Trusted worker environment, never a dashboard body.

        Returns:
            Runtime identity requiring inspection before task dispatch.
        """
        name, amount = _name(group_id, generation), _mib(memory_mib)
        manifest = _manifest(manifest, self.state_root)
        args = ['docker', 'run', '-d', '--init', '--name', name,
                '--label', 'jobagent.managed=step31', '--label', f'jobagent.group={group_id}',
                '--label', f'jobagent.generation={generation}', '--restart', 'no',
                '--network', 'host', '--read-only', '--cap-drop', 'ALL',
                '--security-opt', 'no-new-privileges', '--pids-limit', '512',
                '--shm-size', '512m', '--memory', str(amount), '--memory-swap', str(amount),
                '--user', f'{os.getuid()}:{os.getgid()}',
                '--tmpfs', '/tmp:rw,exec,nosuid,nodev,size=512m,mode=1777',
                '-v', f'{self.state_root}:{self.state_root}:rw',
                '-v', f'{self.snapshot_root}:{self.snapshot_root}:ro']
        env = _worker_environment(environment)
        for key in environment:
            args.extend(['-e', key])
        args.extend(['--entrypoint', 'python', self.image_id,
                     '-I', '-m', 'jobagent.execution.group', '--manifest', manifest])
        output = _command(self.runner, args, env=env, timeout=45).stdout
        identifier = output.strip() if isinstance(output, str) else ''
        if not re.fullmatch(r'[0-9a-f]{64}', identifier):
            # The container may exist. The caller must reconcile the reserved
            # deterministic name instead of releasing capacity on this error.
            raise RuntimeUnavailable('Docker launch did not return a verified container identity')
        return RuntimeRef('container', name, identifier, group_id, generation)

    def recover(self, group_id: str, generation: int) -> RuntimeRef:
        """Adopt an existing deterministic-name runtime after an uncertain launch.

        Args:
            group_id: Reserved durable group UUID.
            generation: Reserved incarnation, never a newly invented generation.

        Returns:
            Fully inspected immutable container identity with its current cgroup.

        Raises:
            RuntimeUnavailable: Missing, unowned or unknown state. Absence after
                a timed-out daemon request is not proof that creation cannot finish
                later, so this method never releases a reservation by returning None.
        """
        import json
        name = _name(group_id, generation)
        result = _command(self.runner, ['docker', 'inspect', '--type', 'container', name])
        try:
            rows = json.loads(result.stdout)
            if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
                raise ValueError('Ambiguous recovery metadata')
            identifier = rows[0]['Id']
            ref = RuntimeRef('container', name, identifier, group_id, generation)
            _validate_ref(ref, 'container')
        except (ValueError, KeyError, TypeError):
            raise RuntimeUnavailable('Container recovery identity is incomplete') from None
        status = self.inspect(ref)
        return replace(ref, cgroup=status.cgroup)

    def inspect(self, ref: RuntimeRef) -> RuntimeStatus:
        """Read a known container and its actual host cgroup, failing closed.

        Args:
            ref: Previously returned immutable runtime identity.

        Returns:
            Lifecycle, kernel-enforced limits and current memory use.
        """
        import json
        _validate_ref(ref, 'container')
        result = _command(self.runner, ['docker', 'inspect', '--type', 'container', ref.identity])
        try:
            payload = json.loads(result.stdout)
            if not isinstance(payload, list) or len(payload) != 1 or not isinstance(payload[0], dict):
                raise RuntimeUnavailable('Container inspection did not identify exactly one runtime')
            data = payload[0]
            labels, config, state = data['Config']['Labels'], data['HostConfig'], data['State']
            if (data['Id'] != ref.identity or data['Name'].lstrip('/') != ref.name or data['Image'] != self.image_id
                    or labels.get('jobagent.managed') != 'step31'
                    or labels.get('jobagent.group') != ref.group_id
                    or labels.get('jobagent.generation') != str(ref.generation)):
                raise RuntimeIdentityChanged('Container identity/ownership does not match its reservation')
            if config['RestartPolicy']['Name'] not in ('', 'no'):
                raise RuntimeUnavailable('Automatic container restarts are not allowed')
            if (any(type(state[key]) is not bool for key in ('Running', 'OOMKilled', 'Restarting', 'Paused', 'Dead'))
                    or type(state['Pid']) is not int or state['Pid'] < 0
                    or any(type(config[key]) is not int for key in ('Memory', 'MemorySwap'))):
                raise RuntimeUnavailable('Container runtime metadata has invalid types')
            if state['Restarting'] or state['Paused'] or state['Dead']:
                raise RuntimeUnavailable('Container lifecycle is not stable')
            if not state['Running']:
                if state['Status'] not in ('created', 'exited') or state['Pid'] != 0:
                    raise RuntimeUnavailable('Container shutdown state is not established')
                if ref.cgroup:
                    root = _CGROUP_ROOT / ref.cgroup.lstrip('/')
                    if root.exists() and _group_memory(ref.cgroup)[3]:
                        raise RuntimeUnavailable('Stopped container still contains processes')
                return RuntimeStatus(ref, False, True, config['Memory'],
                                     max(0, config['MemorySwap'] - config['Memory']),
                                     None, bool(state['OOMKilled']), None)
            pid = int(state['Pid'])
            if state['Status'] != 'running' or not pid:
                raise RuntimeUnavailable('Container running state is inconsistent')
            cgroup = next(line.split(':', 2)[2] for line in (_PROC_ROOT / str(pid) / 'cgroup').read_text().splitlines()
                          if line.startswith('0::'))
            if ref.identity not in cgroup:
                raise RuntimeIdentityChanged('Container PID is not in its expected host cgroup')
            pinned = replace(ref, cgroup=cgroup)
            _validate_ref(pinned, 'container')
            if ref.cgroup and ref.cgroup != cgroup:
                raise RuntimeIdentityChanged('Container cgroup changed')
            limit, swap, current, populated = _group_memory(cgroup)
            if limit != config['Memory'] or config['MemorySwap'] != config['Memory'] or not populated:
                raise RuntimeUnavailable('Docker and kernel memory limits do not agree')
            return RuntimeStatus(ref, True, False, limit, swap, current, bool(state['OOMKilled']), cgroup)
        except (KeyError, IndexError, ValueError, TypeError, AttributeError, StopIteration, OSError):
            raise RuntimeUnavailable('Container runtime metadata is incomplete') from None

    def resize(self, ref: RuntimeRef, memory_mib: int) -> RuntimeStatus:
        """Apply a pre-reserved increase or safe reduction, then inspect it.

        Args:
            ref: Exact owned container.
            memory_mib: New enclosing MiB limit.

        Returns:
            Verified runtime status; callers release capacity only afterward.
        """
        amount = _mib(memory_mib)
        before = self.inspect(ref)
        if not before.running or before.observed_bytes is None or before.observed_bytes > amount:
            raise RuntimeUnavailable('Cannot lower/resize a stopped or over-limit group')
        _command(self.runner, ['docker', 'update', '--memory', str(amount), '--memory-swap', str(amount), ref.identity])
        after = self.inspect(replace(ref, cgroup=before.cgroup or ref.cgroup))
        if after.memory_bytes != amount or after.swap_bytes != 0:
            raise RuntimeUnavailable('Container memory update was not verified')
        return after

    def stop(self, ref: RuntimeRef) -> RuntimeStatus:
        """Stop the exact owned group and confirm that it cannot auto-restart.

        Args:
            ref: Exact owned container.

        Returns:
            Confirmed stopped status, retained before removal/release.
        """
        before = self.inspect(ref)
        if before.running:
            _command(self.runner, ['docker', 'stop', '--time', '8', ref.identity], timeout=15)
        after = self.inspect(replace(ref, cgroup=before.cgroup or ref.cgroup))
        if not after.stopped:
            raise RuntimeUnavailable('Container shutdown is not confirmed')
        return after


class ProcessBackend:
    """Run native groups under user-systemd memory and process-tree ownership."""

    def __init__(self, python: Path, state_root: Path, *, runner: Callable = subprocess.run):
        """Use a provisioned immutable native release, never the checkout's Python.

        Args:
            python: Interpreter in the trusted native release environment.
            state_root: Private managed state directory.
            runner: Command transport for tests.
        """
        # Resolving a venv's python symlink would select its base interpreter
        # and silently lose the immutable release's installed packages.
        self.python, self.state_root, self.runner = python.absolute(), state_root.resolve(), runner
        if not self.python.is_file() or not os.access(self.python, os.X_OK):
            raise ValueError('A provisioned native Python interpreter is required')
        if self.state_root == Path('/') or not self.state_root.is_dir():
            raise ValueError('A private managed state directory is required')

    def _description(self, group_id, generation):
        release = hashlib.sha256((str(self.python) + '\0' + str(self.state_root)).encode()).hexdigest()
        return f'Jobagent step31 {group_id} g{generation} release-{release}'

    def start_group(self, group_id: str, generation: int, manifest: Path,
                    memory_mib: int, *, environment: dict[str, str]) -> RuntimeRef:
        """Start a reserved native unit with limits set before its first process.

        Args:
            group_id: Durable group UUID.
            generation: Increasing incarnation.
            manifest: Supervisor-owned manifest below managed state.
            memory_mib: Previously reserved MiB limit.
            environment: Trusted environment; values never enter command text.

        Returns:
            Runtime identity including systemd's invocation ID.
        """
        name, amount = _name(group_id, generation) + '.service', _mib(memory_mib)
        path = _manifest(manifest, self.state_root)
        args = ['systemd-run', '--user', '--unit=' + name,
                '--property=Description=' + self._description(group_id, generation),
                '--property=MemoryMax=' + str(amount), '--property=MemorySwapMax=0',
                '--property=OOMPolicy=kill', '--property=KillMode=control-group',
                '--property=Restart=no', '--property=TimeoutStopSec=8s',
                '--property=WorkingDirectory=' + str(Path(path).parent)]
        env = _worker_environment(environment)
        for key in environment:
            args.append('--setenv=' + key)
        args.extend(['--', str(self.python), '-I', '-m', 'jobagent.execution.group', '--manifest', path])
        _command(self.runner, args, env=env, timeout=20)
        properties = self._properties(name)
        invocation = properties.get('InvocationID', '')
        if not re.fullmatch(r'[0-9a-f]{32}', invocation):
            raise RuntimeUnavailable('Native launch has no verifiable invocation identity')
        return RuntimeRef('process', name, invocation, group_id, generation, properties.get('ControlGroup') or None)

    def recover(self, group_id: str, generation: int) -> RuntimeRef:
        """Adopt only a marked native incarnation of the same trusted release.

        Args:
            group_id: Reserved durable group UUID.
            generation: Existing reserved group generation.

        Returns:
            Inspected native invocation and recorded cgroup identity.

        Raises:
            RuntimeUnavailable: Unit is absent, unknown, unmarked or from another
                release. An uncertain launch retains its reservation in every such case.
        """
        name = _name(group_id, generation) + '.service'
        properties = self._properties(name)
        if properties.get('Description') != self._description(group_id, generation):
            raise RuntimeIdentityChanged('Native recovery ownership/release marker does not match')
        ref = RuntimeRef('process', name, properties.get('InvocationID'), group_id, generation,
                         properties.get('ControlGroup') or None)
        _validate_ref(ref, 'process')
        status = self.inspect(ref)
        return replace(ref, cgroup=status.cgroup or ref.cgroup)

    def _properties(self, name):
        keys = ['InvocationID', 'LoadState', 'ActiveState', 'SubState', 'MainPID', 'ControlGroup',
                'MemoryMax', 'MemorySwapMax', 'MemoryCurrent', 'Result', 'Restart', 'KillMode', 'Description']
        result = _command(self.runner, ['systemctl', '--user', 'show', name,
                          *['--property=' + key for key in keys]], missing=True)
        try:
            pairs = [line.split('=', 1) for line in result.stdout.splitlines()]
            if any(len(pair) != 2 for pair in pairs) or len({pair[0] for pair in pairs}) != len(pairs):
                raise ValueError('invalid properties')
            properties = dict(pairs)
            if result.returncode and not (result.returncode == 4 and properties.get('LoadState') == 'not-found'):
                raise RuntimeUnavailable('Native unit inspection did not complete')
            return properties
        except (AttributeError, TypeError, ValueError):
            raise RuntimeUnavailable('Native runtime properties are incomplete') from None

    def inspect(self, ref: RuntimeRef) -> RuntimeStatus:
        """Verify unit incarnation and actual cgroup limits without reading secrets.

        Args:
            ref: Exact owned user-unit incarnation.

        Returns:
            Current lifecycle and enforced limits.
        """
        _validate_ref(ref, 'process')
        properties = self._properties(ref.name)
        if properties.get('InvocationID') != ref.identity:
            # Successful transient units may be unloaded immediately after
            # stop. Absence counts only with the recorded scope also gone;
            # unavailable systemd inspection never reaches this branch.
            if properties.get('LoadState') == 'not-found' and not properties.get('InvocationID') and ref.cgroup:
                root = _CGROUP_ROOT / ref.cgroup.lstrip('/')
                if not root.exists():
                    return RuntimeStatus(ref, False, True, None, None, None, False, ref.cgroup)
            raise RuntimeIdentityChanged('Native unit invocation changed; reconciliation is required')
        if properties.get('Restart') != 'no' or properties.get('KillMode') != 'control-group':
            raise RuntimeUnavailable('Native process-tree lifecycle policy changed')
        try:
            if properties.get('LoadState') != 'loaded' or properties.get('ActiveState') not in ('active', 'activating', 'deactivating', 'inactive', 'failed'):
                raise RuntimeUnavailable('Native lifecycle state is unknown')
            amount = int(properties['MemoryMax'])
            swap = int(properties['MemorySwapMax'])
            pid = int(properties['MainPID'])
            if amount <= 0 or swap < 0 or pid < 0:
                raise RuntimeUnavailable('Native runtime memory/PID values are invalid')
            cgroup = properties.get('ControlGroup') or None
            if cgroup:
                _validate_ref(replace(ref, cgroup=cgroup), 'process')
                if ref.cgroup and cgroup != ref.cgroup:
                    raise RuntimeIdentityChanged('Native cgroup changed within its invocation')
            running = properties.get('ActiveState') in ('active', 'activating', 'deactivating')
            if not running:
                if pid or properties.get('SubState') not in ('dead', 'failed'):
                    raise RuntimeUnavailable('Native shutdown state is not established')
                cgroup = cgroup or ref.cgroup
                if cgroup and (_CGROUP_ROOT / cgroup.lstrip('/')).exists():
                    _, _, current, populated = _group_memory(cgroup)
                    if populated:
                        raise RuntimeUnavailable('Inactive native unit still contains processes')
                return RuntimeStatus(ref, False, True, amount, swap, None,
                                     properties.get('Result') == 'oom-kill', cgroup)
            if not cgroup or not cgroup.startswith(f'/user.slice/user-{os.getuid()}.slice/user@{os.getuid()}.service/'):
                raise RuntimeIdentityChanged('Native unit is outside its expected delegated hierarchy')
            actual, actual_swap, current, populated = _group_memory(cgroup)
            if actual != amount or actual_swap != swap or not populated:
                raise RuntimeUnavailable('Native manager and kernel memory limits do not agree')
            return RuntimeStatus(ref, True, False, actual, actual_swap, current,
                                 properties.get('Result') == 'oom-kill', cgroup)
        except (KeyError, ValueError, TypeError):
            raise RuntimeUnavailable('Native runtime metadata is incomplete') from None

    def resize(self, ref: RuntimeRef, memory_mib: int) -> RuntimeStatus:
        """Change only a verified unit whose current use fits the requested cap.

        Args:
            ref: Exact owned unit.
            memory_mib: Pre-reserved new MiB limit.

        Returns:
            Verified status for ledger confirmation.
        """
        amount = _mib(memory_mib)
        before = self.inspect(ref)
        if not before.running or before.observed_bytes is None or before.observed_bytes > amount:
            raise RuntimeUnavailable('Cannot resize a stopped or over-limit native group')
        _command(self.runner, ['systemctl', '--user', 'set-property', '--runtime', ref.name,
                              'MemoryMax=' + str(amount), 'MemorySwapMax=0'])
        after = self.inspect(replace(ref, cgroup=before.cgroup or ref.cgroup))
        if after.memory_bytes != amount or after.swap_bytes != 0:
            raise RuntimeUnavailable('Native memory update was not verified')
        return after

    def stop(self, ref: RuntimeRef) -> RuntimeStatus:
        """Stop the entire owned user unit, including reparented descendants.

        Args:
            ref: Exact owned native incarnation.

        Returns:
            Confirmed stopped status; uncertainty retains reservations.
        """
        before = self.inspect(ref)
        if before.running:
            _command(self.runner, ['systemctl', '--user', 'stop', ref.name], timeout=15)
        after = self.inspect(replace(ref, cgroup=before.cgroup or ref.cgroup))
        if not after.stopped:
            raise RuntimeUnavailable('Native shutdown is not confirmed')
        return after
