"""24 Dec 2026, evening: Fable read the day's fixes once more and proved twelve mistakes in them. One test for each."""
import json

import pytest

from helpers_b21 import DAY, World, act, msg
from opagent import learned, terms
from opagent.hours import read
from opagent.ownerwords import corrected_number, doubt_in, holds_back, says_no, takes_over
from opagent.policy import classify_opt_out
from operator_endpoint import brief, bridge
from test_blind_week_two import A, order, signs
from test_practice_week_four import B, items, told_price, wrote
from test_review_gemini_v6 import confirm, with_rule


# --- 1: opt-outs -----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", [
    "Please don't contact us again, by phone or by email.", "Stop emailing me and my colleagues.", "Please stop emailing me and our CEO, we are not buying.",
    "Please stop contacting me, I have forwarded this to my manager and she is not interested either.", "Do not write to me again on this address or any other address.", "Yes, I read it. No more emails needed.",
    "Stop contacting me at my work address.", "Please do not email me again before you have a lawyer.", "Don't contact us on LinkedIn or anywhere else.", "Sure, whatever. Stop emailing me."])
def test_1_a_real_opt_out_is_recorded(text):
    assert classify_opt_out(text)[0] == "clear"


@pytest.mark.parametrize("text", [
    "Could you stop sending me the calendar invites? I already accepted. Looking forward to the call.", "Please stop emailing Tom, he has left the company. I am the new contact.",
    "No more emails to the procurement inbox please, they get confused. Write to me directly.", "Sounds good. Please stop calling me on my mobile, email is fine."])
def test_1_and_a_buyer_with_a_wish_stays(text):
    assert classify_opt_out(text)[0] != "clear"


# --- 2, 7: what holds an order ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", [
    "Stop, please. I made a mistake.", "Sorry, we need to stop here. Budget was cut.", "Let's delay the pilot to February.", "Could you wait a few days with this?",
    "Please don't process the order, I am not the one who can sign.", "I'll wait for the go-ahead from our CFO and then confirm.", "We will wait for the approval of our board, so please do nothing until then.",
    "I have to talk to our lawyer first.", "Let me run this by Dana before we start.", "I need to ask finance before you order."])
def test_2_a_stop_a_wait_and_a_delay_hold_the_order(text):
    assert holds_back(text)


@pytest.mark.parametrize("text", [
    "I'll ask our admin to create your login first thing tomorrow.", "I think we can have the kickoff before Christmas, that would be great.", "I checked with finance before replying - PO 7781 is approved. Please order.",
    "I'll wait for your update.", "Sorry for the delay, I was away.", "Thanks. Could you stop sending me the case studies?", "We can't wait to start.", "I'll wait for the invoice.", "Happy to wait for your confirmation."])
def test_7_a_harmless_sentence_takes_nothing_back(text):
    assert not holds_back(text)


def test_2_a_yes_with_a_condition_is_read_by_the_owner():
    assert doubt_in("Yes, if you can invoice our parent company.") and doubt_in("We're in, as long as the report is in German.") and not doubt_in("Yes, let's do it.")


def test_2_the_agents_note_does_not_cover_a_stop(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    signs(w, pid, who)
    wrote(w, pid, who, "Sorry, we need to stop here. Budget was cut this morning.", at=1.2)
    w.op._apply("conversation", "s2", 0, "update_pipeline", {"prospect_id": pid, "stage": "handed_to_owner",
                "reason": "They have said yes on day 1 and now write that the budget was cut. Please tell us whether to cancel."}, None)
    assert order(w, pid, who) == "never"


# --- 4: numbers of rules --------------------------------------------------------------------------------------------------------------
RULE = "Pilots need 5 working days notice before they start."


@pytest.mark.parametrize("note, new", [
    ("Yes. We managed it in 3 days once, but that was an exception.", None), ("Correct. And the report itself takes another 2 days.", None), ("No, 10.", (10.0, "")), ("No, 10!", (10.0, "")),
    ("5 is wrong, we need two weeks.", (2.0, "weeks")), ("Make it ten days.", (10.0, "days")), ("Yes, but it's 10 working days.", (10.0, "working days")), ("No. We had 3 customers last week.", None), ("No, ask me in 2 days.", None)])
def test_4_a_number_replaces_the_rules_only_when_it_is_said_to(note, new):
    assert corrected_number(RULE, 5, note) == new


def test_4_no_and_a_number_corrects_the_rule(tmp_path):
    w = World(tmp_path)
    with_rule(w, RULE)
    confirm(w, "No, 10.", "rejected")
    r = next(x for x in w.op.reg.learned_rules() if x["id"] == "L1")
    assert r["confirmed"] and learned.limit_of(r) == 10 and learned.unit_of(r) == "working_days"


# --- 12: a no without a comma ----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("note, no", [
    ("No they're a reseller, not a buyer.", True), ("No I don't think so", True), ("Pass on this one.", True), ("No, do not write to them.", True), ("Don't ask them.", False),
    ("No problem, go for it.", False), ("No objection.", False), ("No need to ask me, go ahead.", False), ("No worries, write to them.", False), ("Pass it on to them.", False), ("No rush, but yes.", False)])
