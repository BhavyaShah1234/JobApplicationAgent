"""Private bounded phase display; every helper stays in the phase's process tree."""

from contextlib import contextmanager
import os
from pathlib import Path
import select
import shutil
import socket
import struct
import subprocess
import sys
import time


def _authority(path, number, cookie):
    def field(value):
        """Encode one length-prefixed Xauthority binary field."""
        return struct.pack('!H', len(value)) + value
    payload = struct.pack('!H', 65535) + field(b'') + field(str(number).encode())
    payload += field(b'MIT-MAGIC-COOKIE-1') + field(cookie)
    path.write_bytes(payload)
    path.chmod(0o600)


def _port():
    with socket.socket() as handle:
        handle.bind(('127.0.0.1', 0))
        return handle.getsockname()[1]


def _binary(name, tools):
    if tools is None:
        value = shutil.which(name)
        if value is None:
            raise RuntimeError('Managed display tool is unavailable: ' + name)
        return [value]
    root = tools / 'root'
    loader = root / 'lib64/ld-linux-x86-64.so.2'
    binary = root / 'usr/bin' / name
    if not loader.is_file() or not binary.is_file():
        raise RuntimeError('Native display toolchain is incomplete')
    # Do not export LD_LIBRARY_PATH. Only these extracted display tools use
    # their matching loader; host Chrome/TeX retain host system libraries.
    libraries = ':'.join(str(root / p) for p in ('lib/x86_64-linux-gnu', 'usr/lib/x86_64-linux-gnu'))
    return [str(loader), '--library-path', libraries, str(binary)]


@contextmanager
def session(runtime_root: Path, *, tools: Path | None = None):
    """Create an isolated X display and local noVNC endpoint for this phase.

    Args:
        runtime_root: Private attempt directory, already inside the bounded group.
        tools: Provisioned native tool bundle, or installed container binaries.

    Yields:
        The local noVNC URL, also inherited by HITL metadata.

    Raises:
        RuntimeError: Any helper fails to start. No external desktop is opened.
    """
    root = runtime_root / 'display'
    root.mkdir(mode=0o700)
    auth, cookie = root / 'authority', os.urandom(16)
    _authority(auth, 0, cookie)
    previous = {key: os.environ.get(key) for key in ('DISPLAY', 'XAUTHORITY', 'JOBAGENT_BROWSER_URL', 'XKB_CONFIG_ROOT',
                'WAYLAND_DISPLAY', 'WAYLAND_SOCKET', 'DBUS_SESSION_BUS_ADDRESS', 'DBUS_STARTER_ADDRESS',
                'DBUS_STARTER_BUS_TYPE', 'XDG_SESSION_TYPE')}
    env = {**os.environ, 'XAUTHORITY': str(auth)}
    for key in ('WAYLAND_DISPLAY', 'WAYLAND_SOCKET', 'DBUS_STARTER_ADDRESS', 'DBUS_STARTER_BUS_TYPE'):
        env.pop(key, None)
    env.update(XDG_SESSION_TYPE='x11', DBUS_SESSION_BUS_ADDRESS='unix:path=' + str(root / 'no-host-session-bus'))
    if tools:
        env['XKB_CONFIG_ROOT'] = str(tools / 'xkb')
    children, logs = [], []
    reader, writer = os.pipe()
    def start(args, **kwargs):
        """Start and retain one display helper and its private diagnostic log."""
        log = (root / ('helper-' + str(len(children)) + '.log')).open('wb')
        logs.append(log)
        process = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, env=env, **kwargs)
        children.append(process)
        return process
    try:
        xvfb = start([*_binary('Xvfb', tools), '-displayfd', str(writer), '-screen', '0', '1920x1080x24',
                      '-nolisten', 'tcp', '-auth', str(auth)], pass_fds=(writer,))
        os.close(writer); writer = -1
        if not select.select([reader], [], [], 10)[0]:
            raise RuntimeError('Managed X display did not become ready')
        number = os.read(reader, 32).decode().strip()
        if not number.isdigit() or xvfb.poll() is not None:
            raise RuntimeError('Managed X display exited during startup')
        _authority(auth, number, cookie)
        env['DISPLAY'] = ':' + number
        vnc_port, web_port = _port(), _port()
        vnc = start([*_binary('x11vnc', tools), '-display', env['DISPLAY'], '-auth', str(auth),
                     '-localhost', '-rfbport', str(vnc_port), '-forever', '-shared', '-nopw', '-quiet'])
        novnc = tools / 'novnc' if tools else Path('/usr/share/novnc')
        webenv = dict(env)
        webenv['PYTHONPATH'] = str(tools / 'python') if tools else '/usr/lib/python3/dist-packages'
        log = (root / 'websockify.log').open('wb'); logs.append(log)
        web = subprocess.Popen([sys.executable, '-m', 'websockify', '--web', str(novnc),
                                f'127.0.0.1:{web_port}', f'127.0.0.1:{vnc_port}'],
                                stdout=log, stderr=subprocess.STDOUT, env=webenv)
        children.append(web)
        deadline = time.monotonic() + 10
        for port in (vnc_port, web_port):
            while True:
                if any(p.poll() is not None for p in children):
                    raise RuntimeError('Managed display helper exited during startup')
                try:
                    with socket.create_connection(('127.0.0.1', port), timeout=.2):
                        break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise RuntimeError('Managed display endpoint did not become ready') from None
                    time.sleep(.05)
        url = f'http://127.0.0.1:{web_port}/vnc.html?autoconnect=1&resize=scale'
        from jobagent.execution.context import current
        from jobagent.execution.group import write_private
        scope = current()
        if scope is not None:
            write_private(root / 'endpoint.json', {'version': 1, 'attempt_id': scope.attempt_id,
                'token': scope.token, 'group_id': scope.group_id, 'generation': scope.generation, 'url': url})
        for key in ('WAYLAND_DISPLAY', 'WAYLAND_SOCKET', 'DBUS_STARTER_ADDRESS', 'DBUS_STARTER_BUS_TYPE'):
            os.environ.pop(key, None)
        os.environ.update(DISPLAY=env['DISPLAY'], XAUTHORITY=str(auth), JOBAGENT_BROWSER_URL=url,
                          XDG_SESSION_TYPE='x11', DBUS_SESSION_BUS_ADDRESS=env['DBUS_SESSION_BUS_ADDRESS'])
        if tools:
            os.environ['XKB_CONFIG_ROOT'] = str(tools / 'xkb')
        yield url
    finally:
        (root / 'endpoint.json').unlink(missing_ok=True)
        os.close(reader)
        if writer != -1:
            os.close(writer)
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
        for child in reversed(children):
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill(); child.wait(timeout=3)
        for log in logs:
            log.close()
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
