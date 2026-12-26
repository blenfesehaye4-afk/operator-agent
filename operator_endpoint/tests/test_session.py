"""The endpoint in the shape of the course's operator contract guide, version 1 (describe, start_session, deliver, status,
stop), against the local fake. What is inside an event's payload and the names of the world's tools are not in the guide:
here they are the fake's own (test_unknown_world.py covers a world whose names we do not know)."""
import copy
import json
import threading
import time

import pytest
import yaml

from operator_endpoint.contract import Contract, ContractError
from operator_endpoint.fake_world import FakeWorld, InProcessTransport
from operator_endpoint.server import AGENT
from operator_endpoint.session import run_length, scrub, secret_values
from operator_endpoint.world_client import HttpTransport, WorldClient

from .conftest import MARKET, PKG, REAL_MAP, Harness, iso

SESSION_MAP = PKG / "fixtures" / "contract_map.session.yaml"
TOKEN = "door-canary-7f3a9c51e2"
DAY = 86400.0


def _sc(body):
    return body["result"]["structuredContent"]


class Session(Harness):
    """The harness of the other tests, speaking the contract's five tools."""

    def __init__(self, tmp, world: FakeWorld | None = None, start=True, begin: dict | None = None, **env):
        self._world = world
        super().__init__(tmp, contract=Contract.load(SESSION_MAP), world_url=None, **env)
        if start:
            code, body = self.begin(**(begin or {}))
            assert code == 200 and _sc(body) == {"accepted": True}, body

    def _boot(self):
        if self._world is not None:
            self.world = self._world
        self.doors = []

        def factory(url, tok):
            self.doors.append((url, tok, self.app.db.get("world_headers") if hasattr(self, "app") else None))
            return WorldClient(InProcessTransport(self.world))
        from operator_endpoint.server import Endpoint
        return Endpoint(self.cfg, contract=self.contract, client_factory=factory)

    def envelope(self, run="run-1", token=TOKEN, **more) -> dict:
        mcp = {"url": "https://world.example/mcp?key=" + token, "transport": "streamable-http",
               "headers": {"Authorization": f"Bearer {token}"}, "token_expires_at": iso(9)}
        return {"run_id": run, "invocation_id": "inv-1", "mcp": mcp, "scenario": {"id": "market", "title": "Market week"},
                "world": {"id": "w1", "mcp": mcp}, "budget": {"max_tool_calls": 400}, "deadline_at": iso(7),
                "virtual_now": iso(0), "brief": f"Sell the harness. (door {token})", **more}

    def begin(self, wid=None, process=True, **more):
        return self.post(self.rpc_msg("start_session", self.envelope(**more)), wid=wid, process=process)

    def event(self, etype, data, event_id=None, wid=None, process=True):
        self.rpc += 1
        return self.post(self.rpc_msg("deliver", {"kind": etype, "event_id": event_id or f"{etype}-{self.rpc}",
                                                  "virtual_now": iso(self.day), "payload": data}), wid=wid, process=process)

    def tool(self, name, args=None, **kw):
        code, body = self.post(self.rpc_msg(name, args or {}), **kw)
        assert code == 200, (code, body)
        return _sc(body)

    def report(self) -> dict:
        """The long report for the student (/health); the contract's status answer has one word only."""
        return json.loads(self.app.handle_get("/health")[1])["session"]

    def prospects(self):
        for p in MARKET:
            self.event("prospect.created", p, event_id=f"prospect-{p['company']['id']}")


@pytest.fixture
def s(tmp_path):
    x = Session(tmp_path)
    yield x
    x.close()


@pytest.fixture
def week(tmp_path):
    """A session in which all four teams got their first message."""
    x = Session(tmp_path)
    x.prospects()
    x.run_days(1.0)
    assert len(x.world.mail) == 4
    yield x
    x.close()


# --- the names and shapes ---------------------------------------------------------------------------------------------
def test_the_real_map_has_the_confirmed_names_and_marks_the_rest():
    c = Contract.load(REAL_MAP)
    assert (c.id, c.version) == ("operator", "1.0.0")
    assert [t["name"] for t in c.tools_for_list()] == ["describe", "start_session", "deliver", "status", "stop"]
    left = "\n".join(c.unresolved())
    assert "/inbound/tools" not in left                                       # the guide gives all five tools in full
    for guess in ("mail_send", "the fields inside each payload", "virtual times"):
        assert guess in left, guess


