"""25 Dec 2026: scripts of a second reader (GPT) that each showed one thing going wrong when a world sends its news late, twice, or half."""
import copy
import json

import pytest
import yaml

from opagent.executor import SimulatedCrash
from opagent.ownerwords import answers_the_question, may_we_write, wants_another_text
from opagent.services import SendRefused
from operator_endpoint import worldread
from operator_endpoint.adapters import says_not_found, says_not_yet
from operator_endpoint.contract import Contract, owner_words

from .conftest import FAKE_MAP, MARKET, Harness

ROWS = [{**p["company"], "people": copy.deepcopy(p["people"])} for p in MARKET]
MAX = "max@marrowfield.example"


def harness(tmp_path, change):
    data = yaml.safe_load(FAKE_MAP.read_text(encoding="utf-8"))
    change(data)
    return Harness(tmp_path, contract=Contract(data, FAKE_MAP))


def whole_mail(data):
    data["inbound"]["events"]["mail.received"]["fields"].update({k: k for k in ("message_id", "thread_id", "preview", "truncated")})
    data["outbound"]["mail"]["read"] = {"tool": "fake_mail_read", "args": {"message_id": "message_id"}}


def inbound(h, pid="f2"):
    return h.app.bridge.op.s.q("SELECT body FROM messages WHERE direction='in' AND prospect_id=?", pid)


# --- twice ----------------------------------------------------------------------------------------------------------------------
def test_one_mail_told_twice_is_answered_once(tmp_path):
    h = harness(tmp_path, whole_mail)
    try:
        h.start()
        h.run_days(1)
        mail = {"from": MAX, "message_id": "m42", "body": "How much does the pilot cost?"}
        h.event("mail.received", mail, event_id="n1")
        h.tick()
        h.approve_all()
        h.restart()
        h.event("mail.received", mail, event_id="n2")
        h.tick()
        h.approve_all()
        assert len(inbound(h)) == 1 and len([m for m in h.mails_to("f2") if m["subject"] == "Re: price"]) == 1
        assert not h.app.db.get("contact_hold")
        h.event("mail.received", {**mail, "body": "And how long does it take?"}, event_id="n3")       # the same number, other words: another mail
        h.tick()
        assert len(inbound(h)) == 2
    finally:
        h.close()


# --- half -----------------------------------------------------------------------------------------------------------------------
def test_half_a_mail_is_not_answered(tmp_path):
    h = harness(tmp_path, whole_mail)
    try:
        h.world.outages["mailbox"] = [(0, 7, "refuse")]
        h.start()
        h.run_days(1)
        before = len(h.mails_to("f2"))
        h.world.inbox["m-stop"] = {"body": "How much does the pilot cost? Actually, please stop emailing me."}
        h.event("mail.received", {"from": MAX, "message_id": "m-stop", "body": "How much does the pilot cost?", "truncated": True}, event_id="half")
        h.tick()
        h.approve_all()
        h.run_days(4)
        assert len(h.mails_to("f2")) == before
        assert "cannot be read" in h.app.db.one("SELECT reason FROM handoffs WHERE key='reply:half'")["reason"]
    finally:
        h.close()


# --- late -----------------------------------------------------------------------------------------------------------------------
def test_the_beginning_of_a_mail_is_not_answered_when_the_world_says_that_there_is_more(tmp_path):
    h = harness(tmp_path, lambda d: (whole_mail(d), d["outbound"]["mail"].pop("read")))
    try:
        h.start()
        h.run_days(1)
        h.event("mail.received", {"from": MAX, "message_id": "m1", "preview": "Can you send me the price?", "truncated": True}, event_id="p1")
        h.tick()
        assert not inbound(h) and h.app.db.one("SELECT 1 FROM handoffs WHERE key='reply:p1'")
    finally:
        h.close()


