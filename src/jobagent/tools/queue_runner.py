"""Take queued roles through the existing steps (`jobagent queue run`), safely when more than one runner exists (F13).

A job is CLAIMED atomically with this runner's identity and a lease that a heartbeat keeps alive while a step runs; only the
claim holder records the outcome; recovery of a killed runner's job waits for its lease (or its death) - see
`jobqueue.claim` / `renew` / `finish` / `requeue_stale`.

What a step achieved is read from its STRUCTURED RESULT, not guessed from the process exit code: `apply` writes
`application/application.json` (state, ready_to_submit, reason...); `scrape` records the posting's state on the `jobs` row.
The exit code is only the fallback when no fresh structured result exists, and the two are compared: when they disagree the
structured result wins and the note says so.
"""

import json
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

from jobagent.tools import jobqueue as Q
from jobagent.tools.earlier_postings import SENT_STATES, Earlier

# queue statuses written by the steps themselves when they find a posting unavailable; the runner never overwrites them
FINAL_BY_STEP = {"closed", "already_applied", "blocked", "needs_attention", "failed", "filled", "applied"}


def apply_outcome(code: int) -> tuple[str, str] | None:
    """The queue status and note for an `apply` exit code alone (the fallback). None for 3: the posting is unavailable and
    the stop already recorded its own state, which must not be overwritten."""
    if code == 0:
        return "filled", ""
    if code == 3:
        return None
    if code == 4:
        return "blocked", "apply: blocked (a bot check, the planner, or a page that keeps refusing Next); see application.md"
    if code == 5:
        return "needs_attention", "on the review screen but not ready to submit; see application.md"
    return "failed", f"apply exited {code}"


def fresh_result(job_dir: Path, since: float) -> dict | None:
    """The `application.json` the apply step just wrote (modified at or after `since`); None if absent, stale or unreadable."""
    p = job_dir / "application" / "application.json"
    try:
        if p.stat().st_mtime < since - 1:
            return None
        data = json.loads(p.read_text())
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def outcome_of_apply(result: dict | None, code: int) -> tuple[str, str] | None:
    """(status, note) for the queue from apply's structured result and exit code; None when the posting is unavailable and
    the step recorded that itself."""
    if result is None:
        base = apply_outcome(code)
        return base if base is None else (base[0], (base[1] + " (no structured result was written; judged by the exit code)").strip())
    state = result.get("state")
    if state == "review":
        got = ("filled", "") if result.get("ready_to_submit") else (
            "needs_attention", "; ".join((result.get("blockers") or ["on the review screen but not ready to submit"])[:3]))
    elif state == "blocked" and result.get("blocked_by") == "planner":
        got = ("failed", f"the answer planner failed: {result.get('reason', '')}".strip())      # a model outage is a failure, not a bot check
    elif state == "blocked":
        got = ("blocked", f"{result.get('blocked_by', '')}: {result.get('reason', '')}".strip(": ") or "blocked")
    elif state in ("closed", "already_applied", "expired", "removed", "unavailable") or code == 3:
        return None
    else:
        got = ("failed", str(result.get("reason") or f"the form ended '{state}'"))
    by_code = apply_outcome(code)
    if by_code is not None and by_code[0] != got[0]:
        got = (got[0], f"{got[1]} (exit code {code} said {by_code[0]}; the structured result was used)".strip())
    return got


class Heartbeat:
    """Keeps a claim's lease alive while a long step runs, from a thread with its own connection."""

    def __init__(self, url: str, worker: str, lease_s: int, every_s: float, connect: Callable):
        self.url, self.worker, self.lease_s, self.every_s, self.connect = url, worker, lease_s, every_s, connect
        self.lost = False
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        conn = self.connect()
        try:
            while not self._stop.wait(self.every_s):
                if not Q.renew(conn, self.url, self.worker, self.lease_s):
                    self.lost = True
                    return
        finally:
            conn.close()

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join(timeout=5)


