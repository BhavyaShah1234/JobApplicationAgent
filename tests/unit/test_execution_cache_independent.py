"""Independent actual-receipt cache identity, CAS and graph merge counterexamples."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import threading
from types import SimpleNamespace
from uuid import uuid4

import pytest
import yaml

from jobagent.config import Settings, get_settings
from jobagent.execution import artifacts as A, cache_publish as CP, context as C, store as S
from jobagent.tools import queue_ingest, skillgraph as SG
from jobagent.tools.research import Claim, CompanyProfile, render_md


FINGERPRINT = 'd' * 64


def profile(text):
    value = CompanyProfile(name='Independent Company', website='https://independent.example.test',
        what_they_do=[Claim(text=text, sources=[1])],
        sources={1: {'kind': 'official', 'url': 'https://independent.example.test/about'}},
        researched_at='2026-12-05T00:00:00+00:00')
    return {'.json': value.model_dump_json(indent=2), '.md': render_md(value)}


def one_graph(jd, skill='Python', fingerprint='before'):
    graph = SG.Graph()
    posting = SG.jd_key(jd)
    role = SG.ensure_role(graph, 'software', 'Software Engineer')
    duty = graph.add('duty', 'build services', source=posting)
    node = graph.add('skill', skill, source=posting)
    graph.postings[posting] = {'role': 'software', 'fp': fingerprint}
    graph.link(role, duty, posting)
    graph.link(duty, node, posting)
    graph.version = 1
    return graph


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.delenv(C.ENVIRONMENT, raising=False)
    settings = Settings(_env_file=None, data_dir=tmp_path / 'data', state_dir=tmp_path / 'state', outputs_dir=tmp_path / 'outputs')
    for name in ('data', 'state', 'outputs'):
        getattr(settings, name + '_dir').mkdir()
        monkeypatch.setenv(name.upper() + '_DIR', str(getattr(settings, name + '_dir')))
    get_settings.cache_clear()
    (settings.data_dir / 'master_profile.yaml').write_text(yaml.safe_dump({'experience': [{'bullets': ['Built Python services.']}]}))
    for folder in ('companies', 'skills'):
        (settings.state_dir / folder).mkdir()
    for suffix, text in profile('Original supported company research').items():
        (settings.state_dir / ('companies/independent-company' + suffix)).write_text(text)
    conn = queue_ingest.connect(settings)
    S.ensure_schema(conn)
    with conn:
        conn.execute("INSERT INTO companies(id,company,company_key) VALUES(1,'Independent Company','independent company')")
    def make(number=1, *, snapshot_graph=None):
        jd = {'company': 'Independent Company', 'title': 'Software Engineer', 'source_url': f'https://independent.example.test/jobs/{number}'}
        with conn:
            jid = conn.execute("INSERT INTO jobs(url,company,company_id,job_id,status) VALUES(?,'Independent Company',1,?,'queued')",
                               (jd['source_url'], str(number))).lastrowid
        if snapshot_graph is not None:
            (settings.state_dir / 'skills/graph.json').write_text(json.dumps(snapshot_graph.to_dict()))
        run = S.create_execution(conn, str(uuid4()), {'mode': 'multi-phase', 'scope': {'job_ids': [jid]}})
        task = S.add_task(conn, run['id'], 'prepare', job_id=jid, input_fingerprint=FINGERPRINT)
        group = S.reserve_group(conn, run['id'], 'independent-' + str(number), 2048)
        identity = 'runtime:' + str(number)
        S.confirm_group_running(conn, group['id'], 1, identity)
        attempt = S.claim_task(conn, run['id'], 'independent-cache-review', group_id=group['id'])
        S.start_attempt(conn, attempt['id'], attempt['token'], identity)
        runtime = settings.state_dir / 'runtime' / attempt['id']
        runtime.mkdir(parents=True)
        scope = C.Scope(run['id'], task['id'], attempt['id'], attempt['token'], group['id'], 1, 'prepare', settings.state_dir,
            runtime, settings.state_dir / 'snapshots' / run['id'], settings.outputs_dir, jid, None)
        A.snapshot_inputs(scope.snapshot_root, {'data': settings.data_dir, 'state/companies': settings.state_dir / 'companies',
            'state/skills': settings.state_dir / 'skills'}, trusted_roots=[tmp_path])
        A.prepare_attempt(scope, scope.snapshot_root)
        directory = scope.private_outputs / 'independent-company' / str(number)
        directory.mkdir(parents=True)
        (directory / 'jd.json').write_text(json.dumps(jd))
        return SimpleNamespace(conn=conn, settings=settings, scope=scope, identity=identity, jd=jd)
    try:
        yield make
    finally:
        conn.close()
        get_settings.cache_clear()


def accept(value, *, incoming=None, files=None):
    paths = [f'outputs/independent-company/{value.jd["source_url"].rsplit("/", 1)[-1]}/jd.json']
    if incoming is not None:
        files = dict(files or {}) | {'state/skills/graph.json': json.dumps(incoming.to_dict())}
    for relative, text in (files or {}).items():
        path = value.scope.runtime_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        paths.append(relative)
    receipt = A.build_receipt(value.scope, paths, input_fingerprint=FINGERPRINT)
    S.finish_attempt(value.conn, value.scope.attempt_id, value.scope.token, outcome='succeeded',
        receipt_ref=receipt['path'], receipt_sha256=receipt['sha256'])
    S.acknowledge_stopped(value.conn, value.scope.attempt_id, value.scope.token, value.identity)
    value.published = A.publish_receipt(value.conn, value.scope, receipt['path'], expected_fingerprint=FINGERPRINT,
        publish_root=value.settings.state_dir / 'versions')
    S.accept_manifest(value.conn, value.scope.attempt_id, value.scope.token, value.published['path'], value.published['sha256'])
    return value


def publish(value, conn=None):
    return CP.publish_caches(conn or value.conn, value.scope, value.published, value.settings)


def test_deleted_post_snapshot_research_pair_is_not_resurrected(world):
    value = world()
    incoming = {'state/companies/independent-company' + suffix: text for suffix, text in profile('Private newer company research').items()}
    accept(value, files=incoming)
    for suffix in ('.json', '.md'):
        (value.settings.state_dir / ('companies/independent-company' + suffix)).unlink()
    response = publish(value)
    assert response['conflicts'], 'Removing a previously frozen cache is a concurrent edit, not permission to recreate it'
    assert not (value.settings.state_dir / 'companies/independent-company.json').exists()
    assert not (value.settings.state_dir / 'companies/independent-company.md').exists()


def test_profile_cannot_be_published_under_another_company_cache_filename(world):
    value = world()
    incoming = {'state/companies/unrelated-company' + suffix: text for suffix, text in profile('A cited profile with the wrong destination').items()}
    accept(value, files=incoming)
    try:
        response = publish(value)
    except CP.CachePublicationError:
        pass
    else:
        assert response['conflicts'], 'Valid research content must still match its destination company identity'
    assert not (value.settings.state_dir / 'companies/unrelated-company.json').exists()


def test_new_alias_cannot_turn_python_prose_into_rust_ownership(world):
    jd = {'source_url': 'https://independent.example.test/jobs/1'}
    base = one_graph(jd)
    value = world(snapshot_graph=base)
    before = SG.owned_with_evidence(base, [], value.settings)
    assert 'python' in before and 'rust' not in before
    incoming = SG.Graph(deepcopy(base.to_dict()))
    incoming.postings[SG.jd_key(value.jd)]['fp'] = 'new-posting-content'
    incoming.nodes['skill:python']['aliases'].append('Rust')
    accept(value, incoming=incoming)
    try:
        publish(value)
    except CP.CachePublicationError:
        pass
    actual = SG.load(value.settings)
    assert 'rust' not in SG.owned_with_evidence(actual, [], value.settings), (
        'A new unproved graph alias must not promote candidate skill ownership from unrelated Python evidence')


def test_same_posting_replacement_retracts_old_support_in_actual_saved_graph(world):
    base = one_graph({'source_url': 'https://independent.example.test/jobs/1'})
    value = world(snapshot_graph=base)
    incoming = one_graph(value.jd, 'Rust', 'new')
    accept(value, incoming=incoming)
    publish(value)
    graph = SG.load(value.settings)
    posting = SG.jd_key(value.jd)
    assert graph.find('skill', 'Python') is None
    assert graph.find('skill', 'Rust') is not None
    assert all(posting in edge['postings'] and edge['weight'] == 1 for edge in graph.edges.values())


def test_two_distinct_posting_receipts_merge_concurrently_without_losing_support(world):
    first, second = world(1), world(2)
    accept(first, incoming=one_graph(first.jd, 'Python', 'one'))
    accept(second, incoming=one_graph(second.jd, 'Rust', 'two'))
    barrier = threading.Barrier(2)
    def run(value):
        conn = value.scope.connect(validate=False)
        try:
            barrier.wait(timeout=5)
            return publish(value, conn)
        finally:
            conn.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, (first, second)))
    assert all(not result['conflicts'] for result in results)
    saved = SG.load(first.settings)
    assert set(saved.postings) == {SG.jd_key(first.jd), SG.jd_key(second.jd)}
    assert saved.find('skill', 'Python') and saved.find('skill', 'Rust')


def test_current_owner_token_is_rechecked_even_after_successful_stop(world):
    value = world()
    accept(value, incoming=one_graph(value.jd))
    with value.conn:
        value.conn.execute('UPDATE execution_tasks SET token=token+1 WHERE id=?', (value.scope.task_id,))
    with pytest.raises((A.ArtifactError, S.Conflict)):
        publish(value)
    assert not (value.settings.state_dir / 'skills/graph.json').exists()


def test_new_skill_node_alias_cannot_borrow_unrelated_candidate_prose(world):
    value = world()
    incoming = one_graph(value.jd, 'Rust', 'new')
    incoming.nodes['skill:rust']['aliases'].append('Python')
    accept(value, incoming=incoming)
    try:
        publish(value)
    except CP.CachePublicationError:
        pass
    assert 'rust' not in SG.owned_with_evidence(SG.load(value.settings), [], value.settings), (
        'A newly introduced Rust node cannot borrow Python ownership through an unproved alias')
