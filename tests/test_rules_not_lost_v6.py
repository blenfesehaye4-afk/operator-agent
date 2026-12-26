"""25 Dec 2026: practice week 6, played a second time. "Only one DriveEnd pilot can be run this month" was asked for, answered, and lost three times:
the agent's wording had a date its quote did not have and was refused, the net under it stopped after six sentences, and the brief's own
"five pilots in total" was in no rule. A limit somebody told us must not be lost on the way to the rules."""
import pytest

from helpers_b21 import World
from opagent import learned as L
from operator_endpoint import brief
from test_blind_week_three import Team, said

ONE = "Only one DriveEnd pilot can be run this month."


def learn(w, person="kim", **args):
    a = w.op.reg.agents["discovery"]
    n = len(w.op.s.q("SELECT 1 FROM actions"))
    out = w.op.execute(a, f"disc:0:{n + 1}>discovery", 1, {"tool": "record_learned_rule", "args": {"topic": "capacity", "person_id": person, "value": None, "limit": None, **args}, "reason": "r"},
                       {"kind": "discovery_due", "event_id": "disc:0:1", "prospect_id": None, "payload": {}})
    return out, [r for r in w.op.reg.learned_rules()]


@pytest.fixture
def w(tmp_path):
    x = World(tmp_path)
    x.op.people = Team(pavel="x")
    x.op.s.set_control("disc_cycle", 0)
    return x


def test_a_number_the_quote_does_not_have_costs_the_wording_not_the_rule(w):
    said(w, "kim", ONE + " The van leaves on the 22nd.")
    out, rules = learn(w, rule="Only one DriveEnd pilot this month, as the van leaves on the 22nd.", quotes=[ONE], limit="1 until the 22nd")
    assert out["status"] == "done" and rules[0]["rule"] == ONE and rules[0]["quotes"] == [ONE] and not rules[0]["limit"]
    assert L.places(rules[0])["n"] == 1


def test_a_value_nobody_said_is_left_out(w):
    said(w, "kim", ONE)
    out, rules = learn(w, rule="One pilot of DriveEnd a month.", quotes=[ONE], value=22)
    assert out["status"] == "done" and rules[0]["value"] is None and rules[0]["rule"] == ONE


def test_a_limit_turned_around_is_written_down_as_it_was_said(w):
    text = "We need at least 10 days before a pilot starts."
    said(w, "kim", text)
    out, rules = learn(w, rule="At most 10 days before a pilot starts.", quotes=[text], value=10)
    assert out["status"] == "done" and rules[0]["rule"] == text and rules[0]["value"] == 10


def test_a_good_wording_stays_and_a_quote_nobody_said_is_still_refused(w):
    said(w, "kim", ONE)
    out, rules = learn(w, rule="One DriveEnd pilot a month, no more.", quotes=[ONE])
    assert rules[0]["rule"] == "One DriveEnd pilot a month, no more."
    out, rules = learn(w, rule="At most 3 pilots.", quotes=["At most 3 pilots a week, I think."])
    assert out["status"] == "blocked" and len(rules) == 1


PLAIN = ["The {} report comes as a spreadsheet and needs a contact there.".format(x) for x in
         "north south east west upper lower inner outer early late winter summer spring autumn".split()]


def test_a_limit_said_last_is_written_down_first_and_the_rest_is_on_record(w, monkeypatch):
    for i, s in enumerate(PLAIN):
        said(w, f"p{i}", s, f"open:p{i}")
    said(w, "kim", "We never leave a truck overnight at a customer.", "open:k")
    said(w, "anselm", ONE, "open:a")
    seen = []
    monkeypatch.setattr(w.op.tr, "event", lambda kind, **k: seen.append((kind, k)))
    for t in w.op.reg.checklist["topics"]:
        w.op._close_topic(t["id"], "unknown", "n")
    for t in ["open:pavel", "open:k", "open:a", *(f"open:p{i}" for i in range(len(PLAIN)))]:
        w.op._close_topic(t, "learned", "n")
    w.op._ask_what_was_left({"id": "disc:0:6", "payload": {"cycle": 0, "round": 6}, "kind": "discovery_due"}, w.op.reg.agents["discovery"])
    rules = [r["rule"] for r in w.op.reg.learned_rules()]
    assert rules[0] == ONE and "overnight" in rules[1] and len(rules) == 12
    left = [k["sentences"] for kind, k in seen if kind == "rules_left_unwritten"]
    assert left == [PLAIN[-4:]]


# --- the owner's brief ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, n, days", [("Room: five pilots in total can start this month.", 5, 31), ("Two pilots can start this week.", 2, 7), ("Four pilots at once can run.", 4, None),
                                           ("Six orders altogether may be placed.", 6, None)])
def test_a_number_that_may_start_is_a_limit(text, n, days):
    say = L.places({"rule": text})
    assert (say["n"], say["days"]) == (n, days)


