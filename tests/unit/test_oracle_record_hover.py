"""Exercise normal record-action reveal without clicking hidden or disabled controls."""
import pytest

from test_oracle_record_controller import browser, portal, run


@pytest.mark.parametrize('reveal',['delayed_hover','summary_focus'])
def test_a_record_action_can_be_revealed_by_its_authored_hover_or_summary_focus(run,reveal):
    css='''<style>
      .apply-flow-profile-item-tile__actions-container {visibility:hidden!important}
      article[data-actions-ready=true] .apply-flow-profile-item-tile__actions-container {visibility:visible!important}
    </style>'''
    event='mouseover' if reveal=='delayed_hover' else 'focusin'
    delay=350 if reveal=='delayed_hover' else 0
    script='''<script>document.addEventListener(EVENT,e=>{
      const article=e.target.closest('article.apply-flow-profile-item-tile');
      if(article)setTimeout(()=>article.setAttribute('data-actions-ready','true'),DELAY);
    });</script>'''.replace('EVENT',repr(event)).replace('DELAY',str(delay))
    result,page=run(portal()+css+script)
    assert result['trusted'] and result['presses']=={'edit':4,'cancel':4},result
    assert page.evaluate('counts.save===0 && counts.del===0 && counts.add===0 && counts.sent===0')


def test_a_disabled_edit_is_never_forced_after_its_summary_receives_focus(run):
    html=portal().replace('aria-label="Edit"','aria-label="Edit" disabled',1)
    result,page=run(html)
    assert not result['trusted'] and result['presses']=={'edit':0,'cancel':0},result
    assert page.evaluate('counts.edit===0 && counts.cancel===0')


@pytest.mark.parametrize('headers,expected',[
    ({'authorization':'SECRET','cookie':'SECRET'},{}),
    ({'upsert-mode':'true'},{'upsert_mode':'true'}),
    ({'upsert-mode':' false ','x-http-method-override':'PATCH'},{'upsert_mode':'false','method_override':'patch'}),
    ({'upsert-mode':'SECRET','x-http-method-override':'SECRET'},
     {'upsert_mode':'unrecognised','method_override':'unrecognised'}),
])
def test_only_fixed_nonsecret_operation_enums_are_retained(headers,expected):
    from types import SimpleNamespace
    from jobagent.filling import oracle_record_controller as controller
    assert controller._operation_hints(SimpleNamespace(headers=headers))==expected


def test_operation_enums_are_attached_to_the_observed_request_without_copying_headers(run):
    import json
    html=portal(mode='post-cancel').replace("'content-type':'application/json'",
        "'content-type':'application/json','upsert-mode':'true','x-http-method-override':'PATCH','authorization':'SECRET'")
    result,_=run(html)
    assert not result['trusted'] and result['presses']=={'edit':1,'cancel':1}
    assert result['requests'][0]['upsert_mode']=='true'
    assert result['requests'][0]['method_override']=='patch'
    assert 'SECRET' not in json.dumps(result)


def test_unavailable_operation_metadata_cannot_raise_and_drop_the_observed_write():
    from jobagent.filling import oracle_record_controller as controller
    class ClosedRequest:
        @property
        def headers(self):
            raise RuntimeError('SECRET')
    assert controller._operation_hints(ClosedRequest())=={'operation_hints_unavailable':True}
