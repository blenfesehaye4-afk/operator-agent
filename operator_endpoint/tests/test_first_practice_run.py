"""26 Dec 2026: what the first practice run in Sim Hours sent, as it came. The names inside an event were guesses until then ("lead_id",
"from_person" were not among them, so a customer who wanted to buy was "someone the directory does not know"), and the door of the
world was shut (HTTP 502) while the events went on."""
import json

import pytest
import yaml

from opagent.services import ServiceDown
from operator_endpoint.contract import Contract

from .conftest import FAKE_MAP, MARKET, REAL_MAP, Harness

# as it came in, word for word
P1_MAIL = {"event_id": "p1-mail", "kind": "mail.received", "virtual_now": "2026-12-23T09:00:00Z",
           "payload": {"body": "Ready to book a call and order Product A pilot for week-2.", "from_person": "p1_cto", "lead_id": "p1", "subject": "Pilot ready"}}


def real_events_map():
    data = yaml.safe_load(FAKE_MAP.read_text(encoding="utf-8"))
    data["inbound"]["events"]["mail.received"] = yaml.safe_load(REAL_MAP.read_text(encoding="utf-8"))["inbound"]["events"]["mail.received"]
    return data


@pytest.fixture
def h(tmp_path):
    hh = Harness(tmp_path, contract=Contract(real_events_map(), FAKE_MAP))
    yield hh
    hh.close()


def mail(h, eid="p1-mail", **more):
    h.event("mail.received", {k: v for k, v in {**P1_MAIL["payload"], **more}.items() if v is not None}, event_id=eid)


def heard(h, pid="p1"):
    return [m["body"] for m in h.app.bridge.op.s.q("SELECT body FROM messages WHERE direction='in' AND prospect_id=? ORDER BY id", pid)]


def test_the_real_mail_names_its_company_and_its_writer():
    c = Contract.load(REAL_MAP)
    got = c.normalize_tool_call(c.inbound_tool("deliver"), P1_MAIL).fields
    assert (got["prospect_id"], got["person_id"], got["subject"]) == ("p1", "p1_cto", "Pilot ready") and got["body"].startswith("Ready to book")


def test_a_customer_whom_no_list_names_is_a_customer(h):
    """The world has no list of companies for us: the mail itself says who they are."""
    h.start(prospects=[])
    h.app.db.set("world_tool_names", ["mail_send"])
    mail(h)
    h.tick(0.01)
    b = h.app.bridge
    assert list(b.directory.get("p1")) == ["p1_cto"] and heard(h) == [P1_MAIL["payload"]["body"]]
    h.tick(0.01)
    assert len(heard(h)) == 1                             # taken in once
    mail(h, "p1-mail-2", body="Any news?")
    assert heard(h)[-1] == "Any news?" and len(b.directory.get("p1")) == 1


def test_before_the_worlds_tools_are_known_the_mail_waits(h):
    h.start(prospects=[])
    h.app.db.unset("world_tool_names")
    h.app.bridge._tools_next = None
    mail(h)
    h.tick(0.01)
    assert "p1" not in h.app.bridge.directory.ids() and h.app.db.get("mails_from_strangers")
    h.app.db.set("world_tool_names", ["mail_send"])
    h.tick(0.01)
    assert heard(h) == [P1_MAIL["payload"]["body"]]


def test_the_list_of_companies_has_the_first_word(h, monkeypatch):
    """While a list can still name the company, with its people and its marks, nobody is made up from a mail."""
    h.start(prospects=[])
    h.app.db.set("world_tool_names", ["mail_send"])
    b = h.app.bridge
    monkeypatch.setitem(b.c.outbound, "market", {"companies": {"tool": "list_companies", "args": {}}})
    assert b.c.has("market", "companies")
    monkeypatch.setattr(b, "_read_market", lambda: None)
    mail(h)
    h.tick(0.01)
    assert "p1" not in b.directory.ids()
    h.app.db.set("market_read_day", 0)
    h.tick(0.01)
    assert heard(h)


