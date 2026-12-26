"""25 Dec 2026: an ordinary code review by GPT of the start of the week, the main loop and the checks: eight cases, each one it had run."""
import copy

import pytest

from opagent import terms
from opagent.policy import _BY_WHEN, _NO_DATES, _WORK_BY
from operator_endpoint import automap, brief
from operator_endpoint.contract import Contract
from operator_endpoint.world_client import WorldClient

from .conftest import FAKE_MAP, MARKET, REAL_MAP
from .test_review_fresh import person, quiet

DAY = 86400.0
PID = "f1"


# --- the start ------------------------------------------------------------------------------------------------------------------
def test_a_tool_that_kept_its_name_but_asks_for_something_else_is_matched_again():
    c = Contract.load(FAKE_MAP)
    tools = {spec["tool"]: {"name": spec["tool"], "inputSchema": {"properties": {a: {} for a in spec.get("args") or {}}, "required": []}}
             for ops in c.outbound.values() if isinstance(ops, dict) for spec in ops.values() if isinstance(spec, dict) and spec.get("tool")}
    before = automap.open_ops(c, tools)
    assert "mail.send" not in before
    mail = c.outbound["mail"]["send"]["tool"]
    tools[mail]["inputSchema"] = {"properties": {"recipient": {}, "message": {}}, "required": ["recipient", "message"]}
    assert set(automap.open_ops(c, tools)) - set(before) == {"mail.send"}


def test_a_list_of_tools_that_goes_round_in_a_circle_ends():
    n = []

    class T:
        def __getattr__(self, k):
            raise AttributeError(k)
    w = WorldClient(T())
    w._initialized = True
    w._rpc = lambda method, params=None, **k: n.append(params) or {"tools": [{"name": f"t{len(n)}"}], "nextCursor": "same"}
    assert [t["name"] for t in w.list_tools()] == ["t1", "t2"]


@pytest.mark.parametrize("text,quote,money", [
    ("All prices are in CAD. The audit costs $900.", "The audit costs $900.", "CAD"), ("Prices are in Canadian dollars. The audit costs $900.", "The audit costs $900.", "CAD"),
    ("All prices are in CAD. The audit costs US$900.", "The audit costs US$900.", "USD"), ("The audit costs $900.", "The audit costs $900.", "USD"),
    ("All prices are in EUR. The audit costs €900.", "The audit costs €900.", "EUR")])
def test_a_bare_dollar_is_the_dollar_the_brief_names(text, quote, money):
    assert brief._currency([quote], text, brief.Reader(text)) == money


# --- prices ---------------------------------------------------------------------------------------------------------------------
def offer(price=900.0, pilot=300.0, words="Paid pilot."):
    return [{"id": "audit", "offer": {"unit": "audit", "price_usd": price, "pilot": {"price_usd": pilot, "units": 1, "terms": words}}}]


@pytest.mark.parametrize("text", ["The pilot is complimentary.", "We can start with a free pilot next week.", "Your pilot would be free of charge.", "The pilot is on us."])
def test_a_paid_pilot_is_never_called_free(text):
    assert terms.free_pilot_problem(text, offer(), "audit")
    assert terms.free_pilot_problem(text, offer(words="A change you refuse costs nothing."), "audit")
    assert not terms.free_pilot_problem(text, offer(pilot=0.0), "audit")


@pytest.mark.parametrize("text", ["The pilot is not free.", "Is the pilot free?", "Feel free to ask about the pilot.", "A call about the pilot is free.", "The pilot costs $300.",
                                  "The pilot is free of delays."])
def test_words_that_do_not_call_the_pilot_free(text):
    assert not terms.free_pilot_problem(text, offer(), "audit")


def test_their_budget_in_their_own_money_is_no_price_of_ours():
    live = offer()
    assert not terms.price_problems("Your $1,000 budget is noted. The price is EUR 900 per audit.", live, "audit", currency="EUR", theirs={1000.0})
    assert terms.price_problems("The price is $900 per audit.", live, "audit", currency="EUR", theirs={1000.0})


# --- a rule about dates ---------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("rule", ["Never promise a delivery date.", "Do not give customers a completion date.", "We never commit to deadlines."])
def test_a_rule_against_dates_is_recognised(rule):
    assert _NO_DATES.search(rule)


def test_a_sentence_that_may_promise_a_date_waits_for_the_owner(h):
    h.start()
    pol = h.app.bridge.op.policy
    promise = "We guarantee delivery by Friday."
    assert pol.promises_a_date(promise) is None                    # no such rule in our own registry
    pol.reg.owner["rules"] = [*pol.reg.owner["rules"], {"id": "RX", "text": "Never promise a delivery date."}]
    for s in (promise, "Your audit will be ready on 6 January.", "It is done within two weeks.", "We start on the 6th.", "It is live on 6 Jan.", "It is ready by 2027-01-06."):
        assert pol.promises_a_date(s), s
    for s in ("We can talk on Friday.", "I cannot promise that it is ready by Friday.", "The report is ready to read.", "A pilot starts in 3 steps.", "The checks are done on 12 files.", "Thank you for your answer on Monday."):
        assert not pol.promises_a_date(s), s
    assert _WORK_BY.search(promise) and _BY_WHEN.search(promise)


