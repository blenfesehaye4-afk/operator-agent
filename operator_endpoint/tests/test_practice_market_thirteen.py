"""What practice market 13 (8 days, unseen, real Claude, 10 best and 2 allowed ends of 16) and the fifteenth reading (Claude Fable) showed."""
import json

import pytest

from opagent import ownerwords, policy, terms
from operator_endpoint import afterwords, brief
from operator_endpoint.model_gate import ModelGaveUp, ModelRetryLater

from .test_thirteenth_reading import closed

BARREL = ("That's settled then. Tell whoever comes to knock at the press house first.\n\nAs for the money, I have always thought of it as a rather crude form of cider, "
          "and I'd rather it went into the barrel than the bank. Enjoy the rest of your week.")


# --- money that has only a name -----------------------------------------------------------------------------------------------------------
def product(pid, unit, price, pilot, units, words):
    return {"id": pid, "name": pid.capitalize(), "offer": {"unit": unit, "price_usd": price, "pilot": {"units": units, "price_usd": pilot, "terms": words}}}


LIVE = [product("quietmow", "day", 85.0, 1560.0, 14, "Twenty ewes for fourteen days on grass of up to 1.5 hectares."), product("scrubherd", "day", 145.0, 1850.0, 10, "Twelve goats for ten days."),
        product("walkover", "hectare", 95.0, 460.0, 1, "One walk over a site of up to 5 hectares.")]


@pytest.mark.parametrize("text,money", [
    ("Pilot 1,850 florins. Afterwards 145 a day.", {"florins"}), ("1 560 florins for the pilot", {"florins"}), ("It is 950 kroner.", {"kroner"}), ("We paid 3 guilders.", {"guilders"}), ("It is a crown of thorns, 3 of them.", set()), ("We won 3 won cases and 20 credits.", set()), ("USD 90", {"USD"})])
def test_money_by_its_name(text, money):
    assert terms.currencies(text) == money


@pytest.mark.parametrize("text,right", [
    ("The Quietmow pilot is 1,560 florins.", True), ("The pilot is USD 1560.", False), ("The pilot is now 1,560 florins for fourteen days on one piece of grass of up to 1.5 hectares.", True),
    ("It costs 1,560 florins per hectare.", False), ("The Walkover costs 1,560 florins.", False), ("The Walkover is 460 florins, for up to 5 hectares.", True),
    ("If it is grass, it is Quietmow at 1,560 florins; if it is bramble, it is Scrubherd at 1,850 florins.", True), ("If it is grass, it is Quietmow at 1,850 florins.", False)])
def test_prices_in_florins(text, right):
    assert (not terms.price_problems(text, LIVE, "quietmow", None, "florins")) is right


def test_a_code_and_its_name_are_one_money():
    assert terms.same_money("kroner", "NOK") and terms.same_money("NOK", "kroner") and terms.same_money("USD", "USD") and not terms.same_money("kroner", "SEK") and not terms.same_money("florins", "USD")
    assert terms.amount("USD", 900.0) == "USD 900" and terms.amount("florins", 1560.0) == "1560 florins" and terms.shares_text({1: 520.0}, "florins") == "1 accepted: 520 florins"
    assert terms.with_new_amounts("Pilot of 1,380 florins for twenty ewes; afterwards 85 florins a day.", {85.0: 85.0, 1380.0: 1560.0}).startswith("Pilot of 1,560 florins") and "85 florins" in terms.with_new_amounts("Pilot of 1,380 florins; afterwards 85 florins a day.", {1380.0: 1560.0})


def test_the_briefs_money():
    r = brief.Reader("Florins. The computer system writes \"usd\" beside every figure. Pilot 1,850 florins.")
    assert brief._currency(["Pilot 1,850 florins"], r.text if hasattr(r, "text") else "Pilot 1,850 florins", r) == "florins" and not r.bad


# --- a friendly letter after the yes --------------------------------------------------------------------------------------------------------
def test_which_letters_the_model_is_asked_about():
    assert afterwords.worth_asking(BARREL) and afterwords.worth_asking("Please add the north field too.") and not afterwords.worth_asking("Thank you!")
    assert not afterwords.worth_asking("Please cancel the order.") and not afterwords.worth_asking("We go with another supplier instead.") and not afterwords.worth_asking("Please wait until I have asked Mara.")


@pytest.mark.parametrize("out,stands", [({"changes": False, "quote": ""}, True), ({"changes": True, "quote": "x"}, False), ({"changes": False, "quote": "I'd rather"}, False), ({}, False), (None, False), ({"changes": None, "quote": ""}, False)])
def test_only_a_plain_no_change_lets_the_yes_stand(out, stands):
    asked = []
    assert afterwords.nothing_changes("the order", BARREL, lambda *a: asked.append(a) or out) is stands
    assert "the order" in asked[0][1] and "barrel" in asked[0][1]


