"""A navigation between reading and observing may retry the read, never a form action."""
from types import SimpleNamespace
import pytest
from playwright.sync_api import Error as PlaywrightError,sync_playwright
from jobagent.filling.live_view import LiveView,WATCH
from jobagent.tools import forms

@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as pw:
        b=pw.chromium.launch(channel='chrome',headless=True)
        yield b
        b.close()

@pytest.mark.parametrize('phase',['reader','watch','reset'])
def test_native_context_loss_during_capture_recaptures_only_the_new_document(browser,monkeypatch,phase):
    context=browser.new_context();page=context.new_page();native=page.main_frame.evaluate;triggered=[];reads=[]
    context.route('**/*',lambda r:r.fulfill(status=200,content_type='text/html',body=(
        '<h1>Application</h1><label>New name<input></label><button onclick="window.sent=true">Submit Application</button>' if r.request.url.endswith('/new') else
        '<h1>Consent</h1><label>Old country<select><option>United States</option></select></label>')))
    page.goto('https://careers.example.com/old')
    def move():
        triggered.append(1)
        # Real browser context-loss exception, without simulating applicant actions.
        return native("() => {location.replace('/new');return new Promise(()=>{});}")
    def evaluate(expression,*args,**kwargs):
        if not triggered and ((phase=='watch' and expression==WATCH) or (phase=='reset' and 's.observer.takeRecords();s.dirty=false' in expression)):
            return move()
        return native(expression,*args,**kwargs)
    monkeypatch.setattr(page.main_frame,'evaluate',evaluate)
    def read(p):
        reads.append(1)
        if phase=='reader' and not triggered:return move()
        return forms.read_page(p)
    live=LiveView(page,read);live.catalogues['old']=('stale','complete')
    try:
        view=live.capture()
        assert len(reads)==live.reads==2 and len(triggered)==1
        assert [f.label for f in view.fields]==['New name']
        assert live.view is view and live.catalogues=={}
        assert not page.evaluate('!!window.sent')
        assert not live.changed()
    finally:context.close()

@pytest.mark.parametrize('failure',[ 'Execution context was destroyed, most likely because of a navigation', 'Cannot find context with specified id'])
def test_continuous_navigation_is_bounded_and_discards_the_stale_view(failure):
    waits=[];calls=[]
    def read(_):
        calls.append(1)
        raise PlaywrightError(failure)
    page=SimpleNamespace(wait_for_timeout=waits.append)
    live=LiveView(page,read);live.view=object();live.catalogues['old']=(['Old'],'complete')
    with pytest.raises(PlaywrightError,match=failure):live.capture()
    assert len(calls)==live.reads==3 and waits==[100,100]
    assert live.view is None and live.catalogues=={}

@pytest.mark.parametrize('failure',['Target page, context or browser has been closed','SyntaxError: invalid script','Frame was detached'])
def test_other_errors_are_not_retried_or_hidden(failure):
    calls=[]
    def read(_):calls.append(1);raise PlaywrightError(failure)
    live=LiveView(SimpleNamespace(wait_for_timeout=lambda _:pytest.fail('No retry of this error')),read)
    with pytest.raises(PlaywrightError,match=failure):live.capture()
    assert len(calls)==live.reads==1 and live.view is None
