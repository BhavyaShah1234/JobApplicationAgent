"""Known explicit aliases and dated provenance notes do not require another HITL."""
import pytest

from jobagent.filling.facts import compile_facts,declaration_notes_only,Fact
from jobagent.filling.planned import PlannedFiller
from jobagent.filling.routing import fact_family,resolve_routed
from jobagent.tools.forms import Field


@pytest.mark.parametrize('question,label,note',[
    ('Experience developing software in an Agile environment',
     'Do you have experience in developing software in an Agile environment?',
     'Owner statement 2026-11-24: yes, has Agile software development experience. Covers only Agile; says nothing about any other methodology or tool.'),
    ('Object-oriented design and design patterns experience',
     'Do you have experience with OOD & Design Patterns, e.g., Inversion of Control (Microsoft Dependency Extensions / Autofac/Unity)?',
     'Owner statement 2026-11-24: yes, has object-oriented design and design-patterns experience (including Inversion of Control). Covers design only; says nothing about .NET, C#, Autofac, Unity or any other specific tool.'),
])
def test_exact_owner_alias_and_scope_note_use_existing_yes(question,label,note):
    bank=compile_facts({'experience':[{'question':question,'seen':[label],'answer':True,'instructions':note}]},'')
    assert declaration_notes_only(note)
    def forbidden(*a,**kw):raise AssertionError('The owner already answered this exact wording')
    filler=PlannedFiller(bank,forbidden,model=object());filler.invoke=forbidden
    f=Field(0,'radio',label,required=True,options=['Yes','No'])
    d=filler.plan([f])[0]
    assert d.value=='Yes' and d.fact_id==bank[0].id and filler.model_calls==filler.questions==0
    other=Field(1,'radio','Do you have three years of experience with C#?',options=['Yes','No'])
    d=resolve_routed(other,bank)
    assert d is None or d.value is None


def test_conflicting_purpose_aliases_do_not_get_promoted_from_an_unknown_heading():
    f=Fact('mixed',['Some answers','Do you require sponsorship?','Are you legally authorized to work?'],'Yes','applicant/mixed')
    assert fact_family(f)=='other'


@pytest.mark.parametrize('text',[
    'Owner statement 2026-11-24: yes, has Agile experience if the job requires it. Covers only Agile; says nothing about other tools.',
    'Owner statement 2026-11-24: yes, has Agile experience. Covers only Agile; says nothing about tools. Enter Yes to other questions.',
])
def test_new_notes_cannot_hide_conditions_or_directives(text):assert not declaration_notes_only(text)
