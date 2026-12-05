"""The accepted Zoox packet's target-team claim, and the statements that must stay allowed.

Deterministic checks only: nothing here shows what a model reviewer would conclude.
"""
import pytest

from jobagent.state import JobDescription
from jobagent.tools import cover_letter as CL, tailor as T, target_claims as TC

ZOOX = JobDescription(
    company='Zoox', title='Software Engineer - Pipeline Infrastructure & Integration', source_url='https://jobs.lever.co/zoox/1',
    role_summary='The Software Systems Engineering team is responsible for defining SW development processes.',
    responsibilities=['Be the go-to owner for the entire SSE pipeline ecosystem from ClangTidy, ASAN/TSAN and FBInfer.',
                      'Help shape what is next, and define how SSE scales its infrastructure.'],
    basic_qualifications=['Experienced in drafting system design diagrams and documentation.'],
    preferred_qualifications=['Proficiency in ReactJS, TypeScript and C++.'],
    technical_skills=['Bazel', 'Python', 'ClangTidy', 'ASAN', 'TSAN', 'FBInfer', 'ReactJS', 'TypeScript'])

Z1 = 'Owned SSE pipelines using ClangTidy, ASAN/TSAN, FBInfer, and PipeDream, cutting CI build failures by 40%.'
Z2 = ('Designed system architecture diagrams for pipeline infrastructure using ReactJS and TypeScript, improving '
      'maintainability.')
OWN_SSE = 'Streamed progress to browsers over SSE with FastAPI, cutting polling traffic.'


def test_the_posting_itself_names_the_internal_team_and_its_initials():
    assert TC.identities(ZOOX) == {'Software Systems Engineering team', 'SSE'}


@pytest.mark.parametrize('text,source,names', [
    (Z1, 'Built CI pipelines for robotics code with Bazel.', ['SSE']),
    ('Joined the Software Systems Engineering team and automated checks with Python.', '', ['Software Systems Engineering team']),
    (OWN_SSE, 'Implemented SSE streaming in a FastAPI service.', []),               # the owner's own server-sent events
    (OWN_SSE, 'Implemented Server-Sent Events streaming in FastAPI.', []),
    (Z1, 'Implemented Server-Sent Events (SSE) streaming across a FastAPI full pipeline.', ['SSE']),   # same letters, other thing
    ('Maintained the SSE pipeline ecosystem for nightly checks.', 'Implemented SSE streaming.', ['SSE']),
    ('Maintained SSE pipelines for browser updates.', 'Maintained SSE pipelines that push browser updates.', []),
    ('Automated checks with a software engineering team using vendor analysers.', '', []),
    ('Owned static analysis pipelines using ClangTidy, ASAN/TSAN and FBInfer, cutting CI build failures by 40%.', '', []),
    ('Practised software systems engineering on avionics tools in Python.', '', []),
    ('Integrated Zoox vehicle logs with Python tooling.', '', []),                  # naming a product or vendor is not a claim
])
def test_internal_names_need_the_candidates_own_source(text, source, names):
    assert TC.unsupported(text, ZOOX, source) == names


@pytest.mark.parametrize('summary,skills,expected', [
    ('The Site Reliability Engineering team keeps SRE practice healthy.', [], {'Site Reliability Engineering team'}),
    ('The Atlas Clusters Platform team builds orchestration.', [], {'Atlas Clusters Platform team'}),
    ('Part of Data Center Group (DCG), the role delivers solutions.', [], {'Data Center Group', 'DCG'}),
    ('The Core Data Services team owns CDS.', ['CDS'], {'Core Data Services team', 'CDS'}),   # a listed skill excuses nothing
    ('We use Amazon Web Services (AWS) daily.', [], set()),
    ('Join our team and build tools.', [], set()),
])
def test_disciplines_skills_and_ordinary_teams_are_not_internal_initials(summary, skills, expected):
    jd = JobDescription(company='Acme', title='Engineer', source_url='https://acme.test/1', role_summary=summary,
                        technical_skills=skills)
    assert TC.identities(jd) == expected


def resume(original, title='Researcher'):
    tex = ('\\section{Experience}\n\\resumeSubheading{Researcher}{2026}{Logos Lab}{Tempe}\n\\resumeItemListStart\n'
           '\\resumeItem{' + original + '}\n\\resumeItemListEnd\n')
    role = T.Role(header='', title=title, company='Logos Lab', bullets=[original], span=(0, 0))
    return T.Resume(tex=tex, summary_span=(0, 0), summary='', roles=[role], skills_span=(0, 0), skills=[])


