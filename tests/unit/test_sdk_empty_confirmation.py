"""Deleting an invalid empty SDK row asks for confirmation: only the owned dialog's Yes may complete it.

Captured natively (read-only; outputs/verification/portal-queue-completion-20261202/sap-empty-dialog/): the global
spl-dialog wrapper with its title, prompt and two slotted spl-button actions (No secondary, Yes primary), and the dialog's
shadow shape (role=dialog, aria-modal, aria-label, title slot fallback, default slot, footer slot). The dialog host and
role element have no box of their own; the native buttons are visible. SYNTHETIC here: styles, every click handler, the
"Education" title, the corrupted variants and all record data.
"""
import pytest

from jobagent.filling.facts import compile_facts
from jobagent.filling.planned import PlannedFiller, read_view
from jobagent.filling.sdk_records import SdkRecords
from test_filling_strategy import world  # noqa: F401  (real Chrome fixture)
from test_sdk_empty_cleanup import empty_row, run, seed_sources
from test_sdk_records import DEGREES, ROLES, applicant, state

PROMPT = 'Would you like to delete this entry?'

DIALOG_JS = r'''prompt=>{
  window.dialogLog=[];window.filledDeletes=0;window.editsAtYes=null;
  // a saved (filled) record's Delete must never be pressed
  document.addEventListener('click',e=>{
    const host=e.composedPath().find(n=>n.matches?.('spl-button[data-test$=-entry-delete]'));
    if(host&&!host.closest('[data-fixture-empty]'))window.filledDeletes++;
  },true);
  const style=document.createElement('style');
  style.textContent='spl-dialog{display:contents}'+
    '.spl-dialog-base-container{position:fixed;inset:0;z-index:1000;background:rgba(0,0,0,.3);display:flex;'+
    'align-items:flex-end;justify-content:flex-end}.spl-dialog-container{background:white;width:600px;padding:12px}';
  document.head.appendChild(style);
  customElements.define('spl-dialog',class extends HTMLElement{connectedCallback(){
    if(this.shadowRoot)return;const r=this.attachShadow({mode:'open'}),title=this.getAttribute('title');
    r.innerHTML=`<style>[role=dialog],spl-global-overlay{display:contents}</style>
      <div role="dialog" aria-modal="true" title="" class="c-spl-dialog-master" aria-label="${title}">
       <spl-global-overlay clickbehaviour="None" backdropvisible="">
        <div id="spl-dialog-container" tabindex="0" class="c-spl-dialog">
         <header class="c-spl-dialog-header c-spl-dialog-header-rich" id="spl-dialog-header_0">
          <slot name="header-prefix"></slot>
          <div><slot name="title"><spl-typography-title variant="t2" level="h1" class="c-spl-dialog-header--title">${title}</spl-typography-title></slot></div>
          <slot name="header-suffix"></slot></header>
         <section class="c-spl-dialog-content"><spl-typography-body variant="b1" class="c-spl-dialog-header--body"><slot></slot></spl-typography-body></section>
         <footer class="c-spl-dialog-footer"><slot name="footer"></slot></footer>
        </div></spl-global-overlay></div>`;
  }});
  // captured light DOM, appended to the body, outside both SDK sections; No only closes, Yes does what `onYes` says
  window.openConfirm=({owner,title='Experience',text=prompt,onYes=()=>{},onNo=()=>{}})=>{
    const base=document.createElement('div');base.className='spl-dialog-base-container';
    base.innerHTML=`<div class="spl-dialog-container" id="spl-dialog-0" ng-version="21.2.26"><spl-dialog width="600px" title="${title}" bodycontent="" maxwidth="60vw" height="" maxheight="80vh" open headerid="spl-dialog-header_0"><p class="spl-text-lg">${text}</p><div slot="footer" class="spl-flex flex-row spl-justify-end"><spl-button type="secondary" stretch="no"> No </spl-button><spl-button type="primary" stretch="no"> Yes </spl-button></div></spl-dialog></div>`;
    document.body.appendChild(base);
    const [no,yes]=base.querySelectorAll('spl-button');
    no.onclick=()=>{window.dialogLog.push('No:'+owner);base.remove();onNo();};
    yes.onclick=()=>{window.dialogLog.push('Yes:'+owner);window.editsAtYes={...window.edits};onYes(base);};
    return base;
  };
  // a confirmation left over from earlier: nothing says which row its Yes would remove, here it destroys a saved record
  window.openStale=(reappears=false)=>openConfirm({owner:'stale',
    onYes:base=>{document.querySelector('oc-experience-entry:not([data-fixture-empty])').remove();base.remove();},
    onNo:()=>{if(reappears)openStale(true);}});
}'''

