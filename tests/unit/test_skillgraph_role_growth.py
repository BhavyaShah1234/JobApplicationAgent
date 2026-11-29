"""Incremental ingestion keeps configured roles and rejects invented duty words."""
from types import SimpleNamespace

import yaml

from jobagent.tools import skillgraph as sg
from test_skillgraph import jd,duty


def test_saved_incremental_ingest_creates_all_roles_even_without_postings(tmp_path):
    s=SimpleNamespace(data_dir=tmp_path/'data',state_dir=tmp_path/'state',skills_duty_merge=.92)
    s.data_dir.mkdir()
    (s.data_dir/'target_roles.yaml').write_text(yaml.safe_dump({'roles':[
        {'id':r,'title':r.upper()} for r in ('swe','ml','robotics','data_scientist')]}))
    sg.add_posting(jd('one',['Python']),'swe',s,ask=lambda *a:[duty('backend services','Python')])
    g=sg.load(s)
    assert {n['id'] for n in g.of_kind('role')}=={'role:swe','role:ml','role:robotics','role:data_scientist'}
    assert not g.children('role:ml') and not g.children('role:data_scientist')
    version=g.version
    sg.add_posting(jd('one',['Python']),'swe',s,ask=lambda *a:(_ for _ in ()).throw(AssertionError('No model for unchanged posting')))
    assert sg.load(s).version==version
    data=yaml.safe_load((s.data_dir/'target_roles.yaml').read_text());data['roles'].append({'id':'new','title':'New role'})
    (s.data_dir/'target_roles.yaml').write_text(yaml.safe_dump(data))
    sg.add_posting(jd('one',['Python']),'swe',s,ask=lambda *a:(_ for _ in ()).throw(AssertionError('Role refresh is local')))
    g=sg.load(s)
    assert g.nodes['role:new']['name']=='New role' and not g.children('role:new') and g.version==version+1


def test_invented_silk_duty_does_not_expand_the_graph_or_lose_real_skills():
    j=jd('Simulation',['QEMU','SIL']);j['responsibilities']=['Build software-in-the-loop (SIL) environments using QEMU.']
    g=sg.Graph();sg.ingest(g,j,'robotics',ask=lambda *a:[duty('silk environments','QEMU','SIL')])
    assert g.find('duty','silk environments') is None
    assert g.find('skill','QEMU') and g.find('skill','SIL')
    assert {g.nodes[d]['name'] for d,_ in g.parents(g.find('skill','QEMU'))}=={sg.GENERAL_DUTY}


def test_a_grounded_new_duty_and_canonical_paraphrase_both_remain_supported():
    j=jd('Simulation',['QEMU','SIL']);j['responsibilities']=['Build software-in-the-loop environments using QEMU.']
    g=sg.Graph();sg.ingest(g,j,'robotics',ask=lambda *a:[duty('software in the loop','QEMU'),duty('testing and quality','SIL')])
    assert g.find('duty','software in the loop') and g.find('duty','testing and quality')
