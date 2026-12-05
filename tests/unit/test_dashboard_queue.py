"""The dashboard's queue, end to end on isolated folders: real HTTP -> SQLite -> a real detached child running the real
`jobagent queue process` command -> the real queue runner and shared pipeline. Only the stage commands (scrape...) and discovery are
stand-ins in that child, so this proves queueing and execution control, not that any live form can be filled."""
import subprocess
import sys
import threading
import time

import pytest

from jobagent.config import Settings
from jobagent.dashboard import server as S
from jobagent.tools import queue_ingest as I
from test_dashboard import call

CHILD = r'''
import pathlib, sys, time
import jobagent.tools.discovery as D
import jobagent.tools.pipeline as P
from jobagent import db
from jobagent.tools import jobqueue as Q
from jobagent.tools.matching import Match

gate = pathlib.Path(sys.argv.pop(1))

def invoke(stage, **kw):
    url = kw["urls"][0]
    while not gate.exists():
        time.sleep(0.05)
    if url.endswith("/broken"):
        return 1
    from jobagent.state import JobDescription
    from jobagent.tools.scrape import save
    save(JobDescription(title="Engineer", company="Co " + url.rsplit("/", 1)[-1], locations=["Austin, TX"], source_url=url), url, "text")
    return 0

def discover_many(names, **kw):
    conn = db.connect()
    for name in names:
        Q.enqueue(conn, Q.Listing(company=name, title="Found role", url="https://jobs.example.test/found/" + Q.slug(name),
                                  locations=["Austin, TX"]), Match("queued", "regex", "swe", 0.8, "match"), None)
    return [D.Result(company=n, listings=1, counts={"queued": 1}) for n in names]

P.Pipeline._invoke = staticmethod(invoke)
D.discover_many = discover_many
from jobagent.main import app
app(sys.argv[1:])
'''


class Dashboard:
    """The real server on a free port, whose launches run the real command in a real child with the stand-ins above."""

    def __init__(self, tmp_path):
        self.tmp, self.children = tmp_path, []
        self.settings = Settings(state_dir=tmp_path / "state", data_dir=tmp_path / "data", outputs_dir=tmp_path / "outputs")
        self.gate = tmp_path / "gate"
        (tmp_path / "child.py").write_text(CHILD)
        self.start()

    def launch(self, cmd, **kw):
        args = cmd[cmd.index("jobagent.main") + 1:] if "jobagent.main" in cmd else cmd[1:]
        child = subprocess.Popen([sys.executable, str(self.tmp / "child.py"), str(self.gate), *args], **kw)
        self.children.append((args, child))
        return child

    def start(self):
        self.srv = S.make_server(self.settings, "127.0.0.1", 0, popen=self.launch)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()

    def post(self, path, body, **kw):
        return call(self.srv, "POST", path, body, **kw)

    def status(self):
        return call(self.srv, "GET", "/api/queue/status")[1]

    def jobs(self):
        return {r["url"]: r["status"] for r in call(self.srv, "GET", "/api/queue")[1]}


@pytest.fixture
def board(tmp_path, monkeypatch):
    for name in ("state", "data", "outputs"):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(f"{name.upper()}_DIR", str(tmp_path / name))
    monkeypatch.setenv("SKILLS_USE_GRAPH", "false")
    S._ACTIVE_RUNS.clear()
    d = Dashboard(tmp_path)
    yield d
    d.gate.touch()
    for _, child in d.children:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=10)
    d.stop()
    S._ACTIVE_RUNS.clear()


def until(check, seconds=60):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if got := check():
            return got
        time.sleep(0.1)
    raise AssertionError("timed out")


def u(name):
    return f"https://jobs.example.test/careers/{name}"


