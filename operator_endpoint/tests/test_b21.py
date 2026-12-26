"""B21: the reviewer's findings whose cause sits in the endpoint (work/review-opagent-gpt.md: P1 2, 4, 5, 6, 8, 10, 11
and P2 a). Each test failed on the code before B21 (docs/BUILD_LOG.md)."""
import json

import pytest


from opagent.model import ModelResult, Scripted
from opagent.services import SendRefused
from operator_endpoint.adapters import Held

from .conftest import Harness

TO_IDA = {"prospect_id": "f1", "person_id": "ida", "product_id": "delivery-harness", "template_id": "t-answer",
          "kind": "reply", "subject": "Re:", "body": "A person reads every change before it goes live.", "claims": []}


def queue_reply(h, key="s-b21", **extra):
    """A message to ida that is approved and due, as after an outage."""
    op = h.app.bridge.op
    op.s.upsert_pipe("f1", stage="in_conversation")
    op.s.outbox_put(f"msg:{key}#0", "message", "ida", "f1", {**TO_IDA, "agent": "conversation", "tool": "send_message",
                    "idx": 0, "cleared": {"approved": True, "waits": []}, "versions": {}, **extra}, key)


def sent(h, text):
    return [m for m in h.world.mail if text in m["body"]]


def items(h, pid=None):
    return [{**a, "args": json.loads(a["args"])} for a in h.app.bridge.op.s.q(
        "SELECT * FROM approvals WHERE tool='hand_to_owner' ORDER BY rowid") if pid is None or a["prospect_id"] == pid]


# --- finding 2 and 4: what is stored holds what it may change, before it is processed --------------------------------------
def test_a_stored_stop_request_blocks_the_next_send_before_anybody_has_read_it(contacted):
    h = contacted
    queue_reply(h)
    h.reply("f1", "Please stop contacting me.", event_id="stop", process=False)
    h.app.tick()                                        # the background tick comes before the worker reaches the event
    assert sent(h, "reads every change") == []
    h.app.process_pending()
    h.tick()
    assert sent(h, "reads every change") == [] and h.app.db.get("contact_hold") == []


def test_a_stored_message_holds_only_its_own_sender_and_only_until_it_is_read(contacted):
    h = contacted
    queue_reply(h)
    h.reply("f2", "One more question.", event_id="other", process=False)
    h.app.tick()
    assert len(sent(h, "reads every change")) == 1      # somebody else's message does not hold ida's
    h.reply("f1", "Thanks, which languages do you support at the moment?", event_id="q", process=False)
    with pytest.raises(Held):
        h.app.bridge.op.mail.send("k1", TO_IDA)
    h.app.process_pending()
    assert h.app.bridge.op.mail.send("k1", TO_IDA) == "delivered"


@pytest.mark.parametrize("change", [{"what": "rule", "rule_id": "R3", "params": {"max_followups": 1}},
                                    {"what": "price", "product_id": "harness-service", "price_usd": 410}])
def test_a_stored_change_by_the_owner_holds_everything_until_it_is_applied(contacted, change):
    h = contacted
    queue_reply(h)
    h.event("owner.changed", {**change, "why": "test"}, event_id="chg", process=False)
    h.app.tick()
    assert sent(h, "reads every change") == []
    h.app.process_pending()
    h.tick()
    assert len(sent(h, "reads every change")) == 1


def test_a_rule_changed_only_in_words_makes_the_owner_look_until_they_acknowledge_it(contacted):
    h = contacted
    op = h.app.bridge.op
    op.s.x("INSERT INTO trust(template_id,approved) VALUES('t-answer',9) ON CONFLICT(template_id) DO UPDATE SET approved=9")
    tier = lambda: op.policy.evaluate(op.reg.agents["conversation"], "send_message", TO_IDA, {"context_text": ""}).tier  # noqa: E731
    h.reply("f1", "Thanks for writing.", event_id="hello")       # an answer to somebody who never wrote waits for the owner anyway (R9)
    op.s.upsert_pipe("f1", stage="in_conversation")
    assert tier() == "act_and_tell"
    h.event("owner.changed", {"what": "rule", "rule_id": "R3", "text": "One follow-up at most, and never on a Friday."},
            event_id="words")
    assert tier() == "wait_for_owner"
    ap = next(a for a in h.world.approvals.values() if "never on a Friday" in a["summary"])
    h.event("approval.decided", {"approval_id": ap["id"], "decision": "approved", "note": "settings are right"}, event_id="ok")
    assert tier() == "act_and_tell"


