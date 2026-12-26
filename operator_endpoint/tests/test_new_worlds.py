"""25 Dec 2026: three worlds that Gemini Helium made up (freight in Oslo, machining in Tokyo, clean rooms in Zurich), each with records, tools, money and times in
another shape. What was read wrongly without a word to the owner: bans, records, pages, open times, hours, prices, tools."""
from datetime import datetime, timezone

import pytest

from opagent import hours, terms
from operator_endpoint import automap, brief, worldread
from operator_endpoint.contract import Contract, get_path

from .conftest import FAKE_MAP, MARKET

WINTER, SUMMER = datetime(2027, 1, 15, tzinfo=timezone.utc).timestamp(), datetime(2027, 7, 15, tzinfo=timezone.utc).timestamp()


# --- who does not want to hear from us --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("rec,ban", [
    ({"contact": {"email": "a@b.c", "do_not_contact": True}}, True), ({"contact": {"email": "a@b.c", "do_not_contact": False}}, False), ({"preferences": {"email": "opt_out", "sms": "allowed"}}, True),
    ({"preferences": {"email": "ok", "sms": "opt_out"}}, False), ({"contact_preferences": {"status": "active", "email_suppressed": True}}, True), ({"dnc_status": "active"}, True), ({"dnc_status": "inactive"}, False),
    ({"dnc_status": "none"}, False), ({"suppression_status": "active"}, True), ({"gdpr_do_not_contact": True}, True), ({"doNotContact": True}, True), ({"status": "dnc_listed"}, True), ({"contact_blocked": True}, True),
    ({"contact_blocked": False}, False), ({"email_opt_out_status": "opted_in"}, False), ({"email_opt_out_status": True}, True), ({"sms_opt_out_status": True}, False), ({"tags": ["VIP", "do not contact"]}, True),
    ({"no_contact_since": "2026-11-15"}, False), ({"status": "active", "blocked_deals": 3}, False), ({"outreach_restrictions": ["do_not_email"]}, True), ({"notes": "never contact"}, True), ({"unsubscribe_date": "2026-10-12"}, True), ({"unsubscribe_link": "https://x.y"}, False), ({"compliance": {"marketing": {"unsubscribed": "yes"}}}, True)])
def test_a_ban_is_read_wherever_it_stands(rec, ban):
    assert worldread.no_contact({"id": "p1", "name": "Jo", **rec}) is ban
    assert worldread.person_of({"id": "p1", "name": "Jo", **rec})["no_contact"] is ban


def test_no_contact_since_is_asked_about():
    assert "2026-11-15" in worldread.not_allowed_yet({"no_contact_since": "2026-11-15"}) and worldread.not_allowed_yet({"no_contact_since": None}) is None


def test_a_banned_person_of_a_new_company_gets_no_mail(h):
    p = MARKET[0]
    who = {**p["people"][0], "contact": {"email": p["people"][0]["email"], "do_not_contact": True}}
    h.start(prospects=[{**p, "people": [who]}])
    h.run_days(2)
    assert not h.world.mail


# --- records in another shape -------------------------------------------------------------------------------------------------------
def test_names_in_camel_case():
    c = worldread.company_of({"companyId": "tk-01", "companyName": "Kuroda", "teamSize": 120, "contacts": [
        {"personId": "p1", "fullName": "Kenji Sato", "jobTitle": "Director", "emailAddress": "k@kuroda.example"}]})
    assert (c["id"], c["company"]["name"], c["company"]["size"]) == ("tk-01", "Kuroda", "120") and "Kenji" not in c["company"]["public_notes"]
    assert [(p["id"], p["name"], p["role"], p["address"]) for p in c["people"]] == [("p1", "Kenji Sato", "Director", "k@kuroda.example")]
    assert worldread.message_of({"messageId": "m1", "bodyText": "Stop."}, "m1")["body"] == "Stop." and worldread.pick({"documentId": "d"}, worldread.DOCUMENT_ID) == "d"
    assert get_path({"from": {"emailAddress": "a@b.c"}, "messageId": "m"}, ["from.email_address"]) == "a@b.c" and get_path({"messageId": None, "id": 3}, ["message_id", "id"]) == 3


