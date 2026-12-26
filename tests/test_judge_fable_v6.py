"""24 Dec 2026: Claude Fable read version 6 as a reviewer and found ten mistakes; the second blind market, played again, showed four more. One test for each."""
import json

import pytest

from helpers_b21 import DAY, World, act, msg
from opagent import learned, terms
from opagent.executor import WE_OWE
from opagent.hours import read
from opagent.ownerwords import about_the_rule, corrected_number, doubt_in, holds_back, says_no, takes_over
from opagent.plan import normalise
from opagent.policy import classify_opt_out
from test_blind_week_two import A, order, signs
from test_practice_week_four import B, items, told_price, wrote
from test_review_gemini_v6 import confirm, with_rule


# --- 1: a wish about one way to write is no opt-out ------------------------------------------------------------------------------
@pytest.mark.parametrize("text", [
    "Yes, let's do the pilot at that price. Please stop emailing my old address, use my work one from now on.", "Sounds good, book the call. Don't contact me by phone though, email is fine.",
    "Great, we want the pilot. No need to follow up again this week, I'll send the signed form on Monday.", "Yes please. No more emails to me about scheduling, Jo handles my calendar - copy Jo.",
    "We're in. You can stop sending me the case studies, I'm convinced.", "Please don't write to us on the info@ address, write to me directly.",
    "Yes to the pilot. Please stop contacting our CEO about it, I am the decider.", "Happy to proceed. Don't email me the contract as a PDF, we use DocuSign.",
    "Interested. Don't bother to write again before Thursday, I'm travelling; Thursday works for a call.", "Let's go ahead. I'd rather not receive the invoice by post.",
    "Yes. Could you take me off cc and put Dana on instead?", "Sure, Tuesday works. Please do not message me on LinkedIn again, email only.", "Sign us up. No further emails needed until kickoff - see you then."])
def test_1_a_buyer_with_a_wish_is_not_lost(text):
    assert classify_opt_out(text)[0] != "clear"


@pytest.mark.parametrize("text", [
    "Please stop emailing me.", "Unsubscribe me please.", "Yes, please take me off your list.", "Not interested, and please do not contact me again.", "Stop contacting our CEO and take us off your mailing list.",
    "We are not interested. Stop sending us these emails.", "Don't email me again about this.", "Remove my address from your list, we already work with somebody.", "Please don't write to us again, we are happy with our tool.",
    "I would rather not receive any more emails.", "No more messages please. Good luck with it.", "Stop writing to me until I write to you.", "You are not a fit. Do not follow up again."])
def test_1_and_a_real_opt_out_is_still_one(text):
    assert classify_opt_out(text)[0] == "clear"


def test_1_end_to_end_the_yes_is_acted_on(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("update_pipeline", prospect_id=f["prospect_id"], stage="pilot_signed", product_id=A, reason="yes")] if f.get("event_kind") == "reply_received" else [])
    pid, who = w.seed(stage="in_conversation")
    told_price(w, pid, who, A, "k1", 0.6)
    w.reply(pid, who, "Yes, let's do the pilot at that price. Please stop emailing my old address, use my work one from now on.")
    w.go(1.1)
    assert w.stage(pid) == "pilot_signed" and not w.op.policy.opted_out(pid, who)


# --- 2, 5: notes of the owner ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("note, no", [
    ("No objection.", False), ("No problem, go for it.", False), ("Approved - they use a competitor's tool today, worth a shot.", False), ("Yes. No mails on Friday.", False), ("Fine, go ahead, within the brief.", False),
    ("No.", True), ("No, too small.", True), ("Park them.", True), ("They are a competitor.", True), ("Too small for us.", True), ("No outreach to them.", True), ("Pass.", True), ("Not a fit.", True), ("Don't write to them.", True)])
def test_2_a_friendly_yes_is_a_yes(note, no):
    assert says_no(note) is no


@pytest.mark.parametrize("note, mine", [
    ("I'll answer that now: the price stays at 2,000, no discount.", False), ("Let me answer directly: yes, 10% is fine for annual.", False), ("I'll reply now. The start date is 12 January.", False),
    ("I'll write to them now: yes, it is fine.", False), ("I'll answer them myself.", True), ("I'll take them from here myself.", True), ("I'll call them myself.", True)])
def test_5_an_answer_that_begins_with_i_is_an_answer(note, mine):
    assert takes_over(note) is mine


