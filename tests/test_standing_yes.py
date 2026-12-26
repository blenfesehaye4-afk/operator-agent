"""The owner's standing yes (26 Dec 2026): what the written rules allow goes out without a yes to each item; everything else waits as before.
Off by default. No model calls."""
import json

import pytest

from opagent import plan as planmod
from opagent.executor import DAY
from opagent.policy import Policy
from opagent.services import ServiceDown

from helpers_b21 import World, act
from test_promises import agent, ctx, env, msg, seed  # noqa: F401

PRODUCT = "delivery-harness"
REFUSED = "You pay an equal share for each change you accept. A change you refuse costs nothing, but may not be kept or used."
YES = "the setting OPERATOR_STANDING_YES"


@pytest.fixture
def op(env):  # noqa: F811
    env["op"].s.set_control("standing_yes", YES)
    return env["op"]


def price(op):
    return op.reg.products[PRODUCT]["offer"]["pilot"]["price_usd"]


def wrote(op, pid, person, body="Yes, we want the pilot. Please order it.", out=False):
    op.s.x("INSERT INTO messages(prospect_id,person_id,direction,subject,body,at) VALUES(?,?,?,?,?,?)", pid, person, "out" if out else "in", "s", body, op.s.now)


def judge(op, tool, args, aid="conversation", step=None):
    step = step or ctx(op, args["prospect_id"], aid)
    return op.policy.evaluate(agent(op, aid), tool, args, step)


def test_off_by_default_everything_waits(env):  # noqa: F811
    op = env["op"]
    pid, person = seed(op)
    assert op.s.get_control("standing_yes") is None
    d = judge(op, "send_message", msg(pid, person, "Hi, how do you check a release today?"), "outreach")
    assert d.tier == "wait_for_owner"


def test_an_ordinary_message_goes_out_and_the_reason_is_on_record(op):
    pid, person = seed(op)
    d = judge(op, "send_message", msg(pid, person, "Hi, how do you check a release today?"), "outreach")
    assert d.tier == "act_and_tell" and d.waits == [] and ("standing", f"the owner's standing yes ({YES})") in [tuple(r) for r in d.reasons]


@pytest.mark.parametrize("tool, waits, ordinary", [
    ("send_message", ["R4: states a price"], True), ("order_pilot", ["R8: pilot orders wait for the owner; their last message is of day 1.0"], True),
    ("book_call", ["tier: this now waits for the owner"], True), ("send_message", [], True),
    ("send_message", ["R4: states a price", "R5: a discount of 10%"], False), ("send_message", ["R4: states a price that is not in force"], False),
    ("apply_discount", ["R4: states a price"], False), ("record_learned_rule", [], False), ("send_message", ["R5: mentions 20% only to refuse it"], True),
    ("send_message", ["doubt: the reader is not sure"], False)])
def test_what_is_ordinary(tool, waits, ordinary):
    assert Policy.ordinary(tool, waits) is ordinary


def test_a_discount_still_waits(op):
    pid, person = seed(op, stage="in_conversation")
    wrote(op, pid, person, "Can we have 10% off?")
    d = judge(op, "send_message", msg(pid, person, "You get 10% off the pilot.", kind="reply", template="t-answer"))
    assert d.tier in ("wait_for_owner", "never")


def test_never_stays_never(op):
    pid, person = seed(op)
    op.perform("conversation", "s1", 0, "record_optout", {"prospect_id": pid, "person_id": person, "reason": "asked"})
    assert judge(op, "send_message", msg(pid, person, "Hi"), "outreach").tier == "never"


def test_what_only_needs_other_words_is_written_again_and_not_waited_for(op, monkeypatch):
    from opagent import policy
    pid, person = seed(op)
    monkeypatch.setattr(policy, "claims_to_suit", lambda body: ["we fit your team"])
    d = judge(op, "send_message", msg(pid, person, "Hi, how do you check a release today?"), "outreach")
    assert d.tier == "never" and any(r[0] == "wording" and "say it without this: says that we suit" in r[1] for r in d.reasons)
    op.s.set_control("standing_yes", None)
    assert judge(op, "send_message", msg(pid, person, "Hi, how do you check a release today?"), "outreach").tier == "wait_for_owner"


