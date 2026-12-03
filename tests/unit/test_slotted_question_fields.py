"""SmartRecruiters (SAP) SPL questions keep their text in light-DOM slots of web components.

Structure follows the captured preliminary questions (`preliminary-diagnostic/structure.json`): `spl-radio-group` renders
`<label><slot name="label-content"></slot><span aria-hidden>*</span></label>` and `<fieldset role=radiogroup><slot></slot></fieldset>`
in its shadow root, the question is a LIGHT `<span slot="label-content">`, and the choices are light `<spl-radio role=radio label=...>`
hosts that `group.querySelectorAll` cannot see from the fieldset. The components below are SYNTHETIC behaviour with that real structure, not a
recording of SAP; they prove the reader's composed-tree handling, not live SAP acceptance.
"""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.tools import forms, shadow

COMPONENTS = """
<style>spl-radio{display:block;padding:4px;min-width:120px}</style>
<script>
const MODE = '__MODE__';
customElements.define('spl-radio', class extends HTMLElement {
  connectedCallback() {
    this.attachShadow({mode: MODE}).innerHTML = `<span>${this.getAttribute('label')}</span>`;
    this.addEventListener('click', () => {
      for (const o of this.parentElement.querySelectorAll('spl-radio')) o.setAttribute('aria-checked', o === this ? 'true' : 'false');
      this.parentElement.setAttribute('value', this.getAttribute('value'));
    });
  }
});
customElements.define('spl-radio-group', class extends HTMLElement {
  connectedCallback() {
    const id = this.id;
    this.attachShadow({mode: MODE}).innerHTML = `<div><label id="${id}-label"><span><slot name="label-content"></slot>
      <span aria-hidden="true">*</span></span></label>
      <fieldset role="radiogroup" aria-labelledby="${id}-label" aria-required="true"><slot></slot></fieldset></div>`;
  }
});
customElements.define('spl-inner-field', class extends HTMLElement {
  connectedCallback() {
    this.attachShadow({mode: MODE}).innerHTML = `<label id="lab"><slot name="label-content"></slot></label>
      <input id="inp" aria-labelledby="lab" style="width:300px">`;
  }
});
customElements.define('spl-outer-field', class extends HTMLElement {
  connectedCallback() {   // the label slot is forwarded into the inner component's named slot: two hops
    this.attachShadow({mode: MODE}).innerHTML = `<spl-inner-field><slot name="label-content" slot="label-content"></slot></spl-inner-field>`;
  }
});
customElements.define('spl-consent', class extends HTMLElement {
  connectedCallback() {
    this.attachShadow({mode: MODE}).innerHTML = `<input type="checkbox" id="c" aria-labelledby="lab">
      <label id="lab" for="c"><slot name="label-content"></slot><span aria-hidden="true">*</span></label>`;
  }
});
customElements.define('spl-search', class extends HTMLElement {
  connectedCallback() {   // no outer caption anywhere: only the control's own placeholder says what it is
    this.attachShadow({mode: MODE}).innerHTML = `<input role="combobox" aria-expanded="false" aria-haspopup="listbox"
      placeholder="${this.getAttribute('placeholder')}" style="width:300px">`;
  }
});
</script>"""

BODY = """<h1>Preliminary questions</h1>
<spl-radio-group id="g1"><span slot="label-content">Are you willing to physically report to the San Ramon office?</span>
  <spl-radio role="radio" label="Yes" value="1" aria-checked="false"></spl-radio>
  <spl-radio role="radio" label="No" value="0" aria-checked="false"></spl-radio></spl-radio-group>
<spl-radio-group id="g2"><span slot="label-content">Are you a protected veteran?</span>
  <spl-radio role="radio" label="Yes" value="1" aria-checked="false"></spl-radio>
  <spl-radio role="radio" label="No" value="0" aria-checked="false"></spl-radio>
  <spl-radio role="radio" label="Prefer not to answer" value="2" aria-checked="false"></spl-radio></spl-radio-group>
<spl-radio-group id="g3"><span slot="label-content">Can you start within a month?<span hidden> HIDDENTEXT</span><span aria-hidden="true"> ARIASTAR</span></span>
  <span slot="nowhere">UNASSIGNEDTEXT</span>
  <spl-radio role="radio" label="Yes" value="1" aria-checked="false"></spl-radio>
  <spl-radio role="radio" label="No" value="0" aria-checked="false"></spl-radio></spl-radio-group>
<spl-outer-field><span slot="label-content">How many months of experience do you have with SAP BDC?</span></spl-outer-field>
<spl-consent><span slot="label-content">You declare that you have read and understood the privacy notice.</span></spl-consent>
<spl-search placeholder="Gender"></spl-search><spl-search placeholder="Race/Ethnicity"></spl-search>
<label for="plain">Given name</label><input id="plain">
<fieldset><legend>Native choice</legend><label><input type="radio" name="n" value="a">Option A</label>
  <label><input type="radio" name="n" value="b">Option B</label></fieldset>"""


