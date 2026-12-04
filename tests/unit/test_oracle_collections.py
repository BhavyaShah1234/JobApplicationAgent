"""Normal-flow collection policies, with counted native actions and expiring live receipts."""
import json
from types import SimpleNamespace
import pytest
from jobagent.filling import oracle_collections as O, oracle_flow as F, oracle_records, oracle_record_controller as C
from jobagent.tools import oracle_validation as V
from test_oracle_record_controller import facts, browser, POSTING, URL, OWN_EDIT
from test_oracle_record_view import page_html, tile, block, editor, textbox
from test_oracle_empty_education import section, add
from test_oracle_education_append import portal as education_portal


def skills_portal():
    empty=section(add('Add Skill'), title='Skills').replace('apply-flow-block--tile-profile-items','apply-flow-block--skill')
    edit=editor(textbox('skills','Skill','')+textbox('yearsOfExperience','Years of Experience','',False))
    active=tile('skill-new','','',edit=OWN_EDIT,state='apply-flow-profile-item-tile--active')
    script=r'''<script>
    let models={},templates={};window.counts={add:0,save:0,cancel:0,edit:0,submit:0};
    const holder=()=>document.querySelector('.standard-apply-flow-profile-item');
    document.addEventListener('submit',e=>{e.preventDefault();counts.submit++});
    const closed=()=>{const h=holder();h.querySelector('.profile-item-content').remove();h.querySelector('.profile-item-footer').remove();
      h.querySelector('.profile-item-list').classList.remove('profile-item-list--disabled');h.querySelector('article.apply-flow-profile-item-tile--active').classList.remove('apply-flow-profile-item-tile--active')};
    document.addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;const h=holder();
      if(b.matches('.apply-flow-profile-item-tile__new-tile')){
        counts.add++;let list=h.querySelector('.profile-item-list');if(!list){list=document.createElement('div');list.className='profile-item-list';list.setAttribute('role','group');h.prepend(list)}
        list.insertAdjacentHTML('beforeend',__TILE__.replaceAll('skill-new','skill-'+counts.add));list.classList.add('profile-item-list--disabled');h.insertAdjacentHTML('beforeend',__EDITOR__.replace('>Save<','>Add Skill<'));
      }
      if(b.matches('.save-btn')){e.preventDefault();counts.save++;const a=h.querySelector('article.apply-flow-profile-item-tile--active');
        const name=h.querySelector('[name=skills]').value, years=h.querySelector('[name=yearsOfExperience]').value;
        a.querySelector('.apply-flow-profile-item-tile__summary-title span').textContent=name;
        const div=document.createElement('div');div.innerHTML=__EDITOR__;div.querySelector('[name=skills]').setAttribute('value',name);div.querySelector('[name=yearsOfExperience]').setAttribute('value',years);templates[a.id]=div.innerHTML;
        fetch('/hcmRestApi/resources/latest/recruitingCECandidateSkillItems',{method:'POST',headers:{'content-type':'application/json','Ora-Irc-Validation-Mode':'Y'},body:'{}'}).catch(()=>{});closed();
      }
      if(b.matches('.apply-flow-profile-item-tile__edit-item-icon')){e.preventDefault();counts.edit++;const a=b.closest('article');a.classList.add('apply-flow-profile-item-tile--active');h.querySelector('.profile-item-list').classList.add('profile-item-list--disabled');h.insertAdjacentHTML('beforeend',templates[a.id])}
      if(b.matches('.cancel-btn')){e.preventDefault();counts.cancel++;fetch('/hcmRestApi/resources/latest/recruitingCECandidateSkillItems',{method:'POST',headers:{'content-type':'application/json','Ora-Irc-Validation-Mode':'Y'},body:'{}'}).catch(()=>{});closed()}
    });</script>'''
    for k,v in [('__TILE__',active),('__EDITOR__',edit)]:script=script.replace(k,json.dumps(v).replace('</','<\\/'))
    return page_html(empty)+script


@pytest.fixture
def page(browser):
    context=browser.new_context();page=context.new_page();yield page;context.close()


