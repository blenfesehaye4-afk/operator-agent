"""What the first live practice week (2026-12-24, a market and a world written by somebody else) showed: each general cause
has a test here. No model calls."""

import pytest

from operator_endpoint import automap
from operator_endpoint.adapters import FROM_THE_MARKET, ContractCalendar
from operator_endpoint.contract import Contract

from .conftest import REAL_MAP, iso
from .test_unknown_world import S, TOOLS, m, tool

DAY = 86400.0


def price(h):
    return h.app.bridge.op.reg.products["delivery-harness"]["offer"]["price_usd"]


def test_a_change_that_starts_now_is_applied_now(contacted):
    """The event named its own moment as the start; the agent took that for a later date and held every message."""
    h = contacted
    h.event("owner.changed", {"what": "price", "product_id": "harness-service", "price_usd": 222, "effective_at": iso(h.day)}, event_id="c-now")
    assert price(h) == 222 and not h.app.db.get("changes_due") and not h.app.db.get("price_hold")


def test_a_change_with_a_later_date_waits_for_it_and_survives_a_restart(contacted):
    h, before = contacted, price(contacted)
    h.event("owner.changed", {"what": "price", "product_id": "harness-service", "price_usd": 222, "effective_at": iso(h.day + 1)}, event_id="c-later")
    assert price(h) == before and len(h.app.db.get("changes_due")) == 1
    h.tick(0.5)
    assert price(h) == before
    h.restart()
    h.tick(0.6)
    assert price(h) == 222 and h.app.db.get("changes_due") == []
    assert len(h.app.bridge.op.s.get_control("price_changes")) == 1


def test_an_opt_out_goes_into_the_worlds_own_list_once(contacted):
    h, op = contacted, contacted.app.bridge.op
    h.app.bridge.c.outbound["pipeline"]["opt_out"] = {"tool": "fake_opt_out", "args": {"person": "person_id", "key": "idempotency_key"}}
    op.mem.write("prospect", "f1/x9", "contact_status", "opted_out", FROM_THE_MARKET)          # the world said so itself
    person = next(iter(op.dir.get("f3")))
    op._record_optout("f3", person, "asked", "test")
    for _ in range(2):
        h.app.bridge.mirror.sync(op)
    rows = h.app.db.q("SELECT key, prospect_id, person_id FROM ledger WHERE op='opt_out'")
    assert rows == [{"key": f"optout:f3/{person}", "prospect_id": "f3", "person_id": person}]


def test_somebody_the_market_marks_as_not_to_be_contacted_never_is(contacted):
    b = contacted.app.bridge
    b._take_in({"id": "f9", "company": {"name": "Nine", "size": "5", "builds": "x", "public_notes": ""},
                "people": [{"id": "p1", "name": "P One", "role": "CTO", "address": "p1@nine.example", "no_contact": True},
                           {"id": "p2", "name": "P Two", "role": "Lead", "address": "p2@nine.example", "no_contact": False}]})
    assert b.op.policy.opted_out("f9", "p1") and not b.op.policy.opted_out("f9", "p2")


def test_a_booking_invites_the_person_and_has_a_title():
    c = Contract.load(REAL_MAP)
    tools = {"book": tool("book", {"attendees": {"type": "array", "items": S}, "start": S, "title": S, "idempotency_key": S},
                          ["attendees", "start", "title", "idempotency_key"])}
    spec, bad = automap.check(c, m("calendar.book", "book", [("attendees", "to", ""), ("start", "slot_start", ""), ("title", "subject", "")]), tools)
    assert bad == []
    c.overlay({"calendar": {"book": spec}})
    sent = []

    class Client:
        def call(self, name, args, essential=False):
            sent.append((name, args))
            return {"call_id": "call-7", "status": "invited"}

    class Db(dict):
        def set(self, k, v):
            self[k] = v

        def unset(self, k):
            self.pop(k, None)

        def link(self, *a):
            self["link"] = a

    class Guard:
        db = Db()

        def check(self, *a):
            pass

    class Store:
        now = 0.0

        def get_control(self, k, d=None):
            return d

        def set_control(self, k, v):
            pass
    cal = ContractCalendar(c, lambda: Client(), Guard(), Store())
    cal.who = lambda pid, person: ("Acme", "ann@acme.example")
    from operator_endpoint import adapters
    old, adapters.note_attempt = adapters.note_attempt, lambda *a: None
    try:
        assert cal.book("k1", {"prospect_id": "p", "person_id": "x", "slot": "2027-01-05T10:00:00Z"}) == "booked"
    finally:
        adapters.note_attempt = old
    assert sent == [("book", {"attendees": ["ann@acme.example"], "start": "2027-01-05T10:00:00Z", "title": "Call with Acme", "idempotency_key": "k1"})]
    assert Guard.db["link"] == ("booking", "k1", "call-7")


