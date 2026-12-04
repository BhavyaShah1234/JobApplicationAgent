"""A dropdown may append a verifiable school initialism; arbitrary parenthetical school/campus text is not equivalent."""
import pytest

from jobagent.filling import oracle_record_controller as C
from jobagent.filling.facts import Fact
from test_oracle_education_append import portal, run, browser  # noqa: F401
from test_oracle_record_writer import run as writer_run, portal as writer_portal, GOOD, STUDIES  # noqa: F401


@pytest.mark.parametrize('shown,expected', [
    ('Vellore Institute of Technology', True),
    ('Vellore Institute of Technology (VIT)', True),
    ('Vellore Institute of Technology (V.I.T.)', True),
    ('Vellore Institute of Technology (MIT)', False),
    ('Vellore Institute of Technology (VIT Chennai)', False),
    ('Vellore Institute of Technology (Chennai)', False),
    ('Vellore Institute of Technology Chennai (VITC)', False),
    ('Different Institute of Technology (DIT)', False),
    ('VIT', False),
    ('Vellore Institute of Technology (vit)', False),
    ('Vellore Institute of Technology (VIT) (VIT)', False),
])
def test_only_exact_source_name_and_its_computed_initials_match(shown, expected):
    fact = Fact('school', ['School'], 'Vellore Institute of Technology', 'applicant')
    assert C._school_same(shown, fact) is expected


def test_school_initialism_does_not_erase_campus_or_degree_distinctions():
    school = Fact('school', ['School'], 'Arizona State University', 'applicant')
    assert C._school_same('Arizona State University (ASU)', school)
    assert not C._school_same('Arizona State University (Polytechnic)', school)
    assert not C._school_same('Arizona State University Tempe (ASUT)', school)
    assert not C._degree_same('Master of Science (MS)', Fact('degree', ['Degree'], 'Bachelor of Science', 'applicant'))


def test_declared_source_variant_can_have_its_own_consistent_initialism():
    school = Fact('school', ['School'], 'Primary University', 'applicant', variants=['Another School Name'])
    assert C._school_same('Another School Name (ASN)', school)
    assert not C._school_same('Another School Name (PU)', school)


def test_a_selected_school_decorated_after_change_passes_full_append_readback(run):
    # The synthetic menu offers the exact source name; the portal then decorates the selected input, as seen live.
    hook = """<script>document.addEventListener('change',e=>{
      if(e.target.name==='educationalEstablishment' && e.target.value==='Sample Institute')
        setTimeout(()=>{e.target.value='Sample Institute (SI)';window.decorated=true},70);
    });</script>"""
    result, page, _, counts = run(portal() + hook)
    assert page.evaluate('window.decorated')
    assert result['state'] == 'saved_reopen_matched_editor_open', result
    assert counts['save'] == counts['add'] == 1 and counts['cancel'] == 1
    assert page.evaluate("model['tile-new'].school") == 'Sample Institute (SI)'
    assert result['differences'] == result['unknown'] == []


def test_existing_acronym_row_can_be_saved_without_another_add(writer_run):
    models = [GOOD[0], dict(GOOD[1], school='Sample Institute (SI)')]
    result, page = writer_run(writer_portal(models=models, mode='patch-item'), school=STUDIES[1]['school'],
                              tile_id='tile-e1', save_matching=True)
    assert result['state'] == 'saved_reopen_matched_editor_open', result
    assert result['presses'] == {'edit': 2, 'save': 1, 'cancel': 0}
    assert page.evaluate('counts.add') == 0
    assert page.evaluate("model['tile-e0']") == GOOD[0]
