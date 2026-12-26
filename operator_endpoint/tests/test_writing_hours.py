"""The owner's hours, kept by code at the moment a mail leaves and when call times are offered (practice week 3)."""
import json

import pytest

from opagent.services import ServiceDown
from operator_endpoint import worldread

from .conftest import MARKET, Harness
from .test_adapters import _calls

HOURS = "Write only Monday to Friday between 08:00 and 19:00 UTC."          # the fake week starts on Friday 25 Dec 2026, 06:00 UTC
FRIDAYS = "Never put a call on a Friday."


def with_rules(h, *texts):
    rules = [{"id": f"L{i}", "topic": "hours", "rule": t, "quotes": [t], "value": None, "limit": None, "confirmed": True, "superseded_by": None,
              "source": {"person_id": "owner", "role": "owner", "name": "the owner", "asked_at_days": [0.0], "cycle": -1}, "learned_at_days": 0.0}
             for i, t in enumerate(texts, 1)]
    h.app.bridge.op.reg.learned_rules = lambda: rules


def hour_of(m):
    return (6 + m["vday"] * 24) % 24, (4 + int((6 + m["vday"] * 24) // 24)) % 7      # (hour, weekday; 25 Dec is a Friday)


@pytest.fixture
def h(tmp_path):
    hh = Harness(tmp_path)
    yield hh
    hh.close()


def test_mail_waits_for_the_owners_hours_and_then_goes_once(h):
    h.start()
    with_rules(h, HOURS)
    h.run_days(5.0)
    assert len(h.world.mail) >= 4
    for m in h.world.mail:
        hour, day = hour_of(m)
        assert day < 5 and 8 <= hour < 18.75, (m["vday"], hour, day)
    assert len({m["key"] for m in h.world.mail}) == len(h.world.mail)


def test_a_mail_held_for_the_hours_is_no_failed_try(h):
    h.start()
    with_rules(h, HOURS)
    h.run_days(1.5)                                   # Saturday evening; the approvals of Friday noon went out on Friday
    h.reply(MARKET[0]["company"]["id"], "Could you tell me more about the pilot?")
    h.run_days(0.5)
    waiting = h.app.bridge.op.s.q("SELECT * FROM outbox WHERE kind='message' AND status='pending'")
    assert waiting and all(not r["attempts"] and "hours" in r["last_error"] for r in waiting), [dict(r) for r in waiting]
    n = len(h.world.mail)
    h.run_days(1.5)
    assert len(h.world.mail) > n and all(hour_of(m)[1] < 5 for m in h.world.mail)


def test_without_such_a_rule_nothing_waits(h):
    h.run_days(0.25)
    h.start()
    h.run_days(1.0)
    h.reply(MARKET[0]["company"]["id"], "Could you tell me more about the pilot?")
    h.run_days(0.75)
    assert any(hour_of(m)[1] >= 5 for m in h.world.mail)          # a Saturday, and nothing says otherwise


def test_a_call_time_on_a_closed_day_is_neither_offered_nor_booked(h):
    h.start()
    op, cal = h.app.bridge.op, h.app.bridge.op.calendar
    times = ["2026-12-29T10:00:00Z", "2027-01-01T10:00:00Z", "2027-01-04T10:00:00Z"]      # Tuesday, Friday, Monday
    slots = worldread.slots_of({"slots": [{"id": t, "start": t} for t in times]})
    h.app.db.set("world_slots", slots)
    cal.c.has = lambda svc, what, has=cal.c.has: True if (svc, what) == ("calendar", "slots") else has(svc, what)
    cal._refresh = lambda: None
    assert len(cal.slots()) == 3
    with_rules(h, FRIDAYS)
    assert cal.slots() == [slots[0]["label"], slots[2]["label"]] == op.open_slots()
    pid = MARKET[0]["company"]["id"]
    d = op.policy.evaluate({"id": "conversation", "tools": [{"name": "book_call"}]}, "book_call",
                           {"prospect_id": pid, "person_id": MARKET[0]["people"][0]["id"], "slot": slots[1]["label"], "reason": "x"}, {"prospect_id": pid})
    assert d.tier == "never" and any("open slots" in x for x in d.never), json.dumps(d.never)


def test_the_last_quarter_of_an_hour_is_left_alone(h):
    h.start()
    with_rules(h, HOURS)
    guard = h.app.bridge.op.mail.guard
    pid, who = MARKET[0]["company"]["id"], MARKET[0]["people"][0]["id"]
    values = {"prospect_id": pid, "person_id": who, "subject": "Hello", "body": "A short note."}
    for hour, free in ((8, True), (18.7, True), (18.8, False), (19, False)):
        h.app.bridge.op.s.set_control("vnow", (hour - 6) * 3600)
        if free:
            guard.check("mail", "send", values)
        else:
            with pytest.raises(ServiceDown, match="hours for writing"):
                guard.check("mail", "send", values)
