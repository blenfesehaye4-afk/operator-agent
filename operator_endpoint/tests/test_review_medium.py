"""Tests for the MEDIUM and LOW findings of the 2026-12-22 read-only review, and for the Friday model default.
Each test (except where its docstring says otherwise) failed on the code before the fix (results/test_run.md).
New modules are imported inside the tests, so this file also runs on the old code."""
import base64
import email.message
import hmac
import json
import socket
import threading
import time
import urllib.error
import urllib.request

import pytest

from opagent.services import SendRefused, ServiceDown
from operator_endpoint.contract import Contract
from operator_endpoint.fake_world import InProcessTransport
from operator_endpoint.signing import sign, signed_headers, verify
from operator_endpoint.world_client import WorldClient

from .conftest import FAKE_MAP, MARKET, Harness

DAY = 86400.0


def _book(h, key="call:f1:day-3 10:00"):
    h.app.bridge.ledger.submit(key, "calendar", "book", {"prospect_id": "f1", "person_id": "ida",
                                                          "slot": "day-3 10:00", "reason": "test"}, "f1", "ida")
    return key


def _row(h, key):
    return h.app.db.one("SELECT * FROM ledger WHERE key=?", key)


def _calls(h, tool):
    return [c for c in h.world.calls if c["tool"] == tool]


class _Canned:
    """A transport that answers every tools/call with a fixed JSON-RPC result (initialize is answered normally)."""

    def __init__(self, result=None, raw=None):
        self.result, self.raw, self.session_id = result, raw, None

    def post(self, msg):
        if msg.get("method") == "initialize":
            return 200, "application/json", json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {}})
        if "id" not in msg:
            return 202, "", ""
        if self.raw is not None:
            return 200, "application/json", self.raw(msg) if callable(self.raw) else self.raw
        return 200, "application/json", json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": self.result})


def _tool(out):
    return {"content": [{"type": "text", "text": json.dumps(out)}], "structuredContent": out, "isError": False}


# --- M1: an answer must say it succeeded ---------------------------------------------------------------------------------
def test_m1_mail_answered_rejected_without_iserror_is_not_delivered(contacted):
    h = contacted
    h.app.bridge.client_factory = lambda url, tok: WorldClient(_Canned(_tool({"status": "rejected"})))
    h.app.bridge._client = None
    with pytest.raises(SendRefused):
        h.app.bridge.op.mail.send("k-rej", {"prospect_id": "f1", "person_id": "ida", "subject": "s", "body": "b"})


def test_m1_an_order_answered_accepted_false_as_text_or_missing_is_not_accepted(contacted):
    h = contacted
    args = {"order_id": "o-x", "kind": "new_product", "product_id": "delivery-harness", "client_name": "f4",
            "request_text": "pilot"}
    h.app.bridge.client_factory = lambda url, tok: WorldClient(_Canned(_tool({"accepted": "false"})))
    h.app.bridge._client = None
    assert h.app.bridge.op.harness.submit_order(args)["accepted"] is False
    h.app.bridge.client_factory = lambda url, tok: WorldClient(_Canned(_tool({"message": "?"})))
    h.app.bridge._client = None
    with pytest.raises(ServiceDown):
        h.app.bridge.op.harness.submit_order(args)


def test_m1_an_empty_answer_does_not_mark_a_ledger_call_done(contacted):
    h = contacted
    h.app.bridge.client_factory = lambda url, tok: WorldClient(_Canned(_tool({})))
    h.app.bridge._client = None
    key = _book(h)
    h.app.bridge.ledger.run_due()
    assert _row(h, key)["status"] != "done"


def test_m1_a_lookup_that_says_found_false_as_text_is_not_found(contacted):
    h = contacted
    h.app.bridge.client_factory = lambda url, tok: WorldClient(_Canned(_tool({"found": "false"})))
    h.app.bridge._client = None
    assert h.app.bridge.op.mail.lookup("k-none") is None


