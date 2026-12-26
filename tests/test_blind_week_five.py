"""Blind practice week 5 (24 Dec 2026, real Claude, a market nobody here had read): two pilots, and one team with five calls in the owner's
calendar. A booking whose answer was lost was given up although it had gone through; a second rule on one topic wiped out the first; the
rules that would have won a buyer were cut off the end of the context; a colleague was asked the same thing four times; a clear yes waited
for an address and lost its price."""
import copy
import json

import pytest

from helpers_b21 import DAY, World, act, msg
from opagent import discovery as disc
from opagent import hours, terms
from opagent.context import newer_on
from opagent.plan import check_plan, limit_told, normalise
from opagent.services import CalendarSandbox, ServiceDown, SendRefused
from test_blind_week_three import WANTS, Team, no_questions_of_our_own, sent
from test_blind_week_two import A, signs
from test_practice_week_four import items, told_price, wrote

MEETING = "Never book a sales call into the half hour straight after one of the meetings already in the owner's calendar: they always overrun."
ZONE = "The calendar and every slot are in UTC. Convert a customer's local time before you book."
OLD_LIMIT = "The kit's graphics carry no flame-retardancy certificate; it is not accepted at venues requiring certified B1 graphics."
NEW_FACT = "Since April every fabric graphic we print for the kit is on flame-retardant polyester certified to B1."


def rule(i, text, by="lisa", day=0.0, cycle=0, **more):
    return {"id": f"L{i}", "topic": f"t{i}", "rule": text, "quotes": [text], "value": None, "limit": None, "confirmed": True, "confirmed_by": "owner", "superseded_by": None,
            "source": {"role": "Design lead", "person_id": by, "name": by.title(), "asked_at_days": [day], "cycle": cycle}, "learned_at_days": day, **more}


# --- a booking whose answer was lost ------------------------------------------------------------------------------------
class LostAnswer(CalendarSandbox):
    """Books, loses the answer, and drops a repeated key; it cannot be asked what it has."""
    lookup_knows = staticmethod(lambda: False)

    def __init__(self, *a):
        super().__init__(*a)
        self.lost, self.tries = 1, []

    def book(self, key, args):
        self.tries.append((key, args["slot"]))
        out = super().book(key, args)
        if self.lost:
            self.lost -= 1
            raise ServiceDown("504 the booking may or may not have been applied")
        return out

    def lookup(self, key):
        return None


def booked(tmp_path):
    w = World(tmp_path)
    w.op.calendar = w.op.policy.calendar = LostAnswer(w.op.calendar.outages, w.op.s)
    w.op.s.set_control("owner_slots", ["day-3 10:00", "day-3 11:00"])
    pid, who = w.seed(stage="call_proposed")
    w.op.s.outbox_put(f"call:{pid}:day-3 10:00", "booking", who, pid, {"prospect_id": pid, "person_id": who, "slot": "day-3 10:00", "reason": "r", "agent": "conversation",
                                                                      "tool": "book_call", "idx": 0, "cleared": {"approved": True}}, "s1")
    w.op.flush_outbox()
    return w, pid, who


def test_a_booking_whose_answer_was_lost_is_tried_again_with_its_own_key(tmp_path):
    w, pid, who = booked(tmp_path)
    assert w.row(pid, "booking")["status"] == "sending" and "day-3 10:00" not in w.op.calendar.slots()
    w.at(1.3)
    w.op.flush_outbox()
    assert w.row(pid, "booking")["status"] == "sent" and {k for k, _ in w.op.calendar.tries} == {f"call:{pid}:day-3 10:00"}
    assert w.op.s.q("SELECT 1 FROM outbox WHERE kind='booking' AND status='cancelled'") == [] and w.stage(pid) == "call_booked"


def test_a_time_that_was_never_tried_must_still_be_open(tmp_path):
    w, pid, who = booked(tmp_path)
    step = {"prospect_id": pid, "dispatch": True, "key": "k"}
    args = {"prospect_id": pid, "person_id": who, "slot": "day-3 09:00", "reason": "r"}
    ask = lambda **more: w.op.policy.evaluate({"id": "conversation", "tools": [{"name": "book_call"}]}, "book_call", args, {**step, **more})      # noqa: E731
    w.op.s.x("DELETE FROM outbox")
    assert any("open slots" in x for x in ask().never) and any("open slots" in x for x in ask(tried=False).never) and not ask(tried=True).never


def test_a_first_try_does_not_take_a_time_that_is_gone(tmp_path):
    w, pid, who = booked(tmp_path)
    w.op.s.x("DELETE FROM outbox")
    args = {"prospect_id": pid, "person_id": who, "slot": "day-3 10:30", "reason": "r", "agent": "conversation", "tool": "book_call", "idx": 0, "cleared": {"approved": True}}
    w.op.s.outbox_put("call:new", "booking", who, pid, args, "s2")
    w.op.flush_outbox()
    assert w.op.s.one("SELECT status, attempts FROM outbox WHERE key='call:new'") == {"status": "cancelled", "attempts": 0}


