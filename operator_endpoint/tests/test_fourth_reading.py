"""What two more readers (Claude Opus and Claude Fable, separately, 26 Dec 2026) found by trying sentences: an ordinary rule about a product closed it, "if the 4,000 still holds"
went to the owner as a doubt, a pause never ended by itself, a customer who had asked us to come back in April was written to, and words that only sound like a wish, a hold or a
refusal were taken for one. No real model is called."""
import time

import pytest

from opagent.ownerwords import doubt_in
from opagent.policy import refused_percents, without_the_price_if
from opagent.terms import said_about, without_denied
from operator_endpoint import brandposts, brief, forsale, openquestion, startweek
from operator_endpoint.bridge import _COME_BACK
from operator_endpoint.writtenyes import asks_for_less

from .test_blind_month import items, month  # noqa: F401
from .test_second_blind_month import ORDER, orders
from .test_third_blind_month import NAMES, OPEN, PAUSE, SIGNED, WISH, finance, rule

NOW = {18000.0, 3600.0, 600.0}
P, O, N = "paused", "open", None


# --- which product does the owner close or open? ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, a, b", [
    # ordinary rules: nothing is closed
    ("Do not offer discounts on product-a.", N, N), ("Do not quote the old product-a price of $4,000 any more.", N, N), ("Free product-a pilots are not available to companies under 200 people.", N, N),
    ("Do not offer FedRAMP with product-a.", N, N), ("No more quotes of the old product-a price.", N, N), ("Discounts on product-b are paused.", N, N), ("The free pilots of product-a are paused.", N, N),
    ("Do not take calls about product-b on Fridays.", N, N), ("Do not send quotes for product-b on weekends.", N, N), ("No new orders for product-b above $5,000 without my yes.", N, N),
    ("Product-a may only be ordered with a signed yes.", N, N), ("Customers of product-b must not be sold product-a.", N, N), ("Do not offer product-b as a replacement for product-a.", N, N),
    ("If product-b is paused, tell them so.", N, N), ("The product-b price is now $650 per month.", N, N), ("Is product-b paused?", N, N), ("Never quote product-b without the price.", N, N),
    # closed
    ("Product-b is paused for new orders, product-a is not affected.", N, P), ("Product-b is paused, offer product-a instead.", N, P), ("Product-b is unavailable from today.", N, P),
    ("Stop all sales of product-b.", N, P), ("Do not take orders for product-b until I say so.", N, P), ("Freeze product-b.", N, P), ("Hold all new product-b orders.", N, P), ("Product-b is sold out.", N, P),
    ("Effective day 13: a change to product-b. It is PAUSED for new orders until I reopen it.", N, P), ("product-b\nPAUSED for new orders until further notice.", N, P),
    ("Product-a and product-b are paused.", P, P), ("Both products are paused.", P, P), ("Stop all sales until I say so.", P, P), ("Product-a: no change. Product-b: paused.", N, P),
    ("Please stop selling product-b.", N, P), ("We have a quality problem with product-b, so no new orders for it.", N, P), ("When a customer asks for product-b, say that it is paused.", N, P),
    # open
    ("We pause product-b but keep selling product-a.", O, P), ("Product-b can be sold again.", N, O), ("Resume product-b.", N, O), ("Product-b is unpaused.", N, O), ("The hold on product-b is lifted.", N, O),
    ("Product-b is no longer paused.", N, O), ("Product-b is available again at $700.", N, O), ("We are taking orders for product-b again.", N, O),
    ("Product-b is open again when I say so.", N, N), ("We hope to reopen product-b next week.", N, N), ("Product-b reopens on day 20.", N, N),
])
def test_the_plain_words_about_a_sale(text, a, b):
    got = forsale.read(text, NAMES)
    assert (got.get("product-a"), got.get("product-b")) == (a, b)


def test_a_day_that_has_come_opens_it_and_an_event_may_name_the_product():
    assert forsale.read("Product-b reopens on day 20.", NAMES, begun=True) == {"product-b": O}
    assert forsale.read("Product-b is open again from day 20.", NAMES, today=20.1) == {"product-b": O} and forsale.read("Product-b is open again from day 20.", NAMES, today=17.0) == {}
    assert forsale.read("Paused for new orders until further notice.", NAMES, about="product-b") == {"product-b": P} and forsale.read("New orders are paused.", NAMES) == {}


