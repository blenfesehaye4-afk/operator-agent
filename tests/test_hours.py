"""The owner's hours, read out of rules in words (practice week 3, 24 Dec 2026: three mails outside them)."""
from datetime import datetime, timezone

import pytest

from opagent import hours

W = (8 * 3600, 19 * 3600)
F = hours.FULL
WEEK = [W] * 5 + [None, None]


def week(text, about="mail", **more):
    return hours.read([{"rule": text, **more}], about)


@pytest.mark.parametrize("text, want", [
    ("Write only Monday to Friday between 08:00 and 19:00 UTC.", WEEK),
    ("Mails go out on weekdays from 8am to 7pm.", WEEK),
    ("Do not write outside Mon-Fri, 08:00-19:00 UTC.", WEEK),
    ("Send messages only between 8 and 19 UTC.", [W] * 7),
    ("Never e-mail anyone at the weekend.", [F] * 5 + [None, None]),
    ("No mails before 08:00 or after 19:00.", [W] * 7),
    ("Never write on a Friday after 15:00.", [F] * 4 + [(0, 15 * 3600)] + [F] * 2),
    ("Only write in business days.", [F] * 5 + [None, None]),
    ("Write only from 1 to 5 pm on Tuesdays.", [None, (13 * 3600, 17 * 3600)] + [None] * 5),
])
def test_a_limit_in_words_is_read(text, want):
    assert week(text) == want


@pytest.mark.parametrize("text", [
    "One first message per person.",
    "At most two follow-ups while they have not answered, at least two days apart.",
    "If someone writes on a Friday, do not answer with a price.",
    "Weekends, Idris reads his mails and his queue once in the morning.",
    "Never write twice on the same day, Monday or not.",
    "Send between 2 and 5 days after the first message.",
    "Monday is a good day to write.",
    "Write only between 9 and 17 Berlin time.",
    "Never write to more than 3 people, not on Fridays either.",
    "Write only 08:00 to 19:00 UTC+3.",
    "Quote only the prices in the brief.",
])
def test_what_is_not_a_clear_limit_stays_with_the_agents(text):
    assert week(text) is None


def test_calls_have_their_own_days():
    text = "Never put a call on a Friday. Monday to Thursday, any free slot is fine. Weekends, Idris reads his approval queue once in the morning."
    assert week(text, "call") == [F] * 4 + [None] + [F] * 2 and week(text, "mail") is None
    assert week("Write only Monday to Friday between 08:00 and 19:00 UTC.", "call") is None
    assert week("Fridays are his no-meetings day, but the calendar still shows them as free.", "call")[4] is None


def test_rules_add_up_a_replaced_one_does_not_count_and_a_contradiction_is_not_enforced():
    a, b = {"rule": "Write only Monday to Friday."}, {"rule": "Never write after 17:00 UTC."}
    assert hours.read([a, b], "mail") == [(0, 17 * 3600)] * 5 + [None, None]
    assert hours.read([a, {**b, "superseded_by": "L9"}], "mail") == [F] * 5 + [None, None]
    assert hours.read([a, {"rule": "Write only on Saturday."}], "mail") is None


def test_open_closed_and_when_it_opens_again():
    at = lambda d, h, m=0: datetime(2027, 1, d, h, m, tzinfo=timezone.utc).timestamp()      # noqa: E731  (1 Jan 2027 is a Friday)
    assert hours.is_open(WEEK, at(1, 8)) and hours.is_open(WEEK, at(1, 18, 59)) and hours.is_open(None, at(2, 3))
    assert not hours.is_open(WEEK, at(1, 19)) and not hours.is_open(WEEK, at(1, 7, 59)) and not hours.is_open(WEEK, at(2, 10))
    assert not hours.is_open(WEEK, at(1, 18, 50), margin=900) and hours.is_open([F] * 7, at(1, 23, 59), margin=900)
    assert hours.next_open(WEEK, at(1, 19)) == at(4, 8) and hours.next_open(WEEK, at(4, 6)) == at(4, 8)
