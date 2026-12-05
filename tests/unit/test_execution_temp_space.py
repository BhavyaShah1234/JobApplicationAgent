"""Scratch cleanup binds the exact stopped attempt and directory incarnation."""

import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from jobagent.execution import temp_space as T


@pytest.fixture
def scope(tmp_path, monkeypatch):
    monkeypatch.setattr(T, 'BASE_ROOT', tmp_path)
    monkeypatch.setenv('TMPDIR', '/tmp')
    root = tmp_path / 'runtime'
    root.mkdir()
    try:
        yield SimpleNamespace(runtime_root=root, attempt_id=str(uuid4()), token=1, assert_live=lambda: None)
    finally:
        T.tempfile.tempdir = None


def test_exact_private_scratch_is_cleaned_only_by_matching_attempt(scope):
    first = T.create(scope, 'process')
    assert first.stat().st_mode & 0o077 == 0
    assert Path(os.environ['TMPDIR']) == first
    (first / 'owned.txt').write_text('phase scratch')
    with pytest.raises(RuntimeError):
        T.cleanup(scope.runtime_root, str(uuid4()), 1)
    assert first.exists()
    assert T.cleanup(scope.runtime_root, scope.attempt_id, 1, backend='process')
    assert not first.exists()
    assert T.cleanup(scope.runtime_root, scope.attempt_id, 1)


def test_host_never_deletes_a_container_namespace_scratch_path(scope):
    first = T.create(scope, 'container')
    assert not T.cleanup(scope.runtime_root, scope.attempt_id, 1, backend='process')
    assert first.exists()


def test_replaced_directory_or_private_parent_symlink_is_not_removed(scope, tmp_path):
    first = T.create(scope, 'process')
    saved = first.with_name(first.name + '-saved')
    first.rename(saved)
    first.mkdir()
    with pytest.raises(RuntimeError):
        T.cleanup(scope.runtime_root, scope.attempt_id, 1)
    assert first.exists() and saved.exists()
    first.rmdir(); saved.rename(first)
    assert T.cleanup(scope.runtime_root, scope.attempt_id, 1)


def test_nonprivate_parent_refuses_allocation(scope, tmp_path):
    parent = tmp_path / ('jobagent31-' + str(os.getuid()))
    parent.mkdir(mode=0o755)
    parent.chmod(0o755)
    with pytest.raises(RuntimeError):
        T.create(scope, 'process')