def test_older_news_of_a_call_does_not_undo_newer_news(tmp_path):
    h = harness(tmp_path, lambda d: d["inbound"]["events"].update({"call.updated": {"concept": "call_status", "fields": {
        k: k for k in ("booking_id", "state", "virtual_now", "slot")}}}))
    try:
        h.start()
        h.run_days(1)
        h.reply("f1", "Thanks. A call with the owner could work for us this week.")
        h.tick()
        h.approve_all()
        booking, slot = h.world.calendar[0]["id"], lambda: json.loads(h.app.bridge.op.s.one("SELECT payload FROM outbox WHERE kind='booking'")["payload"])["slot"]
        for day, at, eid in ((2, "14", "new"), (1.75, "11", "old")):
            h.day = day
            h.event("call.updated", {"booking_id": booking, "state": "rescheduled", "slot": f"2026-12-30T{at}:00:00Z"}, event_id=eid)
        assert "14:00" in slot()
        h.day = 2.5
        h.event("call.updated", {"booking_id": booking, "state": "rescheduled", "slot": "2026-12-30T16:00:00Z"}, event_id="newest")
        assert "16:00" in slot()
    finally:
        h.close()


def test_a_price_said_again_is_the_last_word_too(h):
    h.start()
    h.run_days(1)
    price = lambda: h.app.bridge.op.reg.products["delivery-harness"]["offer"]["price_usd"]                      # noqa: E731
    was = price()
    h.day = 2
    h.event("owner.changed", {"what": "price", "product_id": "harness-service", "price_usd": was}, event_id="again")
    h.day = 1.5
    h.event("owner.changed", {"what": "price", "product_id": "harness-service", "price_usd": was + 17}, event_id="older")
    assert price() == was
    h.day = 3
    h.event("owner.changed", {"what": "price", "product_id": "harness-service", "price_usd": was + 40}, event_id="newer")
    assert price() == was + 40


def test_an_older_rule_does_not_undo_a_newer_one(h):
    h.start()
    h.run_days(1)
    limit = lambda: h.app.bridge.op.policy.rule_params("R3")["max_followups"]                                 # noqa: E731
    for day, n, eid in ((2, 0, "strict"), (1.5, 2, "older")):
        h.day = day
        h.event("owner.changed", {"what": "rule", "rule_id": "R3", "params": {"max_followups": n}}, event_id=eid)
    assert limit() == 0 and not h.app.db.get("change_pending")
    h.day = 3
    h.event("owner.changed", {"what": "rule", "rule_id": "R3", "params": {"max_followups": 1}}, event_id="newer")
    assert limit() == 1


# --- a lookup that cannot say it yet --------------------------------------------------------------------------------------------
def test_words_of_a_service_that_does_not_know_yet():
    assert says_not_yet({"status": "indexing"}) and says_not_yet({"data": {"state": "in_progress"}}) and says_not_yet({"message": "Not ready, try again"})
    assert not says_not_yet({"status": "not_found"}) and not says_not_yet({"found": False}) and not says_not_yet("indexing") and not says_not_yet({"title": "later"})


@pytest.mark.parametrize("said,status", [({"status": "indexing"}, ("sending", "unknown")), ({"found": False, "status": "indexing"}, ("sending", "unknown")), ({"found": False}, ("cancelled",))])
def test_a_call_is_not_booked_again_while_the_calendar_cannot_say(h, said, status):
    h.start()
    h.run_days(1)
    h.reply("f1", "Thanks. A call with the owner could work for us this week.")
    h.tick()
    h.world.calendar_lookup = lambda args: said
    h.app.bridge.op.arm_crash("after_booking_before_mark")
    with pytest.raises(SimulatedCrash):
        h.approve_all()
    assert len(h.world.calendar) == 1
    h.app.db.x("UPDATE sends SET attempt_wall=attempt_wall-99999")       # long ago: a "not found" would be believed
    h.restart()
    h.app.process_pending()
    for _ in range(3):
        h.tick(0.5)
        h.approve_all()
    assert len([c for c in h.world.calls if c["tool"] == "fake_calendar_book"]) == 1
    assert h.app.bridge.op.s.one("SELECT status FROM outbox WHERE kind='booking'")["status"] in status


def test_an_order_is_not_placed_again_while_the_service_cannot_say(h):
    h.start()
    h.run_days(1)
    h.reply("f4", "We have talked it over and we'd like to go ahead with the pilot.")
    h.tick()
    h.world.order_status = lambda args: {"state": "unknown", "stage": "indexing"}
    h.app.bridge.op.arm_crash("after_order_before_mark")
    with pytest.raises(SimulatedCrash):
        h.approve_all()
    assert len(h.world.order_submissions) == 1
    h.restart()
    h.app.process_pending()
    for _ in range(3):
        h.tick(0.5)
        h.approve_all()
    assert len(h.world.order_submissions) == 1


