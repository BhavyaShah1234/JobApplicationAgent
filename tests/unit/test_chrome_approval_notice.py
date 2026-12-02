"""A Chrome approval is an external action, never a textual HITL answer."""
import json
import pytest
from jobagent.tools.hitl import Hitl, CandidateAway
from jobagent.tools import presence
from jobagent.dashboard.data import hitl_pending
from jobagent.config import Settings


def test_notice_is_live_in_dashboard_and_cannot_be_answered_as_text(tmp_path):
    s=Settings(state_dir=tmp_path);h=Hitl(tmp_path/'hitl')
    with h.chrome_approval('http://127.0.0.1:6083/vnc.html') as req:
        rows=hitl_pending(s)
        assert len(rows)==1 and rows[0]['action_only'] is True
        assert rows[0]['browser_url']=='http://127.0.0.1:6083/vnc.html'
        with pytest.raises(ValueError, match='typed answer cannot'):
            h.answer(req.id, 'done')
        assert not list(h.answers.iterdir())
    assert hitl_pending(s)==[]


def test_notice_cleans_up_when_connect_raises_and_never_exposes_untrusted_url(tmp_path):
    h=Hitl(tmp_path/'hitl')
    with pytest.raises(RuntimeError):
        with h.chrome_approval('https://untrusted.test/private') as req:
            saved=json.loads((h.pending/(req.id+'.json')).read_text())
            assert 'browser_url' not in saved['context']
            assert 'private' not in saved['prompt']
            raise RuntimeError('connection failed')
    assert list(h.pending.iterdir())==[]


def test_away_defers_before_publishing_chrome_approval(tmp_path):
    h=Hitl(tmp_path/'hitl');presence.set_available(False, state_dir=tmp_path)
    with pytest.raises(CandidateAway):
        with h.chrome_approval():
            pytest.fail('No connection may be attempted while Away')
    assert list(h.pending.iterdir())==[]