def test_queue_restart_start_append_while_running_and_finish(board):
    links = [u(n) for n in range(12)]
    code, got = board.post("/api/queue/add", {"inputs": ["\n".join(links + [u("broken")]), "Acme Robotics", "https://nohost"]})
    assert code == 200 and got["counts"] == {"added": 14, "invalid": 1} and not got["actor"]["active"]
    assert not board.children                                                   # adding starts nothing

    board.stop()                                                                # a new dashboard process sees the same queue
    board.start()
    state = board.status()
    assert state["queued"] == 13 and state["requests"][0]["company"] == "Acme Robotics" and state["requests"][0]["status"] == "pending"

    code, started = board.post("/api/queue/start", {"through": "scrape", "limit": 20})
    assert code == 200, started
    until(lambda: board.status()["actor"]["active"] and board.status()["running"] == 1)
    code, got = board.post("/api/queue/add", {"inputs": [u("late"), "Late Company"]})
    assert code == 200 and got["counts"] == {"added": 2} and got["actor"]["active"]

    S._ACTIVE_RUNS.clear()                                                      # as after a dashboard restart: only the lock knows
    board.stop()
    board.start()
    for path, body in (("/api/queue/start", {"through": "scrape"}), ("/api/run", {"inputs": [u("other")]})):
        code, got = board.post(path, body)
        assert code == 400 and "already active" in got["error"], got
    assert len(board.children) == 1

    board.gate.touch()
    child = board.children[0][1]
    assert child.wait(timeout=120) == 1                                         # one posting could not be read
    jobs = board.jobs()
    expected = {url: "scraped" for url in links + [u("late"), "https://jobs.example.test/found/acme-robotics",
                                                   "https://jobs.example.test/found/late-company"]}
    assert jobs == expected | {u("broken"): "failed"}, (board.settings.state_dir / "logs")
    state = board.status()
    assert not state["actor"]["active"] and state["startable"] == 0 and {r["status"] for r in state["requests"]} == {"done"}

    code, got = board.post("/api/queue/start", {"through": "scrape"})
    assert code == 400 and "nothing is waiting" in got["error"]
    broken = next(r["id"] for r in call(board.srv, "GET", "/api/queue")[1] if r["url"] == u("broken"))
    assert board.post("/api/queue/requeue", {"ids": [broken]})[1] == {"queued": 1, "refused": []}
    assert board.status()["startable"] == 1


def test_the_batch_limit_leaves_the_rest_waiting_for_the_next_start(board):
    board.gate.touch()
    board.post("/api/queue/add", {"inputs": [u(1), u(2), u(3)]})
    assert board.post("/api/queue/start", {"through": "scrape", "limit": 2})[0] == 200
    assert board.children[0][1].wait(timeout=120) == 0
    assert sorted(board.jobs().values()) == ["queued", "scraped", "scraped"] and board.status()["startable"] == 1
    assert board.post("/api/queue/start", {"through": "scrape", "limit": 2})[0] == 200
    assert board.children[1][1].wait(timeout=120) == 0
    assert set(board.jobs().values()) == {"scraped"}


def test_company_scoped_dashboard_start_runs_the_scoped_native_cli(board):
    board.gate.touch()
    assert board.post('/api/queue/add',{'inputs':['Scope First','Scope Other']})[0]==200
    conn=I.connect(board.settings)
    try:
        cid=conn.execute("SELECT id FROM companies WHERE company='Scope First'").fetchone()[0]
    finally:conn.close()
    status,body=board.post('/api/queue/start',{'through':'scrape','company_ids':[cid]})
    assert status==200,body
    args,child=board.children[0]
    assert args[-2:]==['--company-id',str(cid)]
    assert child.wait(timeout=120)==0
    assert board.jobs()=={'https://jobs.example.test/found/scope-first':'scraped'}
    conn=I.connect(board.settings)
    try:
        assert conn.execute("SELECT status FROM queue_requests WHERE company='Scope Other'").fetchone()[0]=='pending'
    finally:conn.close()