def _requisitions(row) -> set[str]:
    """The numbers a posting is known by: the id from its address, discovery's requisition id and the one printed in the posting.
    Anything shorter than four characters or without a digit is not an identifier."""
    try:
        printed = json.loads(row["jd_json"] or "{}").get("req_id")
    except (ValueError, AttributeError):
        printed = None
    found = {re.sub(r"[^A-Z0-9]", "", str(v).upper()) for v in (row["job_id"], row["req_id"], printed) if v}
    return {v for v in found if len(v) >= 4 and re.search(r"\d", v)}


def _hold_at_claim(conn, row) -> tuple[str, str] | None:
    """Checks made on a claimed job BEFORE any step reads, writes or fills, whatever put it in the queue: (queue state, note) when
    it must not be worked, else None. Its own application was (or may have been) sent, or is filled and waiting for review (a job
    deferred while the candidate was away is resumed); or its address may be an earlier filled or sent posting under another row."""
    current = conn.execute("SELECT j.company_cancel_requested,c.status AS company_status FROM jobs j LEFT JOIN companies c ON c.id=j.company_id WHERE j.id=?", (row['id'],)).fetchone()
    if current and (current['company_cancel_requested'] or current['company_status'] == 'removed'):
        return 'cancelled', 'company removed globally; no further stage started'
    own = [r[0] for r in conn.execute("SELECT state FROM applications WHERE job_id = ? OR url = ?", (row["id"], row["url"]))]
    if sent := next((x for x in own if x in SENT_STATES), ""):
        return "already_applied", f"its application is {sent.replace('_', ' ')}; not worked again"
    if "filled" in own and not row["deferred_at"]:
        return "needs_review", "its application is filled and waiting for your review; not worked again"
    if why := Earlier(conn).match_job(row["id"], row["url"]):
        return "needs_review", why.removesuffix("; not queued") + "; not worked"
    return None


def _hold_after_reading(conn, url: str, s) -> tuple[str, str, str] | None:
    """Checks that need the posting as read, made while this runner holds its claim: (queue state, employer, note) when it must
    not go on, else None. A pasted link's pacing key becomes the employer that was read, so this claim and the next ones count it
    under that name; a link whose employer cannot be read is not filled (it would escape pacing); a requisition that already has
    an application under another address is not worked again."""
    from jobagent.tools import pacing

    row = conn.execute("SELECT * FROM jobs WHERE url = ?", (url,)).fetchone()
    name = (row["company"] or "").strip()
    if not name or Q.employer_key(name) == "unknown":
        return "needs_review", "", "the employer could not be read from this posting, so pacing cannot be applied; check the link"
    from jobagent.tools import company_queue as C
    with conn:
        cid = C.identity(conn, name)
        conn.execute('UPDATE jobs SET company_id=? WHERE id=?', (cid, row['id']))
        company_state = conn.execute('SELECT status FROM companies WHERE id=?', (cid,)).fetchone()[0]
        if company_state == 'removed' or row['company_cancel_requested']:
            return 'cancelled', name, 'company removed globally; stopped after reading the posting'
        if row["source"] == "pasted":
            conn.execute("UPDATE jobs SET company_slug = ? WHERE id = ?", (Q.employer_key(name), row["id"]))
        else:
            conn.execute("UPDATE jobs SET company_slug = ? WHERE id = ? AND COALESCE(company_slug, '') = ''", (Q.employer_key(name), row["id"]))
    from jobagent.tools import company_queue as C
    company_row = C.resolve_company(conn, name)
    key = company_row['company_key'] if company_row is not None else Q.employer_key(name)
    requisitions = _requisitions(row)
    if requisitions:
        for other in conn.execute("SELECT j.company AS company, j.company_slug AS company_slug, j.job_id AS job_id, j.req_id AS req_id, "
                                  "j.jd_json AS jd_json, j.status AS status, a.state AS state FROM jobs j "
                                  "LEFT JOIN applications a ON a.job_id = j.id WHERE j.id != ?", (row["id"],)):
            other_company = C.resolve_company(conn, other['company']) if other['company'] else None
            other_keys = {Q.employer_key(v) for v in (other['company'], other['company_slug']) if v}
            if other_company is not None:
                other_keys.add(other_company['company_key'])
            if key not in other_keys:
                continue
            if not requisitions & _requisitions(other):
                continue
            if other["state"] in SENT_STATES or other["status"] in ("applied", "already_applied"):
                return "already_applied", name, f"{name} requisition already has an application ({other['state'] or other['status']}) under another address"
            if other["state"] == "filled":
                return "needs_review", name, f"{name} requisition is already filled and waiting for your review under another address"
    if s.pacing_max_per_company > 0:
        counts = pacing.excluded(conn, s.pacing_max_per_company, s.pacing_window_days, active=True)
        if counts.get(key, 0) > s.pacing_max_per_company:      # this claimed posting is in the count
            return "paced", name, f"pacing: {name} is at its limit of {s.pacing_max_per_company} in {s.pacing_window_days} days; waiting"
    return None


