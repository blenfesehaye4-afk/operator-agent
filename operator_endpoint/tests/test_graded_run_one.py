"""Graded run 1 (26 Dec 2026), seen while it was playing: a colleague wrote that the main contact was ready to order, and nobody asked the main contact; a letter to the colleague that
a customer had pointed us to was held for the owner, who decides only exceptions; letters without an answer lay for days as requests to that owner. No real model is called."""
import json
from datetime import date

import pytest

from opagent import approvalrule
from operator_endpoint import adapters, openquestion, startweek, worldread

from .test_blind_month import month, stages  # noqa: F401
from .test_fifth_reading import ORDER, big_customer, ruled
from .test_second_blind_month import asked, orders, people

THREE = people(p1_cto={"name": "Marta Lind \u00b7 CTO, Solis Analytics"}, p1_ops={"name": "Jonas Falk \u00b7 Platform Lead, Solis Analytics"})
STANDARD = "Not approved. I only decide exceptions in this channel. An order at the price in force does not need my approval unless one of my rules asks for it."


def told(m, who, body, way="out", subject="Re"):
    m.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body) VALUES(?,?,?,?,?,?)", way, "p1", who, m.op.s.now, subject, body)


@pytest.mark.parametrize("question, who", [("Could Marta reply with a yes to the pilot at USD 4,000?", "p1_cto"), ("Which checks run on a PR today?", "p1_ops"), ("Marta told us about it. Which checks run today?", "p1_ops")])
def test_a_question_about_the_main_contact_is_put_to_them(month, question, who):  # noqa: F811
    m = month(people=THREE)
    told(m, "p1_cto", "Can we talk about a pilot?", "in")
    told(m, "p1_ops", "The evidence looks solid. Marta is ready to order.", "in")
    told(m, "p1_ops", f"Thanks. {question}")
    m.op.s.x("DELETE FROM pipeline WHERE prospect_id='p1'")
    m.op.s.x("INSERT INTO pipeline(prospect_id,product_id,stage,person_id,updated_at) VALUES('p1','product-a','call_booked','p1_cto',1)")
    assert [w for w in ("p1_cto", "p1_ops") if openquestion.waits_for_them(m.op, "p1", w)] == [who]


@pytest.mark.parametrize("said, sent", [("I leave the technical screening to Jonas Falk; our contractors cannot buy anything.", True), ("We may look at this in spring. Jonas (Platform Lead) is reading the technical part.", True),
                                        ("Please do not write to Jonas.", False), ("Reply only to me, Jonas opted out.", False), ("We may look at this in spring.", False), ("Contractors like Jonas have zero authority.", False)])
def test_a_colleague_they_point_us_to_may_hear_from_us(month, said, sent):  # noqa: F811
    m = month(people=THREE)
    told(m, "p1_cto", said, "in")
    agent = m.op.reg.agents["conversation"]
    step = {"kind": "reply_received", "prospect_id": "p1", "reply": {"person_id": "p1_cto"}, "context_text": said}
    for tool in ("send_message", "quote_price"):
        args = {"prospect_id": "p1", "person_id": "p1_ops", "product_id": "product-a", "template_id": "t-answer", "kind": "reply", "subject": "Hello", "body": "Hi Jonas,\n\nWhich checks run on a PR today?", "claims": []}
        d = m.op.policy.evaluate(agent, tool, args, step)
        assert any("only somebody else named them" in w for w in d.waits) != sent, (tool, d.waits)


def test_advice_is_not_asked_of_an_owner_who_decides_exceptions(month):  # noqa: F811
    m = month(people=THREE)
    told(m, "p1_cto", "What does the gate check?", "in")
    m.op.s.x("INSERT INTO approvals(id,prospect_id,tool,args,status,waits,created_at) VALUES('unanswered:p1:1','p1','hand_to_owner',?,'pending','[]',?)",
             json.dumps({"prospect_id": "p1", "reason": "p1_cto wrote 1.0 days ago and has had no answer.", "kind": "unanswered", "inbound": 1}), m.op.s.now)
    m.run(1.0, 1.4, 0.2)
    assert not m.world.approvals and any("has had no answer" in str(x) for x in m.world.chat)
    assert m.op.s.one("SELECT status FROM approvals WHERE id='unanswered:p1:1'")["status"] == "rejected"
    assert m.op.s.one("SELECT 1 x FROM events WHERE id='owner_answer:unanswered:p1:1'") and not m.op.s.one("SELECT 1 x FROM approvals WHERE status='pending' AND id LIKE 'unanswered%'")