@pytest.mark.parametrize("body", [{"through": "submit"}, {"limit": 0}, {"limit": 21}, {"limit": "3"}, {"browser_mode": "x"}, {"force": "yes"}])
def test_starting_the_queue_refuses_submission_and_bad_options(board, body):
    board.post("/api/queue/add", {"inputs": [u(1)]})
    assert board.post("/api/queue/start", body)[0] == 400 and not board.children


@pytest.mark.parametrize("path,body", [("/api/queue/add", {"inputs": ["Acme"]}), ("/api/queue/start", {}),
                                       ("/api/queue/requeue", {"ids": [1]}), ("/api/queue/requests/delete", {"ids": [1]})])
def test_queue_changes_need_the_token_the_guard_header_and_a_writable_dashboard(board, path, body):
    assert board.post(path, body, cookie=False)[0] == 401
    assert board.post(path, body, headers={"X-Dashboard": "0"})[0] == 403
    assert board.post(path, body, headers={"Origin": "https://elsewhere.example"})[0] == 403
    assert board.post(path, body, host="elsewhere.example")[0] == 403
    board.srv.read_only = True
    assert board.post(path, body)[0] == 403
    assert call(board.srv, "GET", "/api/queue/status")[0] == 200
    assert not (board.settings.state_dir / "jobs.sqlite").exists() and not board.children


def test_bad_requests_are_explained_and_a_pending_company_can_be_removed(board):
    for body in ({}, {"inputs": 5}, {"inputs": []}, {"inputs": ["x"], "retry": "yes"}):
        assert board.post("/api/queue/add", body)[0] == 400, body
    board.post("/api/queue/add", {"inputs": ["Acme"]})
    rid = board.status()["requests"][0]["id"]
    assert board.post("/api/queue/requests/delete", {"ids": [rid]})[1] == {"deleted": 1, "refused": []}
    assert board.status()["requests"] == [] and board.post("/api/queue/requests/delete", {"ids": ["1"]})[0] == 400
    with I.actor(board.settings.state_dir, "jobagent run"):
        board.post("/api/queue/add", {"inputs": [u(1)]})
        assert "already active" in board.post("/api/queue/start", {})[1]["error"]


APP_STATES = ("failed", "blocked", "needs_attention", "filled", "approved", "submission_in_progress", "submission_unknown", "submitted",
              "confirmed")


def test_run_again_is_offered_exactly_where_the_server_accepts_it_and_delete_stays_refused(board):
    from jobagent.tools import queue_ingest as I

    conn = I.connect(board.settings)
    wanted = {}
    for job in ("failed", "blocked", "needs_attention"):
        for app in APP_STATES:
            url = u(f"{job}-{app}")
            jid = conn.execute("INSERT INTO jobs (url, status, company) VALUES (?, ?, 'Acme')", (url, job)).lastrowid
            conn.execute("INSERT INTO applications (job_id, job_dir, url, state, company) VALUES (?, ?, ?, ?, 'Acme')", (jid, f"o/{jid}", url, app))
            wanted[jid] = app in ("failed", "blocked", "needs_attention")
    twin = conn.execute("INSERT INTO jobs (url, status, company) VALUES (?, 'failed', 'Acme')", (u("failed-filled") + "?ref=12345",)).lastrowid
    wanted[twin] = False
    conn.commit()
    conn.close()
    shown = {r["id"]: r for r in call(board.srv, "GET", "/api/queue")[1]}
    assert {i: shown[i]["can_requeue"] for i in wanted} == wanted
    assert all(shown[i]["has_application"] for i in wanted if i != twin)
    code, got = board.post("/api/queue/delete", {"ids": [i for i in wanted if i != twin]})
    assert code == 200 and got["deleted"] == 0
    code, got = board.post("/api/queue/requeue", {"ids": list(wanted)})
    assert code == 200 and got["queued"] == sum(wanted.values()) == 9
    assert {r["id"] for r in got["refused"]} == {i for i, ok in wanted.items() if not ok}
    assert not board.children
