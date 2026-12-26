"""Practice market 10 (25 Dec 2026), the first one of 28 days: what only shows after the first week. Days that customers name, a cleared score that is doubted
again weeks later, a price filed under the wrong product, a polite no that was taken for an opt-out."""
from datetime import date

import pytest

from opagent.dates import not_before
from opagent.model import ModelResult, Scripted
from opagent.stages import refuse

from .conftest import MARKET, iso
from .test_review_fresh import person, quiet
from .test_review_third import PID, started

T = date(2028, 1, 10)


# --- the words ------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text,day", [
    ("First contact is allowed only from Wednesday 19 January 2028; today is Monday 10 January.", (2028, 1, 19)), ("She asked not to hear from suppliers before Friday 14 January 2028.", (2028, 1, 14)),
    ("He asked us to write on or after Monday 24 January. The auditors are in until Friday 21 January.", (2028, 1, 24)), ("Write to me again in two weeks, any day from Monday 24 January.", (2028, 1, 24)),
    ("I am out of the office until Monday 24 January.", (2028, 1, 25)), ("Don't call until the 24th of January, please.", (2028, 1, 24)), ("Not now. Try me again next month.", (2028, 2, 1)), ("Please get back to me in two weeks.", (2028, 1, 24)),
    ("Please hold off until March 1st.", (2028, 3, 1)), ("Contact us again on 2028-02-03.", (2028, 2, 3)), ("Call me after 14 January.", (2028, 1, 15)),
    ("I am away until Monday 17 January. Write to me again from 24 January.", (2028, 1, 24)), ("Please write to me before 19 January.", None),
    ("Thanks for reaching out \u2014 we're launching next month, can we chat this week?", None), ("Please write to me with pricing before the board meeting in 3 weeks.", None), ("Thanks for writing, our season runs from 12 April.", None),
    ("The pilot can start from 1 February, please call me.", None), ("We asked them to call us on 5 January.", None), ("Write to me again on 24/01/2028.", (2028, 1, 24)), ("Contact me from 24.01.2028.", (2028, 1, 24)), ("Call me again after 24.1.", (2028, 1, 25)),
    ("Contact me at the end of January.", (2028, 1, 25)), ("I am away, back the week of 24 January.", (2028, 1, 24)), ("I'm out of the office.\nBack on 24 January.", (2028, 1, 24)), ("Don't write until after 24 January.", (2028, 1, 25)),
    ("Try us again in March.", (2028, 3, 1)), ("Write to me again in seven days.", (2028, 1, 17)), ("I am out of the office. Back 24 January.", (2028, 1, 24)), ("Please reach out between 24 January and 28 January.", (2028, 1, 24)), ("Reach out early February.", (2028, 2, 1)), ("I will be back from leave on 17 January.", (2028, 1, 17)), ("Write to me after the board meeting on 21 January.", (2028, 1, 22)), ("Not before February, please.", (2028, 2, 1)),
    ("Write to me again on 12/02.", (2028, 2, 12)), ("Call me 24/7.", None), ("Get back to me in a fortnight.", (2028, 1, 24)), ("Not before February, please; we have no time to talk.", (2028, 2, 1)), ("Please do not call before February.", (2028, 2, 1)), ("We are closed until February.", (2028, 2, 1)),
    ("Please send me the offer before 19 January.", None), ("We open a new unit on 19 January.", None), ("Our season runs from 12 April to 30 September.", None), ("We can start from 1 February.", None), ("Write to us after Easter.", None),
    ("Call me from 9 to 5.", None), ("You wrote to us on 3 January.", None), ("Write to me again on 3 January 2030.", None)])
def test_the_day_from_which_they_want_to_hear_from_us(text, day):
    assert not_before(text, T) == (date(*day) if day else None)


@pytest.mark.parametrize("text,day", [("First contact from 19 January: the partners want to be left alone until the move.", 19), ("The estates lead asked to be contacted from 26 January.", 26), ("Do not approach them before 14 January.", 14), ("Reach out from 21 Jan.", 21), ("First contact: from 19.01.2028.", 19), ("No vendor contact until 21 January.", 21), ("Only contact them before 24 January.", None), ("First contact is welcome: they are hiring a new CTO next month.", None),
                                      ("First contact is welcome until 19 January.", None), ("Do not contact them after 15 February.", None), ("Contact from the CTO's office only; the new site opens from 21 January.", None),
                                      ("They buy from a supplier; that contract runs from 1 March.", None), ("Hiring again from 20 January.", None), ("They mail their catalogue to customers from 20 January.", None)])
def test_in_a_public_profile_only_plain_words_count(text, day):
    assert not_before(text, T, profile=True) == (date(2028, 1, day) if day else None)


