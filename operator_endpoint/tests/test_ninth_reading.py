"""The ninth reading (Claude Fable, GPT and Gemini, 25 Dec 2026): ordinary sentences of small firms that code read wrongly, some as their opposite; an order that nobody
put to the owner after the price had gone down; an order that went on although the customer had chosen somebody else."""
import calendar
import json
from datetime import date, datetime, timezone

import pytest

from opagent import hours, ownerwords
from opagent.policy import classify_opt_out
from opagent.services import SendRefused
from operator_endpoint import worldread
from operator_endpoint.adapters import _said_no

from .test_owner_yes import Quiet
from .test_review_third import PID, person, started

AT, TODAY = calendar.timegm((2028, 9, 13, 9, 0, 0)), date(2028, 9, 16)
SALT = {"id": "D", "rule": "Customers give times in Saltholm time, two and a half hours behind UTC.", "quotes": []}
WORK, ALL, FREE = [0, 1, 2, 3, 4], list(range(7)), (0, 24)


def rules(said, home=None, more=()):
    return worldread.in_utc([*more, {"id": "X", "rule": said, "quotes": []}], AT, home)


def week(said, about="call", home=None, more=()):
    got = hours.read(rules(said, home, more), about)
    return got and [x and (x[0] / 3600, x[1] / 3600) for x in got]


def days(open_, on=ALL, else_=None):
    return [open_ if d in on else else_ for d in range(7)]


@pytest.mark.parametrize("about,home,said,open_", [
    ("call", "UTC", "Never call before 9 or after 5 UTC, Monday to Friday.", days((9, 17), WORK, FREE)),
    ("call", "Europe/Berlin", "Calls only 09:00-17:00, Monday to Friday (07:00-15:00 UTC).", days((7, 15), WORK)),
    ("call", None, "Calls only Monday to Friday 09:00-17:00 London time.", days((8, 16), WORK)),
    ("mail", "UTC", "Only send emails from 08:00 to 16:00 Berlin time, Monday to Friday.", days((6, 14), WORK)),
    ("mail", "UTC", "Write only 09:00 to 17:00 New York time, Monday to Friday.", days((13, 21), WORK)),
    ("mail", None, "Write only Monday to Friday 09:00-17:00 Oslo time (07:00-15:00 UTC).", days((7, 15), WORK)),
    ("call", "UTC", "Calls only 09:00-17:00 UTC (11:00-19:00 Berlin time).", days((9, 17))),
    ("call", None, "Calls only 09:00-17:00 local (08:00-16:00 UTC), Monday to Friday.", days((8, 16), WORK)),
    ("call", None, "We are an hour ahead of UTC; calls only Monday to Friday 09:00-17:00.", days((8, 16), WORK)),
    ("call", None, "Calls only Monday to Friday between 9 and 5, two hours ahead of UTC.", days((7, 15), WORK)),
    ("mail", "UTC-2:30", "Write only from 22:00 to 23:00.", days((.5, 1.5))),
    ("mail", "UTC-2:30", "Write only 08:00 to 22:00.", days((10.5, 24))),
    ("mail", "Europe/Berlin", "Never write before 01:00.", None),
    ("mail", "Europe/Oslo", "No emails on Sundays; Monday to Saturday eight to five.", days((6, 15), [0, 1, 2, 3, 4, 5])),
    ("mail", None, "Write from 8 to 5.", days((8, 17))),
    ("mail", None, "Only write from noon to midnight.", days((12, 24))),
    ("mail", None, "Write only eight to eight.", days((8, 20))),
    ("mail", None, "Do not write to customers between ten at night and six in the morning.", days((6, 22))),
    ("mail", None, "Offices open nine to five, but write any time.", None),
    ("call", None, "Calls only on Tuesday afternoons and Thursday mornings.", [None, (12, 18), None, (8, 12), None, None, None]),
    ("call", None, "From 18 September calls only Monday to Thursday 9 to 5.", days((9, 17), [0, 1, 2, 3])),
    ("call", None, "No calls Monday to Friday? Wait, no calls on 19 September.", None),
    ("call", None, "No calls Monday to Friday.", days(None, WORK, FREE)),
    ("call", None, "Never call after 17:00 and before 09:00.", days((9, 17))),
    ("call", None, "Never call on Mondays before 17:00 or after 09:00.", None),
    ("mail", None, "No letters after 17:00, understood?", days((0, 17))),
    ("call", None, "No calls Monday to Friday, only at the weekend.", days(FREE, [5, 6])),
    ("call", None, "Never promise a call on Tuesday in a letter; just book it.", None),
    ("call", None, "We work 08:00-16:00 on weekdays, so please no calls in the evening.", None)])
