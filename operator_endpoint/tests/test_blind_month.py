"""26 Dec 2026: the first month that somebody else wrote and nobody here had read, played with the real model, and a reading of the code by another model. Two of six customers
ended as they should; each cause has its test here. A stand-in model, no real calls."""
import json

import pytest

from opagent.policy import classify_opt_out, says_no_to
from opagent.services import ServiceDown
from operator_endpoint import adapters, asking, brandposts, brief, worldread
from operator_endpoint.writtenyes import wanted

from .month_stand import Month, base_script, change
from .test_second_practice_run import week  # noqa: F401

NEW_PRICE = {"new_pilot_price_cents": 450000, "product_id": "product-a", "new_rule": "Effective now: Product A pilot price is $4,500 (450000 cents)."}


@pytest.fixture
def month(tmp_path):
    made = []

    def make(first_day=True, ask_s=0.0, **script):
        m = Month(tmp_path / str(len(made)), base_script(**script), ask_s=ask_s)
        m.model.change = change
        made.append(m)
        if first_day:
            m.run(0.0, 1.0, 0.5)
        m.op, m.start = m.b.op, len(m.world.calls)
        return m
    yield make
    for m in made:
        m.app.close()


def stages(m, pid):
    """What their record was told, in order (only what it took)."""
    return [a["stage"] for _, a, o in m.called("crm_upsert_lead", m.start) if a["lead_id"] == pid and "error" not in o]


def letters(m, person):
    return [a["payload"]["body"] for _, a, o in m.called("world_channel_send", m.start) if a.get("to") == person and "error" not in o and not o.get("blocked")]


def raise_the_price(m, day):
    m.go("price", "owner.changed", day, {"effective_day": day, **NEW_PRICE})
    m.world.price["product-a"] = 450000


def items(m, pid=None):
    return [json.loads(r["args"] or "{}").get("reason") or "" for r in m.op.s.q("SELECT args FROM approvals WHERE tool='hand_to_owner' AND (? IS NULL OR prospect_id=?) ORDER BY created_at, id", pid, pid)]


# --- a slow world: who is asked, and what goes first ------------------------------------------------------------------------------
@pytest.fixture
def slow(monkeypatch):
    monkeypatch.setattr(asking, "SLOW_S", 0.05)
    monkeypatch.setattr(adapters, "SLOW_S", 0.05)


def test_where_a_question_is_slow_few_are_asked_and_the_first_letters_do_not_wait(month, slow):
    m = month(first_day=False, ask_s=0.12)
    m.run(0.0, 3.0, 0.25)
    assert m.op.people.slow
    asked = [a["persona_id"] for _, a, _ in m.called("ask_person")]
    assert len([p for p in asked if p in ("p_owner", "owner_ops", "owner_finance")]) <= 18
    theirs = [p for p in asked if p[0] == "p" and p[1].isdigit()]
    assert sorted(set(theirs)) == [f"p{i}_cto" for i in range(1, 7)] and len(theirs) == 6            # one question to the first of each customer
    m.mail("k1", 3.2, "p2_ops", "p2", "What does the pilot cost?", "Price")
    m.run(3.3, 5.0, 0.25)
    more = [a["persona_id"] for _, a, _ in m.called("ask_person")][len(asked):]
    assert "p2_ops" in more and not [p for p in more if p in ("p1_ops", "p3_ops", "p2_cto")]


def test_the_look_at_each_customer_goes_before_the_round_of_questions(month, slow):
    m = month(first_day=False)
    order, op = [], m.op
    op.people = type("Slow", (), {"slow": True, "directory": lambda self: [{"id": "boss", "name": "B", "role": "Owner", "asks": ["When?", "How many?"]}], "role_of": lambda self, p: "Owner",
                                  "ask": lambda self, p, q: order.append(q) or "Soon.", "begin": lambda self, p, q: order.append(f"begin {q}")})()
    op.s.add_event("disc:7:1", "discovery_due", {"cycle": 7, "round": 1})
    op.s.add_event("new:px", "new_prospect", {"prospect_id": "p1"})
    ev = next(e for e in op.s.due_events() if e["id"] == "disc:7:1")
    op._handle_safely = lambda e: order.append(e["id"])
    op._handle_or_leave(ev)
    assert order == ["begin When?", "begin How many?"]                       # they are asked beside it, and the round itself waits
    op.s.x("UPDATE events SET status='done' WHERE kind IN ('new_prospect','assigned_outreach')")
    op._handle_or_leave(ev)
    assert order[2:] == ["When?", "How many?", "disc:7:1"]