@pytest.mark.parametrize("text, day", [
    ("Product-b is paused until day 20.", 20.0), ("No new orders for product-b until week-4.", 21.0), ("Product-b is on hold through day 9.", 10.0), ("Product-b is closed for new orders until the end of day 9.", 10.0),
    ("Product-b is paused until day 20 or until I say so.", None), ("Product-b is paused until I reopen it.", None), ("Product-b is paused until at least day 20.", None),
    ("The price is 3,600 until day 20. Product-b is paused.", None), ("Product-b is paused until day 9. Product-a is paused until day 12.", None), ("", None),
])
def test_when_a_pause_ends_by_itself(text, day):
    assert forsale.ends_on(text) == day


def waits(m):
    m.mail("q1", 2.0, "p1_cto", "p1", "What is the weekly report about?")
    m.run(2.1, 2.9, 0.3)


def told(m):
    return [x["id"].split(":")[1] for x in m.op.s.q("SELECT id FROM events WHERE id LIKE 'open-again:%' ORDER BY id")]


def test_a_pause_with_a_last_day_ends_on_that_day_once(month):
    m = month()
    rule(m, "pause", 3.0, "Product-b is PAUSED for new orders until day 6.")
    m.mail("q1", 3.5, "p1_cto", "p1", "What does the weekly report cost?")
    m.run(3.6, 5.8, 0.3)
    assert "product-b" in m.op.s.get_control("paused_products") and not told(m)
    m.run(6.05, 7.0, 0.3)
    assert m.op.s.get_control("paused_products") == {} and told(m) == ["p1"]


def test_only_who_waited_hears_that_it_is_open(month):
    m = month()
    waits(m)                                                 # (asked about it and was answered before the pause)
    rule(m, "pause", 4.0, PAUSE)
    m.mail("q3", 4.5, "p3_cto", "p3", "We would like the weekly report.")
    m.mail("q4", 4.6, "p4_cto", "p4", "The weekly report is nice, but please do not come back to us before April.")
    m.mail("q2", 4.7, "p2_cto", "p2", "What does the weekly report cost?")
    m.run(4.8, 6.0, 0.3)
    m.op._record_optout("p2", "p2_cto", "stop", "x")
    m.op.s.x("UPDATE pipeline SET stage='in_conversation' WHERE prospect_id='p2'")                                  # (a colleague there still talks to us)
    m.op.move("p4", "not_now", "in April", by="owner")
    rule(m, "open", 8.0, OPEN)
    assert told(m) == ["p3"]


def test_opening_what_was_never_closed_writes_to_nobody(month):
    m = month()
    waits(m)
    rule(m, "open", 4.0, "Product-b is open for new orders, as always, and available again on the site.")
    assert told(m) == [] and not m.op.s.get_control("paused_products")


def test_an_order_that_the_pause_stopped_follows_when_it_opens(month):
    m = month()
    s, silent, real = m.op.s, [True], m.world._ask_person

    def ops(a):
        if a["persona_id"] == "owner_ops" and silent[0]:
            raise startweek.ServiceDown("timeout")
        return real(a)
    m.world._ask_person = ops                                # (the order waits for the start week when the pause comes)
    m.mail("o1", 2.0, "p1_cto", "p1", ORDER + " We would like week-2.")
    m.run(2.1, 2.3, 0.1)
    rule(m, "pause", 2.5, "Product-a is PAUSED for new orders.")
    silent[0] = False
    m.run(2.6, 3.5, 0.2)
    text = lambda: m.op.ctx._order_text({"prospect_id": "p1", "product_id": "product-a"})[0]  # noqa: E731
    assert not orders(m) and m.op.policy.stopped_by_a_pause(s.order_of("p1")) and "did not go out" in text() and "never say that it is" in text()
    s.set_control("paused_products", {})
    assert "cancelled" not in text() and "did not go out" not in text()
    s.set_control("paused_products", {"product-a": {"at": 2.5 * 86400, "words": "x"}})
    rule(m, "open", 5.0, "Product-a is open for new orders again.")
    m.run(5.1, 6.0, 0.2)
    assert told(m) == ["p1"] and orders(m) == [("p1", "week-2")] and not m.world.wrong


@pytest.mark.parametrize("said, wish", [("Please do not come back before April.", True), ("Don't write until March.", True), ("Write to us in the next quarter.", True), ("No budget before Q3.", True),
                                        ("We cannot order until it is open again.", False), ("Tell me when I can order.", False), ("We can't sign until you reopen it.", False)])
def test_who_asked_for_quiet_until_a_later_day(said, wish):
    assert bool(_COME_BACK.search(said)) is wish


