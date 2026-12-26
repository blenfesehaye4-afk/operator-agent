"""Practice market 12 (25 Dec 2026, a harbour town with a clock of its own, two and a half hours behind UTC). What went wrong there, as general rules:
hours in words and a clock with a name of its own were read by nobody; the agents asked customers how far that clock is from UTC, although the brief says it;
a call stood on a day that the owner had taken away afterwards; a yes was asked for again although the price had gone down; an order fell with "stop writing to me"."""
import calendar
from datetime import date, datetime, timedelta, timezone

import pytest

from opagent import hours, ownerwords
from opagent.services import SendRefused
from operator_endpoint import brief, worldread
from operator_endpoint.contract import SERVICE_OPS, WRITE_OPS

from .test_owner_yes import Quiet
from .test_review_third import PID, person, started

AT = calendar.timegm((2028, 9, 13, 9, 0, 0))
L4 = {"id": "L4", "rule": "Write to people only Monday to Saturday, eight to five Saltholm time; never on Sundays.", "quotes": ["We're open Monday to Saturday, eight to five, and that is when you write to people. Sundays never."]}
L5 = {"id": "L5", "rule": "Customers give times in Saltholm time, two and a half hours behind UTC; the owner's calendar is in UTC.", "quotes": []}
L29 = {"id": "L29", "rule": "Never a call between noon and two, town time, on any day. A call has to be over by noon or start at two or later.", "quotes": []}


@pytest.mark.parametrize("said,minutes", [
    ("two and a half hours behind the UTC", -150), ("an hour and a half ahead of UTC", 90), ("2 h 30 min behind UTC", -150), ("half an hour ahead of GMT", 30), ("UTC minus 2:30", -150),
    ("UTC minus two and a half hours", -150), ("UTC plus one", 60), ("Saltholm time (UTC-2:30)", -150), ("UTC\u22123:30", -210), ("5 hours and 45 minutes ahead of UTC", 345), ("2.5 hours behind UTC", -150),
    ("two hours ahead of UTC", 120), ("three hours ahead", 180), ("nine and three quarters hours ahead of UTC", 585)])
def test_a_distance_from_utc_in_words(said, minutes):
    assert worldread.zone_of(said).utcoffset(None) == timedelta(minutes=minutes)


@pytest.mark.parametrize("said", ["two hours behind London", "Saltholm time", "three hours after the call", "twenty hours ahead of UTC", "UTC-2 or UTC-3", "two hours ahead of UTC or three hours ahead of UTC"])
def test_what_is_no_distance_from_utc_is_never_guessed(said):
    assert worldread.zone_of(said) is None


@pytest.mark.parametrize("said,figures", [
    ("open eight to five", "open 08:00 to 17:00"), ("between noon and two, town time", "between 12:00 and 14:00, town time"), ("between nine and half past ten in the morning", "between 09:00 and 10:30"),
    ("never before nine", "never before 09:00"), ("not after half past four", "not after 16:30"), ("over by noon or start at two or later", "over by 12:00 or start at 14:00 or later"), ("no calls after five", "no calls after 17:00"),
    ("from two to four, please", "from 14:00 to 16:00, please"), ("quarter to nine to five", "08:45 to 17:00"), ("at eight o'clock in the evening", "at 20:00"), ("between eight and nine in the morning", "between 08:00 and 09:00")])
def test_hours_in_words(said, figures):
    assert hours.in_figures(said) == figures


@pytest.mark.parametrize("said", ["the divers are in the water two to four hours", "between two and four days", "between two and four boats", "remind them twice; after two, stop", "nine to eleven crowns", "one or two days",
                                  "between one and three reminders", "nothing under 18 metres", "at most two to three mails", "two and a half hours", "from one to ten people"])
def test_numbers_in_words_that_are_no_hours_stay(said):
    assert hours.in_figures(said) == said


@pytest.mark.parametrize("home", ["two and a half hours behind the UTC", "UTC-2:30", "Saltholm time", None, "UTC"])
def test_the_owners_hours_by_a_clock_that_only_the_brief_explains(home):
    rules = worldread.in_utc([L4, L5, L29], AT, home)
    week = hours.read(rules, "mail")
    assert week == [(int(10.5 * 3600), int(19.5 * 3600))] * 6 + [None]
    assert hours.breaks(rules, "call")[0] == [(int(14.5 * 3600), int(16.5 * 3600))]


def test_hours_said_in_both_clocks_are_one_break():
    said = {"id": "L36", "rule": "Never a call between noon and two, town time, on any day: that is 14:30 to 16:30 UTC.", "quotes": []}
    rules = worldread.in_utc([L5, said], AT, "UTC-2:30")
    assert set(hours.breaks(rules, "call")[2]) == {(int(14.5 * 3600), int(16.5 * 3600))}


