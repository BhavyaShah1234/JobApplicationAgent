"""A metadata-only upload component: shaped from an inspected dropzone, with an assumed response schema.

The component, its shadow root, cleared FileList, metadata records, sibling file list and mirrored second
component follow a read-only capture. The upload request and response were NOT captured; these fixtures
define one ordinary shape and prove that anything weaker stays unverified. Not a live acceptance test.
"""
import json

import pytest
from playwright.sync_api import sync_playwright

from jobagent.filling.planned import read_view
from jobagent.tools import forms, shadow

URL = 'https://upload.example.org/form'
NEW_ID = '9895d4df-c150-4409-b94a-6488c86f3b3d'
OLD_ID = '11111111-2222-3333-4444-555555555555'
CONTENT = b'%PDF-1.4 actual expected file bytes'

HTML = r"""<!doctype html><div class=form-section><h2>Resume</h2><x-drop id=main></x-drop></div>
<div class=form-section><h2>Apply with a saved document</h2><x-drop id=mirror quiet></x-drop></div>
<script>
window.mode = new URLSearchParams(location.hash.slice(1)).get('mode') || 'normal';
customElements.define('x-drop', class extends HTMLElement {
  constructor() { super(); this.files = []; }
  connectedCallback() {
    if (this.root) return;
    const root = this.root = this.attachShadow({mode: ROOT_MODE});
    root.innerHTML = `<div class="wrapper"><label for="f-${this.id}">Choose a file or drop it here</label>
      <input type="file" id="f-${this.id}"></div><ul></ul>`;
    root.querySelector('input').addEventListener('change', e => this.picked(e.target));
  }
  show(name, id) {
    const record = {fileName: name, fileURL: null, fileId: id, attachmentType: 'RESUME', name};
    this.files = [record];
    this.root.querySelector('ul').innerHTML = `<li><span>${name}</span><button type=button>x</button></li>`;
    const other = document.getElementById('mirror');
    if (other && other !== this) other.files = [record];
  }
  async picked(input) {
    const file = input.files[0], mode = window.mode;
    if (mode === 'blob_component') { this.files = [file]; return; }
    if (mode === 'retained_pending') { this.send(file); return; }
    input.value = '';
    if (mode === 'no_request') { this.show(file.name, 'NEW_ID'); return; }
    if (mode === 'optimistic') this.show(file.name, 'NEW_ID');
    if (mode === 'unrelated_get') { await fetch('/lookup'); this.show(file.name, 'NEW_ID'); return; }
    const sent = mode === 'wrong_bytes' ? new File(['%PDF other bytes'], file.name, {type: file.type}) : file;
    if (mode === 'twice') await this.send(sent);
    const reply = await this.send(sent);
    if (mode === 'optimistic') return;
    this.show(file.name, mode === 'stale' ? 'OLD_ID' : 'NEW_ID');
    if (mode === 'busy') this.root.querySelector('ul').insertAdjacentHTML('beforeend', '<progress></progress>');
    if (mode === 'unlisted') this.root.querySelector('ul').innerHTML = '';
  }
  send(file) {
    const body = new FormData(); body.append('file', file, file.name);
    return fetch('/files', {method: 'POST', body}).catch(() => null);
  }
});
if (window.mode === 'stale') document.getElementById('mirror').files = [{fileName: 'resume.pdf', fileId: 'OLD_ID'}];
</script>"""


def reply(mode):
    record = {'fileId': NEW_ID, 'fileName': 'resume.pdf'}
    if mode == 'stale':
        record['fileId'] = OLD_ID
    if mode == 'unrelated_reply':
        return {'ok': True, 'items': []}
    if mode == 'split_reply':
        return {'a': {'fileId': NEW_ID}, 'b': {'fileName': 'resume.pdf'}}
    if mode == 'other_name':
        record['fileName'] = 'cover.pdf'
    if mode == 'error_record':
        record['status'] = 'FAILED'
    if mode == 'error_parent':
        return {'success': False, 'data': record}
    return {'data': [record]}


@pytest.fixture(params=['open', 'closed'])
def env(request, tmp_path):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        context = browser.new_context()
        shadow.install(pw, context)
        page = context.new_page()
        html = HTML.replace('ROOT_MODE', repr(request.param)).replace('NEW_ID', NEW_ID).replace('OLD_ID', OLD_ID)
        state = {'mode': 'normal', 'held': []}

        def serve(route):
            url, mode = route.request.url, state['mode']
            if url.startswith(URL):
                return route.fulfill(content_type='text/html', body=html)
            if url.endswith('/lookup'):
                return route.fulfill(content_type='application/json', body=json.dumps(reply('normal')))
            if mode in ('pending', 'optimistic', 'retained_pending'):
                return state['held'].append(route)
            if mode == 'http_error':
                return route.fulfill(status=500, content_type='application/json', body=json.dumps(reply('normal')))
            if mode == 'not_json':
                return route.fulfill(content_type='text/plain', body=json.dumps(reply('normal')))
            return route.fulfill(content_type='application/json', body=json.dumps(reply(mode)))

        page.route('**/*', serve)
        wait = page.wait_for_timeout
        page.wait_for_timeout = lambda ms: wait(min(ms, 20))
        path = tmp_path / 'resume.pdf'
        path.write_bytes(CONTENT)

        def start(mode='normal'):
            state['mode'] = mode
            page.goto(URL + '#mode=' + mode)
            shadow.prepare(page.main_frame)
            return page

        yield start, path
        for proof in getattr(page, '_jobagent_upload_proofs', []):
            proof.close()
        browser.close()


