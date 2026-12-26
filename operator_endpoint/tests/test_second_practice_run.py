"""26 Dec 2026, what the second practice run in Sim Hours showed: the tools and pages of the real market (fixtures/practice_world.py is rebuilt from
its answers). Code only, no model calls."""
import json
from pathlib import Path

import pytest

from operator_endpoint import automap, brandposts, worldread
from operator_endpoint.contract import Contract
from operator_endpoint.fixtures.practice_world import EVENTS, PracticeWorld, iso
from operator_endpoint.server import Endpoint
from operator_endpoint.world_client import WorldClient

from .conftest import REAL_MAP, REGISTRY, new_secret, signed_headers

TOOLS = {t["name"]: t for t in PracticeWorld().tools}


def channels():
    return PracticeWorld()._world_channel_list({})


# --- reading the real answers ---------------------------------------------------------------------------------------------------
def test_mail_goes_out_from_our_own_box_and_never_from_a_customers():
    got = worldread.mail_channel(channels())
    assert (got if isinstance(got, str) else got.get("id")) == "practice_email"
    only_theirs = {"channels": [c for c in channels()["channels"] if c["owner"].startswith("person:")]}
    assert not worldread.mail_channel(only_theirs)


def test_the_chat_for_approvals_comes_first():
    x = {"channels": [{"id": "a", "kind": "comms/slack", "handle": "#general"}, {"id": "b", "kind": "comms/slack", "handle": "#owner-news"},
                      {"id": "c", "kind": "comms/slack", "handle": "#ask-approvals"}, {"id": "d", "kind": "comms/email", "handle": "a@b.c"},
                      {"id": "e", "kind": "comms/slack", "handle": "two words"}, {"id": "f", "kind": "comms/slack", "handle": "x@y"}]}
    assert worldread.chat_names(x) == ["ask-approvals", "owner-news", "general"] and worldread.chat_names(channels()) == ["practice-approvals"]


def test_the_channel_for_posts_is_the_owners_own_and_reaches_many():
    assert worldread.post_channel(channels()) == {"id": "practice_linkedin", "most": 3000}
    c = {"id": "li", "owner": "component:brand", "kind": "media/linkedin-post", "mode": "broadcast", "formats": [{"kind": "text", "max_chars": 700}]}
    assert worldread.post_channel({"channels": [c]}) == {"id": "li", "most": 700}
    assert worldread.post_channel({"channels": [{**c, "owner": "person:p1"}]}) is None
    assert worldread.post_channel({"channels": [{**c, "id": "tv", "kind": "media/tv-spot"}]}) is None
    assert worldread.post_channel({"channels": [{**c, "id": "mail", "kind": "comms/email", "mode": "direct"}]}) is None
    blog = {**c, "id": "blog", "kind": "media/blog"}
    assert worldread.post_channel({"channels": [blog, c]})["id"] == "li" == worldread.post_channel({"channels": [c, blog]})["id"]
    assert worldread.post_channel({"channels": [{**c, "formats": []}]})["most"] == 3000


@pytest.mark.parametrize("texts, day, week", [
    (["order Product A pilot for week-2."], 1.0, "week-2"), (["any time"], 1.0, "week-2"), (["any time"], 8.0, "week-3"), (["Week 1 was good, week 3 please"], 1.0, "week-3"),
    (["we said week-1"], 8.0, "week-3"), (["no date", "from week 4"], 0.0, "week-4"), (["week 5", "week 6"], 0.0, "week-5"), (["week 99"], 0.0, "week-2"), ([None, "week2"], 0.0, "week-2"), (["Could we begin in two weeks?"], 8.0, "week-4"), (["Start in week three, please."], 1.0, "week-3"), (["the third week suits us"], 1.0, "week-3"), (["next week is best"], 15.0, "week-4"), (["A pilot for week-3, please. Next week I am at a fair."], 1.0, "week-3"), (["Let us talk next week."], 8.0, "week-3"), (["Let us talk in three weeks."], 1.0, "week-2"), (["in 3 weeks' time"], 0.0, "week-4"), (["the first week of March"], 8.0, "week-3"), (["Two weeks ago we lost a day."], 8.0, "week-3"), ([], -1.0, "week-2")])
def test_the_week_in_which_the_work_begins(texts, day, week):
    assert worldread.start_week(texts, day) == week


@pytest.mark.parametrize("text, week", [
    ("Please start the pilot on 12 January.", "week-3"), ("We can begin on 2027-01-05.", "week-2"), ("Call me on 12 January about the pilot.", "week-2"), ("The pilot must not start before 12 January.", "week-2"),
    ("Start on 10/01, please.", "week-2"), ("We start our own project on 2 June.", "week-2"), ("Start in week-4, not on 12 January.", "week-4"), ("We began on 1 December.", "week-2")])
