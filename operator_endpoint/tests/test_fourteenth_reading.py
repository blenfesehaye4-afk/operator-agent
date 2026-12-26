"""The fourteenth reading (Claude Fable): stops and their end, a bare hour beside weekdays, a change of address that is no opt-out, a yes with a day in it."""
import pytest

from opagent import ownerwords, policy

from .test_thirteenth_reading import ALL, closed

LATER = [d + 13 for d in range(3, 20)]          # said on day 3, looked at up to day 19


@pytest.mark.parametrize("said,want", [
    ("No calls after 5 on weekdays.", {22: "......x", 25: "......x", 26: "......x"}), ("Never call after 5 on a weekday.", {22: "......x", 25: "......x", 26: "......x"}), ("No calls after 5 on Fridays.", {22: "......x"}),
    ("Please no calls after 4 on Fridays.", {22: ".....xx"}), ("Calls are possible after 9 on weekdays.", {}), ("Calls only after 9 on weekdays.", {22: "x......", 23: ALL, 24: ALL, 25: "x......", 26: "x......"}), ("Calls are fine after 5 on weekdays, but no calls on Sundays.", {24: ALL}), ("No calls before 9 on Mondays.", {25: "x......"}), ("No calls before 2 on Mondays.", {25: "xxxx..."}), ("No calls after 11 on Fridays.", {22: "..xxxxx"}), ("No calls after 5 on Friday the 22nd of September.", {22: ALL})])
def test_a_bare_hour_beside_a_day(said, want):
    got = closed(said, "call", 9, 14)
    assert got == want or said.endswith("September.") and 22 in got


def test_a_bare_hour_for_mails():
    assert closed("No e-mails after 6 on weekdays.", "mail", 9, 14) == {22: "......x", 25: "......x", 26: "......x"}


@pytest.mark.parametrize("said,stops", [
    ("Pause outreach.", True), ("Stop the emails for now.", True), ("Hold off on emails until I say.", True), ("Please stop emailing customers until you hear from me.", True), ("Pause the emails.", True), ("OK, please halt all mailings.", True),
    ("Stop the emails to Marta.", False), ("Hold the call.", False), ("Stop the emails about the old price.", False), ("Pause the emails for two lines and then go on.", False), ("Stop calling customers.", False)])
def test_a_plain_stop(said, stops):
    assert sorted(closed(["Hello.", said], "mail", 3, 20)) == (LATER if stops else [])


def test_a_stop_of_calls():
    assert sorted(closed(["Hello.", "Stop calling customers."], "call", 3, 20)) == LATER


@pytest.mark.parametrize("said,shut", [("No mails until I am back on Monday.", [16, 17]), ("No mails until I return Monday.", [16, 17]), ("No mails until I get back to you on Monday.", [16, 17]), ("No mails until I am back sometime on Monday.", [16, 17]), ("No mails until we are back on 25 September.", list(range(16, 25))), ("No mails until we are back on the 25th.", list(range(16, 25))), ("No mails until I'm back from the fair on Thursday.", list(range(16, 21)))])
def test_until_i_am_back_on_monday_ends_on_monday(said, shut):          # (said on Saturday 16 September)
    assert sorted(closed(["Hello.", said], "mail", 3, 20)) == shut
    assert sorted(closed(["Hello.", said.replace("mails", "calls")], "call", 3, 20)) == shut


@pytest.mark.parametrize("said", ["No mails until I am back, tomorrow at the latest.", "No mails until I am back at 14:00 tomorrow."])
def test_until_i_am_back_with_a_day_is_not_for_ever(said):
    assert len(closed(["Hello.", said], "mail", 3, 20)) < 17


@pytest.mark.parametrize("said", ["No mails until I let you know on Monday.", "No mails until we say so on Friday."])
def test_until_i_tell_you_lasts_until_they_tell(said):
    assert sorted(closed(["Hello.", said], "mail", 3, 20)) == LATER
    assert sorted(closed(["Hello.", said, "You can send e-mails again."], "mail", 3, 20)) == []          # (nothing of it is left)


def test_until_i_am_back_without_a_day():
    assert sorted(closed(["Hello.", "No mails until I am back."], "mail", 3, 20)) == LATER


