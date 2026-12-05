"""The real CLI apply boundary marks remote entry only after safe preflight."""

from dataclasses import asdict
import json
from pathlib import Path
from uuid import uuid4

import pytest

from jobagent.execution import context as C, store as S
from jobagent.tools.pipeline import Pipeline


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


def owned(world, monkeypatch, kind):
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
    return scope, directory


def cli_preflight(monkeypatch, *, documents_fail=False):
    from jobagent import main
    monkeypatch.setattr(main, '_stop_if_unavailable', lambda *args: None)
    monkeypatch.setattr(main, '_require_model_service', lambda *args: None)
    def documents(*args):
        if documents_fail:
            raise RuntimeError('documents preflight failed')
    monkeypatch.setattr(main, '_stop_if_documents_invalid', documents)
    class Workflow:
        def stage(self, *args):
            return {}
        def mark(self, *args, **kwargs):
            pass
    monkeypatch.setattr(main, '_lock_job', lambda *args: (None, Workflow()))


def invoke(directory):
    return Pipeline._invoke('apply', job_dir=str(directory), company='acme', no_submit=True,
                            browser_mode='docker', filling_strategy='experimental', skip_model_check=True)


@pytest.mark.parametrize('kind', ['full', 'apply'])
def test_real_cli_apply_marks_entry_after_preflight_for_full_and_phase_workers(world, monkeypatch, kind):
    _, conn = world
    scope, directory = owned(world, monkeypatch, kind)
    cli_preflight(monkeypatch)
    from jobagent.tools import vault
    def stop_at_vault():
        assert S.get_attempt(conn, scope.attempt_id)['entered_application'] == 1
        raise RuntimeError('stopped before actual account or browser work')
    monkeypatch.setattr(vault, 'open_vault', stop_at_vault)
    with pytest.raises(RuntimeError, match='before actual account or browser'):
        invoke(directory)
    S.finish_attempt(conn, scope.attempt_id, scope.token, outcome='failed')
    stopped = S.acknowledge_stopped(conn, scope.attempt_id, scope.token, 'runtime:application')
    assert stopped['reconciliation_required'] == 1
    permit = dict(conn.execute("SELECT * FROM execution_permits WHERE resource LIKE 'account:%' AND state='held'").fetchone())
    with pytest.raises(S.Conflict):
        S.release_resource(conn, permit['id'], scope.attempt_id, scope.token)


@pytest.mark.parametrize('kind', ['full', 'apply'])
def test_documents_preflight_failure_remains_unentered_and_replayable(world, monkeypatch, kind):
    _, conn = world
    scope, directory = owned(world, monkeypatch, kind)
    cli_preflight(monkeypatch, documents_fail=True)
    from jobagent.tools import vault
    monkeypatch.setattr(vault, 'open_vault', lambda: pytest.fail('Vault/account work began after failed preflight'))
    with pytest.raises(RuntimeError, match='documents preflight failed'):
        invoke(directory)
    assert S.get_attempt(conn, scope.attempt_id)['entered_application'] == 0
    S.finish_attempt(conn, scope.attempt_id, scope.token, outcome='failed')
    stopped = S.acknowledge_stopped(conn, scope.attempt_id, scope.token, 'runtime:application')
    assert stopped['reconciliation_required'] == 0
    for row in conn.execute("SELECT id FROM execution_permits WHERE state='held'").fetchall():
        S.release_resource(conn, row[0], scope.attempt_id, scope.token)
    assert conn.execute("SELECT COUNT(*) FROM execution_permits WHERE state='held'").fetchone()[0] == 0


def test_unmanaged_real_cli_does_not_create_execution_entry_rows(world, monkeypatch):
    settings, conn = world
    directory = settings.outputs_dir / 'acme/1'
    directory.mkdir(parents=True)
    (directory / 'jd.json').write_text(json.dumps({'company': 'Acme', 'source_url': 'https://jobs.test/acme/1'}))
    cli_preflight(monkeypatch)
    from jobagent.tools import vault
    def stop_at_vault():
        raise RuntimeError('legacy vault boundary')
    monkeypatch.setattr(vault, 'open_vault', stop_at_vault)
    with pytest.raises(RuntimeError, match='legacy vault boundary'):
        invoke(directory)
    assert conn.execute('SELECT COUNT(*) FROM execution_attempts').fetchone()[0] == 0
    assert conn.execute('SELECT COUNT(*) FROM execution_permits').fetchone()[0] == 0


@pytest.mark.parametrize('kind', ['full', 'apply'])
def test_company_deferral_precedes_even_account_and_browser_preflight(world, monkeypatch, kind):
    _, conn = world
    scope, directory = owned(world, monkeypatch, kind)
    from jobagent import main
    def deferred(self, conn=None):
        raise C.PacingDeferred('Company quota is full')
    monkeypatch.setattr(C.Scope, 'require_company_reservation', deferred)
    monkeypatch.setattr(main, '_stop_if_unavailable', lambda *args: pytest.fail('Application preflight began after deferral'))
    with pytest.raises(C.PacingDeferred, match='quota'):
        invoke(directory)
    assert S.get_attempt(conn, scope.attempt_id)['entered_application'] == 0
    assert conn.execute("SELECT COUNT(*) FROM execution_permits WHERE resource LIKE 'account:%'").fetchone()[0] == 0
    assert conn.execute('SELECT COUNT(*) FROM applications').fetchone()[0] == 0
