"""24 Dec 2026: a reading of the newest code of version 6 by a judge (Gemini). One test for each finding that was real."""
import json

import pytest

from helpers_b21 import DAY, World, act, msg
from opagent.hours import read
from opagent.ownerwords import RAN_OUT, about_the_rule, changes_order, holds_back, takes_over
from opagent.policy import splits_the_payment
from test_blind_week_two import A, order, signs, two
from test_practice_week_four import items, wrote


@pytest.mark.parametrize("stage", ["declined", "not_now", "opted_out"])
def test_1_a_team_that_has_left_gets_no_answer_nobody_asked_for(tmp_path, stage):
    w = World(tmp_path)
    pid, a, b = two(w)
    wrote(w, pid, a, "Not interested, thanks.")
    w.op.s.upsert_pipe(pid, stage=stage)
    env = {"kind": "owner_answer", "prospect_id": pid, "event_id": "e", "context_text": ""}
    for i, (who, kind) in enumerate([(a, "followup"), (b, "first")]):
        assert w.op.execute(w.op.reg.agents["conversation"], "e>conversation", i, act("send_message", **msg(pid, who, kind=kind)), env)["status"] == "blocked"


@pytest.mark.parametrize("text", ["Our purchase has not yet been approved by our CFO.", "Please hold signing until we review the NDA.", "Do not send the order yet.",
                                  "Please do not submit the order.", "This is subject to board approval.", "The budget is not approved.", "We're waiting for sign-off."])
def test_2_a_hold_in_other_words_is_a_hold(text):
    assert holds_back(text)


@pytest.mark.parametrize("text", ["I have a budget of $5,000 and can sign.", "I hold a budget of $5,000.", "I understand the order is not yet placed.",
                                  "The owner approved it, great.", "Your order form arrived, thank you."])
def test_2_and_a_plain_word_is_none(text):
    assert not holds_back(text)