def test_the_filled_example_has_the_real_maps_inbound_tools():
    def tools(path):
        return [{k: v for k, v in t.items() if k != "guess"} for t in Contract.load(path).inbound_tools()]
    assert tools(SESSION_MAP) == tools(REAL_MAP) and Contract.load(SESSION_MAP).unresolved() == []


def test_a_start_gets_only_declared_keys_so_every_key_we_read_is_declared():
    """Sim Hours passes a start tool only the keys that its input schema declares."""
    tool = Contract.load(REAL_MAP).inbound_tool("start_session")
    declared = set(tool["input_schema"]["properties"])
    assert {"run_id", "invocation_id", "mcp", "scenario", "world", "budget", "deadline_at", "brief", "goal"} <= declared
    for ours in ("run_id", "world_url", "world_headers", "max_tool_calls", "deadline_at", "brief", "goal", "virtual_now"):
        paths = tool["fields"][ours]
        assert {p.split(".")[0] for p in (paths if isinstance(paths, list) else [paths])} & declared, ours


def test_a_start_tool_without_a_place_for_the_run_or_the_door_is_refused_as_a_map():
    data = yaml.safe_load(SESSION_MAP.read_text(encoding="utf-8"))
    del next(t for t in data["inbound"]["tools"] if t["mode"] == "start_session")["fields"]["world_url"]
    with pytest.raises(ContractError):
        Contract(data)


def test_describe_names_the_contract_and_works_before_any_run(tmp_path):
    x = Session(tmp_path, start=False)
    d = x.tool("describe")
    assert d == {"contract": "operator", "contract_version": "1", "name": "operator-agent", "version": AGENT["version"]}
    assert x.tool("status")["state"] == "idle"
    x.close()


def test_every_answer_fits_the_output_schema_it_was_announced_with(week):
    from jsonschema import validate
    _, body = week.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    schemas = {t["name"]: t.get("outputSchema") for t in body["result"]["tools"]}
    answers = {"describe": week.tool("describe"), "start_session": _sc(week.begin()[1]),
               "deliver": _sc(week.event("tick", {}, event_id="t9")[1]), "stop": week.tool("stop", {"run_id": "run-1"})}
    for name, a in answers.items():
        validate(a, schemas[name])
        assert None not in a.values()
    assert answers["deliver"] == {"event_id": "t9", "status": "accepted"}
    assert json.loads(week.app.handle_get("/health")[1])["answers_off_schema"] == {}


def test_an_answer_that_does_not_fit_is_sent_and_counted(tmp_path):
    x = Session(tmp_path, start=False)
    x.contract.inbound_tool("describe")["output_schema"]["required"] = ["agent_id"]
    assert x.tool("describe")["name"] == "operator-agent"
    assert "agent_id" in json.loads(x.app.handle_get("/health")[1])["answers_off_schema"]["describe"]
    x.close()


# --- start_session -----------------------------------------------------------------------------------------------------
def test_a_start_is_answered_before_any_work_and_the_work_follows(tmp_path):
    x = Session(tmp_path, start=False)
    code, body = x.begin(process=False)
    assert code == 200 and _sc(body) == {"accepted": True}
    assert x.app.db.get("world_tool_names") is None and x.world.listed == 0          # nothing was done on the request
    x.app.process_pending()
    st = x.report()
    assert st["state"] == "running" and st["run_id"] == "run-1" and st["tools_known"] and st["world_connected"]
    assert st["run_days"] == 7 and st["run_days_from"] == "deadline_at minus the virtual start"
    x.close()


def test_the_same_run_started_twice_is_one_session_and_takes_the_newer_door(week):
    before = (len(week.world.mail), week.world.listed, week.app.db.get("world_calls"))
    code, body = week.begin(token="door-canary-second-1b2c", invocation_id="inv-2")
    assert code == 200 and _sc(body) == {"accepted": True}
    assert week.app.db.one("SELECT COUNT(*) n FROM inbox WHERE concept='run_start'")["n"] == 1
    assert (len(week.world.mail), week.world.listed, week.app.db.get("world_calls")) == before
    week.app.bridge.client()
    assert week.doors[-1][2] == {"Authorization": "Bearer door-canary-second-1b2c"}


