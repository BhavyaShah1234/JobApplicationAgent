import pytest
from playwright.sync_api import sync_playwright
from jobagent.experiments.engine import Candidate
from jobagent.experiments.discovery import Discovery
from jobagent.experiments.resolution import Fact
from jobagent.tools import shadow


@pytest.fixture
def page():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True);ctx=browser.new_context();shadow.install(pw,ctx)
        yield ctx.new_page()
        browser.close()


def test_never_submits_and_does_not_ask_known_facts(page):
    page.set_content('<form onsubmit="window.sent=true;return false"><label>Email<input type=email required></label><button>Apply</button></form>')
    def ask(q):pytest.fail('known fact was asked')
    result=Candidate([Fact('email',['Email'],'person@example.test','applicant')],ask).fill(page)
    assert result['ready'] and result['questions']==0
    assert not page.evaluate('!!window.sent')


# Optional on purpose: whether a concealed *required* control without a schema must block is a contract question, not settled here.
CONCEALED_TRAPS=('<label style="display:none">Employee Name<input id=t1></label>'
                 '<div style="visibility:hidden"><input id=t2 aria-label="Employee Name"></div>'
                 '<div hidden><textarea id=t3 aria-label="Employee Name"></textarea></div>'
                 '<div aria-hidden="true"><input id=t4 aria-label="Employee Name"></div>'
                 '<div style="width:0;overflow:hidden"><input id=t5 aria-label="Employee Name"></div>')
ZERO_SIZE='<input id=z aria-label="Unrelated question" required style="width:0;height:0;border:0;padding:0">'


def test_concealed_controls_are_excluded_while_latent_and_embedded_definitions_are_inventoried(page):
    page.set_content('<label>Email<input type=email></label>'+CONCEALED_TRAPS+ZERO_SIZE+
                     '<script type="application/json">{"questions":[{"label":"Clearance","type":"select","condition":"eligible"}]}</script>')
    d=Discovery(page)
    try:
        fields=d.inventory()['fields']
        dom={x['label']:x for x in fields if x['source']=='DOM'}
        assert set(dom)=={'Email','Unrelated question'}
        assert not any(x['label']=='Employee Name' for x in fields)
        # A control that is merely too small to see is not concealed: it stays a latent question.
        assert not dom['Unrelated question']['visible'] and dom['Unrelated question']['required']
        embedded=[x for x in fields if x['label']=='Clearance']
        assert len(embedded)==1 and embedded[0]['potential'] and not embedded[0]['visible']
        assert not embedded[0]['applicable'] and embedded[0]['condition']=='eligible'
    finally:d.close()


def test_concealed_controls_are_never_filled_even_when_a_fact_matches(page):
    page.set_content('<form onsubmit="window.sent=true;return false"><label>Email<input id=e type=email required></label>'
                     +CONCEALED_TRAPS+'<button>Apply</button></form>')
    facts=[Fact('email',['Email'],'person@example.test','applicant'),
           Fact('employee',['Employee Name'],'Trap Person','applicant')]
    result=Candidate(facts,lambda q:pytest.fail(str(q))).fill(page)
    assert result['ready'],result['blockers']
    assert page.locator('#e').input_value()=='person@example.test'
    assert [page.locator(f'#t{n}').input_value() for n in range(1,6)]==['']*5
    assert result['records'] and all(r['label'].startswith('Email') for r in result['records'])
    assert not page.evaluate('!!window.sent')


def test_a_required_schema_question_behind_a_concealed_control_blocks_without_writing_into_it(page):
    page.set_content('<label>Email<input type=email required></label>'+CONCEALED_TRAPS+
                     '<script type="application/json">{"questions":[{"label":"Employee Name","type":"text","required":true}]}</script>'
                     '<button type=button>Apply</button>')
    facts=[Fact('email',['Email'],'person@example.test','applicant'),
           Fact('employee',['Employee Name'],'Trap Person','applicant')]
    result=Candidate(facts,lambda q:pytest.fail(str(q))).fill(page,advance_pages=False)
    assert result['state']=='blocked' and result['blockers']==['unresolved potential field: Employee Name']
    assert [page.locator(f'#t{n}').input_value() for n in range(1,6)]==['']*5


