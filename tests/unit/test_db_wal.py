"""Same-host file WAL and read-only compatibility; all databases are temporary."""

import multiprocessing
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from jobagent import db
from jobagent.config import get_settings
from jobagent.dashboard import data as dashboard_data
from jobagent.tools import queue_ingest


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch):
    """Keep writable initialization away from canonical data and state."""
    for name in ("data", "state", "outputs"):
        folder = tmp_path / name
        folder.mkdir()
        monkeypatch.setenv(name.upper() + "_DIR", str(folder))
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


def _writer(path, held, release, result):
    conn = None
    try:
        conn = sqlite3.connect(path, timeout=0.25)
        conn.execute("BEGIN EXCLUSIVE")
        conn.execute("UPDATE wal_probe SET value=1 WHERE id=1")
        held.set()
        if not release.wait(10):
            raise RuntimeError("Fixture release did not arrive")
        conn.commit()
        result.put(("ok", None))
    except BaseException as exc:
        held.set()
        result.put(("error", type(exc).__name__ + ": " + str(exc)))
    finally:
        if conn is not None:
            conn.close()


def _committing_writer(path, result):
    conn = None
    try:
        conn = sqlite3.connect(path, timeout=0.25)
        conn.execute("UPDATE wal_probe SET value=1 WHERE id=1")
        conn.commit()
        result.put(("ok", None))
    except BaseException as exc:
        result.put(("error", type(exc).__name__ + ": " + str(exc)))
    finally:
        if conn is not None:
            conn.close()


def _probe(path):
    conn = db.connect(path)
    conn.execute("CREATE TABLE wal_probe(id INTEGER PRIMARY KEY,value INTEGER)")
    conn.execute("INSERT INTO wal_probe VALUES(1,0)")
    conn.commit()
    return conn


@pytest.mark.parametrize('unmatched_legacy_request', [False, True])
def test_current_queue_connection_does_not_wait_for_a_publication_writer(tmp_path, monkeypatch, unmatched_legacy_request):
    """Current queue initialization stays readable even behind a held writer."""
    settings = SimpleNamespace(state_dir=tmp_path / 'state')
    keeper = queue_ingest.connect(settings)
    queue_ingest.add(keeper, ['Acme'])
    if unmatched_legacy_request:
        keeper.execute("INSERT INTO queue_requests(company,company_key) VALUES ('Unresolved Legacy','unresolved-legacy')")
        keeper.commit()
    original_connect = db.connect

    def short_wait(path):
        connection = original_connect(path)
        connection.execute('PRAGMA busy_timeout=50')
        return connection

    monkeypatch.setattr(db, 'connect', short_wait)
    keeper.execute('BEGIN IMMEDIATE')
    keeper.execute("UPDATE companies SET note='uncommitted writer' WHERE company_key='acme'")
    try:
        reader = queue_ingest.connect(settings)
        try:
            assert reader.total_changes == 0
            assert not reader.in_transaction
            assert reader.execute("SELECT note FROM companies WHERE company_key='acme'").fetchone()[0] != 'uncommitted writer'
        finally:
            reader.close()
    finally:
        keeper.rollback()
        keeper.close()


def test_queue_connection_repairs_late_legacy_identity_only_once(tmp_path):
    """A matching NULL is repaired; unrelated request metadata stays intact."""
    settings = SimpleNamespace(state_dir=tmp_path / 'state')
    keeper = queue_ingest.connect(settings)
    queue_ingest.add(keeper, ['Acme'])
    cid = keeper.execute("SELECT id FROM companies WHERE company_key='acme'").fetchone()[0]
    keeper.execute("UPDATE queue_requests SET company_id=NULL,note='retained',status='failed'")
    keeper.commit()
    repaired = queue_ingest.connect(settings)
    try:
        row = repaired.execute('SELECT company_id,note,status FROM queue_requests').fetchone()
        assert tuple(row) == (cid, 'retained', 'failed')
        assert repaired.total_changes == 1
    finally:
        repaired.close()
        keeper.close()
    current = queue_ingest.connect(settings)
    try:
        assert current.total_changes == 0
        assert not current.in_transaction
    finally:
        current.close()


