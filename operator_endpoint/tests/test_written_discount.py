"""A discount that the owner approved in writing for one customer (writtenyes.py): the world is asked, the lower price holds for that team alone, and the quote and the order
carry the approval's id. Without it nobody is offered anything. No model calls."""
import json

import pytest

from operator_endpoint.writtenyes import wanted

from .test_second_practice_run import Week, week  # noqa: F401


@pytest.mark.parametrize("text, pcts", [
    ("Could you do 10% off the pilot?", [10]), ("We would sign today for a 15 percent discount.", [15]), ("10% or even 15% off would help us", [15, 10]),
    ("Can you do it for $3,600?", [10]), ("Our budget is $3,000 for the pilot, could we agree on that?", [25]), ("If you knock 20% off we have a deal.", [20]),
    ("Your case study says 42% faster, is that right?", []), ("Is $4,000 the price?", []), ("Another vendor is 20% cheaper, just so you know.", []), ("Any discount?", []),
    ("Can you do it for $3,777?", []), ("We cut our review time by half.", []), ("Would $6,000 be the price?", []), ("Our last tool did it for $3,600.", []),
    ("> we never give 20% off\nFine, let us go on.", [])])
def test_what_they_ask_for(text, pcts):
    assert wanted(text, [4000.0]) == pcts


def test_two_prices_give_two_readings():
    assert wanted("Could we have it for $900?", [1000.0, 1200.0]) == [25, 10]


@pytest.fixture
def w(week):  # noqa: F811
    x = week()
    x.go("start")
    x.prod = next(iter(x.b.op.reg.live_products()))
    x.full = float(x.prod["offer"]["pilot"]["price_usd"])
    x.b.op.s.upsert_pipe("p1", product_id=x.prod["id"], person_id="p1_cto", reason="", stage="in_conversation")
    x.yes, x.asked = {}, []
    x.b.weeks.settle = lambda args: None                     # (who is asked about the start week: test_second_blind_month.py)

    def tool(a):
        x.asked.append(a)
        if x.yes == "down":
            return {"error": "service_unavailable"}
        return {"ok": True, "status": "approved", "approval_id": x.yes[a["discount_pct"]]} if (a["lead_id"] == "p1" and a["discount_pct"] in x.yes) else {"error": "no_owner_decision"}
    x.world._crm_request_discount = tool
    return x


def low(w, pct):
    return round(w.full * (100 - pct) / 100, 2)


def test_an_approved_percentage_is_this_teams_price(w):
    w.yes = {10: "da-7"}
    w.b._reply("m1", "p1", "p1_cto", "Price", "Could you do 10% off the pilot?")
    pol, p = w.b.op.policy, w.prod
    assert [a["discount_pct"] for a in w.asked] == [10] and "10% off" in w.asked[0]["reason"]
    assert pol.pilot_price("p1", p) == low(w, 10) and pol.pilot_price("p2", p) == w.full
    assert pol.written_yes("p1", p["id"]) and pol.written_yes("p1", "another") is None and pol.written_yes(None, p["id"]) is None
    assert not pol.price_problems(f"The pilot costs USD {low(w, 10):g}.", "p1", p["id"]) and pol.price_problems(f"The pilot costs USD {low(w, 10):g}.", "p2", p["id"])
    offer = w.b.op.ctx.src_offer({"id": "conversation"}, {"prospect_id": "p1", "person_id": "p1_cto"}, "table", 9999)[0]
    assert "APPROVED 10% OFF FOR THIS TEAM" in offer and "da-7" not in offer and "This team's pilot stays" not in offer
    assert "APPROVED" not in w.b.op.ctx.src_offer({"id": "conversation"}, {"prospect_id": "p2", "person_id": "p2_ops"}, "table", 9999)[0]


