"""S31-L04: a group-level required marker on a custom radio group marks the group required; nothing else does."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.tools import forms


@pytest.fixture
def page():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        try:
            yield browser.new_page()
        finally:
            browser.close()


def radios(name='q1'):
    return ''.join(f'<label><input type=radio name={name} value={v}> {v}</label>' for v in ('Yes', 'No'))


def read(page, html):
    page.set_content(html)
    return {f.label: f for f in forms.read_page(page).fields}


@pytest.mark.parametrize('marker', [
    '<span class="required">*</span>', '<abbr title="required">*</abbr>', '<span aria-label="required"></span>',
    '<span class="field__required"></span>', '<span data-required="true"></span>', '<span>(required)</span>',
])
def test_group_level_marker_makes_a_native_radio_group_required(page, marker):
    fields = read(page, f'<div class="application-question"><div class=title>Are you eligible? {marker}</div>'
                        f'<div role=radiogroup aria-label="Are you eligible?">{radios()}</div></div>')
    assert fields['Are you eligible?'].required


def test_marker_beside_a_bare_custom_radiogroup_counts(page):
    fields = read(page, '<div><span id=t>Work authorization</span><span class="required">*</span>'
                        '<div role=radiogroup aria-labelledby=t><div role=radio aria-checked=false>Yes</div>'
                        '<div role=radio aria-checked=false>No</div></div></div>')
    assert fields['Work authorization'].required


@pytest.mark.parametrize('html', [
    # no marker at all
    '<fieldset><legend>Do you need a visa?</legend>RADIOS</fieldset>',
    # explicitly optional title, even with a decorative asterisk-like class elsewhere
    '<fieldset><legend>Referral (optional)</legend><span class="required-note"></span>RADIOS</fieldset>',
    # a marker class that merely contains the word, or is negated
    '<fieldset><legend>Do you need a visa?</legend><span class="not-required"></span>RADIOS</fieldset>',
    # an unrelated required mark on a DIFFERENT question in the same block must not leak into this group
    '<div class="application-question"><span class="required">*</span><input name=other required>'
    '<fieldset><legend>Do you need a visa?</legend>RADIOS</fieldset></div>',
    # RESTORED negative: a star in ONE OPTION's caption ("Other*" = please specify) is not a required marker for the whole
    # group. It was previously only noted as pre-existing (and dropped from a rerun); required() now ignores option captions.
    '<fieldset><legend>Do you need a visa?</legend><label><input type=radio name=q1 value=Yes> Yes</label>'
    '<label><input type=radio name=q1 value=Other> Other*</label></fieldset>',
    '<div role=radiogroup aria-label="Referral source"><div role=radio aria-checked=false>Friend</div>'
    '<label><span role=radio aria-checked=false>Other*</span></label></div>',
    '<div class="application-question"><div class=title>Referral source</div><div role=radiogroup aria-label="Referral source">'
    '<div role=radio aria-checked=false>Friend</div><div role=radio aria-checked=false>Other*</div></div></div>',
])
def test_groups_without_their_own_marker_stay_optional(page, html):
    fields = read(page, html.replace('RADIOS', radios()))
    group = next(f for f in fields.values() if f.kind == 'radio')
    assert not group.required


def test_required_marker_on_another_group_does_not_leak_to_an_optional_neighbour(page):
    fields = read(page, '<form><fieldset><legend>Required one <span class="required">*</span></legend>' + radios('a') + '</fieldset>'
                        '<fieldset><legend>Optional one</legend>' + radios('b') + '</fieldset></form>')
    assert fields['Required one *'].required if 'Required one *' in fields else any(
        f.required for f in fields.values() if f.label.startswith('Required one'))
    assert not next(f for f in fields.values() if f.label.startswith('Optional one')).required


def test_native_required_attribute_and_asterisk_caption_still_work(page):
    fields = read(page, '<fieldset><legend>Native</legend><input type=radio name=n value=1 required> A '
                        '<input type=radio name=n value=2 required> B</fieldset>'
                        '<fieldset><legend>Starred *</legend>' + radios('s') + '</fieldset>')
    assert all(f.required for f in fields.values() if f.kind == 'radio')



def toggles(name, question):
    return ''.join(f'<label class="toggle"><input type=radio name={name} value={v} aria-label="{question} {v}"><span>{v}</span></label>'
                   for v in ('YES', 'NO'))


@pytest.mark.parametrize('lead', ['<span class="star">*</span>', '<span aria-hidden=true>*</span>', '<abbr title="required">*</abbr>'])
def test_a_styled_toggle_pair_with_a_leading_asterisk_and_no_semantic_wrapper_is_required(page, lead):
    q = 'Do you have experience designing and evolving data models?'
    fields = read(page, f'<form><div class=row><div class=caption>{lead} <span>{q}</span></div><div class=toggles>{toggles("a", q)}</div></div>'
                        f'<div class=row><div class=caption><span>Do you need a visa?</span></div><div class=toggles>{toggles("b", "Do you need a visa?")}</div></div></form>')
    required = {f.label.strip(' *'): f.required for f in fields.values() if f.kind == 'radio'}
    assert required[q] is True and required['Do you need a visa?'] is False


def test_a_note_that_an_asterisk_means_required_does_not_make_a_toggle_pair_required(page):
    fields = read(page, '<form><p>* indicates a required field</p><div class=row><div class=caption><span>Do you need a visa?</span></div>'
                        '<div class=toggles>' + toggles('b', 'Do you need a visa?') + '</div></div></form>')
    assert not next(f for f in fields.values() if f.kind == 'radio').required


# --- actual public Workable structure (captured 2026-12-07, public-dom-workable-03/job-{9,10}-controls.json) -------------
def workable_group(question_id, question, name, options, aria_required=True, native_required=True, extra=''):
    flags = (' aria-required="true"' if aria_required else '')
    native = (' aria-required="true" required=""' if native_required else '')
    opts = ''.join(
        f'<div data-ui="option" aria-labelledby="{question_id}_label radio_label_{name}{i}" id="wrapper_{name}{i}" role="radio" '
        f'aria-checked="false"{flags} tabindex="{0 if i == 0 else -1}"><label><input{native} id="{name}{i}" tabindex="-1" '
        f'aria-hidden="true" type="radio" name="{name}" class="styles--2e9Cp" dir="auto" value="{i}">'
        f'<div><div><span id="radio_label_{name}{i}">{o}</span></div></div></label></div>' for i, o in enumerate(options))
    return (f'<div><label id="{question_id}_label">{question}</label>'
            f'<fieldset role="radiogroup" data-ui="{name}" aria-labelledby="{question_id}_label">{opts}</fieldset>{extra}</div>')


def test_actual_workable_aria_required_group_is_required_without_any_star(page):
    fields = read(page, '<form>' + workable_group('q1', 'Are you legally authorized to work in the US', 'QA_1', ['YES', 'NO']) + '</form>')
    group = next(f for f in fields.values() if f.kind == 'radio')
    assert '*' not in group.label and group.required


def test_actual_workable_only_the_wrapper_or_only_the_native_input_carries_required(page):
    for kw in ({'native_required': False}, {'aria_required': False}):
        fields = read(page, '<form>' + workable_group('q1', 'Do you need sponsorship', 'QA_1', ['YES', 'NO'], **kw) + '</form>')
        assert next(f for f in fields.values() if f.kind == 'radio').required, kw


def test_actual_workable_group_without_metadata_is_optional_and_isolated_from_a_required_neighbour(page):
    html = ('<form>' + workable_group('q1', 'Do you need sponsorship', 'QA_1', ['YES', 'NO'])
            + workable_group('q2', 'Referral', 'QA_2', ['Friend', 'Other'], aria_required=False, native_required=False) + '</form>')
    by = {f.label: f.required for f in read(page, html).values() if f.kind == 'radio'}
    assert by == {'Do you need sponsorship': True, 'Referral': False}


def test_actual_workable_optional_group_with_a_starred_option_stays_optional(page):
    fields = read(page, '<form>' + workable_group('q2', 'Referral', 'QA_2', ['Friend', 'Other*'], aria_required=False, native_required=False) + '</form>')
    assert not next(f for f in fields.values() if f.kind == 'radio').required


def test_a_star_on_a_neighbouring_question_or_an_option_does_not_mark_an_unflagged_aria_group(page):
    fields = read(page, '<div class="application-question"><span class="required">*</span><input name=other required>'
                        '<div role=radiogroup aria-label="Referral source"><div role=radio aria-checked=false>Friend</div>'
                        '<div role=radio aria-checked=false>Other *</div></div></div>')
    assert not next(f for f in fields.values() if f.kind == 'radio').required


def test_actual_workable_job9_label_presentation_wrapper_is_required(page):
    html = ('<form><label id="Q_label">Are you at least 18?</label><fieldset role="radiogroup" aria-labelledby="Q_label">'
            '<label role="presentation" data-checked="false"><div aria-labelledby="Q_label radio_label_a" id="wrapper_a" role="radio" '
            'aria-checked="false" aria-required="true" tabindex="0"><input aria-required="true" required="" id="a" tabindex="-1" '
            'aria-hidden="true" type="radio" name="CA_1" value="1"><span id="radio_label_a">Yes</span></div></label>'
            '<label role="presentation" data-checked="false"><div aria-labelledby="Q_label radio_label_b" id="wrapper_b" role="radio" '
            'aria-checked="false" aria-required="true" tabindex="-1"><input aria-required="true" required="" id="b" tabindex="-1" '
            'aria-hidden="true" type="radio" name="CA_1" value="2"><span id="radio_label_b">No</span></div></label></fieldset></form>')
    group = next(f for f in read(page, html).values() if f.kind == 'radio')
    assert group.required


def test_pure_aria_radiogroup_with_aria_required_members_is_required(page):
    fields = read(page, '<form><div role=radiogroup aria-label="Work authorization">'
                        '<div role=radio aria-checked=false aria-required=true>Yes</div>'
                        '<div role=radio aria-checked=false aria-required=true>No</div></div></form>')
    assert fields['Work authorization'].required
