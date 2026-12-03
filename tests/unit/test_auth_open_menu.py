"""Use published open account choices instead of repeatedly toggling their menu."""
import pytest
from playwright.sync_api import sync_playwright
from jobagent.tools.portal_agent import open_account_menu_choices

@pytest.mark.parametrize('toggle', [
    '<a id=trigger href=# role=menu class=dropdown-toggle>My career</a>',
    '<button id=trigger aria-expanded=true aria-controls=choices>Account</button>',
    '<button id=trigger aria-haspopup=menu aria-controls=choices>Profile</button>',
])
def test_an_open_menu_exposes_its_own_choices_without_a_click(toggle):
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        try:
            page=browser.new_page();page.set_content('<div>'+toggle+'''<div id=choices class="dropdown-menu show">
              <a href=/applications>My applications</a><a href=/profile>My profile</a>
              <a href=/signout>Sign out</a><a href=/reset>Reset password</a></div></div>''')
            assert open_account_menu_choices(page.locator('#trigger')) == ['My applications','My profile']
            assert open_account_menu_choices(page.get_by_text('My profile',exact=True)) == []
            assert page.url == 'about:blank'
        finally:browser.close()

@pytest.mark.parametrize('defect', ['closed','unrelated','ambiguous','no_account_choices'])
def test_closed_or_unattributed_menu_does_not_block_a_control(defect):
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        try:
            page=browser.new_page()
            menu='<div class=dropdown-menu'+(' hidden' if defect=='closed' else '')+'><a href=/profile>My profile</a></div>'
            if defect=='no_account_choices':menu='<div class=dropdown-menu><a href=/logout>Sign out</a></div>'
            html='<div><button id=trigger aria-haspopup=menu>Account</button>'+('' if defect=='unrelated' else menu)+(menu if defect=='ambiguous' else '')+'</div>'
            if defect=='unrelated':html+=menu
            page.set_content(html)
            assert open_account_menu_choices(page.locator('#trigger')) == []
        finally:browser.close()


def test_the_native_loop_refuses_to_close_the_menu_then_follows_the_chosen_link(monkeypatch):
    from types import SimpleNamespace
    from jobagent.tools import portal_agent as PA
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        try:
            page=browser.new_page();clicks=[]
            def serve(route):
                html=('<p>owner@example.test</p><a href=/logout>Sign out</a>' if route.request.url.endswith('/profile') else
                      '''<div><a id=trigger role=menu class=dropdown-toggle href=# onclick="event.preventDefault();window.toggles=(window.toggles||0)+1;document.getElementById('choices').hidden=!document.getElementById('choices').hidden">My career</a>
                      <div id=choices class=dropdown-menu hidden><a id=profile href=/profile>My profile</a></div></div>''')
                route.fulfill(body=html,content_type='text/html')
            page.route('**/*',serve);page.goto('https://portal.example.test/')
            page.expose_function('recordClick',lambda tag:clicks.append(tag))
            page.evaluate("document.addEventListener('click',e=>window.recordClick(e.target.id))")
            real_wait=page.wait_for_timeout;page.wait_for_timeout=lambda ms:real_wait(min(ms,10))
            monkeypatch.setattr(PA,'recent_lockout',lambda *_:None)
            monkeypatch.setattr(PA,'too_many_recent_rejections',lambda *_:None)
            monkeypatch.setattr(PA.llm,'writer',lambda *a,**kw:object())
            decisions=iter(['#trigger','#trigger','#profile',None])
            def model(*a,**kw):
                selector=next(decisions)
                if selector is None:return PA.AuthAction(action='signed_in',thought='Own account is shown')
                ref=page.locator(selector).get_attribute('data-agent-auth-ref')
                return PA.AuthAction(action='click',frame=0,element=int(ref.rsplit(':',1)[-1]),thought='fixture decision')
            monkeypatch.setattr(PA.llm,'structured_invoke',model)
            result=PA.run(page,page.url,{'EMAIL':'owner@example.test'},None,SimpleNamespace(ask=lambda *_:pytest.fail('No human needed')),
                          'portal.example.test',log=lambda _:None)
            assert result['state']=='signed_in'
            assert clicks==['trigger','profile']
            assert any('already-open account menu' in step for step in result['steps'])
        finally:browser.close()
