"""A required control arriving after a completed plan must be filled before Next."""
import pytest

from jobagent.filling.planned import PlannedFiller
from jobagent.steps import apply
from test_filling_strategy import world, SourceModel


@pytest.mark.parametrize('strategy', ['experimental', 'adaptive'])
def test_late_followups_are_planned_before_advancing_and_keep_one_logical_page(world, monkeypatch, strategy):
    world.data['Contact'].append({'question': 'Favorite editor', 'answer': 'Vim'})
    world.setup('''<h1>Application Questions</h1><div id=fields>
      <label>Given Name<input id=first required></label></div><div id=errors></div>
      <button id=next type=button>Save and Continue</button><script>
      window.invalidNext=0;window.sent=0;
      document.getElementById('next').onclick=()=>{
        if([...document.querySelectorAll('input[required]')].some(e=>!e.value)) {
          window.invalidNext++;document.getElementById('errors').innerHTML='<h2>Errors Found</h2><p>A field is required</p>';
        } else {
          document.getElementById('fields').remove();document.getElementById('errors').remove();
          document.querySelector('h1').textContent='Review';
          document.getElementById('next').textContent='Submit Application';
          document.getElementById('next').onclick=()=>window.sent++;
        }
      };</script>''')
    real_fill = PlannedFiller.fill
    pending = iter(['Family Name', 'Email', 'Favorite editor'])

    def fill_with_late_server_render(self, page, *args, **kwargs):
        result = real_fill(self, page, *args, **kwargs)
        if result['state'] == 'page_complete':
            label = next(pending, None)
            if label:
                # A server render lands in the adapter's final read, after the
                # engine has completed. No test code supplies a field value.
                page.evaluate('''label=>{const box=document.createElement('label');box.textContent=label;
                    const input=document.createElement('input');input.required=true;box.append(input);
                    document.getElementById('fields').append(box)}''', label)
        return result

    monkeypatch.setattr(PlannedFiller, 'fill', fill_with_late_server_render)
    result = apply.run(world.page, world.job, 'fixture', model=SourceModel(),
                       filling_strategy=strategy, log=lambda _: None)
    assert result['state'] == 'review', result.get('reason')
    assert result['verified'] == len(result['fields']) == 4
    assert {row['page'] for row in result['fields']} == {1}
    assert world.page.evaluate('window.invalidNext') == 0
    assert world.page.evaluate('window.sent') == 0