def test_12_a_no_is_a_no(note, no):
    assert says_no(note) is no


@pytest.mark.parametrize("note, mine", [("I'll answer this one myself.", True), ("I'll reply myself.", True), ("I'm talking to Sam now - yes, offer 10%.", False), ("I'm talking to Sam now.", True),
                                        ("I'll answer that now: the price stays.", False), ("I'll call them myself. Yes, today.", True)])
def test_12_who_answers(note, mine):
    assert takes_over(note) is mine


# --- 3: the sentence beside it ------------------------------------------------------------------------------------------------------------
def rework(w, body, ask="Can you start on Monday? That is in 3 days. If yes, we sign today."):
    with_rule(w, "Pilots require at least 10 working days' lead time before kickoff.")
    w.op.reg.learned["owner-learned"]["rules"] = [{**x, "value": 10.0, "confirmed": True, "confirmed_by": "owner"} for x in w.op.reg.learned["owner-learned"]["rules"]]
    pid, who = w.seed(stage="in_conversation")
    wrote(w, pid, who, ask)
    out = w.op.execute(w.op.reg.agents["conversation"], "e>conversation", 0, act("send_message", **msg(pid, who, body)), {"kind": "rework", "prospect_id": pid, "event_id": "e", "context_text": body})
    a = w.op.s.one("SELECT args FROM approvals WHERE tool='send_message'")
    return out["status"], json.loads(a["args"])["body"] if a else ""


def test_3_a_yes_that_belongs_to_the_wrong_sentence_does_not_stay_alone(tmp_path):
    assert rework(World(tmp_path), "Hello,\n\nYes, that works for us. We can start on Monday, in 3 days. Please send the three tickets by Friday so that everything is ready.\n\nThe harness team")[0] == "blocked"


def test_3_the_honest_sentence_about_the_notice_is_not_blocked(tmp_path):
    text = ("Hello,\n\nThanks for your patience. I cannot promise that we start next week: pilots need 10 working days of lead time. If that is too late for you, please tell me "
            "which day would still work.\n\nThe harness team")
    status, body = rework(World(tmp_path), text)
    assert status == "waiting" and "cannot promise" in body


# --- 5, 6: rules and products ----------------------------------------------------------------------------------------------------------------
PRODUCTS = [{"id": "delivery-harness", "name": "Delivery harness"}, {"id": "backlog-audit", "name": "Backlog audit"}]


@pytest.mark.parametrize("rule, named", [
    ("All pilots need 10 working days notice before kickoff, also the backlog audit.", set()), ("At most 2 pilots at once. The backlog audit does not count as a pilot.", set()), ("At most 2 harness pilots at once.", {"delivery-harness"}),
    ("The backlog audit needs 5 days notice.", {"backlog-audit"}), ("Every pilot, including the delivery harness, is paid upfront.", set()), ("The harness is ours.", set())])
def test_5_a_rule_for_everything_may_mention_one_product(rule, named):
    assert learned.products_named(rule, PRODUCTS) == named


OFFER = "A ranked list of the changes worth making, delivered as a document within 5 working days."


@pytest.mark.parametrize("text, blocked", [
    ("We can start the audit within 5 working days.", True), ("The audit document: we begin within 5 days of your yes.", True), ("You get the ranked list, delivered as a document within 5 working days of the kickoff.", False),
    ("We start in 5 working days.", True), ("We cannot start before 10 working days have passed, so next week is too early.", False), ("I can't promise next week, but we can start in 3 days.", True)])
def test_6_a_start_promise_is_one_whatever_the_offer_says(text, blocked):
    from test_judge_fable_v6 import KINDS
    rule = {"id": "L1", "rule": "Pilots require at least 10 working days' lead time before kickoff.", "quotes": ["Pilots require at least 10 working days' lead time before kickoff"], "value": 10.0, "limit": None, "confirmed": True}
    assert bool(learned.check(learned.compile_rules([rule], KINDS)[0], "quote_price", {"body": text}, {"known_texts": [OFFER]})) is blocked


# --- 8: hours ----------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("about, rule", [
    ("call", "Book calls with the owner only on Tuesdays."), ("call", "No meetings with the owner on Fridays."), ("call", "No product demos on Fridays."), ("mail", "No cold emails on weekends."), ("mail", "Don't send follow-up emails on weekends."),
    ("mail", "Do not contact the decision maker on weekends.")])
def test_8_our_own_calls_and_mails_keep_their_days(about, rule):
    assert read([{"rule": rule}], about) is not None


@pytest.mark.parametrize("about, rule", [("mail", "Send the weekly update only on Fridays."), ("call", "Our weekly sales call is on Mondays only."), ("call", "No team meetings on Fridays."), ("mail", "Send emails only 9:00-17:00 London time."),
                                         ("mail", "Send emails only 9:00-17:00 London."), ("mail", "Send emails only 9:00-17:00 Central European Time.")])
def test_8_and_other_peoples_close_nothing(about, rule):
    assert read([{"rule": rule}], about) is None


