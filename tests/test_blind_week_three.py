"""Blind practice week 3 (24 Dec 2026, real Claude, a market nobody here had read): four pilots of four, and what it still got wrong.
Everybody was written to about the first product; a person who could only answer about a real customer was never asked again; a rule
that was said was not written down; a buyer who wanted a call heard that open times are closed, and then nothing for five days."""
import json

import pytest

from helpers_b21 import DAY, World, act, msg
from opagent import discovery as disc
from opagent.ownerwords import changes_order, doubt_in, holds_back
from opagent.plan import check_plan, normalise
from opagent.services import ServiceDown
from test_blind_week_two import A, signs
from test_practice_week_four import items, told_price, wrote
from test_review_gemini2_v6 import orders, proposed

WANTS = "Tell me what kind of refrigeration the site runs and which product, and I'll tell you if we can take it."


class Team:
    def __init__(self, **says):
        self.says, self.asked = says, []

    def directory(self):
        return [{"id": k, "name": k.title(), "role": "field service manager"} for k in self.says]

    def role_of(self, p):
        return "field service manager"

    def ask(self, p, q):
        self.asked.append((p, q))
        return self.says[p]


def no_questions_of_our_own(w):
    w.op.s.set_control("disc_sig", w.op.reg.owner_change_signature())


def said(w, person, answer, topic="open:x", cycle=0):
    w.op.s.x("INSERT INTO staff_qa(cycle,round,topic,person_id,role,stage,question,answer,at,step_id) VALUES(?,1,?,?,'r','statement','q',?,0,?)",
             cycle, topic, person, answer, f"{topic}{person}{answer[:9]}")


def sent(w, pid, who, body, at, key):
    w.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('out',?,?,?,'s',?,?)", pid, who, at * DAY, body, key)


# --- somebody who can only answer about a real customer ---------------------------------------------------------------
@pytest.mark.parametrize("answer, yes", [
    (WANTS, True), ("I need to know the country first, then I can say.", True), ("Which region is it? I can check that for you.", True),
    ("It depends on their stack. Give me the customer's framework and I'll confirm.", True),
    ("Happy to help - is this about the calendar, a visit, or approvals?", False), ("Which company is it, and who at the customer is saying yes?", False),
    ("We never take sites with an ammonia plant. For the others, tell me what the site runs and I'll check it.", True),      # (a rule and an offer)
    ("We never take sites with an ammonia plant.", False), ("Not my area, ask the accounts team.", False)])
def test_who_can_only_answer_about_a_real_customer(answer, yes):
    assert disc.wants_facts(answer) is yes


def test_a_question_about_a_customer_is_answered_at_once_and_starts_the_next_step(tmp_path):
    def answer(facts, prompt, n):
        if facts["agent"] != "conversation":
            return []
        if n == 1:
            return [act("ask_team", prospect_id=pid, person_id="yusra", question="The site runs on ammonia. Can we take it?"), act("send_message", **msg(pid, who, "I will check."))]
        return [act("send_message", **msg(pid, who, "I am sorry, we cannot take a site that runs on ammonia. Is there another site?"))]
    w = World(tmp_path, answer)
    pid, who = w.seed(stage="in_conversation")
    w.op.people = Team(yusra="No. We never take ammonia sites.")
    no_questions_of_our_own(w)
    said(w, "yusra", WANTS)
    w.reply(pid, who, "Our cold store runs on ammonia. What does a visit cost?")
    w.go(1.1)
    talks = [c for c in w.model.calls if c["key"] == ("conversation", pid)]
    assert w.op.people.asked == [("yusra", "The site runs on ammonia. Can we take it?")] and len(talks) == 2
    assert "NOT ASKED YET" in talks[0]["prompt"] and WANTS in talks[0]["prompt"] and "NOT ASKED YET" not in talks[1]["prompt"]
    assert "answered your question" in talks[1]["prompt"] and "We never take ammonia sites." in talks[1]["prompt"]
    texts = [a["args"]["body"] for a in w.waiting(pid, "send_message")]
    assert len(texts) == 1 and "ammonia" in texts[0]                       # one message, with the answer in it


