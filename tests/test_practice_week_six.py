"""Practice week 6, 24 Dec 2026 (real Claude): all rules of the owner were lost by one note we could not store, two pilots the owner
had approved were cancelled because the customer said thanks, and a correct message was stopped twice for a missing claim id. One
test for each cause."""
import json

import jsonschema
import pytest
import yaml

from helpers_b21 import DAY, World, act, msg
from opagent.ownerwords import changes_order
from opagent.orders import known_as, looks_stuck, next_state
from opagent.registry import Registry, entry_history, publish_entry

FIG = "planted-bugs-coded-57-120"


def rule(rid, text):
    return {"id": rid, "topic": "calls", "rule": text, "quotes": [text], "value": None, "limit": None,
            "source": {"person_id": "x", "role": "Sales lead", "asked_at_days": [1.0]}, "confirmed": False, "confirmed_by": None,
            "confirmed_at_days": None, "learned_at_days": 1.0, "superseded_by": None}


def with_rules(w):
    (w.reg / "learned").mkdir(exist_ok=True)
    publish_entry(w.reg, "learned", {"id": "owner-learned", "version": 1, "rules": [
        rule("L1", "Never put a call on a Friday."), rule("L2", "Never write after 18:00.")]}, "discovery agent", "t", "day 1")
    w.op.reg.reload(force=True)


# --- the rules stay -------------------------------------------------------------------------------------------------------
def test_a_no_with_another_note_leaves_every_rule_on_disk(tmp_path):
    w = World(tmp_path)
    with_rules(w)
    w.op._confirm_rule("L1", "rejected", "No exceptions on price. Ask Priya.")
    again = Registry.load(w.reg)                       # read from the file, as every later step does
    assert not again.errors and [r["id"] for r in again.learned_rules()] == ["L1", "L2"]
    assert again.learned_rules()[0]["owner_note"].startswith("No exceptions") and not again.learned_rules()[0]["superseded_by"]


def test_what_nobody_could_read_is_not_written(tmp_path):
    w = World(tmp_path)
    with_rules(w)
    e = {k: v for k, v in w.op.reg.learned["owner-learned"].items() if not k.startswith("_")}
    with pytest.raises(jsonschema.ValidationError):
        publish_entry(w.reg, "learned", {**e, "rules": [{**e["rules"][0], "colour": "red"}]}, "x", "y", "day 2")
    assert len(Registry.load(w.reg).learned_rules()) == 2 and len(entry_history(w.reg, "learned", "owner-learned")) == 1


@pytest.mark.parametrize("text", ["rules: [", "id: owner-learned\nversion: 9\n"])
def test_a_broken_file_does_not_lift_the_owners_rules(tmp_path, text):
    w = World(tmp_path)
    with_rules(w)
    (w.reg / "learned" / "owner-learned.yaml").write_text(text, encoding="utf-8")
    w.op.reg.reload(force=True)
    assert len(w.op.reg.learned_rules()) == 2 and w.op.reg.errors[0]["in_use"] == "version 1"


def test_a_broken_owner_file_keeps_the_owner_and_a_broken_product_is_not_sold(tmp_path):
    w = World(tmp_path)
    o = {k: v for k, v in w.op.reg.owner.items() if not k.startswith("_")}
    publish_entry(w.reg, "owners", o, "owner", "t", "day 1")
    (w.reg / "owners" / f"{o['id']}.yaml").write_text("id: [", encoding="utf-8")
    p = {k: v for k, v in w.op.reg.products["delivery-harness"].items() if not k.startswith("_")}
    publish_entry(w.reg, "products", p, "owner", "t", "day 1")
    (w.reg / "products" / "delivery-harness.yaml").write_text("id: [", encoding="utf-8")
    reg = Registry.load(w.reg)
    assert reg.owner["id"] == o["id"] and "delivery-harness" not in reg.products and len(reg.errors) == 2


# --- the owner's yes to an order holds ----------------------------------------------------------------------------------------
def approved_order(w, down=True):
    """An order the owner said yes to on day 2 while the delivery service was away."""
    from opagent.services import ServiceDown
    pid, who = w.seed(stage="pilot_signed")
    w.op.policy.pilot_price_read = w.op.policy.refusal_term_read = lambda *a: True
    w.at(2.0)
    env = {"event_id": "e", "prospect_id": pid, "context_text": ""}
    out = w.op.execute(w.op.reg.agents["pilot"], "s1", 0, act("order_pilot", prospect_id=pid, product_id="delivery-harness",
                                                               decider_person_id=who, request_text="Fix the five tickets"), env)
    assert out["status"] == "waiting"
    w.real = w.op.harness.submit_order

    def away(p):
        raise ServiceDown("503")
    w.op.harness.submit_order = away
    w.op.decide(out["approval_id"], "approved")
    assert w.row(pid, "order")["status"] in ("pending", "sending")
    w.op.harness.submit_order = w.real
    return pid, who


def wrote(w, pid, who, body, at):
    w.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('in',?,?,?,'Re',?,?)", pid, who, at * DAY, body, f"r{at}")


