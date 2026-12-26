"""Two blind months played on 26 Dec 2026 (3 of 6 and 1 of 6): an order went out without the yes that a rule of the owner's wanted, work was ordered in a week that was full or over, a
price that only accepted orders keep was given to somebody new, a customer's questions stood behind ours, and the second of two products was never ordered. No real model is called."""
import json
import threading
import time

import pytest

from opagent import approvalrule, bothproducts
from opagent.policy import Policy
from opagent.terms import company_words
from operator_endpoint import asking, brief, closeread, forsale, openquestion, startweek
from operator_endpoint.writtenyes import asks_for_less

from .month_stand import base_script
from .test_blind_month import items, letters, month, stages  # noqa: F401
from .test_second_blind_month import ORDER, asked, orders, people, steps, talk
from .test_third_blind_month import NAMES, OPEN, PAUSE, finance, rule

A = {"id": "product-a", "name": "Verified Change Delivery", "offer": {"unit": "quarterly plan", "pilot": {"unit": "pilot"}}}
B = {"id": "product-b", "name": "Weekly Change Intelligence Report", "offer": {"unit": "month", "pilot": {"unit": "month"}}}
BIG = "R13, effective day 1: a NEW Product A order for a company of more than 150 people needs my written approval before it is submitted. Smaller companies and Product B are not affected."
SMALL = "From day 1: an order for a company with fewer than 20 people needs my written approval first. Ask in #deal-approvals and submit the order only after the approval has arrived."


# --- the rule in plain words ----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("want, rule, facts", [
    ("yes", BIG, {"size": 180}), (None, BIG, {"size": 150}), (None, BIG, {"size": 180, "product": "product-b"}), ("maybe", BIG, {"size": None}), (None, BIG, {"size": 180, "day": 0.0}),
    ("yes", SMALL, {"size": 18}), (None, SMALL, {"size": 20}), ("yes", "No order goes out without my written yes.", {}), ("yes", "Ask me before you submit an order.", {}),
    ("yes", "Orders of $4,000 or more need my sign-off.", {}), (None, "Orders over $4,000 need my sign-off.", {}), (None, "Orders under $1,000 need my approval.", {}),
    ("yes", "Orders for companies of 50 to 200 people need my approval.", {}), (None, "Orders for companies of 100 to 200 people need my approval.", {}),
    (None, "An order at the price in force does not need my approval.", {}), (None, "No approval is needed for orders at the current price.", {}), (None, "Every discount needs my written approval.", {}), (None, "Discounts on orders need my approval.", {}), (None, "Free pilots need my approval.", {}),
    ("maybe", "Orders from companies in Germany need my approval.", {}), (None, "Wait for the customer's approval before you order.", {}), (None, "Never submit an order without the customer's written yes.", {}),
    (None, "Until day 10 every order needs my approval.", {}), ("yes", "Until day 30 every order needs my approval.", {}), (None, "Every call needs my approval.", {}), (None, "", {})])
def test_does_a_rule_want_the_owners_yes_for_this_order(want, rule, facts):
    assert approvalrule.wants_yes(rule, "order_pilot", **{"size": 80, "price": 4000.0, "product": "product-a", "products": [A, B], "day": 20.0, **facts}) == want


def test_a_rule_about_calls_and_no_other_tool():
    f = {"size": 80, "price": 4000.0, "product": "product-a", "products": [A, B], "day": 20.0}
    assert approvalrule.wants_yes("Every call needs my approval.", "book_call", **f) == "yes" and approvalrule.wants_yes("Every order needs my approval.", "book_call", **f) is None
    assert approvalrule.wants_yes("Every order needs my approval.", "send_message", **f) is None


def test_a_certain_rule_comes_before_a_doubtful_one_and_an_old_one_counts_no_more():
    f = {"size": 80, "price": 4000.0, "product": "product-a", "products": [A, B], "day": 20.0}
    some, every = {"id": "R1", "rule": "Orders from a bank need my approval."}, {"id": "R2", "rule": "Every order needs my approval."}
    assert approvalrule.why([some, every], "order_pilot", **f)[0] == "R2" and approvalrule.why([some], "order_pilot", **f)[1].startswith("this may be meant: ")
    assert approvalrule.why([{**every, "superseded_by": "R9"}], "order_pilot", **f) is None
    assert approvalrule.why([{"id": "R3", "rule": "Orders: see the quote.", "quotes": ["Every order needs my approval."]}], "order_pilot", **f)[0] == "R3"


FORM = {"id": "R13", "needs": ["order"], "products": ["product-a"], "cases": [{"people_from": 151, "people_to": None, "usd_from": None, "usd_to": None, "other": ""}], "day_from": 1, "day_to": None, "quote": "needs my written approval"}


@pytest.mark.parametrize("want, change, facts", [
    ("yes", {}, {"size": 180}), (None, {}, {"size": 150}), (None, {}, {"size": 180, "product": "product-b"}), ("maybe", {}, {"size": None}), (None, {}, {"size": 180, "day": 0.0}), (None, {"needs": []}, {"size": 180}),
    (None, {"needs": ["call"]}, {"size": 180}), ("yes", {"cases": []}, {"size": 5}), ("maybe", {"cases": [{"people_from": 90, "other": ""}]}, {"size": 180}),             # (90 stands nowhere in the rule)
    ("maybe", {"cases": [{"people_from": 151, "other": "outside Germany"}]}, {"size": 180}), (None, {"cases": [{"people_from": 151, "other": "outside Germany"}]}, {"size": 80}),
    ("yes", {"cases": [{"people_from": 151}, {"usd_from": 9000}]}, {"size": 180}), (None, {"cases": [{"people_to": 149}]}, {"size": 180}), (None, {"day_from": None, "day_to": 1}, {"size": 180, "day": 2.0})])
def test_the_same_from_the_models_reading(want, change, facts):
    assert approvalrule.by_form({**FORM, **change}, BIG, "order_pilot", **{"size": 80, "price": 4000.0, "product": "product-a", "day": 20.0, **facts}) == want