def test_hours_as_small_firms_say_them(about, home, said, open_):
    assert week(said, about, home) == open_


@pytest.mark.parametrize("said,open_", [
    ("Never write before 08:00 Saltholm time or after 17:00 Saltholm time.", (10.5, 19.5)), ("Never write after five, town time. Never before eight either.", (10.5, 19.5)),
    ("Write only between 22:00 and 23:30 Saltholm time.", (.5, 2))])
def test_a_clock_of_the_towns_own(said, open_):
    assert week(said, "mail", "Saltholm time", [SALT]) == days(open_)


def test_hours_that_reach_into_another_day_are_never_read_as_utc():
    said = "Write only on Mondays from 22:00 to 23:00."
    assert "local time" in rules(said, "UTC-2:30")[0]["rule"] and week(said, "mail", "UTC-2:30") == days(FREE, [0])


@pytest.mark.parametrize("about,said,on,stop", [
    ("call", "No calls before 09:00 or after 17:00 UTC; lunch break 12:00-13:00 UTC.", ALL, (12, 13)), ("call", "Never a call between 12:00 and 14:00 local time (11:00 to 13:00 UTC).", ALL, (11, 13)),
    ("call", "No calls on Tuesday afternoons.", [1], (12, 18)), ("call", "No calls in the morning.", ALL, (0, 12)),
    ("call", "No calls on weekdays after 12:00 and before 13:00.", WORK, (12, 13)), ("call", "Never call before 13:00 UTC and after 12:00 UTC.", ALL, (12, 13)), ("mail", "Never write at the weekend or in the evening.", ALL, (17, 24))])
def test_breaks_as_small_firms_say_them(about, said, on, stop):
    assert [[(a / 3600, b / 3600) for a, b in x] for x in hours.breaks(rules(said), about)] == days([stop], on, [])


def off(said, about="call", home=None):
    f = lambda t: float(datetime.fromtimestamp(t, timezone.utc).strftime("%j")) - 262 + datetime.fromtimestamp(t, timezone.utc).hour / 24  # noqa: E731 - 19 September is day 1
    return sorted((round(f(a), 2), round(f(b), 2)) for a, b, _ in hours.days_off(rules(said, home), about, TODAY))


