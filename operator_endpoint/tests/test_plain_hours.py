"""The owner's rules about WHEN, read by the model into a form (plainhours.py): the form is checked, and its plain sentences close exactly the moments they say."""
import random
from datetime import datetime, timedelta, timezone

import pytest

from operator_endpoint import plainhours as ph
from operator_endpoint.model_gate import ModelGaveUp, ModelRetryLater
from operator_endpoint.ownerhours import OwnersHours

T0 = datetime(2028, 9, 13, tzinfo=timezone.utc).timestamp()          # a Wednesday
START = datetime(2028, 9, 13, tzinfo=timezone.utc)
FAR = "no calls or e-mails, pause, resume again, UTC, morning lunch evening"          # words with which every form passes the check of its words


def limit(form, about="call", days=(), a="", b="", first="", last="", clock="", quote="no calls"):
    return {"about": about, "form": form, "days": list(days), "from_time": a, "to_time": b, "first_date": first, "last_date": last, "clock": clock, "quote": quote}


def rule(text=FAR, day=0.0, rid="r1", quotes=()):
    return {"id": rid, "rule": text, "quotes": list(quotes), "learned_at_days": day}


def plain(x, r=None):
    r = r or rule()
    return ph.sentences(x, r, (START + timedelta(days=r["learned_at_days"])).date())


def shut(text, about, hours=24 * 21, home="UTC", day=0.0):
    o = OwnersHours([rule(text, day)], about, home, start=T0)
    return [bool(o.shut(T0 + 3600 * h + 900, 0, 0)) for h in range(hours)]


def wanted(x, h):
    """The same limit, worked out without any sentence."""
    t = START + timedelta(hours=h, minutes=15)
    m, name = t.hour * 60 + 15, f"{t:%A}"
    a, b = (int(v[:2]) * 60 + int(v[3:]) if v else None for v in (x["from_time"], x["to_time"]))
    inside = (a is None or m >= a) and (b is None or m < b)
    if x["form"] == "only":
        return not (inside and (not x["days"] or name in x["days"]))
    if x["form"] == "never":
        night = a is not None and b is not None and a > b
        return (m >= a or m < b if night else inside) and (not x["days"] or name in x["days"])
    if x["form"] == "dates":
        return x["first_date"] <= f"{t:%Y-%m-%d}" <= x["last_date"] and inside
    return x["form"] == "stop"


def test_every_form_closes_what_it_says_and_nothing_else():
    rnd, n = random.Random(14), 0
    for _ in range(400):
        form, about = rnd.choice(["only", "never", "never", "dates", "stop"]), rnd.choice(["mail", "call"])
        days = [] if form in ("dates", "stop") else sorted(rnd.sample(ph.DAYS, rnd.choice([0, 1, 2, 5])), key=ph.DAYS.index)
        a, b = (rnd.choice(["", *(f"{h:02d}:{m}" for h in range(6, 21) for m in ("00", "30"))]) for _ in (1, 2)) if form != "stop" else ("", "")
        first = START + timedelta(days=rnd.randrange(0, 18)) if form == "dates" else None
        last = first + timedelta(days=0 if a or b else rnd.randrange(0, 6)) if first else None
        x = limit(form, about, days, a, b, f"{first:%Y-%m-%d}" if first else "", f"{last:%Y-%m-%d}" if last else "", rnd.choice(["", "UTC"]))
        got = plain(x)
        if isinstance(got, str):
            assert form in ("only", "never") and not days and not a and not b or a and b and a >= b, (x, got)
            continue
        n += 1
        said = " ".join(got[about])
        assert shut(said, about) == [wanted(x, h) for h in range(24 * 21)], (x, said)
        assert not any(shut(said, "call" if about == "mail" else "mail")), said
    assert n > 250


def test_utc_in_the_form_is_utc_for_an_owner_who_lives_elsewhere():
    x = limit("never", days=["Friday"], a="16:00", clock="UTC")
    said = " ".join(plain(x)["call"])
    got = shut(said, "call", home="UTC-5")
    assert [h for h in range(24 * 9) if got[h]][:1] == [24 * 2 + 16] and " ".join(plain({**x, "clock": ""})["call"]) != said          # (Friday 15 September, 16:00 UTC)


