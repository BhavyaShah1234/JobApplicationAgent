"""Bulk queueing: many links and companies saved durably, worked later by one runner, with additions while it runs
(tools/queue_ingest). Stage commands and discovery are stand-ins here: nothing reads a site, calls a model or fills a form."""
import json
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from jobagent import db, main
from jobagent.config import Settings, get_settings
from jobagent.tools import jobqueue as Q
from jobagent.tools import multi_input
from jobagent.tools import queue_ingest as I
from jobagent.tools.matching import Match
from jobagent.tools.pipeline import PipelineResult

ONE = "https://jobs.example.test/careers/1"
TWO = "https://jobs.example.test/careers/2"


def u(n):
    return f"https://jobs.example.test/careers/{n}"


@pytest.fixture
def world(tmp_path):
    s = Settings(state_dir=tmp_path / "state", data_dir=tmp_path / "data", outputs_dir=tmp_path / "outputs", pacing_max_per_company=2)
    s.data_dir.mkdir()
    conn = I.connect(s)
    yield s, conn
    conn.close()


def rows(conn, sql="SELECT url, status, source, company, notes FROM jobs ORDER BY id"):
    return [dict(r) for r in conn.execute(sql)]


def outcomes(got):
    return [(r["kind"], r["outcome"]) for r in got["results"]]


def application(conn, url, state, company="Acme", job_id=None):
    row = conn.execute("SELECT id FROM jobs WHERE url = ?", (url,)).fetchone()
    if row is None:
        row = {"id": conn.execute("INSERT INTO jobs (url, status, company, job_id) VALUES (?, 'scraped', ?, ?)", (url, company, job_id)).lastrowid}
    conn.execute("INSERT INTO applications (job_id, job_dir, url, state, company) VALUES (?, ?, ?, ?, ?)",
                 (row["id"], f"outputs/x/{row['id']}", url, state, company))
    conn.commit()


class FakePipeline:
    """Stands in for the shared pipeline: `scrape` fills the row as the real scrape does; any later stage reports `filled`."""

    def __init__(self, settings, companies=None, fail=(), during=None, job_ids=None):
        self.settings, self.companies, self.fail, self.during, self.job_ids, self.calls = settings, companies or {}, set(fail), during, job_ids or {}, []

    def run(self, url, *, through, **kw):
        self.calls.append((url, through, kw))
        if self.during:
            self.during(url, through)
        if url in self.fail:
            raise RuntimeError("fixture stage failed")
        conn = db.connect(self.settings.state_dir / "jobs.sqlite")
        with conn:
            conn.execute("UPDATE jobs SET company = ?, job_id = ?, title = 'Engineer' WHERE url = ?",
                         (self.companies.get(url, "Co " + url.rsplit("/", 1)[-1]), self.job_ids.get(url, url.rsplit("/", 1)[-1]), url))
        conn.close()
        return PipelineResult("scraped" if through == "scrape" else "filled")


def found(company, queued=0, note="", listings=3):
    return SimpleNamespace(company=company, counts={"queued": queued}, note=note, listings=listings)


def work(settings, pipeline, discover=lambda names: [found(n) for n in names], **kw):
    kw.setdefault("through", "scrape")
    kw.setdefault("limit", 50)
    return I.process(settings, pipeline=pipeline, discover=discover, log=lambda m: None, **kw)


# --- adding -----------------------------------------------------------------------------------------------------------------------

def test_many_links_and_companies_are_saved_and_each_input_has_its_own_result(world):
    s, conn = world
    lines = [u(n) for n in range(25)] + ["Acme, Inc.", "Beta Labs, Gamma", u(1) + "?utm_source=x", "acme", "--force",
                                         "ftp://files.example.test/x", "https://user:pw@jobs.example.test/1", "https://nohost", "???"]
    got = I.add(conn, "\n".join(lines))
    assert got["counts"] == {"added": 28, "duplicate": 2, "invalid": 5}
    assert len(rows(conn)) == 25 and {r["status"] for r in rows(conn)} == {"queued"} and {r["source"] for r in rows(conn)} == {"pasted"}
    assert [r["company"] for r in I.status(s)["requests"]][::-1] == ["Acme, Inc.", "Beta Labs", "Gamma"]
    assert all(r["status"] == "pending" for r in I.status(s)["requests"])
    conn.close()
    assert I.status(s)["queued"] == 25 and I.status(s)["startable"] == 28                 # still there for a new process


