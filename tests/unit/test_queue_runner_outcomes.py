"""Queue defects found while adding bulk queueing. This module uses only the interfaces that existed before it, so the same file
shows each defect on the old code and its fix on the new."""
import pytest

from jobagent import db
from jobagent.config import Settings
from jobagent.tools import jobqueue as Q
from jobagent.tools import queue_admin as QA
from jobagent.tools.locations import Decision
from jobagent.tools.matching import Match
from jobagent.tools.pipeline import Pipeline
from jobagent.tools.queue_runner import run_queue

US = Decision("us", "location text", "Austin, TX")
NON_US = Decision("non_us", "London is outside the United States", "London")
QUEUED = Match("queued", "regex", "swe", 0.7, "regex match")


@pytest.fixture
def world(tmp_path):
    s = Settings(state_dir=tmp_path / "state", data_dir=tmp_path / "data", outputs_dir=tmp_path / "outputs")
    conn = db.connect(s.state_dir / "jobs.sqlite")
    yield s, conn
    conn.close()


def add(conn, url, company="Acme"):
    Q.enqueue(conn, Q.Listing(company=company, title="Engineer", url=url, locations=["Austin, TX"]), QUEUED, US)


def test_a_posting_that_cannot_be_read_ends_failed_and_is_not_retried_by_itself(world):
    s, conn = world
    url = "https://jobs.example.test/careers/1"
    add(conn, url)
    calls = []

    def invoke(stage, **kw):
        calls.append(stage)
        return 1                                                    # scrape fails and records nothing on the row

    run_queue(conn, through="scrape", limit=1, company=None, outputs_dir=s.outputs_dir, slug_of=str, log=lambda m: None,
              pipeline=Pipeline(conn=conn, settings=s, log=lambda m: None, invoke=invoke), connect=lambda: db.connect(s.state_dir / "jobs.sqlite"))
    row = conn.execute("SELECT status, claimed_by FROM jobs WHERE url = ?", (url,)).fetchone()
    assert calls == ["scrape"] and (row["status"], row["claimed_by"]) == ("failed", None)
    conn.execute("UPDATE jobs SET updated_at = '2000-01-01T00:00:00Z'")
    conn.commit()
    assert Q.requeue_stale(conn) == 0                               # a 'running' row without a claim used to come back for ever


def test_discovery_does_not_filter_out_a_link_the_candidate_gave(world):
    _, conn = world
    url = "https://jobs.example.test/careers/2"
    conn.execute("INSERT INTO jobs (url, status, source) VALUES (?, 'queued', 'pasted')", (url,))
    conn.commit()
    Q.enqueue(conn, Q.Listing(company="Acme", title="Engineer", url=url, locations=["London"]), QUEUED, NON_US)
    assert conn.execute("SELECT status FROM jobs WHERE url = ?", (url,)).fetchone()[0] == "queued"


def test_a_deleted_link_with_tracking_text_is_not_rediscovered(world):
    _, conn = world
    raw = "https://jobs.example.test/careers/3?utm_source=mail"
    conn.execute("INSERT INTO jobs (url, status) VALUES (?, 'queued')", (raw,))
    conn.commit()
    jid = conn.execute("SELECT id FROM jobs").fetchone()[0]
    assert QA.delete(conn, [jid])["deleted"] == 1
    add(conn, "https://jobs.example.test/careers/3")
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0


@pytest.mark.parametrize("name", ["ref", "source", "src", "referrer"])
def test_a_numbered_ref_parameter_still_tells_two_postings_apart(name):
    base = "https://jobs.example.test/apply"
    assert Q.canonical_url(f"{base}?{name}=1001") != Q.canonical_url(f"{base}?{name}=1002")
    assert Q.canonical_url(f"{base}?{name}=linkedin") == Q.canonical_url(base)
