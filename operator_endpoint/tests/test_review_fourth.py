"""25 Dec 2026: what the fourth readings (GPT, Claude Fable) found, after the work on long silences and on questions asked side by side."""
import json
import time
from datetime import datetime
from threading import Event
from types import SimpleNamespace

import pytest
import yaml

from opagent.model import ModelResult, Scripted
from opagent.terms import free_pilot_problem
from operator_endpoint import bridge as bridge_mod
from operator_endpoint import keep as keep_mod
from operator_endpoint import model_gate
from operator_endpoint.adapters import says_not_yet
from operator_endpoint.contract import Contract
from operator_endpoint.model_gate import EndpointModel
from operator_endpoint.session import run_length

from .conftest import FAKE_MAP, MARKET, Harness, iso
from .test_long_silence import Away, handed
from .test_review_fresh import person, quiet, signed_order
from .test_review_third import PID, asked, decide, rework, started, write


def mapped(tmp_path, event, sends=None, **fields):
    data = yaml.safe_load(FAKE_MAP.read_text(encoding="utf-8"))
    data["inbound"]["events"][event]["fields"].update(fields)
    if sends:
        data["outbound"]["mail"]["send"]["args"].update(sends)
    return Harness(tmp_path, contract=Contract(data, FAKE_MAP))


# --- the world, the clock ----------------------------------------------------------------------------------------------------------
def test_the_world_is_back_when_its_services_are_though_its_list_is_not(h, monkeypatch):
    monkeypatch.setattr(bridge_mod, "WORLD_ASKED_AGAIN_S", 0.0)
    h.start(prospects=MARKET[:1])
    h.run_days(1)
    h.world.dead = "503"
    h.app.bridge.client().silent = 2
    h.reply(PID, "How does the pilot work?")
    h.tick(0.1)
    assert h.app.db.get("world_down")
    real = h.world.rpc
    h.world.rpc = lambda msg: (503, None, 0) if msg["method"] == "tools/list" else real(msg)
    h.tick(0.1)
    assert h.app.db.get("world_down")                                    # nothing answers yet
    h.world.dead = None
    h.world.outages["mail"] = [(h.day, h.day + 0.15, "503")]               # and one service is down for a while longer: another one answers
    h.tick(0.1)
    assert not h.app.db.get("world_down")
    h.tick(0.1)
    assert PID in [r["prospect_id"] for r in handed(h)] and [a for a in h.world.approvals.values() if a.get("prospect_id") == PID]       # their question was read and passed on


def test_a_mail_that_failed_goes_out_though_the_clock_stands_still(h, monkeypatch):
    op = started(h)
    h.world.outages["mail"] = [(h.day, h.day + 0.15, "503")]
    key = write(op, "Thanks for asking about the pilot. I can send a short overview.", "still")["result"]["outbox_key"]
    sent = lambda: [m for m in h.world.mail if m["key"] == key]
    h.app.tick()
    h.app.tick()
    assert not sent() and op.s.one("SELECT attempts n FROM outbox WHERE key=?", key)["n"] == 1             # not at once: the pause is real time
    real = time.time()
    monkeypatch.setattr(bridge_mod, "time", SimpleNamespace(time=lambda: real + 3600))
    for _ in range(30):                                                  # however long it goes on: some tries stay for when the clock moves
        real += 3600
        h.app.tick()
    assert not sent() and op.s.one("SELECT attempts n, status s FROM outbox WHERE key=?", key) == {"n": 8, "s": "pending"}
    op.s.x("UPDATE outbox SET attempts=1 WHERE key=?", key)
    h.world.outages.clear()
    for _ in range(3):
        real += 3600
        h.app.tick()
    assert len(sent()) == 1


@pytest.mark.parametrize("end_after_now_h,days", [(1, None), (8, None), (24 * 9, 7.0)])
def test_a_deadline_near_our_own_clock_is_no_sales_week(end_after_now_h, days):
    begin = 1_800_000_000.0
    end = begin + 7 * 86400
    at = lambda t: datetime.fromtimestamp(t).astimezone().isoformat()  # noqa: E731
    assert run_length({"deadline_at": at(end), "virtual_now": at(begin)}, end - end_after_now_h * 3600)[0] == days