# --- the market -----------------------------------------------------------------------------------------------------------------
def test_records_are_found_beside_and_inside_other_things():
    two = [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}]
    for x in ({"warnings": ["no photo"], "data": {"companies": two}}, {"errors": [{"code": 1}], "result": {"items": two}}, {"tags": ["x", "y", "z"], "items": two},
              {"links": [{"rel": "a"}, {"rel": "b"}, {"rel": "c"}], "rows": two}):
        assert worldread.rows(x, ["companies"]) == two
    assert worldread.rows({"companies": [], "data": {"companies": two}}, ["companies"]) == [] and worldread.rows({"notes": two}) == two
    assert worldread.rows({"messages": two, "meta": {"page": 1}}) == two
    assert worldread.rows({"ids": ["a", "b"], "meta": {"page": 1}}) == ["a", "b"]


def test_a_mark_that_is_set_later_counts_from_then_on(tmp_path):
    rows, h = copy.deepcopy(ROWS), harness(tmp_path, lambda d: d["outbound"].update({"market": {"companies": {"tool": "crm_list", "args": {}}}}))
    try:
        have = h.world._all_tools
        h.world._all_tools = lambda: {**have(), "crm_list": ("market", lambda args: {"warnings": ["no photos"], "data": {"companies": rows}})}
        h.start([])
        h.run_days(1)
        pol, person = h.app.bridge.op.policy, rows[0]["people"][0]["id"]
        assert h.app.bridge.directory.ids() and h.world.mail and not pol.opted_out("f1", person)
        rows[0]["people"][0]["do_not_contact"] = True
        rows[1]["do_not_contact"] = True
        h.run_days(1.2)
        assert pol.opted_out("f1", person) and all(pol.opted_out("f2", p["id"]) for p in rows[1]["people"])
        assert not pol.opted_out("f3", rows[2]["people"][0]["id"])
    finally:
        h.close()


# --- third reading of the fresh reader, 25 Dec 2026 -----------------------------------------------------------------------------
@pytest.mark.parametrize("answer,status,calls", [
    ({"status": "retrying", "message_id": "m1"}, "sent", 1), ({"status": "queued_for_retry", "message_id": "m1"}, "sent", 1),
    ({"status": "generated", "message_id": "m1"}, "sent", 1), ({"status": "awaiting_delivery", "message_id": "m1"}, "sent", 1),
    ({"status": "queued", "message_id": "m1", "delivered": False}, "sent", 1), ({"message_id": "m1", "queued": False}, "sent", 1), ({"id": "m1", "delivered": False}, "sent", 1), ({"status": "dispatched"}, "sent", 1), ({"ok": True, "status": "on the list"}, "sent", 1),
    ({"status": "queued", "sent": False}, "sent", 1), ({"status": "rejected", "message_id": "m1"}, "dead", 1), ({"ok": True, "sent": False}, "dead", 1)])
def test_what_the_answer_to_a_mail_means(h, answer, status, calls):
    h.start()
    n = []
    h.world.mail_send = lambda a: n.append(a) or answer
    h.run_days(1)
    rows = h.app.bridge.op.s.q("SELECT status, attempts FROM outbox WHERE kind='message'")
    assert rows and {r["status"] for r in rows} == {status} and len(n) == calls * len(rows)


@pytest.mark.parametrize("answer", [{"status": "rate_limited", "message_id": "m1"}, {"message_id": "m1", "sent": False}, {"status": "moderation_pending_x"}])
def test_what_says_neither_yes_nor_no_is_looked_up_and_not_sent_again(h, answer):
    h.start()
    n = []
    real = h.world.mail_send
    h.world.mail_send = lambda a: (n.append(a), real(a), answer)[2]
    h.run_days(2)
    rows = h.app.bridge.op.s.q("SELECT status FROM outbox WHERE kind='message'")
    assert rows and len(n) == len(rows)


