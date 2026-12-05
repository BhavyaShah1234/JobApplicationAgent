"""Exercise actual LLM factory/deadline integration without provider network calls."""

from contextlib import contextmanager
import threading
import time

import httpx
import pytest

from jobagent import llm
from jobagent.execution import context, model_transport as T


class Scope:
    def __init__(self):
        self.slots = threading.BoundedSemaphore(2)
        self.active = 0

    @contextmanager
    def resource(self, name, *, timeout, cancel_check):
        assert name == 'llm'
        while not self.slots.acquire(timeout=.005):
            cancel_check()
        try:
            cancel_check()
            self.active += 1
            yield 'test-permit'
        finally:
            self.active = max(0, self.active - 1)
            self.slots.release()


@pytest.fixture
def managed(monkeypatch):
    scope = Scope()
    monkeypatch.setattr(context, 'current', lambda: scope)
    yield scope
    for worker in list(llm._ABANDONED):
        worker.join(1)
    llm._ABANDONED[:] = [w for w in llm._ABANDONED if w.is_alive()]


def test_actual_factory_injects_transport_and_closes_on_constructor_error(managed, monkeypatch):
    created = []
    original = T.managed_client
    def client(timeout):
        result = original(timeout, scope=managed, transport=httpx.MockTransport(lambda r: httpx.Response(200, json={'ok': True})))
        created.append(result)
        return result
    monkeypatch.setattr(T, 'managed_client', client)
    def construct(**kwargs):
        return kwargs['http_client'].get('https://provider.invalid/test').json()
    assert llm.build_openai_client(construct, timeout=2) == {'ok': True}
    assert managed.active == 0
    def broken(**kwargs):
        raise ValueError('constructor failed')
    with pytest.raises(ValueError):
        llm.build_openai_client(broken, timeout=2)
    assert created[-1].is_closed
    created[0].close()


def test_abandoned_bounded_waiter_cannot_later_dispatch(managed):
    dispatched = []
    client = T.managed_client(10, scope=managed,
        transport=httpx.MockTransport(lambda r: dispatched.append(True) or httpx.Response(200)))
    managed.slots.acquire(); managed.slots.acquire()
    try:
        with pytest.raises((TimeoutError, httpx.TimeoutException)):
            llm._bounded(lambda: client.get('https://provider.invalid/wait'), .03)
        managed.slots.release(); managed.slots.release()
        for worker in list(llm._ABANDONED):
            worker.join(1)
        assert dispatched == []
    finally:
        client.close()


def test_abandoned_actual_http_retains_permit_until_transport_returns(managed):
    entered, unblock = threading.Event(), threading.Event()
    def provider(request):
        entered.set()
        assert unblock.wait(2)
        return httpx.Response(200, json={'late': True})
    client = T.managed_client(10, scope=managed, transport=httpx.MockTransport(provider))
    try:
        with pytest.raises(TimeoutError):
            llm._bounded(lambda: client.get('https://provider.invalid/active'), .05)
        assert entered.is_set() and managed.active == 1
        unblock.set()
        for worker in list(llm._ABANDONED):
            worker.join(1)
        assert managed.active == 0
    finally:
        unblock.set(); client.close()


def test_managed_chat_structured_and_embedding_never_construct_local_fallback(managed, monkeypatch):
    class Model:
        def with_structured_output(self, *args, **kwargs):
            return self
    primary = Model()
    monkeypatch.setattr(llm, '_primary', lambda *args, **kwargs: primary)
    monkeypatch.setattr(llm, '_fallback', lambda *args, **kwargs: pytest.fail('local model constructed'))
    assert llm.chat() is primary
    assert llm.structured(object) is primary
    monkeypatch.setattr(llm, 'build_openai_client', lambda *args, **kwargs: primary)
    monkeypatch.setattr(llm, 'OllamaEmbeddings', lambda **kwargs: pytest.fail('local embeddings constructed'))
    assert llm.embeddings().fallback is None
    class Failing:
        def embed_query(self, text):
            raise TimeoutError('provider unavailable')
    with pytest.raises(TimeoutError):
        llm.FallbackEmbeddings(Failing(), None).embed_query('hello')