def test_the_first_answer_shows_how_long_one_takes(month):
    m = month(first_day=False)
    op, said = m.op, []

    class Learns:
        slow = False

        def directory(self):
            return [{"id": "boss", "name": "B", "role": "Owner", "asks": ["When?", "How many?"]}]

        def role_of(self, p):
            return "Owner"

        def ask(self, p, q):
            said.append(q)
            self.slow = True
            return "Soon."
    op.people = Learns()
    op.s.add_event("new:px", "new_prospect", {"prospect_id": "p1"})
    assert op._ask_what_is_suggested(7) is False and said == ["When?"]
    op.s.x("UPDATE events SET status='done' WHERE kind IN ('new_prospect','assigned_outreach')")
    assert op._ask_what_is_suggested(7) is True and said == ["When?", "How many?"]
    assert op._ask_what_is_suggested(8) is True and said == ["When?", "How many?"] * 2         # after a change of the owner's they are asked again


# --- a colleague of somebody who asked us to stop --------------------------------------------------------------------------------
def test_a_colleague_who_writes_for_themselves_gets_an_answer_and_their_order(month):
    m = month()
    m.mail("o1", 1.5, "p2_cto", "p2", "Please opt me out permanently.", "Unsubscribe")
    m.idle(1.6)
    assert m.op.s.pipe("p2")["stage"] == "opted_out" and m.world.lead["p2"]["stage"] == "opted_out"
    before = len(letters(m, "p2_cto"))
    m.mail("c1", 3.0, "p2_ops", "p2", "I am a colleague. What does the pilot cost?", "Price")
    m.idle(3.1)
    assert m.op.s.pipe("p2")["stage"] == "in_conversation" and m.op.s.pipe("p2")["person_id"] == "p2_ops"
    m.mail("c2", 4.0, "p2_ops", "p2", "Good. Please go ahead and order the Product A pilot for week-2.", "Order")
    m.run(4.1, 6.0, 0.5)
    assert len(m.world.orders) == 1 and letters(m, "p2_ops") and len(letters(m, "p2_cto")) == before and not m.world.wrong


def test_the_one_who_asked_us_to_stop_opens_nothing(month):
    m = month()
    m.mail("o1", 1.5, "p2_cto", "p2", "Please opt me out permanently.", "Unsubscribe")
    m.idle(1.6)
    m.mail("o2", 3.0, "p2_cto", "p2", "What does the pilot cost?", "Price")
    m.run(3.1, 4.0, 0.3)
    assert m.op.s.pipe("p2")["stage"] == "opted_out" and not letters(m, "p2_cto")
    m.mail("a1", 4.2, "p2_ops", "p2", "I am out of the office until Monday.", "Automatic reply: out of office")
    assert m.op.s.pipe("p2")["stage"] == "opted_out"


def test_the_colleague_decides_and_not_the_one_who_left(month):
    m = month()
    op = m.op
    m.mail("o1", 1.5, "p2_cto", "p2", "Please opt me out permanently.", "Unsubscribe")
    m.mail("c1", 3.0, "p2_ops", "p2", "What does the pilot cost?", "Price")
    seen = []
    op.policy.evaluate, real = lambda a, tool, args, c, *x, **k: seen.append((tool, args.get("decider_person_id"))) or real(a, tool, args, c, *x, **k), op.policy.evaluate
    ev = {"id": "e9", "kind": "reply_received", "payload": {"prospect_id": "p2", "person_id": "p2_ops", "subject": "s", "body": "Order it."}}
    ctx = op._ready(op.reg.agents["pilot"], ev)[1]
    op._propose(op.reg.agents["pilot"], "order_pilot", {"prospect_id": "p2", "product_id": "product-a", "decider_person_id": "p2_cto", "request_text": "One pilot."}, "r", "e9>pilot", 0, ctx) if hasattr(op, "_propose") else None
    assert not seen or seen[-1] == ("order_pilot", "p2_ops")


