"""The native filler replaces stale demographic/sponsorship selections."""
import pytest

from jobagent.steps import apply
from test_filling_strategy import world, SourceModel


@pytest.mark.parametrize('strategy',['experimental','adaptive'])
def test_native_filler_honors_privacy_and_sponsorship_without_submitting(world,strategy):
    labels=['Gender','Race / ethnicity','Hispanic or Latino?','Veteran status','Disability status',
            'Do you require visa sponsorship?']
    world.data['preferences']=[{'question':label,'answer':'Yes' if i==5 else 'Prefer not to say'}
                               for i,label in enumerate(labels)]
    refusal=["I don't wish to answer",'Decline to self-identify','Prefer not to say',
             'I choose not to disclose','I do not want to answer','Yes']
    wrong=['Male','Asian','No','Not a veteran','No','No']
    fields=''.join(f'<label>{label}<select id="q{i}" required><option selected>{wrong[i]}</option>'
                   f'<option>{refusal[i]}</option></select></label>' for i,label in enumerate(labels))
    world.setup('<h1>Application</h1>'+fields+
        '<button onclick="window.sent++">Submit application</button><script>window.sent=0</script>')
    result=apply.run(world.page,world.job,'fixture',model=SourceModel(),
                     filling_strategy=strategy,log=lambda _:None)
    assert result['state']=='review',result.get('blockers')
    assert [world.page.locator(f'#q{i}').input_value() for i in range(6)]==refusal
    assert world.page.evaluate('window.sent')==0


@pytest.mark.parametrize('strategy', ['experimental', 'adaptive'])
def test_optional_eeo_selects_choose_opt_out_instead_of_clearing_the_placeholder(world, strategy):
    world.data['preferences'] = [
        {'question': label, 'answer': 'Prefer not to say'} for label in ('Gender', 'Race')]
    world.setup('''<h1>EEO</h1><fieldset><legend>Voluntary Information</legend>
        <label>Gender<select id=gender><option value="" disabled selected>— Make a Selection —</option>
          <option value=M>Male</option><option value=F>Female</option><option value=O>Opt Out</option></select></label>
        <label>Race<select id=race><option value="" disabled selected>— Make a Selection —</option>
          <option value=A>Asian</option><option value=O>Opt Out</option></select></label></fieldset>
        <button onclick="window.sent++">Submit application</button><script>window.sent=0</script>''')
    result = apply.run(world.page, world.job, 'fixture', model=SourceModel(),
                       filling_strategy=strategy, log=lambda _: None)
    assert result['state'] == 'review', result.get('blockers')
    assert world.page.locator('#gender').input_value() == 'O'
    assert world.page.locator('#race').input_value() == 'O'
    assert world.page.evaluate('window.sent') == 0


@pytest.mark.parametrize('strategy', ['experimental', 'adaptive'])
def test_optional_disability_selects_the_punctuated_refusal(world, strategy):
    world.data['self_identification'] = [
        {'question': 'Disability status', 'answer': 'Prefer not to say'}]
    world.setup(
        '<h1>Preliminary questions</h1><fieldset><legend>Do you have (or have a history/record of having) a disability? (definitions)</legend>'
        '<label><input type=radio name=disability value=yes>Yes, I have a disability, or have had one in the past.</label>'
        '<label><input type=radio name=disability value=no>No, I do not have a disability and have not had one in the past.</label>'
        '<label><input type=radio name=disability value=decline>I do not want to answer.</label></fieldset>'
        '<button onclick="window.sent++">Submit application</button><script>window.sent=0</script>')
    result = apply.run(world.page, world.job, 'fixture', model=SourceModel(),
                       filling_strategy=strategy, log=lambda _: None)
    assert result['state'] == 'review', result.get('blockers')
    assert world.page.locator('input[name=disability]:checked').count() == 1
    assert world.page.locator('input[name=disability]:checked').input_value() == 'decline'
    assert world.page.evaluate('window.sent') == 0