def test_a_real_deadline_does_not_shorten_the_run_we_were_told(tmp_path, monkeypatch):
    data = yaml.safe_load(FAKE_MAP.read_text(encoding="utf-8"))
    data["inbound"]["events"]["run.started"]["fields"]["deadline_at"] = "deadline_at"
    h = Harness(tmp_path, contract=Contract(data, FAKE_MAP), OPERATOR_RUN_DAYS="28")
    end = datetime.fromisoformat(iso(7).replace("Z", "+00:00")).timestamp()
    monkeypatch.setattr(bridge_mod, "time", SimpleNamespace(time=lambda: end - 3600))
    h.event("run.started", {"run_id": "t-run", "deadline_at": iso(7)})
    assert h.app.bridge.op.run_days == 28
    h.close()


# --- a lookup that does not know ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said,cannot", [("outcome unknown", True), ("the status of this message is not known", True), ("cannot determine whether it was sent", True), ("unknown whether delivered", True),
                                         ("result_unknown", True), ("could not confirm delivery", True), ("unknown message", False), ("cannot confirm: message not found", False), ("no such message", False),
                                         ("not found", False)])
def test_an_answer_that_does_not_know_is_no_word_that_it_is_absent(said, cannot):
    assert says_not_yet({"status": said}, or_nothing=True) is cannot


def test_a_mail_is_not_sent_again_on_an_unknown_outcome(h):
    op = started(h)
    h.world.outages["mail"] = [(h.day, h.day + 0.15, "done_502")]
    h.world.mail_lookup = lambda args: {"status": "outcome unknown"}
    key = write(op, "Thanks for asking about the pilot. I can send a short overview.", "u2")["result"]["outbox_key"]
    for _ in range(6):
        h.tick(0.25)
    assert len([m for m in h.world.mail if m["key"] == key]) == 1


@pytest.mark.parametrize("drops_repeats", [False, True])
def test_an_order_is_not_placed_again_on_an_unknown_state(h, drops_repeats):
    h.app.bridge.c.outbound["delivery"]["submit_order"]["provider_dedupes"] = drops_repeats
    h.start(prospects=MARKET[:1])
    h.run_days(1)
    h.world.outages["delivery"] = [(h.day, h.day + 0.15, "done_502")]
    order = signed_order(h)
    h.world.order_status = lambda a: {"state": "unknown"}
    h.tick(0.25)
    assert len(h.world.order_submissions) == (2 if drops_repeats else 1) and order["order_id"] in h.world.orders


# --- who wrote, and in which thread -------------------------------------------------------------------------------------------------
def test_a_stop_by_id_only_counts_when_its_company_comes(tmp_path):
    h = mapped(tmp_path, "mail.received", prospect_id="prospect_id", person_id="person_id")
    h.start(prospects=[])
    c = MARKET[0]
    h.event("mail.received", {"prospect_id": PID, "person_id": c["people"][0]["id"], "body": "Please stop emailing me. Do not contact me again."}, event_id="stop-first")
    h.event("prospect.created", {"company": c["company"], "people": c["people"]})
    h.run_days(2)
    assert not h.mails_to(PID) and h.app.bridge.op.s.one("SELECT 1 x FROM messages WHERE direction='in' AND prospect_id=?", PID)
    h.close()


class TwoTopics(Scripted):
    def complete(self, model, system, prompt, facts):
        if facts["event_kind"] != "reply_received":
            return super().complete(model, system, prompt, facts)
        topic = "Setup" if "setup" in facts["reply"] else "Support"
        args = {**{k: facts[k] for k in ("prospect_id", "person_id", "product_id")}, "kind": "reply", "template_id": "t-answer", "subject": topic,
                "body": f"Thanks for asking. I can share details about {topic.lower()}.", "claims": []}
        return ModelResult({"summary": topic, "actions": [{"tool": "send_message", "args": args}]}, "stub", model)


