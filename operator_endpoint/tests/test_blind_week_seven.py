"""Blind practice week 7 (25 Dec 2026): the owner takes calls at other hours on other days. No model calls."""
from .test_blind_week_five import week
from .test_writing_hours import h, with_rules  # noqa: F401


def offered(h, text):  # noqa: F811
    h.start()
    cal, all_of = week(h)
    with_rules(h, text)
    return sorted(all_of[x]["start"][8:16] for x in cal.slots())


def test_only_the_hours_of_that_day_are_offered(h):  # noqa: F811
    assert offered(h, "Sales calls only Monday and Wednesday from 10:00 to 11:00 UTC, and Tuesday from 12:00 to 13:00 UTC.") == \
        ["28T10:00", "28T10:30", "29T12:00", "29T12:30", "30T10:00", "30T10:30"]


def test_a_call_that_would_run_over_the_end_is_not_offered(h):  # noqa: F811
    assert offered(h, "Sales calls only on Monday from 10:00 to 11:45 UTC.") == ["28T10:00", "28T10:30", "28T11:00"]