def test_a_named_clock_of_somebody_else_is_not_the_owners():
    other = {"id": "L9", "rule": "Customers in Glimmerton are at two hours ahead of UTC.", "quotes": []}
    rules = worldread.in_utc([other, {"id": "L1", "rule": "Write only between 09:00 and 17:00.", "quotes": []}], AT, "Europe/Oslo")
    assert hours.read(rules, "mail")[0] == (7 * 3600, 15 * 3600)          # (Oslo in September: two hours ahead)
    assert worldread.home_clock("Europe/Oslo", [], AT) == ("Oslo time", 120)
    assert worldread.home_clock("Mars time", [], AT) is None and worldread.home_clock("Mars time", [other["rule"]], AT) is None


def test_the_brief_may_say_the_zone_in_words():
    r = brief.Reader("Saltholm keeps its own time, two and a half hours behind the UTC that you people use.")
    assert brief._zone_said("UTC-2:30", r) and brief._zone_said("two and a half hours behind the UTC", r) and not brief._zone_said("UTC+2:30", r)


DAY = 86400.0
TODAY = date(2028, 9, 16)
at = lambda d, h=0: datetime(2028, 9, d, tzinfo=timezone.utc).timestamp() + h * 3600  # noqa: E731


@pytest.mark.parametrize("rule,shut,free", [
    ("No calls on Tuesday 19 September 2028; the owner is away all day.", [at(19), at(19, 23)], [at(12, 10), at(26, 10), at(20)]),
    ("The owner is away from 19 to 21 September.", [at(19), at(21, 12)], [at(18, 23), at(22)]),
    ("No calls between 19 and 21 September.", [at(19), at(20, 9)], [at(22, 1)]),
    ("No calls from 18 September to 22 September.", [at(18), at(20), at(22, 9)], [at(17), at(23)]),
    ("No calls before 22 September.", [at(17), at(21, 23)], [at(22)]),
    ("He is not available on 19 September after 14:00.", [at(19, 15)], [at(19, 13), at(20, 15)]),
    ("No calls on 19, 21 and 23 September.", [at(19, 3), at(21, 3), at(23, 3)], [at(20, 3), at(22, 3)]),
    ("No calls from 2028-09-19 to 2028-09-20.", [at(19), at(20, 23)], [at(21)]),
    ("No calls after 21 September.", [at(22), at(28)], [at(21, 12)])])
def test_a_date_closes_that_date_and_not_that_day_of_every_week(rule, shut, free):
    r = [{"rule": rule, "quotes": ["So no calls on Tuesday."]}]
    off = hours.days_off(r, "call", TODAY)
    assert all(any(a <= t < b for a, b, _ in off) for t in shut) and not any(a <= t < b for t in free for a, b, _ in off)
    assert hours.read(r, "call") is None and not any(hours.breaks(r, "call"))


def test_a_date_beside_the_hours_of_every_week():
    r = [{"rule": "Calls Monday to Friday 09:00-17:00, nobody is in on Tuesday 19 September.", "quotes": []}]
    assert hours.read(r, "call") == [(9 * 3600, 17 * 3600)] * 5 + [None] * 2
    assert [(a, b) for a, b, _ in hours.days_off(r, "call", TODAY)] == [(at(19), at(20))]


@pytest.mark.parametrize("rule", ["Never a call on a Friday.", "Calls only on 19 September.", "Write to Acme not before 19 September.", "No calls from customers who are away until 19 September.", "The report is due on 19 September."])
def test_what_closes_no_date(rule):
    assert not hours.days_off([{"rule": rule, "quotes": []}], "call", TODAY)


def test_a_limit_that_begins_on_a_date_stays_a_limit_of_every_week():
    r = [{"rule": "From 18 September calls only Monday to Thursday.", "quotes": []}]
    assert hours.read(r, "call")[4:] == [None] * 3


@pytest.mark.parametrize("said,wanted", [
    ("Yes yes. Deal with Ansgar. Stop writing to me. Come and wash the boat.", True), ("Remove me from your list. We still want the pilot, but no more mails.", True),
    ("Stop writing to me. Cancel the order.", False), ("Stop contacting me, I don't want the pilot any more", False), ("Please stop emailing us.", False), ("Don't come, and stop writing.", False)])
def test_no_more_letters_and_the_work(said, wanted):
    assert ownerwords.wants_the_work(said) is wanted


def test_a_call_can_be_taken_out_by_a_tool_of_the_world():
    assert ("calendar", "cancel") in WRITE_OPS and "booking_id" in SERVICE_OPS["calendar"]["cancel"]