def test_when_a_lost_booking_is_given_up_the_owner_hears_that_it_may_stand(tmp_path):
    w, pid, who = booked(tmp_path)
    w.op.s.upsert_pipe(pid, stage="declined")
    w.at(1.3)
    w.op.flush_outbox()
    assert w.row(pid, "booking")["outcome"] == "unknown" and not w.op.s.q("SELECT 1 FROM events WHERE kind='rework'")
    w.op.s.upsert_pipe(pid, stage="in_conversation")                              # no second call beside one that may be there
    d = w.op.policy.evaluate({"id": "conversation", "tools": [{"name": "book_call"}]}, "book_call", {"prospect_id": pid, "person_id": who, "slot": "day-3 11:00", "reason": "r"}, {"prospect_id": pid})
    assert any("already has a call at day-3 10:00" in x for x in d.never)
    assert w.row(pid, "booking")["status"] == "cancelled" and any("may stand in your calendar" in i["reason"] and "day-3 10:00" in i["reason"] for i in items(w, pid))


def test_a_refusal_of_the_second_try_says_nothing_about_the_first(tmp_path):
    for knows, outcome in ((False, "unknown"), (True, "not_delivered")):
        (tmp_path / str(knows)).mkdir()
        w = World(tmp_path / str(knows))
        pid, who = w.seed(stage="in_conversation")
        w.op.mail.lookup_knows = lambda knows=knows: knows
        w.op.mail.lookup = lambda key: None
        w.op.s.outbox_put("msg:z", "message", who, pid, {"prospect_id": pid, "person_id": who, "subject": "s", "body": "b"}, "s1")
        w.op.s.x("UPDATE outbox SET status='sending'")
        row = {**w.op.s.one("SELECT * FROM outbox WHERE key='msg:z'"), "payload": {"prospect_id": pid}}
        w.op._send_failed(row, SendRefused("validation", "this key was used"), True)
        got = w.op.s.one("SELECT status, outcome FROM outbox WHERE key='msg:z'")
        assert got == {"status": "dead", "outcome": outcome}


def test_our_own_first_try_may_be_what_took_the_slot(tmp_path):
    for knows in (False, True):
        (tmp_path / str(knows)).mkdir()
        w, pid, who = booked(tmp_path / str(knows))
        w.op.calendar.lookup_knows = lambda knows=knows: knows                     # (one that can be asked has said it is not there: somebody else's)
        def taken(key, args):
            raise SendRefused("validation", "slot already taken")
        w.op.calendar.book = taken
        w.at(1.3)
        w.op.flush_outbox()
        row = w.row(pid, "booking")
        assert row["status"] == "cancelled" and (row["outcome"] == "unknown") is not knows
        assert bool(w.op.s.q("SELECT 1 FROM events WHERE kind='rework'")) is knows and any("may stand" in i["reason"] for i in items(w, pid)) is not knows


@pytest.mark.parametrize("status, outcome, counts", [("unknown", "unknown", True), ("dead", "unknown", True), ("cancelled", "unknown", True), ("dead", "not_delivered", False), ("cancelled", None, False)])
def test_no_second_call_beside_one_that_may_be_there(tmp_path, status, outcome, counts):
    w, pid, who = booked(tmp_path)
    w.op.s.x("UPDATE outbox SET status=?, outcome=?", status, outcome)
    d = w.op.policy.evaluate({"id": "conversation", "tools": [{"name": "book_call"}]}, "book_call", {"prospect_id": pid, "person_id": who, "slot": "day-3 11:00", "reason": "r"}, {"prospect_id": pid})
    assert any("already has a call at day-3 10:00" in x for x in d.never) is counts


def test_a_second_try_obeys_a_rule_learned_since_the_first(tmp_path):
    w, pid, who = booked(tmp_path)
    ask = lambda **k: w.op.policy.evaluate({"id": "conversation", "tools": [{"name": "book_call"}]}, "book_call", {"prospect_id": pid, "person_id": who, "slot": "day-3 10:00", "reason": "r"},      # noqa: E731
                                           {"prospect_id": pid, "dispatch": True, "key": f"call:{pid}:day-3 10:00", "tried": True, **k}).never
    w.op.calendar.allowed = lambda slot: True
    assert not ask()
    w.op.calendar.allowed = lambda slot: slot != "day-3 10:00"
    assert any("keep free of calls" in x for x in ask()) and not any("keep free" in x for x in ask(owner_chose_slot=True))


def test_a_lost_booking_that_a_rule_stops_is_not_booked_at_another_time(tmp_path):
    for lost in (True, False):
        (tmp_path / str(lost)).mkdir()
        w, pid, who = booked(tmp_path / str(lost))
        w.op.calendar.lookup_knows = lambda lost=lost: not lost
        real = w.op.policy.evaluate
        def stops(*a, real=real, **k):
            d = real(*a, **k)
            d.never.append("R99: no calls in this room")
            d.tier = "never"
            return d
        w.op.policy.evaluate = stops
        w.at(1.3)
        w.op.flush_outbox()
        assert w.row(pid, "booking")["status"] == "cancelled" and bool(w.op.s.q("SELECT 1 FROM events WHERE kind='rework'")) is not lost


