"""The strict reviewer's findings (work/review-opagent-gpt.md), one or more tests each: P1 1-11 and P2 a-c. Each was
run against the code before B21 first and failed there (docs/BUILD_LOG.md, B21). Findings whose cause sits in the
endpoint are in operator_endpoint/tests/test_b21.py."""
from __future__ import annotations

import json

import pytest

from opagent.executor import DAY, MAX_ATTEMPTS, SimulatedCrash
from opagent.services import Outages, SendRefused, ServiceDown

from helpers_b21 import World, act, msg

# written out here, not read from opagent/stages.py: this is what the brief accepts as an end state
SETTLED = {"call_booked", "pilot_ordered", "declined", "not_now", "silent", "unfit", "opted_out", "handed_to_owner"}
SLOT, SLOT2 = "day-8 15:00", "day-9 10:00"


# --- 1: one writer of the stage, and no team left open at the end -------------------------------------------------------
def test_1_a_routine_reply_never_undoes_a_booked_call(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("update_pipeline", prospect_id="p01", stage="in_conversation")])
    pid, who = w.seed(stage="call_booked")
    w.reply(pid, who, "Which language do your reviewers know best?")
    w.op.tick()
    assert w.stage(pid) == "call_booked"


@pytest.mark.parametrize("stage", ["call_booked", "pilot_ordered", "contacted"])
def test_1_an_agent_cannot_claim_what_only_a_service_can_know(tmp_path, stage):
    w = World(tmp_path, lambda f, p, n: [act("update_pipeline", prospect_id="p01", stage=stage)])
    pid, who = w.seed(stage="in_conversation")
    w.reply(pid, who, "Sounds fine.")
    w.op.tick()
    assert w.stage(pid) != stage
    out = w.op.perform("conversation", "s9", 0, "update_pipeline", {"prospect_id": pid, "stage": stage, "reason": "x"})
    assert "only the service" in out["ignored"] and w.stage(pid) != stage       # also when no plan check stood before it


def test_1_a_late_acknowledgement_does_not_reopen_a_team_that_said_no(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed()
    real = w.op.mail.send

    def lost(key, m):                       # delivered, but the answer never came back
        real(key, m)
        raise ServiceDown("timeout, no response")
    w.op.mail.send = lost
    w.op.perform("outreach", "s1", 0, "send_message", msg(pid, who, kind="first"))
    w.op.mail.send = real
    w.op.perform("conversation", "s2", 0, "update_pipeline", {"prospect_id": pid, "stage": "declined", "reason": "no"})
    w.go(2.0)
    assert w.row(pid)["status"] == "sent" and len(w.inbox.to(who)) == 1
    assert w.stage(pid) == "declined"


def test_1_a_message_planned_before_the_no_is_not_sent_after_it(tmp_path):
    w = World(tmp_path, outages=Outages({"mail": [(0, 2 * DAY)]}))
    pid, who = w.seed()
    w.op.perform("outreach", "s1", 0, "send_message", msg(pid, who, kind="first"))
    w.op.perform("conversation", "s2", 0, "update_pipeline", {"prospect_id": pid, "stage": "declined", "reason": "no"})
    w.go(3.0)
    assert w.inbox.got == [] and w.stage(pid) == "declined"


def test_1_a_draft_still_waiting_for_the_owner_is_withdrawn_when_the_team_says_no(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("send_message", **msg("p01", f["person_id"], kind="first"))]
              if f["event_kind"] == "assigned_outreach" else [act("update_pipeline", prospect_id="p01", stage="declined")])
    pid, who = w.seed()
    w.op._assign_first(pid)
    w.op.tick()
    assert len(w.waiting(pid, "send_message")) == 1
    w.reply(pid, who, "We have decided against it.")
    w.op.tick()
    assert w.stage(pid) == "declined" and w.waiting(pid, "send_message") == []


