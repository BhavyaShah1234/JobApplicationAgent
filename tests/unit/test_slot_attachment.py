"""Oracle's saved Resume with no file input: reused only when its own Download delivers the supplied bytes; Remove is never pressed.

Real headless Chrome with real browser downloads on privately routed https fixtures; documents are fixtures."""
import base64
import hashlib
import json
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent.filling import slot_attachment
from jobagent.filling.planned import PlannedFiller
from jobagent.filling.profile_imports import deferred_resume, missing_deferred
from jobagent.filling.uploads import UploadProof
from jobagent.steps import apply as A
from jobagent.steps import submit as S
from jobagent.tools import forms
from test_filling_strategy import SourceModel, world  # noqa: F401  (fixture)

ORIGIN = "https://careers.vendor.com"
URL = ORIGIN + "/en/job/346620/apply/section/3"
PDF = b"%PDF-1.4 supplied fixture resume"


DOWNLOAD = "text: model().fileName, click: downloadAttachment"
REMOVE = "text: removeButtonText, click: removeFile, 'aria-label': removeButtonText"


def component(tag="resume-upload-button", params="model: resumeUploadButtonViewModel", name="resume.pdf", state="filled",
              extra="", inside="", button="button", errors="", download=DOWNLOAD, remove=REMOVE):
    return (f'<{tag} params="{params}"><div><div class="attachment-upload-button attachment-upload-button--{state}{extra}" role="application">'
            f'<div class="attachment-upload-button__container"><div class="attachment-upload-button__filled">'
            f'<button type="{button}" class="attachment-upload-button__download" data-bind="{download}">{name}</button>'
            f'<button type="button" class="attachment-upload-button__bottom-button" data-bind="{remove}">Remove Resume</button>{inside}'
            f'</div></div></div><div id="file-upload-errors-0">{errors}</div></div></{tag}>')


def cover(name="cover_letter.pdf"):
    return component("cover-letter-upload-button", "model: coverLetterUploadButtonViewModel", name)


def page_html(slots=None, region=True, outside="", held=None, action='<button type="button">Next</button>'):
    slots = component() if slots is None else slots
    opening = '<div role="region" aria-label="Supporting Documents and URLs ">' if region else "<div>"
    return (f'<h1>More About You</h1><form onsubmit="window.sent=true;return false">{opening}<div class="file-upload-wrapper">'
            f'<div class="file-upload-wrapper__section">{slots}</div></div></div>{outside}{action}</form>'
            + """<script>
    window.mode='ok'; window.downloads=0; window.removed=0; window.content='"""+base64.b64encode(held or PDF).decode()+"""';
    document.addEventListener('click',e=>{
      if(e.target.matches('.attachment-upload-button__bottom-button')){window.removed++;return}
      if(!e.target.matches('.attachment-upload-button__download'))return;
      window.downloads++; const mode=window.mode; if(mode==='silent')return; if(mode==='popup')window.open('about:blank');
      const a=document.createElement('a'); a.download=mode==='renamed'?'other.pdf':e.target.textContent.trim();
      a.href=mode==='foreign'?'https://files.other.com/file':mode==='same-origin'?'/file':
        URL.createObjectURL(new Blob([Uint8Array.from(atob(window.content),c=>c.charCodeAt(0))]));
      if(mode==='replaced'){const box=e.target.closest('.attachment-upload-button__filled');box.innerHTML=box.innerHTML}
      document.body.append(a); a.click();
      if(mode==='twice')a.click(); if(mode==='second-later')setTimeout(()=>{document.body.append(a);a.click();a.remove()},250);
      if(mode==='then-dialog')document.body.insertAdjacentHTML('beforeend','<div role=dialog style="width:80px;height:80px">x</div>');
      if(mode!=='second-later')a.remove();
    });</script>""")


@pytest.fixture                       # per test: the whole-run fixture starts its own Playwright, which cannot share a thread
def browser():
    with sync_playwright() as pw:
        instance = pw.chromium.launch(channel="chrome", headless=True)
        yield instance
        instance.close()


@pytest.fixture
def site(browser, tmp_path):
    context = browser.new_context(accept_downloads=True)
    page = context.new_page()
    page.context.jobagent_policy = lambda _: None
    wait = page.wait_for_timeout
    page.wait_for_timeout = lambda ms: wait(min(ms, 40))
    state = SimpleNamespace(html="", served=PDF)

    def serve(route):
        if route.request.url.endswith("/file"):
            return route.fulfill(status=200, body=state.served,
                                 headers={"content-type": "application/pdf", "content-disposition": 'attachment; filename="resume.pdf"'})
        route.fulfill(status=200, content_type="text/html", body=state.html)
    context.route("**/*", serve)
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(PDF)

    def show(html=None, held=PDF, url=URL):
        state.html, state.served = page_html() if html is None else html, held
        page.goto(url)
        page.evaluate("c => window.content = c", base64.b64encode(held).decode())
        return page
    yield SimpleNamespace(page=page, show=show, resume=resume)
    context.close()