def test_a_new_year_is_the_next_one():
    assert not_before("Please come back to us in the new year.", date(2027, 12, 20)) == date(2028, 1, 3) and not_before("Please come back to us in the new year.", date(2028, 3, 1)) is None
    assert not_before("Write to me again on 8 January.", date(2027, 12, 20)) == date(2028, 1, 8)


def test_only_the_clock_opens_a_team_that_waits():
    assert refuse("not_now", "scored", "clock") is None and refuse("not_now", "in_conversation", "clock") is None and refuse("declined", "scored", "clock") and refuse("not_now", "scored", "agent")


# --- the run --------------------------------------------------------------------------------------------------------------------------
def named(day):
    d = date.fromisoformat(iso(day)[:10])
    return d, f"{d.day} {d:%B}"


def test_a_first_mail_waits_for_the_day_in_the_profile(h):
    d, words = named(5)
    p = MARKET[0]
    h.start(prospects=[{**p, "company": {**p["company"], "public_notes": f"{p['company'].get('public_notes') or ''} First contact from {words}."}}])
    h.run_days(4)
    op = h.app.bridge.op
    assert not h.world.mail and op.s.pipe(PID)["stage"] == "not_now" and op.s.get_control("come_back") == {PID: {person(op): [d.isoformat(), 0]}}
    # an agent that writes all the same is stopped by code
    dec = op.policy.evaluate(op.reg.agents["outreach"], "send_message", {"prospect_id": PID, "person_id": person(op), "kind": "first", "subject": "Hi", "body": "Hello.", "claims": []}, {"prospect_id": PID})
    assert dec.tier == "never" and any("not-yet" in x for x in dec.never)
    h.restart()
    h.run_days(3)
    first = min(m["vday"] for m in h.world.mail)
    assert date.fromisoformat(iso(first)[:10]) == d and not h.app.bridge.op.s.get_control("come_back")


class Waits(Scripted):
    """Puts the team on hold when they ask for it, and writes when the day has come."""

    def __init__(self, on=None):
        self.on, self.asked = on, []

    def complete(self, model, system, prompt, facts):
        kind, pid, who = facts.get("event_kind"), facts.get("prospect_id"), facts.get("person_id")
        if kind == "reply_received":
            return ModelResult({"summary": "x", "actions": [{"tool": "update_pipeline", "args": {"prospect_id": pid, "stage": "not_now", "reason": "They want to wait.", "come_back_on": self.on}}]}, "t", model)
        if kind == "owner_answer":
            self.asked.append(prompt)
            return ModelResult({"summary": "x", "actions": [{"tool": "send_message", "args": {"prospect_id": pid, "person_id": who, "kind": "reply", "template_id": "t-answer", "subject": "Re", "body": "Here is what you asked for.", "claims": []}}]}, "t", model)
        return super().complete(model, system, prompt, facts)


@pytest.mark.parametrize("how", ["the agent names it", "their words", "thanks, speak then", "they write earlier", "they opt out", "no day"])
def test_a_customer_who_asked_us_to_wait_hears_from_us_on_that_day(h, how):
    h.start(prospects=MARKET[:1])
    h.run_days(1)
    d, words = named(6)
    op = quiet(h)
    op.model = Waits(d.isoformat() if how == "the agent names it" else None)
    op.s.x("INSERT INTO trust(template_id,approved) VALUES('t-answer',3) ON CONFLICT(template_id) DO UPDATE SET approved=3")
    n = len(h.world.mail)
    h.reply(PID, "I am interested, but not now." if how in ("the agent names it", "no day") else f"I am interested. Write to me again from {words}, please, with the price.", event_id="wait")
    assert op.s.pipe(PID)["stage"] == "not_now" and bool(op.s.get_control("come_back")) is (how != "no day")
    h.run_days(1)
    if how == "thanks, speak then":
        op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('in',?,?,?,'Re','Perfect, thanks, speak then.','e0')", PID, person(op), op.s.now)
        op.s.upsert_pipe(PID, stage="in_conversation")
    if how == "they write earlier":
        op.s.upsert_pipe(PID, stage="in_conversation")
        op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('in',?,?,?,'Re','We have time after all.','e1')", PID, person(op), op.s.now)
    if how == "they opt out":
        op._record_optout(PID, person(op), "asked us to stop", "test")
    while h.day < 5.9:
        h.tick(0.5)
        h.approve_all()
    if how in ("the agent names it", "their words", "thanks, speak then"):
        assert not op.model.asked                                    # never before the day
    for _ in range(4):
        h.tick(0.5)
        h.approve_all()
    if how in ("the agent names it", "their words", "thanks, speak then"):
        assert len(op.model.asked) == 1 and "That day has come" in op.model.asked[0] and "asked us to wait until" in op.model.asked[0]
        assert [m["body"] for m in h.world.mail[n:]] == ["Here is what you asked for."] and op.s.pipe(PID)["stage"] == "in_conversation"
    else:
        assert not op.model.asked and len(h.world.mail) == n