def serve(page, html, marker):
    def route(r):
        return r.fulfill(content_type='text/html',body=html) if r.request.method=='GET' else r.fulfill(status=400,content_type='text/plain',body=marker)
    page.context.route('**/*',route);page.goto(URL)


def test_education_batch_checks_and_closes_all_existing_degrees(page):
    from test_oracle_record_writer import GOOD
    serve(page,education_portal(models=GOOD),V.EDUCATION_MARKER)
    result=O.fill_missing(page,facts(),entity='education',posting=POSTING,intent_dir='/unused',timeout_s=3)
    assert result['state']=='all_source_records_matched_closed',result
    assert page.evaluate('counts.add')==page.evaluate('counts.save')==0
    assert page.evaluate('counts.edit')==page.evaluate('counts.cancel')==4


def test_normal_flow_gives_remote_record_validation_a_bounded_network_budget(page,tmp_path,monkeypatch):
    from test_oracle_record_writer import GOOD
    serve(page,education_portal(models=GOOD),V.EDUCATION_MARKER)
    seen=[]
    def records(*args,**kwargs):
        seen.append(kwargs)
        return {'state':'blocked','reason':'synthetic stop before any action'}
    monkeypatch.setattr(O,'fill_missing',records)
    result=F.fill(page,{'_oracle_record_facts':facts(),'_jd':{'source_url':POSTING}}, {},
                  {'out_dir':tmp_path},lambda message:None)
    assert result['state']=='blocked' and len(seen)==1
    assert seen[0]['timeout_s']==30
    assert page.evaluate('counts.edit')==page.evaluate('counts.cancel')==0


def test_skills_are_created_without_inventing_years_and_repeat_does_not_duplicate(page,tmp_path):
    serve(page,skills_portal(),V.SKILL_MARKER)
    source=facts(skills=['Python','SQL'])
    result=O.fill_missing(page,source,entity='skills',posting=POSTING,intent_dir=tmp_path,timeout_s=3)
    assert result['state']=='all_source_records_matched_closed',result
    assert page.evaluate('counts.add')==page.evaluate('counts.save')==2
    assert page.evaluate('counts.submit')==0
    again=O.fill_missing(page,source,entity='skills',posting=POSTING,intent_dir=tmp_path,timeout_s=3)
    assert again['state']=='all_source_records_matched_closed',again
    assert page.evaluate('counts.add')==page.evaluate('counts.save')==2


def test_wrong_resource_validation_never_passes_skill_save(page,tmp_path):
    serve(page,skills_portal(),V.EDUCATION_MARKER)
    result=O.fill_missing(page,facts(skills=['Python']),entity='skills',posting=POSTING,intent_dir=tmp_path,timeout_s=3)
    assert result['state']=='blocked' and page.evaluate('counts.save')==1,result
    assert page.evaluate('counts.submit')==0


@pytest.mark.parametrize('change',[
    "document.querySelector('article span').textContent='Different skill'",
    "document.querySelector('article').outerHTML=document.querySelector('article').outerHTML",
    "document.querySelector('.standard-apply-flow-profile-item').insertAdjacentHTML('beforeend','<form-builder></form-builder>')",
    "document.querySelector('article button').setAttribute('data-bind','unknown action')",
])
def test_live_receipt_expires_on_record_or_owner_change(page,change):
    serve(page,page_html(block(tile('s1','Python','',edit=OWN_EDIT),title='Skills',kind='apply-flow-block--skill')),V.SKILL_MARKER)
    receipt=F._Receipt(page.main_frame,{'Skills'});page.main_frame._jobagent_oracle_collections=receipt
    assert F.verified(page.main_frame,'Skills')
    assert not F.verified(page.main_frame,'Education')
    page.evaluate(change)
    assert not F.verified(page.main_frame,'Skills')


def test_serialized_claim_cannot_replace_live_receipt(page):
    serve(page,page_html(block(tile('s1','Python','',edit=OWN_EDIT),title='Skills',kind='apply-flow-block--skill')),V.SKILL_MARKER)
    page.main_frame._jobagent_oracle_collections={'state':'verified','entities':['Skills']}
    assert not F.verified(page.main_frame,'Skills')


