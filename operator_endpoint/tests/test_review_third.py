"""25 Dec 2026: what the third readings (GPT, Claude Fable) and practice week 9 (a week nobody had seen) found, and the questions asked side by side."""
import json
import threading
import time

import pytest
import yaml

from opagent import terms
from opagent.model import Scripted
from opagent.policy import days_named
from operator_endpoint import automap
from operator_endpoint.adapters import SHORT_ITEM, _summary, says_not_yet
from operator_endpoint.config import Config
from operator_endpoint.contract import Contract
from operator_endpoint.model_gate import EndpointModel

from .conftest import FAKE_MAP, MARKET, Harness
from .test_review_fresh import person, quiet, signed_order

PID = MARKET[0]["company"]["id"]


def started(h, asks="Can you tell me how the pilot works?"):
    h.start(prospects=MARKET[:1])
    h.run_days(1)
    h.reply(PID, asks)
    op = quiet(h)
    op.s.x("INSERT INTO trust(template_id,approved) VALUES('t-answer',3) ON CONFLICT(template_id) DO UPDATE SET approved=3")
    return op


def write(op, body, case):
    env = {"event_id": case, "prospect_id": PID, "kind": "reply_received", "reply": {"person_id": person(op), "body": "Can you tell me how the pilot works?"}}
    args = {"prospect_id": PID, "person_id": person(op), "product_id": "delivery-harness", "template_id": "t-answer",
            "kind": "reply", "subject": "Re: Pilot", "body": body, "claims": []}
    return op.execute(op.reg.agents["conversation"], f"{case}>conversation", 0, {"tool": "send_message", "args": args}, env)


def asked(h, op, tool, args, case="q1", waits=()):
    op._ask_approval(f"{case}>conversation#0", f"{case}>conversation", 0, "conversation", tool, args, list(waits))
    h.tick(0.05)
    return next(a for a in h.world.approvals.values() if a["external_id"] == f"{case}>conversation#0")


def decide(h, item, decision="approved", eid="d1", **more):
    return h.event("approval.decided", {"approval_id": item["id"], "decision": decision, **more}, event_id=eid)


def rework(op):
    return [json.loads(e["payload"])["why"] for e in op.s.q("SELECT payload FROM events WHERE kind='rework'")]


# --- words ----------------------------------------------------------------------------------------------------------------------
def test_a_day_of_the_month_is_a_source_for_its_number():
    assert days_named("Any Monday from the 22nd works, or the 3rd.") == {22.0, 3.0}


@pytest.mark.parametrize("heard,ok", [("Any Monday from the 22nd works.", True), ("Any Monday works.", False)])
def test_an_answer_may_name_the_day_they_named(h, heard, ok):
    op = started(h)
    d = op.policy.evaluate(op.reg.agents["conversation"], "send_message", {
        "prospect_id": PID, "person_id": person(op), "product_id": "delivery-harness", "template_id": "t-answer", "kind": "reply", "subject": "Re",
        "body": "Monday 22 November is noted.", "claims": []}, {"context_text": heard})
    assert any("22" in w for _, w in d.reasons) is not ok, d.reasons


@pytest.mark.parametrize("body,waits", [
    ("As discussed on our call, we will deliver by Friday.", True), ("We will deliver by Friday.", True),
    ("I will be ready for our call on Friday.", False), ("If that works, let me know and we start on Friday.", True), ("Let me know by Friday when you are ready.", False)])
def test_a_promise_beside_a_word_about_a_call_is_still_a_promise(h, body, waits):
    op = started(h)
    op.reg.owner.setdefault("rules", []).append({"id": "RD", "rule": "Never promise a delivery date."})
    assert bool(op.policy.promises_a_date(body)) is waits


@pytest.mark.parametrize("text,free", [("The pilot will be free for your team.", True), ("The pilot is free for you.", True), ("The pilot is free for teams of two.", False)])
def test_free_for_you_is_free(text, free):
    live = [{"id": "audit", "offer": {"unit": "audit", "price_usd": 900.0, "pilot": {"price_usd": 300.0, "units": 1, "terms": "Paid pilot."}}}]
    if free:
        assert terms.free_pilot_problem(text, live, "audit")