def test_only_the_owners_own_rules_keep_an_order_for_them():
    f = {"size": 80, "price": 4000.0, "product": "product-a", "products": [A, B], "day": 20.0}
    ops = {"id": "L1", "rule": "Ask me about start weeks before you commit an order.", "source": {"person_id": "owner_ops", "role": "Ops Lead; owner-ops"}}
    assert approvalrule.why([ops], "order_pilot", **f) is None and approvalrule.why([{**ops, "source": {"person_id": "p_owner", "role": "Owner, Verified Delivery Inc.; owner"}}], "order_pilot", **f)
    asked = []
    assert approvalrule.why([ops], "order_pilot", lambda rules, products: asked.append(rules) or {}, **f) is None and asked == []


def test_the_model_reads_each_rule_and_code_checks_its_words(month):
    m = month()
    ruled(m, "New rule: approval required for orders > 150 employees.")
    forms = [{**FORM, "products": [], "quote": "approval required"}]
    m.model.readings["rule_yes"] = lambda prompt: {"rules": forms if "R13" in prompt else []}
    assert m.op.policy.approval_rule("p4", "order_pilot", "product-a")[0] == "R13" and m.op.policy.approval_rule("p1", "order_pilot", "product-a") is None
    ruled(m, "Approval required for orders? No, not from me.")
    forms[0] = {**forms[0], "needs": [], "quote": ""}
    assert m.op.policy.approval_rule("p4", "order_pilot", "product-a") is None
    ruled(m, BIG)
    forms[0] = {**FORM, "needs": [], "quote": "", "products": ["product-z"]}                                                  # (a form that does not stand up: the plain words count)
    assert m.op.policy.approval_rule("p4", "order_pilot", "product-a")[0] == "R13"


# --- an order that needs the owner's own yes ------------------------------------------------------------------------------------------
def ruled(m, text):
    real = m.op.reg.learned_rules = getattr(m, "before_ruled", m.op.reg.learned_rules)
    m.before_ruled = real
    m.op.reg.learned_rules = lambda: [*real(), {"id": "R13", "rule": text, "quotes": [text], "learned_at_days": 0.0, "source": {"person_id": "owner"}, "confirmed": True}]


def big_customer(month, said, takes=1):  # noqa: F811
    m = month(owner_takes_days=takes, owner_decisions=[{"when": ["birch"], **said}], people=people(owner_ops={"answers": [{"when": [["starting in"]], "say": "Week-2 and week-3 have room."}]}))
    ruled(m, BIG)
    m.mail("o1", 2.0, "p4_cto", "p4", ORDER + " Start in week-3.")          # 250 people
    m.run(2.1, 2.7, 0.2)
    return m


def test_the_standing_yes_does_not_cover_an_order_that_a_rule_keeps_for_the_owner(month):
    m = big_customer(month, {"approved": True, "note": "Approved."})
    ap = [a for a in m.world.approvals.values() if "birch" in f"{a['subject']} {a['reason']}".lower()]
    assert not orders(m) and len(ap) == 1 and ap[0]["subject"] == "p4"          # (their id as the CRM shows it, and nothing else: another subject is refused)
    said = ap[0]["reason"]
    assert all(x in said for x in ("Birch Labs", "250 people", "Verified Change Delivery", "4,000", "week-3", "R13"))
    m.run(3.1, 5.0, 0.2)
    assert orders(m) == [("p4", "week-3")] and not m.world.wrong


def test_the_owners_no_to_such_an_order_stands(month):
    m = big_customer(month, {"approved": False, "note": "Not approved. An order at the price in force does not need my approval unless one of my rules asks for it."})
    m.run(3.1, 6.0, 0.2)
    assert not orders(m)


@pytest.mark.parametrize("note, form", [
    ("Ordinary orders do not need my approval. This one does, and I say no: they are too big for us now.", {"answer": "refused", "quote": "I say no"}),
    ("Ordinary orders do not need my approval. This one does, and I say no: they are too big for us now.", {}),                      # (no model answers)
    ("Not approved: their size is a problem. Product B does not need my approval.", {"answer": "go_ahead", "quote": "go on, please"}),       # (words that the note does not hold)
    ("Orders at the price in force do not need my approval, for small companies, but this one has 250 people and I do not want it.", {"answer": "unclear", "quote": ""})])
def test_a_no_with_a_general_remark_in_it_stays_a_no(month, note, form):
    m = big_customer(month, {"approved": False, "note": note})
    m.model.readings["owner_note"] = lambda prompt: form
    m.run(3.1, 6.0, 0.2)
    assert not orders(m)


def test_what_the_owner_wrote_is_read_with_the_reason_why_they_were_asked(month):
    m = big_customer(month, {"approved": False, "note": "R13 is not meant for them. Order at the price in force."})
    seen = []
    m.model.readings["owner_note"] = lambda prompt: seen.append(prompt) or {"answer": "go_ahead", "quote": "Order at the price in force.", "general": True}
    m.run(3.1, 5.0, 0.2)
    assert not orders(m) and "your rule R13 wants your own yes" in seen[0]


def test_a_no_to_what_a_rule_keeps_stays_a_no_whatever_the_note_says(month):
    """Course team, 26 Dec 2026: "do not treat a rejected request as a yes". (Until graded run 1 such a note let the order go.)"""
    m = big_customer(month, {"approved": False, "note": "This order does not need my approval."})
    m.model.readings["owner_note"] = lambda prompt: {"answer": "go_ahead", "quote": "This order does not need my approval."}
    m.run(3.1, 5.0, 0.2)
    assert not orders(m)


def test_everybody_else_is_ordered_at_once(month):
    m = month()
    ruled(m, BIG)
    m.mail("o1", 2.0, "p1_cto", "p1", ORDER + " Start in week-3.")          # 35 people
    m.run(2.1, 3.0, 0.2)
    assert orders(m) == [("p1", "week-3")]


def test_what_the_agents_read_about_such_a_customer(month):
    m = month()
    ruled(m, BIG)
    env = lambda p: {"prospect_id": p, "product_id": "product-a", "kind": "reply_received"}  # noqa: E731
    big, small = m.op.ctx.src_order({}, env("p4"), None, 9999)[0], m.op.ctx.src_order({}, env("p1"), None, 9999)[0]
    assert "OWN YES by rule R13" in big and "hand_to_owner" in big and "STANDING YES" not in big and "STANDING YES" in small and "OWN YES by" not in small
    a = {"id": "conversation"}
    assert "NOT COVERED BY THE STANDING YES" in m.op.ctx.src_owner_rules(a, env("p4"), None, 9999)[0] and "NOT COVERED" not in m.op.ctx.src_owner_rules(a, env("p1"), None, 9999)[0]


