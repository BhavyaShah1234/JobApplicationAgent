"""Captured optional Licenses section without a rendered list or editor."""
import pytest

from test_oracle_record_view import block, browser, only, page_html, show
from test_oracle_record_controller import portal, run


ADD_BIND = """enable: canAddProfileItem,
                   attr: { id: addButtonId, 'data-qa': qaAttributeAdd,
                        'data-profile-item-invalid': $component.isNidBlock || $component.isCitizenshipBlock ? !$component.isValid() : !isRequiredValidation() || customJsValidation?.showMessage?.()},
                   click: addProfileItem"""


def empty_license(*, extra='', attrs='', required=False, title='Licenses and Certificates', bind=ADD_BIND, button_type='button'):
    button=f'<button type="{button_type}" class="button apply-flow-profile-item-tile__new-tile" data-bind="{bind}" {attrs}><span>Add License</span></button>'
    html=block('',edit=button+extra,title=title).replace('<div class="profile-item-list " role="group"></div>','')
    return html if required else html.replace('apply-flow-block__title--required','')


def test_only_the_captured_optional_empty_shape_is_described_without_any_action(show):
    result=show(page_html(empty_license()))
    entry=only(result,'Licenses and Certificates')
    assert entry['problems']==[] and entry['records']==[] and entry['editor'] is None,entry
    assert entry['empty_declared'] is True and entry['required'] is False


@pytest.mark.parametrize('change',[
    {'required':True}, {'title':'Education'}, {'title':'Experience'}, {'button_type':'submit'},
    {'extra':'<span style="display:none">An existing licence</span>'},
    {'extra':'<article class="apply-flow-profile-item-tile" style="display:none"></article>'},
    {'extra':'<input type="hidden" value="Existing record">'},
    {'extra':'<div role="textbox"></div>'}, {'extra':'<unknown-license></unknown-license>'},
    {'extra':'<button type="button">Another action</button>'},
    {'attrs':'form="other"'}, {'attrs':'formaction="/submit"'},
    {'bind':'click: somethingElse'},
])
def test_required_unknown_or_nonempty_sections_cannot_be_mistaken_for_optional_empty(show,change):
    entry=only(show(page_html(empty_license(**change))),change.get('title','Licenses and Certificates'))
    assert entry['problems'] and not entry.get('empty_declared'),entry


def test_the_empty_optional_license_section_does_not_hide_or_replace_other_record_checks(run):
    html=portal().replace('</ul>',empty_license()+'</ul>',1)
    result,_=run(html)
    assert result['trusted'] and len(result['records'])==4,result
    assert result['presses']=={'edit':4,'cancel':4} and result['skills']['shown']==2


def test_a_shadow_widget_is_not_treated_as_an_empty_native_wrapper(show):
    html=page_html(empty_license(extra='<div id="shadow-host"></div>'))+'''<script>
      document.getElementById('shadow-host').attachShadow({mode:'open'}).innerHTML='<span>Existing licence</span>';
    </script>'''
    entry=only(show(html),'Licenses and Certificates')
    assert entry['problems'] and not entry.get('empty_declared'),entry