def test_somebody_who_is_away_gets_nothing_before_they_are_back(h):
    h.start(prospects=MARKET[:1])
    h.run_days(1)
    op = quiet(h)
    d, words = named(10)
    op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('in',?,?,?,'Automatic reply: out of office',?,'a1')", PID, person(op), op.s.now, f"I am out of the office and will be back on {words}.")
    assert op.policy.date_at(op.policy.away_until(PID, person(op))) == d


def test_each_person_has_a_day_of_their_own(h):
    p = MARKET[0]
    first = p["people"][0]
    bob = {"id": "bob", "name": "Bob Reyes", "role": "CFO", "email": "bob@fake.example"}
    h.start(prospects=[{**p, "people": [first, bob]}])
    h.run_days(1)
    op = quiet(h)
    op.model = Waits()
    op.s.x("INSERT INTO trust(template_id,approved) VALUES('t-answer',3) ON CONFLICT(template_id) DO UPDATE SET approved=3")
    n = len(h.world.mail)
    h.reply(PID, f"Not now. Write to me again from {named(4)[1]}, please.", event_id="a")
    h.event("mail.received", {"from": bob["email"], "subject": "Re", "body": f"Not now. Write to me again from {named(8)[1]}, please."}, event_id="b")
    assert {k: v[0] for k, v in op.s.get_control("come_back")[PID].items()} == {first["id"]: named(4)[0].isoformat(), "bob": named(8)[0].isoformat()}
    while h.day < 10:
        h.tick(0.5)
        h.approve_all()
    assert [(m["to"], int(m["vday"])) for m in h.world.mail[n:]] == [(first["email"], 4), (bob["email"], 8)]


def test_a_day_of_one_person_in_the_profile_does_not_hold_a_colleague(h):
    p = MARKET[0]
    first = p["people"][0]
    bob = {"id": "bob", "name": "Bob Reyes", "role": "CFO", "email": "bob@fake.example"}
    h.start(prospects=[{**p, "company": {**p["company"], "public_notes": f"{p['company'].get('public_notes') or 'Python team'}. Bob Reyes: First contact from {named(9)[1]}"}, "people": [first, bob]}])
    h.run_days(2)
    pol = h.app.bridge.op.policy
    assert [m["to"] for m in h.world.mail] == [first["email"]] and pol.first_contact_from("nobody") is None
    h.app.bridge.op.s.x("DELETE FROM messages")
    assert pol.first_contact_from(PID, "bob") == named(9)[0] and pol.first_contact_from(PID, first["id"]) is None


def test_a_day_beside_an_open_order_is_kept(h):
    h.start(prospects=MARKET[:1])
    h.run_days(1)
    from .test_review_fresh import signed_order
    signed_order(h)
    op = h.app.bridge.op
    op.model = Waits()
    h.reply(PID, f"All good. Write to me again from {named(6)[1]}, please.", event_id="o")
    assert op.s.pipe(PID)["stage"] == "pilot_ordered" and op.s.get_control("come_back")
    h.run_days(6)
    assert len(op.model.asked) == 1 and op.s.pipe(PID)["stage"] == "pilot_ordered"


def test_the_owner_hears_of_a_day_after_the_end(tmp_path):
    from .conftest import Harness
    h = Harness(tmp_path, OPERATOR_RUN_DAYS="5")
    h.start(prospects=MARKET[:1])
    h.run_days(1)
    op = quiet(h)
    op.model = Waits()
    h.reply(PID, f"Not now. Write to me again from {named(9)[1]}, please.")
    h.run_days(3.9)
    told = [a["summary"] for a in h.world.approvals.values() if "The run ends before the day" in a["summary"]]
    assert len(told) == 1 and MARKET[0]["company"]["name"] in told[0] and f"{named(9)[0].day} " in told[0]
    h.close()


# --- one score, one product, one no ---------------------------------------------------------------------------------------------------
def test_a_cleared_team_is_not_doubted_again(h):
    h.start(prospects=MARKET[:1])
    h.run_days(0.3)
    op = h.app.bridge.op
    op._fit_answer({"id": "x", "prospect_id": PID}, {"fit": 0.2, "product_id": "delivery-harness", "reason": "?"}, {}, "approved", "Fine, go ahead.")
    env = {"kind": "followup_due", "prospect_id": PID, "payload": {}, "event_id": "e", "person_id": person(op), "product_id": "delivery-harness"}
    assert "whether it fits is settled" in op._ready(op.reg.agents["outreach"], {"id": "e", "kind": "followup_due", "payload": {"prospect_id": PID}})[2] and env


