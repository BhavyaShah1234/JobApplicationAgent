"""Use the shared one-Add creator for actual five-field Experience-shaped records, keeping Education unchanged."""
import json
import pytest

from jobagent.filling import oracle_experience_writer as X
from test_oracle_empty_education import add, section
from test_oracle_experience_writer import portal as editing_portal, PATH, V
from test_oracle_record_controller import OWN_EDIT, JOBS, URL, POSTING, facts, browser, job_editor  # noqa: F401
from test_oracle_record_view import page_html, tile, block


def portal(saved=(), mode=''):
    existing=editing_portal(models=saved,mode=mode)
    start=existing.index('<script>\n    const templates=')
    script=existing[start:]
    old="templates[article.id]=div.innerHTML;"
    new="div.querySelector('.save-btn').textContent='Save';templates[article.id]=div.innerHTML;"
    assert old in script;script=script.replace(old,new,1)
    old="if(b.matches('.cancel-btn'))counts.cancel++;"
    new="""if(b.matches('.cancel-btn')){
      e.preventDefault();counts.cancel++;
      const article=q('article.apply-flow-profile-item-tile--active'),holder=article.closest('.standard-apply-flow-profile-item');
      fetch(__PATH__,{method:'POST',headers:{'content-type':'application/json','Ora-Irc-Validation-Mode':'Y'},body:'{}'}).catch(()=>{});
      holder.querySelector('.profile-item-content').remove();holder.querySelector('.profile-item-footer').remove();
      holder.querySelector('.profile-item-list').classList.remove('profile-item-list--disabled');article.classList.remove('apply-flow-profile-item-tile--active');
    }""".replace('__PATH__',json.dumps(PATH))
    assert old in script;script=script.replace(old,new,1)
    empty=section(add('Add Experience'),title='Experience')
    if saved:
        rows=''.join(tile('tile-x'+str(i),r['title'],r['company'],edit=OWN_EDIT) for i,r in enumerate(saved))
        empty=empty.replace('<div class="profile-add-item">','<div class="profile-item-list" role="group">'+rows+'</div><div class="profile-add-item">',1)
    # Only this explicit Add makes a new card/editor. A later Cancel validates and closes, it never creates another card.
    blank={'company':'','title':'','start':'','end':''}
    editor=job_editor(blank).replace('>Save</button>','>Add Experience</button>')
    html=page_html(empty)+script
    adding=r'''<script>document.addEventListener('click',e=>{
      const b=e.target.closest('button.apply-flow-profile-item-tile__new-tile');if(!b)return;
      const holder=b.closest('.standard-apply-flow-profile-item');let list=holder.querySelector('.profile-item-list');
      if(!list){list=document.createElement('div');list.className='profile-item-list';list.setAttribute('role','group');holder.prepend(list);}
      const id=counts.add===1?'tile-new':'tile-new-'+counts.add;list.insertAdjacentHTML('beforeend',__TILE__.replaceAll('tile-new',id));list.classList.add('profile-item-list--disabled');
      holder.insertAdjacentHTML('beforeend',__EDITOR__);templates[id]=__EDITOR__;model[id]=__BLANK__;
    });</script>'''
    for key,value in [('__TILE__',tile('tile-new','','',edit=OWN_EDIT,state='apply-flow-profile-item-tile--active')),
                      ('__EDITOR__',editor),('__BLANK__',blank)]:
        adding=adding.replace(key,json.dumps(value).replace('</','<\\/'))
    return html+adding


@pytest.fixture
def run(browser,tmp_path):  # noqa: F811
    context=browser.new_context();page=context.new_page()
    def go(saved=(),source=None,target=0,append=False,reply=V.EXPERIENCE_MARKER,batch=False):
        html=portal(saved);errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
        context.unroute('**/*')
        def serve(route):
            if route.request.method!='GET':return route.fulfill(status=400,content_type='text/plain',body=reply)
            return route.fulfill(content_type='text/html',body=html)
        context.route('**/*',serve);page.goto(URL);assert not errors,errors
        source=facts() if source is None else source
        records=X.prepare(source)['records'];path=tmp_path/('append' if append else 'create')
        fn=X.append_checked if append else X.create
        result=X.fill_missing(page,source,posting=POSTING,intent_dir=path,timeout_s=3) if batch else fn(page,source,posting=POSTING,source_record=records[target],intent_path=path,timeout_s=3)
        counts=page.evaluate('counts');assert counts['add']<=(len(records) if batch else 1) and counts['save']<=(len(records) if batch else 1) and counts['del']==counts['next']==counts['sent']==0,counts
        assert batch or not result['submit_attempts'] and result['persistence']=='not_established'
        return result,page,path
    yield go
    context.close()


@pytest.mark.parametrize('job',[JOBS[0],JOBS[1]])
def test_a_new_current_or_past_job_is_added_validated_reopened_and_closed(run,job):
    result,page,path=run(source=facts(jobs=[job]))
    assert result['state']=='saved_reopened_matched_then_closed',result
    assert result['presses']=={'add':1,'edit':1,'save':1,'cancel':1}
    assert result['server']==result['close_server']=='validation_passed'
    assert page.evaluate("model['tile-new']")==job
    assert page.locator('form-builder').count()==0 and path.exists()


def test_a_missing_job_is_appended_after_checking_the_existing_job(run):
    result,page,path=run(saved=[JOBS[0]],target=1,append=True)
    assert result['state']=='saved_reopened_matched_then_closed',result
    assert result['presses']=={'add':1,'edit':2,'save':1,'cancel':2}
    assert page.evaluate("model['tile-x0']")==JOBS[0] and page.evaluate("model['tile-new']")==JOBS[1]
    assert len(result['checked_existing'])==1 and path.exists()


def test_an_existing_target_job_is_not_duplicated(run):
    result,page,path=run(saved=[JOBS[0]],target=0,append=True)
    assert result['state']=='already_present' and not path.exists(),result
    assert page.evaluate('counts.add')==page.evaluate('counts.save')==0


def test_all_jobs_are_filled_serially_and_a_resumed_batch_does_not_add_again(run):
    source=facts()
    result,page,path=run(batch=True,source=source)
    assert result['state']=='all_source_records_matched_closed',result
    assert len(result['verification']['checked_existing'])==2
    assert page.evaluate('counts.add')==page.evaluate('counts.save')==2
    assert page.evaluate("model['tile-new']")==JOBS[0] and page.evaluate("model['tile-new-2']")==JOBS[1]
    again=X.fill_missing(page,source,posting=POSTING,intent_dir=path,timeout_s=3)
    assert again['state']=='all_source_records_matched_closed',again
    assert page.evaluate('counts.add')==page.evaluate('counts.save')==2
    assert all(r['state']=='matching_editor_closed' for r in again['records'])
    assert len(again['verification']['checked_existing'])==2


def test_a_listed_job_with_wrong_data_is_corrected_without_adding_a_duplicate(run):
    result,page,_=run(batch=True,saved=[JOBS[0],dict(JOBS[1],end='02/2026')])
    assert result['state']=='all_source_records_matched_closed',result
    assert page.evaluate('counts.add')==0 and page.evaluate('counts.save')==1
    assert result['records'][1]['ui_readback']=='matched_before_cancel'
    assert page.evaluate("model['tile-x1']")==JOBS[1]
