"""SPL exact option values must not be confused with secondary display metadata."""
import json

import pytest

from jobagent.tools import forms
from jobagent.filling.planned import read_view
from test_filling_strategy import world  # noqa: F401

SCHOOL='Example Institute of Technology'
PAGE=r'''<style>spl-autocomplete,spl-select-option,spl-typography-body{display:block}</style>
<spl-autocomplete allowcustomvalues></spl-autocomplete><div id=other-menu></div>
<script>
window.rows=__ROWS__;window.clicked=[];
customElements.define('spl-autocomplete',class extends HTMLElement{connectedCallback(){
 const r=this.attachShadow({mode:'open'});r.innerHTML='<input role=combobox aria-controls=own-menu><div id=own-menu role=listbox hidden></div>';
 const i=r.querySelector('input'),menu=r.querySelector('div');
 i.addEventListener('input',()=>{menu.replaceChildren();
  for(const [n,row] of window.rows.entries()){
   const o=document.createElement('spl-select-option');o.setAttribute('value',row.value);
   if(row.disabled)o.setAttribute('aria-disabled','true');
   if(row.property)Object.defineProperty(o,'value',{value:row.property});
   o.innerHTML=row.plain?row.primary:`<spl-typography-body variant=b2>${row.primary}</spl-typography-body> <spl-typography-body variant=b3>${row.metadata}</spl-typography-body>`;
   if(row.extra)o.insertAdjacentHTML('beforeend',row.extra);
   o.addEventListener('mousedown',e=>e.preventDefault());  // selection retains the input's focus until committed
   o.onclick=()=>{window.clicked.push(n);if(row.disabled)return;i.value=row.value;this.chosen=row.value;menu.hidden=true;};menu.appendChild(o);
  }menu.hidden=!i.value;});
 i.addEventListener('blur',()=>{menu.hidden=true;if(i.value!==this.chosen)i.value='';});
}});
</script>'''


def setup(world,rows):
    world.setup(PAGE.replace('__ROWS__',json.dumps(rows)));world.page.goto('https://fixture.test/apply')
    read_view(world.page)
    return world.page.locator('spl-autocomplete').locator('input')


@pytest.mark.parametrize('metadata',['IN','US'])
def test_exact_value_and_primary_label_select_the_owned_option_despite_country_metadata(world,metadata):
    loc=setup(world,[{'value':SCHOOL,'primary':SCHOOL,'metadata':metadata}])
    value=forms.fill_custom_value(world.page,None,forms.Field(1,'combobox','Institution',custom_value=True),loc,SCHOOL)
    assert value==SCHOOL and world.page.evaluate('window.clicked')==[0]


def test_plain_exact_options_keep_the_existing_literal_path(world):
    loc=setup(world,[{'value':SCHOOL,'primary':SCHOOL,'metadata':'','plain':True}])
    assert forms.fill_custom_value(world.page,None,forms.Field(1,'combobox','Institution',custom_value=True),loc,SCHOOL)==SCHOOL


@pytest.mark.parametrize('change',['different_primary','opaque_value','duplicate','disabled','property_mismatch','extra_text','interactive'])
def test_ambiguous_or_contradictory_metadata_is_not_selected(world,change):
    row={'value':SCHOOL,'primary':SCHOOL,'metadata':'IN'}
    if change=='different_primary':row['primary']=SCHOOL+' - Different Campus'
    if change=='opaque_value':row['value']='opaque-id'
    if change=='disabled':row['disabled']=True
    if change=='property_mismatch':row['property']='Different stored value'
    if change=='extra_text':row['extra']='<span>Different unparsed institution</span>'
    if change=='interactive':row['extra']='<button>Send application</button>'
    rows=[row,dict(row,metadata='US')] if change=='duplicate' else [row]
    loc=setup(world,rows)
    with pytest.raises(forms.FillError,match='instead of the sourced value'):
        forms.fill_custom_value(world.page,None,forms.Field(1,'combobox','Institution',custom_value=True),loc,SCHOOL)
    assert world.page.evaluate('window.clicked')==[]


def test_matching_option_in_an_unrelated_menu_cannot_be_used(world):
    loc=setup(world,[{'value':'Another school','primary':'Another school','metadata':'IN'}])
    world.page.locator('#other-menu').evaluate('(e,school)=>e.innerHTML=`<spl-select-option value="${school}"><spl-typography-body variant=b2>${school}</spl-typography-body> <spl-typography-body variant=b3>IN</spl-typography-body></spl-select-option>`',SCHOOL)
    with pytest.raises(forms.FillError):
        forms.fill_custom_value(world.page,None,forms.Field(1,'combobox','Institution',custom_value=True),loc,SCHOOL)
    assert world.page.evaluate('window.clicked')==[]