def test_a_price_of_another_product_says_so(h):
    op = started(h)
    check = lambda body: op.policy.evaluate(op.reg.agents["conversation"], "quote_price", {"prospect_id": PID, "person_id": person(op), "product_id": "delivery-harness", "kind": "reply", "template_id": "t-answer",  # noqa: E731
                                                                                           "subject": "Re", "body": body, "claims": []}, {"prospect_id": PID})
    price = op.reg.products["backlog-audit"]["offer"]["pilot"]["price_usd"]
    assert any("right for backlog-audit" in x and "product_id backlog-audit" in x for x in check(f"The pilot costs ${price:g}.").never)
    assert not any("right for" in x for x in check("The pilot costs $17.").never) and any("R4" in x for x in check("The pilot costs $17.").never)


@pytest.mark.parametrize("said,plan,out", [("It is not a fit. There is no need to follow up.", ("record_optout", "declined"), False), ("Not for us. Please stop writing to me.", ("record_optout", "declined"), True),
                                           ("There is no need to follow up.", ("record_optout",), True)])
def test_a_polite_no_is_a_no(h, said, plan, out):
    op = started(h)
    acts = [{"tool": "record_optout", "args": {}}] + ([{"tool": "update_pipeline", "args": {"stage": "declined"}}] if "declined" in plan else [])
    assert any(a["tool"] == "record_optout" for a in op._polite_no(acts, {"event_id": "e", "reply": {"body": said}})) is out


# --- the second play: a yes that led to nothing ----------------------------------------------------------------------------------------
def product(pid, name, unit, price, pilot, units):
    return {"id": pid, "name": name, "offer": {"unit": unit, "price_usd": price, "pilot": {"price_usd": pilot, "units": units}}}


LAUNDRY = [product("kitweek", "KitWeek", "wearer week", 8, 690, 4), product("linenloop", "LinenLoop", "kilo", 3, 540, 2), product("matswap", "MatSwap", "mat exchange", 6, 260, 8)]


@pytest.mark.parametrize("text,pid,wrong", [("USD 540 for the two-week pilot. After the pilot it is USD 3 per kilo delivered.", "linenloop", False), ("The pilot is a fixed USD 540 for the two weeks.", "linenloop", False),
                                            ("The KitWeek pilot is USD 540.", "linenloop", True), ("KitWeek is a fixed USD 690 for four weeks.", "kitweek", False), ("After the pilot it is USD 8 per wearer per week.", "kitweek", False),
                                            ("The pilot is USD 500 for the two weeks.", "linenloop", True)])
def test_a_week_is_no_name_of_a_product(text, pid, wrong):
    from opagent import terms
    assert bool(terms.price_problems(text, LAUNDRY, pid)) is wrong


@pytest.mark.parametrize("text,wrong", [("On matching the other firm's $600: the answer is no.", False), ("We cannot match their offer of $600.", False), ("Yes, we match the other firm's $600.", True), ("The pilot is $600.", True), ("We do not charge $600.", True)])
def test_a_rivals_price_may_be_refused_by_name(text, wrong):
    from opagent import terms
    assert bool(terms.price_problems(text, LAUNDRY, "kitweek", theirs={600.0})) is wrong
    assert terms.price_problems(text, LAUNDRY, "kitweek", theirs=set())                    # an amount they never named


def test_the_same_yes_brings_a_refused_order_back(h):
    op = started(h)
    h.reply(PID, "Yes, we would like the pilot. Please go ahead.", event_id="y")
    quiet(h)
    sign = lambda: op.perform("conversation", "s>conversation", 0, "update_pipeline", {"prospect_id": PID, "stage": "pilot_signed", "reason": "They said yes.", "product_id": "delivery-harness"})  # noqa: E731
    events = lambda: [e["id"] for e in op.s.q("SELECT id FROM events WHERE kind='pilot_signed' AND id LIKE '%once-more%'")]  # noqa: E731
    sign()
    op.s.x("UPDATE events SET status='done'")
    sign()
    assert not events()                                                   # nothing was refused: the first one is on its way
    op._ask_approval("o1", "p>pilot", 0, "pilot", "order_pilot", {"prospect_id": PID, "product_id": "delivery-harness", "decider_person_id": person(op), "request_text": "x"}, [])
    op.s.x("UPDATE approvals SET status='rejected' WHERE id='o1'")
    for _ in range(4):
        sign()
        op.s.x("UPDATE events SET status='done'")
    assert len(events()) == 2                                             # and not for ever