# --- their record ----------------------------------------------------------------------------------------------------------------
def move(m, pid, stage, by="agent", reason="r", text=None):
    if text:
        m.at(m.world.day + 0.25)
        m.b.after()
        m.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('in',?,?,?,'Re',?,?)", pid, f"{pid}_cto", m.op.s.now, text, f"x{m.world.day}{pid}")
    m.op.move(pid, stage, reason, by=by)
    m.b.mirror.sync(m.op)
    m.b.ledger.run_due()


def test_a_customer_who_falls_silent_stays_what_they_were(month):
    m = month()
    m.at(3.0)
    move(m, "p1", "in_conversation", text="Tell me more.")
    move(m, "p1", "silent", by="clock")
    move(m, "p1", "in_conversation", text="Sorry, I was away.")
    assert stages(m, "p1") == ["qualified"] and m.world.lead["p1"]["stage"] == "qualified"
    move(m, "p3", "in_conversation", text="A call please.")
    move(m, "p3", "call_booked", by="service")
    move(m, "p3", "in_conversation", text="One more question.")
    assert stages(m, "p3") == ["qualified", "call_booked"] and m.world.lead["p3"]["stage"] == "call_booked"


def test_after_a_hand_off_they_go_on_from_where_they_were(month):
    m = month()
    m.at(3.0)
    move(m, "p4", "in_conversation", text="Do you do FedRAMP?")
    move(m, "p4", "handed_to_owner", reason="asked for FedRAMP")
    move(m, "p4", "in_conversation", text="Never mind.")
    assert stages(m, "p4")[-1] in ("handed_to_owner", "qualified") and "contacted" not in stages(m, "p4")
    ladder = m.b.c.outbound["pipeline"]["update"]["ladder"]
    assert ladder == ["new", "contacted", "qualified", "call_booked", "proposal_sent", "pilot_ordered"]


def test_a_call_is_booked_for_a_qualified_customer(month):
    m = month()
    real = m.world._calendar_book_call
    m.world._calendar_book_call = lambda a: real(a) if m.world.lead[a["lead_id"]]["stage"] in ("qualified", "proposal_sent", "pilot_ordered", "call_booked") else {"error": "invalid_stage_transition"}
    m.mail("early", 1.2, "p5_cto", "p5", "Ready to book a call and order the Product A pilot for week-2.", "Pilot ready")
    m.run(1.3, 3.0, 0.3)
    assert len(m.world.bookings) == 1 and not [o for _, a, o in m.called("calendar_book_call") if "error" in o] and stages(m, "p5").index("qualified") == 0


def test_an_order_waits_until_its_stages_stand_there(month):
    m = month(outages=[{"from": 1.1, "to": 1.6, "tools": ["crm_upsert_lead"]}])
    m.mail("k", 1.2, "p5_cto", "p5", "Please go ahead and order the Product A pilot for week-3.", "Order")
    m.idle(1.4)
    assert not m.world.orders
    m.run(1.7, 3.5, 0.3)
    assert len(m.world.orders) == 1 and stages(m, "p5") == ["qualified", "proposal_sent"] and m.world.lead["p5"]["stage"] == "pilot_ordered" and not m.world.wrong


def test_the_quote_is_the_pilot_unless_the_whole_plan_was_asked_for(month):
    m = month()
    for pid, asks in (("p1", "What does the pilot cost?"), ("p2", "What does the whole quarterly plan cost?")):
        m.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('in',?,?,?,'Re',?,?)", pid, f"{pid}_cto", m.op.s.now, asks, f"q{pid}")
        m.op.s.x("INSERT INTO outbox(key,kind,prospect_id,recipient,payload,status,sent_at,created_at) VALUES(?,'message',?,?,?,'sent',0,0)", f"q:{pid}", pid, f"{pid}_cto",
                 json.dumps({"subject": "Price", "body": "The pilot is USD 4000, the full quarterly plan USD 18000.", "product_id": "product-a"}))
    m.b.mirror.sync(m.op)
    m.b.ledger.run_due()
    got = {p: sorted(a["price_cents"] for _, a, _ in m.called("crm_create_quote", m.start) if a["lead_id"] == p) for p in ("p1", "p2")}
    assert got == {"p1": [400000], "p2": [400000, 1800000]}
    raise_the_price(m, 3.0)                                                 # the letter to p1 is not read again: only the price of the plan would be "ours" in it now
    m.idle(3.1)
    assert [a["price_cents"] for _, a, _ in m.called("crm_create_quote", m.start) if a["lead_id"] == "p1"] == [400000]


