"""A supplied subject acronym can select a unique expansion, never a new major."""
import pytest

from jobagent.filling.facts import Fact, choice
from jobagent.filling.planned import PlannedFiller
from jobagent.tools.forms import Field


@pytest.mark.parametrize('short,long', [('AI','Artificial Intelligence'), ('CS','Computer Science'),
                                       ('CSE','Computer Science and Engineering')])
def test_explicit_subject_acronym_matches_its_unique_expansion(short, long):
    field = Field(0, 'combobox', 'Field of Study', options=[long], options_state='complete')
    assert choice(field, [short]) == long


@pytest.mark.parametrize('label,values,options', [
    ('Field of Study', ['Artificial Intelligence and Robotics'], ['Artificial Intelligence']),
    ('Field of Study', ['AI'], ['Artificial Intelligence', 'Applied Informatics']),
    ('Field of Study', ['CS'], ['Computer Science', 'Cognitive Science']),
    ('School or University', ['AI'], ['Applied Informatics']),
    ('Skills', ['AI'], ['Artificial Intelligence']),
    ('Field of Study', ['AI'], ['Applied Mathematics']),
])
def test_no_narrowing_ambiguity_or_other_field_alias(label, values, options):
    assert choice(Field(0, 'select', label, options=options), values) is None


def test_native_subject_picker_accepts_approved_alias_and_keeps_record_binding():
    from playwright.sync_api import sync_playwright
    from test_generic_forms import selected_search_picker

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        try:
            page = browser.new_page()
            selected_search_picker(page, 'Field of Study', '', ['Artificial Intelligence'])
            fact = Fact('subject', ['Field of Study'], 'Artificial Intelligence and Robotics',
                        'applicant/education/subject', variants=['AI'])
            filler = PlannedFiller([fact], lambda _: pytest.fail('An explicit supported subject variant is available'))
            result = filler.fill(page, advance_pages=False)
            assert result['state'] == 'page_complete', result['blockers']
            row = next(r for r in result['records'] if r.get('fact_id') == 'subject')
            assert row['readback'] == row['chosen'] == 'Artificial Intelligence'
            assert row['source'] == 'applicant/education/subject'
        finally:
            browser.close()
