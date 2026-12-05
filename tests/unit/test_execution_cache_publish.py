"""Accepted cache publication uses actual SQLite, skill graphs and replay intents."""

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
import json

import pytest

from jobagent.execution import artifacts as A, cache_publish as P, context as C, store as S
from jobagent.tools import skillgraph as SG
from jobagent.tools.research import CompanyProfile, Claim, render_md


JD = {'company': 'Acme', 'title': 'Engineer', 'source_url': 'https://jobs.test/acme/1'}
POSTING = SG.jd_key(JD)


def graph(*items):
    value = SG.Graph()
    role = SG.ensure_role(value, 'backend', 'Backend Engineer')
    for posting, skill, fingerprint in items:
        value.postings[posting] = {'role': 'backend', 'fp': fingerprint}
        duty = value.add('duty', 'backend services', source=posting)
        node = value.add('skill', skill, 'language', source=posting)
        value.link(role, duty, posting)
        value.link(duty, node, posting)
    value.version = 1
    return value


def profile(label):
    value = CompanyProfile(name='Acme', website='https://acme.test',
                           what_they_do=[Claim(text=label, sources=[1])],
                           sources={1: {'kind': 'official', 'url': 'https://acme.test'}},
                           researched_at='2026-12-05T12:00:00+00:00')
    return value.model_dump_json(indent=2), render_md(value)


@pytest.fixture
def world(tmp_path, monkeypatch):
    from jobagent.config import get_settings
    from jobagent.tools import queue_ingest
    for name in ('state', 'data', 'outputs'):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(name.upper() + '_DIR', str(tmp_path / name))
    monkeypatch.delenv(C.ENVIRONMENT, raising=False)
    get_settings.cache_clear()
    settings = get_settings()
    (settings.data_dir / 'templates').mkdir()
    (settings.data_dir / 'templates/resume.tex').write_text(r'\href{https://github.com/test-owner}{GitHub}')
    (settings.state_dir / 'skills').mkdir()
    (settings.state_dir / 'companies').mkdir()
    (settings.state_dir / 'github').mkdir()
    (settings.state_dir / 'github/test-owner.json').write_text(json.dumps({'repos': [
        {'full_name': 'other/contributed', 'url': 'https://github.com/other/contributed', 'owned': False}]}))
    base = graph((POSTING, 'Python', 'old'), ('unrelated', 'Go', 'same'))
    (settings.state_dir / 'skills/graph.json').write_text(json.dumps(base.to_dict()))
    (settings.state_dir / 'skills/approved.json').write_text('["Python"]')
    for suffix, text in zip(('.json', '.md'), profile('Old research')):
        (settings.state_dir / ('companies/acme' + suffix)).write_text(text)
    conn = queue_ingest.connect(settings)
    conn.executescript("""INSERT INTO companies(id,company,company_key) VALUES(1,'Acme','acme');
        INSERT INTO jobs(id,url,company,company_id,status) VALUES
        (1,'https://jobs.test/acme/1','Acme',1,'queued');""")
    S.ensure_schema(conn)
    run = S.create_execution(conn, str(uuid4()), {'mode': 'multi-phase', 'scope': {'job_ids': [1]}})
    task = S.add_task(conn, run['id'], 'prepare', job_id=1, input_fingerprint='a' * 64)
    group = S.reserve_group(conn, run['id'], 'group-1', 2048)
    S.confirm_group_running(conn, group['id'], 1, 'runtime:fixture')
    attempt = S.claim_task(conn, run['id'], 'one', group_id=group['id'])
    S.start_attempt(conn, attempt['id'], attempt['token'], 'runtime:fixture')
    runtime = settings.state_dir / 'runtime' / attempt['id']
    runtime.mkdir(parents=True)
    snapshot = settings.state_dir / 'snapshots' / run['id']
    A.snapshot_inputs(snapshot, {'data': settings.data_dir, 'state/skills': settings.state_dir / 'skills',
        'state/companies': settings.state_dir / 'companies', 'state/github': settings.state_dir / 'github'}, trusted_roots=[settings.data_dir, settings.state_dir])
    scope = C.Scope(run['id'], task['id'], attempt['id'], attempt['token'], group['id'], 1,
                    'prepare', settings.state_dir, runtime, snapshot, settings.outputs_dir, 1, None)
    A.prepare_attempt(scope, snapshot)
    folder = scope.private_outputs / 'acme/1'
    folder.mkdir(parents=True)
    (folder / 'jd.json').write_text(json.dumps(JD))
    try:
        yield SimpleNamespace(scope=scope, conn=conn, settings=settings, base=base)
    finally:
        conn.close()
        get_settings.cache_clear()