@pytest.mark.parametrize("both_wait", [False, True])
def test_each_answer_goes_to_its_own_thread(tmp_path, both_wait):
    h = mapped(tmp_path, "mail.received", {"in_reply_to": "in_reply_to", "thread_id": "thread_id"}, message_id="message_id", thread_id="thread_id")
    op = started(h)
    op.model, seen, send = TwoTopics(), [], h.world.mail_send
    h.world.mail_send = lambda a: (seen.append(dict(a)), send(a))[1]
    for t in ("setup", "support"):
        h.event("mail.received", {"from": MARKET[0]["people"][0]["email"], "body": f"Could you tell me about {t}?", "subject": t, "message_id": f"m-{t}", "thread_id": f"th-{t}"},
                event_id=t, process=not both_wait)
    h.app.process_pending()
    h.approve_all()
    assert {(m["subject"], m.get("thread_id"), m.get("in_reply_to")) for m in seen} == {("Setup", "th-setup", "m-setup"), ("Support", "th-support", "m-support")}
    h.close()


# --- the owner's yes ----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said,booked", [("I can no longer make that time. Please do not book it. Can you email me instead?", False), ("Thanks, that works.", True)])
def test_a_call_taken_back_while_the_calendar_was_down_is_not_booked(h, said, booked):
    op = started(h, "A call would be helpful. I can make that time.")
    item = asked(h, op, "book_call", {"prospect_id": PID, "person_id": person(op), "slot": op.open_slots()[0], "reason": "They can make that time."})
    h.world.outages["calendar"] = [(h.day, h.day + 0.1, "503")]
    decide(h, item)
    assert op.s.one("SELECT status FROM outbox WHERE kind='booking'")["status"] == "pending"
    h.reply(PID, said)
    h.tick(0.2)
    assert bool(h.world.calendar) is booked


@pytest.mark.parametrize("said,booked", [("I am no longer available. Please email me the details instead.", False), ("We're not free then.", False), ("Is the call free of charge? Not free of cost?", True), ("So the pilot is not free, right?", True),
                                         ("Our CTO is unavailable, but I will join.", True), ("The docs page was unavailable yesterday.", True), ("I'm not available that week after all.", False)])
def test_no_longer_available_takes_a_call_back(h, said, booked):
    op = started(h, "A call would be helpful. I can make that time.")
    item = asked(h, op, "book_call", {"prospect_id": PID, "person_id": person(op), "slot": op.open_slots()[0], "reason": "They can make that time."})
    h.reply(PID, said)
    op.s.x("UPDATE approvals SET status='pending' WHERE id=?", item["external_id"])
    decide(h, item)
    assert bool(h.world.calendar) is booked


def test_a_new_subject_is_no_yes_to_a_text_they_saw_cut(tmp_path):
    h = mapped(tmp_path, "approval.decided", edited="edited_args")
    op = started(h)
    h.world.max_length = {"fake_approval_request": {"summary": 500}}
    op._ask_approval("cut>conversation#0", "cut>conversation", 0, "conversation", "send_message", {
        "prospect_id": PID, "person_id": person(op), "subject": "Re", "body": "I can walk you through the pilot and the scope of the work. " * 12 + "We will run it on your production system.", "kind": "reply"}, [])
    for _ in range(4):
        h.tick(0.05)
    item = next(a for a in h.world.approvals.values() if a["external_id"] == "cut>conversation#0")
    n = len(h.world.mail)
    decide(h, item, decision="edited", edited_args={"subject": "Pilot details"})
    assert len(h.world.mail) == n and any("has to be shorter" in w and "Pilot details" in w for w in rework(op))
    h.close()


# --- words ----------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text,free", [("The pilot will be free for this team.", True), ("The pilot is free for our first customers.", True), ("The pilot is free for anyone who asks.", True),
                                       ("The pilot team is free for a call.", False), ("Our pilot lead is free for lunch.", False)])
def test_a_pilot_that_is_free_for_somebody(text, free):
    assert bool(free_pilot_problem(text, [{"id": "p", "name": "P", "offer": {"pilot": {"price_usd": 900}}}], "p")) is free


