"""CLI for step 14: `jobagent discover` (company names / CSV -> queued roles) and `jobagent queue` (look, decide, run)."""

import typer
from jobagent.execution.admission import guarded as execution_admission
from jobagent.config import get_settings
from jobagent.log import runlog
from rich.table import Table


from jobagent.tools.queue_runner import apply_outcome  # noqa: E402,F401  (kept here: the queue's exit-code fallback)


def register(app: typer.Typer, console) -> None:
    queue_app = typer.Typer(help="The discovery queue: list, decide and run discovered roles.", invoke_without_command=True)
    app.add_typer(queue_app, name="queue")

    @app.command("discover")
    @execution_admission
    def discover_cmd(
        inputs: list[str] = typer.Argument(..., help="Company names (comma lists ok) or a .csv/.xlsx file of companies."),
        refresh_careers: bool = typer.Option(False, help="Ignore careers pages cached in the last 30 days."),
        no_judge: bool = typer.Option(False, "--no-judge", help="Skip the model judge: a pattern hit is queued as is."),
        all_countries: bool = typer.Option(False, "--all-countries", help="Don't apply the US-only filter."),
        limit: int = typer.Option(0, help="Read only the first N listings per company (a quick trial)."),
    ) -> None:
        """Step 14: find each company's careers page, read its open listings, keep the US roles that match
        data/target_roles.yaml, and queue them (needs_review for the unsure ones). A pasted job URL isn't discovery:
        use `jobagent scrape` for those."""
        from jobagent.graph.router import route
        from jobagent.tools import discovery

        routed = route(inputs[0] if len(inputs) == 1 else ", ".join(inputs))
        companies = [i.company or i.value for i in routed.items if i.kind == "company"]
        skipped = [i.value for i in routed.items if i.kind == "url"]
        for u in skipped:
            console.print(f"[yellow]discover: {u} is a job URL, not a company: read it with `jobagent scrape`[/]", highlight=False)
        if not companies:
            console.print("[red]discover: no company names to look up[/]")
            raise typer.Exit(1)
        log = runlog("discover")
        results = discovery.discover_many(companies, log=log, refresh=refresh_careers, only_us=not all_countries,
                                          judge=None if no_judge else "model", limit=limit or None)
        table = Table(title=f"{len(results)} company(ies)")
        for col in ("company", "careers page", "found by", "listings", "queued", "review", "skipped", "note"):
            table.add_column(col)
        for r in results:
            table.add_row(r.company, r.careers_url[:48], r.how[:14], str(r.listings), str(r.counts.get("queued", 0)),
                          str(r.counts.get("needs_review", 0)), str(r.counts.get("skipped", 0)),
                          f"[yellow]{r.note[:60]}[/]" if r.note else "")
        console.print(table)
        console.print("Look at them with `jobagent queue`; unsure ones with `jobagent queue --status needs_review`.")

    @queue_app.callback()
    def queue_list(
        ctx: typer.Context,
        status: str = typer.Option("queued", "--status", "-s", help="queued, needs_review, skipped, scraped, ... or all"),
        company: str = typer.Option(None, "--company", "-c"),
        limit: int = typer.Option(50),
        review: bool = typer.Option(False, "--review", help="Same as --status needs_review."),
    ) -> None:
        """List queued roles (default), with counts per status."""
        if ctx.invoked_subcommand:
            return
        from jobagent import db
        from jobagent.tools import jobqueue as Q

        conn = db.connect()
        status = "needs_review" if review else status
        counts = Q.summary(conn, company)
        console.print("queue: " + (", ".join(f"{n} {k}" for k, n in sorted(counts.items())) or "empty"), highlight=False)
        rows = (conn.execute("SELECT * FROM jobs WHERE source IS NOT NULL ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
                if status == "all" else Q.pending(conn, status, company, limit))
        table = Table(title=f"{status} (best match first)")
        for col in ("id", "company", "title", "location", "role", "score", "why"):
            table.add_column(col)
        for r in rows:
            table.add_row(str(r["id"]), r["company"] or "", (r["title"] or "")[:40], (r["location"] or "")[:28],
                          r["role_id"] or "", f"{r['match_score'] or 0:.2f}", (r["notes"] or "")[:60])
        console.print(table)
        waiting = conn.execute("SELECT name FROM sqlite_master WHERE name = 'queue_requests'").fetchone() and conn.execute(
            "SELECT company, status, note FROM queue_requests WHERE status != 'done' ORDER BY id").fetchall()
        for r in waiting or []:
            console.print(f"company lookup {r['status']}: {r['company']} {r['note'] or ''}", highlight=False, markup=False)

    @queue_app.command("companies")
    def queue_companies(query: str = "", limit: int = 50, offset: int = 0) -> None:
        """Search canonical companies, with their unique opening counts."""
        from jobagent.tools import queue_ingest as I, company_queue as C
        conn = I.connect(get_settings())
        try:
            table = Table(title="Company queue")
            for name in ('id', 'company', 'discovery', 'refresh pending', 'openings', 'active', 'review'):
                table.add_column(name)
            for row in C.list_companies(conn, query=query, limit=limit, offset=offset):
                table.add_row(*(str(row[k]) for k in ('id', 'company', 'status', 'refresh_pending', 'opening_count', 'active_count', 'review_count')))
            console.print(table)
        finally:
            conn.close()

    @queue_app.command("company-remove")
    def queue_company_remove(ids: list[int] = typer.Argument(...), yes: bool = typer.Option(False, '--yes')) -> None:
        """Preview and globally remove companies from work, retaining application history."""
        from jobagent.tools import queue_ingest as I, company_queue as C
        conn = I.connect(get_settings())
        try:
            console.print(C.remove(conn, ids, preview=True))
            if not yes and not typer.confirm('Remove these companies globally? Active phases may finish; history is retained.'):
                raise typer.Exit(1)
            conn.execute('BEGIN IMMEDIATE')
            try:
                result = C.remove(conn, ids)
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            console.print(result)
        finally:
            conn.close()

    @queue_app.command("company-restore")
    def queue_company_restore(ids: list[int] = typer.Argument(...)) -> None:
        """Restore company discovery eligibility without retrying protected applications."""
        from jobagent.tools import queue_ingest as I, company_queue as C
        conn = I.connect(get_settings())
        try:
            with conn:
                result = C.restore(conn, ids)
                for cid in ids:
                    row = conn.execute("SELECT * FROM companies WHERE id=? AND status='pending'", (cid,)).fetchone()
                    if row is not None:
                        C._schedule(conn, row)
            console.print(result)
        finally:
            conn.close()

    @queue_app.command('company-pause')
    def queue_company_pause(ids: list[int] = typer.Argument(...), resume: bool = typer.Option(False,'--resume')) -> None:
        """Pause new company work, or resume it; an already active opening may finish."""
        from jobagent.tools import queue_ingest as I, company_queue as C
        conn=I.connect(get_settings())
        try:
            with conn:
                console.print(C.set_paused(conn,ids,not resume))
        finally:
            conn.close()

    @queue_app.command("add")
    def queue_add(
        inputs: list[str] = typer.Argument(None, help="Job links, company names (comma lists ok) and/or CSV/XLSX files."),
        file: str = typer.Option(None, "--file", "-f", help="A text file with one input per line."),
        retry: bool = typer.Option(False, "--retry", help="Also queue postings already worked that did not finish."),
        restore_removed: bool = typer.Option(False, "--restore-removed", help="Also queue postings you had deleted."),
    ) -> None:
        """Save many job links and companies to the queue without running anything (also while a run is active). Companies are
        looked up when the queue is processed."""
        from pathlib import Path

        from jobagent.config import get_settings
        from jobagent.tools import queue_ingest as I

        lines = list(inputs or [])
        try:
            if file:
                lines += Path(file).read_text(encoding="utf-8-sig").splitlines()
            conn = I.connect(get_settings())
            got = I.add(conn, lines, retry=retry, restore_removed=restore_removed)
        except (OSError, ValueError) as exc:
            console.print(f"queue add: {exc}", style="red", highlight=False, markup=False)
            raise typer.Exit(1) from exc
        for r in got["results"]:
            console.print(f"{r['outcome']}: {r['input']} - {r['note']}", highlight=False, markup=False, soft_wrap=True)
        console.print("queue add: " + ", ".join(f"{n} {k}" for k, n in sorted(got["counts"].items())), highlight=False)
        console.print("Work the queue with `jobagent queue process`.", highlight=False)
        if set(got["counts"]) & {"invalid", "refused", "needs_retry"}:
            raise typer.Exit(1)

    @queue_app.command("process")
    def queue_process(
        through: str = typer.Option("apply", help="scrape, tailor or apply (fills to the review screen; never submits)."),
        limit: int = typer.Option(5, help="At most N postings in this run."),
        browser_mode: str = typer.Option("docker", help="docker, desktop or auto."),
        force: bool = typer.Option(False, help="Refresh input stages and regenerate documents."),
        no_ats: bool = typer.Option(False, "--no-ats", help="Skip optional ATS scans."),
        filling_strategy: str = typer.Option(None, help="original, experimental or adaptive."),
        document_strategy: str = typer.Option(None, help="current or incremental."),
        ats_refine: bool = typer.Option(False, "--ats-refine", help="Targeted incremental ATS revisions."),
        company_id: list[int] = typer.Option(None, '--company-id', help='Process only this company id; repeat for multiple companies.'),
    ) -> None:
        """Be the one queue runner: look up waiting companies, then take queued postings one at a time, including ones added while
        it runs. Refused while another run is active. Never submits."""
        from jobagent.config import get_settings
        from jobagent.tools import queue_ingest as I

        options = {"force": force, "no_ats": no_ats}
        options.update({k: v for k, v in (("filling_strategy", filling_strategy), ("document_strategy", document_strategy)) if v})
        if ats_refine:
            options["ats_refine"] = True
        log = runlog("queue-run")
        try:
            scope = {'company_ids':company_id} if company_id else {}
            outcome = I.process(get_settings(), through=through, limit=limit, browser_mode=browser_mode, options=options, log=log, **scope)
        except ValueError as exc:
            console.print(f"queue process: {exc}", style="red", highlight=False, markup=False)
            raise typer.Exit(1) from exc
        if I.failed(outcome):
            raise typer.Exit(1)

    @queue_app.command("status")
    def queue_status() -> None:
        """What is waiting, what is held back by pacing or by your absence, and whether a runner is active."""
        from jobagent.config import get_settings
        from jobagent.tools import queue_ingest as I

        s = I.status(get_settings())
        a = s["actor"]
        console.print(f"runner: {'active (%s, pid %s)' % (a['kind'], a['pid']) if a['active'] else 'none active'}", highlight=False)
        console.print(f"postings: {s['queued']} queued ({s['deferred']} waiting for you), {s['running']} running", highlight=False)
        for p in s["paced"]:
            console.print(f"pacing: {p['waiting']} posting(s) of {p['company']} wait ({p['recent']} recent applications)", highlight=False)
        for r in s["requests"]:
            label = "looked up" if r["status"] == "done" else r["status"]
            console.print(f"company {label}: {r['company']} {r['note'] or ''}" +
                          (f" ({r['waiting']} posting(s) still waiting)" if r["waiting"] else ""), highlight=False, markup=False)

    @queue_app.command("requeue")
    def queue_requeue(ids: list[int] = typer.Argument(...)) -> None:
        """Queue chosen postings again (unsure, skipped, failed, blocked or earlier-worked ones; never sent or closed ones)."""
        from jobagent.config import get_settings
        from jobagent.tools import queue_ingest as I

        got = I.requeue(I.connect(get_settings()), list(ids))
        console.print(f"queue requeue: {got['queued']} queued", highlight=False)
        for r in got["refused"]:
            console.print(f"job {r['id']}: {r['why']}", highlight=False, markup=False)
        if got["refused"]:
            raise typer.Exit(1)

    def _decide(ids: list[int], status: str) -> None:
        from jobagent import db
        from jobagent.tools import jobqueue as Q

        conn = db.connect()
        for i in ids:
            row = conn.execute("SELECT url, status FROM jobs WHERE id = ?", (i,)).fetchone()
            if not row:
                console.print(f"[red]queue: no job {i}[/]")
            elif row["status"] not in Q.OPEN:
                console.print(f"[yellow]queue: job {i} is already {row['status']}; left alone[/]")
            else:
                Q.mark(conn, row["url"], status, f"decided by the candidate ({status})")
                console.print(f"queue: job {i} -> {status}")

    @queue_app.command("approve")
    def queue_approve(ids: list[int] = typer.Argument(...)) -> None:
        """Move needs_review (or skipped) roles into the queue."""
        _decide(ids, "queued")

    @queue_app.command("reject")
    def queue_reject(ids: list[int] = typer.Argument(...)) -> None:
        """Skip roles for good."""
        _decide(ids, "skipped")

    @queue_app.command("run")
    def queue_run(
        through: str = typer.Option("scrape", help="How far each job goes: scrape, tailor (+research, ~45 min each) or "
                                                    "apply (+ fill the form to its review screen; never submits)."),
        limit: int = typer.Option(5, help="At most N jobs in this run."),
        company: str = typer.Option(None, "--company", "-c"),
        browser_mode: str = typer.Option("docker", help="Browser for the apply step: docker, desktop or auto. The queue never "
                                                        "submits, whatever the mode."),
    ) -> None:
        """Take queued roles one at a time through the existing steps. A job closed or blocked is recorded and the
        next one starts; a run killed midway resumes (its `running` job goes back to the queue)."""
        if through not in {"scrape", "tailor", "apply"}:
            raise typer.BadParameter("through must be scrape, tailor or apply")
        from jobagent.tools.session import check_mode
        try:
            check_mode(browser_mode, submitting=False)
        except ValueError as e:
            raise typer.BadParameter(str(e)) from e
        from jobagent import db
        from jobagent.config import get_settings
        from jobagent.tools.scrape import _slug

        from jobagent.tools.queue_runner import run_queue

        from jobagent.tools import queue_ingest as I

        try:
            with I.actor(get_settings().state_dir, "queue run"):
                run_queue(db.connect(), through=through, limit=limit, company=company, outputs_dir=get_settings().outputs_dir,
                          slug_of=_slug, log=runlog("queue-run"), browser_mode=browser_mode)
        except I.ActorBusy as exc:
            console.print(f"queue run: {exc}", style="red", highlight=False, markup=False)
            raise typer.Exit(1) from exc
