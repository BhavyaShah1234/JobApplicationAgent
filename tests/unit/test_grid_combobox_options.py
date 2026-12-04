"""Owned ARIA grid popups are valid combobox choices, not arbitrary page grids."""
import pytest
from playwright.sync_api import sync_playwright
from jobagent.tools import forms


@pytest.fixture
def page():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=True)
        try:
            p=browser.new_page();p.context.jobagent_policy=lambda _:None;yield p
        finally:browser.close()


def layout(page, *, popup='grid', owned='countries', cells='', extra=''):
    choices=cells or '''<div role=row><div role=gridcell aria-selected=false>United Arab Emirates</div></div>
      <div role=row><div role=gridcell aria-selected=false>United States</div></div>'''
    page.set_content(f'''<form onsubmit="window.sent=true;return false">
      <label for=country>Country</label><input id=country role=combobox aria-haspopup="{popup}" aria-controls="{owned}" autocomplete=off>
      <div id=countries role=grid hidden>{choices}</div>
      <button type=submit>Submit Application</button></form>{extra}
      <script>window.choices=0;country.onclick=()=>countries.hidden=false;
      for(const c of countries.querySelectorAll('[role=gridcell]')) c.onclick=()=>{{
        window.choices++;country.value=c.innerText;countries.hidden=true;country.setAttribute('aria-expanded','false');
      }};</script>''')
    view=forms.read_page(page)
    return view,next(f for f in view.fields if f.label=='Country')


def test_native_filler_selects_the_offered_country_grid_cell(page):
    view,field=layout(page)
    assert forms.fill_field(page,view,field,'United States',{},strict=True)=='United States'
    assert page.locator('#country').input_value()=='United States'
    assert page.evaluate('window.choices')==1
    assert not page.evaluate('!!window.sent')


def test_discovery_and_selection_share_the_owned_grid_options(page):
    view,field=layout(page)
    forms.discover_options(page,view,fields=[field])
    assert field.options==['United Arab Emirates','United States']
    assert forms._owned_option(forms.locate(view,field),'United States') is not None
    assert not page.evaluate('!!window.sent')


def test_unrelated_grid_and_other_open_option_menu_do_not_supply_choices(page):
    view,field=layout(page,owned='missing',extra='''<div role=grid><div role=row><div role=gridcell aria-selected=false>United States</div></div></div>
      <div role=listbox><div role=option>United States</div></div>''')
    page.locator('#countries').evaluate('e=>e.hidden=false')
    assert forms._options_for_control(page.main_frame,forms.locate(view,field))==[]
    assert forms._owned_option(forms.locate(view,field),'United States') is None


@pytest.mark.parametrize('cells',[
    '<div role=row><div role=gridcell>United States</div></div>',
    '<div role=row><div role=gridcell aria-selected=false aria-disabled=true>United States</div></div>',
    '<div role=row aria-disabled=true><div role=gridcell aria-selected=false>United States</div></div>',
    '<div role=row><div role=gridcell aria-selected=false hidden>United States</div></div>',
    '<div role=row aria-hidden=true><div role=gridcell aria-selected=false>United States</div></div>',
    '<div role=row><div role=gridcell aria-selected=false><button type=submit>United States</button></div></div>',
    '<div role=row><div role=gridcell aria-selected=false><input value="United States"></div></div>',
    '<div role=row><div role=gridcell aria-selected=false><div role=grid><div role=row><div role=gridcell aria-selected=false>United States</div></div></div></div></div>',
])
def test_nonselectable_hidden_interactive_and_nested_grid_cells_are_not_options(page,cells):
    view,field=layout(page,cells=cells)
    page.locator('#countries').evaluate('e=>e.hidden=false')
    assert forms._options_for_control(page.main_frame,forms.locate(view,field))==[]
    assert forms._owned_option(forms.locate(view,field),'United States') is None
    assert not page.evaluate('!!window.sent')


@pytest.mark.parametrize('changes',[{'popup':'listbox'}, {'owned':'countries missing'},
    {'extra':'<div id=countries role=grid><div role=row><div role=gridcell aria-selected=false>Other</div></div></div>'}])
def test_grid_choices_require_the_declared_unique_controlled_grid(page,changes):
    view,field=layout(page,**changes)
    page.locator('#countries').first.evaluate('e=>e.hidden=false')
    assert forms._options_for_control(page.main_frame,forms.locate(view,field))==[]
    assert forms._owned_option(forms.locate(view,field),'United States') is None


def test_busy_grid_has_no_current_choices(page):
    view,field=layout(page)
    page.locator('#countries').evaluate("e=>{e.hidden=false;e.setAttribute('aria-busy','true')}")
    assert forms._options_for_control(page.main_frame,forms.locate(view,field))==[]
    assert forms._owned_option(forms.locate(view,field),'United States') is None


def test_an_offered_territory_is_not_the_requested_country(page):
    view,field=layout(page,cells='<div role=row><div role=gridcell aria-selected=false>United States Minor Outlying Islands</div></div>')
    with pytest.raises(forms.UnavailableOption): forms.fill_field(page,view,field,'United States',{},strict=True)
    assert page.evaluate('window.choices')==0
    assert not page.evaluate('!!window.sent')