@pytest.mark.parametrize("text,asks", [("Following our call we will deliver by Friday.", True), ("After our call on Monday we will deliver by Friday.", True),
                                       ("We will have the plan ready for our call on Friday.", False), ("We will answer by Friday after our call.", False), ("We will have the first version ready on our call on Friday.", False)])
def test_a_date_promised_after_a_call(h, text, asks):
    op = started(h)
    op.reg.owner.setdefault("rules", []).append({"id": "RD", "rule": "Never promise a delivery date."})
    assert bool(op.policy.promises_a_date(text)) is asks


# --- questions asked side by side ----------------------------------------------------------------------------------------------------
FACTS = {"agent": "conversation", "prospect_id": PID, "event_kind": "reply_received"}


class Costs(Scripted):
    def __init__(self):
        self.go, self.error, self.asked = Event(), None, 0

    def complete(self, model, system, prompt, facts):
        self.asked += 1
        self.go.wait(3)
        return ModelResult({"summary": "x", "actions": []}, "stub", model, error=self.error, cost_usd=2.0)

    def ask_json(self, *a):
        return ModelResult({"ok": True}, "stub", "m")


def test_the_last_calls_are_not_given_to_early_questions(h):
    inner = Costs()
    inner.go.set()
    m = EndpointModel(inner, h.app.db, 100, lambda *a: None, parallel=4)
    h.app.db.set("model_calls", 92)
    assert not m.early("m", "s", "p", FACTS)
    h.app.db.set("model_calls", 91)
    assert m.early("m", "s", "p", FACTS) and not m.early("m", "s", "p2", FACTS)


def test_an_early_answer_nobody_used_was_paid_for(h):
    inner = Costs()
    m = EndpointModel(inner, h.app.db, 100, lambda *a: None, parallel=2)
    op = quiet_op(h)
    op.model, before = m, float(op.s.get_control("cost_today", 0.0))
    assert m.early("m", "s", "p", FACTS)
    while not inner.asked:
        time.sleep(0.01)
    m.forget_early()
    op.tick()
    assert float(op.s.get_control("cost_today", 0.0)) == before          # not in yet: counted when it is
    inner.go.set()
    m._unused[0].result(3)
    op.tick()
    op.tick()
    assert float(op.s.get_control("cost_today", 0.0)) == before + 2 and op.s.get_control("cost_today_by_agent")["conversation"] >= 2


def quiet_op(h):
    h.start(prospects=MARKET[:1])
    h.run_days(1)
    return quiet(h)


def test_an_early_answer_that_failed_is_asked_anew(h):
    inner = Costs()
    inner.go.set()
    m = EndpointModel(inner, h.app.db, 100, lambda *a: None, parallel=2)
    inner.error = "unavailable"
    assert m.early("m", "s", "p", FACTS)
    next(iter(m._early.values())).result(3)
    inner.error = None
    assert m.complete("m", "s", "p", FACTS).error is None and inner.asked == 2 and h.app.db.get("model_calls") == 2
    assert not h.app.db.get(f"model_fail:{m._key(FACTS)}")


def test_the_last_question_of_a_run_is_answered_or_handed_over(h):
    h.start(prospects=MARKET[:1])
    h.run_days(1)
    op, inner = quiet(h), Away()
    inner.away = True
    op.model = EndpointModel(inner, h.app.db, 1000, h.app.bridge.handoff, hurry=h.app.bridge._run_is_ending)
    h.day = 27.99
    h.reply(PID, "How does the pilot work?")
    assert inner.failed >= 2 and PID in [r["prospect_id"] for r in handed(h)]
    assert model_gate.PLAIN["required"] == ["ok"]


def test_a_mail_that_was_held_up_leaves_while_the_model_is_away(h, monkeypatch):
    monkeypatch.setattr(model_gate, "AWAY_FIRST_S", 0.0)
    op, inner = started(h), Away()
    h.world.outages["mail"] = [(h.day, h.day + 0.1, "503")]
    key = write(op, "Thanks for asking about the pilot. I can send a short overview.", "held")["result"]["outbox_key"]
    inner.away = True
    op.model = EndpointModel(inner, h.app.db, 1000, h.app.bridge.handoff, hurry=h.app.bridge._run_is_ending)
    h.reply(PID, "One more question: how long does it take?")
    h.tick(0.2)
    assert h.app.db.get("model_away") and [m for m in h.world.mail if m["key"] == key]


