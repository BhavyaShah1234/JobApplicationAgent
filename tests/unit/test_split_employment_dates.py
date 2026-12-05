"""Month/day widgets render their own source date, never reuse a matching prefill."""
from dataclasses import replace
import pytest
from playwright.sync_api import sync_playwright
from jobagent.filling.facts import Fact,resolve,from_fact,FIRST_DAY_POLICY,key
from jobagent.tools import forms


@pytest.mark.parametrize('part,options,expected', [('Month',['December','January'],'December'),('Day',['7','18'],'7'),('Year',['2026','2027'],'2026')])
def test_split_availability_uses_clock_rule_instead_of_literal_list_fallback(part,options,expected):
    field=forms.Field(0,'combobox','Earliest Available Date '+part,options=options,section='Extra Information')
    fact=Fact('availability',['Earliest start date'],'','owner/availability',instructions="The coming Monday's date; in a list, 'immediately'.",reference_date='2026-12-04')
    result=resolve(field,[fact])
    assert result.value==expected and 'clock 2026-12-04' in result.source
    assert from_fact(field,replace(fact,reference_date='')).value is None
    assert from_fact(field,replace(fact,authority='resume')).value is None


def test_availability_components_cannot_borrow_employment_dates_or_fill_an_employer_record():
    field=forms.Field(0,'combobox','Earliest Available Date Year',section='Extra Information')
    work=Fact('job.start',['Start Date'],'2025-01-01','resume/job/start',section='Work Experience 1')
    availability=Fact('availability',['Earliest start date'],'2026-12-07','owner/availability')
    assert resolve(field,[work]).value is None
    assert resolve(replace(field,section='Work Experience 1'),[availability]).value is None


def test_whole_availability_list_still_uses_the_explicit_immediately_rule():
    field=forms.Field(0,'select','Earliest start date',options=['Immediately','In two weeks'])
    fact=Fact('availability',['Earliest start date'],'','owner/availability',instructions="The coming Monday's date; in a list, 'immediately'.",reference_date='2026-12-04')
    assert from_fact(field,fact).value=='Immediately'


@pytest.mark.parametrize('part,value,options,expected',[
    ('Month','12',['January','December'],'December'),('Month','Dec.',['January','December'],'December'),
    ('Day','7',['07','18'],'07'),('Year','2027',['2026','2027'],'2027'),
    ('Month','13',['January','December'],None),('Day','32',['7','18'],None),('Year','immediately',['2026'],None)])
def test_explicit_human_date_parts_remain_usable_without_inventing_a_full_date(part,value,options,expected):
    field=forms.Field(0,'combobox','Earliest Available Date '+part,options=options,section='Extra Information')
    fact=Fact('human.part',[field.label],value,'human',target_key=key(field))
    assert from_fact(field,fact).value==expected
    assert resolve(field,[fact]).value==expected
    assert from_fact(replace(field,identity='different-control'),fact).value is None


def test_human_component_answers_cannot_cross_records_or_override_a_conflict():
    field=forms.Field(0,'select','Start Date Month',options=['January','August'],section='Work Experience 2')
    answer=Fact('human.month',[field.label],'August','human',section=field.section,target_key=key(field))
    assert resolve(field,[answer]).value=='August'
    assert resolve(replace(field,section='Work Experience 1'),[answer]).value is None
    assert resolve(field,[replace(answer,authority='resume')]).value is None
    assert resolve(field,[answer,replace(answer,id='human.other',value='January')]).value is None


@pytest.mark.parametrize('part',['Month','Day','Year'])
def test_human_can_explicitly_clear_only_an_optional_date_component(part):
    field=forms.Field(0,'text','Start Date '+part,section='Work Experience 1')
    answer=Fact('human.clear',[field.label],'','human',section=field.section)
    assert from_fact(field,answer).value==''
    assert from_fact(replace(field,required=True),answer).value is None


@pytest.mark.parametrize('value,expected',[('August 2026','Aug'),('2026-08-12','Aug'),('2026',None)])
def test_month_comes_from_the_role_end_date(value,expected):
    field=forms.Field(0,'select','End Date (if currently employed, leave blank) Month',options=['Jan','May','Aug'],section='Work Experience 2')
    fact=Fact('role2.end',['End Date'],value,'resume/role2/end',section=field.section)
    assert resolve(field,[fact]).value==expected


@pytest.mark.parametrize('part',['Month','Day','Year'])
def test_current_role_clears_every_optional_end_date_component(part):
    field=forms.Field(0,'select' if part!='Year' else 'text',f'End Date (if currently employed, leave blank) {part}',section='Work Experience 1')
    fact=Fact('role1.end',['End Date'],'Present','resume/role1/end',section=field.section)
    assert resolve(field,[fact]).value==''
    assert resolve(replace(field,required=True),[fact]).value is None


def test_an_approximate_day_requires_the_recorded_owner_policy():
    field=forms.Field(0,'select','Start Date Day',options=['1','2'],section='Work Experience 1')
    fact=Fact('role1.start',['Start Date'],'January 2026','resume/role1/start',section=field.section)
    assert resolve(field,[fact]).value is None
    fact=replace(fact,date_policy=FIRST_DAY_POLICY,policy_fact_id='owner.month-policy')
    answer=resolve(field,[fact])
    assert answer.value=='1' and 'owner.month-policy' in answer.fact_id


def test_real_native_selects_clear_zero_value_placeholder_and_fix_stale_month():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        try:
            page=browser.new_page()
            html=''
            for row in (1,2):
                html+=f'<fieldset><legend>Professional Experience ({row})</legend><label>End Date (if currently employed, leave blank) Month<select><option value=0></option><option value=01>Jan</option><option selected value=05>May</option><option value=08>Aug</option></select></label></fieldset>'
            page.set_content(html)
            facts=[Fact('current.end',['End Date'],'Present','resume/current/end',section='Work Experience 1'),
                   Fact('previous.end',['End Date'],'August 2026','resume/previous/end',section='Work Experience 2')]
            for field in forms.read_page(page).fields:
                answer=resolve(field,facts)
                assert answer.value is not None
                forms.fill_field(page,forms.read_page(page),field,answer.value,{})
            assert [field.value for field in forms.read_page(page).fields]==['','Aug']
            assert page.locator('select').evaluate_all('(es)=>es.map(e=>e.value)')==['0','08']
        finally:browser.close()


def test_month_rendering_does_not_ask_a_writer_to_choose_from_a_stale_prefill():
    from jobagent.filling.planned import PlannedFiller
    class NoWriter:
        def with_structured_output(self,*args,**kwargs):
            pytest.fail('A fully evidenced split date must be resolved without a writer')
    field=forms.Field(0,'select','End Date (if currently employed, leave blank) Month',
                      value='May',options=['May','Aug'],section='Work Experience 2')
    fact=Fact('role2.end',['End Date'],'August 2026','resume/role2/end',section=field.section)
    assert PlannedFiller([fact],lambda _: {},NoWriter()).plan([field],allow_human=False)[0].value=='Aug'
