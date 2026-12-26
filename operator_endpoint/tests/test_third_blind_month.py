"""What the first play of a blind month (month D, written by somebody else, 26 Dec 2026) and the second play of month C showed: a discount that finance had told us of was denied,
buyers who named an older, higher price were asked for a second yes, a product that was closed and opened again was not offered to the customer who waited for it, and a letter that
corrected an old price was blocked twice for naming it."""
import pytest

from opagent.policy import Decision
from opagent.terms import price_problems, short_name, without_denied
from operator_endpoint import forsale
from operator_endpoint.writtenyes import asks_for_less

from .month_stand import base_script
from .test_blind_month import items, letters, month  # noqa: F401
from .test_second_blind_month import ORDER, orders, people

NOW = {18000.0, 3600.0, 600.0}
NAMES = {"product-a": {"product-a", "product a", "Verified Change Delivery"}, "product-b": {"product-b", "product b", "Weekly Change Intelligence Report"}}


# --- an old price that is only denied ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, left", [
    ("The report is USD 600 per month, not USD 550. That is today's price.", "The report is USD 600 per month. That is today's price."),
    ("The pilot is $3,600 (not the $4,000 you mentioned).", "The pilot is $3,600."),
    ("The price has gone down from USD 4,000 to USD 3,600.", "The price has gone down to USD 3,600."),
    ("It is USD 3,600 and no longer USD 4,000.", "It is USD 3,600."),
    ("It is not USD 4,000 but USD 3,600.", "It is not USD 4,000 but USD 3,600."), ("The pilot is not USD 4,000.", "The pilot is not USD 4,000."),
    ("The pilot is USD 3,600, not USD 600.", "The pilot is USD 3,600, not USD 600."), ("The pilot is USD 3,000, not USD 4,000.", "The pilot is USD 3,000, not USD 4,000."),
    ("It is USD 3,600, not USD 4,000 but still paid.", "It is USD 3,600, not USD 4,000 but still paid."),
    ("From USD 4,000 to USD 3,000.", "From USD 4,000 to USD 3,000."), ("", ""),
    ("It is USD 3,600, not USD 4,000.50 or so.", "It is USD 3,600, not USD 4,000.50 or so."), ("It is USD 3,600, not USD 4000.", "It is USD 3,600."),
    ("It is USD 3,600, not USD 40,000,000 but paid.", "It is USD 3,600, not USD 40,000,000 but paid."),
])
def test_an_old_price_that_is_only_denied_is_left_out(said, left):
    assert without_denied(said, NOW) == left


def test_a_letter_that_corrects_an_old_price_goes_out(month):
    m = month()
    args = {"prospect_id": "p1", "person_id": "p1_cto", "product_id": "product-b", "body": "Hi,\n\nThe report is USD 600 per month, not USD 550. Shall we?\n\nVerified Delivery", "claims": ["x"]}
    out = m.op._tidy("quote_price", args)
    assert out["body"] == "Hi,\n\nThe report is USD 600 per month. Shall we?\n\nVerified Delivery" and out["claims"] == ["x"]
    fine = {**args, "body": "The report is USD 600 per month."}
    assert m.op._tidy("quote_price", fine) is fine
    wrong = {**args, "body": "The report is USD 550 per month."}
    assert m.op._tidy("quote_price", wrong)["body"] == wrong["body"]


def test_what_people_call_a_product_names_it(month):
    live = month().op.reg.live_products()
    assert [short_name(p) for p in live] == ["verified delivery", "weekly report"] and short_name({"name": "Site audit"}) is None and short_name({}) is None
    assert price_problems("The weekly report is listed at USD 600 per month.", live, "product-a") == []
    assert price_problems("The weekly report is USD 700 per month.", live, "product-a") and price_problems("The Verified Delivery team charges USD 600.", live, "product-a")