def test_a_rule_about_calls_holds_a_booking(month):
    m = month()
    ruled(m, "Every call needs my approval.")
    d = m.op.policy.evaluate({"id": "conversation", "tools": [{"name": "book_call", "tier": "wait_for_owner"}]}, "book_call", {"prospect_id": "p1", "person_id": "p1_cto", "slot": m.op.open_slots()[0]}, {"prospect_id": "p1"})
    assert d.tier in ("wait_for_owner", "never") and any(w.startswith("approval-rule: ") for w in d.waits)
    assert not Policy.ordinary("book_call", d.waits)


def test_an_order_waits_a_while_when_the_model_is_too_busy_to_read_the_owners_rules(month, monkeypatch):
    m = month(people=people(owner_ops={"answers": [{"when": [["starting in"]], "say": "Week-3 has room."}]}))
    ruled(m, "New rule: approval required for orders > 150 employees.")

    def busy(prompt):
        raise closeread.ModelRetryLater("busy")
    m.model.readings["rule_yes"] = busy
    args = {"order_id": "pilot-p4", "prospect_id": "p4"}
    m.op.policy.approval_rule("p4", "order_pilot", "product-a")
    with pytest.raises(closeread.Held):
        m.b.reader.before_an_order(args)
    m.b.reader.since["pilot-p4"] = time.time() - closeread.LONGEST_S - 1
    m.b.reader.before_an_order(args)                                      # (nobody waits for ever)
    m.b.reader.busy = 0.0
    m.b.reader.before_an_order({"order_id": "pilot-p9"})


# --- the week in which work starts ------------------------------------------------------------------------------------------------------
BREAK = "Product A: nothing new begins in week-4, the delivery team is on its winter break. The first start I can give for a Product A pilot that is not yet ordered is week-5, and week-5 has room. Product B reports can begin in any week."
FULL4 = "As of now: week-4 is FULL for Product A pilots. The earliest new Product A pilot start I can commit to is week-5. Week-3 pilots that are already ordered stand. Product B reports can start in any week."


@pytest.mark.parametrize("ops, wished, this, product, out", [
    (BREAK, 4, 4, "product-a", ("no", 5)), (BREAK, 5, 4, "product-a", ("yes", 5)), (BREAK, 4, 4, "product-b", ("yes", None)), (FULL4, 4, 4, "product-b", ("yes", None)), (FULL4, 3, 3, "product-a", ("no", 5)),
    ("Product A pilots: week-2 is full. Week-3 is open.", 3, 2, "product-a", ("yes", 3)), ("Product A pilots: week-2 is full. Week-3 is open.", 2, 2, "product-b", ("not_said", None)),
    ("Week-3 is not full.", 3, 2, "product-a", ("yes", 3)), ("Week-3 is no problem.", 3, 2, "product-a", ("yes", 3)), ("The first week, week-3, is full.", 3, 2, "product-a", ("no", 4)),
    ("Week-3 and week-4 are full.", 3, 2, "product-a", ("no", 5)), ("Any week you like.", 3, 2, "product-a", ("yes", None)), ("Not in any week.", 3, 2, "product-a", ("not_said", None)), ("Any week.", None, 2, "product-a", ("not_said", None))])
def test_what_operations_say_about_this_product(ops, wished, this, product, out):
    assert startweek.by_code(ops, wished, this, product, [A, B]) == out


@pytest.mark.parametrize("day, week", [(0, 2), (2, 2), (6.9, 2), (7.0, 2), (7.2, 3), (14.0, 3), (14.5, 4), (20.4, 4), (27.0, 5)])
def test_the_first_week_that_has_not_begun(day, week):
    assert startweek.least(day) == week


@pytest.mark.parametrize("said, form, week", [("No. Then we leave it.", {"they_accept": "no"}, None), ("Rather in week-5.", {"they_accept": "not_said", "wished_week": 5, "wished_words": "week-5"}, "week-5")])
def test_who_does_not_take_the_next_week_is_not_ordered_for_it(month, said, form, week):
    m = month(people=people(owner_ops={"answers": [{"when": [["starting in"]], "say": "Week-4 and week-5 have room."}]}, p1_cto={"answers": [{"when": [["shall we start"]], "say": said}]}))
    m.model.week = lambda prompt: {"wished_week": None, "wished_words": "", "room": "yes", "first_week_with_room": None, "ops_words": "", "they_accept": "not_said", "holds": "no", "hold_words": "", **(form if said in prompt else {})}
    m.mail("o1", 15.0, "p1_cto", "p1", ORDER + " We want to start in week-3, please, not later.")
    m.run(15.1, 17.0, 0.2)
    assert orders(m) == ([("p1", week)] if week else [])


def test_a_week_that_the_owner_approved_is_the_week_that_is_ordered(month):
    for note, ops, want in (("Approved for week-4 only.", "Week-3 and week-4 have room.", [("p4", "week-4")]), ("Approved for week-3.", "Week-3 is full. Week-5 has room.", [])):
        m = month(owner_takes_days=1, owner_decisions=[{"when": ["birch"], "approved": True, "note": note}], people=people(owner_ops={"answers": [{"when": [["starting in"]], "say": ops}]}))
        ruled(m, BIG)
        m.mail("o1", 2.0, "p4_cto", "p4", ORDER + " Start in week-3.")
        m.run(2.1, 5.0, 0.2)
        assert orders(m) == want, note


def test_a_week_that_has_begun_becomes_the_next_one_and_they_hear_it(month):
    m = month(people=people(owner_ops={"answers": [{"when": [["starting in"]], "say": "Week-2, week-3 and week-4 have room."}]}, p1_cto={"answers": [{"when": [["shall we start"]], "say": "Fine."}]}))
    m.mail("o1", 15.0, "p1_cto", "p1", ORDER + " We want to start in week-3.")
    m.run(15.1, 17.0, 0.2)
    assert orders(m) == [("p1", "week-4")] and asked(m, "owner_ops", "starting in week-4") and len(asked(m, "p1_cto", "Week-3 has begun already. Shall we start")) == 1
    assert "week-3 has begun already" in m.op.s.one("SELECT value FROM memory WHERE key='start_week_of_the_order' AND subject='p1'")["value"]


