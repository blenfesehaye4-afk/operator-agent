"""The way in without a tunnel: our process asks Sim Hours' relay for work (relay.py), and what happens when it dies in the middle."""
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time

import pytest

from operator_endpoint import relay as relay_mod
from operator_endpoint.config import ROOT, Config
from operator_endpoint.fake_relay import FakeRelay
from operator_endpoint.fake_world import FakeWorld
from operator_endpoint.keep import main as keep_main
from operator_endpoint.keep import settings
from operator_endpoint.relay import Relay

from .conftest import MARKET, REGISTRY, iso
from .test_session import SESSION_MAP, Session

KEY = "swrelay.v1.abcdef0123456789.canary-51c7e0d2"


@pytest.fixture
def line(tmp_path):
    """An endpoint, and a relay it asks for work."""
    x = Session(tmp_path, start=False)
    fake = FakeRelay(KEY)
    srv, url = fake.serve()
    said = []
    x.app.relay = Relay(x.app, url, KEY, wait_s=1, say=said.append).start()
    yield x, fake, said
    x.app.stop.set()
    for t in x.app.relay.threads:
        t.join(5)
    srv.shutdown()
    x.close()


def until(what, seconds=10.0):
    end = time.time() + seconds
    while time.time() < end:
        if what():
            return
        time.sleep(0.02)
    raise AssertionError("it did not happen in time")


def test_the_five_tools_answer_over_the_relay(line):
    x, fake, said = line
    assert fake.wait(fake.offer("health", "describe"))["output"]["contract"] == "operator"
    assert fake.ask("start_session", x.envelope())["output"] == {"accepted": True}
    x.app.process_pending()
    for p in MARKET:
        assert fake.ask("deliver", {"kind": "prospect.created", "event_id": p["company"]["id"], "virtual_now": iso(0), "payload": p})["output"]["status"] == "accepted"
    x.app.process_pending()
    x.run_days(1.0)
    assert len(x.world.mail) == 4
    assert fake.ask("status")["output"]["state"] in ("idle", "working")
    assert fake.ask("stop", {"run_id": "run-1"})["output"]["stopped"] is True
    assert said == ["relay: connected, waiting for work"]
    state = json.loads(x.app.handle_get("/health")[1])["relay"]
    assert state["connected"] and state["items"] == state["answered"] == 8 and state["not_taken"] == 0


def test_nothing_is_acknowledged_before_it_is_answered(line):
    """An acknowledged item never comes again: a process that dies before its answer would lose it."""
    x, fake, _ = line
    fake.ask("describe")
    assert {name for name, _ in fake.calls} == {"endpoint_inbox_next", "endpoint_reply"}


def test_an_item_that_comes_again_is_done_once(line):
    x, fake, _ = line
    fake.ask("start_session", x.envelope())
    slow, n = x.app.handle_post, []

    def door(path, headers, raw):
        n.append(1)
        time.sleep(1.6)                                    # longer than the time after which the relay gives the item again
        return slow(path, headers, raw)
    x.app.handle_post = door
    mid = fake.offer(tool="deliver", args={"kind": "tick", "event_id": "t1", "virtual_now": iso(0.1), "payload": {}})
    assert fake.wait(mid)["output"]["event_id"] == "t1"
    assert fake.items[mid]["item"]["delivery"] >= 2 and len(n) == 1
    assert x.app.db.one("SELECT COUNT(*) n FROM inbox WHERE event_key LIKE '%t1'")["n"] == 1
    until(lambda: x.app.relay.slots._value >= relay_mod.AT_ONCE - 2)          # the doubled one took no place for good (two are held by the open questions)


def test_an_item_that_comes_again_after_its_answer_was_lost_gets_that_answer(line):
    x, fake, _ = line
    fake.ask("start_session", x.envelope())
    item = {"message_id": "m-7", "kind": "call", "tool": "deliver", "args": {"kind": "tick", "event_id": "t1", "virtual_now": iso(0.1), "payload": {}}}
    first = x.app.relay.answer("m-7", item)
    x.app.process_pending()                                # (by now the event has another state: the first answer counts)
    assert x.app.relay.answer("m-7", item) == first and "output" in first
    assert x.app.db.one("SELECT COUNT(*) n FROM answers WHERE webhook_id LIKE '%m-7'")["n"] == 1


