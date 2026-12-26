"""25 Dec 2026, after a reading of version 6 by a judge (Claude Fable) who would not have let it run: a sentence about what one pilot holds was read as a
limit on all orders and would have stopped them, common ways to say a real limit were not read, a colleague's wrong number put an end to one the owner had
confirmed, days named behind two stretches of hours were lost, and a buyer to whom we owed an answer was reminded. Many of these sentences are
the judge's own; what still is not read stands in docs/KNOWN_GAPS.md."""
import pytest
import yaml

from helpers_b21 import ROOT, World
from opagent import executor as X
from opagent import hours
from opagent import learned as L
from test_blind_week_three import quiet, reminders
from test_places_in_a_period import placed, ready
from test_review_gemini_v6 import with_rule

KINDS = yaml.safe_load((ROOT / "registry" / "rulekinds" / "learned-rule-kinds.yaml").read_text(encoding="utf-8"))["kinds"]


def in_words(text, about):
    """The week a sentence allows, day by day: "Mo-Fr 9-17!12-13, Sa-Su -" is nine to five without the hour after twelve, and nothing at the weekend."""
    rule, f = [{"id": "L1", "rule": text, "quotes": [text]}], lambda t: f"{t / 3600:g}"      # noqa: E731
    w, b, names = hours.read(rule, about), hours.breaks(rule, about), "Mo Tu We Th Fr Sa Su".split()
    if w is None and not any(b):
        return "any"
    day = [("all" if w is None else "-" if w[d] is None else f"{f(w[d][0])}-{f(w[d][1])}") + "".join(f"!{f(p)}-{f(q)}" for p, q in b[d]) for d in range(7)]
    out, i = [], 0
    while i < 7:
        j = i
        while j < 6 and day[j + 1] == day[i]:
            j += 1
        out.append((names[i] if i == j else f"{names[i]}-{names[j]}") + " " + day[i])
        i = j + 1
    return ", ".join(out)