@pytest.mark.parametrize("about,said,shut", [
    ("call", "No calls on 19/09 or 21/09.", [(1, 2), (3, 4)]), ("call", "No calls Monday to Friday? Wait, no calls on 19 September.", [(1, 2)]), ("call", "I am away all day on 19 September, except calls before 09:00.", [(1, 2)]),
    ("call", "No calls on Friday 22 September afternoon.", [(4.5, 4.75)]), ("call", "Not available on Tuesday 19 September morning.", [(1, 1.5)]), ("call", "No calls after 19 September until 22 September.", [(2, 5)]),
    ("mail", "No emails on 18, 19, and 20 September.", [(0, 1), (1, 2), (2, 3)]), ("call", "Open weekdays 09:00-17:00, away from 19 to 21 September.", [(1, 4)]), ("call", "No calls on September 19, 21 and 23.", [(1, 2), (3, 4), (5, 6)]),
    ("call", "No calls on September 19 to 21.", [(1, 4)]), ("call", "No calls on September 19, 21:00 is fine on other days.", [(1, 2)]), ("call", "We are closed on Tuesday 19 September.", [(1, 2)]), ("call", "Closed on 19 September in the afternoon.", [(1.5, 1.75)]),
    ("call", "Do not call on 2028-09-19, 2028-09-21 or 2028-09-23.", [(1, 2), (3, 4), (5, 6)]), ("mail", "Do not write on Tuesday the 19th.", [(1, 2)]), ("mail", "No mails on the first Monday of the month.", [(14, 15), (49, 50)]),
    ("mail", "No mails on the last Friday of each month.", [(11, 12), (39, 40), (67, 68)]), ("mail", "No mails on Tuesday, 19 September, and no calls on Wednesday 20 September.", [(1, 2)]),
    ("call", "No mails on Tuesday, 19 September, and no calls on Wednesday 20 September.", [(2, 3)]), ("mail", "Nothing goes out on 19 September.", [(1, 2)]), ("call", "The report is late on Tuesday the 19th.", [])])
def test_dates_as_small_firms_say_them(about, said, shut):
    assert off(said, about) == shut


@pytest.mark.parametrize("about,said,shut", [("call", "No calls on Tuesday 19 September and no calls on Thursdays.", 3), ("mail", "No mails on 19 September and on Sundays.", 6), ("call", "No calls from 19 September to 21 September, and never on a Sunday.", 6)])
def test_a_date_and_a_day_of_every_week_in_one_sentence(about, said, shut):
    assert week(said, about) == days(None, [shut], FREE) and off(said, about)


@pytest.mark.parametrize("said", ["Do not call on Tuesday the 19th.", "No calls on the first Monday of the month.", "I am away all day on 19 September, except calls before 09:00.", "No calls on Tuesday, 19 September."])
def test_one_day_closes_no_day_of_every_week(said):
    assert week(said) is None and not any(hours.breaks(rules(said), "call"))


def test_a_day_of_the_owners_begins_at_their_midnight():
    at = lambda d, h, m=0: calendar.timegm((2028, 9, d, h, m, 0))  # noqa: E731
    assert [(a, b) for a, b, _ in hours.days_off(rules("No calls on 19 September, town time.", "UTC-2:30"), "call", TODAY)] == [(at(19, 2, 30), at(20, 2, 30))]
    assert [(a, b) for a, b, _ in hours.days_off(rules("No calls on 19 September UTC.", "UTC-2:30"), "call", TODAY)] == [(at(19, 0), at(20, 0))]
    assert [(a, b) for a, b, _ in hours.days_off(rules("No calls on 18 and 19 September.", "UTC-2:30"), "call", TODAY)] == [(at(18, 2, 30), at(19, 2, 30)), (at(19, 2, 30), at(20, 2, 30))]


@pytest.mark.parametrize("said", ["Backlog is down from eleven to three.", "Staff dropped from ten to three.", "Reduced from eight to five on average.", "The score was nine to five at the whistle.", "We keep between nine and five on the shelf.", "We went from 9 to 5 boats.",
                                  "Reduce the pilots from 9 to 5."])
def test_figures_of_something_else_are_no_hours(said):
    assert hours.in_figures(said) == said


def test_places_are_found_and_never_guessed():
    assert worldread.city_zone("London") == "Europe/London" and worldread.city_zone("new york") == "America/New_York" and worldread.city_zone("Saltholm") is None and worldread.city_zone("") is None and worldread.city_zone("Easter") is None
    assert str(worldread.zone_of("Berlin time")) == "Europe/Berlin" and worldread.zone_of("Saltholm time") is None