def accepted(world, incoming=None, extra=None):
    scope, conn = world.scope, world.conn
    paths = ['outputs/acme/1/jd.json']
    if incoming is not None:
        (scope.private_state / 'skills/graph.json').write_text(json.dumps(incoming.to_dict()))
        paths.append('state/skills/graph.json')
    for relative, text in (extra or {}).items():
        target = scope.runtime_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        paths.append(relative)
    result = A.build_receipt(scope, paths, input_fingerprint='a' * 64)
    S.finish_attempt(conn, scope.attempt_id, scope.token, outcome='succeeded',
                     receipt_ref=result['path'], receipt_sha256=result['sha256'])
    S.acknowledge_stopped(conn, scope.attempt_id, scope.token, 'runtime:fixture')
    published = A.publish_receipt(conn, scope, result['path'], expected_fingerprint='a' * 64,
                                  publish_root=scope.state_root / 'versions')
    S.accept_manifest(conn, scope.attempt_id, scope.token, published['path'], published['sha256'])
    return published


def publish(world, result):
    return P.publish_caches(world.conn, world.scope, result, world.settings)


def test_graph_merges_only_changed_posting_and_preserves_concurrent_unrelated_support(world):
    incoming = graph((POSTING, 'Rust', 'new'), ('unrelated', 'Go', 'same'))
    result = accepted(world, incoming)
    concurrent = graph((POSTING, 'Python', 'old'), ('unrelated', 'Go', 'same'), ('later', 'Python', 'later'))
    (world.settings.state_dir / 'skills/graph.json').write_text(json.dumps(concurrent.to_dict()))
    response = publish(world, result)
    merged = SG.load(world.settings)
    assert response['graph'] == {'changed_postings': [POSTING], 'updated': True}
    assert set(merged.postings) == {POSTING, 'unrelated', 'later'}
    assert merged.postings[POSTING]['fp'] == 'new'
    assert merged.nodes['skill:python']['sources'] == ['later']
    assert merged.nodes['skill:rust']['sources'] == [POSTING]
    assert all(edge['weight'] == len(set(edge['postings'])) for edge in merged.edges.values())
    assert merged.version == 2
    assert publish(world, result)['idempotent'] is True
    assert SG.load(world.settings).version == 2


def test_same_posting_concurrent_change_is_preserved_as_conflict(world):
    incoming = graph((POSTING, 'Rust', 'new'), ('unrelated', 'Go', 'same'))
    result = accepted(world, incoming)
    concurrent = graph((POSTING, 'Java', 'newer-global'), ('unrelated', 'Go', 'same'))
    path = world.settings.state_dir / 'skills/graph.json'
    path.write_text(json.dumps(concurrent.to_dict()))
    before = path.read_bytes()
    response = publish(world, result)
    assert response['conflicts'][0]['posting'] == POSTING
    assert path.read_bytes() == before


