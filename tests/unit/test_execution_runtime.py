"""Runtime adapter transports and real cgroup metadata; no runtime is launched."""

from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest

from jobagent.execution import runtime as R

MIB = 1024 * 1024
IMAGE = 'sha256:' + 'b' * 64
CONTAINER = 'c' * 64
INVOCATION = 'a' * 32


def response(text='', code=0):
    return SimpleNamespace(returncode=code, stdout=text, stderr='not logged private value')


def kernel(root, path, limit=64*MIB, current=12*MIB, swap=0, events='populated 1\nfrozen 0\n'):
    folder = root / path.lstrip('/')
    folder.mkdir(parents=True, exist_ok=True)
    for name, value in {'memory.max': limit, 'memory.swap.max': swap,
                        'memory.current': current, 'cgroup.events': events}.items():
        (folder / name).write_text(str(value))
    return folder


@pytest.fixture
def world(tmp_path, monkeypatch):
    state = tmp_path / 'state'
    snapshot = state / 'inputs'
    snapshot.mkdir(parents=True)
    manifest = state / 'manifest.json'
    manifest.write_text('{}')
    cg, proc = tmp_path / 'cgroup', tmp_path / 'proc'
    cg.mkdir(); proc.mkdir()
    monkeypatch.setattr(R, '_CGROUP_ROOT', cg)
    monkeypatch.setattr(R, '_PROC_ROOT', proc)
    group = str(uuid4())
    return SimpleNamespace(state=state, snapshot=snapshot, manifest=manifest, cg=cg, proc=proc,
                           group=group, name=R._name(group, 1))


class DockerTransport:
    def __init__(self, world):
        self.world, self.calls = world, []
        self.path = '/system.slice/docker-' + CONTAINER + '.scope'
        self.folder = kernel(world.cg, self.path)
        (world.proc / '123').mkdir()
        (world.proc / '123/cgroup').write_text('0::' + self.path + '\n')
        self.data = {'Id': CONTAINER, 'Name': '/' + world.name, 'Image': IMAGE,
            'Config': {'Labels': {'jobagent.managed': 'step31', 'jobagent.group': world.group, 'jobagent.generation': '1'}},
            'HostConfig': {'Memory': 64*MIB, 'MemorySwap': 64*MIB, 'RestartPolicy': {'Name': 'no'}},
            'State': {'Running': True, 'Pid': 123, 'Status': 'running', 'OOMKilled': False,
                      'Restarting': False, 'Paused': False, 'Dead': False}}
        self.keep_populated = False

    def __call__(self, args, **kwargs):
        self.calls.append((args, kwargs))
        if args[:2] == ['docker', 'run']:
            return response(CONTAINER + '\n')
        if args[:2] == ['docker', 'inspect']:
            return response(json.dumps([self.data]))
        if args[:2] == ['docker', 'update']:
            amount = int(args[args.index('--memory') + 1])
            self.data['HostConfig'].update(Memory=amount, MemorySwap=amount)
            (self.folder / 'memory.max').write_text(str(amount))
            return response(CONTAINER)
        if args[:2] == ['docker', 'stop']:
            self.data['State'].update(Running=False, Pid=0, Status='exited')
            if not self.keep_populated:
                (self.folder / 'cgroup.events').write_text('populated 0\n')
            return response(CONTAINER)
        pytest.fail('Unexpected Docker transport command')


def docker(world):
    transport = DockerTransport(world)
    backend = R.ContainerBackend(IMAGE, world.state, world.snapshot, runner=transport)
    ref = R.RuntimeRef('container', world.name, CONTAINER, world.group, 1)
    return backend, transport, ref


def test_container_launch_uses_pinned_image_caps_and_environment_names_only(world):
    backend, transport, _ = docker(world)
    ref = backend.start_group(world.group, 1, world.manifest, 64, environment={'OPENAI_API_KEY': 'private-secret'})
    args, options = transport.calls[0]
    assert ref.identity == CONTAINER and IMAGE in args
    assert 'private-secret' not in ' '.join(args)
    assert options['env']['OPENAI_API_KEY'] == 'private-secret'
    assert args[args.index('--memory') + 1] == str(64*MIB)
    assert args[args.index('--memory-swap') + 1] == str(64*MIB)
    assert args[args.index('--restart') + 1] == 'no'
    assert '--read-only' in args and f'{world.snapshot}:{world.snapshot}:ro' in args