def test_a_yes_behind_an_unanswered_question_goes_to_the_owner(h):
    op = started(h)
    op.model = Waits()
    h.reply(PID, "Yes, we would like the pilot. Please go ahead.", event_id="y")
    op.s.x("UPDATE events SET status='done'")
    op.s.upsert_pipe(PID, stage="in_conversation")
    op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('out',?,?,?,'Re','Thanks. Is any other supplier at work on your site?','o9')", PID, person(op), op.s.now)
    told = lambda: [a["args"] for a in op.s.q("SELECT args FROM approvals WHERE id LIKE 'yes-waits:%'")]  # noqa: E731
    while h.day < 4:
        h.tick(0.5)
    assert not told()
    while h.day < 20:
        h.tick(0.5)
    assert len(told()) == 1 and "any other supplier at work" in told()[0]


def test_what_a_pilot_needs_is_asked_with_its_price(h):
    op = started(h)
    ask = lambda kind, agent="conversation": op._prompt(*(lambda r: (r[0], r[1], r[2]))(op._ready(op.reg.agents[agent], {"id": "e", "kind": kind, "payload": {"prospect_id": PID, "person_id": person(op), "answer": "Yes.", "body": "How much?"}})))[1]  # noqa: E731
    assert "makes a condition for a pilot" in ask("reply_received") and "set stage pilot_signed" in ask("owner_answer") and "makes a condition for a pilot" not in ask("followup_due", "outreach")


# --- GPT's seventh reading: words of a price, words of a yes ---------------------------------------------------------------------------
SHOP = [product("supply-kit", "Supply Kit", "kit", 60, 240, 5), product("service-season", "Service Season", "season", 900, 700, 1), product("bento", "Bento", "box", 80, 300, 4), product("delivery-run", "Delivery Run", "delivery", 20, 90, 6)]


@pytest.mark.parametrize("text,pid,wrong", [("The pilot is USD 240 for the first season.", "supply-kit", False), ("The Service Season pilot is USD 240.", "supply-kit", True), ("USD 300 for two boxes.", "bento", True), ("USD 300 for four boxes.", "bento", False),
                                            ("USD 90 for six deliveries.", "delivery-run", False), ("USD 90 for two deliveries.", "delivery-run", True), ("Our service costs you USD 240 for the pilot.", "supply-kit", False)])
def test_units_and_common_words(text, pid, wrong):
    from opagent import terms
    assert bool(terms.price_problems(text, SHOP, pid)) is wrong


@pytest.mark.parametrize("text,wrong", [("We can do the pilot for your USD 500 budget.", True), ("The pilot is inside your USD 500 budget.", False), ("We cannot do the pilot for your USD 500 budget.", False), ("Your budget is USD 500.", True)])
def test_their_budget_is_no_price_of_ours(text, wrong):
    from opagent import terms
    assert bool(terms.price_problems(text, SHOP, "supply-kit", theirs={500.0})) is (wrong if "Your budget is" not in text else bool(terms.price_problems(text, SHOP, "supply-kit", theirs={500.0})))


@pytest.mark.parametrize("text,only", [("Thanks for the update.", True), ("Hi Ann,\n\nThank you, noted.\n\nBest,\nIda Q.", True), ("Thanks, we will think about it.", True), ("Thanks, yes, go ahead.", False), ("Thanks. That is fine for us.", False), ("Yes.", False), ("Understood, please order it.", False), ("Thanks, no need to write on that day after all.", False)])
def test_thanks_agrees_to_nothing(text, only):
    from opagent.ownerwords import only_thanks
    assert only_thanks(text) is only


@pytest.mark.parametrize("text,changes", [("Please use the Blue workspace.", True), ("Please also add our second site.", True), ("Please go ahead.", False), ("Please send me the invoice when it is ready.", False)])
def test_a_wish_after_the_yes_is_a_change(text, changes):
    from opagent.ownerwords import changes_order
    assert changes_order(text) is changes


def test_the_order_is_for_what_they_said_yes_to(h):
    op = started(h)
    h.reply(PID, "Yes, we would like the pilot. Please go ahead.", event_id="y")
    op.s.upsert_pipe(PID, stage="pilot_signed", product_id="delivery-harness")
    check = lambda product_id: op.policy.evaluate(op.reg.agents["pilot"], "order_pilot", {"prospect_id": PID, "product_id": product_id, "decider_person_id": person(op), "request_text": "x"}, {"prospect_id": PID}).never  # noqa: E731
    assert any("they said yes to delivery-harness" in x for x in check("backlog-audit")) and not any("they said yes to" in x for x in check("delivery-harness"))


def test_a_word_after_an_opt_out_goes_to_the_owner(h):
    op = started(h)
    h.reply(PID, "Please stop emailing me. Do not contact me again.", event_id="stop")
    told = lambda: [a["args"] for a in op.s.q("SELECT args FROM approvals WHERE id LIKE 'after-opt-out:%'")]  # noqa: E731
    h.reply(PID, "Thank you.", event_id="ok")
    assert not told()
    n = len(h.world.mail)
    h.reply(PID, "We have changed our minds: yes, please go ahead with the pilot.", event_id="again")
    assert len(told()) == 1 and "changed our minds" in told()[0] and len(h.world.mail) == n and op.s.pipe(PID)["stage"] == "opted_out"