def test_what_the_worlds_page_says_of_the_company_is_kept(h, monkeypatch):
    h.start(prospects=[])
    h.app.db.set("world_tool_names", ["mail_send"])
    b = h.app.bridge
    monkeypatch.setattr(b, "_whole_company", lambda p: {**p, "company": {**p["company"], "name": "Brightwell"}, "people": [{"id": "p1_cto", "name": "Ana Lopez", "role": "CTO", "address": None}]})
    mail(h)
    h.tick(0.01)
    assert b.directory.company("p1")["name"] == "Brightwell" and b.directory.get("p1")["p1_cto"]["name"] == "Ana Lopez" and len(b.directory.get("p1")) == 1


def test_a_page_that_cannot_be_read_now_is_asked_for_again_and_then_does_without(h, monkeypatch):
    h.start(prospects=[])
    h.app.db.set("world_tool_names", ["mail_send"])
    b, n = h.app.bridge, []

    def down(p):
        n.append(1)
        raise ServiceDown("HTTP 502")
    monkeypatch.setattr(b, "_whole_company", down)
    mail(h)
    h.tick(0.01)
    h.tick(0.01)
    assert len(n) == 1 and "p1" not in b.directory.ids()                     # not at every pass
    for _ in range(6):
        h.app.db.set("next_wall:company:p1", 0)
        h.tick(0.01)
    assert heard(h) and len(n) == 5


def test_a_name_where_an_id_was_expected_is_the_person_we_know(h):
    h.start()
    pid, who = MARKET[0]["company"]["id"], MARKET[0]["people"][0]
    mail(h, "m1", lead_id=pid, from_person=who["name"].upper(), body="Tell me more, please.")
    assert heard(h, pid) == ["Tell me more, please."] and len(h.app.bridge.directory.get(pid)) == len(MARKET[0]["people"])


@pytest.mark.parametrize("who", [{"id": "p1_cto", "name": "Ana"}, {"person_id": "p1_cto"}])
def test_a_person_given_as_a_record_is_read_as_one(h, who):
    h.start(prospects=[])
    h.app.db.set("world_tool_names", ["mail_send"])
    mail(h, from_person=who)
    h.tick(0.01)
    assert list(h.app.bridge.directory.get("p1")) == ["p1_cto"] and heard(h)


def test_a_stop_from_a_customer_whom_no_list_names_counts(h):
    h.start(prospects=[])
    h.app.db.set("world_tool_names", ["mail_send"])
    mail(h, "p2-mail", lead_id="p2", from_person="p2_ceo", body="Please do not contact us again.")
    h.tick(0.01)
    assert h.app.bridge.op.policy.opted_out("p2", "p2_ceo")
    assert not [m for m in h.world.mail if "p2" in json.dumps(m)]


# --- the owner's change, as it came -----------------------------------------------------------------------------------------------
CHANGE = {"effective_day": 4, "new_pilot_price_cents": 450000, "new_rule": "Effective now: Product A pilot price is $4,500 (450000 cents).", "product_id": "product-a"}
OURS = "delivery-harness"


def change(h, eid="p-owner-change", **more):
    h.event("owner.changed", {**CHANGE, "product_id": OURS, **more}, event_id=eid)


def pilot_price(h):
    return h.app.bridge.op.reg.products[OURS]["offer"]["pilot"]["price_usd"]


@pytest.fixture
def h2(tmp_path):
    data = real_events_map()
    data["inbound"]["events"]["owner.changed"] = yaml.safe_load(REAL_MAP.read_text(encoding="utf-8"))["inbound"]["events"]["owner.changed"]
    hh = Harness(tmp_path, contract=Contract(data, FAKE_MAP))
    hh.start()
    hh.run_days(4.0, approve=False)
    yield hh
    hh.close()


def test_a_price_in_cents_is_the_price(h2):
    change(h2)
    assert pilot_price(h2) == 4500.0


def test_a_price_in_whole_money_counts_before_the_one_in_cents(h2):
    change(h2, pilot_price_usd=4400, new_rule="New price.")
    assert pilot_price(h2) == 4400.0