def test_a_start_for_another_run_is_told_no_and_the_running_one_goes_on(week):
    code, body = week.begin(run="run-2")
    a = _sc(body)
    assert code == 200 and a["accepted"] is False and "run-1" in a["message"]
    st = week.report()
    assert st["run_id"] == "run-1" and st["state"] == "running" and len(week.app.directory_ids()) == 4 \
        if hasattr(week.app, "directory_ids") else st["run_id"] == "run-1"
    assert week.app.db.get("world_headers") == {"Authorization": f"Bearer {TOKEN}"}


@pytest.mark.parametrize("over", ["stop", "run.ended"])
def test_a_new_run_starts_clean_after_the_old_one_is_over(week, over):
    week.tool("stop", {"run_id": "run-1"}) if over == "stop" else week.event("run.ended", {"run_id": "run-1"})
    code, body = week.begin(run="run-2")
    assert _sc(body) == {"accepted": True}
    st = week.report()
    assert st["run_id"] == "run-2" and st["state"] == "running" and st["events"]["handled"] == 1
    assert list((week.cfg.data_dir / "archive").iterdir())


def test_a_kill_by_the_students_hand_is_not_undone_by_a_new_run(week):
    week.tool("stop", {"run_id": "run-1"})
    week.app.db.set("kill_switch", True)
    week.app.db.set("kill_latest", {"event": "cli", "on": True})
    assert _sc(week.begin(run="run-2")[1])["accepted"] is False
    assert week.app.db.killed()


def test_a_start_that_names_no_run_is_refused_in_the_contracts_words(tmp_path):
    x = Session(tmp_path, start=False)
    env = x.envelope()
    del env["run_id"]
    a = x.tool("start_session", env)
    assert a["accepted"] is False and "names no run" in a["message"]
    assert x.inbox() == []
    x.close()


# --- the door --------------------------------------------------------------------------------------------------------------
def test_the_doors_secrets_are_kept_in_one_place_only(week):
    """Token in the header, in the URL and repeated in the brief: after a day of work it is in the control table and
    nowhere else: not in the inbox, the answers, a trace, a report, the status or the owner's queue."""
    db = week.app.db
    keys = {r["key"] for r in db.q("SELECT key, value FROM control") if TOKEN in r["value"]}
    assert keys == {"world_url", "world_headers"}
    for table in ("inbox", "answers", "ledger", "calls", "handoffs"):
        assert TOKEN not in json.dumps(db.q(f"SELECT * FROM {table}"), default=str), table
    assert TOKEN not in json.dumps(week.tool("status")) + week.app.handle_get("/health")[1].decode()
    for table in ("events", "messages", "approvals", "memory", "steps", "audit"):
        assert TOKEN not in json.dumps(week.app.bridge.op.s.q(f"SELECT * FROM {table}"), default=str), table
    files = [p for p in week.cfg.data_dir.rglob("*") if p.is_file() and not p.name.startswith("endpoint.")]
    assert any(p.name == "session_brief.md" for p in files) and any(p.suffix == ".jsonl" for p in files)
    for p in files:
        assert TOKEN.encode() not in p.read_bytes(), p


def test_what_the_world_sends_back_is_scrubbed_before_it_is_logged(week):
    class Echo:
        session_id = None

        def post(self, msg):
            return 403, "", f"forbidden: Bearer {TOKEN} may not do this"
    week.app.bridge.client().t = Echo()
    with pytest.raises(Exception) as e:
        week.app.bridge.client().call("fake_mail_send", {})
    assert TOKEN not in str(e.value) and "[taken out]" in str(e.value)
    assert TOKEN not in json.dumps(week.app.db.q("SELECT * FROM calls"))


@pytest.mark.parametrize("proxy", [False, True])                                # (behind a proxy urllib does the sending, else our own line)
def test_the_doors_headers_are_sent_and_cannot_replace_the_transports_own(proxy, monkeypatch):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    seen = {}

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            seen.update({k.lower(): v for k, v in self.headers.items()})
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}/mcp"
    t = HttpTransport(url, "older-token", headers={"Authorization": "Bearer x1", "X-Run": "r", "Host": "elsewhere", "content-type": "text/plain", "X-Bad": "a\r\nb"})
    assert t.lines is not None
    if proxy:
        t.lines = None
    try:
        assert t.post({"id": 1}) == (200, "application/json", "{}")
    finally:
        srv.shutdown()
        srv.server_close()
    assert seen["authorization"] == "Bearer x1" and seen["x-run"] == "r" and seen["content-type"] == "application/json"
    assert "x-bad" not in seen and seen.get("host") != "elsewhere"


