"""The opt-in original writer must report nondisclosure the same way as the default writer."""
import pytest
from jobagent.steps import apply as A
from jobagent.tools import forms
from test_filling_strategy import world  # noqa: F401


@pytest.mark.parametrize('checked', ['', 'checked'])
def test_original_readback_records_optional_nondisclosure_without_claiming_a_trait_answer(world, monkeypatch, checked):
    label='I am Hispanic or Latino'
    world.data['Self identification']=[{'question':label,'answer':'Prefer not to say'}]
    world.setup('<h1>Application</h1><form><label>'+label+'<input id=h type=checkbox '+checked+
                '></label><button type=button>Submit Application</button></form>')
    world.page.goto('https://fixture.test/apply')
    # Seed an already source-checked owner answer: the behavior under test is
    # the real legacy writer/readback record, not the language model's plan.
    monkeypatch.setattr(A,'plan',lambda fields,*a,**kw:({f.id:A.Answer(id=f.id,value='Prefer not to say',source='applicant')
                                                      for f in fields},[]))
    monkeypatch.setattr(A,'check',lambda *a,**kw:None)
    rows=[]
    view,_=A.fill_page(world.page,A.context(world.job,'fixture'),{},object(),lambda _:None,rows,1,env={})
    row=next(r for r in rows if r['label']==label)
    assert row['outcome']=='declined' and row['verified'] is False and row['answered'] is False, row
    assert row['field_key'] and not world.page.locator('#h').is_checked()
    assert not forms.has_value(next(f for f in view.fields if f.label==label))
