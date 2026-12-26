"""25 Dec 2026, the student's question: does the agent do well when Sim Hours gets stuck in the middle, does not answer, 'and other things I did not
mention'? The whole world silent, the model away, a dead process, and several at once."""
import json
import time

import pytest

from opagent.model import ModelResult, Scripted
from opagent.services import ServiceDown
from operator_endpoint import bridge as bridge_mod
from operator_endpoint import model_gate
from operator_endpoint.adapters import Held
from operator_endpoint.model_gate import EndpointModel, ModelRetryLater

from .conftest import MARKET, Harness
from .test_review_fresh import person, quiet

PID = MARKET[0]["company"]["id"]


@pytest.fixture(autouse=True)
def no_pauses(monkeypatch):
    monkeypatch.setattr(bridge_mod, "WORLD_ASKED_AGAIN_S", 0.0)
    monkeypatch.setattr(model_gate, "AWAY_FIRST_S", 0.0)


class Away(Scripted):
    """The stand-in with a switch: away, it answers nothing, not even a plain question. `deaf_to`: one question it always fails on."""

    def __init__(self):
        self.away, self.deaf_to, self.plain, self.failed = False, None, 0, 0

    def ask_json(self, model, system, prompt, schema):
        if schema is model_gate.PLAIN:
            type(self).asked = getattr(type(self), "asked", 0) + 1
            return ModelResult({} if self.away else {"ok": True}, "t", model, error="usage limit reached" if self.away else None)
        raise AssertionError("only the plain question is expected here")

    def complete(self, model, system, prompt, facts):
        if self.away or (self.deaf_to and facts.get("prospect_id") == self.deaf_to and facts.get("event_kind") == "reply_received"):
            self.failed += 1
            return ModelResult({"summary": "x", "actions": []}, "t", model, error="usage limit reached")
        return super().complete(model, system, prompt, facts)


def with_model(h, parallel=4):
    inner = Away()
    b = h.app.bridge
    b.op.model = EndpointModel(inner, h.app.db, 1000, b.handoff, parallel=parallel, hurry=b._run_is_ending)
    return inner


def handed(h):
    return h.app.bridge.op.s.q("SELECT prospect_id FROM approvals WHERE tool='hand_to_owner' AND prospect_id IS NOT NULL")


# --- the whole world is silent -----------------------------------------------------------------------------------------------------
def test_a_world_that_is_silent_for_long_uses_up_no_tries(h):
    h.start()
    h.world.dead = "503"
    for _ in range(40):                                                     # days of silence: far more than the 12 tries a call has
        h.tick(0.1)
    assert h.app.db.get("world_down")["n"] > 12
    assert not h.app.db.q("SELECT key FROM ledger WHERE status IN ('dead','unknown')")
    assert max([r["fails"] or 0 for r in h.app.db.q("SELECT fails FROM ledger")] or [0]) <= 3
    assert not h.app.bridge.op.s.q("SELECT key FROM outbox WHERE status IN ('dead','unknown')")
    h.world.dead = None
    h.run_days(1.0)
    assert h.app.db.get("world_down") is None
    assert sorted(m["to"] for m in h.world.mail) == sorted(p["people"][0]["email"] for p in MARKET)       # everybody once, nobody twice


def test_what_failed_goes_out_at_once_when_the_world_is_back(h):
    h.start()
    h.run_days(1.0)
    op = quiet(h)
    h.world.dead = "502"
    for i in range(4):
        op.move(PID, "in_conversation" if i % 2 else "contacted", f"r{i}", by="owner")
        h.tick(0.01)
    h.world.dead = None
    h.tick(0.01)
    assert not h.app.db.q("SELECT key FROM ledger WHERE status IN ('pending','sending') AND fails>0")


def test_a_silent_world_is_asked_one_plain_question_not_all_of_them(h):
    h.start()
    h.world.dead = "503"
    h.tick(0.1)
    before = h.world.asked
    for _ in range(5):
        h.tick(0.01)
    assert h.world.asked - before <= 5


def test_one_service_that_is_down_is_not_the_whole_world(h, monkeypatch):
    monkeypatch.setattr(bridge_mod, "WORLD_ASKED_AGAIN_S", 600.0)
    h.start()
    h.world.outages["mail"] = [(0, 0.6, "503")]
    for _ in range(5):                                                      # five in a row without an answer, all of one service
        with pytest.raises(ServiceDown):
            h.app.bridge.client().call("fake_mail_lookup", {"idempotency_key": "k"})
    assert h.app.db.get("world_down") is None
    h.world.outages["pipeline"] = h.world.outages["mail"] = [(0, 0.6, "503")]
    h.run_days(1.5)
    assert h.app.db.get("world_down") is None and len(h.world.mail) == len(MARKET) and h.world.approvals           # the others went on


def test_while_the_world_is_silent_no_call_goes_out(h):
    h.start()
    h.app.db.set("world_down", {"since": time.time(), "next": time.time() + 600, "n": 1})
    before = h.world.asked
    with pytest.raises(Held):
        h.app.bridge.client().call("fake_mail_lookup", {"idempotency_key": "k"})
    assert h.world.asked == before


