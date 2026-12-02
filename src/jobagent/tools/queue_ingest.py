"""Put many postings and companies into the durable queue, and work it with one runner (`jobagent queue add` / `queue process`, and the
dashboard's Queue page).

**Adding** only writes to `state/jobs.sqlite`; it never reads a site or calls a model. A pasted job link becomes a `jobs` row
(`queued`, source `pasted`, the address as given), so it survives a crash or a restart. A company name is not a posting, so it is kept
in `queue_requests` (`pending`) until a runner looks its roles up with the usual discovery (US-only; pasted links are exempt). Every
input gets its own result; a bad one never loses the others. A posting that was sent (or may have been), is waiting for review, or was
closed is never queued again; a failed or earlier-worked one only when `retry` is asked for; a deleted one only with `restore_removed`.

**Working** is done by one runner per state folder, enforced by an `flock` on `state/queue-actor.lock` (released by the OS if the
process dies, and visible to a restarted dashboard). Inputs added while it runs are picked up before its next claim. It goes at most to
`apply` and never submits.
"""

import contextlib
import fcntl
import json
import os
import re
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from jobagent import db
from jobagent.tools import jobqueue as Q
from jobagent.tools import pacing
from jobagent.tools.earlier_postings import SENT_STATES as SENT    # never queued again
from jobagent.tools.earlier_postings import Earlier, url_key

SCHEMA = """
CREATE TABLE IF NOT EXISTS queue_requests (
    id          INTEGER PRIMARY KEY,
    company     TEXT NOT NULL,
    company_key TEXT NOT NULL,
    source      TEXT,
    status      TEXT NOT NULL DEFAULT 'pending',      -- pending | running | done | failed
    note        TEXT,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_company_request ON queue_requests (company_key) WHERE status IN ('pending', 'running');
"""
LOCK = "queue-actor.lock"
THROUGH = ("scrape", "tailor", "apply")                    # there is no way to submit from the queue
MAX_LINES, MAX_URL, MAX_NAME = 200, 2000, 120
TABLE_SUFFIXES = (".csv", ".xlsx", ".xlsm")
NEVER = {"applied": "recorded as applied", "already_applied": "already applied to", "closed": "the posting was found closed",
         "filled": "filled and waiting for your review (see Review)"}
RETRYABLE = ("failed", "blocked", "needs_attention", "scraped", "tailored", "unavailable", "identity_only")
UNWORKED = ("needs_review", "skipped")                     # discovery's own doubt: pasting the link, or asking for it, decides it
REQUEUEABLE = UNWORKED + RETRYABLE


class ActorBusy(ValueError):
    """Another runner already holds this state folder's queue."""


def connect(settings) -> sqlite3.Connection:
    """The job database of `settings`, with the request table."""
    conn = db.connect(settings.state_dir / "jobs.sqlite")
    conn.executescript(SCHEMA)
    return conn


# --- one runner -------------------------------------------------------------------------------------------------------------------

@contextlib.contextmanager
def actor(state_dir: Path, kind: str, wait_s: float = 2.0):
    """Hold the state folder's single runner lock while working.

    Args:
        state_dir: The agent's state folder.
        kind: What is running, shown to whoever is refused.
        wait_s: Keep trying this long (a status probe holds the lock for an instant).

    Raises:
        ActorBusy: Another runner holds it.
    """
    Path(state_dir).mkdir(parents=True, exist_ok=True)
    with open(Path(state_dir) / LOCK, "a+") as f:
        deadline = time.monotonic() + wait_s
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ActorBusy(f"a run is already active ({_holder(Path(state_dir))}); add postings to the queue instead "
                                    "(`jobagent queue add`, or Add to queue on the dashboard)") from None
                time.sleep(0.05)
        f.seek(0)
        f.truncate()
        f.write(json.dumps({"pid": os.getpid(), "kind": kind, "started": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}))
        f.flush()
        try:
            yield
        finally:
            f.seek(0)
            f.truncate()
            f.flush()
            fcntl.flock(f, fcntl.LOCK_UN)


def _holder(state_dir: Path) -> str:
    info = _read_lock(state_dir)
    return f"{info.get('kind', 'unknown')}, pid {info.get('pid', '?')}"