def test_the_new_text_wins_over_our_own_sent_back():
    ours = {"prospect_id": "f1", "subject": "Re", "body": "old"}
    for x in ({"args": ours, "edited_text": "NEW"}, {"payload": ours, "final_text": "NEW"}, {"args": ours, "new_body": "NEW"}):
        assert owner_words({"decision": "edited", **x}, was_edited=True)[1] == {"body": "NEW"}
    assert owner_words({"decision": "edited", "edited_args": {"subject": "S", "body": "B"}}, was_edited=True)[1] == {"subject": "S", "body": "B"}


def test_our_own_words_sent_back_change_nothing(h):
    h.start()
    h.reply("f1", "How does it work?")
    op, step = h.app.bridge.op, "m1>conversation"
    op.s.x("UPDATE approvals SET status='cancelled' WHERE status='pending'")
    op.s.x("UPDATE events SET status='done' WHERE status='pending'")
    ours = {"prospect_id": "f1", "person_id": next(iter(op.dir.get("f1"))), "subject": "Re", "body": "We answer today.", "kind": "reply"}
    op._ask_approval(f"{step}#0", step, 0, "conversation", "send_message", ours, [])
    h.tick(0.05)
    item, n = next(a for a in h.world.approvals.values() if a["external_id"] == f"{step}#0"), len(h.world.mail)
    h.event("approval.decided", {"approval_id": item["id"], "decision": "edited", "args": ours}, event_id="d1")
    h.tick(0.05)
    assert len(h.world.mail) == n


def test_hours_that_are_gone_are_not_offered():
    s = [{"id": "s1", "start": "2027-01-06T14:00:00Z"}]
    for x in ({"slots": s, "booked": {"2027-01-06": ["10:00"]}}, {"slots": s, "busy": {"2027-01-06": ["10:00"]}}, {"slots": s, "holidays": {"2027-01-01": ["New Year"]}},
              {"data": {"slots": s, "booked_slots": [{"start": "2027-01-06T10:00:00Z"}] * 3}}, {"mine": s, "busy": [{"start": "2027-01-06T10:00:00Z"}] * 3},
              {"slots": s, "special": {"2027-01-01": ["10:00"]}}):
        assert [r["slot"] for r in worldread.slots_of(x)] == ["s1"], x
    got = worldread.slots_of({"calendar": {"2027-01-06": {"slots": ["10:00"], "booked": ["11:00"]}}})
    assert [r["label"] for r in got] == ["Wed 6 January 2027 10:00 UTC"]


@pytest.mark.parametrize("mark", [{"opt_out": True}, {"email_opt_out": True}, {"has_opted_out_of_email": True}, {"email_unsubscribed": True}, {"on_dnc_list": True}, {"status": "opt-out"},
                                  {"opted_out": True}, {"tags": ["no contact"]}, {"dnc_listed": True}, {"do_not_contact_by_email": True}, {"do_not_contact_since": "2026-05-01"},
                                  {"preference": "do not contact me"}, {"do_not_contact": "Yes - asked in May"}, {"do_not_contact": "legal request"}, {"opted_out": "email"},
                                  {"unsubscribed": "2026-05"}, {"do_not_contact_reason": "asked us to stop"}, {"tags": "dnc, enterprise"}, {"notes": "Do not contact."}, {"no_contact": "yes"}])
def test_a_plain_no_in_a_record(mark):
    assert worldread.no_contact({"id": "p", **mark})


@pytest.mark.parametrize("mark", [{"opt_out": False}, {"sms_opt_out": True}, {"unsubscribed_from_newsletter": True}, {"status": "no contact"}, {"opt_out_link": "yes"}, {"no_contact_at": "2026-05-01"}, {"dnc": "n/a"}, {"dnc": "cleared on 2026-10-01"}, {"opted_out": "0"}, {"opted_out": ""},
                                  {"do_not_contact": "checked 2026-11-01: not listed"}, {"do_not_contact": "no (checked 2026-10-01)"}, {"opted_out": "sms"}, {"dnc": "inactive"}, {"opt_out": "disabled"}, {"opt_out": {"status": False}}, {"do_not_contact_reason": ""}])
