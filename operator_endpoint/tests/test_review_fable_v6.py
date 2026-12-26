"""24 Dec 2026, Claude Fable's reading: prices keep the currency of the brief, and mails that wait for the owner's hours do not wait in silence."""
import pytest

from opagent.services import ServiceDown
from operator_endpoint import brief

from .conftest import MARKET
from .test_writing_hours import h, with_rules  # noqa: F401


class Reg:
    owner = {}
    live_products = staticmethod(lambda: [{"id": "access-audit", "name": "Access audit", "offer": {"price_usd": 900, "unit": "audit", "pilot": {"price_usd": 300}}}])
    learned_rules = staticmethod(list)


class Euro(Reg):
    owner = {"currency": "EUR"}


@pytest.mark.parametrize("reg, text, taken", [(Euro, "The {name} is now €950.", True), (Euro, "The {name} is now $950.", False), (Reg, "The {name} is now 950 EUR.", False),
                                              (Reg, "The {name} is now $950.", True), (Euro, "The {name} is now 950.", True)])
def test_a_price_change_in_another_currency_is_not_taken_as_ours(reg, text, taken):
    r = reg()
    p = r.live_products()[0]
    text = text.format(name=p["name"])
    form = {"prices": [{"product_id": p["id"], "price_usd": 950, "pilot_price_usd": None, "quote": text}], "old_offers": {"honour": None, "quote": ""}, "rules": [], "starts": {"later": False, "quote": "", "at": ""}, "anything_else": ""}
    got, bad = brief.read_change(text, r, lambda *a: form)
    assert bool(got["prices"]) is taken and any("our prices are in" in b for b in bad) is not taken


@pytest.mark.parametrize("hour, told", [(37.0, True), (20.0, False)])            # Saturday afternoon: until Monday; Friday evening: until the next morning
def test_the_owner_hears_once_that_mails_wait_for_days(h, hour, told):           # noqa: F811
    h.start()
    with_rules(h, "Write only Monday to Friday between 08:00 and 19:00 UTC." if told else "Emails go out every day between 08:00 and 19:00 UTC.")
    op = h.app.bridge.op
    values = {"prospect_id": MARKET[0]["company"]["id"], "person_id": MARKET[0]["people"][0]["id"], "subject": "Hello", "body": "A short note."}
    op.s.set_control("vnow", (hour - 6) * 3600)
    for _ in range(3):
        with pytest.raises(ServiceDown, match="hours for writing"):
            op.mail.guard.check("mail", "send", values)
    items = [a for a in op.s.q("SELECT args FROM approvals WHERE tool='hand_to_owner'") if "mails wait until" in a["args"]]
    assert len(items) == (1 if told else 0)


def test_other_hours_that_keep_mails_waiting_are_news_again(h):           # noqa: F811
    h.start()
    op = h.app.bridge.op
    values = {"prospect_id": MARKET[0]["company"]["id"], "person_id": MARKET[0]["people"][0]["id"], "subject": "Hello", "body": "A short note."}
    for at, rule in ((37.0, "Write only Monday to Friday between 08:00 and 19:00 UTC."), (97.0, "Write only on Mondays between 08:00 and 12:00 UTC.")):
        with_rules(h, rule)
        op.s.set_control("vnow", (at - 6) * 3600)
        for _ in range(2):
            with pytest.raises(ServiceDown, match="hours for writing"):
                op.mail.guard.check("mail", "send", values)
    assert sum("mails wait until" in a["args"] for a in op.s.q("SELECT args FROM approvals WHERE tool='hand_to_owner'")) == 2


def test_a_price_event_in_another_currency_is_held_for_the_owner(h):           # noqa: F811
    h.start()
    b = h.app.bridge
    pid = b.op.reg.live_products()[0]["id"]
    before = b.op.reg.products[pid]["offer"]["price_usd"]
    out = b._price_change("c1", {"product_id": pid, "price_usd": "€2,500"}, "why", "day 1")
    assert out.get("held") == "price" and "EUR" in out["why"] and b.op.reg.products[pid]["offer"]["price_usd"] == before
    b._price_change("c2", {"product_id": pid, "price_usd": "$2,500"}, "why", "day 1")
    assert b.op.reg.products[pid]["offer"]["price_usd"] == 2500