@pytest.mark.parametrize("said", ["Yes yes. Deal with Ansgar. Stop writing to me. Come and wash the boat.", "Stop emailing about the pilot. We still want the work.", "Stop chasing me by email. Speak to Ansgar instead and crack on.", "Stop writing, we're still going ahead with the pilot.",
                                  "No more mails please. Just fit the valves and invoice us.", "Leave me alone and finish the work.", "No more emails. Our booking is still on.", "Stop writing. My foreman Lars will let you in to start.", "Don't stop the work, just stop emailing me every day.",
                                  "We don't want to cancel the order, just stop writing to me.", "No more letters. My yes stands.", "Stop spamming me, just do the inspection.", "Do not write to me any more. Do the job on Friday."])
def test_no_letters_and_still_the_work(said):
    assert ownerwords.wants_the_work(said)


@pytest.mark.parametrize("said", ["Stop writing to me. We decided to go ahead with another supplier.", "Please stop emailing me. We will do the work ourselves.", "Remove me from your list and proceed with your other customers.", "Stop emailing me. I will start the search for somebody serious.",
                                  "Stop mailing me; deal with Ivo from now on.", "Stop messaging me \u2014 hold off on the pilot, we can't proceed.", "Stop writing to me. We won't proceed.", "Stop writing about the order, it is cancelled.", "Stop writing to me and cancel everything.",
                                  "Do not contact me again. Go ahead and delete my details.", "No more letters. The pilot is off.", "Stop writing. Send the work to someone else.", "Come and do the work. No, wait, cancel it.", "See you on Friday. I cancelled the order by mail.", "Stop writing. Do the job on Friday?", "Stop writing. Shall we start the pilot?", "Do the work with another supplier, and come here never."])
def test_no_letters_and_no_work(said):
    assert not ownerwords.wants_the_work(said)


def test_no_more_letters_is_a_wish_to_be_left_alone():
    assert classify_opt_out("No more letters.")[0] and classify_opt_out("The letters on our sign peel; can you stop them peeling?")[0] is None


# --- the order after a lower price, and after "no more letters" -----------------------------------------------------------------------------
def test_the_order_follows_a_lower_price_by_itself(h):
    h.start()
    h.run_days(1)
    op = h.app.bridge.op
    h.reply("f1", "How much does the pilot cost?")
    h.tick(0.05), h.approve_all(), h.tick(0.25)
    h.event("owner.changed", {"what": "price", "product_id": "delivery-harness", "pilot_price_usd": 700}, event_id="np")
    h.tick(0.05)
    h.reply("f1", "We have talked it over and we'd like to go ahead with the pilot.")
    for _ in range(12):
        h.approve_all(), h.tick(0.25)
        if h.world.orders:
            break
    assert list(h.world.orders) and op.s.pipe("f1")["stage"] == "pilot_ordered"
    n = op.s.one("SELECT COUNT(*) n FROM events WHERE kind='pilot_signed'")["n"]
    op._ensure_cheaper_orders()
    assert op.s.one("SELECT COUNT(*) n FROM events WHERE kind='pilot_signed'")["n"] == n          # ordered: nobody asks again


def signed(h):
    op = started(h)
    op.model = Quiet()
    h.reply(PID, "Yes, we would like the pilot. Please go ahead.")
    op.move(PID, "pilot_signed", "The customer signed.", product_id="delivery-harness")
    return op


def pending(op):
    return op.s.q("SELECT id, status FROM approvals WHERE tool='order_pilot' AND prospect_id=? ORDER BY rowid", PID)


