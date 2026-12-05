"""Real Linux descendant shutdown and private controller descriptors."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys

import pytest

from jobagent.execution import group as G


def private(path, value):
    path.write_text(json.dumps(value))
    path.chmod(0o600)
    return path


def test_read_private_accepts_frozen_owner_file_and_rejects_symlink_components(tmp_path):
    root = tmp_path / 'owned'
    root.mkdir()
    path = private(root / 'manifest.json', {'version': 1})
    path.chmod(0o400)
    assert G.read_private(path, root) == {'version': 1}
    link = tmp_path / 'linked'
    link.symlink_to(root, target_is_directory=True)
    with pytest.raises(ValueError, match='indirect'):
        G.read_private(link / path.name)
    with pytest.raises(ValueError, match='outside'):
        G.read_private(path, tmp_path / 'different')


@pytest.mark.parametrize('raw', ['{"version":1,"version":1}', '{"version":true}',
                                '{"version":1,"value":NaN}', '[1]'])
def test_private_descriptor_rejects_ambiguous_json(tmp_path, raw):
    path = tmp_path / 'bad.json'
    path.write_text(raw)
    path.chmod(0o600)
    with pytest.raises(ValueError):
        G.read_private(path)


def test_private_descriptor_fifo_is_rejected_without_waiting_for_writer(tmp_path):
    path = tmp_path / 'pipe'
    os.mkfifo(path, 0o600)
    with pytest.raises(ValueError, match='regular'):
        G.read_private(path)


@pytest.mark.parametrize('detach', [False, True])
def test_reaper_kills_and_reaps_all_real_descendants_including_detached_forks(tmp_path, detach):
    # A separate process is the subreaper so the pytest process never adopts or
    # waits for another test's children. No model, portal or runtime daemon runs.
    code = r'''
import atexit,ctypes,json,os,signal,subprocess,sys,time
from pathlib import Path
from jobagent.execution import group as G
assert ctypes.CDLL(None).prctl(36,1,0,0,0)==0
def cleanup():
    deadline=time.monotonic()+2
    while time.monotonic()<deadline:
        for pid in G.descendants(G.process_table(),os.getpid()):
            try:
                fd=os.pidfd_open(pid,0)
                try: signal.pidfd_send_signal(fd,signal.SIGKILL)
                finally: os.close(fd)
            except ProcessLookupError: pass
        try:
            while os.waitpid(-1,os.WNOHANG)[0]: pass
        except ChildProcessError: return
        time.sleep(.01)
atexit.register(cleanup)
folder=Path(sys.argv[1]); detach=sys.argv[2]=='1'
worker=r"""
import os,signal,sys,time
from pathlib import Path
folder=Path(sys.argv[1]); detach=sys.argv[2]=='1'
pid=os.fork()
if pid:
    while not (folder/'ready').exists(): time.sleep(.01)
    raise SystemExit(0)
if detach:
    os.setsid()
    if os.fork(): os._exit(0)
signal.signal(signal.SIGTERM,signal.SIG_IGN)
(folder/'ready').write_text(str(os.getpid()))
while True: time.sleep(1)
"""
child=subprocess.Popen([sys.executable,'-c',worker,str(folder),str(int(detach))])
assert child.wait(timeout=5)==0
assert G.descendants(G.process_table(),os.getpid())
assert G.reap_children(timeout=4)
try:
    os.waitpid(-1,os.WNOHANG)
    raise AssertionError('Still has a child')
except ChildProcessError: pass
assert not G.descendants(G.process_table(),os.getpid())
print(json.dumps({'reaped':True,'echild':True}))
'''
    result = subprocess.run([sys.executable, '-c', code, str(tmp_path), str(int(detach))],
                            capture_output=True, text=True, timeout=9)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {'reaped': True, 'echild': True}


def test_pinned_pidfd_does_not_signal_pid_that_changed_ancestry(monkeypatch):
    read, write = os.pipe()
    calls = []
    monkeypatch.setattr(os, 'pidfd_open', lambda *_: read)
    monkeypatch.setattr(G, 'process_table', lambda: {123: (999, 30)})
    monkeypatch.setattr(signal, 'pidfd_send_signal', lambda *args: calls.append(args))
    try:
        assert G._signal_owned(123, 30, signal.SIGKILL)
        assert calls == []
    finally:
        os.close(write)


def test_missing_pidfd_prevents_false_stop_proof(monkeypatch):
    monkeypatch.delattr(os, 'pidfd_open')
    assert G._signal_owned(123, 1, signal.SIGKILL) is False


def test_attempt_never_writes_stop_ack_when_descendant_reaping_fails(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4
    state = tmp_path / 'state'
    root = state / 'attempt'
    root.mkdir(parents=True)
    scope = {'version': 1, 'state_root': str(state), 'runtime_root': str(root),
             'attempt_id': str(uuid4()), 'token': 1, 'group_id': str(uuid4()), 'generation': 1}
    scope_path = private(root / 'scope.json', scope)
    descriptor = private(root / 'command.json', {'version': 1, 'scope_file': str(scope_path)})
    monkeypatch.setattr(G.subprocess, 'Popen', lambda *a, **k: SimpleNamespace(wait=lambda: 0))
    monkeypatch.setattr(G, 'reap_children', lambda: False)
    monkeypatch.setattr(G.ctypes, 'CDLL', lambda *a, **k: SimpleNamespace(prctl=lambda *a: 0))
    assert G.attempt(descriptor) == 125
    assert not (root / 'stopped.json').exists()


@pytest.mark.parametrize('changed', [None, 'group_id', 'generation', 'token'])
def test_group_completion_proof_binds_every_incarnation_field(tmp_path, monkeypatch, changed):
    from types import SimpleNamespace
    from uuid import uuid4
    state = tmp_path / 'state'
    root, runtime = state / 'group', state / 'attempt'
    (root / 'commands').mkdir(parents=True)
    runtime.mkdir()
    gid, aid = str(uuid4()), str(uuid4())
    manifest = private(root / 'group.json', {'version': 1, 'group_id': gid, 'generation': 1,
                                           'group_root': str(root), 'state_root': str(state)})
    scope = {'version': 1, 'group_id': gid, 'generation': 1, 'attempt_id': aid,
             'token': 1, 'runtime_root': str(runtime)}
    scope_file = private(runtime / 'scope.json', scope)
    descriptor = private(runtime / 'command.json', {'version': 1, 'scope_file': str(scope_file)})
    private(root / 'commands' / (aid + '.json'), {'version': 1, 'descriptor': str(descriptor)})
    proof = {'version': 1, 'attempt_id': aid, 'token': 1, 'group_id': gid,
             'generation': 1, 'children_reaped': True}
    if changed:
        proof[changed] = str(uuid4()) if changed == 'group_id' else 2
    private(runtime / 'stopped.json', proof)
    monkeypatch.setattr(G.subprocess, 'Popen', lambda *a, **k: SimpleNamespace(poll=lambda: 0))
    def stop(_):
        raise KeyboardInterrupt
    monkeypatch.setattr(G.time, 'sleep', stop)
    with pytest.raises(KeyboardInterrupt):
        G.serve(manifest)
    result = json.loads((root / 'completed' / (aid + '.json')).read_text())
    assert result['stopped'] is (changed is None)
    assert result['group_id'] == gid and result['generation'] == 1