def filled(text):
    return T.Filled.model_construct(summary='Software Engineer with experience in Python tooling.',
                                    roles=[T.FillRole.model_construct(role=0, bullets=[T.FillBullet(text=text)])], skills=[], notes='')


def findings(original, text, title='Researcher'):
    return [issue for issue in T.quality(resume(original, title), ZOOX, filled(text)) if "employer's own" in issue]


def test_the_accepted_team_claim_is_now_a_blocking_finding_of_the_ordinary_quality_check():
    original = 'Built robot software tooling in Python.'
    assert any('"SSE"' in issue for issue in findings(original, Z1))
    assert findings(original, 'Owned static analysis pipelines using ClangTidy and FBInfer, cutting CI failures by 40%.') == []
    assert findings('Streamed robot telemetry over SSE with FastAPI.', OWN_SSE) == []
    # the role's own protected heading is its evidence too
    assert findings(original, Z1, title='Engineer, Software Systems Engineering team') == []
    assert findings(original, Z1, title='Engineer, SSE team') == []


@pytest.mark.parametrize('text', [
    Z2,                                                                                  # weak wording, not a factual conflict
    'Designed architecture diagrams using TypeScript with generated SVG, improving reviews.',
    'Created dependency diagrams on a custom canvas using React, cutting onboarding by 2 days.',
    'Wrote operator documentation using a C++17 generator, keeping 40 pages current.',
])
def test_languages_making_diagrams_or_documentation_are_not_blocked(text):
    issues = T.quality(resume('Built robot software tooling in Python.'), ZOOX, filled(text))
    assert not [i for i in issues if "employer's own" in i or 'diagram' in i and 'ReactJS' in i and 'result' not in i]
    assert not hasattr(TC, 'splice')


def letter(text):
    return CL.Letter.model_construct(salutation='Dear Zoox Hiring Team,', closing='Sincerely,',
                                     paragraphs=[CL.Paragraph.model_construct(text=text)])


@pytest.mark.parametrize('text,flagged', [
    ('In my current role as a Researcher at Logos Lab, I own SSE pipelines using ClangTidy.', True),
    ('I own static analysis pipelines using ClangTidy.', False),
    ('I am excited to join the SSE team and its pipelines.', False),
    ('I have built tools that your SSE team could use.', False),
    ('I built tools that your SSE team could use.', False),
    ('I own SSE pipelines at Logos Lab and would bring that experience to your SSE team.', True),
    ('I built checkers that Zoox\'s SSE pipelines could adopt.', False),
    ('The SSE team keeps pipelines healthy.', False),
])
def test_a_letter_may_speak_of_the_team_but_not_claim_its_work(text, flagged):
    found = [issue for issue in CL.consistency(letter(text), 'ClangTidy SSE', ZOOX, 'Zoox', owner_source='Logos Lab ClangTidy')
             if "employer's own" in issue]
    assert bool(found) is flagged


def test_a_posting_skill_list_cannot_authorise_the_team_initials():
    jd = ZOOX.model_copy(update={'technical_skills': [*ZOOX.technical_skills, 'SSE']})
    assert TC.unsupported(Z1, jd, 'Built CI pipelines with Bazel.') == ['SSE']


def test_the_owner_source_not_the_generated_resume_supports_a_letter():
    text = 'I built SSE streaming for a FastAPI service.'
    flagged = lambda source: any("employer's own" in issue for issue in
                                 CL.consistency(letter(text), text, ZOOX, 'Zoox', owner_source=source))
    assert flagged('Built a FastAPI service.') and not flagged('Implemented SSE streaming in FastAPI.')


def test_the_shared_drafting_and_review_policy_states_the_rule_and_the_coherence_advice():
    assert "names as the employer's own" in T.PRODUCT_ATTRIBUTION_POLICY
    assert 'do not splice unrelated posting requirements' in T.PRODUCT_ATTRIBUTION_POLICY


def test_original_latex_team_evidence_is_read_as_visible_text_in_summary_and_letter():
    jd = ZOOX.model_copy(update={
        'role_summary': 'The Cloud & Data Platform team operates the CDP pipeline ecosystem.',
        'responsibilities': ['Maintain CDP pipelines.'],
    })
    original = r'Engineer, Cloud \& Data Platform team'
    owner = resume('Built Python infrastructure.')
    owner.tex += original
    f = filled('Built Python infrastructure, improving reliability.')
    f.summary = 'Software Engineer who maintained CDP pipelines.'
    assert not [i for i in T.quality(owner, jd, f) if "employer's own" in i]
    issues = CL.consistency(letter('I maintained CDP pipelines using Python.'), 'Python CDP', jd,
                            'Example', owner_source=original)
    assert not [i for i in issues if "employer's own" in i]