def test_the_same_event_under_a_new_id_gets_the_first_answer(line):
    x, fake, _ = line
    fake.ask("start_session", x.envelope())
    e = {"kind": "tick", "event_id": "t1", "virtual_now": iso(0.1), "payload": {}}
    assert fake.ask("deliver", e)["output"]["event_id"] == fake.ask("deliver", e)["output"]["event_id"] == "t1"
    assert x.app.db.one("SELECT COUNT(*) n FROM inbox WHERE event_key LIKE '%t1'")["n"] == 1


@pytest.mark.parametrize("wrong", [500, 429, 503, "text", "error"])
def test_a_relay_in_trouble_is_asked_again_and_the_answer_still_arrives(tmp_path, wrong, monkeypatch):
    x = Session(tmp_path, start=False)
    fake = FakeRelay(KEY)
    srv, url = fake.serve()
    said = []
    r = Relay(x.app, url, KEY, wait_s=1, pollers=1, say=said.append)
    fake.fail = [wrong]                                     # the first question for work
    r.start()
    until(lambda: any("no work can be fetched" in s for s in said))
    assert not isinstance(wrong, int) or f"HTTP {wrong}" in said[0]
    until(lambda: r.state["connected"])
    door = r.answer

    def answer(mid, item):
        fake.fail = [wrong, wrong]                          # and the first two tries to answer (or the question beside them)
        return door(mid, item)
    r.answer = answer
    assert "output" in fake.ask("describe")
    assert KEY not in " ".join(said) and KEY not in json.dumps(r.state)
    x.app.stop.set()
    r.threads[0].join(5)
    srv.shutdown()
    x.close()


def test_a_refused_key_is_told_once_and_asked_again_slowly(tmp_path, monkeypatch):
    monkeypatch.setattr(relay_mod, "REFUSED_S", 0.05)
    x = Session(tmp_path, start=False)
    fake = FakeRelay("swrelay.v1.another.key")
    srv, url = fake.serve()
    said = []
    r = Relay(x.app, url, KEY, wait_s=1, pollers=1, say=said.append).start()
    until(lambda: said)
    time.sleep(0.4)
    assert len(said) == 1 and "refuses the relay key" in said[0] and KEY not in said[0] and not r.state["connected"]
    fake.key = KEY                                          # switched on again on their side
    until(lambda: r.state["connected"])
    assert said[-1] == "relay: connected, waiting for work" and r.state["problem"] is None
    x.app.stop.set()
    r.threads[0].join(5)
    srv.shutdown()
    x.close()


def test_what_is_wrong_gets_an_error_and_never_silence(line):
    x, fake, said = line
    assert fake.ask("no_such_tool") == {"error": {"code": "invalid_request"}}
    assert fake.wait(fake.offer("music")) == {"error": {"code": "unknown_kind"}}
    x.app.handle_post = lambda *a: (_ for _ in ()).throw(RuntimeError("boom " + KEY))
    assert fake.ask("describe") == {"error": {"code": "internal_error"}}
    x.app.handle_post = lambda *a: (503, b"{}")
    assert fake.ask("describe") == {"error": {"code": "unavailable"}}
    x.app.handle_post = lambda *a: (200, json.dumps({"result": {"structuredContent": {"x": "y" * 70000}}}).encode())
    assert fake.ask("describe") == {"error": {"code": "response_too_large"}}
    assert KEY not in " ".join(said)


def test_a_start_for_another_run_is_refused_with_a_reason(line):
    x, fake, _ = line
    assert fake.ask("start_session", x.envelope())["output"] == {"accepted": True}
    fake.ask("deliver", {"kind": "prospect.created", "event_id": "p1", "virtual_now": iso(0), "payload": MARKET[0]})
    out = fake.ask("start_session", x.envelope(run="run-2"), run_id="run-2")["output"]
    assert out["accepted"] is False and "run-1" in out["message"]


def test_a_probe_and_a_webhook(line):
    x, fake, _ = line
    out = fake.wait(fake.offer("probe", request={"probe": "h", "transport": "http", "method": "GET", "path": "/health"}))["output"]
    assert out["status"] == 200 and out["body"]["ok"] is True
    assert fake.wait(fake.offer("probe", request={"method": "POST", "path": "/health"}))["output"]["status"] == 405
    fake.ask("start_session", x.envelope())
    got = []
    x.app.handle_post = lambda path, headers, raw: got.append((path, json.loads(raw), headers["webhook-id"])) or (200, b'{"received": true}')
    assert fake.wait(fake.offer("webhook", type="mail.received", webhook_id="wh-1", target="mail", body={"type": "mail.received", "timestamp": iso(1), "data": {"a": 1}})) == {"output": {}}
    path, env, wid = got[0]
    assert (path, wid, env["id"], env["type"], env["data"], env["run_id"]) == ("/webhook/mail", "wh-1", "wh-1", "mail.received", {"a": 1}, "run-1")
    x.app.handle_post = lambda *a: (400, b"{}")
    assert fake.wait(fake.offer("webhook", type="x", body={})) == {"error": {"code": "invalid_request"}}


