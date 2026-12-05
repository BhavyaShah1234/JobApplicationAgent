"""Regressions for observed document failures, with no live model requests."""
import hashlib
import json
from types import SimpleNamespace as NS

import pytest
from pydantic import ValidationError

from jobagent.config import get_settings
from jobagent.state import JobDescription
from jobagent.steps import multi_agent as M
from jobagent.tools import projects as P, tailor as T, documents as D, cover_letter as C
from test_tailor import TEX


@pytest.mark.parametrize('condition', [
    'Exhibit regular, reliable, punctual, and predictable attendance.',
    'Must wear safety toe shoes, safety goggles, and hearing protection in production areas.',
    "Must follow and comply with Plant's Dress and Hygiene Code (SOI).",
    'Must follow and comply with all Company and Plant policies, procedures, rules and State and Federal laws.',
    "Able to comply with the company's safety policy at all times.",
    "Able to comply with the company's quality policy at all times.",
    'Comfortable working in ISO 5 clean rooms and gowning.',
])
def test_working_conditions_remain_in_the_jd_without_becoming_past_achievements(condition):
    duty='Design and validate Python inspection systems.'
    jd=JobDescription(title='Engineer',company='Acme',responsibilities=[condition,duty],
                      preferred_qualifications=['Experience with OpenCV.'])
    before=jd.model_dump_json()
    items=T.jd_items(jd)
    assert [text for _,text,_ in items]==[duty,'Experience with OpenCV.']
    assert all(need=='REQUIRED' for _,_,need in items)
    assert jd.model_dump_json()==before


@pytest.mark.parametrize('duty', [
    'Evaluate and maintain proper machine safeties to protect employees operating automation.',
    'Design safety interlocks and validate GMP processes.',
    'Must wear safety glasses while troubleshooting PLC control systems.',
    'Exhibit regular attendance and maintain automation systems.',
    'Implement attendance tracking software using Python.',
    'Follow security protocols and configure Azure network access.',
])
def test_mixed_conditions_and_real_technical_safety_work_are_not_dropped(duty):
    jd=JobDescription(title='Engineer',company='Acme',responsibilities=[duty])
    assert [text for _,text,_ in T.jd_items(jd)]==[duty]


@pytest.mark.parametrize('item', [
    'Other duties as assigned.', 'Perform other duties as assigned by the manager.',
    'Additional responsibilities as needed.', 'Minimum 3 years related work experience required',
    'At least 3 years of professional experience.', '3-5 years of relevant experience is preferred.',
])
def test_boilerplate_and_standalone_tenure_are_not_invented_as_accomplishments(item):
    jd=JobDescription(title='Engineer',company='Acme',responsibilities=[item,'Build Python APIs.'],
                      years_experience='3 years')
    before=jd.model_dump_json()
    assert [text for _,text,_ in T.jd_items(jd)]==['Build Python APIs.']
    assert jd.model_dump_json()==before


@pytest.mark.parametrize('item', [
    'Other duties include developing Python APIs.',
    'Perform other duties as assigned and troubleshoot Azure services.',
    'Minimum 3 years of experience with Python required.',
    'At least 3 years of cloud infrastructure experience.',
    'Complete additional tasks to validate OpenCV images.',
])
def test_mixed_boilerplate_and_tenure_retain_the_actual_technical_requirement(item):
    jd=JobDescription(title='Engineer',company='Acme',responsibilities=[item])
    assert [text for _,text,_ in T.jd_items(jd)]==[item]


@pytest.mark.parametrize('qualification', [
    'Microsoft, Cisco, and vSphere certifications or relevant training are a plus.',
    'CCNA certification is preferred.', 'AWS Certified Solutions Architect is a plus.',
])
def test_personal_credentials_are_not_required_past_accomplishments(qualification):
    jd=JobDescription(title='Engineer',company='Acme',preferred_qualifications=[qualification],technical_skills=['Cisco'])
    before=jd.model_dump_json()
    assert T.jd_items(jd)==[] and jd.model_dump_json()==before


@pytest.mark.parametrize('qualification', [
    'Experience supporting certification audits using Python.',
    'Knowledge of ISO 13485 certification processes.',
    'Experience with TLS certificates.',
    'Experience with Microsoft-certified systems.',
])
def test_technical_certification_work_remains_eligible(qualification):
    jd=JobDescription(title='Engineer',company='Acme',preferred_qualifications=[qualification])
    assert [text for _,text,_ in T.jd_items(jd)]==[qualification]


@pytest.mark.parametrize('claim', [
    'Automated SCCM deployments, reducing time by 30% and earning Microsoft certification.',
    'Maintained Cisco and Fortinet networks, achieving 99.9% uptime with CCNA training.',
    'Managed 200+ devices via Apple JAMF, completing vSphere certification.',
])
def test_explicit_credential_claims_require_a_positive_owner_source(claim):
    assert T.unsupported_credentials('The candidate knows Cisco, Microsoft and vSphere.',claim)
    assert T.unsupported_credentials('% '+claim+'\n\\begin{document}No qualifications.\\end{document}',claim)
    assert not T.unsupported_credentials(claim,claim)


@pytest.mark.parametrize('claim', [
    'Completed model training with PyTorch, reducing prediction errors by 20%.',
    'Completed ISO certification audits, resolving all quality findings.',
    'Obtained TLS certificates to secure the Python API.',
    'Delivered Microsoft training to staff, reducing support requests.',
])
def test_training_and_certification_work_is_not_personal_possession(claim):
    assert not T.unsupported_credentials('',claim)


@pytest.mark.parametrize('source', [
    'Never earned Microsoft certification.',
    'Helped a colleague earn Microsoft certification.',
    'Microsoft certification is preferred.',
])
def test_negative_third_party_and_posting_mentions_do_not_establish_a_credential(source):
    assert T.unsupported_credentials(source,'Earned Microsoft certification.')


