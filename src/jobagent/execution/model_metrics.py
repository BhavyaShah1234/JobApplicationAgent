"""Bounded, content-free HTTP call observations for managed model requests.

Start records count dispatched requests even if a worker is killed. Finish
records appear only after the actual transport/body lifetime ends. Bodies exist
only in a bounded temporary memory buffer; no prompt, reply, key, URL or raw
header is written to disk.
"""

from datetime import UTC, datetime
import json
import os
from pathlib import Path
import re
import stat
import threading
import time
from uuid import uuid4
import zlib


MAX_BODY_BYTES = 1024 * 1024
MAX_RECORD_BYTES = 4096
_FAILURES = 0
_FAILURE_LOCK = threading.Lock()


def missing_count() -> int:
    """Return this process's metric-write failures without affecting model calls."""
    with _FAILURE_LOCK:
        return _FAILURES


def _failed():
    global _FAILURES
    with _FAILURE_LOCK:
        _FAILURES += 1


def _model(value):
    if (not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,159}', value)
            or value.startswith(('sk-', 'obl_'))):
        return None
    return value


def _number(value):
    return value if type(value) is int and 0 <= value <= 2**63 - 1 else None


class Recorder:
    """One request's bounded in-memory observation, safe under close/read races."""

    def __init__(self, scope=None, request=None):
        self.lock = threading.Lock()
        self.active = False
        self.done = False
        self.headers_at = self.completed_at = None
        self.status = self.error_class = None
        self.cancelled = False
        self.buffer = bytearray()
        self.missing = []
        self.overflow = False
        self.usage = None
        self.response_model = None
        self.stream = False
        self.encoding = 'identity'
        root = getattr(scope, 'runtime_root', None)
        if root is None:
            return
        root = Path(os.path.abspath(root))
        if not root.is_dir() or any(path.is_symlink() for path in [root, *root.parents]):
            _failed()
            return
        self.path = root / 'model-metrics.jsonl'
        self.base = {'version': 1, 'call_id': str(uuid4())}
        for key in ('execution_id', 'task_id', 'attempt_id', 'kind'):
            value = getattr(scope, key, None)
            self.base[key] = value if isinstance(value, str) and len(value) <= 80 else None
        self.base['token'] = _number(getattr(scope, 'token', None))
        model, retry = None, None
        try:
            raw = request.content
            if len(raw) <= MAX_BODY_BYTES:
                body = json.loads(raw)
                if isinstance(body, dict):
                    model = _model(body.get('model'))
                    self.stream = body.get('stream') is True
            if model is None:
                self.missing.append('request_model')
        except Exception:
            self.missing.append('request_model')
        try:
            header = request.headers.get('x-stainless-retry-count')
            if header is not None and re.fullmatch(r'\d{1,6}', header):
                retry = int(header)
        except Exception:
            pass
        self.base.update(model=model, http_sdk_retry_index=retry,
                         response_mode='stream' if self.stream else 'nonstream',
                         started_at=datetime.now(UTC).isoformat(timespec='milliseconds'))
        self.started = time.monotonic()
        self.active = True
        if not self._write({'event': 'start', **self.base}):
            self.missing.append('start_log_io')

    def _write(self, value):
        descriptor = None
        try:
            raw = json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode() + b'\n'
            if len(raw) > MAX_RECORD_BYTES:
                raise ValueError('Metric record exceeds its fixed budget')
            descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError('Metric destination is not an owned private regular file')
            if os.write(descriptor, raw) != len(raw):
                raise OSError('Incomplete metric write')
            return True
        except Exception:
            _failed()
            return False
        finally:
            if descriptor is not None:
                os.close(descriptor)

    def headers(self, status, *, content_encoding=None):
        """Record transport-returned header latency; this is never token latency."""
        try:
            with self.lock:
                if self.active and not self.done:
                    self.headers_at = time.monotonic()
                    self.status = status if type(status) is int else None
                    self.encoding = str(content_encoding or 'identity').strip().lower()
        except Exception:
            pass

    def chunk(self, value):
        """Buffer at most one MiB solely to parse numeric nonstream usage."""
        try:
            with self.lock:
                if not self.active or self.done or self.stream or self.overflow:
                    return
                if not isinstance(value, bytes) or len(self.buffer) + len(value) > MAX_BODY_BYTES:
                    self.buffer.clear()
                    self.overflow = True
                    return
                self.buffer.extend(value)
        except Exception:
            self.buffer.clear()
            self.overflow = True

    def complete(self):
        """Mark the actual body EOF time, independently of later close cleanup."""
        try:
            with self.lock:
                if self.active and not self.done and self.completed_at is None:
                    self.completed_at = time.monotonic()
        except Exception:
            pass

    def error(self, error, *, cancelled=False):
        """Keep only exception class and cancellation status, never its message."""
        try:
            with self.lock:
                if self.active and not self.done:
                    if error is not None:
                        name = type(error).__name__
                        self.error_class = self.error_class or (name if re.fullmatch(r'[A-Za-z0-9_]{1,80}', name) else 'Exception')
                    self.cancelled |= cancelled is True
        except Exception:
            pass

    def finish(self):
        """Append one finish observation after real response cleanup has completed."""
        try:
            with self.lock:
                if not self.active or self.done:
                    return
                self.done = True
                ended = time.monotonic()
                usage, response_model = {}, None
                if self.stream:
                    self.missing.append('stream_usage_not_collected')
                elif self.overflow:
                    self.missing.append('response_body_over_budget')
                elif self.completed_at is not None:
                    try:
                        raw = self.buffer
                        if self.encoding in {'gzip', 'deflate'}:
                            decoder = zlib.decompressobj(16 + zlib.MAX_WBITS if self.encoding == 'gzip' else zlib.MAX_WBITS)
                            raw = decoder.decompress(raw, MAX_BODY_BYTES + 1)
                            if len(raw) > MAX_BODY_BYTES or decoder.unconsumed_tail or not decoder.eof:
                                raise ValueError('Compressed usage exceeds its bounded decoder')
                        elif self.encoding != 'identity':
                            raise ValueError('Usage encoding is not supported')
                        body = json.loads(raw)
                        response_model = _model(body.get('model')) if isinstance(body, dict) else None
                        values = body.get('usage', {}) if isinstance(body, dict) else {}
                        for key in ('prompt_tokens', 'completion_tokens', 'total_tokens', 'input_tokens', 'output_tokens'):
                            value = _number(values.get(key)) if isinstance(values, dict) else None
                            if value is not None:
                                usage[key] = value
                        for source, target in (('prompt_tokens_details', 'cached_tokens'), ('input_tokens_details', 'cached_tokens'),
                                               ('completion_tokens_details', 'reasoning_tokens'), ('output_tokens_details', 'reasoning_tokens')):
                            detail = values.get(source, {}) if isinstance(values, dict) else {}
                            value = _number(detail.get(target)) if isinstance(detail, dict) else None
                            if value is not None:
                                usage[target] = value
                        if not usage:
                            self.missing.append('usage_unreported')
                    except Exception:
                        self.missing.append('response_usage_unparseable')
                else:
                    self.missing.append('response_body_incomplete')
                self.buffer.clear()
                outcome = ('cancelled' if self.cancelled else 'error' if self.error_class else
                           'http_error' if self.status is not None and self.status >= 400 else
                           'completed' if self.completed_at is not None else 'abandoned')
                value = {'event': 'finish', **self.base, 'status': self.status, 'outcome': outcome,
                    'error_class': self.error_class, 'response_model': response_model, 'usage': usage or None,
                    'headers_seconds': None if self.headers_at is None else max(0, self.headers_at - self.started),
                    'completion_seconds': None if self.completed_at is None else max(0, self.completed_at - self.started),
                    'lifetime_seconds': max(0, ended - self.started), 'first_token_seconds': None,
                    'timing_basis': 'http_headers_and_body_eof_not_first_token', 'metrics_missing': sorted(set(self.missing))}
            self._write(value)
        except Exception:
            _failed()
            self.buffer.clear()


def begin(scope, request) -> Recorder:
    """Observe metadata immediately before a managed backend HTTP dispatch.

    Args:
        scope: Real managed scope, or a fake/unmanaged scope without runtime_root.
        request: Existing HTTPX request; its stream is never consumed for metrics.

    Returns:
        A no-throw recorder. Missing private runtime paths disable instrumentation.
    """
    try:
        return Recorder(scope, request)
    except Exception:
        _failed()
        return Recorder()
