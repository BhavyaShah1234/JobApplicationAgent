"""Captured SDK year-only summaries require full, unchanged saved-editor readback."""
import pytest

from jobagent.filling.facts import compile_facts
from jobagent.filling.planned import PlannedFiller, read_view
from jobagent.filling.sdk_cards import summary_matches
from jobagent.filling.sdk_records import SdkRecords
from test_sdk_records import PAGE, ROLES, DEGREES, applicant, state
from test_filling_strategy import world  # noqa: F401


AUDIT_JS = r'''
window.edits={experience:0,education:0};
function summary(e,row){
 const year=s=>s==='Present'?s:(s.match(/\b\d{4}\b/)||[''])[0];
 const esc=s=>(s||'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;');
 const first=e==='experience'?'title':'institution';
 const vals=e==='experience'?{title:row.title,company:row.company,description:row.description}:
   {institution:row.school,major:row.field,degree:row.degree,description:row.description};
 const period=year(row.start)+' - '+year(row.end);
 return `<div data-test=${e}-entry><div data-test=${e}-entry-is-edit-enabled><div class=entry-details>`+
   Object.entries(vals).map(([k,v])=>`<p data-test=${e}-entry-${k}>${esc(v)}${k===first?` <span data-test=${e}-entry-date>${period}</span>`:''}</p>`).join(' ')+
   `</div><spl-button data-test=${e}-entry-edit splarialabel="Edit ${e} record"></spl-button>`+
   `<spl-button data-test=${e}-entry-delete></spl-button></div></div>`;
}
function bindSaved(e,done,row){
 done.querySelector(`[data-test=${e}-entry-edit]`).onclick=()=>{
   window.edits[e]++;const marker=document.createComment('saved-card');done.replaceWith(marker);
   const count=window.adds[e];open(e);window.adds[e]=count;
   const list=marker.parentElement,editor=list.lastElementChild;marker.before(editor);
   const sel={title:'[data-test=job-title-autocomplete]',company:'[data-test=company-autocomplete]',school:'[data-test=institution-autocomplete]',
     field:'[data-test=education-major] spl-input',degree:'[data-test=education-degree] spl-input',description:'spl-textarea',
     location:'[data-test$=form-location] spl-autocomplete',start:'[data-test$=date-from] spl-date-field',end:'[data-test$=date-to] spl-date-field'};
   for(const [role,value] of Object.entries(row)){const c=control(editor.querySelector(sel[role]));if(c)c.value=value==='Present'?'':value;}
   const box=editor.querySelector('spl-checkbox').shadowRoot.querySelector('input');box.checked=row.end==='Present';box.dispatchEvent(new Event('change'));
   if(window.auditBadMonth&&e==='education')control(editor.querySelector(sel.start)).value='Jan 2024';
   const cancel=editor.querySelector(`[data-test=${e}-cancel] spl-button`);
   if(window.auditSubmitCancel)cancel.shadowRoot.querySelector('button').type='submit';
   cancel.addEventListener('click',()=>{
     if(window.auditChangesSummary)done.querySelector(`[data-test=${e}-entry-description]`).textContent='Changed during inspection';
     marker.replaceWith(done);
   });
 };
}
window.seedSaved=(e,row)=>{const node=document.createElement('oc-'+e+'-entry');node.innerHTML=summary(e,row);bindSaved(e,node,row);
  document.querySelector('oc-'+e+' > div > div:last-child').appendChild(node);};
'''


def setup(world):
    """Use captured named summary parts and local Edit/Cancel behavior with fixture data."""
    page=PAGE.replace("section('experience');section('education');",AUDIT_JS+"\nsection('experience');section('education');")
    page=page.replace("const body='<div data-test=standin-saved-entry><p>STAND-IN saved entry, not captured SAP '+(row.company||row.school)+'</p></div>';",
                      'const body=summary(e,row);')
    page=page.replace('done.innerHTML=body;entry.replaceWith(done);','done.innerHTML=body;bindSaved(e,done,row);entry.replaceWith(done);')
    world.setup(page.replace('__MODE__','ok'));world.page.goto('https://fixture.test/apply')


def fill(world, *, roles=None, degrees=None):
    """Run the production controller and mapper without an injected saved-card reader."""
    facts=compile_facts(applicant(roles=ROLES[:1] if roles is None else roles,degrees=DEGREES[:1] if degrees is None else degrees),'','2026-12-02')
    filler=PlannedFiller(facts,lambda questions:{})
    filler.sdk=SdkRecords(timeout_s=3,settle_s=0.15)
    result=filler.fill(world.page,max_rounds=12,advance_pages=False)
    return filler,result,facts


