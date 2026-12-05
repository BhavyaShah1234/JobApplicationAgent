"""Independent zero-outcome scope and nonzero boundary counterexamples."""

import pytest

from jobagent.state import JobDescription
from jobagent.tools import number_claims as NC, tailor as T, cover_letter as CL
from jobagent.tools import letter_attribution
from test_figure_provenance import TEX2


def tags(source, generated):
    """Run actual per-employer figure reconciliation against a frozen source."""
    template=TEX2.replace('Built a PyTorch pipeline cutting latency 30\\%.', source)
    bullet=T.FillBullet.model_construct(text=generated,duties=[],original=None,estimated=[])
    filled=T.Filled.model_construct(summary='Engineer',roles=[T.FillRole.model_construct(role=0,bullets=[bullet])],skills=[],notes='')
    T.fill_checks(T.parse(template),JobDescription(title='Engineer',company='Example'),filled)
    return bullet.estimated


@pytest.mark.parametrize('source,broader',[
    ('zero critical errors','zero errors'),
    ('no reported incidents','zero incidents'),
    ('zero production defects','zero defects'),
    ('zero minor bugs','zero major bugs'),
    ('0 critical failures','0 failures'),
    ('no known outages','zero outages'),
])
def test_scope_qualifiers_cannot_vouch_for_stronger_zero_outcomes(source,broader):
    """Removing a severity/reporting/production qualifier strengthens the claim."""
    assert NC.metric_tokens(source)
    assert NC.metric_tokens(broader)
    assert NC.metric_tokens(source).isdisjoint(NC.metric_tokens(broader))
    assert tags('Shipped with '+source+'.','Delivered with '+broader+'.')


@pytest.mark.parametrize('scope', ['critical errors','reported incidents','production defects'])
def test_zero_no_and_digit_spellings_match_only_with_the_same_scope(scope):
    """Spelling normalization must retain the original noun and qualifier."""
    expected=NC.metric_tokens('zero '+scope)
    assert expected
    assert NC.metric_tokens('no '+scope)==expected==NC.metric_tokens('0 '+scope)
    assert tags('Shipped with zero '+scope+'.','Delivered with 0 '+scope+'.')==[]


@pytest.mark.parametrize('source,broader',[
    ('zero incidents per day','zero incidents'),
    ('0 incidents per day','0 incidents per week'),
    ('no defects per release','zero defects'),
    ('zero reported outages per week','zero reported outages per day'),
])
def test_zero_frequency_is_not_erased_or_shared_with_another_basis(source,broader):
    """A bounded observation interval does not establish an all-time result."""
    assert NC.metric_tokens(source).isdisjoint(NC.metric_tokens(broader))
    assert tags('Recorded '+source+'.','Delivered with '+broader+'.')


def test_digit_zero_rate_has_one_scoped_quantity_not_an_extra_unqualified_token():
    """An overlapping zero recognizer cannot launder the unqualified quantity."""
    scoped=NC.metric_tokens('0 production incidents per day')
    assert len(scoped)==1
    assert scoped==NC.metric_tokens('zero production incidents per day')
    assert scoped.isdisjoint(NC.metric_tokens('zero incidents'))


@pytest.mark.parametrize('hyphen',['-','\u2010','\u2011','\u2013','\u2014','\u2212'])
def test_unicode_nonzero_never_establishes_zero_outcome(hyphen):
    """Pasted Unicode hyphens retain nonzero semantics just like ASCII."""
    statement='Observed non'+hyphen+'zero errors during integration.'
    assert not NC.metric_tokens(statement)
    assert tags(statement,'Delivered with zero errors.')==['zero errors']


@pytest.mark.parametrize('written',['zero defects','no defects','zero percent'])
def test_unnamed_first_person_letter_cannot_hide_a_written_zero_without_source(written):
    """A missing raw digit must not bypass both generic and employer checks."""
    sentence=('I reduced failures by '+written+'.' if written.endswith('percent')
              else 'I delivered releases with '+written+'.')
    letter=CL.Letter(salutation='Dear Team,',closing='Sincerely',paragraphs=[
        CL.Paragraph(text=sentence,evidence=['Source does not establish this zero outcome.']),
        CL.Paragraph(text='I look forward to discussing the role.',evidence=['Interest.']),
        CL.Paragraph(text='Thank you for your time.',evidence=['Closing.'])])
    issues=CL.consistency(letter,'Engineer. Built Python tools, reducing latency 30%.',
        JobDescription(title='Engineer',company='Target'),'',source_bank=letter_attribution.employment_sources(TEX2))
    assert any(written in issue for issue in issues),issues


def test_named_letter_cannot_drop_source_critical_qualifier():
    """The normal employer-attributed letter path keeps the same scope guard."""
    source=TEX2.replace('Built a PyTorch pipeline cutting latency 30\\%.','Delivered with zero critical errors.')
    letter=CL.Letter(salutation='Dear Team,',closing='Sincerely',paragraphs=[
        CL.Paragraph(text='At Acme, I delivered with zero errors.',evidence=['At Acme, zero critical errors.']),
        CL.Paragraph(text='I am interested in the role.',evidence=['Interest.']),
        CL.Paragraph(text='Thank you.',evidence=['Closing.'])])
    issues=CL.consistency(letter,'At Acme, delivered with zero critical errors.',
        JobDescription(title='Engineer',company='Target'),'',source_bank=letter_attribution.employment_sources(source))
    assert any('zero errors' in issue for issue in issues),issues


@pytest.mark.parametrize('scope', ['unplanned downtime', 'security incidents', 'customer-reported defects', 'post-release bugs'])
def test_unlisted_quality_modifiers_are_still_tracked_without_dropping_scope(scope):
    """Normal adjectives do not make a zero result disappear from review."""
    written = 'zero ' + scope
    assert NC.metric_tokens(written)
    assert NC.metric_tokens(written) == NC.metric_tokens('no ' + scope) == NC.metric_tokens('0 ' + scope)
    assert tags('Built Python tools.', 'Delivered with ' + written + '.') == [written]
    noun = scope.rsplit(' ', 1)[-1]
    assert NC.metric_tokens(written).isdisjoint(NC.metric_tokens('zero ' + noun))


@pytest.mark.parametrize('text', [
    'Diagnosed zero-trust errors.', 'Investigated zero-day incidents.', 'Investigated zero-shot failures.',
    'Diagnosed zero trust errors.', 'Investigated zero day incidents.', 'Investigated zero shot failures.',
])
def test_zero_technical_names_do_not_become_quality_claims_with_error_nouns(text):
    """Even a following quality noun must not turn a technical name into a count."""
    assert not NC.metric_tokens(text)


@pytest.mark.parametrize('hyphen', ['-', '\u2010', '\u2011'])
def test_counted_noun_prefix_in_modifier_does_not_add_a_different_quantity(hyphen):
    """Customer-reported defects are defects, not an additional customer count."""
    scoped = 'customer' + hyphen + 'reported defects'
    assert NC.metric_tokens('0 ' + scoped) == NC.metric_tokens('zero ' + scoped)
    assert len(NC.metric_tokens('0 ' + scoped)) == 1
    assert NC.metric_tokens('0 ' + scoped).isdisjoint(NC.metric_tokens('0 customers'))
    assert NC.quantity_spans('Built 12 user' + hyphen + 'facing endpoints.') == {
        '12endpoint': '12 user' + hyphen + 'facing endpoints'}
