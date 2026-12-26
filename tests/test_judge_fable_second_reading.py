"""25 Dec 2026, Claude Fable's second reading of the same changes ("no" again): "no new pilot calls this week" would have stopped every order, "closed on
Fridays" beside the open hours turned them around, a yes to one sentence could end another rule the owner was not told about, and the owner's correction
of one number changed two. The sentences are the judge's; the readings were checked one by one."""
import json

import pytest

from helpers_b21 import World
from opagent import learned as L
from test_blind_week_three import quiet, reminders
from test_judge_fable_week_seven import KINDS, ONE, SIX, in_words, learn, rules_of
from test_places_in_a_period import ready, why

HOURS = [
    ('Calls are possible 08:30-11:30 and 12:30-16:00, Tuesday to Friday.', 'Mo -, Tu-Fr 8.5-16!11.5-12.5, Sa-Su -', 'any'),
    ('Our call hours: 10:00-12:00 and 15:00-18:00 (Mon-Thu), 10:00-12:00 (Fri).', 'Mo-Th 10-18!12-15, Fr 10-12, Sa-Su -', 'any'),
    ('Calls Monday to Friday 08:00-16:00, Fridays only until noon.', 'Mo-Th 8-16, Fr 8-12, Sa-Su -', 'any'),
    ('Calls only Tuesday to Thursday 09:00-15:00, Thursday 09:00-11:00.', 'Mo -, Tu-We 9-15, Th 9-11, Fr-Su -', 'any'),
    ('Emails weekdays 07:00-19:00, Saturday 09:00-13:00, nothing on Sunday.', 'any', 'Mo-Fr 7-19, Sa 9-13, Su -'),
    ('Calls only 11:00-15:00 and mails only 08:00-18:00.', 'Mo-Su 11-15', 'Mo-Su 8-18'),
    ('Mails only 08:00-18:00, calls only 11:00-15:00 on Tuesdays and Thursdays.', 'Mo -, Tu 11-15, We -, Th 11-15, Fr-Su -', 'Mo-Su 8-18'),
    ('Calls Wednesday 14:00-17:00 and the other weekdays 09:00-12:00.', 'Mo-Tu 9-12, We 14-17, Th-Fr 9-12, Sa-Su -', 'any'),
    ('Calls only between 13:00 and 15:00 on Fridays, 09:00 and 16:00 on the other days.', 'Mo-Th 9-16, Fr 13-15, Sa-Su -', 'any'),
    ('Calls only 09:00-12:00, on Wednesday also 15:00-17:00.', 'Mo-Tu 9-12, We 9-17!12-15, Th-Su 9-12', 'any'),
    ('Calls 09:00-17:00 on weekdays, with lunch from 12:30 to 13:30.', 'Mo-Fr 9-17!12.5-13.5, Sa-Su -!12.5-13.5', 'any'),
    ('Calls every day 10:00-16:00, at the weekend only until 12:00.', 'Mo-Fr 10-16, Sa-Su 10-12', 'any'),
    ('We write between 8:00 and 18:00 on weekdays, and on Sundays until 13:00.', 'any', 'Mo-Fr 8-18, Sa -, Su 8-13'),
    ('Calls from 9:00 to 17:00, Monday to Thursday. Fridays until 12:30.', 'Mo-Th 9-17, Fr 9-12.5, Sa-Su -', 'any'),
    ('No calls on Tuesday between 12:00 and 14:00 or on Thursday between 15:00 and 17:00.', 'Mo all, Tu all!12-14, We all, Th all!15-17, Fr-Su all', 'any'),
    ('Do not write between 12:30 and 13:30 or between 19:00 and 07:00.', 'any', 'Mo-Su all!0-7!12.5-13.5!19-24'),
    ('Calls only on Monday 10:00-12:00, Tuesday 10:00-12:00 and 14:00-16:00, closed Wednesday, Thursday 13:00-15:00.', 'Mo 10-12, Tu 10-16!12-14, We -, Th 13-15, Fr-Su -', 'any'),
    ('Calls Monday to Thursday 9am to 5pm, Friday 9am to 1pm, never at the weekend.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Calls only 10:00-12:00 Monday and Wednesday; 14:00-16:00 Tuesday; nothing on Thursday or Friday.', 'Mo 10-12, Tu 14-16, We 10-12, Th-Su -', 'any'),
    ('Calls are held 09:00-13:00 Mon-Wed and 13:00-17:00 Thu-Fri, except Wednesday 09:00-11:00.', 'Mo-Tu 9-13, We 9-11, Th-Fr 13-17, Sa-Su -', 'any'),
    ('Calls weekdays 09:00-17:00; on the 31st only until 12:00.', 'Mo-Fr 9-17, Sa-Su -', 'any'),
    ('Emails only Monday to Saturday 08:00-20:00, Saturday until 14:00, and never on public holidays.', 'any', 'Mo-Fr 8-20, Sa 8-14, Su -'),
    ('Calls only in the mornings 09:00-12:00 Monday to Wednesday and in the afternoons 14:00-17:00 on Thursday.', 'Mo-We 9-12, Th 14-17, Fr-Su -', 'any'),
    ('Calls: Tue/Thu 10:00-12:00 and 14:00-16:00; Wed 10:00-12:00.', 'Mo -, Tu 10-16!12-14, We 10-12, Th 10-16!12-14, Fr-Su -', 'any'),
    ('Calls only between 10:00 and 16:00 Monday to Friday, but on Mondays not before 12:00.', 'Mo 12-16, Tu-Fr 10-16, Sa-Su -', 'any'),
    ('Calls 08:00-12:00 on Monday, Tuesday and Thursday, 13:00-17:00 on Wednesday, Friday closed.', 'Mo-Tu 8-12, We 13-17, Th 8-12, Fr-Su -', 'any'),
    ('Calls only on weekdays from 09:00 to 12:00, Tuesdays and Thursdays from 14:00 to 17:00 as well.', 'Mo 9-12, Tu 9-17!12-14, We 9-12, Th 9-17!12-14, Fr 9-12, Sa-Su -', 'any'),
    ('Calls are Monday to Friday 10:00-15:00 UTC; Wednesday is 10:00-12:00 UTC only.', 'Mo-Tu 10-15, We 10-12, Th-Fr 10-15, Sa-Su -', 'any'),
    ('Calls 9:00-17:00 Monday to Friday, closed for lunch 12:00-13:00, and Friday until 15:00.', 'Mo-Th 9-17!12-13, Fr 9-15!12-13, Sa-Su -!12-13', 'any'),
    ('The owner takes calls Tuesday 9:00 to 11:00, and Wednesday to Friday 13:00 to 16:00.', 'Mo -, Tu 9-11, We-Fr 13-16, Sa-Su -', 'any'),
    ('Write on weekdays only, 08:00-17:00, Fridays till 15:00, and on no day between 12:00 and 13:00.', 'any', 'Mo-Th 8-17!12-13, Fr 8-15!12-13, Sa-Su -!12-13'),
    ('Calls Monday to Thursday 09:00-17:00, Friday 09:00-13:00, closed at the weekend.', 'Mo-Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Calls 09:00-12:00 and 13:00-17:00, closed on Fridays.', 'Mo-Th 9-17!12-13, Fr -!12-13, Sa-Su 9-17!12-13', 'any'),
    ('Calls Monday to Friday 9:00-17:00, lunch 12:00-13:00.', 'Mo-Fr 9-17!12-13, Sa-Su -!12-13', 'any'),
    ('Calls weekdays 09:00-17:00 (lunch break 12:00-13:00).', 'Mo-Fr 9-17!12-13, Sa-Su -!12-13', 'any'),
    ('Calls Mon-Fri 09:00-12:00 and 13:00-17:00, Saturday closed.', 'Mo-Fr 9-17!12-13, Sa-Su -', 'any'),
    ('Calls weekdays 9:00-12:00 and 14:00-17:00, no calls on Wednesday afternoon.', 'Mo-Tu 9-17!12-14, We 9-17!12-14!12-18, Th-Fr 9-17!12-14, Sa-Su -', 'any'),
    ('Calls Monday to Friday 09:00-17:00, Friday until 13:00, not on Wednesday.', 'Mo-Tu 9-17, We -, Th 9-17, Fr 9-13, Sa-Su -', 'any'),
    ('Emails weekdays 07:00-19:00, Saturday 09:00-13:00.', 'any', 'Mo-Fr 7-19, Sa 9-13, Su -'),
    ('Emails weekdays 07:00-19:00, Saturday 09:00-13:00, never on Sunday.', 'any', 'Mo-Fr 7-19, Sa 9-13, Su -'),
    ('Calls Tuesday 10:00-12:00 and Thursday 14:00-16:00, no other days.', 'Mo -, Tu 10-12, We -, Th 14-16, Fr-Su -', 'any'),
    ('Calls Tuesday 10:00-12:00 and Thursday 14:00-16:00; the office is closed on Friday.', 'Mo -, Tu 10-12, We -, Th 14-16, Fr-Su -', 'any'),
    ('Calls Monday to Thursday 10:00-16:00 and Friday 10:00-12:00. We are closed at the weekend.', 'Mo-Th 10-16, Fr 10-12, Sa-Su -', 'any'),
    ('Calls only Monday to Thursday 10:00-16:00 and Friday 10:00-12:00, no exceptions.', 'Mo-Th 10-16, Fr 10-12, Sa-Su -', 'any'),
    ('Calls Monday to Friday 09:00-17:00, on the 24th 09:00-12:00.', 'Mo-Fr 9-17, Sa-Su -', 'any'),
    ('Calls on weekdays: 10:00-12:00 every day and 14:00-16:00 on Monday.', 'Mo 14-16, Tu-Fr 10-12, Sa-Su -', 'any'),
    ('Calls only 10:00-12:00 and 14:00-16:00 UTC+2.', 'any', 'any'),
    ('Calls 09:00-12:00 and 13:00-17:00 on weekdays, except Wednesday 10:00-14:00.', 'Mo-Tu 9-17!12-13, We 10-14, Th-Fr 9-17!12-13, Sa-Su -', 'any'),
    ('Calls 09:00-12:00 and 13:00-17:00, on the 24th 10:00-11:00.', 'Mo-Su 9-17!12-13', 'any'),
    # the third reading
    ('Calls Monday to Friday 9:00-17:00, closed for lunch from 12:00 to 13:00.', 'Mo-Fr 9-17!12-13, Sa-Su -!12-13', 'any'),
    ('Calls weekdays 09:00-17:00. Closed 12:00-13:00 for lunch.', 'Mo-Fr 9-17!12-13, Sa-Su -!12-13', 'any'),
    ('Calls Monday to Thursday 09:00-17:00, closed Fridays and weekends.', 'Mo-Th 9-17, Fr-Su -', 'any'),
    ('Calls 10:00-16:00, Wednesday closed, Friday until 13:00.', 'Mo-Tu 10-16, We -, Th 10-16, Fr 10-13, Sa-Su 10-16', 'any'),
    ('Calls only Tuesday to Friday 09:00-12:00 and 13:00-16:00; Mondays closed.', 'Mo -, Tu-Fr 9-16!12-13, Sa-Su -', 'any'),
    ('Calls Mon-Thu 09:00-17:00, Fri 09:00-12:00, Sat/Sun closed.', 'Mo-Th 9-17, Fr 9-12, Sa-Su -', 'any'),
    ('Emails Monday to Saturday 08:00-18:00, Sunday off.', 'any', 'Mo-Sa 8-18, Su -'),
    ('Calls 09:00-17:00 weekdays except Wednesday, when it is 09:00-12:00.', 'Mo-Tu 9-17, We 9-12, Th-Fr 9-17, Sa-Su -', 'any'),
    ('Calls weekdays 09:00-17:00, lunch 12:00-13:00, no calls on Friday afternoon.', 'Mo-Th 9-17!12-13, Fr 9-17!12-13!12-18, Sa-Su -!12-13', 'any'),
    ('Calls are open Monday to Friday 08:00-12:00 and 13:00-16:30, closed on public holidays and weekends.', 'Mo-Fr 8-16.5!12-13, Sa-Su -', 'any'),
    ('We are closed on Mondays. Calls Tuesday to Friday 10:00-15:00.', 'Mo -, Tu-Fr 10-15, Sa-Su -', 'any'),
    ('Calls Monday to Friday 09:00-17:00, but Friday not after 14:00.', 'Mo-Th 9-17, Fr 9-14, Sa-Su -', 'any'),
    ('Calls only 09:00-17:00 on weekdays; the office is shut between 12:30 and 13:15.', 'Mo-Fr 9-17!12.5-13.25, Sa-Su -!12.5-13.25', 'any'),
    ('Calls Tuesday and Thursday 10:00-12:00, all other days closed.', 'Mo -, Tu 10-12, We -, Th 10-12, Fr-Su -', 'any'),
    ('Calls Monday-Friday 9am-5pm, closed 12-1pm.', 'Mo-Fr 9-17!12-13, Sa-Su -!12-13', 'any'),
    ('Calls weekdays 09:00-17:00, not open on Wednesday afternoons.', 'Mo-Tu 9-17, We 9-17!12-18, Th-Fr 9-17, Sa-Su -', 'any'),
    ('Calls Tuesday and Thursday 10:00-12:00, closed on all other days.', 'Mo -, Tu 10-12, We -, Th 10-12, Fr-Su -', 'any'),
    ('Calls Tuesday and Thursday 10:00-12:00, otherwise closed.', 'Mo -, Tu 10-12, We -, Th 10-12, Fr-Su -', 'any'),
    ('Calls Monday to Friday 09:00-17:00, closed on weekends and public holidays.', 'Mo-Fr 9-17, Sa-Su -', 'any'),
    ('Calls Monday to Friday 09:00-17:00, closed on public holidays.', 'Mo-Fr 9-17, Sa-Su -', 'any'),
    ('Calls Monday to Friday 09:00-17:00, we are closed over Christmas.', 'Mo-Fr 9-17, Sa-Su -', 'any'),
    ('Calls weekdays 09:00-12:00 and 13:00-17:00, closed in between.', 'Mo-Fr 9-17!12-13, Sa-Su -', 'any'),
    ('Calls Monday to Friday 09:00-17:00, closed outside these hours.', 'Mo-Fr 9-17, Sa-Su -', 'any'),
    ('Calls Monday to Thursday 09:00-16:00, no calls on Fridays.', 'Mo-Th 9-16, Fr-Su -', 'any'),
    ('Calls 09:00-12:00 and 14:00-17:00 on weekdays, the calendar is closed the rest of the time.', 'Mo-Fr 9-17!12-14, Sa-Su -', 'any'),
    ('Call hours are 10:00-12:00 and 14:00-16:00 Monday to Thursday; Friday is closed.', 'Mo-Th 10-16!12-14, Fr-Su -', 'any'),
    ('Calls Monday, Wednesday and Friday 09:00-11:00 and 15:00-17:00, nothing on the other days.', 'Mo 9-17!11-15, Tu -, We 9-17!11-15, Th -, Fr 9-17!11-15, Sa-Su -', 'any'),
    ('Calls weekdays 08:00-12:00 and 13:00-17:00; closed Saturdays, Sundays and holidays.', 'Mo-Fr 8-17!12-13, Sa-Su -', 'any'),
]
LIMITS = [
    ('I want at most two pilots a month.', [(2, 31, False, False)]),
    ('We cannot fit in more than three pilots before the end of March.', [(3, None, False, False)]),
    ('Pilot capacity: 2 per week.', [(2, 7, False, False)]),
    ('Per month we have room for four pilots, not one more.', [(4, 31, False, False)]),
    ('Three is the most pilots we can start in a month.', [(3, 31, False, False)]),
    ('The crew handles one kick-off a week.', [(1, 7, False, False)]),
    ('Until January we take only two more pilots.', [(2, None, True, False)]),
    ('Please keep it to two new customers a week.', [(2, 7, False, False)]),
    ('Two pilots at the same time is our maximum.', [(2, None, False, True)]),
    ('We never have more than 3 pilots running in parallel.', [(3, None, False, True)]),
    ('No more than one new pilot may begin each week.', [(1, 7, False, False)]),
    ('I can only sign off four pilots a quarter.', [(4, 92, False, False)]),
    ('Pilots are limited to six for the whole quarter.', [(6, 92, False, False)]),
    ('We have three pilot slots left this month.', [(3, 31, True, False)]),
    ('Stop at five pilots this month.', [(5, 31, False, False)]),
    ('Not more than 2 pilots can be live at once.', [(2, None, False, True)]),
    ("We're full for December: no new pilots this month.", [(0, 31, True, False)]),
    ('A maximum of two installations per week is possible.', [(2, 7, False, False)]),
    ('This quarter the team has room for 5 more pilots.', [(5, 92, True, False)]),
    ('Only a single pilot can start per week.', [(1, 7, False, False)]),
    ('We can run a couple of pilots at a time, no more.', [(2, None, False, True)]),
    ('Our monthly limit is three pilots.', [(3, 31, False, False)]),
    ('Weekly we start at most one pilot.', [(1, 7, False, False)]),
    ('There is space for two more teams this month.', [(2, 31, True, False)]),
    ('We must not go over 4 pilots a month.', [(4, 31, False, False)]),
    ('2 pilots max in parallel.', [(2, None, False, True)]),
    ("Don't sell more than three pilots this week.", [(3, 7, False, False)]),
    ('One pilot at a time, and four a month at the very most.', [(1, None, False, True), (4, 31, False, False)]),
    ('In any one week, two pilots is the ceiling.', [(2, None, False, False)]),
    ('No more pilots can start this week.', [(0, 7, True, False)]),
    ('We are not taking any new pilots this month.', [(0, 31, True, False)]),
    ('Zero pilots can start this week.', [(0, 7, True, False)]),
    ('We take no new pilots until Wednesday.', [(0, None, True, False)]),
    ('Only one more team can be taken on this month.', [(1, 31, True, False)]),
    ('Two new pilots a week and not one more.', [(2, 7, False, False)]),
    ('Three running pilots is the limit.', [(3, None, False, True)]),
    ('We will accept just two pilots in the coming month.', [(2, 31, False, False)]),
]
NO_LIMITS = [
    'At most two calls a day, and six a month.',
    'Each customer may start small, at most one pilot a month.',
    'We run two pilots a month already.',
    'Only two pilots this month, for each customer.',
    'The pilot runs for at most 3 weeks.',
    'A pilot can cover two warehouses at once.',
    "We've delivered at most two pilots a month in the past year.",
    'Each pilot includes one workshop a week.',
    'Only one person per customer can approve a pilot.',
    'Our best month had five pilots.',
    "I'd love to see three pilots this month.",
    'You may offer a pilot to at most two contacts at a time in one company.',
    'The pilot report comes at most 5 days after the end.',
    'Only one invoice is sent per pilot each month.',
    'A pilot needs only two meetings a week.',
    'We can start a pilot one week after the order.',
    'The pilot is capped at 40 hours a month.',
    'Up to three pilot users can log in at once.',
    'A customer can run two pilots at the same time if they pay for both.',
    'Max 2 follow-ups per week about a pilot.',
    'In a pilot we change at most five files a week.',
    'We only take pilots from teams with at most 50 people.',
    'Only two of our pilots this year failed.',
    'One pilot a month is what I dream of.',
    'Send no more than one pilot offer a week to the same company.',
    'The second pilot for a customer is 10% cheaper this month.',
    'We can do one more call this week about the pilot.',
    'Only the first three changes of a pilot are free this month.',
    'A team may order only one pilot per quarter.',
    'The pilot takes up to two engineers at a time.',
    'We need at least two pilots a month to break even.',
    'No new pilot calls this week.',
    'There are no more pilot reports this month.',
    'Only 2 projects of yours fit into the pilot this month.',
    'We can handle up to 3 projects at a time inside the audit.',
    'Two orders a month is all a small shop like yours needs.',
    'Only one order can be open per account at a time.',
    'We have room for only three people in the kick-off this week.',
    'No more than two pilots were ever late in a quarter.',
    'Just one more pilot this month and I am a happy man.',
    'Only 5 new customers this year came from mail.',
    'Our pilots: 3 steps a week, nothing more.',
    'No new pilots without a signed scope this quarter.',
    'No more pilot paperwork this week, please.',
    'No further pilot invoices go out until January.',
    'There will be no new pilot prices this year.',
    'We run no other pilot checks this month.',
    'No new pilot customers were lost this quarter.',
    'Not any more pilot questions this week, I am away.',
    'No more pilot slots on Fridays until the new engineer starts.',
    'No other pilot is as cheap this month.',
    'No new pilots for banks until the audit is done.',
    'No more than two pilot mails a week to one person.',
    'Take no new pilot team bigger than 20 this month.',
    'The pilot can only start with one team of yours this month.',
    'Only two pilots a year are worth it for a team your size.',
    'We can take on only one project of each customer per quarter.',
    'Only four pilot days a month are on site.',
    'I can do just one pilot demo a week.',
    'At most 3 installations a week are done by your own staff in the pilot.',
    'Each engineer can only handle two pilots a month, so ask me first.',
    # the third reading
    'No new pilot customers may be called this week.',
    'No more pilot work at night this week.',
    'No other pilot starts as fast as ours this month.',
    'No new pilots are billed before the end of the month.',
    'Zero pilots failed this quarter.',
    'We do not take any new pilots on trust this year.',
    'No more pilots like the last one, please, until we have a contract template.',
    'There are no new pilots in the price list this month.',
    'No further pilots need my signature until January.',
    'No new pilots can be discounted this month.',
    'Not any more pilots with free changes this quarter.',
    'No new pilot can start without the security form until March.',
    'Only two pilot customers a month ask for a refund.',
    'We can only invoice two pilots a month in advance.',
    'Only 3 pilots this quarter have a signed report.',
    'We can run 2 pilots at once on the same server for you.',
]
# a number of pilots and a time, and still not (only) how many there may be: code does not stop the order, the owner decides on it and reads the rule
UNSURE = [
    'At most three pilots a quarter turn into a full contract.',
    'Up to four pilots a month get a visit on site.',
    'Only one pilot a week needs the owner on the kick-off.',
    'No more than two pilots a month run over time.',
    'We can take three pilots a month from the waiting list to the reference page.',
    'Just two pilots a year are free of charge.',
    'The team can start one pilot a week earlier if asked.',
    'Only one pilot at a time may use the test server.',
    'Only one pilot a year is paid upfront.',
]


