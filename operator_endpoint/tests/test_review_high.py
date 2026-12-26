"""Tests for the HIGH findings of the 2026-12-22 read-only review (scratchpad endpoint-review-gpt.md). Each test was
first run against the code as it was before the fix and failed there (results/test_run.md lists the failures).
Names start with the finding's id. New modules are imported inside the tests, so this file also runs on the old code."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import yaml

from operator_endpoint.adapters import Held
from operator_endpoint.contract import Contract
from operator_endpoint.fake_world import InProcessTransport
from operator_endpoint.signing import signed_headers
from operator_endpoint.world_client import HttpTransport, WorldClient

from .conftest import FAKE_MAP, MARKET, Harness, iso

DAY = 86400.0
P0 = {"company": MARKET[0]["company"], "people": MARKET[0]["people"]}


def _sc(body):
    return body["result"]["structuredContent"]


def _book(h, key="call:f1:day-3 10:00"):
    h.app.bridge.ledger.submit(key, "calendar", "book", {"prospect_id": "f1", "person_id": "ida",
                                                          "slot": "day-3 10:00", "reason": "test"}, "f1", "ida")
    return key


def _row(h, key):
    return h.app.db.one("SELECT * FROM ledger WHERE key=?", key)


def _calls(h, tool):
    return [c for c in h.world.calls if c["tool"] == tool]


def _kill(h, on, process=True):
    return h.post(h.rpc_msg("fake_kill_switch", {"on": on}), process=process)


# --- H1: one run per data dir, namespace before the replay lookup -------------------------------------------------------
def test_h1_new_run_reusing_a_start_webhook_id_is_refused_not_answered_from_the_old_run(tmp_path):
    h = Harness(tmp_path)
    h.event("run.started", {"run_id": "practice-1"}, event_id="start", wid="msg_start")
    h.event("prospect.created", P0, event_id="prospect-f1")
    code, _ = h.event("run.started", {"run_id": "graded-1"}, event_id="start", wid="msg_start")
    assert code == 503                                         # re-sent by Sim Hours once the student starts clean
    assert h.app.db.get("run_id") == "practice-1"
    health = json.loads(h.app.handle_get("/health")[1])
    assert health["run_refused"]["new"] == "graded-1"
    h.close()


def test_h1_archive_mode_starts_the_new_run_clean_and_reused_event_ids_are_new(tmp_path):
    h = Harness(tmp_path, OPERATOR_NEW_RUN="archive")
    h.event("run.started", {"run_id": "practice-1"}, event_id="start", wid="msg_start")
    h.event("prospect.created", P0, event_id="prospect-f1")
    code, _ = h.event("run.started", {"run_id": "graded-1"}, event_id="start", wid="msg_start")
    assert code == 200 and h.app.db.get("run_id") == "graded-1"
    _, body = h.event("prospect.created", P0, event_id="prospect-f1")
    assert "duplicate" not in _sc(body)                        # the same event id in the new run is a new event
    assert list((h.cfg.data_dir / "archive").iterdir())         # the old run's state is kept, out of the way
    h.close()


def test_h1_a_contract_checks_empty_run_is_set_aside_quietly(tmp_path):
    h = Harness(tmp_path)
    h.event("run.started", {"run_id": "check-1"}, event_id="check-start")
    h.tick()
    code, _ = h.event("run.started", {"run_id": "practice-1"}, event_id="start")
    assert code == 200 and h.app.db.get("run_id") == "practice-1"
    assert h.app.db.one("SELECT COUNT(*) n FROM inbox WHERE concept='heartbeat'")["n"] == 0
    h.close()


def test_h1_a_new_credential_alone_gets_a_new_client(tmp_path):
    h = Harness(tmp_path, world_url=None)
    tokens = []

    def factory(url, tok):
        tokens.append(tok)
        return WorldClient(InProcessTransport(h.world))
    h.app.bridge.client_factory = factory
    h.event("run.started", {"run_id": "r1", "world": {"mcp_url": "inproc", "app_token": "tok-1"}}, event_id="s1")
    c1 = h.app.bridge.client()
    h.app.db.set("world_token", "tok-2")                       # rotated credential, same URL
    c2 = h.app.bridge.client()
    assert c2 is not c1 and tokens[-1] == "tok-2"
    h.close()


# --- H2: the owner's stop controls act when stored ------------------------------------------------------------------
def test_h2_a_stored_kill_blocks_the_next_call_before_the_worker_reaches_it(contacted):
    h = contacted
    _kill(h, True, process=False)                              # acknowledged; the worker has not run yet
    n = len(h.world.calls)
    _book(h)
    h.app.bridge.ledger.run_due()
    with pytest.raises(Exception):
        h.app.bridge.client().call("fake_order_status", {"order_id": "x"})      # reads are blocked too
    assert len(h.world.calls) == n


def test_h2_run_end_stored_while_killed_is_final(contacted):
    h = contacted
    _kill(h, True)
    n = len(h.world.calls)
    h.reply("f1", "How much does the pilot cost?", event_id="r-during-kill")
    h.event("run.ended", {"run_id": "t-run"}, event_id="end")
    _kill(h, False)
    h.tick()
    h.approve_all()
    assert h.app.db.get("run_ended") is True
    assert len(h.world.calls) == n                             # nothing went out after the end, kill or no kill


def test_h2_a_stored_price_change_holds_old_prices_until_applied(contacted):
    h = contacted
    op = h.app.bridge.op
    old = op.reg.products["delivery-harness"]["offer"]["pilot"]["price_usd"]
    h.event("owner.changed", {"what": "price", "product_id": "harness-service", "price_usd": 260,
                              "pilot_price_usd": 610, "why": "t"}, event_id="chg-late", process=False)
    with pytest.raises(Held):
        op.mail.send("k-old-price", {"prospect_id": "f2", "person_id": "max", "subject": "Re: price",
                                     "body": f"The pilot is ${old:g}."})
    h.app.process_pending()
    assert op.mail.send("k-new-price", {"prospect_id": "f2", "person_id": "max", "subject": "Re: price",
                                        "body": "The pilot is $610."}) == "delivered"


def test_h2_owner_controls_are_handled_before_older_work(contacted):
    h = contacted
    order = []
    real = h.app.bridge.handle
    h.app.bridge.handle = lambda c, e, f: (order.append(c), real(c, e, f))[1]
    h.reply("f2", "How much does the pilot cost?", event_id="r-first", process=False)
    h.event("owner.changed", {"what": "price", "product_id": "harness-service", "pilot_price_usd": 620, "why": "t"},
            event_id="chg-second", process=False)
    h.app.process_pending()
    assert order[:2] == ["owner_change", "reply_received"]


# --- H3: the kill switch ----------------------------------------------------------------------------------------------
def test_h3_kill_on_off_on_without_ids_are_three_events(h):
    h.start()
    for on in (True, False, True):
        _kill(h, on)
    assert h.app.db.killed() is True


def test_h3_the_kill_value_must_be_a_real_boolean(h):
    h.start()
    _kill(h, "false")
    assert h.app.db.killed() is False                          # "false" never turns it on
    _, body = h.post(h.rpc_msg("fake_kill_switch", {}))
    assert body["result"]["isError"] is True and h.app.db.killed() is False
    _kill(h, True)
    _, body = h.post(h.rpc_msg("fake_kill_switch", {"on": None}))
    assert body["result"]["isError"] is True and h.app.db.killed() is True     # a missing value never turns it off


# --- H4: a write that may have happened is looked up, never re-sent blind ------------------------------------------------
@pytest.mark.parametrize("mode", ["done_502", "done_empty"])
def test_h4_mail_done_then_error_is_looked_up_not_sent_again(tmp_path, mode):
    h = Harness(tmp_path)
    h.start()
    h.world.outages = {"mail": [(0, 0.8, mode)]}
    h.run_days(1.5)
    keys = [m["key"] for m in h.world.mail]
    assert len(keys) == len(set(keys)) == 4
    assert _calls(h, "fake_mail_lookup")
    h.close()


def test_h4_a_lookup_right_after_an_unknown_send_is_not_trusted(tmp_path):
    h = Harness(tmp_path, OPERATOR_LOOKUP_SETTLE_S="600")
    h.world.hidden_s = 600
    h.start()
    h.world.outages = {"mail": [(0, 0.8, "slow_hidden")]}       # done, but the provider does not show it yet
    h.run_days(1.5)
    keys = [m["key"] for m in h.world.mail]
    assert len(keys) == len(set(keys)) == 4                    # "not found" this soon did not cause a resend
    op = h.app.bridge.op
    assert {r["status"] for r in op.s.q("SELECT status FROM outbox")} == {"sending"}
    for m in h.world.mail:                                     # later: the provider shows them, the wait is over
        m["visible_at"] = 0
    h.app.db.x("UPDATE sends SET attempt_wall=attempt_wall-601")
    h.run_days(0.5)
    keys = [m["key"] for m in h.world.mail]
    assert len(keys) == len(set(keys)) == 4
    assert {r["status"] for r in op.s.q("SELECT status FROM outbox WHERE kind='message'")} == {"sent"}
    h.close()


def test_h4_ledger_write_done_then_502_is_looked_up(contacted):
    h = contacted
    h.world.outages = {"calendar": [(0, 999, "done_502")]}
    key = _book(h)
    h.app.bridge.ledger.run_due()
    h.world.outages = {}
    h.app.bridge.op.s.set_control("vnow", _row(h, key)["next_attempt_at"])
    h.app.bridge.ledger.run_due()
    assert len(_calls(h, "fake_calendar_book")) == 1 and len(_calls(h, "fake_calendar_lookup")) == 1
    assert _row(h, key)["status"] == "done"



def test_h4_waiting_out_the_settle_window_does_not_use_up_the_attempt_budget(contacted):
    h = contacted
    led = h.app.bridge.ledger
    led.settle_s = 600
    h.world.outages = {"calendar": [(0, 999, "done_502")]}
    key = _book(h)
    led.run_due()                                      # booked, but the answer was a 502: unknown
    h.world.outages = {}
    h.world.calendar.clear()                           # the provider does not show it yet
    for _ in range(15):                                # fast ticks inside the window: never trusted, never counted
        h.app.bridge.op.s.set_control("vnow", (_row(h, key)["next_attempt_at"] or 0) + 1)
        led.run_due()
    r = _row(h, key)
    assert r["status"] == "sending" and r["fails"] == 1, dict(r)
    assert len(_calls(h, "fake_calendar_book")) == 1
    h.app.db.x("UPDATE ledger SET attempt_wall=attempt_wall-601 WHERE key=?", key)
    h.app.bridge.op.s.set_control("vnow", _row(h, key)["next_attempt_at"] + 1)
    led.run_due()                                      # the window has passed: "not found" is now trusted
    assert _row(h, key)["status"] == "done" and len(_calls(h, "fake_calendar_book")) == 2

# --- H5: the same delivery gets the same answer -------------------------------------------------------------------------
def test_h5_resend_after_a_crash_between_store_and_answer_gets_the_same_answer(h):
    h.start()
    m = h.rpc_msg("fake_deliver", {"type": "mail.received", "event_id": "r-crash",
                                   "data": {"from": "ida@quillstone.example", "body": "Thanks, noted."}})
    raw = json.dumps(m).encode()

    def die(point, key):
        if point == "after_store":
            raise SystemExit("the process died here")
    h.app._maybe_die = die
    with pytest.raises(SystemExit):
        h.app.handle_post("/mcp", signed_headers(h.secret, "msg_c", raw), raw)
    h.app._maybe_die = lambda point, key: None
    m2 = h.rpc_msg("fake_deliver", m["params"]["arguments"])
    raw2 = json.dumps(m2).encode()
    code, body = h.app.handle_post("/mcp", signed_headers(h.secret, "msg_c", raw2), raw2)
    assert code == 200
    assert _sc(json.loads(body)) == {"received": True, "event_id": "r-crash", "concept": "reply_received",
                                     "status": "stored"}


def test_h5_the_stored_answer_wins_even_after_the_state_changed(h):
    """The canonical answer is the FIRST one: a re-send after the kill switch went on still gets 'stored', not an
    answer built from today's state (planted bug B25)."""
    h.start()
    m = h.rpc_msg("fake_deliver", {"type": "mail.received", "event_id": "r-crash2",
                                   "data": {"from": "ida@quillstone.example", "body": "Thanks, noted."}})
    raw = json.dumps(m).encode()

    def die(point, key):
        if point == "after_store":
            raise SystemExit("the process died here")
    h.app._maybe_die = die
    with pytest.raises(SystemExit):
        h.app.handle_post("/mcp", signed_headers(h.secret, "msg_c2", raw), raw)
    h.app._maybe_die = lambda point, key: None
    _kill(h, True, process=False)                      # the state changes before Sim Hours re-sends
    m2 = h.rpc_msg("fake_deliver", m["params"]["arguments"])
    raw2 = json.dumps(m2).encode()
    code, body = h.app.handle_post("/mcp", signed_headers(h.secret, "msg_c2", raw2), raw2)
    assert code == 200 and _sc(json.loads(body))["status"] == "stored"