def slot(page, role="Upload Resume"):
    view = forms.read_page(page)
    found = [f for f in view.fields if f.kind == "file" and f.label == role]
    return view, (found[0] if len(found) == 1 else None)


def untouched(page):
    return page.evaluate("window.removed === 0 && !window.sent")


# --- the reader --------------------------------------------------------------------------------------------------------------------

def test_the_filled_slots_are_read_with_their_declared_roles(site):
    page = site.show(page_html(component() + cover()))
    view, resume = slot(page)
    _, letter = slot(page, "Upload Cover Letter")
    assert resume.value == "resume.pdf" and not resume.required and resume.identity == "slot:resume"
    assert resume.section == "Supporting Documents and URLs" and A.upload_role(resume.label, resume.section) == "resume"
    assert A.upload_role(letter.label, letter.section) == "cover_letter"
    assert page.evaluate("window.downloads") == 0                                       # reading presses nothing
    assert forms.locate(view, resume).count() == 1


NOT_SLOTS = {
    "other params": page_html(component(params="model: somethingElse")),
    "two resume components": page_html(component() + component()),
    "waiting state": page_html(component(state="waiting")),
    "invalid required state": page_html(component(extra=" attachment-upload-button--required")),
    "a third button": page_html(component(inside='<button type="button">More</button>')),
    "a submit button": page_html(component(button="submit")),
    "an input inside": page_html(component(inside='<input type="text">')),
    "an error message": page_html(component(errors="Upload failed")),
    "no region": page_html(region=False),
    "hidden on another step": page_html('<div style="display:none">' + component() + "</div>"),
    "the generic attachment component": page_html(component("attachment-upload-button", "blockId: blockId")),
    "an unbound download button": page_html(component(download="text: model().fileName")),
    "a download wired elsewhere": page_html(component(download="text: model().fileName, click: openPreview")),
    "a look-alike action name": page_html(component(download="click: downloadAttachmentAndReplace")),
    "remove wired elsewhere": page_html(component(remove="click: replaceFile")),
    "only text": page_html("", outside="<div>resume.pdf <button type=button>Remove Resume</button></div>"),
}


@pytest.mark.parametrize("name", NOT_SLOTS)
def test_anything_else_is_not_a_saved_slot(site, name):
    page = site.show(NOT_SLOTS[name])
    assert slot(page)[1] is None, name
    assert page.evaluate("window.downloads") == 0 and untouched(page)


# --- reuse -------------------------------------------------------------------------------------------------------------------------

def fill(page, resume):
    filler = PlannedFiller([], lambda _: pytest.fail("no personal questions in this fixture"))
    return filler, filler.fill(page, files={"resume": str(resume)}, advance_pages=False, max_rounds=3)


def test_the_supplied_document_already_saved_is_reused(site):
    page = site.show()
    filler, result = fill(page, site.resume)
    assert result["state"] == "page_complete", (result["blockers"], filler.upload_proofs and [p.attachment_download.failure_reason for p in filler.upload_proofs.values()])
    row = next(r for r in result["records"] if r.get("kind") == "file")
    digest = hashlib.sha256(PDF).hexdigest()
    assert row["answer"] == "resume" and row["outcome"] == "verified" and row["held_file_sha256"] == digest
    assert "download bytes" in row["upload_verification"]
    assert missing_deferred(SimpleNamespace(deferred_document_roles={"resume": {}}), result["records"], {"resume": str(site.resume)}) == []
    assert page.evaluate("window.downloads") >= 1 and untouched(page)


@pytest.mark.parametrize("held,expected", [(PDF, "review"), (b"%PDF-1.4 an older resume of the same name", "blocked")])
def test_the_whole_apply_run_offers_review_only_with_the_proven_saved_resume(world, held, expected):  # noqa: F811
    """The production path: reader, filler, adapter records, readiness and the approval payload."""
    (world.job / "resume.pdf").write_bytes(PDF)
    world.setup(page_html(held=held, action="<button>Submit Application</button>"))
    offered = []

    def at_review(page, view, result):
        offered.append(S.freeze_payload(page, view, result["fields"])[1]["identity"]["resume_sha256"])
        return {"state": "test_review_only"}
    result = A.run(world.page, world.job, "fixture", model=SourceModel(), filling_strategy="experimental", at_review=at_review,
                   log=lambda _: None)
    if expected == "review":
        assert result["state"] == "review" and result["ready_to_submit"], result.get("blockers")
        assert offered == [hashlib.sha256(PDF).hexdigest()]
    else:
        assert result["state"] != "review" and not result["ready_to_submit"] and offered == [], result.get("blockers")
    assert world.page.evaluate("window.removed === 0 && !window.sent")


@pytest.mark.parametrize("name,held", [("same name, other bytes", b"%PDF-1.4 an older resume of the same name"),
                                       ("same size, other bytes", PDF[:-1] + b"X")])
def test_other_bytes_under_the_same_name_block_and_nothing_is_removed(site, name, held):
    page = site.show(held=held)
    filler, result = fill(page, site.resume)
    assert result["state"] == "blocked", name
    assert any("Upload Resume" in b for b in result["blockers"]), result["blockers"]
    assert "nothing was removed" in json.dumps(result, default=str)                       # the attempt says why
    assert not any(r.get("kind") == "file" and r.get("held_file_sha256") for r in result["records"])
    assert untouched(page)