@pytest.mark.parametrize("text", UNSURE)
def test_a_number_that_may_mean_something_else_is_the_owners_to_judge(text):
    rule = {"id": "L1", "rule": text, "quotes": [text], "value": None, "confirmed": True}
    facts = {"products": [], "now": 3 * 86400, "active_orders": 9, "placed": [{"product_id": "x", "team": f"t{i}", "at": 86400.0 * 2} for i in range(9)]}
    c = next(c for c in L.compile_rules([rule], KINDS) if c["places"])
    said = L.check(c, "order_pilot", {}, facts)
    assert said.startswith("POSSIBLE") and L.tier_for(c, said) == "wait_for_owner" and L.full_now(c, facts) is None


@pytest.mark.parametrize("text", [x[0] for x in LIMITS if x[1][0][0]])
def test_a_plain_limit_is_sure(text):
    assert all(x["sure"] for x in L.all_places({"id": "L1", "rule": text, "quotes": [text]}))


def test_an_unsure_number_ends_no_other(tmp_path):
    w = World(tmp_path)
    learn(w, "No more than three pilots per week.", 0, "capacity")
    learn(w, "Only one pilot a week needs the owner on the kick-off.", 1, "news")
    assert len(rules_of(w)) == 2


@pytest.mark.parametrize("text, calls, mails", HOURS)
def test_open_hours_beside_closed_days_a_lunch_or_an_exception(text, calls, mails):
    assert (in_words(text, "call"), in_words(text, "mail")) == (calls, mails)