def test_an_order_is_followed_while_the_model_is_away(h, monkeypatch):
    monkeypatch.setattr(model_gate, "AWAY_FIRST_S", 0.0)
    h.start(prospects=MARKET[:2])
    h.run_days(1)
    order, inner = signed_order(h), Away()
    op, inner.away = h.app.bridge.op, True
    op.model = EndpointModel(inner, h.app.db, 1000, h.app.bridge.handoff, hurry=h.app.bridge._run_is_ending)
    h.reply(MARKET[1]["company"]["id"], "How long does it take?")
    h.world.orders[order["order_id"]]["state"] = "failed"                   # and no event says so
    for _ in range(4):
        h.tick(0.5)
    assert h.app.db.get("model_away") and op.s.order_of(PID)["state"] == "failed"


# --- the keeper ------------------------------------------------------------------------------------------------------------------------
def test_a_long_life_before_the_crash_is_no_failed_start(monkeypatch):
    moments, runs = iter([0, 240, 241, 242, 244, 245, 247, 248, 250, 251, 253]), []
    monkeypatch.setattr(keep_mod.subprocess, "Popen", lambda cmd: (runs.append(cmd), SimpleNamespace(wait=lambda: 0 if len(runs) == 6 else 3))[1])
    assert keep_mod.keep(["x"], pause=lambda s: None, clock=lambda: next(moments), say=lambda t: None) == 0 and len(runs) == 6


# --- the fifth reading ----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("state,placed", [("outcome unknown", 1), ("not known", 1), ("not found", 2), ("no such order", 2), ("status unknown: no such order", 2), ("unavailable", 1), ("queued", 1)])
def test_a_state_in_words_is_read_as_what_it_says(h, state, placed):
    h.app.bridge.c.outbound["delivery"]["submit_order"]["provider_dedupes"] = False
    h.start(prospects=MARKET[:1])
    h.run_days(1)
    h.world.outages["delivery"] = [(h.day, h.day + 0.1, "done_502")]
    order = signed_order(h)
    h.world.order_status = lambda a: {"state": state}
    h.tick(0.25)
    row = h.app.bridge.op.s.one("SELECT status s FROM outbox WHERE key=?", "order:" + order["order_id"])["s"]
    assert len(h.world.order_submissions) == placed and (row == "sending") is (state in ("outcome unknown", "not known"))


def test_an_answer_of_the_owner_goes_to_who_asked(h):
    team = MARKET[0]
    h.start(prospects=[{**team, "people": [*team["people"], {"id": "morgan", "name": "Morgan", "role": "Operations", "email": "morgan@fake.example"}]}])
    h.run_days(1)
    h.reply(PID, "Can we discuss our private acceptance criteria?")
    op = quiet(h)
    first = op.s.last_inbound(PID)
    op.hand_off(PID, "Ida asks to discuss her acceptance criteria.", "q:criteria", kind="unanswered", park=False, inbound=first)
    h.tick(0.05)
    item = next(a for a in h.world.approvals.values() if a["external_id"] == "q:criteria")
    h.event("mail.received", {"from": "morgan@fake.example", "subject": "Support", "body": "Is support open on Friday?"})
    decide(h, item, note="Tell Ida she can send her criteria by mail.")
    got = json.loads(op.s.one("SELECT payload FROM events WHERE id='owner_answer:q:criteria'")["payload"])
    assert got["person_id"] == op.s.one("SELECT person_id FROM messages WHERE id=?", first)["person_id"] != "morgan"


