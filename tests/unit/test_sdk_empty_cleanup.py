"""A complete sourced SDK history must not stay blocked by invalid empty rows."""
import pytest

from jobagent.filling.facts import compile_facts
from jobagent.filling.planned import PlannedFiller,read_view
from jobagent.filling.sdk_cards import empty_delete_target
from jobagent.filling.sdk_records import SdkRecords
from jobagent.tools import forms
from test_filling_strategy import world  # noqa: F401
from test_sdk_records import ROLES,DEGREES,applicant,add_captured_empty_template,state
from test_sdk_saved_cards import setup


def seed_sources(world):
    """Saved fixture records whose exact identities/months match the supplied source facts."""
    setup(world)
    work={'title':ROLES[0]['title'],'company':ROLES[0]['company'],'start':'Mar 2024','end':'Present',
          'location':'Tempe, AZ, US','description':ROLES[0]['description']}
    degree={'school':DEGREES[0]['school'][0],'field':DEGREES[0]['field'][0],'degree':DEGREES[0]['degree'][0],
            'start':'Aug 2024','end':'May 2026','description':'','location':''}
    world.page.evaluate('([w,d])=>{seedSaved("experience",w);seedSaved("education",d);window.emptyDeletes=[];}',[work,degree])


def empty_row(world,entity,mode='ok'):
    """Insert the captured empty structure with its actual local Delete name and validation error."""
    add_captured_empty_template(world.page,entity)
    world.page.evaluate(r'''([entity,mode])=>{
      const section=document.querySelector('oc-'+entity),entry=section.querySelector(':scope > div > div:last-child').lastElementChild;
      entry.setAttribute('data-fixture-empty','');
      const host=entry.querySelector('spl-button[data-test='+entity+'-entry-delete]');
      host.setAttribute('splarialabel','Delete '+entity+' , ,');
      section.querySelector('oc-validation-summary ul').innerHTML='<li>Please provide at least one entry</li>';
      host.onclick=()=>{
        window.emptyDeletes.push(entity);
        if(mode==='noeffect')return;
        if(mode==='submit'){
          const event=new Event('submit',{bubbles:true,cancelable:true});document.dispatchEvent(event);
          window.cleanupSubmitPrevented=event.defaultPrevented;return;
        }
        if(mode==='wrongrow'){entry.parentElement.querySelector('oc-'+entity+'-entry:not([data-fixture-empty])').remove();return;}
        entry.remove();section.querySelector('oc-validation-summary ul').replaceChildren();
      };
    }''',[entity,mode])


def run(world):
    facts=compile_facts(applicant(roles=ROLES[:1],degrees=DEGREES[:1]),'','2026-12-02')
    filler=PlannedFiller(facts,lambda q:{})
    filler.sdk=SdkRecords(timeout_s=3,settle_s=0.15)
    return filler,filler.fill(world.page,max_rounds=12,advance_pages=False),facts


def test_only_invalid_empty_rows_are_removed_and_full_saved_dates_are_read_again(world):
    seed_sources(world)
    for entity in ['experience','education']:empty_row(world,entity)
    filler,result,facts=run(world)
    assert result['state']=='page_complete',result['blockers']
    assert world.page.evaluate('window.emptyDeletes')==['experience','education']
    assert world.page.evaluate('window.edits')=={'experience':2,'education':2}
    assert state(world)['adds']==state(world)['saves']=={'experience':0,'education':0}
    assert not state(world)['sent'] and not state(world)['next']
    view=read_view(world.page)
    assert [len(i['saved']) for i in view.sdk]==[1,1] and all(i['empty_entries']==0 for i in view.sdk)
    rows,blockers=filler.sdk.report_rows(filler.step,view,facts,1)
    assert rows and not blockers and all(r['verified'] for r in rows)
    assert len([e for e in result['events'] if e['event']=='sdk_empty_entry_removed'])==2


