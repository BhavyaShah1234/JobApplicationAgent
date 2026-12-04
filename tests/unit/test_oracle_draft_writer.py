"""The writer lets its own accepted application draft saves pass, waits for pending ones and stops on anything else."""
import base64
import json
from types import SimpleNamespace

import pytest

from jobagent.filling import oracle_record_writer as W
from test_oracle_draft_requests import body, content
from test_oracle_record_controller import POSTING, STUDIES, URL, browser, facts  # noqa: F401
from test_oracle_record_writer import GOOD, portal, record

MARKER = "IRC-Education Validation Successful (IRC--1)"
PATH = "/hcmRestApi/resources/latest/recruitingCEJobApplicationDrafts/300000012345678"
BODY = json.dumps(body(RequisitionNumber="123456", Content=content([])))


def with_draft(trigger, data=BODY):
    script = ("<script>(()=>{let sent=0; const go=()=>fetch(%s,{method:'PATCH',headers:{'content-type':'application/json'},body:%s})"
              ".catch(()=>{}); document.addEventListener(%s,e=>{ if(%s && !sent++) go(); },true)})()</script>")
    event, test = {"typing": ("input", "e.target.name==='major'"),
                   "edit": ("click", "e.target.closest('.apply-flow-profile-item-tile__edit-item-icon')")}[trigger]
    html = portal(mode="plain-create")
    target = "if(mode==='plain-create')send(ITEMS,'POST',J)"
    assert target in html
    html = html.replace(target, "if(mode==='plain-create')send(ITEMS,'POST',{...J,'Ora-Irc-Validation-Mode':'Y'})")
    return html + script % (json.dumps(PATH), json.dumps(data), json.dumps(event), test)


@pytest.fixture
def run(browser):  # noqa: F811
    context = browser.new_context()
    page = context.new_page()

    def go(html, draft=200):
        def serve(route):
            if route.request.method == "PATCH":
                if draft is None:
                    return None                                  # never answered
                if draft == "abort":
                    return route.abort()
                return route.fulfill(status=draft, content_type="application/json", body="{}")
            if route.request.method != "GET":
                return route.fulfill(status=400, content_type="text/plain", body=MARKER)
            route.fulfill(content_type="text/html", body=html)
        context.unroute("**/*")
        context.route("**/*", serve)
        page.goto(URL)
        source = facts()
        result = W.correct(page, source, posting=POSTING, tile_id="tile-e0", source_record=record(source, STUDIES[0]["school"]),
                           timeout_s=3.0)
        assert [page.evaluate("counts." + k) for k in ("sent", "add", "del", "next", "cancel")] == [0, 0, 0, 0, 0]
        assert result["persistence"] == "not_established" and "x" * 40 not in json.dumps(result)
        return result, page
    yield go
    context.close()


@pytest.mark.parametrize("trigger", ["typing", "edit"])
def test_an_accepted_draft_save_does_not_stop_one_validated_save(run, trigger):
    result, page = run(with_draft(trigger))
    assert result["state"] == "saved_reopen_matched_editor_open", result
    assert result["server"] == "validation_passed" and result["presses"]["save"] == 1
    drafts = [r for r in result["requests"] if r.get("classification") == "application_draft"]
    assert len(drafts) == 1 and drafts[0]["status"] == 200 and set(drafts[0]["draft"]) == {"identity_sha256", "education_count"}
    assert page.evaluate("model['tile-e0']") == GOOD[0]


@pytest.mark.parametrize("draft", [500, "abort", None])
def test_a_failed_or_unfinished_draft_stops_before_save(run, draft):
    result, _ = run(with_draft("typing"), draft=draft)
    assert result["state"] == "draft_failed" and result["presses"]["save"] == 0, result


def test_an_unrecognised_draft_still_blocks(run):
    result, _ = run(with_draft("typing", data='{"Content":"SECRET"}'))
    assert result["state"] == "request_blocked" and result["presses"]["save"] == 0, result
    assert "SECRET" not in json.dumps(result)


def request(data=BODY, url=URL.split("/en/")[0] + PATH):
    return SimpleNamespace(method="PATCH", resource_type="fetch", url=url, headers={"content-type": "application/json"}, post_data=data)


def writer(page=None):
    made = W._Write(page or SimpleNamespace(url=URL, wait_for_timeout=lambda ms: None), POSTING, 1.0)
    made._site = (None,)
    return made


def test_a_draft_counts_only_once_finished_with_2xx_and_never_as_the_save_answer():
    write, req = writer(), request()
    write.phase = "save"
    write.seen(req)
    assert write.foreign() and write.verdict() == "unknown"
    write.answered(SimpleNamespace(request=req, status=200))
    assert write.foreign()                                          # headers alone are not completion
    write.finished(req)
    assert write.foreign() == [] and write.verdict() == "none_observed"


def test_identity_must_not_change_within_one_transaction():
    write = writer()
    write.seen(request())
    write.seen(request(url=URL.split("/en/")[0] + PATH[:-1] + "9"))
    write.seen(request(data=json.dumps(body(RequisitionNumber="123456", SiteNumber="CX_2", Content=content([])))))
    assert [r.get("classification") for r in write.requests] == ["application_draft", None, None]


def test_a_declared_site_number_must_match_and_events_during_the_dom_check_are_kept():
    write, req = writer(), request()
    write._site = ("CX_9",)
    write.seen(req)
    assert write.requests[0].get("classification") is None
    write, req = writer(), request()

    def valid():
        write.answered(SimpleNamespace(request=req, status=200))
        write.finished(req)
        return True
    write.backend = SimpleNamespace(origin=URL.split("/en/")[0], valid=valid)
    write.seen(req)
    assert write.foreign() == []


def test_a_lost_hold_found_after_waiting_for_a_draft_stops():
    req = request()
    page = SimpleNamespace(url=URL)
    write = writer(page)
    waited = []

    def pause(ms):
        waited.append(ms)
        write.answered(SimpleNamespace(request=req, status=200))
        write.finished(req)
    page.wait_for_timeout = pause
    write.audit.frame = SimpleNamespace(evaluate=lambda *a: False)
    write.seen(req)
    with pytest.raises(W._Halt) as halt:
        write.intact("guard")
    assert halt.value.state == "guard_failed" and waited


def test_an_unfinished_draft_halts_within_the_budget():
    waits = []
    write = writer(SimpleNamespace(url=URL, wait_for_timeout=waits.append))
    write.seen(request())
    with pytest.raises(W._Halt) as halt:
        write.intact("guard")
    assert halt.value.state == "draft_failed" and len(waits) == 10
