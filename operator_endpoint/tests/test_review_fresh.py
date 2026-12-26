"""25 Dec 2026: a reader who had never seen this code looked for worlds in which it would fail. Each case here is one it showed: answers of a
world in other forms than ours, an owner's words in other fields, one missing tool that stopped everything."""
import copy
import json
import time

import pytest
import yaml

from opagent import terms
from opagent.executor import OWNER_SAID_NO
from opagent.ownerwords import wants_another_text
from opagent.services import SendRefused, ServiceDown
from operator_endpoint import brief, worldread
from operator_endpoint.adapters import due_again, says_not_found
from operator_endpoint.contract import Contract, owner_words
from operator_endpoint.session import NoSuchTool
from operator_endpoint.world_client import RunEnded, WorldClient, says_taken

from .conftest import FAKE_MAP, MARKET, REAL_MAP, Harness, iso

PID = MARKET[0]["company"]["id"]


def quiet(h):
    op = h.app.bridge.op
    op.s.x("UPDATE approvals SET status='cancelled' WHERE status='pending'")
    op.s.x("UPDATE events SET status='done' WHERE status='pending'")
    return op


def person(op, pid=PID):
    return next(iter(op.dir.get(pid)))


def signed_order(h):
    h.reply(PID, "Yes, we would like the pilot. Please go ahead.")
    op = quiet(h)
    op.s.upsert_pipe(PID, stage="pilot_signed", product_id="delivery-harness")
    return op.perform("pilot", f"test:{PID}>pilot", 0, "order_pilot", {"prospect_id": PID, "product_id": "delivery-harness",
                                                                    "decider_person_id": person(op), "request_text": "pilot of three changes"})


# --- one thing that fails does not stop the rest --------------------------------------------------------------------------------
def test_a_world_without_an_order_status_tool_goes_on(tmp_path):
    data = yaml.safe_load(FAKE_MAP.read_text(encoding="utf-8"))
    del data["outbound"]["delivery"]["order_status"]
    h = Harness(tmp_path, contract=Contract(data, FAKE_MAP))
    try:
        h.start()
        h.run_days(1.0)
        signed_order(h)
        assert list(h.world.orders)
        h.tick(0.3)
        assert h.app.db.get("tick_error") is None
    finally:
        h.close()


def test_a_step_that_fails_does_not_keep_the_owner_from_hearing(h):
    h.start()
    h.run_days(1.0)
    op = quiet(h)
    op.hand_off(PID, "They ask for a call at night. May we?", "q:night", kind="owner_question", park=False)
    op.tick = lambda **k: 1 / 0
    h.tick(0.1)
    assert "ZeroDivisionError" in h.app.db.get("tick_error")
    assert any("at night" in json.dumps(a) for a in h.world.approvals.values())
    assert any("a step of the agent failed" in n for n in h.app.status()["notes"])
    assert not h.app.db.one("SELECT 1 FROM handoffs WHERE key LIKE 'tick:%'")
    for _ in range(6):
        h.app.tick()
    assert h.app.db.one("SELECT 1 FROM handoffs WHERE key='tick:ZeroDivisionError'")


def test_an_open_order_is_not_asked_about_at_every_pass(h):
    h.start()
    h.run_days(1.0)
    signed_order(h)
    asked = lambda: sum(c["tool"] == "fake_order_status" for c in h.world.calls)       # noqa: E731
    before = asked()
    for _ in range(40):
        h.app.tick()
    assert asked() - before <= 2


def test_asking_again_waits_longer_each_time_but_goes_with_the_runs_time():
    polled = {}
    assert due_again(polled, "a", 0.0) and not due_again(polled, "a", 0.0)
    assert due_again(polled, "a", 0.2 * 86400) and polled["a"]["n"] == 2
    assert polled["a"]["wall"] - time.time() > 45