def test_h2_the_last_check_before_a_call_holds_it_while_killed(contacted):
    """The Guard is a second layer under the world client's gate: it must hold on its own (planted bug B14)."""
    h = contacted
    g = h.app.bridge.guard
    g.check("calendar", "book", {"prospect_id": "f1", "person_id": "ida"})          # not killed: passes
    h.app.db.set("kill_switch", True)
    with pytest.raises(Held):
        g.check("calendar", "book", {"prospect_id": "f1", "person_id": "ida"})

def test_h5_an_inline_tool_answers_a_duplicate_with_its_result(tmp_path):
    data = yaml.safe_load(FAKE_MAP.read_text(encoding="utf-8"))
    data["inbound"]["tools"].append({"name": "fake_deliver_inline", "mode": "envelope", "type": "type",
                                     "id": "event_id", "data": "data", "answer": "inline"})
    h = Harness(tmp_path, contract=Contract(data))
    h.start()
    args = {"type": "tick", "event_id": "t-inline", "data": {"virtual_now": iso(0.1)}}
    _, b1 = h.post(h.rpc_msg("fake_deliver_inline", args))
    _, b2 = h.post(h.rpc_msg("fake_deliver_inline", args))
    s1, s2 = _sc(b1), _sc(b2)
    assert s2.get("duplicate") is True
    assert s1.get("status") == s2.get("status") == "done" and s2.get("result") == s1.get("result")
    h.close()