# --- a product that the owner closes and opens ------------------------------------------------------------------------------------------
PAUSE = "Effective day 13: product-b is PAUSED for new orders and quotes until I reopen it with a notice. Orders already accepted run on. Tell anyone who asks that they have to wait, and promise no date."
OPEN = "Effective day 20: product-b is open for new orders again, at $600/month. Serve whoever waited."


@pytest.mark.parametrize("text, a, b", [
    (PAUSE, None, "paused"), (OPEN, None, "open"), ("REOPENED: product-b is open for new orders again from day 20, at $600/month.", None, "open"),
    ("Product B is closed for new orders.", None, "paused"), ("We take no new orders for product-a. Product-b is not affected.", "paused", None),
    ("The Weekly Change Intelligence Report is on hold until it is open again.", None, "paused"), ("Product-b will be sold as before when it is open again.", None, None),
    ("The pause of product-b is over.", None, "open"), ("I have reopened product-b.", None, "open"), ("Product-b is no longer available.", None, "paused"), ("Product-b is not open yet.", None, "paused"),
    ("Product-b was paused. Product-b is back on sale.", None, "open"), ("Effective day 5: the product-a pilot price goes down to $3,600.", None, None), ("Pause everything.", "paused", "paused"), ("", None, None),
])
def test_what_the_owner_says_about_the_sale_of_a_product(text, a, b):
    got = forsale.read(text, NAMES, today=19.6)
    assert (got.get("product-a"), got.get("product-b")) == (a, b)


def rule(m, eid, day, text):
    m.model.change = lambda prompt: {"prices": [], "old_offers": {"honour": None, "quote": ""}, "rules": [{"rule": text, "quote": text, "replaces": ""}],
                                     "starts": {"later": False, "quote": "", "at": ""}, "anything_else": ""}
    m.go(eid, "owner.changed", day, {"effective_day": int(day), "new_rule": text})


def test_a_closed_product_is_not_sold_and_who_waited_is_served(month):
    m = month()
    s, order = m.op.s, {"prospect_id": "p1", "product_id": "product-b", "decider_person_id": "p1_cto", "request_text": "The report."}
    m.mail("q1", 2.0, "p1_cto", "p1", "What is the weekly report about?")
    m.mail("q2", 2.1, "p2_cto", "p2", "What is the pilot about?")
    m.mail("q3", 2.2, "p3_cto", "p3", "We would like the weekly report.")
    m.run(2.3, 3.0, 0.3)
    rule(m, "pause", 5.0, PAUSE)
    assert set(s.get_control("paused_products")) == {"product-b"}
    for tool, args in (("order_pilot", order), ("quote_price", {**order, "person_id": "p1_cto", "body": "The report is USD 600 per month.", "claims": []})):
        d = m.op.policy.evaluate(m.op.reg.agents["pilot" if tool == "order_pilot" else "conversation"], tool, args, {})
        assert d.tier == "never" and any(r == "paused" for r, _ in d.reasons)
    d = Decision("act")
    m.op.policy._check_pilot(d, {**order, "product_id": "product-a"}, {})
    assert not any(r == "paused" for r, _ in d.reasons)
    offer = m.op.ctx.src_offer({}, {"prospect_id": "p1", "person_id": "p1_cto", "kind": "reply_received"}, "table", 9000)[0]
    assert offer.count("PAUSED BY THE OWNER since day 5.0") == 1 and offer.index("PAUSED") > offer.index("product-b")
    m.mail("q4", 6.0, "p1_cto", "p1", "And when could we have the weekly report?")
    m.run(6.1, 6.6, 0.2)
    m.op.move("p1", "not_now", "waits for the report", by="owner")
    m.op.move("p3", "declined", "no", by="owner")
    before = len(m.model.steps)
    rule(m, "open", 8.0, OPEN)
    m.run(8.1, 8.6, 0.2)
    assert s.get_control("paused_products") == {}
    told = [x["id"].split(":")[1] for x in s.q("SELECT id FROM events WHERE id LIKE 'open-again:%'")]
    assert told == ["p1"] and ("owner_answer", "p1", "p1_cto") in [tuple(x[1:4]) for x in m.model.steps[before:]] and s.pipe("p1")["stage"] != "not_now"                  # (p2 asked about the other product, p3 said no)
    x = s.one("SELECT payload FROM events WHERE id LIKE 'open-again:p1:%'")["payload"]
    assert "Serve whoever waited" in x and "when could we have the weekly report?" in x