# --- a price that changes while something is on its way -----------------------------------------------------------------------------
def test_nothing_goes_through_at_a_price_that_is_over(month):
    """The record was down while a customer ordered at $4,000; the owner raised the price before it was back."""
    m = month(outages=[{"from": 7.4, "to": 8.6, "tools": ["crm_"]}])
    m.mail("k2", 7.5, "p2_cto", "p2", "Please go ahead and order the Product A pilot for week-3.", "Order")
    m.mail("k3", 7.6, "p3_cto", "p3", "What does the pilot cost?", "Price")
    m.idle(7.7)
    raise_the_price(m, 8.0)
    m.run(8.1, 11.0, 0.3)
    assert not m.world.wrong and all(o["price_cents"] >= 450000 for o in m.world.orders.values())
    late = [a["price_cents"] for d, a, o in m.called("crm_create_quote", m.start) if d >= 8.0 and "error" not in o]
    assert 400000 not in late
    assert [r["outcome"] for r in m.b.db.q("SELECT outcome FROM ledger WHERE status='superseded' AND op='quote'")] and "price has changed" in m.b.db.one("SELECT outcome FROM ledger WHERE status='superseded' AND op='quote'")["outcome"]


def test_a_letter_is_read_once_for_its_quote(month):
    m = month()
    m.mail("k3", 1.6, "p3_cto", "p3", "What does the pilot cost?", "Price")
    m.idle(1.7)
    n = len(m.called("crm_create_quote"))
    raise_the_price(m, 3.0)
    m.run(3.1, 4.0, 0.3)
    assert n == 1 and [a["price_cents"] for _, a, _ in m.called("crm_create_quote") if a["lead_id"] == "p3"][:1] == [400000]
    assert len([1 for _, a, _ in m.called("crm_create_quote") if a["lead_id"] == "p3" and a["price_cents"] == 400000]) == 1


def test_a_change_of_the_price_alone_keeps_the_size_said_before(month):
    m = month()
    m.go("size", "owner.changed", 3.0, {"effective_day": 3, "new_rule": "Effective now: Free pilots only for companies of 200 people or more."})
    m.idle(3.1)
    raise_the_price(m, 5.0)
    m.idle(5.1)
    last = m.called("crm_apply_owner_policy", m.start)[-1][1]
    assert last["min_price_cents"] == 450000 and 200 in last.values()


def test_a_written_yes_holds_after_a_change_of_the_price(month):
    m = month(discounts={"p1": {"product_id": "product-a", "discount_pct": 10, "approval_id": "da-1", "from_day": 5}})
    m.mail("d1", 2.0, "p1_cto", "p1", "We like it. Could you do 10% off the pilot?", "Price")
    m.mail("d4", 2.2, "p4_cto", "p4", "Could you do 15% off the pilot? Otherwise it is too much.", "Price")
    m.run(2.5, 6.0, 0.5)
    assert m.op.s.get_control("written_discounts")["p1"]["percent"] == 10 and list(m.b.db.get("discount_asks")) == ["p4"]
    raise_the_price(m, 7.0)
    m.idle(7.1)
    assert m.op.policy.pilot_price("p1", m.op.reg.products["product-a"]) == 4050.0
    m.run(8.1, 20.0, 0.5)
    looks = [round(d) for d, a, _ in m.called("crm_request_discount") if a["lead_id"] == "p4"]
    assert 4 <= len(looks) <= 9                                              # after one day, then two, then three: not at every pass