def file_field(page, owner='main'):
    view = forms.read_page(page)
    return view, next(f for f in view.fields if f.kind == 'file' and f.identity.endswith('id:f-' + owner))


def upload(page, path):
    view, field = file_field(page)
    forms.fill_field(page, view, field, str(path), {})
    return page._jobagent_upload_proofs[-1]


def test_cleared_component_upload_is_proved_by_dispatched_bytes_and_its_fresh_receipt(env):
    start, path = env
    page = start()
    proof = upload(page, path)
    assert proof.method == 'byte-verified dispatch and fresh component upload receipt'
    assert proof.dispatched_bytes_verified and proof.verify()
    view, own = file_field(page)
    assert own.value == ''                                     # the component really cleared its FileList
    assert proof.can_rebind(forms.locate(view, own))
    other_view, other = file_field(page, 'mirror')             # same metadata, never this proof's owner
    assert not proof.can_rebind(forms.locate(other_view, other))
    assert not proof.owns(forms.locate(other_view, other))
    rebound = {f.identity for f in read_view(page).fields if f.kind == 'file'}
    assert len(rebound) == 2
    report = json.dumps(proof.diagnostic())
    for secret in (NEW_ID, 'upload.example.org', '/files', 'actual expected'):
        assert secret not in report
    assert '"response_same_record": true' in report


@pytest.mark.parametrize('mode', [
    'no_request', 'optimistic', 'pending', 'http_error', 'not_json', 'unrelated_get', 'unrelated_reply', 'split_reply',
    'other_name', 'error_record', 'error_parent', 'stale', 'twice', 'busy', 'unlisted', 'retained_pending',
])
def test_metadata_or_a_listed_name_without_a_matching_receipt_stays_unverified(env, mode):
    start, path = env
    page = start(mode)
    with pytest.raises(forms.FillError, match='never showed it'):
        upload(page, path)
    proof = page._jobagent_upload_proofs[-1]
    view, own = file_field(page)
    assert not proof.verify() and not proof.can_rebind(forms.locate(view, own))
    assert proof.diagnostic()['component_upload']['failure_reason']


def test_visibly_different_upload_bytes_are_refused(env):
    start, path = env
    page = start('wrong_bytes')
    try:
        proof = upload(page, path)
    except forms.FillError:
        proof = page._jobagent_upload_proofs[-1]
    observed = proof.diagnostic()['component_upload']
    if proof.verify():
        pytest.skip('this browser omits file bytes from observable request bodies')
    assert 'different bytes' in observed['failure_reason']


@pytest.mark.parametrize('change', [
    "h.files=[]",
    "h.files=[{...h.files[0], fileId:'ffffffff-0000-0000-0000-000000000000'}]",
    "h.files=[h.files[0], {...h.files[0]}]",
    "h.setAttribute('aria-invalid','true')",
    "h.replaceWith(Object.assign(document.createElement('x-drop'),{id:'main'})); "
    "const n=document.getElementById('main'); n.show('resume.pdf', FILE_ID)",
])
def test_an_accepted_receipt_is_rechecked_against_the_current_owner(env, change):
    start, path = env
    page = start()
    proof = upload(page, path)
    page.evaluate("() => { const FILE_ID=" + repr(NEW_ID) + "; const h=document.getElementById('main'); " + change + " }")
    view, own = file_field(page)
    assert not proof.verify()
    assert not proof.can_rebind(forms.locate(view, own))


def test_a_new_document_with_the_same_record_is_not_the_accepted_upload(env):
    start, path = env
    page = start()
    proof = upload(page, path)
    page.reload()
    shadow.prepare(page.main_frame)
    page.evaluate("id => document.getElementById('main').show('resume.pdf', id)", NEW_ID)
    view, own = file_field(page)
    assert not proof.verify() and not proof.can_rebind(forms.locate(view, own))


def test_a_component_that_keeps_the_file_itself_still_uses_native_bytes(env):
    start, path = env
    page = start('blob_component')
    proof = upload(page, path)
    assert proof.method == 'native bytes'


def test_closing_the_proof_removes_every_observer(env):
    start, path = env
    page = start()
    proof = upload(page, path)
    receipt = proof.component_receipt
    proof.close()
    page.evaluate("() => fetch('/files', {method:'POST', body:new FormData()})")
    page.wait_for_timeout(50)
    assert receipt.page is None and receipt.entries == [] and proof.component_receipt is None