@pytest.mark.parametrize("text", ["I would like 2 pilots and 2 calls by Sunday night.", "Two pilots and two calls by Sunday night is a good week.", "2 pilots ordered and 2 calls booked.",
                                  "The first two pilots can start this week.", "One pilot can start this week if they sign today.", "Two pilots can start.", "Start paid pilots and book calls."])
def test_a_hope_or_a_plan_is_none(text):
    assert L.places({"rule": text}) is None


def product(name, quote, cap=None, price=1100):
    return {"id": name.lower(), "name": name, "unit": "job", "price_usd": price, "price_quote": quote, "pilot": {"offered": False}, "evidence": [], "limits": [], "discounts": [],
            "pilots_at_once": 5 if cap else None, "capacity_quote": cap or ""}


def form(products, rules=(), goal="g"):
    return {"seller": {}, "goal": {"text": goal}, "products": products, "rules": list(rules), "contact": {}, "people": [], "call_times": []}


ROOM = "Room: five pilots in total can start this month."
TWO = "DriveEnd costs $1,100. BoxVault costs $1,100."


def both(cap=None, cap2=None):
    return [product("DriveEnd", "DriveEnd costs $1,100.", cap), product("BoxVault", "BoxVault costs $1,100.", cap2)]


def test_the_owners_number_of_pilots_becomes_a_rule_even_when_the_form_has_none():
    out, bad = brief.check(form(both()), f"{TWO}\n\n{ROOM}\nTwo pilots and two calls by Sunday night is a good week.")
    assert [(r["quote"], r["value"]) for r in out["rules"]] == [(ROOM, 5.0)] and not bad
    out, _ = brief.check(form(both(ROOM, ROOM)), f"{TWO}\n\n{ROOM}")                     # beside every product, or beside one: it says "in total"
    assert [r["quote"] for r in out["rules"]] == [ROOM]
    assert [r["quote"] for r in brief.check(form(both(ROOM)), f"{TWO}\n\n{ROOM}")[0]["rules"]] == [ROOM]


def test_a_number_the_form_has_is_not_written_twice():
    have = {"about": "capacity", "rule": "Five pilots a month.", "quote": ROOM, "value": 5}
    assert len(brief.check(form(both(), [have]), f"{TWO}\n\n{ROOM}")[0]["rules"]) == 1
    assert len(brief.check(form(both(), [{**have, "quote": "five pilots in total can start this month"}]), f"{TWO}\n\n{ROOM}")[0]["rules"]) == 1


def test_the_room_of_one_product_is_not_everybodys():
    own = "At most two pilots at once."
    text = f"DriveEnd costs $1,100. {own}\n\nBoxVault costs $1,100."
    assert brief.check(form(both(own)), text)[0]["rules"] == []
    assert [r["quote"] for r in brief.check(form(both(own)[:1]), text)[0]["rules"]] == [own]                      # one product: it is everybody's
    named = "At most two DriveEnd pilots at once."
    assert [r["quote"] for r in brief.check(form(both(named)), text.replace(own, named))[0]["rules"]] == [named]


def test_what_the_goal_says_is_no_limit():
    goal = "Three pilots in total can start this week, that would be lovely."
    assert brief.check(form(both(), goal=goal), f"{TWO}\n\n{goal}")[0]["rules"] == []


class Reg:
    owner = {}
    live_products = staticmethod(lambda: [{"id": x.lower(), "name": x, "offer": {"price_usd": 900, "unit": "job", "pilot": {"price_usd": 300}}} for x in ("DriveEnd", "BoxVault")])
    learned_rules = staticmethod(lambda: [{"id": "L1", "rule": ROOM}, {"id": "L2", "rule": ONE}, {"id": "L3", "rule": "No more than two pilots per week."}])


@pytest.mark.parametrize("text, replaces", [("Only three pilots in total can start this month.", "L1"), ("We can run two DriveEnd pilots this month.", "L2"), ("At most one pilot per week from now on.", "L3"),
                                            ("At most four pilots at once.", None)])
def test_a_new_number_from_the_owner_takes_the_place_of_the_old_one(text, replaces):
    empty = {"prices": [], "old_offers": {"honour": None, "quote": ""}, "rules": [], "starts": {"later": False, "quote": "", "at": ""}, "anything_else": ""}
    got, bad = brief.read_change(text, Reg(), lambda *a: dict(empty))
    assert [(r["quote"], r.get("replaces")) for r in got["rules"]] == [(text, replaces)] and not bad
    done = {**empty, "rules": [{"rule": text, "quote": text, "replaces": replaces or ""}]}
    assert len(brief.read_change(text, Reg(), lambda *a: dict(done))[0]["rules"]) == 1


def test_a_price_that_was_refused_has_no_say_in_the_currency():
    audit = {**product("Audit", "It used to cost €500.", price=999), "pilot": {"offered": True, "units": 1, "unit": "job", "price_usd": 300, "quote": "A pilot is $300.", "terms": "t"}}
    out, bad = brief.check(form([audit]), "It used to cost €500. A pilot is $300.")
    assert out["products"][0]["price_usd"] is None and out["products"][0]["pilot"] and out["currency"] == "USD" and not any("more than one currency" in b for b in bad)