# The empty row's Delete keeps the row and only opens the confirmation; `mode` corrupts that owned dialog after Delete.
OWNED_DELETE_JS = r'''([entity,mode])=>{
  const section=document.querySelector('oc-'+entity),entry=section.querySelector('[data-fixture-empty]');
  entry.querySelector('spl-button[data-test='+entity+'-entry-delete]').onclick=()=>{
    window.emptyDeletes.push(entity);window.dialogLog.push('Delete:'+entity);
    const options={owner:entity,title:entity[0].toUpperCase()+entity.slice(1),onYes:base=>{
      if(mode==='noeffect')return;
      entry.remove();section.querySelector('oc-validation-summary ul').replaceChildren();base.remove();
    }};
    if(mode==='wrong_prompt')options.text='Would you like to delete all entries?';
    if(mode==='wrong_title')options.title='Application';
    const base=openConfirm(options),yes=base.querySelectorAll('spl-button')[1];
    if(mode==='extra_button'){
      const more=document.createElement('spl-button');more.textContent=' Delete all ';
      more.onclick=()=>window.dialogLog.push('Extra:'+entity);yes.after(more);
    }
    if(mode==='submit_yes')yes.shadowRoot.querySelector('button').type='submit';
    if(mode==='data_on_yes')yes.shadowRoot.querySelector('button').addEventListener('pointerover',()=>{
      entry.querySelector('[data-test='+entity+'-entry-title]').textContent='New data arrived';
    },{once:true});
  };
}'''


def prepare(world, *entities, mode='ok'):
    """Complete sourced saved records, plus one invalid empty row with a confirming Delete in each of `entities`."""
    seed_sources(world)
    world.page.evaluate(DIALOG_JS, PROMPT)
    for entity in entities:
        empty_row(world, entity)
        world.page.evaluate(OWNED_DELETE_JS, [entity, mode])


def log(world):
    return world.page.evaluate('window.dialogLog')


def entries(world, entity):
    return world.page.locator(f'oc-{entity}-entry').count()


def never_mutated(world):
    now = state(world)
    assert now['adds'] == now['saves'] == {'experience': 0, 'education': 0}
    assert not now['sent'] and not now['next']
    assert world.page.evaluate('window.filledDeletes') == 0


def source_facts(roles=ROLES[:1]):
    return compile_facts(applicant(roles=roles, degrees=DEGREES[:1]), '', '2026-12-02')


def test_each_owned_empty_delete_is_confirmed_once_and_saved_records_are_read_again(world):
    prepare(world, 'experience', 'education')
    filler, result, facts = run(world)
    assert result['state'] == 'page_complete', result['blockers']
    assert log(world) == ['Delete:experience', 'Yes:experience', 'Delete:education', 'Yes:education']
    assert world.page.evaluate('window.edits') == {'experience': 2, 'education': 2}
    view = read_view(world.page)
    assert [(len(i['saved']), i['empty_entries']) for i in view.sdk] == [(1, 0), (1, 0)]
    rows, blockers = filler.sdk.report_rows(filler.step, view, facts, 1)
    assert rows and not blockers and all(row['verified'] for row in rows)
    assert world.page.locator('spl-dialog').count() == 0
    never_mutated(world)