def test_when_a_lost_booking_needs_a_new_yes_the_owner_hears_both_in_one_place(tmp_path):
    w, pid, who = booked(tmp_path)
    real = w.op.policy.evaluate
    def asks(*a, **k):
        d = real(*a, **k)
        d.needs_new_approval = lambda *x: ["something new"]
        return d
    w.op.policy.evaluate = asks
    w.at(1.3)
    w.op.flush_outbox()
    assert "may already be in place" in w.waiting(pid, "book_call")[0]["waits"] and not any("may stand" in i["reason"] for i in items(w, pid))


def test_a_booking_that_was_never_tried_is_given_up_without_a_word(tmp_path):
    w, pid, who = booked(tmp_path)
    w.op.s.x("UPDATE outbox SET status='pending'")
    w.op.s.upsert_pipe(pid, stage="declined")
    w.at(1.3)
    w.op.flush_outbox()
    assert w.row(pid, "booking")["status"] == "cancelled" and not any("may stand" in i["reason"] for i in items(w, pid))
    w.op.calendar.lookup_knows = lambda: True                                     # (a calendar that can be asked has said that it is not there)
    w.op._may_have_arrived({**w.row(pid, "booking"), "status": "sending", "payload": {"slot": "x"}}, "why")
    assert not w.op._cannot_say({"kind": "booking", "status": "sending"})
    assert not any("may stand" in i["reason"] for i in items(w, pid))


# --- two rules on one topic ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("new, old, later, gone", [
    (ZONE, MEETING, False, False), (ZONE, MEETING, True, False),
    ("Every pilot needs ten working days of notice.", "Every pilot needs five working days of notice.", True, True),
    ("Every pilot needs ten working days of notice.", "Every pilot needs five working days of notice.", False, False),
    ("Calls are now 45 minutes.", MEETING, True, False), ("Calls are Monday to Friday.", "Calls only Tuesday to Thursday.", True, True),
    ("Emails only between 9:00 and 17:00 UTC.", "Emails only Monday to Friday.", True, False),
    ("Never book calls after 18:00 UTC.", "Calls are in UTC.", True, False),
    ("Never book a call before a meeting.", "Never book a call after a meeting.", True, False),
    ("All pilots must be invoiced before the work starts, not after.", "We invoice pilots monthly.", True, False), (MEETING + " " + ZONE, MEETING, False, True)])
def test_a_rule_takes_the_place_of_another_only_when_it_is_about_the_same(new, old, later, gone):
    assert disc.replaces(rule(2, new, cycle=int(later)), rule(1, old)) is gone


BANKS = "We do not work with banks."


@pytest.mark.parametrize("new, old, later, gone", [
    ("Calls are fine on Mondays too now.", "Calls only Tuesday to Thursday.", True, False),        # (a day more, not every day: Friday stays shut)
    ("Sales calls can now be 45 minutes.", MEETING, True, False), ("From this week Ada can join sales calls.", MEETING, True, False),
    ("The owner's calendar is now in UTC, you can read it.", MEETING, True, False), ("Calls straight after a meeting are fine now.", MEETING, True, True),
    ("Pilots can now start within 3 days.", "At most 2 pilots at once.", True, False), ("Banks are fine now.", "Banks pay in advance.", True, False),
    ("Summer show graphics can be ordered by phone now.", "Graphics need a fire certificate signed by Lisbet.", True, False), ("We can now answer within 3 days.", "Every pilot needs 10 days of notice.", True, False), ("We can now take four pilots at the same time.", "We can run two pilots at once.", True, True),
    ("Banks are fine now, since the audit.", BANKS, True, True), ("Banks are fine now, since the audit.", BANKS, False, False), ("Banks are fine.", BANKS, True, False),
    ("We now take teams from 10 engineers.", "Minimum team size is 20 engineers.", True, True), ("Banks no longer need a second yes.", "Banks need a second yes from Ada.", True, True),
    ("We can no longer take banks.", "Banks need a second yes from Ada.", True, False), ("Banks are fine now, but only with Ada's yes.", BANKS, True, False),
    ("Calls are now 45 minutes.", MEETING, True, False), ("Hospitals are fine now.", BANKS, True, False), ("Banks now pay in advance.", BANKS, True, False)])
def test_what_was_closed_is_open_only_when_they_say_so(new, old, later, gone):
    assert disc.opens(rule(2, new, cycle=int(later)), rule(1, old)) is gone


@pytest.mark.parametrize("others, gone", [([], True), (["Banks need a second yes from Ada."], False)])
def test_a_rule_that_is_open_now_goes_when_it_is_clear_which_one_is_meant(tmp_path, others, gone):
    w = World(tmp_path)
    who = "kim"
    def learn(text, cycle):
        w.op.s.set_control("disc_cycle", cycle)
        w.op.s.x("INSERT INTO staff_qa(cycle,round,topic,person_id,role,stage,question,answer,at,step_id) VALUES(?,1,'banks',?,'r','statement','q',?,0,?)", cycle, who, text, text)
        return w.op._learn_rule({"person_id": who, "topic": "banks", "rule": text, "quotes": [text]})
    for t in [BANKS, *others]:
        learn(t, 0)
    learn("Banks are fine now, since the audit.", 1)
    old = next(r for r in w.op.reg.learned_rules() if r["quotes"] == [BANKS])
    assert bool(old.get("superseded_by")) is gone


