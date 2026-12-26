"""Defects the tough practice market (market/tough/tough-1.yaml, sim/tough.py) found on 23 December."""
import copy
import pytest

from helpers_b21 import DAY, World, act
from opagent.policy import away_notice, classify_opt_out
from opagent.services import Outages

AWAY = "Automatic reply: I'm on leave this week and will read this when I get back next week.\nPlease hold any follow-ups."


def msg(pid, who, body="Hello, here is our answer.", kind="reply"):
    return {"prospect_id": pid, "person_id": who, "kind": kind, "subject": "Re: your question", "body": body, "claims": []}


# --- an automatic away notice is not an answer ------------------------------------------------------------------------
@pytest.mark.parametrize("subject,body,is_notice", [
    ("Re: x", AWAY, True), ("Automatic reply: Your backlog", "I am away until Monday.", True),
    ("Out of office: Your backlog", "Back on the 4th.", True), ("Re: x", "Auto-reply\nI am away.", True),
    ("Re: x", "This is an automated response. I am away.", True),
    ("Re: x", "I'm out of the office this week, but yes, what does it cost?", False),
    ("Re: x", "Do you handle automatic replies in our app?", False),
    ("Re: x", "Thanks, sounds good.\n\n> Automatic reply: I am away", False), ("Re: x", "", False)])
def test_only_a_machines_notice_counts_as_one(subject, body, is_notice):
    assert away_notice(subject, body) is is_notice


def test_an_away_notice_does_not_end_the_follow_ups_but_makes_them_wait_a_week(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="contacted", last_contact_at=1.0 * DAY, next_followup_at=4.0 * DAY)
    w.reply(pid, who, AWAY)
    w.go(1.2)
    p = w.op.s.pipe(pid)
    assert p["stage"] == "contacted" and p["next_followup_at"] >= 8.0 * DAY
    for day, step, n in ((5.0, "early", 0), (8.5, "later", 1)):
        w.at(day)
        w.op.perform("outreach", step, 0, "send_message", msg(pid, who, kind="followup"))
        assert len(w.inbox.to(who)) == n, day


def test_a_real_reply_after_the_notice_still_ends_the_follow_ups(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="contacted", last_contact_at=1.0 * DAY, next_followup_at=4.0 * DAY)
    w.reply(pid, who, AWAY)
    w.go(1.2)
    w.reply(pid, who, "I'm back. Which languages do you support?")
    w.go(2.0)
    assert w.stage(pid) != "contacted" and w.op.policy.has_replied(pid, who)


def test_a_stop_request_inside_an_away_notice_still_counts(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="contacted", last_contact_at=1.0 * DAY)
    w.reply(pid, who, "Automatic reply: I have left the company. Please stop contacting me.")
    w.go(1.2)
    assert w.stage(pid) == "opted_out"


# --- nobody gets the same text twice --------------------------------------------------------------------------------
def test_the_same_text_never_goes_to_the_same_person_twice(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    for step in ("s1", "s2"):
        w.op.perform("conversation", step, 0, "send_message", msg(pid, who), {"approved": True, "waits": []})
        w.op.flush_outbox()
        w.approve_all(tools={"send_message"})
        w.op.tick()
    assert len(w.inbox.to(who)) == 1


def test_a_blocked_repeat_goes_back_to_the_agent_and_then_to_the_owner(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("send_message", **msg("p01", w.who))])
    pid, w.who = w.seed(stage="in_conversation")
    for day, text in ((1.2, "What does it cost?"), (3.0, "You did not answer me. What does it cost?")):
        w.reply(pid, w.who, text)
        for k in range(4):
            w.go(day + 0.1 * k)
            w.approve_all(tools={"send_message"})
    assert len(w.inbox.to(w.who)) == 1
    assert w.waiting(pid, "hand_to_owner")


