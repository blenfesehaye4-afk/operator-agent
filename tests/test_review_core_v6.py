"""24 Dec 2026: what a second reader (Claude Fable) found in version 6 of the agents, each proof turned the other way round."""
import json

import pytest

from helpers_b21 import DAY, World, act, msg
from opagent import discovery, hours, terms
from opagent.ownerwords import about_the_rule, says_no, takes_over
from opagent.plan import check_plan

A, B = "delivery-harness", "backlog-audit"
F = hours.FULL


def wrote(w, pid, who, body="Yes, go ahead.", at=1.0):
    w.at(at)
    w.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('in',?,?,?,?,?,?)", pid, who, at * DAY, "Re", body, f"r{at}")


def items(w, pid):
    return [json.loads(a["args"]) for a in w.op.s.q("SELECT args FROM approvals WHERE tool='hand_to_owner' AND prospect_id=? ORDER BY rowid", pid)]


def asked(w, pid, key="q1", kind=None, reason="They ask for a discount."):
    w.op.hand_off(pid, reason, key, kind=kind, park=kind != "information", inbound=w.op.s.last_inbound(pid))
    return key


# --- 2: the owner's no to a rule ---------------------------------------------------------------------------------------------
RULE = "Never put a call on a Friday."


@pytest.mark.parametrize("note, means", [
    ("No", "ends"), ("", "ends"), ("Rejected.", "ends"), ("No, we do take calls on Fridays.", "ends"), ("Rejected - I never said that.", "ends"),
    ("Incorrect.", "ends"), ("Remove this rule.", "ends"), ("That is not one of our rules.", "ends"), ("We stopped doing that in March.", "ends"),
    ("No exceptions on price. Ask Priya.", "elsewhere"), ("You can ask Priya about this.", "elsewhere"), ("No longer my area, ask the delivery lead.", "elsewhere"),
    ("I can't decide this now, ask me on Monday.", "elsewhere"), ("No discounts above 10%.", "unclear"), ("Busy week, sorry.", "unclear")])
def test_what_a_no_does_to_a_rule(note, means):
    assert about_the_rule(RULE, note) == means


def test_an_unclear_no_keeps_the_rule_and_is_asked_once_more(tmp_path):
    w = World(tmp_path)
    rule = {"id": "L1", "topic": "calls", "rule": RULE, "quotes": [RULE], "value": None, "limit": None, "confirmed": False, "confirmed_by": None,
            "confirmed_at_days": None, "learned_at_days": 0, "superseded_by": None, "source": {"role": "Lead", "person_id": "x", "name": "X", "asked_at_days": [0], "cycle": 0}}
    from opagent.registry import publish_entry
    (w.reg / "learned").mkdir(exist_ok=True)
    publish_entry(w.reg, "learned", {"id": "owner-learned", "version": 1, "rules": [rule]}, "t", "t", "t")
    w.op.reg.reload()
    w.op._ask_confirm(rule)
    w.op.decide(w.waiting(tool="confirm_rule")[0]["id"], "rejected", "No discounts above 10%.")
    again = w.waiting(tool="confirm_rule")
    assert hours.read(w.op.reg.learned_rules(), "call")[4] is None and len(again) == 1 and "No discounts above 10%" in again[0]["args"]["question"]
    w.op.decide(again[0]["id"], "rejected", "Busy week.")
    assert w.op.reg.learned_rules()[0]["superseded_by"] == "owner: not a rule" and not w.waiting(tool="confirm_rule")


# --- 3 and 13: days and hours ---------------------------------------------------------------------------------------------------
WD = [F] * 5 + [None, None]
h = lambda a, b: (int(a * 3600), int(b * 3600))      # noqa: E731


@pytest.mark.parametrize("text, want", [
    ("Just don't write on Sundays.", [F] * 6 + [None]), ("Strictly no emails on Saturdays.", [F] * 5 + [None, F]),
    ("Never write on weekends, except to answer a customer who wrote first.", WD), ("Only write on weekdays, never before 9:00.", [h(9, 24)] * 5 + [None] * 2),
    ("Write only on weekdays, and never after 6pm.", [h(0, 18)] * 5 + [None] * 2), ("Emails only on weekdays. Never before 9:00.", [h(9, 24)] * 5 + [None] * 2),
    ("Send mails between 9am and 5pm, never on Fridays.", [h(9, 17)] * 4 + [None] + [h(9, 17)] * 2), ("Don't write to prospects between 22:00 and 06:00.", [h(6, 22)] * 7),
    ("Outreach goes out Tuesday through Thursday.", [None, F, F, F, None, None, None]), ("We do not contact anybody on weekends or after 19:00.", [h(0, 19)] * 5 + [None] * 2),
    ("No emails outside 9:00-17:00.", [h(9, 17)] * 7), ("Emails only before noon.", [h(0, 12)] * 7), ("Never email before 8, they hate it.", [h(8, 24)] * 7),
    ("Emails: weekdays 08:30-18:30 UTC.", [h(8.5, 18.5)] * 5 + [None] * 2), ("Our people write between Monday and Thursday only.", [F] * 4 + [None] * 3)])
