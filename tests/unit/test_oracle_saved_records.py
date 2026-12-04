"""Unverified saved histories on an Oracle application block Next, review and approval; nothing on the page is pressed."""
import pytest

from jobagent.filling import oracle_records
from jobagent.steps import apply as A
from jobagent.steps import submit as S
from jobagent.tools import forms
from test_filling_strategy import SourceModel, world  # noqa: F401  (fixture)

ORIGIN = "https://careers.vendor.com"
ROUTE = ORIGIN + "/en/sites/jobsearch/job/346620/apply/section/2"
COMPONENT = ('<div style="display:none"><resume-upload-button params="model: resumeUploadButtonViewModel"></resume-upload-button></div>')
EMAIL = "<label>Email<input type=email></label>"


def card(title):
    return f'<div class=card><b>{title}</b><button type=button class=edit>Edit</button><button type=button class=delete>Delete</button></div>'


def section(name, add, cards=(), hidden=False):
    style = ' style="display:none"' if hidden else ""
    return (f'<div class=block{style}><h2>{name}</h2><div class=list>{"".join(card(c) for c in cards)}</div>'
            f'<button type=button>{add}</button></div>')


HISTORY = (section("Education", "Add Education", ["Robotics and Autonomous"]) + section("Experience", "ADD EXPERIENCE", ["Engineer 05/2025"]) +
           section("Licenses and Certificates", "Add License") + section("Skills", "Add Skill", ["Python"]))


def page_html(body=HISTORY, component=COMPONENT, buttons="<button type=button>Next</button>"):
    return (f'<h1>Application</h1><form onsubmit="window.sent=true;return false">{EMAIL}{body}{component}{buttons}'
            '<input type=hidden name=token value=SECRET-HIDDEN><a href="/help?session=SECRET-QUERY#SECRET-PART">help</a></form>'
            "<script>window.clicks=[];document.addEventListener('click',e=>window.clicks.push(e.target.textContent),true)</script>")


def show(world, monkeypatch, html, url=ROUTE):
    world.setup(html)

    def start(page, _url, *a, **k):
        page.goto(url)
        return forms.read_page(page)
    monkeypatch.setattr(A, "_start", start)
    world.page.goto(url)
    return forms.read_page(world.page)


def test_every_record_section_with_an_unowned_add_control_is_named(world, monkeypatch):  # noqa: F811
    view = show(world, monkeypatch, page_html())
    found = oracle_records.unverified_sections(view)
    assert [s["entity"] for s in found] == ["Education", "Experience", "Skills"], found            # the empty optional Licenses is not
    assert all(s["entries"] >= 2 and s["ancestors"] for s in found)
    text = str(found)
    assert "Robotics and Autonomous" in text and not any(secret in text for secret in ("SECRET-HIDDEN", "SECRET-QUERY", "SECRET-PART"))
    assert world.page.evaluate("window.clicks.length === 0 && !window.sent")


@pytest.mark.parametrize("body,expected", [
    (section("Licenses and Certificates", "Add License"), []),
    (section("Licenses and Certificates", "Add License", ["Some certificate"]), ["Licenses"]),
    (section("Education", "Add Education"), ["Education"]),                                         # empty, still unverifiable
    (section("Education", "Add Education", ["x"], hidden=True), []),                                # another step's section
    (section("Supporting Documents", "Add Another Link"), []),
])
def test_which_sections_count(world, monkeypatch, body, expected):  # noqa: F811
    view = show(world, monkeypatch, page_html(body))
    assert [s["entity"] for s in oracle_records.unverified_sections(view)] == expected


@pytest.mark.parametrize("component,url", [
    ("", ROUTE),                                                                                    # Workday / Workable / SAP shapes
    ('<resume-upload-button params="model: other"></resume-upload-button>', ROUTE),
    ('<resume-upload-button params="model: coverLetterUploadButtonViewModel"></resume-upload-button>', ROUTE),
    ('<cover-letter-upload-button params="model: resumeUploadButtonViewModel"></cover-letter-upload-button>', ROUTE),
    (COMPONENT, ORIGIN + "/en/sites/jobsearch/job/346620"),
    (COMPONENT, ORIGIN + "/careers/apply"),
    (COMPONENT, ROUTE.replace("https:", "http:")),
])
def test_other_engines_and_other_pages_are_unchanged(world, monkeypatch, component, url):  # noqa: F811
    view = show(world, monkeypatch, page_html(component=component), url)
    assert oracle_records.blockers(view) == []


@pytest.mark.parametrize('attributes', ['aria-hidden=true', 'style="height:0;overflow:hidden"'])
def test_concealed_future_sections_do_not_block_the_current_page(world, monkeypatch, attributes):
    inner = '<section '+attributes+'>'+HISTORY+'</section>'
    view = show(world, monkeypatch, page_html(inner))
    assert oracle_records.blockers(view) == []
    assert world.page.evaluate('window.clicks.length===0 && !window.sent')