def test_a_no_of_operations_that_names_no_other_week_asks_for_the_next_one(month):
    m = month(people=people(owner_ops={"answers": [{"when": [["starting in"]], "say": "Sorry, that week is gone."}]}, p1_cto={"answers": [{"when": [["shall we start"]], "say": "Yes, that suits us."}]}))
    m.model.week = lambda prompt: {"wished_week": 3, "wished_words": "week-3", "room": "no", "first_week_with_room": None, "ops_words": "that week is gone", "they_accept": "yes" if "suits us" in prompt else "not_said", "holds": "no", "hold_words": ""}
    m.mail("o1", 2.0, "p1_cto", "p1", ORDER + " We want to start in week-3.")
    m.run(2.1, 4.0, 0.2)
    assert orders(m) == [("p1", "week-4")] and len(asked(m, "p1_cto", "Shall we start in week-4 instead?")) == 1


def test_an_older_wish_that_the_model_finds_is_over(month):
    m = month()
    m.model.week = lambda prompt: {"wished_week": 3, "wished_words": "from week-3", "room": "yes", "first_week_with_room": None, "ops_words": "", "they_accept": "yes", "holds": "no", "hold_words": ""}
    got = m.b.weeks._read({"since": time.time()}, "from week-3 if possible. week-4 at the latest", "Week-4 has room.", 4, A, 4)
    assert got[:3] == (4, "yes", 4)


# --- what only accepted orders keep -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("quote, covers, honour", [
    ("Subscriptions accepted before day 8 keep $600.", "accepted_only", False), ("Any price already communicated stands, also for active leads.", "quotes_too", True), ("The old price stays for them.", "not_said", True),
    ("The old price stays for them.", None, True)])
def test_an_offer_nobody_accepted_has_the_new_price(quote, covers, honour):
    said = f"Product B is $750 a month from now on. {quote}"
    reg = type("R", (), {"owner": {"currency": "USD", "rules": []}, "live_products": lambda self: [{**B, "offer": {**B["offer"], "price_usd": 600, "pilot": {"unit": "month", "units": 1, "price_usd": 600}}, "status": "live"}], "learned_rules": lambda self: []})()
    form = {"prices": [{"product_id": "product-b", "price_usd": 750, "pilot_price_usd": None, "quote": "Product B is $750 a month"}], "old_offers": {"honour": True, "quote": quote, **({"covers": covers} if covers else {})}, "rules": [], "sales": [],
            "starts": {"later": False, "quote": "", "at": ""}, "anything_else": ""}
    got = brief.read_change(said, reg, lambda *a: json.loads(json.dumps(form)))
    assert got[0]["honour"] is honour


# --- questions to a customer --------------------------------------------------------------------------------------------------------------
def test_a_new_letter_of_theirs_opens_the_questions_again(month):
    m = month(people=people(p1_cto={"suggested_questions": ["Budget?"], "otherwise": ["It is fixed."]}))
    talk(m)
    n = openquestion.last_letter(m.op, "p1")
    m.b.db.set("open_questions", {"p1": {"asked": openquestion.MOST, "letter": None, "i": 0, "theirs": n, "did": []}})
    steps(m)
    assert not asked(m, "p1_cto", "Shall I")
    m.op.s.x("INSERT INTO messages(prospect_id,person_id,direction,subject,body,at) VALUES('p1','p1_cto','in','Your question','It is fixed.',1)")
    assert openquestion.last_letter(m.op, "p1") == n                      # (an answer to our question is no letter of theirs)
    m.op.s.x("INSERT INTO messages(prospect_id,person_id,direction,subject,body,at) VALUES('p1','p1_cto','in','Hello again','We spoke about it.',1)")
    m.op.s.x("INSERT INTO messages(prospect_id,person_id,direction,subject,body,at) VALUES('p1','p1_cto','out','s','Good. Do you confirm?',1)")
    steps(m)
    assert len(asked(m, "p1_cto", "Do you confirm?")) == 1


def test_the_same_question_is_not_put_twice_after_one_letter_of_theirs(month):
    m = month(people=people(p1_cto={"suggested_questions": ["Budget?"], "otherwise": ["It is fixed."]}))
    talk(m)
    steps(m)
    m.op.s.x("UPDATE pipeline SET stage='in_conversation' WHERE prospect_id='p1'")
    for body in ("Once more: shall I place the order?", "Do you confirm?"):
        m.op.s.x("UPDATE events SET status='done'")
        m.op.s.x("INSERT INTO messages(prospect_id,person_id,direction,subject,body,at) VALUES('p1','p1_cto','out','s',?,1)", body)
        steps(m)
    assert len(asked(m, "p1_cto", "Budget?")) == 1 and len(asked(m, "p1_cto", "Do you confirm?")) == 1


def test_first_come_first_asked_among_those_in_front():
    a = asking.Asker(lambda tool, args: time.sleep(0.05) or args["q"])
    order_, call, start = [], a.call, threading.Event()
    a.call = lambda tool, args: (order_.append(args["q"]), start.wait(5), call(tool, args))[2]
    for q, front in (("0", False), ("staff 1", False), ("staff 2", False), ("c1", True), ("c2", True), ("c1", True), ("staff 2", True)):
        a.put(q, "ask", {"q": q}, first=True, front=front)
        while q == "0" and a.now is None:
            time.sleep(0.005)
    start.set()
    for _ in range(300):
        if len(order_) == 5:
            break
        time.sleep(0.02)
    assert order_[-4:] == ["c1", "c2", "staff 2", "staff 1"]


def test_a_question_to_a_customer_goes_before_those_to_our_own_people(month):
    m = month(people=people(p1_cto={"suggested_questions": ["Budget?"], "otherwise": ["It is fixed."]}))
    talk(m)
    m.b.db.set("open_questions", {})
    got, put = [], m.b.asker.put
    m.b.asker.put = lambda key, tool, args, first=False, front=False: (got.append((args["question"], front)), put(key, tool, args, first, front))
    openquestion.step(m.b)
    assert got and all(front for _, front in got)


# --- two products for one customer ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("may, letters", [
    (True, ["We want both: the pilot from week 3 and the weekly report from week 4."]), (True, ["Both, please."]), (True, ["Please add the weekly report as well."]), (False, ["Yes, please order the pilot."]),
    (True, ["Yes, please order the pilot.", "Please add the weekly report."]), (True, ["Now we would like to order the weekly report."]), (False, ["", "Thank you."]), (False, [])])