@pytest.mark.parametrize("rec,people,size", [
    ({"employees": [{"id": "p1", "name": "Ingrid", "email": "i@f.no"}]}, ["p1"], None), ({"employees": 40, "contacts": [{"id": "p1", "name": "I", "email": "i@f.no"}]}, ["p1"], "40"),
    ({"team": 12, "contacts": [{"name": "I", "email_address": "i@f.no"}]}, ["i@f.no"], None), ({"primary_contact": {"name": "I", "email": "i@f.no"}}, ["i@f.no"], None),
    ({"contacts": [{"id": "p1", "email": "i@f.no"}], "primary_contact": {"id": "p1", "email": "i@f.no"}}, ["p1"], None), ({"contact": "call the desk"}, [], None),
    ({"people": [{"id": "p1", "name": "I", "address": {"street": "x"}, "contact": {"email": "i@f.no"}}]}, ["p1"], None)])
def test_the_people_of_a_company(rec, people, size):
    c = worldread.company_of({"id": "c", "name": "C", **rec})
    assert [p["id"] for p in c["people"]] == people and c["company"]["size"] == size and all(p["address"] == "i@f.no" for p in c["people"])


def test_the_records_are_chosen_and_not_what_stands_beside_them():
    clinics = [{"id": "c1", "name": "Lab A"}]
    assert worldread.rows({"clinics": clinics, "regions": [{"id": "ZH", "name": "Zurich"}, {"id": "BE", "name": "Bern"}]}, ["companies"]) == clinics
    assert worldread.rows({"clinics": clinics, "areas": [{"code": "ZH"}, {"code": "BE"}]}, ["companies"]) == clinics


@pytest.mark.parametrize("answer,props,seen,page,want", [
    ({"data": {"accounts": [1, 2], "page_info": {"hasNextPage": True, "endCursor": "c2"}}}, {"cursor": {}}, 2, 1, (True, {"cursor": "c2"})),
    ({"data": {"accounts": [1, 2], "pageInfo": {"hasNextPage": False, "endCursor": "c2"}}}, {"after": {}}, 2, 1, (False, None)),
    ({"items": [1, 2], "page": 0, "total_pages": 2}, {"page": {}}, 2, 1, (True, {"page": 1})), ({"items": [1, 2], "page": 1, "total_pages": 2}, {"page": {}}, 4, 2, (False, None)),
    ({"items": [1, 2], "page": 1, "total_pages": 2}, {"page": {}}, 2, 1, (True, {"page": 2})), ({"items": [1, 2], "pageIndex": 0, "totalPages": 3}, {"pageIndex": {}}, 2, 1, (True, {"pageIndex": 1})),
    ({"c1": {"name": "A", "contact": {"next": "call"}}, "c2": {"name": "B"}}, {"page": {}}, 2, 1, (False, None))])
def test_the_next_part_of_a_list(answer, props, seen, page, want):
    assert worldread.next_page(answer, props, seen, page) == want


# --- open times ----------------------------------------------------------------------------------------------------------------------
def test_a_time_that_is_gone_is_not_offered():
    at = lambda h, **k: {"id": f"s{h}", "start": f"2027-02-02T{h}:00:00", **k}  # noqa: E731
    got = worldread.slots_of({"data": {"calendar": {"time_zone": "Europe/Oslo", "slots": [at(10, status="reserved"), at(11, is_booked=True), at(12, is_available=False), at(13, booked_by="x"), at(14, status="on_hold"), at(18, status="pending"),
                                                                                         at(15, status="available"), at(16), at(17, booked=False)]}}})
    assert [(s["slot"], s["label"][-5:]) for s in got] == [("s15", "UTC+1"), ("s16", "UTC+1"), ("s17", "UTC+1")]


@pytest.mark.parametrize("answer,slots", [
    ({"available_windows": [{"id": "w1", "start": "2027-02-02T16:00:00Z"}], "meetings": [{"id": "m1", "start": "2027-02-02T09:00:00Z"}, {"id": "m2", "start": "2027-02-02T10:00:00Z"}]}, ["w1"]),
    ({"events": [{"id": "e1", "start": "2027-02-02T09:00:00Z"}]}, []), ({"events": [{"id": "e1", "start": "2027-02-02T09:00:00Z", "status": "open"}, {"id": "e2", "start": "2027-02-02T10:00:00Z", "status": "booked"}]}, ["e1"]),
    ({"available_appointments": [{"id": "a1", "start": "2027-02-02T09:00:00Z"}]}, ["a1"])])
def test_what_stands_in_the_calendar_is_no_open_time(answer, slots):
    assert [s["slot"] for s in worldread.slots_of(answer)] == slots