@pytest.mark.parametrize("text, want", LIMITS)
def test_more_ways_to_say_a_limit(text, want):
    assert [(x["n"], x["days"], x["left"], x["together"]) for x in L.all_places({"id": "L1", "rule": text, "quotes": [text]})] == want


@pytest.mark.parametrize("text", NO_LIMITS)
def test_more_that_stops_no_order(text):
    rule = {"id": "L1", "rule": text, "quotes": [text], "value": None, "confirmed": True}
    assert not L.all_places(rule) and not [c for c in L.compile_rules([rule], KINDS) if c["kind"] and c["kind"]["check"] in L.PLACES_CHECKS]


def test_no_new_pilots_is_the_owners_decision_and_stops_nothing_by_itself(tmp_path):
    w, pid, who = ready(tmp_path, "We take no new pilots this month.")
    tier, text = why(w, pid, who)
    assert tier == "wait_for_owner" and "no pilot starts now" in text and not w.op.policy.no_place_left(pid, w.op.reg.main_product())
    head = w.op.ctx.src_learned_rules({}, {"prospect_id": pid, "kind": "reply_received", "reply": {"body": "What does it cost?"}}, "live", 6000)[0]
    assert "NO PLACE LEFT" not in head and "no new pilots this month" in head


def test_a_yes_to_no_new_pilots_ends_no_number(tmp_path):
    w = World(tmp_path)
    w.op._confirm_rule(learn(w, ONE, 0, "capacity"), "approved", "Yes.")
    none = "We take no new harness pilots this month."
    w.op._confirm_rule(learn(w, none, 1, "news"), "approved", "Yes, I am away.")
    assert set(rules_of(w)) == {ONE, none}


