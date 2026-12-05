"""Several inputs in one run (step 29): job URLs, company names and CSV/XLSX files together.

Each input is routed (`graph.router.route`): a job URL goes through the shared pipeline on its own; company names and the rows of a file
go through discovery (careers page, US-only filter, role matching) and the queue is then worked for THOSE companies only (jobs already
queued for them count; every other company's jobs are left alone), `limit` jobs per run, subject to the queue's pacing and eligibility
rules. Nothing here sends an application: `through` may be scrape, tailor or apply for company inputs (a company's jobs are never
submitted from a batch); a URL given `submit` still stops at the candidate's typed approval. One input's failure never stops the others,
every input and every worked job gets its own row with its exit code, and `exit_code(rows)` is non-zero when any of them stopped short."""

from dataclasses import dataclass, field

from jobagent.tools.jobqueue import canonical_url, slug

# states that mean "this input did not reach what was asked", whatever the exit code says
STOPPED = {"failed", "blocked", "needs_review", "unavailable", "closed", "not_ready", "error"}
# options only a single, explicitly named URL may use: the queue never overrides the eligibility screen or submits
URL_ONLY = ("ignore_eligibility", "allow_desktop_submit")


@dataclass
class Row:
    """What happened to one input (a URL, a company, a file) or one worked job: its kind, final state, a note and the exit code."""
    input: str
    kind: str
    state: str
    note: str = ""
    code: int = 0

    @property
    def stopped(self) -> bool:
        """True when this row did not reach what was asked: a non-zero exit code or a state in `STOPPED`."""
        return self.code != 0 or self.state in STOPPED


def exit_code(rows: list["Row"]) -> int:
    """0 only when every input and job reached what was asked; otherwise the first non-zero code, or 1."""
    bad = [r for r in rows if r.stopped]
    return 0 if not bad else next((r.code for r in bad if r.code), 1)


@dataclass
class Plan:
    """The inputs of one `jobagent run`, routed: job URLs, company names, warnings, inputs that could not be read, and the metadata (source row, referral) of file rows."""
    urls: list[str] = field(default_factory=list)
    companies: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    failures: list[Row] = field(default_factory=list)         # inputs that could not be read at all (corrupt file, bad encoding)
    sources: dict = field(default_factory=dict)               # company (lower case) -> where it came from, e.g. "targets.csv row 3"
    url_meta: dict = field(default_factory=dict)              # canonical URL -> {"source", "company", "referral"} from its file row
    referrals: dict = field(default_factory=dict)             # company (lower case) -> Referral from the file row (consented only)


def plan(inputs: list[str]) -> Plan:
    """Route every input; URLs are de-duplicated by canonical address, companies by name. An input that cannot be routed (an unreadable
    file) becomes a failed row and the others carry on."""
    from jobagent.graph.router import route

    p, seen_urls, seen_cos = Plan(), set(), {}
    for raw in inputs:
        try:
            routed = route(raw)
        except Exception as exc:                                         # expected: bad files; the type name keeps real bugs recognisable
            p.failures.append(Row(raw, "input", "failed", f"{type(exc).__name__}: {str(exc)[:160]}"))
            continue
        p.warnings += routed.warnings
        if routed.kind == "file" and not routed.items:            # a file the candidate named that gave nothing: that input failed
            p.failures.append(Row(raw, "input", "failed", "; ".join(routed.warnings)[:200] or "no usable rows"))
            continue
        for item in routed.items:
            if item.kind == "url":
                key = canonical_url(item.value)
                if key in seen_urls:
                    first = p.url_meta.get(key)
                    if item.referral and first and first.get("referral") and item.referral != first["referral"]:
                        first["referral"] = None                       # two inputs name different contacts for one posting: use neither
                        p.warnings.append(f"{item.value}: given with different referral contacts ({first.get('source')} and {item.source}); no referral is used for it")
                    elif item.referral and first is not None and not first.get("referral") and first.get("source") != item.source:
                        first["referral"] = item.referral
                        first["source"] = f"{first.get('source')} + {item.source}"
                        p.warnings.append(f"duplicate input merged: {item.value} (referral from {item.source})")
                    else:
                        p.warnings.append(f"duplicate input skipped: {item.value}")
                    continue
                seen_urls.add(key)
                p.urls.append(item.value)
                p.url_meta[key] = {"source": item.source, "company": item.company, "referral": item.referral}
            else:
                name = (item.company or item.value).strip()
                key = name.lower()
                if key in seen_cos:
                    if (item.referral or None) != seen_cos[key]:
                        p.warnings.append(f"{name}: listed more than once with different referrals; no referral is used for it")
                        p.referrals.pop(key, None)
                    continue
                seen_cos[key] = item.referral or None
                p.companies.append(name)
                if item.source:
                    p.sources[key] = item.source
                if item.referral:
                    p.referrals[key] = item.referral
    return p


