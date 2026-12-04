"""Why a submitted one-time code produced no deferred receipt is stated truthfully; what is accepted or refused is unchanged.
Pure: synthetic request records, no page, no mail server."""
from types import SimpleNamespace

import pytest

from jobagent.tools import portal_receipts
from jobagent.tools.portal_agent import _ReceiptWatch

PAGE = "https://careers.fixture.test"
API = "https://api.fixture-backend.test"
ME = "agent+job42@example.test"
SEPARATE = "different origin than the page"
AMBIGUOUS = "another same-origin POST"


def post(origin=PAGE, selected=False, credentials=False, kind="fetch", completed=None, status=None, method="POST"):
    return {"credentials": credentials, "selected_code": selected, "kind": kind, "origin": origin, "method": method,
            "completed": selected if completed is None else completed, "status": (201 if selected else 0) if status is None else status}


def finish(posts, verdict="unproven"):
    watch = _ReceiptWatch()
    watch.begin("483920", PAGE + "/apply")
    mail = SimpleNamespace(uid="7", message_id="<m@fixture>", uidvalidity="17", recipients=[ME])
    watch.finish(mail, verdict, ME, posts)
    return watch


def test_a_code_sent_to_a_separate_api_origin_with_no_page_origin_post_is_named_as_that():
    watch = finish([post(API), post(API, selected=True), post(API), post("https://www.linkedin.com")])
    assert watch.receipt is None and SEPARATE in watch.receipt_reason and AMBIGUOUS not in watch.receipt_reason


def test_a_separate_api_origin_stays_the_stated_reason_beside_page_origin_posts():
    watch = finish([post(), post(API, selected=True)])
    assert watch.receipt is None and SEPARATE in watch.receipt_reason


def test_two_posts_on_the_page_origin_remain_ambiguous():
    watch = finish([post(selected=True), post()])
    assert watch.receipt is None and AMBIGUOUS in watch.receipt_reason and SEPARATE not in watch.receipt_reason


def test_a_credential_bearing_request_is_named_as_that():
    watch = finish([post(selected=True), post("https://other.fixture.test", credentials=True)])
    assert watch.receipt is None and "credential-bearing request" in watch.receipt_reason


@pytest.mark.parametrize("posts", [
    [post(selected=True, status=500)], [post(selected=True, completed=False)], [post(API, selected=True, credentials=True)],
    [post(selected=True), post(selected=True)], [], [post()]])
def test_other_refusals_still_produce_no_receipt(posts):
    watch = finish(posts)
    assert watch.receipt is None and watch.receipt_reason


def test_the_one_accepted_shape_still_binds_the_receipt_to_the_page_origin_post():
    watch = finish([post(selected=True), post(API), post("https://www.linkedin.com")])
    assert isinstance(watch.receipt, portal_receipts.Receipt) and watch.receipt_reason == ""
    assert (watch.receipt.origin, watch.receipt.recipient, watch.receipt.uid, watch.receipt.uidvalidity) == (PAGE, ME, "7", "17")


def test_a_proven_or_rejected_verdict_creates_nothing():
    for verdict in ("accepted", "rejected"):
        assert finish([post(selected=True)], verdict).receipt is None


def test_an_origin_alias_does_not_misreport_zero_literal_origin_posts_as_another_post():
    watch = _ReceiptWatch()
    watch.begin('483920', 'https://www.amazon.jobs/apply')
    mail = SimpleNamespace(uid='7', message_id='<m@fixture>', uidvalidity='17', recipients=[ME])
    watch.finish(mail, 'unproven', ME, [post('https://passport.amazon.jobs', selected=True)])
    assert watch.receipt is None and SEPARATE in watch.receipt_reason and AMBIGUOUS not in watch.receipt_reason


@pytest.mark.parametrize('method,kind', [('GET','fetch'),('POST','ping')])
def test_an_unsupported_transport_is_not_called_another_post(method,kind):
    watch = finish([post(selected=True, method=method, kind=kind)])
    assert watch.receipt is None and 'supported POST transport' in watch.receipt_reason and AMBIGUOUS not in watch.receipt_reason
