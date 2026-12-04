"""The site's explicit validation response is not an HTTP write receipt."""
import json
from types import SimpleNamespace

import pytest

from jobagent.filling import oracle_record_writer as W
from test_oracle_record_writer import portal, record, GOOD
from test_oracle_record_controller import POSTING, URL, STUDIES, browser, facts  # noqa: F401

# Captured public site protocol; this fixture also runs against the old writer.
EDUCATION_SUCCESS = "IRC-Education Validation Successful (IRC--1)"


@pytest.mark.parametrize('mode,status,text,expected', [
    ('Y',400,EDUCATION_SUCCESS,'validation_passed'),
    ('Y',400,EDUCATION_SUCCESS+'; another error','failed'),
    ('Y',400,'Invalid education','failed'),
    ('Y',200,EDUCATION_SUCCESS,'unknown'),
    ('N',400,EDUCATION_SUCCESS,'unknown'),
    (None,400,EDUCATION_SUCCESS,'unknown'),
])
def test_validation_is_bound_to_its_request_mode_status_and_exact_response(mode,status,text,expected):
    headers={} if mode is None else {'ora-irc-validation-mode':mode}
    req=SimpleNamespace(method='POST',resource_type='fetch',url=URL.split('/en/')[0]+'/hcmRestApi/resources/latest/recruitingCECandidateEducationItems',headers=headers,post_data='{}')
    writer=W._Write(SimpleNamespace(url=URL),POSTING,2);writer.phase='save';writer.seen(req)
    writer.answered(SimpleNamespace(request=req,status=status,text=lambda:text))
    writer.finished(req)
    assert writer.verdict()==expected
    assert text not in json.dumps(writer.requests)


def test_another_requests_marker_cannot_complete_this_validation():
    url=URL.split('/en/')[0]+'/hcmRestApi/resources/latest/recruitingCECandidateEducationItems'
    request=lambda:SimpleNamespace(method='POST',resource_type='fetch',url=url,headers={'ora-irc-validation-mode':'Y'},post_data='{}')
    mine,other=request(),request();other.post_data='{"Different":true}'
    writer=W._Write(SimpleNamespace(url=URL),POSTING,2);writer.phase='save';writer.seen(mine)
    writer.answered(SimpleNamespace(request=other,status=400,text=lambda:EDUCATION_SUCCESS))
    writer.finished(other)
    assert writer.verdict()=='unknown'


@pytest.mark.browser
@pytest.mark.parametrize('marker,expected', [(EDUCATION_SUCCESS,'saved_reopen_matched_editor_open'),('Invalid education','save_response_failed')])
def test_one_native_save_can_validate_and_reopen_without_claiming_storage(browser,marker,expected):  # noqa: F811
    html=portal(mode='plain-create')
    target="if(mode==='plain-create')send(ITEMS,'POST',J)"
    assert target in html
    html=html.replace(target,"if(mode==='plain-create')send(ITEMS,'POST',{...J,'Ora-Irc-Validation-Mode':'Y'})")
    with browser.new_context() as context:
        page=context.new_page()
        def serve(route):
            if route.request.method=='OPTIONS':
                return route.fulfill(status=204,headers={'access-control-allow-origin':'*','access-control-allow-headers':'*'})
            if route.request.method!='GET':
                return route.fulfill(status=400,content_type='text/plain',body=marker)
            return route.fulfill(content_type='text/html',body=html)
        context.route('**/*',serve);page.goto(URL);source=facts()
        result=W.correct(page,source,posting=POSTING,tile_id='tile-e0',source_record=record(source,STUDIES[0]['school']),timeout_s=3)
        assert result['state']==expected,result
        assert result['presses']['save']==1 and result['presses']['cancel']==0
        assert result['persistence']=='not_established' and 'ready' not in result and 'trusted' not in result
        assert [page.evaluate('counts.'+k) for k in ('sent','add','del','next')]==[0,0,0,0]
        if marker==EDUCATION_SUCCESS:
            assert result['server']=='validation_passed' and result['server_operation']=='validation_only'
            assert result['ui_readback']=='matched_on_reopen' and page.evaluate("model['tile-e0']")==GOOD[0]
        else:
            assert result['server']=='failed' and result['presses']['edit']==1


@pytest.mark.parametrize('change', ['foreign_origin','another_path','upsert','override','unreadable'])
def test_a_marker_cannot_expand_origin_operation_or_body_authority(change):
    url='https://valid.fa.oraclecloud.com/hcmRestApi/resources/latest/recruitingCECandidateEducationItems'
    headers={'ora-irc-validation-mode':'Y'}
    if change=='foreign_origin':url=url.replace('valid.fa','different.fa')
    if change=='another_path':url=url.replace('recruitingCECandidateEducationItems','recruitingCECandidates')
    if change=='upsert':headers['upsert-mode']='true'
    if change=='override':headers['x-http-method-override']='DELETE'
    req=SimpleNamespace(method='POST',resource_type='fetch',url=url,headers=headers,post_data='{}')
    writer=W._Write(SimpleNamespace(url=URL),POSTING,2);writer.phase='save'
    calls=[]
    response=SimpleNamespace(request=req,status=400)
    def body():
        calls.append('read')
        if change=='unreadable':raise ValueError('PRIVATE-ERROR-MUST-NOT-BE-RETAINED')
        return EDUCATION_SUCCESS
    response.text=body
    def validate():
        writer.answered(response)  # a response pumped during the DOM-origin check
        writer.finished(req)
        assert not calls
        return True
    writer.backend=SimpleNamespace(origin='https://valid.fa.oraclecloud.com',valid=validate)
    writer.seen(req);writer.answered(response);writer.finished(req)
    assert not calls and writer.verdict()=='unknown'
    assert calls==(['read'] if change=='unreadable' else [])
    assert 'PRIVATE-ERROR' not in json.dumps(writer.requests)