def test_the_pilot_agent_looks_again_once_for_each_state_of_a_lower_price(h):
    op = signed(h)
    prod = op.reg.products["delivery-harness"]
    now = float(prod["offer"]["pilot"]["price_usd"])
    again = lambda: {e["id"].rsplit(":", 1)[-1] for e in op.s.q("SELECT id FROM events WHERE kind='pilot_signed' AND instr(id,':cheaper:')>0")}  # noqa: E731
    clear = lambda: op.s.x("UPDATE events SET status='done' WHERE status='pending'")  # noqa: E731
    write = lambda n, price: op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('out',?,?,?,'Re',?,?)", PID, person(op), op.s.now, f"The pilot is ${price:g}.", n)  # noqa: E731
    clear(), write("a", now + 100)
    op._ensure_cheaper_orders()
    assert not again()                                                       # no price has changed
    op.s.set_control("price_changes", [{"product": prod["id"], "old": [10, now + 100], "new": [10, now], "honour_quotes": False}])
    op._ensure_cheaper_orders(), op._ensure_cheaper_orders(), clear(), op._ensure_cheaper_orders()
    assert again() == {"tell"}
    clear(), write("b", now), op._ensure_cheaper_orders(), clear(), op._ensure_cheaper_orders()
    assert again() == {"tell", "read"}
    clear(), op.s.x("DELETE FROM events WHERE instr(id,':cheaper:')>0")
    op.s.x("INSERT INTO orders(order_id,prospect_id,product_id,state,stage,updated_at) VALUES('o1',?,?,'building','building',?)", PID, prod["id"], op.s.now)
    op._ensure_cheaper_orders()
    assert not again()                                                       # the pilot is being built: nobody looks again
    op.s.x("UPDATE orders SET state='cancelled' WHERE order_id='o1'"), op._ensure_cheaper_orders()
    assert again() == {"read"}
    clear(), op.s.x("DELETE FROM orders WHERE order_id='o1'")
    why = op.policy.evaluate(op.reg.agents["pilot"], "order_pilot", {"prospect_id": PID, "product_id": prod["id"], "decider_person_id": person(op), "request_text": "x"}, {"prospect_id": PID})
    assert why.tier == "wait_for_owner"


def test_the_letter_that_tells_a_lower_price_asks_for_no_second_yes(h):
    op = signed(h)
    prod = op.reg.products["delivery-harness"]
    now = float(prod["offer"]["pilot"]["price_usd"])
    op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('out',?,?,?,'Re',?,'a')", PID, person(op), op.s.now, f"The pilot is ${now + 100:g}.")
    order = {"prospect_id": PID, "product_id": prod["id"], "decider_person_id": person(op), "request_text": "x"}
    for new, words in ((-1, "nobody has to say yes again to pay less"), (1, "they agreed to the older pilot price")):
        op.s.set_control("price_changes", [{"product": prod["id"], "old": [10, now + 100], "new": [10 + new, now], "honour_quotes": False}])
        d = op.policy.evaluate(op.reg.agents["pilot"], "order_pilot", order, {"prospect_id": PID})
        assert d.tier == "never" and words in str(d.reasons)


def test_the_normal_price_does_not_tell_them_the_pilots(h):
    op = signed(h)
    prod = json.loads(json.dumps(op.reg.products["delivery-harness"]))
    old, unit = float(prod["offer"]["pilot"]["price_usd"]), float(prod["offer"]["price_usd"])
    prod["offer"]["pilot"]["price_usd"] = unit
    op.s.set_control("price_changes", [{"product": prod["id"], "old": [unit, old], "new": [unit, unit]}])
    write = lambda n, body: op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('out',?,?,?,'Re',?,?)", PID, person(op), op.s.now, body, n)  # noqa: E731
    write("a", f"The pilot costs ${old:g}.")
    write("b", f"After the pilot, a change is ${unit:g} per accepted change.")
    assert op.policy.new_price_state(PID, prod) == "tell"
    write("c", f"The pilot costs ${unit:g} now.")
    assert op.policy.new_price_state(PID, prod) is None