def test_an_order_needs_the_price_told_first(op):
    pid, person = seed(op, stage="pilot_signed")
    wrote(op, pid, person)
    order = {"prospect_id": pid, "product_id": PRODUCT, "decider_person_id": person, "request_text": "One pilot as offered. What to change: not said yet. Acceptance: not said yet."}
    d = judge(op, "order_pilot", order, "pilot")
    assert d.tier == "never" and any(r[0] == "price" and "quote_price before order_pilot" in r[1] for r in d.reasons), (d.tier, d.reasons, d.waits)
    wrote(op, pid, person, f"The pilot costs USD {price(op):g}.", out=True)
    d = judge(op, "order_pilot", order, "pilot")
    assert d.tier == "never" and any("refuse costs nothing" in r[1] for r in d.reasons)
    wrote(op, pid, person, f"The pilot costs USD {price(op):g}. {REFUSED}", out=True)
    wrote(op, pid, person)
    d = judge(op, "order_pilot", order, "pilot")
    assert d.tier == "act_and_tell", (d.reasons, d.waits)


def test_in_a_plan_the_order_comes_after_the_letter(tmp_path):
    """The model put the order first; the letter with the price goes out before it."""
    seen = []

    def answer(facts, prompt, n):
        if facts.get("agent") == "pilot" and n == 1:
            w = seen[0]
            return [act("order_pilot", prospect_id="p01", product_id=PRODUCT, decider_person_id=w[1], request_text="One pilot. What to change: not said yet. Acceptance: not said yet."),
                    act("inform_customer", prospect_id="p01", person_id=w[1], product_id=PRODUCT, template_id="t-answer", subject="Your pilot",
                        body=f"I am placing your pilot order now. It costs USD {w[2]:g}. {REFUSED} You can still say no.")]
        return []
    w = World(tmp_path, answer)
    op = w.op
    op.s.set_control("standing_yes", YES)
    pid, person = seed(op, stage="pilot_signed")
    seen.append((pid, person, price(op)))
    wrote(op, pid, person)
    op.s.add_event("pilot_signed:p01:1", "pilot_signed", {"prospect_id": pid, "person_id": person})
    op.tick()
    row = op.s.one("SELECT plan FROM steps WHERE agent='pilot'")
    assert [a["tool"] for a in json.loads(row["plan"])] == ["inform_customer", "order_pilot"]
    assert op.s.order_of(pid) is not None, op.s.q("SELECT tool,status,reasons FROM actions")


def test_the_letter_may_say_that_the_order_is_being_placed(op):
    pid, person = seed(op)
    plan = lambda: [act("inform_customer", prospect_id=pid, person_id=person, product_id=PRODUCT, template_id="t-answer", subject="s", body="I am placing your pilot order now."),  # noqa: E731
                    act("order_pilot", prospect_id=pid, product_id=PRODUCT, decider_person_id=person, request_text="One pilot.")]
    said = lambda e: [p for p in planmod.check_plan(agent(op, "pilot"), planmod.normalise(plan()), {"kind": "pilot_signed", "prospect_id": "p01", **e}, op.dir) if "still has to approve" in p]  # noqa: E731
    assert said({}) and not said({"standing_yes": True})


def test_our_brief_is_no_word_for_a_customer():
    f = planmod.in_their_words
    assert f("Our brief does not say when it is paid.") == "What we have in writing does not say when it is paid."
    assert f("It is not in the owner's brief.") == "It is not in what we have in writing."
    for same in ("A brief call is fine.", "Your brief says week 2.", "I will be brief."):
        assert f(same) == same
    a = planmod.normalise([{"tool": "send_message", "args": {"body": "The brief states no refund."}, "reason": ""}, {"tool": "write_memory", "args": {"value": "The brief states no refund."}, "reason": ""}])
    assert a[0]["args"]["body"].startswith("What we have") and a[1]["args"]["value"].startswith("The brief")


