"""Synchronous model HTTP admission whose permit outlives abandoned callers.

The permit belongs to the actual HTTP operation and response stream. A caller's
deadline can stop a queued request, but cannot free an already running request's
permit while its transport/body reader is still executing.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import math
import threading
import time

import httpx


@dataclass
class CallBudget:
    """One monotonic call deadline and a cancellation signal shared with its thread.

    Args:
        deadline: Absolute ``time.monotonic()`` deadline.
        cancelled: Optional caller-owned cancellation event.
    """

    deadline: float
    cancelled: threading.Event | None = field(default_factory=threading.Event)

    def __post_init__(self):
        if isinstance(self.deadline, bool) or not isinstance(self.deadline, (int, float)) or not math.isfinite(self.deadline):
            raise ValueError('Model call deadline must be finite monotonic seconds')
        if self.cancelled is None:
            self.cancelled = threading.Event()

    def check(self) -> None:
        """Raise before dispatch/read if the caller cancelled or exhausted its budget."""
        if self.cancelled.is_set() or time.monotonic() >= self.deadline:
            raise httpx.TimeoutException('Managed model call was cancelled or its deadline expired')

    def remaining(self) -> float:
        """Return the positive remaining queue/provider budget, or raise."""
        self.check()
        return max(self.deadline - time.monotonic(), 0.0)


_BUDGET: ContextVar[CallBudget | None] = ContextVar('managed_model_call_budget', default=None)


@contextmanager
def budget_context(budget: CallBudget):
    """Bind a call budget inside the thread that actually performs SDK requests."""
    if not isinstance(budget, CallBudget):
        raise TypeError('A managed model call needs a CallBudget')
    token = _BUDGET.set(budget)
    try:
        yield budget
    finally:
        _BUDGET.reset(token)


class _Lease:
    """Exit an entered resource context exactly once across close/read races."""

    def __init__(self, resource):
        self.resource = resource
        self.lock = threading.Lock()
        self.released = False

    def release(self):
        """Leave the resource context exactly once despite concurrent close paths."""
        with self.lock:
            if self.released:
                return
            self.released = True
        self.resource.__exit__(None, None, None)


class _Body(httpx.SyncByteStream):
    """Keep a permit until close completes and every blocking read has returned."""

    def __init__(self, body, lease, budget, finished, recorder):
        self.body, self.lease, self.budget, self.finished = body, lease, budget, finished
        self.recorder = recorder
        self.lock = threading.Lock()
        self.readers = 0
        self.closing = False
        self.close_done = False
        self.iterated = False

    def _release_if_done(self):
        with self.lock:
            done = self.close_done and not self.readers
        if done:
            try:
                self.recorder.finish()
            finally:
                try:
                    self.lease.release()
                finally:
                    self.finished(self)

    def __iter__(self):
        with self.lock:
            if self.iterated:
                raise RuntimeError('Model response body is already being consumed')
            self.iterated = True
        iterator = None
        try:
            while True:
                with self.lock:
                    if self.closing:
                        return
                    self.readers += 1
                try:
                    self.budget.check()
                    if iterator is None:
                        iterator = iter(self.body)
                    try:
                        chunk = next(iterator)
                    except StopIteration:
                        self.recorder.complete()
                        return
                    self.recorder.chunk(chunk)
                    self.budget.check()
                except BaseException as error:
                    self.recorder.error(error, cancelled=self.budget.cancelled.is_set() or time.monotonic() >= self.budget.deadline)
                    raise
                finally:
                    with self.lock:
                        self.readers -= 1
                    self._release_if_done()
                yield chunk
        finally:
            self.close()

    def close(self):
        """Close the body and retain its permit until active readers return."""
        with self.lock:
            if self.closing:
                return
            self.closing = True
        self.recorder.error(None, cancelled=self.budget.cancelled.is_set())
        try:
            self.body.close()
        except BaseException as error:
            self.recorder.error(error)
            raise
        finally:
            with self.lock:
                self.close_done = True
            self._release_if_done()


class ManagedTransport(httpx.BaseTransport):
    """Admit each synchronous provider request through the execution's global pool.

    Args:
        scope: Managed worker scope providing ``resource('llm', ...)``.
        timeout: Default request budget when no explicit call budget is bound.
        transport: Underlying synchronous transport; HTTPTransport by default.
    """

    def __init__(self, scope, timeout: float, *, transport=None):
        self.scope, self.timeout = scope, timeout
        self.transport = transport if transport is not None else httpx.HTTPTransport(retries=0)
        self.lock = threading.Lock()
        self.bodies = set()
        self.closed = False

    def _finished(self, body):
        with self.lock:
            self.bodies.discard(body)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        """Acquire before any backend I/O and transfer the lease to its response body."""
        budget = _BUDGET.get() or CallBudget(time.monotonic() + self.timeout)
        budget.check()
        with self.lock:
            if self.closed:
                raise RuntimeError('Managed model transport is closed')
        resource = self.scope.resource('llm', timeout=budget.remaining(), cancel_check=budget.check)
        resource.__enter__()
        lease = _Lease(resource)
        response = None
        from jobagent.execution import model_metrics
        recorder = model_metrics.Recorder()
        try:
            # Cancellation can happen between queue admission and this callback.
            budget.check()
            with self.lock:
                if self.closed:
                    raise RuntimeError('Managed model transport is closed')
            remaining = budget.remaining()
            request.extensions['timeout'] = {
                key: remaining if value is None else min(value, remaining)
                for key, value in request.extensions.get('timeout', {
                    'connect': remaining, 'read': remaining, 'write': remaining, 'pool': remaining,
                }).items()
            }
            recorder = model_metrics.begin(self.scope, request)
            response = self.transport.handle_request(request)
            recorder.headers(response.status_code, content_encoding=(
                None if response.is_stream_consumed else response.headers.get('content-encoding')))
            budget.check()
            if not isinstance(response.stream, httpx.SyncByteStream):
                raise TypeError('Managed model transport requires a synchronous response stream')
            if response.is_stream_consumed or response.is_closed:
                if response.is_stream_consumed:
                    recorder.chunk(response.content)
                    recorder.complete()
                recorder.finish()
                lease.release()
                return response
            body = _Body(response.stream, lease, budget, self._finished, recorder)
            response.stream = body
            with self.lock:
                if self.closed:
                    raise RuntimeError('Managed model transport closed before response delivery')
                self.bodies.add(body)
            return response
        except BaseException as error:
            recorder.error(error, cancelled=budget.cancelled.is_set() or time.monotonic() >= budget.deadline)
            try:
                if response is not None:
                    response.close()
            finally:
                try:
                    lease.release()
                finally:
                    recorder.finish()
            raise

    def close(self):
        """Close outstanding bodies without releasing a still-executing body read."""
        with self.lock:
            if self.closed:
                return
            self.closed = True
            bodies = list(self.bodies)
        first_error = None
        for body in bodies:
            try:
                body.close()
            except BaseException as error:
                first_error = first_error or error
        try:
            self.transport.close()
        except BaseException as error:
            first_error = first_error or error
        if first_error is not None:
            raise first_error


def managed_client(timeout: float, *, scope=None, transport=None) -> httpx.Client | None:
    """Create a managed sync SDK client, leaving legacy calls entirely unchanged.

    Args:
        timeout: Positive finite default timeout in seconds.
        scope: Explicit managed scope for adapters/tests; otherwise current scope.
        transport: Optional synchronous transport for deterministic offline tests.

    Returns:
        Permit-enforcing HTTP client, or None for an ordinary unmanaged process.
    """
    if scope is None:
        from jobagent.execution.context import current
        scope = current()
    if scope is None:
        return None
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('Managed model timeout must be positive finite seconds')
    return httpx.Client(timeout=timeout, follow_redirects=True, trust_env=False,
                        transport=ManagedTransport(scope, timeout, transport=transport))