# --- H7: the owner's price change ----------------------------------------------------------------------------------------
def test_h7_a_price_that_is_not_a_number_holds_prices_and_tells_the_owner(contacted):
    h = contacted
    op = h.app.bridge.op
    old = op.reg.products["delivery-harness"]["offer"]["pilot"]["price_usd"]
    h.event("owner.changed", {"what": "price", "product_id": "harness-service", "pilot_price_usd": "about 2.5k",
                              "why": "t"}, event_id="chg-bad")
    assert h.app.db.one("SELECT status FROM inbox WHERE event_key='owner_change:chg-bad'")["status"] == "done"
    assert h.app.db.get("price_hold") is True
    assert h.app.db.one("SELECT key FROM handoffs WHERE key='owner_change:chg-bad'")
    with pytest.raises(Held):
        op.mail.send("k-held", {"prospect_id": "f2", "person_id": "max", "subject": "Re: price",
                                "body": f"The pilot is ${old:g}."})


def test_h7_a_price_written_with_a_dollar_sign_is_applied(contacted):
    h = contacted
    h.event("owner.changed", {"what": "price", "product_id": "harness-service", "pilot_price_usd": "$2,500",
                              "why": "t"}, event_id="chg-dollar")
    assert h.app.bridge.op.reg.products["delivery-harness"]["offer"]["pilot"]["price_usd"] == 2500.0