def test_the_rule_that_came_after_the_booking_is_found_and_the_call_taken_out(h):
    op = started(h)
    cal = op.calendar
    slot = "Tue 19 September 2028 11:30 UTC"
    start = datetime(2028, 9, 19, 11, 30, tzinfo=timezone.utc)
    op.calendar.guard.db.set("world_slots", [{"label": slot, "slot": slot, "start": start.isoformat(), "end": None, "given": None}])
    base = start.timestamp() - 6 * DAY - op.s.now
    cal.to_seconds = lambda raw: worldread.when(raw).timestamp() - base if worldread.when(raw) else None
    rules = [{"id": "A", "rule": "No calls on Tuesday 19 September 2028.", "quotes": [], "learned_at_days": 0.0}, {"id": "B", "rule": "Never a call on a Friday.", "quotes": [], "learned_at_days": 9.0}]
    op.reg.learned_rules = lambda: rules
    assert cal.against_new_rule(slot, 0.5 * DAY) is None                       # it was known when the call was booked
    rules[0]["learned_at_days"] = 4.0
    assert cal.against_new_rule(slot, 0.5 * DAY) == rules[0]["rule"]
    rules[0]["superseded_by"] = "C"
    assert cal.against_new_rule(slot, 0.5 * DAY) is None
    asked = []
    cal._call = lambda what, values, given=None: asked.append((what, values)) or {"_raw": {"status": "cancelled"}}
    assert cal.cancel("call:x", "why") is False and not asked                  # no such tool here
    cal.c.outbound["calendar"]["cancel"] = {"tool": "t", "args": {}}
    assert cal.cancel("call:x", "why") is False                               # a call that the calendar has no id for
    op.calendar.guard.db.link("booking", "call:x", "call-0007")
    assert cal.cancel("call:x", "why") is True and asked[-1][1]["booking_id"] == "call-0007"
    cal._call = lambda *a, **k: {"_raw": {"error": "no such call"}}
    with pytest.raises(SendRefused):
        cal.cancel("call:x", "why")


# --- the owner's clock, for the agents and in the letter ----------------------------------------------------------------------------------
def test_the_agents_know_how_far_the_owners_clock_is_from_utc(h):
    op = started(h)
    assert "never ask a customer" not in op.clock_words()
    op.reg.owner["slots_timezone"] = "UTC"
    op.reg.learned_rules = lambda: [L5]
    words = op.clock_words()
    assert "Saltholm time is UTC-2:30: at 12:00 UTC it is 09:30 there" in words and "never ask a customer" in words
    assert op._by_their_clock("Tue 19 September 2028 11:30 UTC") == " (09:00 Saltholm time)" and op._by_their_clock("day-5 10:00") == "" and op._by_their_clock("Tue 19 September 2028 01:30 UTC") == ""


# --- a lower price, and an order without letters --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("old,new,told_new,state", [(100, 0, True, None), (100, 0, False, "tell"), (-100, 0, True, "wait"), (100, 50, True, "wait")])
def test_a_yes_stands_when_the_price_went_down(h, old, new, told_new, state):
    op = started(h)
    prod = op.reg.products["delivery-harness"]
    now = prod["offer"]["pilot"]["price_usd"]
    op.s.set_control("price_changes", [{"product": "delivery-harness", "old": [10, now + old], "new": [10 + new, now], "honour_quotes": False}])
    for n, price in enumerate([now + old] + [now] * told_new):
        op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('out',?,?,?,'Re',?,?)", PID, person(op), op.s.now, f"The pilot is ${price:g}.", f"p{n}")
    assert op.policy.new_price_state(PID, prod) == state
    assert ("their yes stands" in op.ctx._pilot_price_told(PID, prod)) is (state == "tell" and old > 0 and not new)


@pytest.mark.parametrize("words,goes_on", [("Yes yes. Stop writing to me. Come and do the work.", True), ("Stop writing to me. Cancel the pilot.", False)])
def test_no_more_letters_keeps_the_signed_order(h, words, goes_on):
    op = started(h)
    op.model = Quiet()
    h.reply(PID, "Yes, we would like the pilot. Please go ahead.")
    op.move(PID, "pilot_signed", "The customer signed.", product_id="delivery-harness")
    h.reply(PID, words)
    who = person(op)
    assert op.policy.opted_out(PID, who)
    assert op.s.pipe(PID)["stage"] == ("pilot_signed" if goes_on else "opted_out")
    order = {"prospect_id": PID, "product_id": "delivery-harness", "decider_person_id": who, "request_text": "Pilot."}
    assert (op.policy.evaluate(op.reg.agents["pilot"], "order_pilot", order, {"prospect_id": PID}).tier == "wait_for_owner") is goes_on
    assert op.policy.evaluate(op.reg.agents["conversation"], "send_message", {"prospect_id": PID, "person_id": who, "subject": "x", "body": "y", "kind": "reply"}, {"prospect_id": PID}).tier == "never"


def test_the_last_place_and_who_else_wants_it(h):
    op = started(h)
    prod = op.reg.products["delivery-harness"]
    other = next(p for p in op.dir._p if p != PID) if len(op.dir._p) > 1 else None
    if other is None:
        op.s.upsert_pipe("hatchery", stage="in_conversation", product_id=prod["id"])
        op.ctx.market.public_profile = lambda p: "Hatchery: live fish on the pipe." if p == "hatchery" else ""
    else:
        op.s.upsert_pipe(other, stage="in_conversation", product_id=prod["id"])
    text = op.ctx._others_for_the_place(PID, prod, 1)
    assert "Only 1 place(s) left" in text and "comes first" in text
    prod["capacity"]["pilots_at_once"] = 1
    assert "Only 1 place(s) left" in op.ctx.src_order({}, {"prospect_id": PID, "product_id": prod["id"]}, "full", 3000)[0]
    assert op.ctx._others_for_the_place(PID, prod, 5) == "" and op.ctx._others_for_the_place(PID, prod, float("inf")) == "" and op.ctx._others_for_the_place(PID, prod, 0) == ""