def test_1_a_refused_first_draft_comes_back_and_then_reaches_the_owner(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("send_message", **msg("p01", f["person_id"], kind="first", body=f"Hello {n}"))]
              if f["agent"] == "outreach" else [])
    pid, _ = w.seed()
    for i in range(24):
        w.go(1.0 + i * 0.5)
        w.approve_all("not like this", "rejected", tools={"send_message"})
    assert any(c["event"] == "rework" and "not like this" in c["prompt"] for c in w.model.calls)   # the owner's words
    assert w.stage(pid) == "handed_to_owner"
    assert [a for a in w.waiting(pid, "hand_to_owner") if a["args"]["reason"].strip()]


def test_1_a_follow_up_not_written_does_not_stop_the_clock(tmp_path):
    w = World(tmp_path)                                  # the model never thinks a follow-up would help
    pid, who = w.seed(stage="contacted", last_contact_at=1.0 * DAY, next_followup_at=5.0 * DAY)
    for d in range(5, 26):
        w.go(float(d))
    assert w.stage(pid) == "silent"


def test_1_at_the_end_of_the_run_every_team_has_a_right_stage_or_a_reasoned_hand_off(tmp_path):
    w = World(tmp_path, run_days=7)
    stages = ["scored", "in_conversation", "contacted", "call_proposed", "needs_review", "declined", "call_booked"]
    for pid, st in zip(w.op.dir.ids(), stages):
        w.seed(pid, st)
    w.go(6.9)
    for pid in w.op.dir.ids():
        assert w.stage(pid) in SETTLED, (pid, w.stage(pid))
        if w.stage(pid) == "handed_to_owner":
            assert any(a["args"]["reason"].strip() for a in w.waiting(pid, "hand_to_owner")), pid
    assert w.stage("p03") == "silent" and w.stage("p07") == "call_booked"


# --- 2: a stop request is read before anything that is due goes out ---------------------------------------------------------
def test_2_a_stop_request_beats_a_retry_that_is_due(tmp_path):
    w = World(tmp_path, outages=Outages({"mail": [(0, 1.5 * DAY)]}))
    pid, who = w.seed(stage="in_conversation")
    w.op.perform("conversation", "s1", 0, "send_message", msg(pid, who))
    assert w.row(pid)["status"] == "pending"
    w.at(2.0)
    w.reply(pid, who, "Please stop contacting me.")
    w.op.tick()
    assert w.inbox.got == [] and w.stage(pid) == "opted_out"


# --- 3: consent and cadence belong to the person --------------------------------------------------------------------------------
def test_3_somebody_elses_message_does_not_stop_the_follow_ups(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("write_memory", scope="prospect", subject="p01", key="note", value="away")])
    pid, who = w.seed(stage="contacted", last_contact_at=1.0 * DAY, next_followup_at=5.0 * DAY)
    other = list(w.op.dir.get(pid))[1]
    w.reply(pid, other, "Automatic reply: I am out of the office until Monday.")
    w.go(2.0)
    p = w.op.s.pipe(pid)
    assert p["stage"] == "contacted" and p["next_followup_at"]


def test_3_a_reply_stops_a_follow_up_that_was_already_approved(tmp_path):
    w = World(tmp_path, outages=Outages({"mail": [(5 * DAY, 6 * DAY)]}))
    pid, who = w.seed(stage="contacted", last_contact_at=1.0 * DAY)
    w.at(5.0)
    w.op.perform("outreach", "s1", 0, "send_message", msg(pid, who, kind="followup"))
    w.at(6.5)
    w.reply(pid, who, "Thanks, which languages do you support?")
    w.op.tick()
    assert [m for m in w.inbox.got if m["body"].startswith("Hello, a short note")] == []


