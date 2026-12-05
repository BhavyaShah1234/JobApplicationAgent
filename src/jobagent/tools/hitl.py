"""Human-in-the-loop requests through a file queue in state/hitl/.

The agent writes a request and waits; the user answers from any terminal with
`jobagent hitl answer` (or `jobagent hitl done` after finishing something in noVNC).
Secret answers go straight into the vault; only a marker is written to the answer file.
"""

import json
import os
import re
import time
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

SECRET_MARKER = "<stored in vault>"


def process_namespace():
    try:
        return os.readlink('/proc/self/ns/pid')
    except OSError:
        return ''


def submission_prompt(prompt):
    """Recognize approval requests written before terminal_only was recorded."""
    return bool(re.search(r"answer\s+['\"]approve['\"]\s+to\s+submit", prompt, re.I))


class HitlTimeout(TimeoutError):
    pass


class CandidateAway(HitlTimeout):
    """The candidate switched the dashboard toggle to "away": the question was not asked (or stopped waiting) and the job was
    recorded as deferred (tools/presence.py); the queue runner puts it back at the end of the queue."""


@dataclass
class Request:
    id: str
    prompt: str
    secret: bool = False
    default: str | None = None
    # For secrets: where `jobagent hitl answer` stores the value, e.g. ["gmail", "app_password"].
    vault_target: list[str] | None = None
    created: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    # Process waiting for the answer; requests of dead processes (killed runs) are pruned.
    pid: int = field(default_factory=os.getpid)
    pid_namespace: str = ''
    terminal_only: bool = False
    context: dict = field(default_factory=dict)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class Hitl:
    def __init__(self, root: Path, notify: Callable[[str], None] = print):
        self.pending, self.answers = root / "pending", root / "answers"
        self.pending.mkdir(parents=True, exist_ok=True)
        self.answers.mkdir(parents=True, exist_ok=True)
        self.notify = notify

    # --- agent side -------------------------------------------------------------
    @contextmanager
    def chrome_approval(self, view_url: str = ''):
        """Publish a browser-action notice while Chrome itself waits for approval.

        A typed answer cannot approve the connection. The caller observes the
        real browser connection, and removes this notice on success or failure.
        """
        from jobagent.progress import metadata
        from jobagent.tools import presence
        state_dir = self.pending.parent.parent
        if not presence.available(state_dir):
            context = metadata()
            presence.record_deferral(context, 'Chrome connection approval', state_dir)
            raise CandidateAway('the candidate is away: Chrome connection approval is deferred')
        prompt = 'Click Allow on Chrome’s connection request in the dedicated application window. No typed answer is needed.'
        from jobagent.execution.context import request_metadata
        context = {**metadata(), **request_metadata(), 'human_action': 'chrome_connection_approval'}
        if view_url == 'http://127.0.0.1:6083/vnc.html':
            context['browser_url'] = view_url
        req = Request(id=uuid.uuid4().hex[:8], prompt=prompt, context=context, pid_namespace=process_namespace())
        _write_atomic(self.pending / f'{req.id}.json', json.dumps(asdict(req)))
        try:
            yield req
        finally:
            (self.pending / f'{req.id}.json').unlink(missing_ok=True)
            (self.answers / f'{req.id}.json').unlink(missing_ok=True)

    def ask(
        self,
        prompt: str,
        *,
        secret: bool = False,
        default: str | None = None,
        vault_target: list[str] | None = None,
        done_when: Callable[[], bool] | None = None,
        timeout_s: float | None = None,
        poll_s: float = 2.0,
        terminal_only: bool = False,
    ) -> str:
        """Block until the user answers (or `done_when()` turns true). Returns the answer ("" if auto-resolved)."""
        from jobagent.progress import metadata
        from jobagent.tools import presence
        from jobagent.execution.context import request_metadata
        context = {**metadata(), **request_metadata()}
        state_dir = self.pending.parent.parent
        form = _FormRequest.of(prompt, context, secret or terminal_only)
        if form is not None:
            if form.complete:                       # this application already answered every question: no prompt at all
                return form.reply(None)
            prompt = form.prompt                    # only the questions not answered yet
        if not presence.available(state_dir):
            presence.record_deferral(context, prompt, state_dir)
            raise CandidateAway(f"the candidate is away: not asked, the job is deferred: {prompt[:200]}")
        req = Request(id=uuid.uuid4().hex[:8], prompt=prompt, secret=secret, default=default, vault_target=vault_target,
                      terminal_only=terminal_only or submission_prompt(prompt), context=context,
                      pid_namespace=process_namespace())
        _write_atomic(self.pending / f"{req.id}.json", json.dumps(asdict(req)))
        from jobagent.log import host_command, progress, _current
        logger = self.notify if callable(getattr(self.notify, 'progress', None)) else _current.get()
        stage = context.get('stage')
        if stage:
            progress(logger, stage, 'waiting', 'Waiting for your answer', question_id=req.id)
        # the form you can paste on the host; a secret is typed at a hidden prompt, so that command needs stdin and a terminal
        hint = host_command(["jobagent", "hitl", "answer", req.id] + ([] if secret else ["<answer>"]), interactive=secret)
        try:
            self.notify(f"[HITL {req.id}] {prompt}" + (f" (default: {default})" if default else "") + f"\n  → answer with: {hint}")
        except Exception as exc:                          # the question stays answerable even when showing it failed
            import sys
            print(f"hitl: could not show question {req.id} ({type(exc).__name__}: {exc}); answer with: {hint}", file=sys.stderr)
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        try:
            while True:
                if context.get('managed') is True:
                    from jobagent.execution.context import current
                    current().assert_live()
                answer_file = self.answers / f"{req.id}.json"
                if answer_file.exists():
                    value = json.loads(answer_file.read_text())["value"]
                    answer_file.unlink()
                    if form is not None:
                        return form.reply(value)
                    return default if value == "" and default is not None else value
                if done_when is not None and done_when():
                    return ""
                if not presence.available(state_dir):      # switched to away while this question was waiting
                    presence.record_deferral(context, prompt, state_dir)
                    raise CandidateAway(f"the candidate went away while HITL {req.id} was waiting: {prompt[:200]}")
                if deadline is not None and time.monotonic() > deadline:
                    raise HitlTimeout(f"no answer to HITL {req.id} within {timeout_s}s: {prompt}")
                time.sleep(poll_s)
        finally:
            (self.pending / f"{req.id}.json").unlink(missing_ok=True)
            if stage:
                progress(logger, stage, 'running', 'Resuming after question', question_id=req.id)

    # --- user side --------------------------------------------------------------
    def list_pending(self) -> list[Request]:
        reqs = []
        for p in self.pending.glob("*.json"):
            try:
                req = Request(**json.loads(p.read_text()))
            except (json.JSONDecodeError, TypeError, FileNotFoundError):
                continue  # being written or removed right now; seen on the next poll
            from jobagent.execution.context import pending_owner_active
            if not pending_owner_active(self.pending.parent.parent, req.context):
                p.unlink(missing_ok=True)
                (self.answers / f'{req.id}.json').unlink(missing_ok=True)
                continue
            if req.pid_namespace and req.pid_namespace != process_namespace():
                reqs.append(req)  # the filesystem queue can be answered across PID namespaces
                continue
            if _alive(req.pid):
                reqs.append(req)
            else:  # the asking run was killed before it could clean up
                p.unlink(missing_ok=True)
        return sorted(reqs, key=lambda r: r.created)

    def answer(self, req_id: str | None, value: str) -> Request:
        reqs = self.list_pending()
        if not reqs:
            raise LookupError("no pending HITL requests")
        req = next((r for r in reqs if r.id == req_id), None) if req_id else reqs[0]
        if req is None:
            raise LookupError(f"no pending HITL request {req_id!r}")
        if isinstance(req.context, dict) and req.context.get('human_action') == 'chrome_connection_approval':
            raise ValueError('Approve this connection in Chrome; a typed answer cannot grant browser access')
        if req.secret and req.vault_target:
            from jobagent.tools.vault import open_vault

            name, fld = req.vault_target
            open_vault().set(name, **{fld: value})
            value = SECRET_MARKER
        _write_atomic(self.answers / f"{req.id}.json", json.dumps({"value": value}))
        return req


