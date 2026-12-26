"""Claude Fable's fourth reading (25 Dec 2026): a colleague's no that was cut out of a long answer, a no in another part of the sentence that turned
the open hours round, and numbers of pilots that are not a limit for all. The sentences are Fable's and ours."""
import pytest
import yaml

from helpers_b21 import ROOT
from opagent import context, hours
from opagent import learned as L

KINDS = yaml.safe_load((ROOT / "registry" / "rulekinds" / "learned-rule-kinds.yaml").read_text(encoding="utf-8"))["kinds"]
WEEK = [(32400, 61200)] * 5 + [None, None]
H = 3600


def read(text, about="call"):
    r = [{"rule": text, "quotes": [text]}]
    return hours.read(r, about), hours.breaks(r, about)


def nobreak(b):
    return not any(b)


# --- a no beside the open hours ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["Calls weekdays 09:00-17:00, we don't take calls in the lunch hour.", "Calls Monday to Friday 09:00-17:00, nobody is in on Saturdays.",
                                  "Calls Monday to Friday 09:00-17:00, I cannot do earlier.", "Closed on public holidays, calls otherwise Monday to Friday 09:00-17:00.",
                                  "Calls weekdays 09:00-17:00, the owner doesn't mind a short notice.", "Calls weekdays 09:00-17:00, the owner doesn't work weekends.",
                                  "Calls 09:00-17:00 Monday to Friday and I will not move that.", "We don't do calls on weekends, weekdays are fine from 09:00 to 17:00.",
                                  "Calls Monday to Friday 09:00-17:00, no problem on Saturdays either.", "Calls Monday to Friday 09:00-17:00, nobody is in on Friday 1 January.",
                                  "Calls Monday to Friday 09:00-17:00 and Fridays are not a problem.",
                                  "Calls Monday to Friday 09:00-17:00 and are closed 24 December to 2 January."])
def test_a_no_in_another_part_does_not_turn_the_open_hours_round(text):
    week, br = read(text)
    assert week == WEEK and nobreak(br)


@pytest.mark.parametrize("text,shut", [("Calls weekdays 09:00-17:00 and I cannot do Fridays.", 4), ("Calls weekdays 09:00-17:00 but the owner never takes calls on Wednesdays.", 2),
                                       ("Calls weekdays 09:00-17:00 and the owner doesn't take calls on Wednesdays.", 2),
                                       ("Nobody answers on Fridays, calls weekdays 09:00-17:00.", 4), ("Not on Fridays: calls weekdays 09:00-17:00.", 4)])
def test_the_day_it_names_is_closed(text, shut):
    week, br = read(text)
    assert week == [None if d == shut else x for d, x in enumerate(WEEK)] and nobreak(br)


@pytest.mark.parametrize("text,days", [("Calls 09:00-17:00 Monday to Friday, the lunch hour 12:00-13:00 is kept free.", range(7)),
                                       ("Calls Monday to Friday 09:00-17:00, and on Mondays nobody is there between 12:00 and 13:00.", [0])])
def test_a_no_with_hours_of_its_own_is_a_break_beside_them(text, days):
    week, br = read(text)
    assert week == WEEK and br == [[(12 * H, 13 * H)] if d in days else [] for d in range(7)]


@pytest.mark.parametrize("text,days", [("Never call on Monday, Wednesday or Friday between 12:00 and 13:00.", (0, 2, 4)), ("Never, under any circumstances, call between 12:00 and 13:00.", range(7)),
                                       ("Between 12:00 and 13:00, no calls please.", range(7)), ("Between 12:00 and 13:00 the owner is at lunch, so no calls then.", range(7)),
                                       ("From 12:00 to 13:00 we load the trucks, please don't call then.", range(7)), ("No calls, Monday to Friday 12:00-13:00.", range(5)),
                                       ("For calls: between 12:00 and 13:00 the owner is at lunch and cannot talk.", range(7)),
                                       ("No meetings: weekdays 12:00-13:00.", range(5)), ("Do not call between 12:00 and 13:00, the crew is loading.", range(7))])
def test_a_forbidden_hour_is_still_only_a_break(text, days):
    week, br = read(text)
    assert week is None and br == [[(12 * H, 13 * H)] if d in days else [] for d in range(7)]


