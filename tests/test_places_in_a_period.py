"""25 Dec 2026: blind practice week 6, played again. "Only one DriveEnd pilot can be run this month" was learned on the first day and the owner had
confirmed it, and still two were ordered: no kind of rule counted pilots in a period, and a number said in words was no number."""
import json
import re

import pytest
import yaml

from helpers_b21 import DAY, ROOT, World, act
from opagent import learned as L
from test_blind_week_two import signs
from test_practice_week_four import A, B, items, wrote
from test_review_gemini_v6 import with_rule

KINDS = yaml.safe_load((ROOT / "registry" / "rulekinds" / "learned-rule-kinds.yaml").read_text(encoding="utf-8"))["kinds"]


def compiled(text, **more):
    return L.compile_rules([{"id": "L1", "rule": text, "quotes": [text], "value": None, "limit": None, "confirmed": True, **more}], KINDS)[0]


@pytest.mark.parametrize("text, kind, n, days", [
    ("Only one DriveEnd pilot can be run this month.", "places_in_a_period", 1, 31), ("No more than five pilots in total can start this month.", "places_in_a_period", 5, 31),
    ("We can take on two new pilots this month.", "places_in_a_period", 2, 31), ("No more than three pilots per week.", "places_in_a_period", 3, 7), ("DriveEnd pilots are limited to one per week.", "places_in_a_period", 1, 7),
    ("Our capacity is at most two pilots this month.", "places_in_a_period", 2, 31), ("Pilots: two a month.", "places_in_a_period", 2, 31), ("Pilots are limited to three in total starting this month.", "places_in_a_period", 3, 31), ("Just one more backlog audit pilot fits before April.", "places_in_a_period", 1, None),
    ("The crew can do only 2 installations a week.", "places_in_a_period", 2, 7), ("We take on at most four new customers a month.", "places_in_a_period", 4, 31),
    ("At most two pilots at once.", "capacity_cap", 2, None), ("We run one pilot at a time.", "capacity_cap", 1, None), ("We can run at most 2 harness pilots concurrently.", "capacity_cap", 2, None)])
def test_a_limit_on_pilots_is_read_with_its_number(text, kind, n, days):
    c = compiled(text)
    assert c["kind"]["id"] == kind and c["limit"] == n and L.places(c["rule"])["days"] == days


@pytest.mark.parametrize("text", [
    "Up to 80 boxes are included in the pilot, and the 80-box limit on the pilot is firm.", "Only one pilot per customer.", "Put only one pilot in one message.", "We delivered three pilots last month.", "A pilot includes at most two reports.",
    "Only two people can sign for a pilot.", "A pilot takes two weeks.", "At most two calls a day.", "The pilot covers up to 3 repositories.", "Only pilots are invoiced in full.", "There is no limit of two pilots.", "A pilot can have only one order number.",
    "Customers may place up to two orders a month.", "We can run the pilot in one week.", "We have two pilots this month already.", "We can do one pilot call a day.", "Bundle rates only apply when somebody orders 20 changes at once."])
def test_and_other_numbers_near_a_pilot_are_no_limit(text):
    c = compiled(text)
    assert not c["kind"] or c["kind"]["check"] not in ("active_orders_at_least", "orders_placed_at_least")


def test_the_number_is_the_one_of_the_pilots_and_the_owners_correction_wins():
    long = "Only one DriveEnd pilot can be run this month, because the truck goes away on the 22nd."
    assert compiled(long, value=22.0)["limit"] == 1 and compiled(long, value=22.0)["unit"] == "count"
    assert compiled(long, correction={"value": 2, "unit": None, "note": "two"})["limit"] == 2


def placed(w, pid, product, day, state="submitted"):
    w.op.s.x("INSERT INTO orders(order_id,prospect_id,product_id,state,stage,updated_at) VALUES(?,?,?,?,'x',?)", f"o-{pid}", pid, product, state, day * DAY)
    w.op.s.x("INSERT INTO outbox(key,kind,recipient,prospect_id,payload,status,created_at,sent_at) VALUES(?,'order','x',?,'{}','sent',?,?)", f"order:{pid}", pid, day * DAY, day * DAY)


def why(w, pid, who, product=A):
    d = w.op.policy.evaluate(w.op.reg.agents["pilot"], "order_pilot", {"prospect_id": pid, "product_id": product, "decider_person_id": who, "request_text": "three changes"}, {})
    return d.tier, " ".join(x for _, x in d.reasons if "places_in_a_period" in x)


def ready(tmp_path, rule, answer=None, confirmed=True, at=3.0):
    w = World(tmp_path, *([answer] if answer else []))
    with_rule(w, rule)
    if confirmed:
        w.op._confirm_rule("L1", "approved", "Yes.")
    w.op.reg.reload()
    for p in w.op.reg.products.values():
        p.setdefault("capacity", {})["pilots_at_once"] = None
    pid, who = w.seed(stage="in_conversation")
    signs(w, pid, who, at=at)
    return w, pid, who