def test_adding_again_changes_nothing(world):
    _, conn = world
    I.add(conn, [ONE, "Acme"])
    got = I.add(conn, [ONE + "/#apply", "ACME Inc."])
    assert outcomes(got) == [("url", "already"), ("company", "already")]
    assert len(rows(conn)) == 1 and conn.execute("SELECT COUNT(*) FROM queue_requests").fetchone()[0] == 1


def test_routed_fragments_and_numbered_parameters_are_different_postings(world):
    _, conn = world
    got = I.add(conn, ["https://x.example.test/careers#/job/1", "https://x.example.test/careers#/job/2",
                       "https://x.example.test/a?ref=11", "https://x.example.test/a?ref=12"])
    assert got["counts"] == {"added": 4}


@pytest.mark.parametrize("state", ["approved", "submission_in_progress", "submission_unknown", "submitted", "confirmed", "filled"])
def test_a_sent_uncertain_or_waiting_application_is_never_queued_again(world, state):
    _, conn = world
    application(conn, ONE, state)
    for link in (ONE, ONE + "?utm_source=again"):
        got = I.add(conn, [link], retry=True, restore_removed=True)
        assert outcomes(got) == [("url", "refused")], got
    assert I.requeue(conn, [1])["queued"] == 0
    assert rows(conn)[0]["status"] == "scraped" and len(rows(conn)) == 1


@pytest.mark.parametrize("state", ["applied", "already_applied", "closed", "filled"])
def test_a_posting_on_record_is_refused(world, state):
    _, conn = world
    conn.execute("INSERT INTO jobs (url, status) VALUES (?, ?)", (ONE, state))
    conn.commit()
    assert outcomes(I.add(conn, [ONE], retry=True)) == [("url", "refused")]
    assert rows(conn)[0]["status"] == state


@pytest.mark.parametrize("state", ["failed", "blocked", "needs_attention", "scraped", "tailored"])
def test_an_earlier_attempt_runs_again_only_when_asked(world, state):
    _, conn = world
    conn.execute("INSERT INTO jobs (url, status) VALUES (?, ?)", (ONE, state))
    conn.commit()
    assert outcomes(I.add(conn, [ONE])) == [("url", "needs_retry")] and rows(conn)[0]["status"] == state
    assert outcomes(I.add(conn, [ONE], retry=True)) == [("url", "requeued")] and rows(conn)[0]["status"] == "queued"


def test_a_deleted_posting_returns_only_when_asked(world):
    _, conn = world
    I.add(conn, [ONE])
    from jobagent.tools import queue_admin
    queue_admin.delete(conn, [1])
    assert outcomes(I.add(conn, [ONE], retry=True)) == [("url", "refused")] and not rows(conn)
    assert outcomes(I.add(conn, [ONE], restore_removed=True)) == [("url", "added")] and len(rows(conn)) == 1


def test_a_pasted_link_that_discovery_had_skipped_is_queued_and_says_why(world):
    _, conn = world
    conn.execute("INSERT INTO jobs (url, status, notes, source) VALUES (?, 'skipped', 'location: outside the US', 'discovery')", (ONE,))
    conn.commit()
    got = I.add(conn, [ONE])
    assert outcomes(got) == [("url", "requeued")] and "outside the US" in got["results"][0]["note"]


def test_a_file_is_expanded_bad_rows_do_not_lose_good_ones_and_web_files_stay_in_the_data_folder(world, tmp_path):
    s, conn = world
    (s.data_dir / "targets.csv").write_text(f"company,url\nAcme,{ONE}\nBeta,\n,\nGamma,not-a-url\nAcme,{ONE}\n")
    (tmp_path / "outside.csv").write_text(f"company,url\nOther,{TWO}\n")
    got = I.add(conn, ["targets.csv", str(tmp_path / "outside.csv"), "../outside.csv", "missing.csv", "Delta"], files_root=s.data_dir)
    assert [r["company"] for r in rows(conn)] == ["Acme"]
    assert [r["company"] for r in conn.execute("SELECT company FROM queue_requests ORDER BY id")] == ["Beta", "Gamma", "Delta"]
    assert got["counts"]["invalid"] == 3 and got["counts"]["duplicate"] == 1