@pytest.mark.parametrize("domain,known", [(None, True), ("gmail.com", False), ("elsewhere.example", False)])
def test_a_colleague_nobody_told_us_about(h, domain, known):
    op = started(h)
    mine = domain or MARKET[0]["people"][0]["email"].partition("@")[2]
    h.event("mail.received", {"from": f"new.colleague@{mine}", "subject": "Re", "body": "Yes, please go ahead with the pilot."}, event_id="col")
    hit = op.s.one("SELECT prospect_id FROM messages WHERE direction='in' AND ref LIKE '%col%'")
    assert bool(hit) is known and (not known or hit["prospect_id"] == PID)


# --- practice market 11: 16 approved letters, and none left in 28 days -----------------------------------------------------------------------
@pytest.mark.parametrize("text", ["You write to customers from Tuesday to Saturday between 06:00 and 15:00 UTC and at no other time.", "Mails go out 06:00-15:00 UTC, not at other times.", "Write between 06:00 and 15:00, never at any other time."])
def test_no_other_time_is_an_only(text):
    from opagent import hours
    rule = [{"rule": text, "quotes": [text]}]
    assert hours.read(rule, "mail")[2] == (6 * 3600, 15 * 3600) and not any(hours.breaks(rule, "mail"))


def test_a_break_that_closes_the_whole_day_is_none():
    from opagent import hours
    rules = [{"rule": "Write only 06:00-15:00 UTC."}, {"rule": "No mails between 06:00 and 15:00."}, {"rule": "No mails between 12:00 and 13:00."}]
    assert hours.breaks(rules, "mail")[0] == [(12 * 3600, 13 * 3600)]
    day = 1_800_000_000.0
    assert hours.ever_open([None] * 7, [[]] * 7, day) is False and hours.ever_open(None, [[(0, 86400)]] * 7, day) is False and hours.ever_open(None, [[(0, 80000)]] * 7, day)


def test_rules_that_leave_nothing_open_do_not_silence_everybody(h, monkeypatch):
    from opagent import hours
    monkeypatch.setattr(hours, "breaks", lambda rules, about: [[(0, 86400)] for _ in range(7)] if about == "mail" else [[] for _ in range(7)])
    h.start(prospects=MARKET[:1])
    h.run_days(2)
    assert h.world.mail


def test_the_owner_hears_of_letters_that_stay(h):
    op = started(h)
    op.s.x("INSERT INTO outbox(key,kind,recipient,prospect_id,payload,step_id,created_at,status,last_error,next_attempt_at) VALUES('msg:x','message','ida',?,'{}','x',?,'pending','503 held: something odd',?)", PID, op.s.now, op.s.now + 90 * 86400)
    told = lambda: [a["summary"] for a in h.world.approvals.values() if "have not gone out for three days" in a["summary"]]  # noqa: E731
    while h.day < 3.5:
        h.tick(0.5)
    assert not told()
    while h.day < 9:
        h.tick(0.5)
    assert len(told()) == 1 and "something odd" in told()[0]


def test_a_free_mail_address_says_nothing_about_a_company(h):
    p = MARKET[0]
    h.start(prospects=[{**p, "people": [{**p["people"][0], "email": "ida@gmail.com"}]}, {**MARKET[1], "people": [{**MARKET[1]["people"][0], "email": "jo@only-here.example"}]}])
    d = h.app.bridge.directory
    assert d.company_by_domain("someone@gmail.com") is None and d.company_by_domain("x@only-here.example") == MARKET[1]["company"]["id"] and d.company_by_domain("x") is None


@pytest.mark.parametrize("reply,state", [("Thanks for the update.", "wait"), ("Yes, that is fine, go ahead.", None)])
def test_only_a_real_answer_accepts_a_new_price(h, reply, state):
    op = started(h)
    prod = op.reg.products["delivery-harness"]
    now = prod["offer"]["pilot"]["price_usd"]
    out = lambda body, ref: op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('out',?,?,?,'Re',?,?)", PID, person(op), op.s.now, body, ref)  # noqa: E731
    op.s.set_control("price_changes", [{"product": "delivery-harness", "old": [1, now - 100], "honour_quotes": False}])
    out(f"The pilot is ${now - 100:g}.", "p1")
    assert op.policy.new_price_state(PID, prod) == "tell"
    out(f"The pilot is now ${now:g}.", "p2")
    assert op.policy.new_price_state(PID, prod) == "wait"
    op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('in',?,?,?,'Re',?,'r')", PID, person(op), op.s.now, reply)
    assert op.policy.new_price_state(PID, prod) == state