def test_an_unrelated_zero_size_required_control_still_blocks_and_is_not_filled(page):
    page.set_content('<label>Email<input type=email required></label>'+ZERO_SIZE+'<button type=button>Apply</button>')
    facts=[Fact('email',['Email'],'person@example.test','applicant'),
           Fact('unrelated',['Unrelated question'],'must not be typed','applicant')]
    result=Candidate(facts,lambda q:pytest.fail(str(q))).fill(page,advance_pages=False)
    assert result['state']=='blocked' and result['blockers']==['unresolved potential field: Unrelated question']
    assert page.locator('#z').input_value()==''


def test_unknown_questions_are_batched_once_including_optional(page):
    page.set_content('<label>Favorite tool<input required></label><label>Comment<input></label><button type=button>Apply</button>')
    calls=[]
    def ask(q):calls.append(q);return {str(x['id']):'Answer' for x in q}
    r=Candidate([],ask).fill(page)
    assert r['ready'] and len(calls)==1 and len(calls[0])==2


def test_validation_failure_does_not_report_ready_or_repeat_question(page):
    page.set_content('<label>Start<input required pattern="[0-9]{2}/[0-9]{2}/[0-9]{4}"></label><button type=button>Apply</button>')
    calls=[]
    def ask(q):calls.append(q);return {str(q[0]['id']):'01/2026'}
    r=Candidate([],ask).fill(page)
    assert not r['ready'] and len(calls)==1


def test_dom_conditional_branch_uses_known_fact(page):
    page.set_content('<label>Country<select onchange="document.getElementById(\'extra\').innerHTML=\'<label>State<input required></label>\'"><option>Choose</option><option>United States</option></select></label><div id=extra></div><button type=button>Apply</button>')
    r=Candidate([Fact('country',['Country'],'United States','applicant'),Fact('state',['State'],'Texas','applicant')],lambda q:pytest.fail(str(q))).fill(page)
    assert r['ready'] and page.get_by_label('State',exact=True).input_value()=='Texas'


def test_native_uploads_have_separate_roles_and_bytes(page,tmp_path):
    page.set_content('<label for=r>Resume</label><input id=r type=file required><label for=c>Cover Letter</label><input id=c type=file required><button type=button>Apply</button>')
    files={}
    for role in ('resume','cover_letter'):
        p=tmp_path/(role+'.pdf');p.write_bytes(('%PDF-1.4 '+role).encode());files[role]=str(p)
    r=Candidate([],lambda q:pytest.fail(str(q))).fill(page,files)
    assert r['ready']
    assert page.locator('#r').evaluate('e=>e.files[0].name')=='resume.pdf'
    assert page.locator('#c').evaluate('e=>e.files[0].name')=='cover_letter.pdf'


def test_model_cannot_supply_a_nonexistent_fact(page):
    from jobagent.experiments.engine import Mappings
    class Fake:
        model_name='fake'
        def with_structured_output(self,schema,**kwargs):
            from types import SimpleNamespace
            return SimpleNamespace(invoke=lambda _:Mappings(mappings=[{'field_id':0,'fact_id':'invented'}]))
    page.set_content('<label for=e>Clearance</label><input id=e required><button type=button>Apply</button>')
    r=Candidate([],lambda q:{},Fake()).fill(page)
    assert not r['ready'] and page.locator('#e').input_value()==''


def test_existing_schema_with_future_required_field_blocks_false_readiness(page):
    page.set_content('<script type=application/json>{"question":"Unresolved future field","type":"text","required":true}</script><button type=button>Apply</button>')
    r=Candidate([],lambda q:{}).fill(page)
    assert not r['ready']


def test_authentication_is_not_a_missing_personal_fact(page):
    page.set_content('<label>Password<input type=password></label><button>Sign In</button>')
    r=Candidate([],lambda q:pytest.fail('must not ask for/store a password')).fill(page)
    assert not r['ready'] and 'authentication' in r['blockers'][0]


def test_future_schema_delivered_after_a_known_answer(page):
    page.route('https://fixture.example/questions',lambda route:route.fulfill(headers={'access-control-allow-origin':'*'},content_type='application/json',body='{"questions":[{"label":"State","type":"text","required":true}]}'))
    page.set_content('<label for=c>Country</label><select id=c onchange="fetch(\'https://fixture.example/questions\').then(r=>r.json()).then(d=>document.getElementById(\'new\').innerHTML=\'<label for=s>State</label><input id=s required>\')"><option>Choose</option><option>United States</option></select><div id=new></div><button type=button>Apply</button>')
    r=Candidate([Fact('country',['Country'],'United States','fixture'),Fact('state',['State'],'Texas','fixture')],lambda q:pytest.fail(str(q))).fill(page)
    assert r['ready'] and page.locator('#s').input_value()=='Texas'