# --- the world's list of tools --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("how", ["refused", "empty"])
def test_the_list_of_tools_is_asked_for_again(h, how):
    real, n = h.world.rpc, []

    def rpc(msg):
        if msg.get("method") == "tools/list" and not n:
            n.append(1)
            return (409, {"error": "run is not started yet"}, 0) if how == "refused" else (200, {"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": []}}, 0)
        return real(msg)
    h.world.rpc = rpc
    h.start()
    b = h.app.bridge
    assert b.db.get("world_tool_names") is None and b._tools_next > time.time()
    b._tools_next = 0.0
    h.tick(0.1)
    assert b.db.get("world_tool_names") and b._tools_next is None


def test_without_names_everything_waits_and_the_owner_hears(tmp_path):
    h = Harness(tmp_path, contract=Contract.load(REAL_MAP))
    try:
        b = h.app.bridge
        b.db.set("world_url", "http://world.test/mcp")
        b.session.learn_tools = lambda client: False
        with pytest.raises(NoSuchTool):
            b.session.allow(b.c.outbound["mail"]["send"]["tool"])
        for _ in range(5):
            b._tools_next = 0.0
            b._learn_tools()
        assert b._tools_next > time.time() and b.db.one("SELECT 1 FROM handoffs WHERE key='tools:waiting'")
        for _ in range(40):                                 # a door that is shut for hours opens one day: never the last question
            b._tools_next = 0.0
            b._learn_tools()
            assert time.time() < b._tools_next <= time.time() + 120.0
        assert not b.db.one("SELECT 1 FROM handoffs WHERE key='tools:none'")
    finally:
        h.close()


# --- answers of the world in other words ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("text,yes", [("order not found", True), ("no message with this key", True), ("Unknown order id", True), ("HTTP 404 no such record", True), ("order o-1 is not known", True),
                                      ("bad arguments", False), ("Tool not found", False), ("404 Not Found", False), ("session not found", False), ("fake_order_status: Tool not found", False),
                                      ("JSON-RPC -32601: Method not found", False), ("not found", False)])
def test_a_lookup_that_says_not_found_has_answered(text, yes):
    assert says_not_found(SendRefused("validation", text)) is yes


def test_a_refused_key_or_an_ended_run_is_no_not_found():
    assert not says_not_found(SendRefused("auth", "user not found")) and not says_not_found(RunEnded("run not found: run_ended"))


@pytest.mark.parametrize("answer,ok", [({"ok": True}, True), ({"sent": True}, True), ({"status": "processed", "message_id": "m1"}, True), ({"status": "success"}, True),
                                       ({"status": "bounced", "message_id": "m1"}, False), ({"status": "not sent", "message_id": "m1"}, False), ({"status": "strange"}, None),
                                       ({"ok": True, "sent": False, "reason": "opted out"}, False), ({"ok": True, "delivered": False}, False), ({"sent": True, "delivered": False}, True),
                                       ({"status": "pending_approval", "message_id": "m1"}, False), ({"status": "skipped", "message_id": "m1"}, False), ({"status": "opted_out", "message_id": "m1"}, False)])
def test_a_mail_that_went_out_is_read_as_sent(h, answer, ok):
    h.start(MARKET[:1])
    h.run_days(0.5)
    op, real = quiet(h), h.world.mail_send
    h.world.mail_send = lambda a: (real(a), answer)[1]
    mail = {"prospect_id": PID, "person_id": person(op), "subject": "Re", "body": "Thank you, I will look into it."}
    if ok:
        assert op.mail.send("k1", mail) == "delivered"
    else:                                      # None: it says neither yes nor no, so it is looked up
        with pytest.raises(ServiceDown) as e:
            op.mail.send("k1", mail)
        assert isinstance(e.value, SendRefused) is (ok is False)


TAKEN = ["This time is unavailable.", "Slot already taken, please try again with another time.", "The owner is busy at that time.", "That slot is no longer available",
         "10:00 is unavailable", "Mira is busy", "Conflict: overlaps with another meeting; try again"]
DOWN = ["The calendar service is unavailable, try again", "Service temporarily unavailable for this time", "503 busy", "Too many requests at this time: busy", "timed out",
        "Mail is unavailable", "The calendar is down, please try another time", "The meeting API is unavailable", "Calendar is busy", "At this time mail is unavailable", "Your slot is unavailable now: the server is overloaded"]