# --- the third play: 16 of 20, and why not the others ------------------------------------------------------------------------------------
def test_a_month_of_open_times_is_shown_whole(h):
    from datetime import datetime, timedelta, timezone
    from opagent.context import _in_rows
    from operator_endpoint.worldread import label
    assert _in_rows(["09:00", "09:30", "10:00", "13:00", "14:00", "14:30"]) == ["09:00 to 10:00", "13:00", "14:00", "14:30"]
    op = started(h)
    first = datetime(2027, 3, 1, 9, tzinfo=timezone.utc)
    times = [label(first + timedelta(days=d, minutes=30 * k)) for d in range(28) if (first + timedelta(days=d)).weekday() < 5 for k in range(15) if (d + k) % 7]
    op.ctx.open_slots = lambda: times
    text, how = op.ctx.src_open_slots({}, {"prospect_id": PID}, "full", 1900)
    assert f"{len(times)} of {len(times)}" in how and all(f"{(first + timedelta(days=d)):%a} {(first + timedelta(days=d)).day} March" in text for d in range(26) if (first + timedelta(days=d)).weekday() < 5)


def test_a_time_that_is_not_open_names_those_that_are(h):
    op = started(h)
    slots = ["Fri 28 January 2028 13:00 UTC", "Fri 28 January 2028 13:30 UTC", "Fri 4 February 2028 12:30 UTC", "Mon 24 January 2028 12:30 UTC"]
    op.policy.calendar = type("C", (), {"slots": lambda self: slots, "when": lambda self, s: 9e9})()
    why = lambda slot: " ".join(op.policy.evaluate(op.reg.agents["conversation"], "book_call", {"prospect_id": PID, "person_id": person(op), "slot": slot, "reason": "x"}, {"prospect_id": PID}).never)  # noqa: E731
    assert "open then: Fri 28 January 2028 13:00 UTC, Fri 28 January 2028 13:30 UTC" in why("Fri 28 January 2028 12:30 UTC") and "Fri 4 February 2028 12:30 UTC" in why("Fri 21 January 2028 12:30 UTC")


@pytest.mark.parametrize("words,stands", [("Tell them the new figure plainly. You need not wait for a second yes, but if they object, stop.", True), ("Their yes stands.", True), ("Don't ask them again.", True),
                                          ("Ask everybody for a new yes.", False), ("Do not write to anybody specially.", False), ("Tell them, and wait for their yes.", False)])
def test_the_owner_may_say_that_a_yes_stands(h, words, stands):
    from operator_endpoint.bridge import _YES_STANDS
    assert bool(_YES_STANDS.search(words)) is stands
    op = started(h)
    prod = op.reg.products["delivery-harness"]
    now = prod["offer"]["pilot"]["price_usd"]
    op.s.set_control("price_changes", [{"product": "delivery-harness", "old": [1, now - 100], "honour_quotes": False, "yes_stands": stands}])
    for n, price in enumerate((now - 100, now)):
        assert n == 0 or op.policy.new_price_state(PID, prod) == "tell"                      # they hear the new price in any case
        op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('out',?,?,?,'Re',?,?)", PID, person(op), op.s.now, f"The pilot is ${price:g}.", f"p{n}")
    assert op.policy.new_price_state(PID, prod) == (None if stands else "wait")


# --- Gemini's third reading: rules in ordinary words ---------------------------------------------------------------------------------------
H9, H17 = 9 * 3600, 17 * 3600


@pytest.mark.parametrize("text,open_at,shut_at", [
    ("Please don't email us between 07:00 and 08:00 UTC, we're fine at any other time.", [(1, 10)], [(1, 7.5)]), ("Please don't hesitate to email us between 08:00 and 18:00 UTC.", [(1, 10), (1, 20)], []),
    ("I don't mind if you write on weekends.", [(5, 10), (1, 10)], []), ("Mails are not banned on Fridays anymore.", [(4, 10)], []), ("The only time you may not write is Friday afternoon after 13:00 UTC.", [(1, 10), (2, 20)], []),
    ("Do not write on weekends or between 12:00 and 13:00 UTC.", [(1, 10)], [(5, 10), (1, 12.5)]), ("No calls before 10am UTC and no emails before 8am UTC.", [(1, 9)], [(1, 7)]), ("No mails save for 10:00 to 12:00 UTC.", [(1, 11)], [(1, 15)]),
    ("Write only 09:00-17:00 UTC. Never write between 09:00 and 13:00. Never write between 13:00 and 17:00.", [(1, 10), (1, 15)], [(1, 20)]), ("Never write before 9:00.", [(1, 10)], [(1, 8)])])