def test_until_midnight_is_the_rest_of_the_day():
    assert plain(limit("never", a="18:00", b="24:00", days=["Friday"]), rule("no calls 18:00 to 24:00")) == {"call": ["No calls after 18:00 on Fridays."]}


def test_a_limit_for_both_is_two_sentences():
    assert plain(limit("never", "both", ["Sunday"])) == {"mail": ["No e-mails on Sundays."], "call": ["No calls on Sundays."]}


@pytest.mark.parametrize("x,text,why", [
    (limit("never", days=["Friday"], quote="no calls on Monday"), "No calls on Friday.", "quote"), (limit("never", days=["Friday"], quote=""), "No calls on Friday.", "quote"),
    (limit("never", a="17:00"), "No calls after 4.", "does not say 17:00"), (limit("never", a="25:00"), "No calls after 5.", "no time"), (limit("never", a="five"), "No calls after five.", "no time"), (limit("never"), "No calls.", "neither"),
    (limit("only", a="17:00", b="09:00"), "Calls 9 to 5, no calls else", "end before"), (limit("never", days=ph.DAYS), "No calls.", "every day"), (limit("never", days=["Friday"], a="18:00", b="08:00"), "No calls on Friday from 18:00 to 08:00", "night"),
    (limit("dates", first="2028-09-20", last="2028-09-19"), "No calls", "dates"), (limit("dates", first="2028-09-20", last=""), "No calls", "dates"), (limit("dates", first="2027-09-20", last="2028-09-21"), "No calls", "dates"),
    (limit("dates", first="2028-09-20", last="2029-09-19"), "No calls", "dates"), (limit("dates", first="2028-09-01", last="2028-09-20"), "No calls", "dates"), (limit("dates", first="2029-12-20", last="2029-12-21"), "No calls", "dates"), (limit("dates", first="2028-09-20", last="2028-09-22", a="14:00"), "No calls after 14:00", "several"),
    (limit("stop", quote="calls are fine"), "Calls are fine.", "does not stop"), (limit("again", quote="calls pause"), "Calls pause.", "does not end"), (limit("again", first="2031-01-01", quote="calls again"), "Calls again.", "dates"),
    (limit("never", days=["Friday"], clock="other"), "No calls on Friday in Rome.", "clock"), (limit("never", a="17:00", clock="UTC"), "No calls after 17:00.", "UTC")])
def test_a_form_that_the_words_do_not_carry_is_not_used(x, text, why):
    got = plain(x, rule(text))
    assert isinstance(got, str) and why in got


@pytest.mark.parametrize("text,t", [("after two", "14:00"), ("after 2", "14:00"), ("after 14:00", "14:00"), ("until half past five", "17:30"), ("at a quarter to nine", "08:45"), ("before lunch", "12:00"), ("after 14h", "14:00"), ("from 12 to 1", "13:00")])
def test_an_hour_is_found_in_the_words(text, t):
    assert ph._said(ph._clock(t), text)


@pytest.mark.parametrize("text,t", [("after two", "15:00"), ("after 12:30", "16:00"), ("on 22 September", "09:00"), ("after 5", "16:00"), ("after five", "16:15")])
def test_an_hour_that_nobody_said(text, t):
    assert not ph._said(ph._clock(t), text)