# --- M2: reconciliation is bounded and moves without virtual time -----------------------------------------------------------
def test_m2_a_lookup_that_keeps_failing_ends_dead_and_owner_told(contacted):
    h = contacted
    h.world.outages = {"calendar": [(0, 999, "slow")]}
    key = _book(h)
    h.app.bridge.ledger.run_due()                            # outcome unknown
    h.world.outages = {"calendar": [(0, 999, "503")]}         # and every lookup fails
    for _ in range(40):
        r = _row(h, key)
        if r["status"] not in ("pending", "sending"):
            break
        h.app.bridge.op.s.set_control("vnow", (r["next_attempt_at"] or h.app.bridge.op.s.now) + 1)
        h.app.bridge.ledger.run_due()
    r = _row(h, key)
    assert r["status"] == "dead" and r["outcome"] == "unknown"
    assert len(_calls(h, "fake_calendar_book")) == 1         # never re-sent blind
    assert h.app.db.one("SELECT key FROM handoffs WHERE key=?", key)


def test_m2_a_retry_falls_due_on_the_wall_clock_when_virtual_time_stops(contacted, monkeypatch):
    import operator_endpoint.adapters as ad
    h = contacted
    h.world.outages = {"calendar": [(0, 999, "503")]}
    key = _book(h)
    h.app.bridge.ledger.run_due()
    h.world.outages = {}
    n = len(_calls(h, "fake_calendar_book"))
    real = time.time
    monkeypatch.setattr(ad.time, "time", lambda: real() + 700)   # 700 wall seconds later, virtual time unchanged
    h.app.bridge.ledger.run_due()
    monkeypatch.setattr(ad.time, "time", real)
    assert len(_calls(h, "fake_calendar_book")) == n + 1 and _row(h, key)["status"] == "done"


# --- M3: an owner's decision is never dropped for want of a link -------------------------------------------------------------
def test_m3_a_decision_that_arrives_before_its_link_is_applied_once_linked(contacted):
    h = contacted
    h.reply("f2", "How much does the pilot cost?", event_id="r-m3")
    h.tick()
    ap = next(a for a in h.world.approvals.values() if a["status"] == "pending" and a["kind"] == "quote_price")
    local = h.app.db.local_for("approval", ap["id"])
    h.app.db.x("DELETE FROM links WHERE remote_id=?", ap["id"])          # the link is not written yet
    ap["status"] = "approved"
    h.event("approval.decided", {"approval_id": ap["id"], "decision": "approved", "note": ""}, event_id="d-m3")
    h.app.db.link("approval", local, ap["id"])
    h.tick()
    assert h.app.bridge.op.s.one("SELECT status FROM approvals WHERE id=?", local)["status"] == "approved"


def test_m3_done_and_link_are_written_together(contacted):
    h = contacted
    h.reply("f2", "How much does the pilot cost?", event_id="r-m3b", process=False)
    real = h.app.bridge.mirror.link_approval

    def crash(row, res):
        if row["service"] == "approvals":
            raise SystemExit("the process died before the link was written")
        return real(row, res)
    h.app.bridge.mirror.link_approval = crash
    with pytest.raises(SystemExit):
        h.app.process_pending()
    rows = h.app.db.q("SELECT key, status FROM ledger WHERE service='approvals'")
    linked = {r["local_id"] for r in h.app.db.q("SELECT local_id FROM links")}
    assert all(r["status"] != "done" or r["key"][5:] in linked for r in rows)


# --- M4: an older pipeline stage never overwrites a newer one ---------------------------------------------------------------
def test_m4_an_older_stage_retried_after_a_newer_one_is_superseded(contacted):
    h = contacted
    led = h.app.bridge.ledger
    h.world.outages = {"pipeline": [(0, 999, "503")]}
    led.submit("pipe:f1:90", "pipeline", "update", {"prospect_id": "f1", "stage": "in_conversation", "reason": ""}, "f1")
    led.run_due()                                             # fails, backs off
    h.world.outages = {}
    led.submit("pipe:f1:91", "pipeline", "update", {"prospect_id": "f1", "stage": "call_booked", "reason": ""}, "f1")
    led.attempt(_row(h, "pipe:f1:91"))                        # the newer stage goes through first
    h.app.bridge.op.s.set_control("vnow", h.app.bridge.op.s.now + DAY)
    led.run_due()
    assert [p["stage"] for p in h.world.pipeline if p["prospect_id"] == "f1"][-1] == "call_booked"