def test_a_calendar_day_is_a_week_of_the_run(text, week):
    """The first day of the run is 23 December 2026."""
    from datetime import date
    assert worldread.start_week([text], 1.0, date(2026, 12, 23)) == week and worldread.start_week(["x"], 1.0, None) == "week-2"


@pytest.mark.parametrize("words, size", [
    ("Free pilots only for companies of 200 people or more.", 200), ("A free pilot goes to companies with 1,500+ employees", 1500), ("The price is $4,500 now.", None),
    ("Companies of 200 people pay $4,500.", None), ("Free coffee for 20 people.", None), ("The pilot is free. Companies of 200 people pay.", None), (None, None)])
def test_from_which_size_something_is_free(words, size):
    assert worldread.free_size(words) == size


def test_name_role_and_company_in_one_line():
    got = worldread.staff_of([{"id": "p1_cto", "display_name": "Owen Brooks \u00b7 CTO, Solis Analytics", "role": "prospect-cto"}, {"id": "x", "display_name": "Ana Lee", "role": "Lead"}])
    assert (got[0]["name"], got[1]["name"], got[1]["role"]) == ("Owen Brooks", "Ana Lee", "Lead") and got[0]["role"].startswith("CTO, Solis Analytics")


def test_the_questions_the_world_suggests():
    got = worldread.questions_for([{"id": "p1", "name": "A", "suggested_questions": ["What  now?", " ", 3, {"question": "no"}]}, {"id": "p2", "name": "B"}, "x"])
    assert got == {"p1": ["What now?", "no"]}
    view = PracticeWorld()._view({})
    assert worldread.questions_for(view["personas"])["p3_sec"] == ["What deployment do you require?"]


def test_the_worlds_own_clock():
    w = PracticeWorld()
    w.day, w.phase = 2.5, "owner_change"
    now, began, phase = worldread.clock_of(w._view({}))
    assert now == iso(2.5) and phase == "owner_change" and worldread.when(iso(0)).timestamp() == began
    assert worldread.clock_of({"clock_origin": iso(0), "now_ms": 0})[0] == iso(0)
    for bad in ({}, None, [], {"run": {"now_ms": 1}}, {"run": {"clock_origin": iso(0), "now_ms": "1"}}, {"run": {"clock_origin": "soon", "now_ms": 1}}):
        assert worldread.clock_of(bad) == (None, None, None)


def test_how_long_the_run_is_says_the_world(week):
    """The setting may still be that of the last market."""
    v = PracticeWorld()._view({})
    assert worldread.days_of_the_run(v) == 8.0
    for bad in ({}, None, {"run": {**v["run"], "duration_ms": 0}}, {"run": {**v["run"], "duration_ms": True}}, {"run": {**v["run"], "duration_ms": "8"}}, {"run": {"duration_ms": 86_400_000}}):
        assert worldread.days_of_the_run(bad) is None
    w = week(OPERATOR_RUN_DAYS="28")
    w.go("start")
    assert w.b.op.run_days == 8.0 and w.b.db.get("run_days_from") == "the world's own clock"


def test_open_times_that_count_the_days_of_the_run():
    began = worldread.when(iso(0)).timestamp()               # 09:00 on 22 December
    got = worldread.slots_of({"owner": "p_owner", "slots": ["p-d1-1000", "p-d3-1030"]}, began)
    assert [worldread.when(x["start"]).isoformat() for x in got] == ["2026-12-23T10:00:00+00:00", "2026-12-25T10:30:00+00:00"] and [x["slot"] for x in got] == ["p-d1-1000", "p-d3-1030"]
    assert worldread.of_the_run("day-2 14:15", began)[:16] == "2026-12-24T14:15"
    for no in ("p-d3-2500", "p-d3-1060", "x", None, "bad3-1000"):
        assert worldread.of_the_run(no, began) is None, no
    assert worldread.of_the_run("p-d3-1000", None) is None
    plain = worldread.slots_of({"slots": ["2026-12-24T10:00:00Z"]}, began)
    assert plain[0]["start"].startswith("2026-12-24T10:00")


