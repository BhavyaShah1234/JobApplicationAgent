"""Managed desktop routing, bounded broker dispatch and real long Unix sockets."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from jobagent.execution import context, desktop as E
from jobagent.tools import desktop_browser as D, desktop_handoff as H


def private_long_root(tmp_path):
    root = tmp_path / ('owned-attempt-' + 'a' * 45) / ('private-state-' + 'b' * 45) / D.ROOT
    root.mkdir(parents=True, mode=0o700)
    assert len(os.fsencode(root / 'bridge.sock')) >= 108
    return root


def test_actual_long_filesystem_unix_socket_roundtrip_retains_and_closes_directory_fds(tmp_path):
    root = private_long_root(tmp_path)
    path = root / 'bridge.sock'
    with D.unix_socket_address(path) as address:
        server_fd = int(address.split('/')[4])
        assert os.fstat(server_fd).st_ino == root.stat().st_ino
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(address); listener.listen(1)
            os.chmod(path, 0o600)
            messages = []
            def respond():
                connection, _ = listener.accept()
                with connection:
                    messages.append(connection.recv(1024))
                    connection.sendall(b'owned-response')
            thread = threading.Thread(target=respond)
            thread.start()
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                with D.unix_socket_address(path) as client_address:
                    client_fd = int(client_address.split('/')[4])
                    client.connect(client_address)
                    assert os.fstat(client_fd).st_ino == root.stat().st_ino
                with pytest.raises(OSError):
                    os.fstat(client_fd)
                client.sendall(b'owned-request')
                assert client.recv(1024) == b'owned-response'
            thread.join(timeout=5)
            assert not thread.is_alive() and messages == [b'owned-request']
            assert path.is_socket() and path.stat().st_mode & 0o777 == 0o600
            assert os.fstat(server_fd).st_ino == root.stat().st_ino
    with pytest.raises(OSError):
        os.fstat(server_fd)
    assert path.exists(), 'Only the real private filesystem socket exists; no shared alias was created'


@pytest.mark.parametrize('mutation', ['public_directory', 'symlink_component'])
def test_long_unix_socket_refuses_shared_or_redirected_parent(tmp_path, mutation):
    root = private_long_root(tmp_path)
    if mutation == 'public_directory':
        root.chmod(0o755)
    else:
        original = root.with_name('real-private'); root.rename(original); root.symlink_to(original, target_is_directory=True)
    with pytest.raises((OSError, PermissionError)):
        with D.unix_socket_address(root / 'bridge.sock'):
            pytest.fail('Unsafe parent must never yield a socket address')


def test_short_legacy_socket_address_is_unchanged(tmp_path):
    # /tmp itself is used only as a spelling test, never to bind a shared socket.
    path = Path('/tmp/jobagent-legacy-spelling/bridge.sock')
    with D.unix_socket_address(path) as address:
        assert address == str(path)


def test_managed_broker_uses_constant_isolated_module_private_env_and_retained_browser_permit(tmp_path, monkeypatch):
    calls = []
    private = tmp_path / 'state'; private.mkdir(mode=0o700)
    @contextmanager
    def resource(name, **kwargs):
        calls.append(('permit', name, kwargs))
        yield 'durable-browser-permit'
        calls.append(('permit-context-exited',))
    scope = SimpleNamespace(private_state=private, assert_live=lambda: calls.append(('live',)), resource=resource)
    monkeypatch.setattr(E, 'current', lambda: scope)
    monkeypatch.setenv('DISPLAY', ':471')
    monkeypatch.setenv('XAUTHORITY', str(tmp_path / 'private-authority'))
    monkeypatch.setenv('JOBAGENT_BROWSER_URL', 'http://127.0.0.1:43127/vnc.html?autoconnect=1&resize=scale')
    def popen(command, **kwargs):
        calls.append(('launch', command, kwargs))
        (private / D.ROOT / 'bridge.sock').touch()
        return SimpleNamespace(poll=lambda: None)
    monkeypatch.setattr(E.subprocess, 'Popen', popen)
    with E.broker(scope) as endpoint:
        assert endpoint == private / D.ROOT / 'bridge.sock'
        assert calls[1] == ('permit', 'browser', {'retain_until_stopped': True})
        launch = next(call for call in calls if call[0] == 'launch')
        assert launch[1] == [sys.executable, '-I', '-m', 'jobagent.execution.desktop', '--root', str(private / D.ROOT)]
        assert launch[2]['env']['DISPLAY'] == ':471'
        assert launch[2]['env']['XAUTHORITY'] == str(tmp_path / 'private-authority')
        assert launch[2]['env']['JOBAGENT_DESKTOP_VIEW_URL'].startswith('http://127.0.0.1:43127/')
        assert not any('docker' in arg or 'systemd' in arg for arg in launch[1])
    assert calls[-1] == ('permit-context-exited',)


def test_broker_refuses_missing_private_display_and_preexisting_socket(tmp_path, monkeypatch):
    @contextmanager
    def resource(*args, **kwargs):
        yield 'permit'
    scope = SimpleNamespace(private_state=tmp_path, assert_live=lambda: None, resource=resource)
    monkeypatch.setattr(E, 'current', lambda: scope)
    monkeypatch.delenv('JOBAGENT_BROWSER_URL', raising=False)
    with pytest.raises(context.ManagedContextError, match='private live display'):
        with E.broker(scope):
            pytest.fail('No display')
    monkeypatch.setenv('JOBAGENT_BROWSER_URL', 'http://127.0.0.1:43127/vnc.html')
    (tmp_path / D.ROOT).mkdir(); (tmp_path / D.ROOT / 'bridge.sock').touch()
    with pytest.raises(context.ManagedContextError, match='reconciliation'):
        with E.broker(scope):
            pytest.fail('Existing broker')


@pytest.mark.parametrize('managed', [False, True])
@pytest.mark.parametrize('ordinary', [False, True])
@pytest.mark.parametrize('container', [False, True])
def test_chrome_launch_routes_only_managed_browser_to_x11(tmp_path, monkeypatch, managed, ordinary, container):
    monkeypatch.delenv(context.ENVIRONMENT, raising=False)
    if managed:
        monkeypatch.setenv(context.ENVIRONMENT, '/trusted/managed-scope.json')
    real_is_file = Path.is_file
    monkeypatch.setattr(Path, 'is_file', lambda path: container if str(path) == '/.dockerenv' else real_is_file(path))
    monkeypatch.setattr(D, 'public_destination', lambda url: True)
    monkeypatch.setattr(D.shutil, 'which', lambda command: '/installed/google-chrome')
    seen = []
    def popen(command, **kwargs):
        seen.extend(command)
        profile = next(arg.split('=', 1)[1] for arg in command if arg.startswith('--user-data-dir='))
        if not ordinary:
            Path(profile, 'DevToolsActivePort').write_text('43128\n/devtools/browser/fixture\n')
        return SimpleNamespace(pid=99999991)
    monkeypatch.setattr(D.subprocess, 'Popen', popen)
    monkeypatch.setattr(D, 'validate_process', lambda *args: None)
    if ordinary:
        H.prepare(tmp_path, 'https://careers.example.test/job/1', 43129)
    else:
        D.launch(tmp_path, 'https://careers.example.test/job/1', 43129)
    assert ('--ozone-platform=x11' in seen) is managed
    assert ('--no-sandbox' in seen) is (managed and container)
    assert D.proxy_arguments_ok(seen, 43129)
    if ordinary:
        assert not any('remote-debugging' in arg for arg in seen)


def test_isolated_python_import_ignores_poisoned_pythonpath(tmp_path):
    fake = tmp_path / 'jobagent/execution'; fake.mkdir(parents=True)
    (fake.parent / '__init__.py').write_text('raise RuntimeError("checkout override imported")')
    (fake / '__init__.py').write_text('')
    (fake / 'desktop.py').write_text('raise RuntimeError("wrong desktop module")')
    command = [sys.executable, '-I', '-c', 'import jobagent.execution.desktop as d; print(d.__file__)']
    result = subprocess.run(command, capture_output=True, text=True, timeout=10,
                            env={**os.environ, 'PYTHONPATH': str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert str(tmp_path) not in result.stdout
    assert result.stdout.strip().endswith('/jobagent/execution/desktop.py')