def test_another_filename_blocks_without_even_downloading(site):
    page = site.show(page_html(component(name="old_resume.pdf")))
    _, result = fill(page, site.resume)
    assert result["state"] == "blocked"
    assert page.evaluate("window.downloads") == 0 and untouched(page)


# --- the proof on its own ------------------------------------------------------------------------------------------------------------

def proof_for(page, path):
    view, field = slot(page)
    proof = UploadProof(path, forms.locate(view, field), role_caption=field.section)
    assert isinstance(proof.attachment_download, slot_attachment.SlotAttachment)
    return proof


@pytest.mark.parametrize("mode,reason", [("silent", "TimeoutError"), ("popup", "own origin"), ("foreign", ""),
                                         ("renamed", "another file"), ("replaced", "changed during"),
                                         ("twice", "exactly one download"), ("second-later", "exactly one download")])
def test_any_other_transport_or_a_moving_component_is_refused_for_good(site, mode, reason):
    page = site.show()
    page.evaluate("m => window.mode = m", mode)
    proof = proof_for(page, site.resume)
    with pytest.raises(ValueError, match="nothing was removed"):
        proof.prepare()
    assert reason in proof.attachment_download.failure_reason, proof.attachment_download.failure_reason
    count = page.evaluate("window.downloads") if mode != "foreign" else None
    assert not proof.verify() and not proof.reused_existing
    if count is not None:
        assert page.evaluate("window.downloads") == count and untouched(page)           # refused: not pressed again
    proof.close()


def test_an_open_dialog_presses_nothing_and_does_not_poison_the_proof(site):
    page = site.show()
    proof = proof_for(page, site.resume)
    page.evaluate("document.body.insertAdjacentHTML('beforeend','<div role=dialog style=\"width:50px;height:50px\">x</div>')")
    assert not proof.verify() and page.evaluate("window.downloads") == 0
    page.evaluate("document.querySelector('[role=dialog]').remove()")
    assert proof.verify()
    proof.close()


def test_a_dialog_raised_by_the_press_leaves_it_unproven(site):
    page = site.show()
    proof = proof_for(page, site.resume)
    page.evaluate("window.mode='then-dialog'")
    assert not proof.verify() and "after the download" in proof.attachment_download.failure_reason
    page.evaluate("window.mode='ok'; document.querySelector('[role=dialog]').remove()")
    assert proof.verify() and untouched(page)
    proof.close()


def test_a_recheck_follows_the_jobs_own_steps_only(site):
    page = site.show()
    proof = proof_for(page, site.resume)
    assert proof.prepare() is True
    page.evaluate("history.pushState({}, '', '/en/job/346620/apply/section/2')")
    assert proof.verify()
    page.evaluate("document.querySelector('resume-upload-button').parentElement.style.display='none'")
    before = page.evaluate("window.downloads")
    assert not proof.verify() and page.evaluate("window.downloads") == before            # hidden: unproven, nothing tried
    page.evaluate("document.querySelector('resume-upload-button').parentElement.style.display=''")
    assert proof.verify()
    page.evaluate("history.pushState({}, '', '/en/job/999999/apply/section/2')")
    assert not proof.verify()
    page.evaluate("history.pushState({}, '', '/en/job/346620/apply/section/3')")
    assert proof.verify() and untouched(page)
    proof.close()


def test_a_new_document_never_inherits_the_proof(site):
    page = site.show()
    proof = proof_for(page, site.resume)
    assert proof.prepare() is True
    site.show()
    assert not proof.verify()
    proof.close()


# --- the optional importer -----------------------------------------------------------------------------------------------------------

IMPORT = '<input type="file" aria-label="Import your profile from resume">'


def importer(site, slots):
    page = site.show(page_html(slots, outside=IMPORT))
    view = forms.read_page(page)
    field = next(f for f in view.fields if f.label.startswith("Import your profile"))
    return page, view, field


def test_a_saved_resume_hidden_on_a_later_step_defers_the_importer_but_proves_nothing(site):
    page, view, field = importer(site, '<div style="display:none">' + component() + "</div>")
    requirement = deferred_resume(view, field)
    assert requirement["role"] == "resume" and requirement["component"] == "resume-upload-button" and "native_id" not in requirement
    filler = SimpleNamespace(deferred_document_roles={"resume": requirement})
    assert missing_deferred(filler, [], {"resume": str(site.resume)})                    # presence is not attachment proof
    assert page.evaluate("window.downloads") == 0 and untouched(page)


@pytest.mark.parametrize("name,slots", [
    ("no component", ""), ("two components", component() + component()), ("a waiting component", component(state="waiting")),
    ("a cover letter only", cover()),
    ("a competing optional native resume input", component() + '<input type="file" aria-label="Upload Resume">'),
])
def test_without_one_clear_separate_slot_the_importer_is_not_deferred(site, name, slots):
    page, view, field = importer(site, slots)
    assert deferred_resume(view, field) is None, name