# --- M5: JSON-RPC ------------------------------------------------------------------------------------------------------------
def test_m5_a_notification_never_gets_an_answer_even_with_odd_params(h):
    code, body = h.post({"jsonrpc": "2.0", "method": "notifications/initialized", "params": "x"})
    assert code == 202 and body is None


def test_m5_id_null_is_an_invalid_request_not_a_notification(h):
    code, body = h.post({"jsonrpc": "2.0", "id": None, "method": "ping"})
    assert code == 200 and body["error"]["code"] == -32600 and body["id"] is None


def test_m5_params_must_be_an_object_and_jsonrpc_must_be_2_0(h):
    _, body = h.post({"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": []})
    assert body["error"]["code"] == -32602
    _, body = h.post({"id": 4, "method": "ping"})
    assert body["error"]["code"] == -32600


def test_m5_a_replayed_batch_keeps_each_answer_at_its_position(h):
    _, b1 = h.post(["junk", {"jsonrpc": "2.0", "id": 5, "method": "ping"}], wid="msg_batch")
    _, b2 = h.post(["junk", {"jsonrpc": "2.0", "id": 7, "method": "ping"}], wid="msg_batch")
    assert [r["id"] for r in b1] == [None, 5] and [r["id"] for r in b2] == [None, 7]


# --- M6: stateless HTTP ----------------------------------------------------------------------------------------------------
def test_m6_get_on_mcp_is_405_and_no_session_id_is_issued(tmp_path):
    from operator_endpoint.server import make_handler, _Server
    h = Harness(tmp_path)
    srv = _Server(("127.0.0.1", 0), make_handler(h.app))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base + "/mcp", timeout=5)
        assert e.value.code == 405 and e.value.headers.get("Allow") == "POST"
        raw = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode()
        req = urllib.request.Request(base + "/mcp", data=raw, method="POST", headers=signed_headers(h.secret, "m1", raw))
        with urllib.request.urlopen(req, timeout=5) as r:
            assert r.status == 200 and r.headers.get("Mcp-Session-Id") is None
    finally:
        srv.shutdown()
        srv.server_close()
        h.close()


# --- M7: unexpected shapes are controlled failures ------------------------------------------------------------------------
def test_m7_the_world_answering_an_array_or_another_id_or_null_content_is_an_outage_not_a_crash():
    for raw in ('[{"jsonrpc": "2.0", "id": 2, "result": {}}]',
                lambda m: json.dumps({"jsonrpc": "2.0", "id": m["id"] + 100, "result": _tool({"ok": True})})):
        with pytest.raises(ServiceDown):
            WorldClient(_Canned(raw=raw)).call("x", {})
    out = WorldClient(_Canned({"content": None, "isError": False})).call("x", {})
    assert out == {}


def test_m7_a_webhook_that_is_not_an_object_or_has_bad_people_is_refused_not_acked(h):
    h.start()
    for env in ([1, 2], {"type": "prospect.created", "id": "w-bad", "data": {"company": {"id": "zz"}, "people": 5}}):
        raw = json.dumps(env).encode()
        code, _ = h.app.handle_post("/webhook/world", signed_headers(h.secret, f"msg_{id(env)}", raw), raw)
        assert code == 400
    assert not h.app.db.one("SELECT event_key FROM inbox WHERE event_key LIKE '%w-bad%'")


