"""The account model must stop seeing application questions after real code entry."""
from datetime import datetime,UTC,timedelta
from types import SimpleNamespace
import json
import pytest
from playwright.sync_api import sync_playwright
from jobagent.tools import portal_agent as PA
from test_deferred_verification_receipt import EpochImap
from test_inbox_privacy import make,vendor_mail
from test_split_email_code import code_page,CODE

ORIGIN='https://careers.vendor.com'
PREFIX='/en/sites/jobsearch/job/346620/apply/'
ENTRY=ORIGIN+PREFIX+'email'
SECTION=ORIGIN+PREFIX+'section/1'
EMAIL='agent@gmail.com'
PROFILE=f'''<h1>Job application form</h1><form onsubmit="window.sent=true;return false">
<label>First Name<input required></label><label>Last Name<input required></label>
<label>Email Address<input type=email value="{EMAIL}" required></label>
<label>Import your profile from resume<input type=file></label>
<label>Postal Code<input required></label><button>Next</button></form>'''

@pytest.fixture(scope='module')
def browser():
 with sync_playwright() as pw:
  b=pw.chromium.launch(channel='chrome',headless=True)
  yield b
  b.close()

@pytest.mark.parametrize('backend,target,profile,ready',[
 (ORIGIN,SECTION,PROFILE,True),
 ('https://api.vendor.com',SECTION,PROFILE,True),
 (ORIGIN,ORIGIN+'/en/sites/jobsearch/job/999999/apply/section/1',PROFILE,False),
 (ORIGIN,SECTION,code_page(),False),
])
def test_a_real_code_transition_hands_off_before_any_application_model_call(browser,tmp_path,monkeypatch,backend,target,profile,ready):
 inbox,conn=make(tmp_path,[])
 inbox._imap=EpochImap([vendor_mail('1',EMAIL,datetime.now(UTC)+timedelta(seconds=2),code=CODE)])
 context=browser.new_context();page=context.new_page();posts=[];calls=[];logs=[]
 code_url=backend+'/otp'
 html=code_page().replace("fetch('/otp'",'fetch('+json.dumps(code_url)).replace("location='/details'",'location='+json.dumps(target))
 def serve(route):
  req=route.request
  if req.method=='POST':
   posts.append(req.url)
   return route.fulfill(status=201,headers={'Access-Control-Allow-Origin':ORIGIN},body='ok')
  if req.method=='OPTIONS':
   return route.fulfill(status=204,headers={'Access-Control-Allow-Origin':ORIGIN,'Access-Control-Allow-Methods':'POST','Access-Control-Allow-Headers':'content-type'})
  return route.fulfill(status=200,content_type='text/html',body=html if req.url==ENTRY else profile)
 page.route('**/*',serve)
 original_wait=page.wait_for_timeout;page.wait_for_timeout=lambda ms:original_wait(min(ms,40))
 native_outcome=PA.verification.outcome
 monkeypatch.setattr(PA.verification,'outcome',lambda *a,**kw:native_outcome(*a,**{**kw,'settle_s':.5,'poll_s':.025}))
 monkeypatch.setattr(PA.llm,'writer',lambda *a,**kw:object())
 def model(*a,**kw):
  calls.append(1)
  if len(calls)==1:return PA.AuthAction(action='code_sent',thought='fixture code already requested')
  if len(calls)==2:
   ref=page.locator('#pin-code-1').get_attribute('data-agent-auth-ref')
   return PA.AuthAction(action='fill',frame=0,element=int(ref.rsplit(':',1)[-1]),value='{CODE}',thought='fixture enter owned code')
  if ready:pytest.fail('The account model must not be called on the application form')
  return PA.AuthAction(action='failed',thought='No bound application continuation is proven')
 monkeypatch.setattr(PA.llm,'structured_invoke',model)
 try:
  page.goto(ENTRY)
  out=PA.run(page,ENTRY,{'EMAIL':EMAIL,'PASSWORD':'fixture-shared-password'},inbox,
             SimpleNamespace(ask=lambda *a,**kw:pytest.fail('No HITL needed for this fixture')),
             'vendor.com',log=logs.append)
  assert (out['state']=='application_open') is ready,out
  assert len(calls)==(2 if ready else 3)
  assert posts==[code_url]
  assert inbox._imap.moved==[] and not out['verified_mail'] and not out['registered']
  assert CODE not in json.dumps(out) and CODE not in '\n'.join(logs)
  assert not page.evaluate('!!window.sent')
  if ready:assert page.get_by_label('Postal Code',exact=True).input_value()==''
 finally:context.close()