def test_the_second_pilot_of_one_place_is_not_ordered(tmp_path):
    w, pid, who = ready(tmp_path, "Only one harness pilot can be run this month. Anyone after that starts in April: hand them to the owner.")
    assert why(w, pid, who) == ("wait_for_owner", "")
    placed(w, "p02", B, 2.0)                                       # another product takes no place
    placed(w, "p03", A, 2.0, "cancelled")                          # and neither does an order that was cancelled
    assert why(w, pid, who) == ("wait_for_owner", "") and not w.op.policy.no_place_left(pid, A)
    placed(w, "p04", A, 2.5, "live")                               # finished or not: it was placed this month
    tier, text = why(w, pid, who)
    assert tier == "never" and "1 of 1 taken (p04)" in text and "starts in April" in text
    assert w.op.policy.no_place_left(pid, A) and not w.op.policy.no_place_left(pid, B)
    read = lambda p: w.op.ctx.src_learned_rules({}, {"prospect_id": p, "kind": "reply_received", "reply": {"body": "What does it cost?"}}, "live", 6000)[0]      # noqa: E731
    assert re.search(r"NO PLACE LEFT NOW by L1 \(for .*arness.*\): 1 of 1 taken \(p04\)", read(pid)) and "NO PLACE LEFT" not in read("p04")          # (their own place is theirs)


def test_an_unconfirmed_limit_asks_the_owner(tmp_path):
    w, pid, who = ready(tmp_path, "Only one harness pilot can be run this month.", confirmed=False)
    placed(w, "p04", A, 2.5)
    assert why(w, pid, who)[0] == "wait_for_owner" and "1 of 1 taken" in why(w, pid, who)[1] and not w.op.policy.no_place_left(pid, A)


def test_a_week_ends_and_one_more_counts_from_the_day_it_was_said(tmp_path):
    w, pid, who = ready(tmp_path, "No more than two pilots per week.", at=9.0)
    placed(w, "p02", B, 1.0)
    placed(w, "p03", A, 8.0)
    assert not why(w, pid, who)[1]
    placed(w, "p04", A, 8.5)
    assert "2 of 2 taken" in why(w, pid, who)[1]
    c = {**compiled("There is room for one more pilot this month."), }
    c["rule"]["learned_at_days"] = 2.0
    facts = lambda *at: {"products": [], "now": 9 * DAY, "placed": [{"product_id": A, "team": f"t{x}", "at": x * DAY} for x in at]}      # noqa: E731
    assert L.full_now(c, facts(1.0)) is None and L.full_now(c, facts(1.0, 3.0))


def test_a_blocked_order_ends_with_the_owner_once_and_nothing_is_ordered(tmp_path):
    def plan(f, p, n):
        if f.get("event_kind") in ("pilot_signed", "rework", "owner_answer") and "order_pilot" in f.get("tools", []):
            return [act("order_pilot", prospect_id="p01", product_id=A, decider_person_id=f.get("decider") or "x", request_text="Three small changes from the backlog, each with tests.")]
        return []
    w, pid, who = ready(tmp_path, "Only one harness pilot can be run this month.", plan)
    placed(w, "p04", A, 2.5)
    for day in (3.1, 3.2, 3.3, 3.6, 4.0, 4.5, 5.0):
        for p in w.op.reg.products.values():
            p["capacity"]["pilots_at_once"] = None
        w.go(day)
        w.approve_all("Fine, go ahead.")
        if day == 3.6:
            w.reply(pid, who, "Any news about our pilot?")
    assert not w.op.s.order_of(pid) and w.row(pid, "order") is None
    told = [i for i in items(w, pid) if "1 of 1 taken" in i["reason"]]
    assert 1 <= len(told) <= 2, [i["reason"][:120] for i in items(w, pid)]


def test_a_new_number_of_places_ends_the_old_one_under_any_topic(tmp_path):
    w = World(tmp_path)

    def learn(text, cycle, topic, person="kim"):
        w.op.s.set_control("disc_cycle", cycle)
        w.op._learn_rule({"topic": topic, "rule": text, "quotes": [text], "person_id": person, "value": None})
        return [r["quotes"][0] for r in w.op.reg.learned_rules() if not r["superseded_by"]]
    one, week = "Only one harness pilot can be run this month.", "At most one harness pilot per week."
    total = "No more than four pilots in total can start this month."
    learn(one, 0, "said:kim:one")
    assert learn(one[:-1] + ", as I said.", 0, "delivery") == [one, one[:-1] + ", as I said."]                # said twice in one round: nothing changed
    assert week in learn(week, 1, "capacity") and one in learn(week, 1, "capacity")                              # one a week and one a month are two limits
    assert len(learn(total, 1, "total")) == 4                                                                    # and so is a number for everything
    two = "We can take on two harness pilots this month."
    assert learn(two, 2, "news") == [week, total, two]


def test_a_colleague_does_not_change_the_owners_own_number(tmp_path):
    w = World(tmp_path)
    with_rule(w, "No more than four pilots in total can start this month.")
    entry = w.op.reg.learned["owner-learned"]
    entry["rules"][0]["source"]["person_id"] = "owner"
    w.op.s.set_control("disc_cycle", 3)
    w.op._learn_rule({"topic": "news", "rule": "We can take on six pilots this month.", "quotes": ["We can take on six pilots this month."], "person_id": "kim", "value": 6})
    assert len([r for r in w.op.reg.learned_rules() if not r.get("superseded_by")]) == 2
