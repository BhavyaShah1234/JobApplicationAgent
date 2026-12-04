"""A validation reply's body is read only after its own request has finished. Pure: synthetic requests and responses, no page."""
from types import SimpleNamespace

import pytest

from jobagent.filling import oracle_record_writer as W
from test_oracle_record_controller import POSTING, STUDIES, URL, facts
from test_oracle_record_writer import record

MARKER = "IRC-Education Validation Successful (IRC--1)"
ENDPOINT = URL.split("/en/")[0] + "/hcmRestApi/resources/latest/recruitingCECandidateEducationItems"


def request(body="{}"):
    return SimpleNamespace(method="POST", resource_type="fetch", url=ENDPOINT, headers={"ora-irc-validation-mode": "Y"}, post_data=body)


def reply(req, reads, status=400):
    return SimpleNamespace(request=req, status=status, text=lambda: reads.append(1) or MARKER)


def writer(page=None):
    made = W._Write(page or SimpleNamespace(url=URL), POSTING, 1.0)
    made.phase = "save"
    return made


def test_headers_without_a_finished_body_stay_unknown_and_are_never_read():
    write, req, reads = writer(), request(), []
    write.seen(req)
    write.answered(reply(req, reads))
    assert write.verdict() == "unknown" and reads == []


def test_only_the_matched_requests_own_finish_releases_the_read():
    write, req, other, reads = writer(), request(), request('{"other":1}'), []
    write.seen(req)
    write.answered(reply(req, reads))
    write.finished(other)
    assert write.verdict() == "unknown" and reads == []
    write.finished(req)
    assert write.verdict() == "validation_passed" and reads == [1]


def test_a_failed_request_is_failed_without_a_read():
    write, req, reads = writer(), request(), []
    write.seen(req)
    write.answered(reply(req, reads))
    write.broke(req)
    assert write.verdict() == "failed" and reads == []


def test_a_finish_delivered_while_the_backend_is_checked_is_kept():
    write, req, reads = writer(), request(), []
    response = reply(req, reads)

    def valid():
        write.answered(response)
        write.finished(req)                       # both arrive while seen() is still inside the DOM check
        assert reads == []
        return True
    write.backend = SimpleNamespace(origin=URL.split("/en/")[0], valid=valid)
    write.seen(req)
    assert write.verdict() == "validation_passed" and reads == [1]


@pytest.mark.parametrize("finish_after", [None, 5])
def test_settling_waits_for_the_validation_body_within_the_existing_budget(finish_after):
    req, reads, waits = request(), [], []
    page = SimpleNamespace(url=URL)
    write = writer(page)

    def pause(ms):
        waits.append(ms)
        if len(waits) == finish_after:
            write.finished(req)
    page.wait_for_timeout = pause
    write.seen(req)
    write.answered(reply(req, reads))
    write.settle()
    assert reads == []
    if finish_after is None:
        assert len(waits) == 10 and write.verdict() == "unknown"        # the whole budget of a 1 s timeout
    else:
        assert write.completed == [True] and write.verdict() == "validation_passed"


@pytest.mark.parametrize('budget,arrives,expected', [(8, 90, 'unknown'), (30, 90, 'validation_passed'), (30, None, 'unknown')])
def test_slow_validation_waits_within_budget_without_repeating_the_action(budget, arrives, expected):
    req, reads, waits = request(), [], []
    page = SimpleNamespace(url=URL)
    write = W._Write(page, POSTING, budget)
    write.phase = 'save'
    response = reply(req, reads)
    def pause(ms):
        waits.append(ms)
        if len(waits) == arrives:
            write.answered(response)
            write.finished(req)
    page.wait_for_timeout = pause
    write.seen(req)
    write.settle()
    assert write.verdict() == expected
    assert len(write.requests) == 1
    assert len(waits) <= budget * 10
    assert reads == ([1] if expected == 'validation_passed' else [])


@pytest.mark.parametrize("finishes,server,operation", [(True, "validation_passed", "validation_only"), (False, "unknown", "not_established")])
def test_the_fallback_verdict_after_an_interruption_states_the_same_operation(monkeypatch, finishes, server, operation):
    reads, source = [], facts()

    def run(self, *args, **kwargs):
        req = request()
        self.audit.result["presses"]["save"] = 1
        self.phase = "save"
        self.seen(req)
        self.answered(reply(req, reads))
        if finishes:
            self.finished(req)
        raise RuntimeError("synthetic interruption after the press")
    monkeypatch.setattr(W._Write, "run", run)
    listeners = []
    page = SimpleNamespace(url=URL, on=lambda name, fn: listeners.append(name), remove_listener=lambda name, fn: listeners.remove(name))
    result = W.correct(page, source, posting=POSTING, tile_id="tile-e0", source_record=record(source, STUDIES[0]["school"]))
    assert (result["state"], result["server"], result["server_operation"]) == ("save_outcome_unknown", server, operation), result
    assert result["persistence"] == "not_established" and "ready" not in result and listeners == []
    assert reads == ([1] if finishes else [])
