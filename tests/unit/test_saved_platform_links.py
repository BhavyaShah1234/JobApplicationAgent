"""Named applicant profile links use saved literals without model guessing."""
import pytest

from jobagent.filling.facts import Fact
from jobagent.filling.routing import field_family, resolve_routed, route, binding_valid
from jobagent.tools.forms import Field


def saved(platform='LinkedIn', value='https://www.linkedin.com/in/owner', **kw):
    return Fact('links/'+platform, [platform], value, 'applicant/links/'+platform, **kw)


@pytest.mark.parametrize('label', [
    'Please provide a link to your LinkedIn profile:', 'LinkedIn URL (optional)',
    'Your LinkedIn', 'LinkedIn Profile',
    'LinkedIn (required)',
])
def test_single_platform_is_sourced_and_validated(label):
    f=Field(0,'text',label);fact=saved();r=route(f,[fact])
    d=resolve_routed(f,[fact],r)
    assert field_family(f)=='portfolio_link'
    assert (d.value,d.fact_id,d.source)==(fact.value,fact.id,fact.source)
    assert binding_valid(f,[fact],d.value,r)


@pytest.mark.parametrize('label', ['Your GitHub profile link','Link to Github','GitHub URL'])
def test_github_never_uses_the_linkedin_value(label):
    facts=[saved(),saved('GitHub','https://github.com/owner')]
    f=Field(0,'url',label);d=resolve_routed(f,facts)
    assert d.value=='https://github.com/owner' and d.fact_id=='links/GitHub'


@pytest.mark.parametrize('label,kind,section,help_text', [
    ("LinkedIn profile of your referrer",'text','',''),
    ('LinkedIn profile URL','text','Reference 1',''),
    ('LinkedIn URL','text','','Provide your manager’s profile'),
    ('Your spouse’s LinkedIn profile URL','text','',''),
    ('Company LinkedIn profile URL','text','',''),
    ('Their LinkedIn profile URL','text','',''),
    ('Recommender’s LinkedIn URL','text','',''),
    ('Portfolio password','text','',''),
    ('LinkedIn profile ID','text','',''),
    ('Describe a project on your GitHub profile','text','',''),
    ('Describe your portfolio','text','',''),
    ('Their portfolio URL','text','',''),
    ('Friend’s portfolio URL','text','',''),
    ('How did you hear about us? LinkedIn','select','',''),
    ('Do you have a LinkedIn profile?','radio','',''),
    ('Have you used GitHub?','text','',''),
    ('Your GitHub profile link','text','Work Experience 1',''),
])
def test_other_people_records_and_non_link_questions_cannot_borrow_owner_url(label,kind,section,help_text):
    f=Field(0,kind,label,section=section,help=help_text)
    d=resolve_routed(f,[saved(),saved('GitHub','https://github.com/owner')])
    assert d is None or d.value is None


@pytest.mark.parametrize('kw', [
    {'authority':'document'}, {'authority':'resume'}, {'record':True},
    {'section':'Reference 1'}, {'instructions':'Only with owner permission'},
])
def test_only_a_literal_unconditional_applicant_link_can_shortcut(kw):
    f=Field(0,'url','Your LinkedIn profile link')
    d=resolve_routed(f,[saved(**kw)])
    assert d is None or d.value is None


def test_conflicting_urls_do_not_pick_the_first():
    a=saved();b=Fact('links/alternate',['LinkedIn'],'https://linkedin.com/in/another','applicant/other')
    d=resolve_routed(Field(0,'text','LinkedIn URL'),[a,b])
    assert d.value is None and 'conflicting' in d.reason


def test_duplicate_equivalent_owner_links_are_not_a_conflict():
    a=saved();b=Fact('links/alternate',['LinkedIn'],'http://linkedin.com/in/owner/','applicant/other')
    d=resolve_routed(Field(0,'text','LinkedIn URL'),[a,b])
    assert d.value==a.value and d.fact_id==a.id


def test_profile_alias_containing_portfolio_keeps_the_saved_website_route():
    fact=Fact('website',['Portfolio / website','Portfolio URL','Website','Personal website'],
              'https://portfolio.example.test','applicant/links/Portfolio / website')
    d=resolve_routed(Field(0,'url','Link to your portfolio'),[fact])
    assert d.value==fact.value and d.fact_id==fact.id


def test_saved_linkedin_country_host_is_accepted_without_discovering_a_new_url():
    fact=saved(value='https://in.linkedin.com/in/owner')
    assert resolve_routed(Field(0,'url','LinkedIn URL'),[fact]).value==fact.value


@pytest.mark.parametrize('label',['LinkedIn','LinkedIn URL'])
def test_a_misfiled_platform_link_is_not_returned(label):
    d=resolve_routed(Field(0,'text',label),[saved(value='https://github.com/owner')])
    assert d is None or d.value is None


@pytest.mark.parametrize('label,expected', [
    ('LinkedIn, GitHub or portfolio link','https://www.linkedin.com/in/owner'),
    ('GitHub or LinkedIn profile URL','https://github.com/owner'),
    ('LinkedIn or GitHub','https://www.linkedin.com/in/owner'),
])
def test_combined_alternatives_keep_caption_order(label,expected):
    d=resolve_routed(Field(0,'text',label),[saved(),saved('GitHub','https://github.com/owner')])
    assert d.value==expected


@pytest.mark.parametrize('value',['linkedin.com/in/owner','javascript:alert(1)','not a URL'])
def test_non_http_literals_do_not_shortcut(value):
    d=resolve_routed(Field(0,'url','LinkedIn URL'),[saved(value=value)])
    assert d is None or d.value is None


def test_a_saved_link_takes_the_native_planner_path_without_model_or_hitl():
    from jobagent.filling.planned import PlannedFiller
    def forbidden(*a,**kw):raise AssertionError('Saved profile link must not need assistance')
    filler=PlannedFiller([saved()],forbidden,model=object());filler.invoke=forbidden
    d=filler.plan([Field(0,'text','Please provide a link to your LinkedIn profile:')])[0]
    assert d.value==saved().value and filler.model_calls==filler.questions==0
