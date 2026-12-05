"""Offline provider admission and real-thread response lifetime regressions."""

from contextlib import contextmanager
import threading
import time

import httpx
import pytest

from jobagent.execution import model_transport as managed


class SharedPool:
    """Two scopes share the same bounded pool, with cancellable admission waits."""

    def __init__(self, capacity=2):
        self.capacity = capacity
        self.condition = threading.Condition()
        self.active = 0
        self.maximum = 0
        self.releases = 0
        self.waiting = threading.Event()

    @contextmanager
    def resource(self, name, *, timeout, cancel_check):
        assert name == 'llm'
        stop = time.monotonic() + timeout
        with self.condition:
            while self.active >= self.capacity:
                self.waiting.set()
                cancel_check()
                if time.monotonic() >= stop:
                    raise httpx.TimeoutException('Offline admission deadline')
                self.condition.wait(min(.01, max(0, stop - time.monotonic())))
            cancel_check()
            self.active += 1
            self.maximum = max(self.maximum, self.active)
        try:
            yield 'offline-permit'
        finally:
            with self.condition:
                self.active -= 1
                self.releases += 1
                self.condition.notify_all()


class Scope:
    """A separate worker identity using one shared global pool."""

    def __init__(self, pool):
        self.pool = pool

    def resource(self, *args, **kwargs):
        return self.pool.resource(*args, **kwargs)


class Body(httpx.SyncByteStream):
    """A response that can block, fail while reading, or fail while closing."""

    def __init__(self, *, entered=None, release=None, read_error=False, close_error=False):
        self.entered, self.release = entered, release
        self.read_error, self.close_error = read_error, close_error
        self.closes = 0

    def __iter__(self):
        if self.entered:
            self.entered.set()
        if self.release and not self.release.wait(3):
            raise RuntimeError('Offline body fixture was not released')
        yield b'partial'
        if self.read_error:
            raise httpx.ReadError('Offline response read failed')
        yield b'-complete'

    def close(self):
        self.closes += 1
        if self.close_error:
            raise RuntimeError('Offline body close failed')


def client_for(pool, handler):
    """Use only MockTransport; these tests cannot access provider endpoints."""
    return managed.managed_client(5, scope=Scope(pool), transport=httpx.MockTransport(handler))


def start_call(client, budget, path, errors):
    """Start the actual HTTP call in its own budget-bound background thread."""
    def run():
        try:
            with managed.budget_context(budget):
                client.get('https://provider.invalid/' + path)
        except BaseException as error:
            errors.append(error)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


@pytest.mark.parametrize('abandonment', ['cancel', 'deadline'])
def test_two_global_permits_and_abandoned_waiter_never_dispatches_later(abandonment):
    pool = SharedPool()
    entered = threading.Barrier(3)
    release = threading.Event()
    calls, errors = [], []
    lock = threading.Lock()

    def handler(request):
        with lock:
            calls.append(request.url.path)
        entered.wait(timeout=2)
        if not release.wait(3):
            raise RuntimeError('Offline provider fixture was not released')
        return httpx.Response(200, content=b'complete')

    clients = [client_for(pool, handler), client_for(pool, handler)]
    threads = [start_call(clients[n], managed.CallBudget(time.monotonic() + 5), str(n), errors) for n in (0, 1)]
    try:
        entered.wait(timeout=2)
        budget = managed.CallBudget(time.monotonic() + (.05 if abandonment == 'deadline' else 5))
        third = start_call(clients[0], budget, 'must-not-dispatch', errors)
        threads.append(third)
        assert pool.waiting.wait(2)
        if abandonment == 'cancel':
            budget.cancelled.set()
        third.join(2)
        assert not third.is_alive(), 'Abandoned queued request must stop waiting'
        assert len(calls) == 2 and pool.active == 2 and pool.maximum == 2
    finally:
        release.set()
        for thread in threads:
            thread.join(3)
        for client in clients:
            client.close()
    assert len(calls) == 2, 'A freed permit must not resurrect the abandoned waiter'
    assert pool.active == 0 and pool.releases == 2
    assert len(errors) == 1 and isinstance(errors[0], httpx.TimeoutException)


def test_stream_headers_do_not_release_permit_and_double_close_releases_once():
    pool, body = SharedPool(), Body()
    client = client_for(pool, lambda _request: httpx.Response(200, stream=body))
    try:
        response = client.send(client.build_request('GET', 'https://provider.invalid/stream'), stream=True)
        assert pool.active == 1 and pool.releases == 0
        assert response.read() == b'partial-complete'
        assert pool.active == 0 and pool.releases == 1 and body.closes == 1
        response.close()
        response.close()
        assert pool.releases == 1 and body.closes == 1
    finally:
        client.close()


def test_client_close_cleans_an_unconsumed_response():
    pool, body = SharedPool(), Body()
    client = client_for(pool, lambda _request: httpx.Response(200, stream=body))
    client.send(client.build_request('GET', 'https://provider.invalid/stream'), stream=True)
    assert pool.active == 1
    client.close()
    client.close()
    assert pool.active == 0 and pool.releases == 1 and body.closes == 1