def test_many_items_at_once_and_never_more_than_four_open_questions(line):
    x, fake, _ = line
    ids = [fake.offer(tool="describe") for _ in range(40)]
    assert all(fake.wait(i)["output"]["name"] == "operator-agent" for i in ids)
    until(lambda: not x.app.relay.working)
    assert fake.most_polls <= 2                              # two of ours leave room for two that a dead process left open
    x.app.relay.slots.acquire()
    assert x.app.relay.slots._value >= relay_mod.AT_ONCE - 1 - 2 - 1          # every place that was taken is free again
    x.app.relay.slots.release()


def test_an_answer_after_the_deadline_is_counted_and_not_sent_for_ever(line):
    x, fake, said = line
    door = x.app.handle_post
    x.app.handle_post = lambda *a: (time.sleep(0.6), door(*a))[1]
    fake.offer(tool="describe", seconds=0.3)
    until(lambda: x.app.relay.state["not_taken"] == 1)
    assert any("was not taken (expired)" in s for s in said)


def test_a_burst_is_stored_and_answered_before_its_deadline(line, monkeypatch):
    """Fable's fourteenth reading: each deliver waited 40 seconds for its work, 16 at a time; the rest passed its deadline."""
    x, fake, _ = line
    fake.ask("start_session", x.envelope())
    x.app.worker = threading.current_thread()                # (there is a worker, and it is busy with something long)
    monkeypatch.setattr(relay_mod, "MARGIN_S", 3.0)
    t0 = time.time()
    ids = [fake.offer(tool="deliver", args={"kind": "tick", "event_id": f"t{i}", "virtual_now": iso(0.1), "payload": {}}, seconds=6.0) for i in range(40)]
    got = [fake.wait(i, 8.0)["output"]["status"] for i in ids]
    x.app.worker = None
    assert set(got) == {"accepted"} and time.time() - t0 < 6.5
    assert x.app.db.one("SELECT COUNT(*) n FROM inbox WHERE concept='heartbeat'")["n"] == 40


def test_one_item_waits_for_its_work_as_long_as_its_deadline_allows(line, monkeypatch):
    x, fake, _ = line
    fake.ask("start_session", x.envelope())
    x.app.process_pending()
    x.app.worker = threading.current_thread()
    tick = lambda i: {"kind": "tick", "event_id": f"t{i}", "virtual_now": iso(0.1), "payload": {}}  # noqa: E731
    mid = fake.offer(tool="deliver", args=tick(1), seconds=40.0)
    until(lambda: x.app.db.one("SELECT COUNT(*) n FROM inbox WHERE concept='heartbeat'")["n"] == 1)
    assert mid not in fake.replies                           # (their clock may wait for this answer: it says "handled" when we have acted)
    x.app.process_pending()
    assert fake.wait(mid)["output"]["status"] == "handled"
    t0 = time.time()
    assert fake.ask("deliver", tick(2), seconds=13.0)["output"]["status"] == "accepted" and time.time() - t0 < 5
    x.app.worker = None


def test_a_call_that_the_door_refuses_is_an_error_and_no_empty_answer(line, monkeypatch):
    x, fake, _ = line
    fake.ask("start_session", x.envelope())

    def refuse(*a, **k):
        raise ValueError("no such kind of event")
    monkeypatch.setattr(x.app.c, "normalize_tool_call", refuse)
    assert fake.ask("deliver", {"kind": "tick", "event_id": "t1", "virtual_now": iso(0.1), "payload": {}}) == {"error": {"code": "invalid_request"}}
    assert fake.ask("no_such_tool", {}) == {"error": {"code": "invalid_request"}}


def test_a_relay_that_never_answers_the_greeting_is_used_all_the_same(tmp_path):
    x = Session(tmp_path, start=False)

    class T:
        def post(self, msg):
            if "id" not in msg:
                raise TimeoutError("no answer")
            return 200, "application/json", json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"structuredContent": {"status": "accepted", "item": None}}})
    r = Relay(x.app, "http://127.0.0.1/", KEY, transport=T, say=lambda s: None)
    assert r._call(T(), "endpoint_inbox_next", {"wait_s": 1}) == {"status": "accepted", "item": None}
    x.close()


