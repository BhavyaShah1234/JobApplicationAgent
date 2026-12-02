"""A web-component select (SAP spl-select) renders its listbox as `<slot></slot>`: the real options are light children assigned to it.

Fixture shape follows the captured SAP failure (`menu_html: <div slot="menu" id="..-menu" role="listbox"><slot></slot></div>`, trigger button with
`<slot name="triggerPrefix">`). It is a local stand-in, not a recording of the live component tree.
"""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.tools import forms, shadow

COMPONENT = """
<script>
class SplSelect extends HTMLElement {
  constructor(){ super(); this._mode = this.getAttribute('mode') || 'open'; }
  connectedCallback(){
    const root = this.attachShadow({mode: this._mode});
    const id = this.getAttribute('menu-id');
    root.innerHTML = `<div><button class="trigger" role="combobox" aria-haspopup="listbox" aria-label="${this.getAttribute('label')}"
        aria-expanded="true" aria-controls="${id}"><div><slot name="triggerPrefix"></slot></div></button>
        <div slot="menu" id="${id}" role="listbox"><slot></slot></div></div>`;
    this.addEventListener('click', e => { const o = e.target.closest('spl-select-option'); if (o)
      this.querySelector('[slot=triggerPrefix]').textContent = o.dataset.shown; });
  }
}
customElements.define('spl-select', SplSelect);
customElements.define('spl-select-option', class extends HTMLElement {});
</script>"""


def page_html(mode='open'):
    return f"""<h1>Application</h1>{COMPONENT}
    <spl-select id=first mode={mode} menu-id=menu-first label="Country code">
      <span slot=triggerPrefix>Select</span>
      <spl-select-option data-shown="US +1">United States (+1)</spl-select-option>
      <spl-select-option data-shown="CA +1">Canada (+1)</spl-select-option>
      <spl-select-option data-shown="IN +91">India (+91)</spl-select-option>
      <spl-select-option hidden>Hidden Land (+9)</spl-select-option>
      <spl-select-option slot=nowhere>Unassigned Land (+8)</spl-select-option>
    </spl-select>
    <spl-select id=second mode={mode} menu-id=menu-second label="Other picker">
      <span slot=triggerPrefix>Select</span>
      <spl-select-option data-shown="X">United States (+1)</spl-select-option>
      <spl-select-option data-shown="Y">Foreign Only (+7)</spl-select-option>
    </spl-select>
    <button class=plain role=combobox aria-haspopup=listbox>Plain value</button>"""


@pytest.fixture(params=['open', 'closed'])
def page(request):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        ctx = browser.new_context(); shadow.install(pw, ctx); p = ctx.new_page()
        p.route('**/*', lambda r: r.fulfill(content_type='text/html', body=page_html(request.param)))
        p.goto('https://fixture.test/')
        yield p
        browser.close()


def trigger(page, host):
    label = 'Country code' if host == 'first' else 'Other picker'
    return forms.shadow_locator(page.main_frame, f'button.trigger[aria-label="{label}"]')


def test_owned_options_read_assigned_slot_content_only(page):
    loc = trigger(page, 'first')
    assert forms._owned_options(loc) == ['United States (+1)', 'Canada (+1)', 'India (+91)']   # hidden and unassigned options excluded


def test_other_picker_options_never_leak_in(page):
    loc = trigger(page, 'second')
    assert forms._owned_options(loc) == ['United States (+1)', 'Foreign Only (+7)']
    assert 'Canada (+1)' not in forms._owned_options(loc)


def test_click_uses_the_same_owned_option_as_discovery(page):
    loc = trigger(page, 'first')
    option = forms._owned_option(loc, 'Canada (+1)')
    assert option is not None
    assert option.evaluate("o => o.parentElement.id") == 'first'          # the first picker's own option, not the second's
    option.click()
    assert loc.evaluate(forms.WIDGET_VALUE_JS) == 'CA +1'