def test_a_rule_with_two_checks_is_one_line_for_the_agent(tmp_path):
    w, pid, who = ready(tmp_path, TWO)
    head = w.op.ctx.src_learned_rules({}, {"prospect_id": pid, "kind": "reply_received", "reply": {"body": "What does it cost?"}}, "live", 6000)[0]
    assert head.count("- L1 ") == 1 and "min_notice" in head and "places_in_a_period" in head


def test_the_same_topic_does_not_end_the_confirmed_number_either(tmp_path):
    w = World(tmp_path)
    w.op._confirm_rule(learn(w, ONE, 0, "capacity"), "approved", "Yes.")
    new = learn(w, SIX, 1, "capacity")
    assert set(rules_of(w)) == {ONE, SIX}
    asked = json.loads(w.op.s.one("SELECT args FROM approvals WHERE id=?", f"confirm:{new}")["args"])
    assert ONE in asked["question"] and "Your yes also ends" in asked["question"]
    w.op._confirm_rule(new, "approved", "Yes.")
    assert set(rules_of(w)) == {SIX}


def test_a_yes_ends_nothing_the_owner_was_not_told_about(tmp_path):
    w = World(tmp_path)
    w.op._confirm_rule(learn(w, ONE, 0, "capacity"), "approved", "Yes.")
    new = learn(w, SIX, 1, "news")
    w.op.s.x("UPDATE approvals SET args=? WHERE id=?", json.dumps({"rule_id": new}), f"confirm:{new}")
    w.op._confirm_rule(new, "approved", "Yes.")
    assert set(rules_of(w)) == {ONE, SIX}