class _FormRequest:
    """A job-application question request (tools/saved_questions.py): the questions are saved for the application, the ones it
    already answered are answered from there, and only the rest are asked. Bot checks, CAPTCHAs, passwords and approvals are
    never one. Saving problems never stop the question: they make it an ordinary request."""

    def __init__(self, job_dir: Path, questions: list[dict], prompt: str):
        from jobagent.tools import saved_questions as SQ
        self.SQ, self.job_dir, self.questions = SQ, job_dir, questions
        self.known = SQ.saved_answers(job_dir, questions)
        self.remaining = [q for q in questions if SQ.key_of(q) not in self.known]
        self.complete = not self.remaining
        if self.remaining:
            SQ.record(job_dir, self.remaining)               # open until answered (also when the candidate is away)
        self.prompt = SQ.smaller_prompt(prompt, self.remaining) if self.known and self.remaining else prompt

    @classmethod
    def of(cls, prompt: str, context: dict, private: bool):
        """Recognize a nonsecret form request with an application folder, or leave it as ordinary HITL."""
        job_dir = context.get("job_dir")
        if private or not job_dir:
            return None
        try:
            from jobagent.tools import saved_questions as SQ
            questions = SQ.parse(prompt)
            return cls(Path(job_dir), questions, prompt) if questions else None
        except Exception:
            return None

    def reply(self, value):
        """The reply for the WHOLE request: the saved answers plus what the candidate typed for the rest (kept as typed, rules
        and skips included), in the shape the filler reads."""
        if value is None:
            return self.SQ.reply_for(self.questions, self.known)
        try:
            self.SQ.record(self.job_dir, self.remaining, self.SQ.values(self.remaining, value), asked=False)
        except Exception:
            pass
        if not self.known:
            return value
        typed = value if isinstance(value, str) else json.dumps(value)
        if typed.strip().lower() == "skip":
            return self.SQ.reply_for(self.questions, self.known)
        try:
            parsed = json.loads(typed)
        except ValueError:
            parsed = None
        if not isinstance(parsed, dict):               # plain text for the one remaining question: kept exactly as typed
            parsed = {str(self.remaining[0]["id"]): typed} if len(self.remaining) == 1 else {}
        merged = {str(q["id"]): self.known[self.SQ.key_of(q)] for q in self.questions if self.SQ.key_of(q) in self.known}
        merged.update({str(k): v for k, v in parsed.items()})
        return json.dumps(merged, ensure_ascii=False)


def _write_atomic(path: Path, text: str) -> None:
    """Write via a temp file + rename so a concurrent reader never sees a half-written request/answer."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def open_hitl(notify: Callable[[str], None] = print) -> Hitl:
    from jobagent.config import get_settings

    from jobagent.execution.context import current
    scope = current()
    root = scope.state_root if scope is not None else get_settings().state_dir
    return Hitl(root / "hitl", notify)
