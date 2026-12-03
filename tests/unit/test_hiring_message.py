"""Hiring-team messages are job-specific narratives with correctly scoped letter sources."""
import json
from types import SimpleNamespace
import pytest
from jobagent.filling.facts import Fact
from jobagent.filling.planned import PlannedFiller, Mappings, Supported
from jobagent.filling.routing import field_family, field_packet, resolve_routed
from jobagent.tools import forms


@pytest.mark.parametrize('caption', ['Message to the Hiring Team', 'Your message for the recruiter',
    'Let the company know about your interest working there', 'Tell the hiring team about your interest in joining us'])
def test_hiring_message_uses_job_specific_narrative_policy(caption):
    field = forms.Field(1, 'textarea', caption)
    assert field_family(field) == 'why_company'
    assert 'current-job cover-letter' in field_packet(field)['writing_policy']
    old = Fact('old', [caption], 'I like this company.', 'learned:company:answer')
    assert resolve_routed(field, [old]).value is None


@pytest.mark.parametrize('caption', ['Do you know anyone on the hiring team?', 'Do you consent to messages from recruiters?',
    'Do you have a conflict of interest working for this company?'])
def test_other_declarations_do_not_become_hiring_messages(caption):
    assert 'writing_policy' not in field_packet(forms.Field(1, 'textarea', caption))


def test_writer_and_independent_verifier_receive_the_policy_and_matching_letter():
    letter = 'I built deployment pipelines and want to improve Acme developer tools.'
    field = forms.Field(1, 'textarea', 'Message to the Hiring Team', maxlength=400)
    calls = []
    class Model:
        model_name = 'fixture'; callbacks = []
        def with_structured_output(self, schema, **kwargs):
            def invoke(messages):
                payload = json.loads(messages[-1].content); calls.append(payload)
                if schema is Mappings:
                    assert payload['fields'][0]['writing_policy']
                    assert payload['sources']['cover_letter'] == letter
                    return Mappings(mappings=[{'field_id':1, 'value':letter, 'source':'cover_letter', 'quote':letter}])
                assert schema is Supported
                assert payload['proposals'][0]['field']['writing_policy']
                return Supported(supported_ids=[1])
            return SimpleNamespace(invoke=invoke)
    filler = PlannedFiller([], lambda _: pytest.fail('Supported narrative should not ask HITL'),
                           model=Model(), narrative_sources={'cover_letter':letter})
    assert filler.plan([field])[1].value == letter
    assert len(calls) == 2


@pytest.mark.parametrize('borrowed', [False, True])
def test_borrowed_cover_letters_are_not_narrative_evidence_for_this_job(tmp_path, monkeypatch, borrowed):
    from jobagent.steps import apply as A
    from jobagent.tools import applicant, places, referrals
    from jobagent.config import get_settings
    monkeypatch.setenv('STATE_DIR', str(tmp_path/'state')); get_settings.cache_clear()
    job=tmp_path/'target';job.mkdir();other=tmp_path/'other';other.mkdir()
    (job/'jd.json').write_text(json.dumps({'company':'Acme', 'locations_resolved':[],
                                        'locations_resolver_version':places.RESOLVER_VERSION}))
    (job/'jd.txt').write_text('Acme developer role')
    monkeypatch.setattr(applicant, 'load', lambda: {})
    monkeypatch.setattr(applicant, 'with_resume', lambda *a: {})
    monkeypatch.setattr(applicant, 'degrees', lambda: [])
    monkeypatch.setattr(forms, 'set_approved_aliases', lambda *a: None)
    monkeypatch.setattr(referrals, 'contact_for_company', lambda *a: {})
    read=[]
    monkeypatch.setattr(A, 'cover_letter_text', lambda p: read.append(p) or 'Current job cover letter')
    try:
        ctx=A.context(job, 'acme', other if borrowed else job)
        assert ctx['COVER_LETTER'] == ('' if borrowed else 'Current job cover letter')
        assert read == ([] if borrowed else [job])
    finally:
        get_settings.cache_clear()


def test_unverified_prefilled_prose_is_not_supplied_as_a_suggested_answer():
    field=forms.Field(1,'textarea','Message to the Hiring Team',value='Old unverified mission boilerplate')
    packet=field_packet(field)
    assert 'value' not in packet and packet['has_prefilled_message'] is True
    assert 'Old unverified' not in json.dumps(packet)
    assert field.value=='Old unverified mission boilerplate'  # actual readback is retained
