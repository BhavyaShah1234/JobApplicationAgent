"""Application values must not disappear merely because a footer select resembles a locale picker."""
import pytest
from test_application_form_scope import page
from jobagent.tools import forms
from jobagent.filling import discovery

@pytest.mark.parametrize('caption,options', [
 ('Current city',['Phoenix (AZ)','Tempe (AZ)','Tucson (AZ)']),
 ('Country',['India (IN)','Canada (CA)','Australia (AU)']),
])
def test_geography_choices_in_a_footer_are_not_assumed_to_be_languages(page,caption,options):
 html='<footer><label>'+caption+'<select>'+''.join('<option>'+x+'</option>' for x in options)+'</select></label></footer>'
 page.set_content(html)
 fields=forms.read_page(page).fields
 assert len(fields)==1 and fields[0].kind=='select'
 assert len(page.evaluate(discovery.INVENTORY))==1

def test_independent_global_language_picker_is_excluded_consistently(page):
 page.set_content('<footer><select aria-label="Change language"><option>English (US)</option><option>Français (CA)</option><option>Deutsch (DE,AT,CH)</option></select></footer>')
 assert forms.read_page(page).fields==[]
 assert page.evaluate(discovery.INVENTORY)==[]