# --- 3: a sentence after the signature -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, shown", [
    ("Great. I need to check with accounting which PO number to put on it.", True), ("Thanks. Please don't send the invoice to me, send it to finance.", True), ("Signed. Don't hesitate to start early.", False),
    ("No need to wait for the NDA, start whenever.", False), ("Perfect. We have questions about onboarding, but those can come later.", True), ("I'll wait for your note once it is placed.", False)])
def test_3_the_signature_stands_and_the_owner_reads_the_sentence(tmp_path, text, shown):
    assert not holds_back(text) and bool(doubt_in(text)) is shown
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    signs(w, pid, who)
    wrote(w, pid, who, text, at=1.2)
    w.op._agent_hand_off(pid, "What shall we say?", "s9", 0, "conversation")
    d = w.op.policy.evaluate(w.op.reg.agents["pilot"], "order_pilot", {"prospect_id": pid, "product_id": A, "decider_person_id": who, "request_text": "three changes"}, {})
    assert w.stage(pid) == "pilot_signed" and d.tier == "wait_for_owner"
    assert any("yes or since they wrote" in r[1] for r in d.reasons) is shown


# --- 4: the yes and a question in one plan ---------------------------------------------------------------------------------------
def test_4_the_yes_is_recorded_before_the_question_goes_to_the_owner():
    plan = [{"tool": "hand_to_owner", "args": {"reason": "May we invoice the parent?"}}, {"tool": "write_memory", "args": {}}, {"tool": "update_pipeline", "args": {"stage": "pilot_signed", "reason": "yes"}}]
    assert [a["tool"] for a in normalise(plan)] == ["write_memory", "update_pipeline", "hand_to_owner"]
    other = [{"tool": "hand_to_owner", "args": {"reason": "x"}}, {"tool": "update_pipeline", "args": {"stage": "in_conversation", "reason": "y"}}]
    assert [a["tool"] for a in normalise(other)] == ["hand_to_owner", "update_pipeline"]


# --- 6: hours --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("about, rule", [
    ("mail", "No emails before Monday."), ("mail", "Do not write to prospects until Thursday."), ("mail", "No emails after Friday."), ("call", "No calls before Thursday."), ("call", "Kickoff calls only on Mondays."),
    ("call", "Our internal meetings are only on Mondays."), ("mail", "Renewal emails are sent only on Mondays."), ("mail", "Do not email the CFO on Mondays."), ("call", "No calls with banks on Fridays."),
    ("mail", "Only email prospects between 9:00 and 17:00 ET."), ("mail", "Emails only between 9am and 5pm Eastern."), ("mail", "Only send emails 9:00-17:00 UK time."), ("mail", "Never email legal questions on a Friday."),
    ("mail", "Our support does not answer emails on weekends.")])
def test_6_a_rule_about_one_day_one_kind_or_another_clock_closes_nothing(about, rule):
    assert read([{"rule": rule}], about) is None


@pytest.mark.parametrize("about, rule", [
    ("mail", "Write only Monday to Friday between 08:00 and 19:00 UTC."), ("call", "Never put a call on a Friday."), ("call", "Important calendar rule: Darius does not take any sales calls after 14:30 UTC on any weekday (Monday to Friday)."),
    ("mail", "No outreach emails on weekends."), ("call", "Customer calls are Tuesday to Thursday."), ("mail", "Emails Monday until Friday only."), ("mail", "Send emails to prospects only on weekdays."), ("call", "No meetings with prospects on Fridays.")])
def test_6_and_a_plain_rule_still_holds(about, rule):
    assert read([{"rule": rule}], about) is not None