def test_container_inspect_resize_and_stop_verify_kernel_metadata(world):
    backend, transport, ref = docker(world)
    status = backend.inspect(ref)
    assert status.bounded and status.observed_bytes == 12*MIB and status.cgroup == transport.path
    grown = backend.resize(ref, 96)
    assert grown.memory_bytes == 96*MIB and grown.swap_bytes == 0
    stopped = backend.stop(ref)
    assert stopped.stopped and not stopped.running
    assert [args[:2] for args, _ in transport.calls].count(['docker', 'stop']) == 1


@pytest.mark.parametrize('bad', ['image', 'running_type', 'memory_type', 'unknown_status', 'restart', 'pid', 'labels'])
def test_container_malformed_or_unowned_metadata_never_establishes_stop(world, bad):
    backend, transport, ref = docker(world)
    if bad == 'image': transport.data['Image'] = 'sha256:' + 'e'*64
    elif bad == 'running_type': transport.data['State']['Running'] = None
    elif bad == 'memory_type': transport.data['HostConfig']['Memory'] = 'unlimited'
    elif bad == 'unknown_status': transport.data['State'].update(Running=False, Pid=0, Status='mystery')
    elif bad == 'restart': transport.data['HostConfig']['RestartPolicy']['Name'] = 'always'
    elif bad == 'pid': transport.data['State']['Pid'] = True
    else: transport.data['Config']['Labels'] = []
    with pytest.raises(R.RuntimeUnavailable):
        backend.inspect(ref)
    assert not any(args[:2] == ['docker', 'stop'] for args, _ in transport.calls)


def test_container_shutdown_holds_reservation_if_recorded_cgroup_is_populated(world):
    backend, transport, ref = docker(world)
    transport.keep_populated = True
    with pytest.raises(R.RuntimeUnavailable, match='still contains'):
        backend.stop(ref)


@pytest.mark.parametrize('events', ['frozen 0\n', 'populated ?\n', 'populated 0\npopulated 1\n'])
def test_missing_or_ambiguous_populated_state_is_never_treated_as_empty(world, events):
    backend, transport, ref = docker(world)
    (transport.folder / 'cgroup.events').write_text(events)
    with pytest.raises(R.RuntimeUnavailable):
        backend.inspect(ref)


@pytest.mark.parametrize('entry,value', [('memory.max', '-1'), ('memory.max', 'broken'),
                                         ('memory.swap.max', '-1'), ('memory.current', '-1')])
def test_invalid_kernel_values_fail_closed(world, entry, value):
    backend, transport, ref = docker(world)
    (transport.folder / entry).write_text(value)
    with pytest.raises(R.RuntimeUnavailable):
        backend.inspect(ref)


class NativeTransport:
    def __init__(self, world):
        self.world, self.calls = world, []
        self.name = world.name + '.service'
        self.path = f'/user.slice/user-{os.getuid()}.slice/user@{os.getuid()}.service/app.slice/' + self.name
        self.folder = kernel(world.cg, self.path)
        self.properties = {'InvocationID': INVOCATION, 'LoadState': 'loaded', 'ActiveState': 'active',
            'SubState': 'running', 'MainPID': '123', 'ControlGroup': self.path, 'MemoryMax': str(64*MIB),
            'MemorySwapMax': '0', 'MemoryCurrent': str(12*MIB), 'Result': 'success',
            'Restart': 'no', 'KillMode': 'control-group'}
        self.unload = False

    def __call__(self, args, **kwargs):
        self.calls.append((args, kwargs))
        if args[0] == 'systemd-run': return response()
        if args[:3] == ['systemctl', '--user', 'show']:
            code = 4 if self.properties['LoadState'] == 'not-found' else 0
            return response('\n'.join(key+'='+value for key, value in self.properties.items()), code)
        if args[:3] == ['systemctl', '--user', 'set-property']:
            amount = next(value.split('=')[1] for value in args if value.startswith('MemoryMax='))
            self.properties['MemoryMax'] = amount
            (self.folder / 'memory.max').write_text(amount)
            return response()
        if args[:3] == ['systemctl', '--user', 'stop']:
            self.properties.update(ActiveState='inactive', SubState='dead', MainPID='0')
            (self.folder / 'cgroup.events').write_text('populated 0\n')
            if self.unload:
                import shutil
                shutil.rmtree(self.folder)
                self.properties.update(LoadState='not-found', InvocationID='', ControlGroup='')
            return response()
        pytest.fail('Unexpected native transport command')


