"""Canonical company queue, durable import provenance and global suppression.

Functions participate in the caller's transaction; they never commit it. The
legacy ``queue_requests`` table remains a discovery-work queue, not identity.
"""

import json
import sqlite3

from jobagent.tools.jobqueue import employer_key


_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS companies (
        id INTEGER PRIMARY KEY, company TEXT NOT NULL, company_key TEXT NOT NULL UNIQUE,
        status TEXT NOT NULL DEFAULT 'pending', refresh_pending INTEGER NOT NULL DEFAULT 0,
        paused INTEGER NOT NULL DEFAULT 0,
        note TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS company_sources (
        id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE RESTRICT,
        source TEXT NOT NULL, details_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(company_id,source,details_json))""",
)
_UNSTARTED = {"queued", "needs_review", "skipped"}
_TERMINAL = {"filled", "applied", "already_applied", "closed", "failed", "blocked", "needs_attention", "cancelled", "skipped"}


def _table(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create and backfill company identities without committing caller changes.

    Args:
        conn: Writable agent database with the jobs table already present.
    """
    base_complete = _table(conn, 'company_sources') and {'company_id', 'company_work_started', 'company_cancel_requested', 'company_cancel_state'}.issubset({r[1] for r in conn.execute('PRAGMA table_info(jobs)')})
    pause_complete = 'paused' in {r[1] for r in conn.execute('PRAGMA table_info(companies)')}
    if base_complete and pause_complete:
        return
    company_table_existed = _table(conn, 'companies')
    conn.execute('SAVEPOINT company_queue_schema')
    try:
        for statement in _SCHEMA:
            conn.execute(statement)
        if 'paused' not in {r[1] for r in conn.execute('PRAGMA table_info(companies)')}:
            conn.execute('ALTER TABLE companies ADD COLUMN paused INTEGER NOT NULL DEFAULT 0')
        if base_complete:
            # A pause-only schema upgrade must not repeat initial history backfill.
            conn.execute('RELEASE company_queue_schema')
            return
        columns = {r[1] for r in conn.execute('PRAGMA table_info(jobs)')}
        if 'company_id' not in columns:
            conn.execute('ALTER TABLE jobs ADD COLUMN company_id INTEGER REFERENCES companies(id) ON DELETE RESTRICT')
        if 'company_cancel_requested' not in columns:
            conn.execute('ALTER TABLE jobs ADD COLUMN company_cancel_requested INTEGER NOT NULL DEFAULT 0')
        if 'company_work_started' not in columns:
            conn.execute('ALTER TABLE jobs ADD COLUMN company_work_started INTEGER NOT NULL DEFAULT 0')
        if 'company_cancel_state' not in columns:
            conn.execute('ALTER TABLE jobs ADD COLUMN company_cancel_state TEXT')
        conn.execute('CREATE INDEX IF NOT EXISTS jobs_company_identity ON jobs(company_id)')
        link_jobs(conn, include_history=not company_table_existed)
        if _table(conn, 'queue_requests'):
            for row in conn.execute('SELECT id,company,source,status,note FROM queue_requests ORDER BY id').fetchall():
                if employer_key(row['company'] or '') == 'unknown':
                    conn.execute("UPDATE queue_requests SET status='failed',note='company name unresolved; provide a known employer' WHERE id=? AND status IN ('pending','running')",(row['id'],))
                    continue
                cid = identity(conn, row['company'])
                record_source(conn, cid, row['source'] or 'legacy company input')
                # Never turn a known active request back into a pending one on migration.
                if row['status'] in ('running', 'done', 'failed'):
                    conn.execute("UPDATE companies SET status=?,note=? WHERE id=? AND status='pending'",
                                 (row['status'], row['note'] or '', cid))
        conn.execute('RELEASE company_queue_schema')
    except BaseException:
        conn.execute('ROLLBACK TO company_queue_schema')
        conn.execute('RELEASE company_queue_schema')
        raise


def _alias_keys(name):
    """Apply verified aliases to names both with and without corporate suffixes."""
    from jobagent.tools import referrals
    groups = set()
    for value in (name,employer_key(name).replace('-',' ')):
        keys=referrals.company_keys(value)
        if len(keys)>1:
            groups.add(frozenset(keys))
    if len(groups)>1:
        raise ValueError('conflicting verified company aliases; reconciliation required')
    return next(iter(groups),{referrals.company_key(name)})


def resolve_company(conn: sqlite3.Connection, name: str):
    """Resolve one identity using exact keys and explicit verified alias groups.

    Args:
        conn: Company-aware database, including a read-only connection.
        name: Employer name to resolve; empty and unknown names return None.

    Returns:
        One company row or None. No identities or links are written.

    Raises:
        ValueError: Existing distinct identities occupy one verified alias group.
    """
    from jobagent.tools import referrals
    name = (name or '').strip()
    if not name or employer_key(name) == 'unknown':
        return None
    exact = conn.execute('SELECT * FROM companies WHERE company_key=?', (employer_key(name),)).fetchone()
    candidates = {exact['id']: exact} if exact is not None else {}
    keys = _alias_keys(name)
    # A singleton merely normalizes spelling. Cross-key matching requires an
    # explicit, unambiguous configured group, never fuzzy/substring matching.
    if len(keys) > 1:
        for row in conn.execute('SELECT * FROM companies').fetchall():
            if referrals.company_key(row['company']) in keys or referrals.company_key(employer_key(row['company'])) in keys:
                candidates[row['id']] = row
    if len(candidates) > 1:
        raise ValueError('verified company aliases match distinct existing identities; reconciliation required')
    return next(iter(candidates.values()), None)


def identity(conn: sqlite3.Connection, name: str) -> int:
    """Find or create one canonical company, without scheduling discovery.

    Args:
        conn: Open company-aware database.
        name: Nonempty employer name, normalized using the shared pacing key.

    Returns:
        Stable company integer identifier.
    """
    name = (name or '').strip()
    if not name or employer_key(name) == 'unknown':
        raise ValueError('a known company name is required')
    existing = resolve_company(conn, name)
    if existing is not None:
        return existing['id']
    conn.execute('INSERT INTO companies(company,company_key) VALUES (?,?) ON CONFLICT(company_key) DO NOTHING',
                 (name, employer_key(name)))
    return resolve_company(conn, name)['id']


def link_jobs(conn: sqlite3.Connection, *, include_history: bool = False, job_ids: list[int] | None = None, company_id: int | None = None) -> None:
    """Backfill known employers for unlinked openings; do not guess unknown names.

    Args:
        conn: Database containing companies and jobs.company_id.
        include_history: Only the versioned migration may backfill protected history.
    """
    rows = _jobs(conn, company_id) if company_id is not None else conn.execute("SELECT * FROM jobs WHERE company_id IS NULL AND COALESCE(company,'')!=''").fetchall()
    selected = set(job_ids) if job_ids is not None else None
    for row in rows:
        if row['company_id'] is not None or (selected is not None and row['id'] not in selected):
            continue
        if not include_history and _table(conn, 'applications'):
            protected = conn.execute("SELECT 1 FROM applications a JOIN jobs j ON j.id=? WHERE a.job_id=j.id OR a.url=j.url LIMIT 1", (row['id'],)).fetchone()
            if protected:
                continue
        if employer_key(row['company']) != 'unknown':
            conn.execute('UPDATE jobs SET company_id=? WHERE id=?', (identity(conn, row['company']), row['id']))


def record_source(conn: sqlite3.Connection, cid: int, source: str, details: dict | None = None) -> None:
    """Retain extracted provenance, without storing a CSV as a queued object.

    Args:
        conn: Open database.
        cid: Canonical company identifier.
        source: Source label such as a filename and row, not raw CSV contents.
        details: Already validated structured extraction metadata.
    """
    conn.execute('INSERT OR IGNORE INTO company_sources(company_id,source,details_json) VALUES (?,?,?)',
                 (cid, str(source or 'input')[:2000], json.dumps(details or {}, sort_keys=True)))


def _application(conn, job):
    if not _table(conn, 'applications'):
        return False
    return conn.execute('SELECT 1 FROM applications WHERE job_id=? OR url=? LIMIT 1', (job['id'], job['url'])).fetchone() is not None


def _jobs(conn, cid):
    from jobagent.tools import referrals
    company = conn.execute('SELECT * FROM companies WHERE id=?', (cid,)).fetchone()
    if company is None:
        return []
    # Read-only dashboards and removal previews must see late legacy writers,
    # without INSERTing identities or updating their rows during a GET.
    keys = _alias_keys(company['company'])
    rows = conn.execute("SELECT * FROM jobs WHERE company_id=? OR (company_id IS NULL AND COALESCE(company,'')!='')", (cid,)).fetchall()
    matched = []
    for row in rows:
        if row['company_id'] == cid:
            matched.append(row)
        elif employer_key(row['company']) != 'unknown' and (
                employer_key(row['company']) == company['company_key'] or
                (len(keys) > 1 and (referrals.company_key(row['company']) in keys or referrals.company_key(employer_key(row['company'])) in keys))):
            resolved = resolve_company(conn, row['company'])
            if resolved is not None and resolved['id'] == cid:
                matched.append(row)
    return matched


def _started(conn, jobs):
    return bool(_managed_active(conn, jobs)) or any(j['company_work_started'] or j['status'] not in _UNSTARTED | {'cancelled'} or j['claimed_by'] or _application(conn, j) for j in jobs)


def _managed_active(conn, jobs):
    """Opening IDs still owned by managed phases, including orphaned children."""
    if not jobs or not _table(conn, 'execution_tasks'):
        return set()
    identifiers = {job['id'] for job in jobs}
    return {row[0] for row in conn.execute("""SELECT DISTINCT t.job_id FROM execution_tasks t
        LEFT JOIN execution_attempts a ON a.id=t.current_attempt_id WHERE t.job_id IS NOT NULL
        AND (t.state IN ('running','awaiting_acceptance','orphaned','reconciliation_required')
             OR (a.id IS NOT NULL AND a.stopped_at IS NULL))""") if row[0] in identifiers}


def _unsettled(conn, jobs):
    if _managed_active(conn, jobs):
        return True
    for job in jobs:
        if job['claimed_by'] or job['deferred_at']:
            return True
        applications = conn.execute('SELECT state FROM applications WHERE job_id=? OR url=?',
                                    (job['id'], job['url'])).fetchall() if _table(conn, 'applications') else []
        if applications:
            # Application state is authoritative when a legacy job row still says
            # scraped. Unknown submission outcomes must be reconciled first.
            if any(row['state'] not in {'filled', 'approved', 'submitted', 'confirmed', 'failed', 'closed'} for row in applications):
                return True
        elif job['status'] not in _TERMINAL:
            return True
    return False


def _schedule(conn, company):
    if not _table(conn, 'queue_requests'):
        return
    exists = conn.execute("SELECT id FROM queue_requests WHERE company_key=? AND status IN ('pending','running')",
                          (company['company_key'],)).fetchone()
    if not exists:
        if 'company_id' in {r[1] for r in conn.execute('PRAGMA table_info(queue_requests)')}:
            conn.execute("INSERT INTO queue_requests(company,company_key,source,status,company_id) VALUES (?,?,?,'pending',?)",
                         (company['company'], company['company_key'], 'company queue', company['id']))
        else:
            conn.execute("INSERT INTO queue_requests(company,company_key,source,status) VALUES (?,?,?,'pending')",
                         (company['company'], company['company_key'], 'company queue'))


def register(conn: sqlite3.Connection, name: str, source: str = 'input') -> tuple[str, int, str]:
    """Merge an import or coalesce one deferred refresh for an active employer.

    Args:
        conn: Caller-owned write transaction, normally BEGIN IMMEDIATE.
        name: Employer name.
        source: Extracted input provenance label.

    Returns:
        Outcome, stable company id and a human-readable note. The caller commits.
    """
    existing = resolve_company(conn, name)
    cid = identity(conn, name)
    link_jobs(conn, company_id=cid)  # only this imported company may acquire late row links
    record_source(conn, cid, source)
    company = conn.execute('SELECT * FROM companies WHERE id=?', (cid,)).fetchone()
    if company['status'] == 'removed':
        return 'refused', cid, 'company removed globally; restore it explicitly before rediscovery'
    jobs = _jobs(conn, cid)
    if _started(conn, jobs) and (company['status'] == 'running' or _unsettled(conn, jobs)):
        conn.execute('UPDATE companies SET refresh_pending=1,updated_at=CURRENT_TIMESTAMP WHERE id=?', (cid,))
        return 'deferred_refresh', cid, 'one discovery refresh deferred until current company work settles'
    waiting_openings = any(job['status'] in ('queued','needs_review') for job in jobs)
    if existing and not _started(conn, jobs) and (company['status'] in ('pending','running') or (company['status']=='done' and waiting_openings)):
        return 'already', cid, 'merged into the existing company; openings have not started'
    conn.execute("UPDATE companies SET status='pending',note='',updated_at=CURRENT_TIMESTAMP WHERE id=?", (cid,))
    return ('added' if existing is None else 'requeued'), cid, 'company queued for discovery; existing applications are preserved'


def mark_discovery(conn: sqlite3.Connection, cid: int, status: str, note: str = '') -> None:
    """Record discovery progress without undoing global removal.

    Args:
        conn: Caller transaction.
        cid: Stable company identifier.
        status: Discovery status: running, done or failed.
        note: Short result or diagnostic.
    """
    if status not in ('running', 'done', 'failed'):
        raise ValueError('invalid discovery status')
    conn.execute("UPDATE companies SET status=?,note=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND status!='removed'",
                 (status, note[:400], cid))


def promote_refresh(conn: sqlite3.Connection, company_ids: list[int] | None = None) -> int:
    """Schedule coalesced refreshes only after every prior opening is settled.

    Args:
        conn: Caller-owned scheduling transaction.
        company_ids: Optional explicit company scope; omitted means every company.

    Returns:
        Number of companies made pending.
    """
    if company_ids == []:
        return 0
    scope = _ids(company_ids) if company_ids is not None else None
    sql = "SELECT * FROM companies WHERE refresh_pending=1 AND paused=0 AND status NOT IN ('removed','running')"
    if scope is not None:
        sql += ' AND id IN (' + ','.join('?' for _ in scope) + ')'
    count = 0
    for c in conn.execute(sql, scope or ()).fetchall():
        if _unsettled(conn, _jobs(conn, c['id'])):
            continue
        _schedule(conn, c)
        conn.execute("UPDATE companies SET refresh_pending=0,status='pending',updated_at=CURRENT_TIMESTAMP WHERE id=?", (c['id'],))
        count += 1
    return count


def _search_condition(conn, query):
    """Match literal names/keys and exact verified aliases without fuzzy merging."""
    alias = resolve_company(conn, query) if query else None
    return "(instr(lower(company || ' ' || company_key),lower(?))>0 OR id=?)", (query, alias['id'] if alias is not None else -1)


def company_count(conn: sqlite3.Connection, query: str = '') -> int:
    """Count the same company search results that listing/pagination exposes.

    Args:
        conn: Readable company database.
        query: Literal name/key substring or an exact verified alias.

    Returns:
        Number of matching unique company identities.
    """
    where, args = _search_condition(conn, query)
    return conn.execute('SELECT COUNT(*) FROM companies WHERE ' + where, args).fetchone()[0]


def list_companies(conn: sqlite3.Connection, query: str = '', limit: int = 100, offset: int = 0) -> list[dict]:
    """List searchable company summaries, independently of discovery requests.

    Args:
        conn: Company-aware database.
        query: Literal case-insensitive substring of name or key.
        limit: Page size, 1 through 500.
        offset: Nonnegative result offset.

    Returns:
        Summary rows with unique opening, active and protected/review counts.
    """
    if type(limit) is not int or not 1 <= limit <= 500 or type(offset) is not int or offset < 0:
        raise ValueError('invalid page limits')
    where, args = _search_condition(conn, query)
    rows = conn.execute('SELECT * FROM companies WHERE ' + where + ' ORDER BY id LIMIT ? OFFSET ?', (*args, limit, offset)).fetchall()
    result = []
    for c in rows:
        jobs = _jobs(conn, c['id'])
        owned = _managed_active(conn, jobs)
        result.append({**dict(c), 'opening_count': len(jobs), 'active_count': sum(bool(j['claimed_by']) or j['status'] == 'running' or j['id'] in owned for j in jobs),
                       'review_count': sum(j['status'] == 'filled' or bool(conn.execute("SELECT 1 FROM applications WHERE (job_id=? OR url=?) AND state IN ('filled','approved') LIMIT 1", (j['id'],j['url'])).fetchone()) for j in jobs) if _table(conn, 'applications') else sum(j['status']=='filled' for j in jobs)})
    return result


def _ids(ids):
    if not isinstance(ids, list) or not 1 <= len(ids) <= 500 or any(type(i) is not int or i < 1 for i in ids):
        raise ValueError('give 1 to 500 company identifiers')
    return list(dict.fromkeys(ids))


def remove(conn: sqlite3.Connection, ids: list[int], preview: bool = False) -> dict:
    """Preview or globally suppress companies without deleting application history.

    Args:
        conn: Caller-owned transaction; writes should use BEGIN IMMEDIATE.
        ids: Canonical company identifiers.
        preview: Read-only impact calculation when true.

    Returns:
        Company identities and opening/pending/active/protected counts. Active
        rows retain claims and gain a cancellation request for the dispatcher.
    """
    ids = _ids(ids)
    companies = []; jobs = []
    for cid in ids:
        c = conn.execute('SELECT * FROM companies WHERE id=?', (cid,)).fetchone()
        if c:
            companies.append(c)
            jobs.extend(_jobs(conn, cid))
    owned = _managed_active(conn, jobs)
    active = [j for j in jobs if j['claimed_by'] or j['status'] == 'running' or j['id'] in owned]
    protected = [j for j in jobs if _application(conn, j) or j['status'] in ('filled','applied','already_applied','closed')]
    protected_ids = {j['id'] for j in protected}; active_ids = {j['id'] for j in active}
    pending = [j for j in jobs if j['id'] not in protected_ids | active_ids and j['status'] != 'cancelled']
    impact = {'companies': [{'id':c['id'],'company':c['company']} for c in companies], 'opening_count':len(jobs),
              'pending_count':len(pending), 'active_count':len(active), 'protected_count':len(protected)}
    if preview:
        return impact
    for c in companies:
        conn.execute("UPDATE companies SET status='removed',refresh_pending=0,note='removed globally',updated_at=CURRENT_TIMESTAMP WHERE id=?", (c['id'],))
        if _table(conn, 'queue_requests'):
            conn.execute("UPDATE queue_requests SET status='cancelled',note='company removed globally' WHERE company_key=? AND status IN ('pending','running')", (c['company_key'],))
    for j in active:
        conn.execute('UPDATE jobs SET company_cancel_requested=1 WHERE id=?', (j['id'],))
    for j in pending:
        conn.execute("UPDATE jobs SET company_cancel_state=COALESCE(company_cancel_state,status),status='cancelled',company_cancel_requested=1 WHERE id=?", (j['id'],))
    return {**impact,'removed':len(companies),'cancellation_requested':[j['id'] for j in active]}


def restore(conn: sqlite3.Connection, ids: list[int]) -> dict:
    """Restore discovery eligibility, preserving all prior posting/application states.

    Args:
        conn: Caller-owned write transaction.
        ids: Canonical company identifiers.

    Returns:
        Number of removed companies restored for explicit rediscovery.
    """
    count = 0
    for cid in _ids(ids):
        c = conn.execute("SELECT * FROM companies WHERE id=? AND status='removed'", (cid,)).fetchone()
        if c:
            conn.execute("UPDATE companies SET status='pending',note='',refresh_pending=0,updated_at=CURRENT_TIMESTAMP WHERE id=?", (cid,))
            for job in _jobs(conn,cid):
                conn.execute("UPDATE jobs SET status=company_cancel_state,company_cancel_requested=0,company_cancel_state=NULL WHERE id=? AND status='cancelled' AND claimed_by IS NULL AND company_cancel_state IN ('failed','blocked','scraped','tailored','needs_attention','unavailable') AND NOT EXISTS (SELECT 1 FROM applications a WHERE a.job_id=jobs.id OR a.url=jobs.url)", (job['id'],))
            count += 1
    return {'restored':count}


def set_paused(conn: sqlite3.Connection, ids: list[int], paused: bool) -> dict:
    """Pause or resume future company work without cancelling active openings.

    Args:
        conn: Caller-owned write transaction.
        ids: Canonical company identifiers; removed companies are left untouched.
        paused: Explicit boolean pause state, never an integer or truthy string.

    Returns:
        Requested pause state and number of existing companies changed.

    Raises:
        ValueError: Identifiers or the requested pause state are invalid.
    """
    identifiers = _ids(ids)
    if type(paused) is not bool:
        raise ValueError('paused must be true or false')
    changed = 0
    for cid in identifiers:
        changed += conn.execute("UPDATE companies SET paused=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND status!='removed' AND paused!=?",
                                (int(paused), cid, int(paused))).rowcount
    return {'paused': paused, 'changed': changed}
