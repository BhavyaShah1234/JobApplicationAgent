#!/usr/bin/env python3
"""Provision a committed native release; Docker is used only to obtain trusted tools.

The resulting process backend runs its own installed Python environment and X11
tools directly under user-systemd, without a container runtime dependency.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile


def run(args, **kwargs):
    """Run trusted provisioning arguments with bounded time and no shell."""
    return subprocess.run(args, check=True, text=kwargs.pop('text', True), capture_output=True,
                          timeout=kwargs.pop('timeout', 60), **kwargs)


def provision(revision, image, destination, python):
    """Create one immutable installed source release and private display toolchain."""
    revision = run(['git', 'rev-parse', '--verify', revision + '^{commit}']).stdout.strip()
    if not re.fullmatch(r'sha256:[a-f0-9]{64}', image):
        raise ValueError('Use an immutable trusted local image SHA-256')
    destination = Path(destination).resolve()
    if destination.exists():
        raise ValueError('Use a new release directory; existing releases are never changed')
    destination.mkdir(parents=True, mode=0o700)
    root, tools = destination / 'source', destination / 'tools'
    root.mkdir(); tools.mkdir()
    container = None
    try:
        archive = run(['git', 'archive', '--format=tar', revision], text=False).stdout
        with tempfile.TemporaryFile() as handle:
            handle.write(archive); handle.seek(0)
            with tarfile.open(fileobj=handle) as tar:
                # Git archive is trusted source, but still use the safe filter.
                tar.extractall(root, filter='data')
        container = run(['docker', 'run', '-d', '--network', 'none', '--memory', '1g',
                         '--read-only', '--entrypoint', 'sleep', image, 'infinity']).stdout.strip()
        if not re.fullmatch('[a-f0-9]{64}', container):
            raise RuntimeError('Tool source container identity is unavailable')
        def copy(source, target):
            target.parent.mkdir(parents=True, exist_ok=True)
            run(['docker', 'cp', '-L', container + ':' + source, str(target)])
        copy('/usr/local/bin/uv', tools / 'uv')
        # display._authority writes the private Xauthority file directly. The
        # image intentionally has no xauth executable; it is not a dependency.
        binaries = ('/usr/bin/Xvfb', '/usr/bin/x11vnc', '/usr/bin/xkbcomp')
        dependencies = set()
        for binary in binaries:
            copy(binary, tools / 'root' / binary.lstrip('/'))
            output = run(['docker', 'exec', container, 'ldd', binary]).stdout
            dependencies.update(re.findall(r'(/[A-Za-z0-9_./+-]+)', output))
        for library in sorted(dependencies):
            copy(library, tools / 'root' / library.lstrip('/'))
        copy('/usr/share/X11/xkb', tools / 'xkb')
        copy('/usr/share/novnc', tools / 'novnc')
        copy('/usr/lib/python3/dist-packages/websockify', tools / 'python/websockify')
        env = {**os.environ, 'UV_PROJECT_ENVIRONMENT': str(destination / 'venv'),
               'UV_CACHE_DIR': str(destination.parent / 'uv-cache'), 'UV_LINK_MODE': 'copy',
               'PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD': '1'}
        for name in ('PYTHONPATH', 'PYTHONHOME'):
            env.pop(name, None)
        run([str(tools / 'uv'), 'sync', '--frozen', '--no-editable', '--extra', 'dev',
             '--python', str(Path(python).absolute())], cwd=root, env=env, timeout=900)
        interpreter = destination / 'venv/bin/python'
        probe = run([str(interpreter), '-I', '-c',
                     'import jobagent,json,sys;from pathlib import Path;print(json.dumps({"version":list(sys.version_info[:2]),"origin":str(Path(jobagent.__file__).resolve())}))'], env=env)
        origin = Path(json.loads(probe.stdout)['origin'])
        if not origin.is_relative_to(destination / 'venv') or 'site-packages' not in origin.parts:
            raise RuntimeError('Native probe did not import the installed immutable release')
        inventory = {str(path.relative_to(destination)): hashlib.sha256(path.read_bytes()).hexdigest()
                     for path in destination.rglob('*') if path.is_file() and not path.is_symlink()
                     and 'uv-cache' not in path.parts and '__pycache__' not in path.parts}
        inventory_path = destination / 'inventory.json'
        inventory_path.write_text(json.dumps(inventory, sort_keys=True))
        inventory_path.chmod(0o600)
        record = {'version': 1, 'revision': revision, 'image': image,
                  'python': str(interpreter), 'tools': str(tools), 'inventory': 'inventory.json',
                  'python_sha256': hashlib.sha256(interpreter.read_bytes()).hexdigest(),
                  'inventory_sha256': hashlib.sha256(inventory_path.read_bytes()).hexdigest(),
                  'probe': probe.stdout.strip()}
        (destination / 'release.json').write_text(json.dumps(record, indent=2))
        (destination / 'release.json').chmod(0o600)
        for path in destination.rglob('*'):
            if path.is_file() and not path.is_symlink():
                path.chmod(path.stat().st_mode & ~0o222)
        print(str(destination / 'release.json'))
    finally:
        if container is not None:
            run(['docker', 'rm', '-f', container])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--revision', required=True)
    parser.add_argument('--image', required=True)
    parser.add_argument('--destination', required=True)
    parser.add_argument('--python', default='/usr/bin/python3.14')
    args = parser.parse_args()
    provision(args.revision, args.image, args.destination, args.python)


if __name__ == '__main__':
    main()