def run_queue(conn, step: Callable[[list[str]], int] | None = None, *, through: str, limit: int, company: str | None, outputs_dir: Path,
              slug_of: Callable[[str], str], log: Callable[[str], None], worker: str | None = None, lease_s: int = Q.LEASE_S,
              connect: Callable | None = None, browser_mode: str = "docker", pipeline=None, companies: tuple[str, ...] | None = None,
              pipeline_options: dict | None = None, results: list | None = None, away_poll_s: float = 15.0,
              sleep: Callable[[float], None] = time.sleep, before_claim: Callable[[], None] | None = None, settings=None) -> int:
    """Claim and run up to `limit` queued jobs; returns how many were taken through `through` WITHOUT failing. `companies` (slugs)
    restricts the claims to those companies; `pipeline_options` (force, no_ats, filling_strategy) reach `Pipeline.run`; when `results`
    is a list, one dict per job (url, company, state, code, note) is appended to it. `step(cmd)` runs one
    `jobagent` command and returns its exit code. `browser_mode` (docker | desktop | auto) is passed to `apply` (F14); the queue
    never submits, so there is no submit mode here. `before_claim` is called before every claim (the queue runner of
    `tools/queue_ingest` looks up companies added meanwhile there). A pasted link (or a posting with no employer recorded) is read
    first; before anything is written or filled, pacing is applied to the employer as READ, and a requisition that already has an
    application under another address is stopped.

    Candidate presence (dashboard toggle, tools/presence.py): a job that stopped on a question while the candidate was away is
    put back at the END of the queue (`Q.defer`), does not count against `limit`, and the runner goes on with the next job.
    Deferred jobs are not taken while the candidate is away; when only they are left, the runner waits for the candidate to
    come back (checking every `away_poll_s` seconds) and then resumes them, oldest deferral first."""
    from jobagent import db

    worker = worker or Q.worker_id()
    connect = connect or db.connect
    if step is None and pipeline is None:
        from jobagent.tools.pipeline import Pipeline
        pipeline = Pipeline(conn=conn, log=log)
    back = Q.requeue_stale(conn, lease_s=lease_s)
    if back:
        log(f"queue: {back} job(s) whose runner is gone put back in the queue")
    done = taken = 0
    from jobagent.execution.admission import retained_holds
    openings, hosts = retained_holds(conn)
    if openings or (through == 'apply' and hosts):
        log(f"queue: {len(openings)} opening(s)" + (f" and the account(s) at {', '.join(sorted(hosts))}" if through == 'apply' and hosts else '')
            + " wait for an unresolved managed application to be reconciled (`jobagent execution status`)")
    from jobagent.config import get_settings
    from jobagent.tools import pacing
    s = settings or get_settings()
    announced: set[str] = set()
    from jobagent.tools import presence
    said_waiting = False
    while taken < limit:
        if before_claim is not None:
            before_claim()
        paced = pacing.excluded(conn, s.pacing_max_per_company, s.pacing_window_days)
        for slug_, n in paced.items():
            if slug_ not in announced:
                announced.add(slug_)
                log(f"queue: pacing: {slug_} already has {n} application(s) in the last {s.pacing_window_days} days "
                    f"(limit {s.pacing_max_per_company}); its other jobs wait")
        here = presence.available(s.state_dir)
        row = Q.claim(conn, worker, company, lease_s, exclude=tuple(paced), companies=companies,
                      pace=(s.pacing_max_per_company, s.pacing_window_days), include_deferred=here, through=through)
        if row is None:
            mine = Q.claimable_deferred(conn, company, tuple(paced), companies, through=through) if not here else 0
            if mine:
                if not said_waiting:
                    log(f"queue: {mine} job(s) are waiting for you; resuming them when the dashboard shows you available")
                    said_waiting = True
                sleep(away_poll_s)
                continue
            break
        said_waiting = False
        taken += 1
        url = row["url"]
        cursor = presence.cursor(s.state_dir)          # only deferrals recorded after this claim belong to this attempt

        def deferred_now(job_dir: str = "") -> dict | None:
            """The deferral recorded for this job since it was claimed (the candidate was away when it needed them), or None."""
            now = conn.execute("SELECT * FROM jobs WHERE url = ?", (url,)).fetchone()
            dirs = [job_dir]
            if now is not None and now["job_id"]:
                dirs.append(str(outputs_dir / slug_of(now["company"] or row["company"]) / now["job_id"]))
            return presence.deferred_since({url}, dirs, cursor, s.state_dir)

        def requeue_for_candidate(why: dict) -> None:
            """Back to the end of the queue: it needs the candidate, who is away. Not counted against the run's limit."""
            nonlocal taken
            note = f"waiting for you (you were away): {why.get('question', '')[:160]}"
            if Q.defer(conn, url, worker, note):
                log(f"[yellow]queue: {row['company']} - {row['title']}: needs you and you are away; moved to the end of the queue[/]")
            else:
                log(f"[yellow]queue: {url} was taken over by another runner; it was not deferred[/]")
            taken -= 1
            if results is not None:
                results.append({"url": url, "company": row["company"], "state": "deferred", "code": 0, "note": note})
        log(f"queue: {row['company'] or '(employer not read yet)'} - {row['title'] or url}")

        def fin(status: str, note: str = "") -> None:
            """Record this job's outcome if this worker still holds its claim (a job taken over by another runner keeps its new owner's outcome)."""
            if not Q.finish(conn, url, worker, status, note):
                log(f"[yellow]queue: {url} was taken over by another runner; this runner's outcome ({status}) was not recorded[/]")

        def release() -> None:                       # a step recorded its own final state: only drop the claim
            """Drop this worker's claim without changing the status (the step already recorded its own final state)."""
            conn.execute("UPDATE jobs SET claimed_by = NULL, lease_until = NULL WHERE url = ? AND claimed_by = ?", (url, worker))
            conn.commit()

        if held := _hold_at_claim(conn, row):
            state, note = held
            log(f"queue: {note}")
            fin(state, note)
            taken -= 1
            if results is not None:
                results.append({"url": url, "company": row["company"] or "", "state": state,
                                "code": 0 if state == "already_applied" else 4, "note": note})
            continue

        with Heartbeat(url, worker, lease_s, max(lease_s / 3, 1), connect):
            if pipeline is not None:
                opts = {k: v for k, v in (pipeline_options or {}).items() if k in ("force", "no_ats", "filling_strategy", "document_strategy", "ats_refine")}
                try:
                    result = None
                    if through != "scrape" and (row["source"] == "pasted" or not (row["company_slug"] or row["company"])):
                        first = pipeline.run(url, through="scrape", browser_mode=browser_mode, **{k: v for k, v in opts.items() if k != "force"})
                        if first.code or first.state != "scraped":
                            result = first                        # the posting could not be read: that is this job's outcome
                        elif held := _hold_after_reading(conn, url, s):
                            state, employer, note = held
                            log(f"queue: {note}")
                            if state == "paced":
                                Q.unclaim(conn, url, worker, note)
                                taken -= 1
                            else:
                                fin(state, note)
                            if results is not None:
                                results.append({"url": url, "company": employer, "state": state, "code": 0 if state == "paced" else 4, "note": note})
                            continue
                    if result is None:
                        result = pipeline.run(url, through=through, browser_mode=browser_mode, **opts)
                except Exception as exc:
                    why = deferred_now()
                    if why is not None:
                        requeue_for_candidate(why)
                        continue
                    fin("failed", f"pipeline: {type(exc).__name__}: {str(exc)[:200]}")
                    if results is not None:
                        results.append({"url": url, "company": row["company"], "state": "failed", "code": 1,
                                        "note": f"{type(exc).__name__}: {str(exc)[:120]}"})
                    continue
                unfinished = bool(result.code) or result.state in ("failed", "blocked", "needs_review", "needs_attention", "unavailable")
                why = deferred_now(getattr(result, "job_dir", "") or "") if unfinished else None
                if why is not None:
                    requeue_for_candidate(why)
                    continue
                state, note = result.state, result.note or ""
                if state in ("running", "queued"):
                    # a step that stopped without recording anything leaves the row as the claim left it; recording that would
                    # drop the claim on a 'running' job and have it silently retried for ever
                    state, note = "failed", f"the run stopped before reaching a result (exit {result.code}); see Runs"
                fin(state, note)
                if results is not None:
                    company_now = conn.execute("SELECT company FROM jobs WHERE url = ?", (url,)).fetchone()
                    results.append({"url": url, "company": (company_now["company"] if company_now else "") or row["company"] or "",
                                    "state": state, "code": result.code or 0, "note": note})
                if not (result.code or state in ("failed", "blocked", "needs_review", "unavailable")):
                    done += 1
                continue
            code = step(["scrape", url])
            now = conn.execute("SELECT * FROM jobs WHERE url = ?", (url,)).fetchone()
            if now["status"] != "running" and now["status"] in FINAL_BY_STEP:      # scrape found it closed / blocked and said so
                log(f"[yellow]queue: {now['status']}: {now['notes']}[/]")
                release()
                continue
            if code == 3:
                log(f"[yellow]queue: unavailable: {now['notes']}[/]")
                release()
                continue
            if code != 0:
                why = deferred_now()
                if why is not None:
                    requeue_for_candidate(why)
                    continue
                fin("failed", "scrape failed")
                continue
            job_dir = outputs_dir / slug_of(now["company"] or row["company"]) / (now["job_id"] or "")
            rel = f"outputs/{job_dir.parent.name}/{job_dir.name}"
            co = Q.slug(now["company"] or row["company"])
            if through == "scrape":
                fin("scraped")
                done += 1
                continue
            if step(["research", now["company"] or row["company"]]) != 0 or step(["tailor", rel, co]) != 0:
                why = deferred_now(str(job_dir))
                if why is not None:
                    requeue_for_candidate(why)
                    continue
                fin("failed", "research or tailor failed")
                continue
            if through == "tailor":
                fin("tailored")
                done += 1
                continue
            started = time.time()
            code = step(["apply", rel, co, "--browser-mode", browser_mode])
            outcome = outcome_of_apply(fresh_result(job_dir, started), code)
        if outcome is not None and outcome[0] in ("blocked", "needs_attention", "failed"):
            why = deferred_now()
            if why is not None:
                requeue_for_candidate(why)
                continue
        if outcome is None:
            release()                                # the stop recorded closed / already applied itself
        else:
            fin(*outcome)
        done += 1
    log(f"queue: {done} job(s) taken through `{through}`")
    return done
