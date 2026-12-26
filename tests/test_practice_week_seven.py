"""24 Dec 2026: practice week seven (real Claude): after a price change the owner's people were asked 24 questions again, most of
them ones nobody had been able to answer, and the owner got seven questions, three of them about nothing in particular."""
import json

import pytest

from helpers_b21 import World, act, msg
from opagent import terms
from opagent.discovery import area_of
from test_discovery_and_market_week import DAY, make_env


def owner_questions(op):
    return [json.loads(r["args"])["topic"] for r in op.s.q("SELECT args FROM approvals WHERE tool='hand_to_owner' AND "
                                                          "json_extract(args,'$.kind')='owner_question' ORDER BY rowid")]


def change_the_price(op, day):
    p = next((op.reg.root / "products").glob("**/delivery-harness.yaml"))
    op.s.set_control("vnow", day * DAY)
    op.s.set_control("disc_sig", f"changed on day {day} in {p.name}")


def test_what_nobody_knew_is_not_asked_round_again_after_a_change(tmp_path):
    op, staff, _ = make_env(tmp_path)
    op.tick()
    op.s.x("INSERT OR REPLACE INTO staff_topics(cycle,topic,status,note,at) VALUES(0,'refunds','unknown','nobody knew',0)")
    known = op.s.one("SELECT topic FROM staff_topics WHERE cycle=0 AND status LIKE 'learned%' AND topic NOT LIKE 'open:%'")["topic"]
    asked = owner_questions(op)
    for day in (1.5, 2.0):                               # and a second change after it
        change_the_price(op, day)
        op.tick()
        cycle = int(op.s.get_control("disc_cycle"))
        again = {r["topic"] for r in op.s.q("SELECT topic FROM staff_qa WHERE cycle=?", cycle)}
        assert "refunds" not in again and known in again, "a rule we were given may have changed: it is asked again"
    assert owner_questions(op) == asked and int(op.s.get_control("disc_cycle")) == 2


def test_an_open_question_without_an_answer_is_no_question_for_the_owner(tmp_path):
    op, staff, _ = make_env(tmp_path)
    op.tick()
    before = owner_questions(op)
    a = op.reg.agents["discovery"]
    out = op.execute(a, "disc:0:9>discovery", 0, act("ask_owner", question="What must we know about finance?", topic="open:st-x"), {"event_id": "disc:0:9"})
    assert out["status"] == "done" and owner_questions(op) == before
    assert op.s.one("SELECT status FROM staff_topics WHERE cycle=0 AND topic='open:st-x'")["status"] == "unknown"
    op.execute(a, "disc:0:9>discovery", 1, act("ask_owner", question="Is there a rule on refunds?", topic="refunds"), {"event_id": "disc:0:9"})
    assert owner_questions(op) == before + ["refunds"]


@pytest.mark.parametrize("role, area", [
    ("Chief of staff, runs Idris's calendar", "Idris's calendar"), ("Chief of staff (runs Ana's calendar)", "Ana's calendar"), ("Chief of staff", ""),
    ("Head of delivery", "delivery"), ("Finance and billing", "finance and billing"), ("Customer success manager", "customer success"),
    ("Support engineer", "support engineer"), ("Finance, handles invoices and refunds", "finance and invoices and refunds"),
    ("Compliance and operations", "compliance and operations"), ("Operations; looks after contracts", "operations and contracts"), ("", "")])
def test_a_persons_area_reads_like_words(role, area):
    assert area_of(role) == area


# --- the messages about a running pilot ---------------------------------------------------------------------------------------------
def _ordered(tmp_path, state="received"):
    w = World(tmp_path)
    pid, who = w.seed(stage="pilot_ordered")
    w.op.s.x("INSERT INTO orders(order_id,prospect_id,product_id,state,stage,updated_at) VALUES('o1',?,'delivery-harness','submitting','x',0)", pid)
    w.op.order_transition("o1", state)
    return w, pid, who