# --- M8: pushed pilot states -------------------------------------------------------------------------------------------------
def _two_pilots(h):
    op = h.app.bridge.op
    op.s.x("INSERT INTO orders(order_id,prospect_id,product_id,state,stage,updated_at) VALUES(?,?,?,?,?,?)",
           "pilot-f4", "f4", "delivery-harness", "building", "building", op.s.now)
    op.s.upsert_pipe("f4", stage="pilot_ordered", product_id="delivery-harness")
    op.s.upsert_pipe("f2", stage="pilot_signed", product_id="delivery-harness")
    return op


def test_m8_a_pushed_live_wakes_the_pilot_waiting_for_capacity(contacted):
    h = contacted
    op = _two_pilots(h)
    h.event("order.status", {"order_id": "pilot-f4", "state": "live", "stage": "live"}, event_id="o-live")
    assert op.s.one("SELECT id FROM events WHERE id LIKE 'pilot_signed:f2:after:%'")


def test_m8_a_late_building_after_live_is_refused(contacted):
    h = contacted
    op = _two_pilots(h)
    h.event("order.status", {"order_id": "pilot-f4", "state": "live", "stage": "live"}, event_id="o-live2")
    h.event("order.status", {"order_id": "pilot-f4", "state": "building", "stage": "building"}, event_id="o-late")
    assert op.s.one("SELECT state FROM orders WHERE order_id='pilot-f4'")["state"] == "live"


# --- M9: one process per data dir; drain before close ------------------------------------------------------------------------
def test_m9_a_second_endpoint_on_the_same_data_dir_is_refused(tmp_path):
    h = Harness(tmp_path)
    with pytest.raises(Exception) as e:
        Harness(tmp_path)
    assert "another endpoint process" in str(e.value)
    h.close()


def test_m9_close_waits_for_the_call_in_flight(tmp_path):
    """Needs a call longer than the old 10 s join to fail on the old code (about 11 s)."""
    from operator_endpoint.server import Endpoint
    h = Harness(tmp_path)
    h.start()
    h.close()
    errors = []

    class Slow(InProcessTransport):
        def post(self, msg):
            if msg.get("method") == "tools/call" and (msg.get("params") or {}).get("name") == "fake_calendar_book":
                time.sleep(11)
            return super().post(msg)
    app = Endpoint(h.cfg, contract=Contract.load(FAKE_MAP), worker=True,
                   client_factory=lambda url, tok: WorldClient(Slow(h.world)))
    app.bridge.ledger.submit("call:f1:slow", "calendar", "book", {"prospect_id": "f1", "person_id": "ida",
                                                                   "slot": "s", "reason": ""}, "f1", "ida")
    app.cfg.tick_s = 0
    real_after = app.bridge.after

    def after():
        try:
            return real_after()
        except Exception as e:  # noqa: BLE001
            errors.append(repr(e))
            raise
    app.bridge.after = after
    h.app = app
    h.event("tick", {}, event_id="tick-m9", process=False)      # the worker takes it: after() runs the ledger
    time.sleep(0.8)                                            # the worker is inside the 11 s call
    app.close()
    assert not errors, errors                                  # nothing was closed under the worker
    assert not app.worker.is_alive()


# --- L1: signing --------------------------------------------------------------------------------------------------------
def test_l1_a_malformed_or_empty_whsec_secret_is_refused():
    raw = b"{}"
    for bad in ("whsec_!!!not-base64!!!", "whsec_"):
        ts = str(int(time.time()))
        mac = hmac.new(bad.encode(), f"m.{ts}.".encode() + raw, "sha256").digest()     # the literal-string key
        hd = {"webhook-id": "m", "webhook-timestamp": ts, "webhook-signature": "v1," + base64.b64encode(mac).decode()}
        ok, why = verify(hd, raw, bad)
        assert not ok and "secret" in why


def test_l1_every_signature_header_field_is_read():
    from .conftest import new_secret
    s = new_secret()
    raw = b'{"a":1}'
    good = signed_headers(s, "m", raw)
    msg = email.message.Message()
    msg["webhook-id"] = "m"
    msg["webhook-timestamp"] = good["webhook-timestamp"]
    msg["webhook-signature"] = "v1,AAAA"
    msg["webhook-signature"] = good["webhook-signature"]
    assert verify(msg, raw, s)[0]


