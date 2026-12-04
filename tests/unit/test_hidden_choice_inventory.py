"""Styled native choices are covered by their current read group, not by option text."""
import pytest
from playwright.sync_api import sync_playwright
from jobagent.filling.discovery import Discovery
from jobagent.filling.facts import Fact
from jobagent.filling.planned import PlannedFiller
from jobagent.tools import forms

@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as pw:
        b=pw.chromium.launch(channel='chrome',headless=True)
        yield b
        b.close()

@pytest.fixture
def page(browser):
    p=browser.new_page();p.context.jobagent_policy=lambda _:None
    yield p
    p.close()

STYLE='<style>label{display:block;width:320px;min-height:30px}input{visibility:hidden;width:0;height:0}</style>'

def group(kind='radio',name='color',question='Favourite color',same_names=True):
    return '<fieldset><legend>'+question+'*</legend>'+''.join(
        f'<label for="{name}-{i}"><input id="{name}-{i}" type="{kind}" name="{name if same_names else name+str(i)}" value="{v}" {"required" if kind=="radio" else ""}>{v}</label>'
        for i,v in enumerate(['Red','Blue','Green']))+'</fieldset>'

@pytest.mark.parametrize('kind,same_names',[('radio',True),('checkbox',True),('checkbox',False)])
def test_hidden_choice_members_are_covered_by_their_answered_group(page,kind,same_names):
    page.set_content(STYLE+'<h1>Application</h1><form onsubmit="window.sent=true;return false">'+group(kind,same_names=same_names)+'<button type=submit>Submit Application</button></form>')
    filler=PlannedFiller([Fact('color',['Favourite color'],'Blue','applicant/self')],lambda _:pytest.fail('Known choice needs no owner answer'))
    out=filler.fill(page,advance_pages=False)
    assert out['state']=='page_complete',out['blockers']
    assert page.locator('input:checked').evaluate_all('(es)=>es.map(e=>e.value)')==['Blue']
    assert not page.evaluate('!!window.sent')
    assert filler.questions==filler.model_calls==0
    view=forms.read_page(page)
    discovery=Discovery(page)
    try:
        items=discovery.inventory()['fields']
        assert len(items)==3 and not any(i['visible'] for i in items)
        assert all(i['choice_ref']==view.fields[0].locator_ref for i in items)
        assert len({i['frame_identity'] for i in items})==1
    finally:discovery.close()

@pytest.mark.parametrize('extra',[
    '<div style="display:none"><label>Unrelated question<input type=checkbox required></label></div>',
    '<fieldset style="display:none"><legend>Another choice</legend><label>Unrelated question<input type=radio name=other required></label></fieldset>',
])
def test_unrepresented_hidden_questions_still_block(page,extra):
    page.set_content(STYLE+'<h1>Application</h1><form>'+group()+extra+'</form>')
    out=PlannedFiller([Fact('color',['Favourite color'],'Blue','applicant/self')],lambda _:pytest.fail('No invented hidden-field answer')).fill(page,advance_pages=False)
    assert out['state']=='blocked' and any('Unrelated question' in b for b in out['blockers'])

@pytest.mark.parametrize('change', ['another form','another scope','another name','another type','duplicate representative'])
def test_an_inventory_group_link_needs_one_representative_in_its_own_scope_and_form(page,change):
    page.set_content(STYLE+'<form id=f>'+group()+'</form><form id=other></form>')
    view=forms.read_page(page)
    page.evaluate('''change=>{
      const first=document.querySelector('#color-0'), other=document.querySelector('#color-1');
      if(change==='another form')other.setAttribute('form','other');
      if(change==='another scope'){const f=document.createElement('fieldset');document.querySelector('#f').append(f);f.append(other.closest('label'));}
      if(change==='another name')other.name='other';
      if(change==='another type')other.type='checkbox';
      if(change==='duplicate representative')document.querySelector('#color-2').setAttribute('data-jf-ref',first.getAttribute('data-jf-ref'));
    }''',change)
    discovery=Discovery(page)
    try:
        item=next(i for i in discovery.inventory()['fields'] if i['native_id']=='color-1')
        assert item['choice_ref']==''
    finally:discovery.close()
