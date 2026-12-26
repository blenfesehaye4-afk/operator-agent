"""Practice week 9, played a second time (25 Dec 2026): a customer said "my yes stands" and asked whether the coach could wait two hours longer. The word "wait"
put the yes in doubt, the owner approved the order all the same, and it was dropped: no order, no word to anybody."""
import json

import pytest

from helpers_b21 import World
from opagent.ownerwords import holds_back
from test_blind_week_two import A, signs
from test_practice_week_four import told_price, wrote
from test_review_gemini2_v6 import orders, proposed

ASKED = ("My yes stands, so please do not hold anything up. Our sales director has thrown me one question. Can the coach simply wait and leave the showground at 19:00 "
         "instead of 17:00? You need not wait for another word from me.")


@pytest.mark.parametrize("text,holds", [(ASKED, False), ("Will the driver wait at the gate?", False), ("You needn't wait for us.", False), ("Could the audit wait until May?", True),
                                        ("Can the pilot wait and start in June?", True), ("Can the coach hire wait until June?", True), ("Could you wait?", True), ("Can the team wait and see first?", True)])
def test_a_thing_that_waits_is_no_customer_who_waits(text, holds):
    assert holds_back(text) is holds


@pytest.mark.parametrize("said", ["Wait, my cofounder has questions first.", "We are not sure about the start any more. Can we talk?"])
def test_an_approved_order_in_doubt_is_shown_again_and_never_lost(tmp_path, said):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    told_price(w, pid, who, A, "k1", 0.6)
    signs(w, pid, who)
    first = proposed(w, pid, who)
    w.op.s.upsert_pipe(pid, stage="handed_to_owner")
    wrote(w, pid, who, said, at=1.2)
    w.op.decide(first["approval_id"], "approved", "")
    again = w.waiting(pid, "order_pilot")
    assert len(again) == 1 and said.split(",")[0][:20] in str(again[0]["waits"])             # with their words beside it
    assert (w.row(pid, "order") or {"status": "none"})["status"] in ("none", "cancelled")                     # and nothing is ordered yet
    w.op.decide(again[0]["id"], "approved", "")
    assert w.row(pid, "order")["status"] == "sent" and orders(w)[-1][0] == "approved"


def test_an_agent_still_cannot_order_while_the_yes_is_in_doubt(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    told_price(w, pid, who, A, "k1", 0.6)
    signs(w, pid, who)
    proposed(w, pid, who)
    w.op.s.x("UPDATE approvals SET status='withdrawn' WHERE tool='order_pilot'")
    w.op.s.upsert_pipe(pid, stage="handed_to_owner")
    wrote(w, pid, who, "Wait, my cofounder has questions first.", at=1.2)
    d = w.op.policy.evaluate(w.op.reg.agents["pilot"], "order_pilot", {"prospect_id": pid, "product_id": "delivery-harness", "decider_person_id": who, "request_text": "x"}, {"prospect_id": pid})
    assert d.tier == "never"


def test_both_actions_of_a_step_come_back(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    back = lambda tool, why: w.op._send_back("pilot", pid, "s1>pilot", tool, {"prospect_id": pid, "person_id": who, "body": "x"}, why)  # noqa: E731
    got = lambda: [(json.loads(e["payload"])["tool"], json.loads(e["payload"])["why"]) for e in w.op.s.q("SELECT payload FROM events WHERE kind='rework' ORDER BY rowid")]  # noqa: E731
    back("send_message", "a figure")
    back("send_message", "a figure")                       # a replay is the same one
    back("order_pilot", "R8")
    assert got() == [("send_message", "a figure"), ("order_pilot", "R8")]
    back("order_pilot", "R11")
    back("order_pilot", "price")
    assert len(got()) == 3 and any("stopped again: price" in a["args"]["reason"] for a in w.waiting(pid, "hand_to_owner"))


def test_a_doubt_the_agent_saw_is_shown_in_their_own_words(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    told_price(w, pid, who, A, "k1", 0.6)
    signs(w, pid, who)
    first = proposed(w, pid, who)
    wrote(w, pid, who, "Our lead architect left on Friday.", at=1.2)                    # no word of doubt that code could know
    w.op.s.set_control("in_doubt", {pid: w.op.s.last_inbound(pid)})
    w.op.s.upsert_pipe(pid, stage="handed_to_owner")
    w.op.decide(first["approval_id"], "approved", "")
    assert "lead architect left" in str(w.waiting(pid, "order_pilot")[0]["waits"])


@pytest.mark.parametrize("stage,told", [("declined", 1), ("not_now", 1), ("in_conversation", 0)])
def test_a_yes_to_an_order_that_was_taken_back_is_answered(tmp_path, stage, told):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    told_price(w, pid, who, A, "k1", 0.6)
    signs(w, pid, who)
    first = proposed(w, pid, who)
    wrote(w, pid, who, "Let us hold off for now.", at=1.2)
    w.op.move(pid, stage, "they want to wait", by="agent")
    w.op.decide(first["approval_id"], "approved", "")
    w.op.decide(first["approval_id"], "approved", "")                      # the same yes twice is one item
    said = [a for a in w.waiting(pid, "hand_to_owner") if "taken back before your yes" in a["args"]["reason"]]
    assert len(said) == told and (w.row(pid, "order") or {"status": "none"})["status"] in ("none", "cancelled")