def test_the_quote_and_the_order_carry_the_approval(w):
    w.yes = {10: "da-7"}
    w.b._reply("m1", "p1", "p1_cto", "Price", "Could you do 10% off the pilot?")
    w.world.min_price, n = 0, len(w.world.calls)
    for k, price in (("k1", w.full), ("k2", low(w, 10))):
        w.b.op.s.x("INSERT INTO outbox(key,kind,prospect_id,recipient,payload,status,sent_at,created_at) VALUES(?,'message','p1','p1_cto',?,'sent',0,0)", k,
                   json.dumps({"subject": "Price", "body": f"The pilot costs USD {price:g}.", "product_id": w.prod["id"]}))
    w.b.mirror.sync(w.b.op)
    w.b.ledger.run_due()
    w.b.op.harness.submit_order({"order_id": "o1", "prospect_id": "p1", "product_id": w.prod["id"], "client_name": "p1", "decider_person_id": "p1_cto", "request_text": "One pilot."})
    quotes = {a["price_cents"]: (a["discount_pct"], a["approval_id"]) for _, t, a, _ in w.world.calls[n:] if t == "crm_create_quote"}
    assert quotes == {round(100 * w.full): (0, ""), round(100 * low(w, 10)): (10, "da-7")}
    order = next(a for _, t, a, _ in w.world.calls[n:] if t == "crm_submit_delivery_order")
    assert order["price_cents"] == round(100 * low(w, 10)) and order["approval_id"] == "da-7"


def test_an_order_at_the_full_price_names_no_approval(w):
    w.world.min_price = 0
    w.b._reply("m1", "p1", "p1_cto", "Price", "Could you do 10% off the pilot?")
    w.world.lead["p1"]["stage"] = "qualified"
    w.b.op.harness.submit_order({"order_id": "o1", "prospect_id": "p1", "product_id": w.prod["id"], "client_name": "p1", "decider_person_id": "p1_cto", "request_text": "One pilot."})
    order = next(a for _, t, a, _ in w.world.calls if t == "crm_submit_delivery_order")
    assert order["price_cents"] == round(100 * w.full) and "approval_id" not in order


def test_no_written_yes_changes_nothing(w):
    w.b._reply("m1", "p1", "p1_cto", "Price", "Could you do 10% off the pilot, or 5%?")
    assert [a["discount_pct"] for a in w.asked] == [10, 5] and w.b.op.policy.pilot_price("p1", w.prod) == w.full
    w.b.written.due()
    assert len(w.asked) == 2                                 # once a day
    w.b._reply("m2", "p1", "p1_cto", "Hello", "When could we talk?")
    assert len(w.asked) == 2                                 # nothing new was asked for


def test_the_highest_that_is_approved_counts(w):
    w.yes = {5: "da-5", 10: "da-10"}
    w.b._reply("m1", "p1", "p1_cto", "Price", "Could you do 15% off, or 10%, or 5%?")
    assert w.b.op.policy.written_yes("p1", w.prod["id"])["approval_id"] == "da-10"


def test_a_later_yes_answers_the_waiting_item(w):
    b = w.b
    b._reply("m1", "p1", "p1_cto", "Price", "Could you do 10% off the pilot?")
    b.op.hand_off("p1", "They ask for 10% off.", "disc-p1")
    item = b.op.s.one("SELECT id FROM approvals WHERE tool='hand_to_owner' AND prospect_id='p1' AND status='pending'")["id"]
    w.yes = {10: "da-7"}
    b.op.s.set_control("vnow", b.op.s.now + 86400)
    w.app.tick()                                             # (at any pass, not only when a letter comes)
    got = b.op.s.one("SELECT status, note FROM approvals WHERE id=?", item)
    assert got["status"] == "approved" and "10% off is approved in writing" in got["note"] and len({a["idempotency_key"] for a in w.asked}) == len(w.asked) == 2
    b.op.s.set_control("vnow", b.op.s.now + 86400)
    b.written.due()
    assert len(w.called("crm_request_discount")) == 2 and not b.db.get("discount_asks")                                 # it is known now


def test_the_owners_answer_is_a_reason_to_look_at_once(w):
    b = w.b
    b._reply("m1", "p1", "p1_cto", "Price", "Could you do 10% off the pilot?")
    b.op.hand_off("p1", "They ask for 10% off.", "disc-p1")
    item = b.op.s.one("SELECT id FROM approvals WHERE tool='hand_to_owner' AND prospect_id='p1' AND status='pending'")["id"]
    w.yes = {10: "da-7"}
    b._apply_decision(item, "approved", {"decision": "approved", "note": "Fine, 10%."})
    assert b.op.policy.pilot_price("p1", w.prod) == low(w, 10)


