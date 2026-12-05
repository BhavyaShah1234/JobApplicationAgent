"""Short private scratch paths, cleaned only after the attempt's children stop."""

import os
from pathlib import Path
import shutil
import stat
import tempfile

from jobagent.execution.group import read_private, write_private

BASE_ROOT = Path('/tmp')


def _base():
    root = BASE_ROOT / ('jobagent31-' + str(os.getuid()))
    try:
        root.mkdir(mode=0o700)
    except FileExistsError:
        pass
    metadata = root.lstat()
    if not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != os.getuid() or stat.S_IMODE(metadata.st_mode) != 0o700:
        raise RuntimeError('Managed scratch parent is not private and owned')
    return root


def create(scope, backend):
    """Create scratch under a short owner-only parent; never reuse a fixed profile."""
    scope.assert_live()
    if backend not in {'container', 'process'}:
        raise ValueError('Unknown scratch runtime backend')
    path = Path(tempfile.mkdtemp(prefix='a-', dir=_base()))
    info = path.lstat()
    write_private(scope.runtime_root / 'temporary.json', {'version': 1, 'attempt_id': scope.attempt_id,
        'token': scope.token, 'backend': backend, 'path': str(path), 'inode': info.st_ino, 'device': info.st_dev})
    os.environ['TMPDIR'] = str(path)
    tempfile.tempdir = None
    return path


def cleanup(runtime_root, attempt_id, token, *, backend=None):
    """Remove only the recorded same-incarnation scratch after physical stop.

    Args:
        runtime_root: Trusted attempt directory containing its private descriptor.
        attempt_id: Physically stopped attempt UUID.
        token: Its exact fencing token.
        backend: Optional host-side restriction; container scratch is not host scratch.

    Returns:
        Whether scratch was absent or safely removed. Ambiguity raises, never deletes.
    """
    descriptor = Path(runtime_root) / 'temporary.json'
    if not descriptor.exists():
        return True
    record = read_private(descriptor)
    if (record.get('attempt_id'), record.get('token')) != (attempt_id, token):
        raise RuntimeError('Scratch descriptor names another attempt')
    if backend is not None and record.get('backend') != backend:
        return False
    path = Path(record['path'])
    if path.parent != BASE_ROOT / ('jobagent31-' + str(os.getuid())) or not path.name.startswith('a-'):
        raise RuntimeError('Scratch path is outside its owned parent')
    _base()
    try:
        info = path.lstat()
    except FileNotFoundError:
        return True
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or (info.st_ino, info.st_dev) != (record['inode'], record['device'])):
        raise RuntimeError('Scratch directory incarnation changed')
    shutil.rmtree(path)
    return True
