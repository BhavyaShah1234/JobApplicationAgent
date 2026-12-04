"""An optional profile parser must not replace the actual required CV upload."""
from pathlib import Path
import hashlib
import time
from dataclasses import replace
from types import SimpleNamespace
import pytest
from playwright.sync_api import sync_playwright
from jobagent.filling.planned import PlannedFiller
from jobagent.tools import forms
from jobagent.filling.profile_imports import deferred_resume,deferred_field,missing_deferred


@pytest.fixture
def page():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        try:
            p=browser.new_page();p.context.jobagent_policy=lambda _:None;yield p
        finally:browser.close()


def test_optional_profile_import_defers_to_distinct_required_resume(page,tmp_path,monkeypatch):
    page.set_content('''<h1>Contact Information</h1>
      <input type=file aria-label="Import your profile from resume">
      <section hidden><input id=attachment-upload-2 type=file aria-label="Upload Resume" required></section>
      <button type=button>Next</button>''')
    pdf=tmp_path/'resume.pdf';pdf.write_bytes(b'%PDF-test-fixture')
    calls=[]
    def no_dispatch(*a,**kw):
        calls.append(a[2].label)
        raise forms.FillError('Optional parser should not receive a file')
    monkeypatch.setattr(forms,'fill_field',no_dispatch)
    filler=PlannedFiller([],lambda _:pytest.fail('No personal questions in this fixture'))
    result=filler.fill(page,files={'resume':str(pdf)},advance_pages=False,max_rounds=3)
    assert calls==[], calls
    assert result['state']=='page_complete',result['blockers']
    assert 'resume' in filler.deferred_document_roles
    assert not page.locator('input').first.evaluate('e=>e.files.length')


@pytest.mark.parametrize('import_attributes,slots',[
    ('required','<input id=cv type=file aria-label="Upload Resume" required>'),
    ('aria-required=true','<input id=cv type=file aria-label="Upload Resume" required>'),
    ('',''),
    ('','<input id=cv type=file aria-label="Upload Resume">'),
    ('','<input id=cv type=file aria-label="Upload Resume" required disabled>'),
    ('','<input type=file aria-label="Upload Resume" required>'),
    ('','<input id=cv type=file aria-label="Upload Resume" required><input id=cv>'),
    ('','<input id=cv type=file aria-label="Upload Resume" required><input id=cv2 type=file aria-label="Upload Resume" required>'),
    ('','<iframe srcdoc=\'<input id=cv type=file aria-label="Upload Resume" required>\'></iframe>'),
])
def test_import_requires_one_distinct_required_native_slot(page,import_attributes,slots):
    page.set_content(f'<input type=file aria-label="Import your profile from resume" {import_attributes}>{slots}')
    view=forms.read_page(page)
    field=next(f for f in view.fields if f.label=='Import your profile from resume')
    assert field.frame_identity
    assert deferred_resume(view,field) is None


def test_import_guard_does_not_expand_to_ordinary_uploads_or_unbound_frames(page):
    page.set_content('<input type=file aria-label="Upload Resume"><input id=cv type=file aria-label="Upload Resume" required>')
    view=forms.read_page(page);field=view.fields[0]
    assert deferred_resume(view,field) is None
    assert deferred_resume(view,replace(field,label='Import your profile from resume',frame_identity='')) is None


@pytest.mark.parametrize('change',[
    {'source':'model'},{'type':'text'},{'native_id':''},{'native_id':'different'},
    {'frame_identity':'different'},{'label':'Upload Cover Letter'},
])
def test_future_slot_coverage_is_exactly_bound(change):
    requirement={'native_id':'cv','frame_identity':'frame-1','label':'Upload Resume'}
    item={'source':'DOM','type':'file',**requirement}
    assert deferred_field(item,{'resume':requirement})
    assert not deferred_field({**item,**change},{'resume':requirement})


@pytest.mark.parametrize('change',[
    {'verified':False},{'held_file_sha256':'wrong'},{'upload_verification':None},
    {'answer':'cover_letter'},{'kind':'text'},{'verified':None},
])
def test_deferred_document_requires_actual_byte_backed_role_record(tmp_path,change):
    pdf=tmp_path/'resume.pdf';pdf.write_bytes(b'fixture bytes')
    filler=SimpleNamespace(deferred_document_roles={'resume':{'native_id':'cv'}})
    record={'kind':'file','answer':'resume','verified':True,
            'held_file_sha256':hashlib.sha256(pdf.read_bytes()).hexdigest(),
            'upload_verification':'owned-widget-file-ack'}
    assert not missing_deferred(filler,[record],{'resume':str(pdf)})
    assert missing_deferred(filler,[{**record,**change}],{'resume':str(pdf)})
    native={k:v for k,v in record.items() if k!='verified'};native['outcome']='verified'
    assert not missing_deferred(filler,[native],{'resume':str(pdf)})
    assert missing_deferred(filler,[{**native,'verified':False}],{'resume':str(pdf)})
    assert missing_deferred(filler,[],{'resume':str(pdf)})
    assert missing_deferred(filler,[record],{})
    pdf.unlink()
    assert missing_deferred(filler,[record],{'resume':str(pdf)})


def test_unreadable_document_blocks_instead_of_crashing(tmp_path,monkeypatch):
    pdf=tmp_path/'resume.pdf';pdf.write_bytes(b'fixture bytes')
    def unreadable(_):raise PermissionError('unreadable fixture')
    monkeypatch.setattr(Path,'read_bytes',unreadable)
    assert missing_deferred(SimpleNamespace(deferred_document_roles={'resume':{}}),[],{'resume':str(pdf)})


def test_skipped_parser_can_complete_step_but_never_final_review_without_resume(page,tmp_path):
    page.set_content('''<h1>Application</h1><input type=file aria-label="Import your profile from resume">
      <section hidden><input id=cv type=file aria-label="Upload Resume" required></section>
      <button type=button onclick="window.sent=true">Submit Application</button>''')
    pdf=tmp_path/'resume.pdf';pdf.write_bytes(b'fixture bytes')
    filler=PlannedFiller([],lambda _:pytest.fail('No personal questions'))
    result=filler.fill(page,files={'resume':str(pdf)},advance_pages=True,max_rounds=3)
    assert result['state']=='blocked'
    assert not result['ready']
    assert any('not attached' in b for b in result['blockers'])
    assert not page.evaluate('!!window.sent')
    record={'kind':'file','answer':'resume','outcome':'verified',
            'held_file_sha256':hashlib.sha256(pdf.read_bytes()).hexdigest(),
            'upload_verification':'owned-widget-file-ack'}
    accepted=filler.result('review',[record],time.monotonic(),[])
    assert accepted['state']=='review' and accepted['ready']