def run_inputs(inputs: list[str], *, through: str = "apply", limit: int = 5, log=print, pipeline=None, discover=None, work_queue=None,
               **pipeline_options) -> list[Row]:
    """Take every input as far as `through`. `pipeline.run(url, through=..., **pipeline_options)` handles URLs; `discover(companies)`
    and `work_queue(through, limit, companies=..., options=..., results=[...])` handle companies (defaults: the production discovery
    and queue runner)."""
    if pipeline is None and work_queue is None:                 # the real thing: one application actor per state folder
        from jobagent.config import get_settings
        from jobagent.tools import queue_ingest
        with queue_ingest.actor(get_settings().state_dir, "jobagent run"):
            return _run_durable_inputs(inputs, through=through, limit=limit, log=log, discover=discover,
                                       **pipeline_options)
    return _run_inputs(inputs, through=through, limit=limit, log=log, pipeline=pipeline, discover=discover, work_queue=work_queue,
                       **pipeline_options)


def _run_durable_inputs(inputs, *, through, limit, log, discover=None, **pipeline_options) -> list[Row]:
    """Persist normal CLI inputs once, then work only their canonical companies.

    Args:
        inputs: URLs, company names and table paths, parsed by durable ingestion.
        through: Requested terminal stage; company batches never submit.
        limit: Maximum company-queue postings to work.
        log: Run logger.
        discover: Optional discovery stand-in; normal calls use the real provider.
        **pipeline_options: Existing options forwarded to the shared pipeline.

    Returns:
        Per-input, discovery and posting outcomes. The caller holds the actor lock.
    """
    from jobagent import db
    from jobagent.config import get_settings
    from jobagent.tools import company_queue as C, queue_ingest as I, jobqueue as Q
    from jobagent.tools.pipeline import Pipeline
    from jobagent.tools.queue_runner import run_queue
    from jobagent.tools.scrape import _slug

    if through not in ('scrape', 'tailor', 'apply', 'submit') or type(limit) is not int or limit < 1:
        raise ValueError('invalid terminal stage or posting limit')
    settings = get_settings()
    conn = I.connect(settings)
    rows = []
    try:
        try:
            imported = I.add(conn, inputs)
        except ValueError as exc:
            return [Row(', '.join(inputs), 'input', 'failed', str(exc)[:200], 1)]
        companies = set()
        direct_urls = []
        seen_urls = set()
        for item in imported['results']:
            outcome, kind, identifier = item['outcome'], item['kind'], item.get('id')
            if kind == 'company' and identifier is not None:
                company = conn.execute('SELECT * FROM companies WHERE id=?', (identifier,)).fetchone()
                if company is not None and company['status'] != 'removed' and outcome != 'refused':
                    companies.add(identifier)
            if kind == 'url' and outcome not in ('invalid', 'duplicate'):
                key = canonical_url(item['input'])
                # Direct URLs retain their explicit pipeline/approval path. Queue
                # import refusal of a filled draft must not disable `run URL --through submit`.
                allowed = outcome != 'refused' or (through == 'submit' and identifier is not None)
                if allowed and key not in seen_urls:
                    direct_urls.append((item['input'], identifier))
                    seen_urls.add(key)
                    continue
            bad = outcome in ('invalid', 'refused', 'needs_retry')
            rows.append(Row(item['input'], kind, 'failed' if bad else outcome, item.get('note', ''), 1 if bad else 0))

        pipeline = Pipeline(conn=conn, settings=settings, log=log)
        for url, identifier in direct_urls:
            try:
                with conn:
                    posting = db.job_for_urls(conn, url)
                    if posting is not None:
                        C.link_jobs(conn, job_ids=[posting['id']])
                    if posting is not None:
                        company = conn.execute('SELECT status FROM companies WHERE id=?', (posting['company_id'],)).fetchone()
                        if company is not None and company['status'] == 'removed':
                            rows.append(Row(url, 'url', 'cancelled', 'company removed globally; restore it explicitly', 1))
                            continue
                        conn.execute('UPDATE jobs SET company_work_started=1 WHERE id=?', (posting['id'],))
                result = pipeline.run(url, through=through, **pipeline_options)
                rows.append(Row(url, 'url', result.state, result.note or '', result.code or 0))
            except Exception as exc:
                rows.append(Row(url, 'url', 'failed', f'{type(exc).__name__}: {str(exc)[:160]}', 1))

        if not companies:
            return rows or [Row(', '.join(inputs), 'none', 'failed', 'no usable input', 1)]
        if discover is None:
            from jobagent.tools import discovery
            discover = lambda names: discovery.discover_many(names, log=log, only_us=True, judge='model')
        keys = tuple(sorted(conn.execute('SELECT company_key FROM companies WHERE id=?', (cid,)).fetchone()[0] for cid in companies))

        def lookups():
            """Only explicit inputs may consume pending discovery or refresh work."""
            with conn:
                C.promote_refresh(conn, company_ids=sorted(companies))
            placeholders = ','.join('?' for _ in companies)
            requests = conn.execute(f"SELECT r.* FROM queue_requests r JOIN companies c ON c.company_key=r.company_key WHERE c.id IN ({placeholders}) AND c.status!='removed' AND c.paused=0 AND r.status='pending' ORDER BY r.id", tuple(sorted(companies))).fetchall()
            for request in requests:
                with conn:
                    conn.execute('BEGIN IMMEDIATE')
                    current = conn.execute('SELECT * FROM companies WHERE company_key=?', (request['company_key'],)).fetchone()
                    if current['status'] == 'removed' or current['paused']:
                        continue
                    C.mark_discovery(conn, current['id'], 'running')
                    conn.execute("UPDATE queue_requests SET status='running' WHERE id=?", (request['id'],))
                try:
                    found = discover([current['company']])
                    failed = not found or any(not getattr(r,'enumeration_complete',True) for r in found) or all(getattr(r, 'note', '') and not r.listings for r in found)
                    note = '; '.join(str(getattr(r, 'note', '') or f"{r.listings} listings")[:200] for r in found) or 'discovery returned nothing'
                except Exception as exc:
                    failed, note = True, f'{type(exc).__name__}: {str(exc)[:160]}'
                state = 'failed' if failed else 'done'
                with conn:
                    conn.execute("UPDATE queue_requests SET status=?,note=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND status!='cancelled'", (state, note, request['id']))
                    C.link_jobs(conn, company_id=current['id'])
                    C.mark_discovery(conn, current['id'], state, note)
                rows.append(Row(current['company'], 'company', 'failed' if failed else 'discovered', note, 1 if failed else 0))

        options = {key: value for key, value in pipeline_options.items() if key not in URL_ONLY}
        queue_through = 'apply' if through == 'submit' else through
        if through == 'submit':
            log('run: company jobs stop at review; batch submission is not enabled')
        results = []
        try:
            done = run_queue(conn, through=queue_through, limit=limit, company=None, companies=keys,
                             outputs_dir=settings.outputs_dir, slug_of=_slug, pipeline=pipeline, log=log,
                             pipeline_options=options, results=results, before_claim=lookups, settings=settings,
                             browser_mode=options.get('browser_mode', 'docker'),
                             connect=lambda: db.connect(settings.state_dir / 'jobs.sqlite'))
            rows.extend(Row(r['url'], 'job', r['state'], f"{r['company']}: {r['note']}"[:140], r['code']) for r in results)
            short = any(r['code'] or r['state'] in STOPPED for r in results)
            rows.append(Row('(queue)', 'queue', 'partial' if short else 'worked', f'{done} of {len(results)} jobs reached {queue_through}', 1 if short else 0))
        except Exception as exc:
            rows.append(Row('(queue)', 'queue', 'failed', f'{type(exc).__name__}: {str(exc)[:160]}', 1))
        return rows
    finally:
        conn.close()