@pytest.mark.parametrize("text,days,a,b", [("The owner is on site 09:00-12:00 on Mondays, nobody takes calls then.", (0,), 9, 12), ("Between 08:00 and 12:00 we are on the road, I can't take calls.", range(7), 8, 12),
                                           ("The owner is away 08:00-12:00 for meetings, nobody takes calls then.", range(7), 8, 12),
                                           ("The owner sees patients 08:00-13:00, he doesn't answer calls.", range(7), 8, 13), ("The owner is in the kitchen 11:00-15:00 and isn't able to take calls.", range(7), 11, 15),
                                           ("He is available for his team 09:00-11:00, not for calls.", range(7), 9, 11),
                                           ("I teach 13:00-17:00 on Tuesdays and can't take calls.", (1,), 13, 17), ("From 13:00 to 17:00 on Fridays the office is empty, so calls will not be answered.", (4,), 13, 17),
                                           ("Deliveries are 07:00-11:00 every day, we cannot take calls in that time.", range(7), 7, 11), ("Stock-taking is Thursday 13:00-18:00 and nobody can come to a call.", (3,), 13, 18),
                                           ("We are at the fair 09:00-18:00 on Thursday and Friday, so no calls on those days.", (3, 4), 9, 18), ("The owner is with customers 10:00-14:00, he does not take calls.", range(7), 10, 14),
                                           ("Fridays 13:00-17:00 the phones are off, don't book calls.", (4,), 13, 17), ("Calls: the owner is out 12:00-16:00 on Mondays, he cannot talk then.", (0,), 12, 16)])
def test_what_somebody_does_at_a_time_and_a_no_behind_it_forbids_that_time(text, days, a, b):
    """The fifth reading: these had become the only hours for calls."""
    week, br = read(text)
    assert week is None and br == [[(a * H, b * H)] if d in days else [] for d in range(7)]


def test_a_busy_time_of_a_mail_and_beside_open_hours():
    assert read("The buyers are in the field 07:00-15:00, they do not read mail.", "mail") == (None, [[(7 * H, 15 * H)]] * 7)
    assert read("Calls weekdays 09:00-17:00, the owner is out 12:00-13:00 and can't talk.") == (WEEK, [[(12 * H, 13 * H)]] * 7)
    assert read("Calls weekdays 09:00-17:00, lunch 12:00-13:00, no calls on Friday afternoon.")[0][:4] == WEEK[:4]
    assert read("Emails may go out 08:00-18:00 on weekdays and 10:00-14:00 on Saturday, never on Sunday.", "mail")[0] == [(8 * H, 18 * H)] * 5 + [(10 * H, 14 * H), None]


@pytest.mark.parametrize("text", ["From 12:00 to 13:00 calls are forwarded, nobody picks up.", "From 12:00 to 16:00 calls go to a machine, nobody answers.", "We work 08:00-16:00 on weekdays, so please no calls in the evening.",
                                  "The owner is in the yard 10:00-14:00 London, he does not take calls."])
def test_what_is_not_clear_is_left_to_the_agents(text):
    week, br = read(text)
    assert week is None and nobreak(br)


def test_a_short_window_is_clear():
    assert read("Calls weekdays 10:00-12:00, I cannot do earlier.")[0] == [(10 * H, 12 * H)] * 5 + [None, None]


# --- a number that says something more ----------------------------------------------------------------------------------
def tier(text):
    facts = {"products": [], "now": 3 * 86400, "active_orders": 9, "placed": [{"product_id": "x", "team": f"t{i}", "at": 2 * 86400.0} for i in range(9)]}
    r = {"id": "L1", "rule": text, "quotes": [text], "value": None, "confirmed": True, "learned_at_days": 0}
    got = [L.tier_for(c, why) for c in L.compile_rules([r], KINDS) if c["kind"] and c["kind"]["check"] in L.PLACES_CHECKS for why in [L.check(c, "order_pilot", {}, facts)] if why]
    return got[0] if got else None


@pytest.mark.parametrize("text", ["Only one pilot a week with the owner on the kick-off.", "Up to four pilots a month with a visit on site.", "Only three pilots a year as a free trial.",
                                  "Only one pilot a month since we raised the price.", "Only one pilot a month since we have raised the price.", "No more than two pilots a quarter so far.",
                                  "Only two pilots this year are still open.", "Only two pilots a month with a team bigger than 50.", "Only one pilot a week as part of the fair."])
def test_a_number_that_says_something_more_goes_to_the_owner(text):
    assert tier(text) != "never"