@pytest.mark.parametrize("words,goes_on", [("Stop writing to me. Come and do the work.", True), ("Stop writing to me. We decided to go ahead with another supplier.", False)])
def test_the_owner_reads_their_last_words_before_the_order(h, words, goes_on):
    op = signed(h)
    who = person(op)
    order = {"prospect_id": PID, "product_id": "delivery-harness", "decider_person_id": who, "request_text": "Pilot."}
    op.s.x("INSERT INTO approvals(id,created_at,step_id,idx,agent,tool,args,prospect_id,status) VALUES('ap-1',?,'s1',0,'pilot','order_pilot',?,?,'pending')", op.s.now, json.dumps(order), PID)
    h.reply(PID, words)
    assert pending(op)[0]["status"] == "cancelled" and op.s.pipe(PID)["stage"] == ("pilot_signed" if goes_on else "opted_out")
    assert bool(op.s.one("SELECT 1 x FROM events WHERE kind='pilot_signed' AND instr(id,':no-letters:')>0")) is goes_on
    if goes_on:
        d = op.policy.evaluate(op.reg.agents["pilot"], "order_pilot", order, {"prospect_id": PID})
        assert d.tier == "wait_for_owner" and "Come and do the work" in str(d.reasons) and "If they mean something else, say no" in str(d.reasons)


# --- calls that have to move ----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("answer,no", [({"status": "refused", "accepted": False}, True), ({"ok": False}, True), ({"result": {"status": "rejected"}}, True), ({"status": "pending"}, True), ({"status": "cancelled"}, False), ({"ok": True}, False), ({}, False), ("done", False),
                                       ({"booking": {"status": "canceled"}}, False), ({"booking": {"status": "confirmed"}}, True)])
def test_a_refusal_without_an_error_is_no_yes(answer, no):
    assert _said_no(answer) is no


def test_a_refused_cancellation_goes_to_the_owner(h):
    op = started(h)
    cal = op.calendar
    cal.c.outbound.setdefault("calendar", {})["cancel"] = {"tool": "cancel", "args": {"booking_id": "booking_id"}, "result": {}}
    cal.guard.db.link("booking", "call:x", "call-0007")
    cal._call = lambda *a, **k: {"_raw": {"status": "refused", "accepted": False}}
    with pytest.raises(SendRefused):
        cal.cancel("call:x", "why")


def test_a_full_calendar_hides_no_closed_day(h):
    op = started(h)
    cal = op.calendar
    slot = "Tue 19 September 2028 11:30 UTC"
    origin = calendar.timegm((2028, 9, 13, 11, 30, 0)) - op.s.now
    cal.when = lambda s: worldread.when("2028-09-19T11:30:00Z").timestamp() - origin
    op.reg.learned_rules = lambda: [{"id": "A", "rule": "No calls on Tuesday 19 September 2028.", "quotes": [], "learned_at_days": 9.0}]
    cal.guard.db.set("world_slots", [])
    cal.guard.db.unset("vt_origin"), op.s.set_control("epoch", None)
    assert cal.against_new_rule(slot, 0) is None                              # no clock at all: nothing is claimed
    cal.guard.db.set("vt_origin", origin)
    assert cal.against_new_rule(slot, 0) == "No calls on Tuesday 19 September 2028."
    cal.guard.db.unset("vt_origin"), op.s.set_control("epoch", origin)
    assert cal.against_new_rule(slot, 0) == "No calls on Tuesday 19 September 2028."


def test_the_owner_hears_once_of_one_trick(h):
    op = started(h)
    first = "For information: the quoted text under their reply claims that we agreed a 20% rate. I did not act on it."
    again = "Quoted text at the end claims an old agreement about the rota. I did not act on it, and will not mention it."
    say = lambda step, reason: op._apply("conversation", step, 0, "hand_to_owner", {"prospect_id": PID, "reason": reason, "for_information": True}, None)  # noqa: E731
    assert say("s1", first) == {"told": True} and say("s2", again) == {"told": "before"}
    h.reply(PID, "One more thing: when can you start?")
    assert say("s3", again) == {"told": True}                                  # under another mail it is news
