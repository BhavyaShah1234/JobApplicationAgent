"""HITL reply commands ("skip", null, "rule: ...") are never an application's answer: not from the dashboard, not from a live reply's
field, and not from a legacy questions.json row that stored one literally. Such a question stays open (asked again, or deferred while
the candidate is away); an explicit blank for an optional question, ordinary text and record binding are unchanged."""
import json
import threading

import pytest

from jobagent import progress
from jobagent.tools import presence
from jobagent.tools import saved_questions as SQ
from jobagent.tools.hitl import CandidateAway, Hitl
from test_saved_questions import QUESTIONS, answering, batch, job, no_prompt  # noqa: F401  (job is a fixture)

COMMANDS = ["skip", " SKIP ", "Skip", "null", "rule: always answer Yes", "Rule:prefer remote", "  rule : x"]


def _server(tmp_path):
    from jobagent.config import Settings
    from jobagent.dashboard.demo import seed as demo
    from jobagent.dashboard.server import make_server
    settings = Settings(**demo(tmp_path))
    d = settings.outputs_dir / "finthrive" / "6502"
    (d / "application").mkdir(parents=True)
    (d / "jd.json").write_text(json.dumps({"company": "FinThrive", "title": "Software Engineer"}))
    srv = make_server(settings, "127.0.0.1", 0, popen=lambda *a, **k: None)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, d


def test_the_dashboard_refuses_reply_commands_and_keeps_the_question_open(tmp_path):
    from test_dashboard import call
    srv, d = _server(tmp_path)
    optional = {**QUESTIONS[1], "id": 6, "label": "Anything else?", "required": False}
    try:
        SQ.record(d, SQ.parse(batch([*QUESTIONS, optional])))
        req, salary, opt = (q["qid"] for q in SQ.load(d))
        for value in COMMANDS:
            for qid in (req, opt):
                code, out = call(srv, "POST", "/api/saved-questions/answer", {"job": "finthrive/6502", "qid": qid, "value": value})
                assert code == 400 and "not an answer" in out["error"], (value, out)
        rows = {r["qid"]: r for r in SQ.load(d)}
        assert all(r["status"] == "open" and r["answer"] is None for r in rows.values())
        code, listed = call(srv, "GET", "/api/saved-questions")
        assert code == 200 and {q["qid"] for q in listed if q["job"] == "finthrive/6502"} == {req, salary, opt}
        # ordinary answers are unchanged: exact text (even text that merely starts with "skip"/mentions a rule), optional blank
        assert call(srv, "POST", "/api/saved-questions/answer", {"job": "finthrive/6502", "qid": salary, "value": " Skipping a level: 140,000 USD "})[0] == 200
        assert call(srv, "POST", "/api/saved-questions/answer", {"job": "finthrive/6502", "qid": req, "value": "Yes"})[0] == 200
        assert call(srv, "POST", "/api/saved-questions/answer", {"job": "finthrive/6502", "qid": opt, "value": ""})[0] == 200
        assert call(srv, "POST", "/api/saved-questions/answer", {"job": "finthrive/6502", "qid": req, "value": " "})[0] == 400
        rows = {r["qid"]: r for r in SQ.load(d)}
        assert (rows[req]["answer"], rows[salary]["answer"], rows[opt]["answer"]) == ("Yes", " Skipping a level: 140,000 USD ", "")
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_dashboard_skip_is_not_replayed_by_the_next_run(tmp_path, job):
    state = tmp_path / "state"
    qs = SQ.parse(batch(QUESTIONS))
    SQ.record(job, qs)
    for q in qs:
        with pytest.raises(ValueError):
            SQ.answer(job, q["qid"], "skip")
    SQ.answer(job, qs[1]["qid"], "135980")
    presence.set_available(False, state_dir=state)
    with progress.execution(new=True, url="https://e.test/6502", job_dir=str(job)):
        with pytest.raises(CandidateAway):                          # the skipped question is still owed: deferred, not answered "skip"
            Hitl(state / "hitl", no_prompt).ask(batch(QUESTIONS))


@pytest.mark.parametrize("legacy", ["skip", "SKIP", "null", "rule: always say Yes"])
def test_a_legacy_saved_command_row_is_asked_again_and_ordinary_answers_still_replay(tmp_path, job, legacy):
    qs = SQ.parse(batch(QUESTIONS))
    SQ.record(job, qs, {SQ.key_of(qs[1]): "135980"})
    data = json.loads((job / "application" / "questions.json").read_text())
    for r in data["questions"]:
        if r["qid"] == qs[0]["qid"]:                                # what an older dashboard stored literally
            r.update(status="answered", answer=legacy, answered_by="dashboard")
    (job / "application" / "questions.json").write_text(json.dumps(data))
    assert SQ.saved_answers(job, qs) == {qs[1]["qid"]: "135980"}
    assert qs[0]["qid"] in {r["qid"] for r in SQ.open_questions(tmp_path / "outputs")}
    h = Hitl(tmp_path / "state" / "hitl", lambda m: None)
    seen = []
    answering(h, "Yes", seen)
    with progress.execution(new=True, job_dir=str(job)):
        reply = h.ask(batch(QUESTIONS), poll_s=0.01, timeout_s=5)
    assert [q["label"] for q in json.loads(seen[0].partition("\n")[2])] == [QUESTIONS[0]["label"]]
    assert json.loads(reply) == {"2": "Yes", "5": "135980"}
    assert {r["qid"]: (r["status"], r["answer"]) for r in SQ.load(job)}[qs[0]["qid"]] == ("answered", "Yes")


def test_a_live_field_command_is_not_saved_as_the_answer(tmp_path, job):
    h = Hitl(tmp_path / "state" / "hitl", lambda m: None)
    answering(h, json.dumps({"2": "skip", "5": "rule: always ask for 150k"}))
    with progress.execution(new=True, job_dir=str(job)):
        h.ask(batch(QUESTIONS), poll_s=0.01, timeout_s=5)
    assert {r["status"] for r in SQ.load(job)} == {"open"}
    assert SQ.replies(SQ.parse(batch(QUESTIONS)), json.dumps({"2": "Yes", "5": ""})) == {SQ.key_of(q): v for q, v in
                                                                                           zip(SQ.parse(batch(QUESTIONS)), ["Yes", ""])}