def test_credential_errors_reach_the_hard_gate_even_when_semantic_review_misses_them(tmp_path,monkeypatch):
    ctx=context(tmp_path);f=current()
    f.roles[0].bullets[1].text='Automated SCCM deployments, reducing time by 30% and earning Microsoft certification.'
    assert any('unsupported formal qualification' in issue for issue in T.quality(ctx['r'],ctx['jd'],f))
    monkeypatch.setattr(M.layout,'check',lambda _:M.layout.Layout(pages=1,free_pt=0))
    assert any('unsupported formal qualification' in issue for issue in M.hard_issues(ctx,f))


def test_letter_cannot_claim_another_credential_when_resume_has_a_different_one():
    letter=C.Letter(salutation='Dear Team',paragraphs=[
        C.Paragraph(text='I completed vSphere certification.',evidence=[]),
        C.Paragraph(text='I build Python systems.',evidence=[]),C.Paragraph(text='Thank you for your consideration.',evidence=[])],closing='Sincerely')
    issues=C.consistency(letter,'Earned Microsoft certification. Built Python systems.',
                         JobDescription(title='Engineer',company='Acme'),'')
    assert any('unsupported formal qualification' in issue for issue in issues)


@pytest.mark.parametrize('text', [
    'Provided service desk support for Horsens site using Jira.',
    'Maintained the office in Horsens using Cisco monitoring.',
    'Supported the Horsens facility using Active Directory.',
])
def test_target_worksite_is_not_a_source_fact_for_a_past_role(text):
    r=NS(roles=[NS(header='Engineer at Acme, Tempe, Arizona',bullets=['Built Python services.']),
                NS(header='Engineer at Other Company, Horsens',bullets=['Supported Cisco.'])])
    jd=JobDescription(title='Engineer',company='Target',locations=['Horsens, DK, DK'])
    assert T.unsupported_worksites(r,jd,0,text), 'Another role cannot establish this role\'s worksite'
    assert not T.unsupported_worksites(r,jd,1,text)


def test_transferable_work_and_target_headline_remain_allowed(tmp_path,monkeypatch):
    ctx=context(tmp_path);ctx['jd'].locations=['Horsens, DK, DK'];f=current()
    assert not T.unsupported_worksites(ctx['r'],ctx['jd'],0,'Provided service desk support using Jira.')
    f.roles[0].bullets[0].text='Provided service desk support for Horsens site using Jira, resolving 50 incidents weekly.'
    monkeypatch.setattr(M.layout,'check',lambda _:M.layout.Layout(pages=1,free_pt=0))
    assert any('target posting worksite' in issue for issue in M.hard_issues(ctx,f))
    f.roles[0].bullets[0].text='Provided service desk support using Jira, resolving 50 incidents weekly.'
    f.summary='Data Engineer, Horsens with experience building reliable Python services.'
    assert not any('target posting worksite' in issue for issue in T.quality(ctx['r'],ctx['jd'],f))


@pytest.mark.parametrize('rule', ['claims unsupported formal qualification "Microsoft certification"',
                                'assigns target posting worksite "Horsens site" to a past role'])
def test_new_source_rules_keep_their_identity_when_the_accused_bullet_changes(rule):
    before=f'role_0 bullet 1 ("Old Python bullet.") {rule}'
    after=f'role_0 bullet 1 ("Reworded Python bullet.") {rule}'
    assert M._quality_keys([before])==M._quality_keys([after])
    assert M._quality_keys([before])!=M._quality_keys([after.replace('role_0','role_1')])


def test_conflicting_recipient_location_uses_shared_city_without_rewriting_the_jd():
    jd=JobDescription(title='Associate, Applied AI Engineering - Dublin, IE',company='Acme',
                      locations=['Dublin, Leinster, US'])
    before=jd.model_dump_json()
    assert C.recipient_location(jd)=='Dublin'
    assert 'Dublin' in C.recipient(jd) and 'US' not in C.recipient(jd)
    assert jd.model_dump_json()==before


@pytest.mark.parametrize('title,location', [
    ('Engineer - San Francisco, CA','San Francisco, CA, US'),
    ('Engineer - Dublin, IE','Dublin, Leinster, IE'),
    ('Engineer','Dublin, Leinster, US'),
    ('Engineer - Other City, IE','Dublin, Leinster, US'),
])
def test_recipient_preserves_locations_without_a_matching_explicit_conflict(title,location):
    assert C.recipient_location(JobDescription(title=title,company='Acme',locations=[location]))==location


def current():
    return T.Filled(summary='Data Engineer building Python services and reliable automated data pipelines.',
        roles=[T.FillRole(role=0,bullets=[
            T.FillBullet(text='Built Python services, reducing failed requests by 20%.',duties=[0]),
            T.FillBullet(text='Validated OpenCV inputs to prevent malformed images.',duties=[]),
            T.FillBullet(text='Automated PostgreSQL checks to prevent duplicate records.',duties=[])])],
        skills=[T.SkillLine(category='Languages',terms=['Python']),T.SkillLine(category='Vision',terms=['OpenCV']),
                T.SkillLine(category='Databases',terms=['PostgreSQL'])],notes='')


def context(tmp_path):
    return {'job_dir':tmp_path,'r':T.parse(TEX),'jd':JobDescription(title='Data Engineer',company='Acme',
        responsibilities=['Build Python services.','Validate OpenCV images.']),
        'company':'Company evidence','models':{name:'fixture' for name in M.DEFAULT_MODELS},'log':lambda _:None}