@pytest.mark.parametrize("text", ["Only two pilots a month since the crew is small.", "At most three pilots a quarter, as we have only two engineers.", "Only two pilots a month due to the size of the team.",
                                  "Only one pilot can start this month so we must choose well.", "We can start only one pilot this month with the crew we have.", "We can run two pilots a month, as a maximum.",
                                  "Only two pilot places are still open this month."])
def test_a_reason_behind_a_plain_limit_leaves_it_a_limit(text):
    assert tier(text) == "never"


# --- the no in "doesn't", "isn't", "hasn't", in every list of words that looks for one ----------------------------------
def test_a_no_inside_a_word_is_a_no_everywhere():
    from opagent import discovery, plan
    for no in ("doesn't", "doesn\u2019t", "isn't able to", "couldn't"):
        said = f"The crew {no} work for banks."
        assert discovery.RULE_WORD.search(said) and discovery._STATES.search(said) and discovery._SHUT.search(said) and L.NEGATION.search(said) and plan._CANNOT.search(said) and context._FORBIDS.search(said)
    assert L.excluded_phrases("The team doesn't sell to banks.") == L.excluded_phrases("The team does not sell to banks.") != []


def groups(text):
    return [x["words"] for x in L.excluded_phrases(text)]


@pytest.mark.parametrize("text", ["That isn't a problem, we sell to schools.", "That is not a problem, we sell to schools.", "No problem, we sell to schools.", "Sure we sell to banks, it doesn't matter how big.",
                                  "We work with farms, that hasn't changed.", "Yes, we take on farms, I couldn't be happier with them.", "Why wouldn't we work with banks?", "We didn't sell to banks last year, but we do now.",
                                  "The owner hasn't decided yet whether we sell to resellers.", "We haven't had trouble when we sell to banks.", "There is no reason not to sell to banks.", "We never decline schools.",
                                  "Working with banks is not a problem.", "Credit cards are not accepted.", "Discounts are declined.", "We can't wait to work with banks.", "I don't see why we wouldn't sell to schools.",
                                  "Nobody complains when we work with banks.", "We work with banks but the owner must sign.", "We take on all schools, except when the term ends."])
def test_a_harmless_no_holds_no_customers_back(text):
    """The seventh reading: a no anywhere in the sentence had been enough, and "we sell to schools" would have kept every school out."""
    assert groups(text) == []


@pytest.mark.parametrize("text,who", [("As a matter of policy we never sell to banks.", ["banks"]), ("For legal reasons we do not sell to banks.", ["banks"]), ("Do not, under any circumstances, sell to banks.", ["banks"]),
                                      ("We sell to anyone, but not to banks.", ["banks"]), ("We serve cafes but do not work with bars.", ["bars"]), ("We decline banks.", ["banks"]), ("We no longer work with banks.", ["banks"]),
                                      ("We aren't allowed to sell to banks or insurers.", ["banks", "insurers"]), ("Banks we do not work with, sorry.", ["banks"]),
                                      ("Selling to banks is not allowed.", ["banks"]), ("Selling to banks isn't allowed.", ["banks"]), ("Working with banks is not something we do.", ["banks"]),
                                      ("We sell to banks under no circumstances.", ["banks"]), ("We sell to banks never, the owner forbids it.", ["banks"]), ("We never sell to banks, understood?", ["banks"]),
                                      ("We refuse to work with banks.", ["banks"]), ("We refuse banks.", ["banks"]), ("Banks are declined.", ["banks"]), ("Banks are not served.", ["banks"]), ("Nobody here sells to banks.", ["banks"]),
                                      ("We sell to anyone except banks.", ["banks"]), ("We work with everybody but banks.", ["banks"]), ("We stopped selling to banks in March.", ["banks"]), ("We neither sell to banks nor to insurers.", ["banks", "insurers"]),
                                      ("When it comes to banks, we don't work with them.", ["banks"]), ("We didn't and we don't sell to banks.", ["banks"]), ("We never, ever work for banks.", ["banks"]),
                                      ("We don't sell our harness to banks.", ["banks"]), ("We do no business with banks.", ["banks"])])
def test_a_true_no_still_does(text, who):
    assert groups(text) == who
    c = [x for x in L.compile_rules([{"id": "L1", "rule": text, "quotes": [text], "confirmed": True}], KINDS) if x["kind"]]
    why = L.check(c[0], "send_message", {"kind": "first"}, {"products": [], "now": 86400.0, "profile": "A bank, an insurer and a bar in Leeds"})
    assert [x["kind"]["id"] for x in c] == ["excluded_customers"] and why and L.tier_for(c[0], why) == "never"


