"""Shared apply command boundaries record remote entry for full and phase workers."""

from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

import pytest

from jobagent.execution import context as C, store as S
from jobagent.progress import job_command


@pytest.fixture
def world(tmp_path, monkeypatch):
    from jobagent.config import Settings, get_settings
    from jobagent.tools import queue_ingest
    settings = Settings(_env_file=None, state_dir=tmp_path / 'state', data_dir=tmp_path / 'data',
                        outputs_dir=tmp_path / 'outputs')
    for name in ('state', 'data', 'outputs'):
        path = getattr(settings, name + '_dir')
        path.mkdir()
        monkeypatch.setenv(name.upper() + '_DIR', str(path))
    monkeypatch.delenv(C.ENVIRONMENT, raising=False)
    C._SEEN.clear()
    get_settings.cache_clear()
    conn = queue_ingest.connect(settings)
    conn.executescript("""INSERT INTO companies(id,company,company_key) VALUES(1,'Acme','acme');
        INSERT INTO jobs(id,url,company,company_id,job_id,status) VALUES
        (1,'https://jobs.test/acme/1','Acme',1,'1','queued');""")
    S.ensure_schema(conn)
    try:
        yield settings, conn
    finally:
        C._SEEN.clear()
        conn.close()
        get_settings.cache_clear()


def complete(conn, run, task):
    attempt = S.claim_task(conn, run['id'], 'prerequisite', task_id=task['id'])
    S.finish_attempt(conn, attempt['id'], attempt['token'], outcome='succeeded',
                     receipt_ref='accepted/prerequisite.json', receipt_sha256='a' * 64)
    S.acknowledge_stopped(conn, attempt['id'], attempt['token'], 'not_launched')
    S.accept_manifest(conn, attempt['id'], attempt['token'], 'accepted/manifest.json', 'b' * 64)


@pytest.mark.parametrize('kind', ['full', 'apply'])
def test_actual_apply_decorator_marks_remote_entry_before_failure_for_all_worker_layouts(world, monkeypatch, kind):
    import json
    settings, conn = world
    run = S.create_execution(conn, str(uuid4()), {'mode': 'single' if kind == 'full' else 'multi-phase',
                                                'scope': {'job_ids': [1]}})
    dependencies = []
    if kind == 'apply':
        prep = S.add_task(conn, run['id'], 'prepare', job_id=1)
        complete(conn, run, prep)
        docs = S.add_task(conn, run['id'], 'documents', job_id=1, depends_on=[prep['id']])
        complete(conn, run, docs)
        dependencies = [docs['id']]
    task = S.add_task(conn, run['id'], kind, job_id=1, depends_on=dependencies)
    group = S.reserve_group(conn, run['id'], 'group-1', 4096)
    S.confirm_group_running(conn, group['id'], 1, 'runtime:application')
    attempt = S.claim_task(conn, run['id'], 'application', group_id=group['id'], task_id=task['id'])
    S.start_attempt(conn, attempt['id'], attempt['token'], 'runtime:application')
    root = settings.state_dir / 'runtime' / attempt['id']
    root.mkdir(parents=True)
    scope = C.Scope(run['id'], task['id'], attempt['id'], attempt['token'], group['id'], 1, kind,
                    settings.state_dir, root, settings.state_dir / 'snapshot', settings.outputs_dir, 1, None)
    from jobagent.execution.group import write_private
    scope_path = root / 'scope.json'
    write_private(scope_path, {'version': 1, **{key: str(value) if isinstance(value, Path) else value
                                             for key, value in asdict(scope).items()}})
    monkeypatch.setenv(C.ENVIRONMENT, str(scope_path))
    directory = scope.private_outputs / 'acme/1'
    directory.mkdir(parents=True)
    (directory / 'jd.json').write_text(json.dumps({'company': 'Acme', 'source_url': 'https://jobs.test/acme/1'}))
    @job_command('apply')
    def application(job_dir):
        assert S.get_attempt(conn, attempt['id'])['entered_application'] == 1
        raise RuntimeError('simulated remote form failure')
    with pytest.raises(RuntimeError, match='simulated remote form failure'):
        application(str(directory))
    S.finish_attempt(conn, attempt['id'], attempt['token'], outcome='failed')
    stopped = S.acknowledge_stopped(conn, attempt['id'], attempt['token'], 'runtime:application')
    assert stopped['reconciliation_required'] == 1
    permit = dict(conn.execute("SELECT * FROM execution_permits WHERE resource LIKE 'account:%' AND state='held'").fetchone())
    with pytest.raises(S.Conflict):
        S.release_resource(conn, permit['id'], attempt['id'], attempt['token'])
    assert conn.execute("SELECT COUNT(*) FROM execution_permits WHERE state='held'").fetchone()[0] == 1


def test_unmanaged_apply_decorator_does_not_create_execution_rows(world, monkeypatch):
    _, conn = world
    monkeypatch.setattr(C, 'current', lambda: None)
    @job_command('apply')
    def application(job_dir):
        return 'legacy result'
    assert application('outputs/acme/1') == 'legacy result'
    assert conn.execute('SELECT COUNT(*) FROM execution_attempts').fetchone()[0] == 0
    assert conn.execute('SELECT COUNT(*) FROM execution_permits').fetchone()[0] == 0
