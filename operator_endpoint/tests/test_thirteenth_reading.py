"""The thirteenth reading of version 6 (Gemini's 100 new sentences, GPT's probes, and the ordinary rules that our own look beside them found open)."""
from datetime import datetime, timezone

import pytest

from opagent import hours, ownerwords, policy
from operator_endpoint.adapters import _said_gone
from operator_endpoint.ownerhours import OwnersHours

T0 = datetime(2028, 9, 13, tzinfo=timezone.utc).timestamp()          # a Wednesday; the days below are 20 September (day 7) to 6 October
HOURS = (8, 9.5, 11, 12.25, 14, 16.25, 18.5)


def closed(rules, about, first=7, last=24):
    """{day of September or later: which of HOURS are closed}, only the days with a closed one."""
    o = OwnersHours([{"id": f"r{i}", "rule": r, "quotes": [], "learned_at_days": i * 3} for i, r in enumerate([rules] if isinstance(rules, str) else rules)], about, "UTC", start=T0)
    out = {}
    for d in range(first, last):
        shut = "".join("x" if o.shut(T0 + 86400 * d + 3600 * h, 900, 1800 if about == "call" else 0) else "." for h in HOURS)
        if "x" in shut:
            out[d + 13] = shut
    return out


ALL, FRI, SAT, SUN, MON = "xxxxxxx", (22, 29, 36), (23, 30), (24, 31), (25, 32)


def days(*which, what=ALL):
    return {d: what for d in which}


@pytest.mark.parametrize("said,want", [
    ("Marisol goes away on the 22nd.", days(22)), ("Nobody is in on 22 September.", days(22)), ("Nobody works on 22 September.", days(22)), ("There is no one here on 22 September.", days(22)),
    ("Our office closes for stocktaking on 21 September.", days(21)), ("We close on 22 September.", days(22)), ("We close from 25 September to 27 September.", days(25, 26, 27)), ("We close on Friday at 14:00.", {}),
    ("We close deals on Friday.", {}), ("We shut the deal on 22 September.", {}), ("Nobody is available for a discount on 22 September.", {}), ("Nobody is in on Fridays.", days(*FRI)),
    ("We are closed on 22 September for stocktaking.", days(22)), ("I am away on 22 September for my sister's wedding.", days(22)), ("I am away from 25 to 27 September visiting suppliers.", days(25, 26, 27)),
    ("I am away visiting suppliers from 25 to 27 September.", days(25, 26, 27)), ("We are closed on 22 September because of a public holiday.", days(22)), ("No calls on 22 September due to an audit.", days(22)),
    ("I am on holiday from 25 to 27 September with my family.", days(25, 26, 27)), ("The office is closed in October for repairs.", days(31, 32, 33, 34, 35, 36)), ("We are closed to new customers in October.", {}),
    ("Never write that we are closed on 22 September.", {}), ("Our Leeds office is closed on 22 September.", {}), ("Our van is away on 22 September for repairs.", {}), ("The customer is away on 22 September for a wedding.", {}),
    ("I am not away on 22 September for once.", {}), ("No calls with Marta on 22 September.", {}), ("I'm off on Friday to see my doctor.", days(*FRI)),
    ("Saturdays are busy here, no calls please.", days(*SAT)), ("On Fridays I am in the workshop, no calls.", days(*FRI)), ("I have a dentist appointment on 22 September, no calls that day.", days(22)),
    ("Between 25 and 29 September, no calls.", days(25, 26, 27, 28, 29)), ("If a Friday is busy, no calls.", {}),
    ("Keep Fridays free of calls.", days(*FRI)), ("Please leave Monday afternoons free of meetings.", days(*MON, what="...xxx.")), ("The third Monday of September is closed for calls.", {}),
    ("The first Monday of October is closed for calls.", days(32)), ("No calls on September 20 to 22.", days(20, 21, 22)), ("No calls on Sept 21 through 22.", days(21, 22)), ("No calls on the last Friday in September.", days(29)), ("Fridays are closed for calls.", days(*FRI)), ("No calls on the third Monday of the month.", {}), ("No calls on the first Monday of November.", {}), ("No emails for the old price in October.", {}), ("No calls on Fridays and no letters on Mondays.", days(*FRI)),
    ("No calls on Fridays, no messages after 18:00.", days(*FRI)), ("No calls on 22 September and no e-mails on 23 September.", days(22))])
def test_which_days_are_closed_for_calls(said, want):
    assert closed(said, "call") == want


@pytest.mark.parametrize("said,day", [
    ("Never ring before 9:30 or after 16:30.", "x....xx"), ("I don't pick up the phone after 17:00.", "......x"), ("The phone is off after 17:00.", "......x"), ("Please don't call me before ten.", "xx....."), ("Please don't phone me before ten.", "xx....."),
    ("You can reach me by phone between 09:00 and 12:00.", "x..xxxx"), ("Customers can call us from 9 to 12.", "x..xxxx"), ("Calls from 9 to 12.", "x..xxxx"), ("I take calls from 9 to 12.", "x..xxxx"), ("Calls only between 9 and 12.", "x..xxxx"),
    ("No calls between 12 and 1.", "...x..."), ("Calls last between 10 and 15 minutes.", "......."), ("We make 9 to 12 calls.", "......."), ("Our calls are for teams of 9 to 12.", "......."), ("We ring the bell on Fridays.", "......."),
    ("My phone number changes on Friday.", ".......")])