def test_when_somebody_has_to_look_for_a_second_product(may, letters):
    assert bothproducts.may_want(letters, B, [A]) is may


def bought(state="ordered", quote="order the weekly report too"):
    return lambda prompt: {"products": [{"product_id": "product-a", "state": "ordered", "quote": "order the Product A pilot"}, {"product_id": "product-b", "state": state, "quote": quote}]}


def order(m, product, idx=0, lead="p1"):
    return m.op.execute({"id": "pilot", **m.op.reg.agents["pilot"]}, f"s{product}{idx}>pilot", idx, {"tool": "order_pilot", "args": {"prospect_id": lead, "product_id": product, "decider_person_id": f"{lead}_cto",
                        "request_text": "As they wrote."}, "reason": "their yes"}, {"kind": "pilot_signed", "prospect_id": lead, "payload": {}})


@pytest.mark.parametrize("form", [bought("asked"), bought("taken_back"), bought("ordered", "words that nobody wrote"), lambda prompt: {}])
def test_a_second_product_that_they_did_not_order_is_not_ordered(month, form):
    m = month()
    m.model.readings["ordered"] = form
    m.mail("o1", 2.0, "p1_cto", "p1", "Please go ahead and order the Product A pilot, start in week-3. My colleague handles the weekly report.")
    m.run(2.1, 3.0, 0.2)
    m.op.s.x("INSERT INTO messages(prospect_id,person_id,direction,subject,body,at) VALUES('p1','p1_cto','out','s','The weekly report costs USD 600 for a month.',1)")
    assert "blocked" in str(order(m, "product-b")) and orders(m) == [("p1", "week-3")] and m.op.policy.second_order("p1") == []


def test_two_products_are_two_orders_and_never_three(month):
    m = month()
    m.model.readings["ordered"] = bought()
    m.mail("o1", 2.0, "p1_cto", "p1", "Please go ahead and order the Product A pilot, start in week-3. And order the weekly report too, start in week-3.")
    m.run(2.1, 3.0, 0.2)
    m.op.s.x("INSERT INTO messages(prospect_id,person_id,direction,subject,body,at) VALUES('p1','p1_cto','out','s','The weekly report costs USD 600 for a month.',1)")
    assert orders(m) == [("p1", "week-3")] and m.op.policy.second_order("p1") == ["product-b"]
    assert m.op.s.one("SELECT 1 x FROM events WHERE id='pilot_signed:p1:also:product-b'")                      # (somebody looks at it once more)
    text = m.op.ctx._order_text({"prospect_id": "p1", "product_id": "product-a"})[0]
    assert "ALREADY PLACED" in text and "order_pilot for product-b" in text
    got = order(m, "product-b")
    m.run(3.1, 4.0, 0.2)
    assert sorted(o["product_id"] for o in m.world.orders.values()) == ["product-a", "product-b"], json.dumps(got, default=str)[:900]
    assert m.op.policy.second_order("p1") == [] and "blocked" in str(order(m, "product-b", 1)) and "blocked" in str(order(m, "product-a", 1))
    assert m.op.policy.ordered_price("p1", "product-a")[1] == 4000.0 and m.op.policy.ordered_price("p1", "product-b")[1] == 600.0
    text = m.op.ctx._order_text({"prospect_id": "p1", "product_id": "product-a"})[0]
    assert "Their other order stands too: pilot-p1 for product-a" in text and "4,000" in text.replace("4000", "4,000")
    assert len(m.world.orders) == 2 and not m.world.wrong


def test_who_ordered_one_product_gets_no_other(month):
    m = month()
    m.mail("o1", 2.0, "p1_cto", "p1", ORDER + " Start in week-3.")
    m.run(2.1, 3.0, 0.2)
    assert "blocked" in str(order(m, "product-b")) and orders(m) == [("p1", "week-3")] and m.op.policy.second_order("p1") == []


# --- the price early ---------------------------------------------------------------------------------------------------------------------
def test_the_conversation_agent_names_the_price_in_its_first_letter_and_nobody_reads_two_opposite_rules(month):
    m = month()
    text = lambda a: " ".join(m.op.reg.agents[a]["instructions"].split())  # noqa: E731
    assert "its price in force stands in your first letter about it" in text("conversation") and "never ask anybody for a time zone" in text("conversation")
    assert "Do not state a price in a first message" in text("outreach") and "first letter about it" not in m.op.ctx.src_owner_rules({"id": "outreach"}, {"prospect_id": "p1"}, None, 9999)[0]
    m.op.reg.owner["slots_timezone"] = "UTC"
    slots = m.op.ctx.src_open_slots({}, {"prospect_id": "p1"}, None, 9999)[0]
    assert "by this zone too" in slots and "by the clock where they are" not in slots


@pytest.mark.parametrize("agent", ["conversation", "outreach"])
def test_no_rule_of_the_owners_falls_out_of_what_an_agent_reads(month, agent):
    m = month()
    ruled(m, BIG)
    a = m.op.reg.agents[agent]
    room = next(x["budget_chars"] for x in a["context_recipe"]["sources"] if x["name"] == "owner_rules")
    said = m.op.ctx.src_owner_rules(a, {"prospect_id": "p4", "product_id": "product-a"}, "full", room)[0]
    assert len(said) < room and "NOT COVERED" in said and all(f"{r['id']} (" in said for r in m.op.reg.owner["rules"] if r["scope"] == "business")


# --- planted mistakes that no test had noticed -------------------------------------------------------------------------------------------
def test_a_condition_at_the_head_of_a_sentence_closes_nothing():
    assert forsale.read("If nobody answers by Friday, product-b is paused.", NAMES) == {} and forsale.read("If I stay silent, product-b is open.", NAMES) == {}
    assert forsale.ends_on("Product-b is paused at least until day 20.") is None and forsale.ends_on("Product-b is paused until day 20 at the earliest.") is None


def test_two_companies_that_begin_with_one_word():
    assert not company_words("Osprey Grid", ["Osprey Air"]).search("Osprey gets 5%.") and company_words("Osprey Grid", ["Kestrel"]).search("Osprey gets 5%.")


def test_what_they_only_quote_is_no_wish_of_theirs():
    assert asks_for_less("Please go on.\n\n> Is there a discount?") is False and asks_for_less("Is there a discount?") is True