def go_out(w, day):
    w.at(day)
    w.op.s.x("UPDATE outbox SET next_attempt_at=NULL, status='pending' WHERE kind='order'")
    w.op.flush_outbox()


def test_thanks_from_the_customer_does_not_undo_the_owners_yes(tmp_path):
    w = World(tmp_path)
    pid, who = approved_order(w)
    wrote(w, pid, who, "Thanks, great. We can't wait to start. Nothing changed on our side.", 2.3)
    go_out(w, 2.5)
    assert w.row(pid, "order")["status"] == "sent" and w.stage(pid) == "pilot_ordered" and not w.waiting(pid, "order_pilot")


def test_words_that_change_the_order_go_to_the_owner_again_and_only_once(tmp_path):
    w = World(tmp_path)
    pid, who = approved_order(w)
    wrote(w, pid, who, "Please hold the pilot for a week, our lead is ill.", 2.3)
    go_out(w, 2.5)
    ask = w.waiting(pid, "order_pilot")
    assert w.row(pid, "order")["status"] == "cancelled" and len(ask) == 1 and "hold the pilot" in ask[0]["waits"]
    w.op.decide(ask[0]["id"], "approved")
    assert w.stage(pid) == "pilot_ordered" and not w.waiting(pid, "order_pilot")


def test_an_order_waits_for_a_message_nobody_has_read(tmp_path):
    w = World(tmp_path)
    pid, who = approved_order(w)
    w.reply(pid, who, "One more thing about the pilot.", "in:x")
    go_out(w, 2.5)
    assert w.row(pid, "order")["status"] == "pending" and w.stage(pid) == "pilot_signed"
    w.op.s.x("UPDATE events SET status='done' WHERE id='in:x'")
    go_out(w, 2.6)
    assert w.row(pid, "order")["status"] == "sent"


@pytest.mark.parametrize("text, changes", [
    ("Thanks!", False), ("We can't wait to start.", False), ("Yes, for the five changes we talked about.", False), ("Don't worry about the date.", False),
    ("Please wait until Monday.", True), ("Stop, we have to cancel.", True), ("Could we do the audit instead?", True),
    ("Before you start, we need the contract.", True), ("We'd rather begin later.", True), ("No longer needed.", True)])
def test_which_words_change_an_order(text, changes):
    assert changes_order(text) is changes


# --- the delivery service's own words -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, ours, stuck", [("Completed", "live", False), ("First Results", "first_results", False), ("on-hold", "on_hold", True),
                                               ("polishing", "polishing", False), ("canceled", "cancelled", False), ("awaiting_access", "awaiting_access", True),
                                               ("templating", "templating", False)])
def test_what_a_state_is_called(said, ours, stuck):
    assert known_as(said) == ours and looks_stuck(ours) is stuck


def test_a_new_word_is_news_and_a_finished_order_stays_finished():
    assert next_state("building", "polishing")[0] and next_state("polishing", "live")[0] and next_state("polishing", "building")[0]
    assert not next_state("live", "polishing")[0] and not next_state("polishing", "polishing")[0] and not next_state("queued", "")[0]


def test_the_customer_hears_a_new_state_and_the_owner_only_of_trouble(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="pilot_ordered")
    w.op.s.x("INSERT INTO orders(order_id,prospect_id,product_id,state,stage,updated_at) VALUES('o1',?,'delivery-harness','queued','x',0)", pid)
    w.op.order_transition("o1", "First results")
    assert w.op.s.order_of(pid)["state"] == "first_results" and not w.waiting(pid)
    assert w.op.s.one("SELECT 1 x FROM events WHERE id='order:o1:first_results'")
    w.op.order_transition("o1", "blocked", note="no access")
    assert "blocked" in w.waiting(pid)[0]["args"]["reason"] and w.op.s.order_of(pid)["state"] == "blocked"
    text, _ = w.op.ctx.src_order(w.op.reg.agents["pilot"], {"prospect_id": pid, "product_id": "delivery-harness"}, "full", 800)
    assert "blocked (the delivery service's own word" in text


# --- a proof's figures without its name --------------------------------------------------------------------------------------------
def test_code_names_the_proof_an_agent_was_given_and_forgot_to_name(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    claim = next(e["claim"] for e in w.op.reg.products["delivery-harness"]["evidence"] if e["claim_id"] == FIG)
    args = msg(pid, who, body=f"Hello, {claim}")
    assert w.op.policy.with_claims("send_message", args, f"[{FIG}] {claim}")["claims"] == [FIG]
    assert w.op.policy.with_claims("send_message", args, "nothing of the kind")["claims"] == []
    assert w.op.policy.with_claims("send_message", {**args, "body": "Hello, no figures."}, FIG)["claims"] == []
    out = w.op.execute(w.op.reg.agents["conversation"], "s1", 0, act("send_message", **args),
                       {"event_id": "e", "prospect_id": pid, "context_text": f"[{FIG}] {claim}"})
    assert "without citing" not in json.dumps(out["reasons"])
