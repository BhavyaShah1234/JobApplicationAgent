"""Verified stopped/OOM observations survive runtime rejection and shutdown."""

from dataclasses import asdict
import json
from types import SimpleNamespace

import pytest

from jobagent.execution import runtime as R
from jobagent.execution.group import write_private
from test_execution_coordinator_independent import managed, owner


def stopped_status(group):
    return R.RuntimeStatus(group['ref'], False, True, 2048 * 1024**2, 0, 0, True, None)


def test_unexpected_oom_is_recorded_before_runtime_rejection(managed):
    supervisor, conn, run, snapshot = managed
    group, _, _ = owner(managed)
    write_private(group['root'] / 'runtime.json', {'version': 1, **asdict(group['ref'])})
    backend = SimpleNamespace(inspect=lambda ref: stopped_status(group))
    with pytest.raises(R.RuntimeUnavailable, match='unexpectedly stopped'):
        supervisor._groups(conn, run, backend, snapshot)
    record = dict(conn.execute('SELECT * FROM execution_group_observations').fetchone())
    assert record['oom_killed'] == 1
    assert record['memory_bytes'] == 0
    samples = [json.loads(line) for line in (supervisor._execution_root(run['id']) / 'runtime-metrics.jsonl').read_text().splitlines()]
    assert samples[-1]['oom_killed'] == 1
    assert samples[-1]['peak_memory_bytes'] is None


def test_confirmed_stop_persists_its_final_oom_status(managed):
    supervisor, conn, run, _ = managed
    group, _, _ = owner(managed)
    write_private(group['root'] / 'runtime.json', {'version': 1, **asdict(group['ref'])})
    backend = SimpleNamespace(stop=lambda ref: stopped_status(group))
    supervisor._stop_groups(conn, run, backend)
    assert conn.execute('SELECT oom_killed FROM execution_group_observations').fetchone()[0] == 1
    assert conn.execute('SELECT state FROM execution_groups').fetchone()[0] == 'stopped'


def test_child_oom_survives_final_sample_and_missing_io_stays_unknown(managed, monkeypatch, tmp_path):
    from dataclasses import replace
    supervisor, conn, run, _ = managed
    group, _, _ = owner(managed)
    kernel = tmp_path / 'cgroup'
    kernel.mkdir()
    (kernel / 'memory.events').write_text('oom 1\noom_kill 1\n')
    (kernel / 'memory.peak').write_text('123456')
    (kernel / 'cpu.stat').write_text('usage_usec 123\n')
    monkeypatch.setattr(R, '_CGROUP_ROOT', kernel)
    # The enclosing controller survives a child's OOM, so Docker's main-process
    # OOMKilled flag is false. The kernel still records that child kill.
    observed = R.RuntimeStatus(group['ref'], True, False, 2048 * 1024**2, 0, 1234, False, '/')
    supervisor._observe(conn, run, group, observed)
    row = conn.execute('SELECT * FROM execution_group_observations').fetchone()
    assert row['oom_killed'] == 1
    assert row['io_read_bytes'] is None and row['io_write_bytes'] is None
    supervisor._observe(conn, run, group, replace(observed, running=False, stopped=True, cgroup=None))
    assert conn.execute('SELECT oom_killed FROM execution_group_observations').fetchone()[0] == 1