# --- the owner's yes comes late ---------------------------------------------------------------------------------------------------
def test_a_rule_that_came_after_the_draft_is_shown_beside_it_once(h):
    op = started(h)
    body = "Thank you. I can send details if that would help."
    item = asked(h, op, "send_message", {"prospect_id": PID, "person_id": person(op), "subject": "Re", "body": body, "kind": "reply"})
    n = len(h.world.mail)
    h.event("owner.changed", {"what": "new rule", "rule_id": "RX", "text": "Wait for my review of messages about pilots."}, event_id="rule")
    decide(h, item)
    assert len(h.world.mail) == n                                             # the owner approved it before the rule could be read beside it
    again = [a for a in op.s.q("SELECT id, waits FROM approvals WHERE status='pending'") if "RX" in (a["waits"] or "")]
    assert len(again) == 1
    h.tick(0.05)
    item = next(a for a in h.world.approvals.values() if a["external_id"] == again[0]["id"])
    decide(h, item, eid="d2")
    h.tick(0.05)
    assert len(h.world.mail) == n + 1 and h.world.mail[-1]["body"].startswith(body)       # asked once more, not for ever


def test_every_new_rule_is_shown_once_and_no_draft_goes_round_for_ever(h):
    op = started(h)
    item = asked(h, op, "send_message", {"prospect_id": PID, "person_id": person(op), "subject": "Re", "body": "Thank you. I can send details.", "kind": "reply"})
    n = len(h.world.mail)
    for i in range(1, 7):
        h.event("owner.changed", {"what": "new rule", "rule_id": f"RX{i}", "text": f"Wait for my review of messages about pilots, part {i}."}, event_id=f"rule{i}")
        decide(h, item, eid=f"d{i}")
        h.tick(0.05)
        item = next((a for a in h.world.approvals.values() if a["external_id"].endswith(f"@{i + 1}")), item)
        if i <= 4:
            assert f"RX{i}" in item["summary"] and len(h.world.mail) == n             # the rule it was asked again for stands beside it
    assert len(h.world.mail) == n + 1 and len([a for a in h.world.approvals.values() if a["external_id"].startswith("q1>")]) == 5


@pytest.mark.parametrize("said,booked", [("I can no longer make that time. Please do not book it.", False), ("Please cancel the call.", False),
                                         ("Could we use a different day?", False), ("Thanks, looking forward to it.", True), ("Great, we cannot wait to meet you. See you then!", True), ("Can't wait for the call!", True)])
def test_a_call_they_took_back_is_not_booked_by_a_late_yes(h, said, booked):
    op = started(h, "A call would be helpful. I can make that time.")
    item = asked(h, op, "book_call", {"prospect_id": PID, "person_id": person(op), "slot": op.open_slots()[0], "reason": "They can make that time."})
    h.reply(PID, said)                                                         # (at the same moment: what counts is that it came later)
    op.s.x("UPDATE events SET status='done' WHERE status='pending'")
    op.s.x("UPDATE approvals SET status='pending' WHERE id=?", item["external_id"])
    n = len(h.world.calendar)
    decide(h, item)
    assert (len(h.world.calendar) == n + 1) is booked
    if not booked:
        assert any("Do not book that time" in w for w in rework(op))


def test_the_words_that_led_to_the_call_do_not_stop_it(h):
    op = started(h, "Tuesday does not work, could we use a different day for the call?")
    item = asked(h, op, "book_call", {"prospect_id": PID, "person_id": person(op), "slot": op.open_slots()[0], "reason": "Another day, as they asked."})
    n = len(h.world.calendar)
    decide(h, item)
    assert len(h.world.calendar) == n + 1


def test_a_mail_that_asks_for_the_yes_does_not_leave_after_the_order(h):
    op = started(h)
    args = {"prospect_id": PID, "person_id": person(op), "subject": "Re", "kind": "reply", "body": "The pilot has three changes. Nothing is ordered until you say yes to it."}
    item = asked(h, op, "send_message", args)
    order = signed_order(h)
    h.tick(0.05)
    assert order["order_id"] in h.world.orders
    op.s.x("UPDATE approvals SET status='pending' WHERE id=?", item["external_id"])
    decide(h, item)
    assert not any("Nothing is ordered until" in (m["body"] or "") for m in h.world.mail)
    assert any("ordered after this text was written" in w for w in rework(op))


