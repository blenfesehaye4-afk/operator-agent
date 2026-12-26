"""25 Dec 2026: "when the owner says yes, does the right thing then happen exactly once, or do they hear why not?" (GPT's sixth reading: five cases by script)."""
import pytest
import yaml

from opagent.model import ModelResult, Scripted
from opagent.ownerwords import wants_another_time

from .conftest import FAKE_MAP, MARKET, Contract, Harness
from .test_review_third import PID, asked, decide, person, rework, started


class Quiet(Scripted):
    def complete(self, model, system, prompt, facts):
        return ModelResult({"summary": "Recorded.", "actions": []}, "scripted", model)


@pytest.fixture
def make(tmp_path):
    made = []

    def make(change=None, asks="Could we have a call?"):
        spec = yaml.safe_load(FAKE_MAP.read_text(encoding="utf-8"))
        spec["inbound"]["events"]["approval.decided"]["fields"]["edited"] = "edited_args"
        if change:
            change(spec)
        made.append(Harness(tmp_path, contract=Contract(spec, FAKE_MAP)))
        op = started(made[-1], asks)
        op.model = Quiet()
        return made[-1], op
    yield make
    for h in made:
        h.close()


def remote(h, aid):
    return next(a for a in h.world.approvals.values() if a["external_id"] == aid)


def order_asked(h, op, request="Pilot in the Red workspace. Start Tuesday."):
    h.reply(PID, "Yes, we would like the pilot. Please go ahead.")
    op.move(PID, "pilot_signed", "The customer signed.", product_id="delivery-harness")
    op.s.add_event(f"pilot_signed:{PID}:{op.s.last_inbound(PID)}", "pilot_signed", {"prospect_id": PID})
    op.execute(op.reg.agents["pilot"], "order-test>pilot", 0, {"tool": "order_pilot", "args": {"prospect_id": PID, "product_id": "delivery-harness", "decider_person_id": person(op),
               "request_text": request}}, {"event_id": "order-test>pilot", "prospect_id": PID, "kind": "pilot_signed"})
    h.tick(0.05)
    return remote(h, "order-test>pilot#0")


def call_asked(h, op, slot):
    return asked(h, op, "book_call", {"prospect_id": PID, "person_id": person(op), "slot": slot, "reason": "They asked for a call."})


@pytest.mark.parametrize("note,other", [("Yes, but please book day-4 10:00 instead.", True), ("OK. Move it to Thursday.", True), ("Fine, but a later time please.", True), ("Yes. Thursday 14:00 instead, please.", True),
                                        ("Fine, go ahead, within the brief.", False), ("Yes. If they ask for another time, check with me first.", False), ("Yes, book it for Tuesday 10:00.", False),
                                        ("Approved. Do not move it again.", False), ("Yes. I will be in the office instead of at home.", False), ("", False)])
def test_a_yes_with_another_time_does_not_book_the_old_one(make, note, other):
    assert wants_another_time(note) is other
    h, op = make()
    decide(h, call_asked(h, op, op.open_slots()[0]), note=note)
    assert len(h.world.calendar) == (0 if other else 1)
    assert any(note[:20] in w for w in rework(op)) is other


@pytest.mark.parametrize("when", ["tried once", "behind another mail"])
def test_an_approved_mail_that_waited_is_not_sent_when_it_is_out_of_date(make, when):
    h, op = make()
    who, text = person(op), "Nothing is ordered until you say yes to it."
    item = asked(h, op, "send_message", {"prospect_id": PID, "person_id": who, "subject": "Pilot", "kind": "reply", "body": text}, case="before-order")
    h.world.outages["mail"] = [(h.day, h.day + 0.4, "503")]
    if when != "tried once":
        op.s.outbox_put("msg:earlier", "message", who, PID, {"prospect_id": PID, "person_id": who, "subject": "x", "body": "An earlier note.", "agent": "conversation", "kind": "reply",
                                                                       "cleared": {"approved": True, "waits": ["tier: x"]}}, "earlier")
        op.s.x("UPDATE outbox SET rowid=-1 WHERE key='msg:earlier'")
    decide(h, item)
    decide(h, order_asked(h, op), eid="order-yes")
    assert len(h.world.orders) == 1
    for _ in range(3):
        h.tick(0.5)
    assert not [m for m in h.world.mail if text in m["body"]] and any("their pilot was ordered" in w for w in rework(op))


def test_two_changes_to_an_order_are_both_shown(make):
    h, op = make()
    order = order_asked(h, op)
    for said in ("Please use the Blue workspace instead of the Red workspace.", "Could we change the start to Friday?"):
        h.tick(0.1)
        h.reply(PID, said)
    decide(h, order)
    h.tick(0.05)
    again = remote(h, "order-test>pilot#0@2")
    assert not h.world.orders and again["summary"].index("Blue workspace") < again["summary"].index("start to Friday")
    decide(h, again, eid="again")
    h.tick(0.05)
    assert len(h.world.orders) == 1                                          # both are read now: no third question


def test_an_order_that_was_shown_cut_is_written_shorter(make):
    def short(spec):
        r = spec["outbound"]["approvals"]["request"]
        r["args"].pop("details")
        r.setdefault("types", {})["summary"] = {"type": "string", "maxLength": 350}
    h, op = make(short)
    tail = "Use only the new archive for this work."
    order = order_asked(h, op, "The pilot will review the current documents and summarize their contents. " * 8 + tail)
    assert tail not in order["summary"]
    decide(h, order)
    assert not h.world.order_submissions and any("has to be shorter" in w for w in rework(op))


@pytest.mark.parametrize("same", [True, False])
def test_another_time_beside_a_booking_that_may_stand_is_no_second_call(make, same):
    def no_lookup(spec):
        del spec["outbound"]["calendar"]["lookup"]
        spec["outbound"]["calendar"]["book"]["provider_dedupes"] = True
    h, op = make(no_lookup)
    h.world.hide.add("fake_calendar_lookup")
    h.world.dedupe = True
    first, second = op.open_slots()[:2]
    item = call_asked(h, op, first)
    h.world.outages["calendar"] = [(h.day, h.day + 0.05, "done_502")]
    decide(h, item)
    assert [c["slot"] for c in h.world.calendar] == [first]                      # it stands there, and the answer was lost
    h.event("owner.changed", {"what": "new rule", "rule_id": "RX", "text": "Wait for my review of call bookings."})
    h.tick(0.25)
    decide(h, remote(h, "q1>conversation#0@2"), eid="again", **({} if same else {"decision": "edited", "edited_args": {"slot": second}}))
    h.tick(0.25)
    assert [c["slot"] for c in h.world.calendar] == [first]
    row = op.s.one("SELECT status FROM outbox WHERE kind='booking'")["status"]
    assert (row == "sent") is same