def test_l1_a_huge_timestamp_is_refused_without_an_exception():
    from .conftest import new_secret
    s = new_secret()
    hd = signed_headers(s, "m", b"{}")
    hd["webhook-timestamp"] = "9" * 400
    assert verify(hd, b"{}", s) == (False, "bad signature timestamp")


# --- Friday's model default (coordinator addendum) ---------------------------------------------------------------------
def test_model_default_is_real_claude_and_tests_use_scripted(tmp_path):
    from operator_endpoint.config import Config
    assert Config.from_env({"OPERATOR_SECRET": "x"}).model == "claude"
    h = Harness(tmp_path)
    assert h.cfg.model == "scripted" and h.app.bridge.model.__class__.__name__ == "Scripted"
    h.close()


def test_a_slow_model_never_delays_an_acknowledgement(tmp_path):
    """A guard, not a fix: the old code also acknowledged before the worker ran. Kept so it stays true."""
    from opagent.model import Scripted
    from operator_endpoint.server import Endpoint

    class SlowModel(Scripted):
        def complete(self, *a, **k):
            time.sleep(2)
            return super().complete(*a, **k)
    h = Harness(tmp_path)
    h.close()
    app = Endpoint(h.cfg, contract=Contract.load(FAKE_MAP), worker=True, model=SlowModel(),
                   client_factory=lambda url, tok: WorldClient(InProcessTransport(h.world)))
    h.app = app
    try:
        h.event("run.started", {"run_id": "t-run"}, event_id="run", process=False)
        worst = 0.0
        for p in MARKET:
            t0 = time.time()
            code, _ = h.event("prospect.created", {"company": p["company"], "people": p["people"]},
                              event_id=f"prospect-{p['company']['id']}", process=False)
            worst = max(worst, time.time() - t0)
            assert code == 200
        assert worst < 1.0, worst                               # the worker is busy with 2 s model calls meanwhile
    finally:
        app.close()


def test_model_failures_retry_then_hand_off_and_the_cap_holds_across_restarts(tmp_path):
    from opagent.model import ModelResult
    from operator_endpoint.model_gate import EndpointModel, ModelRetryLater
    h = Harness(tmp_path)
    told = []

    class Broken:
        provider = "broken"

        def complete(self, *a, **k):
            return ModelResult({"summary": "x", "actions": []}, "broken", "m", error="CLI timed out")
    m = EndpointModel(Broken(), h.app.db, max_calls=5, handoff=lambda pid, key, reason: told.append(key))
    facts = {"agent": "research", "prospect_id": "f1", "event_kind": "new_prospect"}
    for _ in range(2):
        with pytest.raises(ModelRetryLater):
            m.complete("m", "s", "p", facts)
    r = m.complete("m", "s", "p", facts)
    assert r.error and r.final and told == []                   # B21: final, so the executor hands this team over (once)
    week = {"agent": "lead", "prospect_id": None, "event_kind": "week_end"}
    m.max_calls = 9
    for _ in range(2):
        with pytest.raises(ModelRetryLater):
            m.complete("m", "s", "p", week)
    assert m.complete("m", "s", "p", week).final and len(told) == 1   # about no team: this wrapper tells the owner
    h.app.db.set("model_calls", 3)
    m2 = EndpointModel(Broken(), h.app.db, max_calls=5, handoff=lambda pid, key, reason: told.append(key))
    with pytest.raises(ModelRetryLater):
        m2.complete("m", "s", "p", facts)
    with pytest.raises(ModelRetryLater):
        m2.complete("m", "s", "p", facts)
    r = m2.complete("m", "s", "p", facts)                       # the 6th call: past the cap of 5, no call made
    assert "cap" in r.error and "model:cap" in told
    h.close()