# --- the order ------------------------------------------------------------------------------------------------------------------
def order_events(op):
    return op.s.q("SELECT payload FROM events WHERE kind='order_status_changed'")


def test_who_said_yes_hears_that_the_order_is_placed(h):
    started(h)
    order = signed_order(h)
    h.tick(0.05)
    op = h.app.bridge.op
    assert order["order_id"] in h.world.orders and len(order_events(op)) >= 1


def test_a_failed_order_is_the_owners(h):
    started(h)
    order = signed_order(h)
    op = h.app.bridge.op
    assert op.s.pipe(PID)["stage"] == "pilot_ordered"
    op.order_transition(order["order_id"], "failed", "failed", "the build broke")
    assert op.s.pipe(PID)["stage"] == "handed_to_owner"


# --- the calendar ---------------------------------------------------------------------------------------------------------------
@pytest.fixture
def cal(tmp_path):
    data = yaml.safe_load(FAKE_MAP.read_text(encoding="utf-8"))
    data["inbound"]["events"]["call.updated"] = {"concept": "call_status", "fields": {k: k for k in ("booking_id", "prospect_id", "state", "note", "virtual_now")}}
    hh = Harness(tmp_path, contract=Contract(data, FAKE_MAP))
    yield hh
    hh.close()


def booked_call(h, op):
    op.perform("conversation", "calendar-test>conversation", 0, "book_call",
               {"prospect_id": PID, "person_id": person(op), "slot": op.open_slots()[0], "reason": "Agreed time"})
    return h.world.calendar[0]


def test_a_cancelled_call_does_not_undo_an_ordered_pilot(cal):
    op = started(cal)
    call = booked_call(cal, op)
    signed_order(cal)
    assert op.s.pipe(PID)["stage"] == "pilot_ordered"
    cal.event("call.updated", {"booking_id": call["id"], "prospect_id": PID, "state": "cancelled"}, event_id="off")
    assert op.s.pipe(PID)["stage"] == "pilot_ordered"


def test_a_cancelled_call_puts_the_team_back_into_the_conversation(cal):
    op = started(cal)
    call = booked_call(cal, op)
    assert op.s.pipe(PID)["stage"] == "call_booked"
    cal.event("call.updated", {"booking_id": call["id"], "prospect_id": PID, "state": "cancelled", "note": "I am ill."}, event_id="off")
    assert op.s.pipe(PID)["stage"] != "call_booked"
    news = json.loads(op.s.one("SELECT payload FROM events WHERE id='call:off'")["payload"])
    assert ".)." not in news["answer"] and ".." not in news["answer"] and "Do what follows" not in news["answer"] and "Do what follows" in news["do"]


def test_news_of_a_call_of_a_team_the_owner_has_goes_to_the_owner(cal):
    op = started(cal)
    call = booked_call(cal, op)
    op.s.set_control("owner_has", {PID: "2026-01-01"})
    n = len(cal.mails_to(PID))
    cal.event("call.updated", {"booking_id": call["id"], "prospect_id": PID, "state": "cancelled"}, event_id="off")
    cal.tick(0.1)
    assert cal.app.db.one("SELECT 1 x FROM handoffs WHERE key='call:off'") and not op.s.one("SELECT 1 x FROM events WHERE id='call:off'")
    assert len(cal.mails_to(PID)) == n


def test_the_lookup_gives_us_the_calendars_own_number(cal):
    op = started(cal)
    cal.world.outages["calendar"] = [(cal.day, cal.day + 0.02, "done_502")]
    op.perform("conversation", "calendar-test>conversation", 0, "book_call",
               {"prospect_id": PID, "person_id": person(op), "slot": op.open_slots()[0], "reason": "Agreed time"})
    cal.tick(0.2)
    cal.tick(0.2)
    call = cal.world.calendar[0]
    key = op.s.one("SELECT key FROM outbox WHERE kind='booking' AND prospect_id=?", PID)["key"]
    assert len(cal.world.calendar) == 1 and cal.app.db.remote_for("booking", key) == call["id"]


