"""Practice market 12 (25 Dec 2026): a call was booked for a Tuesday, two days later the owner said "no calls on Tuesday, put them at another of the times they gave you",
and nothing happened."""
import json

import pytest

from helpers_b21 import World
from opagent.services import ServiceDown, slot_seconds


class Moving:
    """A calendar that can take a call out again (or not), and a rule that comes after the booking."""

    def __init__(self, op, slots, can=True, fails=0):
        self.op, self.open, self.can, self.fails, self.out, self.shut = op, list(slots), can, fails, [], set()

    def slots(self):
        return [s for s in self.open if s not in self.shut]

    def when(self, slot):
        return slot_seconds(slot)

    def allowed(self, slot):
        return slot not in self.shut

    def against_new_rule(self, slot, since):
        return "No calls on day 5." if slot in self.shut else None

    def book(self, key, args):
        self.open.remove(args["slot"])
        return "booked"

    def lookup(self, key):
        return None

    def cancel(self, key, reason):
        if self.fails:
            self.fails -= 1
            raise ServiceDown("503 the calendar does not answer")
        self.out.append(key)
        return self.can


def booked(tmp_path, **how):
    w = World(tmp_path)
    cal = w.op.calendar = w.op.policy.calendar = Moving(w.op, ["day-5 10:00", "day-5 11:00", "day-6 10:00"], **how)
    pid, who = w.seed(stage="call_proposed")
    put(w, pid, who, "day-5 10:00")
    assert w.stage(pid) == "call_booked"
    return w, cal, pid, who


def put(w, pid, who, slot):
    w.op.s.outbox_put(f"call:{pid}:{slot}", "booking", who, pid, {"prospect_id": pid, "person_id": who, "slot": slot, "reason": "r", "agent": "conversation", "tool": "book_call", "idx": 0,
                                                                  "cleared": {"approved": True}}, f"s:{slot}")
    w.op.flush_outbox()


def told(w):
    return [json.loads(e["payload"]) if isinstance(e["payload"], str) else e["payload"] for e in w.op.s.q("SELECT payload FROM events WHERE kind='owner_answer' ORDER BY rowid")]


def test_a_call_that_a_new_rule_forbids_gets_another_time_and_then_the_old_one_goes(tmp_path):
    w, cal, pid, who = booked(tmp_path)
    w.op._ensure_calls_may_stand()
    assert not told(w)                                                          # nothing is wrong with it yet
    cal.shut = {"day-5 10:00", "day-5 11:00"}
    w.op._ensure_calls_may_stand()
    w.op._ensure_calls_may_stand()
    assert len(told(w)) == 1 and "No calls on day 5." in told(w)[0]["answer"] and "book_call" in told(w)[0]["do"]
    assert not cal.out and w.stage(pid) == "call_booked"                      # the old one stands until another one is booked
    args = {"prospect_id": pid, "person_id": who, "slot": "day-6 10:00", "reason": "r"}
    assert w.op.policy.evaluate(w.op.reg.agents["conversation"], "book_call", args, {"prospect_id": pid}).tier != "never"
    w.op._by_their_clock = lambda slot: " (08:30 town time)"
    put(w, pid, who, "day-6 10:00")
    letter = json.loads(w.op.s.one("SELECT payload FROM outbox WHERE key=?", f"told:call:{pid}:day-6 10:00")["payload"])["body"]
    assert "day-5 10:00 cannot take place" in letter and "our doing, not yours" in letter and "(08:30 town time)" in letter
    w.op._ensure_calls_may_stand()
    assert cal.out == [f"call:{pid}:day-5 10:00"] and w.stage(pid) == "call_booked" and not w.op.s.get_control("call_moves")
    assert w.op.s.one("SELECT status FROM outbox WHERE key=?", cal.out[0])["status"] == "cancelled" and len(told(w)) == 1


def test_the_clock_looks_at_booked_calls(tmp_path):
    w, cal, pid, who = booked(tmp_path)
    cal.shut = {"day-5 10:00", "day-5 11:00"}
    w.go(2.0)
    assert (w.op.s.get_control("call_moves") or {}).get(pid)


def test_without_a_new_rule_a_second_call_is_still_refused(tmp_path):
    w, cal, pid, who = booked(tmp_path)
    assert w.op.policy.evaluate(w.op.reg.agents["conversation"], "book_call", {"prospect_id": pid, "person_id": who, "slot": "day-6 10:00", "reason": "r"}, {"prospect_id": pid}).tier == "never"


@pytest.mark.parametrize("can,fails", [(True, 0), (True, 1), (False, 0)])
def test_a_forbidden_call_goes_a_day_before_also_when_no_other_time_is_found(tmp_path, can, fails):
    w, cal, pid, who = booked(tmp_path, can=can, fails=fails)
    cal.shut = {"day-5 10:00", "day-5 11:00"}
    w.at(3.0)
    w.op._ensure_calls_may_stand()
    assert not cal.out
    w.at(4.6)
    w.op._ensure_calls_may_stand()
    if fails:
        assert not cal.out and w.stage(pid) == "call_booked"                 # the calendar did not answer: asked again
        w.op._ensure_calls_may_stand()
    assert len(cal.out) == 1 and w.stage(pid) == "in_conversation" and ("is taken out of the calendar" if can else "the calendar did not confirm") in told(w)[-1]["answer"]
    notes = [r["args"] for r in w.op.s.q("SELECT args FROM approvals WHERE tool='hand_to_owner'")]
    assert any("Please take it out yourself" in n for n in notes) is (not can)