@pytest.mark.parametrize('text,estimates', [
    ('Built Python services, improving user engagement by 25%.', ['25%']),
    ('Built Python services, handling 1M+ daily requests.', ['1M+ daily requests']),
    ('Automated Python deployments, reducing deployment time from 45 minutes to 15 minutes.', ['45 minutes', '15 minutes']),
    ('Built Azure Functions workflows, cutting compute costs by $12K monthly.', ['$12K']),
])
def test_estimate_permission_is_bound_to_the_exact_accused_bullet(text,estimates):
    from jobagent.tools import document_review as R
    f=current();f.roles[0].bullets[0].text=text
    finding=M.Finding(agent='experience',severity='error',claim_quote=text,
        issue='The claim mentions '+text+' but there is no supporting evidence to validate this metric.')
    assert R.draft_estimate_inventory(finding,f)==[]
    f.roles[0].bullets[1].estimated=list(estimates)
    assert R.draft_estimate_inventory(finding,f)==[], 'Another bullet cannot supply the estimate tag'
    f.roles[0].bullets[0].estimated=list(estimates)
    matches=R.draft_estimate_inventory(finding,f)
    assert len(matches)==1 and matches[0]['role']==0 and matches[0]['bullet']==1
    finding.agent='projects'
    assert R.draft_estimate_inventory(finding,f)==[], 'Project metrics still require their own repository source'


def test_wrong_direction_metrics_do_not_receive_draft_permission():
    from jobagent.tools import document_review as R
    f=current();f.roles[0].bullets[0].text='Built Python services, increasing response time by 25%.'
    f.roles[0].bullets[0].estimated=['25%']
    finding=M.Finding(agent='experience',severity='error',claim_quote=f.roles[0].bullets[0].text,
        issue='The claim mentions increasing response time by 25%, which is a worse result.')
    assert R.draft_estimate_inventory(finding,f)==[]


def test_adjudicator_cannot_use_permission_as_evidence_that_a_tagged_estimate_is_forbidden(tmp_path,monkeypatch):
    from jobagent.tools import document_review as R
    from jobagent.tools import incremental_documents as I
    ctx=context(tmp_path);f=current();text=f.roles[0].bullets[0].text
    f.roles[0].bullets[0].estimated=['20%']
    finding=M.Finding(agent='experience',severity='error',claim_quote=text,
        issue='The claim mentions reducing failed requests by 20%, but there is no supporting evidence or context provided to validate this metric.')
    monkeypatch.setattr(I,'review_model',lambda *args,**kwargs:object())
    calls=[]
    def invoke(model,schema,messages,**kwargs):
        payload=json.loads(messages[-1].content)
        assert payload['code_verified']['same_bullet_draft_estimates'][0]['matches'][0]['bullet']==1
        decision={'finding':0,'claim_id':'experience','source_id':'owner_policy',
                  'status':'confirmed','reason':finding.issue}
        with pytest.raises(ValueError,match='Owner policy explicitly permits'):
            schema.model_validate({'verdicts':[decision]})
        decision['status']='uncertain'
        with pytest.raises(ValueError,match='Owner policy explicitly permits'):
            schema.model_validate({'verdicts':[decision]})
        # Genuine contradictions can still cite the actual source that establishes them.
        actual={**decision,'status':'confirmed','source_id':'role:0',
                'reason':'The original role source explicitly reports a different outcome for this same claim.'}
        assert schema.model_validate({'verdicts':[actual]}).verdicts[0].status=='confirmed'
        decision.update(status='rejected',reason='The same-bullet tag records this authorized draft estimate; it still awaits candidate confirmation.')
        calls.append(True)
        return schema.model_validate({'verdicts':[decision]})
    monkeypatch.setattr(R.llm,'structured_invoke',invoke)
    assert R.adjudicate(ctx,f,[finding])==[] and calls==[True]


@pytest.mark.parametrize('assumption', [
    'The role may not typically involve global IT infrastructure projects.',
    'The role may not align with IT support responsibilities.',
])
def test_job_family_assumptions_cannot_be_confirmed_as_source_conflicts(tmp_path,monkeypatch,assumption):
    from jobagent.tools import document_review as R,incremental_documents as I
    ctx=context(tmp_path);f=current()
    finding=M.Finding(agent='experience',severity='error',claim_quote=f.roles[0].bullets[0].text,
                      issue=assumption)
    monkeypatch.setattr(I,'review_model',lambda *args,**kwargs:object())
    def invoke(model,schema,messages,**kwargs):
        value={'finding':0,'claim_id':'experience','source_id':'role:0','status':'confirmed','reason':assumption}
        with pytest.raises(ValueError,match='not an exclusive job-family taxonomy'):
            schema.model_validate({'verdicts':[value]})
        value.update(status='rejected',reason='The original title does not rule out this kind of technical work.')
        return schema.model_validate({'verdicts':[value]})
    monkeypatch.setattr(R.llm,'structured_invoke',invoke)
    assert R.adjudicate(ctx,f,[finding])==[]


def test_actual_site_conflict_preserves_its_quote_and_exact_repair_target(tmp_path,monkeypatch):
    from jobagent.tools import document_review as R,incremental_documents as I
    ctx=context(tmp_path);f=current()
    f.roles[0].bullets[1].text='Provided Python service desk support for the Horsens site.'
    quote=f.roles[0].bullets[1].text
    finding=M.Finding(agent='experience',severity='error',claim_quote=quote,
                      issue='The target employer site was copied into the previous employer accomplishment.')
    monkeypatch.setattr(I,'review_model',lambda *args,**kwargs:object())
    def invoke(model,schema,messages,**kwargs):
        return schema.model_validate({'verdicts':[{'finding':0,'claim_id':'experience','source_id':'role:0',
            'status':'confirmed','reason':'The protected role source identifies another employer and site.'}]})
    monkeypatch.setattr(R.llm,'structured_invoke',invoke)
    kept=R.adjudicate(ctx,f,[finding])
    assert len(kept)==1 and kept[0].severity=='error' and kept[0].claim_quote==quote
    task=M._finding_task(f,kept[0])
    assert task.startswith('role_0 bullet 2 ') and quote in task
    f.roles[0].bullets[0].text=quote
    assert not M._finding_task(f,kept[0]).startswith('role_'), 'Ambiguous quotes must not invent a target'