def market():
    ps = yaml.safe_load((ROOT / "market" / "prospects.yaml").read_text(encoding="utf-8"))
    ps = ps.get("prospects", ps) if isinstance(ps, dict) else ps
    for p in ps:
        c, people = p["company"], "; ".join(f"{x['id']} = {x['name']} ({x['role']})" for x in p["people"])
        yield f"Team {p['id']}: {c['name']}, {c['size']} people, builds {c['builds']}. Public notes: {c.get('public_notes') or 'none'}. People: {people}."


def held(text, profiles):
    c = [x for x in L.compile_rules([{"id": "L1", "rule": text, "quotes": [text], "confirmed": True}], KINDS) if x["kind"] and x["kind"]["check"] == "excluded_in_profile"]
    return sum(bool(L.check(x, "send_message", {"kind": "first"}, {"products": [], "now": 86400.0, "profile": p})) for x in c for p in profiles)


@pytest.mark.parametrize("text", ["We don't take on changes without a written spec.", "We never work with unclear specs.", "We do not take on bug fixes without a test suite.", "Web changes we do not take on, sorry.", "We stopped working with fixed bids.",
                                  "We stopped working with small fixes on Fridays.", "Nobody works with the test suite on live systems.", "We work with any backlog except bug reports from end users.", "We take on every change but API redesigns.",
                                  "We stopped selling to small teams without a spec.", "We don't do business with a spec that changes every day.", "None of us works with web forms.", "Working with small teams is not possible on the premium plan.",
                                  "Selling to a small team is not possible without a product lead.", "The product lead is not taken on as a contact, ask the CTO.", "We don't sell to public bodies.", "We don't take on such orders alone.",
                                  "Pilots are not served from the Leeds depot.", "We don't sell to teams under five people."])
def test_a_rule_about_the_work_holds_no_customer_of_the_market(text):
    """The ninth reading: "we don't take on changes without a written spec" made 26 of 30 customers wait, for one word they all share."""
    assert held(text, list(market())) == 0


def test_a_word_that_tells_who_they_are_is_enough_to_ask_and_a_shop_is_not():
    rule = "We never sell to betting shops."
    assert held(rule, ["A betting office in Leeds"]) == 1 and held(rule, ["A bike shop in Leeds"]) == 0
    assert held("We never sell to small hotels.", ["A hotel with 90 rooms"]) == 1 and held("We never sell to small hotels.", ["A small bakery"]) == 0
    assert held("We never sell to banks.", ["Team p1: Oak Ltd, 9 people, builds chairs. Public notes: none. People: a1 = Mark Banks (Owner)."]) == 0
    c = L.excluded_phrases("We never sell to teams in sanctioned regions unless the owner agrees, or to resorts.")
    assert [(x["words"], x["qualified"]) for x in c] == [("sanctioned regions", True), ("resorts", False)]


def test_a_harmless_no_is_no_rule_for_all_and_lifts_an_old_one():
    from opagent import discovery as D
    for text in ("That isn't a problem, we sell to schools all the time.", "We haven't had any trouble with banks so far.", "It doesn't matter which plan they pick, the price is the same."):
        assert D.rules_for_all("p1", text, ["Hadley Freight"], [], 86400.0) == [] and not D._STATES.search(text)
    old = {"quotes": ["We never sell to banks."], "source": {"cycle": 1}}
    assert D.opens({"quotes": ["Banks are fine now, that hasn't been a problem since March."], "source": {"cycle": 2}}, old)
    assert not D.opens({"quotes": ["Banks aren't allowed now."], "source": {"cycle": 2}}, old)


def test_a_limit_that_ends_in_ok_is_a_limit():
    assert tier("Only two pilots a month, ok?") == tier("You know we only take two pilots a month, right?") == "never"
    assert read("Calls only weekdays 09:00-17:00, ok?")[0] == WEEK and read("Don't call before 09:00, ok?")[0] == [(9 * H, 24 * H)] * 7
    assert read("No calls 12:00-13:00, is that clear?") == (None, [[(12 * H, 13 * H)]] * 7)
    assert hours.is_question("Don't you call before 09:00?") and hours.is_question("So can we call at 12:00?") and not hours.is_question("Do not call before 09:00, understood?")


