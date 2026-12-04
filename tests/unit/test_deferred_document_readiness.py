"""Skipping an optional profile importer leaves an obligation: no review is offered until the real slot holds the verified document."""
import hashlib
from types import SimpleNamespace

import pytest

from jobagent.filling.planned import PlannedFiller
from jobagent.steps import apply as A
from jobagent.tools import wizard
from test_filling_strategy import SourceModel, world  # noqa: F401  (fixture)

OBLIGATION = {"resume": {"role": "resume", "label": "Upload Resume", "native_id": "attachment-upload-2", "source": "fixture"}}


def document(tmp_path):
    path = tmp_path / "resume.pdf"
    path.write_bytes(b"%PDF-1.4 fixture")
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def judged(tmp_path, record, state="review", files=None, filler=None):
    path, _ = document(tmp_path)
    result = {"state": state}
    A._require_deferred_documents(result, filler or SimpleNamespace(deferred_document_roles=dict(OBLIGATION)), record,
                                  {"resume": str(path)} if files is None else files, lambda *_: None)
    return result


def row(tmp_path, **change):
    base = {"kind": "file", "answer": "resume", "verified": True, "held_file_sha256": document(tmp_path)[1],
            "upload_verification": "dispatched bytes and widget acknowledgement"}
    base.update(change)
    return {k: v for k, v in base.items() if v is not ...}


@pytest.mark.parametrize("change", [{}, {"verified": ..., "outcome": "verified"}])
def test_a_verified_actual_attachment_meets_the_obligation(tmp_path, change):
    result = judged(tmp_path, [row(tmp_path, **change)])
    assert result["state"] == "review" and result["deferred_document_roles"] == OBLIGATION


@pytest.mark.parametrize("why,change", [
    ("not verified", {"verified": False}),
    ("false overrides outcome", {"verified": False, "outcome": "verified"}),
    ("no verification at all", {"verified": ...}),
    ("another file's bytes", {"held_file_sha256": "0" * 64}),
    ("no upload proof", {"upload_verification": None}),
    ("empty upload proof", {"upload_verification": ""}),
    ("the cover letter's slot", {"answer": "cover_letter"}),
    ("not a file control", {"kind": "text"}),
])
def test_anything_less_blocks_the_review(tmp_path, why, change):
    result = judged(tmp_path, [row(tmp_path, **change)])
    assert result["state"] == "blocked" and result["blocked_by"] == "documents" and result["resumable"], why
    assert "provided resume is not attached" in result["reason"], why


def test_no_later_slot_at_all_blocks_and_so_does_a_missing_document(tmp_path):
    assert judged(tmp_path, [])["state"] == "blocked"
    assert judged(tmp_path, [row(tmp_path)], files={})["state"] == "blocked"
    assert judged(tmp_path, [row(tmp_path)], files={"resume": str(tmp_path / "gone.pdf")})["state"] == "blocked"


@pytest.mark.parametrize("state", ["blocked", "stuck"])
def test_other_outcomes_are_not_rewritten(tmp_path, state):
    result = judged(tmp_path, [], state=state)
    assert result["state"] == state and "blocked_by" not in result


@pytest.mark.parametrize("filler", [None, SimpleNamespace(), SimpleNamespace(deferred_document_roles={})])
def test_a_run_that_deferred_nothing_is_unchanged(tmp_path, filler):
    result = {"state": "review"}
    A._require_deferred_documents(result, filler, [], {}, lambda *_: None)
    assert result == {"state": "review"}


@pytest.mark.browser
@pytest.mark.parametrize("deferred", [True, False])
def test_the_review_callback_never_fires_while_the_skipped_resume_is_missing(world, monkeypatch, deferred):  # noqa: F811
    """The whole run: the obligation is added after the filler's own checks, so only the apply step's hook can hold the review."""
    fillers, offered = [], []
    native_init = PlannedFiller.__init__

    def init(self, *a, **k):
        native_init(self, *a, **k)
        fillers.append(self)
    monkeypatch.setattr(PlannedFiller, "__init__", init)
    native_outcome = wizard.icims_declined_outcome

    def outcome(page, view):
        if deferred:
            fillers[-1].deferred_document_roles = {"transcript": {"role": "transcript", "label": "Upload Resume"}}   # nothing can hold it
        return native_outcome(page, view)
    monkeypatch.setattr(wizard, "icims_declined_outcome", outcome)
    world.setup('<form onsubmit="window.sent=true;return false"><label>Given Name<input required></label><label>Family Name<input required></label>'
                '<label>Email<input type=email required></label><button>Submit Application</button></form>')
    result = A.run(world.page, world.job, "fixture", model=SourceModel(), filling_strategy="experimental", log=lambda _: None,
                   at_review=lambda page, view, res: offered.append(res["state"]) or {"offered": True})
    if deferred:
        assert result["state"] == "blocked" and result["blocked_by"] == "documents" and not result["ready_to_submit"], result
        assert offered == [] and any("provided transcript is not attached" in b for b in result["blockers"])
    else:
        assert result["state"] == "review" and offered == ["review"], result.get("blockers")
    assert not world.page.evaluate("!!window.sent")