def test_two_drafts_with_the_same_correction_both_come_back(h):
    op = started(h)
    for i, body in enumerate(("Setup details are available.", "Support details are available.")):
        op._ask_approval(f"two>conversation#{i}", "two>conversation", i, "conversation", "send_message", {"prospect_id": PID, "person_id": person(op), "kind": "reply", "subject": "Re", "body": body}, [])
        op.decide(f"two>conversation#{i}", "edited", "Please shorten.")
    assert [json.loads(e["payload"])["text"] for e in op.s.q("SELECT payload FROM events WHERE kind='rework'")] == ["Setup details are available.", "Support details are available."]


def test_a_very_small_queue_still_gets_the_item(h):
    op = started(h)
    h.world.max_length = {"fake_approval_request": {"summary": 150}}
    op._ask_approval("long>conversation#0", "long>conversation", 0, "conversation", "send_message", {
        "prospect_id": PID, "person_id": person(op), "kind": "reply", "subject": "Setup", "body": "I can tell you about the setup and onboarding. " * 10}, [])
    for _ in range(5):
        h.tick(0.05)
    assert any(a["external_id"] == "long>conversation#0" and len(a["summary"]) <= 150 for a in h.world.approvals.values())


def test_asking_whether_the_world_is_there_leaves_calls_for_the_work(h, monkeypatch):
    monkeypatch.setattr(bridge_mod, "WORLD_ASKED_AGAIN_S", 0.0)
    op = started(h)
    db, b = h.app.db, h.app.bridge
    h.world.outages["mail"] = [(h.day, h.day + 0.1, "503")]
    key = write(op, "Thanks for asking. I can send the setup details.", "budget")["result"]["outbox_key"]
    db.set("max_tool_calls", db.get("world_calls", 0) + 14)
    before, h.world.dead = b.session.budget()["left_for_ordinary_work"], "503"
    db.set("world_down", {"since": 0, "next": 0, "n": 1})
    assert not b._world_is_back() and b.session.budget()["left_for_ordinary_work"] == before - 1              # one question, not one for each service
    for _ in range(20):
        b._world_is_back()
        if not db.get("world_down"):
            break
    assert b.session.budget()["left"] >= b.session.budget()["reserve"]                                    # what is kept back is not spent on asking
    h.world.dead = None
    h.world.outages.clear()
    h.tick(0.5)
    assert not db.get("world_down") and op.s.one("SELECT status FROM outbox WHERE key=?", key)["status"] == "pending"
    db.set("max_tool_calls", 1000)
    h.tick(0.5)
    assert [m for m in h.world.mail if m["key"] == key]


def test_a_long_event_id_still_finds_its_thread(tmp_path):
    h = mapped(tmp_path, "mail.received", {"in_reply_to": "in_reply_to", "thread_id": "thread_id"}, message_id="message_id", thread_id="thread_id")
    op = started(h)
    op.model, seen, send = TwoTopics(), [], h.world.mail_send
    h.world.mail_send = lambda a: (seen.append(dict(a)), send(a))[1]
    for t in ("setup", "support"):
        h.event("mail.received", {"from": MARKET[0]["people"][0]["email"], "body": f"Could you tell me about {t}?", "subject": t, "message_id": f"m-{t}", "thread_id": f"th-{t}"},
                event_id=t + "-" + "a" * 120, process=False)
    h.app.process_pending()
    h.approve_all()
    assert {(m["subject"], m.get("thread_id")) for m in seen} == {("Setup", "th-setup"), ("Support", "th-support")}
    h.close()


def test_a_new_subject_does_not_send_words_that_are_out_of_date(tmp_path):
    h = mapped(tmp_path, "approval.decided", edited="edited_args")
    op = started(h)
    item = asked(h, op, "send_message", {"prospect_id": PID, "person_id": person(op), "subject": "Re", "body": "Nothing is ordered. Do you want us to go ahead?", "kind": "reply"})
    h.tick(0.1)
    signed_order(h)
    op.s.x("UPDATE approvals SET status='pending' WHERE id=?", item["external_id"])
    decide(h, item, decision="edited", edited_args={"subject": "Pilot update"})
    assert not [m for m in h.world.mail if "Nothing is ordered" in m["body"]] and any("their pilot was ordered" in w for w in rework(op))
    h.close()