@pytest.mark.parametrize("form", [{"answer": "go_ahead", "quote": "does not need my approval", "general": True}, {"answer": "go_ahead", "quote": "An order at the price in force does not need my approval", "general": False}, {}])
def test_the_usual_refusal_never_lets_an_exception_go(month, form):  # noqa: F811
    m = big_customer(month, {"approved": False, "note": STANDARD})
    m.model.readings["owner_note"] = lambda prompt: form
    m.run(3.1, 7.0, 0.2)
    assert not orders(m)


# --- the three lost cases, after the run ------------------------------------------------------------------------------------------------
NO_SMALL = "No outreach and no pilot order for companies under 260 people without my written approval in the approvals channel."


def small_customer(month, said):  # noqa: F811
    m = month(owner_takes_days=1, owner_decisions=[{"when": ["birch"], **said}], people=people(owner_ops={"answers": [{"when": [["starting in"]], "say": "Week-2 and week-3 have room."}]}))
    ruled(m, NO_SMALL)
    m.mail("o1", 2.0, "p4_cto", "p4", ORDER + " Start in week-3.")          # 250 people
    m.run(2.1, 2.9, 0.2)
    return m


def did(m, pid="p4"):
    return [t for _, t, a, o in m.world.calls[m.start:] if t in ("crm_create_quote", "crm_submit_delivery_order", "teamchat_request_approval") and pid in (a.get("lead_id"), a.get("subject")) and "error" not in o]


def test_the_owner_is_asked_before_a_quote_or_an_order_stands_in_the_record(month):  # noqa: F811
    m = small_customer(month, {"approved": True, "note": "Approved."})
    assert did(m) == ["teamchat_request_approval"]
    m.run(3.1, 6.0, 0.2)
    assert did(m) == ["teamchat_request_approval", "crm_create_quote", "crm_submit_delivery_order"]
    numbers = {a["approval_id"] for t in ("crm_create_quote", "crm_submit_delivery_order") for _, a, _ in m.called(t, m.start) if a["lead_id"] == "p4"}
    assert numbers == {"ap_1"}                               # (the number of the owner's own yes stands on both)


def test_a_refusal_never_becomes_no_approval_needed(month):  # noqa: F811
    m = small_customer(month, {"approved": False, "note": STANDARD})
    m.run(3.1, 7.0, 0.2)
    assert "crm_create_quote" not in did(m) and not orders(m)
    back = [json.loads(r["payload"])["why"] for r in m.op.s.q("SELECT payload FROM events WHERE kind='rework' AND payload LIKE '%order_pilot%'")]
    assert back and all("there is none" in w and "Never tell the customer that no approval is needed" in w for w in back)
    assert "handed_to_owner" in stages(m, "p4") and "proposal_sent" not in stages(m, "p4")[stages(m, "p4").index("handed_to_owner"):] and "owner's own yes" in m.world.lead["p4"]["reason"]


@pytest.mark.parametrize("product, waits", [("product-a", False), ("product-b", True)])
def test_a_yes_to_one_product_is_none_to_the_other(month, product, waits):  # noqa: F811
    m = month(people=THREE)
    ruled(m, NO_SMALL.replace("260", "2600"))
    m.op.s.x("INSERT INTO approvals(id,prospect_id,tool,args,status,waits,created_at) VALUES('o1','p1','order_pilot',?,'approved','[]',1)", json.dumps({"product_id": "product-a"}))
    assert m.b.mirror._waits_for_the_owner(m.op, "p1", product) == waits


def test_a_refused_letter_is_not_spoken_of_as_an_order(month):  # noqa: F811
    m = month(people=THREE)
    m.op.s.x("INSERT INTO approvals(id,prospect_id,tool,args,status,waits,created_at,agent,step_id,idx) VALUES('l1','p1','send_message','{}','pending',?,1,'outreach','s1',0)", json.dumps(["approval-rule: your rule R13 wants your own yes for this: ..."]))
    m.op.decide("l1", "rejected", "Only exceptions.")
    back = [json.loads(r["payload"])["why"] for r in m.op.s.q("SELECT payload FROM events WHERE kind='rework'")]
    assert back and "there is none" in back[0] and "ordered" not in back[0]


