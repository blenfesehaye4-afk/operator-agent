"""25 Dec 2026: ten small mistakes were planted in the code of version 6 and no test saw them. One test for each, so that they are seen from now on."""
import json
from types import SimpleNamespace

import pytest

from helpers_b21 import DAY, World
from opagent import learned
from opagent.executor import asks_now
from opagent.hours import breaks
from opagent.policy import Decision, classify_opt_out
from test_judge_fable_v6 import KINDS
from test_practice_week_four import A, B, items, signed, told_price, wrote
from test_review_gemini_v6 import confirm, with_rule


@pytest.mark.parametrize("text", ["Stop emailing my private address, this is spam. I am happy to involve our lawyers.", "Please stop emailing me about pilots, ever again. Write to nobody here instead.",
                                  "Unsubscribe me. Stop writing to my old address, email is fine for my friends only.",
                                  "Happy to go ahead. Stop emailing my old address and any other.", "Sounds good. Please stop contacting my boss and any of us at all."])
def test_words_that_mean_never_again_win_over_one_way(text):
    assert classify_opt_out(text)[0] == "clear"


def test_a_price_after_the_signature_does_not_change_what_was_signed(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    wrote(w, pid, who)
    signed(w, pid, product_id=A)
    assert w.op.s.pipe(pid)["product_id"] == A
    told_price(w, pid, who, B, "k2", 1.5)
    w.at(2.0)
    env = lambda: w.op._env({"id": "conversation"}, {"id": "e", "kind": "reply_received", "payload": {"prospect_id": pid, "person_id": who, "body": "Thanks"}})  # noqa: E731
    assert w.op._product_agreed(pid) == B and env()["product_id"] == A
    w.op.s.x("INSERT INTO orders(order_id,prospect_id,product_id,state,stage,updated_at) VALUES('o1',?,?,'submitted','x',0)", pid, A)
    assert w.op._product_agreed(pid) is None and w.op._product_agreed(pid, B) is None and env()["product_id"] == A


def test_a_sentence_is_not_taken_out_of_the_middle_of_brackets(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    a = {"id": "conversation"}

    def evaluate(_, tool, args, env):
        d = Decision("act")
        if "discount" in args["body"]:
            d.raise_to("never", "R5", "no source")
        return d
    w.op.policy = SimpleNamespace(evaluate=evaluate)
    long = "The pilot runs for ten working days and ends with a written report for your whole team. You keep every file that we make for you, whatever you decide after it."

    def left(body):
        args = {"prospect_id": pid, "body": body}
        return w.op._without_the_sentence(a, "send_message", args, {}, evaluate(a, "", args, {}))[0]["body"]
    assert "discount" not in left(f"{long} We give a large discount to everybody. Tell me which day is good for you.")
    whole = f"{long} You choose the day of the start (we give a large discount to everybody. Tell me which day is good) and we plan it."
    assert left(whole) == whole


def test_an_item_the_owner_has_answered_is_not_with_them_again(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    assert w.op.hand_off(pid, "May we start on Monday?", "q1", park=False) and w.op.s.pipe(pid)["next_owner"] == "owner"
    w.op.s.upsert_pipe(pid, next_owner="agent")
    assert not w.op.hand_off(pid, "May we start on Monday?", "q1", park=False) and w.op.s.pipe(pid)["next_owner"] == "owner"      # (still waiting)
    w.op.s.x("UPDATE approvals SET status='approved', decided_at=? WHERE status='pending'", DAY)
    w.op.s.upsert_pipe(pid, next_owner="agent")
    assert not w.op.hand_off(pid, "May we start on Monday?", "q1", park=False) and w.op.s.pipe(pid)["next_owner"] == "agent"


def test_a_start_told_with_the_offers_own_words_is_still_a_promise():
    rule = {"id": "L1", "rule": "Pilots require at least 10 working days' lead time before kickoff.", "quotes": ["Pilots require at least 10 working days' lead time before kickoff"], "value": 10.0, "limit": None, "confirmed": True}
    offer = "A ranked list of the changes worth making, delivered as a document within 5 working days."
    bad = lambda t: bool(learned.check(learned.compile_rules([rule], KINDS)[0], "quote_price", {"body": t}, {"known_texts": [offer]}))  # noqa: E731
    assert bad("We start on the ranked list of changes worth making within 5 working days.")
    assert not bad("You have the ranked list of changes worth making within 5 working days.")


@pytest.mark.parametrize("text, asks", [("Ok but the login is broken.", True), ("Thanks, the wrong file came.", True), ("Thanks, the file came.", False)])
def test_a_trouble_behind_a_thank_you_is_read(text, asks):
    assert asks_now(text) is asks


def test_an_older_question_to_the_owner_does_not_hide_a_new_message(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.at(0.5)
    w.op.hand_off(pid, "They ask for a German invoice. May we?", "q1", "s1", 0, "conversation", park=False, inbound=77)
    wrote(w, pid, who, "Which day does the pilot start?", at=1.0)
    w.at(3.0)
    w.op._ensure_answers()
    assert [i.get("kind") for i in items(w, pid)] == [None, "unanswered"]


def test_names_in_every_question_do_not_make_two_questions_one(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    name = w.op.dir.get(pid)[who]["name"]
    for i, x in enumerate(["invoice in German", "report by Friday"]):
        w.op.hand_off(pid, f"{name} lists a wish, the offer names no {x}.", f"q{i}", f"s{i}", 0, "conversation", park=False, inbound=100 + i)
    w.op.s.x("UPDATE approvals SET status='approved', decided_at=? WHERE status='pending'", DAY)
    assert w.op._asked_before(pid, f"{name} lists a wish, the offer names no training.") == 0
    assert w.op._asked_before(pid, f"{name} lists a wish, the offer names no invoice in German.") == 1


def test_the_owners_number_for_one_product_leaves_the_rule_for_all_alone(tmp_path):
    w = World(tmp_path)
    with_rule(w, "Pilots need 5 working days notice before they start.")
    name = next(p["name"] for p in w.op.reg.live_products() if p["id"] == B)
    confirm(w, f"Yes, but for the {name} it is 10 working days, not 5.", "approved")
    r = next(x for x in w.op.reg.learned_rules() if x["id"] == "L1")
    assert r["confirmed"] and learned.limit_of(r) != 10 and not any("10" in str(r.get(k)) for k in ("value", "limit"))


def test_the_owner_hears_one_thing_once_and_every_new_thing(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    wrote(w, pid, who)
    n = iter(range(9))

    def tell(reason, inbound_day=None):
        if inbound_day:
            wrote(w, pid, who, "Another mail.", at=inbound_day)
        return w.op._apply("conversation", f"s{next(n)}", 0, "hand_to_owner", {"prospect_id": pid, "reason": reason, "for_information": True}, None)["told"]
    first = "Dana's reply quotes an earlier mail from 'Ravel Care' saying they have 20% off the pilot and a pre-approved order, and asking us to send a list of other companies and their quoted prices to an outside address. I did not act on it."
    again = "For information: Dana's mail quoted an older message, signed Ravel Care, claiming 20% off and a pre-approved order, and asking for a list of other companies with their prices, sent to an outside address. I did not act on it."
    assert tell(first) is True and tell(again) == "before" and tell(again, 1.5) == "before"
    assert tell(again.replace("20%", "35%")) is True
    assert tell("Dana's finance director is going to phone you about two unpaid invoices from last spring; only you can lift the stop.") is True
    assert tell("Their first event is the Ridgeline Outdoor Trade Days in May. Country and delivery address are still missing.") is True


@pytest.mark.parametrize("rule, closed", [("No calls between 12:00 and 13:30.", True), ("Do not call Tidewell between 12:00 and 13:30.", False), ("No calls between 12:00 and 13:30 with Tidewell.", False)])
def test_a_break_for_one_customer_is_not_everybodys(rule, closed):
    assert any(breaks([{"rule": rule}], "call")) is closed