def _news(w):
    return [r["id"].split(":")[-1] for r in w.op.s.q("SELECT id FROM events WHERE kind='order_status_changed' ORDER BY rowid")]


def test_the_same_news_in_another_word_is_not_a_second_message(tmp_path):
    w, pid, _ = _ordered(tmp_path)
    w.op.order_transition("o1", "accepted", note="Order accepted; delivery team assigned.")
    assert _news(w) == ["received"] and w.op.s.order_of(pid)["state"] == "accepted"
    w.op.order_transition("o1", "in_progress")
    assert _news(w) == ["received", "in_progress"]


def test_a_date_is_news_and_so_is_the_first_word_a_customer_hears(tmp_path):
    w, _, _ = _ordered(tmp_path)
    w.op.order_transition("o1", "confirmed", note="Start on 11 January.")
    assert _news(w) == ["received", "confirmed"]
    w, _, _ = _ordered(tmp_path / "b")
    w.op.s.x("DELETE FROM events WHERE kind='order_status_changed'")       # nobody told them the first one
    w.op.order_transition("o1", "accepted")
    assert _news(w) == ["accepted"]


def test_every_agent_that_writes_to_customers_knows_how_the_owner_signs(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="pilot_ordered")
    w.op.reg.owner["voice"] = 'Plain and short. Sign as "Hale Lane Software team".'
    env = {"kind": "order_status_changed", "prospect_id": pid, "person_id": who, "product_id": "delivery-harness", "payload": {}, "event_id": "e"}
    for name in ("pilot", "conversation", "outreach"):
        assert w.op._prompt(w.op.reg.agents[name], env, "ctx")[0].count('Sign as "Hale Lane Software team".') == 1, name
    assert "Hale Lane" not in w.op._prompt(w.op.reg.agents["discovery"], {**env, "kind": "discovery_due"}, "ctx")[0]


@pytest.mark.parametrize("one, more", [("accepted fix", "accepted fixes"), ("merged upgrade", "merged upgrades"), ("change", "changes"),
                                       ("report entry", "report entries"), ("day", "days"), ("patch", "patches")])
def test_more_than_one_unit_is_written_as_people_write_it(one, more):
    assert terms.many(one) == more


def test_the_delivery_sandbox_keeps_one_order_for_one_order_id(tmp_path):
    """After a crash version 6 looks an order up before it sends it again, so only this test still sends one twice."""
    w = World(tmp_path)
    order = {"order_id": "o1", "kind": "new_product", "client_name": "p01", "request_text": "Three changes"}
    assert all(w.op.harness.submit_order(order)["accepted"] for _ in range(2))
    assert w.op.s.get_control("harness_orders_created") == 1 and w.op.s.get_control("harness_submit_calls") == 2


@pytest.mark.parametrize("text, hit", [
    ("The pilot: if you accept two, you pay for two.", True), ("If you accept only one change of the pilot, you pay USD 400.", True),
    ("If you accept two of the three pilot changes, you pay USD 600.", True), ("You pay only for changes you accept.", False),
    ("You asked what you pay if you accept two; I have asked the owner.", False)])
def test_without_a_rule_for_a_part_of_the_pilot_no_amount_is_made_up(tmp_path, text, hit):
    """Every product that comes from somebody else's brief is like this: only our own entry says what a part costs."""
    from opagent.plan import check_plan
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.op.reg.products["delivery-harness"]["offer"]["pilot"].pop("partial")
    agent = w.op.reg.agents["conversation"]
    env = w.op._env(agent, {"id": "e1", "kind": "reply_received", "payload": {"prospect_id": pid, "person_id": who, "subject": "x", "body": "Hi"}})
    plan = [act("send_message", **msg(pid, who, body=f"Hello,\n\n{text}\n\nthe harness team"))]
    assert any("only some of its" in x for x in check_plan(agent, plan, env, w.op.dir)) is hit
