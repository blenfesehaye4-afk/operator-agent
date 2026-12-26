"""25 Dec 2026, blind practice week 7 (a mobile canning line; nobody here had read the market). What it found: call hours that differ from day to day
were read as those of the first days, so a call was booked at a closed hour and the open ones were hidden; a buyer who had said yes was never
asked again; a buyer who went quiet after a full answer ended with the owner."""
import pytest

from opagent import hours
from test_blind_week_three import quiet, reminders, sent
from test_practice_week_four import wrote

H = 3600
BLOCKS = "Morwenna takes sales calls only inside her desk blocks: Monday, Wednesday and Friday from 10:00 to 12:00 UTC, and Tuesday and Thursday from 14:00 to 16:00 UTC."


def rule(text):
    return {"id": "L1", "rule": text, "quotes": [text]}


def week(text, about="call"):
    w = hours.read([rule(text)], about)
    return w and [None if x is None else (x[0] / H, x[1] / H) for x in w]


def stops(text, about="call"):
    return [[(a / H, b / H) for a, b in x] for x in hours.breaks([rule(text)], about)]


A, B = (10, 12), (14, 16)


@pytest.mark.parametrize("text, about, want", [
    (BLOCKS, "call", [A, B, A, B, A, None, None]),
    ("Calls: 10:00-12:00 on Monday and Friday, 14:00-16:00 on Tuesday.", "call", [A, B, None, None, A, None, None]),
    ("On weekdays calls only 10:00-12:00 on Monday and 14:00-16:00 on Tuesday.", "call", [A, B, None, None, None, None, None]),
    ("Emails go out Monday to Thursday 09:00-17:00 and Friday until 13:00.", "mail", [(9, 17)] * 4 + [(9, 13), None, None]),
    ("Emails only every day 9:00-17:00, Friday 9:00-12:00.", "mail", [(9, 17)] * 4 + [(9, 12)] + [(9, 17)] * 2),
    ("Emails only on weekdays 08:00-18:00 and Saturdays 10:00-12:00.", "mail", [(8, 18)] * 5 + [A, None]),
    ("Emails only Monday to Friday between 09:00 and 17:30 UTC.", "mail", [(9, 17.5)] * 5 + [None, None]),
    ("Calls only Monday 10:00-12:00 and Tuesday 14:00-16:00 UTC+2.", "call", None)])
def test_every_day_has_its_own_hours(text, about, want):
    assert week(text, about) == want and not any(stops(text, about))


@pytest.mark.parametrize("text, want, gaps", [
    ("Calls only between 09:00 and 12:00 and between 14:00 and 17:00.", [(9, 17)] * 7, [[(12, 14)]] * 7),
    ("Calls only on Tuesday 9:00-11:00 and 13:00-15:00, and Thursday 10:00-12:00.", [None, (9, 15), None, A, None, None, None], [[], [(11, 13)], [], [], [], [], []]),
    ("Calls only between 09:00 and 12:00 and between 12:00 and 17:00.", [(9, 17)] * 7, [[]] * 7),
    ("No calls Monday 9:00-10:00 or Thursday 14:00-15:00.", None, [[(9, 10)], [], [], [(14, 15)], [], [], []]),
    ("No calls between 12:00 and 13:00 and between 16:00 and 17:00.", None, [[(12, 13), (16, 17)]] * 7)])
def test_what_lies_between_two_stretches_is_a_break(text, want, gaps):
    assert week(text) == want and stops(text) == gaps


def test_two_rules_about_the_same_blocks_leave_them_open():
    more = "A call has to start and finish inside one block, so the last start is 11:30 on Monday, Wednesday and Friday and 15:30 on Tuesday and Thursday."
    w = hours.read([rule(BLOCKS), {**rule(BLOCKS), "quotes": [BLOCKS, more]}, rule("The calendar shows the rest of 08:30 to 16:30 as free.")], "call")
    assert w[3] == (14 * H, 16 * H) and w[0] == (10 * H, 12 * H) and w[5] is None


# --- who went quiet -------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("last", ["The one thing still open on my side is whether the beer is cold. Once I have that, I will pass the order on.", "Please confirm the address.", "Once I have that, I will pass the order on.",
                                  "What is still missing are the measures of the hall."])
def test_a_message_that_waits_for_their_word_without_a_question_mark_is_followed_up(tmp_path, last):
    w, pid, who = quiet(tmp_path, body=last)
    w.go(1.2 + w.op._followup_gap() / 86400 + 0.05)
    assert reminders(w) == 1