@pytest.mark.parametrize("bad", [[], "", ["  "], [1], None, ["x"] * 201])
def test_nothing_or_too_much_is_refused(world, bad):
    with pytest.raises(ValueError):
        I.add(world[1], bad)


# --- working ----------------------------------------------------------------------------------------------------------------------

def test_the_runner_looks_companies_up_takes_given_links_first_and_stops_at_the_limit(world):
    s, conn = world
    I.add(conn, ["Acme", ONE, TWO])

    def discover(names):
        c = db.connect(s.state_dir / "jobs.sqlite")
        Q.enqueue(c, Q.Listing(company="Acme", title="Found", url=u(9), locations=["Austin, TX"]),
                  Match("queued", "regex", "swe", 0.99, ""), None)
        c.close()
        return [found("Acme", queued=1)]

    pipe = FakePipeline(s)
    got = work(s, pipe, discover, limit=2)
    assert [c[0] for c in pipe.calls] == [ONE, TWO] and got["done"] == 2 and got["companies"][0]["status"] == "done"
    assert rows(conn)[-1]["status"] == "queued" and I.status(s)["startable"] == 1      # left waiting, and said so


def test_links_and_companies_added_while_it_runs_are_taken_by_the_same_runner(world):
    s, conn = world
    I.add(conn, [ONE])
    looked, refused = [], []

    def during(url, through):
        if url == ONE:
            c = I.connect(s)
            I.add(c, [TWO, "Late Company"])
            c.close()
            assert I.actor_status(s.state_dir)["active"]
            try:
                with I.actor(s.state_dir, "second", wait_s=0):
                    pass
            except I.ActorBusy as exc:
                refused.append(str(exc))

    pipe = FakePipeline(s, during=during)
    work(s, pipe, lambda names: looked.extend(names) or [found(n) for n in names])
    assert [c[0] for c in pipe.calls] == [ONE, TWO] and looked == ["Late Company"] and "already active" in refused[0]
    assert not I.actor_status(s.state_dir)["active"]


def test_failures_end_in_failed_without_stopping_the_rest_and_can_be_asked_for_again(world):
    s, conn = world
    I.add(conn, [ONE, TWO, "Broken", "Empty", "Fine"])

    def discover(names):
        if names == ["Broken"]:
            raise RuntimeError("no network")
        return [found(names[0], note="no careers page found", listings=0) if names == ["Empty"] else found(names[0], queued=0)]

    got = work(s, FakePipeline(s, fail=[ONE]), discover)
    assert I.failed(got)
    assert rows(conn, "SELECT url, status FROM jobs ORDER BY id") == [{"url": ONE, "status": "failed"}, {"url": TWO, "status": "scraped"}]
    assert {r["company"]: r["status"] for r in I.status(s)["requests"]} == {"Broken": "failed", "Empty": "failed", "Fine": "done"}
    again = FakePipeline(s)
    work(s, again, discover)
    assert not again.calls                                                          # nothing is retried by itself
    assert I.requeue(conn, [1])["queued"] == 1
    assert outcomes(I.add(conn, ["Broken"])) == [("company", "added")]


def test_an_interrupted_runner_leaves_work_that_the_next_one_finishes(world):
    s, conn = world
    I.add(conn, ["Acme"])

    def die(names):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        work(s, FakePipeline(s), die)
    assert I.status(s)["requests"][0]["status"] == "running" and not I.status(s)["actor"]["active"] and I.status(s)["startable"] == 1
    assert work(s, FakePipeline(s))["companies"][0]["status"] == "done"