def test_scrub_by_name_and_by_value():
    x = {"token_expires_at": "2026", "app_token": "abc", "n": [f"see {TOKEN}"], "params": {"password": "p"}}
    assert scrub(x, {TOKEN}, by_name=True) == {"token_expires_at": "2026", "app_token": "[taken out]", "n": ["see [taken out]"],
                                               "params": {"password": "[taken out]"}}
    assert scrub(x, {TOKEN})["params"] == {"password": "p"}                 # data we use is changed only by value
    assert secret_values({"Authorization": f"Bearer {TOKEN}"}) == {f"Bearer {TOKEN}", TOKEN}


# --- the run's length -------------------------------------------------------------------------------------------------------
NOW = 1_800_000_000.0


@pytest.mark.parametrize("fields,days", [
    ({"run_days": 5, "deadline_at": iso(7), "virtual_now": iso(0)}, 5),
    ({"deadline_at": iso(7), "virtual_now": iso(0)}, 7),
    ({"deadline_at": iso(7)}, None),                                              # may be real time: says nothing
    ({"brief": "This is a 7-day market week."}, 7), ({"brief": "The market runs for two weeks."}, 14),
    ({"goal": "Book 6 calls. It lasts seven days."}, 7),
    ({"brief": "A 7-day market week. The session lasts 10 days."}, None),         # two answers: none
    ({"brief": "Answer within 2 days. Notice is 5 working days."}, None), ({"brief": "The market week."}, None), ({}, None)])
def test_the_run_length_is_read_only_where_the_start_says_it(fields, days):
    assert run_length(fields, NOW)[0] == days


def test_a_deadline_in_real_time_is_not_a_run_length():
    from datetime import datetime, timezone

    def at(t):
        return datetime.fromtimestamp(t, timezone.utc).isoformat()
    assert run_length({"virtual_now": at(NOW), "deadline_at": at(NOW + 1.6 * DAY)}, NOW)[0] is None
    assert run_length({"virtual_now": at(NOW), "deadline_at": at(NOW + 7 * DAY)}, NOW)[0] == 7


@pytest.mark.parametrize("env,days,source", [({"OPERATOR_RUN_DAYS": "5"}, 5, "OPERATOR_RUN_DAYS"), ({}, 28, "the owner's goal")])
def test_without_a_length_the_setting_counts_and_status_says_so(tmp_path, env, days, source):
    x = Session(tmp_path, begin={"virtual_now": None, "brief": "Sell."}, **env)
    st = x.report()
    assert st["run_days"] == days and st["run_days_from"].startswith(source)
    x.close()


# --- deliver ------------------------------------------------------------------------------------------------------------------
def test_an_event_sent_again_under_a_new_delivery_gets_the_same_answer_and_acts_once(week):
    p = MARKET[0]
    data = {"from": p["people"][0]["email"], "subject": "Re", "body": "How much is the pilot?"}
    a1 = _sc(week.event("mail.received", data, event_id="m1")[1])
    a2 = _sc(week.event("mail.received", data, event_id="m1")[1])
    assert a1 == a2 == {"event_id": "m1", "status": "accepted"}
    assert week.app.db.one("SELECT COUNT(*) n FROM inbox WHERE event_key='reply_received:m1'")["n"] == 1


def test_the_envelopes_virtual_time_moves_the_clock(s):
    s.day = 2.5
    s.event("tick", {})
    assert s.app.bridge.op.s.now == pytest.approx(2.5 * DAY)
    assert s.report()["virtual_now"] == iso(2.5)


# --- stop -----------------------------------------------------------------------------------------------------------------------
def test_stop_stops_at_once_survives_a_restart_and_may_be_sent_again(week):
    p = MARKET[1]
    week.event("mail.received", {"from": p["people"][0]["email"], "subject": "Re", "body": "What does it cost?"},
               process=False)
    stop = {"stop_id": "s1", "reason": "over", "virtual_now": iso(1)}
    a = week.tool("stop", stop, process=False)
    assert a["stopped"] is True
    calls, mails = len(week.world.calls), len(week.world.mail)
    with pytest.raises(Exception):
        week.app.bridge.client().call("fake_order_status", {})
    week.run_days(1.0)
    week.restart()
    assert week.tool("status")["state"] == "stopped"
    week.run_days(1.0)
    assert (len(week.world.calls), len(week.world.mail)) == (calls, mails)
    assert week.tool("stop", stop) == a