def test_a_record_that_had_a_long_wait_ahead_goes_out_when_the_world_is_back(h):
    h.start()
    h.run_days(1.0)
    op = quiet(h)
    h.world.dead = "503"
    op.move(PID, "in_conversation", "r", by="owner")
    for _ in range(3):
        h.tick(0.01)
        h.app.db.x("UPDATE ledger SET next_attempt_at=0, next_attempt_wall=0 WHERE status IN ('pending','sending')")
    left = h.app.db.q("SELECT key FROM ledger WHERE status IN ('pending','sending') AND fails>0")
    assert left and h.app.db.get("world_down")
    h.app.db.x("UPDATE ledger SET next_attempt_at=?, next_attempt_wall=? WHERE status IN ('pending','sending')", 1e12, time.time() + 9999)
    h.world.dead = None
    h.tick(0.01)
    assert {h.app.db.one("SELECT status FROM ledger WHERE key=?", r["key"])["status"] for r in left} == {"done"}


def test_what_arrives_during_the_silence_is_kept_and_a_stop_counts(h):
    h.start()
    h.run_days(1.0)
    n = len(h.mails_to(PID))
    h.world.dead = "503"
    h.tick(0.1)
    h.reply(PID, "Please stop writing to me.")
    h.reply(MARKET[1]["company"]["id"], "What does it cost?")
    h.world.dead = None
    h.run_days(1.0)
    assert h.app.bridge.op.policy.opted_out(PID, person(h.app.bridge.op)) and len(h.mails_to(PID)) == n
    assert len(h.mails_to(MARKET[1]["company"]["id"])) >= 2                                      # and the other one has an answer


def test_a_mail_that_left_in_the_moment_of_the_freeze_is_not_sent_twice(h):
    h.start()
    h.run_days(1.0)
    op = quiet(h)
    h.world.outages["mail"] = [(h.day, h.day + 0.02, "done_502")]                                 # done, and the answer lost
    op._ask_approval("f>conversation#0", "f>conversation", 0, "conversation", "send_message",
                     {"prospect_id": PID, "person_id": person(op), "subject": "Re", "body": "Thank you, here is the overview.", "kind": "reply"}, [])
    h.app.tick()
    item = next(a for a in h.world.approvals.values() if a["external_id"] == "f>conversation#0")
    h.event("approval.decided", {"approval_id": item["id"], "decision": "approved"})
    h.world.dead = "503"
    for _ in range(15):
        h.tick(0.1)
    h.world.dead = None
    for _ in range(4):
        h.tick(0.25)
    assert len([m for m in h.world.mail if "here is the overview" in (m["body"] or "")]) == 1


def test_a_restart_in_the_middle_of_the_silence(h):
    h.start()
    h.world.dead = "503"
    for _ in range(8):
        h.tick(0.1)
    h.restart()
    assert h.app.db.get("world_down")
    h.world.dead = None
    h.run_days(1.0)
    assert sorted(m["to"] for m in h.world.mail) == sorted(p["people"][0]["email"] for p in MARKET)


# --- the model is away ------------------------------------------------------------------------------------------------------------
def test_nobody_is_handed_over_because_the_model_is_away(h):
    h.start(prospects=[])
    inner = with_model(h)
    inner.away = True
    for p in MARKET:
        h.event("prospect.created", {"company": p["company"], "people": p["people"]}, event_id=f"p-{p['company']['id']}")
    for _ in range(20):
        h.tick(0.02)
    assert not handed(h) and h.app.db.get("model_away")["n"] > 3
    assert "the model does not answer" in " ".join(h.app.status()["notes"])
    assert int(h.app.db.get("model_calls")) == 0                                                 # questions nobody heard cost nothing
    inner.away = False
    h.run_days(1.0)
    assert h.app.db.get("model_away") is None
    assert sorted(m["to"] for m in h.world.mail) == sorted(p["people"][0]["email"] for p in MARKET)


def test_one_question_the_model_cannot_answer_still_goes_to_the_owner(h):
    h.start()
    h.run_days(1.0)
    inner = with_model(h)
    quiet(h)
    inner.deaf_to = PID
    h.reply(PID, "How does the pilot work?")
    for _ in range(5):
        h.tick(0.02)
    assert PID in [r["prospect_id"] for r in handed(h)] and h.app.db.get("model_away") is None


def test_at_the_end_of_a_run_nothing_waits_for_the_model(h):
    h.start()
    h.run_days(1.0)
    inner = with_model(h)
    quiet(h)
    h.app.bridge.op.s.set_control("run_days", h.day + 0.2)
    inner.away = True
    h.app.bridge.op.model.forget_early()
    h.reply(PID, "How does the pilot work?")                                 # one pass, no second tick
    assert PID in [r["prospect_id"] for r in handed(h)]