def test_a_start_that_is_refused_does_not_take_the_run_away(line, monkeypatch):
    x, fake, _ = line
    fake.ask("start_session", x.envelope(), run_id="run-1")
    good = x.app.c.normalize_tool_call
    monkeypatch.setattr(x.app.c, "normalize_tool_call", lambda *a, **k: int("no number"))
    assert fake.ask("start_session", x.envelope(), run_id="run-2")["output"]["accepted"] is False
    monkeypatch.setattr(x.app.c, "normalize_tool_call", good)
    tick = {"kind": "tick", "event_id": "t1", "virtual_now": iso(0.1), "payload": {}}
    assert "output" in fake.ask("deliver", tick, run_id="run-1") and fake.ask("deliver", tick, run_id="run-2") == {"error": {"code": "invalid_request"}}


def test_an_item_of_an_older_run_is_not_ours(line):
    x, fake, said = line
    old = {"kind": "prospect.created", "event_id": "old", "virtual_now": iso(0), "payload": MARKET[0]}
    fake.ask("start_session", x.envelope(), run_id="run-1")
    assert fake.ask("deliver", old, run_id="run-0") == {"error": {"code": "invalid_request"}} and fake.ask("stop", {}, run_id="run-0") == {"error": {"code": "invalid_request"}}
    assert x.app.db.one("SELECT COUNT(*) n FROM inbox WHERE event_key LIKE '%old'")["n"] == 0 and not x.app.db.killed()
    assert "output" in fake.ask("deliver", old, run_id="run-1") and "output" in fake.ask("deliver", {**old, "event_id": "none"}, run_id=None)


@pytest.mark.parametrize("item", [[], "x", False, {}, {"kind": "call", "tool": "describe"}])
def test_strange_items_make_no_tight_loop(tmp_path, item):
    x = Session(tmp_path, start=False)
    n = []

    class T:
        def post(self, msg):
            n.append(1)
            return 200, "application/json", json.dumps({"jsonrpc": "2.0", "id": msg.get("id"), "result": {"structuredContent": {"item": item}}})
    said = []
    r = Relay(x.app, "http://127.0.0.1/", KEY, transport=T, wait_s=1, pollers=1, say=said.append).start()
    time.sleep(1.0)
    assert not [s for s in said if "no work can be fetched" in s]          # (it is an answer without an item, not a relay in trouble)
    x.app.stop.set()
    r.threads[0].join(5)
    x.close()
    assert len(n) < 12


def test_an_answered_item_that_comes_again_at_once_is_not_hurried(tmp_path):
    x = Session(tmp_path, start=False)
    n = []

    class T:
        def post(self, msg):
            n.append(msg.get("params", {}).get("name"))
            return 200, "application/json", json.dumps({"jsonrpc": "2.0", "id": msg.get("id"), "result": {"structuredContent": {"item": {"message_id": "m", "kind": "health", "tool": "describe"}, "status": KEY}}})
    said = []
    r = Relay(x.app, "http://127.0.0.1/", KEY, transport=T, wait_s=1, pollers=1, say=said.append).start()
    time.sleep(1.5)
    x.app.stop.set()
    r.threads[0].join(5)
    x.close()
    assert n.count("endpoint_reply") <= 5 and any("was not taken" in s for s in said) and KEY not in " ".join(said)


def test_time_left():
    left = Relay._time_left
    assert left({}) == left({"deadline_ms": None}) == 60.0
    assert 38 < left({"deadline_ms": (time.time() + 40) * 1000}) <= 40
    assert left({"deadline_ms": 5}) == 5.0 and left({"deadline_ms": (time.time() + 9000) * 1000}) == 300.0


# --- the settings -------------------------------------------------------------------------------------------------
def cfg(tmp_path, **env):
    return Config.from_env({"OPERATOR_MODEL": "scripted", **env})


