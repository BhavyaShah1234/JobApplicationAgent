"""The dashboard's web server: standard library only (no new dependency), bound to this machine, behind a token.

- Every request needs the token (first visit `/?t=<token>` sets an HttpOnly, SameSite=Strict cookie) and a Host header that names this machine,
  so another website cannot read it or drive it (DNS rebinding, cross-site requests).
- GET serves the page and read-only JSON (`/api/overview`, `queue`, `applications`, `review`, `hitl`, `runs`, `run/<id>`, `outcomes`, `presence`).
- POST, only with the cookie, a JSON body and the `X-Dashboard: 1` header: answer a question the agent is waiting on (never a secret:
  those are answered in a terminal), add job links and companies to the durable queue (`/api/queue/add`), start the one queue runner
  (`/api/queue/start`, `jobagent queue process`), queue postings again, delete queued postings and company lookups, start
  `jobagent run` up to `apply`, and switch the candidate's presence
  (`/api/presence`: available for questions, or away so jobs that need them wait at the end of the queue), and answer a saved
  application question (`/api/saved-questions/answer`: kept in that application's questions.json and given to the agent the
  next time that application asks it). There is no route that approves or submits.
"""

import hmac
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from jobagent.dashboard import data

STATIC = Path(__file__).parent / "static"                    # the built React app (frontend/, built by scripts/build_dashboard.sh)
CONTENT_TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".html": "text/html; charset=utf-8", ".svg": "image/svg+xml",
                 ".png": "image/png", ".ico": "image/x-icon", ".json": "application/json", ".map": "application/json", ".woff2": "font/woff2", ".webmanifest": "application/manifest+json"}
ROOT_FILES = {"manifest.webmanifest", "icon.svg"}                 # the only files served from the top of the build (installable on a phone)
ASSET = re.compile(r"^[A-Za-z0-9._-]{1,120}$")
CSP = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"


def frame_origin(url: str) -> str:
    """The scheme://host:port of the noVNC address, the only place the page may embed (CSP frame-src); '' when there is none."""
    u = urlparse(url or "")
    return f"{u.scheme}://{u.netloc}" if u.scheme in ("http", "https") and u.netloc else ""


def vnc_status(url: str) -> dict:
    """Whether something is listening where noVNC should be (a quick TCP connect from this machine), so the page can say what is wrong."""
    u = urlparse(url or "")
    if not u.hostname:
        return {"url": "", "reachable": False}
    try:
        socket.create_connection((u.hostname, u.port or (443 if u.scheme == "https" else 80)), timeout=0.6).close()
        return {"url": url, "reachable": True}
    except OSError:
        return {"url": url, "reachable": False}
NOT_BUILT = ("<!doctype html><meta charset=utf-8><title>Job agent</title><body style='font:16px system-ui;max-width:640px;margin:48px auto'>"
             "<h1 style='font-size:20px'>The dashboard front end is not built</h1><p>Run <code>scripts/build_dashboard.sh build</code> in the repository "
             "(it uses a Node container), then reload this page.</p></body>")