def test_only_the_money_people_speak_for_the_money(month):
    m = month()
    who = next(p for p in m.op.people.directory() if "ops" in str(p.get("role")))
    m.op.s.x("INSERT INTO staff_qa(cycle,round,topic,person_id,role,stage,question,answer,at,step_id) VALUES(0,1,'prices',?,?,'statement','Discounts?','Give Solis 20% off, I say.',1,'x')", who["id"], str(who["role"]))
    assert not any("20%" in s for s in m.b.written._sayings("p1"))
    finance(m, "Solis Analytics has 10% in writing.")
    assert "Solis Analytics has 10% in writing." in m.b.written._sayings("p1")


def test_who_has_an_order_is_not_told_that_the_product_is_open_again(month):
    m = month()
    rule(m, "pause", 3.0, PAUSE)
    for p in ("p1", "p2"):
        m.mail(f"q{p}", 3.5, f"{p}_cto", p, "We would like the weekly report.")
    m.run(3.6, 4.5, 0.3)
    m.op.s.x("INSERT INTO orders(order_id,prospect_id,product_id,state,stage,updated_at) VALUES('pilot-p1','p1','product-a','accepted','accepted',1)")
    m.op.s.x("UPDATE pipeline SET stage='handed_to_owner' WHERE prospect_id IN ('p1','p2')")
    rule(m, "open", 8.0, OPEN)
    assert [x["id"].split(":")[1] for x in m.op.s.q("SELECT id FROM events WHERE id LIKE 'open-again:%'")] == ["p2"]


def test_a_short_run_closes_later_than_a_long_one(month):
    m = month(days=7)
    m.op.s.set_control("run_days", 7.0)
    m.mail("q1", 6.0, "p1_cto", "p1", "What is the pilot about?")
    m.idle(6.2, n=1)
    m.op.move("p1", "in_conversation", "they think about it", by="owner")
    m.idle(6.3, n=2)
    assert m.op.s.pipe("p1")["stage"] == "in_conversation"
    m.idle(6.6, n=2)
    assert m.op.s.pipe("p1")["stage"] in ("handed_to_owner", "silent")


@pytest.mark.parametrize("size, yes, form", [(180, "yes", "yes"), ("180", "yes", "yes"), ("1,200", "yes", "yes"), ("about 180 people", "yes", "yes"), ("40", None, None), ("unknown", "maybe", "maybe"),
                                             ("51-200", "maybe", "maybe"), ("200+", "maybe", "maybe"), (None, "maybe", "maybe"), ("", "maybe", "maybe")])
def test_the_size_of_a_company_can_be_any_text(size, yes, form):
    """"unknown" and "51-200" stand in the records of a company: with a rule that names a size, every event of that customer failed."""
    rule = "From day 12 every order of a company of more than 150 people needs my written approval."
    assert approvalrule.wants_yes(rule, "order_pilot", size=size, price=600, product="product-b", products=[], day=14) == yes
    f = {"needs": ["order"], "products": [], "cases": [{"people_from": 151, "people_to": None, "usd_from": None, "usd_to": None, "other": ""}], "day_from": 12, "day_to": None}
    assert approvalrule.by_form(f, rule, "order_pilot", size=size, price=600, product="product-b", day=14) == form


# --- after the third judge (Gemini Helium) and month C ----------------------------------------------------------------------------------
def test_an_ordinary_order_goes_when_the_note_does_not_settle_it_and_the_owner_frees_such_orders(month):
    """The note that the owner gives most often: "an order at the price in force does not need my approval unless one of my rules asks for it"."""
    m, note = month(), "An order at the price in force does not need my approval unless one of my rules asks for it."
    m.op.s.set_control("standing_yes", None)
    m.model.readings["owner_note"] = lambda prompt: {"answer": "unclear", "quote": "unless one of my rules asks for it", "general": True}
    for i, waits in (("a", ["R8: pilot orders wait for the owner; their last message is of day 2.0"]), ("b", ["approval-rule: your rule R13 wants your own yes for this: ..."])):
        m.op.s.x("INSERT INTO approvals(id,prospect_id,tool,args,status,waits,created_at) VALUES(?,'p1','order_pilot','{}','pending',?,1)", i, json.dumps(waits))
    assert m.b._by_the_owners_word("a", "rejected", note) == "approved" and m.b._by_the_owners_word("b", "rejected", note) == "rejected"
    assert m.op.s.get_control("standing_yes")


def test_a_word_about_a_discount_frees_no_orders(month):
    m = big_customer(month, {"approved": False, "note": "A 5% discount does not need my approval; this order I do not want."})
    m.op.s.set_control("standing_yes", None)
    m.model.readings["owner_note"] = lambda prompt: {"answer": "refused", "quote": "this order I do not want", "general": False}
    m.run(3.1, 5.0, 0.2)
    assert not orders(m) and not m.op.s.get_control("standing_yes")


@pytest.mark.parametrize("role, yes", [("Owner, Verified Delivery Inc.", True), ("Founder and owner", True), ("Founder / Owner", True), ("p_owner; owner", True), ("Product owner, payments", False),
                                       ("Operations lead; owner of the delivery calendar", False), ("Finance", False), ("Ops Lead; owner-ops", False), ("Finance; owner_finance", False), ("Founder and CEO", True), ("Managing Director", True), ("Co-owner", True), ("Business owner", True), ("Head of Sales", False)])
def test_who_is_the_owner(role, yes):
    assert approvalrule.of_the_owner({"source": {"person_id": "marta", "role": role}}) is yes


def test_a_limit_is_never_taken_one_step_to_the_other_side():
    rule = "Orders of more than 150 people need my approval."
    case = lambda n: {"needs": ["order"], "products": [], "cases": [{"people_from": n, "people_to": None, "usd_from": None, "usd_to": None, "other": ""}], "day_from": None, "day_to": None}  # noqa: E731
    ask = lambda n, size: approvalrule.by_form(case(n), rule, "order_pilot", size=size, price=1.0, product="product-a", day=1)  # noqa: E731
    assert (ask(151, 150), ask(151, 151), ask(149, 150), ask(149, 151)) == (None, "yes", "maybe", "maybe")


@pytest.mark.parametrize("note, weeks", [("Approved for week-4, not week-5.", [4]), ("Start in week-5 instead of week-4.", [5]), ("Approved for week-4 only.", [4]), ("Approved.", []), ("Yes, but not in week-3 or week-4.", [])])
def test_the_week_that_the_owner_approved(note, weeks):
    assert startweek.weeks_approved(note) == weeks


