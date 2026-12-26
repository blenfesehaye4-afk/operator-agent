"""24 Dec 2026, practice week 4 played once more with real Claude: 4 pilots and a call, nothing unsafe, and what it still got wrong. A clear
yes was never ordered, because a colleague asked back and nobody put the question to the customer; a rule for everybody was said about
one customer and not written down; two right prices were blocked."""
import copy
import json

import pytest

from helpers_b21 import DAY, World, act, msg
from opagent import discovery as disc
from opagent import terms
from opagent.plan import check_plan, normalise
from test_blind_week_three import WANTS, Team, no_questions_of_our_own, quiet, reminders, sent
from test_blind_week_two import A, signs
from test_practice_week_four import items, told_price, wrote
from test_review_gemini2_v6 import orders, proposed

NOTE = act("write_memory", scope="work", subject="p01", key="open", value="The chiller type is open.", commitment=False)
AMMONIA = ("Our insurer stopped covering ammonia sites in 2025, so we no longer take any work at a site that runs an ammonia system. HFC and CO2 systems are all fine. "
           "Before any pilot, get the site's refrigerant confirmed in writing and put it in the order.")


def asked(w, pid, answer, at, n=1, person="yusra"):
    w.op.s.x("INSERT INTO staff_qa(cycle,round,topic,person_id,role,stage,question,answer,at,step_id) VALUES(-2,1,?,?,'r','customer',?,?,?,?)",
             f"customer:{pid}", person, f"Q{n}?", answer, at * DAY, f"s{n}")


def order(pid, who):
    return act("order_pilot", prospect_id=pid, product_id=A, decider_person_id=who, request_text="three changes")


# --- a yes is never left lying -----------------------------------------------------------------------------------------
def pilot_plan(w, pid, *acts, **env):
    return check_plan(w.op.reg.agents["pilot"], normalise(copy.deepcopy(list(acts))), {"kind": "pilot_signed", "prospect_id": pid, **env}, w.op.dir)


def test_a_step_about_a_signed_pilot_ends_with_an_order_a_question_or_the_owner(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="pilot_signed")
    left = lambda *a, **k: any("leaves it there" in p for p in pilot_plan(w, pid, *a, **k))        # noqa: E731
    same = act("update_pipeline", prospect_id=pid, stage="pilot_signed", reason="r", product_id=A)
    assert left(NOTE) and left(NOTE, same)
    assert not left(NOTE, order(pid, who)) and not left(NOTE, act("inform_customer", **msg(pid, who, "Which chillers do you run?")))
    assert not left(NOTE, act("hand_to_owner", prospect_id=pid, reason="r"))
    assert not check_plan(w.op.reg.agents["pilot"], normalise([copy.deepcopy(NOTE)]), {"kind": "pilot_signed", "prospect_id": pid}, w.op.dir, no_op_ok=True)
    assert not check_plan(w.op.reg.agents["pilot"], normalise([copy.deepcopy(NOTE)]), {"kind": "order_status_changed", "prospect_id": pid}, w.op.dir)


def test_a_yes_that_the_pilot_agent_leaves_lying_goes_to_the_owner(tmp_path):
    w = World(tmp_path, lambda f, p, n: [copy.deepcopy(NOTE)] if f["agent"] == "pilot" else [])
    pid, who = w.seed(stage="in_conversation")
    told_price(w, pid, who, A, "k1", 0.6)
    signs(w, pid, who)
    w.go(1.05)
    assert len([c for c in w.model.calls if c["key"] == ("pilot", pid)]) == 2                      # asked once more, then the owner
    assert [i for i in items(w, pid) if i.get("kind") == "undecided" and "neither ordered it" in i["reason"]]