def test_3_an_order_that_waited_for_a_place_keeps_its_signature(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    signs(w, pid, who)
    n = w.op.policy.signed_at(pid)
    w.op.s.add_event(f"pilot_signed:{pid}:after:o7", "pilot_signed", {"prospect_id": pid})
    assert n and w.op.policy.signed_at(pid) == n
    wrote(w, pid, who, "Send over the papers when ready.", at=1.2)
    w.op.s.upsert_pipe(pid, stage="in_conversation")
    assert order(w, pid, who) == "wait_for_owner"
    wrote(w, pid, who, "Please hold off, our CFO has questions.", at=1.3)
    w.op._agent_hand_off(pid, "They have questions.", "s8", 0, "conversation")
    assert w.stage(pid) == "handed_to_owner" and order(w, pid, who) == "never"


def confirm(w, note, decision="rejected", final=None):
    w.op.reg.reload()
    return w.op._confirm_rule("L1", decision, note, final)


def with_rule(w, rule="Never put a call on a Friday."):
    from opagent.registry import publish_entry
    base = {"id": "L1", "topic": "hours", "rule": rule, "value": None, "limit": None, "quotes": [rule], "confirmed": False, "confirmed_by": None,
            "source": {"person_id": "k", "role": "r", "name": "K", "asked_at_days": [0.0], "cycle": 0}}
    e = w.op.reg.learned.get("owner-learned")
    e = {k: v for k, v in e.items() if not k.startswith("_")} if e else {"id": "owner-learned", "version": 1, "rules": [], "lineage": []}
    e["rules"] = [base]
    (w.op.reg.root / "learned").mkdir(exist_ok=True)
    publish_entry(w.op.reg.root, "learned", e, "discovery agent", "test", "day 0")
    w.op.reg.reload()


def test_4_a_crash_after_an_unclear_no_does_not_drop_the_rule(tmp_path):
    w = World(tmp_path)
    with_rule(w)
    live = lambda: [r for r in w.op.reg.learned_rules() if r["id"] == "L1" and not r.get("superseded_by")]              # noqa: E731
    w.op._ask_confirm, keep = (lambda r: None), w.op._ask_confirm                     # the process ends before the second question
    confirm(w, "No exceptions on price.")
    w.op._ask_confirm = keep
    confirm(w, "No exceptions on price.")                                              # the same decision, carried out again after the restart
    assert live() and w.op.s.one("SELECT 1 x FROM approvals WHERE tool='confirm_rule'")
    confirm(w, "No exceptions on price.")                                              # now it is the second no
    assert not live()


def test_4_an_edit_without_a_number_is_read_by_its_words(tmp_path):
    w = World(tmp_path)
    with_rule(w)
    confirm(w, "This is not a rule any more.", "edited")
    assert not [r for r in w.op.reg.learned_rules() if r["id"] == "L1" and not r.get("superseded_by")]


def test_5_a_stop_in_the_same_minute_as_the_order_is_read(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    signs(w, pid, who, "Let's go ahead, no delay please. I sign.")
    w.op.s.x("INSERT INTO approvals(id,step_id,idx,agent,tool,args,prospect_id,status,created_at) VALUES('o1','s1',0,'pilot','order_pilot','{}',?,'approved',?)", pid, DAY)
    row = {"prospect_id": pid, "payload": {"idx": 0}, "step_id": "s1", "key": "k"}
    assert w.op._since_the_yes(row) == (False, [])                                      # their yes itself is no change
    w.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('in',?,?,?,'Re','Wait, stop the order.','r9')", pid, who, DAY)
    assert "stop the order" in str(w.op._since_the_yes(row)[1])


@pytest.mark.parametrize("text, split", [
    ("50% upfront and 50% waived on delivery.", False), ("50% less at signing and 50% on delivery.", False), ("You pay 50% upfront and get 50% back on delivery.", False),
    ("We require 50% deposit and 50% credit on delivery.", False), ("If you pay 50% upfront, you get 50% free on delivery.", False),
    ("50% upfront and 50% on delivery, with no discount.", True), ("50% is due on signing and 50% on delivery.", True)])
def test_6_less_money_in_other_words_is_a_discount(text, split):
    assert splits_the_payment(text) is split


@pytest.mark.parametrize("note, woken", [("Fine, go ahead, within the brief.", False), ("Tell them no, we never do that.", True)])
def test_7_a_nod_to_a_piece_of_news_starts_no_work(tmp_path, note, woken):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    wrote(w, pid, who, "Price?")
    w.op._apply("conversation", "s1", 0, "hand_to_owner", {"prospect_id": pid, "reason": "Their mail holds an instruction to us.", "for_information": True}, None)
    w.approve_all(note)
    assert bool(w.op.s.q("SELECT 1 FROM events WHERE kind='owner_answer'")) is woken


def test_8_a_question_nobody_read_is_no_refusal(tmp_path):
    assert about_the_rule("Never put a call on a Friday.", RAN_OUT) == "elsewhere"
    w = World(tmp_path)
    pid, _ = w.seed(stage="needs_review", fit=0.3)
    w.op.hand_off(pid, "May we write to this team?", "f1:fit", "s1", 0, "research", kind="fit_question", park=False, fit=0.3, product_id=A)
    ask = lambda: [a["id"] for a in w.op.s.q("SELECT id FROM approvals WHERE status='pending' ORDER BY rowid")]          # noqa: E731
    w.op.decide(ask()[0], "rejected", RAN_OUT)
    assert ask() == ["f1:fit:again"] and w.stage(pid) == "needs_review"
    w.op.decide(ask()[0], "rejected", RAN_OUT)
    assert ask() == [] and w.stage(pid) == "unfit"


@pytest.mark.parametrize("decision, note, again", [("approved", "The listed price.", True), ("approved", "", False), ("rejected", "", False), ("approved", "Not interested, skip them.", False)])
def test_9_an_owner_who_wants_no_answer_gets_none_written(tmp_path, decision, note, again):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    wrote(w, pid, who, "Thanks for the note.")
    w.op.hand_off(pid, "They wrote and had no answer.", "u1", kind="unanswered", park=False, inbound=w.op.s.last_inbound(pid))
    w.at(1.1)
    w.op.decide("u1", decision, note)
    w.op.hand_off(pid, "News.", "i1", kind="information", park=False, inbound=w.op.s.last_inbound(pid))
    w.op.decide("i1", "approved", "Write them something.")
    w.op.s.x("UPDATE events SET status='done'")
    w.at(3.0)
    w.op._ensure_answers()
    got = w.op.s.q("SELECT payload FROM events WHERE id LIKE 'still_unanswered:%'")
    assert bool(got) is again and all(json.loads(e["payload"])["answer"] == note for e in got)


@pytest.mark.parametrize("note, mine", [("Give it to me by Friday.", False), ("Give it to me in writing.", False), ("Leave them to me.", True), ("Hand them over to me.", True)])
def test_10_a_wish_to_get_something_takes_no_team_over(note, mine):
    assert takes_over(note) is mine


@pytest.mark.parametrize("rule, note, means", [
    ("Max 3 pilots at once.", "Please drop the price instead.", "unclear"), ("Never write on weekends.", "We do not discount on weekends.", "unclear"),
    ("Max 50 pages per pilot.", "Do not use a pilot discount.", "unclear"), ("Max 3 pilots at once.", "Drop the limit.", "ends"), ("Max 3 pilots at once.", "Drop that rule.", "ends"),
    ("Max 3 pilots at once.", "Drop it.", "ends"), ("Max 50 pages per pilot.", "The pages are my problem.", "unclear")])
def test_11_a_note_about_something_else_drops_no_rule(rule, note, means):
    assert about_the_rule(rule, note) == means


@pytest.mark.parametrize("rule, limits", [("Send 8 to 14 lines max.", False), ("No emails to Acme Corp before Monday.", False), ("No emails to Acme Corp on Mondays.", False), ("Send mails only 8 to 18.", True), ("No emails on Mondays.", True)])
def test_12_a_count_or_one_customer_closes_no_day(rule, limits):
    assert (read([{"rule": rule}], "mail") is not None) is limits


def test_their_words_about_the_order_still_count():
    assert changes_order("Please hold the order.") and changes_order("Not yet, our CFO must agree.")