def test_layout_passes_bound_semantic_target_to_the_repair_agent(tmp_path,monkeypatch):
    ctx=context(tmp_path);f=current();quote=f.roles[0].bullets[1].text
    finding=M.Finding(agent='experience',severity='error',claim_quote=quote,issue='A concrete source conflict.')
    monkeypatch.setattr(M,'render',lambda state:(state['f'],'draft',[],1,''))
    monkeypatch.setattr(M.layout,'check',lambda _:M.layout.Layout(pages=1,free_pt=0))
    monkeypatch.setattr(M.layout,'review',lambda *args,**kwargs:[])
    monkeypatch.setattr(M,'_reviewed_content',lambda *args:{'content_findings':[finding],
                         'semantic_hard':['A concrete source conflict.'],'content_error':''})
    result=M.check_layout({'ctx':ctx,'f':f})
    assert any(task.startswith('role_0 bullet 2 ') and quote in task for task in result['tasks']['experience'])


def test_default_missing_coverage_uses_a_patch_that_updates_duty_references(tmp_path,monkeypatch):
    ctx=context(tmp_path);f=current();captured=[]
    monkeypatch.setattr(T,'facts_block',lambda:'Owner policy')
    monkeypatch.setattr(M.llm,'writer',lambda *a,**kw:object())
    def invoke(ctx,stage,model,schema,messages,**kw):
        captured.append((schema,messages,kw))
        return schema.model_validate({'fixes':[{'role':0,'bullet':2,
            'text':f.roles[0].bullets[1].text,'duties':[1]}]})
    monkeypatch.setattr(M,'_invoke',invoke)
    _,out=M._run_agent(ctx,'experience',f,['REQUIRED JD item indices not covered by any NEW bullet: [1].'],'')
    assert isinstance(out,M.IncrementalRepair)
    assert 'current_coverage' in captured[0][1][-1].content
    captured[0][2]['validator'](out)
    updated=M._merge(ctx,f,{'experience':out})
    assert updated.roles[0].bullets[1].duties==[1]
    assert f.roles[0].bullets[1].duties==[]
    assert T.fill_checks(ctx['r'],ctx['jd'],updated)[0]==[]


def test_default_repair_stops_unchanged_content_but_allows_coverage_progress(tmp_path,monkeypatch):
    ctx=context(tmp_path);f=current()
    monkeypatch.setattr(M,'_run_agent',lambda *args:('experience',None))
    result=M.edit_sections({'ctx':ctx,'f':f,'tasks':{'experience':['Fix required coverage']}})
    assert result['layout_pass']==M.LAYOUT_PASSES
    patch=M.IncrementalRepair(fixes=[M.IncrementalBulletFix(role=0,bullet=2,
        text=f.roles[0].bullets[1].text,duties=[1])])
    monkeypatch.setattr(M,'_run_agent',lambda *args:('experience',patch))
    result=M.edit_sections({'ctx':ctx,'f':f,'tasks':{'experience':['Fix required coverage']}})
    assert 'layout_pass' not in result
    assert result['f'].roles[0].bullets[1].duties==[1]


def test_default_coverage_only_patch_cannot_spend_a_round_on_cosmetic_changes(tmp_path,monkeypatch):
    ctx=context(tmp_path);f=current();checked=[]
    monkeypatch.setattr(T,'facts_block',lambda:'Owner policy')
    monkeypatch.setattr(M.llm,'writer',lambda *a,**kw:object())
    def invoke(ctx,stage,model,schema,messages,**kw):
        patch=schema.model_validate({'fixes':[{'role':0,'bullet':1,
            'text':'Built Python services, reducing failed requests by 25%.','duties':[0],'estimated':['25%']}]})
        with pytest.raises(ValueError,match='Coverage-only repair must clear'):
            kw['validator'](patch)
        checked.append(True)
        return None
    monkeypatch.setattr(M,'_invoke',invoke)
    M._run_agent(ctx,'experience',f,['REQUIRED JD item indices not covered by any NEW bullet: [1].'],'')
    assert checked==[True]


def test_wording_repairs_do_not_ask_the_model_to_retag_accepted_duties(tmp_path,monkeypatch):
    ctx=context(tmp_path);f=current();checked=[]
    monkeypatch.setattr(T,'facts_block',lambda:'Owner policy')
    monkeypatch.setattr(M.llm,'writer',lambda *a,**kw:object())
    def invoke(ctx,stage,model,schema,messages,**kw):
        assert schema is T.Repair
        assert 'wording-only repair' in messages[-1].content
        result=schema.model_validate({'fixes':[{'role':0,'bullet':1,
            'text':'Built Python services, reducing failed requests by 25%.','estimated':['25%']}]})
        kw['validator'](result);checked.append(True);return result
    monkeypatch.setattr(M,'_invoke',invoke)
    _,patch=M._run_agent(ctx,'experience',f,['role_0 bullet 1: correct the result wording.'],'')
    updated=M._merge(ctx,f,{'experience':patch})
    assert checked==[True] and updated.roles[0].bullets[0].duties==[0]
    assert updated.roles[0].bullets[0].estimated==['25%']
    assert updated.roles[0].bullets[1:]==f.roles[0].bullets[1:]
    bad=T.Repair(fixes=[T.BulletFix(role=9,bullet=1,text='Built Python systems.')])
    with pytest.raises(ValueError,match='existing role'):M.retain_repair_coverage(f,bad)


def test_wording_repairs_preserve_an_empty_source_backfill_annotation():
    f=current()
    patch=T.Repair(fixes=[T.BulletFix(role=0,bullet=2,text='Validated OpenCV image inputs to prevent malformed frames.')])
    bound=M.retain_repair_coverage(f,patch)
    assert bound.fixes[0].duties==[]
    assert f.roles[0].bullets[1].duties==[]