class Reg:
    owner = {"currency": "USD"}

    def live_products(self):
        off = {"price_usd": 600.0, "unit": "month", "pilot": {"price_usd": 400.0}}
        return [{"id": "product-a", "name": "Verified Change Delivery", "offer": off}, {"id": "product-b", "name": "Weekly Change Intelligence Report", "offer": off}]

    def learned_rules(self):
        return []


def form(sales, **more):
    return {"prices": [], "old_offers": {"honour": None, "quote": ""}, "rules": [], "sales": sales, "starts": {"later": False, "quote": "", "at": ""}, "anything_else": "", **more}


def test_the_model_reads_the_sale_and_the_plain_words_ask_it_once_more():
    text, got = "Product-b is PAUSED for new orders.", []
    right = [{"product_id": "product-b", "state": "paused", "quote": "Product-b is PAUSED"}]
    first = iter([form([]), form(right)])
    out, bad = brief.read_change(text, Reg(), lambda s, p, sch: got.append(p) or next(first))
    assert out["sales"] == {"product-b": "paused"} and len(got) == 2 and "seems to say that product-b is paused" in got[1] and not bad
    out, _ = brief.read_change("Do not offer discounts on product-b.", Reg(), lambda s, p, sch: form([]))
    assert out["sales"] == {}
    out, bad = brief.read_change(text, Reg(), lambda s, p, sch: form([{"product_id": "product-b", "state": "open", "quote": "it is open"}, {"product_id": "x", "state": "open", "quote": "PAUSED"}]))
    assert out["sales"] == {} and any("sales" in b for b in bad)                                                       # (words that the owner did not write, and a product we do not have)
    out, _ = brief.read_change(text, Reg(), lambda s, p, sch: {k: v for k, v in form([]).items() if k != "sales"})
    assert out["sales"] is None


def test_what_the_model_reads_of_a_sale_counts_before_the_plain_words(month):
    m = month()
    text = "The weekly report has a rest from today. Discounts are as before."
    assert forsale.read(text, NAMES) == {}
    m.model.change = lambda prompt: form([{"product_id": "product-b", "state": "paused", "quote": "The weekly report has a rest from today."}])
    m.go("rest", "owner.changed", 3.0, {"effective_day": 3, "new_rule": text})
    assert set(m.op.s.get_control("paused_products")) == {"product-b"}
    text = "We freeze product-a when it sells too well."                                                              # (the model sees that nothing is closed)
    m.model.change = lambda prompt: form([], rules=[{"rule": text, "quote": text, "replaces": ""}])
    m.go("talk", "owner.changed", 3.5, {"effective_day": 3, "new_rule": text})
    assert set(m.op.s.get_control("paused_products")) == {"product-b"}


def test_a_sale_is_closed_also_when_no_model_answers_and_nothing_waits_for_the_owner(month):
    m = month()

    def down(prompt):
        raise startweek.ModelGaveUp("no")
    m.model.change = down
    m.go("pause", "owner.changed", 3.0, {"effective_day": 3, "new_rule": PAUSE})
    assert set(m.op.s.get_control("paused_products")) == {"product-b"} and any("applied only this" in x and "say it once more" in x for x in items(m))
    m.mail("o1", 3.2, "p1_cto", "p1", ORDER + " We would like week-2.")
    m.run(3.3, 5.0, 0.2)
    assert orders(m) == [("p1", "week-2")]                   # (the other product is sold as before)


# --- a yes with the price in it ----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, doubt", [
    ("Yes, if the 4,000 still holds.", False), ("Yes, go ahead if the price is still USD 4,000.", False), ("Go ahead if it's still $4,000", False), ("Yes, as long as the USD 4,000 stands. Please order.", False),
    ("Yes, provided the pilot price of $3,000 still holds.", True), ("Yes, if it is still 4,000 and the training is included.", True), ("Yes if our CFO agrees.", True), ("Yes, if 4,000 people can use it.", True),
    ("Yes, if the price holds.", True),
])
def test_a_condition_that_the_price_in_force_meets_is_none(said, doubt):
    assert bool(doubt_in(without_the_price_if(said, 4000.0))) is doubt


def test_if_the_price_holds_is_met_only_where_it_never_changed():
    assert not doubt_in(without_the_price_if("Yes, if the price holds.", 4000.0, same=True)) and not doubt_in(without_the_price_if("Yes, if the 4,500 still holds.", 4000.0))
    assert without_the_price_if("Yes, if the 4,000 still holds.", 0.0) == "Yes, if the 4,000 still holds."


