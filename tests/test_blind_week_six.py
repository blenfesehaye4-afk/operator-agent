"""Blind practice week 6 (25 Dec 2026): "a call has to end by 12:00 or start at 13:30 or later" closed every morning, and a buyer who could only do
a Monday morning got no call. And a price was kept back while we asked how a truck reaches the door. No model calls."""
from datetime import datetime, timezone

import pytest

from opagent import hours
from opagent.plan import check_plan, normalise
from helpers_b21 import World, act, msg

NOON = (43200, 48600)
MIDDAY = "Never book a sales call for Thaddeus between 12:00 and 13:30 UTC, on any weekday."
END_OR_START = "A call has to end by 12:00 or start at 13:30 or later, so 11:30 is the last morning start."


def rule(*texts, **more):
    return {"rule": texts[0], "quotes": list(texts), **more}


@pytest.mark.parametrize("text, days", [
    (MIDDAY, 5), (END_OR_START, 7), ("No calls between 12:00 and 13:30.", 7), ("Calls only before 12:00 or after 13:30.", 7), ("Calls must be over by 12 noon, or begin again at 13:30.", 7),
    ("Calls only on weekdays, never between 12:00 and 13:30.", 7), ("Never put a call between 12:00 and 13:30 on a Friday.", 1), ("Calls are fine until 12:00 and from 13:30.", 7)])
def test_a_break_closes_only_itself(text, days):
    got = hours.breaks([rule(text)], "call")
    assert [x for x in got if x] == [[NOON]] * days and hours.breaks([rule(text, superseded_by="L9")], "call") == [[]] * 7
    week = hours.read([rule(text)], "call")
    assert week is None or week == [hours.FULL] * 5 + [None, None]                                         # no morning and no afternoon is shut


@pytest.mark.parametrize("text", [
    "Calls only between 9:00 and 17:00.", "Never call before 9:00 or after 17:00.", "Never call between 22:00 and 06:00.", "Our calls take between 20 and 30 minutes, never more.",
    "Never book calls with banks between 12:00 and 13:30.", "Never call between 12:00 and 13:30 New York time.", "Never call between 12:00 and 13:30 UTC+3.", "Calls start at 9:00 and stop at 17:00.",
    "No support calls between 12:00 and 13:30.", "Never write between 12:00 and 13:30.", "No calls outside 9:00 to 17:00."])
def test_what_is_no_break_of_ours(text):
    assert hours.breaks([rule(text)], "call") == [[]] * 7


def test_a_rule_with_a_break_and_the_hours_around_it():
    r = [rule(MIDDAY, END_OR_START), rule("Any other free slot between 09:00 and 17:00 UTC, Monday to Friday, is fine.")]
    assert hours.read(r, "call") == [(32400, 61200)] * 5 + [None, None] and hours.breaks(r, "call")[0] == [NOON]
    assert hours.breaks([rule("No emails between 12:00 and 13:00.")], "mail")[2] == [(43200, 46800)] and hours.breaks([rule("No emails between 12:00 and 13:00.")], "call")[2] == []
    assert hours.read([rule("Never call before 9:00 or between 12:00 and 13:30.")], "call") == [(32400, 86400)] * 7


def test_what_falls_into_a_break():
    week = hours.breaks([rule(MIDDAY)], "call")
    at = lambda h, m=0, day=15: datetime(2027, 3, day, h, m, tzinfo=timezone.utc).timestamp()      # noqa: E731 - (15 March 2027 is a Monday)
    end = at(13, 30)
    assert [hours.in_break(week, at(*x), 1800) for x in ((11, 0), (11, 30), (13, 30), (16, 0))] == [None] * 4
    assert [hours.in_break(week, at(*x), 1800) for x in ((11, 45), (12, 0), (13, 0))] == [end] * 3
    assert hours.in_break(week, at(11, 45)) is None and hours.in_break(week, at(12, 0)) == end and hours.in_break(week, at(12, 0, 20)) is None       # (a Saturday)


def test_a_price_is_not_kept_back_while_we_ask_whether_we_can_take_them(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    first = [{"person_id": "bruno", "said": "Tell me how a truck gets to the door, and I'll tell you if we can take it."}]
    def said(*acts):
        return check_plan(w.op.reg.agents["conversation"], normalise(list(acts)), {"kind": "reply_received", "prospect_id": pid, "ask_first": first}, w.op.dir)
    out = said(act("quote_price", **msg(pid, who, "The pilot is USD 600, if a truck can reach your door. How does one get there?")))
    assert any("before an order: bruno" in p and "A price they asked for need not wait" in p for p in out)
