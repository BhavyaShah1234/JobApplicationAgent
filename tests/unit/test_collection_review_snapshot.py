"""Saved collection evidence belongs to the immutable approval snapshot, without password content."""
from copy import deepcopy
import json

import pytest

from jobagent.steps import submit
from jobagent.tools.forms import PageView


def records():
    return [{'page':1,'section':f'Education {n}','kind':'text','label':'School','answer':school,
             'filled':school,'readback':school,'verified':True,'outcome':'verified','fact_id':f'degree/{n}/school',
             'collection_receipt':{'collection':'collection:education:education_label','record':n,
                 'origin':'existing card' if n==1 else 'saved by owned Update',
                 'source_ids':{'school':f'degree/{n}/school'},
                 'card':{'components':[{'label':'School','value':school}],
                         'actions':[f'Edit {school}',f'Delete {school}']},'problems':[]}}
            for n,school in [(1,'Desert State University'),(2,'Coastal Institute of Technology')]]


def freeze(monkeypatch,items):
    monkeypatch.setattr(submit,'_attachments',lambda *a:[])
    return submit.freeze_payload(None,PageView([],[],[],[],{}),items)


def test_closed_card_receipts_survive_the_approval_snapshot_as_distinct_records(monkeypatch):
    items=records();sha,payload=freeze(monkeypatch,items)
    assert len(payload['reviewed'])==2
    for old,new in zip(items,payload['reviewed']):
        assert new['collection_receipt']==old['collection_receipt']
        assert (new['section'],new['fact_id'])==(old['section'],old['fact_id'])
    assert freeze(monkeypatch,deepcopy(items))[0]==sha


@pytest.mark.parametrize('part',['card','source','origin','record'])
def test_receipt_only_changes_invalidate_the_approval_fingerprint(monkeypatch,part):
    items=records();sha,_=freeze(monkeypatch,items)
    receipt=items[0]['collection_receipt']
    if part=='card':receipt['card']['components'][0]['value']='Different school'
    if part=='source':receipt['source_ids']['school']='different-source'
    if part=='origin':receipt['origin']='different origin'
    if part=='record':receipt['record']=2
    assert freeze(monkeypatch,items)[0]!=sha


def test_frozen_receipts_do_not_share_mutable_objects_with_live_application_records(monkeypatch):
    items=records();_,payload=freeze(monkeypatch,items)
    items[0]['collection_receipt']['card']['components'][0]['value']='Changed after freeze'
    assert payload['reviewed'][0]['collection_receipt']['card']['components'][0]['value']=='Desert State University'
    payload['reviewed'][1]['collection_receipt']['source_ids']['school']='Changed in snapshot'
    assert items[1]['collection_receipt']['source_ids']['school']=='degree/2/school'


def test_passwords_do_not_leak_via_unexpected_nested_collection_metadata(monkeypatch):
    items=[{'page':1,'kind':'password','label':'Password','answer':'secret-fixture',
            'filled':'secret-fixture','readback':'secret-fixture',
            'collection_receipt':{'card':{'components':[{'value':'secret-fixture'}]}}}]
    _,payload=freeze(monkeypatch,items)
    assert 'secret-fixture' not in json.dumps(payload)
    assert 'collection_receipt' not in payload['reviewed'][0]
    assert payload['reviewed'][0]['answer']=='[redacted]'