def test_hover_presentation_and_tooltips_do_not_invalidate_verified_source_captions(page):
    serve(page,page_html(block(tile('s1','Python','',edit=OWN_EDIT),title='Skills',kind='apply-flow-block--skill')),V.SKILL_MARKER)
    page.main_frame._jobagent_oracle_collections=F._Receipt(page.main_frame,{'Skills'})
    page.evaluate("""()=>{const n=document.querySelector('article');n.classList.add('hover-presentation');
       n.insertAdjacentHTML('beforeend','<span role="tooltip">Edit</span>')}""")
    assert F.verified(page.main_frame,'Skills')


def test_inline_skill_caption_without_title_class_is_still_source_bound(page):
    serve(page,page_html(block(tile('s1','Python','',edit=OWN_EDIT),title='Skills',kind='apply-flow-block--skill')),V.SKILL_MARKER)
    page.evaluate('''()=>{const e=document.querySelector('.apply-flow-profile-item-tile__summary-title span');
      e.parentElement.classList.remove('apply-flow-profile-item-tile__summary-title');
      e.setAttribute('data-bind','text: form[$parent.inlineFormInfo.itemKey]')}''')
    page.main_frame._jobagent_oracle_collections=F._Receipt(page.main_frame,{'Skills'})
    assert F.verified(page.main_frame,'Skills')
    page.evaluate("()=>document.querySelector('article span[data-bind]').textContent='Different skill'")
    assert not F.verified(page.main_frame,'Skills')
    assert page.main_frame._jobagent_oracle_collections.last_rejection=='source_caption_changed'


@pytest.mark.parametrize('state',['active','invalid','readonly'])
def test_a_changed_record_state_still_invalidates_the_live_receipt(page,state):
    serve(page,page_html(block(tile('s1','Python','',edit=OWN_EDIT),title='Skills',kind='apply-flow-block--skill')),V.SKILL_MARKER)
    page.main_frame._jobagent_oracle_collections=F._Receipt(page.main_frame,{'Skills'})
    page.evaluate("s=>document.querySelector('article').classList.add('apply-flow-profile-item-tile--'+s)",state)
    assert not F.verified(page.main_frame,'Skills')


def test_open_editor_cannot_hide_from_the_collection_gate_by_hiding_add(page):
    html=skills_portal().replace('<span class="button__label">Add Skill</span>', '<span class="button__label">Add Skill</span>')
    serve(page,html,V.SKILL_MARKER)
    page.locator('button.apply-flow-profile-item-tile__new-tile').click()
    page.locator('button.apply-flow-profile-item-tile__new-tile').evaluate("e=>e.style.display='none'")
    view=SimpleNamespace(frames={0:page.main_frame})
    assert [s['entity'] for s in oracle_records.unverified_sections(view)]==['Skills']


def test_resume_skill_keeps_its_source_authority_and_no_duration_is_invented():
    from jobagent.filling.facts import Fact
    fact=Fact('resume/skills',['Skills'],json.dumps(['Python']), 'resume source',record=True,authority='resume')
    records,problems=C.source_records([fact],'skills')
    assert not problems and len(records)==1
    row=next(iter(records.values()))
    assert row['name'].authority==row['_authority']=='resume'
    assert row['name'].source=='resume source' and row['years'].value==''


def test_normal_planner_never_adds_rows_again_to_verified_collapsed_education(page):
    from jobagent.filling.planned import PlannedFiller
    from test_oracle_record_writer import GOOD
    serve(page,education_portal(models=GOOD),V.EDUCATION_MARKER)
    page.main_frame._jobagent_oracle_collections=F._Receipt(page.main_frame,{'Education'})
    def unexpected(*args,**kwargs):
        raise AssertionError('No model or human answer is needed for verified closed records')
    filler=PlannedFiller(facts(),unexpected,unexpected)
    result=filler.fill(page,advance_pages=False,max_rounds=1)
    assert page.evaluate('counts.add')==page.evaluate('counts.save')==0,result
    assert result['state']=='page_complete',result