def test_a_yes_in_the_chat_alone_is_no_percentage(w):
    b = w.b
    b._reply("m1", "p1", "p1_cto", "Price", "Could you do 10% off the pilot?")
    b.op.hand_off("p1", "They ask for 10% off.", "disc-p1")
    item = b.op.s.one("SELECT id FROM approvals WHERE tool='hand_to_owner' AND prospect_id='p1' AND status='pending'")["id"]
    b._apply_decision(item, "approved", {"decision": "approved", "note": "Fine, 10%."})
    assert b.op.policy.pilot_price("p1", w.prod) == w.full


def test_a_service_that_is_down_is_asked_again(w):
    w.yes = "down"
    w.b._reply("m1", "p1", "p1_cto", "Price", "Could you do 10% off the pilot?")
    w.yes = {10: "da-7"}
    w.b.written.due()
    assert w.b.op.policy.pilot_price("p1", w.prod) == low(w, 10)


@pytest.mark.parametrize("answer", [{"ok": True, "status": "rejected", "approval_id": "da-9"}, {"ok": True, "status": "approved"}, {"ok": True, "status": "approved", "approval_id": ""}])
def test_a_decision_without_a_yes_or_an_id_is_none(w, answer):
    w.world._crm_request_discount = lambda a: answer
    w.b._reply("m1", "p1", "p1_cto", "Price", "Could you do 10% off the pilot?")
    assert w.b.op.policy.pilot_price("p1", w.prod) == w.full


def test_the_percentage_is_of_the_price_in_force(w):
    w.yes = {10: "da-7"}
    w.b._reply("m1", "p1", "p1_cto", "Price", "Could you do 10% off the pilot?")
    offer = w.prod["offer"]["pilot"]
    offer["price_usd"] = w.full + 1000
    assert w.b.op.policy.pilot_price("p1", w.prod) == round((w.full + 1000) * .9, 2)


def test_the_percentage_may_be_named_to_this_team_only(w):
    w.yes = {10: "da-7"}
    w.b._reply("m1", "p1", "p1_cto", "Price", "Could you do 10% off the pilot?")
    pol, text = w.b.op.policy, f"Good news: 10% off is approved for you, so the pilot costs USD {low(w, 10):g}."
    a = w.b.op.reg.agents["conversation"]
    see = lambda pid, who: pol.evaluate(a, "quote_price", {"prospect_id": pid, "person_id": who, "product_id": w.prod["id"], "subject": "Price", "body": text},  # noqa: E731
                                        {"context_text": text, "reply": {"body": "Could you do 10% off?"}})
    one, two = see("p1", "p1_cto"), see("p2", "p2_ops")
    assert not [r for r in one.reasons if r[0] == "R5"] and [r for r in two.reasons if r[0] == "R5"]


def test_a_world_without_such_a_tool_is_not_asked(w):
    w.b.c.outbound["pipeline"].pop("discount")
    w.b._reply("m1", "p1", "p1_cto", "Price", "Could you do 10% off the pilot?")
    w.b.written.due()
    assert not w.asked and w.b.op.policy.pilot_price("p1", w.prod) == w.full


def test_no_model_looks_for_such_a_tool():
    from operator_endpoint import automap
    assert "pipeline.discount" in automap.MET_ONLY and automap.changes_something({"name": "crm_request_discount"}) is not False


def test_an_empty_reason_of_blanks_is_filled(w):
    w.b.op.s.upsert_pipe("p2", stage="in_conversation", reason="  ", person_id="p2_ops")
    w.b.mirror.sync(w.b.op)
    w.b.ledger.run_due()
    assert w.world.lead["p2"]["reason"].startswith("now: ")


def test_the_health_page_says_that_something_is_being_worked_on(w):
    assert w.app.health()["at_work"] is False
    with w.app.process_lock:
        assert w.app.health()["at_work"] is True
