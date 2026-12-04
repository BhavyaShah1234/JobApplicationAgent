"""A known draft can start after the Edit watcher has closed but before the next field is entered."""
import json
from types import SimpleNamespace

from jobagent.filling import oracle_record_writer as W
from test_oracle_record_controller import URL, browser  # noqa: F401
from test_oracle_draft_writer import BODY, PATH, run, with_draft  # noqa: F401


def test_a_pending_known_draft_after_edit_is_awaited_before_typing(run,monkeypatch):  # noqa: F811
    native=W._Write.own_edit
    injected=[]
    waits=[]
    def edit(self,*args,**kwargs):
        editor,halt=native(self,*args,**kwargs)
        if self.phase=='edit' and not injected:
            req=SimpleNamespace(url=URL.split('/en/')[0]+PATH,method='PATCH',resource_type='fetch',headers={},post_data=BODY)
            self.seen(req);self.answered(SimpleNamespace(request=req,status=200));injected.append(req)
            assert self.requests[-1].get('classification')=='application_draft'
            native_wait=self.page.wait_for_timeout
            def wait(ms):
                waits.append(ms);self.finished(req)
                return native_wait(ms)
            monkeypatch.setattr(self.page,'wait_for_timeout',wait)
        return editor,halt
    monkeypatch.setattr(W._Write,'own_edit',edit)
    # Prevent the fixture's own input-triggered draft: the deterministic event
    # above represents the interval after Edit's watcher and before the field.
    html=with_draft('typing').replace("e.target.name==='major'","false")
    result,page=run(html)
    assert injected and waits
    assert result['state']=='saved_reopen_matched_editor_open',result
    assert result['presses']['save']==1 and result['server']=='validation_passed'