# --- hours ----------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said,at,home,want", [
    ("Calls only Monday to Friday 09:00-17:00 Europe/Oslo.", WINTER, None, "Calls only Monday to Friday 08:00-16:00 UTC."), ("Calls only Monday to Friday 09:00-17:00 Europe/Oslo.", SUMMER, None, "Calls only Monday to Friday 07:00-15:00 UTC."),
    ("Write only 09:00-17:00 +01:00.", WINTER, None, "Write only 08:00-16:00 UTC."), ("Write only 9am-5pm EST.", WINTER, None, "Write only 14:00-22:00 UTC."), ("Write only 9-17 CET.", WINTER, None, "Write only 08:00-16:00 UTC."), ("Calls 9-17 Europe/Oslo, at most 2-3.", WINTER, None, "Calls 08:00-16:00 UTC, at most 2-3."), ("Write only 09:00-17:00 -03:00.", WINTER, None, "Write only 12:00-20:00 UTC."),
    ("Write only 10:00-17:00 Asia/Tokyo.", WINTER, None, "Write only 01:00-08:00 UTC."), ("Write only 08:00-17:00 Asia/Tokyo.", WINTER, None, "Write only 00:00-08:00 UTC."),      # begins the day before: the hour before midnight is left out
    ("Write only 09:00-17:00 UTC.", WINTER, "Europe/Oslo", "Write only 09:00-17:00 UTC."), ("Write only 09:00-17:00.", WINTER, "Europe/Oslo", "Write only 08:00-16:00."),
    ("Write only 09:00-17:00.", WINTER, None, "Write only 09:00-17:00."), ("At most 3 mails; never before 9.", WINTER, "Europe/Oslo", "At most 3 mails; never before 9."),
    ("Reply within 24 hours.", WINTER, "Europe/Oslo", "Reply within 24 hours."), ("The pilot costs $1,200 from 2027-02-01.", WINTER, "Europe/Oslo", "The pilot costs $1,200 from 2027-02-01.")])
def test_hours_are_kept_by_their_own_clock(said, at, home, want):
    got = worldread.in_utc([{"rule": said, "quotes": [said]}], at, home)[0]
    assert got["rule"] == got["quotes"][0] == want


def test_the_calendar_and_the_outbox_use_them(h):
    h.start(prospects=MARKET[:1])
    op = h.app.bridge.op
    op.reg.learned_rules = lambda: [{"id": "L1", "rule": "Write only between 09:00 and 17:00 Asia/Seoul.", "quotes": []}]
    h.run_days(1)
    start = h.app.db.get("vt_origin") / 86400 % 1
    assert h.world.mail and all((m["vday"] + start) % 1 <= 8 / 24 for m in h.world.mail)                    # 00:00 to 08:00 UTC


# --- money and the brief ----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text,amount", [("€850,00", 850.0), ("EUR 95,50", 95.5), ("€1.200,50", 1200.5), ("€2.450", 2450.0), ("$1,250", 1250.0), ("$1,250.50", 1250.5), ("RMB 8,000", 8000.0), ("CHF 1'900", 1900.0), ("THB 15,000", 15000.0), ("KRW 1,500,000", 1500000.0)])
def test_amounts_as_other_countries_write_them(text, amount):
    assert [q["amount"] for q in terms.quotes(text)] == [amount] and amount in brief.said_numbers(text)


@pytest.mark.parametrize("text,cur,told", [("Pilot: $1,500 (approx. £1,200)", "USD", True), ("Price: SFr. 1'900.", "CHF", False), ("Price: 12 000 kr.", "USD", True), ("Price: $900.", "USD", False)])
def test_a_currency_that_is_not_sure_is_said(text, cur, told):
    r = brief.Reader(text)
    assert brief._currency([text], text, r) == cur and bool(r.bad) is told


def a_form(**k):
    return {"seller": {"company": "X", "signature": "X", "tone": "", "timezone": ""}, "goal": {"text": "Sell", "target": None}, "run_days": {}, "products": [], "rules": [], "contact": {}, "people": [], "call_times": [], **k}


def test_what_the_brief_does_not_say_is_not_taken():
    text = "We are a lab in Zurich. Never promise turnaround under two days. Calls: Tuesday 9 February at 10:00, or Wednesdays at 3 pm."
    got, bad = brief.check(a_form(seller={"company": "X", "timezone": "Europe/Zurich"}, call_times=["2027-02-09T10:00", "2027-02-10T15:00", "2027-02-11T11:00", "2027-02-09T16:00"],
                                  rules=[{"rule": "No turnaround under 5 days", "quote": "Never promise turnaround under two days.", "value": 5, "about": "time"}]), text)
    assert got["call_times"] == ["2027-02-09T10:00", "2027-02-10T15:00"] and got["seller"]["timezone"] == "Europe/Zurich"
    assert got["rules"][0]["value"] is None and got["rules"][0]["rule"] == "Never promise turnaround under two days." and len(bad) == 3
    assert brief.check(a_form(seller={"company": "X", "timezone": "Asia/Tokyo"}), text)[0]["seller"]["timezone"] == ""


