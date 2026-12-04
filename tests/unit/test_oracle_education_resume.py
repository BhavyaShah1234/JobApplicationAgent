"""Completing the one card an interrupted Add left (school only), on a stateful toy portal. Every record is synthetic; every press and
request is counted; nothing is added, deleted, cancelled or submitted."""
import json

import pytest

from jobagent.filling import oracle_education_resume as R
from jobagent.tools import challenge
from test_oracle_draft_writer import BODY, PATH
from test_oracle_education_create import MARKER, OTHER_BRAND
from test_oracle_record_controller import POSTING, STUDIES, URL, browser, facts  # noqa: F401  (browser is a fixture)
from test_oracle_record_writer import GOOD, portal, record

PARTIAL = dict(degree="", field="", school=STUDIES[0]["school"], gpa="", graduated=False, latest="")


def toy(models=(PARTIAL,), draft=False):
    html = portal(models=list(models), mode="plain-create")
    target = "if(mode==='plain-create')send(ITEMS,'POST',J)"
    assert target in html
    html = html.replace(target, "if(mode==='plain-create')send(ITEMS,'POST',{...J,'Ora-Irc-Validation-Mode':'Y'})")
    if draft:
        html += ("<script>(()=>{let n=0;document.addEventListener('input',e=>{if(e.target.name==='major'&&!n++)fetch(%s,"
                 "{method:'PATCH',headers:{'content-type':'application/json'},body:%s}).catch(()=>{})},true)})()</script>"
                 % (json.dumps(PATH), json.dumps(BODY)))
    return html


def intent_file(tmp_path, source, posting=POSTING, **changes):
    value = {"source_record": record(source, STUDIES[0]["school"]), "posting": challenge.safe_url(posting), "state": "request_blocked",
             "tile_id": "tile-regenerated-since", "add_pressed": 1, "save_pressed": 0, "created": "2026-01-01T00:00:00+00:00", **changes}
    path = tmp_path / "education-add-intent.json"
    path.write_text(json.dumps(value))
    return path


@pytest.fixture
def world(browser, tmp_path):  # noqa: F811
    context = browser.new_context()
    page = context.new_page()
    source = facts()

    def open_(html, url=URL, draft=200):
        def serve(route):
            if route.request.method == "PATCH":
                return route.fulfill(status=draft, content_type="application/json", body="{}")
            if route.request.method != "GET":
                return route.fulfill(status=400, content_type="text/plain", body=MARKER)
            route.fulfill(content_type="text/html", body=html)
        context.unroute("**/*")
        context.route("**/*", serve)
        page.goto(url)
        return page

    def session(path, posting=POSTING, school=STUDIES[0]["school"]):
        return R.inspect_resume(page, source, posting=posting, source_record=record(source, school), intent_path=path, timeout_s=3.0)
    yield open_, session, source, tmp_path
    context.close()


def clean(page, result, saves=0):
    assert [page.evaluate("counts." + k) for k in ("add", "del", "next", "cancel", "sent")] == [0, 0, 0, 0, 0]
    assert page.evaluate("counts.save") == saves == result["presses"]["save"] and result["presses"]["add"] == 0
    assert result["persistence"] == "not_established" and "ready" not in result and "trusted" not in result
    assert page.evaluate("!window.__jobagentWriteGuard && !window.__jobagentRecordGuard")


@pytest.mark.parametrize("url,posting", [(URL, POSTING), (OTHER_BRAND[1], OTHER_BRAND[0])])
def test_a_confirmed_partial_card_is_completed_once_and_read_back(world, url, posting):
    open_, session, source, tmp = world
    page = open_(toy(), url=url)
    path = intent_file(tmp, source, posting=posting)
    original = json.loads(path.read_text())
    with session(path, posting=posting) as held:
        assert held.question and held.question["options"] == ["Yes", "No"] and STUDIES[0]["school"] in held.question["prompt"]
        assert page.evaluate("model['tile-e0']") == PARTIAL                                  # nothing typed before the answer
        held.resume(held.question["id"], "Yes")
    result = held.result
    assert result["state"] == "saved_reopen_matched_editor_open", result
    assert result["reason"] == ""
    assert result["presses"] == {"add": 0, "edit": 2, "save": 1, "cancel": 0} and result["server"] == "validation_passed"
    assert page.evaluate("model['tile-e0']") == GOOD[0]
    clean(page, result, saves=1)
    noted = json.loads(path.read_text())
    assert {k: noted[k] for k in original} == original and noted["resume"]["save_pressed"] == 1
    with session(path, posting=posting) as again:
        assert again.question is None and again.result["state"] == "refused" and again.result["presses"]["edit"] == 0


