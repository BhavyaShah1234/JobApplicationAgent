"""One known third-party analytics call may be seen during Edit and Cancel without stopping a record audit; nothing else may.
Every request is intercepted; the cross-origin calls are simple text/plain POSTs answered with CORS headers."""
import json
from types import SimpleNamespace

import pytest

from jobagent.filling import oracle_record_controller as C
from test_oracle_record_controller import POSTING, URL, browser, facts, portal  # noqa: F401  (browser is a fixture)

TRACK = "https://www.linkedin.com/li/track"
CORS = {"access-control-allow-origin": "*", "access-control-allow-headers": "*", "access-control-allow-methods": "*"}


def sender(*calls):
    """Page script: each call {on: 'edit'|'cancel', url, headers?} is fetched when that button is clicked, in the order given."""
    return """<script>document.addEventListener('click',e=>{const b=e.target.closest('button'); if(!b)return;
      const p=b.matches('.apply-flow-profile-item-tile__edit-item-icon')?'edit':b.matches('.cancel-btn')?'cancel':'';
      for(const t of %s) if(t.on===p) fetch(t.url,{method:'POST',headers:t.headers||{'content-type':'text/plain'},body:'SECRET-VALUE'}).catch(()=>{});
    },true)</script>""" % json.dumps(list(calls))


@pytest.fixture
def audit(browser):  # noqa: F811
    context = browser.new_context()
    page = context.new_page()
    posted = []

    def go(html, status=200):
        def serve(route):
            method = route.request.method
            if method == "OPTIONS":
                return route.fulfill(status=204, headers=CORS)
            if method != "GET":
                posted.append(route.request.url)
                return route.fulfill(status=status, headers=CORS, content_type="text/plain", body="SECRET-RESPONSE")
            route.fulfill(content_type="text/html", body=html)
        context.route("**/*", serve)
        page.goto(URL)
        result = C.audit(page, facts(), posting=POSTING, timeout_s=3.0)
        counts = page.evaluate("window.counts")
        assert [counts[k] for k in ("save", "del", "add", "next", "sent")] == [0, 0, 0, 0, 0], counts
        assert counts["edit"] == result["presses"]["edit"] and counts["cancel"] == result["presses"]["cancel"]
        assert "SECRET" not in json.dumps(result)
        return result, posted
    yield go
    context.close()


@pytest.mark.parametrize("status", [200, 500])
def test_known_tracking_stays_listed_and_all_four_records_are_still_read(audit, status):
    calls = sender({"on": "edit", "url": TRACK + "?q=SECRET-QUERY"}, {"on": "cancel", "url": TRACK})
    result, posted = audit(portal(extra=calls), status=status)
    assert result["presses"] == {"edit": 4, "cancel": 4} and not result["stopped"] and len(result["records"]) == 4
    assert result["trusted"], (result["blockers"], result["unknown"])
    assert len(result["requests"]) == len(posted) == 8
    assert all(r["classification"] == "external_telemetry" and r["origin"] == "https://www.linkedin.com" and r["path"] == "/li/track"
               for r in result["requests"])
    assert sorted(x["request_index"] for x in result["responses"]) == list(range(8)) and {x["status"] for x in result["responses"]} == {status}


def test_a_profile_post_after_tracking_stops_before_cancel(audit):
    own = "https://careers.fixture.test/hcmRestApi/resources/latest/recruitingCECandidateEducationItems"
    result, _ = audit(portal(extra=sender({"on": "edit", "url": TRACK}, {"on": "edit", "url": own})))
    assert result["presses"] == {"edit": 1, "cancel": 0} and result["editor_left_open"] and not result["trusted"]
    assert [r.get("classification") for r in result["requests"]] == ["external_telemetry", None]
    assert any("not classified" in b for b in result["blockers"])


@pytest.mark.parametrize("call", [
    {"on": "edit", "url": "https://www.linkedin.com.fixture.test/li/track"},
    {"on": "edit", "url": TRACK + "/extra"},
    {"on": "edit", "url": TRACK, "headers": {"content-type": "text/plain", "x-http-method-override": "DELETE"}},
    {"on": "edit", "url": TRACK, "headers": {"content-type": "text/plain", "upsert-mode": "false"}},
])
def test_a_lookalike_or_overridden_call_stops_the_audit(audit, call):
    result, _ = audit(portal(extra=sender(call)))
    assert result["presses"] == {"edit": 1, "cancel": 0} and not result["trusted"] and result["requests"], result["stopped"]
    assert all("classification" not in r for r in result["requests"])


def request(url=TRACK, method="POST", resource="fetch"):
    return SimpleNamespace(url=url, method=method, resource_type=resource)


@pytest.mark.parametrize("url", [TRACK, "https://www.linkedin.com:443/li/track", TRACK + "?any=thing"])
def test_only_the_exact_endpoint_is_telemetry(url):
    assert C._external_telemetry(request(url), {}, POSTING)


@pytest.mark.parametrize("kw,hints,posting", [
    ({"url": "http://www.linkedin.com/li/track"}, {}, POSTING),
    ({"url": "https://www.linkedin.com:8443/li/track"}, {}, POSTING),
    ({"url": "https://user@www.linkedin.com/li/track"}, {}, POSTING),
    ({"url": "https://linkedin.com/li/track"}, {}, POSTING),
    ({"url": "https://api.www.linkedin.com/li/track"}, {}, POSTING),
    ({"url": "https://www.linkedin.com./li/track"}, {}, POSTING),
    ({"url": "https://www.linkedin.com.evil.test/li/track"}, {}, POSTING),
    ({"url": "https://evil.test/https://www.linkedin.com/li/track"}, {}, POSTING),
    ({"url": TRACK + "/"}, {}, POSTING),
    ({"url": TRACK + ";x"}, {}, POSTING),
    ({"url": "https://www.linkedin.com/li/Track"}, {}, POSTING),
    ({"url": "https://www.linkedin.com/li/profile"}, {}, POSTING),
    ({"method": "PUT"}, {}, POSTING),
    ({"method": "DELETE"}, {}, POSTING),
    ({"resource": "xhr"}, {}, POSTING),
    ({"resource": "ping"}, {}, POSTING),
    ({"resource": "document"}, {}, POSTING),
    ({}, {"upsert_mode": "false"}, POSTING),
    ({}, {"method_override": "get"}, POSTING),
    ({}, {"operation_hints_unavailable": True}, POSTING),
    ({}, {}, "https://www.linkedin.com/jobs/view/123456"),
    ({}, {}, "https://linkedin.com/jobs/view/123456"),
    ({}, {}, "https://careers.linkedin.com./job/123456"),
    ({}, {}, ""),
])
def test_everything_else_stays_unknown(kw, hints, posting):
    assert not C._external_telemetry(request(**kw), hints, posting)