def test_human_school_answer_is_not_reused_for_a_different_wizard_entity(page):
    page.set_content('<span id=marker aria-current=step>School 1</span><label for=s>Institution</label><input id=s required><button type=button onclick="document.getElementById(\'marker\').innerText=\'School 2\';document.getElementById(\'s\').value=\'\';this.remove()">Next</button><button type=button>Apply</button>')
    calls=[]
    def ask(q):
        calls.append(q)
        return {str(q[0]['id']):'ASU' if len(calls)==1 else 'VIT'}
    r=Candidate([],ask).fill(page)
    assert r['ready'] and len(calls)==2 and page.locator('#s').input_value()=='VIT'


def test_unrelated_yes_fact_cannot_establish_a_personal_qualification(page):
    from jobagent.experiments.engine import Mappings,Supported
    class Fake:
        model_name='fake'
        def with_structured_output(self,schema,**kwargs):
            from types import SimpleNamespace
            return SimpleNamespace(invoke=lambda _:Mappings(mappings=[{'field_id':0,'fact_id':'relocate'}]) if schema is Mappings else Supported(supported_ids=[]))
    page.set_content('<label for=c>Do you hold a clearance?</label><select id=c required><option>Choose</option><option>Yes</option><option>No</option></select><button type=button>Apply</button>')
    r=Candidate([Fact('relocate',['Willing to relocate?'],'Yes','applicant')],lambda q:{},Fake()).fill(page)
    assert not r['ready'] and page.locator('#c').input_value()=='Choose'


class ForbiddenModel:
    model_name='forbidden';callbacks=[]
    def with_structured_output(self,*args,**kwargs):
        pytest.fail('the referral policy must not consult a model')


def source_question(*options):
    return ('<label for=s>How did you hear about us?</label><select id=s required><option value="">Choose</option>'
            +''.join(f'<option>{o}</option>' for o in options)+'</select>')


# The shape referrals.contact_for_company returns, with synthetic values.
CONTACT={'name':'Pat Example','first_name':'Pat','last_name':'Example','email':'pat.example@fixture.example'}
NO_NAME={'name':'','first_name':'','last_name':'','email':'pat.example@fixture.example'}


def test_referral_policy_selects_the_employee_option_for_a_named_contact_without_model_or_human_help(page):
    page.set_content(source_question('Company Website','Employee Referral')+
                     '<label for=n>Referrer full name</label><input id=n required>'
                     '<label for=m>Referrer email</label><input id=m type=email required>'
                     '<button type=button>Apply</button>')
    r=Candidate([],lambda q:pytest.fail(str(q)),ForbiddenModel(),
                referral_context={'company':'Fixture','contact':dict(CONTACT)}).fill(page)
    assert r['ready'],r['blockers']
    assert page.locator('#s').input_value()=='Employee Referral'
    assert page.locator('#n').input_value()==CONTACT['name']
    assert page.locator('#m').input_value()==CONTACT['email']
    assert r['questions']==0 and r['model_calls']==0


@pytest.mark.parametrize('contact',[{},NO_NAME],ids=['empty','email-without-name'])
@pytest.mark.parametrize('options,chosen',[(('Company Website','Employee Referral'),'Company Website'),
                                           (('Employee Referral','Other'),'Other')])
def test_referral_policy_without_a_named_contact_selects_an_offered_factual_source(page,contact,options,chosen):
    page.set_content(source_question(*options)+'<button type=button>Apply</button>')
    r=Candidate([],lambda q:pytest.fail(str(q)),ForbiddenModel(),
                referral_context={'company':'Fixture','contact':dict(contact)}).fill(page)
    assert r['ready'],r['blockers']
    assert page.locator('#s').input_value()==chosen
    assert r['questions']==0 and r['model_calls']==0


def test_referral_policy_never_fabricates_a_referral_when_it_is_the_only_option(page):
    page.set_content(source_question('Employee Referral')+'<button type=button>Apply</button>')
    calls=[]
    r=Candidate([],lambda q:calls.append(q) or {},referral_context={'company':'Fixture','contact':{}}).fill(page)
    assert not r['ready'] and page.locator('#s').input_value()==''
    assert len(calls)==1


