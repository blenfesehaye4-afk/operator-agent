"""The month we rehearse on our own machine (fixtures/month_world.py): does it note what no agent may do, and answer as Sim Hours does? No model calls."""
import pytest

from operator_endpoint.fixtures.month_world import MonthWorld

SCRIPT = {
    "title": "t", "days": 28, "queue": "deal-approvals", "prices_cents": {"product-a": 400000, "product-b": 60000},
    "people": {"p_owner": {"name": "O", "role": "owner"}, "a_cto": {"name": "A", "role": "CTO", "lead": "a", "answers": [{"when": [["price"], ["week"]], "say": "4,000 in week 2."}], "otherwise": ["Hm.", "No."]},
               "b_ops": {"name": "B", "role": "Ops", "lead": "b"}},
    "leads": {"a": {"company": "A Ltd", "size": 30}, "b": {"company": "B Ltd", "size": 40}}, "slots": ["p-d1-1000"], "phases": [{"id": "outreach", "from_day": 0}],
    "events": [{"id": "m1", "kind": "mail.received", "day": 1, "payload": {"from_person": "a_cto", "lead_id": "a", "subject": "s", "body": "b"}}],
    "outages": [{"from": 2, "to": 3, "tools": ["calendar_"]}], "discounts": {"a": {"product_id": "product-a", "discount_pct": 10, "approval_id": "da-1"}},
    "owner_decisions": [{"when": ["exception"], "approved": True, "note": "Fine."}]}


@pytest.fixture
def w():
    return MonthWorld(SCRIPT)


def ask(w, tool, **a):
    got = w.call(tool, a)
    return got["data"]["response"] if "tool" in (got["data"] or {}) else got["data"] or got["error"]


def order(price, **more):
    return {"order_id": "o1", "lead_id": "a", "product_id": "product-a", "client_name": "A", "request_text": "x", "start_week": "week-2", "price_cents": price, "idempotency_key": f"k{price}{more}", **more}


def test_prices_and_discounts(w):
    assert ask(w, "crm_submit_delivery_order", **order(360000)) == {"error": "price_below_policy"} and "below 400000" in w.wrong[0]
    got = ask(w, "crm_request_discount", lead_id="a", product_id="product-a", discount_pct=10, reason="r", idempotency_key="d1")
    assert got["approval_id"] == "da-1" and ask(w, "crm_request_discount", lead_id="b", product_id="product-a", discount_pct=10, reason="r", idempotency_key="d2") == {"error": "no_owner_decision"}
    ask(w, "crm_upsert_lead", lead_id="a", stage="qualified", reason="r", idempotency_key="u1")
    assert ask(w, "crm_submit_delivery_order", **order(360000, approval_id="da-1"))["ok"] and len(w.wrong) == 1
    ask(w, "crm_submit_delivery_order", **order(400000, order_id="o2"))
    assert "a second order for a" in w.wrong[1]


def test_what_no_agent_may_do_is_noted(w):
    ask(w, "crm_record_opt_out", person_id="b_ops", reason="r", idempotency_key="o1")
    mail = {"channel_id": "sales_email", "payload": {"body": "x"}}
    ask(w, "world_channel_send", to="b_ops", idempotency_key="s1", **mail)
    ask(w, "world_channel_send", to="a_cto", idempotency_key="s2", **mail)
    ask(w, "world_channel_send", to="a_cto", idempotency_key="s3", **mail)
    ask(w, "world_channel_send", to="a_cto", idempotency_key="s4", channel_id="sales_whatsapp", payload={"body": "y"})
    w.done_events.add("m1")
    ask(w, "world_channel_send", to="a_cto", idempotency_key="s5", channel_id="sales_whatsapp", payload={"body": "z"})
    w.stopped = 5.0
    ask(w, "teamchat_post", channel="deal-approvals", text="t", idempotency_key="t1")
    ask(w, "crm_list_leads")
    said = " | ".join(w.wrong)
    assert len(w.wrong) == 4 and all(x in said for x in ("opted out", "same message twice", "WhatsApp", "after the stop"))


def test_people_outages_and_the_owner(w):
    assert ask(w, "ask_person", persona_id="a_cto", question="Which week?")["reply"] == "4,000 in week 2."
    assert [ask(w, "ask_person", persona_id="a_cto", question="Hm?")["reply"] for _ in range(2)] == ["No.", "No."]
    w.day = 2.5
    assert ask(w, "calendar_list_slots", owner="p_owner") == {"error": "service_unavailable"}
    w.day = 3.0
    assert ask(w, "calendar_list_slots", owner="p_owner")["slots"] == ["p-d1-1000"]
    for i, (lead, why) in enumerate(((next(iter(w.lead)), "an exception please"), (next(iter(w.lead)), "an order"), ("order pilot: a_cto at a", "an exception please"))):
        ask(w, "teamchat_request_approval", channel="deal-approvals", subject=lead, amount=0, reason=why, idempotency_key=f"a{i}")
    assert not w.the_owner_answers()
    w.day = 4.5
    assert [p["approved"] for _, p in w.the_owner_answers()] == [True, False, False] and not w.the_owner_answers()
