"""Content-free actual HTTP-call metrics preserve bounded transport lifetimes."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from jobagent.execution import model_metrics as M, model_transport as T
from test_execution_model_transport import SharedPool, Body


BODY = {'model': 'fixture-model', 'choices': [{'message': {'content': 'PRIVATE RESPONSE TEXT'}}],
        'usage': {'prompt_tokens': 5, 'completion_tokens': 7, 'total_tokens': 12,
                  'prompt_tokens_details': {'cached_tokens': 2}, 'completion_tokens_details': {'reasoning_tokens': 3}}}


def world(tmp_path, handler):
    pool = SharedPool()
    scope = SimpleNamespace(runtime_root=tmp_path, execution_id='execution-one', task_id='task-one',
                            attempt_id='attempt-one', token=1, kind='documents', resource=pool.resource)
    client = T.managed_client(5, scope=scope, transport=httpx.MockTransport(handler))
    return client, pool


def rows(tmp_path):
    path = tmp_path / 'model-metrics.jsonl'
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def post(client, **values):
    return client.post('https://provider.invalid/v1/chat/completions?private-query=secret',
                       headers={'Authorization': 'Bearer PRIVATE AUTH KEY', **values.pop('headers', {})},
                       json={'model': 'fixture-model', 'messages': [{'role': 'user', 'content': 'PRIVATE PROMPT TEXT'}],
                             **values})


def test_success_records_only_safe_metadata_and_numeric_usage(tmp_path):
    client, pool = world(tmp_path, lambda _: httpx.Response(200, json=BODY))
    try:
        assert post(client).json() == BODY
    finally:
        client.close()
    start, finish = rows(tmp_path)
    assert start['event'] == 'start' and finish['event'] == 'finish'
    assert start['call_id'] == finish['call_id']
    assert finish['status'] == 200 and finish['outcome'] == 'completed'
    assert finish['usage'] == {'prompt_tokens': 5, 'completion_tokens': 7, 'total_tokens': 12,
                               'cached_tokens': 2, 'reasoning_tokens': 3}
    assert finish['first_token_seconds'] is None
    assert finish['completion_seconds'] >= finish['headers_seconds'] >= 0
    assert pool.active == 0 and pool.releases == 1
    text = (tmp_path / 'model-metrics.jsonl').read_text()
    assert all(secret not in text for secret in ('PRIVATE', 'Authorization', 'provider.invalid', 'private-query', 'choices', 'messages'))


def test_headers_and_eof_are_separate_and_never_labelled_first_token(tmp_path, monkeypatch):
    clock = [10.0]
    monkeypatch.setattr(M.time, 'monotonic', lambda: clock[0])
    class Timed(httpx.SyncByteStream):
        def __iter__(self):
            clock[0] = 12.0
            yield json.dumps(BODY).encode()
            clock[0] = 13.0
    def handler(_):
        clock[0] = 10.5
        return httpx.Response(200, stream=Timed())
    client, _ = world(tmp_path, handler)
    try:
        response = client.send(client.build_request('POST', 'https://provider.invalid', json={'model': 'fixture-model'}), stream=True)
        assert len(rows(tmp_path)) == 1
        response.read()
    finally:
        client.close()
    finish = rows(tmp_path)[1]
    assert finish['headers_seconds'] == .5
    assert finish['completion_seconds'] == 3
    assert finish['first_token_seconds'] is None
    assert finish['timing_basis'] == 'http_headers_and_body_eof_not_first_token'


def test_sdk_retry_header_labels_distinct_actual_http_calls_without_inventing_outer_retries(tmp_path):
    calls = []
    def handler(_):
        calls.append(1)
        return httpx.Response(429, json={'error': 'PRIVATE ERROR BODY'}) if len(calls) == 1 else httpx.Response(200, json=BODY)
    client, _ = world(tmp_path, handler)
    try:
        post(client, headers={'x-stainless-retry-count': '0'})
        post(client, headers={'x-stainless-retry-count': '1'})
    finally:
        client.close()
    finished = [item for item in rows(tmp_path) if item['event'] == 'finish']
    assert [item['status'] for item in finished] == [429, 200]
    assert [item['http_sdk_retry_index'] for item in finished] == [0, 1]
    assert len({item['call_id'] for item in finished}) == 2
    assert 'PRIVATE ERROR BODY' not in (tmp_path / 'model-metrics.jsonl').read_text()


def test_backend_error_records_class_once_without_error_message(tmp_path):
    def handler(_):
        raise httpx.ConnectError('PRIVATE KEY AND URL DETAILS')
    client, pool = world(tmp_path, handler)
    with pytest.raises(httpx.ConnectError):
        post(client)
    client.close()
    start, finish = rows(tmp_path)
    assert finish['error_class'] == 'ConnectError' and finish['status'] is None
    assert finish['outcome'] == 'error' and finish['completion_seconds'] is None
    assert pool.active == 0 and pool.releases == 1
    assert 'PRIVATE KEY' not in (tmp_path / 'model-metrics.jsonl').read_text()


@pytest.mark.parametrize('failure', ['read', 'close'])
def test_body_failure_and_repeated_close_emit_one_finish(tmp_path, failure):
    body = Body(read_error=failure == 'read', close_error=failure == 'close')
    client, pool = world(tmp_path, lambda _: httpx.Response(200, stream=body))
    response = client.send(client.build_request('POST', 'https://provider.invalid', json={'model': 'fixture-model'}), stream=True)
    with pytest.raises(httpx.ReadError if failure == 'read' else RuntimeError):
        response.read()
    response.close(); response.close(); client.close()
    finished = [value for value in rows(tmp_path) if value['event'] == 'finish']
    assert len(finished) == 1 and finished[0]['outcome'] == 'error'
    assert pool.active == 0 and pool.releases == 1


def test_abandoned_unconsumed_body_logs_abandoned_on_actual_close(tmp_path):
    client, pool = world(tmp_path, lambda _: httpx.Response(200, stream=Body()))
    client.send(client.build_request('POST', 'https://provider.invalid', json={'model': 'fixture-model'}), stream=True)
    assert len(rows(tmp_path)) == 1 and pool.active == 1
    client.close(); client.close()
    assert len(rows(tmp_path)) == 2
    assert rows(tmp_path)[1]['outcome'] == 'abandoned'
    assert rows(tmp_path)[1]['completion_seconds'] is None


def test_blocking_body_close_cannot_log_finish_or_release_before_reader_returns(tmp_path):
    entered, release = threading.Event(), threading.Event()
    body = Body(entered=entered, release=release)
    client, pool = world(tmp_path, lambda _: httpx.Response(200, stream=body))
    budget = T.CallBudget(time.monotonic() + 5)
    with T.budget_context(budget):
        response = client.send(client.build_request('POST', 'https://provider.invalid', json={'model': 'fixture-model'}), stream=True)
    errors = []
    def read():
        try: response.read()
        except BaseException as error: errors.append(error)
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        assert entered.wait(2)
        budget.cancelled.set()
        client.close()
        assert len(rows(tmp_path)) == 1 and pool.active == 1
    finally:
        release.set()
        reader.join(3)
        client.close()
    assert not reader.is_alive() and errors
    assert len(rows(tmp_path)) == 2 and rows(tmp_path)[1]['outcome'] == 'cancelled'
    assert pool.active == 0 and pool.releases == 1


def test_start_survives_abandoned_blocking_backend_until_real_operation_finishes(tmp_path):
    entered, release = threading.Event(), threading.Event()
    def handler(_):
        entered.set()
        assert release.wait(3)
        return httpx.Response(200, json=BODY)
    client, pool = world(tmp_path, handler)
    budget = T.CallBudget(time.monotonic() + 5)
    errors = []
    def call():
        try:
            with T.budget_context(budget): post(client)
        except BaseException as error: errors.append(error)
    thread = threading.Thread(target=call, daemon=True)
    thread.start()
    try:
        assert entered.wait(2)
        budget.cancelled.set()
        assert len(rows(tmp_path)) == 1 and pool.active == 1
    finally:
        release.set(); thread.join(3); client.close()
    assert len(rows(tmp_path)) == 2 and rows(tmp_path)[1]['outcome'] == 'cancelled'
    assert pool.active == 0 and len(errors) == 1


@pytest.mark.parametrize('payload,missing', [(b'not-json', 'response_usage_unparseable'),
    (json.dumps({'usage': {'prompt_tokens': True, 'total_tokens': -2, 'completion_tokens': '7'}}).encode(), 'usage_unreported')])
def test_malformed_usage_does_not_change_returned_response(tmp_path, payload, missing):
    client, _ = world(tmp_path, lambda _: httpx.Response(200, content=payload))
    try: assert post(client).content == payload
    finally: client.close()
    assert rows(tmp_path)[1]['usage'] is None
    assert missing in rows(tmp_path)[1]['metrics_missing']


def test_oversized_response_is_returned_intact_but_not_retained_for_metrics(tmp_path):
    payload = b'x' * (M.MAX_BODY_BYTES + 1)
    client, _ = world(tmp_path, lambda _: httpx.Response(200, content=payload))
    try: assert post(client).content == payload
    finally: client.close()
    finish = rows(tmp_path)[1]
    assert finish['usage'] is None and 'response_body_over_budget' in finish['metrics_missing']
    assert (tmp_path / 'model-metrics.jsonl').stat().st_size < 4096


def test_streaming_api_usage_is_explicitly_unmeasured_without_changing_stream_mode(tmp_path):
    payload = b'data: PRIVATE TOKEN TEXT\n\ndata: [DONE]\n\n'
    client, _ = world(tmp_path, lambda _: httpx.Response(200, content=payload))
    try: assert post(client, stream=True).content == payload
    finally: client.close()
    finish = rows(tmp_path)[1]
    assert finish['response_mode'] == 'stream' and finish['first_token_seconds'] is None
    assert finish['usage'] is None and 'stream_usage_not_collected' in finish['metrics_missing']
    assert 'PRIVATE TOKEN TEXT' not in (tmp_path / 'model-metrics.jsonl').read_text()


def test_metric_io_failure_cannot_break_valid_provider_response(tmp_path):
    (tmp_path / 'model-metrics.jsonl').mkdir()
    before = M.missing_count()
    client, _ = world(tmp_path, lambda _: httpx.Response(200, json=BODY))
    try: assert post(client).json() == BODY
    finally: client.close()
    assert M.missing_count() >= before + 2


def test_concurrent_http_call_records_are_atomic_distinct_and_bounded(tmp_path):
    client, pool = world(tmp_path, lambda _: httpx.Response(200, json=BODY))
    try:
        with ThreadPoolExecutor(max_workers=4) as workers:
            assert all(workers.map(lambda _: post(client).status_code == 200, range(12)))
    finally:
        client.close()
    values = rows(tmp_path)
    assert len(values) == 24 and len({item['call_id'] for item in values}) == 12
    assert all(len(line) <= M.MAX_RECORD_BYTES for line in (tmp_path / 'model-metrics.jsonl').read_bytes().splitlines())
    assert pool.maximum <= 2 and pool.releases == 12


def test_unread_request_stream_is_not_consumed_by_metadata_probe(tmp_path):
    consumed = []
    def content():
        consumed.append(1)
        yield b'{"model":"fixture-model"}'
    client, _ = world(tmp_path, lambda _: httpx.Response(200, json=BODY))
    request = client.build_request('POST', 'https://provider.invalid', content=content())
    recorder = M.begin(SimpleNamespace(runtime_root=tmp_path), request)
    assert consumed == []
    recorder.finish()
    client.close()
    assert rows(tmp_path)[0]['model'] is None


def test_scope_without_runtime_path_is_a_noop_and_legacy_client_is_unchanged(tmp_path, monkeypatch):
    pool = SharedPool()
    scope = SimpleNamespace(resource=pool.resource)
    client = T.managed_client(5, scope=scope, transport=httpx.MockTransport(lambda _: httpx.Response(200, json=BODY)))
    try: assert post(client).status_code == 200
    finally: client.close()
    assert list(tmp_path.iterdir()) == []
    from jobagent.execution import context
    monkeypatch.setattr(context, 'current', lambda: None)
    assert T.managed_client(5) is None


def test_compressed_provider_usage_is_decoded_with_a_bounded_buffer(tmp_path):
    import gzip
    compressed = gzip.compress(json.dumps(BODY).encode())
    class Compressed(httpx.SyncByteStream):
        def __iter__(self):
            yield compressed
    client, _ = world(tmp_path, lambda _: httpx.Response(200, headers={'content-encoding': 'gzip'}, stream=Compressed()))
    try: assert post(client).json() == BODY
    finally: client.close()
    assert rows(tmp_path)[1]['usage']['total_tokens'] == 12


def test_compressed_usage_expansion_cannot_exceed_metric_buffer(tmp_path):
    import gzip
    compressed = gzip.compress(b'x' * (M.MAX_BODY_BYTES + 1))
    class Compressed(httpx.SyncByteStream):
        def __iter__(self):
            yield compressed
    client, _ = world(tmp_path, lambda _: httpx.Response(200, headers={'content-encoding': 'gzip'}, stream=Compressed()))
    try: assert len(post(client).content) == M.MAX_BODY_BYTES + 1
    finally: client.close()
    assert rows(tmp_path)[1]['usage'] is None
    assert 'response_usage_unparseable' in rows(tmp_path)[1]['metrics_missing']