@pytest.mark.parametrize("bad", [{"through": "submit"}, {"limit": 0}, {"browser_mode": "headful"}])
def test_the_runner_cannot_submit_or_take_bad_options(world, bad):
    with pytest.raises(ValueError):
        work(world[0], FakePipeline(world[0]), **bad)


def test_options_reach_every_posting_and_nothing_enables_submission(world):
    s, conn = world
    I.add(conn, [ONE])
    pipe = FakePipeline(s)
    work(s, pipe, through="apply", browser_mode="auto", options={"force": True, "no_ats": True, "allow_desktop_submit": True,
                                                               "ignore_eligibility": True})
    assert [c[1] for c in pipe.calls] == ["scrape", "apply"]                      # read first (pacing), then the stage asked for
    assert pipe.calls[1][2] == {"browser_mode": "auto", "force": True, "no_ats": True} and "force" not in pipe.calls[0][2]


def test_pacing_is_applied_to_the_employer_read_from_a_pasted_link_before_anything_is_filled(world):
    s, conn = world
    for n in (91, 92):
        application(conn, u(n), "submitted", "Acme")
    conn.execute("UPDATE applications SET submitted_at = strftime('%Y-%m-%dT%H:%M:%SZ','now')")
    conn.commit()
    I.add(conn, [ONE, TWO])
    pipe = FakePipeline(s, companies={ONE: "Acme Inc.", TWO: "Other"})
    got = work(s, pipe, through="apply")
    assert [(c[0], c[1]) for c in pipe.calls] == [(ONE, "scrape"), (TWO, "scrape"), (TWO, "apply")]
    row = conn.execute("SELECT status, claimed_by, company_slug FROM jobs WHERE url = ?", (ONE,)).fetchone()
    assert (row["status"], row["claimed_by"], row["company_slug"]) == ("queued", None, "acme")
    assert not I.failed(got) and I.status(s)["paced"] == [{"company": "acme", "waiting": 1, "recent": 2}] and I.status(s)["startable"] == 0


@pytest.mark.parametrize("written", ["Acme L.L.C.", "ACME, Inc.", "Acme Co. Ltd."])
def test_a_held_back_link_is_not_claimed_again_however_the_employer_is_written(world, written):
    s, conn = world
    for n in (91, 92):
        application(conn, u(n), "submitted", "Acme")
    conn.execute("UPDATE applications SET submitted_at = strftime('%Y-%m-%dT%H:%M:%SZ','now')")
    conn.commit()
    I.add(conn, [ONE])

    def guard(url, through):
        assert len(pipe.calls) < 4, "the same posting is being claimed over and over"

    pipe = FakePipeline(s, companies={ONE: written}, during=guard)
    got = work(s, pipe, through="apply")
    assert [c[1] for c in pipe.calls] == ["scrape"] and [r["state"] for r in got["results"]] == ["paced"]


@pytest.mark.parametrize("state", ["submitted", "submission_unknown", "approved"])
def test_a_queued_posting_sent_in_the_meantime_is_not_worked(world, state):
    s, conn = world
    I.add(conn, [ONE])
    application(conn, ONE, state)                                                 # e.g. by `jobagent run` / `submit` after it was queued
    pipe = FakePipeline(s)
    work(s, pipe, through="apply")
    assert not pipe.calls and rows(conn)[0]["status"] == "already_applied"


def test_a_company_named_in_a_file_cannot_move_a_link_out_of_its_real_employers_pacing(world):
    s, conn = world
    for n in (91, 92):
        application(conn, u(n), "filled", "Acme")
    conn.execute("UPDATE applications SET filled_at = strftime('%Y-%m-%dT%H:%M:%SZ','now')")
    conn.commit()
    (s.data_dir / "t.csv").write_text(f"company,url\nSomething Else,{ONE}\n")
    I.add(conn, ["t.csv"], files_root=s.data_dir)
    pipe = FakePipeline(s, companies={ONE: "Acme"})
    work(s, pipe, through="apply")
    assert [c[1] for c in pipe.calls] == ["scrape"]