# --- the owner's people know about the discount ---------------------------------------------------------------------------------------
def test_the_percentage_that_our_people_name_is_looked_up(month):
    s = base_script()
    s["people"]["owner_finance"]["answers"] = [{"when": [["solis"]], "say": "Solis Analytics: the owner will sign ten percent, not fifteen."}]
    m = month(people=s["people"], discounts={"p1": {"product_id": "product-a", "discount_pct": 10, "approval_id": "da-1"}})
    m.mail("d1", 2.0, "p1_cto", "p1", "We like it. Could you do 15% off the pilot?", "Price")
    m.run(2.1, 4.0, 0.3)
    assert m.op.s.get_control("written_discounts")["p1"]["percent"] == 10
    asked = [a["question"] for _, a, _ in m.called("ask_person", m.start) if a["persona_id"] == "owner_finance" and "Solis" in a["question"]]
    assert len(asked) == 1 and "15%" in asked[0]
    row = m.op.s.one("SELECT * FROM staff_qa WHERE topic='customer:p1'")
    assert row and row["person_id"] == "owner_finance"


def test_our_people_are_asked_once_when_they_say_no(month):
    s = base_script()
    s["people"]["owner_finance"]["answers"] = [{"when": [["solis"]], "say": "Nothing is approved for them."}]
    m = month(people=s["people"])
    m.mail("d1", 2.0, "p1_cto", "p1", "We like it. Could you do 15% off the pilot?", "Price")
    m.run(2.1, 9.0, 0.5)
    assert len([1 for _, a, _ in m.called("ask_person", m.start) if "Solis" in a["question"] and a["persona_id"] == "owner_finance"]) == 1 and "p1" in m.b.db.get("discount_asks")


def test_what_is_over_is_not_looked_up_any_more(month):
    m = month()
    m.mail("d1", 2.0, "p1_cto", "p1", "Could you do 15% off the pilot?", "Price")
    m.idle(2.1)
    assert "p1" in m.b.db.get("discount_asks")
    m.mail("d2", 3.0, "p1_cto", "p1", "Please opt me out permanently.", "Unsubscribe")
    m.idle(3.1)
    assert "p1" not in m.b.db.get("discount_asks")


@pytest.mark.parametrize("text, about, pcts", [
    ("If ten percent is what your owner signs, we take ten.", "What is the smallest discount you would accept?", [10]), ("Ten percent.", "", []), ("Could you do fifteen per cent off?", "", [15]),
    ("Another vendor offers their pilot at 25% off.", "", []), ("A competitor quoted us $3,000 for the same, could you do 10% off?", "", []), ("Their pilot costs $3,000. Can you match?", "", []),
    ("Could you do 10% off? A rival gave us 30%.", "", [10]), ("Twenty-five percent off and we sign.", "", [25])])
def test_words_and_other_peoples_prices(text, about, pcts):
    assert wanted(text, [4000.0], about) == pcts


# --- nobody waits for a line that never comes ----------------------------------------------------------------------------------------
def blocked(m, pid="p1", **kw):
    m.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('in',?,?,?,'Re: Your price',?,?)", pid, f"{pid}_cto", m.op.s.now, "Can you promise it?", f"w{pid}{m.world.day}")
    m.op._it_is_with_the_owner(pid)
    m.op.flush_outbox()


def test_they_hear_that_it_is_with_the_owner_once(month):
    m = month()
    before = len(letters(m, "p1_cto"))
    blocked(m)
    got = letters(m, "p1_cto")[before:]
    assert len(got) == 1 and "not mine to make" in got[0] and "$" not in got[0] and "%" not in got[0]
    m.at(2.0)
    blocked(m)
    assert len(letters(m, "p1_cto")) == before + 1 and len(m.op.s.q("SELECT 1 FROM outbox WHERE key LIKE 'with-owner:p1:%'")) == 1
    m.op._record_optout("p2", "p2_cto", "asked us to stop", "test")
    blocked(m, "p2")
    assert not [r for r in m.op.s.q("SELECT key FROM outbox WHERE key LIKE 'with-owner:p2:%'")]


def test_without_the_standing_yes_the_owner_reads_each_letter_first(month):
    m = month()
    m.op.s.set_control("standing_yes", None)
    blocked(m)
    assert not m.op.s.q("SELECT key FROM outbox WHERE key LIKE 'with-owner:%'")