def test_the_relays_settings_are_checked_before_the_start(tmp_path):
    f = tmp_path / "relay.key"
    f.write_text("\ufeff" + KEY + "\r\n", encoding="utf-8")
    url = "https://hours.example/api/mcp/relay"
    good = cfg(tmp_path, OPERATOR_RELAY_URL=url, OPERATOR_RELAY_KEY_FILE=str(f))
    assert good.problems() == [] and good.relay_key() == KEY and len(good.secret) > 30          # (a secret nobody knows for the local door)
    assert good.secret != cfg(tmp_path, OPERATOR_RELAY_URL=url, OPERATOR_RELAY_KEY_FILE=str(f)).secret
    assert KEY not in json.dumps(good.public()) and good.public()["way_in"] == "relay" and cfg(tmp_path).public()["way_in"] == "public address"
    assert cfg(tmp_path, OPERATOR_SECRET="abc", OPERATOR_RELAY_URL=url).secret == "abc"
    assert cfg(tmp_path).secret == "" and cfg(tmp_path).problems()                     # without the relay a secret is still needed
    assert "both or none" in cfg(tmp_path, OPERATOR_RELAY_URL=url).problems()[0]
    assert "both or none" in cfg(tmp_path, OPERATOR_SECRET="abc", OPERATOR_RELAY_KEY_FILE=str(f)).problems()[0]
    assert "https" in cfg(tmp_path, OPERATOR_RELAY_URL="http://hours.example/x", OPERATOR_RELAY_KEY_FILE=str(f)).problems()[0]
    assert "outside this project" in cfg(tmp_path, OPERATOR_RELAY_URL=url, OPERATOR_RELAY_KEY_FILE=str(ROOT / "README.md")).problems()[0]
    assert "no file" in cfg(tmp_path, OPERATOR_RELAY_URL=url, OPERATOR_RELAY_KEY_FILE=str(tmp_path / "none")).problems()[0]
    f.write_text("whsec_something", encoding="utf-8")
    told = cfg(tmp_path, OPERATOR_RELAY_URL=url, OPERATOR_RELAY_KEY_FILE=str(f)).problems()[0]
    assert "does not hold a relay key" in told and "whsec_something" not in told


def test_the_settings_file(tmp_path, monkeypatch):
    f = tmp_path / "s.env"
    f.write_text("\ufeff# the practice market\n\nOPERATOR_PORT = 8790\nOPERATOR_DATA_DIR=C:\\a b\\c=d\n", encoding="utf-8")
    assert settings(f) == {"OPERATOR_PORT": "8790", "OPERATOR_DATA_DIR": "C:\\a b\\c=d"}
    for bad in ("OPERATOR_SECRET=x", "OPERATOR_WORLD_TOKEN=x", "OPERATOR_X=whsec_abc", f"OPERATOR_RELAY_KEY={KEY}", "PATH=x", "nonsense"):
        f.write_text("OPERATOR_PORT=1\n" + bad, encoding="utf-8")
        with pytest.raises(ValueError) as e:
            settings(f)
        assert "line 2" in str(e.value) and "abc" not in str(e.value) and KEY not in str(e.value)
    monkeypatch.setenv("WHERE", "D:/x")
    f.write_text('OPERATOR_RELAY_KEY_FILE="%WHERE%/swrelay.key"   # the file, not the key\nOPERATOR_PORT=\n' if os.name == "nt" else 'OPERATOR_RELAY_KEY_FILE="$WHERE/swrelay.key"   # the file\nOPERATOR_PORT=\n', encoding="utf-8")
    assert settings(f) == {"OPERATOR_RELAY_KEY_FILE": "D:/x/swrelay.key"}
    monkeypatch.setattr("operator_endpoint.keep.keep", lambda cmd: (cmd[2:], os.environ.get("OPERATOR_PORT")))
    monkeypatch.setenv("OPERATOR_PORT", "1")
    f.write_text("OPERATOR_PORT=8791", encoding="utf-8")
    assert keep_main(["--settings", str(f), "x"]) == (["operator_endpoint.server", "x"], "8791")
    assert keep_main([]) == (["operator_endpoint.server"], "8791")
    for wrong in (["--settings"], ["--settings", str(tmp_path / "none")]):
        with pytest.raises(SystemExit):
            keep_main(wrong)