def _run_inputs(inputs, *, through, limit, log, pipeline, discover, work_queue, **pipeline_options) -> list[Row]:
    p = plan(inputs)
    for w in p.warnings:
        log(f"run: {w}")
    rows: list[Row] = list(p.failures)
    if not p.urls and not p.companies:
        return rows or [Row(", ".join(inputs), "none", "failed", "no job URL or company name in the input", 1)]
    if p.urls:
        if pipeline is None:
            from jobagent.tools.pipeline import Pipeline
            pipeline = Pipeline(log=log)
        for url in p.urls:
            try:
                res = pipeline.run(url, through=through, **pipeline_options)
                meta = p.url_meta.get(canonical_url(url), {})
                extra = (f" [{meta['source']}" + (f"; referral {meta['referral'].name} not attached by batch runs" if meta.get("referral") else "") + "]"
                         ) if meta and (meta.get("source") != "input" or meta.get("referral")) else ""
                rows.append(Row(url, "url", res.state, (res.note or (f"exit {res.code}" if res.code else "")) + extra, res.code or 0))
            except Exception as exc:                                   # one input's failure does not stop the others
                rows.append(Row(url, "url", "failed", f"{type(exc).__name__}: {str(exc)[:160]}", 1))
    if p.companies:
        queue_through = "apply" if through == "submit" else through
        if through == "submit":
            log("run: a company's jobs are never submitted from a batch; they are taken through apply and wait for your review")
        for key, ref in p.referrals.items():
            log(f"run: referral {ref.name} on {p.sources.get(key, 'the file')} is not attached by queue runs; "
                "use `jobagent apply` on that posting to attach it")
        mentioned = set(map(str.lower, p.companies))
        try:
            if discover is None:
                from jobagent.tools import discovery
                discover = lambda names: discovery.discover_many(names, log=log, only_us=True, judge="model")  # noqa: E731
            found = discover(p.companies)
            names = set(p.companies)
            for r in found:
                names.add(r.company)
                where = p.sources.get(r.company.lower() or "", "")
                note = f"{r.counts.get('queued', 0)} queued, {r.counts.get('needs_review', 0)} to review, {r.listings} listings"
                if (ref := p.referrals.get(r.company.lower())):
                    note += f"; referral {ref.name} not attached by batch runs"
                if getattr(r, "note", "") and not r.listings:
                    rows.append(Row(r.company, "company", "failed", f"discovery: {r.note[:140]}" + (f" ({where})" if where else ""), 1))
                else:
                    rows.append(Row(r.company, "company", "discovered", note + (f" ({where})" if where else "") +
                                    (f"; {r.note[:80]}" if getattr(r, "note", "") else "")))
            mentioned |= {n.lower() for n in names}
        except Exception as exc:
            rows.append(Row(", ".join(p.companies), "company", "failed", f"discovery: {type(exc).__name__}: {str(exc)[:160]}", 1))
        else:
            options = {k: v for k, v in pipeline_options.items() if k not in URL_ONLY}
            slugs = tuple(sorted({slug(n) for n in names}))
            results: list[dict] = []
            if work_queue is None:
                from jobagent import db
                from jobagent.config import get_settings
                from jobagent.tools.queue_runner import run_queue
                from jobagent.tools.scrape import _slug

                def work_queue(t, n, *, companies, options, results):          # noqa: E731
                    """Work the queue for the requested companies only (the default `work_queue` of `run_inputs`).

                    Args:
                        t: How far to take each job (`scrape`, `tailor` or `apply`).
                        n: At most this many jobs.
                        companies: Slugs of the companies named in the run; no other company's jobs are claimed.
                        options: Pipeline options that apply to queued jobs (force, no_ats, filling_strategy, browser_mode).
                        results: A list that receives one dict per worked job.

                    Returns:
                        How many jobs reached the requested stage without failing.
                    """
                    return run_queue(db.connect(), through=t, limit=n, company=None, companies=companies, pipeline_options=options,
                                     results=results, outputs_dir=get_settings().outputs_dir, slug_of=_slug, log=log,
                                     browser_mode=options.get("browser_mode", "docker"))
            try:
                done = work_queue(queue_through, limit, companies=slugs, options=options, results=results)
                for r in results:
                    rows.append(Row(r["url"], "job", r["state"], f"{r['company']}: {r['note']}"[:140], r["code"]))
                short = [r for r in results if r["code"] or r["state"] in STOPPED]
                rows.append(Row("(queue)", "queue", "partial" if short else "worked",
                                f"{done} of {len(results)} job(s) reached {queue_through}" + (f"; {len(short)} stopped short" if short else ""),
                                1 if short else 0))
            except Exception as exc:
                rows.append(Row("(queue)", "queue", "failed", f"{type(exc).__name__}: {str(exc)[:160]}", 1))
    return rows