def test_without_people_nobody_is_asked(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("hand_to_owner", prospect_id=f["prospect_id"], reason="Can we take it?")] if f["agent"] == "conversation" else [])
    pid, who = w.seed(stage="in_conversation")
    w.op.people = None
    w.reply(pid, who, "Can you take our site?")
    w.go(1.1)
    assert "- ask_team:" not in w.model.calls[0]["prompt"] and "a question goes to the owner" in w.model.calls[0]["prompt"]


def test_questions_to_the_team_have_an_end(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("ask_team", prospect_id=f["prospect_id"], person_id="yusra", question=f"Question {n}?")] if f["agent"] == "conversation" and
              "- ask_team:" in p else [act("write_memory", scope="prospect", subject=f["prospect_id"], key="k", value="v", commitment=False)])
    pid, who = w.seed(stage="in_conversation")
    w.op.people = Team(yusra="It depends.")
    no_questions_of_our_own(w)
    w.reply(pid, who, "Can you take our site?")
    w.go(1.1)
    assert len(w.op.people.asked) == 2                                    # asked twice in a row, then the agent has to decide
    for i in range(10):
        w.op._ask_team("conversation", f"e{i}>conversation", 0, {"prospect_id": pid, "person_id": "yusra", "question": f"More {i}?"})
    assert len(w.op.people.asked) == 8
    assert w.op._ask_team("conversation", "x>conversation", 0, {"prospect_id": pid, "person_id": "yusra", "question": "Question 1?"}) == {"answer": "It depends."}