def test_an_event_that_cannot_be_handled_is_tried_again_and_then_reaches_the_owner(contacted, monkeypatch):
    h = contacted
    n = []

    def broken(eid, f):
        n.append(1)
        raise OSError("disk full")
    monkeypatch.setattr(h.app.bridge, "_apply_change", broken, raising=False)
    monkeypatch.setattr(h.app.bridge, "_price_change", lambda *a: broken(0, 0))
    h.event("owner.changed", {"what": "price", "product_id": "harness-service", "price_usd": 777}, event_id="bad")
    assert len(n) == 3
    assert any("777" in i["args"]["reason"] for i in items(h))
    assert h.app.bridge.op.policy.evaluate(h.app.bridge.op.reg.agents["conversation"], "send_message", TO_IDA,
                                           {"context_text": ""}).tier == "wait_for_owner"


# --- finding 5: the last check knows which product a price belongs to ----------------------------------------------------------
def test_the_last_check_reads_a_price_with_its_product_and_unit(contacted):
    h = contacted
    op = h.app.bridge.op
    audit = op.reg.products["backlog-audit"]["offer"]["price_usd"]
    with pytest.raises(SendRefused):
        op.mail.send("k-wrong", {**TO_IDA, "body": f"The harness costs ${audit:g} per accepted change."})
    op.s.upsert_pipe("f1", product_id="delivery-harness")          # no product named: the one we talk about with this team
    with pytest.raises(SendRefused):
        op.mail.send("k-unnamed", {**TO_IDA, "body": f"The price is ${audit:g}."})
    assert op.mail.send("k-right", {**TO_IDA, "product_id": "backlog-audit", "body": f"The audit is ${audit:g}."}) == "delivered"


# --- finding 6: the world's calendar decides, then the prospect is told ----------------------------------------------------------
def book(h, slot, edited=None):
    op = h.app.bridge.op
    op.s.upsert_pipe("f1", stage="in_conversation")
    op.s.set_control("owner_slots", ["day-8 15:00", "day-9 10:00"])
    h.reply("f1", "A call with the owner could work for us this week.", event_id="call")
    ap = op.s.one("SELECT id FROM approvals WHERE tool='book_call' AND status='pending'")
    return op.decide(ap["id"], "edited" if edited else "approved", "", {"slot": edited} if edited else None)


def test_a_slot_the_calendar_refuses_is_never_confirmed(contacted):
    h = contacted
    h.world.outages = {"calendar": [(0, 999, "refuse")]}
    book(h, "day-8 15:00")
    h.tick()
    assert not [m for m in h.world.mail if m["subject"] == "Call booked"] and h.world.calendar == []
    assert h.app.bridge.op.s.pipe("f1")["stage"] != "call_booked"


def test_the_calendar_gets_the_slot_the_owner_chose(contacted):
    h = contacted
    book(h, "day-8 15:00", edited="day-9 10:00")
    h.tick()
    assert [c["slot"] for c in h.world.calendar] == ["day-9 10:00"]
    told = [m["body"] for m in h.world.mail if m["subject"] == "Call booked"]
    assert len(told) == 1 and "day-9 10:00" in told[0]


def test_an_early_not_found_uses_up_no_attempt(tmp_path):
    h = Harness(tmp_path, OPERATOR_LOOKUP_SETTLE_S="3600")
    h.start()
    h.run_days(1.0)
    h.world.outages = {"mail": [(0, 999, "502")]}              # not done, but nobody can know that yet
    queue_reply(h)
    h.app.tick()
    h.world.outages = {}
    for _ in range(20):
        h.tick(0.3)
    r = h.app.bridge.op.s.one("SELECT * FROM outbox WHERE key='msg:s-b21#0'")
    assert r["status"] == "sending" and r["attempts"] == 1 and not r.get("lookups") and sent(h, "reads every change") == []
    h.close()


# --- finding 8: one rule for order states ---------------------------------------------------------------------------------------------
def test_pushed_order_states_follow_the_one_rule(contacted):
    h = contacted
    op = h.app.bridge.op
    op.s.upsert_pipe("f1", stage="pilot_ordered", product_id="delivery-harness")
    op.s.x("INSERT INTO orders(order_id,prospect_id,product_id,state,stage,updated_at) VALUES('o1','f1','delivery-harness',"
           "'testing','testing',?)", op.s.now)
    state = lambda: op.s.one("SELECT state s FROM orders WHERE order_id='o1'")["s"]  # noqa: E731
    h.world.orders["o1"] = {"order_id": "o1", "product_id": "p", "state": "testing", "fields": {}, "vday": 1}
    h.event("order.status", {"order_id": "o1", "state": "building"}, event_id="late")
    assert state() == "testing"
    h.world.orders["o1"]["state"] = "teleporting"
    h.event("order.status", {"order_id": "o1", "state": "teleporting"}, event_id="odd")
    assert state() == "teleporting" and not any("teleporting" in i["args"]["reason"] for i in items(h, "f1"))
    h.world.orders["o1"]["state"] = "On hold"
    h.event("order.status", {"order_id": "o1", "state": "On hold"}, event_id="stuck")      # trouble: the owner hears it too
    assert state() == "on_hold" and any("on_hold" in i["args"]["reason"] for i in items(h, "f1"))
    h.world.orders["o1"]["state"] = "live"
    h.event("order.status", {"order_id": "o1", "state": "live"}, event_id="live")
    assert state() == "live"