def _read_lock(state_dir: Path) -> dict:
    try:
        data = json.loads((state_dir / LOCK).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def actor_status(state_dir: Path) -> dict:
    """`{active, kind, pid, started}` from the lock itself, so it is true after a dashboard restart and for runs started in a terminal."""
    idle = {"active": False, "kind": "", "pid": None, "started": ""}
    try:
        with open(Path(state_dir) / LOCK) as f:
            try:
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                info = _read_lock(Path(state_dir))
                return {"active": True, "kind": info.get("kind", ""), "pid": info.get("pid"), "started": info.get("started", "")}
            fcntl.flock(f, fcntl.LOCK_UN)
    except OSError:
        pass
    return idle


# --- adding -----------------------------------------------------------------------------------------------------------------------

def _bad_url(url: str) -> str:
    if len(url) > MAX_URL:
        return "the address is too long"
    try:
        p = urlsplit(url)
        host, _ = p.hostname or "", p.port
    except ValueError:
        return "not a readable web address"
    if p.scheme.lower() not in ("http", "https") or not host or ("." not in host and ":" not in host and host != "localhost"):
        return "not a complete http(s) address"
    if p.username or p.password:
        return "the address carries a user name or password; remove it"
    return ""


def _bad_name(name: str) -> str:
    if len(name) > MAX_NAME:
        return "too long for a company name"
    if "://" in name or re.match(r"(?i)\s*(javascript|data|file|mailto):", name):
        return "not a job link or a company name"
    if not re.search(r"\w", name):
        return "not a company name"
    return ""


def _lines(inputs) -> list[str]:
    if isinstance(inputs, str):
        inputs = [inputs]
    if not isinstance(inputs, list) or not all(isinstance(x, str) for x in inputs):
        raise ValueError("give job links, company names or a CSV/XLSX file name, one per line")
    lines = [line.strip() for x in inputs for line in x.splitlines() if line.strip()]
    if not lines:
        raise ValueError("nothing to add")
    if len(lines) > MAX_LINES:
        raise ValueError(f"at most {MAX_LINES} lines at once ({len(lines)} given)")
    return lines


def _route(line: str, files_root: Path | None):
    """`multi_input.plan` for one line. With `files_root` (the dashboard) a file must lie inside that folder."""
    from jobagent.tools import multi_input

    name = line.strip("'\"")
    if files_root is not None and name.lower().endswith(TABLE_SUFFIXES) and "://" not in name:
        root = Path(files_root).resolve()
        path = (root / name).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError("no such file in the data folder")
        line = str(path)
    return multi_input.plan([line])


def requeue_refusal(conn, row, earlier: Earlier) -> str:
    """Why the `jobs` row may not be put back in the queue by hand, or "" when it may. `requeue` and the dashboard's "Run again"
    button both ask this."""
    why = _refusal(row["status"], application_states(conn, row))
    if not why and row["status"] not in REQUEUEABLE:
        why = f"a {row['status'].replace('_', ' ')} posting is not queued again"
    if not why and not row["url"].lower().startswith(("http://", "https://")):
        why = "it has no web address"
    return why or earlier.match(row["url"], own=row["id"])


class _Index:
    """Existing postings, applications and deleted addresses by `url_key`, so one posting is recognised however it was linked."""

    def __init__(self, conn):
        self.conn, self.jobs, self.seen_id = conn, {}, 0
        self.refresh()

    def refresh(self) -> None:
        """Take in what was written since the last look (called inside the write transaction, so the check cannot go stale)."""
        conn = self.conn
        for r in conn.execute("SELECT id, url FROM jobs WHERE id > ? ORDER BY id", (self.seen_id,)):
            self.jobs.setdefault(url_key(r["url"]), r["id"])
            self.seen_id = r["id"]
        self.apps: dict[str, list[str]] = {}
        for r in conn.execute("SELECT url, state FROM applications WHERE url IS NOT NULL AND url != ''"):
            self.apps.setdefault(url_key(r["url"]), []).append(r["state"])
        self.removed: dict[str, list[str]] = {}
        for r in conn.execute("SELECT url FROM queue_removed"):
            self.removed.setdefault(url_key(r["url"]), []).append(r["url"])
        self.earlier = Earlier(conn)

    def job(self, url: str):
        """The `jobs` row of this address, or None."""
        jid = self.jobs.get(url_key(url))
        if jid is not None:
            return self.conn.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone()
        if "/" in urlsplit(url).fragment:
            return None                                       # a routed fragment: the address without it is a different page
        return db.job_for_urls(self.conn, url)                # recorded aliases (apply link vs posting address)


def application_states(conn, row) -> list[str]:
    """The application states recorded for a `jobs` row."""
    return [r[0] for r in conn.execute("SELECT state FROM applications WHERE job_id = ? OR url = ?", (row["id"], row["url"]))]


def _refusal(row_status: str, states: list[str]) -> str:
    sent = next((s for s in states if s in SENT), "")
    if sent:
        return f"its application is {sent.replace('_', ' ')}; it is never queued again"
    if "filled" in states:
        return NEVER["filled"]
    return NEVER.get(row_status, "")


def _to_queue(conn, jid: int, note: str) -> None:
    conn.execute("UPDATE jobs SET status = 'queued', source = 'pasted', claimed_by = NULL, lease_until = NULL, deferred_at = NULL, "
                 "notes = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id = ?", (note, jid))


def _add_url(conn, index: _Index, url: str, company: str, retry: bool, restore: bool) -> tuple[str, int | None, str]:
    """(outcome, job id, note) for one link; the caller holds the write transaction."""
    row = index.job(url)
    removed = index.removed.get(url_key(url), [])
    if row is None:
        why = _refusal("", index.apps.get(url_key(url), [])) or index.earlier.match(url)
        if why:
            return "refused", None, why
        if removed and not restore:
            return "refused", None, "you deleted this posting; tick “re-add deleted postings” (--restore-removed) to queue it again"
        for old in removed:
            conn.execute("DELETE FROM queue_removed WHERE url = ?", (old,))
        cur = conn.execute("INSERT INTO jobs (url, company, company_slug, status, notes, source) VALUES (?, ?, ?, 'queued', ?, 'pasted')",
                           (url, company or None, Q.slug(company) if company else None, "added by you"))
        canonical = Q.canonical_url(url)
        if canonical != url and "/" not in urlsplit(url).fragment:
            conn.execute("INSERT OR IGNORE INTO url_aliases (alias, canonical) VALUES (?, ?)", (url, canonical))
        return "added", cur.lastrowid, "queued"
    jid, status = row["id"], row["status"]
    why = _refusal(status, application_states(conn, row) + index.apps.get(url_key(url), []))
    if why:
        return "refused", jid, why
    if status == "running":
        return "already", jid, "being worked right now"
    if status == "queued":
        conn.execute("UPDATE jobs SET source = 'pasted' WHERE id = ?", (jid,))
        return "already", jid, "already waiting in the queue" + (" (it needs you; resumed when you are available)" if row["deferred_at"] else "")
    if status in REQUEUEABLE and (why := index.earlier.match(url, own=jid) or index.earlier.match(row["url"], own=jid)):
        return "refused", jid, why
    if status in UNWORKED:
        _to_queue(conn, jid, "added by you")
        return "requeued", jid, f"was {status.replace('_', ' ')} ({(row['notes'] or 'no reason recorded')[:120]}); queued because you gave its link"
    if status in RETRYABLE:
        if not retry:
            return "needs_retry", jid, f"was already worked ({status.replace('_', ' ')}); tick “run earlier postings again” (--retry) to queue it"
        _to_queue(conn, jid, f"queued again by you (was {status})")
        return "requeued", jid, f"queued again (was {status.replace('_', ' ')})"
    return "refused", jid, f"a {status.replace('_', ' ')} posting is not queued again"


def _add_company(conn, name: str, source: str) -> tuple[str, int | None, str]:
    key = Q.employer_key(name)
    open_ = conn.execute("SELECT id FROM queue_requests WHERE company_key = ? AND status IN ('pending', 'running')", (key,)).fetchone()
    if open_:
        return "already", open_["id"], "its roles are already waiting to be looked up"
    conn.execute("DELETE FROM queue_requests WHERE company_key = ? AND status IN ('done', 'failed')", (key,))
    cur = conn.execute("INSERT INTO queue_requests (company, company_key, source) VALUES (?, ?, ?)", (name, key, source))
    return "added", cur.lastrowid, "waiting: its roles are looked up when the queue is processed (no postings yet)"


def add(conn: sqlite3.Connection, inputs, *, retry: bool = False, restore_removed: bool = False,
        files_root: Path | None = None) -> dict:
    """Write job links and company names to the queue.

    Args:
        conn: Database from `connect`.
        inputs: Lines: job links, company names (comma lists ok) or CSV/XLSX file names.
        retry: Queue postings that were already worked and did not finish (failed, blocked, scraped...).
        restore_removed: Queue postings you had deleted.
        files_root: When given, files are only read from inside this folder.

    Returns:
        `{"results": [{"input", "kind", "outcome", "id", "note"}], "counts": {outcome: n}}`. Outcomes: added, requeued, already,
        duplicate, needs_retry, refused, invalid.

    Raises:
        ValueError: Nothing was given, or more than 200 lines.
    """
    results: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def report(given, kind, outcome, jid=None, note=""):
        """Record one input's result."""
        results.append({"input": given[:MAX_URL], "kind": kind, "outcome": outcome, "id": jid, "note": note[:400]})

    items = []                                                  # (kind, value, company, source, extra note)
    for line in _lines(inputs):
        if line.startswith("-") or len(line) > MAX_URL:
            report(line[:200], "input", "invalid", note="too long" if len(line) > MAX_URL else "an input cannot start with '-'")
            continue
        try:
            p = _route(line, files_root)
        except Exception as exc:                                # one unreadable input never loses the others
            report(line, "input", "invalid", note=str(exc)[:200] if isinstance(exc, ValueError) else type(exc).__name__)
            continue
        for f in p.failures:
            report(line, "input", "invalid", note=f.note)
        if p.failures:
            continue
        for w in p.warnings:
            report(line, "input", "duplicate" if w.startswith("duplicate input") or ": duplicate of " in w else "note", note=w)
        if not p.urls and not p.companies:
            report(line, "input", "invalid", note="no job link or company name in it")
        for url in p.urls:
            meta = p.url_meta.get(Q.canonical_url(url), {})
            ref = meta.get("referral")
            items.append(("url", url, meta.get("company") or "", meta.get("source") or "input",
                          f"; referral {ref.name} is not attached by queue runs" if ref else ""))
        for name in p.companies:
            ref = p.referrals.get(name.lower())
            items.append(("company", name, name, p.sources.get(name.lower()) or "input",
                          f"; referral {ref.name} is not attached by queue runs" if ref else ""))
    index = _Index(conn)
    for kind, value, company, source, extra in items:
        key = (kind, url_key(value) if kind == "url" and not _bad_url(value) else Q.employer_key(value))
        bad = _bad_url(value) if kind == "url" else _bad_name(value)
        if bad:
            report(value, kind, "invalid", note=bad)
            continue
        if key in seen:
            report(value, kind, "duplicate", note="given more than once; counted once")
            continue
        seen.add(key)
        try:
            conn.commit()
            conn.execute("BEGIN IMMEDIATE")                     # the check and the write are one step, also against a second adder
            try:
                if kind == "url":
                    index.refresh()
                    got = _add_url(conn, index, value, company, retry, restore_removed)
                else:
                    got = _add_company(conn, value, source)
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        except sqlite3.Error as exc:
            report(value, kind, "invalid", note=f"could not be saved ({type(exc).__name__}); try again")
            continue
        report(value, kind, got[0], got[1], got[2] + extra)
    counts: dict[str, int] = {}
    for r in results:
        counts[r["outcome"]] = counts.get(r["outcome"], 0) + 1
    return {"results": results, "counts": counts}


def requeue(conn: sqlite3.Connection, ids) -> dict:
    """Put chosen postings back in the queue: approve unsure or skipped ones, or run failed and earlier-worked ones again.

    Returns:
        `{"queued": n, "refused": [{"id", "why"}]}`.

    Raises:
        ValueError: `ids` is not a list of 1 to 500 integers.
    """
    _check_ids(ids)
    queued, refused = 0, []
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        earlier = Earlier(conn)
        for jid in dict.fromkeys(ids):
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone()
            if row is None:
                refused.append({"id": jid, "why": "no such posting"})
                continue
            why = requeue_refusal(conn, row, earlier)
            if why:
                refused.append({"id": jid, "why": why})
                continue
            _to_queue(conn, jid, f"queued again by you (was {row['status']})")
            queued += 1
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return {"queued": queued, "refused": refused}


def delete_requests(conn: sqlite3.Connection, ids) -> dict:
    """Remove company lookups that are not being worked right now.

    Returns:
        `{"deleted": n, "refused": [{"id", "why"}]}`.
    """
    _check_ids(ids)
    deleted, refused = 0, []
    with conn:
        for rid in dict.fromkeys(ids):
            if conn.execute("DELETE FROM queue_requests WHERE id = ? AND status != 'running'", (rid,)).rowcount:
                deleted += 1
            else:
                refused.append({"id": rid, "why": "being looked up right now, or already gone"})
    return {"deleted": deleted, "refused": refused}


def _check_ids(ids) -> None:
    if not isinstance(ids, list) or not ids or len(ids) > 500 or not all(type(i) is int for i in ids):
        raise ValueError("give a list of 1 to 500 ids")


# --- what is waiting --------------------------------------------------------------------------------------------------------------

def status(settings) -> dict:
    """What is waiting and who is working, read without writing anything. A company lookup that is `done` only means its roles
    were read; its `waiting` says how many of that employer's postings are still queued.

    Returns:
        `actor` (see `actor_status`), `queued` / `deferred` / `running` counts, `paced` (employers whose queued postings wait for the
        pacing window), `requests` (company lookups), `available` (presence), and `startable` (items a new runner could take now).
    """
    from jobagent.tools import presence

    out = {"actor": actor_status(settings.state_dir), "queued": 0, "deferred": 0, "running": 0, "paced": [], "requests": [],
           "available": presence.available(settings.state_dir), "startable": 0}
    path = settings.state_dir / "jobs.sqlite"
    if not path.exists():
        return out
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        full = pacing.excluded(conn, settings.pacing_max_per_company, settings.pacing_window_days)
        paced: dict[str, int] = {}
        takeable = stale = 0
        by_employer: dict[str, int] = {}
        for r in conn.execute("SELECT status, company, company_slug, deferred_at, claimed_by, lease_until FROM jobs "
                              "WHERE status IN ('queued', 'running')"):
            if r["status"] == "running":
                out["running"] += 1
                stale += bool(Q._owner_is_dead(r["claimed_by"]) or (r["lease_until"] or "") < datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
                continue
            out["queued"] += 1
            out["deferred"] += bool(r["deferred_at"])
            name = r["company_slug"] or r["company"]
            key = Q.employer_key(name) if name else ""
            by_employer[key] = by_employer.get(key, 0) + 1
            if key and key in full:
                paced[key] = paced.get(key, 0) + 1
            else:
                takeable += 1                                    # a deferred one too: a runner waits for you, then resumes it
        out["paced"] = [{"company": k, "waiting": n, "recent": full[k]} for k, n in sorted(paced.items())]
        try:
            out["requests"] = [dict(r) for r in conn.execute(
                "SELECT id, company, status, note, source, updated_at FROM queue_requests ORDER BY (status = 'done'), id DESC LIMIT 100")]
        except sqlite3.OperationalError:
            pass                                                 # nothing has been added yet
        for r in out["requests"]:
            r["waiting"] = by_employer.get(Q.employer_key(r["company"]), 0) if r["status"] == "done" else 0
        waiting = sum(r["status"] == "pending" or (r["status"] == "running" and not out["actor"]["active"]) for r in out["requests"])
        out["startable"] = takeable + waiting + (0 if out["actor"]["active"] else stale)
    finally:
        conn.close()
    return out


# --- working ----------------------------------------------------------------------------------------------------------------------

def process(settings, *, through: str = "apply", limit: int = 5, browser_mode: str = "docker", options: dict | None = None,
            log=print, pipeline=None, discover=None) -> dict:
    """Be the queue's one runner: look up the waiting companies, then take queued postings one at a time (at most `limit`), looking up
    companies added in the meantime before each claim. Never submits.

    Args:
        settings: The agent's settings.
        through: `scrape`, `tailor` or `apply`.
        limit: At most this many postings in this run.
        browser_mode: Browser for the apply step (docker, desktop or auto).
        options: Pipeline options (force, no_ats, filling_strategy, document_strategy, ats_refine).
        log: Run log.
        pipeline: Replaces the shared `Pipeline` (tests).
        discover: Replaces discovery: called with `[company]`, returns discovery results (tests).

    Returns:
        `{"companies": [{"company", "status", "note"}], "results": [per posting], "done": n}`.

    Raises:
        ActorBusy: Another runner is active.
        ValueError: `through`, `limit` or `browser_mode` is not allowed.
    """
    from jobagent.tools.queue_runner import run_queue
    from jobagent.tools.scrape import _slug
    from jobagent.tools.session import check_mode

    if through not in THROUGH:
        raise ValueError(f"through must be one of {', '.join(THROUGH)} (the queue never submits)")
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be at least 1")
    check_mode(browser_mode, submitting=False)
    if discover is None:
        from jobagent.tools import discovery

        def discover(names):
            """Look companies up with the usual US-only, model-judged discovery."""
            return discovery.discover_many(names, log=log, only_us=True, judge="model")

    out = {"companies": [], "results": [], "done": 0}
    with actor(settings.state_dir, "queue runner"):
        conn = connect(settings)
        try:
            with conn:                                           # only the lock holder looks companies up, so 'running' is left over
                conn.execute("UPDATE queue_requests SET status = 'pending', note = 'interrupted; looking it up again' WHERE status = 'running'")

            def lookups() -> None:
                """Look up every pending company, one at a time."""
                while row := conn.execute("SELECT * FROM queue_requests WHERE status = 'pending' ORDER BY id LIMIT 1").fetchone():
                    _mark_request(conn, row["id"], "running", "looking up its roles")
                    try:
                        found = discover([row["company"]])
                        failed = not found or all(getattr(r, "note", "") and not r.listings for r in found)
                        note = "; ".join(
                            f"discovery: {r.note[:160]}" if getattr(r, "note", "") and not r.listings else
                            f"{r.counts.get('queued', 0)} queued, {r.counts.get('needs_review', 0)} to review, {r.listings} listings"
                            + (f"; {r.note[:80]}" if getattr(r, "note", "") else "") for r in found) or "discovery returned nothing"
                    except Exception as exc:                     # one company's problem never stops the others
                        failed, note = True, f"discovery: {type(exc).__name__}: {str(exc)[:160]}"
                    state = "failed" if failed else "done"
                    _mark_request(conn, row["id"], state, note)
                    out["companies"].append({"company": row["company"], "status": state, "note": note})
                    log(f"queue: {row['company']}: {note}")

            out["done"] = run_queue(conn, through=through, limit=limit, company=None, outputs_dir=settings.outputs_dir, slug_of=_slug,
                                    log=log, browser_mode=browser_mode, pipeline=pipeline, pipeline_options=options,
                                    results=out["results"], before_claim=lookups, settings=settings,
                                    connect=lambda: db.connect(settings.state_dir / "jobs.sqlite"))
        finally:
            conn.close()
    return out


def _mark_request(conn, rid: int, status_: str, note: str) -> None:
    with conn:
        conn.execute("UPDATE queue_requests SET status = ?, note = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id = ?",
                     (status_, note[:400], rid))


def failed(outcome: dict) -> bool:
    """True when a lookup or a posting in `process`'s result did not reach what was asked."""
    from jobagent.tools.multi_input import STOPPED

    return any(c["status"] == "failed" for c in outcome["companies"]) or any(r["code"] or r["state"] in STOPPED for r in outcome["results"])