# --- the whole process: killed in the middle, started again ---------------------------------------------------------
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Process:
    """The real program under `keep`, with a relay and a world on this computer."""

    def __init__(self, tmp, **env):
        self.tmp, self.relay, self.world = tmp, FakeRelay(KEY), FakeWorld()
        self.srv, url = self.relay.serve()
        self.world_srv, port = self.world.serve()
        self.world_url = f"http://127.0.0.1:{port}/mcp"
        key = tmp / "relay.key"
        key.write_text(KEY, encoding="utf-8")
        self.settings = tmp / "settings.env"
        self.settings.write_text("\n".join(f"{k}={v}" for k, v in {
            "OPERATOR_RELAY_URL": url, "OPERATOR_RELAY_KEY_FILE": key, "OPERATOR_PORT": free_port(), "OPERATOR_DATA_DIR": tmp / "data",
            "OPERATOR_CONTRACT_MAP": SESSION_MAP, "OPERATOR_REGISTRY": REGISTRY, "OPERATOR_MODEL": "scripted", "OPERATOR_TICK_S": 1,
            "OPERATOR_LOOKUP_SETTLE_S": 0}.items()), encoding="utf-8")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("OPERATOR_")} | {"PYTHONPATH": str(ROOT), **env}
        self.log = tmp / "log.txt"

    def start(self):
        with open(self.log, "ab") as out:
            self.p = subprocess.Popen([sys.executable, "-m", "operator_endpoint.keep", "--settings", str(self.settings)], cwd=str(ROOT), env=self.env, stdout=out, stderr=out)

    def kill_all(self):
        """The computer goes off: the keeper and the endpoint are gone at the same moment."""
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.p.pid)], capture_output=True)
        else:
            subprocess.run(["pkill", "-P", str(self.p.pid)])
            self.p.kill()
        self.p.wait(10)

    def end(self):
        self.kill_all()
        self.srv.shutdown()
        self.world_srv.shutdown()


def envelope(url):
    return {"run_id": "run-1", "invocation_id": "i", "world": {"mcp_url": url, "operator_token": "door-token"}, "deadline_at": iso(7), "virtual_now": iso(0), "brief": "Sell the harness."}


def prospect(p):
    return {"kind": "prospect.created", "event_id": p["company"]["id"], "virtual_now": iso(0), "payload": p}


def later(x, start=0.5):
    """The world's clock goes on for a day, and the owner says yes to what waits for them."""
    def tell(kind, event_id, d, payload):
        assert "output" in x.relay.wait(x.relay.offer(tool="deliver", args={"kind": kind, "event_id": event_id, "virtual_now": iso(d), "payload": payload}), 60)
    for d in (start, start + 0.25, start + 0.5, start + 0.75):
        tell("tick", f"tick-{d}", d, {})
        time.sleep(0.5)
        for a in [a for a in list(x.world.approvals.values()) if a["status"] == "pending"]:
            a["status"] = "approved"
            tell("approval.decided", f"yes-{a['id']}", d, {"approval_id": a["id"], "decision": "approved", "note": ""})


def test_a_process_that_dies_after_it_stored_an_event_answers_it_after_its_restart(tmp_path):
    x = Process(tmp_path, OPERATOR_TEST_CRASH=f"after_store:{MARKET[1]['company']['id']}")
    try:
        x.start()
        assert x.relay.wait(x.relay.offer(tool="start_session", args=envelope(x.world_url)), 60)["output"] == {"accepted": True}
        ids = [x.relay.offer(tool="deliver", args=prospect(p)) for p in MARKET]
        for i in ids:
            assert x.relay.wait(i, 60)["output"]["status"] in ("accepted", "handled")
        later(x)
        assert (tmp_path / "data" / "crashed-after_store").exists()          # it did die
        until(lambda: len(x.world.mail) == 4, 40)
        time.sleep(1.5)
        assert len(x.world.mail) == 4                                         # one first mail for each team, none twice
        assert KEY not in x.log.read_text(encoding="utf-8", errors="replace")
    finally:
        x.end()


def test_the_computer_goes_off_and_the_same_command_goes_on(tmp_path):
    x = Process(tmp_path)
    try:
        x.start()
        x.relay.wait(x.relay.offer(tool="start_session", args=envelope(x.world_url)), 60)
        for p in MARKET[:2]:
            x.relay.wait(x.relay.offer(tool="deliver", args=prospect(p)), 60)
        later(x)
        until(lambda: len(x.world.mail) == 2, 40)
        x.kill_all()
        waiting = [x.relay.offer(tool="deliver", args=prospect(p)) for p in MARKET[2:]]          # these come while nobody is there
        time.sleep(1.0)
        assert not set(waiting) & set(x.relay.replies)
        x.start()
        for i in waiting:
            assert x.relay.wait(i, 60)["output"]["status"] in ("accepted", "handled")
        later(x, 1.5)
        until(lambda: len(x.world.mail) == 4, 40)
        time.sleep(1.5)
        assert len(x.world.mail) == 4 and x.relay.ask("status")["output"]["state"] in ("idle", "working")
    finally:
        x.end()
    for f in (tmp_path / "data").rglob("*"):                                  # the key is in none of our files
        if f.is_file():
            assert KEY.encode() not in f.read_bytes(), f
