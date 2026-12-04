"""Structured selected addresses answer compact field labels and qualified places."""
import pytest
from jobagent.filling.facts import compile_facts,resolve
from jobagent.filling.planned import PlannedFiller
from jobagent.tools.forms import Field

ADDRESS={'line1':'615 Church Street','line2':'','city':'Nashville','state':'TN','county':'Davidson County','postal_code':'37219','country':'United States'}

def facts(**changes):
 value={**ADDRESS,**changes}
 return compile_facts({'address':[{'question':'Current address','source':'application_address_lookup',
   'instructions':"Use this job's selected address consistently.",'answer':value}]},'')

@pytest.mark.parametrize('label,want', [('Address1','615 Church Street'),('Address 1','615 Church Street'),
 ('Address Line1','615 Church Street'),('Address2',''),('Address3',''),('County','Davidson County')])
def test_known_address_components_need_no_model_or_owner(label,want):
 f=Field(1,'text',label,section='Address')
 agent=PlannedFiller(facts(),lambda _:pytest.fail('Known address must not need HITL'))
 d=agent.plan([f])[1]
 assert d.value==want
 assert agent.questions==agent.model_calls==0

@pytest.mark.parametrize('section',['Work Experience 1','Education 2','Reference 1','Previous employer address'])
@pytest.mark.parametrize('label',['Address1','Address2','Address3','County'])
def test_candidate_address_components_do_not_answer_another_entity(section,label):
 assert resolve(Field(1,'text',label,section=section),facts()).value is None

@pytest.mark.parametrize('label,options,want',[
 ('City',['Nashville, Cheatham, TN','Nashville, Davidson, TN','Nashville, Williamson, TN'],'Nashville, Davidson, TN'),
 ('County',['Davidson, NC','Davidson, TN'],'Davidson, TN'),
 ('County',['Davidson'],'Davidson'),
])
def test_qualified_places_use_the_same_address_county_and_state(label,options,want):
 f=Field(1,'combobox',label,options=options,section='Address')
 assert resolve(f,facts()).value==want

@pytest.mark.parametrize('label,options',[('City',['Nashville, Cheatham, TN','Nashville, Davidson, NC']),('County',['Davidson, NC'])])
def test_a_complete_wrong_location_catalogue_is_not_a_match(label,options):
 assert resolve(Field(1,'combobox',label,options=options,section='Address'),facts()).value is None


def test_missing_tertiary_line_is_not_invented_for_an_unverified_personal_record():
 f=Field(1,'text','Address3',section='Address')
 personal=compile_facts({'Contact':[{'question':'Current address','answer':ADDRESS}]},'')
 assert resolve(f,personal).value is None