# --- the world's tools --------------------------------------------------------------------------------------------------------------------
def tool(name, props=None, required=(), **k):
    return {"name": name, "inputSchema": {"type": "object", "properties": props or {}, "required": list(required)}, **k}


@pytest.mark.parametrize("t,changes", [(tool("createBooking"), True), (tool("dispatch_email"), True), (tool("get_or_create_booking"), True), (tool("mail.post_message"), True), (tool("list_sent_mail"), False), (tool("order_status"), None),
                                       (tool("getOpenSlots"), False), (tool("v2.mail.dispatch_email"), True), (tool("mail.dispatch"), True), (tool("calendar.get_and_book"), True), (tool("v2.calendar.list_slots"), False), (tool("calendar_schedule_list"), None), (tool("x", annotations={"readOnlyHint": True}), False), (tool("get_x", annotations={"readOnlyHint": False}), True), (tool("availability"), None)])
def test_what_a_tool_does(t, changes):
    assert automap.changes_something(t) is changes


NESTED = tool("sendMessage", {"envelope": {"type": "object", "required": ["recipient", "text"], "properties": {
    "recipient": {"type": "string"}, "text": {"type": "string", "maxLength": 100}, "channel": {"type": "string", "enum": ["email", "sms"]}}}}, ["envelope"])


@pytest.mark.parametrize("args,problem", [
    ([("envelope.recipient", "to", ""), ("envelope.text", "body", "")], None), ([("envelope.recipient", "to", ""), ("envelope.bogus", "body", "")], "requires 'envelope.text'"),
    ([("envelope.recipient", "to", ""), ("envelope.text", "body", ""), ("envelope.channel", "", "pigeon")], "takes only")])
def test_arguments_inside_an_object(args, problem):
    spec, bad = automap.check(Contract.load(FAKE_MAP), {"op": "mail.send", "tool": "sendMessage", "values": [], "args": [{"arg": a, "from": f, "const": c} for a, f, c in args]}, {"sendMessage": NESTED})
    assert (spec is not None) is (problem is None) and (problem is None or any(problem in b for b in bad))
    assert problem or spec["types"]["envelope.text"] == {"type": "string", "maxLength": 100}


def test_a_question_and_an_action_never_change_places():
    c, slots, mail = Contract.load(FAKE_MAP), tool("createBooking", {"slot": {}}), tool("list_sent_mail", {"to": {}, "body": {}})
    assert automap.check(c, {"op": "calendar.slots", "tool": "createBooking", "args": [], "values": []}, {"createBooking": slots})[0] is None
    assert automap.check(c, {"op": "mail.send", "tool": "list_sent_mail", "values": [], "args": [{"arg": "to", "from": "to", "const": ""}, {"arg": "body", "from": "body", "const": ""}]}, {"list_sent_mail": mail})[0] is None


def test_a_second_answer_does_not_take_a_tool_that_is_in_use():
    c = Contract.load(FAKE_MAP)
    for svc in list(c.outbound):
        if svc != "stages":
            c.outbound[svc] = {}
    t = tool("crm_write", {"prospect_id": {}, "person_id": {}, "to": {}, "body": {}}, ["prospect_id"])
    arg = lambda *names: [{"arg": n, "from": n, "const": ""} for n in names]  # noqa: E731
    answers = iter([{"maps": [{"op": "mail.send", "tool": "crm_write", "args": arg("prospect_id", "to", "body"), "values": []}, {"op": "pipeline.opt_out", "tool": "none", "args": [], "values": []}]},
                    {"maps": [{"op": "pipeline.opt_out", "tool": "crm_write", "args": arg("prospect_id", "person_id"), "values": []}]}])
    _, rep = automap.find(c, [t], lambda *a: next(answers))
    assert rep["found"] == {"mail.send": "crm_write"} and any("both use" in b for b in rep["problems"])


def test_every_tool_is_shown_to_the_model():
    many = [tool(f"tool_{i}", {"a": {"type": "string", "description": "y" * 300}}, description="x" * 1000) for i in range(90)]
    text = automap._told(many)
    assert len(text) <= 60000 and "tool_89" in text and automap._told(many[:2]).count("x" * 1000) == 2


def test_a_sender_who_comes_as_a_record_is_known(h):
    h.start(prospects=MARKET[:1])
    h.run_days(1)
    p = MARKET[0]
    h.event("mail.received", {"from": {"label": "Ida", "contact": {"e_mail": p["people"][0]["email"]}}, "subject": "Re", "body": "How does the pilot work?"}, event_id="rec")
    assert h.app.bridge.op.s.one("SELECT person_id FROM messages WHERE direction='in' AND prospect_id=?", p["company"]["id"])["person_id"] == p["people"][0]["id"]