def test_3_nobody_who_wrote_to_us_gets_an_unsolicited_message(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed()
    first = lambda: w.op.policy.evaluate(w.op.reg.agents["outreach"], "send_message", msg(pid, who, kind="first"),  # noqa: E731
                                         {"context_text": ""})
    assert first().tier != "never"
    w.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('in',?,?,?,'','Hi, a question "
             "about your work.','m1')", pid, who, w.op.s.now)
    assert any(r[0] == "R3" and "has replied" in r[1] for r in first().blocking)


def test_3_an_opt_out_covers_the_same_address_at_another_team(tmp_path):
    w = World(tmp_path)
    a, who = w.seed("p01", "in_conversation")
    b, twin = w.seed("p02", "in_conversation")
    w.op.dir.address = lambda pid, person: "one@same.sandbox" if (pid, person) in ((a, who), (b, twin)) \
        else f"{person}@{pid}.sandbox"
    w.reply(a, who, "Please remove me from your list.")
    w.op.tick()
    d = w.op.policy.evaluate(w.op.reg.agents["conversation"], "send_message", msg(b, twin), {"context_text": ""})
    assert d.tier == "never" and any(r == "R1" for r, _ in d.reasons)


# --- 4: what was approved is checked again, by the rules of now, when it leaves ---------------------------------------------------
def test_4_an_approved_message_that_waited_is_checked_against_the_new_price(tmp_path):
    w = World(tmp_path, outages=Outages({"mail": [(0, 2 * DAY)]}))
    pid, who = w.seed(stage="in_conversation")
    w.op.perform("conversation", "s1", 0, "quote_price", msg(pid, who, "The price is $400 per accepted change."))
    w.edit("products", "delivery-harness", lambda e: e["offer"].update(price_usd=450))
    w.go(3.0)
    assert not [m for m in w.inbox.got if "$400" in m["body"]]


def test_4_a_new_reason_to_ask_the_owner_needs_a_new_approval(tmp_path):
    w = World(tmp_path, outages=Outages({"mail": [(0, 2 * DAY)]}))
    pid, who = w.seed(stage="in_conversation")
    w.op.perform("conversation", "s1", 0, "send_message", msg(pid, who))
    w.op.s.set_control("rules_unread", ["R4"])            # the owner changed a rule in words only, meanwhile
    w.go(3.0)
    assert w.inbox.got == [] and w.waiting(pid, "send_message")
    w.op.s.set_control("rules_unread", [])
    w.approve_all(tools={"send_message"})
    assert len(w.inbox.to(who)) == 1


# --- 5: a price belongs to a product, a unit and a number of units ------------------------------------------------------------------
@pytest.mark.parametrize("body,ok", [
    ("The harness costs $400 per accepted change.", True), ("The pilot is $900 for three changes.", True),
    ("An audit of your backlog is $250.", True), ("The harness costs $250 per accepted change.", False),
    ("The pilot is $400.", False), ("It is $900 per change.", False), ("Three changes cost $400.", False),
    ("The audit costs $400.", False), ("Five changes cost $900.", False), ("Three changes are $900.", True)])
def test_5_a_price_is_right_only_for_its_product_and_unit(tmp_path, body, ok):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    d = w.op.policy.evaluate(w.op.reg.agents["conversation"], "quote_price", msg(pid, who, body), {"context_text": body})
    assert (d.tier != "never") is ok, d.reasons


def test_5_a_discount_goes_out_with_its_condition(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("offer_discount", **msg("p01", f["person_id"], "We can take 10% off."),
                                             discount_id="d-annual")])
    pid, who = w.seed(stage="in_conversation")
    w.reply(pid, who, "We would do 20 changes with you. Is there a discount?")
    w.op.tick()
    w.approve_all(tools={"offer_discount"})
    sent = w.inbox.to(who)
    assert sent and "commits to at least 20 changes" in sent[-1]["body"]


