"""Source intent stays bound to the owned Add through keyboard dispatch."""
import pytest
from test_oracle_education_create import portal, run  # noqa: F401
from test_oracle_record_controller import browser  # noqa: F401


@pytest.mark.parametrize('change',['move_section','duplicate_add','lose_hold'])
def test_an_add_changed_after_preflight_is_never_dispatched(run,change):
    script=r'''<script>window.changedAdd=false;document.addEventListener('keydown',e=>{
      const button=document.activeElement;
      if(e.key!=='Enter'||!button.matches('button.apply-flow-profile-item-tile__new-tile'))return;
      window.changedAdd=true;const change=__CHANGE__;
      if(change==='move_section'){
        const block=document.createElement('apply-flow-block');block.id='moved-section';
        const holder=document.createElement('div');holder.className='standard-apply-flow-profile-item';
        block.append(holder);button.closest('form').append(block);holder.append(button.parentElement);
      }else if(change==='duplicate_add')button.parentElement.append(button.cloneNode(true));
      else delete window.__jobagentWriteGuard;
    },true);</script>'''
    import json
    result,page,path=run(portal()+script.replace('__CHANGE__',json.dumps(change)))
    assert page.evaluate('changedAdd') and path.exists()
    assert not page.evaluate('window.adds||0'),result
    assert result['presses']['save']==0