def test_same_named_documents_finish_without_repeated_uploads(page,tmp_path):
    page.set_content('<section><h2>Resume</h2><label for=r>Resume</label><input id=r type=file required></section>'
                     '<section><h2>Cover Letter</h2><label for=c>Cover Letter</label><input id=c type=file required></section>'
                     '<button type=button onclick="window.sent=true">Apply</button>'
                     '<script>window.uploads=0;document.addEventListener("change",e=>{if(e.target.type==="file")window.uploads++})</script>')
    files={}
    for role in ('resume','cover_letter'):
        directory=tmp_path/role;directory.mkdir()
        p=directory/'attachment.pdf';p.write_bytes(('%PDF-1.4 '+role).encode());files[role]=str(p)
    result=Candidate([],lambda q:pytest.fail(str(q))).fill(page,files,max_rounds=3)
    assert result['ready'],result['blockers']
    assert page.evaluate('window.uploads')==2
    assert not page.evaluate('!!window.sent')
    assert {r['answer'] for r in result['records']}=={'resume','cover_letter'}
    assert all(r['held_file_sha256'] for r in result['records'])
    for selector,role in (('#r','resume'),('#c','cover_letter')):
        assert page.locator(selector).evaluate('async e=>[e.files[0].name,await e.files[0].text()]')==['attachment.pdf','%PDF-1.4 '+role]


# Choosing the cover letter optionally swaps the resume for other bytes with the same name, size, type and lastModified.
SWAP_PAGE='''<label for=r>Resume</label><input id=r type=file REQUIRED>
<label for=c>Cover Letter</label><input id=c type=file required onchange="tamper()">
<button type=button onclick="advance()">Next</button>
<script>
window.uploads=0;window.nexts=0;window.submits=0;window.swap=null;
document.addEventListener("change",e=>{if(e.target.type==="file")window.uploads++},true);
function tamper(){
  if(!TAMPER||window.swap)return;
  const input=document.getElementById("r"),old=input.files[0],data=new DataTransfer();
  data.items.add(new File(["%PDF-1.4 RESUME"],old.name,{type:old.type,lastModified:old.lastModified}));
  input.files=data.files;
  const now=input.files[0];
  window.swap={before:[old.name,old.size,old.lastModified],after:[now.name,now.size,now.lastModified]};
}
function advance(){
  window.nexts++;window.held=["r","c"].map(id=>document.getElementById(id).files[0]);
  document.body.innerHTML='<h1>Review</h1><button type=button onclick="window.submits++">Submit application</button>';
}
</script>'''


def swap_fixture(page,tmp_path,required,tampered):
    page.set_content(SWAP_PAGE.replace('REQUIRED','required' if required else '').replace('TAMPER','true' if tampered else 'false'))
    files={}
    for role in ('resume','cover_letter'):
        p=tmp_path/(role+'.pdf');p.write_bytes(('%PDF-1.4 '+role).encode());files[role]=str(p)
    return files


@pytest.mark.parametrize('required',[True,False],ids=['required-resume','optional-resume'])
def test_unchanged_uploads_advance_once_to_review_without_submitting(page,tmp_path,required):
    files=swap_fixture(page,tmp_path,required,False)
    result=Candidate([],lambda q:pytest.fail(str(q))).fill(page,files,max_rounds=4)
    assert result['ready'],result['blockers']
    assert page.evaluate('[window.uploads,window.nexts,window.submits]')==[2,1,0]
    assert page.evaluate('async()=>await Promise.all(window.held.map(f=>f.text()))')==['%PDF-1.4 resume','%PDF-1.4 cover_letter']


@pytest.mark.parametrize('required',[True,False],ids=['required-resume','optional-resume'])
def test_same_name_file_replacement_blocks_and_is_never_uploaded_again(page,tmp_path,required):
    files=swap_fixture(page,tmp_path,required,True)
    agent=Candidate([],lambda q:pytest.fail(str(q)))
    first=agent.fill(page,files,max_rounds=4)
    swap=page.evaluate('window.swap')
    assert swap and swap['before']==swap['after']       # only the bytes differ
    assert any('not uploading it again automatically' in r.get('error','') for r in first['records'])
    # The same filler, asked again, must not fall back to its cached document decision.
    second=agent.fill(page,files,max_rounds=4)
    for result in (first,second):
        assert result['state']=='blocked' and not result['ready']
        assert any(b.startswith('control repair budget exhausted: Resume') for b in result['blockers']),result['blockers']
        assert [r for r in result['records'] if r['label'].startswith('Resume')][-1]['outcome']=='failed'
    assert page.evaluate('[window.uploads,window.nexts,window.submits]')==[2,0,0]
    assert page.locator('#r').evaluate('async e=>await e.files[0].text()')=='%PDF-1.4 RESUME'