@pytest.mark.parametrize('drop_existing',[True,False])
def test_optional_skills_padding_cannot_erase_the_existing_jd_skills(tmp_path,monkeypatch,drop_existing):
    ctx=context(tmp_path);f=current();before=f.model_dump();logged=[]
    ctx['log']=logged.append
    monkeypatch.setattr(M.llm,'writer',lambda *a,**kw:object())
    monkeypatch.setattr(M,'_section_messages',lambda *a:[])
    proposed=[line.model_copy(deep=True) for line in f.skills]
    if drop_existing:proposed[1]=T.SkillLine(category='Cloud',terms=['Azure'])
    else:proposed[0].terms.append('TypeScript')
    result=M.SkillsOut(skills=proposed)
    monkeypatch.setattr(M,'_invoke',lambda *a,**kw:result)
    _,out=M._run_agent(ctx,'skills',f,['Short skills lines: add fitting owned terms.'],'')
    if drop_existing:
        assert out is None and any('removed existing skills' in line for line in logged)
    else:assert out is result
    assert f.model_dump()==before
    # Correctness repairs still have authority to remove an erroneous skill.
    assert M._run_agent(ctx,'skills',f,['Correct the erroneous category.'],'')[1] is result


def test_plain_problem_counts_are_estimates_even_when_latex_comments_contain_the_number():
    r=T.parse(TEX+'\n% section heading spacing: 15pt\n');f=current()
    jd=JobDescription(title='Engineer',company='Acme',responsibilities=['Build Python services.'])
    f.roles[0].bullets[0]=T.FillBullet(text='Solved 15+ technical problems using Python and SQL.',duties=[0])
    T.fill_checks(r,jd,f)
    assert '15+ technical problems' in f.roles[0].bullets[0].estimated


def test_partial_quality_repairs_keep_real_progress_without_accusing_reworded_old_defects(tmp_path):
    ctx=context(tmp_path);f=current()
    f.roles[0].bullets[1].text='Prepared OpenCV image arrays for model development.'
    f.roles[0].bullets[2].text='Configured PostgreSQL connections for internal applications.'
    patch=T.Repair(fixes=[
        T.BulletFix(role=0,bullet=2,text='Validated OpenCV inputs, reducing malformed images by 20%.',estimated=['20%']),
        T.BulletFix(role=0,bullet=3,text='Prepared PostgreSQL queries for internal applications.')])
    bound=M.retain_repair_coverage(f,patch)
    M.validate_incremental_repair(f,ctx['jd'],bound,template=ctx['r'])
    before=f.model_copy(deep=True)
    M.apply_incremental_repair(f,bound)
    assert len(T.quality(ctx['r'],ctx['jd'],f))==1
    assert 'role_0 bullet 3' in T.quality(ctx['r'],ctx['jd'],f)[0]
    cosmetic=T.Repair(fixes=[T.BulletFix(role=0,bullet=3,text='Configured PostgreSQL queries for reporting applications.')])
    with pytest.raises(ValueError,match='Quality-only repair must resolve'):
        M.validate_incremental_repair(f,ctx['jd'],M.retain_repair_coverage(f,cosmetic),
            template=ctx['r'],require_quality_progress=True)
    regression=T.Repair(fixes=[T.BulletFix(role=0,bullet=1,text='Configured Python services for internal applications.')])
    with pytest.raises(ValueError,match='introduced quality defects'):
        M.validate_incremental_repair(before,ctx['jd'],M.retain_repair_coverage(before,regression),template=ctx['r'])


def test_quality_identity_retains_the_rule_and_its_quoted_explanation():
    detail='has a metric-direction contradiction: claimed ("increased latency") as an improvement'
    issue=f'role_0 bullet 1 ("Changed Python services.") {detail}'
    assert M._quality_keys([issue])=={f'role_0 bullet 1 {detail}'}


def test_one_bullet_with_two_quality_findings_gets_one_combined_repair_request(tmp_path,monkeypatch):
    ctx=context(tmp_path);f=current()
    f.roles[0].bullets[1].text='Coordinated fabrication and installation activities to meet designs.'
    issues=T.quality(ctx['r'],ctx['jd'],f)
    assert len(issues)==2
    monkeypatch.setattr(T,'facts_block',lambda:'Owner policy')
    prompt=T.build_repair_prompt(ctx['r'],ctx['jd'],f,issues)[1].content
    assert prompt.count('TARGET role_0 bullet 2')==1
    assert all(issue in prompt for issue in issues)
    assert 'ONE fix' in prompt


def test_quality_repair_never_requests_more_distinct_targets_than_the_schema_can_return(tmp_path,monkeypatch):
    ctx=context(tmp_path);f=current();ctx['r'].roles=[ctx['r'].roles[0]]*3
    f.roles=[T.FillRole(role=i,bullets=[T.FillBullet(text='Configured Python connections for internal applications.',duties=[])
                                    for j in range(3)]) for i in range(3)]
    issues=T.quality(ctx['r'],ctx['jd'],f)
    monkeypatch.setattr(T,'facts_block',lambda:'Owner policy')
    prompt=T.build_repair_prompt(ctx['r'],ctx['jd'],f,issues)[1].content
    assert prompt.count('TARGET role_')==T.REPAIR_LIMIT
    assert '1 target(s) deferred' in prompt
    assert not any(issue in prompt for issue in issues if issue.startswith('role_2 bullet 3'))


@pytest.mark.parametrize('inline',[True,False])
def test_a_skill_never_lists_itself_as_its_own_concrete_tool(inline):
    line=T.SkillLine(category='Design and Simulation',terms=['AutoCAD (AutoCAD)' if inline else 'AutoCAD'],
        tools_for=[] if inline else [T.ToolsFor(term='AutoCAD',tools=['AutoCAD'])])
    assert line.render()==['AutoCAD']