def test_both_rules_on_a_topic_stay_and_a_part_of_one_is_not_a_new_one(tmp_path):
    w = World(tmp_path)
    w.op.people = Team(dagny="x")
    learn = lambda text: w.op._learn_rule({"topic": "hours", "rule": text, "quotes": [text], "person_id": "dagny", "value": None})        # noqa: E731
    learn(MEETING)
    learn(ZONE)
    live = lambda: [r["rule"] for r in w.op.reg.learned_rules() if not r["superseded_by"]]      # noqa: E731
    assert live() == [MEETING, ZONE]
    first = w.op.reg.learned_rules()[0]["id"]
    assert learn(MEETING.split(":")[0]) == {"unchanged": first} and live() == [MEETING, ZONE]
    learn(MEETING + " Ask me when in doubt.")
    assert live() == [ZONE, MEETING + " Ask me when in doubt."]


def test_a_later_number_for_one_limit_replaces_the_earlier_whatever_its_words(tmp_path):
    w = World(tmp_path)
    a = rule(1, "The maximum discount is 10 percent.", value=10.0)
    b = rule(2, "From this month a salesperson may give up to 15 percent discount to anybody who signs quickly.", value=15.0, cycle=1)
    kinds = [disc_kind(w, a), disc_kind(w, b)]
    assert kinds[0] and kinds[0] == kinds[1] and not disc.replaces(b, a) and w.op._new_limit(b, a)
    assert not w.op._new_limit({**b, "source": a["source"]}, a) and not w.op._new_limit(rule(2, ZONE, cycle=1), a)
    every, audit = "Every pilot needs ten working days of notice before it starts.", "The backlog audit needs only three working days of notice."
    w.op.reg.products["backlog-audit"] = {"id": "backlog-audit", "name": "Backlog audit"}
    assert not w.op._one_product(rule(2, audit), rule(1, every)) and w.op._one_product(rule(2, every.replace("ten", "five")), rule(1, every))
    many, big = rule(3, "At most 3 pilots at the same time.", value=3.0), rule(4, "A team of more than 40 people goes to Ada first.", value=40.0, cycle=1)
    assert [disc_kind(w, many), disc_kind(w, big)] == ["capacity_cap", "team_size_limit"] and not w.op._new_limit(big, many)       # two numbers of people are not one limit
    w.op.people = Team(dagny="x")
    for cycle, n, text in ((0, 10, a["rule"]), (1, 15, "Whoever signs quickly gets a discount of at most 15 percent, and Ada hears about it afterwards.")):
        w.op.s.set_control("disc_cycle", cycle)
        w.op._learn_rule({"topic": "discount", "rule": text, "quotes": [text], "person_id": "dagny", "value": n})
    w.op.reg.products["backlog-audit"] = {"id": "backlog-audit", "name": "Backlog audit"}
    for cycle, n, text in ((0, 10, every), (1, 3, audit)):                           # one product's number leaves everybody's as it is
        w.op.s.set_control("disc_cycle", cycle)
        w.op._learn_rule({"topic": "notice", "rule": text, "quotes": [text], "person_id": "dagny", "value": n})
        w.op.reg.products["backlog-audit"] = {"id": "backlog-audit", "name": "Backlog audit"}
    assert [r["value"] for r in w.op.reg.learned_rules() if not r["superseded_by"] and r["topic"] == "notice"] == [10.0, 3.0]
    assert [r["value"] for r in w.op.reg.learned_rules() if not r["superseded_by"] and r["topic"] == "discount"] == [15.0]


def disc_kind(w, r):
    from opagent import learned as L
    return (L.compile_rules([r], w.op.reg.rule_kinds())[0]["kind"] or {}).get("id")


# --- the rules an agent reads -------------------------------------------------------------------------------------------------
def many_rules():
    filler = ["Invoices for {} go to the accounts desk in the capital, on paper, with the order number and the name of the person who signed for it, never by phone. "
              "The desk is closed on public holidays, and a copy stays with us for seven years, whatever the customer says about it."] * 30
    return [rule(i + 1, x.format(f"region {i}")) for i, x in enumerate(filler)] + [rule(31, NEW_FACT, day=1.1)]


