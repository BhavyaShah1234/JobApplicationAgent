"""Stateful Experience correction on the captured five-field shape; every write/action is counted, all data synthetic."""
import calendar
import json

import pytest

from jobagent.filling import oracle_experience_writer as X
from jobagent.tools import oracle_validation as V
from test_oracle_record_controller import OWN_EDIT, POSTING, URL, JOBS, browser, facts, job_editor  # noqa: F401
from test_oracle_record_view import block, page_html, tile

PATH = '/hcmRestApi/resources/latest/recruitingCECandidatePreviousExpItems'


@pytest.mark.parametrize('mode,status,text,expected', [
    ('Y',400,V.EXPERIENCE_MARKER,V.PASSED), ('Y',400,V.EDUCATION_MARKER,V.REJECTED),
    ('Y',400,V.EXPERIENCE_MARKER+' ',V.REJECTED), ('Y',400,'',V.REJECTED),
    ('Y',200,V.EXPERIENCE_MARKER,V.UNKNOWN), ('N',400,V.EXPERIENCE_MARKER,V.UNKNOWN),
    (None,400,V.EXPERIENCE_MARKER,V.UNKNOWN), ('Y',True,V.EXPERIENCE_MARKER,V.UNKNOWN),
])
def test_experience_marker_is_exact_and_entity_specific(mode,status,text,expected):
    assert V.classify_experience(mode,status,text)==expected
    if expected==V.PASSED:
        assert V.classify_education(mode,status,text)==V.REJECTED


def portal(models=JOBS, mode=''):
    templates={f'tile-x{i}': job_editor(row) for i,row in enumerate(models)}
    tiles=''.join(tile(f'tile-x{i}', row['title'], row['company'], edit=OWN_EDIT) for i,row in enumerate(models))
    script=r'''<script>
    const templates=__TEMPLATES__, model=__MODEL__, MODE=__MODE__;window.model=model;
    window.counts={edit:0,save:0,cancel:0,del:0,add:0,next:0,sent:0};window.partChanges=[];
    const q=s=>document.querySelector(s);
    document.addEventListener('submit',()=>counts.sent++);
    document.addEventListener('click', e=>{
      const input=e.target.closest('input.cx-select-input');
      if(input){
        document.querySelectorAll('[role=listbox]').forEach(n=>n.remove());
        const ul=document.createElement('ul');ul.id='options-'+input.id;ul.setAttribute('role','listbox');
        input.setAttribute('aria-controls',ul.id);input.setAttribute('aria-expanded','true');
        const values=input.id.startsWith('month-')?__MONTHS__:['2020','2024','2025','2026'];
        for(const text of values){const li=document.createElement('li');li.setAttribute('role','option');li.textContent=text;
          li.onmousedown=e=>e.preventDefault();li.onclick=()=>{input.value=text;input.setAttribute('aria-expanded','false');ul.remove();
          input.dispatchEvent(new Event('change',{bubbles:true}));};ul.append(li);}
        document.body.append(ul);return;
      }
      const b=e.target.closest('button');if(!b)return;
      if(b.matches('.apply-flow-profile-item-tile__edit-item-icon')){
        e.preventDefault();counts.edit++;const article=b.closest('article'),holder=article.closest('.standard-apply-flow-profile-item');
        article.classList.add('apply-flow-profile-item-tile--active');holder.querySelector('.profile-item-list').classList.add('profile-item-list--disabled');
        holder.insertAdjacentHTML('beforeend',templates[article.id]);
      }
      if(b.matches('.save-btn')){
        e.preventDefault();counts.save++;
        const article=q('article.apply-flow-profile-item-tile--active'),holder=article.closest('.standard-apply-flow-profile-item');
        const value=name=>q('input[name='+name+']')?.value||'';
        const date=name=>{const m=q('input[id^="month-'+name+'-"]').value,y=q('input[id^="year-'+name+'-"]').value;
          const n=__MONTHS__.indexOf(m)+1;return m&&y?String(n||Number(m)).padStart(2,'0')+'/'+y:'';};
        const updated={company:value('employerName'),title:value('jobTitle'),start:date('startDate'),
          end:q('input[id^=af-checkbox-currentJobFlag]').checked?'Present':date('endDate')};
        if(MODE==='wrong-stored-month')updated.start='02/2026';
        model[article.id]=updated;
        article.querySelector('.apply-flow-profile-item-tile__summary-title span').textContent=updated.title;
        article.querySelector('.apply-flow-profile-item-tile__summary-subtitle').textContent=updated.company;
        const html=holder.querySelector('.profile-item-content').outerHTML+holder.querySelector('.profile-item-footer').outerHTML;
        templates[article.id]=html;
        // Save the real input values into the reopening template rather than rely on attributes.
        const div=document.createElement('div');div.innerHTML=html;
        for(const input of holder.querySelectorAll('input')){const clone=div.querySelector('[id="'+input.id+'"]');
          if(input.type==='checkbox'){if(updated.end==='Present')clone.setAttribute('checked','');else clone.removeAttribute('checked');}
          else if(input.id.startsWith('month-')||input.id.startsWith('year-')){
            const dateValue=updated[input.name==='startDate'?'start':'end'];const pieces=dateValue==='Present'?[]:dateValue.split('/');
            clone.setAttribute('value',input.id.startsWith('month-')?(__MONTHS__[Number(pieces[0])-1]||''):(pieces[1]||''));
          } else clone.setAttribute('value',updated[input.name==='employerName'?'company':'title']);}
        templates[article.id]=div.innerHTML;
        fetch(MODE==='wrong-resource'?'/hcmRestApi/resources/latest/recruitingCECandidateEducationItems':__PATH__,
          {method:'POST',headers:{'content-type':'application/json','Ora-Irc-Validation-Mode':'Y'},body:JSON.stringify({EmployerName:'PRIVATE'})}).catch(()=>{});
        holder.querySelector('.profile-item-content').remove();holder.querySelector('.profile-item-footer').remove();
        holder.querySelector('.profile-item-list').classList.remove('profile-item-list--disabled');article.classList.remove('apply-flow-profile-item-tile--active');
      }
      if(b.matches('.cancel-btn'))counts.cancel++;
      if(b.matches('.apply-flow-profile-item-tile__delete-icon'))counts.del++;
      if(b.matches('.apply-flow-profile-item-tile__new-tile'))counts.add++;if(/^next/i.test(b.textContent))counts.next++;
    });
    document.addEventListener('change',e=>{
      if(e.target.matches('input.cx-select-input')){
        partChanges.push(e.target.id);
        if(MODE==='write-after-year'&&e.target.id.startsWith('year-'))fetch('/unknown',{method:'POST'}).catch(()=>{});
      }
    });
    </script>'''
    for key,value in [('__TEMPLATES__',templates),('__MODEL__',{f'tile-x{i}':row for i,row in enumerate(models)}),
                      ('__MODE__',mode),('__MONTHS__',list(calendar.month_name)[1:]),('__PATH__',PATH)]:
        script=script.replace(key,json.dumps(value).replace('</','<\\/'))
    return page_html(block(tiles,title='Experience',ident='block-x'),extra='<button type="button">Next</button>')+script


