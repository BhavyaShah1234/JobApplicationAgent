"""S31-L03: a corrupted control character is never typed or certified by an exact read-back; clean Unicode survives."""
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent.steps import apply
from jobagent.tools import forms

LETTER = "Dear Hiring Team,\n\nI’m excited by Acme’s mission — café über data.\n\nSincerely,\nA. Candidate"
CORRUPT = LETTER.replace("’", "\x19")


@pytest.fixture
def page():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        try:
            yield browser.new_page()
        finally:
            browser.close()


def test_control_detection_allows_ordinary_whitespace_and_unicode():
    assert forms.unexpected_controls(LETTER) == []
    assert forms.unexpected_controls("a\tb\r\nc") == []
    assert forms.unexpected_controls(CORRUPT) == ['U+0019']
    assert forms.unexpected_controls("x\x00y\x7f\x85") == ['U+0000', 'U+007F', 'U+0085']
    assert forms.unexpected_controls(None) == []


def test_corrupted_text_is_replaced_only_by_the_identical_source_letter():
    assert apply.source_bound_copy(CORRUPT, LETTER) == LETTER
    assert apply.source_bound_copy(CORRUPT.replace('\x19', ''), LETTER) == LETTER      # punctuation dropped entirely
    # any changed, added or removed word is never silently replaced by the source
    assert apply.source_bound_copy(CORRUPT.replace('mission', 'vision'), LETTER) is None
    assert apply.source_bound_copy(CORRUPT + " Extra sentence.", LETTER) is None
    assert apply.source_bound_copy(CORRUPT, "") is None
    assert apply.source_bound_copy(CORRUPT, "(none)") is None
    assert apply.source_bound_copy(CORRUPT, CORRUPT) is None          # a corrupted source is not a trustworthy copy


def test_source_recovery_preserves_word_boundaries():
    source = "I’m interested in a broad platform role."
    assert apply.source_bound_copy(source.replace("’", "\x19").replace("a broad", "abroad"), source) is None
    assert apply.source_bound_copy(source.replace("’", "\x19"), source) == source


def test_cover_letter_text_requests_utf8_and_keeps_unicode_and_line_breaks(tmp_path, monkeypatch):
    (tmp_path / 'cover_letter.pdf').write_bytes(b'placeholder')
    seen = {}

    def run(command, **kwargs):
        seen.update(command=command, **kwargs)
        return SimpleNamespace(stdout=LETTER)
    monkeypatch.setattr(apply, 'subprocess', SimpleNamespace(run=run))
    assert apply.cover_letter_text(tmp_path) == LETTER
    assert seen['command'][:3] == ['pdftotext', '-enc', 'UTF-8'] and seen['encoding'] == 'utf-8'


def _textarea(page):
    page.set_content('<form><label>Cover letter<textarea></textarea></label></form>')
    view = forms.read_page(page)
    return view, view.fields[0]


def test_clean_unicode_letter_fills_and_reads_back_exactly(page):
    view, field = _textarea(page)
    forms.fill_field(page, view, field, LETTER, {})
    assert page.eval_on_selector('textarea', 'e => e.value') == LETTER
    assert forms.read_page(page).fields[0].value == LETTER


@pytest.mark.parametrize('label,kind,maxlength,recovered', [
    ('Cover letter', 'textarea', None, True),
    ('Cover Letter *', 'textarea', None, True),           # a required marker is part of the same caption
    ('Message to the hiring team', 'textarea', None, False),
    ('Why do you want to work here?', 'textarea', None, False),
    ('Cover letter', 'text', None, False),
    ('Cover letter', 'textarea', 40, False),               # does not fit: never truncated, never recovered
])
def test_recovery_applies_only_to_an_explicit_cover_letter_box_that_fits(label, kind, maxlength, recovered):
    f = forms.Field(1, kind, label, maxlength=maxlength)
    got = apply.recover_letter_text(f, CORRUPT, LETTER)
    assert got == (LETTER if recovered else CORRUPT)


def test_recovery_leaves_clean_and_different_text_alone():
    f = forms.Field(1, 'textarea', 'Cover letter')
    assert apply.recover_letter_text(f, LETTER, LETTER) == LETTER
    changed = CORRUPT.replace('mission', 'vision')
    assert apply.recover_letter_text(f, changed, LETTER) == changed


def test_default_filler_types_and_records_the_recovered_current_letter(page):
    from jobagent.filling.facts import Decision
    from jobagent.filling.planned import PlannedFiller

    class Filler(PlannedFiller):
        def plan(self, fields, allow_human=True):
            return {f.id: Decision(CORRUPT, 'applicant', 'test', 'model copy') for f in fields}
    page.set_content('<form><label>Cover letter<textarea></textarea></label><button>Submit Application</button></form>')
    filler = Filler([], lambda q: pytest.fail(str(q)), narrative_sources={'cover_letter': LETTER})
    result = filler.fill(page, {}, advance_pages=False)
    assert page.eval_on_selector('textarea', 'e => e.value') == LETTER
    rows = [r for r in result['records'] if r['label'].startswith('Cover letter')]
    assert rows and rows[0]['answer'] == LETTER and rows[0]['readback'] == LETTER and rows[0]['outcome'] == 'verified'
    assert not forms.unexpected_controls(rows[0]['answer'] + rows[0]['readback'])


def test_default_filler_refuses_damaged_text_that_is_not_the_current_letter(page):
    from jobagent.filling.facts import Decision
    from jobagent.filling.planned import PlannedFiller

    class Filler(PlannedFiller):
        def plan(self, fields, allow_human=True):
            return {f.id: Decision(CORRUPT.replace('mission', 'vision'), 'applicant', 'test', 'model copy') for f in fields}
    page.set_content('<form><label>Cover letter<textarea></textarea></label><button>Submit Application</button></form>')
    filler = Filler([], lambda q: pytest.fail(str(q)), narrative_sources={'cover_letter': LETTER})
    result = filler.fill(page, {}, advance_pages=False)
    assert page.eval_on_selector('textarea', 'e => e.value') == ''
    assert not any(r.get('outcome') == 'verified' and r['label'].startswith('Cover letter') for r in result['records'])


def test_control_characters_are_rejected_before_anything_is_typed(page):
    view, field = _textarea(page)
    with pytest.raises(forms.FillError, match='U\\+0019'):
        forms.fill_field(page, view, field, CORRUPT, {})
    assert page.eval_on_selector('textarea', 'e => e.value') == ''
