"""24 Dec 2026, a judge's reading: a question the queue closed because nobody answered was read as the owner's refusal."""
import pytest

from opagent.ownerwords import RAN_OUT
from operator_endpoint.contract import Contract

from .test_review_v6 import REAL_MAP, World


@pytest.mark.parametrize("word, note, kept", [("expired", "", RAN_OUT), ("Timed out", None, RAN_OUT), ("lapsed", "", RAN_OUT), ("rejected", "", ""), ("rejected", "Too dear.", "Too dear."), ("expired", "Closed by me.", "Closed by me.")])
def test_a_decision_says_when_nobody_took_it(word, note, kept):
    assert Contract.load(REAL_MAP).decision_note(word, note) == kept


@pytest.mark.parametrize("way", ["pushed", "polled"])
def test_the_agents_hear_that_the_time_ran_out(h, monkeypatch, way):
    b, got = h.app.bridge, []
    b.op.hand_off(None, "a question", "q1")
    b.db.link("approval", "q1", "a-9")
    monkeypatch.setattr(b.op, "decide", lambda i, d, note="", edited=None: got.append((i, d, note)))
    if way == "pushed":
        b._on_owner_decision("d1", {"remote_id": "a-9", "decision": "expired"})
    else:
        b.c.outbound["approvals"] = {**b.c.outbound["approvals"], "status": {"tool": "approval_status", "args": {}, "result": {"decision": "decision"}}}
        monkeypatch.setattr(b.mirror, "client_getter", lambda: World({"approval_status": {"decision": "expired"}}))
        got += [x[:3] for x in b.mirror.poll_decisions(b.op)]
    assert got == [("q1", "rejected", RAN_OUT)]