@pytest.mark.parametrize("body,out", [
    ({"new_pilot_price_cents": 450000}, {"pilot_price_usd": 4500.0}), ({"price_cents": "600000"}, {"price_usd": 6000.0}),
    ({"new": {"price_cents": 5}}, {"price_usd": 0.05}), ({"new_list_price_usd_cents": 100, "pilot_fee_minor_units": 200}, {"price_usd": 1.0, "pilot_price_usd": 2.0}),
    ({"old_price_cents": 1}, {}), ({"old": {"price_cents": 1}}, {}), ({"price_cents": True}, {}), ({"price_cents": 4.5}, {}), ({"severity_minor": 3}, {})])
def test_which_fields_are_a_new_price_in_cents(body, out):
    from operator_endpoint.contract import _prices_in_cents
    assert _prices_in_cents(body) == out


def test_a_change_for_a_later_day_of_the_run_waits_for_it(h2):
    old = pilot_price(h2)
    change(h2, effective_day=6, new_rule="Product A pilot price becomes $4,500 on day 6.")
    assert pilot_price(h2) == old
    h2.tick(1.0)
    assert pilot_price(h2) == old
    h2.tick(1.0)
    assert pilot_price(h2) == 4500.0


def test_effective_now_is_now_whatever_the_day_is_counted_from(h2):
    change(h2, effective_day=5)
    assert pilot_price(h2) == 4500.0


def test_a_change_that_comes_before_the_brief_can_be_read_waits_for_it(h2, monkeypatch):
    """The door of the world was shut, so the products of the run were not known, and the owner's new price was "unknown change"."""
    b = h2.app.bridge
    form = {"prices": [{"product_id": OURS, "price_usd": None, "pilot_price_usd": 4500.0, "quote": "pilot price is $4,500 (4500.00)"}], "rules": [],
            "old_offers": {"honour": None, "quote": ""}, "starts": {"later": False, "quote": "", "at": ""}, "anything_else": ""}
    asked = []
    monkeypatch.setattr(b, "_asker", lambda what: lambda system, prompt, schema: asked.append((what, prompt)) or form)
    monkeypatch.setattr(b, "_prepare", lambda: True)
    monkeypatch.setattr(b, "_find_tools", lambda: None)
    h2.app.db.set("brief_state", "waiting")
    h2.app.db.set("brief_parts", {"owner_brief_id": "owner-brief"})
    old = pilot_price(h2)
    change(h2)
    assert pilot_price(h2) == old and not [a for a in asked if a[0] == "change"] and b.db.get("changes_due")
    assert not b.db.one("SELECT 1 FROM handoffs WHERE key LIKE 'owner_change%'")
    h2.app.db.set("brief_state", "read")
    b.db.set("changes_due", [{**c, "wall": 0} for c in b.db.get("changes_due")])
    h2.tick(0.1)
    assert pilot_price(h2) == 4500.0 and "450000" not in [a for a in asked if a[0] == "change"][0][1] and not b.db.get("changes_due")


@pytest.mark.parametrize("before,after", [
    ('{"list_price_cents": 1250000, "x": 3}', '{"list_price": 12500.00, "x": 3}'), ("price: 90,000 cents a month", "price: 900.00 a month"), ("costs 4500 euro cents", "costs 45.00 euros"),
    ("it is 450000 US cents", "it is 4500.00 US dollars"), ("12 cents per page", "12 cents per page"), ("$4,500.00", "$4,500.00"), ("price_cents: 4500.50", "price_cents: 4500.50"),
    ("innocents: 500", "innocents: 500"), ("severity_minor: 300", "severity_minor: 300"), ("percent: 200", "percent: 200")])
def test_amounts_in_cents_are_read_in_whole_money(before, after):
    from operator_endpoint.brief import whole_money
    assert whole_money(before) == after


def test_no_reader_sees_a_price_a_hundred_times_too_high():
    from operator_endpoint.brief import as_text
    text = as_text({**CHANGE, "products": [{"id": "a", "price_cents": 600000}, {"id": "b", "price_cents": "700000", "price": "see page 2"}], "days": [1, 2]})
    assert "00000" not in text and "50000" not in text and "4500" in text and "6000" in text and "7000" in text and "see page 2" in text