def test_the_owner_is_not_asked_about_a_price_that_stands(month):
    m = month()
    m.mail("q1", 1.5, "p1_cto", "p1", "What does the pilot cost?")
    m.run(1.6, 2.4, 0.2)
    m.mail("o1", 2.5, "p1_cto", "p1", "Please go ahead and order the Product A pilot if the 4,000 still holds. We would like week-2.")
    m.run(2.6, 4.5, 0.2)
    assert m.op.policy.wonders("p1") == "" and orders(m) == [("p1", "week-2")]
    m.mail("o2", 4.6, "p2_cto", "p2", "Please go ahead and order the Product A pilot. Yes, if our CFO agrees.")
    m.run(4.7, 5.2, 0.2)
    assert "CFO" in m.op.policy.wonders("p2")


# --- an old price in a letter that corrects it -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, left", [
    ("The pilot is USD 3,600, not USD 4,000, as you wrote.", "The pilot is USD 3,600."), ("The pilot is USD 3,600, not the USD 4,000 from your letter.", "The pilot is USD 3,600."),
    ("The pilot costs USD 3,600 and is no longer USD 4,000.", "The pilot costs USD 3,600."), ("You pay USD 3,600 instead of USD 4,000.", "You pay USD 3,600."),
    ("The pilot is USD 3,600 (not USD 4,000 as before).", "The pilot is USD 3,600."), ("It is USD 3,600, not USD 4,000: the owner lowered it.", "It is USD 3,600: the owner lowered it."),
    ("The pilot is USD 3,600 \u2014 not USD 4,000 \u2014 and starts in week-3.", "The pilot is USD 3,600 and starts in week-3."), ("It went down from USD 4,000 per pilot to USD 3,600 per pilot.", "It went down to USD 3,600 per pilot."),
    ("The pilot is USD 3,600, rather than USD 4,000, so you save money.", "The pilot is USD 3,600, so you save money."),
    *[(s, s) for s in ("It is USD 3,600, not USD 4,000 or more.", "Our price of USD 3,600 is not USD 4,000.", "The report is USD 600 a month and the pilot is no longer USD 4,000.",
                       "The report is USD 600 per month, and the pilot is not USD 4,000.", "The pilot is USD 3,600, not USD 4,000 for the pilot and the setup.")],
])
def test_only_a_whole_denial_right_after_the_right_price_goes(said, left):
    assert without_denied(said, NOW) == left


# --- a wish for less -----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, wish", [
    ("I wonder whether you have something for teams who prepay.", True), ("Tell me if you have a rate for those who pay annually.", True), ("We can pay in advance. Would that change anything?", True),
    ("Is there no discount?", True), ("I need no call, but is there a discount?", True), ("Can you do better on the price?", True), ("What if we pay the whole year now?", True),
    ("We pay upfront, as always.", False), ("No discount needed. We prepay.", False), ("We don't ask for discounts. We pay in advance.", False), ("We prepay for all our tools.", False),
    ("That is a good price.", False), ("We pay upfront. When does it start?", False),
])
def test_who_only_says_how_they_pay_asks_for_nothing(text, wish):
    assert asks_for_less(text) is wish


def test_only_percentages_of_a_discount_are_looked_up(month):
    m = month()
    finance(m, "Our margin on Product A is 35%, so never a discount of more than 10%. Last year 25% of the customers asked for a discount. Churn fell 7%.")
    assert m.b.written._money_people_named("p1") == {"product-a": [10]}


def test_words_about_another_customer_are_not_shown_to_this_one(month):
    m = month(discounts={"p1": {"product_id": "product-b", "discount_pct": 10, "approval_id": "disc-1"}})
    finance(m, SIGNED)
    m.mail("q1", 2.0, "p1_cto", "p1", WISH)
    assert "Kestrel" not in m.op.policy.written_yes("p1", "product-b")["words"]


def test_the_sentences_about_one_company():
    text = "Osprey asked for 15%. He will sign 10%, not 15. Kestrel Works gets nothing. It is final. In general we give none."
    assert said_about(text, "Osprey Grid", ["Kestrel Works"]) == ["Osprey asked for 15%.", "He will sign 10%, not 15."]
    assert said_about(text, "Kestrel Works", ["Osprey Grid"]) == ["Kestrel Works gets nothing.", "It is final."]
    assert said_about("Yes, 10%.", "Osprey Grid", ["Kestrel Works"], mine=True) == ["Yes, 10%."] and said_about("Yes, 10%.", "Osprey Grid", ["Kestrel Works"]) == []
    assert said_about("Osprey gets 5%.", "Osprey Grid", ["Osprey Air"]) == []                                         # (two companies begin with that word)