def native(world):
    transport = NativeTransport(world)
    interpreter = world.state / 'release/bin/python'
    interpreter.parent.mkdir(parents=True)
    interpreter.symlink_to(sys.executable)
    backend = R.ProcessBackend(interpreter, world.state, runner=transport)
    ref = R.RuntimeRef('process', transport.name, INVOCATION, world.group, 1, transport.path)
    return backend, transport, ref, interpreter


def test_native_preserves_venv_python_and_never_places_secrets_in_argv(world):
    backend, transport, _, interpreter = native(world)
    ref = backend.start_group(world.group, 1, world.manifest, 64, environment={'OPENAI_API_KEY': 'private-secret'})
    args, options = transport.calls[0]
    assert str(interpreter) in args and ref.identity == INVOCATION and ref.cgroup == transport.path
    assert 'private-secret' not in ' '.join(args) and options['env']['OPENAI_API_KEY'] == 'private-secret'
    assert '--property=MemoryMax=' + str(64*MIB) in args
    assert '--property=MemorySwapMax=0' in args and '--property=KillMode=control-group' in args
    assert '--property=Restart=no' in args


def test_native_inspect_resize_and_unloaded_stop_use_recorded_incarnation(world):
    backend, transport, ref, _ = native(world)
    assert backend.inspect(ref).bounded
    assert backend.resize(ref, 96).memory_bytes == 96*MIB
    transport.unload = True
    stopped = backend.stop(ref)
    assert stopped.stopped and stopped.cgroup == transport.path


@pytest.mark.parametrize('bad', ['unknown_state', 'wrong_invocation', 'wrong_cgroup', 'bad_memory', 'bad_pid', 'live_inactive'])
def test_native_metadata_never_confuses_unknown_or_reused_units_with_owned_stop(world, bad):
    backend, transport, ref, _ = native(world)
    if bad == 'unknown_state': transport.properties['ActiveState'] = 'mystery'
    elif bad == 'wrong_invocation': transport.properties['InvocationID'] = 'e'*32
    elif bad == 'wrong_cgroup': transport.properties['ControlGroup'] = transport.path.replace(transport.name, 'another.service')
    elif bad == 'bad_memory': transport.properties['MemoryMax'] = 'infinity'
    elif bad == 'bad_pid': transport.properties['MainPID'] = '-1'
    else: transport.properties.update(ActiveState='inactive', SubState='dead', MainPID='0')
    with pytest.raises(R.RuntimeUnavailable):
        backend.stop(ref)
    assert not any(args[:3] == ['systemctl', '--user', 'stop'] for args, _ in transport.calls)


def test_missing_native_unit_is_not_stopped_while_recorded_scope_exists(world):
    backend, transport, ref, _ = native(world)
    transport.properties.update(LoadState='not-found', InvocationID='', ControlGroup='')
    with pytest.raises(R.RuntimeIdentityChanged):
        backend.inspect(ref)


def test_resize_refuses_current_usage_above_requested_limit_before_transport_mutation(world):
    backend, transport, ref, _ = native(world)
    transport.properties['MemoryMax'] = str(96*MIB)
    (transport.folder / 'memory.max').write_text(str(96*MIB))
    (transport.folder / 'memory.current').write_text(str(80*MIB))
    with pytest.raises(R.RuntimeUnavailable):
        backend.resize(ref, 64)
    assert not any(args[:3] == ['systemctl', '--user', 'set-property'] for args, _ in transport.calls)


@pytest.mark.parametrize('environment', [{'bad-name': 'value'}, {'GOOD': object()}, {'GOOD': 'nul\0value'}])
def test_invalid_environment_fails_before_launch(world, environment):
    backend, transport, _ = docker(world)
    with pytest.raises(ValueError):
        backend.start_group(world.group, 1, world.manifest, 64, environment=environment)
    assert transport.calls == []