def test_the_same_question_is_not_put_to_them_twice_and_a_dead_service_starts_the_next_step_too(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.op.people = Team(yusra="It depends.")
    ask = lambda i, q: w.op._ask_team("conversation", f"e{i}>conversation", 0, {"prospect_id": pid, "person_id": "yusra", "question": q})        # noqa: E731
    assert ask(1, "Which sites?") == ask(2, "Which sites?") == {"answer": "It depends."} and len(w.op.people.asked) == 1

    def down(p, q):
        raise ServiceDown("no line")
    w.op.people.ask = down
    assert "cannot be reached" in ask(3, "Which days?")["error"]
    ev = w.op.s.one("SELECT payload FROM events WHERE id='team:e3>conversation#0'")
    assert "no answer" in json.loads(ev["payload"])["answer"]


def test_an_unknown_person_is_not_asked(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.op.people = Team(yusra="x")
    env = {"kind": "reply_received", "prospect_id": pid, "event_id": "e", "staff_directory": w.op.people.directory()}
    out = w.op.execute(w.op.reg.agents["conversation"], "e>conversation", 0, act("ask_team", prospect_id=pid, person_id="bob", question="Can we?"), env)
    assert out["status"] == "blocked" and not w.op.people.asked


def test_before_a_price_or_an_order_the_plan_asks_first(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.op.people = Team(yusra="Yes, fine.", max="We never work on Fridays.")
    said(w, "yusra", WANTS)
    said(w, "max", "We never work on Fridays.")
    assert [x["person_id"] for x in w.op._to_ask_first(pid)] == ["yusra"]
    env = {"kind": "reply_received", "prospect_id": pid, "ask_first": w.op._to_ask_first(pid)}
    quote = [act("quote_price", **msg(pid, who, "It costs USD 900."))]
    assert any("yusra" in p and "ask_team" in p for p in check_plan(w.op.reg.agents["conversation"], normalise(quote), env, w.op.dir))
    order = [act("order_pilot", prospect_id=pid, product_id=A, decider_person_id=who, request_text="t")]
    assert any("yusra" in p for p in check_plan(w.op.reg.agents["pilot"], normalise(order), {**env, "kind": "pilot_signed"}, w.op.dir))
    w.op._ask_team("conversation", "e>conversation", 0, {"prospect_id": pid, "person_id": "yusra", "question": "R-134A, fine?"})
    assert w.op._to_ask_first(pid) == []


def test_the_order_waits_for_our_own_people(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="pilot_signed")
    plan = normalise([act("ask_team", prospect_id=pid, person_id="yusra", question="R-134A, fine?"), act("order_pilot", prospect_id=pid, product_id=A, decider_person_id=who, request_text="t"),
                      act("inform_customer", **msg(pid, who, "Thank you.")), act("write_memory", scope="prospect", subject=pid, key="k", value="v", commitment=False)])
    check_plan(w.op.reg.agents["pilot"], plan, {"kind": "pilot_signed", "prospect_id": pid}, w.op.dir)
    assert [a["tool"] for a in plan] == ["ask_team", "write_memory"]
    w.op.people = Team(yusra="Yes.")
    w.op.s.add_event(f"pilot_signed:{pid}:1", "pilot_signed", {"prospect_id": pid, "x": 1})
    w.op._ask_team("pilot", f"pilot_signed:{pid}:1>pilot", 0, {"prospect_id": pid, "person_id": "yusra", "question": "R-134A?"})
    again = w.op.s.one("SELECT * FROM events WHERE id LIKE 'team:%'")
    assert again["kind"] == "pilot_signed" and json.loads(again["payload"])["answer"] == "Yes." and json.loads(again["payload"])["x"] == 1


def test_the_same_rule_said_about_two_customers_stays_a_rule():
    rows = [{"topic": f"customer:p{i}", "person_id": "y", "answer": "We never take sites with an ammonia plant."} for i in (1, 2, 3)]
    assert disc.repeated_answers(rows) == set()


# --- what was said and not written down -------------------------------------------------------------------------------
PAVEL = "LogCheck reviews logs against the customer's own HACCP plan. Scans or photos of paper sheets are fine, and so is a spreadsheet export; we need 90 days per site. We never promise an inspection result."


def test_sentences_nobody_wrote_down_are_found():
    rows = [{"topic": "open:p", "person_id": "p", "answer": PAVEL, "at": 0.0}, {"topic": "open:y", "person_id": "y", "answer": WANTS, "at": 0.0},
            {"topic": "refunds", "person_id": "c", "answer": "Is this about a price, a discount request, or how we invoice?", "at": 0.0}]
    known = [{"rule": "Never promise that a customer will pass an inspection.", "quotes": ["We never promise an inspection result."]}]
    out = [x["quote"] for x in disc.not_written_down(rows, known)]
    assert any("photos of paper sheets are fine" in x for x in out) and any("90 days" in x for x in out)
    assert not any("inspection result" in x or "Tell me" in x or "invoice" in x for x in out)
    assert disc.not_written_down(rows, known + [{"rule": PAVEL, "quotes": [PAVEL]}]) == []


def test_a_rule_beside_an_offer_to_look_is_written_down_and_the_offer_is_not():
    rows = [{"topic": "open:y", "person_id": "y", "answer": "We never take sites with an ammonia plant. For the others, tell me what the site runs and I'll check it.", "at": 0.0}]
    assert [x["quote"] for x in disc.not_written_down(rows, [])] == ["We never take sites with an ammonia plant."]


def test_they_are_written_down_when_the_questions_end(tmp_path):
    w = World(tmp_path)
    w.op.people = Team(pavel="x")
    w.op.s.set_control("disc_cycle", 0)
    said(w, "pavel", PAVEL, "open:pavel")
    for t in w.op.reg.checklist["topics"]:
        w.op._close_topic(t["id"], "unknown", "n")
    w.op._close_topic("open:pavel", "learned", "n")
    ev = {"id": "disc:0:6", "payload": {"cycle": 0, "round": 6}, "kind": "discovery_due"}
    w.op._ask_what_was_left(ev, w.op.reg.agents["discovery"])
    rules = [r["rule"] for r in w.op.reg.learned_rules()]
    assert any("photos of paper sheets are fine" in r for r in rules) and all(not r["confirmed"] for r in w.op.reg.learned_rules())
    assert len([a for a in w.waiting() if a["tool"] == "confirm_rule"]) == len(rules)
    n = len(rules)
    w.op._ask_what_was_left(ev, w.op.reg.agents["discovery"])
    assert len(w.op.reg.learned_rules()) == n


# --- every product gets a score ---------------------------------------------------------------------------------------
def test_a_team_is_scored_for_every_product(tmp_path):
    w = World(tmp_path)
    pid, _ = w.seed(stage="new")
    env = {"kind": "new_prospect", "prospect_id": pid, "products": ["delivery-harness", "backlog-audit"]}
    score = lambda x: act("score_prospect", prospect_id=pid, product_id=x, fit=0.5, reasons=["r"], against=[], cannot_tell=False)    # noqa: E731
    one, two = normalise([score("delivery-harness")]), normalise([score("delivery-harness"), score("backlog-audit")])
    assert any("backlog-audit" in p for p in check_plan(w.op.reg.agents["research"], one, env, w.op.dir))
    assert not check_plan(w.op.reg.agents["research"], two, env, w.op.dir)


# --- the open call times -----------------------------------------------------------------------------------------------
def times(w, slots, budget=1500):
    w.op.ctx.open_slots = lambda: slots
    return w.op.ctx.src_open_slots({}, {}, "full", budget)[0]


def test_every_open_day_is_shown(tmp_path):
    w = World(tmp_path)
    week = [f"{d} February 2027 {h:02d}:{m} UTC" for d in ("Wed 10", "Fri 12", "Mon 15") for h in range(9, 17) for m in ("00", "30")]
    text = times(w, week)
    assert "Wed 10 February 2027, UTC: 09:00, 09:30" in text and "Mon 15 February 2027, UTC:" in text and text.count(":30") >= 24 and len(text) <= 1500
    assert "'Wed 10 February 2027 09:00 UTC'" in text
    few = times(w, week[:3])
    assert "; ".join(week[:3]) in few and "not shown" not in few
    cut = times(w, [f"room {i}: Wednesday the tenth, in the {i}. hour" for i in range(60)], 1000)
    assert "later times are open too" in cut and len(cut) <= 1000


# --- somebody who went quiet -------------------------------------------------------------------------------------------
def quiet(tmp_path, body="Which of these times works?", **kw):
    w = World(tmp_path, lambda f, p, n: [act("send_message", **msg(f["prospect_id"], who_is[0], "Hello, which time works for you?"))] if f["event_kind"] == "reminder_due" else [], **{"run_days": 7, **kw})
    who_is = [None]
    pid, who = w.seed(stage="in_conversation")
    who_is[0] = who
    wrote(w, pid, who, "Any time is fine.", at=1.0)
    sent(w, pid, who, body, 1.2, "msg:x")
    return w, pid, who


def reminders(w):
    return w.op.s.one("SELECT COUNT(*) n FROM events WHERE kind='reminder_due'")["n"]


def test_one_reminder_for_somebody_who_went_quiet(tmp_path):
    w, pid, who = quiet(tmp_path)
    gap = w.op._followup_gap() / DAY
    w.go(1.2 + gap - 0.1)
    assert reminders(w) == 0
    w.go(1.2 + gap + 0.05)
    assert reminders(w) == 1
    w.approve_all()
    w.go(1.2 + gap + 0.1)
    out = w.op.s.q("SELECT ref FROM messages WHERE direction='out' AND prospect_id=? ORDER BY id", pid)
    assert len(out) == 2 and out[1]["ref"].startswith(f"msg:remind:{pid}:")
    w.go(6.2)
    assert reminders(w) == 1
    w.go(6.95)
    assert w.stage(pid) == "silent" and "Any time is fine." in w.op.s.pipe(pid)["reason"]       # they had their reminder: not the owner's work


def test_no_reminder_when_we_asked_nothing_or_they_wrote_last(tmp_path):
    w, pid, who = quiet(tmp_path, body="Thank you, noted.")
    w.go(5.0)
    assert reminders(w) == 0


def test_one_reminder_also_in_a_long_run(tmp_path):
    w, pid, who = quiet(tmp_path, run_days=28)
    for day in range(2, 21):
        w.go(float(day))
        w.approve_all()
    assert reminders(w) == 1


def test_no_reminder_to_somebody_who_is_away_or_said_goodbye(tmp_path):
    w, pid, who = quiet(tmp_path / "a")
    wrote(w, pid, who, "This is an automatic reply: I am out of the office until Monday.", at=1.1)
    sent(w, pid, who, "Which of these times works?", 1.2, "msg:y")
    assert w.op.policy.away_until(pid, who)
    w.go(4.6)
    assert reminders(w) == 0
    w, pid, who = quiet(tmp_path / "b")
    w.op.s.x("UPDATE pipeline SET stage='in_conversation' WHERE prospect_id=?", pid)
    w.op.policy.opted_out = lambda p, x: True
    w.go(4.6)
    assert reminders(w) == 0


def test_a_reminder_is_not_written_when_they_answered_meanwhile(tmp_path):
    w, pid, who = quiet(tmp_path)
    ev = {"kind": "reminder_due", "payload": {"prospect_id": pid, "last_in": w.op.s.last_inbound(pid)}}
    assert not w.op._out_of_date(ev)
    wrote(w, pid, who, "Friday, please.", at=2.0)
    assert w.op._out_of_date(ev)


def test_a_quiet_team_without_a_reminder_still_goes_to_the_owner(tmp_path):
    w, pid, who = quiet(tmp_path, body="Thank you, noted.")
    w.go(6.95)
    assert w.stage(pid) == "handed_to_owner"


# --- an order that was put to the owner three times ----------------------------------------------------------------------
def test_words_the_owner_has_read_are_not_put_to_them_again(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    told_price(w, pid, who, A, "k1", 0.6)
    signs(w, pid, who)
    first = proposed(w, pid, who)
    wrote(w, pid, who, "Could we change the start to a Saturday instead?", at=1.2)
    w.op.decide(first["approval_id"], "approved", "")                  # same moment as their message, as a market's clock jumps
    assert [s for s, _ in orders(w)] == ["approved", "pending"] and w.row(pid, "order")["status"] == "cancelled"
    w.op.decide(w.waiting(pid, "order_pilot")[0]["id"], "approved", "")
    assert [s for s, _ in orders(w)] == ["approved", "approved"] and w.row(pid, "order")["status"] == "sent"


@pytest.mark.parametrize("text, waits", [
    ("I understand nothing is ordered yet, and I'll wait to hear from you once the owner has decided.", False),
    ("We'll wait to hear from our CFO.", True), ("Please wait.", True)])
def test_waiting_for_our_word_is_no_doubt(text, waits):
    assert holds_back(text) is (waits and "hear" not in text or text.startswith("Please")) and bool(doubt_in(text)) is waits and changes_order(text) is waits


# --- three planted bugs that no test caught ----------------------------------------------------------------------------------
def test_a_colleague_who_writes_does_not_answer_for_the_contact(tmp_path):
    w = World(tmp_path)
    pid = next(p for p in w.op.dir.ids() if len(w.op.dir.get(p)) > 1)
    a, b = list(w.op.dir.get(pid))[:2]
    w.seed(pid, stage="contacted", person=a, next_followup_at=5 * DAY)
    w.op._mark_replied({"payload": {"prospect_id": pid, "person_id": b, "subject": "Re", "body": "I am not the one who decides."}})
    assert w.stage(pid) == "contacted" and w.op.s.pipe(pid)["next_followup_at"] == 5 * DAY
    w.op._mark_replied({"payload": {"prospect_id": pid, "person_id": a, "subject": "Re", "body": "Tell me more."}})
    assert w.stage(pid) == "in_conversation"


def test_when_the_owner_takes_a_team_over_nothing_of_ours_crosses_with_their_mail(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    wrote(w, pid, who, "Can we talk about terms?")
    w.op.execute(w.op.reg.agents["conversation"], "e1>conversation", 0, act("send_message", **msg(pid, who, "Which terms do you mean?")), {"kind": "reply_received", "prospect_id": pid, "event_id": "e1"})
    w.op.hand_off(pid, "They want other terms.", "h1", kind="question", inbound=w.op.s.last_inbound(pid))
    assert len(w.waiting(pid, "send_message")) == 1
    w.op.decide("h1", "approved", "I will write to them myself.")
    assert w.waiting(pid, "send_message") == [] and w.stage(pid) == "handed_to_owner"


@pytest.mark.parametrize("text, out", [
    ("Please stop emailing my colleague. We are not interested.", "clear"), ("Please stop emailing my old address. I'm not happy to go on.", "clear"),
    ("Please stop emailing my colleague. We are interested, write to me.", "possible")])
def test_not_interested_is_not_going_on(text, out):
    from opagent.policy import classify_opt_out
    assert (classify_opt_out(text)[0] if classify_opt_out(text) else None) == out


# --- the yes first, also before a stage that parks the team ---------------------------------------------------------------
def test_the_signature_comes_before_the_stage_that_parks_the_team():
    plan = normalise([act("update_pipeline", prospect_id="p", stage="handed_to_owner"), act("update_pipeline", prospect_id="p", stage="pilot_signed", product_id=A),
                      act("write_memory", scope="prospect", subject="p", key="k", value="v")])
    assert [a["args"].get("stage") for a in plan] == ["pilot_signed", "handed_to_owner", None]
