"""Execution identity and lifecycle events shared by the CLI and dashboard."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import inspect
import json
from pathlib import Path
import uuid

_context = ContextVar('jobagent_progress', default=None)


def metadata():
    return dict(_context.get() or {})


def update(**values):
    current = _context.get()
    if current is not None:
        current.update({k: v for k, v in values.items() if v is not None})


@contextmanager
def execution(*, new=False, **values):
    context = {} if new else metadata()
    context.setdefault('execution_id', uuid.uuid4().hex)
    context.update({k: v for k, v in values.items() if v is not None})
    from jobagent.execution.context import current
    scope = current()
    if scope is not None:
        context.update(execution_id=scope.execution_id, task_id=scope.task_id,
                       attempt_id=scope.attempt_id, group_id=scope.group_id)
    token = _context.set(context)
    try:
        yield context
    finally:
        _context.reset(token)


def job_command(stage):
    """Report a command's actual return/exception, including standalone commands."""
    def decorate(fn):
        signature = inspect.signature(fn)

        @wraps(fn)
        def wrapped(*args, **kwargs):
            from jobagent.config import get_settings
            from jobagent.log import progress, runlog, _current
            values = signature.bind_partial(*args, **kwargs).arguments
            details = {'stage': stage}
            if not metadata().get('plan'):
                details['plan'] = [stage]
            job_dir = values.get('job_dir')
            jd = {}
            if isinstance(job_dir, (str, Path)):
                d = Path(job_dir)
                if not d.is_absolute():
                    d = get_settings().outputs_dir.parent / d
                details.update(job_dir=str(d.resolve()), job=d.name)
                try:
                    jd = json.loads((d / 'jd.json').read_text())
                    details.update(title=jd.get('title', ''), company=jd.get('company', ''),
                                   url=jd.get('source_url') or jd.get('apply_url') or '')
                except (OSError, ValueError):
                    pass
            previous = _current.get()
            log = runlog(fn.__name__.removesuffix('_cmd').replace('_', '-'), details.get('job', ''))
            try:
                from jobagent.execution.admission import lease
                from jobagent.execution.context import current, ManagedContextError
                from contextlib import nullcontext
                scope = current()
                if scope is not None and stage == 'submit':
                    raise ManagedContextError('Managed execution has no submission capability')
                account = nullcontext()
                if scope is not None and stage == 'apply':
                    # Check before account/browser preflight as well as at the
                    # durable remote-entry boundary inside the actual command.
                    scope.require_company_reservation()
                    from urllib.parse import urlsplit
                    host = urlsplit(details.get('url', '')).hostname
                    if not host:
                        raise ManagedContextError('Managed application has no bound account host')
                    account = scope.resource('account:' + host.casefold(), retain_until_stopped=True)
                with lease(get_settings().state_dir), execution(**details), account:
                    progress(log, stage, 'running')
                    try:
                        if scope is None and stage in ('apply', 'submit'):
                            # a direct command does not pass through the queue: unresolved managed holds apply to it too
                            from jobagent.execution.admission import entry_refusal
                            if why := entry_refusal(get_settings().state_dir, jd):
                                import typer
                                log(f'[red]{stage}: {why}[/]')
                                raise typer.Exit(4)
                        result = fn(*args, **kwargs)
                    except BaseException as exc:
                        code = getattr(exc, 'exit_code', getattr(exc, 'code', None))
                        status = 'done' if code == 0 else 'blocked' if code in (4, 5, 8) else 'failed'
                        progress(log, stage, status, detail=f'exit {code}' if code is not None else type(exc).__name__)
                        raise
                    progress(log, stage, 'done')
                    return result
            finally:
                log.close()
                _current.set(previous)
        return wrapped
    return decorate