def test_default_full_coverage_fallback_validates_actual_result_before_acceptance(tmp_path,monkeypatch):
    from test_multi_agent import _coverage_repair_fixture,_coverage_template
    jd,f=_coverage_repair_fixture();checked=[]
    ctx={'r':_coverage_template(),'jd':jd,'job_dir':tmp_path,'_require_coverage':True,
         'models':{'experience':'fixture'},'log':lambda _:None}
    monkeypatch.setattr(M.llm,'writer',lambda *a,**kw:object())
    monkeypatch.setattr(M,'_section_messages',lambda *a:[])
    def invoke(ctx,stage,model,schema,messages,**kw):
        assert kw['first']=='json_mode'
        with pytest.raises(ValueError,match='Coverage rewrite must cover'):
            kw['validator'](NS(role_0=f.roles[0].bullets))
        bullets=[b.model_copy(deep=True) for b in f.roles[0].bullets]
        bullets[0].duties=[0,2]
        result=NS(role_0=bullets)
        kw['validator'](result);checked.append(True);return result
    monkeypatch.setattr(M,'_invoke',invoke)
    _,out=M._run_agent(ctx,'experience',f,['Add bullets and rewrite the whole experience section.'],'')
    assert out is not None and checked==[True]


def card(name,title,summary):
    return {'full_name':'me/'+name,'url':'https://github.com/me/'+name,'title':title,'summary':summary,
            'readme':'','tech_stack':['Python'],'fields':['Software'],'owned':True,'kind':'application',
            'substance':4,'results':[],'created_at':'2025-01-01T00:00:00Z'}


def test_title_repair_uses_full_source_identity_when_its_canonical_stem_is_bare():
    cards=[card('InternshipChatbot',
        'InternshipChatbot — Local RAG Chatbot for the Helios Scholar Internship and Handbook',
        'A local handbook chatbot.'),
        card('hiring','hiring — Salary Prediction ML Model Deployment','Predicts salaries from applicant inputs.')]
    st={'kept':2,'ranked':[{'repo':c['full_name']} for c in cards],
        'evidence':{c['full_name'].casefold():P.evidence_snapshot(c) for c in cards}}
    titles=M._readable_titles(st,[1,2])
    assert titles=={1:'Internship Chatbot',2:'hiring — Salary Prediction ML Model Deployment'}
    assert all(P.title_supported(t,cards[i-1]) for i,t in titles.items())


def project_world(monkeypatch):
    cards=[card('telemetry','Telemetry Service',
        'The telemetry service uses Python to collect device messages and store them for later analysis. '
        'It validates each incoming payload against the configured schema and rejects malformed events before storage. '
        'A command line interface lets developers replay captured messages and investigate failures without connecting physical devices.'),
        card('scheduler','Task Scheduler',
        'The task scheduler uses Python to organize dependent background jobs and execute eligible work. '
        'It records task state and error details so operators can identify failed work and restart a selected job. '
        'A local command line interface exposes pending and completed jobs without requiring a separate web application.'),
        card('tiny','Tiny Script','Prints hello.')]
    refresh=[];invocations=[]
    monkeypatch.setattr(P.repo_cards,'refresh',lambda *a,**kw:refresh.append(a[0]) or cards)
    monkeypatch.setattr(P.repo_cards,'rank',lambda *a,**kw:[(1,c) for c in cards])
    def invoke(*args,**kwargs):
        invocations.append(args)
        return P.Projects(projects=[P.ProjectPick(repo=c['full_name'],title=c['title'],stack=['Python'],
               paragraph_sentences=[1]) for c in cards[:2]],notes='Source-grounded choices')
    monkeypatch.setattr(P.llm,'structured_invoke',invoke)
    return cards,refresh,invocations


def test_usable_same_repo_fallback_avoids_repeated_impossible_sentence_requests(monkeypatch):
    cards,refresh,calls=project_world(monkeypatch)
    chosen=P.choose(NS(tex=''),JobDescription(title='Engineer',company='Acme'),object(),'me',log=lambda _:None)
    assert len(calls)==1
    assert 'me/tiny' not in calls[0][2][1].content
    assert len(chosen.entries)==2
    by_name={c['full_name']:c for c in cards}
    assert all(P.bound_text(e.paragraph,by_name[e.repo]) is not None and len(e.paragraph)>=P.FULL_FLOOR
               for e in chosen.entries)


def test_repository_refresh_is_shared_only_within_this_account_and_generation(monkeypatch):
    cards,refresh,calls=project_world(monkeypatch);sources={}
    for _ in range(2):
        P.choose(NS(tex=''),JobDescription(title='Engineer',company='Acme'),object(),'me',
                 log=lambda _:None,source_cache=sources)
    assert refresh==['me']
    sources['user']='different-account'
    P.choose(NS(tex=''),JobDescription(title='Engineer',company='Acme'),object(),'me',
             log=lambda _:None,source_cache=sources)
    assert refresh==['me','me']


@pytest.mark.parametrize('terms',[[''],['Machine Learning']])
def test_empty_rendered_skill_lines_fail_before_they_can_be_published(terms):
    with pytest.raises(ValidationError,match='real rendered skills'):
        T.SkillLine(category='Machine Learning',terms=terms)


def test_document_roles_inherit_writer_without_using_unrelated_planner(monkeypatch):
    from jobagent.config import Settings
    settings=Settings(model_writer='writer-a',model_planner='planner-b',_env_file=None)
    assert settings.document_reviewer=='writer-a'
    settings.model_document_reviewer='review-c'
    assert settings.document_reviewer=='review-c'
    assert settings.repo_card_deadline_s>0


def test_letter_cannot_be_rebound_to_a_different_resume_by_refresh(tmp_path,monkeypatch):
    from test_documents import PDF,GOOD_RESUME,MET
    monkeypatch.setattr(D,'_template_problem',lambda _: '')
    for name,data in [('resume.pdf',PDF),('cover_letter.pdf',PDF),('resume.tex',b'old resume')]:
        (tmp_path/name).write_bytes(data)
    binding={'tex_sha256':hashlib.sha256(b'old resume').hexdigest(),'pdf_sha256':hashlib.sha256(PDF).hexdigest()}
    kwargs=dict(resume=GOOD_RESUME,letter={'issues':[],'resume_binding':binding},ats=MET,policy='warn',target=90)
    result=D.assess(tmp_path,**kwargs)
    assert result['valid']
    D.save(tmp_path,result)
    (tmp_path/'resume.tex').write_text('changed resume')
    monkeypatch.setattr(D,'resume_findings',lambda _: {'evidence':True,'reason':'','hard':[],'claims':[]})
    result=D.refresh(tmp_path,'warn',90)
    assert not result['valid']
    assert any('different resume version' in x for x in result['blockers'])