# --- 7: the product they said yes to ---------------------------------------------------------------------------------------------
def test_7_the_order_is_for_the_product_they_said_yes_to(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    told_price(w, pid, who, A, "k1", 0.6)
    wrote(w, pid, who, "Actually the audit is what we need. Yes, let's do the audit pilot.")
    w.op._apply("conversation", "s1", 0, "update_pipeline", {"prospect_id": pid, "stage": "pilot_signed", "reason": "yes", "product_id": B}, None)
    env = w.op._env(w.op.reg.agents["pilot"], {"id": "e", "kind": "pilot_signed", "payload": {"prospect_id": pid}})
    assert env["product_id"] == B


# --- 8: the owner corrects a number ----------------------------------------------------------------------------------------------
NOTICE = "Pilots need 5 working days notice before they start."


@pytest.mark.parametrize("note, new", [("It is 10 working days, not 5.", (10.0, "working days")), ("Yes, but it is 10 working days, not 5.", (10.0, "working days")), ("Make it ten days.", (10.0, "days")), ("No, 10 instead of 5.", (10.0, "")),
                                       ("See ticket 4412.", None), ("Not now, I am in a notice-period meeting.", None), ("Yes, 5 days.", None), ("3 people asked me that, or 4.", None), ("", None)])
def test_8_another_number_in_the_place_of_the_rules(note, new):
    assert corrected_number(NOTICE, 5, note) == new


@pytest.mark.parametrize("decision, note", [("rejected", "It is 10 working days, not 5."), ("approved", "Yes, but it is 10 working days, not 5.")])
def test_8_the_rule_goes_on_with_the_owners_number(tmp_path, decision, note):
    w = World(tmp_path)
    with_rule(w, NOTICE)
    confirm(w, note, decision)
    r = next(x for x in w.op.reg.learned_rules() if x["id"] == "L1")
    assert r["confirmed"] and not r.get("superseded_by") and learned.limit_of(r) == 10 and learned.unit_of(r) == "working_days"
    assert "10 working days, not 5" in w.op.ctx.build(w.op.reg.agents["conversation"], {"kind": "reply_received", "prospect_id": w.op.dir.ids()[0], "event_id": "e", "reply": {"body": "x"}, "product_id": A})[0]


def test_8_a_shared_word_ends_no_rule():
    assert about_the_rule(NOTICE, "Not now, I am in a notice-period meeting.") == "unclear" and about_the_rule(NOTICE, "That is not a rule.") == "ends"


# --- 10: a question after a call or a pilot was agreed ----------------------------------------------------------------------------
@pytest.mark.parametrize("stage", ["call_proposed", "call_booked", "pilot_signed", "pilot_ordered", "in_conversation"])
def test_10_a_question_waits_in_no_stage(tmp_path, stage):
    w = World(tmp_path)
    pid, who = w.seed(stage=stage)
    wrote(w, pid, who, "Which day does the pilot start, and who is our contact?")
    w.at(3.0)
    w.op._ensure_answers()
    assert [x.get("kind") for x in items(w, pid)] == ["unanswered"]


def test_10_a_thank_you_after_that_needs_no_answer(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="call_booked")
    wrote(w, pid, who, "Thanks, see you on Thursday.")
    w.at(3.0)
    w.op._ensure_answers()
    assert not items(w, pid)


# --- the second blind market again ------------------------------------------------------------------------------------------------
PRODUCTS = [{"id": "socready", "name": "SOCReady Gap Check"}, {"id": "vendorvet", "name": "VendorVet Review"}, {"id": "web-audit", "name": "Web audit"}]


@pytest.mark.parametrize("rule, named", [("We can run at most 2 SOCReady pilots concurrently.", {"socready"}), ("All SOCReady Gap Check pilots require 10 days.", {"socready"}), ("At most 5 pilots at once.", set()),
                                         ("Never promise a passed audit.", set()), ("The web audit needs 5 days notice.", {"web-audit"}), ("A review takes two days.", set()), ("VendorVet and SOCReady start on Mondays.", {"socready", "vendorvet"})])
def test_a_rule_names_its_product(rule, named):
    assert learned.products_named(rule, PRODUCTS) == named


@pytest.mark.parametrize("product, running, blocked", [("socready", {"socready": 2}, True), ("vendorvet", {"socready": 2}, False), ("socready", {"vendorvet": 4, "socready": 1}, False)])
def test_a_cap_on_one_product_stops_no_other(product, running, blocked):
    rule = {"id": "L1", "rule": "We can run at most 2 SOCReady pilots concurrently.", "quotes": ["we can run at most 2 SOCReady pilots concurrently."], "value": 2.0, "limit": None, "confirmed": True}
    c = learned.compile_rules([rule], KINDS)[0]
    why = learned.check(c, "order_pilot", {}, {"products": PRODUCTS, "product_id": product, "active_by_product": running, "active_orders": sum(running.values())})
    assert bool(why) is blocked


def test_a_rule_of_any_kind_about_one_product_stops_no_other():
    c = learned.compile_rules([{"id": "L1", "rule": "Discounts on a SOCReady pilot are at most 5 percent.", "quotes": ["discounts on a SOCReady pilot are at most 5 percent."],
                                "value": 5.0, "limit": None, "confirmed": True}], KINDS)[0]
    why = {p: learned.check(c, "send_message", {"body": "We can give you a discount of 10%."}, {"products": PRODUCTS, "product_id": p, "discount_percent": 10.0}) for p in ("socready", "vendorvet")}
    assert why["socready"] and not why["vendorvet"]


def _kinds():
    import yaml
    from opagent.registry import Registry
    from helpers_b21 import ROOT
    return yaml.safe_load(next((ROOT / "registry" / "rulekinds").glob("*.yaml")).read_text(encoding="utf-8"))["kinds"]


KINDS = _kinds()
CLAIM = "Across 11 readiness engagements teams closed 84% of the gaps before formal audit kickoff, and the median time to deliver the gap report was 9.1 working days."


@pytest.mark.parametrize("text, blocked", [
    ("Teams closed an average of 84% of the gaps before formal audit kickoff, and the median time to deliver the gap report was 9.1 working days.", False), ("We can start in 9 working days.", True),
    ("Kickoff is possible within 9.1 working days.", True), ("Kickoff needs at least 10 working days.", False), ("We start next week.", True)])
def test_a_proof_with_a_duration_is_no_promise_to_start(text, blocked):
    rule = {"id": "L1", "rule": "Pilots require at least 10 working days' lead time before kickoff.", "quotes": ["Pilots require at least 10 working days' lead time before kickoff"], "value": 10.0, "limit": None, "confirmed": True}
    c = learned.compile_rules([rule], KINDS)[0]
    why = learned.check(c, "quote_price", {"body": text}, {"known_texts": [CLAIM]})
    assert bool(why) is blocked and (not why or text.rstrip(".")[:40] in why)


@pytest.mark.parametrize("kind, status", [("rework", "waiting"), ("reply_received", "blocked")])
def test_one_sentence_does_not_keep_a_whole_answer_back(tmp_path, kind, status):
    w = World(tmp_path)
    with_rule(w, "Pilots require at least 10 working days' lead time before kickoff.")
    r = [{**x, "value": 10.0, "confirmed": True, "confirmed_by": "owner"} for x in w.op.reg.learned["owner-learned"]["rules"]]
    w.op.reg.learned["owner-learned"]["rules"] = r
    pid, who = w.seed(stage="in_conversation")
    wrote(w, pid, who, "What do we get, and when can it start?")
    text = "Hello,\n\nYou get three changes of your own backlog, built and tested. We can start in 3 days. Who on your side decides about a pilot like this?\n\nThe harness team"
    env = {"kind": kind, "prospect_id": pid, "event_id": "e", "context_text": text}
    out = w.op.execute(w.op.reg.agents["conversation"], "e>conversation", 0, act("send_message", **msg(pid, who, text)), env)
    assert out["status"] == status
    if status == "waiting":
        body = json.loads(w.op.s.one("SELECT args FROM approvals WHERE tool='send_message'")["args"])["body"]
        assert "3 days" not in body and "three changes" in body and "Who on your side decides" in body and body.endswith("The harness team")


@pytest.mark.parametrize("reason, tier", [("Katrin has said yes. Still missing: a yes or no on the scope.", "wait_for_owner"), ("They are waiting for the NDA. Please prepare it.", "wait_for_owner"), ("Their board has to decide first.", "never")])
def test_a_question_that_we_owe_them_leaves_the_order_alone(tmp_path, reason, tier):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    signs(w, pid, who)
    wrote(w, pid, who, "Please keep us posted on the answer about the open policies.", at=1.2)
    w.op._apply("conversation", "s2", 0, "update_pipeline", {"prospect_id": pid, "stage": "handed_to_owner", "reason": reason}, None)
    assert order(w, pid, who) == tier and bool(WE_OWE.search(reason)) is (tier != "never")


def test_two_long_questions_about_one_thing_are_the_same_question(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    ask = ["Your answer covers quoting rules but not the scope question. Still missing: do change management, vendor management and data retention count as core policies within the pilot, or are they outside it? The offer names only privacy, incident response and access control.",
           "Jurisdiction is noted. Still missing: can change management, vendor management and data retention be among the five policies in the pilot? The offer names only privacy, incident response and access control. A yes or no per policy is enough.",
           "The answer received only restates the jurisdiction rule. Still missing: a yes or no for each of change management, vendor management and data retention, on whether it can be one of the five policies in the pilot."]
    for i, q in enumerate(ask):
        assert w.op._asked_before(pid, q) == i
        w.op.hand_off(pid, q, f"q{i}", f"s{i}", 0, "conversation", park=False, inbound=i)
        w.op.s.x("UPDATE approvals SET status='approved', decided_at=? WHERE status='pending'", DAY)
    assert w.op._asked_before(pid, "They want to pay by card in two parts: may they?") == 0