def test_a_needed_operation_left_empty_is_asked_about_again():
    asked = []

    def ask(system, text, schema):
        asked.append(text)
        return {"maps": [] if len(asked) == 1 else [m("mail.send", "post_letter", [("recipient", "to", ""), ("text", "body", "")])]}
    over, rep = automap.find(Contract.load(REAL_MAP), list(TOOLS.values()), ask)
    assert len(asked) == 2 and "mail.send: no tool was named" in asked[1] and "pipeline.opt_out: no tool" not in asked[1]
    assert rep["found"] == {"mail.send": "post_letter"}


def test_the_owners_documents_are_read_whole(contacted):
    h = contacted
    c = h.app.bridge.c
    c.outbound["brief"] = {"documents": {"tool": "docs"}, "document": {"tool": "doc", "args": {"doc_id": "document_id"}}}

    class Client:
        def call(self, name, args, essential=False):
            return {"documents": [{"evidence_id": "EV-1", "title": "Benchmark"}]} if name == "docs" else {"evidence_id": args["doc_id"], "text": "41 of 47 fixed."}
    h.app.bridge.client = lambda: Client()
    got = h.app.bridge._documents()
    assert list(got) == ["EV-1"] and "41 of 47 fixed." in got["EV-1"] and "Benchmark" in got["EV-1"]


@pytest.mark.parametrize("down", [False, True])
def test_the_brief_is_read_together_with_the_owners_documents(contacted, monkeypatch, down):
    """What the reader of the brief gets to see: the documents too; when they cannot be read, the brief alone."""
    from operator_endpoint import brief
    from opagent.services import ServiceDown
    b, seen = contacted.app.bridge, []
    b.c.outbound["brief"] = {"documents": {"tool": "docs"}}
    b.db.set("brief_state", "waiting")
    b.db.set("brief_parts", {"brief": "We sell one thing."})

    def documents():
        if down:
            raise ServiceDown("docs: 503")
        return {"EV-1": "41 of 47 fixed."}

    def read_brief(text, ask):
        seen.append(text)
        return {"products": []}, []
    monkeypatch.setattr(b, "_documents", documents)
    monkeypatch.setattr(b, "_asker", lambda *a: object())
    monkeypatch.setattr(brief, "read_brief", read_brief)
    for _ in range(3 if down else 0):                  # it is asked for again before the brief is read without it
        assert not b._read_brief() and not seen
        b.db.set("next_wall:brief", 0)
    assert b._read_brief() and "We sell one thing." in seen[0]
    assert ("41 of 47 fixed." in seen[0]) is not down


def test_nobody_starts_before_the_brief_is_read(contacted, monkeypatch):
    """The model that reads the brief is away: no market is read and nobody is scored until it answers."""
    from operator_endpoint.model_gate import ModelRetryLater
    b, done = contacted.app.bridge, []

    def away():
        raise ModelRetryLater("overloaded")
    monkeypatch.setattr(b, "_learn_tools", lambda: None)
    monkeypatch.setattr(b, "_find_tools", lambda: None)
    monkeypatch.setattr(b, "_read_staff", lambda: done.append("staff"))
    monkeypatch.setattr(b, "_read_market", lambda: done.append("market"))
    monkeypatch.setattr(b, "_read_brief", away)
    assert b._prepare() is False and done == []
    monkeypatch.setattr(b, "_read_brief", lambda: True)
    assert b._prepare() is True and done == ["market", "staff"]


def test_a_brief_that_cannot_be_read_holds_everything_that_goes_out(contacted, monkeypatch):
    from operator_endpoint import brief
    b = contacted.app.bridge
    b.c.outbound.pop("brief", None)
    b.db.set("brief_state", "waiting")
    monkeypatch.setattr(b, "_asker", lambda *a: object())
    monkeypatch.setattr(brief, "read_brief", lambda text, ask: ({"products": []}, ["no product was named"]))
    assert b._read_brief() and b.db.get("brief_state") == "failed"
    assert b.op.s.get_control("rules_unread") == ["the brief of this run"]
