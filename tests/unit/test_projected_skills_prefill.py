"""Stale multi-select chips cannot replace the selected source's skill names."""
from jobagent.filling.planned import Mappings, PlannedFiller
from jobagent.tools.forms import Field
from test_resume_skill_sources import facts, no_human


class EmptyModel:
    """Count unnecessary render calls while returning no replacement answers."""
    model_name = 'structured-fixture'

    def __init__(self):
        self.calls = 0

    def with_structured_output(self, *args, **kwargs):
        return self

    def invoke(self, _):
        self.calls += 1
        return Mappings()


def test_partial_selected_chips_do_not_trigger_a_new_skills_render():
    model = EmptyModel()
    field = Field(0, 'combobox', 'Type to Add Skills', section='Skills', multiple=True,
                  value='Python; FRAMEWORKS', options=['Python','FRAMEWORKS'], options_state='partial')
    filler = PlannedFiller(facts(), no_human, model=model)
    answer = filler.plan([field])[0]
    assert answer.value == 'Python; JavaScript; C++'
    assert answer.fact_id.endswith('/Skills/answer/selected')
    assert model.calls == filler.model_calls == 0


def test_native_filler_replaces_stale_chips_with_only_sourced_skills():
    from playwright.sync_api import sync_playwright
    from test_generic_forms import selected_search_picker

    model = EmptyModel()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        try:
            page = browser.new_page()
            selected_search_picker(page, 'Type to Add Skills', 'FRAMEWORKS',
                                   ['Python','JavaScript','C++ Programming Language','FRAMEWORKS'], multiple=True)
            page.locator('[data-automation-id=multiSelectContainer]').evaluate(
                "e=>e.dataset.uxiWidgetType='multiselect'")
            filler = PlannedFiller(facts(), no_human, model=model)
            result = filler.fill(page, advance_pages=False)
            assert result['state'] == 'page_complete', result['blockers']
            row = next(r for r in result['records'] if r.get('fact_id','').endswith('/Skills/answer/selected'))
            assert set(row['readback'].split('; ')) == {'Python','JavaScript','C++ Programming Language'}
            assert 'FRAMEWORKS' not in row['answer']
            assert model.calls == filler.model_calls == 0
        finally:
            browser.close()