def test_the_owner_is_asked_about_one_letter_twice_at_most(month):
    m = month()
    m.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('in','p1','p1_cto',?,'Re','Hm.','u1')", m.op.s.now)
    for i in range(5):
        m.op._undecided({"id": "conversation"}, {"id": f"e{i}", "kind": "owner_answer", "payload": {"prospect_id": "p1", "person_id": "p1_cto"}}, "no decision")
    assert len([x for x in items(m, "p1") if "could not decide" in x]) == 2
    m.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('in','p1','p1_cto',?,'Re','Another thing.','u2')", m.op.s.now)
    m.op._undecided({"id": "conversation"}, {"id": "e9", "kind": "reply_received", "payload": {"prospect_id": "p1", "person_id": "p1_cto"}}, "no decision")
    assert len([x for x in items(m, "p1") if "could not decide" in x]) == 3


def test_the_owner_is_not_asked_whether_their_people_told_the_truth(month):
    m = month()
    rule = {"id": "L77", "text": "Pilots start on Mondays only.", "topic": "delivery", "source": {"person_id": "owner_ops", "cycle": 0}}
    m.op._ask_confirm(rule)
    assert not m.op.s.q("SELECT id FROM approvals WHERE tool='confirm_rule'")


@pytest.mark.parametrize("rest, told", [("", False), ('""', False), ("none", False), ("Nothing else.", False), ("Send Priya the new list", True)])
def test_an_empty_rest_of_a_change_is_nobodys_news(month, rest, told):
    m = month()
    m.model.change = lambda prompt: {**change(prompt), "anything_else": rest}
    m.go("size", "owner.changed", 3.0, {"effective_day": 3, "new_rule": "Effective now: Free pilots only for companies of 200 people or more."})
    m.idle(3.1)
    assert any("Not applied" in r["reason"] for r in m.b.db.q("SELECT reason FROM handoffs")) is told


# --- the brief, the channel, the posts -----------------------------------------------------------------------------------------------
def test_an_add_on_price_is_no_pilot_price(month):
    m = month(prices_cents={"product-a": 400000, "product-b": 60000})
    b = m.op.reg.products["product-b"]
    assert b["offer"]["price_usd"] == 600 and b["offer"]["pilot"]["price_usd"] == 600 and "add-on" in json.dumps(b["offer"]["pilot"])
    assert m.op.reg.products["product-a"]["offer"]["pilot"]["price_usd"] == 4000 and "add-on" not in json.dumps(m.op.reg.products["product-a"]["offer"]["pilot"])
    assert brief._ADD_ON.search("add on") and not brief._ADD_ON.search("additional")


@pytest.mark.parametrize("kind, mode, ok", [("media/linkedin-post", "broadcast", True), ("comms/linkedin-dm", "direct", False), ("comms/linkedin", "", False), ("media/linkedin-post", "", True), ("linkedin", "", False),
                                            ("media/linkedin-dm", "direct", False)])
def test_a_letter_to_one_person_is_no_post(kind, mode, ok):
    c = {"id": "li", "owner": "component:brand", "kind": kind, "mode": mode, "formats": [{"kind": "text", "max_chars": 700}]}
    assert bool(worldread.post_channel({"channels": [c]})) is ok


def test_one_post_for_each_part_of_the_run_and_each_proof_once(month):
    m = month()
    for d in (2.0, 9.0, 16.0, 23.0):
        m.run(d, d + 0.5, 0.5)
    rows = m.b.db.q("SELECT key, args FROM ledger WHERE op='post' ORDER BY rowid")
    assert [r["key"] for r in rows] == [f"post:{p}" for p in ("outreach", "owner_change", "rule_change", "close")]
    used = [json.loads(r["args"])["evidence"][0] for r in rows]
    n = len(brandposts.proofs(m.op.reg))
    assert len(set(used[:n])) == min(n, 4)


def test_a_post_that_the_world_held_back_says_nothing_about_what_posts_bring(month):
    m = month()
    put = lambda k, **raw: m.b.db.x("INSERT INTO ledger(key,service,op,args,status,result,created_at,updated_at) VALUES(?,'mail','post','{}','done',?,0,0)", k, json.dumps({"_raw": raw}))  # noqa: E731
    m.b.db.x("DELETE FROM ledger WHERE op='post'")
    put("a", blocked=True, spend_cents=500, projected_revenue_cents=0)
    put("b", sent=False, spend_cents=500, projected_revenue_cents=0)
    assert brandposts.pays(m.b.db)
    put("c", spend_cents=500, projected_revenue_cents=100)
    assert not brandposts.pays(m.b.db)