def test_saved_year_summary_is_only_a_candidate_not_month_evidence(world):
    setup(world)
    row={'title':ROLES[0]['title'],'company':ROLES[0]['company'],'start':'Mar 2024','end':'Present','description':ROLES[0]['description'],'location':''}
    world.page.evaluate('r=>seedSaved("experience",r)',row)
    view=read_view(world.page);info=view.sdk[0]
    assert len(info['cards'])==1 and info['cards'][0]['known'] and info['cards'][0]['edit_safe']
    assert info['cards'][0]['summary']['date']=='2024 - Present'
    assert SdkRecords().audits.cards((0,info['key']),info) is None
    assert summary_matches('experience',info['cards'][0]['summary'],{'title':row['title'],'company':row['company'],
        'start':'03/2024','end':'','current':'checked','description':row['description']})
    assert state(world)['saves']=={'experience':0,'education':0}


def test_native_controller_saves_then_reopens_and_reads_full_months_without_duplicate_records(world):
    setup(world);filler,result,facts=fill(world)
    assert result['state']=='page_complete',result['blockers']
    counts=state(world)
    assert counts['adds']==counts['saves']=={'experience':1,'education':1}
    assert world.page.evaluate('window.edits')=={'experience':1,'education':1}
    assert counts['cancelled']==2 and not counts['sent'] and not counts['next']
    rows,blockers=filler.sdk.report_rows(filler.step,read_view(world.page),facts,1)
    assert not blockers
    august=[r for r in rows if r['label']=='Start Date' and r['section'].startswith('Education')]
    assert len(august)==1 and august[0]['answer']=='08/2024' and august[0]['readback']=='Aug 2024'
    assert 'Edit' in august[0]['collection_receipt']['evidence']


def test_saved_same_year_wrong_month_is_detected_and_inspection_does_not_save_over_it(world):
    setup(world);world.page.evaluate('window.auditBadMonth=true')
    _,result,_=fill(world)
    assert result['state']=='blocked'
    assert any('saved editor component does not match' in b for b in result['blockers'])
    assert state(world)['saves']=={'experience':1,'education':1}  # no second Save during inspection
    assert state(world)['cancelled']==2 and not state(world)['sent']


def test_restarted_filler_adopts_saved_records_without_adding_or_saving_again(world):
    setup(world);_,first,_=fill(world);assert first['state']=='page_complete'
    filler,result,facts=fill(world)
    assert result['state']=='page_complete',result['blockers']
    assert state(world)['adds']==state(world)['saves']=={'experience':1,'education':1}
    assert world.page.evaluate('window.edits')=={'experience':2,'education':2}
    rows,blockers=filler.sdk.report_rows(filler.step,read_view(world.page),facts,1)
    assert rows and not blockers
    # A changed summary cannot inherit the prior full-date audit.
    world.page.locator('[data-test=education-entry-major]').evaluate("e=>e.textContent='Different subject'")
    assert filler.sdk.report_rows(filler.step,read_view(world.page),facts,1)[1]


@pytest.mark.parametrize('part', ['title','date','company','description','unknown_control','hidden_value','stray_text'])
def test_unknown_saved_summary_is_not_opened_or_adopted(world,part):
    setup(world)
    row={'title':ROLES[0]['title'],'company':ROLES[0]['company'],'start':'Mar 2024','end':'Present','description':ROLES[0]['description']}
    world.page.evaluate('r=>seedSaved("experience",r)',row)
    if part in ['unknown_control','hidden_value','stray_text']:
        markup={'unknown_control':'<spl-input></spl-input>','hidden_value':'<span data-value="stored"></span>',
                'stray_text':'<span>Unmapped stored text</span>'}[part]
        world.page.locator('oc-experience-entry').evaluate('(e,html)=>e.insertAdjacentHTML("beforeend",html)',markup)
    else:world.page.locator('[data-test=experience-entry-'+part+']').evaluate('e=>e.remove()')
    _,result,_=fill(world,degrees=[])
    assert result['state']=='blocked' and world.page.evaluate('window.edits.experience')==0
    assert state(world)['adds']['experience']==0 and state(world)['saves']['experience']==0


