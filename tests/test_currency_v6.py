"""The owner's prices keep the currency of their brief (Fable's reading of version 6, finding 9): "€1,100" was sold as
"USD 1,100", and an amount written with € or £ was no amount for the price check."""
import pytest

from opagent import terms
from opagent.registry import Registry
from operator_endpoint import brief, bridge
from tests.test_judge_fable_v6 import World

LIVE = [{"id": "audit", "name": "Audit", "offer": {"unit": "audit", "price_usd": 1100, "pilot": {"units": 1, "price_usd": 1100, "terms": "paid after"}}}]


@pytest.mark.parametrize("text, amount, code", [
    ("It costs €1,100.", 1100, "EUR"), ("It costs 1,100 € for one.", 1100, "EUR"), ("EUR 1,100 it is.", 1100, "EUR"), ("1,100 euros", 1100, "EUR"),
    ("£950 per audit", 950, "GBP"), ("GBP 950", 950, "GBP"), ("CHF 2,400 for it", 2400, "CHF"), ("$400 per change", 400, "USD"), ("USD 400", 400, "USD"),
    ("USD $400", 400, "USD"), ("400 dollars", 400, "USD"), ("EUR1100", 1100, "EUR")])
def test_every_way_to_write_an_amount_is_read(text, amount, code):
    assert [q["amount"] for q in terms.quotes(text)] == [amount] and terms.currencies(text) == {code}


@pytest.mark.parametrize("text", ["They export to Europe in 3 weeks.", "12 people in neural 4 teams", "Eur-Lex and 40 pages", "We saw 15 bugs."])
def test_words_without_an_amount_are_no_money(text):
    assert terms.quotes(text) == [] and terms.currencies(text) == set()


def test_the_right_figure_in_another_currency_is_a_wrong_price():
    assert terms.price_problems("One audit costs €1,100.", LIVE, "audit", currency="EUR") == []
    assert "not in EUR" in terms.price_problems("One audit costs €1,100.", LIVE, "audit")[0]
    assert "not in USD" in terms.price_problems("One audit costs $1,100.", LIVE, "audit", currency="EUR")[0]
    assert terms.price_problems("One audit costs £1,200.", LIVE, "audit", currency="GBP")      # the wrong figure is still wrong


def form(quote, pilot=None, price=1100):
    return {"seller": {}, "goal": {"text": "g"}, "products": [{"id": "audit", "name": "Audit", "unit": "audit", "price_usd": price, "price_quote": quote,
            "pilot": pilot or {"offered": False}, "evidence": [], "limits": [], "discounts": []}], "rules": [], "contact": {}, "people": [], "call_times": []}


@pytest.mark.parametrize("text, quote, code", [
    ("One audit costs €1,100.", "One audit costs €1,100.", "EUR"), ("One audit is £1,100 net.", "£1,100", "GBP"), ("An audit: $1,100", "$1,100", "USD"),
    ("All prices in EUR 1. An audit is 1,100.", "An audit is 1,100", "EUR"), ("An audit is 1,100.", "An audit is 1,100", "USD")])
def test_the_brief_says_the_currency(text, quote, code):
    out, bad = brief.check(form(quote), text)
    assert out["currency"] == code and not bad


def test_two_currencies_in_one_offer_are_reported():
    out, bad = brief.check(form("An audit is €1,100", {"offered": True, "units": 1, "unit": "audit", "price_usd": 900, "quote": "the pilot is $900", "terms": "t"}),
                           "An audit is €1,100, the pilot is $900.")
    assert any("more than one currency" in b for b in bad)


def test_the_agents_read_and_say_the_owners_currency(tmp_path):
    w = World(tmp_path)
    reg = w.op.reg
    out, _ = brief.check(form("One audit costs €1,100."), "One audit costs €1,100.")
    brief.publish(reg.root, reg, {**out, "run_days": 7.0}, 0.0)
    w.op.reg = w.op.policy.reg = w.op.ctx.reg = Registry.load(reg.root)
    assert w.op.reg.owner["currency"] == "EUR"
    offer = w.op.ctx.src_offer({"id": "conversation"}, {"kind": "reply"}, None, 9999)[0]
    assert "Price: EUR 1100 per audit" in offer and "USD" not in offer
    assert w.op.policy.price_problems("One audit costs €1,100.", None, "audit") == []
    assert w.op.policy.price_problems("One audit costs $1,100.", None, "audit")


@pytest.mark.parametrize("v, x", [("€2,500", 2500), ("2500 EUR", 2500), ("£900", 900), ("CHF 1,000", 1000), ("USD 2,500", 2500), ("2,500 €", 2500)])
def test_a_changed_price_may_be_written_in_the_owners_currency(v, x):
    assert bridge.parse_price(v) == x


@pytest.mark.parametrize("shape", ["€{:,}", "£{:,}", "${:,}", "EUR {:,}", "{:,} GBP", "CHF {:,}", "{:,} euros"])
@pytest.mark.parametrize("n", [1, 9, 40, 999, 1000, 12345, 99999])
def test_any_amount_in_any_form(n, shape):
    said = f"It costs {shape.format(n)} for one."
    assert [q["amount"] for q in terms.quotes(said)] == [n] and len(terms.currencies(said)) == 1
