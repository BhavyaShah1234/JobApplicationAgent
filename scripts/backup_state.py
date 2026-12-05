#!/usr/bin/env python3
"""Archive owner files with consistent SQLite snapshots, including uncheckpointed WAL data.

SQLite databases are individually consistent; this is not a transaction across
the database, vault and document files. Stop active work for such a restore point.
"""

from contextlib import closing
import os
from pathlib import Path
import sqlite3
import sys
import tarfile
import tempfile
import time


EXCLUDED = (
    'state/chrome-profile', 'state/desktop-browser', 'state/carvana-desktop',
    'state/logs', 'state/hitl', 'state/benchmarks',
)
DATABASE_SUFFIXES = ('.sqlite', '.sqlite3', '.db')


def excluded(name):
    """Exclude runtime browser state, logs, private benchmarks and lock files."""
    return (any(name == p or name.startswith(p + '/') for p in EXCLUDED)
            or (name.startswith('state/') and name.endswith(('.lock', '-wal', '-shm', '-journal'))))


def backup(root, destination, with_outputs=False):
    """Create a private archive without copying live SQLite files or their journals.

    Args:
        root: Project root containing data and state.
        destination: New archive path; an existing archive is never overwritten.
        with_outputs: Include generated documents when true.
    """
    root, destination = Path(root).resolve(), Path(destination).resolve()
    items = ['data', 'state'] + (['outputs'] if with_outputs else [])
    databases = []
    for folder, dirs, files in os.walk(root / 'state', followlinks=False):
        dirs[:] = [d for d in dirs if not excluded((Path(folder) / d).relative_to(root).as_posix())]
        for name in files:
            source = Path(folder) / name
            rel = source.relative_to(root).as_posix()
            if not source.is_symlink() and not excluded(rel) and source.suffix in DATABASE_SUFFIXES:
                databases.append((source, rel))
    omitted = {rel + suffix for _, rel in databases for suffix in ('', '-wal', '-shm', '-journal')}

    def keep(info):
        if excluded(info.name) or info.name in omitted:
            return None
        if info.isfile() and info.name.startswith('state/') and Path(info.name).suffix in DATABASE_SUFFIXES:
            raise RuntimeError('A state database appeared during backup; retry with state writers idle')
        return info

    with tempfile.TemporaryDirectory(prefix='.agent-backup-', dir=destination.parent) as scratch:
        snapshots = []
        for index, (source, rel) in enumerate(databases):
            target = Path(scratch) / f'{index}.sqlite'
            target.touch(mode=0o600)
            deadline = time.monotonic() + 30

            def progress(status, remaining, total):
                if time.monotonic() > deadline:
                    raise TimeoutError('SQLite snapshot exceeded 30 seconds; retry after active writes finish')

            with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True, timeout=5)) as reader:
                with closing(sqlite3.connect(target)) as writer:
                    reader.backup(writer, pages=256, progress=progress, sleep=0.05)
                    writer.execute('PRAGMA journal_mode=DELETE')
                    if writer.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                        raise RuntimeError('SQLite snapshot failed its integrity check')
            snapshots.append((target, rel))
        archive = Path(scratch) / 'archive.tar.gz'
        with archive.open('xb') as stream:
            archive.chmod(0o600)
            with tarfile.open(fileobj=stream, mode='w:gz') as output:
                for item in items:
                    output.add(root / item, arcname=item, filter=keep)
                for source, rel in snapshots:
                    output.add(source, arcname=rel)
        # link is atomic and refuses an existing destination, unlike replace().
        os.link(archive, destination)


if __name__ == '__main__':
    backup(sys.argv[1], sys.argv[2], '--with-outputs' in sys.argv[3:])
