"""Disposable overlays avoid file flush stalls without weakening accepted versions."""

from dataclasses import replace
import json
import os
from pathlib import Path
import stat

import pytest

from jobagent.execution import artifacts as A, store as S
from test_execution_artifacts import world


SHA = 'a' * 64


def warm(world):
    scope, conn, source = world
    cache = scope.state_root / 'warm-source'
    (cache / 'cards').mkdir(parents=True)
    (cache / 'cards/warm.json').write_text('{"value":"old"}')
    destination = scope.snapshot_root.with_name(scope.snapshot_root.name + '-warm')
    A.snapshot_inputs(destination, {'data': source / 'data', 'config': source / 'config',
        'state/github': cache}, trusted_roots=[source, scope.state_root])
    return replace(scope, snapshot_root=destination), conn, source


def prepared(world):
    scope, conn, source = warm(world)
    A.prepare_attempt(scope, scope.snapshot_root)
    folder = scope.private_outputs / 'acme/1'
    folder.mkdir(parents=True)
    (folder / 'jd.json').write_text('{"source_url":"https://jobs.test/acme/1"}')
    return scope, conn, source


def accepted(conn, scope, fingerprint=SHA):
    receipt = A.build_receipt(scope, A.phase_paths(scope), input_fingerprint=fingerprint)
    S.finish_attempt(conn, scope.attempt_id, scope.token, outcome='succeeded',
                     receipt_ref=receipt['path'], receipt_sha256=receipt['sha256'])
    S.acknowledge_stopped(conn, scope.attempt_id, scope.token, 'test-runtime')
    version = A.publish_receipt(conn, scope, receipt['path'], expected_fingerprint=fingerprint,
                                publish_root=scope.state_root / 'versions')
    S.accept_manifest(conn, scope.attempt_id, scope.token, version['path'], version['sha256'])
    return version


def downstream(conn, before, version, kind, fingerprint):
    task = S.add_task(conn, before.execution_id, kind, job_id=before.job_id,
                      depends_on=[before.task_id], input_fingerprint=fingerprint)
    attempt = S.claim_task(conn, before.execution_id, kind, group_id=before.group_id, task_id=task['id'])
    S.start_attempt(conn, attempt['id'], attempt['token'], 'test-runtime')
    root = before.state_root / 'runtime' / attempt['id']
    root.mkdir()
    scope = replace(before, kind=kind, task_id=task['id'], attempt_id=attempt['id'],
                    token=attempt['token'], runtime_root=root)
    A.prepare_attempt(scope, before.snapshot_root, accepted_inputs=[version['path']])
    return scope


def test_durable_input_and_accepted_copy_defaults_remain_enabled_only_overlay_copies_are_disposable(world, monkeypatch):
    observed = []
    original = A._file
    def copied(root, relative, destination=None, **kwargs):
        if destination is not None:
            observed.append((Path(destination), kwargs.get('durable', True)))
        return original(root, relative, destination, **kwargs)
    monkeypatch.setattr(A, '_file', copied)
    scope, conn, _ = prepared(world)
    copies = list(observed)
    assert any('.snapshot-' in str(path) and durable for path, durable in copies)
    overlay = [(path, durable) for path, durable in copies if '.overlay-' in str(path)]
    assert overlay and not any(durable for _, durable in overlay)
    assert (scope.snapshot_root / 'data/templates/resume.tex').read_text() == 'TEMPLATE'
    assert (scope.private_data / 'templates/resume.tex').stat().st_ino != (scope.snapshot_root / 'data/templates/resume.tex').stat().st_ino
    version = accepted(conn, scope)
    publication = [(path, durable) for path, durable in observed if '.publish-' in str(path)]
    assert publication and all(durable for _, durable in publication)
    assert (Path(version['root']) / 'outputs/acme/1/jd.json').is_file()


def test_preparing_mutable_copies_fsyncs_identity_but_not_individual_overlay_files(world, monkeypatch):
    scope, _, _ = warm(world)
    flushed = []
    original = os.fsync
    def fsync(descriptor):
        if stat.S_ISREG(os.fstat(descriptor).st_mode):
            flushed.append(Path(os.readlink('/proc/self/fd/' + str(descriptor))).name)
        return original(descriptor)
    monkeypatch.setattr(os, 'fsync', fsync)
    A.prepare_attempt(scope, scope.snapshot_root)
    assert 'overlay.json' in flushed
    assert all(name not in flushed for name in ('applicant.yaml', 'resume.tex', 'models.yaml', 'warm.json'))


def test_failed_overlay_is_not_reused_after_physical_stop_and_retry_gets_fresh_identity(world, monkeypatch):
    scope, conn, _ = warm(world)
    original = A._file
    def interrupted(root, relative, destination=None, **kwargs):
        copied = original(root, relative, destination, **kwargs)
        if destination is not None and '.overlay-' in str(destination):
            raise OSError('simulated interrupted disposable copy')
        return copied
    monkeypatch.setattr(A, '_file', interrupted)
    with pytest.raises(OSError, match='interrupted disposable copy'):
        A.prepare_attempt(scope, scope.snapshot_root)
    assert not (scope.runtime_root / 'overlay.json').exists()
    assert not (scope.runtime_root / 'data').exists()
    S.finish_attempt(conn, scope.attempt_id, scope.token, outcome='failed')
    S.acknowledge_stopped(conn, scope.attempt_id, scope.token, 'test-runtime')
    monkeypatch.setattr(A, '_file', original)
    with pytest.raises(A.ArtifactError, match='authorized'):
        A.prepare_attempt(scope, scope.snapshot_root)
    S.retry_task(conn, scope.task_id)
    attempt = S.claim_task(conn, scope.execution_id, 'retry', group_id=scope.group_id, task_id=scope.task_id)
    S.start_attempt(conn, attempt['id'], attempt['token'], 'test-runtime')
    root = scope.state_root / 'runtime' / attempt['id']
    root.mkdir()
    retried = replace(scope, attempt_id=attempt['id'], token=attempt['token'], runtime_root=root)
    A.prepare_attempt(retried, scope.snapshot_root)
    assert retried.attempt_id != scope.attempt_id and retried.token > scope.token
    assert (retried.private_state / 'github/cards/warm.json').read_text() == '{"value":"old"}'