@pytest.mark.parametrize('failure', ['read', 'close'])
def test_body_failures_release_exactly_once(failure):
    pool = SharedPool()
    body = Body(read_error=failure == 'read', close_error=failure == 'close')
    client = client_for(pool, lambda _request: httpx.Response(200, stream=body))
    try:
        response = client.send(client.build_request('GET', 'https://provider.invalid/error'), stream=True)
        with pytest.raises(httpx.ReadError if failure == 'read' else RuntimeError):
            response.read()
        response.close()
        assert pool.active == 0 and pool.releases == 1 and body.closes == 1
    finally:
        client.close()


def test_abandoned_blocking_provider_call_keeps_permit_until_the_transport_returns():
    pool = SharedPool()
    entered, release = threading.Event(), threading.Event()
    errors = []

    def handler(_request):
        entered.set()
        if not release.wait(3):
            raise RuntimeError('Offline provider fixture was not released')
        return httpx.Response(200, content=b'late')

    client = client_for(pool, handler)
    budget = managed.CallBudget(time.monotonic() + 5)
    thread = start_call(client, budget, 'slow', errors)
    try:
        assert entered.wait(2)
        budget.cancelled.set()
        assert thread.is_alive() and pool.active == 1 and pool.releases == 0
    finally:
        release.set()
        thread.join(3)
        client.close()
    assert not thread.is_alive() and pool.active == 0 and pool.releases == 1
    assert len(errors) == 1 and isinstance(errors[0], httpx.TimeoutException)


def test_close_during_blocking_body_read_cannot_free_its_permit_prematurely():
    pool = SharedPool()
    entered, release = threading.Event(), threading.Event()
    body = Body(entered=entered, release=release)
    client = client_for(pool, lambda _request: httpx.Response(200, stream=body))
    budget = managed.CallBudget(time.monotonic() + 5)
    errors = []
    with managed.budget_context(budget):
        response = client.send(client.build_request('GET', 'https://provider.invalid/slow-body'), stream=True)

    def consume():
        try:
            response.read()
        except BaseException as error:
            errors.append(error)
    thread = threading.Thread(target=consume, daemon=True)
    thread.start()
    try:
        assert entered.wait(2)
        budget.cancelled.set()
        client.close()
        assert thread.is_alive() and pool.active == 1 and pool.releases == 0
    finally:
        release.set()
        thread.join(3)
        client.close()
    assert not thread.is_alive() and pool.active == 0 and pool.releases == 1 and body.closes == 1
    assert len(errors) == 1 and isinstance(errors[0], httpx.TimeoutException)


def test_cancel_between_admission_and_dispatch_prevents_backend_io():
    pool = SharedPool()
    budget = managed.CallBudget(time.monotonic() + 5)
    calls = []

    class CancellingScope:
        @contextmanager
        def resource(self, *args, **kwargs):
            with pool.resource(*args, **kwargs) as permit:
                budget.cancelled.set()
                yield permit

    client = managed.managed_client(5, scope=CancellingScope(), transport=httpx.MockTransport(
        lambda request: calls.append(request) or httpx.Response(200, content=b'forbidden')))
    try:
        with managed.budget_context(budget), pytest.raises(httpx.TimeoutException):
            client.get('https://provider.invalid/must-not-dispatch')
    finally:
        client.close()
    assert calls == [] and pool.active == 0 and pool.releases == 1


def test_provider_exception_releases_admission_and_context_restores_outer_deadline():
    pool, calls = SharedPool(), []

    def handler(request):
        calls.append(request.url.path)
        raise httpx.ConnectError('Offline provider failure')
    client = client_for(pool, handler)
    try:
        with managed.budget_context(managed.CallBudget(time.monotonic() - 1)):
            with managed.budget_context(managed.CallBudget(time.monotonic() + 5)):
                with pytest.raises(httpx.ConnectError):
                    client.get('https://provider.invalid/allowed-attempt')
            with pytest.raises(httpx.TimeoutException):
                client.get('https://provider.invalid/expired-outer')
    finally:
        client.close()
    assert calls == ['/allowed-attempt'] and pool.active == 0 and pool.releases == 1


def test_legacy_scope_returns_none_without_constructing_a_managed_transport(monkeypatch):
    monkeypatch.setattr('jobagent.execution.context.current', lambda: None)
    monkeypatch.setattr(managed.httpx, 'HTTPTransport', lambda **_kwargs: pytest.fail('Legacy path constructed a transport'))
    assert managed.managed_client(5) is None


def test_invalid_managed_context_is_not_silently_treated_as_legacy(monkeypatch):
    from jobagent.execution.context import ManagedContextError
    def invalid():
        raise ManagedContextError('Offline invalid context')
    monkeypatch.setattr('jobagent.execution.context.current', invalid)
    with pytest.raises(ManagedContextError):
        managed.managed_client(5)