def test_changed_resume_during_letter_generation_removes_stale_letter(tmp_path,monkeypatch):
    from test_generation_reliability import letter_world,letter
    def compile_pdf(tex,directory,**kwargs):
        (directory/'cover_letter.pdf').write_bytes(b'compiled')
        (directory/'resume.tex').write_text('changed during generation')
        return 1,''
    letter_world(tmp_path,monkeypatch,[letter('Dear Team')],lambda *a,**kw:[],compile_pdf)
    with pytest.raises(RuntimeError,match='source inputs changed'):
        C.write(tmp_path,NS(),'',object(),rounds=1,log=lambda _:None)
    assert not (tmp_path/'cover_letter.pdf').exists()


def test_legacy_keeps_better_one_page_candidate_even_if_coverage_never_completes(tmp_path,monkeypatch):
    from jobagent.steps import tailor as legacy
    from jobagent.tools import skillgraph,layout
    data=tmp_path/'data';state=tmp_path/'state';job=tmp_path/'job'
    (data/'templates').mkdir(parents=True);(state/'companies').mkdir(parents=True);job.mkdir()
    (data/'templates/resume.tex').write_text(TEX)
    from datetime import UTC,datetime
    from jobagent.tools import research
    profile=research.CompanyProfile(name='Acme',website='https://acme.example',
        what_they_do=[research.Claim(text='Builds reliable developer tools',sources=[1])],
        sources={1:{'kind':'official','url':'https://acme.example/about'}},researched_at=datetime.now(UTC).isoformat())
    (state/'companies/acme.json').write_text(profile.model_dump_json())
    (state/'companies/acme.md').write_text(research.render_md(profile))
    jd=JobDescription(title='Data Engineer',company='Acme',responsibilities=['Build Python APIs.','Operate Kubernetes services.'])
    (job/'jd.json').write_text(jd.model_dump_json())
    monkeypatch.setattr(get_settings(),'data_dir',data);monkeypatch.setattr(get_settings(),'state_dir',state)
    monkeypatch.setattr(P,'projects_span',lambda _:None)
    monkeypatch.setattr(skillgraph,'for_tailor',lambda *a:{})
    monkeypatch.setattr(skillgraph,'guard_resume',lambda *a:None)
    monkeypatch.setattr(T.llm,'writer',lambda *a,**kw:object())
    calls=[]
    good=['Built Python APIs, reducing latency by 20%.','Validated Python payloads to prevent malformed requests.',
          'Automated Python checks, reducing duplicate uploads by 10%.']
    def invoke(model,schema,*args,**kwargs):
        if schema is T.Repair:raise M.llm.StructuredError('No usable repair','content')
        calls.append(1);texts=good if len(calls)==1 else ['Worked with Python services.']*3
        return schema.model_validate({'summary':'Data Engineer with Python experience building reliable services.',
            'role_0':[{'text':t,'duties':[0]} for t in texts],
            'skills':[{'category':'Languages','terms':['Python']},{'category':'Containers','terms':['Kubernetes']},
                      {'category':'Databases','terms':['PostgreSQL']}],'notes':''})
    monkeypatch.setattr(T.llm,'structured_invoke',invoke)
    def compile_pdf(tex,directory,**kw):
        (directory/'resume.tex').write_text(tex);(directory/'resume.pdf').write_bytes(tex.encode())
        (directory/'resume.layout.json').write_text('{"free_pt":5}')
        return 1,''
    monkeypatch.setattr(T,'compile_pdf',compile_pdf)
    monkeypatch.setattr(layout,'check',lambda _:NS(issues=[],free_pt=5,short_skills=[]))
    monkeypatch.setattr(layout,'review',lambda *a,**kw:[])
    result=legacy.main(str(job),'acme',ats=False,letter=False,log=lambda _:None)
    saved=T.Filled.model_validate_json((job/'filled.json').read_text())
    assert len(calls)==5
    assert [b.text for b in saved.roles[0].bullets]==good
    assert result['uncovered']==[1]  # preserving a better draft must not fabricate success
    assert (job/'resume.pdf').read_bytes()==(job/'resume.tex').read_bytes()


def test_safe_owned_skill_allocation_is_not_blocked_by_unrelated_experience_findings(tmp_path,monkeypatch):
    ctx=context(tmp_path);ctx['graph']={'owned':[{'skill':'Redis','via':'Databases','score':2}]}
    f=current();f.roles[0].bullets[1].text='Used Python.';f.roles[0].bullets[2].text='Used PostgreSQL.'
    lay=M.layout.Layout(pages=1,free_pt=0,short_skills=['Databases'],skill_fill={'Databases':.3})
    monkeypatch.setattr(M,'render',lambda state:(state['f'],'draft',[],1,''))
    monkeypatch.setattr(M.layout,'check',lambda _:lay)
    monkeypatch.setattr(M.layout,'review',lambda *a,**kw:[])
    monkeypatch.setattr(M,'_reviewed_content',lambda *a: {'content_findings':[],'semantic_hard':[],'content_error':''})
    calls=[]
    def allocate(state,f,tex,problems,pages,error,layout,attempt):
        calls.append(attempt)
        return f,tex,problems,pages,error,layout
    monkeypatch.setattr(M,'_allocate_graph_skills',allocate)
    result=M.check_layout({'ctx':ctx,'f':f})
    assert result['tasks']['experience']
    assert calls==[1]