# --- 9: a customer after the yes ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("stage, text, waits", [
    ("call_booked", "Thursday no longer works for me. Friday at 10 would.", True), ("call_booked", "We have not received the invite.", True), ("pilot_ordered", "The login you sent does not work.", True),
    ("pilot_signed", "Tell me when it starts and who our contact is.", True), ("call_booked", "Thanks, see you on Thursday. Please say hi to Darius.", False), ("pilot_ordered", "Great, looking forward to it!", False),
    ("pilot_signed", "Perfect. I'll send the signed form tomorrow.\n\nBest,\nAna", False)])
def test_9_what_needs_an_answer_after_a_yes(tmp_path, stage, text, waits):
    w = World(tmp_path)
    pid, who = w.seed(stage=stage)
    wrote(w, pid, who, text)
    w.at(3.0)
    w.op._ensure_answers()
    assert bool(items(w, pid)) is waits


@pytest.mark.parametrize("text, asks", [("Which day does the pilot start, and who is our contact?", True), ("Please go ahead and order the pilot.", False)])
def test_9_a_waiting_order_is_no_answer_to_a_question(tmp_path, text, asks):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    signs(w, pid, who)
    wrote(w, pid, who, text, at=1.1)
    w.at(1.2)
    w.op.execute(w.op.reg.agents["pilot"], "e>pilot", 0, act("order_pilot", prospect_id=pid, product_id=A, decider_person_id=who, request_text="x"), {"kind": "pilot_signed", "prospect_id": pid, "event_id": "e"})
    w.op.s.x("UPDATE events SET status='done'")
    w.at(3.0)
    w.op._ensure_answers()
    assert bool([x for x in items(w, pid) if x.get("kind") == "unanswered"]) is asks


# --- 10: money --------------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, amount, code", [("€1.100", 1100, "EUR"), ("1.100 €", 1100, "EUR"), ("CHF 1'100", 1100, "CHF"), ("1 100 EUR", 1100, "EUR"), ("€1.100,50", 1100.5, "EUR"), ("$1,100.50", 1100.5, "USD"), ("CA$1,100", 1100, "CAD"),
                                                ("AUD 1,100", 1100, "AUD"), ("1,100 Swiss francs", 1100, "CHF"), ("AUD $90", 90, "AUD"), ("1,200 (EUR)", 1200, "EUR"), ("US$ 400", 400, "USD"), ("$2,500,000", 2500000, "USD")])
def test_10_amounts_in_every_form(text, amount, code):
    said = f"The audit costs {text} for you."
    assert [q["amount"] for q in terms.quotes(said)] == [amount] and terms.currencies(said) == {code}


LIVE = [{"id": "audit", "name": "Audit", "offer": {"unit": "audit", "price_usd": 1100, "pilot": {"units": 1, "price_usd": 1100, "terms": "paid after"}}}]


@pytest.mark.parametrize("text, wrong", [("The audit costs 1,200 (EUR).", True), ("The audit costs 950, all prices in EUR.", True), ("The audit costs 1,100, all prices in EUR.", False), ("It costs 3 hours of your time.", False), ("The audit costs 15 per cent less time.", False)])
def test_10_a_wrong_price_without_a_sign_is_one(text, wrong):
    assert bool(terms.price_problems(text, LIVE, "audit", currency="EUR")) is wrong


@pytest.mark.parametrize("text, code", [("Prices are in EUR. One audit costs 1,100.", "EUR"), ("All amounts are in GBP, excluding VAT. One audit costs 1,100.", "GBP"), ("One audit costs AUD 1,100.", "AUD"), ("One audit costs CA$1,100.", "CAD")])
def test_10_the_brief_in_any_currency(text, code):
    from test_review_gemini2_v6 import form, product
    quote = text[text.index("One"):]
    out, bad = brief.check(form([product("Audit", quote)]), text)
    assert out["currency"] == code and not bad


@pytest.mark.parametrize("v, x", [("2.500 €", 2500), ("€2,500", 2500), ("2500", 2500), ("2,500.00 USD", 2500), ("12.50", 12.5), ("1'100 CHF", 1100)])
def test_10_the_owners_new_price(v, x):
    assert bridge.parse_price(v) == x


# --- 11: a new question ---------------------------------------------------------------------------------------------------------------------------------
def test_11_a_new_question_about_the_same_team_is_asked(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    name = w.op.dir.get(pid)[who]["name"].split()[0]
    old = [f"{name} asks whether the pilot for their compliance team can include the {x} policy; the offer names only privacy, incident response and access control. May we include it in the five policies?" for x in ("vendor management", "data retention")]
    for i, q in enumerate(old):
        w.op.hand_off(pid, q, f"q{i}", f"s{i}", 0, "conversation", park=False, inbound=100 + i)
        w.op.s.x("UPDATE approvals SET status='approved', decided_at=? WHERE status='pending'", DAY)
    assert w.op._asked_before(pid, f"{name} asks whether the invoice for the pilot of their compliance team can go to the parent company in Germany, and whether the five policies can be delivered in German. The offer names no language. May we?") < 2
    assert w.op._asked_before(pid, old[0]) == 2
