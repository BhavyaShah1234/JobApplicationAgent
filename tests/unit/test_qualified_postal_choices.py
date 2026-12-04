"""The postal grid's complete geographic caption must match the selected address."""
import pytest
from jobagent.filling.facts import resolve
from jobagent.tools.forms import Field
from test_structured_address_controls import facts
from test_hierarchical_address_widgets import browser,page,test_address_dependencies_choose_qualified_county_city_and_zip_without_hitl as dependent_address

@pytest.mark.parametrize('label',['37219, Nashville, Davidson, TN','37219, Nashville, TN'])
def test_postal_caption_is_built_only_from_the_same_address(label):
    field=Field(1,'combobox','Postal Code',section='Address',options=[label])
    assert resolve(field,facts()).value==label

@pytest.mark.parametrize('label',[
    '37219, Nashville, Cheatham, TN','37219, Nashville, Davidson, NC',
    '37219, Another City, Davidson, TN','37218, Nashville, Davidson, TN',
])
def test_same_zip_prefix_does_not_select_another_place(label):
    field=Field(1,'combobox','Postal Code',section='Address',options=[label])
    assert resolve(field,facts()).value is None


def test_lazy_dependent_postal_grid_selects_the_complete_source_qualified_row(page,monkeypatch):
    original=page.set_content
    def qualified(html,*a,**kw):
        assert "?['37219']:[]" in html
        html=html.replace("?['37219']:[]","?['37219, Nashville, Davidson, TN']:[]")
        html=html.replace("['city','county'].includes(name)","['city','county','postal'].includes(name)")
        return original(html,*a,**kw)
    monkeypatch.setattr(page,'set_content',qualified)
    dependent_address(page)