def test_a_link_whose_employer_cannot_be_read_is_not_filled(world):
    s, conn = world
    I.add(conn, [ONE])
    pipe = FakePipeline(s, companies={ONE: ""})
    work(s, pipe, through="apply")
    assert [c[1] for c in pipe.calls] == ["scrape"] and rows(conn)[0]["status"] == "needs_review"


@pytest.mark.parametrize("state,ends", [("submitted", "already_applied"), ("submission_unknown", "already_applied"), ("filled", "needs_review")])
def test_a_requisition_already_applied_to_under_another_address_is_not_worked_again(world, state, ends):
    s, conn = world
    application(conn, "https://boards.example.test/acme/R-7001", state, "Acme", job_id="R-7001")
    I.add(conn, [ONE])
    pipe = FakePipeline(s, companies={ONE: "Acme Corp"}, job_ids={ONE: "R-7001"})
    work(s, pipe, through="apply")
    assert [c[1] for c in pipe.calls] == ["scrape"]
    assert conn.execute("SELECT status, claimed_by FROM jobs WHERE url = ?", (ONE,)).fetchone()[:] == (ends, None)


def test_a_looked_up_company_shows_its_postings_still_waiting_after_the_limit(world):
    s, _ = world
    I.add(world[1], [ONE, "Acme"])

    def discover(names):
        c = db.connect(s.state_dir / "jobs.sqlite")
        for n in (8, 9):
            Q.enqueue(c, Q.Listing(company="Acme", title=f"Found {n}", url=u(n), locations=["Austin, TX"]),
                      Match("queued", "regex", "swe", 0.9, ""), None)
        c.close()
        return [found("Acme", queued=2)]

    work(s, FakePipeline(s), discover, limit=1)
    state = I.status(s)
    assert (state["requests"][0]["status"], state["requests"][0]["waiting"], state["queued"]) == ("done", 2, 2)


# --- the real pipeline and the real scrape writer; only the stage commands are stand-ins ---------------------------------------------

@pytest.fixture
def real(tmp_path, monkeypatch):
    for name in ("state", "data", "outputs"):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(f"{name.upper()}_DIR", str(tmp_path / name))
    monkeypatch.setenv("SKILLS_USE_GRAPH", "false")
    monkeypatch.setenv("PACING_MAX_PER_COMPANY", "2")
    get_settings.cache_clear()
    conn = I.connect(get_settings())
    yield get_settings(), conn
    conn.close()
    get_settings.cache_clear()


def real_pipeline(settings, company, requisition=""):
    """The shared `Pipeline` whose scrape command writes through the real `scrape.save`; research then reports a failure, which
    shows whether the posting was allowed past the checks."""
    from jobagent.state import JobDescription
    from jobagent.tools.pipeline import Pipeline
    from jobagent.tools.scrape import save
    calls = []

    def invoke(stage, **kw):
        calls.append(stage)
        if stage != "scrape":
            return 1
        url = kw["urls"][0]
        save(JobDescription(title="Engineer", company=company, locations=["Austin, TX"], source_url=url, req_id=requisition or None), url, "text")
        return 0

    return Pipeline(conn=db.connect(settings.state_dir / "jobs.sqlite"), settings=settings, log=lambda m: None, invoke=invoke), calls


def recent(conn, count, company="Acme"):
    for n in range(count):
        application(conn, u(900 + n), "submitted", company)
    conn.execute("UPDATE applications SET submitted_at = strftime('%Y-%m-%dT%H:%M:%SZ','now')")
    conn.commit()


@pytest.mark.parametrize("earlier,stages,ends", [(1, ["scrape", "research"], "failed"), (2, ["scrape"], "queued")])
def test_pacing_at_the_cap_with_the_real_scrape_writer(real, earlier, stages, ends):
    s, conn = real
    recent(conn, earlier)
    conn.execute("INSERT INTO jobs (url, company, company_slug, status, source) VALUES (?, 'Typed Name', 'typed-name', 'queued', 'pasted')", (ONE,))
    conn.commit()
    pipe, calls = real_pipeline(s, "Acme")
    I.process(s, through="tailor", limit=3, pipeline=pipe, discover=lambda n: [], log=lambda m: None)
    row = conn.execute("SELECT status, claimed_by, company_slug FROM jobs WHERE url = ?", (ONE,)).fetchone()
    assert calls == stages and tuple(row) == (ends, None, "acme")