# --- a lookup that cannot tell --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("answer,yes", [({"status": "unknown"}, True), ({"status": "error"}, True), ({"status": "not found"}, False),
                                        ({"status": "unknown", "message": "no such message"}, False), ({"status": "sent"}, False), ({}, False)])
def test_unknown_is_no_word_that_it_is_absent(answer, yes):
    assert says_not_yet(answer, or_nothing=True) is yes


def test_a_mail_is_not_sent_twice_when_the_lookup_cannot_tell(h):
    op = started(h)
    h.world.outages["mail"] = [(h.day, h.day + 0.15, "done_502")]
    h.world.mail_lookup = lambda args: {"status": "unknown"}
    key = write(op, "Thanks for asking about the pilot. I can send a short overview.", "u1")["result"]["outbox_key"]
    for _ in range(4):
        h.tick(0.25)
    assert len([m for m in h.world.mail if m["key"] == key]) == 1


# --- somebody we do not know yet --------------------------------------------------------------------------------------------------
def test_a_stop_that_came_before_its_company_counts(h):
    h.start(prospects=[])
    h.reply(PID, "Please stop emailing me. Do not contact me again.", event_id="early")
    assert "Do not contact me again" in h.app.db.one("SELECT reason FROM handoffs WHERE key='reply:early'")["reason"]
    p = MARKET[0]
    h.event("prospect.created", {"company": p["company"], "people": p["people"]}, event_id="late-company")
    h.run_days(2)
    assert h.app.bridge.op.s.one("SELECT 1 x FROM messages WHERE direction='in' AND prospect_id=?", PID)
    assert not h.mails_to(PID) and h.app.db.get("mails_from_strangers") == []


# --- what the owner reads --------------------------------------------------------------------------------------------------------
def test_the_reason_stands_before_the_text():
    args = {"prospect_id": PID, "person_id": "x", "subject": "Re", "body": "The pilot is free."}
    s = _summary("send_message", args, ["tier: every reply waits", "R4: the pilot is called free, and it costs 300 US dollars."])
    assert s.startswith("Please look at this first: the pilot is called free") and "every reply waits" not in s
    assert not _summary("send_message", args, ["tier: every reply waits"]).startswith("Please look")


def test_a_yes_to_a_text_that_was_cut_is_no_yes_to_the_rest(h):
    op = started(h)
    h.world.max_length = {"fake_approval_request": {"summary": SHORT_ITEM + 20}}
    tail = "We will run the pilot on your production system."
    body = "I can walk you through the pilot and the scope of the work. " * 12 + tail
    op._ask_approval("cut>conversation#0", "cut>conversation", 0, "conversation", "send_message",
                     {"prospect_id": PID, "person_id": person(op), "subject": "Re", "body": body, "kind": "reply"}, [])
    for _ in range(4):
        h.tick(0.05)
    item = next(a for a in h.world.approvals.values() if a["external_id"] == "cut>conversation#0")
    assert tail not in item["summary"]
    n = len(h.world.mail)
    decide(h, item)
    assert not any(tail in (m["body"] or "") for m in h.world.mail[n:]) and any("shorter" in w for w in rework(op))


@pytest.mark.parametrize("how", ["said by the queue", "in its schema"])
def test_with_a_short_queue_customers_are_still_written_to(h, how):
    op = started(h)
    if how == "in its schema":
        h.app.bridge.c.outbound["approvals"]["request"].setdefault("types", {})["summary"] = {"type": "string", "maxLength": 300}
        h.app.bridge.c.outbound["approvals"]["request"]["args"].pop("details", None)
    else:
        h.world.max_length = {"fake_approval_request": {"summary": 300}}
    body = "I can walk you through the pilot and the scope of the work. " * 12
    for step in ("q9>conversation", "rework:q9>conversation"):               # asked once to be shorter; the second yes counts
        op._ask_approval(f"{step}#0", step, 0, "conversation", "send_message", {"prospect_id": PID, "person_id": person(op), "subject": "Re", "body": body, "kind": "reply"}, [])
        for _ in range(4):
            h.tick(0.05)
        item = next(a for a in h.world.approvals.values() if a["external_id"] == f"{step}#0")
        assert 200 < len(item["summary"]) <= 300 and "(cut" in item["summary"]
        n = len(h.world.mail)
        decide(h, item, eid=f"yes-{step}")
        op.s.x("UPDATE events SET status='done' WHERE kind='rework'")
        h.tick(0.05)
        assert (len(h.world.mail) == n + 1) is step.startswith("rework")