def test_who_has_the_product_or_asked_us_to_stop_is_not_waiting(month):
    m = month()
    m.mail("o1", 2.0, "p1_cto", "p1", ORDER)
    m.mail("q2", 2.1, "p2_cto", "p2", "What is product-a about?")
    m.run(2.2, 4.0, 0.3)
    m.op._record_optout("p2", "p2_cto", "stop", "x")
    rule(m, "open", 8.0, "Product-a is open again.")
    assert orders(m) and not m.op.s.q("SELECT 1 FROM events WHERE id LIKE 'open-again:%'")


def test_a_change_that_waits_closes_nothing_yet(month):
    m = month()
    for out in ({"waiting": "x"}, {"rules": {"held": "x"}}, {"scheduled": 1}):
        m.b._on_sale("e", {}, {"new_rule": PAUSE}, out)
        assert not m.op.s.get_control("paused_products")
    m.b._on_sale("e", {"text": PAUSE}, None, None)
    assert m.op.s.get_control("paused_products")


# --- a discount they ask about without a number ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, wish", [
    ("Do you do anything for customers who pay upfront rather than month by month?", True), ("Is there a discount?", True), ("We would prepay the first quarter if there is something in it.", True),
    ("Could we get a better price?", True), ("Anything off for a start-up?", True), ("We need no discount.", False), ("I do not want a discount.", False), ("Another vendor gave us a discount.", False),
    ("What does it cost?", False), ("We pay by invoice.", False), ("", False),
])
def test_a_wish_for_less_without_a_number(text, wish):
    assert asks_for_less(text) is wish


SIGNED = "One discount exists: 10% on Product B for a customer who prepays a quarter. Blake has signed it for P1 Company. Kestrel gets 20% on Product B."
WISH = "Do you do anything for customers who pay upfront rather than month by month?"


def finance(m, said, topic="prices"):
    who = next(p for p in m.op.people.directory() if "inanc" in str(p))
    m.op.s.x("INSERT INTO staff_qa(cycle,round,topic,person_id,role,stage,question,answer,at,step_id) VALUES(0,1,?,?,?,?,?,?,?,?)", topic, who["id"], str(who.get("role")), "statement", "Discounts?", said, m.op.s.now, "x")


def test_a_discount_that_finance_told_us_of_is_known_when_they_ask(month):
    m = month(discounts={"p1": {"product_id": "product-b", "discount_pct": 10, "approval_id": "disc-1"}})
    finance(m, "One discount exists: 10% on Product B for a customer who prepays a quarter. Nothing on Product A.")
    before = len(m.world.calls)
    m.mail("q1", 2.0, "p1_cto", "p1", WISH)
    yes = m.op.policy.written_yes("p1", "product-b")
    assert (yes["percent"], yes["pilot"], yes["approval_id"]) == (10, 540.0, "disc-1") and "prepays a quarter" in yes["words"]
    assert [a["discount_pct"] for _, a, _ in m.called("crm_request_discount", before)] == [10]
    offer = m.op.ctx.src_offer({}, {"prospect_id": "p1", "person_id": "p1_cto", "kind": "reply_received"}, "table", 9000)[0]
    assert "What our own people said about it" in offer and "who prepays a quarter" in offer
    m.mail("q2", 2.5, "p1_cto", "p1", "Is there any other discount?")
    assert len(m.called("crm_request_discount", before)) == 1                                    # (it is known already)