def test_exact_text_only_and_negatives(page):
    loc = trigger(page, 'first')
    assert forms._owned_option(loc, '+1') is None                        # not a substring/code match
    assert forms._owned_option(loc, 'Hidden Land (+9)') is None
    assert forms._owned_option(loc, 'Unassigned Land (+8)') is None
    assert forms._owned_option(loc, 'Foreign Only (+7)') is None         # exists only in the other picker
    assert forms._owned_option(loc, 'India (+91)') is not None
    # Two different countries share +1: both stay distinct, exact options, so a caller must choose by full text.
    assert forms._owned_options(loc).count('United States (+1)') == 1 and 'Canada (+1)' in forms._owned_options(loc)


def test_trigger_value_includes_slotted_text_but_not_menu_content(page):
    loc = trigger(page, 'first')
    assert loc.evaluate(forms.WIDGET_VALUE_JS) == 'Select'
    loc.evaluate("e => e.getRootNode().host.querySelector('[slot=triggerPrefix]').textContent = 'IN +91'")
    assert loc.evaluate(forms.WIDGET_VALUE_JS) == 'IN +91'              # never includes the listbox options


def test_plain_button_combobox_and_missing_ownership_are_unchanged(page):
    plain = forms.shadow_locator(page.main_frame, 'button.plain')
    assert plain.evaluate(forms.WIDGET_VALUE_JS) is None                  # no slot: the caller's own innerText path still applies
    assert forms._owned_options(plain) == []
    assert page.evaluate("e => (%s)(e)" % forms._OWNED_OPTIONS_JS, page.query_selector('button.plain')) is None


def test_option_in_an_unrelated_host_is_not_a_fallback(page):
    page.evaluate("() => document.querySelector('#second spl-select-option').textContent = 'Only Second (+7)'")
    loc = trigger(page, 'first')
    assert forms._owned_option(loc, 'Only Second (+7)') is None


def test_the_owned_menu_itself_can_have_a_shadow_root(page):
    mode = page.locator('#first').get_attribute('mode')
    page.evaluate('''mode => {
      const menu=document.createElement('owned-menu');menu.id='shadow-menu';menu.setAttribute('role','listbox');
      menu.attachShadow({mode}).innerHTML='<span role=option>Root choice</span>';
      const trigger=document.createElement('button');trigger.id='root-trigger';trigger.setAttribute('role','combobox');
      trigger.setAttribute('aria-controls','shadow-menu');document.body.append(trigger,menu);
    }''', mode)
    loc = page.locator('#root-trigger')
    assert forms._owned_options(loc) == ['Root choice']
    option = forms._owned_option(loc, 'Root choice')
    assert option is not None and option.evaluate('e=>e.getRootNode().host.id') == 'shadow-menu'


def test_an_unassigned_slot_keeps_its_visible_fallback_options(page):
    mode = page.locator('#first').get_attribute('mode')
    page.evaluate('''mode => {
      const host=document.createElement('fallback-menu');
      host.attachShadow({mode}).innerHTML='<button id=fallback-trigger role=combobox aria-controls=fallback-list></button>'+
        '<div id=fallback-list role=listbox><slot><span role=option>Visible fallback</span></slot></div>';
      document.body.append(host);
    }''', mode)
    loc = forms.shadow_locator(page.main_frame, '#fallback-trigger')
    assert forms._owned_options(loc) == ['Visible fallback']
    assert forms._owned_option(loc, 'Visible fallback') is not None


def test_slotted_trigger_text_can_itself_be_inside_a_shadow_root(page):
    mode = page.locator('#first').get_attribute('mode')
    page.evaluate('''mode => {
      const prefix=document.querySelector('#first [slot=triggerPrefix]');prefix.textContent='';
      const shown=document.createElement('nested-prefix');
      shown.attachShadow({mode}).innerHTML='<span>India +91</span><span hidden>Hidden value</span>'+
        '<div role=listbox><span role=option>Unselected value</span></div>';
      prefix.append(shown);
    }''', mode)
    assert trigger(page, 'first').evaluate(forms.WIDGET_VALUE_JS) == 'India +91'