def test_the_end_of_a_stop():
    stop, on = rule("Pause outreach.", 0.0, "a"), rule("Outreach can go on after the weekend, but not on Sundays.", 2.0, "b")
    end = [limit("again", "both", first="2028-09-18", quote="Outreach can go on after the weekend"), limit("never", "both", ["Sunday"], quote="not on Sundays")]
    ask = asker({"1": [limit("stop", "both", quote="Pause outreach")], "2": end}, {"1": [limit("stop", "both", quote="Pause outreach")], "2": end})
    known, notes = ph.read([stop, on], ask, "UTC", T0)
    assert known[ph.key(on)]["mail"] == "E-mails may go out again from 18 September 2028. No e-mails on Sundays." and "Your form closes these moments" in ask.asked[1] and all(n["first"] == n["second"] for n in notes)
    for about in ("mail", "call"):
        o = OwnersHours(ph.apply([stop, on], about, known), about, "UTC", start=T0)
        assert [d for d in range(20) if o.shut(T0 + 86400 * d + 43200, 0, 0)] == [0, 1, 2, 3, 4, 11, 18]
    form = {"1": [limit("again", "mail", quote="Outreach can go on"), limit("never", "both", ["Sunday"], quote="not on Sundays")]}
    now, _ = ph.read([on], asker(form, form), "UTC", T0)
    assert now[ph.key(on)] == {"mail": "E-mails may go out again. No e-mails on Sundays.", "call": "No calls on Sundays."}


def asker(*forms):
    """The model of these tests: each question gets the next form, {id: limits}."""
    left, asked = list(forms), []

    def ask(system, prompt, schema):
        asked.append(prompt)
        x = left.pop(0)
        if isinstance(x, Exception):
            raise x
        return {"rules": [{"id": k, "limits": v} for k, v in x.items()]}
    ask.asked = asked
    return ask


def test_a_moment_that_code_would_close_is_asked_about_once_more():
    r = rule("No calls on Fridays. No calls after 17:00.")
    ask = asker({"1": [limit("never", a="17:00", quote="No calls after 17:00")]}, {"1": [limit("never", a="17:00", quote="No calls after 17:00"), limit("never", days=["Friday"], quote="No calls on Fridays")]})
    known, notes = ph.read([r], ask, "UTC", T0)
    assert "calls on Friday 2028-09-15 at" in ask.asked[1] and known[ph.key(r)] == {"call": "No calls after 17:00. No calls on Fridays."} and len(notes) == 1
    ask = asker({"1": [limit("never", a="17:00", quote="No calls after 17:00")]}, {"1": [limit("never", a="17:00", quote="No calls after 17:00")]})
    assert ph.read([r], ask, "UTC", T0)[0][ph.key(r)] == {"call": "No calls after 17:00."}                  # asked twice, the same answer: the model reads it so


def test_a_story_about_the_past_closes_nothing_once_the_model_has_looked_twice():
    r = rule("We had no calls on Fridays.")
    assert any(shut(r["rule"], "call"))                                                                     # code alone takes it for a rule
    ask = asker({"1": []}, {"1": []})
    known, notes = ph.read([r], ask, "UTC", T0)
    assert known[ph.key(r)] == {"call": ph.ANY} and len(ask.asked) == 2 and not any(shut(ph.apply([r], "call", known)[0]["rule"], "call"))
    assert ph.read([r], asker({"1": []}, {}), "UTC", T0)[0][ph.key(r)] == {}                                # no second answer: code keeps it closed
    quiet = asker({"1": []})
    assert ph.read([rule("Calls last ten minutes on Fridays.")], quiet, "UTC", T0)[0][ph.key(rule("Calls last ten minutes on Fridays."))] == {} and len(quiet.asked) == 1


def test_the_agent_asks_once_and_keeps_to_the_answer(tmp_path):
    """The whole way: a rule of the owner, the model's form, and the calendar that offers no call at that time; after a restart nothing is asked again."""
    from operator_endpoint.adapters import owners_rules

    from .conftest import Harness
    x = Harness(tmp_path)
    x.start()
    b = x.app.bridge
    rules = [rule("I pick the kids up at three, so no calls after two.")]
    b.op.reg.learned_rules = lambda: rules
    n, fail = [], [ModelRetryLater("busy")]

    class Model:
        def ask_json(self, what, model, system, prompt, schema):
            n.append(what)
            if fail:
                raise fail.pop()
            return {"rules": [{"id": "1", "limits": [limit("never", a="14:00", quote="no calls after two")]}]}
    old, b.model = b.model, Model()
    b._read_hours()
    assert owners_rules(b.op, "call") == rules and b._too_early("hours")                                    # busy: code alone, and later again
    b.db.unset("next_wall:hours")
    b._read_hours()
    b._read_hours()
    assert n == ["hours", "hours"] and [r["rule"] for r in owners_rules(b.op, "call")] == ["No calls after 14:00."] and owners_rules(b.op, "mail") == rules
    rules.append(rule("No calls on Fridays.", 1.0, "r2"))
    fail.append(ModelGaveUp("three times"))
    b._read_hours()
    b._read_hours()
    assert len(n) == 3 and owners_rules(b.op, "call")[1]["rule"] == "No calls on Fridays."                   # given up: code alone, and never asked again
    b.model = old
    x.close()