def test_who_wrote_first_gets_no_first_message(tmp_path):
    w = World(tmp_path, lambda facts, prompt, n: [])
    op = w.op
    pid, person = seed(op)
    wrote(op, pid, person, "Do you have time for a call?")
    op._ensure_contact()
    assert op.s.pipe(pid)["stage"] == "in_conversation" and not op.s.first_tries(pid)
    op.s.upsert_pipe(pid, stage="scored")
    assert op._out_of_date({"kind": "assigned_outreach", "payload": {"prospect_id": pid}})
    other, _ = seed(op, "p02")
    assert not op._out_of_date({"kind": "assigned_outreach", "payload": {"prospect_id": other}}) and not op._they_wrote_first(other)


def test_only_people_first(tmp_path):
    """The buyer's letter is handled; our own work waits for the next pass, and stands back when somebody writes."""
    done = []
    w = World(tmp_path, lambda facts, prompt, n: done.append(facts.get("event_kind")) or [])
    op = w.op
    pid, person = seed(op, stage="in_conversation")
    op.s.add_event("new:p02", "new_prospect", {"prospect_id": "p02"})
    op.s.add_event("reply:1", "reply_received", {"prospect_id": pid, "person_id": person, "subject": "s", "body": "What does it cost?"})
    op.tick(people_only=True)
    assert set(done) == {"reply_received"}
    op.someone_waits = lambda: True
    op.tick()
    assert set(done) == {"reply_received"}
    op.someone_waits = lambda: False
    op.tick()
    assert "new_prospect" in done


def test_the_queue_is_told_after_whoever_waits(op):
    ev = {"kind": "order_status_changed", "payload": {"state": "queued"}}
    assert op._told_enough(ev) and not op._told_enough({**ev, "payload": {"state": "done"}}) and not op._told_enough({**ev, "kind": "reply_received"})
    op.s.set_control("standing_yes", None)
    assert not op._told_enough(ev)


def staff_said(op, i, topic, text, person="boss"):
    op.s.x("INSERT INTO staff_qa(cycle,round,topic,person_id,role,stage,question,answer,at,step_id) VALUES(0,1,?,?,?,?,?,?,?,?)", topic, person, "Owner", "statement", f"q{i}", text, 1.0, f"s{i}")


def test_whoever_says_the_same_to_everything_is_not_asked_again(op):
    a, b = "Test every tool here.", "Use this rehearsal to test your endpoint."
    staff_said(op, 21, "prices", a, "twice")
    staff_said(op, 22, "refunds", a, "twice")
    assert op._same_words("twice", "prices") is None          # nor twice
    staff_said(op, 1, "prices", a)
    staff_said(op, 2, "refunds", b)
    staff_said(op, 3, "hours", a)
    assert op._same_words("boss", "prices") is None           # three times is not yet always
    staff_said(op, 4, "billing", b)
    assert op._same_words("boss", "prices") == b and op._same_words("other", "prices") is None and op._same_words(None, "prices") is None
    assert op._same_words("boss", "delivery") is None         # a topic they were not asked about: they may know this one
    for i in range(5, 11):
        staff_said(op, i, f"t{i}", b)
    assert op._same_words("boss", "delivery") == b            # after ten of them no more
    staff_said(op, 11, "delivery", "Pilots start on Mondays only.")
    assert op._same_words("boss", "delivery") is None


class Staff:
    slow = True

    def __init__(self, *asks, answer="Test every tool here."):
        self.asks, self.answer, self.said, self.down = list(asks), answer, [], 0

    def directory(self):
        return [{"id": "boss", "name": "B", "role": "Owner", "asks": self.asks}]

    def role_of(self, p):
        return "Owner"

    def ask(self, p, q):
        if self.down:
            self.down -= 1
            raise ServiceDown("503 busy")
        self.said.append(q)
        return self.answer


def test_only_where_a_question_is_slow_is_it_spared(op):
    for i, t in enumerate(("prices", "refunds", "hours", "billing")):
        staff_said(op, i, t, "Test every tool here.")
    op.people = Staff()
    ask = lambda i: op._ask_staff("disc:0:1>discovery", {"topic": "prices", "person_id": "boss", "question": f"Discounts {i}?"})["answer"]  # noqa: E731
    assert ask(1) == "Test every tool here." and not op.people.said
    op.people.slow = False
    assert ask(2) == "Test every tool here." and op.people.said == ["Discounts 2?"]