@pytest.mark.parametrize("said,open_from", [
    ("Go ahead with the emails.", 0), ("You can send emails now.", 0), ("The pause is over.", 0), ("Lift the pause on emails.", 0), ("Please start the outreach back up.", 0), ("Unpause outreach.", 0), ("OK, resume.", 0), ("Thanks, the stop is lifted.", 0),
    ("Resume outreach next Monday.", 5), ("Resume outreach tomorrow.", 4), ("Resume outreach from the 30th.", 17), ("Resume outreach from 25 September.", 12),
    ("Resume outreach after the weekend.", None), ("Resume outreach in October.", None), ("Resume outreach next week.", None), ("We will resume outreach when the new prices are in.", None), ("We'll resume outreach once I am back.", None),
    ("I will tell you when to resume outreach.", None), ("Write to Marta again about the invoice.", None), ("Customers are writing to us again.", None), ("Again, please keep the emails paused.", None), ("You can call customers now.", None)])
def test_what_ends_a_stop_and_when(said, open_from):
    assert sorted(closed(["Pause all outreach.", said], "mail", 0, 20)) == [d + 13 for d in range(20 if open_from is None else open_from)]


def test_the_end_of_a_stop_with_an_exception():
    assert sorted(closed(["Pause all outreach.", "You may e-mail customers again, but not on Sundays."], "mail", 0, 20)) in ([], [17, 24, 31])


@pytest.mark.parametrize("said,shut", [("No e-mails until the 25th.", range(16, 25)), ("No e-mails before the 22nd.", range(16, 22)), ("No e-mails from the 22nd to the 25th.", range(22, 26)), ("No e-mails until Friday the 22nd.", range(16, 22))])
def test_the_nth_without_a_month(said, shut):
    assert sorted(closed(["Hello.", said], "mail", 3, 20)) == list(shut)


@pytest.mark.parametrize("said,yes", [
    ("Yes, Tuesday works for the start.", True), ("Happy to pay 1100, call me to arrange.", True), ("Yes - phone me when you are ready to start.", True), ("Go on then, 1100.", True), ("Yes, still interested, Tuesday at 10 is fine.", True),
    ("Yes, tell me when to call.", True), ("Yes, if it is still three changes.", False), ("Sure, 10am works.", False), ("OK, Friday works.", False), ("OK for the call.", False), ("1100 is steep.", False)])
def test_a_yes_with_a_day_in_it(said, yes):
    assert ownerwords.agrees_to_pay(said, 1100.0) is yes


@pytest.mark.parametrize("said,away", [
    ("We are choosing a different contact person for this.", False), ("We are picking a different date for the kickoff.", False), ("We are hiring a different project lead, she starts Monday.", False),
    ("We choose a different approach each quarter, so a pilot suits us.", False), ("We'll run the pilot in-house first and then with you.", False), ("We keep the project in-house until the pilot starts.", False),
    ("We run the service in-house today and want you to take it over.", False), ("We found another.", True), ("We chose a different local supplier.", True), ("We hired someone else.", True), ("We will do it in-house.", True)])
def test_another_person_or_day_is_no_other_firm(said, away):
    assert ownerwords.turns_away(said) is away


@pytest.mark.parametrize("said,clear", [
    ("Thanks, interesting. Please remove our old contact address from your records and use ida.new@quillstone.example instead.", False), ("Drop our old contact address from your records and use this one.", False),
    ("Please remove our old address from your list and use this one.", False), ("Take my old address off your list, I read this one.", False), ("Drop our second address from the mailing list.", False), ("Take our address off your mailing list.", True),
    ("Can you take our CFO's address off the cc list?", False), ("Please delete our old office address from the quote.", False), ("Please remove our company email address from the invoice, it is wrong.", False), ("Strike our old phone details from the order form.", False),
    ("Remove our company email address from your mailing list.", True), ("Take our address off all your lists.", True), ("Please remove our address from your list.", True), ("Remove me from your list.", True)])
def test_a_change_of_address_is_no_opt_out(said, clear):
    assert (policy.classify_opt_out(said)[0] == "clear") is clear