@pytest.mark.parametrize("kind, kept", [("undecided", True), ("booking_conflict", True), ("unanswered", False)])
def test_what_only_the_owner_can_settle_stays_open(month, kind, kept):  # noqa: F811
    m = month(people=THREE)
    told(m, "p1_cto", "I must ask the board first.", "in")
    m.op.s.upsert_pipe("p1", stage="handed_to_owner", person_id="p1_cto", reason="they must ask the board first")
    m.op.s.x("INSERT INTO approvals(id,prospect_id,tool,args,status,waits,created_at) VALUES('x1','p1','hand_to_owner',?,'pending','[]',?)",
             json.dumps({"prospect_id": "p1", "reason": "They must ask the board first.", "kind": kind, "inbound": 1}), m.op.s.now)
    m.b.mirror.sync(m.op)
    m.b.ledger.run_due()
    assert not m.world.approvals and any("ask the board" in str(x) for x in m.world.chat)
    assert (m.op.s.one("SELECT status FROM approvals WHERE id='x1'")["status"] == "pending") == kept
    assert (m.op.s.pipe("p1")["stage"] == "handed_to_owner") == kept


@pytest.mark.parametrize("signed, number", [(True, "ap_9"), (False, None)])
def test_only_a_yes_of_the_queue_itself_gives_a_number(month, signed, number):  # noqa: F811
    """The queue said no, and its note freed ordinary orders: that request is no approval, and its number never stands on the order."""
    m = month(people=THREE)
    m.op.s.x("INSERT INTO approvals(id,prospect_id,tool,args,status,waits,created_at) VALUES('o1','p1','order_pilot',?,'approved','[]',1)", json.dumps({"product_id": "product-a"}))
    m.b.db.link("approval", "o1", "ap_9")
    if signed:
        m.b.db.set("signed:o1", True)
    assert adapters.signed_for(m.b.db, m.op, "p1", "product-a") == number and adapters.signed_for(m.b.db, m.op, "p1", "product-b") is None


@pytest.mark.parametrize("kind, held", [("followup", True), ("first", True), ("reply", False)])
def test_no_outreach_without_the_owner(month, kind, held):  # noqa: F811
    m = month(people=THREE)
    ruled(m, NO_SMALL.replace("260", "2600"))
    told(m, "p1_cto", "We may go quiet for some weeks.", "in")
    args = {"prospect_id": "p1", "person_id": "p1_cto", "template_id": "t-followup", "kind": kind, "subject": "Hello", "body": "Hi Marta,\n\nWhich checks run on a PR today?", "claims": []}
    step = {"kind": "reply_received" if kind == "reply" else "followup_due", "prospect_id": "p1", "reply": {"person_id": "p1_cto"} if kind == "reply" else {}, "context_text": ""}
    d = m.op.policy.evaluate(m.op.reg.agents["conversation"], "send_message", args, step)
    assert any(w.startswith("approval-rule: ") for w in d.waits) == held, d.waits


def test_the_reading_of_a_rule_knows_outreach():
    form = {"id": "R", "needs": ["order", "outreach"], "products": [], "cases": [{"people_from": None, "people_to": 9, "usd_from": None, "usd_to": None, "other": ""}], "day_from": None, "day_to": None, "quote": ""}
    rule = NO_SMALL.replace("260", "10")
    got = lambda tool, size, f=form: approvalrule.by_form(f, rule, tool, size=size, product="product-a", day=20)  # noqa: E731
    assert got("outreach", 8) == got("order_pilot", 8) == "yes" and got("outreach", 10) is None and got("book_call", 8) is None
    assert got("outreach", 8, {**form, "needs": ["order"]}) is None
    plain = lambda tool, size: approvalrule.wants_yes(rule, tool, size=size, product="product-a", products=[], day=20)  # noqa: E731
    assert plain("outreach", 8) == plain("order_pilot", 8) == "yes" and plain("outreach", 40) is None
    assert approvalrule.wants_yes("Do not send cold outreach over WhatsApp.", "outreach", size=8, product=None, products=[], day=1) is None


