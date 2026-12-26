"""Blind practice week 5 (24 Dec 2026): a call straight after one of the owner's meetings, although a colleague had said never to; and an entry
that named the old pilot price beside the new one. No model calls."""
import json
from datetime import datetime, timedelta, timezone

import pytest
import yaml

from opagent.services import SendRefused, ServiceDown
from operator_endpoint import worldread
from operator_endpoint.contract import Contract

from .conftest import FAKE_MAP, MARKET, Harness
from .test_writing_hours import with_rules

MEETING = "Never book a sales call into the half hour straight after one of the meetings already in the owner's calendar."


def week(h, *holes):
    """Four days from Monday 28 December 2026, 9:00 to 12:30, without the times in `holes` (day, hour)."""
    first = datetime(2026, 12, 28, tzinfo=timezone.utc)
    times = [(d, 9 + k / 2) for d in range(4) for k in range(8)]
    ids = [(first + timedelta(days=d, hours=x)).isoformat().replace("+00:00", "Z") for d, x in times if (d, x) not in holes]
    slots = worldread.slots_of({"slots": [{"id": t, "start": t} for t in ids]})
    cal = h.app.bridge.op.calendar
    h.app.db.set("world_slots", slots)
    cal.c.has = lambda svc, what, has=cal.c.has: True if (svc, what) == ("calendar", "slots") else has(svc, what)
    cal._refresh = lambda: None
    return cal, {x["label"]: x for x in slots}


def test_a_time_straight_after_a_meeting_is_not_offered_when_a_rule_says_so(h):
    h.start()
    cal, all_of = week(h, (1, 10), (1, 10.5))
    assert len(cal.slots()) == 30
    with_rules(h, MEETING)
    gone = set(all_of) - set(cal.slots())
    assert [all_of[x]["start"][:16] for x in gone] == ["2026-12-29T11:00"] and gone.isdisjoint(h.app.bridge.op.open_slots())
    h.app.db.set("our_calls", [worldread.when("2026-12-29T10:30:00Z").timestamp()])              # (our own call made that hole)
    assert set(cal.slots()) == set(all_of)


def test_a_call_we_booked_is_known_as_ours(h):
    h.start()
    cal, all_of = week(h)
    cal._call = lambda op, values, given=None: {"status": "booked", "ok": True, "booking_id": "b1", "_raw": {"ok": True}}
    label, pid = next(iter(all_of)), MARKET[0]["company"]["id"]
    cal.book("call:x", {"prospect_id": pid, "person_id": MARKET[0]["people"][0]["id"], "slot": label, "reason": "r"})
    assert h.app.db.get("our_calls") == [worldread.when(all_of[label]["start"]).timestamp()]


def test_whether_a_service_can_be_asked_what_it_has(tmp_path):
    data = yaml.safe_load(FAKE_MAP.read_text(encoding="utf-8"))
    h = Harness(tmp_path / "a", contract=Contract(data))
    h.start()
    op = h.app.bridge.op
    assert op.mail.lookup_knows() is True and op.calendar.lookup_knows() is True
    op.mail.c.has = op.calendar.c.has = lambda *a: False
    assert op.mail.lookup_knows() is False and op.calendar.lookup_knows() is False
    h.close()


def test_a_new_pilot_price_stands_in_the_terms_too(contacted):
    h = contacted
    reg = h.app.bridge.op.reg
    entry = reg.products["delivery-harness"]
    old = entry["offer"]["pilot"]["price_usd"]
    from opagent.registry import publish_entry
    e = {k: v for k, v in entry.items() if not k.startswith("_")}
    e["offer"]["pilot"]["terms"] = f"Fixed price ${old:g} for the pilot. Invoiced at the end."
    publish_entry(h.app.bridge.reg_dir, "products", e, "owner", "t", "day 0")
    reg.reload(force=True)
    h.event("owner.changed", {"what": "price", "product_id": "harness-service", "pilot_price_usd": old + 80}, event_id="c-pilot")
    pilot = h.app.bridge.op.reg.products["delivery-harness"]["offer"]["pilot"]
    assert h.app.bridge.op.reg.products["delivery-harness"]["offer"]["price_usd"] != old + 80
    assert pilot["price_usd"] == old + 80 and pilot["terms"] == f"Fixed price ${old + 80:g} for the pilot. Invoiced at the end."