@pytest.fixture(params=['open', 'closed'])
def page(request):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        ctx = browser.new_context(); shadow.install(pw, ctx); p = ctx.new_page()
        html = '<!doctype html><html><body>' + COMPONENTS.replace('__MODE__', request.param) + BODY + '</body></html>'
        p.route('**/*', lambda r: r.fulfill(content_type='text/html', body=html))
        p.goto('https://fixture.test/')
        yield p
        browser.close()


def fields(page):
    return forms.read_page(page).fields


def by_label(page, label):
    found = [f for f in fields(page) if f.label == label]
    assert len(found) == 1, [(f.kind, f.label) for f in fields(page)]
    return found[0]


Q1 = 'Are you willing to physically report to the San Ramon office?'
Q2 = 'Are you a protected veteran?'


@pytest.mark.browser
def test_slotted_radio_groups_get_their_question_and_their_own_options(page):
    first, second = by_label(page, Q1), by_label(page, Q2)
    assert first.kind == second.kind == 'radio'
    assert first.options == ['Yes', 'No'] and second.options == ['Yes', 'No', 'Prefer not to answer']   # no neighbour lends options
    assert first.required and second.required
    assert not [f for f in fields(page) if f.kind == 'radio' and f.label.strip(' *') == '']             # no blank or bare-star question


@pytest.mark.browser
def test_choosing_in_one_group_reads_back_and_leaves_its_neighbour_alone(page):
    page.evaluate("() => document.querySelector('#g2 spl-radio[value=\"0\"]').click()")
    view = forms.read_page(page)
    first = next(f for f in view.fields if f.label == Q1)
    assert next(f for f in view.fields if f.label == Q2).value == 'No' and first.value == ''
    assert forms.fill_field(page, view, first, 'No', {}) == 'No'                                      # real option click on the light host
    after = forms.read_page(page)
    assert next(f for f in after.fields if f.label == Q1).value == 'No'
    assert next(f for f in after.fields if f.label == Q2).value == 'No'
    assert page.evaluate("() => [document.querySelector('#g1').getAttribute('value'), document.querySelector('#g2').getAttribute('value')]") == ['0', '0']
    assert page.evaluate("() => document.querySelector('#g2 spl-radio[value=\"2\"]').getAttribute('aria-checked')") == 'false'


@pytest.mark.browser
def test_hidden_aria_hidden_and_unassigned_light_text_never_enter_a_caption(page):
    caption = by_label(page, 'Can you start within a month?')
    assert caption.options == ['Yes', 'No']
    text = ' '.join(f.label for f in fields(page))
    assert not any(word in text for word in ('HIDDENTEXT', 'ARIASTAR', 'UNASSIGNEDTEXT'))


@pytest.mark.browser
def test_a_label_forwarded_through_two_named_slots_names_the_input(page):
    field = by_label(page, 'How many months of experience do you have with SAP BDC?')
    assert field.kind in ('text', 'number', 'textarea')


@pytest.mark.browser
def test_a_slotted_consent_checkbox_keeps_its_sentence(page):
    field = by_label(page, 'You declare that you have read and understood the privacy notice.')
    assert field.kind == 'checkbox'


@pytest.mark.browser
def test_controls_without_an_outer_caption_keep_distinct_placeholder_labels(page):
    labels = [f.label for f in fields(page) if f.kind == 'combobox']
    assert labels == ['Gender', 'Race/Ethnicity']


@pytest.mark.browser
def test_ordinary_labels_and_native_radio_groups_are_unchanged(page):
    assert by_label(page, 'Given name').kind == 'text'
    native = by_label(page, 'Native choice')
    assert native.kind == 'radio' and native.options == ['Option A', 'Option B']