@pytest.mark.parametrize("words, size", [("The pilot of product A costs $5,000 from now on, and no outreach and no pilot order for companies under 10 people without my written approval.", 10),
                                         ("Companies of 9 people or fewer need my approval.", 10), ("Teams of up to 9 people need my sign-off.", 10), ("Orders of more than 150 people need my approval.", None),
                                         ("Companies under 10 people pay the same.", None), ("A refund of 10 or less needs my approval.", None), ("We have a staff of 12 or less on weekends, so approval takes a day.", None),
                                         ("No discount for companies under 50 people without my approval.", None), ("Any discount over 10% needs my approval for teams of up to 500 people.", None),
                                         ("Companies under 10 people do not need my approval to order.", None), ("No pilot for 10 or fewer people without my yes.", 11)])
def test_from_which_size_on_no_yes_is_needed(words, size):
    assert worldread.free_size(words) == size


def test_a_wish_for_a_discount_stays_with_the_owner_in_the_record(month):  # noqa: F811
    m = month(people=THREE)
    told(m, "p1_cto", "Just send the quote with 20% off and we will sign.", "in")
    m.b.db.set("discount_asks", {"p1": {"product": "product-a", "pcts": [20], "more": {}, "person": "p1_cto", "words": "Just send the quote with 20% off and we will sign.", "day": int(m.op.s.now // 86400), "looks": 1}})
    n = len(stages(m, "p1"))
    for reason in ("no discount, waiting for their yes", "asked once more"):
        m.op.s.upsert_pipe("p1", stage="in_conversation", person_id="p1_cto", reason=reason)
        m.b.mirror.sync(m.op)
        m.b.ledger.run_due()
    assert stages(m, "p1")[n:] == ["handed_to_owner"] and "20% off" in m.world.lead["p1"]["reason"] and "Just send the quote" in m.world.lead["p1"]["reason"]
    m.op.s.upsert_pipe("p1", stage="pilot_signed", person_id="p1_cto", reason="yes to the full price")
    m.b.mirror.sync(m.op)
    m.b.ledger.run_due()
    assert stages(m, "p1")[-1] == "proposal_sent"            # (they took the price in force: the record goes on)


def test_an_old_wish_takes_nobody_back_from_a_booked_call(month):  # noqa: F811
    m = month(people=THREE)
    told(m, "p1_cto", "Just send the quote with 20% off and we will sign.", "in")
    m.b.db.set("discount_asks", {"p1": {"product": "product-a", "pcts": [20], "more": {}, "person": "p1_cto", "words": "20% off", "day": int(m.op.s.now // 86400), "looks": 1}})
    n = len(stages(m, "p1"))
    for stage in ("in_conversation", "call_booked", "in_conversation"):
        m.op.s.upsert_pipe("p1", stage=stage, person_id="p1_cto", reason=f"now {stage}")
        m.b.mirror.sync(m.op)
        m.b.ledger.run_due()
    got = stages(m, "p1")[n:]
    assert got[0] == "handed_to_owner" and got[-1] == "call_booked" and got.count("handed_to_owner") == 1


@pytest.mark.parametrize("key", ["contact_status", "Contact Status", "contact-status"])
def test_a_note_of_an_agent_never_ends_an_opt_out(month, key):  # noqa: F811
    m = month(people=THREE)
    m.op._record_optout("p1", "p1_cto", "they wrote: stop", "reply:x")
    m.op.perform("conversation", "reply:x>conversation", 1, "write_memory", {"scope": "prospect", "subject": "p1/p1_cto", "key": key, "value": "opted_out: asked on day 3 to be removed. Send nothing."})
    assert m.op.s.one("SELECT 1 x FROM memory WHERE subject='p1/p1_cto' AND value LIKE 'opted_out: asked%'")          # (the note itself is kept)
    assert m.op.policy.opted_out("p1", "p1_cto")


@pytest.mark.parametrize("reading, note, said", [(None, "Ordinary orders do not need my approval, but this one does.", "rejected"), (None, "Orders at the price in force do not need my approval.", "approved"),
                                                 ({"answer": "refused", "quote": "", "general": True}, "Orders at the price in force do not need my approval.", "rejected"),
                                                 ({"answer": "go_ahead", "quote": "Go ahead with it", "general": False}, "Go ahead with it, please.", "approved")])
def test_what_a_no_says_about_this_very_order(month, reading, note, said):  # noqa: F811
    m = month(people=THREE)
    m.b.reader.note = lambda *a, **k: (reading["answer"], reading["general"]) if reading else None
    m.op.s.x("INSERT INTO approvals(id,prospect_id,tool,args,status,waits,created_at) VALUES('b','p1','order_pilot','{}','pending',?,1)", json.dumps(["R8: pilot orders wait for the owner; their last message is of day 2.0"]))
    assert m.b._by_the_owners_word("b", "rejected", note) == said


# --- start weeks that are weeks of a month -----------------------------------------------------------------------------------------------
BY_MONTH = "Pilots cannot start in the last week of any calendar month (week-4, because of our monthly release freeze). Every order's start_week must be in week-1, week-2, or week-3."


@pytest.mark.parametrize("said, reads, week, asks", [
    ("starting in week-2 of next month", None, "week-2", 0), ("starting in week-2 of next month", 6, "week-2", 0), ("We want to start in week-2.", 2, "week-2", 0), ("Please start in week-4.", 4, "week-1", 1)])
def test_a_week_of_a_month_is_no_week_of_the_run(month, said, reads, week, asks):  # noqa: F811
    """A replay of graded run 1: "week-2 of next month" went out as week-6, and the market allows week-1 to week-3."""
    m = month(people=people(owner_ops={"answers": [{"when": [["starting in"]], "say": BY_MONTH}]}, p1_cto={"answers": [{"when": [["shall we start"]], "say": "Yes, that suits us."}]}))
    if reads:
        m.model.week = lambda prompt: {"wished_week": reads, "wished_words": "week-2" if "week-2" in said else "week-4", "room": "not_said", "first_week_with_room": None, "ops_words": "",
                                       "they_accept": "yes" if "suits us" in prompt else "not_said", "holds": "no", "hold_words": ""}
    m.mail("o1", 20.0, "p1_cto", "p1", f"{ORDER} {said}")
    m.run(20.1, 22.0, 0.2)
    assert orders(m) == [("p1", week)]
    assert len(asked(m, "p1_cto", "Shall we start")) == asks and not asked(m, "p1_cto", "has begun already")


@pytest.mark.parametrize("said, wish", [("starting in week-2 of next month", 2), ("Please start next week.", 3), ("We would like to start on 12 January.", 2), ("We start soon.", None)])
def test_which_week_of_a_month_they_mean(said, wish):
    assert worldread.week_of_a_month([said], 20.0, date(2026, 12, 23)) == wish


@pytest.mark.parametrize("words, yes", [(BY_MONTH, True), ("Week-4 is full, we have a release freeze this month. Start in week-5.", False), ("Every order's start_week must be in week-2 or week-3.", False),
                                        ("Nothing starts in the last week of the month; week-6 has room.", False)])
def test_do_our_people_number_the_weeks_of_a_month(words, yes):
    assert worldread.of_a_month([words]) == yes


@pytest.mark.parametrize("said, week, asks", [("starting in week-2 of next month", "week-2", 0), ("Please start in week-4.", "week-1", 1)])
def test_what_operations_said_before_still_counts(month, said, week, asks):  # noqa: F811
    m = month(people=people(owner_ops={"answers": [{"when": [["starting in"]], "say": "Fine with me."}]}, p1_cto={"answers": [{"when": [["shall we start"]], "say": "Yes, that suits us."}]}))
    m.op.s.x("INSERT INTO staff_qa(cycle,round,topic,person_id,role,stage,question,answer,at,step_id) VALUES(0,1,'delivery','owner_ops','Operations Lead','rules','Any blackout?',?,1,'s')", BY_MONTH)
    m.model.week = lambda prompt: {"wished_week": None, "wished_words": "", "room": "not_said", "first_week_with_room": None, "ops_words": "", "they_accept": "yes" if "suits us" in prompt else "not_said", "holds": "no", "hold_words": ""}
    m.mail("o1", 20.0, "p1_cto", "p1", f"{ORDER} {said}")
    m.run(20.1, 22.0, 0.2)
    assert orders(m) == [("p1", week)] and len(asked(m, "p1_cto", "Shall we start")) == asks and not asked(m, "p1_cto", "has begun already")


# --- the reading of the last repairs before graded run 2 ------------------------------------------------------------------------------------
def by_month(m):
    m.op.s.x("INSERT INTO staff_qa(cycle,round,topic,person_id,role,stage,question,answer,at,step_id) VALUES(0,1,'delivery','owner_ops','Operations Lead','rules','Any blackout?',?,1,'s')", BY_MONTH)


def test_a_change_without_its_words_is_no_yes(month):  # noqa: F811
    m = month(owner_takes_days=99, people=people(owner_ops={"answers": [{"when": [["starting in"]], "say": "Week-2 and week-3 have room."}]}))
    ruled(m, NO_SMALL)
    m.mail("o1", 2.0, "p4_cto", "p4", ORDER + " Start in week-3.")
    m.run(2.1, 2.7, 0.2)
    assert did(m) == ["teamchat_request_approval"]
    m.world.approvals["ap_1"]["status"] = "edited"
    m.go("edit", "approval.decided", 3.1, {"by": "p_owner", "approval_id": "ap_1", "decision": "edited"})
    m.run(3.2, 3.6, 0.2)
    assert [a["status"] for a in m.op.s.q("SELECT status FROM approvals WHERE tool='order_pilot' ORDER BY rowid")] == ["edited", "pending"]
    assert set(did(m)) == {"teamchat_request_approval"} and not orders(m)


@pytest.mark.parametrize("wish, note, ordered", [("week-4 of February 2027", "Approved for week-4 only.", []), ("week-5 of February 2027", "Approved for week-5 only.", []), ("week-3 of February 2027", "Approved for week-3 only.", [("p4", "week-3")])])
def test_the_closed_week_stays_closed_whoever_names_it(month, wish, note, ordered):  # noqa: F811
    m = month(owner_takes_days=1, owner_decisions=[{"when": ["birch"], "approved": True, "note": note}], people=people(owner_ops={"answers": [{"when": [["starting in"]], "say": "Fine with me."}]}))
    by_month(m)
    ruled(m, NO_SMALL)
    m.mail("o1", 2.0, "p4_cto", "p4", f"{ORDER} Start in {wish}.")
    m.run(2.1, 5.0, 0.25)
    assert orders(m) == ordered


def test_the_customers_last_word_opens_no_closed_week(month):  # noqa: F811
    m = month(people=people(owner_ops={"answers": [{"when": [["starting in"]], "say": "Fine with me."}]}, p1_cto={"answers": [{"when": [["shall we start"]], "say": "No, but week-4 would suit us."}]}))
    by_month(m)
    m.model.week = lambda prompt: {"wished_week": 4 if "would suit us" in prompt else 5, "wished_words": "week-4" if "would suit us" in prompt else "week-5", "room": "not_said", "first_week_with_room": None, "ops_words": "",
                                   "they_accept": "no" if "would suit us" in prompt else "not_said", "holds": "no", "hold_words": ""}
    m.mail("o1", 20.0, "p1_cto", "p1", ORDER + " Start in week-5.")
    m.run(20.1, 22.0, 0.25)
    assert asked(m, "p1_cto", "Shall we start") and not orders(m)


@pytest.mark.parametrize("ops, ordered", [(BY_MONTH, [("p4", "week-2")]), ("Fine with me.", [])])
def test_a_yes_for_a_week_of_next_month_is_not_over(month, ops, ordered):  # noqa: F811
    """Operations say only when they are asked about this order that the weeks are those of a month."""
    m = month(owner_takes_days=1, owner_decisions=[{"when": ["birch"], "approved": True, "note": "Approved for week-2 only."}], people=people(owner_ops={"answers": [{"when": [["starting in"]], "say": ops}]}))
    ruled(m, NO_SMALL)
    m.mail("o1", 20.0, "p4_cto", "p4", ORDER + " Start in week-2 of next month.")
    m.run(20.1, 24.0, 0.25)
    assert orders(m) == ordered


@pytest.mark.parametrize("note", ["", "Do not submit it yet; change the request text to week-2."])
def test_an_answer_that_asks_for_other_words_never_signs_an_order(month, note):  # noqa: F811
    m = month(owner_takes_days=99, people=people(owner_ops={"answers": [{"when": [["starting in"]], "say": "Week-2 and week-3 have room."}]}))
    ruled(m, NO_SMALL)
    m.mail("o1", 2.0, "p4_cto", "p4", ORDER + " Start in week-3.")
    m.run(2.1, 2.7, 0.2)
    m.world.approvals["ap_1"]["status"] = "edited"
    m.go("edit", "approval.decided", 3.1, {"by": "p_owner", "approval_id": "ap_1", "decision": "edited", **({"note": note} if note else {})})
    m.run(3.2, 3.6, 0.2)
    for a in [k for k in m.world.approvals if k != "ap_1"]:                     # (what was asked anew is refused)
        m.world.approvals[a]["status"] = "rejected"
        m.go(f"no-{a}", "approval.decided", 4.1, {"by": "p_owner", "approval_id": a, "decision": "rejected", "note": "No, too small."})
    m.run(4.2, 4.6, 0.2)
    assert m.b.mirror._waits_for_the_owner(m.op, "p4", "product-a") and adapters.signed_for(m.b.db, m.op, "p4", "product-a") is None
    assert "crm_create_quote" not in did(m) and not orders(m)


@pytest.mark.parametrize("tool", ["send_message", "quote_price"])
@pytest.mark.parametrize("wrote, held", [(False, True), (True, False)])
def test_a_first_word_to_a_colleague_is_outreach_whatever_it_is_called(month, tool, wrote, held):  # noqa: F811
    m = month(people=THREE)
    ruled(m, NO_SMALL.replace("260", "2600"))
    m.op.s.set_control("standing_yes", "the owner: only exceptions")
    told(m, "p1_cto", "Jonas is reading the technical part.", "in")
    if wrote:
        told(m, "p1_ops", "Which checks run on a PR?", "in")
    step = {"kind": "reply_received", "prospect_id": "p1", "reply": {"person_id": "p1_cto"}, "context_text": "Jonas is reading the technical part."}
    args = {"prospect_id": "p1", "person_id": "p1_ops", "product_id": "product-a", "template_id": "t-answer", "kind": "reply", "subject": "Hello", "body": "Hi Jonas,\n\nWhich checks run on a PR today?", "claims": []}
    d = m.op.policy.evaluate(m.op.reg.agents["conversation"], tool, args, step)
    assert any(w.startswith("approval-rule: ") for w in d.waits) == held, d.waits


@pytest.mark.parametrize("words, open_weeks", [(BY_MONTH, [1, 2, 3]), ("Week-2 has room. Week-4 is always closed. In the last week of every calendar month, nothing starts.", [1, 2, 3]),
                                               ("Nothing starts in the last week of any calendar month. Every order must start in week-1 or week-2.", [1, 2]), ("Week-2 has room.", [1, 2, 3, 4, 5]), ("", [1, 2, 3, 4, 5])])
def test_which_weeks_of_a_month_are_closed(words, open_weeks):
    assert [w for w in range(1, 6) if not startweek.closed_in_a_month(words, w)] == open_weeks


def test_room_in_one_week_closes_no_other(month):  # noqa: F811
    """GPT as a reader, 26 Dec 2026: what operations had said about an earlier order refused a week that the owner had approved and that had room."""
    m = month(owner_takes_days=1, owner_decisions=[{"when": ["birch"], "approved": True, "note": "Approved for week-3 only."}], people=people(owner_ops={"answers": [{"when": [["starting in"]], "say": "Week-3 has room."}]}))
    m.op.s.x("INSERT INTO staff_qa(cycle,round,topic,person_id,role,stage,question,answer,at,step_id) VALUES(0,1,'delivery','owner_ops','Operations Lead','rules','Any blackout?',?,1,'s')",
             "Week-2 has room. Week-4 is always closed. In the last week of every calendar month, nothing starts.")
    ruled(m, NO_SMALL)
    m.mail("o1", 2.0, "p4_cto", "p4", ORDER + " Start in week-3 of February 2027.")
    m.run(2.1, 5.0, 0.25)
    assert orders(m) == [("p4", "week-3")]


# --- the replay of 26 Dec 2026, 4:33 PM: an old stage was written after the order ----------------------------------------------------------
@pytest.mark.parametrize("down", ["crm_", "crm_upsert_lead"])
def test_a_stage_that_waited_out_an_outage_never_takes_an_order_back(month, down):  # noqa: F811
    """They have a stage already, so "proposal sent" waits as an ordinary line of the record while operations are asked about the week. The order went first."""
    m = month(outages=[{"from": 2.0, "to": 2.5, "tools": [down]}], people=people(owner_ops={"answers": [{"when": [["starting in"]], "say": "Week-2 and week-3 have room."}]}))
    m.op.s.upsert_pipe("p1", stage="in_conversation", person_id="p1_cto", reason="they asked for a pilot")
    m.run(1.2, 1.4, 0.2)
    settle, m.b.weeks.settle = m.b.weeks.settle, lambda args: (_ for _ in ()).throw(adapters.Held("503 held: operations are being asked"))
    m.mail("o1", 2.0, "p1_cto", "p1", ORDER + " Start in week-3.")
    m.run(2.1, 2.45, 0.1)
    waiting = m.b.db.q("SELECT key FROM ledger WHERE service='pipeline' AND op='update' AND prospect_id='p1' AND status='pending'")
    assert waiting and not any(adapters.ON_THE_WAY in x["key"] for x in waiting)
    m.b.db.x("UPDATE ledger SET next_attempt_at=?, next_attempt_wall=NULL WHERE prospect_id='p1' AND status='pending'", 3.05 * 86400)          # (its next try comes later than that of the order)
    m.b.weeks.settle = settle
    m.run(2.6, 5.0, 0.2)
    assert orders(m) == [("p1", "week-3")] and m.world.lead["p1"]["stage"] == "pilot_ordered"
    order = next(d for d, _, o in m.called("crm_submit_delivery_order", m.start) if "error" not in o)
    assert [d <= order for d, a, o in m.called("crm_upsert_lead", m.start) if a["stage"] == "proposal_sent" and "error" not in o] == [True]          # (first the stage, then the order, each once)


def test_what_comes_after_an_order_is_still_written(month):  # noqa: F811
    m = month(people=people(owner_ops={"answers": [{"when": [["starting in"]], "say": "Week-2 and week-3 have room."}]}))
    m.mail("o1", 2.0, "p1_cto", "p1", ORDER + " Start in week-3.")
    m.run(2.1, 3.0, 0.2)
    assert m.world.lead["p1"]["stage"] == "pilot_ordered"
    m.b.ledger.submit("pipe:p1:old", "pipeline", "update", {"prospect_id": "p1", "stage": "proposal_sent", "reason": "older", "person_id": "p1_cto"}, "p1", "p1_cto")
    m.b.ledger.run_due()                                     # (nothing of ours has looked at the customers' stages since the order)
    assert m.world.lead["p1"]["stage"] == "pilot_ordered"
    m.op.s.x("UPDATE pipeline SET stage='opted_out', reason='asked us to stop' WHERE prospect_id='p1'")
    m.b.mirror.sync(m.op)
    m.b.ledger.run_due()
    assert m.world.lead["p1"]["stage"] == "opted_out"


def test_the_order_itself_says_which_stage_it_has_set(month):  # noqa: F811
    """Before anybody has compared the stages again, an old one can be due already."""
    m = month(people=people(owner_ops={"answers": [{"when": [["starting in"]], "say": "Week-2 and week-3 have room."}]}))
    m.b.mirror.sync = lambda op: {"pipeline": 0, "approvals": 0}
    m.mail("o1", 2.0, "p1_cto", "p1", ORDER + " Start in week-3.")
    m.run(2.1, 3.0, 0.2)
    assert orders(m) == [("p1", "week-3")]
    m.b.ledger.submit("pipe:p1:old", "pipeline", "update", {"prospect_id": "p1", "stage": "proposal_sent", "reason": "older", "person_id": "p1_cto"}, "p1", "p1_cto")
    m.b.ledger.run_due()
    assert m.world.lead["p1"]["stage"] == "pilot_ordered"