@pytest.mark.parametrize('flag,reason', [('auditSubmitCancel','no owned local Cancel'),
                                       ('auditChangesSummary','saved cards changed')])
def test_inspection_does_not_accept_changed_cards_or_click_a_submitter(world,flag,reason):
    setup(world)
    row={'title':ROLES[0]['title'],'company':ROLES[0]['company'],'start':'Mar 2024','end':'Present','description':ROLES[0]['description']}
    world.page.evaluate('([flag,row])=>{window[flag]=true;seedSaved("experience",row);}',[flag,row])
    _,result,_=fill(world,degrees=[])
    assert result['state']=='blocked' and any(reason in b for b in result['blockers'])
    assert state(world)['adds']['experience']==0 and state(world)['saves']['experience']==0
    assert not state(world)['sent']


def test_reopened_location_cannot_change_the_source_state(world):
    setup(world)
    row={'title':ROLES[0]['title'],'company':ROLES[0]['company'],'start':'Mar 2024','end':'Present',
         'description':ROLES[0]['description'],'location':'Tempe, CA, US'}
    world.page.evaluate('r=>seedSaved("experience",r)',row)
    _,result,_=fill(world,degrees=[])
    assert result['state']=='blocked' and any('does not match' in b for b in result['blockers'])
    assert state(world)['saves']['experience']==0 and state(world)['cancelled']==1


def test_changed_edit_dispatch_preserves_its_specific_blocker_and_does_not_retry(world,monkeypatch):
    from jobagent.filling import sdk_records
    from jobagent.tools import forms
    setup(world)
    row={'title':ROLES[0]['title'],'company':ROLES[0]['company'],'start':'Mar 2024','end':'Present','description':ROLES[0]['description']}
    world.page.evaluate('r=>seedSaved("experience",r)',row)
    attempts=[]
    def changed(*args):
        attempts.append(True)
        raise forms.FillError('The owned Edit changed')
    monkeypatch.setattr(sdk_records,'edit_target',changed)
    _,result,_=fill(world,degrees=[])
    assert result['state']=='blocked' and any('inspection could not open' in b for b in result['blockers'])
    assert len(attempts)==1 and world.page.evaluate('window.edits.experience')==0
    assert state(world)['adds']['experience']==state(world)['saves']['experience']==0


def test_reader_retires_edit_marker_when_card_layout_changes(world):
    setup(world)
    row={'title':ROLES[0]['title'],'company':ROLES[0]['company'],'start':'Mar 2024','end':'Present','description':ROLES[0]['description']}
    world.page.evaluate('r=>seedSaved("experience",r)',row)
    assert read_view(world.page).sdk[0]['cards'][0]['edit_safe']
    world.page.locator('[data-test=experience-entry-date]').evaluate('e=>e.remove()')
    assert not read_view(world.page).sdk[0]['cards'][0]['edit_safe']
    assert world.page.locator('[data-jf-sdk-edit]').count()==0


def test_verified_closed_degree_is_retained_when_another_editor_is_interrupted(world):
    setup(world);filler,result,facts=fill(world)
    assert result['state']=='page_complete'
    world.page.evaluate('open("education")')
    rows,blockers=filler.sdk.report_rows(filler.step,read_view(world.page),facts,1)
    assert any('inline editor is still open' in b for b in blockers)
    school=[r for r in rows if r['section'].startswith('Education') and r['label']=='School']
    assert len(school)==1 and school[0]['verified'] and school[0]['readback']==DEGREES[0]['school'][0]


@pytest.mark.parametrize('target',['host','native'])
def test_edit_disabled_after_capture_is_refused_before_clicking(world,target):
    from jobagent.filling.sdk_cards import edit_target
    from jobagent.tools import forms
    setup(world)
    row={'title':ROLES[0]['title'],'company':ROLES[0]['company'],'start':'Mar 2024','end':'Present','description':ROLES[0]['description']}
    world.page.evaluate('r=>seedSaved("experience",r)',row)
    view=read_view(world.page);info=view.sdk[0];card=info['cards'][0]
    world.page.locator('[data-test=experience-entry-edit]').evaluate('(h,target)=>(target==="host"?h:h.shadowRoot.querySelector("button")).setAttribute("aria-disabled","true")',target)
    with pytest.raises(forms.FillError,match='changed'):
        edit_target(view,info,card)
    assert not read_view(world.page).sdk[0]['cards'][0]['edit_enabled']
    assert world.page.evaluate('window.edits.experience')==0
