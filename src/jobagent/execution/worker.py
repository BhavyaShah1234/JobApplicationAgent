"""Run one assigned phase through the existing native job-agent implementations."""

import argparse
from contextlib import nullcontext
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import resource
import time
from urllib.parse import urlsplit

from jobagent.execution import artifacts, context, display, store
from jobagent.execution.group import read_private, write_private


def run_phase(scope, request, conn, log):
    """Dispatch trusted database identities, never arbitrary dashboard commands."""
    from jobagent.config import get_settings
    from jobagent.tools.pipeline import Pipeline
    from jobagent.tools import research
    settings = get_settings()
    options = request['options']
    pipeline = Pipeline(conn=conn, settings=settings, log=log)
    if scope.kind == 'discovery':
        from jobagent.tools import discovery
        company = conn.execute('SELECT * FROM companies WHERE id=?', (scope.company_id,)).fetchone()
        scope.assert_company(conn, company['id'])
        result = discovery.discover(company['company'], conn=conn, log=log, only_us=True, judge='model')
        ok = bool(result.enumeration_complete)
        return {'state': 'discovered' if ok else 'failed', 'code': 0 if ok else 1,
                'discovery': asdict(result), 'job_dir': ''}
    row = conn.execute('SELECT * FROM jobs WHERE id=?', (scope.job_id,)).fetchone()
    scope.assert_job(conn, row['id'])
    if scope.kind in {'prepare', 'full'}:
        through = 'prepare' if scope.kind == 'prepare' else request['through']
        result = pipeline.run(row['url'], through=through, browser_mode='auto', **options)
        value = asdict(result)
        if value['job_dir']:
            value['job_dir'] = str(Path(value['job_dir']).resolve().relative_to(scope.private_outputs))
        return value
    directory = pipeline._directory(row)
    if not directory.is_relative_to(scope.private_outputs) or not (directory / 'jd.json').is_file():
        raise context.ManagedContextError('The accepted predecessor has no assigned posting artifacts')
    company = research.slug(row['company'])
    if scope.kind == 'documents':
        document_options = {key: value for key, value in options.items() if key != 'filling_strategy'}
        code = pipeline._invoke('tailor', job_dir=str(directory), company=company, **document_options)
        from jobagent.tools import documents
        validation = documents.verify(directory, settings.ats_shortfall)
        ok = code == 0 and validation['ok']
        return {'state': 'tailored' if ok else 'failed', 'code': code or (0 if ok else 1),
                'job_dir': str(directory.relative_to(scope.private_outputs)), 'validation': validation}
    if scope.kind != 'apply':
        raise ValueError('Unknown managed phase')
    from jobagent.tools.queue_runner import fresh_result, outcome_of_apply
    store.mark_application_entered(conn, scope.attempt_id, scope.token)
    started = time.time()
    kwargs = {'job_dir': str(directory), 'company': company, 'browser_mode': 'auto', 'no_submit': True}
    if options.get('filling_strategy'):
        kwargs['filling_strategy'] = options['filling_strategy']
    code = pipeline._invoke('apply', **kwargs)
    result = fresh_result(directory, started)
    outcome = outcome_of_apply(result, code)
    return {'state': outcome[0] if outcome else 'unavailable', 'code': code,
            'job_dir': str(directory.relative_to(scope.private_outputs)),
            'ready_to_submit': bool(result and result.get('ready_to_submit')),
            'note': outcome[1] if outcome else 'Posting unavailable'}


def execute(descriptor: Path) -> int:
    """Run one phase in private overlays and produce a receipt before exiting."""
    body = read_private(descriptor)
    scope = context.current()
    if scope is None or str(descriptor.resolve().parent) != str(scope.runtime_root):
        raise context.ManagedContextError('Phase did not receive its exact managed context')
    request = store.normalize_request(body['request'])
    scope.assert_live()
    from jobagent.execution.temp_space import create as create_scratch
    create_scratch(scope, request['backend'])
    for key, relative in {'XDG_CACHE_HOME': 'state/cache', 'XDG_CONFIG_HOME': 'state/config',
                          'XDG_RUNTIME_DIR': 'state/runtime',
                          'TEXMFVAR': 'state/texmf-var', 'TEXMFCONFIG': 'state/texmf-config'}.items():
        folder = scope.runtime_root / relative
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.environ[key] = str(folder)
    from jobagent.config import get_settings
    from jobagent.log import runlog
    from jobagent.progress import execution
    get_settings.cache_clear()
    log = runlog('execution-' + scope.kind, scope.attempt_id)
    tools = Path(body['native_tools']) if body.get('native_tools') else None
    started, usage = time.monotonic(), resource.getrusage(resource.RUSAGE_SELF)
    conn = scope.connect()
    try:
        discovery_lock = (scope.resource('cache:discovery:' + str(scope.company_id), retain_until_stopped=True)
                          if scope.kind == 'discovery' else nullcontext())
        with execution(new=True, execution_id=scope.execution_id, task_id=scope.task_id,
                       attempt_id=scope.attempt_id, stage=scope.kind), discovery_lock:
            with display.session(scope.runtime_root, tools=tools):
                result = run_phase(scope, request, conn, log)
        elapsed = time.monotonic() - started
        final_usage = resource.getrusage(resource.RUSAGE_SELF)
        result['metrics'] = {'wall_seconds': elapsed, 'user_cpu_seconds': final_usage.ru_utime - usage.ru_utime,
            'system_cpu_seconds': final_usage.ru_stime - usage.ru_stime, 'peak_rss_kib': final_usage.ru_maxrss}
        from jobagent.execution import model_metrics
        result['metrics']['model_metric_write_failures'] = model_metrics.missing_count()
        result.update(version=1, kind=scope.kind, task_id=scope.task_id, attempt_id=scope.attempt_id)
        write_private(scope.private_outputs / 'execution-phase-result.json', result)
        if result.get('code') or result.get('state') in {'failed', 'blocked', 'needs_attention', 'needs_review', 'unavailable'}:
            return result.get('code') or 1
        paths = ['outputs/' + path for path in artifacts._walk(scope.private_outputs)]
        for folder in ('companies', 'github', 'skills'):
            root = scope.private_state / folder
            if root.is_dir():
                paths.extend('state/' + folder + '/' + path for path in artifacts._walk(root))
        artifacts.build_receipt(scope, paths, input_fingerprint=body['input_fingerprint'])
        return 0
    finally:
        conn.close()
        log.close()


def main():
    """Execute one supervisor-assigned descriptor with submission unavailable."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--descriptor', required=True, type=Path)
    raise SystemExit(execute(parser.parse_args().descriptor))


if __name__ == '__main__':
    main()