def test_a_doubt_without_a_second_answer_leaves_the_rule_to_code():
    r = rule("No calls on Fridays. No calls after 17:00.")
    first = {"1": [limit("never", days=["Friday"], quote="No calls on Fridays")]}
    for second in ({}, {"7": []}):
        known, notes = ph.read([r], asker(first, second), "UTC", T0)
        assert known == {ph.key(r): {}} and notes[0]["not_used"] == ["no second answer"]


def test_a_closure_far_ahead_that_the_form_forgets_is_asked_about():
    r = rule("No calls on Fridays. We take no calls from 20 to 22 December 2028.", 1.0)
    short, whole = [limit("never", days=["Friday"], quote="No calls on Fridays")], [limit("never", days=["Friday"], quote="No calls on Fridays"), limit("dates", first="2028-12-20", last="2028-12-22", quote="no calls from 20 to 22 December 2028")]
    ask = asker({"1": short}, {"1": whole})
    known, _ = ph.read([r], ask, "UTC", T0)
    assert "2028-12-2" in ask.asked[1] and known[ph.key(r)]["call"].endswith("from 20 December 2028 to 22 December 2028.")


def test_a_form_that_closes_more_is_asked_about():
    r = rule("No calls before 9.")
    wrong, right = [limit("never", b="21:00", quote="No calls before 9")], [limit("never", b="09:00", quote="No calls before 9")]
    ask = asker({"1": wrong}, {"1": right})
    assert ph.read([r], ask, "UTC", T0)[0][ph.key(r)] == {"call": "No calls before 09:00."} and "the other reader takes to be open" in ask.asked[1]
    odd = rule("We like it quiet at noon.")          # code reads nothing here: the model says it twice, and it holds
    form = [limit("never", a="12:00", b="13:00", quote="quiet at noon")]
    assert ph.read([odd], asker({"1": form}, {"1": form}), "UTC", T0)[0][ph.key(odd)] == {"call": "No calls between 12:00 and 13:00."}


@pytest.mark.parametrize("text,stops", [("No calls on Fridays.", False), ("Never call on Fridays.", False), ("Don't write on Sundays.", False), ("Pause outreach.", True), ("No letters for now.", True), ("No e-mails until I say so.", True), ("Please don't contact anyone at the moment.", True)])
def test_a_stop_of_everything_needs_a_word_for_it(text, stops):
    got = plain(limit("stop", "both", quote=text), rule(text))
    assert (got == {"mail": ["No e-mails until further notice."], "call": ["No calls until further notice."]}) is stops


@pytest.mark.parametrize("gone", ["about", "form", "days", "quote", "clock"])
def test_half_a_form_is_no_form(gone):
    x = limit("never", days=["Friday"])
    assert "not a whole form" in plain({k: v for k, v in x.items() if k != gone}) and "not a whole form" in plain({**x, "form": "sometimes"}) and "not a whole form" in plain({**x, "about": "fax"})


def test_the_key_knows_the_wording_and_the_day():
    a = rule("No calls until Friday.", 1.0)
    assert ph.key(a) == ph.key(dict(a)) and len({ph.key(a), ph.key({**a, "learned_at_days": 8.0}), ph.key({**a, "rule": "No calls until Monday."}), ph.key({**a, "id": "x"})}) == 4