def test_launch_timeout_does_not_expose_transport_output_or_secrets(world):
    def fail(args, **kwargs):
        raise subprocess.TimeoutExpired(args, 1, output='private-secret')
    backend = R.ContainerBackend(IMAGE, world.state, world.snapshot, runner=fail)
    with pytest.raises(R.RuntimeUnavailable) as failure:
        backend.start_group(world.group, 1, world.manifest, 64, environment={'OPENAI_API_KEY': 'private-secret'})
    assert 'private-secret' not in str(failure.value)


def test_current_kernel_cgroup_memory_metadata_can_be_read_without_launching_a_runtime():
    root = Path('/sys/fs/cgroup')
    if not all((root / name).is_file() for name in ('memory.max', 'memory.swap.max', 'memory.current', 'cgroup.events')):
        pytest.skip('Current environment does not expose cgroup-v2 memory metadata')
    limit, swap, current, populated = R._group_memory('/')
    assert limit is None or limit > 0
    assert swap is None or swap >= 0
    assert current >= 0 and type(populated) is bool


def test_native_stop_pins_observed_scope_even_when_original_ref_lacked_it(world):
    backend, transport, ref, _ = native(world)
    transport.unload = True
    assert backend.stop(replace(ref, cgroup=None)).stopped


def test_not_found_metadata_with_another_invocation_is_not_a_stop_receipt(world):
    backend, transport, ref, _ = native(world)
    import shutil
    shutil.rmtree(transport.folder)
    transport.properties.update(LoadState='not-found', InvocationID='d'*32, ControlGroup='')
    with pytest.raises(R.RuntimeUnavailable):
        backend.inspect(ref)


def test_manifest_symlink_or_external_file_is_rejected_before_launch(world, tmp_path):
    backend, transport, _ = docker(world)
    external = tmp_path / 'external.json'
    external.write_text('{}')
    symlink = world.state / 'link.json'
    symlink.symlink_to(world.manifest)
    for path in (external, symlink):
        with pytest.raises(ValueError):
            backend.start_group(world.group, 1, path, 64, environment={})
    assert transport.calls == []


def test_recover_container_adopts_only_full_verified_immutable_identity(world):
    backend, transport, _ = docker(world)
    recovered = backend.recover(world.group, 1)
    assert recovered.identity == CONTAINER and recovered.cgroup == transport.path
    assert transport.calls[0][0][-1] == world.name
    assert transport.calls[1][0][-1] == CONTAINER
    transport.data['Image'] = 'sha256:' + 'e' * 64
    with pytest.raises(R.RuntimeIdentityChanged):
        backend.recover(world.group, 1)
    assert not any(args[:2] in (['docker', 'stop'], ['docker', 'rm']) for args, _ in transport.calls)


@pytest.mark.parametrize('failure', ['missing', 'timeout', 'daemon', 'ambiguous'])
def test_recover_absent_or_unknown_container_never_releases_reservation(world, failure):
    def transport(args, **kwargs):
        if failure == 'timeout': raise subprocess.TimeoutExpired(args, 1)
        if failure == 'missing': return response('', 1)
        if failure == 'daemon': raise OSError('private daemon details')
        return response('[]')
    backend = R.ContainerBackend(IMAGE, world.state, world.snapshot, runner=transport)
    with pytest.raises(R.RuntimeUnavailable):
        backend.recover(world.group, 1)


def test_recover_native_requires_release_marker_and_pins_invocation(world):
    backend, transport, _, _ = native(world)
    transport.properties['Description'] = backend._description(world.group, 1)
    recovered = backend.recover(world.group, 1)
    assert recovered.identity == INVOCATION and recovered.cgroup == transport.path
    transport.properties['Description'] += '-other-release'
    with pytest.raises(R.RuntimeIdentityChanged, match='marker'):
        backend.recover(world.group, 1)
    transport.properties.update(LoadState='not-found', InvocationID='', Description='')
    with pytest.raises(R.RuntimeUnavailable):
        backend.recover(world.group, 1)


def test_recover_native_rechecks_incarnation_before_adoption(world):
    backend, transport, _, _ = native(world)
    transport.properties['Description'] = backend._description(world.group, 1)
    original = backend._properties
    calls = 0
    def changed(name):
        nonlocal calls
        calls += 1
        if calls > 1:
            transport.properties['InvocationID'] = 'e' * 32
        return original(name)
    backend._properties = changed
    with pytest.raises(R.RuntimeIdentityChanged):
        backend.recover(world.group, 1)