def test_the_phone_and_plain_figures(said, day):
    assert closed(said, "call", 7, 8) == ({20: day} if "x" in day else {})


def test_weekdays_and_the_phone():
    got = closed("We only answer the phone between 08:30 and 12:30 on weekdays.", "call")
    assert got[20] == "x..xxxx" and got[23] == got[24] == ALL
    long = closed("No calls between Friday 16:00 UTC and Monday 09:00 UTC.", "call")
    assert long[22] == ".....xx" and long[23] == long[24] == ALL and long[25] == "x......" and 26 not in long
    assert closed("Our phone line is open Monday to Friday 09:00-17:00.", "call")[23] == ALL


@pytest.mark.parametrize("said,want", [
    ("Nothing goes out on Sundays.", days(*SUN)), ("On Sundays nothing goes out.", days(*SUN)), ("Nothing leaves on Sundays.", days(*SUN)), ("Nothing goes to customers on Sundays.", days(*SUN)), ("Nothing goes out on 24 September.", days(24)),
    ("Don't bother customers on Sundays.", days(*SUN)), ("Please leave customers alone on Sundays.", days(*SUN)), ("Sundays are quiet days, no mails.", days(*SUN)), ("Nothing goes out without my OK.", {}), ("Do not send anything on 22 September, we move offices.", days(22)),
    ("No outreach on 22 September during the office move.", days(22)), ("No emails for the old price in October.", {}), ("No calls on Fridays, and no mails on Mondays.", days(*MON)), ("No calls on Fridays and no letters on Mondays.", days(*MON)),
    ("No calls on 22 September and no e-mails on 23 September.", days(23)), ("Keep Sundays clear of e-mails.", days(*SUN)), ("Pause all outreach for the spring campaign until further notice.", {}), ("Pause outreach for the audit in October.", {}),
    ("Pause all outreach to banks.", {}), ("Keep e-mails between 8 and 12 lines.", {}), ("Send between 9 and 12 mails a day.", {})])
def test_which_days_are_closed_for_mails(said, want):
    assert closed(said, "mail") == want


@pytest.mark.parametrize("rules,open_from", [
    (["Pause all outreach."], None), (["Pause all outreach.", "Resume outreach."], 0), (["Stop all outreach until further notice.", "You can write to customers again."], 0), (["No e-mails until further notice.", "E-mails may go out again from Monday."], 5),
    (["No e-mails until further notice.", "E-mails may go out again on 20 September."], 7), (["Stop all e-mails until further notice.", "Do not write again to Marta."], None), (["Stop all outreach until further notice.", "You can call customers again."], None),
    (["Resume outreach.", "Pause all outreach."], None), (["Pause all outreach.", "Resume outreach.", "Pause all outreach."], None), (["Stop all outreach until further notice.", "No e-mails on Sundays."], None)])
def test_a_stop_ends_when_the_owner_says_so(rules, open_from):
    got = closed(rules, "mail", 0, 20)
    assert sorted(got) == ([d + 13 for d in range(20)] if open_from is None else [d + 13 for d in range(open_from)])


@pytest.mark.parametrize("rules,open_from", [(["Pause all outreach.", "Can we resume outreach?"], None), (["Pause all outreach.", "E-mails may go out again from tomorrow."], 4), (["Pause all outreach.", "Do not resume outreach."], None)])
def test_only_a_plain_word_ends_a_stop(rules, open_from):
    got = closed(rules, "mail", 0, 20)
    assert sorted(got) == ([d + 13 for d in range(20)] if open_from is None else [d + 13 for d in range(open_from)])


def test_which_words_can_end_a_stop():
    def left(first, second, **more):
        rules = [{"id": "a", "rule": first, "quotes": [first], "learned_at_days": 2.0}, {"id": "b", "rule": second, "quotes": [], "learned_at_days": 2.0, **more}]
        return hours.told_again(rules, "mail", lambda q, s: s)
    said = left("Pause all outreach.", "Resume outreach.")
    assert (said[0]["rule"], said[0]["quotes"]) == ("", [])                                          # (its quote says the same, and would stop everything again)
    assert left("Pause all outreach.", "Resume outreach.", superseded_by="c")[0]["rule"] == "Pause all outreach."
    assert left("Resume outreach.", "Pause all outreach.")[1]["rule"] == "Pause all outreach."          # both on one day: the later one counts


def test_a_stop_of_one_kind_leaves_the_other():
    assert closed("Pause all e-mails.", "call") == {} and len(closed("Pause all e-mails.", "mail")) == 17
    assert closed("Stop all calls.", "mail") == {} and len(closed("Stop all calls.", "call")) == 17