def test_graph_never_promotes_approval_files_or_arbitrary_owned_node_attributes(world):
    incoming = graph((POSTING, 'Rust', 'new'), ('unrelated', 'Go', 'same'))
    incoming.nodes['skill:rust']['owned'] = True
    result = accepted(world, incoming, {'state/skills/approved.json': '["Rust"]'})
    response = publish(world, result)
    assert 'state/skills/approved.json' in response['excluded']
    assert json.loads((world.settings.state_dir / 'skills/approved.json').read_text()) == ['Python']
    assert 'owned' not in SG.load(world.settings).nodes['skill:rust']


def test_graph_alias_collision_and_unassigned_posting_changes_are_rejected(world):
    incoming = graph((POSTING, 'Rust', 'new'), ('unrelated', 'Go', 'same'))
    incoming.nodes['skill:rust']['aliases'] = ['Go']
    result = accepted(world, incoming)
    before = (world.settings.state_dir / 'skills/graph.json').read_bytes()
    with pytest.raises(P.CachePublicationError, match='aliases'):
        publish(world, result)
    assert (world.settings.state_dir / 'skills/graph.json').read_bytes() == before


def test_foreign_posting_delta_cannot_remove_unrelated_global_knowledge(world):
    incoming = graph((POSTING, 'Python', 'old'))
    result = accepted(world, incoming)
    with pytest.raises(P.CachePublicationError, match='assigned JD'):
        publish(world, result)
    assert 'unrelated' in SG.load(world.settings).postings


def test_research_pair_crash_replays_missing_member_before_marking_complete(world, monkeypatch):
    new_json, new_md = profile('New source-grounded research')
    result = accepted(world, extra={'state/companies/acme.json': new_json, 'state/companies/acme.md': new_md})
    original = P._atomic
    def fail_after_json(path, raw):
        original(path, raw)
        if path == world.settings.state_dir / 'companies/acme.json':
            raise RuntimeError('simulated coordinator death after first member')
    monkeypatch.setattr(P, '_atomic', fail_after_json)
    with pytest.raises(RuntimeError):
        publish(world, result)
    assert world.conn.execute("SELECT COUNT(*) FROM kv WHERE key LIKE 'execution-cache:%'").fetchone()[0] == 0
    assert (world.settings.state_dir / 'companies/acme.json').read_text() == new_json
    assert (world.settings.state_dir / 'companies/acme.md').read_text() != new_md
    monkeypatch.setattr(P, '_atomic', original)
    assert not publish(world, result)['conflicts']
    assert (world.settings.state_dir / 'companies/acme.md').read_text() == new_md
    assert world.conn.execute("SELECT COUNT(*) FROM kv WHERE key LIKE 'execution-cache:%'").fetchone()[0] == 1


def test_research_cas_preserves_newer_pair_and_rejects_mixed_representation(world):
    incoming_json, incoming_md = profile('Private new research')
    result = accepted(world, extra={'state/companies/acme.json': incoming_json, 'state/companies/acme.md': incoming_md})
    newer = profile('Concurrent newer research')
    for suffix, text in zip(('.json', '.md'), newer):
        (world.settings.state_dir / ('companies/acme' + suffix)).write_text(text)
    response = publish(world, result)
    assert response['conflicts'] and response['published'] == []
    assert (world.settings.state_dir / 'companies/acme.json').read_text() == newer[0]
    assert (world.settings.state_dir / 'companies/acme.md').read_text() == newer[1]


def test_graph_save_crash_replay_does_not_increment_version_twice(world, monkeypatch):
    result = accepted(world, graph((POSTING, 'Rust', 'new'), ('unrelated', 'Go', 'same')))
    original = SG.save
    calls = []
    def fault(*args, **kwargs):
        calls.append(1)
        original(*args, **kwargs)
        raise RuntimeError('simulated death after graph save')
    monkeypatch.setattr(SG, 'save', fault)
    with pytest.raises(RuntimeError):
        publish(world, result)
    assert SG.load(world.settings).version == 2
    monkeypatch.setattr(SG, 'save', original)
    publish(world, result)
    assert SG.load(world.settings).version == 2 and len(calls) == 1