def test_a_call_of_a_team_the_owner_has_taken_over(tmp_path):
    w, cal, pid, who = booked(tmp_path)
    w.op.s.set_control("owner_has", {pid: 1})
    cal.shut = {"day-5 10:00"}
    w.at(4.6)
    w.op._ensure_calls_may_stand()
    assert len(cal.out) == 1 and not told(w) and any("please tell them" in r["args"] for r in w.op.s.q("SELECT args FROM approvals WHERE tool='hand_to_owner'"))


def test_a_crash_between_the_note_and_the_work_loses_neither(tmp_path):
    w, cal, pid, _ = booked(tmp_path)
    cal.shut = {"day-5 10:00"}
    queue = w.op.s.add_event

    class Stopped(BaseException):
        pass

    def stops(event_id, *a, **k):
        if event_id.startswith("move:"):
            raise Stopped
        return queue(event_id, *a, **k)
    w.op.s.add_event = stops
    with pytest.raises(Stopped):
        w.op._ensure_calls_may_stand()
    w.op.s.add_event = queue
    assert not w.op.s.get_control("call_moves") and not told(w)
    w.op._ensure_calls_may_stand()
    assert pid in w.op.s.get_control("call_moves") and len(told(w)) == 1


def test_a_rule_that_is_taken_back_leaves_the_call(tmp_path):
    w, cal, pid, who = booked(tmp_path)
    cal.shut = {"day-5 10:00"}
    w.op._ensure_calls_may_stand()
    assert pid in w.op.s.get_control("call_moves")
    cal.shut = set()
    w.op._ensure_calls_may_stand()
    assert not w.op.s.get_control("call_moves") and w.op.s.one("SELECT status FROM events WHERE instr(id,'move:')=1")["status"] == "skipped"
    w.at(4.6)
    w.op._ensure_calls_may_stand()
    assert not cal.out and w.stage(pid) == "call_booked"
    cal.shut = {"day-5 10:00"}                                                  # and the rule comes again: it is looked at again
    w.op._ensure_calls_may_stand()
    assert cal.out or len(told(w)) == 2


def test_the_new_time_stays_when_the_rule_goes(tmp_path):
    w, cal, pid, who = booked(tmp_path)
    cal.shut = {"day-5 10:00"}
    w.op._ensure_calls_may_stand()
    put(w, pid, who, "day-6 10:00")
    cal.shut = set()
    w.op._ensure_calls_may_stand()
    assert cal.out == [f"call:{pid}:day-5 10:00"]                               # they have two calls now: the older one goes


def test_every_team_that_wants_the_last_place_is_named(tmp_path):
    w = World(tmp_path)
    pid, _ = w.seed(stage="pilot_signed")
    for n in range(2, 8):
        w.seed(pid=f"p{n:02}", stage="in_conversation")
    w.op.dir._p["p07"]["company"]["builds"] = "live fish hatchery"
    prod = w.op.reg.products["delivery-harness"]
    prod["capacity"]["pilots_at_once"] = 1
    hint = w.op.ctx.src_order({}, {"prospect_id": pid, "product_id": prod["id"]}, "full", 6000)[0]
    assert "Team p02" in hint and "Team p07" in hint


# --- the eleventh reading (GPT) ------------------------------------------------------------------------------------------------------------------
def test_a_rule_that_comes_back_in_the_same_moment_asks_anew(tmp_path):
    w, cal, pid, who = booked(tmp_path)
    for again in (1, 2):
        cal.shut = {"day-5 10:00"}
        w.op._ensure_calls_may_stand()
        waiting = [e["id"] for e in w.op.s.q("SELECT id FROM events WHERE instr(id,'move:')=1 AND status='pending'")]
        assert len(waiting) == 1 and waiting[0].endswith(f":{again}")
        cal.shut = set()
        w.op._ensure_calls_may_stand()


def ask(w, pid, who, slot):
    w.op._ask_approval("a-move", "s-move", 0, "conversation", "book_call", {"prospect_id": pid, "person_id": who, "slot": slot, "reason": "r"}, ["R10"])


def test_a_rule_that_is_taken_back_ends_the_request_for_another_time(tmp_path):
    w, cal, pid, who = booked(tmp_path)
    cal.shut = {"day-5 10:00"}
    w.op._ensure_calls_may_stand()
    ask(w, pid, who, "day-6 10:00")
    cal.shut = set()
    w.op._ensure_calls_may_stand()
    assert w.op.s.one("SELECT status FROM approvals WHERE id='a-move'")["status"] == "withdrawn" and not w.op.s.get_control("call_moves") and w.stage(pid) == "call_booked" and not cal.out