def test_an_order_that_is_written_leaves_nothing_to_decide(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    told_price(w, pid, who, A, "k1", 0.6)
    signs(w, pid, who)
    ev = {"kind": "pilot_signed", "payload": {"prospect_id": pid}}
    assert not w.op._nothing_left(ev)
    proposed(w, pid, who)
    assert w.op._nothing_left(ev)


def test_who_was_told_a_new_price_and_has_not_answered_is_left_alone(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="pilot_signed")
    ev, state = {"kind": "pilot_signed", "payload": {"prospect_id": pid}}, ["wait"]
    w.op.policy.new_price_state = lambda p, prod: state[0]
    assert w.op._nothing_left(ev)
    state[0] = "tell"
    assert not w.op._nothing_left(ev)


def team(tmp_path, pilot):
    """The pilot agent's first step asks the customer; what it does after that is `pilot`."""
    def answer(f, p, n):
        if f["agent"] == "pilot":
            return [act("inform_customer", **msg(f["prospect_id"], who_is[0], "Which chillers do you run? Our field team needs it first."))] if n == 1 else pilot(f)
        return [act("send_message", **msg(f["prospect_id"], who_is[0], "Thank you, noted."))] if f["event_kind"] == "reply_received" else []
    who_is = [None]
    w = World(tmp_path, answer)
    pid, who_is[0] = w.seed(stage="in_conversation")
    told_price(w, pid, who_is[0], A, "k1", 0.6)
    signs(w, pid, who_is[0])
    w.go(1.05)
    return w, pid, who_is[0]


def pilots(w):
    return [c for c in w.model.calls if c["key"][0] == "pilot"]


def test_when_they_say_what_was_missing_the_pilot_agent_looks_again(tmp_path):
    w, pid, who = team(tmp_path, lambda f: [order(f["prospect_id"], f_who[0])])
    f_who = [who]
    assert len(pilots(w)) == 1 and not orders(w)
    w.reply(pid, who, "They are all walk-in units on R-134A.")
    w.go(1.3)
    w.go(1.31)
    assert len(pilots(w)) == 2 and "not ordered yet" in pilots(w)[1]["prompt"] and [s for s, _ in orders(w)] == ["pending"]
    w.reply(pid, who, "And when does it start?")
    w.go(1.5)
    w.go(1.51)
    assert len(pilots(w)) == 2                                        # the order is written: nothing more to look at


def test_the_pilot_agent_does_not_look_again_when_they_hold_it_back_or_the_owner_has_them(tmp_path):
    w, pid, who = team(tmp_path / "a", lambda f: [])
    w.reply(pid, who, "Please wait with the pilot until our CFO has signed.")
    w.go(1.3)
    w.go(1.31)
    assert len(pilots(w)) == 1
    w, pid, who = team(tmp_path / "b", lambda f: [])
    w.op.s.set_control("owner_has", {pid: 1.1})
    w.reply(pid, who, "They are all walk-in units.")
    w.go(1.3)
    w.go(1.31)
    assert len(pilots(w)) == 1


def test_the_same_reply_does_not_start_two_pilot_steps(tmp_path):
    w, pid, who = team(tmp_path, lambda f: [])
    n = len(w.op.s.q("SELECT id FROM events WHERE kind='pilot_signed'"))
    w.op.s.add_event(f"pilot_signed:{pid}:99", "pilot_signed", {"prospect_id": pid})
    w.op._order_forgotten({"id": "in:x", "kind": "reply_received", "payload": {"prospect_id": pid}})
    assert len(w.op.s.q("SELECT id FROM events WHERE kind='pilot_signed'")) == n + 1


def test_a_second_look_is_no_new_signature(tmp_path):
    w, pid, who = team(tmp_path, lambda f: [])
    at = w.op.policy.signed_at(pid)
    w.op._order_forgotten({"id": "in:12", "kind": "reply_received", "payload": {"prospect_id": pid}})
    assert w.op.s.one("SELECT 1 x FROM events WHERE id LIKE '%:again:in:12'") and w.op.policy.signed_at(pid) == at


# --- a colleague who asks back ------------------------------------------------------------------------------------------
def test_a_third_question_to_a_colleague_who_asks_back_is_refused_until_the_customer_writes(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.op.people = Team(yusra=WANTS)
    wrote(w, pid, who, "Two sites, paper logs.", at=1.0)
    asked(w, pid, WANTS, 1.1, 1)
    assert w.op._want_to_know(pid) == []                               # once more, with the fact that was left out
    asked(w, pid, WANTS, 1.2, 2)
    assert [x["person_id"] for x in w.op._want_to_know(pid)] == ["yusra"] and w.op._to_ask_first(pid) == []
    env = {"kind": "reply_received", "prospect_id": pid, "staff_directory": w.op.people.directory(), "want_to_know": w.op._want_to_know(pid)}
    ask = normalise([act("ask_team", prospect_id=pid, person_id="yusra", question="Can we take them, yes or no?")])
    assert any("what kind of refrigeration" in p and "asked twice" in p for p in check_plan(w.op.reg.agents["conversation"], ask, env, w.op.dir)) and ask[0]["bad"]
    wrote(w, pid, who, "Walk-in units on R-134A.", at=1.5)
    assert w.op._want_to_know(pid) == [] and w.op._to_ask_first(pid) == [{"person_id": "yusra", "said": WANTS, "again": True}]
    said = check_plan(w.op.reg.agents["conversation"], normalise([act("quote_price", **msg(pid, who, "It costs USD 900."))]),
                      {**env, "want_to_know": [], "ask_first": w.op._to_ask_first(pid)}, w.op.dir)
    assert any("again since the customer's last message" in p for p in said)
    asked(w, pid, "Yes, we can take them.", 1.6, 3)
    assert w.op._to_ask_first(pid) == [] and w.op._want_to_know(pid) == []


def test_the_agent_hears_that_only_the_customer_can_say_it(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    text = lambda answer: w.op._prompt(w.op.reg.agents["conversation"], {"kind": "owner_answer", "event_id": "e", "prospect_id": pid, "reply": {"body": answer}, "payload": {      # noqa: E731
        "prospect_id": pid, "question": "Can we?", "answer": answer, "from_team": {"person_id": "yusra", "role": "field service manager", "depth": 1}}}, "")[1]
    assert "in yusra's own words" in text(WANTS) and "own words, with one line" not in text("Yes, we can.")


# --- a rule for everybody, said about one customer ----------------------------------------------------------------------
def test_a_rule_said_about_one_customer_is_written_down_for_all(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.op.people = Team(yusra=AMMONIA)
    ask = lambda i: w.op._ask_team("conversation", f"e{i}>conversation", 0, {"prospect_id": pid, "person_id": "yusra", "question": f"Their site runs on ammonia. Fine? {i}"})    # noqa: E731
    ask(1)
    rules = [r for r in w.op.reg.learned_rules() if r["source"]["person_id"] == "yusra"]
    assert len(rules) == 3 and any("confirmed in writing" in r["rule"] for r in rules) and not any(r["confirmed"] for r in rules)
    assert len([a for a in w.waiting() if a["tool"] == "confirm_rule"]) == 3
    ask(2)
    assert len([r for r in w.op.reg.learned_rules() if r["source"]["person_id"] == "yusra"]) == 3


@pytest.mark.parametrize("answer, rules", [
    ("Yes, we can take them.", []), ("That site is fine.", []), ("Acme must sign first.", []), ("Ann must sign first.", []), ("We can only do Saturdays for this customer.", []),
    ("No. We can't take their site. We never take ammonia sites.", ["We never take ammonia sites."]), ("It must have a ladder on the roof.", []),
    ("We only do two installs that week.", ["We only do two installs that week."]), (WANTS, [])])
def test_what_is_about_this_customer_is_no_rule_for_all(answer, rules):
    assert [x["quote"] for x in disc.rules_for_all("y", answer, ["Acme Cold Stores", "Ann Lee"], [], 1.0)] == rules


# --- right prices that were blocked ---------------------------------------------------------------------------------------
def entry(pid, unit, price, pilot):
    return {"id": pid, "offer": {"unit": unit, "price_usd": price, "pilot": {"units": 6, "price_usd": pilot}}}


TWO = [entry("coilcare", "serviced unit", 145, 1180), entry("coldwatch", "unit month", 38, 2750)]


def test_a_word_both_products_are_counted_in_names_none():
    text = "Pilot: USD 2,750 fixed, for up to 8 cold units at one site. After it, USD 38 per cold unit per month."
    assert terms.price_problems(text, TWO, "coldwatch") == []
    assert terms.price_problems(text.replace("2,750", "1,180"), TWO, "coldwatch") and terms.price_problems("The CoilCare pilot is USD 2,750.", TWO, "coldwatch")
    audit = [entry("backlog-audit", "audit", 250, 250), entry("delivery-harness", "accepted change", 400, 900)]
    assert terms.price_problems("It is USD 250 per change.", audit, "backlog-audit")          # (a word of the other product only still names it)


@pytest.mark.parametrize("text, theirs, fine", [
    ("The pilot is USD 1,180, which is within your $6,000 limit.", {6000.0}, True), ("The pilot is USD 1,180, under the $6,000 you can approve yourself.", {6000.0}, True),
    ("The pilot is USD 1,180, well inside your budget of $6,000.", {6000.0}, True), ("The pilot is USD 1,180, which is within your $6,000 limit.", {5000.0}, False),
    ("The pilot is USD 500.", {500.0}, False), ("The pilot is USD 500, as you asked.", {500.0}, False), ("Yes, $500 for the pilot is fine for us.", {500.0}, False)])
def test_their_own_limit_is_no_price_of_ours(text, theirs, fine):
    assert (terms.price_problems(text, TWO, "coilcare", theirs=theirs) == []) is fine


def test_the_limit_has_to_stand_in_a_message_of_theirs(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    text = "The pilot is within your $6,000 limit."
    assert w.op.policy.price_problems(text, pid, A)
    wrote(w, pid, who, "I can sign for anything under $6,000.", at=1.0)
    assert not w.op.policy.price_problems(text, pid, A)


# --- "never told the price", although it stands in the thread --------------------------------------------------------------
def test_an_agent_that_answers_late_hears_that_they_have_read_the_price(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    assert w.op._price_they_read(pid) == ""
    sent(w, pid, who, "The pilot is USD 900 for three changes.", 0.8, "m1")
    wrote(w, pid, who, "Let's go ahead.", at=1.0)
    env = {"kind": "owner_answer", "event_id": "e", "prospect_id": pid, "reply": {"body": "Fine."}, "payload": {"prospect_id": pid, "answer": "Fine.", "question": "?"},
           "unanswered": w.op._still_unanswered(pid)}
    text = w.op._prompt(w.op.reg.agents["conversation"], env, "")[1]
    assert "HAVE read the delivery-harness pilot's price" in text and "USD 900" in text and "did reach them" in text


# --- a reminder that was weighed and not written ----------------------------------------------------------------------------
def test_a_quiet_team_whose_reminder_was_not_written_is_silent_and_not_the_owners_work(tmp_path):
    w, pid, who = quiet(tmp_path)
    w.model.answer = lambda f, p, n: []
    w.go(5.3)
    assert reminders(w) == 1 and w.op._went_quiet(pid) == ""
    w.go(6.95)
    assert w.stage(pid) == "silent"


def test_a_reminder_that_was_written_and_never_left_is_the_owners_to_know(tmp_path):
    w, pid, who = quiet(tmp_path)
    w.go(5.3)
    for a in w.waiting(pid, "send_message"):
        w.op.s.x("UPDATE approvals SET status='rejected' WHERE id=?", a["id"])
    w.at(6.9)
    assert w.op._went_quiet(pid) == ""
