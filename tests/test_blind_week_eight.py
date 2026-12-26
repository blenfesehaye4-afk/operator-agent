"""25 Dec 2026, blind practice week 8 (air tests for house builders; nobody here had read the market). A customer gave her free hours by the clock on
her wall; the agent read them as UTC, booked one hour beside them three times, and had two call requests open at once."""
import json
from types import SimpleNamespace

import pytest
import yaml

from helpers_b21 import ROOT, World, act
from opagent import learned as L
from operator_endpoint.bridge import AgentBridge

SLOTS = ["day-3 10:00", "day-3 11:00", "day-4 10:00"]
DATED = ["Thu 6 May 2027 15:00 UTC", "Tue 11 May 2027 10:00 UTC"]


def asks(slot):
    return lambda f, p, n: [act("book_call", prospect_id=f["prospect_id"], person_id=f["person_id"], slot=slot[min(n, len(slot)) - 1], reason="they are free then")] \
        if f.get("agent") == "conversation" else []


def world(tmp_path, *slots):
    w = World(tmp_path, asks(slots))
    w.op.s.set_control("owner_slots", SLOTS)
    pid, who = w.seed(stage="in_conversation")
    w.reply(pid, who, "Happy to talk. Please send an invitation.")
    w.go(1.1)
    return w, pid, who


def test_a_newer_call_request_takes_the_place_of_the_open_one(tmp_path):
    w, pid, who = world(tmp_path, *SLOTS[:2])
    first = w.waiting(pid, "book_call")
    assert [a["args"]["slot"] for a in first] == SLOTS[:1]
    w.reply(pid, who, "Eleven would be better.")
    w.go(1.2)
    now = w.waiting(pid, "book_call")
    assert [a["args"]["slot"] for a in now] == [SLOTS[1]]
    assert w.op.s.one("SELECT status FROM actions WHERE step_id=? AND idx=?", first[0]["step_id"], first[0]["idx"])["status"] == "cancelled"
    assert w.events("call_request_replaced") and "takes the place" not in first[0]["args"]["reason"]
    assert now[0]["args"]["reason"] == f"This takes the place of the request for {SLOTS[0]}, which needs no answer any more. they are free then"
    assert w.op.decide(first[0]["id"], "approved", "") == {"ignored": "not pending"}      # the owner's late yes books nothing
    w.op.decide(now[0]["id"], "approved", "")
    w.go(1.3)
    assert [json.loads(x["payload"])["slot"] for x in w.op.s.q("SELECT payload FROM outbox WHERE kind='booking'")] == [SLOTS[1]]


def test_the_same_time_is_not_asked_for_twice(tmp_path):
    w, pid, who = world(tmp_path, SLOTS[0])
    w.reply(pid, who, "Please send the invitation.")
    w.go(1.2)
    assert len(w.op.s.q("SELECT 1 FROM approvals WHERE tool='book_call'")) == 1 and len(w.waiting(pid, "book_call")) == 1


def test_the_request_of_another_customer_stays(tmp_path):
    w, pid, _ = world(tmp_path, *SLOTS[:2])
    other = [p for p in w.op.dir.ids() if p != pid][0]
    w.op._one_call_request(other, "s9", SLOTS[2])
    assert len(w.waiting(pid, "book_call")) == 1


def listed(w, pid):
    return w.op.ctx.src_open_slots({}, {"prospect_id": pid}, "full", 1500)[0]


def test_the_agent_sees_the_open_request_and_whose_clock_the_times_are_in(tmp_path):
    w, pid, _ = world(tmp_path, SLOTS[0])
    text = listed(w, pid)
    assert f"at {SLOTS[0]} waits for the owner's approval" in text and "by the clock where they are" not in text
    other = [p for p in w.op.dir.ids() if p != pid][0]
    assert "waits for the owner's approval" not in listed(w, other)
    w.op.ctx.open_slots = lambda: DATED
    text = listed(w, other)
    assert text.startswith("These times are in UTC. Read a customer's hours by this zone too, unless they or their file name another one.") and all(x in text for x in DATED)
    w.op.ctx.open_slots = list
    assert "No call time is open" in listed(w, other)


