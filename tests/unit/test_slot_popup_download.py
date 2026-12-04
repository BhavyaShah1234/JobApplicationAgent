"""The saved attachment's own helper may deliver bytes; other windows and lookalikes never do."""
import base64
import json
import pytest
from test_slot_attachment import browser, site, proof_for, PDF, ORIGIN


def helper(site, *, held=PDF, target=None, name='resume.pdf', extra='', twice=False, delayed=False, other_popup=False):
    page=site.show()
    target=target or ORIGIN+'/en/downloader'
    data='data:text/plain;base64,'+base64.b64encode(held).decode()
    body='<body>'+extra+'<script>const a=document.createElement("a");a.download='+json.dumps(name)+';a.href='+json.dumps(data)+';document.body.append(a);a.click();'
    if twice:body+='a.click();'
    if delayed:body+='setTimeout(()=>a.click(),250);'
    body+='</script>'
    page.context.route('**/downloader', lambda route:route.fulfill(status=200,content_type='text/html',body=body))
    page.evaluate('''({target,other})=>document.querySelector('.attachment-upload-button__download').addEventListener('click',event=>{
      event.stopPropagation();window.downloads++;if(other)window.open('about:blank');window.open(target);
    })''',{'target':target,'other':other_popup})
    return page


@pytest.mark.parametrize('held',[PDF, PDF[:-1]+b'X'])
def test_only_exact_bytes_from_the_owned_popup_download_prove_reuse_and_its_tab_is_closed(site, held):
    page=helper(site,held=held);proof=proof_for(page,site.resume)
    try:
        if held==PDF:
            assert proof.prepare() and proof.reused_existing
            assert proof.method=='current owned attachment download bytes'
        else:
            with pytest.raises(ValueError,match='bytes differ'):proof.prepare()
            assert not proof.reused_existing
        assert page.context.pages==[page]
        assert page.evaluate('window.downloads===1 && window.removed===0 && !window.sent')
    finally:proof.close()


def test_observed_empty_hidden_chat_controls_do_not_invalidate_the_own_download(site):
    page=helper(site,extra='<div hidden><textarea id="oda-chat-user-text-input" role=combobox></textarea>'
                           '<input type=file style="display:none"></div>')
    proof=proof_for(page,site.resume)
    try:
        assert proof.prepare() and proof.reused_existing
        assert page.context.pages==[page]
        assert page.evaluate('window.downloads===1 && window.removed===0 && !window.sent')
    finally:proof.close()


@pytest.mark.parametrize('kwargs',[
    {'target':'https://other.vendor.com/en/downloader'},
    {'target':ORIGIN+'/another-site/downloader'},
    {'extra':'<label>Password<input type=password></label>'},
    {'extra':'<form><label>Application answer<input></label></form>'},
    {'extra':'<input type=password hidden>'},
    {'extra':'<input autocomplete=one-time-code hidden>'},
    {'extra':'<input required hidden>'},
    {'extra':'<textarea form=missing hidden></textarea>'},
    {'extra':'<input value="prior user data" hidden>'},
    {'extra':'<input id=held type=file hidden><script>const files=new DataTransfer();files.items.add(new File(["x"],"private.pdf"));held.files=files.files;</script>'},
    {'extra':'<iframe src="https://newassets.hcaptcha.com/captcha/v1/fixture/hcaptcha.html" style="width:350px;height:350px"></iframe>'},
    {'other_popup':True},
    {'twice':True},
    {'delayed':True},
    {'name':'another.pdf'},
])
def test_other_origin_namespace_form_extra_window_duplicate_or_filename_never_proves_reuse(site, kwargs):
    page=helper(site,**kwargs);proof=proof_for(page,site.resume)
    try:
        with pytest.raises(ValueError,match='nothing was removed'):proof.prepare()
        assert not proof.reused_existing and not proof.verify()
        assert page.evaluate('window.downloads===1 && window.removed===0 && !window.sent')
        if 'target' in kwargs or kwargs.get('extra') or kwargs.get('other_popup'):
            assert len(page.context.pages)>1  # unknown, editable or unrelated windows are left untouched
    finally:proof.close()


def test_data_url_from_the_parent_without_the_observed_owned_helper_is_not_newly_accepted(site):
    page=site.show()
    page.evaluate('''data=>document.querySelector('.attachment-upload-button__download').addEventListener('click',event=>{
      event.stopPropagation();window.downloads++;const a=document.createElement('a');a.download='resume.pdf';a.href=data;
      document.body.append(a);a.click();
    })''','data:text/plain;base64,'+base64.b64encode(PDF).decode())
    proof=proof_for(page,site.resume)
    try:
        with pytest.raises(ValueError,match='own origin'):proof.prepare()
        assert not proof.reused_existing and page.evaluate('window.removed===0 && !window.sent')
    finally:proof.close()


def test_attached_browser_policy_can_refuse_the_owned_helper(site):
    page=helper(site)
    def policy(target):
        if target is not page:raise RuntimeError('fixture scope forbids another tab')
    page.context.jobagent_policy=policy
    proof=proof_for(page,site.resume)
    try:
        with pytest.raises(ValueError,match='nothing was removed'):proof.prepare()
        assert not proof.reused_existing and page.context.pages==[page]
        assert page.evaluate('window.removed===0 && !window.sent')
    finally:proof.close()


def test_unknown_helper_inspection_error_is_not_treated_as_an_expected_blank_helper(site, monkeypatch):
    from jobagent.tools import challenge
    page=helper(site)
    detect=challenge.detect
    monkeypatch.setattr(challenge,'detect',lambda target,*a,**kw:
        detect(target,*a,**kw) if target is page else challenge.Challenge('unknown',ORIGIN,'Page inspection failed'))
    proof=proof_for(page,site.resume)
    try:
        with pytest.raises(ValueError,match='nothing was removed'):proof.prepare()
        assert not proof.reused_existing and len(page.context.pages)==2
        assert page.evaluate('window.removed===0 && !window.sent')
    finally:proof.close()