def test_they_were_told_of_another_time_already(tmp_path):
    w, cal, pid, who = booked(tmp_path)
    cal.shut = {"day-5 10:00"}
    w.op._ensure_calls_may_stand()
    w.at(3.0)
    w.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('out',?,?,?,'Re','We have to move our call, is day 6 fine?','m1')", pid, who, w.op.s.now)
    ask(w, pid, who, "day-6 10:00")
    cal.shut = set()
    w.op._ensure_calls_may_stand()
    assert w.op.s.one("SELECT status FROM approvals WHERE id='a-move'")["status"] == "pending" and pid in w.op.s.get_control("call_moves")


def test_a_calendar_that_does_not_answer_until_the_call_begins(tmp_path):
    w, cal, pid, who = booked(tmp_path, fails=99)
    cal.shut = {"day-5 10:00"}
    w.op._ensure_calls_may_stand()
    w.at(4.6)
    w.op._ensure_calls_may_stand()
    assert w.op.s.get_control("call_moves") and w.stage(pid) == "call_booked"                 # asked again and again until then
    w.at(6.0)
    cal.fails = 0
    w.op._ensure_calls_may_stand()
    asked = [r["args"] for r in w.op.s.q("SELECT args FROM approvals WHERE tool='hand_to_owner'")]
    assert not w.op.s.get_control("call_moves") and not cal.out and any("did not answer until the call was to begin" in a and "waited for you" in a for a in asked)
    assert any("we are sorry" in e.get("do", "") for e in told(w)) and w.stage(pid) == "in_conversation"


def test_a_time_that_cannot_be_read_just_now_is_not_forgotten(tmp_path):
    w, cal, pid, who = booked(tmp_path)
    cal.shut = {"day-5 10:00"}
    w.op._ensure_calls_may_stand()
    cal.when = lambda slot: None
    w.op._ensure_calls_may_stand()
    assert pid in w.op.s.get_control("call_moves")


def test_a_call_that_may_still_stand_is_named_when_another_one_is_booked(tmp_path):
    w, cal, pid, who = booked(tmp_path, can=False)
    cal.shut = {"day-5 10:00"}
    w.op._ensure_calls_may_stand()
    w.at(4.6)
    w.op._ensure_calls_may_stand()
    row = w.op.s.pipe(pid)
    assert row["stage"] == "in_conversation" and "did not confirm" in row["reason"] and "is taken out:" not in row["reason"]
    d = w.op.policy.evaluate(w.op.reg.agents["conversation"], "book_call", {"prospect_id": pid, "person_id": who, "slot": "day-6 10:00", "reason": "r"}, {"prospect_id": pid})
    assert d.tier == "wait_for_owner" and any("day-5 10:00" in str(x) and "take it out" in str(x) for x in d.reasons)


def test_a_time_that_cannot_be_read_is_no_rule_taken_back(tmp_path):
    w, cal, pid, who = booked(tmp_path)
    cal.shut = {"day-5 10:00"}
    w.op._ensure_calls_may_stand()
    ask(w, pid, who, "day-6 10:00")
    cal.when, cal.shut = lambda slot: None, set()                                  # (the real calendar answers None for both)
    w.op._ensure_calls_may_stand()
    assert w.op.s.one("SELECT status FROM approvals WHERE id='a-move'")["status"] == "pending" and pid in w.op.s.get_control("call_moves")


def letter(w, pid, who, body, n):
    w.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('out',?,?,?,'Re',?,?)", pid, who, w.op.s.now, body, n)


def test_the_call_stands_after_all_and_they_were_told_that_it_is_off(tmp_path):
    w, cal, pid, who = booked(tmp_path)
    cal.shut = {"day-5 10:00"}
    w.op._ensure_calls_may_stand()
    letter(w, pid, who, "Our original call is off. Can you make day 6 or day 7?", "m1")        # in the same moment
    cal.shut = set()
    w.op._ensure_calls_may_stand()
    last = told(w)[-1]
    assert not w.op.s.get_control("call_moves") and "can take place after all" in last["answer"] and "write nothing" in last["do"]


def test_a_brochure_says_nothing_about_the_call(tmp_path):
    w, cal, pid, who = booked(tmp_path)
    cal.shut = {"day-5 10:00"}
    w.op._ensure_calls_may_stand()
    n = len(told(w))
    letter(w, pid, who, "Here is the brochure you asked for. Pages two and three speak of our method, and we talk to every team about it.", "m1")
    ask(w, pid, who, "day-6 10:00")
    cal.shut = set()
    w.op._ensure_calls_may_stand()
    assert w.op.s.one("SELECT status FROM approvals WHERE id='a-move'")["status"] == "withdrawn" and not w.op.s.get_control("call_moves") and len(told(w)) == n


def test_no_false_apology_when_they_were_told_before(tmp_path):
    w, cal, pid, who = booked(tmp_path, fails=99)
    cal.shut = {"day-5 10:00"}
    w.op._ensure_calls_may_stand()
    letter(w, pid, who, "Our call on day 5 is off, we are sorry.", "m1")
    w.at(6.0)
    w.op._ensure_calls_may_stand()
    assert not any("we did not tell them before" in e.get("do", "") for e in told(w)) and any("the call is off" in e.get("do", "") for e in told(w))