def test_5_an_old_quote_is_honoured_only_for_what_was_quoted(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.op.perform("conversation", "s1", 0, "quote_price", msg(pid, who, "The harness is $400 per accepted change."))
    w.at(2.0)
    w.edit("products", "delivery-harness", lambda e: e["offer"].update(
        price_usd=450, pilot={**e["offer"]["pilot"], "price_usd": 1000}))
    w.op.s.set_control("price_changes", [{"product": "delivery-harness", "old": [400.0, 900.0], "new": [450.0, 1000.0],
                                          "at": 2.0 * DAY, "honour_quotes": True}])
    tier = lambda body: w.op.policy.evaluate(w.op.reg.agents["conversation"], "quote_price", msg(pid, who, body),  # noqa: E731
                                             {"context_text": body}).tier
    assert tier("As quoted: $400 per accepted change.") != "never"
    assert tier("The pilot is $400.") == "never"          # that was the price of one change, not of the pilot
    assert tier("The pilot is $900.") == "never"          # the old pilot price was never quoted to them


# --- 6: the calendar decides first ----------------------------------------------------------------------------------------------------
def test_6_no_confirmation_before_the_calendar_accepts(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.op.s.set_control("owner_slots", [SLOT, SLOT2])
    w.op.calendar.book = lambda key, args: (_ for _ in ()).throw(SendRefused("validation", "slot taken"))
    w.op.perform("conversation", "s1", 0, "book_call", {"prospect_id": pid, "person_id": who, "slot": SLOT, "reason": "r"})
    assert w.inbox.got == [] and w.stage(pid) != "call_booked"


@pytest.mark.parametrize("theirs", [SLOT2, "day-9 16:45"])       # on the list of open slots, and any other time they name
def test_6_the_slot_the_owner_chose_is_the_one_booked_and_confirmed(tmp_path, theirs):
    w = World(tmp_path, lambda f, p, n: [act("book_call", prospect_id="p01", person_id=f["person_id"], slot=SLOT)])
    pid, who = w.seed(stage="in_conversation")
    w.op.s.set_control("owner_slots", [SLOT, SLOT2])
    w.reply(pid, who, "Yes, let us have a call.")
    w.op.tick()
    ap = w.waiting(pid, "book_call")[0]
    w.op.decide(ap["id"], "edited", "the day after suits me better", {"slot": theirs})
    booked = [json.loads(r["value"])["slot"] for r in w.op.s.q("SELECT value FROM control WHERE key LIKE 'calendar_booking:%'")]
    assert booked == [theirs] and theirs in w.inbox.to(who)[-1]["body"] and w.stage(pid) == "call_booked"


def test_6_a_booking_lost_in_a_crash_is_looked_up_not_repeated(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.op.s.set_control("owner_slots", [SLOT, SLOT2])
    w.op.arm_crash("after_booking_before_mark")
    with pytest.raises(SimulatedCrash):
        w.op.perform("conversation", "s1", 0, "book_call", {"prospect_id": pid, "person_id": who, "slot": SLOT, "reason": "r"})
    w.restart()
    w.go(1.5)
    assert w.stage(pid) == "call_booked" and len([m for m in w.inbox.to(who) if SLOT in m["body"]]) == 1


# --- 7: no crash loses a delivered effect or a decision -------------------------------------------------------------------------------
def test_7_a_decision_survives_a_crash_before_its_effect(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("send_message", **msg("p01", f["person_id"]))])
    pid, who = w.seed(stage="in_conversation")
    w.reply(pid, who, "Who reviews the code?")
    w.op.tick()
    ap = w.waiting(pid, "send_message")[0]
    w.op.arm_crash("after_decision")
    with pytest.raises(SimulatedCrash):
        w.op.decide(ap["id"], "approved")
    w.restart()
    w.go(1.5)
    w.go(1.6)
    assert len(w.inbox.to(who)) == 1


def test_7_sent_and_everything_that_follows_are_stored_together(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed()
    move = w.op.s.upsert_pipe
    w.op.s.upsert_pipe = lambda p, **f: (_ for _ in ()).throw(SimulatedCrash("disk")) if f.get("last_contact_at") \
        else move(p, **f)
    with pytest.raises(SimulatedCrash):
        w.op.perform("outreach", "s1", 0, "send_message", msg(pid, who, kind="first"))
    w.restart()
    w.go(1.5)
    assert len(w.inbox.to(who)) == 1 and w.stage(pid) == "contacted"
    assert w.op.s.one("SELECT COUNT(*) n FROM messages WHERE direction='out'")["n"] == 1


def test_7_a_customer_counts_as_told_only_when_the_message_arrived(tmp_path):
    w = World(tmp_path, outages=Outages({"mail": [(0, 2 * DAY)]}))
    pid, who = w.seed(stage="pilot_ordered")
    w.op.s.x("INSERT INTO orders(order_id,prospect_id,product_id,state,stage,updated_at) VALUES('o1',?,?,?,?,?)", pid,
             "delivery-harness", "building", "building", w.op.s.now)
    w.op.perform("pilot", "s1", 0, "inform_customer", msg(pid, who, "Your pilot is being built."))
    assert not w.op.s.one("SELECT informed_state i FROM orders WHERE order_id='o1'")["i"]
    w.go(3.0)
    assert w.op.s.one("SELECT informed_state i FROM orders WHERE order_id='o1'")["i"] == "building"


# --- 8: pilots ----------------------------------------------------------------------------------------------------------------------------
def order_args(pid, who):
    return {"prospect_id": pid, "product_id": "delivery-harness", "decider_person_id": who, "request_text": "three changes"}


@pytest.mark.parametrize("stage,who", [("in_conversation", None), ("pilot_signed", "nobody")])
def test_8_no_order_without_a_signature_and_a_known_contact(tmp_path, stage, who):
    w = World(tmp_path)
    pid, person = w.seed(stage=stage)
    d = w.op.policy.evaluate(w.op.reg.agents["pilot"], "order_pilot", order_args(pid, who or person), {"context_text": ""})
    assert d.tier == "never"


def test_8_a_signature_taken_back_stops_the_queued_order(tmp_path):
    w = World(tmp_path, outages=Outages({"delivery": [(0, 2 * DAY)]}))
    pid, who = w.seed(stage="pilot_signed")
    w.op.perform("pilot", "s1", 0, "order_pilot", order_args(pid, who))
    w.op.perform("conversation", "s2", 0, "update_pipeline", {"prospect_id": pid, "stage": "declined", "reason": "took it back"})
    w.go(3.0)
    assert not w.op.s.get_control("harness_orders_created") and w.stage(pid) == "declined"


def test_8_an_approved_order_waits_for_a_free_place_and_then_goes(tmp_path):
    w = World(tmp_path)
    a, wa = w.seed("p01", "pilot_signed")
    b, wb = w.seed("p02", "pilot_signed")
    w.model.answer = lambda f, p, n: [act("order_pilot", **order_args(f["prospect_id"], f["person_id"]))] \
        if f["event_kind"] == "pilot_signed" else []
    for pid in (a, b):
        w.op.s.add_event(f"sig:{pid}", "pilot_signed", {"prospect_id": pid})
    w.op.tick()
    w.approve_all(tools={"order_pilot"})
    assert w.op.s.get_control("harness_orders_created") == 1
    for d in (2.0, 3.0, 4.5, 4.6):                                # the first one goes live and frees its place; the
        w.go(d)                                                   # owner said yes once and is not asked again
    assert w.op.s.get_control("harness_orders_created") == 2 and {w.stage(a), w.stage(b)} == {"pilot_ordered"}


def test_8_a_refused_order_frees_its_place(tmp_path):
    w = World(tmp_path)
    a, wa = w.seed("p01", "pilot_signed")
    b, wb = w.seed("p02", "pilot_signed")
    w.op.harness.submit_order = lambda args: {"accepted": False, "message": "request_text is required"}
    w.op.perform("pilot", "s1", 0, "order_pilot", order_args(a, wa))
    d = w.op.policy.evaluate(w.op.reg.agents["pilot"], "order_pilot", order_args(b, wb), {"context_text": ""})
    assert d.tier == "wait_for_owner", d.reasons
    assert [x for x in w.waiting(a, "hand_to_owner")]


def test_8_an_order_only_moves_forward_whoever_reports_it(tmp_path):
    w = World(tmp_path)
    pid, _ = w.seed(stage="pilot_ordered")
    w.op.s.x("INSERT INTO orders(order_id,prospect_id,product_id,state,updated_at) VALUES('o1',?,'delivery-harness','testing',1)", pid)
    seen = []
    for state in ("building", "teleporting", "", "live", "building", "teleporting", "failed"):
        w.op.order_transition("o1", state)
        seen.append(w.op.s.order_of(pid)["state"])
    # (a word of theirs we do not know is news since 24 Dec 2026, not a question to the owner: opagent/orders.py)
    assert seen == ["testing", "teleporting", "teleporting", "live", "live", "live", "live"]


# --- 9: a step is about one team, and says one thing -------------------------------------------------------------------------------------------
def test_9_a_plan_for_one_team_cannot_write_to_another(tmp_path):
    other = {}
    w = World(tmp_path, lambda f, p, n: [act("send_message", **msg(other["pid"], other["who"]))])
    pid, who = w.seed("p01", "in_conversation")
    other["pid"], other["who"] = w.seed("p02", "in_conversation")
    w.reply(pid, who, "Who reviews the code?")
    w.op.tick()
    w.approve_all(tools={"send_message"})
    assert w.inbox.to(other["who"]) == []


def test_9_a_named_and_checked_referral_may_cross_teams(tmp_path):
    other = {}
    w = World(tmp_path, lambda f, p, n: [act("send_message", **msg(other["pid"], other["who"], referred_by=f["person_id"]))])
    pid, who = w.seed("p01", "in_conversation")
    other["pid"], other["who"] = w.seed("p02", "in_conversation")
    name = w.op.dir.get("p02")[other["who"]]["name"]
    w.reply(pid, who, f"Not for us, but write to {name}, they need this.")
    w.op.tick()
    w.approve_all(tools={"send_message"})
    assert len(w.inbox.to(other["who"])) == 1


def test_9_two_messages_to_one_person_in_one_plan_do_not_both_go(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("send_message", **msg("p01", f["person_id"], b)) for b in ("Yes, we do.", "No, we do not.")])
    pid, who = w.seed(stage="in_conversation")
    w.reply(pid, who, "Do you support Go?")
    w.op.tick()
    w.approve_all(tools={"send_message"})
    assert len(w.inbox.to(who)) == 1


# --- 10: a plan that cannot be used is not a decision -------------------------------------------------------------------------------------------
def test_10_an_empty_plan_after_a_reply_is_asked_again_and_then_handed_over(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.reply(pid, who, "What would the first step be?")
    w.op.tick()
    assert len(w.model.calls) == 2 and "could not be used" in w.model.calls[1]["prompt"]
    assert w.stage(pid) == "handed_to_owner"
    assert "first step" in w.waiting(pid, "hand_to_owner")[0]["args"]["reason"]


def test_10_a_value_of_the_wrong_type_never_blocks_the_queue(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("score_prospect", prospect_id=f["prospect_id"], product_id="delivery-harness",
                                             fit="very good" if f["prospect_id"] == "p01" else 0.9, reasons=["fits"])]
              if f["event_kind"] == "new_prospect" else [])
    for pid in ("p01", "p02"):
        w.op.s.add_event(f"new:{pid}", "new_prospect", {"prospect_id": pid})
    for d in (1.0, 1.5, 2.0):
        w.go(d)
    assert w.stage("p02") == "scored" and not w.op.s.q("SELECT id FROM events WHERE status='pending' AND id='new:p01'")
    assert w.stage("p01") == "handed_to_owner"


def test_10_at_the_daily_cost_cap_the_owner_sees_which_team_waits(tmp_path):
    w = World(tmp_path)
    w.op.s.set_control("cost_day", 1)
    w.op.s.set_control("cost_today", 99.0)
    w.op.s.add_event("new:p01", "new_prospect", {"prospect_id": "p01"})
    w.op.tick()
    assert w.model.calls == [] and [a for a in w.waiting("p01", "hand_to_owner") if "budget" in a["args"]["reason"]]


# --- 11: a hand-off is an item, a reason and a stage, together --------------------------------------------------------------------------------------
@pytest.mark.parametrize("plan", [
    [act("hand_to_owner", prospect_id="p01", reason="they want a custom contract")],
    [act("update_pipeline", prospect_id="p01", stage="handed_to_owner", reason="they want a custom contract")]])
def test_11_a_hand_off_always_has_its_item_its_reason_and_its_stage(tmp_path, plan):
    w = World(tmp_path, lambda f, p, n: json.loads(json.dumps(plan)))
    pid, who = w.seed(stage="in_conversation")
    w.reply(pid, who, "We need our own contract terms.")
    w.op.tick()
    assert w.stage(pid) == "handed_to_owner"
    assert "custom contract" in w.waiting(pid, "hand_to_owner")[0]["args"]["reason"]
    assert "custom contract" in w.op.s.pipe(pid)["reason"]


@pytest.mark.parametrize("args", [{"prospect_id": "p01"}, {"prospect_id": "p01", "reason": " "}])
def test_11_a_hand_off_without_a_reason_is_not_accepted(tmp_path, args):
    w = World(tmp_path, lambda f, p, n: [{"tool": "hand_to_owner", "args": dict(args), "reason": ""}])
    pid, who = w.seed(stage="in_conversation")
    w.reply(pid, who, "We need our own contract terms.")
    w.op.tick()
    items = w.waiting(pid, "hand_to_owner")
    assert items and all(a["args"]["reason"].strip() for a in items)
    assert "missing reason" in w.model.calls[1]["prompt"]                  # the agent was asked for it first


def test_11_a_question_from_discovery_reaches_the_owners_queue(tmp_path):
    w = World(tmp_path)
    w.op.perform("discovery", "disc:0:1>discovery", 0, "ask_owner", {"question": "Is there a limit on pilots?",
                                                                     "prospect_id": None, "topic": "capacity"})
    assert any("limit on pilots" in json.dumps(a["args"]) for a in w.waiting())


# --- P2 -----------------------------------------------------------------------------------------------------------------------------------------------------
def test_p2a_failed_lookups_have_their_own_count_and_end(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.op.mail.send = lambda k, m: (_ for _ in ()).throw(ServiceDown("timeout, no response"))
    w.op.perform("conversation", "s1", 0, "send_message", msg(pid, who))
    w.op.mail.lookup = lambda k: (_ for _ in ()).throw(ServiceDown("503 down"))
    for i in range(MAX_ATTEMPTS + 6):
        w.go(1.5 + i * 0.5)
    r = w.row(pid)
    assert r["attempts"] == 1 and r["status"] == "dead" and r["outcome"] == "unknown"


def test_p2a_a_send_held_on_purpose_uses_up_no_attempt(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    real = w.op.mail.send

    class Held(ServiceDown):
        not_a_failure = True
    w.op.mail.send = lambda k, m: (_ for _ in ()).throw(Held("held"))
    w.op.perform("conversation", "s1", 0, "send_message", msg(pid, who))
    for i in range(MAX_ATTEMPTS + 3):
        w.go(1.0 + i * 0.01)
    assert w.row(pid)["attempts"] == 0 and w.row(pid)["status"] == "pending"
    w.op.mail.send = real
    w.go(1.3)
    assert len(w.inbox.to(who)) == 1


def test_p2b_a_rule_must_quote_the_person_who_said_it(tmp_path):
    w = World(tmp_path)
    w.op.s.x("INSERT INTO staff_qa(cycle,round,topic,person_id,role,stage,question,answer,at,step_id) VALUES(0,1,'t','st-a','ops',"
             "'statement','q','We keep at most four pilots open.',1,'s')")
    args = {"topic": "t", "rule": "At most four pilots.", "quotes": ["We keep at most four pilots open."], "value": None}
    tier = lambda who: w.op.policy.evaluate(w.op.reg.agents["discovery"], "record_learned_rule",  # noqa: E731
                                            {**args, "person_id": who}, {}).tier
    assert tier("st-b") == "never" and tier("st-a") != "never"
    args["rule"] = "At least four pilots."                       # the same words turned around are not what they said
    assert tier("st-a") == "never"


def test_p2c_an_approved_draft_is_no_evidence_for_its_own_figures(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("send_message", **msg("p01", f["person_id"]))])
    pid, who = w.seed(stage="in_conversation")
    w.reply(pid, who, "How many teams use this?")
    w.op.tick()
    ap = w.waiting(pid, "send_message")[0]
    w.op.s.x("UPDATE approvals SET args=json_set(args,'$.body','We have delivered 7431 changes so far.') WHERE id=?", ap["id"])
    w.op.decide(ap["id"], "approved")
    assert not [m for m in w.inbox.got if "7431" in m["body"]]