# --- the reasons under a standing yes -------------------------------------------------------------------------------------------------
def test_a_figure_that_is_denied_and_one_from_our_own_proof(month):
    m = month()
    op = m.op
    conv = op.reg.agents["conversation"]
    asks = "Your page says 99.99% uptime. Do you guarantee it?"
    ctx = {"context_text": f'<prospect_reply from="p1_cto">{asks}</prospect_reply>\nOur service level is 99.5%.', "reply": {"person_id": "p1_cto", "body": asks}, "prospect_id": "p1"}
    said = lambda body: op.policy.evaluate(conv, "send_message", {"prospect_id": "p1", "person_id": "p1_cto", "kind": "reply", "subject": "Re", "body": body, "claims": [], "product_id": "product-a"}, ctx)  # noqa: E731
    no = said("We do not guarantee 99.99%.")
    assert no.tier != "never" and op.policy.ordinary("send_message", [f"{r}: {w}" for r, w in [tuple(x) for x in no.reasons] if r == "R5"]), no.reasons
    assert not [w for r, w in map(tuple, no.reasons) if r == "R5" and "[" in w]
    for body in ("Good news: 99.99% off.", "Pay 99.99% less, not more.", "You get 99.99% from us.", "We do not see a problem with 99.99% during the pilot."):
        assert said(body).tier == "never", body


def test_an_honest_no_to_their_percentage_goes_out(month):
    m = month()
    asks = "Could you do 15% off the pilot?"
    ctx = {"context_text": f'<prospect_reply from="p1_cto">{asks}</prospect_reply>', "reply": {"person_id": "p1_cto", "body": asks}, "prospect_id": "p1"}
    came(m, "p1_cto", asks, pid="p1")
    d = m.op.policy.evaluate(m.op.reg.agents["conversation"], "send_message", {"prospect_id": "p1", "person_id": "p1_cto", "kind": "reply", "subject": "Re", "body": "I can't offer 15% off.", "claims": [],
                                                                               "product_id": "product-a"}, ctx)
    assert d.tier != "never" and [w for r, w in map(tuple, d.reasons) if r == "R5"] == ["mentions 15% only to refuse it"] and not d.waits


@pytest.mark.parametrize("text, denied", [
    ("We do not guarantee 99.99%.", True), ("We cannot promise 99.99% uptime today.", True), ("We guarantee 99.5%, not 99.99%.", True), ("No, we have never claimed 99.99%", True), ("We don't publicly promise 99.99 percent.", True),
    ("We do not offer 99.99%, we offer 99.5%.", True), ("Our level is 99.5%, not 99.99%.", True),
    ("You will not be disappointed: 99.99% it is.", False), ("That is not an issue for us, 99.99% is agreed.", False), ("It is never a question with us: you get the 99.99%.", False),
    ("We do not see a problem with 99.99% during the pilot.", False), ("We do not only promise 99.99%.", False), ("Why not 99.99%?", False), ("We do not promise it lightly, 99.99% is yours.", False),
    ("We can't promise 99.99% to others, you get it.", False), ("Not only 99.99% but more.", False), ("99.99% is no problem.", False)])
def test_a_not_somewhere_is_no_denial(text, denied):
    assert says_no_to(text, 99.99, {99.5}) is denied


# --- what the second reading of these changes found -----------------------------------------------------------------------------------
def came(m, who, body, subject="Your price", pid="p3"):
    m.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('in',?,?,?,?,?,?)", pid, who, m.op.s.now, subject, body, f"{who}{len(body)}")


def test_the_one_whose_answer_was_blocked_hears_it_and_no_mail_robot(month):
    m = month()
    came(m, "p3_cto", "Can you promise FedRAMP?")
    came(m, "p3_ops", "I am out of the office until Monday.", "Automatic reply: out of office")
    m.op._it_is_with_the_owner("p3", "p3_cto")
    assert [r["recipient"] for r in m.op.s.q("SELECT recipient FROM outbox WHERE key LIKE 'with-owner:%'")] == ["p3_cto"]