@pytest.mark.parametrize("text", TAKEN)
def test_a_time_that_is_taken_is_a_refusal(text):
    assert says_taken(text)
    for result in ({"isError": True, "content": [{"type": "text", "text": text}]}, {"structuredContent": {"status": "unavailable", "message": text}}):
        with pytest.raises(SendRefused):
            client(result).call("book", {})


@pytest.mark.parametrize("text", DOWN)
def test_a_service_that_is_down_is_an_outage(text):
    assert not says_taken(text)
    with pytest.raises(ServiceDown) as e:
        client({"isError": True, "content": [{"type": "text", "text": text}]}).call("book", {})
    assert not isinstance(e.value, SendRefused)


def test_only_the_calendar_answers_about_a_time():
    """"Mail is busy, try again at another time" is an outage: the mail goes out later."""
    for tool in ("send_mail", "order"):
        with pytest.raises(ServiceDown) as e:
            client({"isError": True, "content": [{"type": "text", "text": "Mail is busy, please try again at another time"}]}).call(tool, {})
        assert not isinstance(e.value, SendRefused)


def test_a_mail_that_was_held_back_for_its_number_is_tried_again(h):
    h.start(MARKET[:1])
    h.run_days(0.5)
    op = quiet(h)
    h.world.mail_send = lambda a: {"status": "rate_limited", "message_id": "m1"}
    with pytest.raises(ServiceDown) as e:
        op.mail.send("k1", {"prospect_id": PID, "person_id": person(op), "subject": "Re", "body": "Thank you."})
    assert not isinstance(e.value, SendRefused)


def client(result):
    class T:
        session_id = None

        def post(self, msg):
            return 200, "application/json", json.dumps({"jsonrpc": "2.0", "id": msg.get("id"), "result": result if msg["method"] == "tools/call" else {}})
    c = WorldClient(T())
    c.books = lambda tool: tool == "book"
    return c


# --- the owner's words, wherever the queue puts them ----------------------------------------------------------------------------
def test_the_note_and_the_change_are_found_under_any_name():
    assert owner_words({"comment": "Yes, 1 March works."}) == ("Yes, 1 March works.", None)
    assert owner_words({"note": "", "comments": [{"author": "me", "text": "Fine."}]}, "") == ("Fine.", None)
    assert owner_words({"approval": {"response": "Yes."}}) == ("Yes.", None)
    assert owner_words({"edited_text": "New."}) == ("", {"body": "New."})
    assert owner_words({"edited_args": {"text": "New.", "subject": "S"}}) == ("", {"subject": "S", "body": "New."})
    assert owner_words({"edits": [{"field": "body", "value": "New."}]}) == ("", {"body": "New."})
    assert owner_words({"note": "OK", "changes": "Take the date out"}, "OK") == ("OK Take the date out", None)
    assert owner_words({"edited": True}) == ("", None)
    assert owner_words({"edited_args": {"details": {"body": "New."}}}) == ("", {"body": "New."})
    assert owner_words({"edited_args": '{"body": "New."}'}) == ("", {"body": "New."})
    assert owner_words({"edits": {"body": {"old": "Old.", "new": "New."}}}) == ("", {"body": "New."})
    assert owner_words({"body": "New."}, was_edited=True) == ("", {"body": "New."}) and owner_words({"body": "Ours."}) == ("", None)
    assert owner_words({"response": "acknowledged"}) == ("", None)
    assert owner_words({"decision": {"value": "approved", "reason": "No dates."}}) == ("No dates.", None)


@pytest.mark.parametrize("word", ["seen", "acknowledged", "closed", "done"])
def test_seen_is_no_answer_yet(h, word):
    """The queue says first that the owner has seen the question; their answer comes later and still counts."""
    h.start()
    h.run_days(1.0)
    op, a = asked(h)
    h.event("approval.decided", {"approval_id": a["id"], "decision": word}, event_id="d1")
    assert op.s.one("SELECT status FROM approvals WHERE id=?", f"q:{PID}>conversation#0")["status"] == "pending"
    assert not h.app.db.one("SELECT 1 FROM handoffs WHERE key LIKE 'decision-word:%'")
    h.event("approval.decided", {"approval_id": a["id"], "decision": "answered", "note": "Yes, 1 March works."}, event_id="d2")
    assert answers(op) == ["Yes, 1 March works."]