def test_a_section_below_the_viewport_is_still_a_current_unverified_section(world, monkeypatch):
    view = show(world, monkeypatch, page_html('<section style="margin-top:3000px">'+HISTORY+'</section>'))
    assert len(oracle_records.blockers(view)) == 3


def engine(monkeypatch, strategy):
    if strategy == "original":      # a filler that reports completion without looking: the shared gate must still hold
        monkeypatch.setattr(A, "fill_page", lambda page, *a, **k: (forms.read_page(page), {}))


@pytest.mark.parametrize("strategy", ["original", "experimental"])
@pytest.mark.parametrize("buttons", ["<button type=button>Next</button>", "<button>Submit Application</button>"])
def test_neither_engine_advances_or_offers_review(world, monkeypatch, strategy, buttons):  # noqa: F811
    show(world, monkeypatch, page_html(buttons=buttons))
    engine(monkeypatch, strategy)
    result = A.run(world.page, world.job, "fixture", model=SourceModel(), filling_strategy=strategy, log=lambda _: None,
                   at_review=lambda *a: pytest.fail("no review may be offered"))
    assert result["state"] == "blocked" and result["blocked_by"] == "page" and not result["ready_to_submit"], result
    assert any("saved Education entries" in b for b in result["blockers"]), result["blockers"]
    assert [s["entity"] for s in result["saved_record_sections"]] == ["Education", "Experience", "Skills"]
    assert world.page.evaluate("!window.sent && !window.clicks.some(t=>/next|submit|add|edit|delete|save/i.test(t))")


@pytest.mark.parametrize("strategy", ["original", "experimental"])
def test_without_the_records_the_same_page_is_still_offered(world, monkeypatch, strategy):  # noqa: F811
    show(world, monkeypatch, page_html(section("Licenses and Certificates", "Add License"), buttons="<button>Submit Application</button>"))
    engine(monkeypatch, strategy)
    offered = []
    result = A.run(world.page, world.job, "fixture", model=SourceModel(), filling_strategy=strategy, log=lambda _: None,
                   at_review=lambda *a: offered.append(1) or {"state": "test_review_only"})
    assert result["state"] == "review" and offered == [1], result.get("blockers")


def test_approval_checks_the_live_page_again(world, monkeypatch):  # noqa: F811
    view = show(world, monkeypatch, page_html())
    assert sum("cannot be verified" in b for b in S.live_blockers(world.page, view)) == 3
    view = show(world, monkeypatch, page_html(component=""))
    assert not any("cannot be verified" in b for b in S.live_blockers(world.page, view))


@pytest.mark.parametrize('strategy',['original','experimental'])
def test_unsupported_cards_stop_before_either_filler_can_open_an_unbound_add(world,monkeypatch,strategy):
    """The pre-Next gate is too late: the filler can open Add Education first."""
    from jobagent.filling import adapter
    show(world,monkeypatch,page_html())
    def must_not_fill(*a,**k):
        pytest.fail('saved histories must block before any filler, field planning or Add')
    monkeypatch.setattr(A,'fill_page',must_not_fill)
    monkeypatch.setattr(adapter,'fill_page',must_not_fill)
    result=A.run(world.page,world.job,'fixture',model=SourceModel(),filling_strategy=strategy,log=lambda _:None)
    assert result['state']=='blocked' and result['blocked_by']=='page'
    assert not result['ready_to_submit'] and result['saved_record_sections']
    assert world.page.evaluate('window.clicks.length===0 && !window.sent')


def test_planned_round_rechecks_saved_cards_before_generic_add_or_any_answer(world,monkeypatch):
    """Records may appear during a fill after an import; guard each fresh round."""
    from jobagent.filling.planned import PlannedFiller
    from jobagent.filling.facts import Fact
    html=page_html().replace('type=button>Add Education</button>',
        'type=button onclick="this.insertAdjacentHTML(\'beforebegin\',\'<fieldset id=unbound><legend>Education 3</legend><label>School<input required></label></fieldset>\')">Add Education</button>')
    show(world,monkeypatch,html)
    facts=[Fact('owner.school',['School'],'Fixture University','profile',section='Education 1',authority='owner')]
    filler=PlannedFiller(facts,ask=lambda *a:pytest.fail('unsupported histories must not request field answers'),model=SourceModel())
    filler.ROW_ADD_TIMEOUT_S=0.05
    result=filler.fill(world.page,advance_pages=False)
    assert result['state']=='blocked' and any('cannot be verified' in b for b in result['blockers'])
    assert world.page.evaluate('window.clicks.length===0 && !window.sent && !document.querySelector(\"#unbound\")')


def test_original_round_rechecks_saved_cards_before_planning_or_generic_add(world,monkeypatch):
    view=show(world,monkeypatch,page_html())
    monkeypatch.setattr(A,'plan',lambda *a,**k:pytest.fail('unsupported histories must stop before planning'))
    with pytest.raises(A.PlannerFailed,match='saved Education entries'):
        A.fill_page(world.page,{'_applicant':{}},{},SourceModel(),lambda _:None,[],1)
    assert world.page.evaluate('window.clicks.length===0 && !window.sent')