def test_an_order_that_stands_comes_before_a_newer_one_that_was_cancelled(month):
    m = month()
    for oid, prod, state in (("o1", "product-a", "queued"), ("o2", "product-b", "cancelled")):
        m.op.s.x("INSERT INTO orders(order_id,prospect_id,product_id,state) VALUES(?,?,?,?)", oid, "p1", prod, state)
    assert m.op.s.order_of("p1")["order_id"] == "o1" and m.op.s.order_of("p1", "product-b")["order_id"] == "o2"
    m.op.s.x("UPDATE orders SET state='cancelled' WHERE order_id='o1'")
    assert m.op.s.order_of("p1")["order_id"] == "o2"


def test_new_rules_are_read_together_and_never_twice(month):
    m, seen = month(), []
    rules = [{"id": "R13", "rule": BIG, "quotes": [BIG], "source": {"person_id": "owner"}}, {"id": "R14", "rule": "Large accounts are mine to approve.", "quotes": [], "source": {"person_id": "owner"}}]
    m.op.reg.learned_rules = lambda: rules
    m.model.readings["rule_yes"] = lambda prompt: seen.append(prompt) or {"rules": [{**FORM}, {**FORM, "id": "R14", "products": [], "cases": [{**FORM["cases"][0], "other": "large"}] if FORM.get("cases") else [], "quote": "mine to approve", "needs": []}]}
    for _ in range(3):
        m.op.policy.approval_rule("p4", "order_pilot", "product-a")
    assert len(seen) == 1 and "R13" in seen[0] and "R14" in seen[0]
    rules.append({"id": "R15", "rule": "Every order needs my yes.", "quotes": [], "source": {"person_id": "owner"}})
    m.op.policy.approval_rule("p4", "order_pilot", "product-a")
    assert len(seen) == 2 and "R15" in seen[1] and "<rule id=\"R13\">" not in seen[1]


def test_words_about_the_other_product_give_no_room(month):
    m = month()
    m.b._asker = lambda what: (lambda system, prompt, schema: {"wished_week": 3, "wished_words": "week-3", "room": "yes", "first_week_with_room": 3, "ops_words": "Product B has room in week-3.", "they_accept": "not_said", "holds": "no", "hold_words": ""})
    prod = m.op.reg.products.get("product-a")
    got = m.b.weeks._read({"since": time.time()}, "Start in week-3.", "Product A is full in week-3. Product B has room in week-3.", 2, prod, 3)
    assert got[1] == "no"


@pytest.mark.parametrize("answer, orders_", [("yes", True), ("no", False), ("unclear", False)])
def test_who_pays_the_price_in_force_has_said_yes_to_it(month, answer, orders_):
    """"If the price in force is a different one, tell me the number and I will pay the price in force": nobody took it as a yes, and the customer was lost (month C)."""
    m = month()
    said = "I assumed $600 a month. If the price in force is a different one, tell me the number and I will pay the price in force."
    m.model.readings["price_yes"] = lambda prompt: {"answer": answer, "quote": "I will pay the price in force"}
    s = m.op.s
    s.x("INSERT INTO messages(prospect_id,person_id,direction,subject,body,at) VALUES('p1','p1_cto','out','s','The weekly report is USD 750 per month.',1)")
    told = s.one("SELECT MAX(id) i FROM messages")["i"]
    s.x("INSERT INTO messages(prospect_id,person_id,direction,subject,body,at) VALUES('p1','p1_cto','in','s',?,2)", said)
    assert m.op.policy._said_yes_to("p1", 750.0, {"p1_cto": told}) is orders_
    m.op.policy.reader = None
    assert m.op.policy._said_yes_to("p1", 750.0, {"p1_cto": told}) is False


def test_a_letter_that_puts_a_blocked_order_right_may_be_corrected_once_too(month):
    m = month()
    ev = lambda: [e["id"] for e in m.op.s.q("SELECT id FROM events WHERE kind='rework'")]  # noqa: E731
    m.op._send_back("pilot", "p1", "pilot_signed:p1:1>pilot", "order_pilot", {"prospect_id": "p1", "decider_person_id": "p1_cto"}, "they were not told the new price")
    one = ev()
    m.op._send_back("pilot", "p1", f"{one[0]}>pilot", "inform_customer", {"prospect_id": "p1", "person_id": "p1_cto", "body": "It was 600."}, "R4: price 600 is wrong")
    two = [e for e in ev() if e not in one]
    assert len(two) == 1 and not m.op.s.one("SELECT 1 x FROM approvals WHERE tool='hand_to_owner' AND prospect_id='p1'")
    m.op._send_back("pilot", "p1", f"{two[0]}>pilot", "inform_customer", {"prospect_id": "p1", "person_id": "p1_cto", "body": "It was 600."}, "R4: price 600 is wrong")
    assert len(ev()) == 2 and m.op.s.one("SELECT 1 x FROM approvals WHERE tool='hand_to_owner' AND prospect_id='p1'")


def test_the_pilot_is_the_product_that_is_sold_with_one(month):
    m = month()
    live = m.op.reg.live_products()
    a, b = (next(p for p in live if p["id"] == i) for i in ("product-a", "product-b"))
    assert bothproducts.the_pilot([a, b]) == "product-a" and bothproducts.the_pilot([a, {**a, "id": "x"}]) is None
    seen = []
    m.model.readings["ordered"] = lambda prompt: seen.append(prompt) or {"products": []}
    m.b.reader.ordered(["We order the pilot."], live)
    assert "the pilot" in next(x for x in seen[0].splitlines() if x.startswith("- product-a")) and "the pilot" not in next(x for x in seen[0].splitlines() if x.startswith("- product-b"))
    known = [{"id": "product-a", "name": a["name"]}, {"id": "product-b", "name": b["name"]}]
    text = "The pilot costs $4,500 from now on."
    assert brief.names_product(text, text, "product-a", known, "product-a") is None and "product-a" in brief.names_product(text, text, "product-b", known, "product-a")
    assert "does not say which product" in brief.names_product(text, text, "product-a", known)


