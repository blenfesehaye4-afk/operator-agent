"""26 Dec 2026, after the fifth practice run (100 of 100): small rules that no test held yet. The world is fixtures/practice_world.py; no model calls."""
import json

import pytest

from operator_endpoint import automap, brief, worldread
from operator_endpoint.contract import Contract
from operator_endpoint.fixtures.practice_world import PracticeWorld

from .conftest import REAL_MAP
from .test_second_practice_run import Week, week  # noqa: F401


def policies(w):
    w.b.ledger.run_due()
    return [(a["min_price_cents"], a["min_free_company_size"]) for a in w.called("crm_apply_owner_policy")]


def change(w, eid, words, **f):
    raw = {"new_rule": words, **{k: v for k, v in f.items() if k == "min_free_company_size"}}
    out = w.b._tell_the_record(eid, {"text": words, **f}, raw, w.out)
    assert out is None
    return policies(w)


@pytest.fixture
def w(week):  # noqa: F811
    x = week()
    x.go("start")
    x.out = {"applied": "yes"}
    return x


# --- a change of the owner in the world's own record ------------------------------------------------------------------------------
def test_a_change_with_both_numbers_goes_on_record_once(w):
    said = "Free pilots only for companies of 200 people or more."
    assert change(w, "c1", said, pilot_price_usd=4500) == [(450000, 200)]
    assert change(w, "c1", said, pilot_price_usd=4500) == [(450000, 200)]


def test_a_number_that_nobody_told_is_not_made_up(w):
    assert change(w, "c1", "The pilot costs $4,500 now.", pilot_price_usd=4500) == []


def test_a_change_that_waits_is_not_on_record_yet(w):
    for word in ("held", "waiting", "scheduled", "ignored"):
        w.out = {"price": {word: "until day 9"}}
        assert change(w, f"c-{word}", "Free pilots only for companies of 200 people or more.", pilot_price_usd=4500) == []


def test_a_rule_alone_keeps_the_price_in_force(w):
    prod = next(iter(w.b.op.reg.live_products()))
    now = round(100 * float(prod["offer"]["pilot"]["price_usd"]))
    assert change(w, "c1", "New rule", min_free_company_size=40) == [(now, 40)]


def test_the_owners_change_reaches_the_record_by_itself(w, monkeypatch):
    got = []
    monkeypatch.setattr(w.b, "_tell_the_record", lambda *a: got.append(a[0]))
    w.go("p-owner-change")
    assert len(got) == 1


def test_the_size_as_a_field():
    assert worldread.free_size("min_free_company_size: 40") == 40 and worldread.free_size("min free company size = 1,200") == 1200 and worldread.free_size("company size: 40") is None


# --- how long, in weeks -----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("days, words, yes", [(28, "during this four-week sales cycle", True), (28, "4 weeks", True), (14, "in two weeks", True), (28, "three weeks", False), (30, "four weeks", False), (28, "28 days", False)])
def test_weeks_are_seven_days(days, words, yes):
    assert brief._weeks_said(days, words) is yes


# --- tools that we have met, changed --------------------------------------------------------------------------------------------------
def tools():
    return {t["name"]: json.loads(json.dumps(t)) for t in PracticeWorld().tools}


def test_a_met_tool_that_no_longer_fits_is_not_used():
    c, t = Contract.load(REAL_MAP), tools()
    assert "calendar.book" in automap.from_the_map(c, t, automap.open_ops(c, t))
    t["calendar_book_call"]["inputSchema"]["properties"].pop("slot")
    assert "calendar.book" not in automap.from_the_map(c, t, automap.open_ops(c, t))


def test_a_world_without_a_tool_for_our_main_work_is_read_by_the_model():
    c, t = Contract.load(REAL_MAP), tools()
    met = automap.from_the_map(c, t, automap.open_ops(c, t))
    assert automap.nothing_new(c, t, met, ["mail.lookup"]) and not automap.nothing_new(c, t, met, ["mail.send"]) and not automap.nothing_new(c, {**t, "new_tool": {}}, met, [])


# --- stages, numbers, notes -----------------------------------------------------------------------------------------------------------
def test_two_words_of_ours_for_one_of_theirs_are_one_stage(w):
    m, c = w.b.mirror, w.b.c.stage
    assert m._stands_there("p9", c("scored")) and not m._stands_there("p9", c("contacted"))
    w.b.db.set("mirror_pipe:p9", [c("silent"), "p", "r"])
    assert m._stands_there("p9", c("not_now")) and not m._stands_there("p9", c("declined"))
    m._stands_now("p9", "declined")
    assert m._stands_there("p9", c("declined")) and not m._stands_there("p9", c("not_now"))


def test_what_comes_after_an_order_has_a_number_of_its_own(w):
    w.b.op.s.upsert_pipe("p1", stage="in_conversation", reason="they wrote", person_id="p1_cto")
    w.b.mirror.before_the_order(w.b.op, "p1")
    n = w.b.db.get("mirror_pipe_seq:p1")
    w.b.mirror.before_the_order(w.b.op, "p1")
    assert n >= 1 and w.b.db.get("mirror_pipe_seq:p1") == n + 1


def test_only_the_first_answer_is_read_like_a_letter(w, monkeypatch):
    asked, heard = [], []
    monkeypatch.setattr(w.b.asker.__class__, "answered", lambda self: False)
    w.b.db.set("customers_to_ask", [{"id": "p1_cto", "pid": "p1", "questions": ["One?", "Two?", "Three?", "Four?"]}])
    w.b.db.set("customers_asked", [])

    class Asks:
        slow = False
        name = staticmethod(lambda who, q: f"{who}|{q}")

        def later(self, who, q):
            asked.append(q)
            return f"answer to {q}"
    monkeypatch.setattr(w.b, "_people", lambda staff: Asks())
    monkeypatch.setattr(w.b, "_heard", lambda pid, who, q, said, n, note=False: heard.append((q, note)) and False)
    for _ in range(4):
        w.b._ask_the_customers()
    assert heard == [("One?", False), ("Two?", True), ("Three?", True)] and asked == ["One?", "Two?", "Three?"]


# --- readings that are kept --------------------------------------------------------------------------------------------------------------
def test_each_kind_of_reading_is_kept_for_itself(week, tmp_path):  # noqa: F811
    w = week(OPERATOR_CACHE_DIR=str(tmp_path / "kept"))
    n = []
    ask = lambda s, p, sch: n.append(1) or {"n": len(n)}  # noqa: E731
    one, two = w.b._kept("brief", ask), w.b._kept("hours", ask)
    assert one("s", "p", {}) == {"n": 1} == one("s", "p", {}) and two("s", "p", {}) == {"n": 2} and len(n) == 2
    names = [f.name for f in (tmp_path / "kept").iterdir()]
    assert len(names) == 2 and len({x.split("-", 1)[1] for x in names}) == 2


def test_the_customers_are_asked_before_the_papers_are_read(w, monkeypatch):
    order = []
    monkeypatch.setattr(w.b, "_who_is_there", lambda: order.append("who"))
    monkeypatch.setattr(w.b, "_asker", lambda what: (lambda *a: order.append(what) or {}) if what == "brief" else None)
    monkeypatch.setattr(brief, "read_brief", lambda *a, **k: order.append("brief") or (_ for _ in ()).throw(RuntimeError("enough")))
    w.b.db.set("brief_state", "waiting")
    w.b.db.set("brief_parts", {"goal": "Sell.", "brief": "Sell pilots."})
    with pytest.raises(RuntimeError):
        w.b._read_brief()
    assert order[0] == "who"
