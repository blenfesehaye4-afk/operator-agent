"""24 Dec 2026, evening: Gemini read the day's fixes and proved ten mistakes in them. One test for each."""
import json

import pytest

from helpers_b21 import DAY, World, act, msg
from opagent import learned
from opagent.executor import asks_now
from opagent.ownerwords import corrected_number
from opagent.plan import normalise
from operator_endpoint import brief
from test_blind_week_two import A, signs
from test_practice_week_four import B, items, told_price, wrote
from test_review_gemini_v6 import confirm, with_rule


def proposed(w, pid, who):
    env = {"kind": "pilot_signed", "prospect_id": pid, "event_id": "e"}
    return w.op.execute(w.op.reg.agents["pilot"], "e>pilot", 0, act("order_pilot", prospect_id=pid, product_id=A, decider_person_id=who, request_text="three changes"), env)


def orders(w):
    return [(a["status"], json.loads(a["waits"])) for a in w.op.s.q("SELECT status, waits FROM approvals WHERE tool='order_pilot' ORDER BY created_at, rowid")]


def test_1_a_doubt_that_came_after_the_order_was_put_to_the_owner_is_shown_first(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    told_price(w, pid, who, A, "k1", 0.6)
    signs(w, pid, who)
    first = proposed(w, pid, who)
    assert first["status"] == "waiting"
    wrote(w, pid, who, "Great. I need to check with accounting which PO number to put on it.", at=1.2)
    w.at(1.3)
    w.op.decide(first["approval_id"], "approved", "")
    assert w.row(pid, "order") is None and [s for s, _ in orders(w)] == ["approved", "pending"] and "accounting" in str(orders(w)[1][1])
    w.op.decide(w.waiting(pid, "order_pilot")[0]["id"], "approved", "")          # read, and still yes: placed, once
    assert w.row(pid, "order") is not None and [s for s, _ in orders(w)] == ["approved", "approved"]


def test_2_a_hold_inside_the_yes_itself_is_read_to_the_owner(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    signs(w, pid, who, "Yes, we want the pilot, but hold off until our CFO signs off.")
    assert "hold off" in w.op.policy.wonders(pid)
    out = proposed(w, pid, who)
    assert out["status"] == "waiting" and "hold off" in str(orders(w)[0][1])


NOTICE = "Pilots require at least 10 working days' lead time before kickoff."


def rework(w, text, trusted=False, tool="send_message"):
    with_rule(w, NOTICE)
    w.op.reg.learned["owner-learned"]["rules"] = [{**x, "value": 10.0, "confirmed": True, "confirmed_by": "owner"} for x in w.op.reg.learned["owner-learned"]["rules"]]
    pid, who = w.seed(stage="in_conversation")
    wrote(w, pid, who, "What do we get, and when can it start?")
    if trusted:
        w.op.s.x("INSERT INTO trust(template_id,approved) VALUES('t-answer',9)")
    text = f"Hello,\n\nYou get three changes of your own backlog, built and tested. {text} Who on your side decides about a pilot like this?\n\nThe harness team"
    return w.op.execute(w.op.reg.agents["conversation"], "e>conversation", 0, act(tool, **msg(pid, who, text)), {"kind": "rework", "prospect_id": pid, "event_id": "e", "context_text": text})


def test_3_what_was_taken_out_of_a_message_is_shown_and_waits_for_the_owner(tmp_path):
    w = World(tmp_path)
    out = rework(w, "We can start in 3 days.", trusted=True)
    a = w.op.s.one("SELECT args, waits FROM approvals WHERE tool='send_message'")
    assert out["status"] == "waiting" and "We can start in 3 days." in a["waits"] and "3 days" not in json.loads(a["args"])["body"]


@pytest.mark.parametrize("text", ["The pilot costs USD 900 and we can start in 3 days.", "We cover checks (e.g. we can start in 3 days for your first run) and ship full tests."])
def test_3_and_never_the_price_or_half_a_sentence(tmp_path, text):
    w = World(tmp_path)
    out = rework(w, text)
    a = w.op.s.one("SELECT args FROM approvals WHERE tool='send_message'")
    assert out["status"] == "blocked" or json.loads(a["args"])["body"].count("(") == json.loads(a["args"])["body"].count(")")
    assert not a or ("900" in json.loads(a["args"])["body"]) == ("900" in text)


RULE = "Pilots need 5 working days notice before they start."


@pytest.mark.parametrize("note", ["No, drop this rule. It used to be 10 working days, not 5, before we scrapped it.", "Scrap it. It was 10 days, not 5.", "We no longer have it, it used to be 10 working days."])
def test_4_a_rule_the_owner_takes_away_is_not_corrected(note):
    assert corrected_number(RULE, 5, note) is None


@pytest.mark.parametrize("note, holds", [("No, that rule is wrong - we have a 10 day rule for the backlog audit, not 5.", False), ("That is wrong, it is 10 working days, not 5.", True)])
def test_4_a_number_for_one_product_is_not_everybodys(tmp_path, note, holds):
    w = World(tmp_path)
    name = w.op.reg.products[B]["name"]
    with_rule(w, RULE)
    confirm(w, note.replace("the backlog audit", name), "rejected")
    r = next(x for x in w.op.reg.learned["owner-learned"]["rules"] if x["id"] == "L1")
    assert bool(r["confirmed"]) is holds


def test_5_a_team_the_owner_has_answered_for_is_not_with_the_owner_again(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    wrote(w, pid, who, "Can you send the terms?")
    w.at(3.0)
    w.op._ensure_answers()
    w.op.decide(w.waiting(pid)[0]["id"], "rejected", "No reply needed.")
    w.op._ensure_answers()
    assert w.op.s.pipe(pid)["next_owner"] is None and len(items(w, pid)) == 1


@pytest.mark.parametrize("text, now", [("Thanks, please send the invoice when ready. Let us know when it starts!", False), ("Please send us the NDA.", True), ("When does it start?", True),
                                       ("Could you add Dana to the invite?", True), ("See you on Thursday.", False), ("Let me know once it is placed.", False)])
def test_5_a_wish_for_later_is_no_open_question(text, now):
    assert asks_now(text) is now


def test_6_the_product_of_the_yes_stays_after_a_question_to_the_owner(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    told_price(w, pid, who, A, "k1", 0.6)
    wrote(w, pid, who, "The audit is what we need. Yes, let's do the audit pilot.")
    w.op._apply("conversation", "s1", 0, "update_pipeline", {"prospect_id": pid, "stage": "pilot_signed", "reason": "yes", "product_id": B}, None)
    w.op.move(pid, "handed_to_owner", "a question", by="executor")
    w.op.move(pid, "in_conversation", "answered", by="owner")
    env = lambda: w.op._env(w.op.reg.agents["conversation"], {"id": "e", "kind": "owner_answer", "payload": {"prospect_id": pid}})["product_id"]  # noqa: E731
    assert env() == B
    told_price(w, pid, who, A, "k2", 1.5)                           # a newer price for the other one: they talk about that now
    assert env() == A


def form(products):
    return {"seller": {}, "goal": {"text": "g"}, "products": products, "rules": [], "contact": {}, "people": [], "call_times": []}


def product(name, quote, price=1100):
    return {"id": name.lower(), "name": name, "unit": "audit", "price_usd": price, "price_quote": quote, "pilot": {"offered": False}, "evidence": [], "limits": [], "discounts": []}


@pytest.mark.parametrize("text, code", [("All prices are in EUR. An audit is 1,100.", "EUR"), ("All prices are in euros. An audit is 1,100.", "EUR"), ("We invoice in pounds sterling. An audit is 1,100.", "GBP"),
                                        ("Currency: CHF. An audit is 1,100.", "CHF"), ("An audit is 1,100.", "USD"), ("Prices are in US dollars. An audit is 1,100.", "USD"), ("We cost less. An audit is 1,100.", "USD")])
def test_7_a_brief_may_say_its_currency_in_words(text, code):
    out, bad = brief.check(form([product("Audit", "An audit is 1,100")]), text)
    assert out["currency"] == code and not bad


def test_7_a_price_that_was_refused_has_no_say():
    text = "Bad costs $500. Good costs €1,100."
    out, bad = brief.check(form([product("Bad", "Bad costs $500.", 999), product("Good", "Good costs €1,100.")]), text)
    assert out["currency"] == "EUR" and not any("more than one currency" in b for b in bad)


def test_7_a_newer_brief_brings_its_currency(tmp_path):
    w = World(tmp_path)
    for text in ("Audit costs $1,100.", "Review costs €1,100."):
        out, _ = brief.check(form([product(text.split()[0], text)]), text)
        w.op.reg.reload(force=True)
        brief.publish(w.reg, w.op.reg, {**out, "run_days": 7.0}, 0.0)
    w.op.reg.reload(force=True)
    assert w.op.reg.owner["currency"] == "EUR" and [p["id"] for p in w.op.reg.live_products()] == ["review"]


@pytest.mark.parametrize("name, rule, named", [("B2B Compliance Review", "Never sell to B2B agencies.", False), ("DevOps Audit", "Never sell to DevOps agencies.", False), ("SaaS Check", "Only SaaS teams.", False),
                                               ("3D Scan", "No 3D studios.", False), ("SOCReady Gap Check", "At most 2 SOCReady pilots.", True), ("PolicyKit Pack", "PolicyKit needs 5 days.", True)])
def test_8_a_word_of_the_trade_is_no_products_name(name, rule, named):
    assert bool(learned.products_named(rule, [{"id": name.lower().replace(" ", "-"), "name": name}])) is named


def test_10_the_steps_of_the_record_keep_their_order():
    plan = [{"tool": "hand_to_owner", "args": {"reason": "Check entity"}}, {"tool": "update_pipeline", "args": {"stage": "in_conversation", "reason": "a"}},
            {"tool": "update_pipeline", "args": {"stage": "pilot_signed", "reason": "b"}}]
    assert [a["args"].get("stage", "owner") for a in normalise(plan)] == ["in_conversation", "pilot_signed", "owner"]
