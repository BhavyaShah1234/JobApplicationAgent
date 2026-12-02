"""Human handoff instructions must identify the active browser display."""
from types import SimpleNamespace

import pytest

from jobagent.tools import challenge


@pytest.mark.parametrize('port', ['6080', '6086', '12345'])
def test_docker_handoff_uses_the_configured_display(monkeypatch, port):
    monkeypatch.setenv('NOVNC_PORT', port)
    page = SimpleNamespace(context=SimpleNamespace())
    assert challenge.verification_location(page) == f'http://127.0.0.1:{port}/vnc.html'


@pytest.mark.parametrize('port', ['', 'bad', '0', '-1', '65536', '999999999999', '6086/evil', '６０８６'])
def test_invalid_display_port_falls_back_to_the_default(monkeypatch, port):
    monkeypatch.setenv('NOVNC_PORT', port)
    assert challenge.verification_location(SimpleNamespace()) == 'http://127.0.0.1:6080/vnc.html'


def test_desktop_handoff_keeps_the_same_session_view(monkeypatch):
    monkeypatch.setenv('NOVNC_PORT', '6086')
    page = SimpleNamespace(context=SimpleNamespace(jobagent_policy=object(),
        jobagent_desktop_view_url='http://127.0.0.1:6083/vnc.html'))
    assert challenge.verification_location(page) == 'http://127.0.0.1:6083/vnc.html'
    page.context.jobagent_desktop_view_url = ''
    assert challenge.verification_location(page) == 'the dedicated desktop Chrome window'


def test_controller_can_explicitly_identify_a_desktop_session():
    assert challenge.verification_location(SimpleNamespace(), desktop=True) == 'the dedicated desktop Chrome window'


def test_controller_prompt_uses_the_current_display(monkeypatch, tmp_path):
    from jobagent.tools.hitl import HitlTimeout

    monkeypatch.setenv('NOVNC_PORT', '6086')
    page = SimpleNamespace(url='https://careers.example.com/jobs/123/login',
                           context=SimpleNamespace(), bring_to_front=lambda: None)
    monkeypatch.setattr(challenge, 'screenshot', lambda *args: None)
    prompts = []

    def ask(prompt, **kwargs):
        prompts.append(prompt)
        raise HitlTimeout('human unavailable')

    controller = challenge.Controller(SimpleNamespace(ask=ask), lambda _: False, tmp_path, lambda _: None)
    with pytest.raises(challenge.Blocked):
        controller.wait(page, challenge.Challenge('hcaptcha', page.url, ''))
    assert len(prompts) == 1
    assert 'http://127.0.0.1:6086/vnc.html' in prompts[0]
    assert ':6080' not in prompts[0]