def test_the_model_is_told_the_day_on_which_a_rule_was_said():
    for home, said in (("UTC", '"2028-09-15" day="Friday"'), ("UTC-5", '"2028-09-14" day="Thursday"')):
        ask = asker({"1": []})
        ph.read([rule("Calls last ten minutes on Fridays.", 2.1)], ask, home, T0)
        assert f'<rule id="1" said_on={said}>' in ask.asked[0]


def test_letters_calls_and_standing_calls_keep_to_the_plain_words(tmp_path):
    """The three places where the clock counts: a letter leaves, a time is offered, a call stands after a new rule."""
    from operator_endpoint import worldread
    from operator_endpoint.adapters import Held

    from .conftest import Harness
    h = Harness(tmp_path)
    try:
        h.start()
        op = h.app.bridge.op
        odd = rule("We like it quiet at noon, every day of the week.", 4.0)          # code alone reads nothing in it
        op.reg.learned_rules = lambda: [odd]
        now = datetime.fromtimestamp(h.app.db.get("vt_origin") + op.s.now, timezone.utc)
        slot = (now + timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
        label = f"{slot:%a %d %B %Y %H:%M} UTC"
        op.calendar.guard.db.set("world_slots", [{"label": label, "slot": label, "start": slot.isoformat(), "end": None, "given": None}])
        op.calendar.to_seconds = lambda raw: worldread.when(raw).timestamp() - h.app.db.get("vt_origin") if worldread.when(raw) else None
        look = lambda: (op.calendar._kept_free([slot.timestamp()]), op.calendar.against_new_rule(label, 0.0))  # noqa: E731
        assert look() == (set(), None)
        op.mail.guard._writing_hours(op)
        op.s.set_control("hours_plain", {ph.key(odd): {"call": "No calls after 11:00.", "mail": f"No e-mails on {ph._named(now.date())}."}})
        assert look() == ({slot.timestamp()}, odd["rule"])
        with pytest.raises(Held):
            op.mail.guard._writing_hours(op)
    finally:
        h.close()


def test_a_form_that_fails_twice_leaves_the_reading_to_code():
    r, bad = rule("No calls on Fridays."), [limit("never", days=["Friday"], quote="never on Friday")]
    ask = asker({"1": bad}, {"1": bad})
    known, notes = ph.read([r], ask, "UTC", T0)
    assert known == {ph.key(r): {}} and notes[0]["not_used"] and ph.apply([r], "call", known) == [r] and "does not stand in the rule" in ask.asked[1]
    good = [limit("never", days=["Friday"], quote="No calls on Fridays")]
    assert ph.read([r], asker({"1": bad}, {"1": good}), "UTC", T0)[0][ph.key(r)] == {"call": "No calls on Fridays."}


def test_one_kind_from_the_model_and_the_other_from_code():
    r = rule("No calls on Fridays and no e-mails on Sundays.")
    known = {ph.key(r): {"call": "No calls on Fridays."}}
    said = rule("No calls after 16:00, and none on Fridays.", quotes=["No calls after 16:00, and none on Fridays."])
    assert ph.apply([said], "call", {ph.key(said): {"call": "No calls on Fridays."}})[0]["quotes"] == []          # (the quote would close more than the form does)
    assert ph.apply([r], "call", known)[0]["rule"] == "No calls on Fridays." and ph.apply([r], "mail", known) == [r] and ph.apply([r], "mail", {}) == [r]
    assert ph.apply([{**r, "rule": "No calls on Mondays."}], "call", known)[0]["rule"] == "No calls on Mondays."          # (another wording is another rule)


@pytest.mark.parametrize("text,asked", [
    ("I pick the kids up at three, so no calls after two.", True), ("Pause outreach.", True), ("OK, resume.", True), ("The pause is over.", True), ("We never email after hours.", True), ("I'm on holiday this week.", True), ("No discounts above ten percent.", False),
    ("Never promise a delivery date.", False), ("Calls 9 to 5 Berlin time.", False), ("Our clock is one hour ahead of UTC.", False)])
def test_which_rules_are_asked_about(text, asked):
    assert ph.may_speak_of_time(rule(text)) is asked