def test_the_rule_that_matters_for_this_customer_is_whole_and_first(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.op.reg.learned_rules = many_rules
    env = {"prospect_id": pid, "kind": "reply_received", "reply": {"body": "All graphics must be certified flame-retardant to B1."}}
    text, origin = w.op.ctx.src_learned_rules({}, env, "live", 6000)
    lines = text.split("\n")
    assert len(text) <= 6000 and lines[1].startswith("- L31 ") and NEW_FACT in lines[1] and "the rule holds" in lines[0]
    assert all(f"- L{i} " in text or f"- L{i}." in text for i in range(1, 32)) and "live, 0 not shown" in origin
    text, origin = w.op.ctx.src_learned_rules({}, env, "live", 2600)
    assert all(len(w.op.ctx.src_learned_rules({}, env, "live", n)[0]) <= n for n in range(1200, 9000, 130))
    assert len(text) <= 2600 and NEW_FACT in text and "No room for L1" in text and "live, 0 not shown" not in origin and "unless the owner confirmed" in text
    env["reply"]["body"] = "Where do invoices for region 7 go?"
    assert "- L8 " in w.op.ctx.src_learned_rules({}, env, "live", 6000)[0].split("\n")[1]


def test_a_short_line_still_says_what_the_owner_corrected(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    rules = many_rules()
    rules[3].update(value=5.0, correction={"value": 10.0, "note": "ten, not five"})
    rules[4]["owner_note"] = "Only for the north."
    w.op.reg.learned_rules = lambda: rules
    env = {"prospect_id": pid, "kind": "reply_received", "reply": {"body": "All graphics must be certified flame-retardant to B1."}}
    text = w.op.ctx.src_learned_rules({}, env, "live", 6600)[0]
    assert "ten, not five" in text and "Only for the north." in text and "goes on" in text


def test_a_rule_newer_than_a_limit_or_a_proof_is_named_beside_it(tmp_path):
    w = World(tmp_path)
    assert newer_on(OLD_LIMIT, [rule(1, NEW_FACT), rule(2, ZONE)]) == ["L1"]
    assert newer_on(OLD_LIMIT, [rule(1, NEW_FACT, by="owner")]) == [] == newer_on(OLD_LIMIT, [rule(1, NEW_FACT, superseded_by="L2")])
    w.op.reg.learned_rules = lambda: [rule(1, NEW_FACT)]
    prod = w.op.reg.products["delivery-harness"]
    prod["limits"] = [{"id": "x", "say": OLD_LIMIT, "record": OLD_LIMIT}]
    prod["evidence"][0]["claim"] = OLD_LIMIT
    pid, who = w.seed(stage="in_conversation")
    env = {"prospect_id": pid, "kind": "reply_received"}
    assert "[L1 of learned_rules speaks of this" in w.op.ctx.src_offer({}, env, "table", 5000)[0] and "[L1 of learned_rules" in w.op.ctx.src_evidence({}, env, "table", 5000)[0]


# --- a no because of a limit of ours ----------------------------------------------------------------------------------------
THEIRS = "The fire officer checks every stand: graphics must be certified flame-retardant to B1. Unless that has changed there is no point."
NO = "Nothing has changed. The kit's graphics carry no flame-retardancy certificate, so it is not accepted at venues requiring certified B1 graphics."


def limit_env(**more):
    return {"kind": "reply_received", "prospect_id": "p01", "reply": {"body": THEIRS}, "staff_directory": Team(lisa="x").directory(), "limits_unasked": [OLD_LIMIT], "team_said": [], **more}


def test_nobody_is_turned_down_for_a_limit_that_was_not_checked(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(pid="p01", stage="in_conversation")
    assert limit_told(NO, limit_env()) == OLD_LIMIT
    plan = lambda *acts, **env: check_plan(w.op.reg.agents["conversation"], normalise(copy.deepcopy(list(acts))), limit_env(**env), w.op.dir)      # noqa: E731
    no, ask = act("send_message", **msg(pid, who, NO)), act("ask_team", prospect_id=pid, person_id="lisa", question="Are the graphics certified to B1 now?")
    assert any("still holds" in p for p in plan(no)) and not any("still holds" in p for p in plan(no, ask))
    assert not limit_told(NO, limit_env(team_said=[{"person_id": "lisa", "question": "Do the kit's graphics carry a flame-retardancy certificate for B1?", "answer": "No."}]))
    assert not limit_told(NO, limit_env(staff_directory=[])) and not limit_told(NO, limit_env(reply={"body": "What does it cost?"}))
    assert not limit_told(NO, limit_env(reply={"body": "Who designs the graphics?"}))
    assert not limit_told(NO, limit_env(limits_unasked=[])) and not limit_told(NO, limit_env(kind="owner_answer")) and not limit_told("Yes, that works. Which day?", limit_env())
    assert not limit_told("I cannot confirm whether the kit's graphics are certified flame-retardant to B1 for such venues.", limit_env())
    assert not limit_told("The kit is accepted at venues requiring B1 only with certified graphics.", limit_env())


def test_a_limit_the_owners_people_have_spoken_about_is_not_asked_again(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.op.people = Team(lisa="x")
    w.op.reg.products["delivery-harness"]["limits"] = [{"id": "x", "say": OLD_LIMIT, "record": OLD_LIMIT}]
    ev = {"id": "e", "kind": "reply_received", "payload": {"prospect_id": pid, "person_id": who, "body": THEIRS}}
    env = lambda: w.op._env(w.op.reg.agents["conversation"], ev)["limits_unasked"]      # noqa: E731
    assert OLD_LIMIT in env()
    w.op.reg.learned_rules = lambda: [rule(1, "The kit's graphics carry a flame-retardancy certificate, certified to B1.")]
    assert OLD_LIMIT not in env()


# --- what a colleague has answered already ---------------------------------------------------------------------------------
STOP = "No new work goes to an account that is on stop. Give me the company's name and I will look at its ledger. {} has never been a customer of ours: nothing is open."


def test_an_answer_that_names_the_customer_is_an_answer(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    name = w.op.dir.company(pid)["name"]
    assert disc.wants_facts(STOP) and w.op._asks_back(pid, STOP.split(" {}")[0]) and not w.op._asks_back(pid, STOP.format(name))
    assert not w.op._asks_back(pid, f"Tell me which product it is and I will check.\n{name} looks fine to us.")
    w.op.dir.company = lambda p: {"name": "Core"}
    assert w.op._asks_back(pid, "Tell me the country and I will say if we can take it. That is a core rule. ")
    w.op.dir.company = lambda p: {"name": name}
    assert w.op._asks_back(pid, f"For {name} I need to know the country first, then I can say.") and w.op._asks_back(None, WANTS)


def test_the_same_question_in_other_words_is_not_put_to_a_colleague_again(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.op.people = Team(emeka=STOP.format(w.op.dir.company(pid)["name"]))
    q = "Is the account of this company on stop, with old unpaid invoices?"
    w.op._ask_team("conversation", "e1>conversation", 0, {"prospect_id": pid, "person_id": "emeka", "question": q})
    env = w.op._env(w.op.reg.agents["conversation"], {"id": "e", "kind": "reply_received", "payload": {"prospect_id": pid, "person_id": who, "body": "Hello?"}})
    ask = lambda question: check_plan(w.op.reg.agents["conversation"], normalise([act("ask_team", prospect_id=pid, person_id="emeka", question=question)]), env, w.op.dir)      # noqa: E731
    assert env["names"].startswith(w.op.dir.company(pid)["name"]) and w.op.dir.public_profile(pid) in env["names"]
    assert any("has answered this" in p for p in ask("Does this company have unpaid invoices, or is its account on stop?"))
    assert not ask("How do we invoice a pilot in euros?")
    assert not disc.same_question("What is the delivery harness pilot's lead time?", "Do they meet the requirements for the delivery harness pilot?", "delivery harness")
    acme = "Northwind Logistics, 40 engineers on GitLab CI, asks whether "
    assert not disc.same_question(acme + "we can work with GitLab CI.", acme + "the pilot can start on 3 March.", "Northwind Logistics. 40 engineers, they build on GitLab CI.")
    said = "They write: the boards must hold B1, and we open on 3 March in Lyon. "
    assert not disc.same_question(said + "Are our graphics certified to B1 now?", said + "Can we deliver the kit before 3 March?")
    assert disc.same_question(said + "Are our graphics certified to B1 now?", "Is it so that the graphics are certified to B1?")
    assert not disc.same_question("Is Acme eligible for the display kit?", "Does the display kit come with fire papers for Acme?", "Acme display kit")
    env["team_said"][0]["open"] = True
    assert not ask("Does this company have unpaid invoices, or is its account on stop?")


# --- a clear yes does not wait for an address -----------------------------------------------------------------------------
def pilot(w, pid, *acts, **env):
    return check_plan(w.op.reg.agents["pilot"], normalise(copy.deepcopy(list(acts))), {"kind": "pilot_signed", "prospect_id": pid, "staff_directory": Team(yusra="x").directory(), **env}, w.op.dir)


def test_a_yes_is_ordered_before_the_small_questions(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="pilot_signed")
    ask = act("inform_customer", **msg(pid, who, "Thank you. What address should it go to?"))
    order = act("order_pilot", prospect_id=pid, product_id=A, decider_person_id=who, request_text="three changes; address: not said yet")
    waits = lambda *a, **k: any("a clear yes waits" in p for p in pilot(w, pid, *a, **{"rule_ids": ["L12", "R8"], **k}))      # noqa: E731
    assert waits(ask) and not waits(ask, order) and not waits({**ask, "reason": "L12 asks for it first"}) and not waits({**ask, "reason": "R8 needs it"}) and not waits({**ask, "reason": "Yusra needs it first"})
    assert waits({**ask, "reason": "The boards must hold B1"}) and waits({**ask, "reason": "We will need the address in Q3"}, staff_directory=[{"id": "w1", "name": "Will"}])
    assert waits({**ask, "reason": "Needed before placing it"}, staff_directory=[{"id": "ed", "name": "Li"}])
    assert not waits(ask, price_open=True) and not waits(ask, ask_first=[{"person_id": "yusra", "said": WANTS}]) and not waits(ask, want_to_know=[{"person_id": "yusra", "said": WANTS}])
    assert not waits(ask, act("hand_to_owner", prospect_id=pid, reason="r")) and not waits(act("inform_customer", **msg(pid, who, "Thank you.")), order)


def test_whether_the_price_is_settled_is_known_to_the_check(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="pilot_signed")
    ev = {"id": "e", "kind": "pilot_signed", "payload": {"prospect_id": pid}}
    assert w.op._env(w.op.reg.agents["pilot"], ev)["price_open"] is False
    w.op.reg.learned_rules = lambda: [rule(1, "a"), rule(2, "b", superseded_by="L1")]
    ids = w.op._env(w.op.reg.agents["pilot"], ev)["rule_ids"]
    assert {"L1", "R8"} <= set(ids) and "L2" not in ids
    holds, w.op.policy.holds_back = w.op.policy.holds_back, lambda p: True
    assert w.op._env(w.op.reg.agents["pilot"], ev)["price_open"] is True            # (they wrote "please wait")
    w.op.policy.holds_back = holds
    w.op.policy.new_price_state = lambda p, prod: "tell"
    assert w.op._env(w.op.reg.agents["pilot"], ev)["price_open"] is True


def test_a_second_look_sends_no_second_mail_that_says_nothing(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="pilot_signed")
    order = act("order_pilot", prospect_id=pid, product_id=A, decider_person_id=who, request_text="three changes")
    def left(body, **payload):
        plan = normalise([copy.deepcopy(order), act("inform_customer", **msg(pid, who, body))])
        check_plan(w.op.reg.agents["pilot"], plan, {"kind": "pilot_signed", "prospect_id": pid, "payload": payload}, w.op.dir)
        return [a["tool"] for a in plan]
    assert left("I have asked the owner to place it.", again=True) == ["order_pilot"]
    assert len(left("I have asked the owner to place it.")) == len(left("Who will test it?", again=True)) == len(left("The pilot is USD 600.", again=True)) == 2


def test_a_signed_team_that_owes_us_a_word_is_reminded_too(tmp_path):
    def world(sub, ask="Do you still want it?"):
        w = World(tmp_path / sub, run_days=7)
        pid, who = w.seed(stage="pilot_signed")
        wrote(w, pid, who, "Yes, we take it.", at=1.0)
        sent(w, pid, who, "The price is USD 640 now. " + ask, 1.2, "msg:x")
        w.at(1.3 + w.op._followup_gap() / DAY)
        return w, pid
    due = lambda w: w.op.s.one("SELECT COUNT(*) n FROM events WHERE kind='reminder_due'")["n"]      # noqa: E731
    w, pid = world("a")
    w.op._ensure_reminders()
    assert due(w) == 1
    for i, (ask, n) in enumerate([("I still need the show and its dates.", 1), ("If you send me the plan, I will count the days.", 1), ("We need three days for it.", 0), ("Nothing is ordered until your yes.", 0)]):
        w, pid = world(f"ask{i}", ask)                                            # (asked without a question mark)
        w.op._ensure_reminders()
        assert due(w) == n, ask
    w, pid = world("b")
    w.op.s.x("INSERT INTO orders(order_id,prospect_id,product_id,state,stage,updated_at) VALUES('o',?,?,'queued','queued',1)", pid, A)
    w.op._ensure_reminders()
    assert due(w) == 0
    w, pid = world("d")
    w.op._capacity_full = lambda p: True                                             # (we owe them the next word)
    w.op._ensure_reminders()
    assert due(w) == 0
    w, pid = world("c")
    w.op.policy.holds_back = lambda p: True
    w.op._ensure_reminders()
    assert due(w) == 0


# --- amounts ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, theirs", [("They sign for sales spend up to USD 6,000.", True), ("Who signs sales spend up to $6,000 may say yes.", True), ("The pilot costs up to USD 6,000.", False), ("We approve pilots up to $6,000.", False), ("We approve orders up to $6,000.", False),
    ("Once someone signs the contract, we can do up to $6,000.", False), ("Leopold signs orders up to USD 6,000.", True)])
def test_what_somebody_may_sign_for_is_no_price_of_ours(text, theirs):
    assert terms.is_their_amount(terms.quotes(text)[0], {6000.0}) is theirs and not terms.is_their_amount(terms.quotes(text)[0], set())


def test_the_terms_say_the_price_that_is_in_force():
    was = "Fixed price $1,650 for one kit within 8 days. Additional kits USD 1290 each, in all $1,650.00."
    assert terms.with_new_amounts(was, {1650.0: 1790.0}) == "Fixed price $1,790 for one kit within 8 days. Additional kits USD 1290 each, in all $1,790."
    assert terms.with_new_amounts("USD 600, 600 km away", {600.0: 520.5}) == "USD 520.50, 600 km away" and terms.with_new_amounts("", {1.0: 2.0}) == ""
    assert terms.with_new_amounts("$1,000 for the pilot (includes a $500 setup credit).", {500.0: 600.0, 1000.0: 1200.0}) == "$1,200 for the pilot (includes a $500 setup credit)."


def test_one_kit_is_one_kit():
    assert terms.count(1, "kit") == "1 kit" and terms.count(3, "accepted fix") == "3 accepted fixes" and terms.count(2, "round of changes") == "2 rounds of changes"


# --- a time beside a meeting ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, need", [
    (MEETING, (1800, 0, False)), ("Leave 15 minutes between calls.", (900, 900, True)), ("No back-to-back calls please.", (-1, -1, True)),
    ("Never book a call right after a board meeting.", (-1, 0, False)), ("Keep an hour free after every meeting.", (3600, 0, False)),
    ("The calls you book yourself do not count as meetings for this.", (0, 0, False)), ("Never send the offer straight after the call.", (0, 0, False)),
    ("Straight after the sales call we book a room for the team.", (0, 0, False)), ("Do not call them within 2 days after the meeting.", (0, 0, False)), (ZONE, (0, 0, False)), ("Don't book back-to-back calls, calls are 45 minutes.", (-1, -1, True)), ("Never book any call within the hour after a meeting.", (3600, 0, False)),
    ("No calls right after the owner's meetings.", (-1, 0, False)), ("Leave the owner 30 minutes after each meeting before the next call.", (1800, 0, False)),
    ("Leave 30 minutes after a meeting before a new sales call.", (1800, 0, False)), ("Never book a call right before a board meeting.", (0, -1, False)), ("Keep 30 minutes free before each meeting.", (0, 1800, False)),
    ("Never book a call right before or right after a meeting.", (-1, -1, False)), ("Never book a call without a brief 2 hours before the call.", (0, 0, False)),
    ("Do not call them right after the meeting.", (0, 0, False)), ("Never send a quote right before a meeting.", (0, 0, False)), ("Leave 2 hours after a call before you write.", (0, 0, False)),
    ("Never book a call to go through the agenda hour after a meeting.", (0, 0, False)),
    ("Our demos are 60 minutes, so never put a call straight after a meeting.", (-1, 0, False)), ("We run 2-hour calls, never book back-to-back calls.", (-1, -1, True)),
    ("Never put calls back-to-back.", (-1, -1, True)), ("Do not book calls back-to-back with a meeting.", (-1, -1, False)),
    ("Allow 48 hours after a call to prepare the proposal.", (0, 0, False)), ("Leave 2 hours after a call before emailing a quote.", (0, 0, False)),
    ("Never leave a customer waiting 24 hours after a call.", (0, 0, False)), ("Never book a second call 24 hours after a call.", (0, 0, False)),
    ("Leave a summary in the CRM 15 minutes after each call.", (0, 0, False)), ("Never book a call straight after a meeting on an extra hour.", (-1, 0, False))])
def test_reading_how_much_rest_the_owner_needs(text, need):
    assert hours.rest([rule(1, text)]) == need and hours.rest([rule(1, text, superseded_by="L9")]) == (0, 0, False)


def test_a_hole_in_the_calendar_is_a_meeting():
    h, day = 3600.0, 86400.0
    week = [d * day + (9 + k / 2) * h for d in range(3) for k in range(8)]                     # three days, 9:00 to 12:30
    free = [t for t in week if t not in (day + 10 * h, day + 10.5 * h, 2 * day + 9 * h)]              # two holes
    near = lambda need, ours=(), now=0.0, times=free: sorted(t / h for t in hours.beside_meetings(list(times), list(ours), need, now))      # noqa: E731
    assert near((1800, 0, False)) == [24 + 11, 48 + 9.5] == near((-1, 0, False)) and near((3600, 0, False)) == [35, 35.5, 57.5, 58]
    assert near((0, 1800, False)) == [24 + 9.5] and near((0, 0, False)) == [] == near((1800, 0, False), now=None) and near((1800, 0, False), times=week) == []
    ours = [day + 10 * h, day + 10.5 * h]
    assert near((1800, 0, False), ours) == [57.5] and near((900, 900, True), ours) == [24 + 9.5, 35, 57.5]      # a call of ours counts only if the rule says so
    assert near((1800, 0, False), times=[*free, 9.25 * h]) == [24 + 11, 48 + 9.5]                 # one odd time hides nothing and frees nothing
    assert near((1800, 0, False), times=[*free, 14 * h]) == [24 + 11, 48 + 9.5] == near((-1, 0, False), times=[*free, 9.25 * h]) == near((1800, 0, False), times=[*free, 8.5 * h])
    assert near((1800, 0, False), now=2 * day + 9.2 * h) == []                                       # what lies behind us is no hole


def test_a_meeting_at_the_same_hour_every_day_is_a_hole_too():
    h, day = 3600.0, 86400.0
    near = lambda hs, need=(1800, 0, False), odd=(), step=0.5: sorted(t / h for t in hours.beside_meetings([d * day + x * h for d in range(4) for x in hs] + [x * h for x in odd], [], need, 0.0))      # noqa: E731
    grid = [9 + k / 2 for k in range(8)]
    assert near([x for x in grid if x != 10]) == [10.5, 34.5, 58.5, 82.5] and near([x for x in grid if x != 10], (0, 1800, False)) == [9.5, 33.5, 57.5, 81.5]
    assert near(grid) == [] and near([9, 10, 14, 15]) == [] and near([9, 11, 15]) == [] == near([9, 9.5, 11, 11.5, 13, 13.5])          # a calendar with few times in it has no holes to read
    assert near([*grid, 14, 14.5, 15, 15.5, 16, 16.5, 17]) == [14, 38, 62, 86] and near([*grid, 15, 15.5, 16, 16.5, 17]) == []       # an hour away may be a meeting, an afternoon is none