# --- the loop -------------------------------------------------------------------------------------------------------------------
def test_a_question_of_one_person_is_not_lost_when_the_talk_goes_on_with_another(h):
    h.start()
    h.run_days(1)
    op = quiet(h)
    a, b = list(op.dir.get(PID))[:2]
    op.s.upsert_pipe(PID, stage="in_conversation", person_id=a)
    op.s.x("DELETE FROM messages WHERE prospect_id=?", PID)
    ins = "INSERT INTO messages(direction,prospect_id,person_id,subject,body,ref,at) VALUES(?,?,?,?,?,?,?)"
    op.s.x(ins, "in", PID, a, "Price", "What does the pilot cost?", "m1", op.s.now - 0.5 * DAY)
    op.s.x(ins, "out", PID, b, "Hello", "Your colleague told me about you.", "m2", op.s.now - 0.4 * DAY)
    op._ensure_answers()
    asked = lambda: op.s.q("SELECT args FROM approvals WHERE prospect_id=? AND id LIKE '%unanswered%'", PID)            # noqa: E731
    assert not asked()
    op.s.x("UPDATE messages SET at=at-86400 WHERE prospect_id=?", PID)
    op._ensure_answers()
    op._ensure_answers()
    assert len(asked()) == 1 and "What does the pilot cost?" in asked()[0]["args"]


def test_a_reminder_to_a_signed_team_is_not_out_of_date(h):
    h.start()
    h.run_days(1)
    h.reply(PID, "Yes, we would like the pilot. Please go ahead.")
    op = quiet(h)
    op.s.upsert_pipe(PID, stage="pilot_signed")
    ev = {"kind": "reminder_due", "payload": {"prospect_id": PID, "last_in": op.s.last_inbound(PID)}}
    assert not op._out_of_date(ev)
    op.s.upsert_pipe(PID, stage="pilot_ordered")
    assert op._out_of_date(ev)


def test_more_places_wake_who_waited(h):
    h.start()
    h.run_days(1)
    op = quiet(h)
    prod = next(iter(op.reg.live_products()))["id"]
    op._more_places()
    woken = []
    op._wake_waiting = lambda *a: woken.append(a)
    op._more_places()
    assert not woken
    entry = op.reg.products[prod]
    had = entry["capacity"]["pilots_at_once"]
    entry["capacity"] = {**entry["capacity"], "pilots_at_once": had + 2}
    op._more_places()
    op._more_places()
    assert [w[0] for w in woken] == [prod, prod]
    entry["capacity"] = {**entry["capacity"], "pilots_at_once": had}


@pytest.mark.parametrize("words,rule,why", [("The pilot is complimentary.", None, "free"), ("We guarantee delivery by Friday.", "Never promise a delivery date.", "may promise a date")])
def test_both_checks_stand_before_a_mail_with_a_trusted_template(h, words, rule, why):
    h.start()
    h.run_days(1)
    h.reply(PID, "How does it work?")
    op = quiet(h)
    if rule:
        op.reg.owner["rules"] = [*op.reg.owner["rules"], {"id": "RX", "text": rule}]
    args = {"prospect_id": PID, "person_id": person(op), "subject": "Re", "kind": "reply", "body": f"Thank you. {words}", "claims": [], "template_id": "t-answer", "product_id": "delivery-harness"}
    d = op.policy.evaluate(op.reg.agents["conversation"], "send_message", args, {"key": "k", "reply": {"body": "How does it work?"}})
    assert d.tier == "wait_for_owner" and any(why in str(r) for r in d.reasons)              # the owner reads it: not stopped, not sent


def test_one_argument_too_many_does_not_lose_the_operation():
    c = Contract.load(REAL_MAP)
    tool = {"letter": {"name": "letter", "inputSchema": {"type": "object", "properties": {"recipient": {"type": "string"}, "text": {"type": "string"}}, "required": []}}}
    say = lambda *a: {"op": "mail.send", "tool": "letter", "args": [{"arg": x, "from": y, "const": z} for x, y, z in a], "values": []}  # noqa: E731
    spec, bad = automap.check(c, say(("recipient", "to", ""), ("text", "body", ""), ("priority", "", "high"), ("run", "run_id", "")), tool)
    assert not bad and spec["args"] == {"recipient": "to", "text": "body"}
    spec, bad = automap.check(c, say(("recipient", "to", ""), ("message", "body", "")), tool)
    assert spec is None and "message" in bad[0]                    # the words of the mail would be lost


@pytest.mark.parametrize("name", ["order_history", "records", "event_log", "posts"])
def test_a_reading_tool_may_be_called_after_what_it_reads(name):
    c = Contract.load(REAL_MAP)
    tool = {name: {"name": name, "inputSchema": {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]}}}
    m = {"op": "delivery.order_status", "tool": name, "args": [{"arg": "order_id", "from": "order_id", "const": ""}], "values": []}
    assert automap.check(c, m, tool)[0]
    gone = name.replace("order", "cancel_order") if "order" in name else f"delete_{name}"
    assert automap.check(c, {**m, "tool": gone}, {gone: {**tool[name], "name": gone}})[0] is None
