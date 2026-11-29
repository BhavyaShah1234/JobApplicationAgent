"""Homonymous products must not share ownership or graph suggestions."""
import json
from types import SimpleNamespace

import pytest
import yaml

from jobagent.tools import skillgraph as sg


def settings(tmp_path, *, skills=(), prose=''):
    s=SimpleNamespace(data_dir=tmp_path/'data',state_dir=tmp_path/'state',skills_use_graph=True,skills_max_neighbours=6)
    (s.data_dir/'templates').mkdir(parents=True)
    (s.data_dir/'templates/resume.tex').write_text(r'\resumeItem{'+prose+'}')
    (s.data_dir/'master_profile.yaml').write_text(yaml.safe_dump({'skills':{'tools':list(skills)}}))
    return s


def posting(text, *, name='Unity'):
    return {'source_url':'https://example.test/di-job','technical_skills':[name,'C#'],
            'responsibilities':[text]}


def ingest(jd, *, result='Unity'):
    g=sg.Graph()
    sg.ingest(g,jd,'swe',ask=lambda *_:[sg.DutyOut(duty='backend services',skills=[
        sg.SkillOut(name=result,category='framework'),sg.SkillOut(name='C#',category='language')])])
    return g


@pytest.mark.parametrize('result',['Unity','Unity Container','Unity.Container'])
def test_posting_context_keeps_di_product_distinct_even_when_model_repeats_bare_name(tmp_path,result):
    jd=posting('OOD & Design Patterns, e.g., Inversion of Control (Microsoft Dependency Extensions / Autofac/Unity)')
    g=ingest(jd,result=result)
    container=g.find('skill','Unity Container')
    assert container and not g.find('skill','Unity')
    assert g.parents(container)==[('duty:backend services',1)]
    assert not any(sg.norm(a)=='unity' for a in g.nodes[container]['aliases'])
    owned=sg.owned_with_evidence(g,['Unity3D'],settings(tmp_path,prose='Built robotics visualizations in Unity game engine.'))
    assert 'unity container' not in owned
    assert sg.suggest(g,['C#'],'swe',owned,set())['owned']==[]
    assert any(x['skill']=='Unity Container' for x in sg.suggest(g,['C#'],'swe',owned,set())['review'])


def test_game_engine_ownership_still_works(tmp_path):
    g=ingest(posting('Build real-time 3D games using Unity.'))
    assert g.find('skill','Unity') and not g.find('skill','Unity Container')
    assert 'unity' in sg.owned_with_evidence(g,[],settings(tmp_path,prose='Built games using Unity.'))


@pytest.mark.parametrize('skill',['Unity Container','Unity.Container','Unity DI'])
def test_explicit_di_ownership_does_not_imply_game_engine(tmp_path,skill):
    g=ingest(posting('Use Unity for dependency injection.'));g.add('skill','Unity')
    owned=sg.owned_with_evidence(g,[],settings(tmp_path,skills=[skill]))
    assert 'unity container' in owned and 'unity' not in owned


def test_di_prose_is_not_game_engine_prose(tmp_path):
    g=sg.Graph();g.add('skill','Unity');g.add('skill','Unity Container')
    owned=sg.owned_with_evidence(g,[],settings(tmp_path,prose='Implemented services using Unity Container.'))
    assert 'unity container' in owned and 'unity' not in owned


def test_employer_metadata_cannot_change_product_identity():
    jd=posting('Build real-time games using Unity.')
    jd.update(company='Autofac Dependency Injection Company',values=['Inversion of Control'])
    g=ingest(jd)
    assert g.find('skill','Unity') and not g.find('skill','Unity Container')


def test_qualified_di_posting_does_not_suggest_its_own_skill(tmp_path):
    s=settings(tmp_path,skills=['Unity3D']);jd=posting('Use Unity for dependency injection.')
    g=ingest(jd);sg.save(g,'fixture','',s)
    d=tmp_path/'job';d.mkdir();(d/'jd.json').write_text(json.dumps(jd))
    res=sg.job_suggestions(d,jd,'swe',['Unity3D'],s)
    assert not any(x['skill']=='Unity Container' for k in ('owned','review') for x in res.get(k,[]))
