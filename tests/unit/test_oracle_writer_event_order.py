"""A DOM-reading request observer may pump a response callback before its request handler returns."""
import json
from types import SimpleNamespace

import pytest

from jobagent.filling import oracle_record_writer as W

PAGE = 'https://careers.fixture.test/en/sites/s/job/123456/apply/section/2'
API = 'https://fixture.fa.us2.oraclecloud.com'


@pytest.mark.parametrize('event,expected', [('response','http_2xx'),('failure','failed')])
def test_request_is_registered_before_backend_validation_can_deliver_its_response(event,expected):
    request = SimpleNamespace(method='POST',resource_type='fetch',url=API+'/hcmRestApi/resources/latest/recruitingCECandidateEducationItems',
        headers={'content-type':'application/json','upsert-mode':'true'},post_data=json.dumps({'Major':'Synthetic study'}))
    writer = W._Write(SimpleNamespace(url=PAGE),PAGE.rsplit('/apply/',1)[0],3)
    writer.phase = 'save'
    def validate():
        # Playwright's synchronous DOM read can dispatch either callback while
        # request handling is still on the stack.
        if event=='response':writer.answered(SimpleNamespace(request=request,status=200))
        else:writer.broke(request)
        return True
    writer.backend = SimpleNamespace(origin=API,valid=validate)
    writer.seen(request)
    assert len(writer.requests)==1 and writer.requests[0]['classification']=='education_items'
    assert writer.verdict()==expected, writer.requests
    assert writer.requests[0]['status']==(200 if event=='response' else None)
    assert writer.requests[0]['failed']==(event=='failure')