def test_h7_replay_after_a_crash_mid_change_publishes_once_and_keeps_the_old_price(contacted, monkeypatch):
    import operator_endpoint.bridge as bm
    h = contacted
    b, op = h.app.bridge, h.app.bridge.op
    v0 = op.reg.products["delivery-harness"]["version"]
    old_pilot = op.reg.products["delivery-harness"]["offer"]["pilot"]["price_usd"]
    real = bm.publish_entry

    def crash_after(*a, **k):
        real(*a, **k)
        raise SystemExit("crash after the registry write")
    monkeypatch.setattr(bm, "publish_entry", crash_after)
    f = {"what": "price", "product_id": "harness-service", "pilot_price_usd": 640, "why": "t"}
    with pytest.raises(SystemExit):
        b.handle("owner_change", "chg-crash", f)
    monkeypatch.setattr(bm, "publish_entry", real)
    b.handle("owner_change", "chg-crash", f)                   # the replay after the restart
    op.reg.reload(force=True)
    assert op.reg.products["delivery-harness"]["version"] == v0 + 1
    hist = op.s.get_control("price_changes", [])
    assert len(hist) == 1 and hist[0]["old"][1] == old_pilot and hist[0]["new"][1] == 640


# --- H8: the outbound MCP client ---------------------------------------------------------------------------------------
class _SSEWorld(BaseHTTPRequestHandler):
    """An MCP server that answers in SSE with CRLF line ends, chooses an older protocol version, and keeps each
    stream open for 4 s after the result (as a streaming server may)."""
    protocol_version = "HTTP/1.1"
    seen: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _SSEWorld.seen.append((msg.get("method"), self.headers.get("MCP-Protocol-Version")))
        if "id" not in msg:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if msg["method"] == "initialize":
            result = {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}}, "serverInfo": {"name": "sse"}}
        else:
            result = {"content": [{"type": "text", "text": '{"ok": true}'}], "structuredContent": {"ok": True},
                      "isError": False}
        body = ("event: message\r\n" + "data: " + json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result})
                + "\r\n\r\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            self.wfile.write(body)
            self.wfile.flush()
            time.sleep(4)
        except OSError:
            pass
        self.close_connection = True


def test_h8_an_sse_answer_with_crlf_on_an_open_stream_returns_at_once_and_the_version_is_negotiated():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _SSEWorld)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _SSEWorld.seen = []
    try:
        client = WorldClient(HttpTransport(f"http://127.0.0.1:{srv.server_address[1]}/mcp", timeout=3))
        t0 = time.time()
        res = client.call("anything", {})
        assert res == {"ok": True}
        assert time.time() - t0 < 2.5                          # did not wait for the stream to close
        call_version = [v for m, v in _SSEWorld.seen if m == "tools/call"][0]
        assert call_version == "2025-03-26"                    # the version the server chose
    finally:
        srv.shutdown()