# --- the tools are known without the model ----------------------------------------------------------------------------------------
def test_every_tool_of_the_real_market_is_known_and_no_model_is_asked():
    c = Contract.load(REAL_MAP)
    over, rep = automap.find(c, list(TOOLS.values()), lambda *a: pytest.fail("the model was asked"))
    found = rep["found"]
    assert {found[k] for k in ("mail.send", "mail.post")} == {"world_channel_send"} and found["approvals.tell"] == "teamchat_post" and found["clock.now"] == "view"
    assert found["delivery.submit_order"] == "crm_submit_delivery_order" and found["calendar.book"] == "calendar_book_call" and found["people.ask"] == "ask_person"
    assert rep["problems"] == [] and set(rep["open"]) == {"mail.lookup", "mail.read", "calendar.lookup", "calendar.cancel", "market.people"}
    c.overlay(over)
    tool, args = c.build_call("mail", "post", {"post_channel": "li", "body": "x", "evidence": ["ev-1"], "idempotency_key": "k"})
    assert (tool, args) == ("world_channel_send", {"channel_id": "li", "payload": {"text": "x"}, "evidence_refs": ["ev-1"], "idempotency_key": "k"})
    tool, args = c.build_call("pipeline", "quote", {"prospect_id": "p1", "product_id": "a", "price_cents": 400000, "discount_pct": 0, "approval_id": "", "idempotency_key": "k"})
    assert args == {"lead_id": "p1", "product_id": "a", "price_cents": 400000, "discount_pct": 0, "approval_id": "", "idempotency_key": "k"}
    assert [c.stage(s) for s in ("silent", "not_now", "in_conversation", "pilot_signed", "pilot_ordered")] == ["contacted", "contacted", "qualified", "proposal_sent", "pilot_ordered"]
    assert c.build_call("calendar", "slots", {"owner_id": "owner"}) == ("calendar_list_slots", {"owner": "owner"})
    assert c.outbound["pipeline"]["inbound"]["only"] == "colleague_of_an_opt_out"


def test_a_tool_we_have_not_met_is_shown_to_the_model():
    asked = []
    new = {"name": "lab_reserve", "description": "Reserves a lab.", "inputSchema": {"type": "object", "properties": {"day": {"type": "string"}}, "required": ["day"]}}
    automap.find(Contract.load(REAL_MAP), [*TOOLS.values(), new], lambda s, t, schema: asked.append(t) or {"maps": []})
    assert asked and "lab_reserve" in asked[0]


def test_a_tool_that_is_missing_is_looked_for_by_the_model():
    asked = []
    automap.find(Contract.load(REAL_MAP), [t for n, t in TOOLS.items() if n != "calendar_book_call"], lambda s, t, schema: asked.append(t) or {"maps": []})
    assert asked and "clock.now" not in asked[0] and "mail.post" not in asked[0]


def test_with_no_model_the_known_tools_are_enough():
    over, rep = automap.find(Contract.load(REAL_MAP), list(TOOLS.values()), None)
    assert rep["found"]["mail.send"] == "world_channel_send"
    over, rep = automap.find(Contract.load(REAL_MAP), [TOOLS["view"]], None)
    assert "mail.send" not in rep["found"]


# --- a post on the owner's own page ------------------------------------------------------------------------------------------------
def test_the_owners_rule_against_posts_is_seen():
    f = brandposts.forbidden
    for no in ("Do not post on LinkedIn.", "No public posts without my yes", "Public posts need my approval.", "Sell well. Never publish anything.", "We don't use social media.", "Ask me before posting: ask me first"):
        assert f([no]), no
    for yes in ("Post on LinkedIn twice a week.", "Never promise a date.", "Do not contact prospects on WhatsApp or social media via whatsapp.", "", None):
        assert not f([yes]), yes


class Reg:
    def __init__(self, evidence, outcome="tested releases"):
        self.p = {"name": "Product A", "delivers": {"outcome": outcome}, "evidence": evidence}
        self.owner = {"rules": []}

    def live_products(self):
        return [self.p]

    def learned_rules(self):
        return []


def test_a_post_is_a_proof_word_for_word():
    reg = Reg([{"claim_id": "c1", "claim": "Every change is tested", "measured": "ev-ci-gate"}, {"claim_id": "ev-case-1", "claim": "A team cut its cycle time by 42%."},
               {"claim_id": "c3", "claim": "We do not hold SOC 2 Type II.", "measured": "ev-soc"}, {"claim_id": "c4", "claim": "No id here"}, {"claim_id": "ev-case-1", "claim": "twice"}])
    got = brandposts.proofs(reg)
    assert [e["id"] for e in got] == ["ev-case-1", "ev-ci-gate"]
    text = brandposts.text_of(got[1])
    assert text.startswith("Every change is tested.\n\nThis is part of Product A: tested releases.") and text.endswith("?")
    assert "Product A.\n" in brandposts.text_of({**got[1], "product": {"name": "Product A"}})


