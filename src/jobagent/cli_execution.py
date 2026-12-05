"""Explicit opt-in execution requests and host-only bounded supervision."""

import json
from pathlib import Path
from uuid import uuid4

import typer


def register(app, console):
    """Register execution management without changing existing Single commands."""
    cli = typer.Typer(no_args_is_help=True, help='Opt-in bounded execution modes; never submits.')
    app.add_typer(cli, name='execution')

    @cli.command('serve')
    def serve(image: str = typer.Option(None, help='Trusted immutable image SHA-256.'),
              native_release: Path = typer.Option(None, exists=True, dir_okay=False, help='Provisioned native release.json.'),
              voyager_key_file: list[Path] = typer.Option(None, exists=True, dir_okay=False, help='Private key file; repeat for groups. Never supply a key value.'),
              validation: bool = typer.Option(False, help='Explicit private validation of modes not yet accepted.'),
              once: bool = typer.Option(False, help='Advance one observation for diagnostics, then exit.')):
        """Run on the host; the dashboard does not need Docker or systemd access."""
        from jobagent.config import get_settings
        from jobagent.execution.coordinator import Supervisor
        Supervisor(get_settings(), image_id=image, native_release=native_release,
                   key_files=voyager_key_file or (), validation=validation,
                   log=lambda value: console.print(value, highlight=False)).serve(once=once)

    @cli.command('start')
    def start(mode: str = typer.Option(..., help='single, multi-container, multi-phase or hybrid.'),
              backend: str = typer.Option('container', help='container or process.'),
              company_id: list[int] = typer.Option(None), job_id: list[int] = typer.Option(None),
              all_queued: bool = typer.Option(False), replicas: int = typer.Option(None),
              through: str = typer.Option('apply'), limit: int = typer.Option(5),
              no_ats: bool = typer.Option(False), force: bool = typer.Option(False),
              request_id: str = typer.Option(None, help='Reuse the exact UUID after a lost response.')):
        """Persist one typed request for the host supervisor; no direct launch."""
        from jobagent.config import get_settings
        from jobagent.execution import service
        choices = [bool(company_id), bool(job_id), all_queued]
        if sum(choices) != 1:
            raise typer.BadParameter('Choose exactly one of --company-id, --job-id or --all-queued')
        scope = {'company_ids': company_id} if company_id else {'job_ids': job_id} if job_id else {'all_queued': True}
        body = {'request_id': request_id or str(uuid4()), 'mode': mode, 'backend': backend,
                'through': through, 'limit': limit, 'scope': scope, 'options': {'no_ats': no_ats, 'force': force}}
        if replicas is not None:
            body['replicas'] = replicas
        result, _ = service.create(get_settings(), body)
        console.print(json.dumps(result, indent=2), highlight=False)

    @cli.command('status')
    def status(execution_id: str = typer.Argument(None)):
        """Show durable observed/requested state without initializing a database."""
        from jobagent.config import get_settings
        from jobagent.execution import service
        settings = get_settings()
        result = service.execution_detail(settings, execution_id) if execution_id else service.list_executions(settings)
        console.print(json.dumps(result, indent=2), highlight=False)

    @cli.command('control')
    def control(execution_id: str, command: str):
        """Request pause, resume, drain or cancel against the current revision."""
        from jobagent.config import get_settings
        from jobagent.execution import service
        settings = get_settings()
        current = service.execution_detail(settings, execution_id)['execution']
        result = service.command(settings, execution_id, {'command_id': str(uuid4()),
            'expected_revision': current['revision'], 'command': command})
        console.print(json.dumps(result, indent=2), highlight=False)

    @cli.command('reconcile')
    def reconcile(attempt_id: str, note: str = typer.Option(..., help='Evidence of the remote account/draft state.'),
                  safe_to_retry: bool = typer.Option(False, help='Explicitly attest that retry cannot duplicate remote effects.')):
        """Record remote reconciliation after physical stop; never assumes a safe retry."""
        from jobagent.config import get_settings
        from jobagent.tools import queue_ingest
        from jobagent.execution import store
        conn = queue_ingest.connect(get_settings())
        try:
            attempt = store.get_attempt(conn, attempt_id)
            result = store.reconcile_attempt(conn, attempt_id, attempt['token'], safe_to_retry=safe_to_retry, note=note)
            console.print(json.dumps(result, indent=2), highlight=False)
        finally:
            conn.close()

    @cli.command('retry')
    def retry(task_id: str):
        """Retry only a stopped, reconciled task with a new fencing token."""
        from jobagent.config import get_settings
        from jobagent.tools import queue_ingest
        from jobagent.execution import store
        conn = queue_ingest.connect(get_settings())
        try:
            console.print(json.dumps(store.retry_task(conn, task_id), indent=2), highlight=False)
        finally:
            conn.close()