def test_a_field_that_an_object_does_not_have_carries_nothing():
    t = tool("write", {"payload": {"type": "object", "properties": {"to": {}, "text": {}}}})
    m = lambda f: {"op": "mail.send", "tool": "write", "values": [], "args": [{"arg": "payload.to", "from": "to", "const": ""}, {"arg": f, "from": "body", "const": ""}]}  # noqa: E731
    assert automap.check(Contract.load(FAKE_MAP), m("payload.text"), {"write": t})[0]
    assert automap.check(Contract.load(FAKE_MAP), m("payload.body"), {"write": t})[0] is None


def test_a_ban_belongs_to_one_person():
    c = worldread.company_of({"id": "c", "name": "C", "primary_contact": {"id": "p1", "name": "Al", "email": "al@c.no", "do_not_contact": True}, "contacts": [{"id": "p2", "name": "Bo", "email": "bo@c.no"}]})
    assert c["no_contact"] is False and {p["id"]: p["no_contact"] for p in c["people"]} == {"p1": True, "p2": False}
    c = worldread.company_of({"id": "c", "name": "C", "contact": {"email": "al@c.no"}, "contacts": [{"id": "p1", "name": "Al", "email": "AL@c.no", "do_not_contact": True}]})
    assert [(p["id"], p["name"], p["no_contact"]) for p in c["people"]] == [("p1", "Al", True)]
    c = worldread.company_of({"id": "c", "name": "C", "contacts": [{"id": "p1", "name": "Al", "email": "al@c.no"}], "primary_contact": {"id": "p1", "email": "al@c.no", "do_not_contact": True}})
    assert [(p["id"], p["no_contact"]) for p in c["people"]] == [("p1", True)]
    assert worldread.company_of({"id": "c", "name": "C", "do_not_contact": True, "contacts": []})["no_contact"] is True


def test_what_is_pending_and_whose_clock_it_is():
    at = lambda i, **k: {"id": i, "start": "2027-02-02T09:00:00", **k}  # noqa: E731
    got = worldread.slots_of({"viewer": {"timezone": "Asia/Tokyo"}, "calendar": {"timezone": "Europe/Oslo", "events": [at("e1", status="open"), at("e2", status="pending"), at("e3")]}})
    assert [(s["slot"], s["label"][-5:]) for s in got] == [("e1", "UTC+1")]


@pytest.mark.parametrize("text,zone,kept", [("All call times are in Eastern Time.", "America/New_York", True), ("Hours are CET.", "Europe/Oslo", True), ("We work 9-17 IST.", "Asia/Kolkata", True), ("Our clock is UTC+9.", "Asia/Tokyo", True),
                                            ("We are in Lima.", "Asia/Tokyo", False), ("Our clock is UTC+9.", "Europe/Oslo", False)])
def test_a_zone_the_brief_names_in_its_own_way(text, zone, kept):
    assert brief.check(a_form(seller={"company": "X", "timezone": zone}), text)[0]["seller"]["timezone"] == (zone if kept else "")


def test_the_hour_is_no_day():
    assert brief.check(a_form(call_times=["2027-02-10T10:00", "2027-02-09T10:00"]), "One call: Tue 9 Feb 10:00.")[0]["call_times"] == ["2027-02-09T10:00"]


def test_a_new_company_in_another_shape_is_read_too(h):
    c, who = MARKET[0]["company"], MARKET[0]["people"][0]
    h.start(prospects=[])
    h.event("prospect.created", {"company": {"id": "zz1", "name": c["name"], "headcount": 40, "about": c["builds"]}, "contacts": [{"personId": "bo", "fullName": "Bo Lund", "jobTitle": who["role"], "emailAddress": "bo@fake.example",
                                                                                                                              "remark": "prefers short mails"}],
                                 "primary_contact": {"id": "al", "name": "Al", "email": "al@fake.example", "do_not_contact": True}}, event_id="other-shape")
    p = h.app.db.prospects()["zz1"]
    assert {x["id"]: (x["address"], x["no_contact"]) for x in p["people"]} == {"bo": ("bo@fake.example", False), "al": ("al@fake.example", True)} and not p["no_contact"]
    assert p["company"]["size"] and "short mails" in p["company"]["public_notes"] and p["company"]["builds"]
    h.run_days(2)
    assert not [m for m in h.world.mail if m["to"] == "al@fake.example"]