def test_an_approved_mail_leaves_while_the_model_is_away(h):
    h.start()
    h.run_days(1.0)
    inner = with_model(h)
    op = quiet(h)
    inner.away = True
    h.reply(PID, "What does it cost?")
    n = len(h.mails_to(MARKET[3]["company"]["id"]))
    pid = MARKET[3]["company"]["id"]
    real = op.flush_outbox
    late = []
    op.flush_outbox = lambda: (late.append(1), real())[1]
    op._handle_safely, first = (lambda ev, f=op._handle_safely: (op._ask_approval("a>conversation#0", "a>conversation", 0, "conversation", "send_message",
        {"prospect_id": pid, "person_id": next(iter(op.dir.get(pid))), "subject": "Re", "body": "Here is the overview.", "kind": "reply"}, []) if not op.s.one("SELECT 1 x FROM approvals WHERE id='a>conversation#0'") else None,
        op.decide("a>conversation#0", "approved") if op.s.one("SELECT 1 x FROM approvals WHERE id='a>conversation#0' AND status='pending'") else None, f(ev))[-1]), None
    h.tick(0.01)
    assert len(h.mails_to(pid)) == n + 1


def test_the_model_is_not_asked_all_the_time_and_the_owner_hears_once(h, monkeypatch):
    inner, told = Away(), []
    inner.away = True
    m = EndpointModel(inner, h.app.db, 1000, lambda pid, key, reason: told.append(key), parallel=4)
    monkeypatch.setattr(model_gate, "AWAY_FIRST_S", 50.0)
    facts = {"agent": "conversation", "prospect_id": PID, "event_kind": "reply_received"}
    for _ in range(5):
        with pytest.raises(ModelRetryLater):
            m.complete("m", "s", "p", facts)
    assert inner.failed == 1 and not m.early("m", "s", "p2", facts) and told == []
    away = h.app.db.get("model_away")
    h.app.db.set("model_away", {**away, "since": away["since"] - 1000, "next": 0})
    for _ in range(2):
        with pytest.raises(ModelRetryLater):
            m.complete("m", "s", "p", facts)
        h.app.db.set("model_away", {**h.app.db.get("model_away"), "next": 0})
    assert len(told) == 1


def test_a_failed_early_answer_is_not_used_when_the_model_is_back(h):
    inner = Away()
    m = EndpointModel(inner, h.app.db, 1000, lambda *a: None, parallel=4)
    facts = {"agent": "conversation", "prospect_id": PID, "event_kind": "reply_received", "tools": []}
    inner.away = True
    for i in "ab":
        m.early("m", "s", i, facts)
    time.sleep(0.2)
    with pytest.raises(ModelRetryLater):
        m.complete("m", "s", "a", facts)
    assert not m._early
    inner.away, inner.complete = False, lambda *a: ModelResult({"summary": "ok", "actions": []}, "t", "m")
    assert m.complete("m", "s", "b", facts).output["summary"] == "ok" and h.app.db.get("model_away") is None


def test_our_status_says_working_for_some_minutes_only(h):
    h.start()
    now = time.time()
    h.app.db.set("model_away", {"since": now - 60, "next": now + 60, "n": 3, "why": "x"})
    assert h.app.status()["contract_state"] == "working"
    h.app.db.set("model_away", {"since": now - 3600, "next": now + 60, "n": 30, "why": "x"})
    assert h.app.status()["contract_state"] == "idle"


# --- several at once ---------------------------------------------------------------------------------------------------------------
def test_world_and_model_away_together_then_a_restart(h):
    h.start()
    h.run_days(1.0)
    inner = with_model(h)
    quiet(h)
    ids = [p["company"]["id"] for p in MARKET]
    had = {i: len(h.mails_to(i)) for i in ids}
    inner.away, h.world.dead = True, "503"
    for i in ids[1:]:
        h.reply(i, "What does it cost?", event_id=f"r-{i}")
        h.reply(i, "What does it cost?", event_id=f"r-{i}")                                 # told twice as well
    for _ in range(10):
        h.tick(0.05)
    h.restart()
    inner = with_model(h)
    inner.away = True
    h.world.dead = None
    for _ in range(4):
        h.tick(0.05)
    assert not handed(h)
    inner.away = False
    h.run_days(1.0)
    assert all(len(h.mails_to(i)) == had[i] + 1 for i in ids[1:]), {i: len(h.mails_to(i)) - had[i] for i in ids}
    assert all(r["status"] == "done" for r in h.inbox())


# --- the process itself dies ------------------------------------------------------------------------------------------------------
def test_a_process_that_dies_is_started_again(tmp_path):
    import sys

    from operator_endpoint.keep import TOO_MANY, keep
    mark, said = tmp_path / "n", []
    die = f"import pathlib,sys; p=pathlib.Path({str(mark)!r}); n=int(p.read_text()) if p.exists() else 0; p.write_text(str(n+1)); sys.exit(0 if n >= LIMIT else 3)"
    assert keep([sys.executable, "-c", die.replace("LIMIT", "2")], pause=lambda s: None, say=said.append) == 0
    assert mark.read_text() == "3" and len(said) == 2
    mark.unlink()
    assert keep([sys.executable, "-c", die.replace("LIMIT", "99")], pause=lambda s: None, say=said.append) == 3
    assert mark.read_text() == str(TOO_MANY)                                                      # a wrong setting does not go round for ever