def test_unchanged_warm_cache_is_omitted_but_all_outputs_stay_receipt_bound(world):
    scope, _, _ = prepared(world)
    (scope.private_outputs / 'acme/1/resume.pdf').write_bytes(b'pdf-placeholder')
    paths = set(A.phase_paths(scope))
    assert 'state/github/cards/warm.json' not in paths
    assert paths == {'outputs/acme/1/jd.json', 'outputs/acme/1/resume.pdf'}
    receipt = A.build_receipt(scope, paths, input_fingerprint=SHA)
    assert {entry['path'] for entry in receipt['manifest']['files']} == paths


def test_changed_prepare_cache_is_reemitted_unchanged_by_documents_and_reaches_apply(world):
    scope, conn, _ = prepared(world)
    cached = scope.private_state / 'github/cards/warm.json'
    cached.write_text('{"value":"new"}')
    fresh = scope.private_state / 'companies/new-company.json'
    fresh.parent.mkdir()
    fresh.write_text('{"name":"new advisory cache"}')
    prep_paths = set(A.phase_paths(scope))
    assert {'state/github/cards/warm.json', 'state/companies/new-company.json'} <= prep_paths
    prep = accepted(conn, scope)
    docs = downstream(conn, scope, prep, 'documents', 'b' * 64)
    assert (docs.private_state / 'github/cards/warm.json').read_text() == '{"value":"new"}'
    assert (docs.private_state / 'companies/new-company.json').read_text() == fresh.read_text()
    (docs.private_outputs / 'acme/1/resume.pdf').write_bytes(b'current-documents')
    # No document-phase cache write occurred: cumulative comparison must still
    # include preparation's delta rather than comparing the attempt's entry state.
    assert {'state/github/cards/warm.json', 'state/companies/new-company.json'} <= set(A.phase_paths(docs))
    document_version = accepted(conn, docs, 'b' * 64)
    application = downstream(conn, docs, document_version, 'apply', 'c' * 64)
    assert (application.private_state / 'github/cards/warm.json').read_text() == '{"value":"new"}'
    assert (application.private_outputs / 'acme/1/resume.pdf').read_bytes() == b'current-documents'
    assert {'outputs/acme/1/jd.json', 'outputs/acme/1/resume.pdf',
            'state/github/cards/warm.json', 'state/companies/new-company.json'} <= set(A.phase_paths(application))


def test_cache_delta_uses_bytes_even_when_size_and_mtime_match_snapshot(world):
    scope, _, _ = prepared(world)
    cache = scope.private_state / 'github/cards/warm.json'
    previous = cache.stat()
    cache.write_text('{"value":"new"}')
    os.utime(cache, ns=(previous.st_atime_ns, previous.st_mtime_ns))
    assert cache.stat().st_size == previous.st_size and cache.stat().st_mtime_ns == previous.st_mtime_ns
    assert 'state/github/cards/warm.json' in set(A.phase_paths(scope))


def test_receipt_still_rejects_cache_tampering_after_delta_selection(world):
    scope, _, _ = prepared(world)
    cache = scope.private_state / 'github/cards/warm.json'
    cache.write_text('{"value":"new"}')
    receipt = A.build_receipt(scope, A.phase_paths(scope), input_fingerprint=SHA)
    cache.write_text('{"value":"bad"}')
    with pytest.raises(A.ArtifactError, match='bytes'):
        A.validate_receipt(scope, receipt['path'], expected_fingerprint=SHA)


def test_delta_selection_rejects_indirect_cache_files(world):
    scope, _, _ = prepared(world)
    cache = scope.private_state / 'github/cards/warm.json'
    cache.unlink()
    cache.symlink_to(scope.snapshot_root / 'state/github/cards/warm.json')
    with pytest.raises(A.ArtifactError):
        A.phase_paths(scope)


def test_changed_research_member_keeps_unchanged_pair_receipt_bound(world):
    scope, conn, source = world
    cache = scope.state_root / 'research-source'
    cache.mkdir()
    (cache / 'acme.json').write_text('{"name":"Acme","revision":1}')
    (cache / 'acme.md').write_text('# Acme\nUnchanged rendering.\n')
    snapshot = scope.snapshot_root.with_name(scope.snapshot_root.name + '-research')
    A.snapshot_inputs(snapshot, {'data': source / 'data', 'state/companies': cache},
                      trusted_roots=[source, scope.state_root])
    scope = replace(scope, snapshot_root=snapshot)
    A.prepare_attempt(scope, snapshot)
    (scope.private_state / 'companies/acme.json').write_text('{"name":"Acme","revision":2}')
    paths = A.phase_paths(scope)
    assert {'state/companies/acme.json', 'state/companies/acme.md'} <= set(paths)
    receipt = A.build_receipt(scope, paths, input_fingerprint=SHA)
    from jobagent.execution.cache_publish import _plan_files
    manifest = json.loads((snapshot / 'snapshot.json').read_text())
    groups, _ = _plan_files(scope.state_root, scope.runtime_root, receipt['manifest'],
                            {item['path']: item for item in manifest['files']})
    assert {entry['source'] for entry in groups['companies/acme']} == set(paths)