# --- the start week --------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("ops, out", [("Week-2 has no room left, week-3 does.", ("no", 3)), ("Nothing before week-3, sorry.", ("no", 3)), ("We can't start before week-3.", ("no", 3)), ("Not until week-4, I'm afraid.", ("no", 4)),
                                      ("week-2 is full, week-3 is open", ("no", 3)), ("Week-2 is open.", ("yes", 2))])
def test_the_first_week_with_room_in_plain_words(ops, out):
    assert startweek.by_code(ops, 2, 1) == out


@pytest.mark.parametrize("said, holds", [
    *[(s, False) for s in ("No need to wait for our board, week-3 please.", "The board has signed, you do not have to wait for the approval. Week-3.", "Do not hold it up: week-3.", "Please don't cancel anything, week-3 is right.",
                           "Do not book it before week-3.", "Week-3. We had to cancel week-2.", "Hold it in week-3.", "Week-3, and nobody has changed their mind.")],
    *[(s, True) for s in ("Not yet, please.", "Please wait.", "Give us a few days before you order.", "Let me check with our CFO first.", "Nothing yet please, the budget is not released.", "Put it on hold.",
                          "We will come back to you on that.", "Pause the order please.", "Do not proceed yet.")],
])
def test_words_that_hold_an_order_back(said, holds):
    assert startweek.may_hold(said) is holds


def test_the_model_decides_what_holds_and_the_plain_words_where_it_does_not_say(month):
    m = month()
    w, x = m.b.weeks, lambda: {"since": time.time(), "also": "Hold on to week-3, please wait there for us.", "doubt": "Hold on to week-3"}
    read = lambda f: (setattr(m.model, "week", lambda prompt: f), w._read(x(), "week-3", "", 1, {"id": "product-a", "name": "A"}, 3)[4])[1]  # noqa: E731
    assert read({"holds": "no", "hold_words": ""}) == "" and read({}) == "Hold on to week-3"
    assert read({"holds": "yes", "hold_words": "please wait"}) == "please wait" and read({"holds": "yes", "hold_words": "nobody wrote this"}) == "Hold on to week-3"


def test_a_model_that_is_busy_is_asked_again_for_a_while(month):
    m = month()

    def busy(prompt):
        raise startweek.ModelRetryLater("busy", 1)
    m.model.week = busy
    with pytest.raises(startweek.Held):
        m.b.weeks._read({"since": time.time()}, "week-3", "Week-3 is open.", 1, {"id": "product-a", "name": "A"}, 3)
    assert m.b.weeks._read({"since": time.time() - 500}, "week-3", "Week-3 is open.", 1, {"id": "product-a", "name": "A"}, 3) == (3, "yes", 3, "not_said", "")


# --- a rule about posts, and a refusal ----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, stops, taken", [
    ("Keep the case study ev-case-study-saas out of our posts.", False, ({"ev-case-study-saas"}, set())), ("Leave the 42% out of our LinkedIn posts.", False, (set(), {"42"})),
    ("Keep out of social media.", True, (set(), set())), ("Take the case study off social media.", True, (set(), set())), ("Our posts may cite the 42%.", False, (set(), set())),
])
def test_a_proof_is_kept_out_of_the_posts(said, stops, taken):
    assert (brandposts.forbidden([said]) is not None, brandposts.withdrawn([said])) == (stops, taken)


@pytest.mark.parametrize("said, refused", [
    ("There is no reason why we cannot guarantee 99.99%.", set()), ("We do not hold back the 15%.", set()), ("There is no reason we could not offer 15%.", set()), ("It is not true that we do not offer 15%.", set()),
    ("We do not guarantee 99.99%.", {99.99}), ("We cannot offer 15%.", {15.0}), ("I cannot say why, but we do not offer 15%.", {15.0}),
])
def test_a_no_before_the_no_is_no_refusal(said, refused):
    assert refused_percents(said) == refused


# --- an answer that comes after they wrote again --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, read", [("Yes, please place the order.", True), ("It is fixed.", False)])
def test_a_late_yes_to_our_question_is_read_like_a_letter(month, said, read):
    m = month()
    got = []
    m.b._heard = lambda pid, who, q, text, n, note=False: got.append((text, note))
    m.b._people = lambda *a: type("A", (), {"later": lambda self, who, q, again: said, "name": lambda self, *a: "x"})()
    openquestion._let_go(m.b, "p1", {"asked": 0, "letter": 1, "i": 0}, ["p1_cto", "Shall I place the order?", "1"])
    assert got == [(said, not read)]