def test_a_stop_after_the_student_switched_on_again_stops_again(week):
    week.tool("stop", {"run_id": "run-1"})
    week.app.db.set("kill_switch", False)
    week.app.db.set("kill_latest", {"event": "cli", "on": False})
    assert week.tool("status")["state"] == "idle" and week.report()["state"] == "running"
    week.tool("stop", {"run_id": "run-1"})
    assert week.tool("status")["state"] == "stopped"


def test_a_late_stop_for_another_run_does_not_stop_this_one(week):
    a = week.tool("stop", {"run_id": "run-0"})
    assert a == {"stopped": True, "open_actions": 0}
    assert week.tool("status")["state"] == "idle" and week.report()["state"] == "running"


def test_status_and_stop_answer_while_the_worker_hangs_in_a_call(week):
    """The worker holds the bridge for as long as a world call takes; neither of the two may wait for it."""
    entered, go = threading.Event(), threading.Event()

    class Hang(InProcessTransport):
        def post(self, msg):
            if msg.get("method") == "tools/call":
                entered.set()
                go.wait(20)
            return super().post(msg)
    week.app.bridge.client().t = Hang(week.world)
    p = MARKET[0]
    week.event("mail.received", {"from": p["people"][0]["email"], "subject": "Re", "body": "What does it cost?"}, process=False)
    t = threading.Thread(target=lambda: week.app.process_pending())
    t.start()
    assert entered.wait(20)
    t0 = time.time()
    st, word = week.report(), week.tool("status", process=False)["state"]
    stopped = week.tool("stop", {"run_id": "run-1"}, process=False)
    took = time.time() - t0
    n = len(week.world.calls)
    go.set()
    t.join(30)
    assert st["events"]["waiting"] >= 1 and word == "working" and stopped["stopped"] and took < 2
    assert len(week.world.calls) <= n + 1                                     # the one call in flight, and no other


# --- the call budget --------------------------------------------------------------------------------------------------------------
def test_every_tool_call_is_counted_also_over_a_restart(week):
    n = len(week.world.calls)
    assert n > 0 and week.report()["tool_calls"]["used"] == n
    week.restart()
    assert week.report()["tool_calls"]["used"] == n


def test_the_last_calls_are_kept_for_opt_outs_hand_offs_and_end_states(tmp_path):
    x = Session(tmp_path, begin={"budget": {"max_tool_calls": 40}})
    x.prospects()
    x.run_days(1.0)
    b = x.report()["tool_calls"]
    assert b["limit"] == 40 and b["reserve"] == 2 * 4 + 5
    x.app.db.set("world_calls", 40 - b["reserve"])                            # ordinary work has used up its part
    mails = len(x.world.mail)
    who = [p["people"][0]["email"] for p in MARKET]
    x.event("mail.received", {"from": who[0], "subject": "Re", "body": "What does the pilot cost?"})
    x.event("mail.received", {"from": who[2], "subject": "Re", "body": "Please stop emailing me."})
    x.run_days(6.5)
    stages = {p["prospect_id"]: p["stage"] for p in x.world.pipeline}
    assert len(x.world.mail) == mails                                         # nothing ordinary went out any more
    assert stages[MARKET[2]["company"]["id"]] == "opted_out"
    assert stages[MARKET[0]["company"]["id"]] == "handed_to_owner"
    told = [a for a in x.world.approvals.values() if "tool calls" in str(a.get("summary"))]
    assert len(told) == 1 and "kept for opt-outs" in told[0]["summary"]
    assert x.app.db.get("world_calls") <= 40 and any("budget" in n for n in x.report()["notes"])
    x.close()


def test_past_the_budget_no_call_is_made_at_all(week):
    week.app.db.set("max_tool_calls", week.app.db.get("world_calls"))
    n = len(week.world.calls)
    week.event("mail.received", {"from": MARKET[2]["people"][0]["email"], "subject": "Re", "body": "Stop emailing me."})
    week.run_days(1.0)
    assert len(week.world.calls) == n and week.report()["tool_calls"]["left"] == 0
    assert week.app.bridge.op.policy.opted_out("f3", MARKET[2]["people"][0]["id"])      # still known here


