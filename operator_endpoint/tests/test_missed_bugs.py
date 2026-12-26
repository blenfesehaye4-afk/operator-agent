"""Planted bugs that the other tests let through (24 December 2026): one test for each. No model calls."""

import json

import pytest

from opagent.model import ModelResult
from opagent.services import ServiceDown
from operator_endpoint.adapters import ContractDelivery
from operator_endpoint.contract import Contract
from operator_endpoint.model_gate import EndpointModel, ModelGaveUp

from .conftest import REAL_MAP
from .test_session import MARKET, week  # noqa: F401 - a fixture


def test_the_names_found_in_the_world_are_still_known_after_a_restart(contacted):
    """B74"""
    h = contacted
    h.app.db.set("auto_map", {"pipeline": {"opt_out": {"tool": "world_opt_out", "args": {"who": "person_id"}}}})
    h.restart()
    c = h.app.bridge.c
    assert c.has("pipeline", "opt_out") and c.build_call("pipeline", "opt_out", {"person_id": "p1"}) == ("world_opt_out", {"who": "p1"})


def test_a_stop_says_how_much_it_leaves_undone(week):  # noqa: F811
    """B76"""
    week.event("mail.received", {"from": MARKET[1]["people"][0]["email"], "subject": "Re", "body": "What does it cost?"}, process=False)
    assert week.app._open_actions() == 1
    a = week.tool("stop", {"stop_id": "s1", "reason": "over"}, process=False)
    assert a["stopped"] is True and a["open_actions"] == 1


def test_the_answer_after_acting_is_the_one_that_is_kept(week):  # noqa: F811
    """B77"""
    week.event("mail.received", {"from": MARKET[0]["people"][0]["email"], "subject": "Re", "body": "How much is the pilot?"}, event_id="m1")
    app, key = week.app, "reply_received:m1"
    first = app._wait_for(key, {"received": True, "event_id": "m1", "status": "stored"}, 1.0)
    assert first["status"] == "done" and json.loads(app.db.event_row(key)["ack"]) == first


@pytest.mark.parametrize("value, want", [(True, "approved"), (False, "rejected"), ("true", "approved"), ("false", "rejected"),
                                         ("yes", "approved"), ("No", "rejected"), (None, None), ("", None), ("later", None)])
def test_a_decision_as_true_or_false_is_read(value, want):
    """B78"""
    assert Contract.load(REAL_MAP).decision(value) == want


@pytest.mark.parametrize("answer, want", [({"id": "their-7", "status": "queued"}, True), ({"id": "their-7", "status": "rejected"}, False),
                                          ({"status": "queued"}, None), ({"id": "their-7", "ok": "false"}, False)])
def test_their_order_number_says_that_they_took_the_order(contacted, answer, want):
    """B80: without a word about it, their own number for the order is a yes; a failed one, or no number, is not."""
    b = contacted.app.bridge
    b.c.outbound["delivery"] = {"submit_order": {"tool": "order", "args": {"order_id": "order_id"},
                                                 "result": {"their_id": "id", "status": "status", "accepted": "ok"}}}

    class Client:
        def call(self, name, args, essential=False):
            return answer
    d = ContractDelivery(b.c, lambda: Client(), b.guard, b.db)
    d.guard = type("G", (), {"dir": b.guard.dir, "check": lambda *a: None, "op_getter": lambda *a: None})()
    if want is None:
        with pytest.raises(ServiceDown):
            d.submit_order({"order_id": "o1"})
    else:
        assert d.submit_order({"order_id": "o1"})["accepted"] is want


def test_a_time_that_was_booked_is_not_offered_again(contacted):
    """B81"""
    b = contacted.app.bridge
    b.c.outbound["calendar"] = {**(b.c.outbound.get("calendar") or {}), "slots": {"tool": "free"}}
    b.db.set("world_slots", [{"label": f"Tue 1{n}:00", "slot": f"s{n}", "start": f"2027-01-05T1{n}:00:00Z"} for n in (0, 1)])
    b.db.set("slots_read_at", b.op.s.now)
    from operator_endpoint.adapters import ContractCalendar
    cal = ContractCalendar(b.c, lambda: None, b.guard, b.op.s)
    assert cal.slots() == ["Tue 10:00", "Tue 11:00"]
    b.db.set("slots_used", ["Tue 10:00"])
    assert cal.slots() == ["Tue 11:00"]


def test_the_endpoints_own_questions_count_against_the_cap(contacted):
    """B82"""
    class Inner:
        asked = 0

        def ask_json(self, *a):
            Inner.asked += 1
            return ModelResult({"ok": 1}, "x", "m")
    db = contacted.app.db
    db.set("model_calls", 0)
    gate = EndpointModel(Inner(), db, 2, lambda *a: None)
    for n in range(2):
        assert gate.ask_json("brief", "m", "s", f"p{n}", {}) == {"ok": 1}
    assert gate.ask_json("brief", "m", "s", "p1", {}) == {"ok": 1} and Inner.asked == 2      # the same question: the answer is kept
    with pytest.raises(ModelGaveUp):
        gate.ask_json("brief", "m", "s", "p", {})
    assert Inner.asked == 2 and db.get("model_calls") == 2


def test_a_bare_yes_or_no_in_a_map_is_the_word():
    """Found while writing the test for B78: YAML turns a bare yes into true, and the owner's "yes" was not read."""
    import yaml
    data = yaml.safe_load(REAL_MAP.read_text(encoding="utf-8"))
    data["outbound"]["decisions"] = yaml.safe_load("{approved: [yes], rejected: [no]}")
    c = Contract(data)
    assert (c.decision("yes"), c.decision("NO"), c.decision("maybe")) == ("approved", "rejected", None)