def test_add_focus_updates_pill_presentation_before_retained_markup_is_held(page,tmp_path):
    html=skills_portal()+'''<script>document.addEventListener('focusin',e=>{
      if(e.target.matches('button.apply-flow-profile-item-tile__new-tile')){
        const card=document.querySelector('article:last-child');if(card)card.setAttribute('data-ui-focus','settled');
      }
    });</script>'''
    serve(page,html,V.SKILL_MARKER)
    result=O.fill_missing(page,facts(skills=['Python','SQL']),entity='skills',posting=POSTING,intent_dir=tmp_path,timeout_s=3)
    assert result['state']=='all_source_records_matched_closed',result
    assert page.evaluate('counts.add')==page.evaluate('counts.save')==2
    assert page.evaluate('counts.submit')==0


def refused_intent(tmp_path,state='add_refused'):
    import hashlib
    source=facts(skills=['Python']);ident=next(iter(C.source_records(source,'skills')[0]))
    path=tmp_path/(hashlib.sha256(ident.encode()).hexdigest()[:24]+'.json')
    payload={'state':state,'source_record':ident,'posting':POSTING,'tile_id':None,'add_pressed':1,'save_pressed':0}
    path.write_text(json.dumps(payload));return source,path,path.read_bytes()


def test_refused_add_is_reconciled_once_without_overwriting_its_ledger(page,tmp_path):
    serve(page,skills_portal(),V.SKILL_MARKER)
    source,path,before=refused_intent(tmp_path)
    result=O.fill_missing(page,source,entity='skills',posting=POSTING,intent_dir=tmp_path,timeout_s=3,recover_refused=True)
    assert result['state']=='all_source_records_matched_closed',result
    assert path.read_bytes()==before and path.with_name(path.stem+'.retry-1.json').exists()
    assert page.evaluate('counts.add')==page.evaluate('counts.save')==1
    again=O.fill_missing(page,source,entity='skills',posting=POSTING,intent_dir=tmp_path,timeout_s=3,recover_refused=True)
    assert again['state']=='all_source_records_matched_closed'
    assert page.evaluate('counts.add')==page.evaluate('counts.save')==1


@pytest.mark.parametrize('state',['entry_failed','outcome_unknown','save_not_accepted'])
def test_an_unknown_or_partial_add_is_not_automatically_retried(page,tmp_path,state):
    serve(page,skills_portal(),V.SKILL_MARKER)
    source,path,before=refused_intent(tmp_path,state)
    result=O.fill_missing(page,source,entity='skills',posting=POSTING,intent_dir=tmp_path,timeout_s=3,recover_refused=True)
    assert result['state']=='blocked' and path.read_bytes()==before
    assert page.evaluate('counts.add')==page.evaluate('counts.save')==0
    assert not path.with_name(path.stem+'.retry-1.json').exists()


def test_a_refused_add_retry_is_not_repeated(page,tmp_path):
    serve(page,skills_portal(),V.SKILL_MARKER)
    source,path,before=refused_intent(tmp_path)
    path.with_name(path.stem+'.retry-1.json').write_text('{}')
    result=O.fill_missing(page,source,entity='skills',posting=POSTING,intent_dir=tmp_path,timeout_s=3,recover_refused=True)
    assert result['state']=='blocked' and path.read_bytes()==before
    assert page.evaluate('counts.add')==page.evaluate('counts.save')==0


def test_real_source_summary_change_while_focusing_add_still_blocks(page,tmp_path):
    html=skills_portal()+'''<script>document.addEventListener('focusin',e=>{
      if(e.target.matches('button.apply-flow-profile-item-tile__new-tile')){
        const card=document.querySelector('article');
        if(card)card.querySelector('.apply-flow-profile-item-tile__summary-title span').textContent='Different skill';
      }
    });</script>'''
    serve(page,html,V.SKILL_MARKER)
    result=O.fill_missing(page,facts(skills=['Python','SQL']),entity='skills',posting=POSTING,intent_dir=tmp_path,timeout_s=3)
    assert result['state']=='blocked',result
    assert page.evaluate('counts.add')==page.evaluate('counts.save')==1
    assert page.evaluate('counts.submit')==0