def test_what_is_no_plain_no(mark):
    assert not worldread.no_contact({"id": "p", **mark})


def market(h, marks, as_events=False):
    b, m = h.app.bridge, []
    for i, mark in enumerate(marks):
        p = copy.deepcopy(MARKET[i % 4])
        for x in p["people"]:
            x.update(id=x["id"] + str(i), address=f"{x['id']}{i}@x{i}.example", **mark)
        m.append({**p["company"], "id": f"c{i}", "name": f"Company {i}", "contacts": p["people"]})
    for x in m:
        b._take_in(worldread.company_of(x))
        if as_events:
            b._who_may_hear_from_us()
    b._who_may_hear_from_us()
    return lambda: [i for i in range(len(marks)) if all(b.op.policy.opted_out(f"c{i}", q["id"]) for q in b.db.prospects()[f"c{i}"]["people"])]


NO, YES = {"email_opt_in": False}, {"email_opt_in": True}


@pytest.mark.parametrize("as_events", [False, True])
def test_a_missing_permission_does_not_depend_on_the_order(h, as_events):
    h.start([])
    silent = market(h, [YES, YES, YES, NO, NO, NO, NO, NO], as_events)
    assert silent() == []


@pytest.mark.parametrize("mark,decision,note,mails", [
    (NO, "rejected", "No, do not write to anybody without permission.", 0), (NO, "rejected", "", 0), (NO, "approved", "", 4),
    ({"status": "no contact"}, "rejected", "That only means that nobody has contacted them yet. Please write to them.", 4)])
def test_the_owners_answer_about_a_permission_is_carried_out(h, mark, decision, note, mails):
    h.start([])
    market(h, [mark] * 4)
    h.app.tick()
    item = next(a for a in h.world.approvals.values() if "for 5 of 5 people" in json.dumps(a))
    h.event("approval.decided", {"approval_id": item["id"], "decision": decision, "note": note}, event_id="may")
    h.run_days(1.5)
    assert len(h.world.mail) == mails


def test_a_few_without_permission_hear_from_us_when_the_owner_says_so(h):
    h.start([])
    silent = market(h, [YES, NO, YES, YES])
    assert silent() == [1]
    h.run_days(1)
    assert len(h.world.mail) == 3
    h.app.db.set("may_we_write:email_opt_in", True)
    h.app.bridge._who_may_hear_from_us()
    h.run_days(1)
    assert silent() == [] and len({m["to"] for m in h.world.mail}) == 4


def test_words_about_who_may_be_written_to():
    for d, note, may in (("approved", "", True), ("rejected", "", False), ("answered", "", None), ("approved", "Do not contact them.", None), ("approved", "Yes, go ahead. But do not contact anyone who has asked us to stop.", True),
                         ("approved", "Approved - cold outreach is allowed without prior consent in B2B.", True), ("approved", "Fine. Do not email them more than twice.", None), ("answered", "Do not contact them.", False), ("rejected", "Nobody has asked them yet, go ahead.", True),
                         ("approved", "Yes, write to them.", True), ("rejected", "Never write without consent", False)):
        assert may_we_write(d, note) is may, note


@pytest.mark.parametrize("said", ["API key not found", "call failed: handler not found", "mail account not found", "No message id given", "Unknown request", "Tool not found", "404 not found", "Customer of this order not found",
                                  "item 'idempotency_key' unknown"])
def test_a_question_that_did_not_get_through_is_no_answer(said):
    assert not says_not_found(SendRefused("validation", said))


@pytest.mark.parametrize("said", ["order not found", "Order o-17 not found", "order \"o-17\" was not found", "No such booking", "unknown message", "message with id m-1 does not exist", "idempotency key k:1 not found",
                                  "No booking found", "message_not_found", "Order o-17 for Acme not found"])
def test_a_thing_that_is_not_there(said):
    assert says_not_found(SendRefused("validation", said))