HOURS = [
    ('Calls are Monday to Thursday 09:00-17:00, Friday until 13:00.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Calls only Monday to Thursday from 9:00 to 17:00 and Friday until 13:00.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Calls only between 09:00 and 12:00 and between 13:00 and 17:00.', 'Mo-Su 9-17!12-13', 'any'),
    ('Calls are possible from 9:00 to 12:00 and from 14:00 to 17:00, Monday to Friday.', 'Mo-Fr 9-17!12-14, Sa-Su -', 'any'),
    ('Write only between 08:00 and 12:00 and 13:00 and 18:00 UTC.', 'any', 'Mo-Su 8-18!12-13'),
    ('Calls on Monday and Friday from 10:00 to 12:00, and Tuesday from 14:00 to 16:00.', 'Mo 10-12, Tu 14-16, We-Th -, Fr 10-12, Sa-Su -', 'any'),
    ('Calls 10:00-12:00 on Monday and 14:00-16:00 on Tuesday.', 'Mo 10-12, Tu 14-16, We-Su -', 'any'),
    ('No calls on Monday before 12:00.', 'Mo 12-24, Tu-Su 0-24', 'any'),
    ('No calls between 12:00 and 13:00, and none after 17:00.', 'Mo-Su 0-17!12-13', 'any'),
    ('Calls only on weekdays 09:00-17:00, lunch break 12:00-13:00.', 'Mo-Fr 9-17!12-13, Sa-Su -!12-13', 'any'),
    ('Calls are 09:00-17:00 with a lunch break from 12:00 to 13:00.', 'Mo-Su 9-17!12-13', 'any'),
    ('We take calls 9:00-17:00, but not between 12:00 and 13:00.', 'Mo-Su 9-17!12-13', 'any'),
    ('No calls from 12:00 to 13:00 or from 17:00 to 18:00.', 'Mo-Su all!12-13!17-18', 'any'),
    ('Calls only Tuesday 10:00-12:00 and Thursday 14:00-16:00.', 'Mo -, Tu 10-12, We -, Th 14-16, Fr-Su -', 'any'),
    ('Calls only Tuesday 10:00-12:00, Thursday 14:00-16:00 and Friday 9:00-11:00.', 'Mo -, Tu 10-12, We -, Th 14-16, Fr 9-11, Sa-Su -', 'any'),
    ('Calls only on Tuesdays, Wednesdays and Thursdays between 10:00 and 15:00.', 'Mo -, Tu-Th 10-15, Fr-Su -', 'any'),
    ('Calls only Mon-Thu 9:00-17:00; Fri 9:00-13:00.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Call hours: Mon-Thu 09:00-17:00, Fri 09:00-13:00.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Call hours: Monday 09:00-12:00, Wednesday 13:00-17:00, Friday 09:00-11:00.', 'Mo 9-12, Tu -, We 13-17, Th -, Fr 9-11, Sa-Su -', 'any'),
    ('Emails only on weekdays between 08:00 and 18:00, on Friday only until 15:00.', 'any', 'Mo-Th 8-18, Fr 8-15, Sa-Su -'),
    ('Write Monday to Friday between 08:00 and 19:00 UTC, on Saturday from 09:00 to 12:00 UTC.', 'any', 'Mo-Fr 8-19, Sa 9-12, Su -'),
    ('Write only Monday to Friday between 08:00 and 19:00 UTC.', 'any', 'Mo-Fr 8-19, Sa-Su -'),
    ('Calls are held Monday to Wednesday 10:00-16:00 and never on Friday.', 'Mo-We 10-16, Th-Su -', 'any'),
    ('The owner takes calls from 10:00 to 12:00 and from 15:00 to 17:00.', 'Mo-Su 10-17!12-15', 'any'),
    ('Calls between 09:00 and 11:00 or between 15:00 and 17:00 only.', 'Mo-Su 9-17!11-15', 'any'),
    ('Calls only from 9am to 12pm and 2pm to 5pm.', 'Mo-Su 9-17!12-14', 'any'),
    ('Calls only from 9am to noon and 1pm to 5pm, Monday to Thursday.', 'Mo-Th 9-17!12-13, Fr-Su -', 'any'),
    ('No calls 12:00-13:00 on weekdays and no calls at all on Saturday and Sunday.', 'Mo-Fr 0-24!12-13, Sa-Su -', 'any'),
    ('Calls: weekdays 09:00-17:00 except Wednesday 09:00-12:00.', 'Mo-Tu 9-17, We 9-12, Th-Fr 9-17, Sa-Su -', 'any'),
    ('Calls only weekdays 09:00-17:00, Wednesdays 09:00-12:00.', 'Mo-Tu 9-17, We 9-12, Th-Fr 9-17, Sa-Su -', 'any'),
    ('Calls are fine Monday 14:00-18:00, Tuesday to Thursday 09:00-18:00, Friday 09:00-12:00.', 'Mo 14-18, Tu-Th 9-18, Fr 9-12, Sa-Su -', 'any'),
    ('Calls only between 10:00 and 16:00; a call lasts 30 minutes.', 'Mo-Su 10-16', 'any'),
    ('Demos only on Tuesday and Thursday, 10:00-11:00 or 15:00-16:00.', 'Mo -, Tu 10-16!11-15, We -, Th 10-16!11-15, Fr-Su -', 'any'),
    ('Emails go out 08:00-12:00 and 14:00-18:00 only.', 'any', 'Mo-Su 8-18!12-14'),
    ('Do not write between 12:00 and 14:00 or between 18:00 and 08:00.', 'any', 'Mo-Su all!0-8!12-14!18-24'),
    ('Never write between 22:00 and 06:00.', 'any', 'Mo-Su 6-22'),
    ('No emails 12:00-13:00, no calls 16:00-18:00.', 'Mo-Su all!16-18', 'Mo-Su all!12-13'),
    ('Calls only in the afternoon, 13:00-17:00, and on Friday in the morning, 09:00-12:00.', 'Mo-Th 13-17, Fr 9-12, Sa-Su 13-17', 'any'),
    ('Calls Monday to Friday 09:00-17:00; on the 24th only 09:00-12:00.', 'Mo-Fr 9-17, Sa-Su -', 'any'),
    ('Meetings are 10:00-12:00 Mon/Wed/Fri and 14:00-16:00 Tue/Thu.', 'Mo 10-12, Tu 14-16, We 10-12, Th 14-16, Fr 10-12, Sa-Su -', 'any'),
    ('Calls Monday-Friday 9:00-17:00 CET and Saturday 10:00-12:00 CET.', 'any', 'any'),
    ('Calls only Monday to Friday 09:00 to 17:00 UTC, Friday to 13:00 UTC.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Calls only 08:30-12:00 and 13:30-17:00 UTC.', 'Mo-Su 8.5-17!12-13.5', 'any'),
    ('Calls are only Monday, Tuesday and Thursday; Thursday only 09:00-11:00 and the other days 13:00-17:00.', 'Mo-Tu 13-17, We -, Th 9-11, Fr-Su -', 'any'),
    ('Call slots: Tue 10:00-10:30, Tue 14:00-14:30, Thu 11:00-11:30.', 'Mo -, Tu 10-14.5!10.5-14, We -, Th 11-11.5, Fr-Su -', 'any'),
    ('Calls only from 10:00 to 12:00 on Monday to Wednesday and from 13:00 to 15:00 on Thursday and Friday.', 'Mo-We 10-12, Th-Fr 13-15, Sa-Su -', 'any'),
    ('Calls weekdays 09:00-12:00. Emails weekdays 08:00-18:00.', 'Mo-Fr 9-12, Sa-Su -', 'Mo-Fr 8-18, Sa-Su -'),
    ('Send emails only from 8:00 to 18:00 Monday to Thursday and from 8:00 to 14:00 on Fridays.', 'any', 'Mo-Th 8-18, Fr 8-14, Sa-Su -'),
    ('Calls only 09:00-17:00, Friday till 14:00, never on Wednesday.', 'Mo-Tu 9-17, We -, Th 9-17, Fr 9-14, Sa-Su 9-17', 'any'),
    ('We write between 9:00 and 17:00 on weekdays, and on Saturdays until 12:00.', 'any', 'Mo-Fr 9-17, Sa 9-12, Su -'),
    ('Calls only Monday to Thursday 09:00-17:00. Friday until 13:00.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Calls are Monday to Friday, 09:00-12:30 and 13:30-17:00.', 'Mo-Fr 9-17!12.5-13.5, Sa-Su -', 'any'),
    ('Emails only 9:00-17:00, calls only 10:00-16:00.', 'Mo-Su 10-16', 'Mo-Su 9-17'),
    ('Calls only 10:00-16:00 and emails only 9:00-17:00.', 'Mo-Su 10-16', 'Mo-Su 9-17'),
    ('Calls only between 14:00 and 16:00 on Mondays, 10:00 and 12:00 on other days.', 'Mo 14-16, Tu-Fr 10-12, Sa-Su -', 'any'),
    ('Calls on weekdays from 09:00 to 17:00 and at the weekend from 10:00 to 12:00.', 'Mo-Fr 9-17, Sa-Su 10-12', 'any'),
    ('Calls only Monday 9:00-12:00 and 14:00-17:00, Tuesday to Friday 9:00-17:00.', 'Mo 9-17!12-14, Tu-Fr 9-17, Sa-Su -', 'any'),
    ('Emails on weekdays between 08:00 and 18:00, on Friday until 15:00.', 'any', 'Mo-Th 8-18, Fr 8-15, Sa-Su -'),
    ('Calls Monday to Friday 09:00-17:00, but on Fridays only until 13:00.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Calls Monday to Friday 09:00-17:00, on Fridays until 13:00.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Calls only Monday to Friday 09:00-17:00, Friday 09:00-13:00.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Calls are Monday to Friday from 9:00 to 17:00, and on Friday from 9:00 to 13:00.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Calls only on weekdays 09:00-17:00, and Friday until 13:00.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Calls are weekdays 9:00-17:00, Fridays until 1 pm.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Calls weekdays 09:00-17:00, Fridays till 13:00.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Calls only Monday to Thursday between 09:00 and 17:00, and on Friday between 09:00 and 13:00.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Calls from 09:00 to 17:00 Monday to Thursday, and until 13:00 on Friday.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Calls from 09:00 to 17:00 Monday to Thursday and from 09:00 to 13:00 on Friday.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Calls only from 09:00 to 17:00, Monday to Thursday; on Friday until 13:00.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Calls are 9:00 to 12:00 and 14:00 to 17:00, Monday to Friday.', 'Mo-Fr 9-17!12-14, Sa-Su -', 'any'),
    ('Calls 9:00-12:00 and 13:00-17:00 on weekdays.', 'Mo-Fr 9-17!12-13, Sa-Su -', 'any'),
    ('Calls only 9:00-12:00 and 13:00-17:00 on weekdays.', 'Mo-Fr 9-17!12-13, Sa-Su -', 'any'),
    ('Calls only on weekdays, 9:00-12:00 and 13:00-17:00.', 'Mo-Fr 9-17!12-13, Sa-Su -', 'any'),
    ('Calls only 9:00-12:00 and 13:00-17:00, weekdays only.', 'Mo-Fr 9-17!12-13, Sa-Su -', 'any'),
    ('Our call hours are 09:00-12:00 and 13:00-17:00 (Mon-Fri).', 'Mo-Fr 9-17!12-13, Sa-Su -', 'any'),
    ('Write between 08:00 and 12:00 and between 13:00 and 18:00, Monday to Friday only.', 'any', 'Mo-Fr 8-18!12-13, Sa-Su -'),
    ('Write only between 08:00 and 12:00 and between 13:00 and 18:00 from Monday to Friday.', 'any', 'Mo-Fr 8-18!12-13, Sa-Su -'),
    ('Emails 08:00-12:00 and 13:00-18:00 on working days.', 'any', 'Mo-Fr 8-18!12-13, Sa-Su -'),
    ('Calls on Tuesday and Thursday only, 10:00-12:00 and 14:00-16:00.', 'Mo -, Tu 10-16!12-14, We -, Th 10-16!12-14, Fr-Su -', 'any'),
    ('Calls only 10:00-12:00 Tuesday, 14:00-16:00 Thursday.', 'Mo -, Tu 10-12, We -, Th 14-16, Fr-Su -', 'any'),
    ('Calls only Tuesday 10:00-12:00 and 14:00-16:00 and Thursday 10:00-12:00.', 'Mo -, Tu 10-16!12-14, We -, Th 10-12, Fr-Su -', 'any'),
    ('Calls 09:00-17:00 Monday to Thursday, 09:00-13:00 Friday.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Calls: 09:00-17:00 (Mon-Thu), 09:00-13:00 (Fri).', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Calls are possible Monday 13:00-17:00 and the rest of the week 09:00-17:00.', 'Mo 13-17, Tu-Fr 9-17, Sa-Su -', 'any'),
    ('Calls only between 9:00 and 17:00, a call lasts 45 minutes, and on Friday until 12:00.', 'Mo-Th 9-17, Fr 9-12, Sa-Su 9-17', 'any'),
    ('Calls only 10:00-12:00; on Monday also 14:00-16:00.', 'Mo 10-16!12-14, Tu-Su 10-12', 'any'),
    ('Calls only 10:00-12:00, on Monday also 14:00-16:00.', 'Mo 10-16!12-14, Tu-Su 10-12', 'any'),
    ('Calls 10:00-12:00 every day and also 14:00-16:00 on Monday.', 'Mo 10-16!12-14, Tu-Su 10-12', 'any'),
    ('Calls only between 10:00 and 12:00, except Monday, when 14:00 to 16:00 works too.', 'Mo 10-16!12-14, Tu-Su 10-12', 'any'),
    ('Calls only Monday to Friday 9:00-17:00, no calls on Friday after 13:00.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('No calls before 10:00 on Mondays and none after 15:00 on Fridays.', 'Mo 10-24, Tu-Th 0-24, Fr 0-15, Sa-Su 0-24', 'any'),
    ('Calls never before 10:00 on Mondays or after 15:00 on Fridays.', 'Mo 10-24, Tu-Th 0-24, Fr 0-15, Sa-Su 0-24', 'any'),
    ('Calls only Tuesday to Thursday, 10:00-12:00 UTC and 14:00-16:00 UTC.', 'Mo -, Tu-Th 10-16!12-14, Fr-Su -', 'any'),
    ('Calls only on Mon, Wed, Fri 10:00-12:00 and Tue, Thu 13:00-15:00.', 'Mo 10-12, Tu 13-15, We 10-12, Th 13-15, Fr 10-12, Sa-Su -', 'any'),
    ('Calls are Mondays 9:00-11:00, Wednesdays 9:00-11:00 and Fridays 14:00-16:00.', 'Mo 9-11, Tu -, We 9-11, Th -, Fr 14-16, Sa-Su -', 'any'),
    ('Calls: Monday and Wednesday mornings (09:00-12:00), Thursday afternoon (13:00-17:00).', 'Mo 9-12, Tu -, We 9-12, Th 13-17, Fr-Su -', 'any'),
    ('Emails only from 7:30 to 11:30 and from 12:30 to 16:30 on working days, never at the weekend.', 'any', 'Mo-Fr 7.5-16.5!11.5-12.5, Sa-Su -'),
    ('Emails may go out 08:00-18:00 on weekdays and 10:00-14:00 on Saturday, never on Sunday.', 'any', 'Mo-Fr 8-18, Sa 10-14, Su -'),
    ('Calls with the owner: 10:00 to 12:00 Tuesday, 10:00 to 12:00 Wednesday, 15:00 to 17:00 Thursday.', 'Mo -, Tu-We 10-12, Th 15-17, Fr-Su -', 'any'),
    ('The calendar is open for calls from 10:00 to 12:00 and 14:00 to 16:00 from Tuesday to Thursday.', 'Mo -, Tu-Th 10-16!12-14, Fr-Su -', 'any'),
    ('Calls only from Tuesday to Thursday from 10:00 to 12:00 and 14:00 to 16:00.', 'Mo -, Tu-Th 10-16!12-14, Fr-Su -', 'any'),
    ('Calls only between 10:00 and 12:00 and between 14:00 and 16:00, Tuesday through Thursday.', 'Mo -, Tu-Th 10-16!12-14, Fr-Su -', 'any'),
    ('Calls only between 09:00 and 12:00 on Monday, Wednesday and Friday.', 'Mo 9-12, Tu -, We 9-12, Th -, Fr 9-12, Sa-Su -', 'any'),
    ('Calls 09:00-12:00 and 13:00-16:00. Never on Friday.', 'Mo-Th 9-16!12-13, Fr -!12-13, Sa-Su 9-16!12-13', 'any'),
    ('Calls 09:00-12:00 and 13:00-16:00, never on Friday.', 'Mo-Th 9-16!12-13, Fr -!12-13, Sa-Su 9-16!12-13', 'any'),
    ('Calls only 09:00-12:00 and 13:00-16:00, not on Fridays.', 'Mo-Th 9-16!12-13, Fr -!12-13, Sa-Su 9-16!12-13', 'any'),
]


@pytest.mark.parametrize("text, calls, mails", HOURS)
def test_hours_are_read_as_people_say_them(text, calls, mails):
    assert (in_words(text, "call"), in_words(text, "mail")) == (calls, mails)


LIMITS = [                                      # (the number, the days it is for, so many more from now, at the same time)
    ('Only one DriveEnd pilot can be run this month.', [(1, 31, False, False)]),
    ('Five pilots in total can start this month.', [(5, 31, False, False)]),
    ('We can take on two more pilots this quarter.', [(2, 92, True, False)]),
    ('We can do 2 pilots a week.', [(2, 7, False, False)]),
    ('We can run 2 pilots at once, and no more than 6 this month.', [(2, None, False, True), (6, 31, False, False)]),
    ('We have room for only three pilots until the new engineer starts.', [(3, None, False, False)]),
    ('Limit is 15 orders per day in the system.', [(15, 1, False, False)]),
    ('This month we can only start one more pilot.', [(1, 31, True, False)]),
    ('One pilot per month is all we can do.', [(1, 31, False, False)]),
    ("We can't do more than two pilots a month.", [(2, 31, False, False)]),
    ('We cannot take more than two pilots a month.', [(2, 31, False, False)]),
    ('Two pilots a month, no more.', [(2, 31, False, False)]),
    ('Our limit is 3 pilots per month.', [(3, 31, False, False)]),
    ('There are only 2 places left this month.', [(2, 31, True, False)]),
    ('Just the one pilot this month, please.', [(1, 31, False, False)]),
    ('We are fully booked: no more pilots this month.', [(0, 31, True, False)]),
    ('Only one DriveEnd pilot can start this month, and it needs 10 working days of notice.', [(1, 31, False, False)]),
    ('A pilot needs 10 working days of notice. Only one DriveEnd pilot can start this month.', [(1, 31, False, False)]),
    ('Max. 2 pilots/month.', [(2, 31, False, False)]),
    ('We can onboard 3 teams per month.', [(3, 31, False, False)]),
    ('Only 1 pilot slot per month.', [(1, 31, False, False)]),
    ('Pilots are capped at 2 this quarter.', [(2, 92, False, False)]),
    ('We do not start more than one pilot in any week.', [(1, 7, False, False)]),
    ('No discount on pilots; only two pilots can start this month.', [(2, 31, False, False)]),
    ('Only two pilots can start this month. Discounts need my OK.', [(2, 31, False, False)]),
    ('Only one pilot per week can start, each customer gets one.', [(1, 7, False, False)]),
    ('At most 3 pilots this month, one per customer.', [(3, 31, False, False)]),
    ('Five pilots in total can start this month, at 10% off for the first.', [(5, 31, False, False)]),
    ('We take at most two pilots a week, and six a month.', [(2, 7, False, False), (6, 31, False, False)]),
    ('We take at most two pilots a week and no more than six a month.', [(2, 7, False, False), (6, 31, False, False)]),
    ('We can take only two new customers.', [(2, None, False, False)]),
    ('Pilots are limited to three.', [(3, None, False, False)]),
    ('Our limit is two pilots.', [(2, None, False, False)]),
    ('We only have capacity for one more pilot.', [(1, None, True, False)]),
    ('There is room for two more pilots this month, then we are full.', [(2, 31, True, False)]),
    ('Two pilot slots are still open this month.', [(2, 31, True, False)]),
    ('Until March we can only run two pilots.', [(2, None, False, False)]),
    ('The crew can handle just one kickoff per week.', [(1, 7, False, False)]),
    ('Not more than 3 kick-offs a week.', [(3, 7, False, False)]),
    ('Our engineers can handle three pilots at the same time.', [(3, None, False, True)]),
    ("I can't take more than one pilot this month.", [(1, 31, False, False)]),
    ("We're at capacity: no new pilots until February.", [(0, None, True, False)]),
    ("Please don't start more than 2 pilots this week.", [(2, 7, False, False)]),
    ('Keep it to two pilots a month.', [(2, 31, False, False)]),
    ('Two pilots per month maximum.', [(2, 31, False, False)]),
    ('Two pilots a month is our maximum.', [(2, 31, False, False)]),
    ('We never run more than two pilots at once.', [(2, None, False, True)]),
    ('Capacity: 2 pilots per month', [(2, 31, False, False)]),
    ('Pilot capacity is two a month.', [(2, 31, False, False)]),
    ('Pilots per month: 2.', [(2, 31, False, False)]),
    ('The number of pilots is limited to two per month.', [(2, 31, False, False)]),
]
NO_LIMITS = [
    'The pilot covers up to 3 projects.',
    'A pilot includes up to five installations.',
    'Only two people work on pilots.',
    'We have two pilots running at the moment.',
    'I hope we can start five pilots this month.',
    'We would like to have 10 new customers this quarter.',
    'Our target is to have 10 new customers this quarter.',
    'The pilot is for teams up to 50 people; we can run 3 projects in it.',
    'We have one pilot price: 900 USD.',
    'There is only one pilot offer, the two-week one.',
    'Up to 10 pilot users are included.',
    'We have only one pilot, and it costs 500.',
    'I can do 1 pilot for Acme this week.',
    'Up to five people can join the pilot kickoff.',
    'We have one new customer starting this week.',
    'The pilot is only one project, not the whole company.',
    'You have one pilot to prove it.',
    'They have 3 projects on GitHub Actions.',
    'There are 5 pilots in total in our catalogue.',
    'I have two pilots to recommend.',
    'We do one pilot at a time per engineer, and we have three engineers.',
    'The pilot handles only one project at a time.',
    'A pilot is just one project of yours, not all of them.',
    'The pilot is limited to one installation.',
    'A pilot covers at most 2 projects.',
    'We have just one pilot product.',
    'The pilot price is for up to 3 projects a month.',
    'There is only one order form.',
    'We sell only one pilot: the two-week audit.',
    'We have only one pilot on offer this month.',
    'It is just one project for us.',
    'We need at least two pilots this week to reach the goal.',
    'The goal: at least 3 pilots this week.',
    'We want at least five pilots this month, and at most eight.',
    'Try to get up to 5 pilots this week.',
    'We started two pilots this week.',
    'Sell as many as you can; we have had only 2 pilots this year.',
    'Each pilot is capped at 3 projects.',
    'We can handle teams with up to 5 projects.',
    'Please start only one pilot conversation per company.',
    'In a pilot we do only 2 installations.',
    'We have done only one pilot in this sector.',
    'Up to 3 orders can be placed in one go.',
    'A buyer may only have one pilot.',
    'There is just one pilot per quarter for a customer.',
    'The pilot is one week, only one project.',
    'We can do a pilot for up to 40 engineers.',
    'At most 12 pilot days.',
    'We usually finish two pilots a month.',
    'Most customers start with one pilot a year.',
    'The pilot runs for one month and covers one project.',
    'One pilot customer asked for two orders a week.',
    'A team that orders two pilots at once gets 10 percent off.',
    'Two pilots at once get 10% off.',
    'We only ship on two days a week.',
    'We need two people for every pilot this month.',
    'In total we have delivered 40 pilots this year.',
    'Our two pilots this month went well.',
    'Only the pilot price may be quoted this month.',
    'I am happy with one pilot this week.',
    'Two pilots this week would be great.',
    'One pilot a week keeps the crew busy.',
    'At most two calls a day, and one pilot kickoff call a week.',
    'A pilot can include up to two installations a week.',
    'We bill two orders a month to that customer.',
    'There are three pilots in progress this month.',
    'Never put more than two pilots in one mail.',
    'Nobody can run a pilot in less than two weeks.',
    'The first two pilots this month are at half price.',
    'If you sell more than two pilots this week, tell me.',
    'Tell me when more than two pilots start this week.',
    'We only invoice one pilot at a time.',
    'Reports are sent at most two times a week.',
    'A second pilot is only possible after the first.',
]


@pytest.mark.parametrize("text, want", LIMITS)
def test_a_limit_on_pilots_is_read_however_it_is_said(text, want):
    rule = {"id": "L1", "rule": text, "quotes": [text], "value": None, "confirmed": True}
    assert [(x["n"], x["days"], x["left"], x["together"]) for x in L.all_places(rule)] == want
    comp = [c for c in L.compile_rules([rule], KINDS) if c["kind"] and c["kind"]["check"] in L.PLACES_CHECKS]
    assert [(c["limit"], c["kind"]["check"]) for c in comp] == [(n, "active_orders_at_least" if at_once else "orders_placed_at_least") for n, _, _, at_once in want]


@pytest.mark.parametrize("text", NO_LIMITS)
def test_what_a_pilot_holds_and_what_we_hope_for_stops_no_order(text):
    rule = {"id": "L1", "rule": text, "quotes": [text], "value": None, "confirmed": True}
    assert not L.all_places(rule) and not [c for c in L.compile_rules([rule], KINDS) if c["kind"] and c["kind"]["check"] in L.PLACES_CHECKS]


BOTH = "Only one harness pilot can start this month, and it needs 10 working days of notice."


@pytest.mark.parametrize("value", [None, 10.0, 1.0])
def test_a_rule_that_says_two_things_is_checked_twice_and_read_once(tmp_path, value):
    rule = {"id": "L1", "rule": BOTH, "quotes": [BOTH], "value": value, "confirmed": True}
    a, b = L.compile_rules([rule], KINDS)
    assert (b["kind"]["id"], b["limit"]) == ("places_in_a_period", 1)
    assert (a["kind"]["id"], a["limit"], a["unit"]) == ("min_notice", 10, "working_days")
    lines = [L.describe(c) for c in L.one_line_each([a, b])]
    assert len(lines) == 1 and "places_in_a_period (limit 1)" in lines[0] and lines[0].count("harness") == 1


def test_the_notice_is_not_the_number_of_pilots():
    text = "Only one pilot can start this month, with a notice of 10 working days."
    a, b = L.compile_rules([{"id": "L1", "rule": text, "quotes": [text], "value": 10.0, "confirmed": True}], KINDS)
    assert (a["kind"]["id"], a["limit"], a["unit"]) == ("min_notice", 10, "working_days") and b["limit"] == 1


def rules_of(w):
    return {r["quotes"][0]: r for r in w.op.reg.learned_rules() if not r.get("superseded_by")}


ONE, SIX = "Only one harness pilot can be run this month.", "We can take on six harness pilots this month."


def learn(w, text, cycle, topic):
    w.op.s.set_control("disc_cycle", cycle)
    w.op._learn_rule({"topic": topic, "rule": text, "quotes": [text], "person_id": "kim", "value": None})
    return next(r["id"] for r in w.op.reg.learned_rules() if r["quotes"] == [text])


def test_a_colleagues_number_does_not_end_the_one_the_owner_confirmed(tmp_path):
    w = World(tmp_path)
    old = learn(w, ONE, 0, "capacity")
    w.op._confirm_rule(old, "approved", "Yes.")
    new = learn(w, SIX, 1, "news")
    assert set(rules_of(w)) == {ONE, SIX}
    w.op._confirm_rule(new, "approved", "Yes.")                     # the owner's yes to the new number ends the old one
    assert set(rules_of(w)) == {SIX}


def test_and_the_owners_no_to_it_leaves_the_old_one(tmp_path):
    w = World(tmp_path)
    w.op._confirm_rule(learn(w, ONE, 0, "capacity"), "approved", "Yes.")
    w.op._confirm_rule(learn(w, SIX, 1, "news"), "rejected", "No, that is wrong. Drop it.")
    assert set(rules_of(w)) == {ONE}


def test_a_yes_to_the_older_number_does_not_end_the_newer_one(tmp_path):
    w = World(tmp_path)
    w.op._confirm_rule(learn(w, ONE, 0, "capacity"), "approved", "Yes.")
    week = "At most one harness pilot per week."
    w.op._confirm_rule(learn(w, week, 1, "news"), "approved", "Yes.")
    assert set(rules_of(w)) == {ONE, week}                          # one a week and one a month are two limits


def head(w, pid, product=None):
    return w.op.ctx.src_learned_rules({}, {"prospect_id": pid, "product_id": product, "kind": "reply_received", "reply": {"body": "What does it cost?"}}, "live", 6000)[0]


def test_no_place_left_is_said_for_the_product_it_is_about_and_only_when_it_is_sure(tmp_path):
    from test_practice_week_four import A, B
    w, pid, who = ready(tmp_path, ONE)
    placed(w, "p04", A, 2.5)
    assert "NO PLACE LEFT NOW by L1 (for " in head(w, pid, A) and "NO PLACE LEFT" not in head(w, pid, B)
    (tmp_path / "u").mkdir()
    w, pid, who = ready(tmp_path / "u", ONE, confirmed=False)
    placed(w, "p04", A, 2.5)
    assert "NO PLACE LEFT" not in head(w, pid, A) and "UNCONFIRMED" in head(w, pid, A)


@pytest.mark.parametrize("last", ["I have asked our security lead and will write to you as soon as I know.", "Good question. I'll find out and get back to you.", "You will hear from me on Friday.", "I'll ask Mira and come back to you."])
def test_who_waits_for_our_word_is_not_reminded_and_ends_with_the_owner(tmp_path, last):
    w, pid, who = quiet(tmp_path, body=last)
    for day in (4.3, 5.3, 6.1, 6.95):
        w.go(day)
        w.approve_all()
    assert reminders(w) == 0 and w.stage(pid) == "handed_to_owner"


def test_a_question_beside_the_promise_is_followed_up(tmp_path):
    w, pid, who = quiet(tmp_path, body="I will tell you by Friday what our engineer says. Which repository would you start with?")
    w.go(1.2 + w.op._followup_gap() / 86400 + 0.05)
    assert reminders(w) == 1


@pytest.mark.parametrize("words, stage", [
    ("We'll take it.", "handed_to_owner"), ("We accept.", "handed_to_owner"), ("We'd like to go ahead.", "handed_to_owner"), ("Let's do it.", "handed_to_owner"), ("I'd like to order a pilot.", "handed_to_owner"),
    ("Happy to look at the pilot terms.", "silent"), ("Yes, please send more information about the pilot.", "silent"), ("That depends on the pilot.", "silent"), ("Don't sign us up.", "silent"), ("We won't take it.", "silent")])
def test_a_yes_is_known_however_it_is_said(tmp_path, words, stage):
    w, pid, who = quiet(tmp_path)
    w.op.s.x("UPDATE messages SET body=? WHERE direction='in' AND prospect_id=?", words, pid)
    for day in (1.2 + w.op._followup_gap() / 86400 + 0.05, 4.0, 6.95):
        w.go(day)
        w.approve_all()
    assert w.stage(pid) == stage


@pytest.mark.parametrize("ours, yes", [("The price is 900. Shall we place the pilot?", True), ("Is Tuesday at ten good for you?", False)])
def test_a_bare_yes_answers_what_we_asked(tmp_path, ours, yes):
    w, pid, who = quiet(tmp_path)
    w.op.s.x("DELETE FROM messages WHERE prospect_id=?", pid)
    for i, (way, body) in enumerate((("out", ours), ("in", "Yes."))):
        w.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,body,at) VALUES(?,?,?,?,?)", way, pid, who, body, i)
    assert w.op._said_yes(pid) is yes


def test_no_more_pilots_means_none_and_the_owners_own_words_count():
    from operator_endpoint import brief
    text = "We are fully booked: no more pilots this month."
    c = next(c for c in L.compile_rules([{"id": "L1", "rule": text, "quotes": [text], "value": None, "confirmed": True, "learned_at_days": 2}], KINDS) if c["kind"])
    said = L.check(c, "order_pilot", {}, {"products": [], "now": 3 * 86400, "placed": []})
    assert said.startswith("POSSIBLE") and "fully booked" in said and L.tier_for(c, said) == "wait_for_owner"          # it would stop every order: the owner decides, not code
    assert L.full_now(c, {"products": [], "now": 3 * 86400, "placed": []}) is None and L.check(c, "send_message", {"body": "x"}, {}) is None
    assert [x["value"] for x in brief.limits_left_out("Hello. " + text, [], [])] == [0.0]


def test_the_record_tells_two_ways_of_waiting_apart():
    text = " ".join((ROOT / "registry" / "agents" / "conversation.yaml").read_text(encoding="utf-8").split())
    for line in ("Two kinds of waiting are not not_now", "an answer that we are finding out for them: leave the stage as it is", "something that nobody here can give them now", "from somebody who has been told the price as it is now, is the signature"):
        assert line in text