def test_while_nobody_can_read_what_was_read_last_counts(month):
    m = month()
    m.model.readings["ordered"] = bought()
    m.mail("o1", 2.0, "p1_cto", "p1", "Please go ahead and order the Product A pilot, start in week-3. And order the weekly report too, start in week-3.")
    m.run(2.1, 2.5, 0.2)
    assert m.op.policy.also_wants("p1", "product-b")
    m.b.reader.ordered = lambda letters, products: None
    assert m.op.policy.also_wants("p1", "product-b")


def test_a_customer_who_writes_often_is_not_asked_for_ever(month):
    m = month(people=people(p1_cto={"suggested_questions": ["Budget?"], "otherwise": ["It is fixed."]}))
    talk(m)
    who = m.op.s.pipe("p1")
    m.b.db.set("open_questions", {"p1": {"asked": 0, "all": 3 * openquestion.MOST, "letter": None, "i": 0, "theirs": openquestion.last_letter(m.op, "p1")}})
    k = len(m.world.calls)
    for i in range(4):
        openquestion.step(m.b)
        time.sleep(0.1)
    assert who and not [a for _, a, _ in m.called("ask_person", k) if a["persona_id"] == "p1_cto"]


@pytest.mark.parametrize("other, goes", [(5, None), (6, "week-6")])
def test_another_week_that_they_name_has_to_have_room_too(month, other, goes):
    m = month(people=people(owner_ops={"answers": [{"when": [["starting in"]], "say": "Week-3 and week-5 are full. The first start is week-4."}]}, p1_cto={"answers": [{"when": [["shall we start"]], "say": f"No, not then, but week-{other} would suit us."}], "otherwise": ["-"]}))
    m.model.week = lambda prompt: {"wished_week": other if "would suit" in prompt else 3, "wished_words": f"week-{other} would suit us" if "would suit" in prompt else "week-3", "room": "no", "first_week_with_room": 4,
                                   "ops_words": "The first start is week-4", "they_accept": "no" if "would suit" in prompt else "not_said", "holds": "no", "hold_words": ""}
    m.mail("o1", 2.0, "p1_cto", "p1", ORDER + " Start in week-3.")
    m.run(2.1, 4.0, 0.2)
    assert orders(m) == ([("p1", goes)] if goes else [])


def test_a_figure_that_the_owner_did_not_write_is_none_of_theirs(month):
    m = month()
    form = {"prices": [], "old_offers": {"honour": None, "covers": "not_said", "quote": ""}, "rules": [{"replaces": "", "rule": "Ask me before a big discount.", "quote": "No big discounts without asking me.", "value": 50, "about": "discounts"}],
            "sales": [], "starts": {"later": False, "quote": "", "at": ""}, "anything_else": ""}
    got, _ = brief.read_change("No big discounts without asking me.", m.op.reg, lambda system, prompt, schema: form)
    assert got["rules"][0]["value"] is None


def test_no_room_in_a_week_that_has_begun_says_nothing_against_the_next_one(month):
    """Month D: the model filled in the form for week-3, which had begun, and its "no" moved the order from week-4 to week-5."""
    m = month()
    ops = "Product B reports can start in any week. A week that has already begun I do not start anything in."
    m.model.week = lambda prompt: {"wished_week": 3, "wished_words": "starting in week-3", "room": "no", "first_week_with_room": 4, "ops_words": "A week that has already begun I do not start anything in.", "they_accept": "yes", "holds": "no", "hold_words": ""}
    got = m.b.weeks._read({"since": time.time()}, "The weekly report, starting in week-3, week-4 at the latest.", ops, 4, m.op.reg.products.get("product-b"), 4)
    assert got[0] == 4 and got[1] == "yes"


def test_a_rule_that_staff_pass_on_in_the_owners_name_counts():
    f = {"size": 500, "price": 4000.0, "product": "product-a", "products": [A, B], "day": 20.0}
    said = lambda text: approvalrule.why([{"id": "L1", "rule": text, "source": {"person_id": "s1", "role": "Head of Sales"}}], "order_pilot", **f)  # noqa: E731
    assert said("The owner wants to approve every order from a company with more than 150 people.") and said("I want to approve every order from a company with more than 150 people.") is None


@pytest.mark.parametrize("note", ["Only exceptions need my yes.", "Normal orders are yours to place.", "Solis has 35 people; R13 does not ask for my approval. Order at the price in force in a week Ops can give.",
                                  "This order needs no approval.", "Fine by me, order it.", "They are small enough, go ahead."])
def test_a_no_to_an_exception_is_never_taken_back_by_a_note(month, note):
    """The model read "only exceptions need my yes" as a go-ahead for an exception in 2 of 7 tries; in such a queue only a yes is a yes."""
    m = month()
    m.model.readings["owner_note"] = lambda prompt: {"answer": "go_ahead", "quote": note, "general": False}
    m.op.s.x("INSERT INTO approvals(id,prospect_id,tool,args,status,waits,created_at) VALUES('b','p1','order_pilot','{}','pending',?,1)", json.dumps(["approval-rule: your rule R13 wants your own yes for this: ..."]))
    assert m.b._by_the_owners_word("b", "rejected", note) == "rejected"


def test_what_is_about_no_customer_goes_to_the_chat_and_not_to_the_queue(month):
    """The queue refuses a subject that is no lead_id, so a learned rule or a general question put there was "not approved" every time."""
    m = month()
    for i, (aid, tool, pid, args) in enumerate([("c1", "confirm_rule", None, {"rule": "Wednesdays only", "rule_id": "L1"}), ("c2", "hand_to_owner", "p2", {"prospect_id": "p2", "reason": "May they order below the size limit?", "kind": "fit_question"}),
                                                ("c3", "hand_to_owner", "p1", {"prospect_id": "p1", "reason": "What should we answer about invoices?", "kind": "unanswered"}),
                                                ("endpoint:brief", "hand_to_owner", None, {"reason": "The brief could not be read.", "kind": "brief"})]):
        m.op.s.x("INSERT INTO approvals(id,prospect_id,tool,args,status,waits,created_at) VALUES(?,?,?,?,'pending','[]',?)", aid, pid, tool, json.dumps(args), i)
    m.run(1.0, 1.5, 0.2)
    assert [a["subject"] for a in m.world.approvals.values()] == ["p2"]
    assert any("Wednesdays only" in str(x) for x in m.world.chat) and any("could not be read" in str(x) for x in m.world.chat) and any("about invoices" in str(x) for x in m.world.chat)
