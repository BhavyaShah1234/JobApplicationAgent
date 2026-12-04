"""A concurrent intent change must survive refusal of the held-record question."""
import json

import pytest

from test_oracle_education_resume import intent_file, toy, world  # noqa: F401
from test_oracle_record_controller import browser  # noqa: F401


def test_changed_intent_is_never_replaced_with_the_original(world):  # noqa: F811
    open_, session, source, tmp = world
    page = open_(toy())
    path = intent_file(tmp, source)
    with session(path) as held:
        assert held.question
        changed = json.loads(path.read_text())
        changed['resume'] = {'state': 'saving', 'save_pressed': None}
        path.write_text(json.dumps(changed))
        held.resume(held.question['id'], 'Yes')
    assert held.result['state'] == 'refused', held.result
    assert held.result['presses']['save'] == 0
    assert page.evaluate('counts.save') == 0
    assert json.loads(path.read_text()) == changed


def test_a_second_recovery_cannot_share_the_open_question(world):  # noqa: F811
    open_, session, source, tmp = world
    page = open_(toy())
    path = intent_file(tmp, source)
    with session(path) as first:
        assert first.question
        edits = page.evaluate('counts.edit')
        with session(path) as second:
            assert second.question is None and second.result['state'] == 'refused'
            assert second.result['presses']['edit'] == 0
        assert page.evaluate('counts.edit') == edits
        first.resume(first.question['id'], 'No')
    assert not path.with_name(path.name + '.resume-lock').exists()


def test_an_abandoned_lock_is_not_stolen(world):  # noqa: F811
    open_, session, source, tmp = world
    page = open_(toy())
    path = intent_file(tmp, source)
    lock = path.with_name(path.name + '.resume-lock')
    lock.write_text('abandoned')
    with session(path) as held:
        assert held.question is None and held.result['state'] == 'refused'
    assert page.evaluate('counts.edit') == 0
    assert lock.read_text() == 'abandoned'


def test_interrupt_after_confirmation_never_reports_an_unanswered_question(world, monkeypatch):  # noqa: F811
    open_, session, source, tmp = world
    page = open_(toy())
    path = intent_file(tmp, source)

    def interrupt():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        with session(path) as held:
            monkeypatch.setattr(held, '_complete', interrupt)
            held.resume(held.question['id'], 'Yes')
    assert held.result['state'] == 'stopped'
    assert page.evaluate('counts.save') == 0
    assert json.loads(path.read_text())['resume']['save_pressed'] == 0
    assert not path.with_name(path.name + '.resume-lock').exists()