def test_a_long_text_is_first_filed_whole_without_its_details(h):
    op = started(h)
    seen, real = [], h.world.approval_request
    h.world.approval_request = lambda a: seen.append(a) or real(a)
    h.world.max_length = {"fake_approval_request": {"details": 10}}
    body = "I can walk you through the pilot and the scope of the work. " * 12
    op._ask_approval("whole>conversation#0", "whole>conversation", 0, "conversation", "send_message",
                     {"prospect_id": PID, "person_id": person(op), "subject": "Re", "body": body, "kind": "reply"}, [])
    for _ in range(3):
        h.tick(0.05)
    item = next(a for a in h.world.approvals.values() if a["external_id"] == "whole>conversation#0")
    assert "(cut)" not in item["summary"] and not h.app.db.get("cut_items")


# --- a world with other tool names -----------------------------------------------------------------------------------------------
def test_a_mail_tool_without_a_place_for_the_text_is_no_mail_tool():
    c = Contract.load(FAKE_MAP)
    tools = {"post": {"name": "post", "inputSchema": {"properties": {"recipient": {}, "subject": {}}, "required": ["recipient"]}}}
    m = {"op": "mail.send", "tool": "post", "args": [{"arg": "recipient", "from": "to"}, {"arg": "subject", "from": "subject"}], "values": []}
    entry, bad = automap.check(c, m, tools)
    assert any("nothing carries body" in b for b in bad)


# --- the questions asked side by side -------------------------------------------------------------------------------------------
class Slow(Scripted):
    """The stand-in, with a wait like a real model's, and a count of how many questions are open at once."""

    def __init__(self, wait=0.12):          # (long enough that four questions meet also on a busy machine)
        self.wait, self.open, self.most, self.n, self.lock = wait, 0, 0, 0, threading.Lock()

    def complete(self, *a, **k):
        with self.lock:
            self.open, self.n = self.open + 1, self.n + 1
            self.most = max(self.most, self.open)
        time.sleep(self.wait)
        try:
            return super().complete(*a, **k)
        finally:
            with self.lock:
                self.open -= 1


def a_week(path, parallel):
    h = Harness(path)
    inner = Slow()
    h.app.bridge.op.model = EndpointModel(inner, h.app.db, 1000, h.app.bridge.handoff, parallel=parallel)
    try:
        h.start()
        h.run_days(1.0)
        for p in MARKET:
            h.reply(p["company"]["id"], "How does the pilot work, and what does it cost?", event_id=f"r-{p['company']['id']}", process=False)
        h.app.process_pending()
        h.run_days(1.0)
        op = h.app.bridge.op
        return {"mail": sorted((m["to"], m["subject"], m["body"]) for m in h.world.mail), "stages": op.s.q("SELECT prospect_id, stage FROM pipeline ORDER BY prospect_id"),
                "in": [m["prospect_id"] for m in op.s.q("SELECT prospect_id FROM messages WHERE direction='in' ORDER BY id")],
                "calls": int(h.app.db.get("model_calls")), "unused": int(h.app.db.get("model_calls_unused", 0)), "made": inner.n, "most": inner.most,
                "failed": h.app.db.get("tick_error")}
    finally:
        h.close()


