"""A timed draft during focus must finish before one freshly rebound Edit; unknown/failed writes still stop before Enter."""
import pytest
from test_oracle_record_controller import browser  # noqa: F401
from test_oracle_draft_writer import with_draft, run, BODY  # noqa: F401


def focused(data=BODY):
    html=with_draft('edit',data=data)
    return html.replace('document.addEventListener("click",e=>{ if(e.target.closest(',
                        'document.addEventListener("focusin",e=>{ if(e.target.closest(')


def test_completed_bound_draft_during_focus_rechecks_then_activates_once(run):
    html=focused();assert 'document.addEventListener("focusin"' in html
    result,page=run(html)
    assert result['state']=='saved_reopen_matched_editor_open',result
    assert result['presses']['save']==1 and page.evaluate('counts.edit')==2
    assert any(r.get('classification')=='application_draft' for r in result['requests'])


@pytest.mark.parametrize('reply',[500,'abort',None])
def test_failed_or_pending_focus_draft_never_activates_edit(run,reply):
    result,page=run(focused(),draft=reply)
    assert result['state']=='draft_failed',result
    assert page.evaluate('counts.edit')==page.evaluate('counts.save')==0


def test_unknown_write_during_focus_never_activates_edit(run):
    result,page=run(focused('{"Content":"SECRET"}'))
    assert result['state']=='stopped',result
    assert page.evaluate('counts.edit')==page.evaluate('counts.save')==0


@pytest.mark.parametrize('mode',['transient','permanent','unknown_write'])
def test_unpressed_action_is_rechecked_once_without_weakening_its_guard(run,monkeypatch,mode):
    from contextlib import contextmanager
    from jobagent.filling import oracle_record_controller as C
    original=C._Audit.guarded
    attempts=[]
    @contextmanager
    def guarded(self,phase,*args,**kwargs):
        if phase=='edit':
            attempts.append(phase)
            if len(attempts)==1 or mode=='permanent':
                if mode=='unknown_write':
                    self.page.evaluate("fetch('/unknown',{method:'POST'}).catch(()=>{})")
                    self.page.wait_for_timeout(50)
                raise C._Stop('the mapped action is no longer the authored one')
        with original(self,phase,*args,**kwargs) as guard:yield guard
    monkeypatch.setattr(C._Audit,'guarded',guarded)
    result,page=run(with_draft('edit'))
    if mode=='transient':
        assert result['state']=='saved_reopen_matched_editor_open',result
        assert page.evaluate('counts.save')==1 and page.evaluate('counts.edit')==2
    else:
        assert result['state']=='stopped',result
        assert page.evaluate('counts.edit')==page.evaluate('counts.save')==0
        assert len(attempts)==(2 if mode=='permanent' else 1)