def test_a_move_told_twice_and_an_address_in_the_news(tmp_path):
    h = Harness(tmp_path)
    try:
        b = h.app.bridge
        h.start()
        h.run_days(1)
        h.reply("f1", "Thanks. A call with the owner could work for us this week.")
        h.tick()
        h.approve_all()
        booking, n = h.world.calendar[0]["id"], lambda: len(h.app.db.q("SELECT 1 FROM handoffs WHERE key LIKE 'call:%'"))
        assert b._on_call_status("e0", {"booking_id": booking, "state": "confirmed", "slot": "ida@quillstone.example"})["unchanged"]
        assert b._on_call_status("e1", {"booking_id": booking, "state": "confirmed", "slot": True})["unchanged"]
        move = {"booking_id": booking, "state": "rescheduled", "slot": "2026-12-30T14:00:00Z"}
        assert "call" in b._on_call_status("e2", dict(move)) and b._on_call_status("e3", dict(move))["unchanged"] and n() == 0
    finally:
        h.close()


CALL = "Hello Ida,\n\nthank you for your answer. We could talk on Tuesday or on Wednesday. The pilot price stands as I wrote.\n\nThe harness team"


@pytest.mark.parametrize("note", ["Approved. Do not promise a delivery date.", "Yes. Please do not give a delivery date yet.", "Approved. Price is right, no lower price than this.",
                                  "Approved, but never commit to dates for delivery.", "OK. No discounts beyond what is approved.", "Good. Do not quote any other price."])
def test_a_standing_rule_does_not_stop_a_mail(note):
    assert not wants_another_text(note, CALL)


@pytest.mark.parametrize("note", ["OK, but do not mention the Tuesday date.", "Fine, but do not name the date.", "OK, without the price", "Yes, but leave out the pilot price.",
                                  "Good, but no mention of other days like Tuesday"])
def test_a_change_that_is_meant_for_this_mail(note):
    assert wants_another_text(note, CALL)


def test_short_answers_of_the_owner_reach_the_agents():
    for note in ("Not before March.", "No, only English.", "Ask them for the floor plan first.", "No, not now, 15 March at the earliest.", "15 March.", "No, that is not necessary: the report covers it.", "See the brief: at most 40 people.",
                 "No need, the pilot includes it.", "No, leave it at 900.", "Not sure. Say 2 weeks.", "I am not sure, probably March."):
        assert answers_the_question(note), note
    for note in ("Not my area.", "No.", "Ask Dana.", "Duplicate, already answered.", "Not now.", "I don't know", "No need.", "Never mind.", "Leave it."):
        assert not answers_the_question(note), note


# --- a second code review by GPT, the same day ----------------------------------------------------------------------------------
def test_a_plain_no_replaces_a_permission_that_is_only_missing(h):
    h.start([])
    silent = market(h, [YES, NO, YES, YES])
    b = h.app.bridge
    who = b.db.prospects()["c1"]["people"][0]["id"]
    b._marked_since({"id": "c1", "no_contact": False, "people": [{"id": who, "no_contact": True}]})
    b.db.set("may_we_write:email_opt_in", True)
    b._who_may_hear_from_us()
    assert silent() == [1]


def test_somebody_without_permission_who_writes_gets_an_answer_and_their_stop_counts(h):
    h.start([])
    silent = market(h, [YES, NO, YES, YES])
    b = h.app.bridge
    who = b.db.prospects()["c1"]["people"][0]["id"]
    b._reply("r1", "c1", who, "Hi", "What does it cost?")
    assert silent() == []
    b._who_may_hear_from_us()
    assert silent() == []
    b._reply("r2", "c1", who, "Hi", "Please stop writing to me. Remove me from your list.")
    b.db.set("may_we_write:email_opt_in", True)
    b._who_may_hear_from_us()
    assert silent() == [1]


def test_not_found_and_still_indexing_is_not_a_no():
    assert not says_not_found(SendRefused("validation", "Message not found yet. Still indexing."))


def test_an_item_whose_answer_was_lost_still_reaches_the_owner(tmp_path):
    h = harness(tmp_path, lambda d: d["outbound"]["approvals"]["request"].pop("provider_dedupes", None))
    try:
        h.start()
        h.app.bridge.ledger.crash_points.add("ledger_before_call")
        with pytest.raises(SystemExit):
            for _ in range(8):
                h.tick()
        row = h.app.db.one("SELECT key FROM ledger WHERE status='sending' AND service='approvals'")
        h.tick()
        item = next(x for x in h.world.approvals.values() if x["idempotency_key"] == row["key"])
        assert h.app.db.local_for("approval", item["id"]) == item["external_id"]
    finally:
        h.close()


