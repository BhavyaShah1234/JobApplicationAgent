"""Graph neighbours need affirmative candidate evidence, not a nearby mention."""
import json
from types import SimpleNamespace

import pytest
import yaml

from jobagent.tools import skillgraph as sg


def setup(tmp_path, *, tex='', profile=None, card=None):
    s=SimpleNamespace(data_dir=tmp_path/'data',state_dir=tmp_path/'state')
    (s.data_dir/'templates').mkdir(parents=True)
    (s.data_dir/'templates'/'resume.tex').write_text(tex)
    (s.data_dir/'master_profile.yaml').write_text(yaml.safe_dump(profile or {}))
    if card is not None:
        d=s.state_dir/'github'/'cards';d.mkdir(parents=True)
        (d/'own.json').write_text(json.dumps(card))
    g=sg.Graph()
    for skill in ('Kubernetes','Docker','Terraform','.NET','Node.js','SQL','Go'):
        g.add('skill',skill)
    g.alias(g.find('skill','Kubernetes'),'k8s')
    return s,g


@pytest.mark.parametrize('text', [
    'No experience with Kubernetes.', 'I have never used Kubernetes.',
    'Built the platform without Kubernetes.', 'Not familiar with Kubernetes.',
    "I haven't worked with Kubernetes.", 'I lack Kubernetes experience.',
    'I want to learn Kubernetes.', 'Planning to use Kubernetes.',
    'Required skills: Kubernetes.', 'Preferred: Kubernetes.',
    'Our customers use Kubernetes.', 'My colleague built a Kubernetes service.',
    'The company deploys Kubernetes.', 'Kubernetes is maintained by our teammates.',
    'We built Python APIs and our customers use Kubernetes.',
    'I deployed Docker while my colleagues maintained Kubernetes.',
    'Used Docker rather than Kubernetes.', 'Collaborated with their Kubernetes team.',
])
def test_negative_aspirational_and_third_party_mentions_stay_unowned(tmp_path,text):
    s,g=setup(tmp_path,tex='\\resumeItem{'+text+'}')
    assert 'kubernetes' not in sg.owned_with_evidence(g,[],s)


@pytest.mark.parametrize('text', [
    'Built Kubernetes services.', 'I deployed Kubernetes for our customers.',
    'We maintained Kubernetes clusters.', 'Experience with Kubernetes.',
    'Used not only Kubernetes but also Docker.',
    'Never used Terraform; built Kubernetes services.',
    'No Docker experience, but deployed Kubernetes.',
    'Our customers use Terraform. Built Kubernetes services.',
    'Cut latency without Docker, using Kubernetes.',
    'Trained deep learning models on Kubernetes.',
    'Implemented path planning using Kubernetes.',
    'Implemented motion planning to navigate using Kubernetes.',
])
def test_positive_first_party_bullets_are_still_owned(tmp_path,text):
    s,g=setup(tmp_path,tex='\\resumeItem{'+text+'}')
    assert 'kubernetes' in sg.owned_with_evidence(g,[],s)


def test_tex_comments_preamble_urls_and_profile_requirements_are_not_evidence(tmp_path):
    s,g=setup(tmp_path,tex=r'''% Kubernetes
\newcommand{\example}{Terraform}
\begin{document}
% Kubernetes example suggestion
\href{https://example.com/Docker}{My work}
\resumeItem{Built Python services.}
\end{document}''',profile={'job_requirements':['Kubernetes'],'notes':'Docker requested by employer',
                          'target_skills':['Terraform']})
    assert not {'kubernetes','docker','terraform'} & sg.owned_with_evidence(g,[],s)


def test_only_positive_candidate_profile_prose_is_promoted(tmp_path):
    s,g=setup(tmp_path,profile={'summary':'Experienced with Node.js.',
        'experience':[{'bullets':['Built Kubernetes APIs.','No Terraform experience.']}],
        'projects':[{'bullets':['Implemented .NET services.']}],
        'notes':'Docker'})
    owned=sg.owned_with_evidence(g,[],s)
    assert {'nodejs','kubernetes','.net'} <= owned
    assert not {'terraform','docker'} & owned


def test_aliases_and_short_names_keep_existing_ownership_boundaries(tmp_path):
    s,g=setup(tmp_path,tex=r'\resumeItem{Built services on k8s with SQL. Go the extra mile.}')
    owned=sg.owned_with_evidence(g,[],s)
    assert {'kubernetes','sql'}<=owned and 'go' not in owned


def test_explicit_approval_or_skill_list_can_establish_ownership_despite_negative_other_prose(tmp_path):
    s,g=setup(tmp_path,tex=r'\resumeItem{Never used Kubernetes at that previous employer.}',
        profile={'skills':{'tools':['Kubernetes']}})
    assert 'kubernetes' in sg.owned_with_evidence(g,[],s)
    assert 'go' in sg.owned_with_evidence(g,['Go'],s)


def test_repo_summary_is_not_blindly_treated_as_candidate_work(tmp_path):
    s,g=setup(tmp_path,card={'title':'Service','owned':True,'summary':'Our competitors use Kubernetes. Built Docker images.',
                           'tech_stack':['Terraform']})
    owned=sg.owned_with_evidence(g,[],s)
    assert {'docker','terraform'}<=owned and 'kubernetes' not in owned


def test_contributed_repo_description_is_not_owner_prose_but_existing_stack_policy_remains(tmp_path):
    s,g=setup(tmp_path,card={'owned':False,'summary':'Uses Kubernetes.','tech_stack':['Docker']})
    owned=sg.owned_with_evidence(g,[],s)
    assert 'kubernetes' not in owned and 'docker' in owned


def test_employer_heading_does_not_create_a_skill_claim(tmp_path):
    s,g=setup(tmp_path,tex=r'\resumeSubheading{Engineer}{2026}{Docker}{Kubernetes}')
    assert not {'docker','kubernetes'}&sg.owned_with_evidence(g,[],s)


def test_short_alias_and_ordinary_words_are_not_skill_evidence(tmp_path):
    s,g=setup(tmp_path,tex=r'\resumeItem{Go beyond the brief; express ideas and spring planning.}')
    for name in ('Express','Spring','Golang'):g.add('skill',name)
    g.nodes[g.find('skill','Golang')]['aliases']=['Go']
    assert not {'express','spring','go'}&sg.owned_with_evidence(g,[],s)
