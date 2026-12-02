"""Uncertain intermediate clicks block without another dispatch or a planner crash."""
import pytest
from playwright.sync_api import ElementHandle, Frame, Locator, TimeoutError

from jobagent.filling import inline_collections as inline
from jobagent.filling.facts import compile_facts
from jobagent.filling.planned import PlannedFiller, read_view
from test_inline_education_collection_browser import applicant, open_page, untouched, world

pytestmark = pytest.mark.browser


def action(world):
    """Read an actual owned Add; never bypass the dispatch's target checks."""
    open_page(world)
    filler = PlannedFiller(compile_facts(applicant(), '', '2026-11-29'), lambda _: {})
    view = read_view(world.page)
    collection = view.collections[0]
    return filler, filler.inline_collections(), view, collection, (filler.step, collection['key'])


@pytest.mark.parametrize('after_dispatch', [False, True])
def test_a_click_timeout_blocks_whether_or_not_the_click_already_fired(world, monkeypatch, after_dispatch):
    filler, controller, view, collection, ident = action(world)
    original = ElementHandle.click
    clicks = []

    def timeout(handle, **kwargs):
        clicks.append(1)
        if after_dispatch:
            original(handle, **kwargs)
        raise TimeoutError('fixture timeout; effect may already have occurred')

    monkeypatch.setattr(ElementHandle, 'click', timeout)
    assert controller._dispatch(filler, ident, world.page, view, collection, 'add') is False
    assert clicks == [1] and controller.actions == 1
    assert 'effect is unknown' in controller.failed[ident] and 'not retried' in controller.failed[ident]
    assert world.page.evaluate('window.adds') == int(after_dispatch)
    assert world.page.evaluate('window.__jobagentInlineGuardFn === null')
    untouched(world)


def test_a_disappearing_handle_blocks_before_any_click(world, monkeypatch):
    filler, controller, view, collection, ident = action(world)

    def gone(*args, **kwargs):
        raise TimeoutError('fixture detached before click')

    monkeypatch.setattr(Locator, 'element_handle', gone)
    assert controller._dispatch(filler, ident, world.page, view, collection, 'add') is False
    assert controller.actions == 0 and 'not clicked' in controller.failed[ident]
    assert world.page.evaluate('window.adds') == 0
    untouched(world)


def test_an_unconfirmed_submit_guard_prevents_the_click(world, monkeypatch):
    filler, controller, view, collection, ident = action(world)
    original = Frame.evaluate

    def unconfirmed(frame, expression, arg=None):
        if expression == inline.GUARD_ON_JS:
            original(frame, expression)
            raise TimeoutError('fixture lost acknowledgement after guard installation')
        return original(frame, expression, arg=arg)

    monkeypatch.setattr(Frame, 'evaluate', unconfirmed)
    assert controller._dispatch(filler, ident, world.page, view, collection, 'add') is False
    assert controller.actions == 0 and 'not clicked' in controller.failed[ident]
    assert world.page.evaluate('[window.adds,window.__jobagentInlineGuardFn]') == [0, None]
    untouched(world)


def test_losing_the_guard_result_after_a_click_is_uncertain(world, monkeypatch):
    filler, controller, view, collection, ident = action(world)
    original = Frame.evaluate

    def lost(frame, expression, arg=None):
        if expression == inline.GUARD_OFF_JS:
            raise TimeoutError('fixture frame lost after click')
        return original(frame, expression, arg=arg)

    monkeypatch.setattr(Frame, 'evaluate', lost)
    assert controller._dispatch(filler, ident, world.page, view, collection, 'add') is False
    assert controller.actions == 1 and world.page.evaluate('window.adds') == 1
    assert 'effect is unknown' in controller.failed[ident] and 'not retried' in controller.failed[ident]
    untouched(world)