def test_an_answer_that_asked_nothing_is_followed_up_after_twice_the_time(tmp_path):
    w, pid, who = quiet(tmp_path, body="A second tank on the same day is possible only after the pilot.")
    w.op._followup_gap = lambda: 1.5 * 86400
    gap = 1.5
    w.go(1.2 + 2 * gap - 0.1)
    assert reminders(w) == 0
    w.go(1.2 + 2 * gap + 0.05)
    assert reminders(w) == 1
    w.approve_all()
    w.go(6.95)
    assert w.stage(pid) == "silent"


def test_with_a_long_gap_the_last_day_that_still_helps_is_used(tmp_path):
    w, pid, who = quiet(tmp_path, body="A second tank on the same day is possible only after the pilot.")
    w.go(5.2)
    assert w.op._followup_gap() == 3 * 86400 and reminders(w) == 0
    w.go(5.3)
    assert reminders(w) == 1


def test_nobody_who_signed_is_asked_what_they_want_next(tmp_path):
    w, pid, who = quiet(tmp_path, body="Your pilot waits for a free place.")
    w.op.s.x("UPDATE pipeline SET stage='pilot_signed' WHERE prospect_id=?", pid)
    w.go(5.6)
    assert reminders(w) == 0


@pytest.mark.parametrize("words, stage", [
    ("Yes - book us in for the CanDay pilot at the price you gave.", "handed_to_owner"), ("If we wouldn't pay twice, my yes stands and you needn't wait for another word from me.", "handed_to_owner"),
    ("Let's go ahead with the pilot at list price.", "handed_to_owner"), ("We are not ready to order a pilot.", "silent"), ("Once the board says yes to a pilot I will write.", "silent"), ("Yes, that is me.", "silent")])
def test_a_yes_that_led_to_nothing_is_the_owners_to_know(tmp_path, words, stage):
    w, pid, who = quiet(tmp_path)
    w.op.s.x("UPDATE messages SET body=? WHERE direction='in' AND prospect_id=?", words, pid)
    for day in (1.2 + w.op._followup_gap() / 86400 + 0.05, 4.0, 6.95):
        w.go(day)
        w.approve_all()
    assert reminders(w) == 1 and w.stage(pid) == stage


def test_the_record_says_who_ends_with_the_owner():
    from helpers_b21 import ROOT
    text = " ".join((ROOT / "registry" / "agents" / "conversation.yaml").read_text(encoding="utf-8").split())
    for line in ("a wish to the owner goes before this: stage handed_to_owner", "asks to hear from us then: stage handed_to_owner", "answer, and set pilot_signed in the same step"):
        assert line in text


# --- the same week played again: what a colleague said about this customer --------------------------------------------------------
TERMS = ("Apart from any company I name separately, none of the names you gave me has an account with us or any agreed terms: each would be a new customer on list prices. " + "Our office is open on weekdays and somebody always answers the phone there. " * 10 +
         "Clause 7 of our standard terms covers it. If a canning day is stopped or spoiled by a fault on our line, we come back and run it again and the customer pays nothing further: the price covers the return day. "
         "What we do not do is pay for the customer's drink. The liquid stays at the customer's risk throughout, and our liability stops at the price of the day. "
         "If the day fails because the tank was not cold, that is the customer's side and a second visit is charged. I send the full terms to anyone who asks. "
         "The invoice goes out when the order is placed and is payable within 14 days, by bank transfer or card.")
ASKED = "Say the seamer jams on your side and the day has to be run again. Do we pay for a second day?"


def team_said(w, pid, body, budget=3200):
    w.op.s.x("INSERT INTO staff_qa(cycle,topic,person_id,question,answer,at) VALUES(-2,?,?,?,?,?)", f"customer:{pid}", "lucinda", "What terms should I tell them?", TERMS, 86400.0)
    env = {"prospect_id": pid, "staff_directory": [{"id": "lucinda", "name": "Lucinda", "role": "office"}], "reply": {"subject": "", "body": body}}
    return w.op.ctx.src_owner_people({}, env, "full", budget)[0]


def test_a_colleagues_long_answer_keeps_what_the_customer_asks_now(tmp_path):
    w, pid, who = quiet(tmp_path)
    text = team_said(w, pid, ASKED)
    assert "the customer pays nothing further" in text and "a second visit is charged" in text and text.count("answers the phone") < 10 and "[...]" in text


def test_the_records_have_room_for_it_and_ask_again_when_a_no_does_not_fit():
    import yaml
    from helpers_b21 import ROOT
    for name, line in (("conversation", "an answer whose reason does not fit what this customer said"), ("pilot", "a no whose reason does not fit what this team said")):
        rec = yaml.safe_load((ROOT / "registry" / "agents" / f"{name}.yaml").read_text(encoding="utf-8"))
        assert next(x for x in rec["context_recipe"]["sources"] if x["name"] == "owner_people")["budget_chars"] >= 3000 and line in " ".join(rec["instructions"].split())