@pytest.mark.parametrize("answer,wrong_id,state", [("No", False, "declined"), ("yes", False, "declined"), ("", False, "declined"),
                                                   ("Yes", True, "refused")])
def test_only_yes_to_this_very_question_types_anything(world, answer, wrong_id, state):
    open_, session, source, tmp = world
    page = open_(toy())
    path = intent_file(tmp, source)
    with session(path) as held:
        held.resume("another" if wrong_id else held.question["id"], answer)
        with pytest.raises(ValueError):
            held.resume("another", "Yes")
    assert held.result["state"] == state and page.evaluate("model['tile-e0']") == PARTIAL
    clean(page, held.result)
    assert json.loads(path.read_text())["resume"]["save_pressed"] == 0


def test_leaving_without_an_answer_even_by_an_error_releases_everything(world):
    open_, session, source, tmp = world
    page = open_(toy())
    path = intent_file(tmp, source)
    with pytest.raises(TimeoutError):
        with session(path) as held:
            raise TimeoutError("the question was not answered in time")
    assert held.result["state"] == "unanswered"
    clean(page, held.result)
    with session(path) as again:                                                           # nothing was saved: it may be asked again
        assert again.result["state"] in ("awaiting_confirmation", "refused", "stopped")


@pytest.mark.parametrize("change", [
    {"save_pressed": 1}, {"add_pressed": 0}, {"add_pressed": 2}, {"add_pressed": True}, {"state": "saved_reopen_matched_editor_open"},
    {"state": "add_pending"}, {"state": "add_refused"}, {"source_record": "another"}, {"posting": "https://careers.fixture.test/x"},
    {"resume": {"save_pressed": 1}}, {"resume": {"save_pressed": None}}, {"resume": "done"},
])
def test_only_one_interrupted_add_without_a_save_of_this_study_is_resumable(world, change):
    open_, session, source, tmp = world
    page = open_(toy())
    with session(intent_file(tmp, source, **change)) as held:
        assert held.question is None and held.result["state"] == "refused", held.result
    assert held.result["presses"]["edit"] == 0
    clean(page, held.result)


@pytest.mark.parametrize("content", [None, "not json", "[]"])
def test_a_missing_or_unreadable_intent_presses_nothing(world, content):
    open_, session, source, tmp = world
    page = open_(toy())
    path = tmp / "none.json"
    if content is not None:
        path.write_text(content)
    with session(path) as held:
        assert held.question is None and held.result["presses"]["edit"] == 0
    clean(page, held.result)


@pytest.mark.parametrize("models,edits", [
    ((PARTIAL, GOOD[1]), 0), ((dict(PARTIAL, field="Another major"),), 1), ((dict(PARTIAL, school=STUDIES[1]["school"]),), 1),
    ((dict(PARTIAL, gpa="2.0"),), 1), ((dict(PARTIAL, latest="No"),), 1),
])
def test_two_cards_or_a_card_saying_something_else_are_never_asked_about(world, models, edits):
    open_, session, source, tmp = world
    page = open_(toy(models=models))
    with session(intent_file(tmp, source)) as held:
        assert held.question is None and held.result["state"] == "refused", held.result
    assert held.result["presses"]["edit"] == edits and page.evaluate("model['tile-e0']") == models[0]
    clean(page, held.result)


@pytest.mark.parametrize("change", [
    "document.querySelector('#major-2').value='typed by someone'",
    "(f=>f.replaceWith(f.cloneNode(true)))(document.querySelector('form-builder'))",
    "(a=>a.replaceWith(a.cloneNode(true)))(document.querySelector('article'))",
    "history.pushState({},'',location.pathname.replace('section/2','section/3'))",
])
def test_anything_changed_while_the_question_is_open_stops_before_typing(world, change):
    open_, session, source, tmp = world
    page = open_(toy())
    with session(intent_file(tmp, source)) as held:
        page.evaluate("() => { " + change + " }")
        held.resume(held.question["id"], "Yes")
    assert held.result["state"] in ("stopped", "backend_changed") and held.result["presses"]["save"] == 0, held.result
    assert page.evaluate("model['tile-e0']") == PARTIAL


@pytest.mark.parametrize("draft,state,saves", [(200, "saved_reopen_matched_editor_open", 1), (500, "draft_failed", 0)])
def test_the_applications_own_draft_save_is_handled_as_in_the_writer(world, draft, state, saves):
    open_, session, source, tmp = world
    page = open_(toy(draft=True), draft=draft)
    with session(intent_file(tmp, source)) as held:
        held.resume(held.question["id"], "Yes")
    assert held.result["state"] == state, held.result
    clean(page, held.result, saves=saves)