def test_a_stale_confirmation_is_declined_before_a_fresh_owned_delete_is_confirmed(world):
    prepare(world, 'experience')
    world.page.evaluate('openStale()')
    filler, result, facts = run(world)
    assert result['state'] == 'page_complete', result['blockers']
    assert log(world) == ['No:stale', 'Delete:experience', 'Yes:experience']
    view = read_view(world.page)
    assert [(len(i['saved']), i['empty_entries']) for i in view.sdk] == [(1, 0), (1, 0)]
    rows, blockers = filler.sdk.report_rows(filler.step, view, facts, 1)
    assert rows and not blockers
    never_mutated(world)


def test_a_stale_confirmation_that_returns_is_declined_only_once(world):
    prepare(world, 'experience')
    world.page.evaluate('openStale(true)')
    _, result, _ = run(world)
    assert result['state'] == 'blocked'
    assert log(world) == ['No:stale']
    assert entries(world, 'experience') == 2 and world.page.evaluate('window.emptyDeletes') == []
    assert world.page.evaluate('window.edits') == {'experience': 0, 'education': 0}
    never_mutated(world)


@pytest.mark.parametrize('mode', ['wrong_prompt', 'wrong_title', 'extra_button', 'submit_yes'])
def test_an_unrecognised_dialog_after_the_owned_delete_is_never_confirmed(world, mode):
    prepare(world, 'experience', mode=mode)
    _, result, _ = run(world)
    assert result['state'] == 'blocked'
    assert world.page.evaluate('window.emptyDeletes') == ['experience']
    assert not [item for item in log(world) if item.startswith(('Yes:', 'Extra:'))]
    assert entries(world, 'experience') == 2
    assert world.page.evaluate('window.edits.education') == 0
    never_mutated(world)


def test_data_arriving_as_the_pointer_reaches_yes_prevents_the_confirmation(world):
    prepare(world, 'experience', mode='data_on_yes')
    _, result, _ = run(world)
    assert result['state'] == 'blocked'
    assert log(world) == ['Delete:experience']
    assert entries(world, 'experience') == 2
    assert world.page.locator('[data-fixture-empty] [data-test=experience-entry-title]').inner_text() == 'New data arrived'
    assert world.page.evaluate('window.edits.education') == 0
    never_mutated(world)


def test_a_yes_without_effect_is_not_retried_and_stops_all_sdk_actions(world):
    prepare(world, 'experience', mode='noeffect')
    _, result, _ = run(world)
    assert result['state'] == 'blocked'
    assert log(world) == ['Delete:experience', 'Yes:experience']
    assert entries(world, 'experience') == 2
    assert world.page.evaluate('window.edits') == world.page.evaluate('window.editsAtYes')
    assert world.page.evaluate('window.edits.education') == 0
    never_mutated(world)


@pytest.mark.parametrize('complete', [True, False])
def test_while_a_resume_is_pending_only_a_provably_stale_confirmation_is_declined(world, complete):
    prepare(world, 'experience')
    world.page.evaluate('openStale()')
    # an additional sourced role that no card summarises leaves the source history incomplete
    filler = PlannedFiller(source_facts(ROLES[:1] if complete else ROLES), lambda questions: {})
    filler.sdk = SdkRecords(timeout_s=3, settle_s=0.15)
    live = filler.live_view_class(world.page, read_view)
    filler.sdk.step(filler, world.page, live, live.capture(), [], True)
    assert log(world) == (['No:stale'] if complete else [])
    assert world.page.locator('spl-dialog').count() == (0 if complete else 1)
    assert entries(world, 'experience') == 2 and world.page.evaluate('window.emptyDeletes') == []
    assert world.page.evaluate('window.edits') == {'experience': 0, 'education': 0}
    never_mutated(world)


def test_an_unrelated_open_dialog_receives_no_answer(world):
    prepare(world, 'experience')
    world.page.evaluate("openConfirm({owner:'unrelated',text:'Would you like to discard your application?'})")
    _, result, _ = run(world)
    assert result['state'] == 'blocked'
    assert log(world) == [] and world.page.evaluate('window.emptyDeletes') == []
    assert entries(world, 'experience') == 2 and world.page.locator('spl-dialog').count() == 1
    never_mutated(world)