@pytest.mark.parametrize('failure',[False,True])
def test_optional_visual_review_records_its_pdf_and_bounded_actual_outcome(tmp_path,monkeypatch,failure):
    from jobagent.tools import layout
    pdf=tmp_path/'resume.pdf';pdf.write_bytes(b'the actual PDF');report={};calls=[]
    monkeypatch.setattr(layout,'page_png',lambda _:b'image')
    monkeypatch.setattr(M.llm,'writer',lambda *a,**kw:object())
    def invoke(*args,**kwargs):
        calls.append(kwargs)
        if failure:raise M.llm.StructuredError('vision timed out','timeout')
        return layout.VisualReview(issues=[])
    monkeypatch.setattr(M.llm,'structured_invoke',invoke)
    assert layout.review(pdf,report=report)==[]
    assert calls[0]['deadline_s']==get_settings().document_vision_deadline_s
    assert report['status']==('unavailable' if failure else 'complete')
    assert report['pdf_sha256']==hashlib.sha256(pdf.read_bytes()).hexdigest()


def test_stale_visual_result_is_not_reported_as_a_clean_final_pdf(tmp_path,monkeypatch):
    from jobagent.tools import layout
    pdf=tmp_path/'resume.pdf';pdf.write_bytes(b'original');report={}
    monkeypatch.setattr(layout,'page_png',lambda _:b'image')
    monkeypatch.setattr(M.llm,'writer',lambda *a,**kw:object())
    def invoke(*args,**kwargs):
        pdf.write_bytes(b'changed');return layout.VisualReview(issues=[])
    monkeypatch.setattr(M.llm,'structured_invoke',invoke)
    assert layout.review(pdf,report=report)==[]
    assert report['status']=='unavailable' and report['error']=='ValueError'


def test_visual_unavailability_stays_visible_in_document_manifest(tmp_path,monkeypatch):
    from test_documents import PDF,GOOD_RESUME,GOOD_LETTER,MET
    for name in ['resume.pdf','cover_letter.pdf']:(tmp_path/name).write_bytes(PDF)
    monkeypatch.setattr(D,'_template_problem',lambda _: '')
    result=D.assess(tmp_path,resume={**GOOD_RESUME,'visual_review':{'status':'unavailable','model':'vision'}},
        letter=GOOD_LETTER,ats=MET,policy='warn',target=90)
    assert result['valid']  # optional is not a mandatory content/layout pass
    assert any('Visual review unavailable' in x for x in result['warnings'])
    assert result['resume']['visual_review']['status']=='unavailable'


def test_default_invoke_binds_validation_in_schema_without_leaking_cache_arguments(monkeypatch):
    from pydantic import BaseModel
    class Output(BaseModel):value:int
    calls=[]
    def provider(model,schema,messages,**kwargs):
        calls.append(kwargs)
        assert 'validator' not in kwargs
        return schema.model_validate({'value':3})
    monkeypatch.setattr(M.llm,'structured_invoke',provider)
    def validate(result):
        if result.value!=3:raise ValueError('wrong value')
    result=M._invoke({},'experience',object(),Output,[],validator=validate,first='json_mode')
    assert result.value==3 and calls==[{'first':'json_mode'}]
    with pytest.raises(ValidationError,match='wrong value'):
        M._invoke({},'experience',object(),Output,[],validator=lambda _: (_ for _ in ()).throw(ValueError('wrong value')))


def test_skill_tools_print_once_even_when_the_category_term_flattens_its_tools():
    line=T.SkillLine(category='Machine Vision',terms=['OpenCV','computer vision','image processing','machine vision'],tools_for=[
        T.ToolsFor(term='computer vision',tools=['OpenCV','HALCON']),
        T.ToolsFor(term='image processing',tools=['OpenCV','ImageJ']),
        T.ToolsFor(term='machine vision',tools=['HALCON','OpenCV'])])
    text=', '.join(line.render())
    assert text.count('OpenCV')==text.count('HALCON')==text.count('ImageJ')==1
    assert 'computer vision' in text and 'image processing' in text


def test_unused_tool_mapping_cannot_erase_a_real_standalone_skill():
    line=T.SkillLine(category='Libraries',terms=['OpenCV'],
        tools_for=[T.ToolsFor(term='Image Processing',tools=['OpenCV'])])
    assert line.render()==['OpenCV']


@pytest.mark.parametrize('accusation,quote,valid',[
    ('Claims a custom face-swap pipeline.','custom face-swap pipeline',False),
    ('A hidden short description invents a web frontend.','a web frontend',False),
    ('The printed description needs a source check.','Built Python image filters.',True)])
def test_default_review_cannot_accuse_source_context_or_an_unused_variant(tmp_path,monkeypatch,accusation,quote,valid):
    from jobagent.tools import document_review
    ctx=context(tmp_path);f=current()
    (tmp_path/'projects.json').write_text(json.dumps({'kept':1,'short':[], 'ranked':[{
        'repo':'me/vision','title':'Vision Project','stack':['Python'],
        'paragraph':'Built Python image filters.','short':'Implemented a web frontend.'}]}))
    ctx['cards']={'me/vision':{'full_name':'me/vision','summary':'Source includes a custom face-swap pipeline.'}}
    monkeypatch.setattr(T,'facts_block',lambda:'Owner policy')
    monkeypatch.setattr(M.llm,'writer',lambda *a,**kw:object())
    def provider(model,schema,messages,**kwargs):
        assert 'DISPLAYED CLAIMS' in messages[-1].content
        return schema.model_validate({'findings':[{'agent':'projects','severity':'error',
                                                  'issue':accusation,'claim_quote':quote}]})
    monkeypatch.setattr(M.llm,'structured_invoke',provider)
    judged=[]
    monkeypatch.setattr(document_review,'adjudicate',lambda ctx,f,findings:judged.extend(findings) or findings)
    if valid:
        out=M.content_review(ctx,f)
        assert out and judged[0].claim_quote==quote
    else:
        with pytest.raises(ValidationError,match='actual displayed claim'):
            M.content_review(ctx,f)
        assert judged==[]