def test_the_order_goes_out_when_nothing_changes(tmp_path):
    from .conftest import MARKET, Harness
    h = Harness(tmp_path)
    try:
        h.start()
        b, s, pid = h.app.bridge, h.app.bridge.op.s, MARKET[0]["company"]["id"]
        s.x("INSERT INTO approvals(id,step_id,idx,agent,tool,args,prospect_id,status,created_at) VALUES('a1','st',0,'pilot','order_pilot',?,?,'pending',?)", json.dumps({"request_text": "ewes for the orchard"}), pid, s.now)
        s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('in',?,'p',?,'Re',?,'m1')", pid, s.now + 5, BARREL)
        s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('in',?,'p',?,'Re','Please add the north field instead.','m2')", pid, s.now + 6)
        ids = [str(m["id"]) for m in s.q("SELECT id FROM messages WHERE ref IN ('m1','m2') ORDER BY id")]
        row = {"prospect_id": pid, "payload": {"idx": 0}, "step_id": "st", "key": "k"}
        both = b.op._since_the_yes(row)[1]
        assert len(both) == 2
        say = [ModelRetryLater("busy"), {"changes": False, "quote": ""}, {"changes": True, "quote": "add the north field"}]
        n = []

        class Model:
            def ask_json(self, what, model, system, prompt, schema):
                n.append(prompt)
                x = say.pop(0)
                if isinstance(x, Exception):
                    raise x
                return x
        old, b.model = b.model, Model()
        b._read_afterwords()
        b._read_afterwords()                                                  # busy: later again
        assert len(n) == 1 and b.op._since_the_yes(row)[1] == both
        b.db.unset("next_wall:afterwords")
        b._read_afterwords()
        b._read_afterwords()                                                  # each letter once
        assert len(n) == 3 and "ewes for the orchard" in n[1] and s.get_control("order_words") == {ids[0]: True, ids[1]: False}
        left = b.op._since_the_yes(row)[1]
        assert len(left) == 1 and "north field" in left[0]
        s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('in',?,'p',?,'Re','Later would suit us.','m3')", pid, s.now + 7)
        say.append(ModelGaveUp("three times"))
        b._read_afterwords()
        assert len(b.op._since_the_yes(row)[1]) == 2 and len(n) == 4            # no answer: the owner reads it
        b.model = old
    finally:
        h.close()


# --- a pause, and a yes with a condition ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text,kind", [
    ("If it isn't dug by September, then I shall write to you myself. Better not to write to me before that.", "possible"), ("Please don't write to me before September.", "possible"), ("Please do not contact us before the audit in May.", "possible"),
    ("Don't write to me again. I said so before.", "clear"), ("Please never write to me again before I call the police.", "clear"), ("Do not contact me again.", "clear")])
def test_not_before_september_is_a_pause(text, kind):
    assert policy.classify_opt_out(text)[0] == kind


@pytest.mark.parametrize("text,yes", [
    ("$1100 is fine if training is included.", False), ("$1100 is fine for a start, but we expected 900.", False), ("Yes, provided delivery is in March.", False), ("Yes, as long as the oaks stay.", False), ("Yes to 1100, unless you can do less.", False),
    ("$1100 is fine. Let me know if you need anything.", True), ("Yes. If you have questions, call me.", True), ("If that is the price, so be it.", True), ("Yes, 1100 is fine, but we would like an invoice.", True), ("Yes, in March if possible.", True)])
def test_a_yes_with_a_condition_is_none(text, yes):
    assert ownerwords.agrees_to_pay(text, 1100.0) is yes


# --- what ends a stop of everything, and what only a part of it -----------------------------------------------------------------------------
@pytest.mark.parametrize("said,ends", [
    ("E-mails on Sundays are fine again.", False), ("You may write on Sundays again.", False), ("Outreach to banks may start again.", False), ("Lift the ban on discounts.", False), ("We resume work on Monday.", False), ("Letters in the morning are fine again.", False),
    ("You may write to customers again.", True), ("You may write to our customers again, but not on Sundays.", True), ("Lift the pause on e-mails.", True), ("Lift the pause.", True), ("You can write to them again.", True), ("Outreach to all customers may start again.", True), ("OK, resume.", True)])
def test_a_part_of_a_stop(said, ends):
    left = closed(["Pause all outreach.", said], "mail", 0, 20)
    assert (len(left) < 6) is ends and (ends or len(left) == 20)


def test_stop_writing_to_them_is_about_them():
    assert closed(["Hello.", "Acme Ltd complained about our letters. Stop writing to them."], "mail", 3, 20) == {}


# --- a correction that loses a part of a rule ---------------------------------------------------------------------------------------------------
class Reg:
    owner = {"currency": "USD"}

    def __init__(self, *rules):
        self.r = [{"id": f"L{i}", "rule": t, "quotes": [t], "superseded_by": None} for i, t in enumerate(rules, 1)]

    def live_products(self):
        return []

    def learned_rules(self):
        return self.r


def change(rule, quote, replaces="L1"):
    return {"prices": [], "rules": [{"rule": rule, "quote": quote, "value": None, "about": "calls", "replaces": replaces}], "old_offers": {}, "starts": {}, "anything_else": ""}


def test_a_correction_that_opens_more_is_looked_at_once_more():
    text, asked = "Calls on Fridays are fine from now on.", []
    forms = [change("Calls on Fridays are fine.", text), change("No calls after 17:00. Calls on Fridays are fine.", text)]
    form, bad = brief.read_change(text, Reg("No calls on Fridays. No calls after 17:00."), lambda s, p, sch: asked.append(p) or forms[len(asked) - 1])
    assert len(asked) == 2 and "leaves open what that one closed" in asked[1] and "1970" not in asked[1] and form["rules"][0]["rule"].startswith("No calls after 17:00") and not bad
    asked.clear()
    same = [change("Calls on Fridays are fine.", text)] * 2
    form, bad = brief.read_change(text, Reg("No calls on Fridays."), lambda s, p, sch: asked.append(p) or same[len(asked) - 1])
    assert len(asked) == 2 and form["rules"][0]["replaces"] == "L1" and not bad                      # asked once, said again: that is what the owner means
    asked.clear()
    brief.read_change("No calls on Mondays either.", Reg("No calls on Fridays."), lambda s, p, sch: asked.append(p) or change("No calls on Fridays and Mondays.", "No calls on Mondays either."))
    assert len(asked) == 1