def asked(h):
    h.reply(PID, "Could you start on 1 March?")
    op = quiet(h)
    op._agent_hand_off(PID, "They ask whether we can start on 1 March. Can we?", f"q:{PID}>conversation", 0, "conversation")
    h.tick(0.05)
    return op, next(a for a in h.world.approvals.values() if a["external_id"] == f"q:{PID}>conversation#0")


def answers(op):
    return [json.loads(e["payload"])["answer"] for e in op.s.q("SELECT payload FROM events WHERE kind='owner_answer'")]


@pytest.mark.parametrize("said,heard", [({"decision": "rejected", "note": "No, the earliest start is 15 March."}, True), ({"decision": "answered", "note": "Yes, 1 March works."}, True),
                                        ({"decision": "approved", "response": "Yes, 1 March works."}, True), ({"decision": "rejected", "note": "No."}, False),
                                        ({"decision": "expired"}, False), ({"decision": "rejected", "note": "Duplicate, already answered."}, False), ({"decision": "rejected", "note": "Please ask Tom about this one first."}, False),
                                        ({"decision": "rejected", "note": "n/a"}, False), ({"decision": "approved", "note": "They ask whether we can start on 1 March. Can we?"}, False)])
def test_the_owners_answer_reaches_the_agents(h, said, heard):
    h.start()
    h.run_days(1.0)
    op, a = asked(h)
    h.event("approval.decided", {"approval_id": a["id"], **said}, event_id="d1")
    h.tick(0.1)
    assert bool(answers(op)) is heard
    assert op.s.one("SELECT status FROM approvals WHERE id=?", f"q:{PID}>conversation#0")["status"] != "pending"


def test_done_is_no_yes_to_a_mail(h):
    h.start()
    h.run_days(1.0)
    op, a = mail_waiting(h)
    n = len(h.world.mail)
    h.event("approval.decided", {"approval_id": a["id"], "decision": "done"}, event_id="d1")
    h.tick(0.1)
    assert len(h.world.mail) == n and op.s.one("SELECT status FROM approvals WHERE id='m1>conversation#0'")["status"] == "pending"


def mail_waiting(h, step="m1>conversation"):
    h.reply(PID, "How does it work?")
    op = quiet(h)
    op._ask_approval(f"{step}#0", step, 0, "conversation", "send_message", {
        "prospect_id": PID, "person_id": person(op), "subject": "Re", "body": "Thank you for asking. We will be ready by Tuesday.", "kind": "reply"}, [])
    h.tick(0.05)
    return op, next(a for a in h.world.approvals.values() if a["external_id"] == f"{step}#0")


def test_the_owners_new_text_goes_out(h):
    h.start()
    h.run_days(1.0)
    op, a = mail_waiting(h)
    h.event("approval.decided", {"approval_id": a["id"], "decision": "edited", "edited_text": "Thank you for asking. We will tell you the date."}, event_id="d1")
    h.tick(0.1)
    assert h.world.mail[-1]["body"].startswith("Thank you for asking. We will tell you the date.")


@pytest.mark.parametrize("said", [{"decision": "approved_with_changes", "note": "Take the second sentence out, we do not promise that."},
                                  {"decision": "approved", "note": "OK, but do not mention the Tuesday date."}])
def test_a_change_in_words_goes_back_to_the_writer(h, said):
    h.start()
    h.run_days(1.0)
    op, a = mail_waiting(h)
    n = len(h.world.mail)
    op.tick = lambda: 0
    h.event("approval.decided", {"approval_id": a["id"], **said}, event_id="d1")
    assert not any("Tuesday" in m["body"] for m in h.world.mail[n:])
    back = json.loads(op.s.one("SELECT payload FROM events WHERE id='rework:m1>conversation'")["payload"])
    assert back["why"].startswith(OWNER_SAID_NO) and said["note"] in back["why"]