def _stop(process):
    process.join(5)
    if process.is_alive():
        process.terminate()
        process.join(5)


def test_readonly_reader_sees_committed_snapshot_while_another_process_holds_writer(tmp_path):
    path = tmp_path / "jobs.sqlite"
    keeper = _probe(path)
    ctx = multiprocessing.get_context("spawn")
    held, release, result = ctx.Event(), ctx.Event(), ctx.Queue()
    process = ctx.Process(target=_writer, args=(str(path), held, release, result))
    process.start()
    try:
        assert held.wait(10), "Writer did not enter the fixture transaction"
        reader = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=0.25)
        try:
            assert reader.execute("SELECT value FROM wal_probe WHERE id=1").fetchone()[0] == 0
        finally:
            reader.close()
        # Even normal writer initialization of an already-current schema must
        # not try needless schema writes behind the held writer.
        current = db.connect(path)
        try:
            assert current.in_transaction is False and current.total_changes == 0
        finally:
            current.close()
    finally:
        release.set()
        _stop(process)
        keeper.close()
    assert process.exitcode == 0
    assert result.get(timeout=3) == ("ok", None)
    result.close()


def test_writer_commits_while_another_connection_keeps_its_read_snapshot(tmp_path):
    path = tmp_path / "jobs.sqlite"
    keeper = _probe(path)
    reader = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=0.25)
    reader.execute("BEGIN")
    assert reader.execute("SELECT value FROM wal_probe WHERE id=1").fetchone()[0] == 0
    ctx = multiprocessing.get_context("spawn")
    result = ctx.Queue()
    process = ctx.Process(target=_committing_writer, args=(str(path), result))
    process.start()
    try:
        assert result.get(timeout=10) == ("ok", None)
        assert reader.execute("SELECT value FROM wal_probe WHERE id=1").fetchone()[0] == 0
        reader.rollback()
        assert reader.execute("SELECT value FROM wal_probe WHERE id=1").fetchone()[0] == 1
    finally:
        reader.close()
        keeper.close()
        _stop(process)
        result.close()
    assert process.exitcode == 0