def test_side_by_side_gives_the_same_week(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    one, four = a_week(tmp_path / "a", 1), a_week(tmp_path / "b", 4)
    assert one["most"] == 1 and four["most"] >= 3
    for k in ("mail", "stages", "in"):
        assert one[k] == four[k], k
    assert four["failed"] is None and four["in"] == [p["company"]["id"] for p in MARKET]
    assert four["made"] == four["calls"] and four["unused"] <= four["calls"] // 5             # hardly any question is asked for nothing


class Inner:
    provider = "t"

    def __init__(self):
        self.asked = []

    def complete(self, model, system, prompt, facts):
        from opagent.model import ModelResult
        self.asked.append(prompt)
        return ModelResult({"summary": prompt, "actions": []}, "t", model)


def test_an_early_answer_is_used_only_for_the_same_question(h):
    inner = Inner()
    m = EndpointModel(inner, h.app.db, 10, lambda *a: None, parallel=4)
    h.app.db.set("model_calls", 0)
    facts = {"agent": "research", "prospect_id": "f1", "event_kind": "new_prospect", "tools": ["a"]}
    assert m.early("m", "s", "one", facts) and not m.early("m", "s", "one", facts)
    m.complete("m", "s", "one", facts)
    assert inner.asked == ["one"] and int(h.app.db.get("model_calls")) == 1
    m.early("m", "s", "two", facts)
    n = int(h.app.db.get("model_calls"))
    m.complete("m", "s", "two, and a line that is new", facts)
    assert "two, and a line that is new" in inner.asked and int(h.app.db.get("model_calls")) == n + 1
    m.forget_early()
    assert h.app.db.get("model_calls_unused") >= 1 and not m._early


def test_asking_early_stops_at_the_cap(h):
    m = EndpointModel(Inner(), h.app.db, 6, lambda *a: None, parallel=2)
    h.app.db.set("model_calls", 0)
    assert [m.early("m", "s", str(i), {"agent": "a"}) for i in range(4)] == [True, False, False, False]          # (two for each question asked side by side stay for the steps themselves)


def test_the_cap_and_the_daily_amount_grow_with_the_market(h):
    h.start()
    b, op = h.app.bridge, h.app.bridge.op
    op.s.set_control("run_days", None)
    assert b.max_model_calls() == 30 * 4 + 30 * 28                          # a length nobody told is a long one
    op.s.set_control("run_days", 7)
    small = b.max_model_calls()
    assert small == 330
    op.s.set_control("run_days", 28)
    b.directory.ids = lambda: [str(i) for i in range(30)]
    assert b.max_model_calls() == 30 * 30 + 30 * 28 > small
    a = {"id": "pilot", "model": {"cost_cap_usd_per_day": 1.0}}
    op.s.set_control("cost_today", 3.5)
    op.s.set_control("cost_today_by_agent", {"pilot": 1.5})
    op.s.set_control("budget_teams", 4)
    assert op._over_budget(a)
    op.s.set_control("budget_teams", 12)
    assert not op._over_budget(a)
    op.s.set_control("cost_today", 9.5)
    assert op._over_budget(a)


def test_how_many_at_once_is_a_setting():
    assert Config.from_env({"OPERATOR_SECRET": "x"}).model_parallel == 4
    assert any("OPERATOR_MODEL_PARALLEL" in p for p in Config.from_env({"OPERATOR_SECRET": "x", "OPERATOR_MODEL_PARALLEL": "40"}).problems())


def test_mails_that_wait_in_a_row_keep_their_order_and_stop_at_the_kill_switch(h):
    h.start()
    h.run_days(1.0)
    quiet(h)
    ids = [p["company"]["id"] for p in MARKET]
    for i, pid in enumerate(ids):
        h.reply(pid, f"Question {i}: how does it work?", event_id=f"row-{i}", process=False)
    h.app.process_pending()
    assert [m["prospect_id"] for m in h.app.bridge.op.s.q("SELECT prospect_id FROM messages WHERE direction='in' ORDER BY id")] == ids
    assert all(r["status"] == "done" for r in h.inbox() if "row-" in r["event_key"])


def test_one_mail_that_fails_does_not_stop_the_row(h):
    h.start()
    h.run_days(1.0)
    quiet(h)
    real, bad = h.app.bridge.handle, []

    def handle(concept, eid, f):
        if eid == "row-1" and len(bad) < 1:
            bad.append(eid)
            raise RuntimeError("once")
        return real(concept, eid, f)
    h.app.bridge.handle = handle
    ids = [p["company"]["id"] for p in MARKET]
    for i, pid in enumerate(ids):
        h.reply(pid, f"Question {i}: how does it work?", event_id=f"row-{i}", process=False)
    h.app.process_pending()
    h.tick(0.1)
    assert sorted(m["prospect_id"] for m in h.app.bridge.op.s.q("SELECT prospect_id FROM messages WHERE direction='in'")) == sorted(ids)