# --- finding 10: past the model cap, and at the end of the run, no team is left in silence -------------------------------------------------


def test_past_the_model_cap_every_waiting_team_reaches_the_owner(contacted):
    from operator_endpoint.model_gate import EndpointModel
    h = contacted
    h.app.bridge.op.model = EndpointModel(Scripted(), h.app.db, 0, lambda p, k, r: h.app.bridge.handoff(p, k, r))
    h.reply("f1", "What would the first step be for us?", event_id="a1")
    h.reply("f2", "Which languages do you support at the moment?", event_id="a2")
    for pid, words in (("f1", "first step"), ("f2", "languages")):
        assert any(words in i["args"]["reason"] for i in items(h, pid))
        assert h.app.bridge.op.s.pipe(pid)["stage"] == "handed_to_owner"


def test_a_model_that_keeps_failing_hands_the_team_over_once(contacted):
    from operator_endpoint.model_gate import EndpointModel

    class Broken:
        provider = "broken"

        def complete(self, *a, **k):
            return ModelResult({"summary": "", "actions": []}, "broken", "m", error="timed out")
    h = contacted
    h.app.bridge.op.model = EndpointModel(Broken(), h.app.db, 99, lambda p, k, r: h.app.bridge.handoff(p, k, r))
    h.reply("f1", "What would the first step be for us?", event_id="a1")
    for _ in range(5):
        h.app.tick()
    mine = [i for i in items(h, "f1") if i["status"] == "pending"]
    assert len(mine) == 1 and "first step" in mine[0]["args"]["reason"]


def test_the_run_length_from_the_settings_closes_every_open_team(tmp_path):
    h = Harness(tmp_path, OPERATOR_RUN_DAYS="3")
    h.start()
    h.run_days(2.9)
    ended = {"call_booked", "pilot_ordered", "declined", "not_now", "silent", "unfit", "opted_out", "handed_to_owner"}
    for pid in h.app.bridge.directory.ids():
        assert h.app.bridge.op.s.pipe(pid)["stage"] in ended, pid
    last = {p["prospect_id"]: p["stage"] for p in h.world.pipeline}
    assert set(last.values()) <= ended | {"scored"} and "silent" in last.values()
    h.close()


# --- finding 11: the pipeline record shows a hand-off and its reason ------------------------------------------------------------------------
def test_a_hand_off_and_a_new_reason_reach_the_pipeline_record(contacted):
    h = contacted
    op = h.app.bridge.op
    op.hand_off("f1", "They want their own contract terms.", "k1") if hasattr(op, "hand_off") else \
        op.perform("conversation", "s1", 0, "hand_to_owner", {"prospect_id": "f1", "reason": "They want their own contract terms."})
    h.app.tick()
    last = [p for p in h.world.pipeline if p["prospect_id"] == "f1"][-1]
    assert last["stage"] == "handed_to_owner" and "contract terms" in last["note"]
    op.s.upsert_pipe("f1", reason="They also ask for an invoice first.")
    h.app.tick()
    assert "invoice first" in [p for p in h.world.pipeline if p["prospect_id"] == "f1"][-1]["note"]


def test_an_answer_polled_for_the_endpoints_own_item_is_not_sent_to_an_agent(tmp_path):
    import yaml

    from operator_endpoint.contract import Contract

    from .conftest import FAKE_MAP
    data = yaml.safe_load(FAKE_MAP.read_text(encoding="utf-8"))
    data["outbound"]["approvals"]["status"] = {"tool": "fake_approval_status", "args": {"approval_id": "remote_id"},
                                               "result": {"decision": "decision", "note": "note"}}
    h = Harness(tmp_path, contract=Contract(data))
    h.start()
    h.run_days(1.0)
    h.app.bridge.handoff("f1", "k-own", "A call was set aside.")
    h.app.tick()
    ap = next(a for a in h.world.approvals.values() if a["kind"] == "endpoint_handoff")
    ap.update(status="approved", note="seen, thanks")
    h.app.tick()
    assert h.app.bridge.op.s.one("SELECT status s FROM approvals WHERE id='endpoint:k-own'")["s"] == "approved"
    assert not h.app.bridge.op.s.one("SELECT id FROM events WHERE kind='owner_answer'")
    h.close()


