"""Dependency-aware geographic pickers and an unchanged formatted phone display."""
import pytest
from playwright.sync_api import sync_playwright
from jobagent.tools import forms
from jobagent.filling.planned import PlannedFiller,address_priorities
from test_structured_address_controls import facts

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

def test_address_dependencies_choose_qualified_county_city_and_zip_without_hitl(page):
 page.set_content('''<h1>Application</h1><fieldset><legend>Address</legend>
 <label>City<input id=city role=combobox aria-haspopup=grid aria-controls=city-menu required></label><div id=city-menu role=grid hidden></div>
 <label>Postal Code<input id=postal role=combobox aria-haspopup=grid aria-controls=postal-menu required></label><div id=postal-menu role=grid hidden></div>
 <label>State<input id=state role=combobox aria-haspopup=grid aria-controls=state-menu required></label><div id=state-menu role=grid hidden></div>
 <label>County<input id=county role=combobox aria-haspopup=grid aria-controls=county-menu required></label><div id=county-menu role=grid hidden></div>
 <label>Address1<input id=street required></label><label>Address2<input value="stale suite"></label><label>Address3<input value="stale floor"></label>
 </fieldset><button type=button onclick="window.sent=true">Submit Application</button>
 <script>window.picks=[];
 const controls=['city','postal','state','county'];
 const lists={state:()=>['TN'],county:()=>state.value==='TN'?['Davidson, NC','Davidson, TN']:[],
 city:()=>county.dataset.chosen==='Davidson, TN'?['Nashville, Cheatham, TN','Nashville, Davidson, TN','Nashville, Williamson, TN']:[],
 postal:()=>city.dataset.chosen==='Nashville, Davidson, TN'?['37219']:[]};
 for(const name of controls){const input=document.getElementById(name),menu=document.getElementById(name+'-menu');
 function render(){menu.replaceChildren();menu.hidden=false;
 for(const value of lists[name]()){const row=document.createElement('div');row.setAttribute('role','row');
 const cell=document.createElement('div');cell.setAttribute('role','gridcell');cell.setAttribute('aria-selected','false');cell.textContent=value;
 cell.onclick=()=>{window.picks.push(name);input.dataset.chosen=value;input.value=['city','county'].includes(name)?value.split(',')[0]:value;menu.hidden=true;
 if(name==='state'){city.value='';county.value='';postal.value='';delete county.dataset.chosen;delete city.dataset.chosen;}
 if(name==='county'){city.value='';postal.value='';delete city.dataset.chosen;}};
 row.append(cell);menu.append(row);}}
 input.onclick=render;input.oninput=render;
 }
 </script>''')
 filler=PlannedFiller(facts(),lambda _:pytest.fail('The selected address is complete'))
 result=filler.fill(page,max_rounds=5)
 assert result['state']=='review',result['blockers']
 assert page.evaluate('window.picks')==['state','county','city','postal']
 assert page.locator('#city').input_value()=='Nashville'
 assert page.locator('#postal').input_value()=='37219'
 assert [x['outcome'] for x in result['records']].count('verified')==7
 assert page.get_by_label('Address2',exact=True).input_value()==''
 assert page.get_by_label('Address3',exact=True).input_value()==''
 assert filler.questions==filler.model_calls==0
 assert not page.evaluate('!!window.sent')

@pytest.mark.parametrize('section',['Work Experience 1','Education 1','Previous employer address'])
def test_dependency_ranking_does_not_escape_personal_address_scope(section):
 fields=[forms.Field(i,'combobox',name,section=section) for i,name in enumerate(['City','State','County'])]
 assert address_priorities(fields)=={}

def test_free_text_cities_and_address_autocomplete_are_not_reordered():
 fields=[forms.Field(0,'text','City',section='Address'),forms.Field(1,'combobox','State',section='Address'),forms.Field(2,'combobox','County',section='Address')]
 assert address_priorities(fields)=={}
 fields[0].kind='combobox';fields.append(forms.Field(3,'combobox','Street Address',section='Address'))
 assert address_priorities(fields)=={}

@pytest.mark.parametrize('value,wanted,valid',[
 ('(202) 555-0100','2025550100',True),
 ('(202) 555-0100','12025550100',False),
 ('(202) 555-0100','2025550101',False),
 ('246810','2468100',False),
])
def test_readonly_phone_accepts_only_identical_complete_digits(page,value,wanted,valid):
 page.set_content(f'<label>Phone Number<input type=tel readonly value="{value}"></label>')
 view=forms.read_page(page);f=view.fields[0]
 if valid:assert forms.fill_field(page,view,f,wanted,{})==value
 else:
  with pytest.raises(forms.FillError):forms.fill_field(page,view,f,wanted,{})
 assert page.locator('input').input_value()==value

def test_invalid_readonly_phone_is_still_refused(page):
 page.set_content('<label>Phone Number<input type=tel readonly aria-invalid=true value="(202) 555-0100"></label>')
 view=forms.read_page(page)
 with pytest.raises(forms.FillError):forms.fill_field(page,view,view.fields[0],'2025550100',{})