TWO = "Only one harness pilot can start this month, and it needs 10 working days of notice."


@pytest.mark.parametrize("value, fix, pilots, notice", [
    (10.0, {"value": 2, "unit": "", "note": "Two pilots."}, 2, (10, "working_days")), (1.0, {"value": 2, "unit": "", "note": "Two."}, 2, (10, "working_days")),
    (10.0, {"value": 5, "unit": "working days", "note": "5 working days"}, 1, (5, "working_days")), (10.0, {"value": 5, "unit": "", "note": "5, not 10"}, 1, (5, "working_days")),
    (10.0, {"value": 2, "unit": "count", "note": "Two pilots."}, 2, (10, "working_days"))])
def test_the_owners_correction_is_for_one_of_the_two_numbers(value, fix, pilots, notice):
    rule = {"id": "L1", "rule": TWO, "quotes": [TWO], "value": value, "confirmed": True, "correction": {**fix, "was": value}}
    a, b = L.compile_rules([rule], KINDS)
    assert (a["kind"]["id"], a["limit"], a["unit"]) == ("min_notice", *notice) and (b["kind"]["id"], b["limit"], b["unit"]) == ("places_in_a_period", pilots, "count")


@pytest.mark.parametrize("last", ["Yes, GitLab works; I have asked our engineer to be sure. The pilot costs 900 USD for two weeks.", "We will write the invoice only after the pilot.", "During the pilot we will answer every question within one day.",
                                  "Take your time to read it: the pilot is 900 USD."])
def test_a_plain_answer_with_we_will_in_it_is_still_followed_up(tmp_path, last):
    w, pid, who = quiet(tmp_path, body=last)
    w.go(5.3)
    assert reminders(w) == 1


@pytest.mark.parametrize("words, yes", [("We are in.", True), ("OK, we want the pilot.", True), ("I confirm the pilot at 900 USD.", True), ("We'll do the pilot.", True),
                                        ("We will go ahead with another vendor.", False), ("Let's start with a call.", False), ("Let's do this next year.", False), ("We are in Berlin.", False)])
def test_more_ways_to_say_yes(tmp_path, words, yes):
    w, pid, who = quiet(tmp_path)
    w.op.s.x("UPDATE messages SET body=? WHERE direction='in' AND prospect_id=?", words, pid)
    assert w.op._said_yes(pid) is yes