def test_an_edit_without_words_is_asked_again(h):
    h.start()
    h.run_days(1.0)
    op, a = mail_waiting(h)
    n = len(h.world.mail)
    h.event("approval.decided", {"approval_id": a["id"], "decision": "edited"}, event_id="d1")
    assert len(h.world.mail) == n
    assert op.s.one("SELECT COUNT(*) n FROM approvals WHERE step_id='m1>conversation' AND status='pending'")["n"] == 1


def test_our_own_text_cut_short_is_no_change(h):
    h.start()
    h.run_days(1.0)
    op, a = mail_waiting(h)
    h.event("approval.decided", {"approval_id": a["id"], "decision": "approved", "final_args": {"body": "Thank you for asking. We will …"}}, event_id="d1")
    h.tick(0.1)
    assert any(m["body"].startswith("Thank you for asking. We will be ready by Tuesday.") for m in h.world.mail)


def test_a_new_correction_to_a_corrected_mail_counts(h):
    h.start()
    h.run_days(1.0)
    op, a = mail_waiting(h, "rework:m1>conversation")
    op.s.add_event("rework:m1", "rework", {"prospect_id": PID, "why": f"{OWNER_SAID_NO}: Shorter, please"}, log_duplicate=False)
    n, op.tick = len(h.world.mail), lambda: 0
    h.event("approval.decided", {"approval_id": a["id"], "decision": "approved", "note": "Fine, but say Wednesday, not Tuesday."}, event_id="d1")
    assert len(h.world.mail) == n and "Wednesday" in json.loads(op.s.one("SELECT payload FROM events WHERE id='rework:rework:m1>conversation'")["payload"])["why"]


def test_a_yes_to_the_corrected_mail_sends_it(h):
    """The owner may write the same note again: a mail that was already corrected for it goes out."""
    h.start()
    h.run_days(1.0)
    op, a = mail_waiting(h, "rework:m1>conversation")
    h.event("approval.decided", {"approval_id": a["id"], "decision": "approved", "note": "Do not mention prices."}, event_id="d1")
    h.tick(0.1)
    assert any("ready by Tuesday" in m["body"] for m in h.world.mail)


@pytest.mark.parametrize("note,yes", [("OK, but do not mention the Tuesday date.", True), ("Take the second sentence out.", True), ("Please leave out the audit", True),
                                      ("Fine. Add a sentence on refunds.", True), ("Good.", False), ("Yes, no need to change the text.", False), ("Send it. Take good care of them.", False),
                                      ("Fine, I'd leave it as it is.", False), ("Go ahead, they will take the pilot.", False),
                                      ("Change Tuesday to Wednesday, then send.", True), ("Approved, but without the Tuesday date.", True), ("OK but do not give a date", True),
                                      ("Send it, but say Wednesday, not Tuesday.", True), ("Fine, but no Tuesday promise please.", True), ("Please tone it down a little.", True),
                                      ("Approved with one change: Wednesday.", True), ("Approved. Please don't write to them again after this.", False),
                                      ("Fine. Glad you don't mention the price yet.", False), ("Never quote below 900.", False), ("Good, thank you! No problem.", False),
                                      ("Approved. Next time do not mention Tuesday.", False), ("Yes. Drop the follow-up if they answer.", False), ("Good. Don't mention it.", False)])
def test_which_notes_ask_for_other_words(note, yes):
    assert wants_another_text(note, "Hi Ana, thank you for asking. We will be ready by Tuesday. The audit takes a week.") is yes


# --- people who do not want to hear from us -------------------------------------------------------------------------------------
@pytest.mark.parametrize("mark", [{"do_not_contact": True}, {"doNotContact": "yes"}, {"contact_status": "opted_out"}, {"status": "do-not-contact"}, {"opted_out_at": "2026-11-02"},
                                  {"tags": ["enterprise", "DNC"]}, {"unsubscribed": 1}, {"consent": "withdrawn"}, {"contact_preferences": {"do_not_contact": True}},
                                  {"suppressed": True}, {"status": "opted out of email"}, {"do_not_contact": {"value": True}}])