def test_validation_expanded_blank_editors_are_cancelled_without_touching_the_saved_records(world):
    seed_sources(world)
    world.page.evaluate('open("experience");open("education")')
    _,result,_=run(world)
    assert result['state']=='page_complete',result['blockers']
    assert len([e for e in result['events'] if e['event']=='sdk_empty_validation_editor_cancelled'])==2
    assert state(world)['saves']=={'experience':0,'education':0}
    assert world.page.evaluate('window.emptyDeletes')==[]
    assert [len(i['saved']) for i in read_view(world.page).sdk]==[1,1]


def test_cleanup_finishes_only_the_initial_empty_set_if_validation_clears_early(world):
    seed_sources(world)
    empty_row(world,'experience');empty_row(world,'experience')
    _,result,_=run(world)
    assert result['state']=='page_complete',result['blockers']
    assert world.page.evaluate('window.emptyDeletes')==['experience','experience']
    assert read_view(world.page).sdk[0]['empty_entries']==0


def test_unbound_editor_with_any_entered_value_is_never_cancelled(world):
    seed_sources(world)
    world.page.evaluate('open("experience");control(document.querySelector("oc-experience-edit-form spl-autocomplete")).value="User-entered record"')
    _,result,_=run(world)
    assert result['state']=='blocked'
    assert state(world)['cancelled']==0 and world.page.evaluate('window.emptyDeletes')==[]
    assert world.page.locator('oc-experience-edit-form input').first.input_value()=='User-entered record'


@pytest.mark.parametrize('mode',['noeffect','wrongrow','submit'])
def test_unknown_deletion_effect_is_blocked_after_one_attempt(world,mode):
    seed_sources(world);empty_row(world,'experience',mode)
    _,result,_=run(world)
    assert result['state']=='blocked'
    assert world.page.evaluate('window.emptyDeletes')==['experience']
    assert state(world)['saves']=={'experience':0,'education':0} and not state(world)['sent']
    if mode=='submit':assert world.page.evaluate('window.cleanupSubmitPrevented') is True


@pytest.mark.parametrize('change',['text','hidden','submit','moved'])
def test_empty_row_and_action_are_rechecked_at_dispatch(world,change):
    seed_sources(world);empty_row(world,'experience')
    view=read_view(world.page);info=view.sdk[0];card=info['empty_cards'][0]
    world.page.locator('[data-fixture-empty]').evaluate(r'''(e,change)=>{
      if(change==='text')e.querySelector('[data-test=experience-entry-title]').textContent='A saved title';
      if(change==='hidden')e.insertAdjacentHTML('beforeend','<input type=hidden value="existing-data">');
      if(change==='submit')e.querySelector('spl-button[data-test=experience-entry-delete]').shadowRoot.querySelector('button').type='submit';
      if(change==='moved')document.body.appendChild(e);
    }''',change)
    with pytest.raises(forms.FillError,match='changed'):
        empty_delete_target(view,info,card)
    assert world.page.evaluate('window.emptyDeletes')==[]


def test_data_arriving_between_action_validation_and_mouse_delivery_cancels_deletion(world,monkeypatch):
    from jobagent.filling import sdk_records
    seed_sources(world);empty_row(world,'experience')
    native=sdk_records.empty_delete_target
    def after_validation(*args):
        target=native(*args)
        world.page.mouse.move(0,0)
        target.evaluate('''e=>e.addEventListener('pointerover',()=>{
          e.getRootNode().host.closest('oc-experience-entry').querySelector('[data-test=experience-entry-title]').textContent='New data arrived';
        },{once:true})''')
        return target
    monkeypatch.setattr(sdk_records,'empty_delete_target',after_validation)
    _,result,_=run(world)
    assert result['state']=='blocked' and any('changed before the click' in b for b in result['blockers'])
    assert world.page.evaluate('window.emptyDeletes')==[]
    assert world.page.locator('[data-fixture-empty]').inner_text().strip()=='New data arrived'
