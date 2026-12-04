"""Source intent must stay bound to its original Add, section, form and transaction guard until dispatch."""
import pytest
from playwright.sync_api import ElementHandle

from test_oracle_education_create import portal, run  # noqa: F401
from test_oracle_record_controller import browser  # noqa: F401


@pytest.mark.parametrize('change', ['move_section','duplicate_add','lose_hold'])
def test_an_add_changed_after_preflight_is_never_dispatched(run,monkeypatch,change):  # noqa: F811
    native=ElementHandle.click
    changed=False
    def click(control,*args,**kwargs):
        nonlocal changed
        if not changed and control.evaluate("e=>e.matches('button.apply-flow-profile-item-tile__new-tile')"):
            changed=True
            control.evaluate('''(button,change)=>{
              if(change==='move_section'){
                const block=document.createElement('apply-flow-block');block.id='moved-section';
                const holder=document.createElement('div');holder.className='standard-apply-flow-profile-item';
                block.append(holder);button.closest('form').append(block);holder.append(button.parentElement);
              } else if(change==='duplicate_add')button.parentElement.append(button.cloneNode(true));
              else delete window.__jobagentWriteGuard;
            }''',change)
        return native(control,*args,**kwargs)
    monkeypatch.setattr(ElementHandle,'click',click)
    result,page,path=run(portal())
    assert changed and path.exists()
    assert not page.evaluate('window.adds||0'),result
    assert result['presses']['save']==0