def test_the_pilots_terms_keep_its_own_price_when_only_the_list_price_changes(contacted):
    h = contacted
    reg = h.app.bridge.op.reg
    from opagent.registry import publish_entry
    e = {k: v for k, v in reg.products["delivery-harness"].items() if not k.startswith("_")}
    e["offer"]["price_usd"] = e["offer"]["pilot"]["price_usd"] = 950.0
    e["offer"]["pilot"]["terms"] = "One audit for USD 950, paid after delivery."
    publish_entry(h.app.bridge.reg_dir, "products", e, "owner", "t", "day 0")
    reg.reload(force=True)
    h.event("owner.changed", {"what": "price", "product_id": "harness-service", "price_usd": 1200}, event_id="c-list")
    offer = h.app.bridge.op.reg.products["delivery-harness"]["offer"]
    assert offer["price_usd"] == 1200 and offer["pilot"]["price_usd"] == 950 and offer["pilot"]["terms"] == "One audit for USD 950, paid after delivery."


def test_a_time_off_the_list_is_measured_by_the_rules_of_today(h):
    h.start()
    cal, all_of = week(h, (1, 10), (1, 10.5), (3, 9))
    at = {x["start"][:16]: k for k, x in all_of.items()}
    ask = lambda iso: cal.allowed(at.get(iso) or iso + ":00Z")      # noqa: E731
    cal.when = lambda label: worldread.when(label if label.endswith("Z") else all_of[label]["start"]).timestamp() - cal._epoch_now() + cal.s.now
    assert ask("2026-12-29T11:00") and ask("2026-12-29T10:30") and ask("2026-12-31T09:00")
    with_rules(h, MEETING, "Never put a call on a Thursday.")
    assert not ask("2026-12-29T11:00") and not ask("2026-12-29T10:30") and not ask("2026-12-31T09:00") and ask("2026-12-30T09:00")
    cal.when = lambda label: None
    assert ask("2026-12-31T09:00")                    # a time nobody can read is left to the calendar


class Forgetful:
    """A service that does what it is told, loses the first answer, and refuses a repeated key that comes with other words."""
    def __init__(self, answer, lose=1):
        self.answer, self.lose, self.seen, self.calls = answer, lose, {}, []

    def call(self, tool, args, essential=False):
        args = json.loads(json.dumps(args))
        self.calls.append(args)
        key = args.get("idempotency_key") or args.get("order_id")
        if self.seen.setdefault(key, args) != args:
            raise SendRefused("validation", "409 idempotency_conflict: this key was already used with different arguments")
        if len(self.calls) <= self.lose:
            raise ServiceDown("504 the request timed out; it may or may not have been applied")
        return self.answer


def twice(fn):
    with pytest.raises(ServiceDown):
        fn()
    return fn()


def test_a_second_try_of_a_call_says_the_time_as_the_first_did(h):
    h.start()
    cal, all_of = week(h)
    label, start = next((k, x["start"]) for k, x in all_of.items())
    cl = Forgetful({"booking_id": "b1"})
    cal.client_getter = lambda: cl
    args = {"prospect_id": MARKET[0]["company"]["id"], "person_id": MARKET[0]["people"][0]["id"], "slot": label, "reason": "r"}
    with pytest.raises(ServiceDown):
        cal.book("call:x", args)
    before = cal.when(label)
    h.app.db.set("world_slots", [x for x in h.app.db.get("world_slots") if x["label"] != label])          # our first try took it
    h.app.db.set("virtual_now_raw", "2026-12-30T00:00:00Z")
    assert cal.when(label) == before and label not in cal.slots()
    assert cal.book("call:x", args) == "booked" and cl.calls[0] == cl.calls[1] and start in str(cl.calls[0])
    assert h.app.db.get("said:call:x") is None and h.app.db.get("our_calls") == [worldread.when(start).timestamp()]