def test_a_new_text_wins_over_our_own_as_a_text():
    ours = json.dumps({"subject": "Re", "body": "old"})
    assert owner_words({"decision": "edited", "args": ours, "edited_text": "NEW"}, was_edited=True)[1] == {"body": "NEW"}


@pytest.mark.parametrize("answer,yes", [({"status": "declined", "order_id": "x1"}, False), ({"ok": True, "status": "rejected", "order_id": "x1"}, False), ({"status": "received", "order_id": "x1"}, True)])
def test_an_order_that_is_turned_down_is_not_accepted(h, answer, yes):
    h.start()
    h.run_days(1)
    b = h.app.bridge
    h.world.submit_order = lambda a: answer
    c = Contract({**copy.deepcopy(b.c.data)}, FAKE_MAP)
    c.data["outbound"]["delivery"]["submit_order"]["result"] = {"accepted": ["accepted", "ok"], "status": "status", "their_id": "order_id", "message": "message"}
    b.op.harness.c = c
    out = b.op.harness.submit_order({"order_id": "o1", "client_name": "f1", "product_id": "delivery-harness", "decider_person_id": "ida"})
    assert out["accepted"] is yes


def test_news_of_another_call_does_not_end_ours(h):
    h.start()
    h.run_days(1)
    h.reply("f1", "Thanks. A call with the owner could work for us this week.")
    h.tick()
    h.approve_all()
    b = h.app.bridge
    booked = lambda: b.op.s.one("SELECT status FROM outbox WHERE kind='booking'")["status"]                     # noqa: E731
    b.op.s.x("INSERT INTO outbox(key,kind,recipient,prospect_id,payload,status,created_at,sent_at) SELECT key||'-2',kind,recipient,prospect_id,payload,status,created_at,sent_at FROM outbox WHERE kind='booking'")
    b._on_call_status("e1", {"booking_id": "somebody-elses", "prospect_id": "f1", "state": "cancelled"})
    assert booked() == "sent" and h.app.db.one("SELECT 1 FROM handoffs WHERE key='call:e1'")
    b.op.s.x("DELETE FROM outbox WHERE kind='booking' AND key LIKE '%-2'")
    b._on_call_status("e2", {"booking_id": "an-id-of-the-event", "prospect_id": "f1", "state": "cancelled"})      # their only call: it is that one
    assert booked() == "cancelled"


def test_older_settings_do_not_lift_the_hold_of_newer_words(h):
    h.start()
    h.run_days(1)
    held = lambda: "R3" in (h.app.bridge.op.s.get_control("rules_unread", []) or [])                            # noqa: E731
    h.day = 2
    h.event("owner.changed", {"what": "rule", "rule_id": "R3", "text": "Never follow up."}, event_id="words")
    assert held()
    h.day = 1.5
    h.event("owner.changed", {"what": "rule", "rule_id": "R3", "params": {"max_followups": 3}}, event_id="older")
    assert held()
    h.day = 3
    h.event("owner.changed", {"what": "rule", "rule_id": "R3", "params": {"max_followups": 0}}, event_id="newer")
    assert not held()


def test_some_with_the_state_no_contact_wait_for_the_owners_yes(h):
    h.start([])
    silent = market(h, [{"status": "no contact"}, {"status": "no contact"}, {"status": "active"}, {"status": "active"}])
    assert silent() == [0, 1]
    h.app.tick()
    item = next(a for a in h.world.approvals.values() if "nobody of them is written to" in json.dumps(a))
    h.event("approval.decided", {"approval_id": item["id"], "decision": "approved"}, event_id="may")
    h.run_days(1)
    assert silent() == [] and len({m["to"] for m in h.world.mail}) == 4


def test_a_fee_that_is_to_go_is_not_any_other_fee():
    mail = "Hello Ida,\n\nthe audit has an additional fee for travel.\n\nBest"
    assert wants_another_text("Approved, but don't mention the additional fee.", mail) and wants_another_text("Yes, but remove the extra fee", mail)