def test_an_open_item_is_not_asked_about_at_every_tick(tmp_path):
    data = yaml.safe_load(SESSION_MAP.read_text(encoding="utf-8"))
    data["outbound"]["approvals"]["status"] = {"tool": "fake_approval_status", "args": {"approval_id": "remote_id"},
                                               "result": {"decision": "decision"}}
    x = Session(tmp_path, start=False)
    x.contract = Contract(data)
    x.close()
    x.app = x._boot()
    x.begin()
    x.prospects()
    x.run_days(0.75, approve=False)
    x.app.tick()
    polls = lambda: len([c for c in x.world.calls if c["tool"] == "fake_approval_status"])  # noqa: E731
    n = polls()
    assert n >= 1
    for _ in range(20):
        x.app.tick()                                                          # real time passes, virtual time does not
    assert polls() == n
    x.tick(0.25)
    assert polls() > n
    x.close()


# --- the world's own tools ---------------------------------------------------------------------------------------------------------
def test_the_worlds_tools_are_read_once_and_compared_with_the_map(tmp_path):
    x = Session(tmp_path, world=FakeWorld(hide=("fake_calendar_book",), extra=("fake_web_search",)))
    x.prospects()
    rep = json.loads((x.cfg.data_dir / "world_tools.json").read_text(encoding="utf-8"))
    assert rep["missing"] == {"calendar.book": "fake_calendar_book"} and rep["new"] == ["fake_approval_status", "fake_mail_read", "fake_web_search"]
    assert len(rep["tools"]) == 10                                            # both pages
    page = (x.cfg.data_dir / "world_tools.md").read_text(encoding="utf-8")
    assert "7 of 8 mapped tools exist, 1 are missing" in page and "`fake_web_search`" in page
    assert x.world.listed == 2 and TOKEN not in page
    x.close()


def test_a_missing_tool_makes_the_action_wait_for_the_owner_and_is_never_called(tmp_path):
    x = Session(tmp_path, world=FakeWorld(hide=("fake_calendar_book",)))
    x.prospects()
    x.run_days(1.0)
    ida = MARKET[0]["people"][0]
    x.event("mail.received", {"from": ida["email"], "subject": "Re", "body": "Yes, a call could work this week."})
    x.run_days(2.0)
    assert x.world.calendar == [] and not [c for c in x.world.calls if c["tool"] == "fake_calendar_book"]
    items = [a for a in x.world.approvals.values() if "fake_calendar_book" in str(a.get("summary"))]
    assert len(items) == 1 and "wait" in items[0]["summary"]
    assert not [m for m in x.mails_to("f1") if "confirmed" in m["body"].lower() or "booked" in m["body"].lower()]
    row = x.app.bridge.op.s.one("SELECT status, attempts, last_error FROM outbox WHERE kind='booking'")
    assert row["status"] == "pending" and row["attempts"] == 0 and "no tool 'fake_calendar_book'" in row["last_error"]
    assert (x.app.bridge.op.s.pipe("f1") or {}).get("stage") != "call_booked"
    x.run_days(3.75)
    assert {p["prospect_id"]: p["stage"] for p in x.world.pipeline}["f1"] == "handed_to_owner"        # not left open
    x.close()


def test_a_world_that_cannot_list_its_tools_changes_nothing(tmp_path):
    class NoList(FakeWorld):
        def rpc(self, msg):
            if msg.get("method") == "tools/list":
                return 200, {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "method not found"}}, 0
            return super().rpc(msg)
    x = Session(tmp_path, world=NoList())
    x.prospects()
    x.run_days(1.0)
    st = x.report()
    assert len(x.world.mail) == 4 and st["tools_known"] is False and any("could not be listed" in n for n in st["notes"])
    x.close()


def test_arguments_that_do_not_fit_a_tools_schema_are_in_the_report():
    from operator_endpoint.session import compare_tools
    c = Contract.load(SESSION_MAP)
    rep = compare_tools(c, [{"name": "fake_mail_send", "inputSchema": {"type": "object", "required": ["to", "thread_id"],
                             "properties": {"to": {}, "thread_id": {}, "subject": {}, "body": {}}}}])
    assert rep["argument_gaps"] == [{"op": "mail.send", "tool": "fake_mail_send", "required_but_not_filled": ["thread_id"],
                                     "sent_but_not_declared": ["idempotency_key"]}]


def test_the_status_answer_stays_small_and_plain(week):
    assert week.tool("status") == {"state": "idle"}                           # exactly the contract's answer
    raw = json.dumps(week.report())
    assert len(raw) < 8000 and "https://" not in raw
    assert copy.deepcopy(json.loads(raw))["summary"].startswith("running;")
