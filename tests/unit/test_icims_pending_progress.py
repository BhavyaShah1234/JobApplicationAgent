"""A pending profile save may outlast the normal page-change polling budget."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.tools import forms, wizard

URL='https://portal.example.test/jobs/42/role/candidate'


def document(stage=1):
    labels=['Candidate Profile','Candidate Questions','EEO','Voluntary Disclosure Forms']
    steps=''.join(f'<li id="Step_{i}" class="iCIMS_Steps_{"Current" if i==stage else "NotCurrent"}">'
        f'Step {i} of 4. {label}({"Current" if i==stage else "Incomplete"} Step)</li>'
        for i,label in enumerate(labels,1))
    return f'<ol>{steps}</ol><form method=post action="{URL}"><label>Email<input type=email value=owner@example.test></label><button id=save>Submit Profile</button></form>'


@pytest.fixture(scope='module')
def chrome():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        yield browser
        browser.close()


@pytest.mark.parametrize('case', ['delayed','active_marker','never','error','external_action','hidden','not_pending'])
def test_wait_follows_only_a_pending_profile_save_without_clicking_again(chrome,case):
    page=chrome.new_page()
    try:
        page.route('**/*',lambda r:r.fulfill(content_type='text/html',body=document()))
        page.goto(URL)
        before=wizard.state_of(page,forms.read_page(page))
        page.evaluate('''() => {
          window.posts=0;
          document.querySelector('form').onsubmit=e=>{
            e.preventDefault();window.posts++;document.querySelector('#save').disabled=true;
          };
          document.querySelector('#save').click();
        }''')
        if case=='external_action':page.locator('form').evaluate("f=>f.action='https://other.example.test/jobs/42/candidate'")
        if case=='hidden':page.locator('#save').evaluate("b=>b.style.display='none'")
        if case=='not_pending':page.locator('#save').evaluate('b=>b.disabled=false')
        if case=='error':page.evaluate("document.body.insertAdjacentHTML('afterbegin','<div role=alert>Please correct the errors below</div>')")

        class ClockedPage:
            # Advance the fixture's server response by polling ticks, not CPU time.
            ticks=0
            def __getattr__(self,name):return getattr(page,name)
            def wait_for_timeout(self,_):
                self.ticks+=1
                if (case=='delayed' and self.ticks==4) or (case=='active_marker' and self.ticks==1):
                    html=document(2)
                    if case=='delayed':html=html.replace('<label>Email','<label>Question')
                    page.evaluate('(html)=>document.body.innerHTML=html',html)

        clock=ClockedPage()
        verdict,view,after,_=wizard.wait_for_progress(clock,before,attempts=2,wait_ms=0,settle_ms=0)
        assert page.evaluate('window.posts')==1
        if case in ('delayed','active_marker'):
            assert verdict=='advanced'
            assert wizard.icims_step(page)['current']==2
        else:
            assert verdict=='same'
            assert clock.ticks<=13  # two ordinary polls + ten bounded extra polls + settle
            if case!='never':assert clock.ticks<=3
    finally:page.close()