COOKIE = "jobagent_dashboard"
THROUGH = ("scrape", "tailor", "apply")          # a started run never goes past the review screen
UI_PATHS = frozenset(("/", "/index.html", "/overview", "/jobs", "/browser", "/questions", "/review", "/queue", "/runs", "/outcomes", "/start"))
MAX_BODY = 64_000
_ACTIVE_RUNS = {}
SIGN_IN = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Job agent</title>
<body style="font:16px system-ui;max-width:640px;margin:48px auto;padding:0 16px;line-height:1.5">
<h1 style="font-size:20px">The dashboard is running, but this page needs its access link</h1>
<p>The address ends in <code>?t=</code> and a long token. It was printed when the dashboard started:</p>
<pre style="background:#eee;padding:10px;overflow:auto">scripts/dashboard.sh url</pre>
<p>or, when it was started inside the agent container:</p>
<pre style="background:#eee;padding:10px;overflow:auto">docker exec jobagent jobagent dashboard --print-url</pre>
<p>Open that address once; your browser then remembers it.</p></body>"""


_EPHEMERAL: dict[str, str] = {}


def load_token(settings) -> str:
    """The saved token (state/dashboard/token, or $DASHBOARD_TOKEN_FILE; readable by you only), made on first use so a bookmarked URL keeps working. When the state
    folder cannot be written (a read-only view of live data) the token lives only for this process and is printed at start."""
    p = Path(os.environ["DASHBOARD_TOKEN_FILE"]) if os.environ.get("DASHBOARD_TOKEN_FILE") else settings.state_dir / "dashboard" / "token"
    d = p.parent
    try:
        t = p.read_text().strip()
        if len(t) >= 16:
            return t
    except OSError:
        pass
    t = secrets.token_urlsafe(24)
    try:
        d.mkdir(parents=True, exist_ok=True)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as h:
            h.write(t)
        return t
    except OSError:
        return _EPHEMERAL.setdefault(str(p), t)


def _options(through: str, limit, browser_mode: str, no_ats, force) -> None:
    if through not in THROUGH:
        raise ValueError(f"through must be one of {', '.join(THROUGH)} (the dashboard never submits)")
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("limit must be between 1 and 20")
    if browser_mode not in ('auto', 'docker', 'desktop') or type(no_ats) is not bool or type(force) is not bool:
        raise ValueError('invalid browser mode or run options')


def _refuse_if_active(settings) -> None:
    """One application actor: a child this server started that is still alive, or anyone holding the state folder's runner lock
    (which survives a dashboard restart and covers runs started in a terminal)."""
    from jobagent.tools import queue_ingest
    from jobagent.execution.admission import lease
    with lease(settings.state_dir):
        pass
    child = _ACTIVE_RUNS.get(str(settings.state_dir.resolve()))
    if (child is not None and child.poll() is None) or queue_ingest.actor_status(settings.state_dir)['active']:
        raise ValueError('a run is already active; follow it under Jobs or answer its Questions first. You can still add to the queue')


def _launch(settings, args: list[str], what: str, popen) -> tuple[int, str, list[str]]:
    """`jobagent ARGS` as a detached process whose output and exit code stay visible under Runs: (pid, run id, command)."""
    exe = shutil.which("jobagent")
    cmd = [exe] if exe else [sys.executable, "-m", "jobagent.main"]
    cmd += args
    from jobagent.log import RunLog
    run_id = uuid.uuid4().hex[:12]
    directory = settings.state_dir / 'logs'
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / f'dashboard-launch-{run_id}.stdout.log'
    logger = RunLog('dashboard-run', run_id, directory=directory, quiet=True)
    logger.info(f'Starting {what}; output: ' + output.name)
    try:
        with output.open('w') as stream:
            proc = popen(cmd, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                         start_new_session=True, cwd=str(settings.state_dir.parent))
    except Exception as exc:
        logger.error(f'Could not start the run: {type(exc).__name__}')
        logger.close()
        raise ValueError('could not start the job agent; see Runs') from exc
    if callable(getattr(proc, 'poll', None)) and callable(getattr(proc, 'wait', None)):
        _ACTIVE_RUNS[str(settings.state_dir.resolve())] = proc

        def watch():
            try:
                while True:
                    try:
                        code = proc.wait(timeout=30)
                        break
                    except subprocess.TimeoutExpired:
                        logger._record('heartbeat', 'dashboard-run', 'Run is active; see job progress and questions')
                logger._record('info' if code == 0 else 'error', 'dashboard-run', f'Run exited with code {code}; output: {output.name}')
                logger._record('end', 'dashboard-run', 'Run finished', {'exit_code': code})
            finally:
                logger.close()
        threading.Thread(target=watch, daemon=True).start()
    else:
        logger.close()  # a test launcher does not own a real child to monitor
    return getattr(proc, "pid", 0), run_id, cmd


def start_run(settings, inputs, through: str, limit: int, popen=subprocess.Popen, *,
              browser_mode='auto', no_ats=False, force=False) -> dict:
    """`jobagent run INPUTS --through ... --limit ...` as a detached process. ValueError for anything not allowed."""
    if through not in THROUGH:
        raise ValueError(f"through must be one of {', '.join(THROUGH)} (the dashboard never submits)")
    if not isinstance(inputs, list) or not 1 <= len(inputs) <= 10:
        raise ValueError("give between 1 and 10 inputs (job URLs, company names or a file name); use the queue for more")
    clean = []
    for x in inputs:
        if not isinstance(x, str):
            raise ValueError('each input must be text')
        x = x.strip()
        if not x or len(x) > 500 or "\n" in x or "\r" in x or x.startswith("-"):
            raise ValueError(f"not an acceptable input: {x[:40]!r}")
        clean.append(x)
    _options(through, limit, browser_mode, no_ats, force)
    _refuse_if_active(settings)
    args = ["run", *clean, "--through", through, "--limit", str(limit), '--browser-mode', browser_mode]
    args += (['--no-ats'] if no_ats else []) + (['--force'] if force else [])
    pid, run_id, cmd = _launch(settings, args, 'an unsubmitted run', popen)
    return {"pid": pid, 'run_id': run_id, "command": " ".join(cmd), "note": "watch it under Jobs and Runs; it stops at the review screen"}


def start_queue(settings, through: str, limit: int, popen=subprocess.Popen, *, browser_mode='auto', no_ats=False, force=False, company_ids=None) -> dict:
    """`jobagent queue process` as a detached process: the one runner for whatever is waiting. ValueError when one is already
    active, nothing can be taken now, or an option is not allowed."""
    from jobagent.tools import queue_ingest
    _options(through, limit, browser_mode, no_ats, force)
    _refuse_if_active(settings)
    if company_ids is not None:
        from jobagent.tools import company_queue as C
        company_ids = C._ids(company_ids)
    state = queue_ingest.status(settings,company_ids=company_ids) if company_ids is not None else queue_ingest.status(settings)
    if not state['startable']:
        why = ('every queued posting is held back by per-company pacing' if state['paced'] else 'nothing is waiting in the queue')
        raise ValueError(f'nothing to start: {why}')
    args = ["queue", "process", "--through", through, "--limit", str(limit), '--browser-mode', browser_mode]
    args += (['--no-ats'] if no_ats else []) + (['--force'] if force else [])
    for cid in company_ids or []:
        args += ['--company-id',str(cid)]
    pid, run_id, cmd = _launch(settings, args, 'the queue runner (it never submits)', popen)
    return {"pid": pid, 'run_id': run_id, "command": " ".join(cmd),
            "note": f"working up to {limit} posting(s); it stops at the review screen"}


class Server(ThreadingHTTPServer):
    """The dashboard's HTTP server: the settings, the access token, the Host names it answers to, the noVNC address and whether it is read-only."""
    daemon_threads = True

    def __init__(self, addr, settings, token: str, allowed_hosts: set[str], popen=subprocess.Popen, novnc_url: str = "", read_only: bool = False):
        super().__init__(addr, Handler)
        self.settings, self.token, self.allowed_hosts, self.popen, self.novnc_url = settings, token, allowed_hosts, popen, novnc_url
        self.read_only = read_only
        self.lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    """Handles one request: checks the Host header and the token, serves the React build and the JSON routes, and (unless read-only) the actions: answering, queueing and starting runs."""
    server_version = "jobagent-dashboard"

    def log_message(self, *_):                       # no access log on the terminal
        """Silence the default access log (the terminal stays readable)."""
        pass

    # --- guards ----------------------------------------------------------------------------------------------------------------
    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").strip()
        name = host[1:].split("]")[0] if host.startswith("[") else host.rsplit(":", 1)[0]
        return name.lower() in self.server.allowed_hosts

    def _cookie_ok(self) -> bool:
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE and hmac.compare_digest(v, self.server.token):
                return True
        return False

    def _send(self, code: int, body: bytes, ctype: str, headers: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if "Cache-Control" not in (headers or {}):
            self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        origin = frame_origin(self.server.novnc_url)
        self.send_header("Content-Security-Policy", CSP + (f"; frame-src {origin}" if origin else "; frame-src 'none'"))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    # --- GET -------------------------------------------------------------------------------------------------------------------
    def do_GET(self) -> None:
        """Serve the page, its assets, the manifest and icon, and the read-only JSON routes (all behind the token)."""
        if not self._host_ok():
            return self._send(403, b"forbidden host", "text/plain")
        url = urlparse(self.path)
        if url.path == "/favicon.ico":
            return self._send(204, b"", "image/x-icon")
        q = parse_qs(url.query)
        if url.path in UI_PATHS and "t" in q and hmac.compare_digest(q["t"][0], self.server.token):
            return self._send(302, b"", "text/plain", {"Location": url.path, "Set-Cookie": f"{COOKIE}={self.server.token}; HttpOnly; SameSite=Strict; Path=/"})
        if not self._cookie_ok():
            return self._send(401, SIGN_IN.encode(), "text/html; charset=utf-8")
        s = self.server.settings
        if url.path in UI_PATHS:
            index = STATIC / "index.html"
            return self._send(200, index.read_bytes(), CONTENT_TYPES[".html"]) if index.is_file() else self._send(503, NOT_BUILT.encode(), CONTENT_TYPES[".html"])
        if url.path.lstrip("/") in ROOT_FILES and (STATIC / url.path.lstrip("/")).is_file():
            f = STATIC / url.path.lstrip("/")
            return self._send(200, f.read_bytes(), CONTENT_TYPES.get(f.suffix, "application/octet-stream"), {"Cache-Control": "private, max-age=3600"})
        if url.path.startswith("/assets/"):
            name = url.path[len("/assets/"):]
            f = STATIC / "assets" / name
            if not ASSET.match(name) or not f.is_file():
                return self._json({"error": "not found"}, 404)
            return self._send(200, f.read_bytes(), CONTENT_TYPES.get(f.suffix, "application/octet-stream"), {"Cache-Control": "private, max-age=3600"})
        if url.path in ("/api/queue/companies", "/api/queue/openings"):
            try:
                return self._json(data.queue_page(s, url.path.rsplit("/", 1)[-1], q))
            except ValueError as exc:
                return self._json({"error": str(exc)}, 400)
        if url.path == '/api/executions' or url.path.startswith('/api/executions/'):
            from jobagent.execution import service
            try:
                if url.path == '/api/executions/capabilities':
                    return self._json(service.capabilities(s))
                if url.path == '/api/executions':
                    if set(q) - {'request_id'} or len(q.get('request_id', [])) > 1:
                        raise ValueError('Only one request_id filter is supported')
                    return self._json(service.list_executions(s, (q.get('request_id') or [None])[0]))
                suffix = url.path[len('/api/executions/'):]
                if '/' not in suffix:
                    return self._json(service.execution_detail(s, suffix))
                return self._json({'error': 'not found'}, 404)
            except ValueError as exc:
                return self._json({'error': str(exc)}, 400)
            except LookupError:
                return self._json({'error': 'no such execution'}, 404)
        if url.path == "/api/vnc":
            return self._json(vnc_status(self.server.novnc_url))
        if url.path == "/api/config":
            return self._json({"read_only": self.server.read_only, "novnc": self.server.novnc_url})
        routes = {"/api/overview": lambda: {**data.overview(s), "read_only": self.server.read_only}, "/api/queue": lambda: data.queue(s), "/api/queue/status": lambda: data.queue_status(s), "/api/applications": lambda: data.applications(s),
                  "/api/review": lambda: data.review(s), "/api/hitl": lambda: data.hitl_pending(s), "/api/runs": lambda: data.runs(s),
                  "/api/outcomes": lambda: data.outcomes(s), "/api/presence": lambda: data.presence(s),
                  "/api/saved-questions": lambda: data.saved_questions(s), "/api/pipeline": lambda: data.pipeline(s), "/api/analytics": lambda: data.analytics(s)}
        if url.path in routes:
            return self._json(routes[url.path]())
        if url.path.startswith("/api/run/"):
            rows = data.run_log(s, url.path[len("/api/run/"):])
            return self._json(rows, 200) if rows is not None else self._json({"error": "no such run"}, 404)
        self._json({"error": "not found"}, 404)

    # --- POST ------------------------------------------------------------------------------------------------------------------
    def do_POST(self) -> None:
        """Answer a question (never a secret), edit or start the queue, or start a run (never past the review screen); refused when read-only or when the request is not same-site JSON with the guard header."""
        if not self._host_ok():
            return self._send(403, b"forbidden host", "text/plain")
        if not self._cookie_ok():
            return self._json({"error": "not signed in"}, 401)
        if self.server.read_only:
            return self._json({"error": "this dashboard is read-only: answer questions and start runs from a terminal"}, 403)
        origin = self.headers.get("Origin")
        if self.headers.get("X-Dashboard") != "1" or not (self.headers.get("Content-Type") or "").startswith("application/json") or (
                origin and urlparse(origin).hostname not in self.server.allowed_hosts):
            return self._json({"error": "cross-site or malformed request refused"}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= MAX_BODY:
                return self._json({"error": "body too large or empty"}, 400)
            body = json.loads(self.rfile.read(n))
            if not isinstance(body, dict):
                raise ValueError("expected an object")
        except (ValueError, json.JSONDecodeError) as exc:
            return self._json({"error": str(exc)}, 400)
        s, path = self.server.settings, urlparse(self.path).path
        try:
            if path == '/api/executions' or path.startswith('/api/executions/'):
                from jobagent.execution import service, store
                try:
                    if path == '/api/executions':
                        execution, created = service.create(s, body)
                        return self._json({'execution': execution}, 202 if created else 200)
                    suffix = path[len('/api/executions/'):]
                    if suffix.endswith('/commands') and suffix.count('/') == 1:
                        return self._json(service.command(s, suffix[:-len('/commands')], body))
                    return self._json({'error': 'not found'}, 404)
                except service.KnownNotCreated as exc:
                    return self._json({'error': str(exc), 'code': 'execution_not_created',
                                       'request_id': exc.request_id}, 409)
                except store.Conflict as exc:
                    return self._json({'error': str(exc)}, 409)
                except ValueError as exc:
                    return self._json({'error': str(exc)}, 400)
                except LookupError:
                    return self._json({'error': 'no such execution'}, 404)
            if path == "/api/hitl/answer":
                return self._json(self._answer(s, body))
            if path == "/api/saved-questions/answer":
                from jobagent.tools import saved_questions as SQ
                job, qid, value = body.get("job"), body.get("qid"), body.get("value")
                if not isinstance(job, str) or not isinstance(qid, str) or not isinstance(value, str):
                    raise ValueError("give the application, the question id and a text answer")
                SQ.answer(SQ.job_dir_for(s.outputs_dir, job), qid, value)
                return self._json({"answered": qid, "job": job})
            if path == "/api/presence":
                if not isinstance(body.get("available"), bool):
                    raise ValueError("give available: true or false")
                from jobagent.tools import presence
                return self._json(presence.set_available(body["available"], by="dashboard", state_dir=s.state_dir))
            if path in ("/api/queue/companies/preview", "/api/queue/companies/remove", "/api/queue/companies/restore", "/api/queue/companies/pause"):
                from jobagent.tools import queue_ingest as I, company_queue as C
                conn = I.connect(s)
                try:
                    if path.endswith('preview'):
                        result = C.remove(conn, body.get('ids'), preview=True)
                    else:
                        conn.execute('BEGIN IMMEDIATE')
                        try:
                            if path.endswith('pause'):
                                result = C.set_paused(conn,body.get('ids'),body.get('paused'))
                            elif path.endswith('restore'):
                                result = C.restore(conn, body.get('ids'))
                                for cid in body['ids']:
                                    company = conn.execute("SELECT * FROM companies WHERE id=? AND status='pending'", (cid,)).fetchone()
                                    if company is not None:
                                        C._schedule(conn, company)
                            else:
                                result = C.remove(conn, body.get('ids'))
                            conn.commit()
                        except BaseException:
                            conn.rollback()
                            raise
                    return self._json(result)
                finally:
                    conn.close()
            if path == "/api/queue/add":
                from jobagent.tools import queue_ingest as I
                retry, restore = body.get("retry", False), body.get("restore_removed", False)
                if type(retry) is not bool or type(restore) is not bool:
                    raise ValueError("retry and restore_removed are true or false")
                conn = I.connect(s)
                try:
                    got = I.add(conn, body.get("inputs"), retry=retry, restore_removed=restore, files_root=s.data_dir)
                finally:
                    conn.close()
                return self._json({**got, "actor": I.actor_status(s.state_dir)})
            if path == "/api/queue/start":
                with self.server.lock:
                    return self._json(start_queue(s, str(body.get("through", "apply")), body.get("limit", 5), self.server.popen,
                        browser_mode=body.get('browser_mode', 'auto'), no_ats=body.get('no_ats', False), force=body.get('force', False), company_ids=body.get('company_ids')))
            if path in ("/api/queue/requeue", "/api/queue/requests/delete"):
                from jobagent.tools import queue_ingest as I
                conn = I.connect(s)
                try:
                    return self._json((I.requeue if path.endswith("requeue") else I.delete_requests)(conn, body.get("ids")))
                finally:
                    conn.close()
            if path == "/api/queue/delete":
                from jobagent import db
                from jobagent.tools import queue_admin as QA
                conn = db.connect(s.state_dir / "jobs.sqlite")
                try:
                    return self._json(QA.delete(conn, body.get("ids")))
                finally:
                    conn.close()
            if path == "/api/run":
                with self.server.lock:
                    return self._json(start_run(s, body.get("inputs"), str(body.get("through", "apply")), body.get("limit", 5), self.server.popen,
                        browser_mode=body.get('browser_mode', 'auto'), no_ats=body.get('no_ats', False), force=body.get('force', False)))
        except (ValueError, LookupError) as exc:
            return self._json({"error": str(exc)}, 400)
        self._json({"error": "not found"}, 404)

    @staticmethod
    def _answer(settings, body: dict) -> dict:
        from jobagent.tools.hitl import Hitl, submission_prompt
        rid, value = str(body.get("id", "")), body.get("value")
        if not rid or not isinstance(value, str) or len(value) > 5000:
            raise ValueError("give the question id and a text answer (at most 5000 characters)")
        h = Hitl(settings.state_dir / "hitl", lambda m: None)
        req = next((r for r in h.list_pending() if r.id == rid), None)
        if req is None:
            raise LookupError("that question is not waiting any more")
        if req.secret:
            raise ValueError("this question asks for a secret: answer it in a terminal (`jobagent hitl answer " + rid + "`), never in a web page")
        if req.terminal_only or submission_prompt(req.prompt):
            raise ValueError('submission approval must be answered in a terminal; this dashboard cannot approve or send an application')
        h.answer(rid, value)
        return {"answered": rid}


def make_server(settings, host: str = "127.0.0.1", port: int = 8765, token: str | None = None, popen=subprocess.Popen,
                extra_hosts: tuple[str, ...] = (), novnc_url: str = "", read_only: bool = False) -> Server:
    """Build the server without starting it.

    Args:
        settings: The agent's settings.
        host: Address to listen on (keep it local).
        port: Port; 0 picks a free one.
        token: Access token; the saved one when omitted.
        popen: How a run is started (replaceable in tests).
        extra_hosts: Extra Host names to accept, e.g. a tailnet name.
        novnc_url: Address of the agent's browser view; empty for none.
        read_only: Refuse every action.

    Returns:
        The `Server`.
    """
    allowed = {"127.0.0.1", "localhost", "::1", host.lower(), *(h.lower() for h in extra_hosts)}
    return Server((host, port), settings, token or load_token(settings), allowed, popen, novnc_url, read_only)


def access_url(srv: Server) -> str:
    """The address to open, with the access token: `http://127.0.0.1:<port>/?t=<token>`."""
    host = srv.server_address[0]
    return f"http://{'127.0.0.1' if host in ('0.0.0.0', '') else host}:{srv.server_address[1]}/?t={srv.token}"


def serve(settings, host: str = "127.0.0.1", port: int = 8765, extra_hosts: tuple[str, ...] = (), novnc_url: str = "", echo=print,
          read_only: bool = False) -> None:
    """Run the dashboard until interrupted, printing its address.

    Args:
        settings: The agent's settings.
        host: Address to listen on.
        port: Port to listen on.
        extra_hosts: Extra Host names to accept.
        novnc_url: Address of the agent's browser view.
        echo: Where the address is printed.
        read_only: Show everything, change nothing.

    Raises:
        SystemExit: When the port cannot be bound (another dashboard is probably running).
    """
    try:
        srv = make_server(settings, host, port, extra_hosts=extra_hosts, novnc_url=novnc_url, read_only=read_only)
    except OSError as exc:
        raise SystemExit(f"dashboard: cannot listen on {host}:{port} ({exc.strerror or exc}); is another dashboard already running? try --port") from exc
    echo(f"dashboard: {access_url(srv)}")
    echo("dashboard: " + ("READ-ONLY view" if read_only else "read-only except answering questions and starting runs up to the review screen")
         + "; open the address above in your browser; Ctrl+C to stop")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