def test_a_mark_counts_on_the_person_and_on_the_company(mark):
    zoe = {"id": "p", "name": "Zoe"}
    c = worldread.company_of({"id": "c1", "name": "A", "contacts": [{**zoe, **mark}]})
    assert c["people"][0]["no_contact"] and not c["no_contact"]
    c = worldread.company_of({"id": "c1", "name": "A", "contacts": [zoe], **mark})
    assert c["no_contact"]
    assert worldread.merge(c, worldread.company_of({"id": "c1", "name": "A", "contacts": [zoe]}))["no_contact"]


@pytest.mark.parametrize("mark", [{"do_not_contact": False}, {"opted_out": "no"}, {"opt_out_url": "https://x.example/out"}, {"status": "active"}, {"email_opt_in": True},
                                  {"opt_out_policy": "one click"}, {"newsletter_opt_in": False}, {"opted_out_at": None}, {"tags": ["design"]},
                                  {"email_opt_in": False}, {"is_subscribed": False}, {"consent": False}, {"dnc_status": "clear"}, {"dnc_checked": True}, {"no_contact_since": "2026-06-01"},
                                  {"do_not_contact": {"value": False}}, {"opt_out_status": "not_opted_out"}])
def test_what_is_no_mark(mark):
    assert not worldread.no_contact({"id": "p", "name": "Zoe", **mark})


def test_nobody_is_written_to_at_a_company_that_opted_out(h):
    h.start()
    b = h.app.bridge
    b._take_in(worldread.company_of({"id": "z1", "name": "Zed", "do_not_contact": True, "contacts": [{"id": "zp1", "name": "Zoe", "role": "CTO", "email": "zoe@z1.example"}]}))
    assert b.op.policy.opted_out("z1", "zp1")
    ev = b.c._normal("new_prospect", {"fields": {"prospect_id": "id", "people": {"path": "people", "item": {"id": "id", "name": "name"}}}},
                     {"id": "z2", "people": [{"id": "a", "name": "A", "opted_out": True}, {"id": "b", "name": "B"}]}, "e", "prospect.created")
    b.handle("new_prospect", "e", ev.fields)
    assert b.op.policy.opted_out("z2", "a") and not b.op.policy.opted_out("z2", "b")


def _people(n, **mark):
    return {"id": f"m{n}", "name": f"Team {n}", "contacts": [{"id": f"m{n}p", "name": f"P{n}", "role": "CTO", "email": f"p@m{n}.example", **mark}]}


@pytest.mark.parametrize("marked, silent", [(8, False), (2, True)])
def test_a_permission_that_is_not_there(h, marked, silent):
    """Everywhere in the market it is how the records begin (and the owner is asked); at a few people it is their no."""
    b = h.app.bridge
    for n in range(8):
        b._take_in(worldread.company_of(_people(n, **({"email_opt_in": False} if n < marked else {"email_opt_in": True}))))
    b._who_may_hear_from_us()
    assert b.op.policy.opted_out("m0", "m0p") is silent and not b.op.policy.opted_out("m7", "m7p")
    assert bool(b.db.one("SELECT 1 FROM handoffs WHERE key='permission:email_opt_in'")) is not silent


def test_the_owner_hears_why_a_market_is_silent(h):
    b = h.app.bridge
    for n in range(4):
        b._take_in(worldread.company_of(_people(n, **({"do_not_contact": True} if n else {}))))
    b._who_may_hear_from_us()
    assert "3 of 4 people" in b.db.one("SELECT reason FROM handoffs WHERE key='market:marked'")["reason"]