# --- regression groups added after the peer review of the composed caption / radio walk -------------------------------------------
# A second page, so the cases above keep their exact field inventory (the placeholder test counts comboboxes).
EXTRA_COMPONENTS = """<script>
customElements.define('spl-radio-native', class extends HTMLElement {   // a radio host that ALSO keeps a native input inside its own shadow root
  connectedCallback() {
    this.attachShadow({mode: MODE}).innerHTML = `<input type="radio" name="inner-${this.parentElement.id}" tabindex="-1"><span>${this.getAttribute('label')}</span>`;
    this.addEventListener('click', () => {
      for (const o of this.parentElement.querySelectorAll('spl-radio-native')) o.setAttribute('aria-checked', o === this ? 'true' : 'false');
    });
  }
});
</script>"""

EXTRA_BODY = """<h1>More questions</h1>
<spl-radio-group id="g4"><span slot="label-content">Do you hold an active clearance?</span>
  <spl-radio-native role="radio" label="Yes" aria-checked="false"></spl-radio-native>
  <spl-radio-native role="radio" label="No" aria-checked="false"></spl-radio-native></spl-radio-group>
<div id="g5" role="radiogroup" aria-label="Plain ARIA choice" aria-required="true">
  <span role="radio" aria-checked="false" tabindex="0" style="display:inline-block;padding:4px;text-transform:uppercase"><b>Y</b>es</span>
  <span role="radio" aria-checked="false" tabindex="0" style="display:inline-block;padding:4px;text-transform:uppercase"><b>N</b>o</span></div>
<script>document.querySelectorAll('#g5 [role=radio]').forEach(r => r.addEventListener('click', () => {
  document.querySelectorAll('#g5 [role=radio]').forEach(o => o.setAttribute('aria-checked', o === r ? 'true' : 'false')); }));</script>
<div><div>Gender, Race and Ethnicity <a href="#definitions">(definitions)</a> <span>*</span></div>
  <div style="display:flex;gap:8px"><spl-search placeholder="Gender"></spl-search><spl-search placeholder="Race/Ethnicity"></spl-search></div></div>"""


@pytest.fixture(params=['open', 'closed'])
def extra_page(request):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        ctx = browser.new_context(); shadow.install(pw, ctx); p = ctx.new_page()
        components = (COMPONENTS + EXTRA_COMPONENTS).replace('__MODE__', request.param)
        html = '<!doctype html><html><body>' + components + EXTRA_BODY + '</body></html>'
        p.route('**/*', lambda r: r.fulfill(content_type='text/html', body=html))
        p.goto('https://fixture.test/')
        yield p
        browser.close()


@pytest.mark.browser
def test_a_radio_host_with_its_own_native_input_is_still_one_group_with_its_offered_options(extra_page):
    clearance = [f for f in fields(extra_page) if f.label == 'Do you hold an active clearance?']
    assert len(clearance) == 1 and clearance[0].kind == 'radio' and clearance[0].options == ['Yes', 'No']
    # the inner native inputs must not appear as extra fields of their own
    assert not [f for f in fields(extra_page) if f.kind in ('radio', 'checkboxes') and f.label in ('', 'Yes', 'No', '*')]
    view = forms.read_page(extra_page)
    field = next(f for f in view.fields if f.label == 'Do you hold an active clearance?')
    assert forms.fill_field(extra_page, view, field, 'No', {}) == 'No'
    assert extra_page.evaluate("() => [...document.querySelectorAll('#g4 spl-radio-native')].map(o => o.getAttribute('aria-checked'))") == ['false', 'true']


@pytest.mark.browser
def test_ordinary_aria_radio_options_keep_their_rendered_text_and_fill_natively(extra_page):
    view = forms.read_page(extra_page)
    plain = next(f for f in view.fields if f.label == 'Plain ARIA choice')
    assert plain.kind == 'radio' and plain.options == ['YES', 'NO']        # innerText: no "Y ES", and the CSS uppercase is kept
    assert forms.fill_field(extra_page, view, plain, 'NO', {}) == 'NO'
    assert extra_page.evaluate("() => [...document.querySelectorAll('#g5 [role=radio]')].map(o => o.getAttribute('aria-checked'))") == ['false', 'true']
    assert next(f for f in forms.read_page(extra_page).fields if f.label == 'Plain ARIA choice').value == 'NO'


@pytest.mark.browser
def test_two_placeholder_controls_under_one_shared_caption_keep_their_own_labels(extra_page):
    labels = [f.label for f in fields(extra_page) if f.kind == 'combobox']
    assert labels == ['Gender', 'Race/Ethnicity']                           # not both the shared "Gender, Race and Ethnicity (definitions) *"