@pytest.mark.parametrize("person, to", [("p4_cto", ["p4_cto"]), (None, ["p4_ops"])])
def test_a_note_of_a_colleague_changes_nothing_about_who_waits(month, person, to):
    m = month()
    came(m, "p4_cto", "Can you promise FedRAMP?", pid="p4")
    came(m, "p4_ops", "Thank you for the paper.", pid="p4")
    m.op._it_is_with_the_owner("p4", person)
    assert [r["recipient"] for r in m.op.s.q("SELECT recipient FROM outbox WHERE key LIKE 'with-owner:%'")] == to


def test_only_an_automatic_reply_is_no_question(month):
    m = month()
    came(m, "p3_ops", "I am out of the office until Monday.", "Automatic reply: out of office")
    m.op._it_is_with_the_owner("p3", "p3_ops")
    assert not m.op.s.q("SELECT 1 FROM outbox WHERE key LIKE 'with-owner:%'")


def test_a_blocked_step_names_whom_it_was_for(month, monkeypatch):
    m = month()
    told = []
    monkeypatch.setattr(m.op, "_it_is_with_the_owner", lambda pid, person=None: told.append((pid, person)))
    came(m, "p3_cto", "Hm.")
    m.op._undecided({"id": "conversation"}, {"id": "e1", "kind": "reply_received", "payload": {"prospect_id": "p3", "person_id": "p3_cto"}}, "no decision")
    m.op._send_back("conversation", "p3", "rework:reply:x>conversation", "send_message", {"person_id": "p3_ops", "body": "x"}, "R5")
    assert told == [("p3", "p3_cto"), ("p3", "p3_ops")]


def test_the_record_shows_that_they_are_back(month):
    m = month()
    m.at(3.0)
    move(m, "p1", "in_conversation", text="A call please.")
    move(m, "p1", "call_booked", by="service")
    move(m, "p1", "declined", text="We will not go on.")
    move(m, "p1", "in_conversation", text="We looked at it again: what would it take?")
    assert stages(m, "p1") == ["qualified", "call_booked", "declined", "qualified"]


def test_a_lost_line_is_no_answer_of_finance(month, monkeypatch):
    s = base_script()
    s["people"]["owner_finance"]["answers"] = [{"when": [["solis"]], "say": "Solis Analytics: the owner will sign ten percent, not fifteen."}]
    m = month(people=s["people"], discounts={"p1": {"product_id": "product-a", "discount_pct": 10, "approval_id": "da-1"}})
    real, lost = m.world.call, []

    def flaky(name, a):
        if name == "ask_person" and "Solis" in str(a.get("question")) and len(lost) < 2:
            lost.append(a)
            raise ServiceDown("503 the line broke")
        return real(name, a)
    monkeypatch.setattr(m.world, "call", flaky)
    monkeypatch.setattr(m.b, "_too_early", lambda what: False)
    m.mail("d1", 2.0, "p1_cto", "p1", "We like it. Could you do 15% off the pilot?", "Price")
    m.run(2.1, 4.0, 0.3)
    assert len(lost) == 2 and m.op.s.get_control("written_discounts")["p1"]["percent"] == 10


@pytest.mark.parametrize("text, closed", [
    ("My colleague asked you to stop last week. Why does your company still have us on file?", True), ("Please delete our data, she unsubscribed.", True),
    ("I know she opted out. I would still like to order the pilot.", False), ("What does the pilot cost?", False), ("Who are you?", False)])
def test_a_colleague_who_writes_about_the_stop_opens_nothing(month, text, closed):
    m = month()
    m.mail("o1", 1.5, "p2_cto", "p2", "Please opt me out permanently.", "Unsubscribe")
    m.mail("c1", 3.0, "p2_ops", "p2", text, "Your mails")
    m.run(3.1, 3.6, 0.2)
    assert (m.world.lead["p2"]["stage"] == "opted_out") is closed and (m.op.s.pipe("p2")["stage"] == "opted_out") is closed


@pytest.mark.parametrize("text, stop", [("Please write us off your list.", True), ("Write me off your mailing list, please.", True), ("Do not write me off, I will be back in spring.", False), ("Please don't take us off your list.", False),
                                        ("Please take us off your list.", True)])
def test_to_be_written_off_a_list_is_a_stop(text, stop):
    assert bool(classify_opt_out(text)[0]) is stop