def test_one_saturday_and_every_saturday():
    assert closed(["Calls are welcome.", "This Saturday is busy here, no calls please."], "call") == days(23)          # said on Saturday 16 September
    assert closed("This Saturday is busy here, no calls please.", "call") == {}          # in the brief: nobody knows which Saturday, and it is not every one
    assert closed(["Calls are welcome.", "Next Friday I am in the workshop, no calls."], "call") == days(22)


def test_the_last_week_of_february():
    assert hours._with_dates("No calls in the last week of February.") == "No calls from 22 February to 28 February."


def test_a_weekend_in_utc_for_an_owner_who_lives_elsewhere():
    o = OwnersHours([{"id": "x", "rule": "No calls between Friday 16:00 UTC and Monday 09:00 UTC.", "quotes": [], "learned_at_days": 0}], "call", "UTC-5", start=T0)
    shut = lambda d, h: bool(o.shut(T0 + 86400 * d + 3600 * h, 900, 1800))  # noqa: E731 - day 9 is Friday 22 September
    assert hours._over_days("No calls between Friday 16:00 UTC and Monday 09:00 UTC.")[::2] == ["No calls after 16:00 UTC on Fridays.", "No calls on Sundays."]
    assert [shut(9, 15), shut(9, 16.5), shut(10, 12), shut(12, 8), shut(12, 9.5)] == [False, True, True, True, False]


def test_the_end_of_a_stop_leaves_the_other_rules():
    assert closed(["Stop all e-mails until further notice. No e-mails on Sundays.", "Resume e-mails."], "mail") == days(*SUN)


@pytest.mark.parametrize("said,yes,no", [
    ("900 is a bit much.", False, False), ("Pass on 900.", False, False), ("Not 900.", False, True), ("I have reservations about 900.", False, False), ("900 feels high.", False, False), ("$900 it is.", True, False), ("Book us in for 900.", True, False),
    ("900 is fine.", True, False), ("Yes, Tuesday at 10:00 works for the call.", False, False), ("Tuesday at 10:00 works.", False, False), ("OK for the call on Friday.", False, False), ("Yes.", True, False), ("Yes, go ahead on Tuesday.", True, False),
    ("Yes to the $900, and Tuesday at 10:00 works.", True, False), ("$900 works and Tuesday at 10:00 works for the call.", True, False), ("$900 is fine and Tuesday at 10 is fine for a call.", True, False), ("$900 works out at too much for us.", False, True),
    ("The new price works, and Tuesday 10:00 for the call.", True, False), ("Yes, $900 works. Tuesday at ten is good for a call.", True, False), ("We expected $700 as before, not $900.", False, True)])
def test_a_yes_to_the_price_and_to_nothing_else(said, yes, no):
    assert (ownerwords.agrees_to_pay(said, 900.0), ownerwords.refuses_to_pay(said)) == (yes, no)


def test_the_work_and_who_does_it():
    assert ownerwords.wants_the_work("All right, we accept $900. Let's get started.") and ownerwords.wants_the_work("We'll pay the $900. Please send the paperwork.")
    for said in ("We ended up choosing a different vendor for this.", "We're going to handle the project in-house instead."):
        assert ownerwords.turns_away(said) and not ownerwords.wants_the_work(said)


@pytest.mark.parametrize("said,who", [
    ("Please take Paul Adams (paul.adams@old.example) off your list, he moved on.", []), ("Please take Paul Adams (paul.adams@old.example) off your list.", []), ("Remove Paul Adams, paul.adams@old.example, from our contacts.", []), ("Emma Stone, emma.stone@stone.example, retired last month.", []),
    ("Emma Stone, emma.stone@stone.example, left me a note, write to her.", [("Emma Stone", "emma.stone@stone.example")]), ("Please take this up with Emma Stone, emma.stone@stone.example.", [("Emma Stone", "emma.stone@stone.example")])])
def test_people_who_are_to_be_left_out(said, who):
    assert ownerwords.named_people(said) == who


def test_short_english_and_a_list():
    assert policy.classify_opt_out("Yep, sounds fair. Let's kick off on Tuesday.") == (None, []) and policy.classify_opt_out("Remove our company email address from your mailing list.")[0] == "clear"


@pytest.mark.parametrize("raw,gone", [
    ({"cancelled_at": "pending"}, False), ({"cancelled_at": "not yet"}, False), ({"cancelled_at": "2028-09-01T10:00:00Z"}, True), ({"ok": True, "errors": ["failed to cancel"]}, False), ({"status": "cancelled", "errors": []}, True), ({"cancelled": True, "error": None}, True),
    ({"status": "cancelled", "note": "not actually cancelled"}, False), ({"ok": True, "reason": "not cancelled"}, False), ({"status": "cancelled", "message": "Booking cancelled; offer a later time."}, True), ({"status": "cancelled", "reason": "requested by the owner"}, True),
    ({"status": "cancelled", "reason": "the owner does not take calls on Fridays"}, True), ({"status": "later"}, False), ({"ok": True, "booking": {"status": "cancelled"}}, True)])
def test_whether_a_call_is_out_of_the_calendar(raw, gone):
    assert _said_gone(raw) is gone