def test_the_worlds_own_questions_come_first_and_once_in_a_round(op):
    op.people = Staff("Who may give a discount?", "When can a pilot start?", "What is new?", "And the fourth?", answer="Only Finance may give a discount.")
    op.people.down = 1
    op._ask_what_is_suggested(0)
    assert op.people.said == ["When can a pilot start?", "What is new?"]        # the first could not be asked now
    op._ask_what_is_suggested(0)
    op._ask_what_is_suggested(0)
    assert op.people.said == ["When can a pilot start?", "What is new?", "Who may give a discount?"]
    rows = op.s.q("SELECT topic, answer, cycle FROM staff_qa")
    assert {r["topic"] for r in rows} == {"suggested:boss"} and len(rows) == 3 and "Only Finance" in rows[0]["answer"]
    op._ask_what_is_suggested(1)                                                # after a change of the owner's their answers may be others
    assert len(op.people.said) == 6 and op.people.said[3:] == ["Who may give a discount?", "When can a pilot start?", "What is new?"]
    op.people = None
    op._ask_what_is_suggested(2)


def test_they_are_asked_before_the_discovery_step(op, monkeypatch):
    op.people, order = Staff("Who may give a discount?"), []
    monkeypatch.setattr(op, "_handle_safely", lambda ev: order.append((ev["kind"], list(op.people.said))))
    op._handle_or_leave({"id": "disc:0:1", "kind": "discovery_due", "payload": {"cycle": 0, "round": 1}})
    op._handle_or_leave({"id": "x", "kind": "heartbeat", "payload": {}})
    assert order == [("discovery_due", ["Who may give a discount?"]), ("heartbeat", ["Who may give a discount?"])]


def test_our_team_is_not_asked_while_a_customer_would_wait_for_it(op):
    from types import SimpleNamespace
    pid, person = seed(op, stage="in_conversation")
    ev = {"id": 1, "kind": "reply_received", "payload": {"prospect_id": pid, "person_id": person, "subject": "s", "body": "Who pays?"}, "dedupe_key": "reply:x"}
    asks = lambda **p: "ask_team" in [t["name"] for t in op._ready(agent(op, "conversation"), ev)[0]["tools"]]  # noqa: E731
    op.people = SimpleNamespace(slow=False, directory=lambda: [{"id": "boss", "name": "B", "role": "Owner"}])
    assert asks()
    op.people.slow = True
    assert not asks()


def test_the_agents_read_the_standing_yes(op):
    pid, person = seed(op, stage="in_conversation")
    text = ctx(op, pid, "conversation")["context_text"]
    assert "THE OWNER'S STANDING YES" in text and "never tell a customer that these need somebody's approval" in text
    text = ctx(op, pid, "pilot", kind="pilot_signed")["context_text"]
    assert "goes out in this step" in text
    op.s.set_control("standing_yes", None)
    assert "STANDING YES covers" not in ctx(op, pid, "pilot", kind="pilot_signed")["context_text"] and "THE OWNER'S STANDING YES (" not in ctx(op, pid, "conversation")["context_text"]


@pytest.mark.parametrize("given, stage", [(None, "needs_review"), (YES, "scored")])
def test_a_team_whose_profile_says_nothing_is_on_the_owners_list(op, given, stage):
    """Research cannot tell whether they fit: with the standing yes the owner's own list of targets decides, without it the owner is asked."""
    op.s.set_control("standing_yes", given)
    out = op.perform("research", "s1", 0, "score_prospect", {"prospect_id": "p03", "product_id": PRODUCT, "fit": 0.3, "cannot_tell": True, "reasons": ["the profile says nothing"]})
    pipe = op.s.pipe("p03")
    assert pipe["stage"] == stage, out
    if given:
        assert pipe["fit"] >= op.policy.rule_params("R2").get("min_fit", 0.6)
    op.perform("research", "s2", 0, "score_prospect", {"prospect_id": "p04", "product_id": PRODUCT, "fit": 0.0, "against": ["unfit: they build no software at all"]})
    assert op.s.pipe("p04")["stage"] == "unfit"
