"""Use the actual Workday nondisclosure captions without guessing a demographic trait."""
import pytest

from types import SimpleNamespace

from jobagent.tools import forms
from jobagent.filling.facts import choice
from jobagent.steps import apply
from test_filling_strategy import world, SourceModel


@pytest.mark.parametrize('caption', [
    'Decline', 'Decline to State (United States of America)',
    'I do not wish to provide this information',
    "I don't wish to provide this information",
    'I do not wish to self-identify',
])
def test_explicit_offered_nondisclosure_wordings_have_the_same_meaning(caption):
    assert forms.is_disclosure_refusal(caption)
    assert forms.match_option('Prefer not to say', ['No', 'Male', 'Other', caption])[0] == caption
    assert forms.already_shows('Prefer not to say', caption, 'combobox')


@pytest.mark.parametrize('caption', [
    'Not Specified (United States of America)', 'Decline the job offer',
    'I do not wish to provide this information, but I am a veteran',
    'Decline to State Asian', 'No', 'Other',
])
def test_similar_or_unspecified_captions_do_not_become_nondisclosure(caption):
    assert not forms.is_disclosure_refusal(caption)
    assert forms.match_option('Prefer not to say', [caption])[0] is None


class DisclosureModel(SourceModel):
    def with_structured_output(self, schema, **kwargs):
        if any(name.startswith('field_') for name in schema.model_fields):
            def invoke(_):
                return schema(**{name: apply.Answer(id=int(name.split('_')[1]),
                    value='' if name == 'field_3' else 'Prefer not to say', source='applicant')
                    for name in schema.model_fields if name.startswith('field_')})
            return SimpleNamespace(invoke=invoke)
        if schema is apply.Checks:
            return SimpleNamespace(invoke=lambda _: schema(checks=[]))
        return super().with_structured_output(schema, **kwargs)


@pytest.mark.parametrize('kind', ['select', 'combobox', 'radio'])
def test_optional_empty_disclosure_needs_no_trait_when_refusal_is_not_offered(kind):
    field = forms.Field(0, kind, 'Gender', options=['Yes', 'No'], value='', required=False)
    assert choice(field, ['Prefer not to say']) == ''
    field.required = True
    field.options_state = 'complete'
    assert choice(field, ['Prefer not to say']) is None
    field.required = False
    field.value = 'No'
    assert choice(field, ['Prefer not to say']) is None


@pytest.mark.parametrize('strategy', ['original', 'experimental', 'adaptive'])
def test_native_filler_opens_real_style_menus_and_corrects_the_stale_disclosures(world, strategy, monkeypatch):
    monkeypatch.setattr(apply, "hints", lambda *a, **k: {})
    world.data['preferences'] = [
        {'question': label, 'answer': 'Prefer not to say'}
        for label in ['Gender', 'Race / ethnicity', 'Veteran status', 'Hispanic or Latino?']
    ]
    # Options are absent until the menu opens, as in the observed Workday controls.
    world.setup('''<h1>Voluntary Disclosures</h1><form onsubmit="event.preventDefault();window.sent++">
      <label for=gender>Please indicate your gender. *</label><button type=button id=gender aria-haspopup=listbox>Male</button>
      <label for=ethnicity>Please select the ethnicity which most accurately describes how you identify yourself. *</label>
      <button type=button id=ethnicity aria-haspopup=listbox>Asian (United States of America)</button>
      <label for=veteran>Please indicate your veteran status. *</label><button type=button id=veteran aria-haspopup=listbox>I am not a veteran</button>
      <label for=hispanic>Please indicate if you identify yourself as Hispanic or Latino.</label>
      <button type=button id=hispanic aria-haspopup=listbox>Select One</button>
      <button>Submit Application</button></form><script>
      window.sent=0;window.picked=[];
      const options={gender:['Decline','Female','Male'],ethnicity:['Asian (United States of America)','Decline to State (United States of America)','Not Specified (United States of America)'],
        veteran:['I am not a veteran','I identify as a veteran','I do not wish to provide this information'],hispanic:['Yes','No']};
      for(const button of document.querySelectorAll('[aria-haspopup=listbox]')) {
        if(button.id!=='hispanic')button.setAttribute('aria-required','true');
        button.onclick=()=>{
          document.querySelectorAll('[role=listbox]').forEach(e=>e.remove());
          const menu=document.createElement('ul');menu.setAttribute('role','listbox');menu.id=button.id+'-list';
          button.setAttribute('aria-controls',menu.id);button.setAttribute('aria-expanded','true');
          for(const text of options[button.id]){
            const item=document.createElement('li');item.setAttribute('role','option');item.textContent=text;
            item.onclick=()=>{button.textContent=text;button.setAttribute('aria-expanded','false');window.picked.push([button.id,text]);menu.remove()};
            menu.appendChild(item);
          }
          button.after(menu);
        };
      }
      </script>''')
    result = apply.run(world.page, world.job, 'fixture', model=DisclosureModel(),
                       filling_strategy=strategy, log=lambda _: None)
    assert result['state'] == 'review', result.get('blockers')
    assert world.page.locator('#gender').inner_text() == 'Decline'
    assert world.page.locator('#ethnicity').inner_text() == 'Decline to State (United States of America)'
    assert world.page.locator('#veteran').inner_text() == 'I do not wish to provide this information'
    assert world.page.locator('#hispanic').inner_text() == 'Select One'
    assert not any(p[0] == 'hispanic' for p in world.page.evaluate('window.picked'))
    assert world.page.evaluate('window.sent') == 0
