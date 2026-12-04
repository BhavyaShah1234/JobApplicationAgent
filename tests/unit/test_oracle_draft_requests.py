"""Only the captured shape of this posting's application draft save, on the bound origin, is recognised. Pure and synthetic."""
import base64
import json

import pytest

from jobagent.tools import oracle_draft as D

ORIGIN = "https://tenant.fa.us2.oraclecloud.com"
URL = ORIGIN + "/hcmRestApi/resources/latest/recruitingCEJobApplicationDrafts/300000012345678"


def content(education=(), candidate=None):
    value = {"candidate": {"education": list(education)} if candidate is None else candidate, "application": {}, "removedProfileItemsMap": {}}
    return base64.b64encode(json.dumps(value).encode()).decode()


def body(**changes):
    value = {k: "x" for k in D.CAPTURED_KEYS}
    value.update(RequisitionNumber="346620", SiteNumber="CX_1", LegalDescriptionVersionId=7, SubmissionId=None, FlowId=None,
                 StepActionUsageId=None, Content=content([{"major": None}]))
    value.update(changes)
    return {k: v for k, v in value.items() if v is not ...}


def read(url=URL, method="PATCH", resource="fetch", data=None, origin=ORIGIN, posting="346620"):
    return D.read_draft_request(url, method, resource, json.dumps(body()) if data is None else data, origin=origin, posting_id=posting)


def test_the_captured_shape_yields_identity_and_a_count_only():
    assert read() == {"item": "300000012345678", "site": "CX_1", "submission": None, "flow": None, "education_count": 1}
    assert len(D.CAPTURED_KEYS) == 15
    assert read(url=URL.replace("latest", "11.13.18.05"), data=json.dumps(body(SubmissionId=5, FlowId=6)))["submission"] == 5


@pytest.mark.parametrize("kw", [
    {"method": "POST"}, {"method": "PUT"}, {"resource": "document"}, {"posting": "999999"}, {"posting": ""},
    {"origin": "https://other.fa.us2.oraclecloud.com"}, {"url": URL + "?x=1"}, {"url": URL + "#x"}, {"url": URL + "/child"},
    {"url": URL.rsplit("/", 1)[0]}, {"url": URL + ";v=1"}, {"url": URL.replace("https://", "https://u@")},
    {"url": URL.replace("recruitingCEJobApplicationDrafts", "recruitingCECandidates")},
    {"data": "not json"}, {"data": "[]"}, {"data": json.dumps(body())[:-1] + ', "Content": "x"}'},
])
def test_other_requests_are_not_the_draft(kw):
    assert read(**kw) is None


@pytest.mark.parametrize("changes", [
    {"CandidateNumber": "1"}, {"DraftSource": ...}, {"RequisitionNumber": "1"}, {"RequisitionNumber": 346620}, {"SiteNumber": ""},
    {"LegalDescriptionVersionId": "7"}, {"LegalDescriptionVersionId": True}, {"SubmissionId": "5"}, {"FlowId": False},
    {"EmailAddress": None}, {"Content": "SECRET"}, {"Content": content(candidate={})}, {"Content": content(candidate={"education": {}})},
])
def test_other_bodies_are_not_the_draft(changes):
    assert read(data=json.dumps(body(**changes))) is None