@pytest.fixture
def run(browser):  # noqa: F811
    context=browser.new_context();page=context.new_page()
    def go(html=None,source=None,save_matching=False,check_only=False,reply=V.EXPERIENCE_MARKER):
        context.unroute('**/*')
        def serve(route):
            if route.request.method!='GET':return route.fulfill(status=400,content_type='text/plain',body=reply)
            return route.fulfill(content_type='text/html',body=html or portal())
        context.route('**/*',serve);errors=[];page.on('pageerror',lambda e:errors.append(str(e)));page.goto(URL)
        assert not errors,errors
        source=source if source is not None else facts()
        record=next(iter(X.C.source_records(source,'experience')[0]))
        result=X.correct(page,source,posting=POSTING,tile_id='tile-x0',source_record=record,timeout_s=3,
                         save_matching=save_matching,check_only=check_only)
        counts=page.evaluate('counts');assert [counts[x] for x in ['cancel','del','add','next','sent']]==[0]*5,counts
        assert counts['save']<=1 and result['persistence']=='not_established' and not result['submit_attempts']
        assert page.evaluate('!window.__jobagentWriteGuard && !window.__jobagentRecordGuard')
        return result,page
    yield go
    context.close()


def test_matching_experience_is_read_without_typing_or_save(run):
    result,page=run()
    assert result['state']=='matching_editor_open',result
    assert result['presses']=={'edit':1,'save':0,'cancel':0} and not page.evaluate('partChanges.length')


def test_all_parts_are_filled_and_one_experience_validation_is_read_back(run):
    result,page=run(save_matching=True)
    assert result['state']=='saved_reopen_matched_editor_open',result
    assert result['server']=='validation_passed' and result['presses']=={'edit':2,'save':1,'cancel':0}
    assert page.evaluate('partChanges')==['year-startDate-5','month-startDate-5']
    assert page.evaluate("model['tile-x0']")==JOBS[0]
    assert page.evaluate("model['tile-x1']")==JOBS[1]


def test_check_only_does_not_correct_an_end_date_or_current_flag(run):
    models=[dict(JOBS[0],end='02/2026'),JOBS[1]]
    result,page=run(portal(models),check_only=True)
    assert result['state']=='differences_found_editor_open' and result['presses']['save']==0,result
    assert page.evaluate('partChanges')==[]


def test_foreign_request_after_year_stops_before_month_or_save(run):
    result,page=run(portal(mode='write-after-year'),save_matching=True)
    assert result['state']=='request_blocked' and result['presses']['save']==0,result
    assert page.evaluate('partChanges')==['year-startDate-5']


@pytest.mark.parametrize('mode,reply',[('wrong-resource',V.EXPERIENCE_MARKER),('',V.EDUCATION_MARKER)])
def test_another_endpoint_or_record_marker_cannot_validate_experience(run,mode,reply):
    result,page=run(portal(mode=mode),save_matching=True,reply=reply)
    assert result['presses']['save']==1 and result['state']!='saved_reopen_matched_editor_open',result
    assert result['presses']['edit']==1


def test_past_employment_selects_start_and_end_pairs(run):
    source=facts(jobs=[JOBS[1],JOBS[0]])
    result,page=run(portal(models=[JOBS[1],JOBS[0]]),source=source,save_matching=True)
    assert result['state']=='saved_reopen_matched_editor_open',result
    assert page.evaluate('partChanges')==['year-startDate-5','month-startDate-5','year-endDate-5','month-endDate-5']
    assert page.evaluate("model['tile-x0']")==JOBS[1]
    assert result['server']=='validation_passed'


def test_missing_month_source_refuses_before_any_edit(run):
    source=facts(jobs=[dict(JOBS[0],start='unknown'),JOBS[1]])
    result,page=run(source=source,save_matching=True)
    assert result['state']=='needs_source' and result['presses']['edit']==result['presses']['save']==0,result
    assert not page.evaluate('partChanges.length')


def test_saved_month_different_on_reopen_cannot_report_success(run):
    result,page=run(portal(mode='wrong-stored-month'),save_matching=True)
    assert page.evaluate("model['tile-x0'].start")=='02/2026'
    assert result['state']=='readback_mismatch' and result['presses']['save']==1,result
    assert result['server']=='validation_passed' and result['presses']['edit']==2
    assert any(d['role']=='start' for d in result['differences'])