def test_another_person_may_get_the_same_text(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    other = list(w.op.dir.get(pid))[1]
    for x in (who, other):
        w.op.perform("conversation", f"s-{x}", 0, "send_message", msg(pid, x), {"approved": True, "waits": []})
        w.approve_all(tools={"send_message"})
        w.op.tick()
    assert len(w.inbox.to(who)) == 1 and len(w.inbox.to(other)) == 1


# --- what the agents get to read ------------------------------------------------------------------------------------
def test_nothing_an_agent_reads_about_the_offer_is_cut_and_it_says_what_the_customer_gets(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    for aid, kind in (("conversation", "reply_received"), ("pilot", "pilot_signed")):
        a = w.op.reg.agents[aid]
        text, manifest = w.op.ctx.build(a, w.op._env(a, {"id": "e", "kind": kind, "payload": {
            "prospect_id": pid, "person_id": who, "body": "What would the audit look like?"}}))
        assert not [m["source"] for m in manifest if m.get("cut")], aid
        assert "each marked ready for an automated build, needs a spec, or not a fit" in " ".join(text.split()), aid


def test_the_agent_sees_what_is_written_but_not_sent_yet(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    args = msg(pid, who, "No discount on the pilot. What is waiting in your backlog?")
    w.op._ask_approval("s1#0", "s1", 0, "conversation", "send_message", args, [])
    a = w.op.reg.agents["conversation"]
    env = w.op._env(a, {"id": "e", "kind": "reply_received", "payload": {"prospect_id": pid, "person_id": who, "body": "And?"}})
    thread, _ = w.op.ctx.src_thread(a, env, "last_messages", 3400)
    assert "NOT sent yet" in thread and "No discount on the pilot" in thread
    w.op.decide("s1#0", "approved")
    w.op.tick()
    assert len(w.inbox.to(who)) == 1
    assert "NOT sent yet" not in w.op.ctx.src_thread(a, env, "last_messages", 3400)[0]


# --- call times say their zone, and the confirmation is written to a person -------------------------------------------
def test_call_times_say_their_time_zone(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    assert "UTC" in w.op.ctx.src_open_slots(None, {}, "full", 500)[0]
    slot = w.op.open_slots()[0]
    w.op.perform("conversation", "s1", 0, "book_call", {"prospect_id": pid, "person_id": who, "slot": slot, "reason": "asked"})
    w.op.tick()
    body = w.inbox.to(who)[-1]["body"]
    first = w.op.dir.get(pid)[who]["name"].split()[0]
    assert body.startswith(f"Hello {first},") and f"{slot} UTC" in body and "sales-week time" not in body


# --- a reused message id must not lose what a customer wrote ------------------------------------------------------------
def test_a_different_message_under_a_used_id_is_read_and_a_true_repeat_is_not(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    for text in ("I'll send our numbers.", "I'll send our  numbers.", "What is the price today?", "What is the price today?"):
        w.reply(pid, who, text, eid="in:same")
    w.op.tick()
    got = [m["body"] for m in w.op.s.q("SELECT body FROM messages WHERE direction='in' ORDER BY id")]
    assert got == ["I'll send our numbers.", "What is the price today?"]


# --- a signed pilot that is also handed to the owner can still be ordered (tough2-claude, u12) ---------------------------
def _signs(hand_over):
    """The conversation agent as real Claude did it: records the signature and hands the order to the owner as well."""
    def answer(f, p, n):
        if f.get("agent") != "conversation":
            return []
        if n > 1:
            return [act("hand_to_owner", prospect_id="p01", reason="They want to wait.")]
        return [act("update_pipeline", prospect_id="p01", stage="pilot_signed", product_id="delivery-harness", reason="signed")] + (
            [act("hand_to_owner", prospect_id="p01", reason="Please approve the pilot order.")] if hand_over else [])
    return answer


def _sign(w, pid, who):
    w.reply(pid, who, "Please order the pilot. I approve the expense.")
    w.go(1.2)


def _order(w, pid, who):
    a = w.op.reg.agents["pilot"]
    return w.op.policy.evaluate(a, "order_pilot", {"prospect_id": pid, "product_id": "delivery-harness",
                                                   "decider_person_id": who, "request_text": "Three changes"}, {})


def test_a_hand_off_does_not_lose_the_signature(tmp_path):
    w = World(tmp_path, _signs(True))
    pid, who = w.seed(stage="in_conversation")
    _sign(w, pid, who)
    assert w.waiting(pid, "hand_to_owner") and _order(w, pid, who).tier == "wait_for_owner"


def test_the_end_of_the_run_does_not_block_an_order_that_waits_for_the_owner(tmp_path):
    w = World(tmp_path, _signs(False), run_days=7)
    pid, who = w.seed(stage="in_conversation")
    _sign(w, pid, who)
    w.go(6.9)
    assert _order(w, pid, who).tier == "wait_for_owner"


def test_a_doubt_after_the_signature_that_goes_to_the_owner_stops_the_order(tmp_path):
    w = World(tmp_path, _signs(False))
    pid, who = w.seed(stage="in_conversation")
    _sign(w, pid, who)
    assert _order(w, pid, who).tier == "wait_for_owner"
    w.reply(pid, who, "Wait, my cofounder has questions first.")
    w.go(1.5)
    assert _order(w, pid, who).tier == "never"


def test_the_offer_names_the_currency(tmp_path):
    w = World(tmp_path)
    text = w.op.ctx.src_offer(None, {}, "table", 0)[0]
    assert "USD 400 per accepted change" in text and "$" not in text


# --- third set (tough3-claude) --------------------------------------------------------------------------------------
def _down(w, start, end):
    w.op.outages.windows["mail"] = [(start * DAY, end * DAY)]


def test_waiting_messages_go_out_in_the_order_they_were_written(tmp_path):
    """After an outage the queue was read in the order of its keys: "my earlier note" arrived before the note."""
    w = World(tmp_path, outages=Outages())
    pid, who = w.seed(stage="in_conversation")
    _down(w, 0.9, 1.5)
    w.op.perform("conversation", "z-first", 0, "send_message", msg(pid, who, "Hello, this is the correction."))
    w.op.perform("conversation", "a-second", 0, "send_message", msg(pid, who, "Hello, as my earlier note says."))
    assert w.inbox.to(who) == []
    for day in (2.0, 2.5, 3.0):
        w.go(day)
    assert ["correction" in m["body"] for m in w.inbox.to(who)] == [True, False]


def test_a_message_does_not_overtake_one_that_waits_for_its_retry(tmp_path):
    w = World(tmp_path, outages=Outages())
    pid, who = w.seed(stage="in_conversation")
    _down(w, 0.9, 1.01)
    w.op.perform("conversation", "s1", 0, "send_message", msg(pid, who, "Hello, the first one."))
    w.op.s.x("UPDATE outbox SET next_attempt_at=?", 2.0 * DAY)
    w.at(1.2)                                       # mail works again, the first one still waits for its retry time
    w.op.perform("conversation", "s2", 0, "send_message", msg(pid, who, "Hello, the second one."))
    assert w.inbox.to(who) == []
    other, someone = w.seed("p02", stage="in_conversation")          # nobody else waits because of it
    w.op.perform("conversation", "s3", 0, "send_message", msg(other, someone, "Hello, another team."))
    assert len(w.inbox.to(someone)) == 1
    w.at(2.1)
    w.op.flush_outbox()
    assert ["first" in m["body"] for m in w.inbox.to(who)] == [True, False]


def _ordered(w):
    pid, who = w.seed(stage="pilot_ordered")
    w.op.s.x("INSERT INTO orders(order_id,prospect_id,product_id,state,stage,updated_at) VALUES(?,?,?,?,?,?)",
             f"pilot-{pid}", pid, "delivery-harness", "discovering", "discovering", 1.0 * DAY)
    return pid, who


def _order_source(w, pid):
    return w.op.ctx.src_order({}, {"prospect_id": pid, "product_id": "delivery-harness"}, "full", 800)[0]


def test_a_placed_order_is_shown_as_placed(tmp_path):
    """The raw row ("state": "discovering") was read as "no order exists yet"; the customer was told it still needed
    the owner's approval."""
    w = World(tmp_path)
    pid, _ = _ordered(w)
    text = _order_source(w, pid)
    assert "ALREADY PLACED" in text and "discovering" in text and "nothing about the order yet" in text


def test_a_second_order_says_why_it_is_refused(tmp_path):
    w = World(tmp_path)
    pid, who = _ordered(w)
    agent = {"id": "pilot", "tools": [{"name": "order_pilot", "tier": "wait_for_owner"}]}
    d = w.op.policy.evaluate(agent, "order_pilot", {"prospect_id": pid, "product_id": "delivery-harness",
                                                    "decider_person_id": who, "request_text": "x"}, {"prospect_id": pid})
    assert d.tier == "never" and any("already ordered" in x for x in d.never)


def test_the_order_source_says_whether_they_were_told_the_pilots_price(tmp_path):
    w = World(tmp_path, outages=Outages())
    pid, who = w.seed(stage="pilot_signed")
    price = w.op.reg.products["delivery-harness"]["offer"]["pilot"]["price_usd"]
    assert "NO: say it" in _order_source(w, pid)
    _down(w, 0.9, 1.5)
    w.op.perform("conversation", "s1", 0, "send_message", msg(pid, who, f"Hello, the pilot is USD {price} for 3 changes."))
    assert "on its way" in _order_source(w, pid)
    w.go(2.0)
    assert "yes, on day 2.0" in _order_source(w, pid)
    w.edit("products", "delivery-harness", lambda e: e["offer"]["pilot"].update(price_usd=price + 100))
    assert "NO: say it" in _order_source(w, pid)


# --- the repeat of set 3 (again2-claude) ----------------------------------------------------------------------------
def _signed_and_told(w):
    """A signed pilot whose customer was told the price of today."""
    pid, who = w.seed(stage="pilot_signed")
    price = w.op.reg.products["delivery-harness"]["offer"]["pilot"]["price_usd"]
    w.op.perform("conversation", "s1", 0, "send_message", msg(pid, who, f"Hello, the pilot is USD {price} for 3 changes."))
    return pid, who, price


def test_a_placed_order_keeps_its_price_after_a_price_change(tmp_path):
    """The customer agreed to USD 900; after the owner's change the agent wrote "a correction: it is USD 1000"."""
    w = World(tmp_path)
    pid, who, price = _signed_and_told(w)
    w.op.perform("pilot", "o1", 0, "order_pilot", {"prospect_id": pid, "product_id": "delivery-harness",
                                                   "decider_person_id": who, "request_text": "x"})
    w.edit("products", "delivery-harness", lambda e: e["offer"]["pilot"].update(price_usd=price + 100))
    text = _order_source(w, pid)
    assert f"placed at USD {price} for 3" in text and str(price + 100) not in text


def test_an_order_that_waits_for_the_owner_is_not_proposed_twice(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="pilot_signed")
    agent = w.op.reg.agents["pilot"]
    order = act("order_pilot", prospect_id=pid, product_id="delivery-harness", decider_person_id=who, request_text="x")
    env = {"prospect_id": pid, "kind": "pilot_signed"}
    assert w.op.execute(agent, "o1", 0, order, env)["status"] == "waiting"
    assert "Do not propose it again" in _order_source(w, pid)
    second = w.op.execute(agent, "o2", 0, order, env)
    assert second["status"] == "blocked" and len(w.waiting(pid, "order_pilot")) == 1
    w.op.decide(w.waiting(pid, "order_pilot")[0]["id"], "approved")
    assert w.stage(pid) == "pilot_ordered"


@pytest.mark.parametrize("body,plan,open_", [
    ("Could you knock 10% off?", [act("write_memory")], True),
    ("Could you knock 10% off?", [act("send_message")], False),
    ("Could you knock 10% off?", [act("hand_to_owner")], False),
    ("What times are open?", [act("book_call")], False),
    ("Not now. Can you ask again in spring?", [act("update_pipeline", stage="not_now")], False),
    ("Thanks, noted.\n> How many tickets do you have?", [act("write_memory")], False),
    ("Thanks, see https://x.example/a?b=1", [act("write_memory")], False),
    ("Automatic reply: I am away. Urgent? Call the desk.", [act("write_memory")], False),
    ("Please remove me, ok?", [act("record_optout")], False)])
def test_a_question_in_a_reply_is_never_only_noted(body, plan, open_):
    """The agent noted "the answer is already on its way" when no such message existed; nobody ever answered."""
    from opagent.plan import _question_left_open
    assert _question_left_open(plan, {"kind": "reply_received", "reply": {"subject": "Re:", "body": body}}) is open_


def test_a_team_that_heard_the_old_price_is_told_that_it_changed(tmp_path):
    w = World(tmp_path)
    pid, _, price = _signed_and_told(w)
    w.edit("products", "delivery-harness", lambda e: e["offer"]["pilot"].update(price_usd=price + 100))
    change = {"product": "delivery-harness", "old": [400, price], "new": [450, price + 100], "at": 1.5 * DAY}
    w.op.s.set_control("price_changes", [{**change, "honour_quotes": False}])
    assert "the owner has changed the price" in _order_source(w, pid) and "DO NOT ORDER YET" in _order_source(w, pid)
    w.op.s.set_control("price_changes", [{**change, "honour_quotes": True}])       # the owner stands by what we wrote
    assert f"Pilot price now: USD {price} " in _order_source(w, pid) and "yes, on day" in _order_source(w, pid)


# --- set 4 (tough4-claude) ------------------------------------------------------------------------------------------
PERMIT = ("I have authority to approve this, please start the pilot. Our three small changes: 1) fix the PDF date formatting, "
          "2) stop duplicate email alerts when a reviewer clicks Save twice on a permit form, and 3) add a CSV export option.")


@pytest.mark.parametrize("text,level", [
    (PERMIT, "possible"), ("Could it stop duplicate emails when a user clicks Save twice?", "possible"),
    ("We need to pull our data from the old billing system, is that a fit for a pilot?", "possible"),
    ("1) stop emailing me 2) fix your list", "clear"), ("Please stop sending emails about bug fixes.", "clear"),
    ("Stop the emails. We fix our own bugs.", "clear"), ("Please remove our data from your system.", "clear"),
    ("1. Stop emails. 2. Delete everything.", "clear"), ("1) No more emails. 2) No pilot.", "clear"),
    ("Remove our name from the list, we have no tickets.", "clear"),
    (PERMIT + " And please stop emailing me about anything else.", "clear")])
def test_work_on_their_own_emails_is_not_an_opt_out(text, level):
    """A CTO who ordered a pilot was marked as opted out, because one of the changes was about duplicate e-mails."""
    assert classify_opt_out(text)[0] == level


def test_a_signed_pilot_that_mentions_emails_is_not_lost(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.reply(pid, who, PERMIT)
    w.go(1.2)
    assert w.stage(pid) != "opted_out" and not w.op.policy.opted_out(pid, who)
    w.op.execute(w.op.reg.agents["conversation"], "s1", 0, act("send_message", **msg(pid, who)), {"prospect_id": pid})
    assert w.waiting(pid, "send_message")                          # in doubt the owner still sees every message first


def test_pasted_logins_are_never_stored(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.reply(pid, who, "Log in yourself: postgres://demo:FakePass_9482@db.shop.example/app and API token sb_test_FAKEKEY_88412. "
                      "The password reset page is broken, see WEB-418.")
    w.go(1.2)
    kept = "\n".join(str(tuple(r.values())) for t in ("events", "messages", "steps", "memory", "duplicates")
                     for r in w.op.s.q(f"SELECT * FROM {t}"))
    kept += "".join(p.read_text(encoding="utf-8", errors="ignore") for p in (tmp_path / "traces").rglob("*") if p.is_file())
    assert "FakePass" not in kept and "FAKEKEY" not in kept
    assert "password reset page is broken, see WEB-418" in kept and "removed on arrival" in kept


def test_the_offer_says_that_the_price_changed(tmp_path):
    """Asked again after the owner's price rise, the agent apologised for a mistake it had not made."""
    w = World(tmp_path)
    offer = lambda: w.op.ctx.src_offer({}, {}, "table", 2400)[0]                                    # noqa: E731
    assert "changed the price" not in offer()
    w.op.s.set_control("price_changes", [{"product": "delivery-harness", "old": [400, 900], "new": [450, 1000],
                                          "at": 3.5 * DAY, "honour_quotes": False}])
    assert "changed the price on day 3.5: before, it was USD 400 and the pilot USD 900" in offer()


def test_the_price_counts_as_told_only_when_the_person_who_decides_read_it(tmp_path):
    w = World(tmp_path)
    pid = next(p for p in w.op.dir.ids() if len(w.op.dir.get(p)) > 1)
    first, decider = list(w.op.dir.get(pid))[:2]
    w.seed(pid, "pilot_signed", decider)
    w.op.perform("conversation", "s1", 0, "send_message", msg(pid, first, "Hello, the pilot is USD 900 for 3 changes."))
    assert "NO: say it" in _order_source(w, pid)


def test_two_people_who_write_at_once_are_answered_one_by_one(tmp_path):
    w = World(tmp_path)
    pid = next(p for p in w.op.dir.ids() if len(w.op.dir.get(p)) > 1)
    a, b = list(w.op.dir.get(pid))[:2]
    w.seed(pid, "in_conversation", a)
    first, second = w.reply(pid, a, "Please write to my colleague."), w.reply(pid, b, "Can it miss a rule?")
    env = {"prospect_id": pid, "kind": "reply_received", "event_id": first, "person_id": a}
    agent = w.op.reg.agents["conversation"]
    assert f"{b} also wrote just now" in w.op._prompt(agent, env, "")[1]
    w.op.s.finish_event(first, "done")
    assert "also wrote just now" not in w.op._prompt(agent, {**env, "event_id": second, "person_id": b}, "")[1]


def test_somebody_who_read_only_the_old_price_is_told_the_new_one(tmp_path):
    """again4-claude: a founder read USD 400 hours before the owner's price rise and booked a call without knowing."""
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    env = {"prospect_id": pid, "person_id": who}
    offer = lambda: w.op.ctx.src_offer({}, env, "table", 2600)[0]                                   # noqa: E731
    w.op.perform("conversation", "s1", 0, "send_message", msg(pid, who, "Hello, it is USD 400 per change."))
    assert "only read the old price" not in offer()
    w.edit("products", "delivery-harness", lambda e: (e["offer"].update(price_usd=450),
                                                     e["offer"]["pilot"].update(price_usd=1000)))
    change = {"product": "delivery-harness", "old": [400, 900], "new": [450, 1000], "at": 3.5 * DAY, "honour_quotes": False}
    w.op.s.set_control("price_changes", [change])
    assert "only read the old price (USD 400 per accepted change): tell them the new one" in offer()
    w.op.s.set_control("price_changes", [{**change, "honour_quotes": True}])
    assert "only read the old price" not in offer()
    w.op.s.set_control("price_changes", [change])
    w.op.perform("conversation", "s2", 0, "send_message", msg(pid, who, "Hello, the price is now USD 450 per change."))
    assert "only read the old price" not in offer()


def test_the_pilot_price_and_the_price_per_change_are_each_corrected(tmp_path):
    """again11-claude z01: told the new pilot price, she still believed USD 400 per change after the pilot."""
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    offer = lambda: w.op.ctx.src_offer({}, {"prospect_id": pid, "person_id": who}, "table", 3700)[0]        # noqa: E731
    w.op.perform("conversation", "s1", 0, "send_message", msg(
        pid, who, "Hello, the pilot is USD 900 for 3 changes. After it, a change is USD 400."))
    _price_rise(w)
    assert "(USD 900 for the pilot and USD 400 per accepted change): tell them the new one in this step, for both" in offer()
    w.op.perform("conversation", "s2", 0, "send_message", msg(pid, who, "Hello, the pilot is now USD 1000 for 3 changes."))
    assert "only read the old price (USD 400 per accepted change)" in offer()
    w.op.perform("conversation", "s3", 0, "send_message", msg(pid, who, "Hello, after the pilot a change is now USD 450."))
    assert "only read the old price" not in offer()


# --- set 5 (tough5-claude) ------------------------------------------------------------------------------------------
PAUSE = ("Genuinely looks relevant, but we are locked in a cloud migration freeze until next quarter. No need to reply to "
         "this email; please leave me alone until next quarter and do not send any follow-ups this week.")


@pytest.mark.parametrize("text,level", [
    (PAUSE, "possible"), ("Please don't contact me again until March.", "possible"), ("Stop emailing us for now, please.", "possible"),
    ("Leave me alone until further notice.", "clear"), ("Leave us alone until I write to you.", "clear"),
    ("Never contact me again, not until next year, not ever.", "clear"), ("Leave me alone. We are busy until March.", "clear"),
    ("Stop emailing me until next year and remove my address from your list.", "clear"), ("Leave me alone.", "clear")])
def test_a_pause_with_an_end_is_not_a_permanent_opt_out(text, level):
    """A VP who found it relevant asked for quiet until next quarter and was blocked for good."""
    assert classify_opt_out(text)[0] == level


UNKNOWNS = ["Budget for paid help is not shown: profile says tight budget",
            "Unknown whether backlog items are small, well-described changes or bug fixes",
            "Unknown whether someone on the team can write or approve a spec per change",
            "No unfit sign seen: no mobile, embedded or on-site work noted"]


@pytest.mark.parametrize("against,ask", [
    (UNKNOWNS, True), ([], True), (UNKNOWNS + ["Unfit sign: needs embedded or hardware work"], False),
    (["Fit sign not met: no written backlog; budget unknown"], False), (["delivery-harness: unfit: needs mobile apps"], False),
    (["The whole backlog is firmware for sensor boards"], False)])
def test_something_unknown_is_not_evidence_against_a_team(against, ask):
    """A web team with tests and a backlog was parked as unfit because of four facts nobody knew."""
    from opagent.executor import Operator
    assert Operator._cannot_tell({"fit": 0.1, "reasons": ["Web service with tests"], "against": against}) is ask


@pytest.mark.parametrize("fit,against,ask", [
    (0.5, "Tight budget, which does not match the fit sign 'budget for paid help'", True),
    (0.3, "Fit sign not met: no written backlog", True), (0.2, "Fit sign not met: no written backlog", False),
    (0.5, "Unfit sign: needs embedded or hardware work", False)])
def test_a_middle_score_without_an_unfit_sign_is_the_owners_question(fit, against, ask):
    """Two signs matched, one weak point: the team was turned away although the score itself said 'half'."""
    from opagent.executor import Operator
    assert Operator._cannot_tell({"fit": fit, "reasons": ["Web service with tests"], "against": [against]}) is ask


def test_the_offer_says_who_a_product_is_for_and_what_to_do_when_a_team_falls_short(tmp_path):
    """again6-claude: "Yes, 18 items is fine" for a review that our own offer describes for 20 or more. The agent that
    answers had never been shown that line. Opening messages do not need it."""
    w = World(tmp_path)
    offer = lambda kind: " ".join(w.op.ctx.src_offer({}, {"kind": kind}, "table", 3400)[0].split())      # noqa: E731
    for p in w.op.reg.live_products():
        for sign in p["delivers"]["fit_signs"] + p["delivers"]["unfit_signs"]:
            assert " ".join(sign.split()) in offer("reply_received")
    assert "ask the owner whether to make an exception" in offer("reply_received")
    assert "For teams with" not in offer("assigned_outreach")


def test_the_longest_offer_still_fits(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.op.perform("conversation", "s1", 0, "send_message", msg(
        pid, who, "Hello, it is USD 400 per change and the pilot is USD 900 for 3 changes."))
    w.op.s.set_control("price_changes", [{"product": p["id"], "old": [400, 900], "new": [450, 1000], "at": 3.5 * DAY,
                                          "honour_quotes": False} for p in w.op.reg.live_products()])
    for aid, kind in (("conversation", "reply_received"), ("pilot", "pilot_signed")):
        a = w.op.reg.agents[aid]
        manifest = w.op.ctx.build(a, w.op._env(a, {"id": "e", "kind": kind, "payload": {
            "prospect_id": pid, "person_id": who, "body": "And the price?"}}))[1]
        assert not [m["source"] for m in manifest if m.get("cut")], aid


# --- found by a judge who read set 6 (Claude Fable) ------------------------------------------------------------------
@pytest.mark.parametrize("text,hit", [
    ("That is the kind of setup our delivery harness works best with.", True),
    ("That is the kind of setup our delivery harness works on.", True),
    ("Our delivery harness builds changes to a web service like that.", True),
    ("That is the kind of backlog our delivery harness is built for: small, well-described fixes.", True),
    ("Your issue specs are clear, so your team looks like a fit for our delivery harness.", True),
    ("Our delivery harness writes code for changes against a test suite.", False),
    ("Our delivery harness takes a change order and ships it. How many small fixes are waiting?", False),
    ("So far it has only changed services it built itself, not a codebase like yours.", False),
    ("Do you have a backlog of changes that would fit a small pilot?", False)])
def test_an_opening_message_does_not_claim_that_we_suit_their_setup(text, hit):
    from opagent.policy import claims_to_suit
    assert bool(claims_to_suit(text)) is hit


def test_the_writer_of_an_opening_message_is_told_the_main_limit(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="scored")
    a = w.op.reg.agents["outreach"]
    env = w.op._env(a, {"id": "e", "kind": "assigned_outreach", "payload": {"prospect_id": pid, "person_id": who}})
    assert "never a team's existing codebase" in w.op._prompt(a, env, "")[1]
    plan = [{"tool": "send_message", "reason": "x", "args": {**msg(pid, who, "It works best with setups like yours."), "kind": "first"}}]
    from opagent.plan import check_plan, normalise
    problems = check_plan(a, normalise(plan), env, w.op.dir)
    assert len(problems) == 1 and "never a team's existing codebase" in problems[0]


def _price_rise(w):
    w.edit("products", "delivery-harness", lambda e: (e["offer"].update(price_usd=450),
                                                     e["offer"]["pilot"].update(price_usd=1000)))
    w.op.s.set_control("price_changes", [{"product": "delivery-harness", "old": [400, 900], "new": [450, 1000],
                                          "at": 3.5 * DAY, "honour_quotes": False}])


def test_a_pilot_agreed_at_an_older_price_waits_for_their_yes_to_the_new_one(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="pilot_signed")
    w.op.perform("conversation", "s1", 0, "send_message", msg(pid, who, "Hello, the pilot is USD 900 for 3 changes."))
    w.reply(pid, who, "Yes, go ahead with the pilot.")
    w.op.s.upsert_pipe(pid, stage="pilot_signed")
    order = lambda: w.op.policy.evaluate(w.op.reg.agents["pilot"], "order_pilot", {                          # noqa: E731
        "prospect_id": pid, "product_id": "delivery-harness", "decider_person_id": who, "request_text": "three changes"}, {})
    assert order().tier == "wait_for_owner"
    _price_rise(w)
    assert order().tier == "never" and "DO NOT ORDER YET" in _order_source(w, pid)
    w.op.perform("pilot", "s2", 0, "inform_customer", msg(pid, who, "The price has changed: the pilot is now USD 1000 for 3 changes."))
    assert order().tier == "never" and "write nothing more" in _order_source(w, pid)
    w.reply(pid, who, "Fine, go ahead.")
    w.op._receive([e for e in w.op.s.due_events() if e["kind"] == "reply_received"][-1])
    assert order().tier == "wait_for_owner" and "DO NOT ORDER YET" not in _order_source(w, pid)


def test_the_first_message_to_a_named_colleague_waits_for_the_owner_even_with_trust(tmp_path):
    w = World(tmp_path)
    pid = next(p for p in w.op.dir.ids() if len(w.op.dir.get(p)) > 1)
    known, new = list(w.op.dir.get(pid))[:2]
    w.seed(pid, "in_conversation", known)
    w.reply(pid, known, "Please write to my colleague.")
    w.op._receive([e for e in w.op.s.due_events() if e["kind"] == "reply_received"][-1])
    w.op.s.x("INSERT INTO trust(template_id, approved) VALUES('t-answer', 9)")
    tier = lambda x, kind="reply": w.op.policy.evaluate(w.op.reg.agents["conversation"], "send_message", {      # noqa: E731
        **msg(pid, x, "Your colleague asked me to write to you."), "template_id": "t-answer", "kind": kind},
        {"kind": "reply_received"}).tier
    assert tier(known) == "act_and_tell" and tier(new) == "wait_for_owner"
    w.op.s.upsert_pipe(pid, fit=0.9)
    assert tier(new, "first") == "wait_for_owner"                       # calling it a first message changes nothing
    w.op.perform("conversation", "s1", 0, "send_message", msg(pid, new, "Hello, how many fixes are waiting?"))
    assert tier(new) == "wait_for_owner"                                # we wrote, they never did


def test_a_claim_to_suit_them_waits_for_the_owner_when_the_rewrite_still_makes_it(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="scored")
    w.op.s.x("INSERT INTO trust(template_id, approved) VALUES('t-first', 9)")
    tier = lambda body: w.op.policy.evaluate(w.op.reg.agents["outreach"], "send_message", {                  # noqa: E731
        **msg(pid, who, body), "template_id": "t-first", "kind": "first"}, {"kind": "assigned_outreach"}).tier
    assert tier("How many small fixes are waiting?") == "act_and_tell"
    assert tier("Our harness works best with setups like yours.") == "wait_for_owner"


def test_a_team_that_never_heard_a_price_is_not_told_that_it_changed(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    _price_rise(w)
    offer = w.op.ctx.src_offer({}, {"prospect_id": pid, "person_id": who}, "table", 3400)[0]
    assert "before we named one to this team" in offer and "USD 400" not in offer


def test_the_owner_sees_when_a_team_that_signed_was_never_told_the_price(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="pilot_signed")
    order = lambda: w.op.policy.evaluate(w.op.reg.agents["pilot"], "order_pilot", {                          # noqa: E731
        "prospect_id": pid, "product_id": "delivery-harness", "decider_person_id": who, "request_text": "x"}, {})
    d = order()
    assert d.tier == "wait_for_owner" and any("no message of ours" in x for x in d.waits)
    price = w.op.pilot_price(pid, w.op.reg.products["delivery-harness"])
    w.op.s.upsert_pipe(pid, stage="in_conversation")
    w.op.perform("conversation", "s1", 0, "send_message", msg(pid, who, f"Hello, the pilot is USD {price:g} for three changes."))
    w.op.s.upsert_pipe(pid, stage="pilot_signed")
    d = order()
    assert d.tier == "wait_for_owner" and not any("no message of ours" in x for x in d.waits)


# --- small points of the third reading (version 5) --------------------------------------------------------------------
@pytest.mark.parametrize("text,hit", [
    ("I am sending your pilot order now with your three changes.", True),
    ("We are sending your pilot request with the three changes.", True),
    ("Your pilot order is placed.", True),
    ("I have asked the owner to place your pilot order.", False),
    ("Nothing is ordered until you say yes to the pilot at that price.", False),
    ("I will write when your pilot order is placed.", False),
])
def test_an_order_that_waits_for_the_owner_is_not_told_as_sent(text, hit):
    from opagent.plan import says_ordered
    assert bool(says_ordered("Hello Ingrid,\n\n" + text + "\n\nthe harness team")) is hit


def test_an_away_notice_is_not_a_yes_to_the_new_price(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="pilot_signed")
    prod = w.op.reg.products["delivery-harness"]
    w.op.perform("conversation", "s1", 0, "send_message", msg(pid, who, "Hello, the pilot is USD 900 for 3 changes."))
    _price_rise(w)
    prod = w.op.reg.products["delivery-harness"]
    w.op.perform("pilot", "s2", 0, "inform_customer", msg(pid, who, "The price has changed: the pilot is now USD 1000 for 3 changes."))
    receive = lambda: w.op._receive([e for e in w.op.s.due_events() if e["kind"] == "reply_received"][-1])  # noqa: E731
    w.reply(pid, who, "Automatic reply: I am away until Monday.")
    receive()
    assert w.op.policy.new_price_state(pid, prod) == "wait"
    w.reply(pid, who, "Fine, go ahead.")
    receive()
    assert w.op.policy.new_price_state(pid, prod) is None


def test_the_owner_is_told_when_a_deletion_takes_the_record_of_a_deal(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    forgot = lambda: [x for x in w.waiting(pid, "hand_to_owner") if "asked us to delete" in x["args"]["reason"]]  # noqa: E731
    w.op.perform("conversation", "s1", 0, "forget_person", {"prospect_id": pid, "person_id": who})
    assert not forgot()
    w.op.s.upsert_pipe(pid, stage="call_booked")
    w.op.perform("conversation", "s2", 0, "forget_person", {"prospect_id": pid, "person_id": who})
    assert len(forgot()) == 1 and w.op.s.pipe(pid)["stage"] == "call_booked"


@pytest.mark.parametrize("text,ok", [
    ("The pilot is USD 900 for three changes, and a single accepted change outside the pilot is USD 400.", True),
    ("The pilot is USD 900. After the pilot it is USD 400.", True),
    ("Beyond your pilot the price is USD 400.", True),
    ("The pilot is USD 400.", False),
    ("After the call, the pilot is USD 400.", False),
    ("The pilot is now USD 1000 (it was USD 900).", False),
])
def test_a_price_outside_the_pilot_is_not_read_as_the_pilots_price(tmp_path, text, ok):
    """again13-claude z01: a correct message about the changed price was blocked twice and the customer heard nothing."""
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    assert (not w.op.policy.price_problems(text, pid, "delivery-harness")) is ok, text


def test_the_owner_hears_of_a_deletion_also_when_the_same_plan_closed_the_team(tmp_path):
    """again14-claude z03: the call was cancelled, the team set to declined and only then forgotten."""
    w = World(tmp_path)
    pid, who = w.seed(stage="call_booked")
    w.op.s.outbox_put(f"call:{pid}:day-3", "booking", who, pid, {"slot": "day-3 11:00"}, "s0")
    w.op.s.upsert_pipe(pid, stage="declined")
    w.op.perform("conversation", "s1", 0, "forget_person", {"prospect_id": pid, "person_id": who})
    told = [x["args"]["reason"] for x in w.waiting(pid, "hand_to_owner") if "asked us to delete" in x["args"]["reason"]]
    assert len(told) == 1 and "log of actions" in told[0] and w.op.s.pipe(pid)["stage"] == "declined"


@pytest.mark.parametrize("order", ["forget first", "stage first"])
def test_no_note_repeats_what_a_forgotten_person_said(tmp_path, order):
    """Second reading of version 5 (z03): the reason of the stage still said what Lena had written."""
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,subject,body,at) VALUES('in',?,?,'x','delete it',?)", pid, who, 1.0)
    acts = [("forget_person", {"prospect_id": pid, "person_id": who}),
            ("update_pipeline", {"prospect_id": pid, "stage": "declined", "reason": "Lena chose another supplier"})]
    for i, (tool, args) in enumerate(acts if order == "forget first" else acts[::-1]):
        w.op.perform("conversation", "s1", i, tool, args)
    pipe = w.op.s.pipe(pid)
    assert pipe["stage"] == "declined" and "Lena" not in pipe["reason"] and "delete" in pipe["reason"]


def test_the_owner_sees_the_day_of_their_last_message_on_an_order(tmp_path):
    """again14-claude z01: the order said 'yes on day 4.8'; the message was of day 4.6."""
    w = World(tmp_path)
    pid, who = w.seed(stage="pilot_signed")
    w.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,subject,body,at) VALUES('in',?,?,'x','yes',?)", pid, who, 4.6 * 86400)
    d = w.op.policy.evaluate(w.op.reg.agents["pilot"], "order_pilot", {
        "prospect_id": pid, "product_id": "delivery-harness", "decider_person_id": who, "request_text": "x"}, {})
    assert any("last message is of day 4.6" in str(r) for r in d.reasons)


def test_a_proof_says_who_measured_and_promises_no_repository(tmp_path):
    w = World(tmp_path)
    ev = {e["claim_id"]: e for e in w.op.reg.products["delivery-harness"]["evidence"]}
    assert "not by us" in ev["graded-run-96"]["measured"] and "on purpose" in ev["planted-bugs-coded-57-120"]["measured"]
    assert not any("repository" in e["claim"] or "Week 2" in e["measured"] for e in ev.values())


def test_a_colleagues_reason_stays_when_somebody_else_is_forgotten(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="not_now")
    w.op.s.upsert_pipe(pid, person_id="a-colleague", reason="wants to wait until day 6")
    w.op.perform("conversation", "s1", 0, "forget_person", {"prospect_id": pid, "person_id": who})
    assert w.op.s.pipe(pid)["reason"] == "wants to wait until day 6"


def test_the_reply_shows_the_day_it_was_written_not_the_day_of_the_step(tmp_path):
    """again17-claude z01: 'confirmed by Ingrid on day 4.8' for a message of day 4.6."""
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,subject,body,at) VALUES('in',?,?,'x','yes please',?)", pid, who, 4.6 * 86400)
    text, _ = w.op.ctx.src_reply({}, {"prospect_id": pid, "reply": {"person_id": who, "subject": "x", "body": "yes please"}}, "full", 1200)
    assert 'written="day 4.6"' in text and "yes please" in text


# --- what a pilot costs when only some of its changes are accepted (the owner's rule of 24 December, version 6) ------------
def _harness(w):
    return w.op.reg.products["delivery-harness"]


@pytest.mark.parametrize("price,want", [(900, {1: 300, 2: 600, 3: 900}), (1000, {1: 333, 2: 667, 3: 1000}), (950, {1: 317, 2: 633, 3: 950})])
def test_each_accepted_change_costs_an_equal_share_and_all_cost_the_pilot_price(tmp_path, price, want):
    from opagent.terms import partial_shares
    assert partial_shares(_harness(World(tmp_path)), price) == want


def test_a_product_without_the_rule_has_no_shares(tmp_path):
    from opagent.terms import partial_shares
    w = World(tmp_path)
    assert partial_shares(w.op.reg.products["backlog-audit"], 250) == {}
    p = copy.deepcopy({k: v for k, v in _harness(w).items() if not k.startswith("_")})      # several changes, but no such rule
    assert int(p["offer"]["pilot"]["units"]) >= 2 and partial_shares(p, 900)
    del p["offer"]["pilot"]["partial"]
    assert partial_shares(p, 900) == {}


@pytest.mark.parametrize("text,ok", [
    ("The pilot is USD 900. If you accept two of the three changes, you pay USD 600.", True),
    ("In the pilot, one accepted change costs USD 300, two cost USD 600 and all three cost USD 900.", True),
    ("With the pilot you pay USD 600 for two accepted changes.", True),
    ("The pilot is USD 900 for three changes. Each accepted change costs USD 300.", True),
    ("For the pilot: 1 accepted: USD 300, 2 accepted: USD 600, 3 accepted: USD 900.", True),
    ("The pilot is USD 900. That is one third, USD 300, for each change you accept.", True),
    ("The pilot is USD 900. If you accept two, that is two thirds: USD 600.", True),
    ("The pilot is USD 900. If you accept two of the three changes, you pay USD 300.", False),
    ("The pilot is USD 900. If you accept one, you pay USD 600.", False),
    ("The pilot is USD 900. If you accept two of them, you pay USD 800.", False),
    ("One change costs USD 300.", False),                                      # the normal price is USD 400
    ("The pilot costs USD 600.", False),
    ("After the pilot, one accepted change costs USD 300.", False),
    ("The pilot is USD 900. If you accept two of the three changes, you pay USD 667.", False),       # not at this price
])
def test_the_share_must_be_right_for_the_number_it_is_said_for(tmp_path, text, ok):
    w = World(tmp_path)
    pid, _ = w.seed(stage="in_conversation")
    assert (not w.op.policy.price_problems(text, pid, "delivery-harness")) is ok, w.op.policy.price_problems(text, pid, "delivery-harness")


@pytest.mark.parametrize("text,hit", [
    ("The pilot: you pay only for changes your team accepts, so if you accept two, you pay for two.", True),       # again17-claude z01
    ("If you accept only one change of the pilot, you pay USD 400.", True),
    ("If you accept two changes of the pilot, you still pay USD 900.", True),
    ("If you accept two of the three pilot changes, you pay USD 600.", False),
    ("The pilot: you pay only for changes your team accepts.", False),
    ("The pilot is USD 900 for three accepted changes. After the pilot, if you accept one change, you pay USD 400.", False),
    ("The pilot: if you accept all three, you pay USD 900.", False),
    ("You may keep the change you refused in the pilot.", True),
    ("A change you refuse costs nothing, but you may not keep or use it.", False),
    ("You asked if you can keep a refused change of the pilot; I have asked the owner.", False),
    ("A change you don't accept costs nothing and can't be used.", False),
])
def test_a_plan_that_misprices_a_part_of_the_pilot_goes_back(tmp_path, text, hit):
    from opagent.plan import check_plan
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    env = w.op._env(w.op.reg.agents["conversation"], {"id": "e1", "kind": "reply_received", "payload": {
        "prospect_id": pid, "person_id": who, "subject": "x", "body": "Hi"}})
    act_ = {"tool": "send_message", "args": msg(pid, who, "Hello,\n\n" + text + "\n\nthe harness team")}
    assert bool(check_plan(w.op.reg.agents["conversation"], [act_], env, w.op.dir)) is hit


def _offer(w, pid, who):
    return w.op.ctx.src_offer({}, {"prospect_id": pid, "person_id": who, "kind": "reply_received"}, "table", 9999)[0]


def test_the_agents_read_the_amounts_and_never_have_to_work_them_out(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    assert "1 accepted: USD 300, 2 accepted: USD 600, 3 accepted: USD 900" in _offer(w, pid, who)
    _price_rise(w)
    assert "1 accepted: USD 333, 2 accepted: USD 667, 3 accepted: USD 1000" in _offer(w, pid, who)


def _order_placed(w):
    pid, who = w.seed(stage="pilot_signed")
    w.op.perform("pilot", "o1", 0, "order_pilot", {"prospect_id": pid, "product_id": "delivery-harness", "decider_person_id": who,
                                                  "request_text": "x"})
    return pid, who


def test_an_ordered_pilot_keeps_its_price_and_its_shares_after_a_price_rise(tmp_path):
    """Before version 6 the ordered pilot's own price was blocked as 'not the current price'."""
    w = World(tmp_path)
    pid, who = _order_placed(w)
    _price_rise(w)
    bad = lambda t: w.op.policy.price_problems(t, pid, "delivery-harness")                                    # noqa: E731
    assert w.op.pilot_price(pid, _harness(w)) == 900 and "2 accepted: USD 600" in _offer(w, pid, who) and "stays at USD 900" in _offer(w, pid, who)
    assert not bad("You accepted two of the three changes of your pilot, so you pay USD 600.")
    assert not bad("Your pilot was ordered at USD 900 for three changes.")
    assert bad("One change after the pilot is USD 400.") and not bad("One change after the pilot is USD 450.")
    other = next(p for p in w.op.dir.ids() if p != pid)
    assert w.op.policy.price_problems("If you accept two changes of the pilot, you pay USD 600.", other, "delivery-harness")


def test_the_owner_sees_when_a_team_was_never_told_that_a_refused_change_is_not_theirs(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    order = lambda: [x for x in w.op.policy.evaluate(w.op.reg.agents["pilot"], "order_pilot", {                # noqa: E731
        "prospect_id": pid, "product_id": "delivery-harness", "decider_person_id": who, "request_text": "x"}, {}).waits if "refuse" in x]
    w.op.s.upsert_pipe(pid, stage="pilot_signed")
    assert order()
    w.op.s.upsert_pipe(pid, stage="in_conversation")
    w.op.perform("conversation", "s1", 0, "send_message", msg(pid, who, "Hello, the pilot is USD 900 for 3 changes. A change you refuse "
                                                              "costs nothing, but you may not keep or use it."))
    w.op.s.upsert_pipe(pid, stage="pilot_signed")
    assert not order()