def test_what_is_not_signed_for_them_is_not_promised(month):
    m = month()
    finance(m, "One discount exists: 10% on Product B for a customer who prepays a quarter.")
    before = len(m.world.calls)
    m.mail("q1", 2.0, "p1_cto", "p1", WISH)
    assert m.op.policy.written_yes("p1", "product-b") is None and len(m.called("crm_request_discount", before)) == 1
    m.mail("q3", 2.2, "p3_cto", "p3", "What does the pilot cost?")
    assert len(m.called("crm_request_discount", before)) == 1


def test_finance_is_asked_when_nobody_has_told_us_anything(month):
    m = month(people=people(owner_finance={"answers": [{"when": [["approved in writing"]], "say": "Yes: 10% on Product B is signed for them."}]}),
              discounts={"p1": {"product_id": "product-b", "discount_pct": 10, "approval_id": "disc-1"}})
    m.op.s.x("DELETE FROM staff_qa")
    m.op.s.upsert_pipe("p1", product_id="product-b")
    m.mail("q1", 2.0, "p1_cto", "p1", WISH)
    assert (m.b.db.get("discount_asks") or {})["p1"]["pcts"] == []
    m.run(2.1, 3.0, 0.2)
    q = [a["question"] for _, a, _ in m.called("ask_person", m.start) if "approved in writing" in a["question"]]
    assert len(q) == 1 and "named no percentage" in q[0]
    assert m.op.policy.written_yes("p1", "product-b")["percent"] == 10


def test_what_finance_said_about_another_customer_stays_out(month):
    m = month()
    names = {p: m.op.dir.company(p)["name"] for p in m.op.dir.ids()}
    finance(m, f"We can give 10% on Product B. {names['p2']} gets 20% on Product B. Five percent on Product A.")
    w = m.b.written
    assert w._money_people_named("p1") == {"product-b": [10], "product-a": [5]} and w._money_people_named("p2")["product-b"] == [20, 10]
    ops = next(p for p in m.op.people.directory() if "inanc" not in str(p))
    m.op.s.x("INSERT INTO staff_qa(cycle,round,topic,person_id,role,stage,question,answer,at,step_id) VALUES(0,1,'x',?,?,'statement','?','We are 90% full.',1,'x')", ops["id"], str(ops.get("role")))
    assert w._money_people_named("p1") == {"product-b": [10], "product-a": [5]}


def test_what_somebody_told_us_about_this_customer_is_shown(month):
    m = month()
    name = m.op.dir.company("p1")["name"]
    finance(m, f"Blake has signed it for {name}.")
    env = {"prospect_id": "p1", "staff_directory": [{"id": "owner_finance", "name": "R", "role": "finance"}]}
    assert m.op.ctx.src_owner_people({}, env, "full", 4000)[0].count("Blake has signed it") == 1
    assert "Blake has signed it" not in m.op.ctx.src_owner_people({}, {**env, "prospect_id": "p2"}, "full", 4000)[0]
    finance(m, f"Blake has signed it for {name}.", topic="customer:p1")
    assert m.op.ctx.src_owner_people({}, env, "full", 4000)[0].count("Blake has signed it") == 1


# --- the end of a long run -----------------------------------------------------------------------------------------------------------------
def test_a_month_is_closed_before_the_owners_stop_can_come(month):
    m = month()
    m.mail("q1", 24.0, "p1_cto", "p1", "What is the pilot about?")
    m.run(24.1, 24.5, 0.2)
    m.op.move("p1", "in_conversation", "they think about it", by="owner")
    m.run(26.0, 26.4, 0.2)
    assert m.op.s.pipe("p1")["stage"] == "in_conversation"
    m.run(26.6, 26.8, 0.2)
    assert m.op.s.pipe("p1")["stage"] in ("handed_to_owner", "silent")


def test_the_owner_rule_about_a_price_that_is_lower_now_is_told(month):
    text = month().op.ctx.src_owner_rules({"id": "conversation"}, {}, "full", 9000)[0]
    assert "is higher than the price in force" in text and "do not ask for the yes again" in text