def test_two_things_that_are_not_done_at_a_busy_time():
    text = "We are at the fair 09:00-18:00 on Thursday, we can't take calls and don't read mails then."
    assert read(text) == read(text, "mail") == (None, [[], [], [], [(9 * H, 18 * H)], [], [], []])


def test_what_is_asked_or_denied_limits_nothing():
    assert L.all_places({"quotes": ["It isn't true that we only take two pilots a month."]}) == L.all_places({"quotes": ["Can we only take two pilots a month?"]}) == []
    assert read("Isn't 09:00-17:00 on weekdays fine for calls?") == (None, [[]] * 7)
    assert read("Mails weekdays 08:00-18:00, the buyers don't work on Saturdays and wouldn't read them.", "mail")[0] == [(8 * H, 18 * H)] * 5 + [None, None]


@pytest.mark.parametrize("text", ["The crew doesn't take more than two pilots a month.", "We shouldn't take more than two pilots a month.", "We mustn\u2019t exceed two pilots a month."])
def test_no_more_than_so_many_with_such_a_no(text):
    assert tier(text) == "never"


# --- a long answer of a colleague ---------------------------------------------------------------------------------------
LONG = ("We do deliver to Hamburg and the crew knows the port well. But not in December: the crew is away until 5 January. " +
        " ".join(f"The canning day at a Hamburg site costs the day price and what the crew does at the site is point {i} of our list." for i in range(8)) + " I must see their insurance paper first.")
ASK = "Can you do a canning day at our Hamburg site, and what does the day cost?"


@pytest.mark.parametrize("ask", [ASK, ""])
def test_a_no_and_a_condition_are_never_cut_out_of_an_answer(ask):
    text = context._what_fits(LONG, ask, 600)
    assert len(text) <= 600 and "But not in December" in text and "I must see their insurance paper" in text and text.startswith("We do deliver") and "had no room" not in text


def test_the_gap_stands_where_something_is_missing():
    text = context._what_fits(LONG, "insurance paper", 400)
    assert "[...] I must see" in text and text.count("[...]") == 1


def test_a_no_comes_before_a_condition_and_both_before_the_rest():
    fill = " ".join(f"The Hamburg day costs {i}00." for i in range(1, 9))
    said = f"We go to Hamburg. {fill} They need power on the quay. {fill} We never go in December."
    text = context._what_fits(said, ASK, 230)
    assert "We never go in December." in text and "They need power" in text and "had no room" not in text
    said = f"We go to Hamburg. {' '.join(f'They need power on the quay number {i}.' for i in range(9))} We never go in December."
    text = context._what_fits(said, ASK, 300)
    assert "We never go in December." in text and "quay number 0" in text and "quay number 8" not in text and "had no room here" in text and len(text) <= 300


def test_of_the_rest_what_the_customer_asks_is_kept():
    said = "We go to Hamburg. " + " ".join(f"The hall has a green door and a bell with number {i}." for i in range(12)) + " The canning day costs 900 there, with the crew, the cans and the truck in it."
    text = context._what_fits(said, ASK, 300)
    assert "The canning day costs 900 there, with the crew, the cans and the truck in it." in text and "bell with number 0" in text and "bell with number 9" not in text


def test_a_refusal_without_a_no_is_one_too_and_room_is_kept_only_when_it_is_needed():
    fill = " ".join(f"The Hamburg day costs {i}00 and the canning crew comes by truck." for i in range(1, 9))
    assert "fully booked in December" in context._what_fits(f"We go to Hamburg. {fill} The crew is fully booked in December.", ASK, 300)
    assert "Forget December though" in context._what_fits(f"We go to Hamburg. {fill} Forget December though.", ASK, 300)
    text = context._what_fits(f"We go to Hamburg. {fill}", ASK, 500)
    assert "had no room" not in text and len(text) > 396


def test_a_no_without_room_is_said():
    text = context._what_fits(" ".join(f"Site {i} cannot be served by the crew that we have here in the north." for i in range(12)), ASK, 400)
    assert len(text) <= 400 and "had no room here: ask again" in text and "[...]" in text


def test_a_second_no_stands():
    rec = yaml.safe_load((ROOT / "registry" / "agents" / "conversation.yaml").read_text(encoding="utf-8"))
    assert "The second answer stands, whatever its reason" in " ".join(rec["instructions"].split())