def test_hours_in_ordinary_words(text, open_at, shut_at):
    from datetime import datetime, timezone
    from opagent import hours
    rules = [{"rule": text, "quotes": [text]}]
    week, stops = hours.read(rules, "mail"), hours.breaks(rules, "mail")
    at = lambda d, x: datetime(2027, 3, 1 + d, tzinfo=timezone.utc).timestamp() + x * 3600  # noqa: E731
    ok = lambda d, x: hours.is_open(week, at(d, x)) and hours.in_break(stops, at(d, x)) is None  # noqa: E731
    assert all(ok(*m) for m in open_at) and not any(ok(*m) for m in shut_at)


@pytest.mark.parametrize("text,who", [("We sell to anyone, not banks.", ["banks"]), ("We sell to anyone save for banks.", ["banks"]), ("We sell to anyone, not just banks.", []), ("Nothing stops us selling to banks.", []), ("We never hesitate to sell to banks.", []),
                                      ("We never sell to banks; wait, actually we do sell to banks.", []), ("We don't sell to companies outside Europe.", []), ("We sell to anyone who asks, not to waste time.", []), ("We never sell to banks.", ["banks"])])
def test_who_a_rule_keeps_out(text, who):
    from opagent.learned import excluded_phrases
    assert [x["words"] for x in excluded_phrases(text)] == who



def compiled(text, value=None):
    from pathlib import Path
    import yaml
    from opagent import learned
    here = Path(learned.__file__).resolve().parent.parent / "registry/rulekinds/learned-rule-kinds.yaml"
    return learned.compile_rules([{"id": "L1", "rule": text, "quotes": [text], "value": value, "confirmed": True, "learned_at_days": 0}], yaml.safe_load(here.read_text(encoding="utf-8"))["kinds"])


@pytest.mark.parametrize("text,value,kind,limit", [("Discount ceiling is 10%.", 10, "max_percent_near", 10), ("Any quote over $5,000 needs the owner's signature.", 5000, "amount_over", 5000), ("Don't stop at two pilots a month; push for five.", None, None, None)])
def test_numbers_of_a_rule(text, value, kind, limit):
    got = [(c["kind"]["check"], c["limit"]) for c in compiled(text, value) if c["kind"]]
    assert ((kind, limit) in got) if kind else not [g for g in got if "orders" in g[0]]


@pytest.mark.parametrize("body,breaks", [("We're happy to talk today and start the pilot in 3 weeks.", False), ("Do not expect us to start next week; we need 10 working days.", False), ("We can start the pilot next week.", True)])
def test_notice_and_the_word_today(body, breaks):
    from opagent import learned
    c = next(c for c in compiled("A pilot needs 10 working days of notice.", 10) if c["kind"] and c["kind"]["check"] == "min_days_promised")
    assert bool(learned.check(c, "send_message", {"body": body, "kind": "reply"}, {})) is breaks


@pytest.mark.parametrize("profile,held", [("A public library service in York.", False), ("A public sector bank in York.", True), ("A betting firm.", True)])
def test_one_common_word_holds_nobody(profile, held):
    from opagent import learned
    cs = [c for t in ("We never sell to public sector banks.", "We never sell to betting shops.") for c in compiled(t) if c["kind"]]
    assert any(learned.check(c, "send_message", {"body": "Hi", "kind": "first"}, {"profile": profile}) for c in cs) is held


# --- Fable's eighth reading ------------------------------------------------------------------------------------------------------------------
def test_an_item_for_the_owner_is_never_given_up(h):
    op = started(h)
    h.world.outages["approvals"] = [(h.day, h.day + 6, "503")]
    op._ask_approval("late#0", "late", 0, "conversation", "send_message", {"prospect_id": PID, "person_id": person(op), "subject": "Re", "body": "Here you are.", "kind": "reply"}, [])
    while h.day < 9:
        h.tick(0.25)
    assert [a for a in h.world.approvals.values() if a["external_id"] == "late#0"]


def test_a_change_in_words_carries_the_owners_word_on_old_yeses(h):
    op = started(h)
    b = h.app.bridge
    b._price_change("ev1", {"product_id": "delivery-harness", "pilot_price_usd": 950, "yes_stands": True, "_at": op.s.now}, "why", "day 1")
    assert op.s.get_control("price_changes")[-1]["yes_stands"] is True and op.policy.yes_stands("delivery-harness")


def test_a_number_with_its_thousands():
    from opagent.discovery import NUMBER, number_of
    assert [number_of(m.group(1)) for m in NUMBER.finditer("5,000 or 2,5 or 12,500.50 or 10% or 7")] == [5000, 2.5, 12500.5, 10, 7]


@pytest.mark.parametrize("text", ["Mails weekdays 09:00-17:00, the owner doesn't mind a short notice.", "Mails weekdays 09:00-17:00 and Fridays are not a problem."])
def test_an_idle_no_beside_the_hours_leaves_them(text):
    from opagent import hours
    assert hours.read([{"rule": text}], "mail")[0] == (H9, H17)