def test_a_sent_requisition_under_another_address_with_the_real_scrape_writer(real):
    s, conn = real
    pipe, calls = real_pipeline(s, "Acme", "REQ-4411")
    I.add(conn, [ONE])
    I.process(s, through="scrape", limit=1, pipeline=pipe, discover=lambda n: [], log=lambda m: None)
    job = conn.execute("SELECT id, job_id FROM jobs WHERE url = ?", (ONE,)).fetchone()
    conn.execute("INSERT INTO applications (job_id, job_dir, url, state, company) VALUES (?, 'outputs/acme/x', ?, 'submitted', 'Acme')", (job["id"], ONE))
    conn.commit()
    I.add(conn, [TWO])
    calls.clear()
    got = I.process(s, through="apply", limit=1, pipeline=pipe, discover=lambda n: [], log=lambda m: None)
    assert calls == ["scrape"] and got["results"][0]["state"] == "already_applied", (dict(job), got)


# --- one actor, from the command line ---------------------------------------------------------------------------------------------

@pytest.fixture
def cli(tmp_path, monkeypatch):
    for name in ("state", "data", "outputs"):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(f"{name.upper()}_DIR", str(tmp_path / name))
    get_settings.cache_clear()
    yield lambda *a: CliRunner().invoke(main.app, list(a))
    get_settings.cache_clear()


def test_the_command_line_adds_shows_and_requeues(cli, tmp_path):
    (tmp_path / "list.txt").write_text(f"{ONE}\n{TWO}\n\nAcme\n")
    r = cli("queue", "add", "-f", str(tmp_path / "list.txt"))
    assert r.exit_code == 0, r.output
    assert "3 added" in r.output
    r = cli("queue", "status")
    assert "2 queued" in r.output and "company pending: Acme" in r.output and "none active" in r.output
    assert "company lookup pending: Acme" in cli("queue").output
    r = cli("queue", "add", "https://nohost", "Beta")
    assert r.exit_code == 1 and "invalid" in r.output and "added: Beta" in r.output
    assert cli("queue", "requeue", "99").exit_code == 1


def test_a_second_actor_is_refused_from_the_command_line_but_adding_still_works(cli, monkeypatch):
    import jobagent.tools.pipeline as P
    ran = []
    monkeypatch.setattr(P, "Pipeline", lambda *a, **k: ran.append(1))
    with I.actor(get_settings().state_dir, "queue runner"):
        for command in (("run", ONE), ("queue", "run"), ("queue", "process")):
            r = cli(*command)
            assert r.exit_code != 0 and "already active" in " ".join(r.output.replace("│", " ").split()), (command, r.output)
        assert cli("queue", "add", ONE).exit_code == 0
        with pytest.raises(I.ActorBusy):
            multi_input.run_inputs([TWO], log=lambda m: None)
    assert not ran


def test_status_reads_a_state_folder_that_has_never_queued_anything(tmp_path):
    s = Settings(state_dir=tmp_path / "nothing")
    assert I.status(s)["startable"] == 0 and not (tmp_path / "nothing").exists()
    db.connect(s.state_dir / "jobs.sqlite").close()
    assert I.status(s)["requests"] == [] and json.dumps(I.status(s))


# --- an address that may be an earlier filled or sent posting --------------------------------------------------------------------

PLAIN = "https://www.example.test/careers/apply?gh_jid=77"


@pytest.mark.parametrize("state", ["filled", "approved", "submission_in_progress", "submission_unknown", "submitted", "confirmed"])
@pytest.mark.parametrize("extra", ["ref=12345", "source=9", "src=a1", "Referrer=2026", "ref=1&source=2&utm_source=x"])
def test_a_numbered_channel_parameter_absent_from_a_sent_or_filled_posting_is_held_back(world, state, extra):
    s, conn = world
    for _ in range(3):                                           # several applications on one posting, no requisition id
        if conn.execute("SELECT 1 FROM applications").fetchone() is None:
            application(conn, PLAIN, state)
    before = rows(conn)
    got = I.add(conn, [f"{PLAIN}&{extra}"], retry=True, restore_removed=True)["results"][0]
    assert got["outcome"] == "refused" and "may be the same posting" in got["note"] and "differ only by a numbered" in got["note"]
    assert rows(conn) == before