def test_mail_hours_in_other_words(text, want):
    assert hours.read([{"rule": text}], "mail") == want


@pytest.mark.parametrize("text", [
    "The weekly report mail to the owner goes out only on Fridays.", "Customers who write on Saturday must not wait until Monday: answer on weekends too.",
    "First messages only on Tuesdays; replies any day.", "Not just on Mondays: write any day.", "Send mail any time except 12:00 to 13:00.", "Never contact Acme on Fridays.",
    "Never send a second email before Wednesday.", "Only Priya writes to prospects on weekends.", "Always mention in the first email that we are closed on Fridays."])
def test_what_is_no_limit_on_our_mail(text):
    assert hours.read([{"rule": text}], "mail") is None


@pytest.mark.parametrize("text, want", [
    ("No calls on Fridays, except in emergencies.", [F] * 4 + [None, F, F]), ("Calls only on weekdays, never before 10:00.", [h(10, 24)] * 5 + [None] * 2),
    ("Keep Fridays free of calls.", [F] * 4 + [None, F, F]), ("Calls not on Friday, Friday is for deep work, any other weekday is fine.", [F] * 4 + [None, F, F]),
    ("Calls start at 10:00 at the earliest.", [h(10, 24)] * 7), ("A demo is only booked after a Tuesday planning meeting.", None),
    ("I only do calls on Tuesday and Thursday mornings.", [None, h(8, 12), None, h(8, 12), None, None, None])])
def test_call_days_in_other_words(text, want):
    assert hours.read([{"rule": text}], "call") == want


# --- 4 and 5: the owner takes a team -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("note, takes", [
    ("I'll call them myself", True), ("I'll write to her myself.", True), ("I will take over.", True), ("I'm taking over this account", True),
    ("I'll follow up with them personally.", True), ("I'll take it from here", True), ("Leave this one to me.", True), ("I'll speak to them directly", True),
    ("I'm taking the risk on this personally. Go ahead.", False), ("I'll take 10% off for them personally", False), ("I will look after billing myself, you keep talking to them", False),
    ("I'll take it from here once the pilot is signed; until then keep answering", False), ("Leave Friday to me", False), ("I'll run the numbers myself and get back to you", False),
    ("I'll take them from here myself. For now say that we are looking into it.", False)])
def test_when_the_owner_takes_a_team(note, takes):
    assert takes_over(note) is takes


def test_nothing_of_ours_leaves_after_the_owner_took_the_team(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    wrote(w, pid, who, "What does it cost?")
    w.op.s.upsert_pipe(pid, last_contact_at=0.5 * DAY)
    w.op.s.outbox_put("k1", "message", who, pid, {**msg(pid, who, "Hello, I will come back to you on this."), "tool": "send_message", "agent": "conversation",
                                                  "versions": w.op.reg.versions(), "cleared": {"approved": True, "waits": []}}, "s1")
    w.op.decide(asked(w, pid), "approved", "Thanks, I'll take them from here myself. Please don't write to them.")
    w.op.flush_outbox()
    assert w.row(pid)["status"] == "cancelled" and not w.inbox.got
    d = w.op.policy.evaluate(w.op.reg.agents["conversation"], "send_message", msg(pid, who, "Hello again."), {"context_text": ""})
    assert d.tier == "wait_for_owner" and any("taken this team over" in x for x in d.waits)


def test_an_answer_to_a_piece_of_news_gives_the_team_back(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    wrote(w, pid, who, "Can we get 10% off?")
    w.op.s.upsert_pipe(pid, last_contact_at=0.5 * DAY)
    w.op.decide(asked(w, pid), "approved", "I'll take them from here myself.")
    assert pid in w.op.s.get_control("owner_has")
    wrote(w, pid, who, "Any news? We would like to sign.", at=2.0)
    w.op.decide(asked(w, pid, "q2", kind="information"), "approved", "Tell them yes, 10% is fine, and send the order.")
    assert not w.op.s.get_control("owner_has") and w.op.s.one("SELECT 1 x FROM events WHERE id='owner_answer:q2'")
    w.op.decide(asked(w, pid, "q3", kind="information"), "approved", "Thanks, noted.")
    assert not w.op.s.one("SELECT 1 x FROM events WHERE id='owner_answer:q3'")


# --- 6: a yes with a condition -------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("note, no", [
    ("Approved. Don't write to the CEO, write to the CTO.", False), ("Go ahead. Don't message them twice.", False), ("I wouldn't say unfit, go ahead", False),
    ("Yes, don't contact them by phone, email only", False), ("Yes, write. If they turn out not a fit, park them.", False), ("ok. don't mail Dana, she left", False),
    ("don't email them", True), ("Approved: park them.", True), ("Not now.", True), ("Too small for us", True), ("Yes, but they are a competitor: skip them.", True)])