@pytest.mark.parametrize("state, clock", [("declined", True), ("rejected", True), ("cancelled", False), ("no_show", False)])
def test_a_declined_time_makes_the_agent_doubt_its_reading_of_the_clock(tmp_path, state, clock):
    w = World(tmp_path)
    pid, who = w.seed(stage="call_booked")
    w.op.s.outbox_put("call:k", "booking", who, pid, {"prospect_id": pid, "person_id": who, "slot": SLOTS[0]}, "s1")
    w.op.s.x("UPDATE outbox SET status='sent', sent_at=1 WHERE key='call:k'")
    b = SimpleNamespace(op=w.op, db=SimpleNamespace(local_for=lambda *a: "call:k", get=lambda *a: None, set=lambda *a: None), _said_at=lambda f: 0.0, _CALL_OFF=AgentBridge._CALL_OFF, _CALL_HELD=AgentBridge._CALL_HELD, _CALL_MOVED=AgentBridge._CALL_MOVED)
    AgentBridge._on_call_status(b, "e1", {"booking_id": "b1", "state": state, "note": "cannot make it"})
    said = json.loads(w.op.s.one("SELECT payload FROM events WHERE id='call:e1'")["payload"])["answer"]
    assert ("their clock was probably read wrong" in said) is clock and "is off" in said


def test_the_conversation_agent_is_told_about_the_clocks(tmp_path):
    w = World(tmp_path)
    text = " ".join(w.op.reg.agents["conversation"]["instructions"].split())
    assert "by the clock on my wall" in text and "is asked for it once" in text and "never book the next one by the same reading" in text


# --- Claude Fable's tenth reading: rules about the work and about the customers it is for ----------------------------------------------------------
KINDS = yaml.safe_load((ROOT / "registry" / "rulekinds" / "learned-rule-kinds.yaml").read_text(encoding="utf-8"))["kinds"]


def says(text, profile):
    c = [x for x in L.compile_rules([{"id": "L1", "rule": text, "quotes": [text], "confirmed": True}], KINDS) if x["kind"] and x["kind"]["check"] == "excluded_in_profile"]
    why = [L.check(x, "send_message", {"kind": "first"}, {"products": [], "now": 86400.0, "profile": profile}) for x in c]
    return next((x for x in why if x), None)


@pytest.mark.parametrize("text", ["We don't take on work for banks.", "We never take on projects for banks.", "We don't take on jobs from banks.", "We do not take on changes for banks.",
                                  "We never take on anything from banks.", "We don't take on pilots for banks.", "We don't take on orders from banks or insurers.",
                                  "We don't take on anything for banks without a yes from Mina."])
def test_work_for_somebody_is_about_that_somebody(text):
    assert says(text, "A bank in Leeds, 40 people") and not says(text, "A bakery in Leeds, 40 people, plans changes, projects and orders")


@pytest.mark.parametrize("text", ["We don't take on work for less than 500 euros.", "We don't take on changes for free.", "We never take on projects for a fixed price.",
                                  "We don't take on anything from the backlog.", "We don't take on changes without a written spec.", "We don't sell to small teams.",
                                  "We never take on orders for pilots.", "We don't sell to other companies."])
def test_and_work_for_nobody_named_holds_nobody(text):
    assert says(text, "Small companies with a backlog of changes, projects, orders, a fixed price and free pilots, written spec, 500 euros, a team of 9 people") is None


@pytest.mark.parametrize("text, profile", [("We don't sell to data companies.", "A data company in Leeds"), ("We never sell to support teams.", "Runs a support desk for others")])
def test_a_common_word_that_names_a_kind_of_company_is_the_owners_to_decide(text, profile):
    assert says(text, profile).startswith("POSSIBLE") and says(text, "A bakery in Leeds") is None


def test_a_place_we_serve_from_is_no_customer():
    assert says("Pilots are not served from the Leeds depot.", "A bakery with a depot in Leeds") is None