@pytest.mark.parametrize("stored, given", [
    (PLAIN + "&ref=111", PLAIN + "&ref=222"),                                   # the site numbers postings with it
    (PLAIN + "&ref=111", PLAIN),
    (PLAIN, "https://www.example.test/careers/apply?gh_jid=78&ref=12345"),      # another job id
    (PLAIN, PLAIN + "&id=2&ref=12345"),
    ("https://jobs.example.test/app#/job/1", "https://jobs.example.test/app?ref=5#/job/2"),      # another route
    (PLAIN, "https://www.example.test/careers/other?gh_jid=77&ref=12345"),
])
def test_distinct_postings_are_not_collapsed(world, stored, given):
    s, conn = world
    application(conn, stored, "filled")
    assert I.add(conn, [given])["counts"] == {"added": 1}


def test_the_same_route_with_a_numbered_parameter_and_a_recorded_alias_are_held_back(world):
    s, conn = world
    application(conn, "https://jobs.example.test/app#/job/1", "filled")
    assert I.add(conn, ["https://jobs.example.test/app?ref=5#/job/1"])["counts"] == {"refused": 1}
    application(conn, PLAIN, "submitted")
    apply_link = "https://ats.example.test/apply/abc"
    conn.execute("INSERT INTO url_aliases (alias, canonical) VALUES (?, ?)", (apply_link, PLAIN))
    conn.commit()
    assert I.add(conn, [apply_link + "?source=44"])["counts"] == {"refused": 1}
    assert I.add(conn, ["https://ats.example.test/apply/abd?source=44"])["counts"] == {"added": 1}


def test_a_parameter_stored_under_any_address_of_that_posting_is_never_set_aside(world):
    s, conn = world
    application(conn, PLAIN + "&ref=111", "filled")
    conn.execute("INSERT INTO url_aliases (alias, canonical) VALUES (?, ?)", (PLAIN, PLAIN + "&ref=111"))
    conn.commit()
    assert I.add(conn, [PLAIN + "&ref=222"])["counts"] == {"added": 1}


def test_an_unsent_posting_does_not_hold_anything_back(world):
    s, conn = world
    application(conn, PLAIN, "failed")
    assert I.add(conn, [PLAIN + "&ref=12345"])["counts"] == {"added": 1}


@pytest.mark.parametrize("status", ["needs_review", "skipped", "failed", "scraped"])
def test_an_ambiguous_row_already_stored_cannot_be_queued_by_adding_or_requeueing(world, status):
    s, conn = world
    application(conn, PLAIN, "filled")
    jid = conn.execute("INSERT INTO jobs (url, status, company) VALUES (?, ?, 'Acme')", (PLAIN + "&ref=12345", status)).lastrowid
    conn.commit()
    assert I.add(conn, [PLAIN + "&ref=12345"], retry=True)["counts"] == {"refused": 1}
    got = I.requeue(conn, [jid])
    assert got["queued"] == 0 and "may be the same posting" in got["refused"][0]["why"]
    assert conn.execute("SELECT status FROM jobs WHERE id = ?", (jid,)).fetchone()[0] == status


# --- discovered rows and the runner's claim ----------------------------------------------------------------------------------------

def discover_one(conn, url, company="Acme"):
    return Q.enqueue(conn, Q.Listing(company=company, title="Engineer", url=url, locations=["Austin, TX"]),
                     Match("queued", "regex", "swe", 0.8, "match"), None)


def applications_of(conn):
    return [tuple(r) for r in conn.execute("SELECT * FROM applications ORDER BY id")]