def test_mails_orders_and_records_are_repeated_word_for_word_too(h):
    h.start()
    op, db, pid, who = h.app.bridge.op, h.app.db, MARKET[0]["company"]["id"], MARKET[0]["people"][0]["id"]
    op.mail.client_getter = lambda: mail
    mail = Forgetful({"status": "sent", "message_id": "m1"})
    def send(body="Hello"):
        op.mail.send("msg:x", {"prospect_id": pid, "person_id": who, "subject": "s", "body": body})
        return True
    with pytest.raises(ServiceDown):
        send()
    db.set(f"last_mail:{pid}/{who}", {"message_id": "m-9", "in_reply_to": "m-9", "thread_id": "t-9"})       # they wrote meanwhile
    assert send() and mail.calls[0] == mail.calls[1] and db.get("said:msg:x") is None
    order = Forgetful({"accepted": True, "order_id": "o-1"})
    op.harness.client_getter = lambda: order
    give = {"order_id": "o-1", "prospect_id": pid, "product_id": "delivery-harness", "client_name": pid, "decider_person_id": who, "request_text": "three changes"}
    db.set("virtual_now_raw", "2026-12-28T00:00:00Z")
    with pytest.raises(ServiceDown):
        op.harness.submit_order(give)
    db.set("virtual_now_raw", "2026-12-30T00:00:00Z")
    assert op.harness.submit_order(give)["accepted"] is True and order.calls[0] == order.calls[1] and db.get("said:o-1") is None


def test_other_words_of_ours_are_said_and_a_refusal_ends_the_old_ones(h):
    h.start()
    op, pid, who = h.app.bridge.op, MARKET[0]["company"]["id"], MARKET[0]["people"][0]["id"]
    bodies = []
    class World:
        def call(self, tool, args, essential=False):
            bodies.append(args["body"])
            raise ServiceDown("504 timed out") if len(bodies) == 1 else SendRefused("validation", "too long")
    op.mail.client_getter = lambda: World()
    for body, err in (("one", ServiceDown), ("two", SendRefused)):                          # (the owner changed the text)
        with pytest.raises(err):
            op.mail.send("msg:y", {"prospect_id": pid, "person_id": who, "subject": "s", "body": body})
    assert bodies == ["one", "two"] and h.app.db.get("said:msg:y") is None


def test_the_ledger_repeats_word_for_word(h):
    h.start()
    led, db = h.app.bridge.ledger, h.app.db
    cl = Forgetful({"approval_id": "a1", "ok": True})
    led.client_getter = lambda: cl
    led.c.common = lambda: {"virtual_now": now[0], "run_id": "r"}
    now = ["1"]
    db.x("DELETE FROM ledger")
    led.submit("ap:x", "approvals", "request", {"approval_id": "x", "tool": "t", "summary": "s", "prospect_id": None}, None)
    row = lambda: db.one("SELECT * FROM ledger WHERE key='ap:x'")      # noqa: E731
    led._resend_safe = lambda *a: True
    led.attempt(row())
    now[0] = "2"
    assert row()["status"] == "sending" and db.get("said:ap:x")
    led.attempt(row())
    assert row()["status"] == "done" and cl.calls[0] == cl.calls[1] and db.get("said:ap:x") is None


def test_a_break_at_midday_leaves_the_morning_open(h):
    h.start()
    cal, all_of = week(h)
    with_rules(h, "Never book a sales call between 12:00 and 13:30 UTC. A call has to end by 12:00 or start at 13:30 or later.")
    gone = {all_of[x]["start"][11:16] for x in set(all_of) - set(cal.slots())}
    assert gone == {"12:00", "12:30"} and len(cal.slots()) == 24


def test_a_mail_waits_for_the_end_of_a_break(h):
    from operator_endpoint.adapters import Held
    h.start()
    op, db = h.app.bridge.op, h.app.db
    with_rules(h, "No emails between 12:00 and 13:00 UTC.")
    guard = op.mail.guard
    noon = datetime(2026, 12, 28, 12, 10, tzinfo=timezone.utc).timestamp()
    db.set("vt_origin", noon - op.s.now)
    with pytest.raises(Held, match="a break in the owner's hours for writing; it goes out from Mon 28 December 2026 13:00 UTC"):
        guard._writing_hours(op)
    db.set("vt_origin", noon + 3600 - op.s.now)
    guard._writing_hours(op)