# --- times ----------------------------------------------------------------------------------------------------------------------
def test_times_are_read_in_the_zone_the_calendar_names():
    one = worldread.slots_of({"timezone": "America/New_York", "slots": [{"id": "s1", "start": "2027-01-06T10:00:00"}]})[0]
    assert one["label"] == "Wed 6 January 2027 10:00 UTC-5" and one["given"] == "2027-01-06T10:00:00"
    assert worldread.when(one["start"]).utctimetuple().tm_hour == 15
    assert worldread.slots_of({"timezone": "Eastern Standard Time", "slots": [{"id": "s1", "start": "2027-01-06T10:00:00"}]})[0]["start"] == one["start"]
    assert worldread.slots_of([{"id": "s1", "start": {"dateTime": "2027-01-06T10:00:00", "timeZone": "Europe/Berlin"}}])[0]["label"] == "Wed 6 January 2027 10:00 UTC+1"
    lost = worldread.slots_of({"timezone": "Mars/Olympus", "slots": [{"id": "s1", "start": "2027-01-06T10:00:00"}]})[0]
    assert "Mars/Olympus time" in lost["label"] and "UTC" not in lost["label"] and lost["start"] is None
    assert worldread.slots_of([{"id": "s1", "start": "2027-01-06T10:00:00Z"}])[0] == {"label": "Wed 6 January 2027 10:00 UTC", "slot": "s1", "start": "2027-01-06T10:00:00Z", "end": None}


def test_a_day_and_an_hour_in_two_fields_are_one_time():
    got = worldread.slots_of({"slots": [{"id": "s1", "date": "2027-01-06", "time": "10:00"}, {"id": "s2", "date": "2027-01-06", "start_time": "2:00 PM"}]})
    assert [x["label"] for x in got] == ["Wed 6 January 2027 10:00 UTC", "Wed 6 January 2027 14:00 UTC"]
    got = worldread.slots_of({"days": [{"date": "2027-01-06", "slots": ["10:00", "11:00"]}]})
    assert [x["label"][-9:] for x in got] == ["10:00 UTC", "11:00 UTC"]
    assert worldread.slots_of({"availability": {"2027-01-06": ["10:00", "11:00"]}}) == got
    assert worldread.slots_of([{"date": "2027-01-06", "time": "10:00-10:30"}])[0]["end"] == "2027-01-06T10:30:00"


def test_the_calendar_gets_its_own_writing_of_the_time_back(h):
    h.start()
    cal, sent = h.app.bridge.op.calendar, []
    h.app.db.set("world_slots", worldread.slots_of({"timezone": "America/New_York", "slots": [{"id": "s1", "start": "2027-01-06T10:00:00"}]}))
    cal._call = lambda op, values, given=None: sent.append(values) or {"status": "booked", "ok": True, "booking_id": "b1", "_raw": {"ok": True}}
    cal.book("call:x", {"prospect_id": PID, "person_id": person(h.app.bridge.op), "slot": "Wed 6 January 2027 10:00 UTC-5", "reason": "x"})
    assert sent[0]["slot_start"] == "2027-01-06T10:00:00"


@pytest.mark.parametrize("start,payload,news", [
    ("2026-12-30T10:00:00Z", {"status": "rescheduled", "slot": "2026-12-30T10:00:00Z", "new_slot": "2026-12-31T15:00:00Z"}, "Thu 31 December 2026 15:00 UTC"),
    ("2026-12-30T10:00:00Z", {"status": "rescheduled", "new_slot": {"date": "2026-12-31", "time": "15:00"}}, "Thu 31 December 2026 15:00 UTC"),
    ("2026-12-30T10:00:00Z", {"status": "rescheduled", "new_date": "2026-12-31", "new_time": "15:00"}, "Thu 31 December 2026 15:00 UTC"),
    ("2026-12-30T10:00:00Z", {"status": "rescheduled", "start": "2026-12-31T10:00:00", "timezone": "America/New_York"}, "Thu 31 December 2026 10:00 UTC-5"),
    ("2026-12-30T10:00:00-05:00", {"status": "confirmed", "start": "2026-12-30T10:00:00", "timezone": "America/New_York"}, None),
    ("2026-12-30T10:00:00Z", {"status": "confirmed", "slot": "s1"}, None),
    ("2026-12-30T10:00:00Z", {"status": "rescheduled", "new_slot": "s2"}, "owner"), ("2026-12-30T10:00:00Z", {"status": "rescheduled"}, "owner"),
    ("2026-12-30T11:00:00+01:00", {"status": "confirmed", "start": "2026-12-30T10:00:00Z"}, None)])