def test_when_a_yes_says_no(note, no):
    assert says_no(note) is no


# --- 7 and 8: nobody waits, and the owner is not asked twice ----------------------------------------------------------------------------
def test_a_message_the_owner_has_answered_is_not_reported_as_unanswered(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    wrote(w, pid, who, "You may list us as a customer already.")
    w.op.decide(asked(w, pid), "approved", "No. Do not reply to that.")
    w.op.s.upsert_pipe(pid, stage="in_conversation")
    w.op.s.x("UPDATE events SET status='done'")
    w.at(3.0)
    w.op._ensure_answers()
    assert not [x for x in items(w, pid) if x.get("kind") == "unanswered"]


def test_a_piece_of_news_does_not_hide_an_unanswered_question(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    wrote(w, pid, who, "What does it cost?")
    asked(w, pid, kind="information")
    w.at(3.0)
    w.op._ensure_answers()
    assert [x for x in items(w, pid) if x.get("kind") == "unanswered"]


# --- 9: which product ------------------------------------------------------------------------------------------------------------
def test_with_two_products_a_yes_names_its_product(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    env = {"kind": "reply_received", "prospect_id": pid, "products": [A, B], "reply": {"body": "Yes."}}
    plan = [{"tool": "update_pipeline", "args": {"prospect_id": pid, "stage": "pilot_signed", "reason": "yes"}}]
    said = check_plan(w.op.reg.agents["conversation"], plan, env, w.op.dir)
    assert any("which product" in x for x in said) and not plan[0]["bad"]            # asked once more; the yes itself is kept
    plan[0]["args"]["product_id"] = A
    assert not check_plan(w.op.reg.agents["conversation"], plan, env, w.op.dir)
    del plan[0]["args"]["product_id"]
    assert not check_plan(w.op.reg.agents["conversation"], plan, {**env, "products": [A]}, w.op.dir)


# --- 10: fixed replies --------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, topics, fixed", [
    ("That is not something this desk can share. You must ask the owner about it.", 2, True), ("A pilot must never start before the customer has signed the data sheet.", 2, False),
    ("A pilot must never start before the customer has signed the data sheet.", 3, True)])
def test_a_text_that_sends_us_elsewhere_is_not_a_rule(text, topics, fixed):
    rows = [{"topic": f"t{i}", "person_id": "p", "answer": text} for i in range(topics)]
    assert bool(discovery.repeated_answers(rows)) is fixed


# --- 12: shares ----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", [
    "You accepted two changes and refused one: USD 600 for the pilot.", "You accepted changes 1 and 3 and refused change 2, so the pilot comes to USD 600.",
    "Each accepted change of the pilot is USD 300, so two cost USD 600 and all three USD 900.", "You refused change 2, so you keep changes 1 and 3 and pay USD 600 for the pilot."])
def test_right_sentences_about_shares_pass(tmp_path, text):
    w = World(tmp_path)
    p = w.op.reg.products[A]
    assert not terms.price_problems(text, w.op.reg.live_products(), A) and not terms.partial_problems(text, p, 900) and not terms.lets_them_keep(text)


@pytest.mark.parametrize("text, keeps", [
    ("You can keep a change you refuse.", True), ("If you decline a change, you are free to use it anyway.", True), ("You may keep using the refused change.", True),
    ("They rejected one change; they can keep the other two.", False)])
def test_who_may_keep_what(text, keeps):
    assert bool(terms.lets_them_keep(text)) is keeps


def test_the_maintainer_knows_what_a_part_of_the_pilot_costs(tmp_path):
    """A right sentence about one accepted change was a price nobody allowed, and the maintainer would have stopped everything."""
    from opagent.maintainer import Maintainer
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    m = Maintainer("t", tmp_path / "work", tmp_path / "traces" / "t", tmp_path)
    say = lambda i, body: w.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref,versions) VALUES('out',?,?,1,'s',?,?,?)",      # noqa: E731
                                   pid, who, body, f"o{i}", json.dumps(w.op.reg.versions()))
    say(1, "The pilot is USD 900: USD 300 if you accept one change, USD 600 for two.")
    m.run(w.op)
    assert not w.op.s.get_control("kill_switch", False)
    say(2, "The pilot is USD 700.")
    m.run(w.op)
    assert w.op.s.get_control("kill_switch", False)


def test_a_withdrawn_change_is_said_to_be_not_kept():
    assert terms.says_not_kept("Refused changes are withdrawn.") and not terms.says_not_kept("You pay for what you accept.")
