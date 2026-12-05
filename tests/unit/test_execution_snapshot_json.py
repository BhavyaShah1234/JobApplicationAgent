"""Large JSON caches use native parsing while retaining credential rejection."""

import json

import pytest
import yaml

from jobagent.execution import artifacts as A


def test_numeric_cache_snapshot_uses_json_without_yaml_scalar_construction(tmp_path, monkeypatch):
    source = tmp_path / 'source'
    source.mkdir()
    cache = source / 'vectors.json'
    cache.write_text(json.dumps({'vectors': [[0.125, -0.25, 0.5] * 1000]}))
    def no_yaml(*args, **kwargs):
        raise AssertionError('JSON input must not invoke YAML construction')
    monkeypatch.setattr(yaml, 'safe_load', no_yaml)
    result = A.snapshot_inputs(tmp_path / 'snapshot', {'state/skills': source}, trusted_roots=[source])
    assert (tmp_path / 'snapshot/state/skills/vectors.json').read_bytes() == cache.read_bytes()
    assert len(result['files']) == 1


@pytest.mark.parametrize('raw', [
    r'{"nested": [{"api\u005fkey": "private-value"}]}',
    '{"duplicate": 1, "duplicate": 2}',
    '{"vector": [NaN]}',
    'not json: true',
])
def test_json_snapshot_rejects_credentials_ambiguity_and_non_json(tmp_path, raw):
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'cache.json').write_text(raw)
    with pytest.raises(A.ArtifactError):
        A.snapshot_inputs(tmp_path / 'snapshot', {'state/skills': source}, trusted_roots=[source])
    assert not (tmp_path / 'snapshot').exists()