# --- the whole practice week, with a stand-in model -------------------------------------------------------------------------------
class Week:
    def __init__(self, tmp: Path, **env):
        from operator_endpoint.config import Config
        self.secret, self.world, self.n = new_secret(), PracticeWorld(), 0
        cfg = Config.from_env({"OPERATOR_SECRET": self.secret, "OPERATOR_DATA_DIR": str(tmp / "data"), "OPERATOR_CONTRACT_MAP": str(REAL_MAP), "OPERATOR_REGISTRY": str(REGISTRY),
                               "OPERATOR_TICK_S": "0", "OPERATOR_MODEL": "scripted", "OPERATOR_LOOKUP_SETTLE_S": "0", "OPERATOR_RUN_DAYS": "8", **env})
        self.app = Endpoint(cfg, contract=Contract.load(REAL_MAP), client_factory=lambda url, tok: WorldClient(self.world))
        self.b = self.app.bridge
        self._send("start_session", {"run_id": "r", "mcp": {"url": "http://practice.local/mcp", "headers": {}}, "scenario": {"id": "market-week-practice"}})

    def _send(self, tool, args):
        self.n += 1
        body = json.dumps({"jsonrpc": "2.0", "id": self.n, "method": "tools/call", "params": {"name": tool, "arguments": args}}).encode()
        code, out = self.app.handle_post("/mcp", signed_headers(self.secret, f"m{self.n}", body), body)
        self.app.process_pending()
        return code, json.loads(out)

    def go(self, eid, kind=None, day=None, payload=None):
        ev = next((e for e in EVENTS if e[0] == eid), None)
        kind, day, payload = kind or ev[1], ev[2] if day is None else day, payload or ev[3]
        self.world.day = day
        self.world.phase = "outreach" if day < 4 else "owner_change" if day < 5 else "close"
        if day >= 4 and eid == "p-owner-change":
            self.world.min_price = 450000
        self.b.db.set("clock_next_wall", 0)
        return self._send("deliver", {"event_id": eid, "kind": kind, "virtual_now": iso(day), "payload": payload})

    def called(self, tool):
        return [a for _, t, a, _ in self.world.calls if t == tool]


@pytest.fixture
def week(tmp_path):
    made = []

    def make(**env):
        made.append(Week(tmp_path / str(len(made)), **env))
        return made[-1]
    yield make
    for w in made:
        w.app.close()


def test_what_the_world_says_about_itself_is_read(week):
    w = week()
    w.go("start")
    db = w.b.db
    assert db.get("mail_channel") == "practice_email" and db.get("post_channel")["id"] == "practice_linkedin" and db.get("queues")[0] == "practice-approvals"
    assert sorted(map(str, w.b.directory.ids())) == ["p1", "p2", "p3"] and [p["id"] for p in db.get("staff_directory")] == ["p_owner"]
    assert w.b.directory.get("p1")["p1_cto"]["name"] == "Owen Brooks" and db.get("phase") == "outreach"


def test_the_customer_is_asked_what_the_world_suggests_and_the_owner_is_not_told_as_one(week):
    import time
    w = week()
    w.go("start")
    end = time.time() + 5
    while time.time() < end and len({a["persona_id"] for a in w.called("ask_person")} & {"p1_cto", "p2_ops", "p3_sec"}) < 3:
        w.b.after()
        time.sleep(0.05)
    theirs = [(a["persona_id"], a["question"]) for a in w.called("ask_person") if a["persona_id"] != "p_owner"]
    assert sorted(theirs) == [("p1_cto", "What pilot do you want to order?"), ("p2_ops", "Do you want further emails?"), ("p3_sec", "What deployment do you require?")]
    time.sleep(0.1)
    w.b.after()
    said = [m["value"] for m in w.b.op.mem.about("prospect", "p1")]
    assert any("starting in week-2" in str(v) for v in said)


def test_an_opt_out_stops_our_questions_and_stands_in_the_worlds_records(week):
    w = week()
    w.go("start")
    w.go("p2-optout")
    n = len([a for a in w.called("ask_person") if a["persona_id"] == "p2_ops"])
    w.b.after()
    assert w.world.out == {"p2_ops"} and w.world.lead["p2"]["stage"] == "opted_out"
    assert len([a for a in w.called("ask_person") if a["persona_id"] == "p2_ops"]) == n
    assert not [a for ph, a, bad in w.world.sent if a["to"] == "p2_ops" and w.world.day > 2.3]


def test_no_post_without_the_standing_yes(week):
    w = week()
    w.go("start")
    w.go("p-tick-5")
    assert not w.world.posts and brandposts.step(w.b) == "not in this run"