def test_new_generated_owned_card_without_inventory_provenance_is_not_promoted(world):
    value = {'full_name': 'test-owner/imagined', 'url': 'https://github.com/test-owner/imagined', 'owned': True,
             'tech_stack': ['Rust']}
    result = accepted(world, extra={'state/github/cards/test-owner__imagined.json': json.dumps(value)})
    response = publish(world, result)
    assert response['conflicts']
    assert not (world.settings.state_dir / 'github/cards/test-owner__imagined.json').exists()


def test_frozen_github_identity_and_official_inventory_allow_new_owned_card(world):
    value = {'full_name': 'test-owner/project', 'url': 'https://github.com/test-owner/project', 'owned': True}
    result = accepted(world, extra={'state/github/test-owner.json': json.dumps({'repos': [value]}),
        'state/github/cards/test-owner__project.json': json.dumps({**value, 'tech_stack': ['Python']})})
    response = publish(world, result)
    assert not response['conflicts']
    assert (world.settings.state_dir / 'github/cards/test-owner__project.json').is_file()


def test_tampered_or_unaccepted_cache_is_rejected_before_canonical_writes(world):
    incoming = graph((POSTING, 'Rust', 'new'), ('unrelated', 'Go', 'same'))
    result = accepted(world, incoming)
    path = Path(result['root']) / 'state/skills/graph.json'
    path.chmod(0o600)
    path.write_text('{}')
    before = (world.settings.state_dir / 'skills/graph.json').read_bytes()
    with pytest.raises(P.CachePublicationError, match='bytes'):
        publish(world, result)
    assert (world.settings.state_dir / 'skills/graph.json').read_bytes() == before


def test_github_existing_contributor_cannot_be_promoted_to_owner(world):
    changed = {'full_name': 'other/contributed', 'url': 'https://github.com/other/contributed', 'owned': True}
    result = accepted(world, extra={'state/github/test-owner.json': json.dumps({'repos': [changed]})})
    response = publish(world, result)
    assert response['conflicts']
    global_data = json.loads((world.settings.state_dir / 'github/test-owner.json').read_text())
    assert global_data['repos'][0]['owned'] is False


def test_research_inconsistent_markdown_pair_stays_private(world):
    incoming_json, _ = profile('New research')
    result = accepted(world, extra={'state/companies/acme.json': incoming_json,
                                   'state/companies/acme.md': 'Different profile content'})
    before = (world.settings.state_dir / 'companies/acme.json').read_bytes()
    response = publish(world, result)
    assert response['conflicts'] and response['published'] == []
    assert (world.settings.state_dir / 'companies/acme.json').read_bytes() == before


def test_post_snapshot_cache_deletion_is_preserved(world):
    incoming_json, incoming_md = profile('Private research after snapshot')
    result = accepted(world, extra={'state/companies/acme.json': incoming_json, 'state/companies/acme.md': incoming_md})
    for suffix in ('.json', '.md'):
        (world.settings.state_dir / ('companies/acme' + suffix)).unlink()
    assert publish(world, result)['conflicts']
    assert not (world.settings.state_dir / 'companies/acme.json').exists()


def test_skill_alias_addition_cannot_expand_ownership(world):
    incoming = graph((POSTING, 'Python', 'new'), ('unrelated', 'Go', 'same'))
    incoming.nodes['skill:python']['aliases'] = ['Rust']
    result = accepted(world, incoming)
    with pytest.raises(P.CachePublicationError, match='ownership'):
        publish(world, result)
    assert SG.load(world.settings).nodes['skill:python']['aliases'] == []


def test_valid_research_cannot_be_written_to_another_employer_namespace(world):
    incoming_json, incoming_md = profile('Private research')
    result = accepted(world, extra={'state/companies/unrelated.json': incoming_json,
                                   'state/companies/unrelated.md': incoming_md})
    assert publish(world, result)['conflicts']
    assert not (world.settings.state_dir / 'companies/unrelated.json').exists()