def test_new_database_keeps_durability_timeout_schema_and_foreign_keys(tmp_path):
    path = tmp_path / "jobs.sqlite"
    raw = sqlite3.connect(path)
    synchronous = raw.execute("PRAGMA synchronous").fetchone()[0]
    raw.close()
    conn = db.connect(path)
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == synchronous
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 30_000
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.in_transaction is False
        assert {"jobs", "applications", "companies", "submission_attempts"} <= {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO jobs(url,company_id) VALUES('https://jobs.example.test/invalid-parent',999999)")
        conn.rollback()
    finally:
        conn.close()


def test_existing_delete_database_migrates_without_losing_postings(tmp_path):
    path = tmp_path / "legacy.sqlite"
    raw = sqlite3.connect(path)
    raw.executescript(db.SCHEMA)
    raw.execute("INSERT INTO jobs(id,url,company,title,status) VALUES(17,'https://jobs.example.test/17','Acme','Software Engineer','queued')")
    raw.commit()
    assert raw.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    raw.close()
    conn = db.connect(path)
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        row = conn.execute("SELECT * FROM jobs WHERE id=17").fetchone()
        assert row["url"] == "https://jobs.example.test/17" and row["company"] == "Acme" and row["company_id"] is not None
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.in_transaction is False
    finally:
        conn.close()


def test_in_memory_database_does_not_require_file_wal():
    conn = db.connect(Path(":memory:"))
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "memory"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        conn.close()


def test_legacy_readonly_dashboard_does_not_upgrade_schema_or_journal(tmp_path):
    folder = tmp_path / "legacy"
    folder.mkdir()
    path = folder / "jobs.sqlite"
    raw = sqlite3.connect(path)
    raw.execute("CREATE TABLE jobs(id INTEGER PRIMARY KEY,url TEXT)")
    raw.commit()
    raw.close()
    before = path.read_bytes()
    result = dashboard_data.queue_page(SimpleNamespace(state_dir=folder), "companies", {})
    assert result["migration_required"] is True
    assert path.read_bytes() == before
    raw = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        assert raw.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        assert raw.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [("jobs",)]
    finally:
        raw.close()


def test_wal_dashboard_connection_stays_readonly_and_sees_latest_commit(tmp_path):
    path = tmp_path / "jobs.sqlite"
    keeper = _probe(path)
    reader = dashboard_data.ro_conn(SimpleNamespace(state_dir=tmp_path))
    try:
        assert reader.execute("SELECT value FROM wal_probe WHERE id=1").fetchone()[0] == 0
        keeper.execute("UPDATE wal_probe SET value=1 WHERE id=1")
        keeper.commit()
        assert reader.execute("SELECT value FROM wal_probe WHERE id=1").fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            reader.execute("UPDATE wal_probe SET value=2 WHERE id=1")
    finally:
        reader.close()
        keeper.close()


def test_wal_refusal_is_explicit_instead_of_silent_delete_fallback():
    class RefusesWal:
        def execute(self, sql):
            if sql == "PRAGMA database_list":
                return SimpleNamespace(fetchall=lambda: [(0, "main", "/private/jobs.sqlite")])
            if sql == 'PRAGMA busy_timeout':
                return SimpleNamespace(fetchone=lambda: (30_000,))
            return SimpleNamespace(fetchone=lambda: ("delete",))

    with pytest.raises(RuntimeError, match="refused WAL"):
        db._enable_wal(RefusesWal())


def test_busy_legacy_journal_transition_has_a_bounded_wait_and_keeps_timeout(tmp_path):
    path = tmp_path / 'busy.sqlite'
    writer = sqlite3.connect(path)
    writer.execute('CREATE TABLE proof(id INTEGER)')
    writer.commit()
    writer.execute('BEGIN IMMEDIATE')
    opener = sqlite3.connect(path, timeout=0.05)
    started = time.monotonic()
    try:
        with pytest.raises(sqlite3.OperationalError, match='locked'):
            db._enable_wal(opener)
        assert time.monotonic() - started < 1
        assert opener.execute('PRAGMA busy_timeout').fetchone()[0] == 50
        assert opener.execute('PRAGMA journal_mode').fetchone()[0] == 'delete'
    finally:
        writer.rollback()
        opener.close()
        writer.close()


def test_mode_read_time_is_deducted_from_the_transition_budget(tmp_path, monkeypatch):
    raw = sqlite3.connect(tmp_path / 'slow-mode-read.sqlite', timeout=0.1)
    clock = [10.0]
    budget_at_transition = []

    class SlowModeRead:
        def execute(self, sql):
            if sql == 'PRAGMA journal_mode':
                clock[0] += 0.08
            elif sql == 'PRAGMA journal_mode=WAL':
                budget_at_transition.append(raw.execute('PRAGMA busy_timeout').fetchone()[0])
            return raw.execute(sql)

    monkeypatch.setattr(db, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    try:
        db._enable_wal(SlowModeRead())
        assert len(budget_at_transition) == 1 and 0 <= budget_at_transition[0] <= 20
        assert raw.execute('PRAGMA busy_timeout').fetchone()[0] == 100
    finally:
        raw.close()


def test_failed_wal_initialization_closes_connection_before_schema_mutation(tmp_path, monkeypatch):
    created = []
    original = sqlite3.connect

    def capture(*args, **kwargs):
        conn = original(*args, **kwargs)
        created.append(conn)
        return conn

    def refuse(_conn):
        raise sqlite3.OperationalError("fixture journal transition refused")

    monkeypatch.setattr(db.sqlite3, "connect", capture)
    monkeypatch.setattr(db, "_enable_wal", refuse)
    with pytest.raises(sqlite3.OperationalError, match="transition refused"):
        db.connect(tmp_path / "refused.sqlite")
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        created[0].execute("SELECT 1")