def test_a_moved_call_is_news_and_a_confirmed_one_is_not(h, start, payload, news):
    h.start()
    h.run_days(1.0)
    b, real = h.app.bridge, Contract.load(REAL_MAP)
    b.c.outbound["calendar"]["slots"] = {"tool": "fake_slots", "args": {}}
    b.db.set("world_slots", worldread.slots_of([{"id": "s1", "start": start}]))
    b.db.set("slots_read_at", b.op.s.now)
    h.reply(PID, "Can we have a call?")
    op = quiet(h)
    op.perform("conversation", "t>conversation", 0, "book_call", {"prospect_id": PID, "person_id": person(op), "slot": op.open_slots()[0], "reason": "x"})
    b.db.set("world_slots", [])
    ev = real.normalize_tool_call(real.inbound_tool("deliver"), {"event_id": "u1", "kind": "call.updated", "virtual_now": iso(h.day),
                                                                "payload": {"call_id": h.world.calendar[0]["id"], **payload}})
    b.handle(ev.concept, ev.event_id, ev.fields)
    assert (news in answers(op)[0]) if news and news != "owner" else not answers(op)
    assert bool(b.db.one("SELECT 1 FROM handoffs WHERE key='call:u1'")) is (news == "owner")


def test_an_open_time_read_first_does_not_start_the_clock(h):
    b = h.app.bridge
    assert b.to_seconds("2027-01-06T10:00:00Z") is None
    b.advance("2027-01-04T09:00:00Z")
    b.advance("2027-01-05T09:00:00Z")
    assert b.op.s.now == 86400


# --- the brief ------------------------------------------------------------------------------------------------------------------
T = "We are Northpole Audits. An access audit costs $900 per audit. The first pilot audit of one site is free. Never promise a delivery date. Book four calls."


def product(price=900, quote="An access audit costs $900 per audit.", pilot=None):
    return {"products": [{"id": "access-audit", "name": "Access audit", "unit": "audit", "price_usd": price, "price_quote": quote, "pilot": pilot or {}, "evidence": [], "limits": [],
                          "discounts": []}], "rules": []}


FREE = {"offered": True, "units": 1, "unit": "audit", "terms": "The first pilot audit of one site is free.", "quote": "The first pilot audit of one site is free."}


@pytest.mark.parametrize("price", [0, None])
def test_a_free_pilot_is_free(price):
    out, bad = brief.check(product(pilot={**FREE, "price_usd": price}), T)
    offer = brief._product_entry(copy.deepcopy(out["products"][0]), "access-audit", "day 0")["offer"]
    assert not bad and offer["pilot"]["price_usd"] == 0 and "free" in offer["pilot"]["terms"] and offer["price_usd"] == 900


def test_a_pilot_without_a_price_is_told_to_the_owner():
    quote = "An access audit costs $900 per audit."
    out, bad = brief.check(product(pilot={**FREE, "quote": quote, "price_usd": None}), T)
    assert out["products"][0]["pilot"] is None and "no price for it" in " ".join(bad)


@pytest.mark.parametrize("quote,n", [("The audit costs €2.500 per site.", 2500), ("The audit costs CHF 1'900 per site.", 1900), ("The audit costs 2 500 EUR per site.", 2500)])
def test_prices_as_other_countries_write_them(quote, n):
    out, _ = brief.check(product(n, quote), f"We are X. {quote}")
    assert out["products"][0]["price_usd"] == n
    assert not brief.check(product(n + 1, quote), f"We are X. {quote}")[0]["products"]


def test_who_reads_that_it_is_free_has_read_the_price():
    assert terms.names_price("The first audit is free.", 0.0) and terms.names_price("It costs USD 90.", 90.0)
    assert not terms.names_price("Feel free to ask.", 0.0) and not terms.names_price("The first audit is free.", 90.0)


def test_a_condition_stands_above_the_signature():
    assert terms.before_the_signature("Hi Ana,\n\nTen percent off.\n\nBest regards,\nBlue Team") == ("Hi Ana,\n\nTen percent off.", "Best regards,\nBlue Team")
    assert terms.before_the_signature("Hi Ana,\n\nThanks for the long mail. Ten percent off.") == ("Hi Ana,\n\nThanks for the long mail. Ten percent off.", "")