@pytest.mark.parametrize("state", ["filled", "submitted", "submission_unknown", "approved", "confirmed", "submission_in_progress"])
def test_discovery_asks_about_a_numbered_variant_of_a_filled_or_sent_posting(world, state):
    s, conn = world
    application(conn, PLAIN, state)
    before = applications_of(conn)
    assert discover_one(conn, PLAIN + "&ref=12345") == "needs_review"
    row = conn.execute("SELECT status, notes FROM jobs WHERE url = ?", (PLAIN + "&ref=12345",)).fetchone()
    assert row["status"] == "needs_review" and "may be the same posting" in row["notes"] and applications_of(conn) == before
    assert discover_one(conn, "https://www.example.test/careers/apply?gh_jid=78&ref=12345") == "queued"


@pytest.mark.parametrize("source", ["discovery", "pasted", None])
@pytest.mark.parametrize("through", ["scrape", "tailor", "apply"])
def test_the_runner_holds_a_variant_before_any_stage_and_goes_on_with_the_rest(world, source, through):
    s, conn = world
    application(conn, PLAIN, "filled")
    other = "https://www.example.test/careers/apply?gh_jid=78&ref=12345"
    for url, score in ((PLAIN + "&ref=12345", 0.9), (other, 0.5)):
        conn.execute("INSERT INTO jobs (url, status, company, company_slug, source, match_score) VALUES (?, 'queued', 'Other', 'other', ?, ?)",
                     (url, source, score))
    conn.commit()
    before, original = applications_of(conn), conn.execute("SELECT * FROM jobs WHERE url = ?", (PLAIN,)).fetchone()
    pipeline = FakePipeline(s)
    got = work(s, pipeline, through=through, limit=1)
    assert {url for url, *_ in pipeline.calls} == {other}                       # held rows do not use up the limit
    held = conn.execute("SELECT status, notes, claimed_by FROM jobs WHERE url = ?", (PLAIN + "&ref=12345",)).fetchone()
    assert held["status"] == "needs_review" and "not worked" in held["notes"] and held["claimed_by"] is None
    assert applications_of(conn) == before and tuple(conn.execute("SELECT * FROM jobs WHERE url = ?", (PLAIN,)).fetchone()) == tuple(original)
    assert [r["state"] for r in got["results"]][0] == "needs_review"


def test_a_row_reached_only_through_a_recorded_alias_is_held(world):
    s, conn = world
    application(conn, PLAIN, "submission_unknown")
    reused = "https://ats.example.test/start/xyz"
    conn.execute("INSERT INTO url_aliases (alias, canonical) VALUES (?, ?)", (reused, PLAIN + "&source=7"))
    conn.execute("INSERT INTO jobs (url, status, company) VALUES (?, 'queued', 'Acme')", (reused,))
    conn.commit()
    pipeline = FakePipeline(s)
    work(s, pipeline)
    assert not pipeline.calls and conn.execute("SELECT status FROM jobs WHERE url = ?", (reused,)).fetchone()[0] == "needs_review"


@pytest.mark.parametrize("stored, queued", [
    (PLAIN + "&ref=111", PLAIN + "&ref=222"),
    ("https://jobs.example.test/app#/job/1", "https://jobs.example.test/app?ref=5#/job/2"),
    (PLAIN, "https://www.example.test/careers/apply?gh_jid=79"),
])
def test_unrelated_postings_still_run(world, stored, queued):
    s, conn = world
    application(conn, stored, "submitted", company="Elsewhere")
    assert discover_one(conn, queued) == "queued"
    pipeline = FakePipeline(s)
    work(s, pipeline, through="scrape")
    assert [c[0] for c in pipeline.calls] == [Q.canonical_url(queued)]


def test_discovery_and_the_runner_leave_a_filled_posting_of_its_own_alone(world):
    s, conn = world
    application(conn, PLAIN, "filled")
    conn.execute("UPDATE jobs SET status = 'needs_review'")
    conn.commit()
    assert discover_one(conn, PLAIN) == "unchanged"
    conn.execute("UPDATE jobs SET status = 'queued'")
    conn.commit()
    pipeline = FakePipeline(s)
    work(s, pipeline)
    assert not pipeline.calls and conn.execute("SELECT status FROM jobs").fetchone()[0] == "needs_review"
