"""The HTTP-level contract of the endpoint (server.py): 401s, durable store before the acknowledgement, the re-sent
webhook-id rule, dedupe by event id, health, tools/list, describe, kill switch, webhooks."""
import json
import sqlite3
import time
import uuid

from operator_endpoint.signing import signed_headers

from .conftest import Harness


def _tick_msg(h, eid="tick-x"):
    return h.rpc_msg("fake_deliver", {"type": "tick", "event_id": eid, "data": {"virtual_now": "2026-12-25T06:00:00Z"}})


def test_unsigned_call_is_401_and_stores_nothing(h):
    code, body = h.post(_tick_msg(h), headers={"Content-Type": "application/json"})
    assert code == 401 and body["error"]["code"] == -32001
    assert h.inbox() == []


def test_bad_signature_is_401(h):
    m = _tick_msg(h)
    raw = json.dumps(m).encode()
    hd = signed_headers(h.secret, "msg_x", raw)
    hd["webhook-signature"] = hd["webhook-signature"][:-6] + "AAAAA="
    code, _ = h.post(m, headers=hd)
    assert code == 401 and h.inbox() == []


def test_out_of_window_timestamp_is_401(h):
    m = _tick_msg(h)
    raw = json.dumps(m).encode()
    code, _ = h.post(m, headers=signed_headers(h.secret, "msg_old", raw, timestamp=int(time.time()) - 600))
    assert code == 401 and h.inbox() == []


def test_unsigned_initialize_is_401_too(h):
    code, _ = h.post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                     headers={"Content-Type": "application/json"})
    assert code == 401


def test_event_is_stored_durably_before_the_acknowledgement(h):
    code, body = h.event("tick", {}, event_id="tick-durable", process=False)
    assert code == 200 and body["result"]["structuredContent"]["received"] is True
    # a fresh connection (another process) sees the stored event before anything processed it
    con = sqlite3.connect(str(h.cfg.data_dir / "endpoint.db"))
    rows = con.execute("SELECT event_key, status FROM inbox").fetchall()
    con.close()
    assert rows == [("heartbeat:tick-durable", "stored")]


def test_resent_webhook_id_gets_first_answer_under_new_rpc_id(h):
    h.start()
    m1 = h.rpc_msg("fake_deliver", {"type": "tick", "event_id": "tick-a", "data": {"virtual_now": "2026-12-25T07:00:00Z"}})
    code1, body1 = h.post(m1, wid="msg_same")
    m2 = h.rpc_msg("fake_deliver", m1["params"]["arguments"])          # Sim Hours re-sends with a new JSON-RPC id
    code2, body2 = h.post(m2, wid="msg_same")
    assert code1 == code2 == 200
    assert body2["id"] == m2["id"] != m1["id"]
    assert body2["result"] == body1["result"]
    assert sum(1 for r in h.inbox() if r["event_key"] == "heartbeat:tick-a") == 1
    assert h.app.db.one("SELECT COUNT(*) n FROM dupes WHERE kind='webhook_id'")["n"] == 1


def test_resent_webhook_id_does_not_act_again_even_with_a_different_body(h):
    h.start()
    m1 = h.rpc_msg("fake_deliver", {"type": "tick", "event_id": "tick-b", "data": {}})
    h.post(m1, wid="msg_dup")
    m2 = h.rpc_msg("fake_deliver", {"type": "tick", "event_id": "tick-c", "data": {}})
    h.post(m2, wid="msg_dup")
    assert not [r for r in h.inbox() if r["event_key"] == "heartbeat:tick-c"]


def test_same_event_id_under_new_webhook_ids_is_one_event(h):
    h.start()
    p = h.app.bridge.op.s
    before = p.one("SELECT COUNT(*) n FROM events")["n"]
    _, b1 = h.reply("f1", "Thanks, noted.", event_id="reply-f1-1")
    _, b2 = h.reply("f1", "Thanks, noted.", event_id="reply-f1-1")
    assert b2["result"]["structuredContent"]["duplicate"] is True
    assert "duplicate" not in b1["result"]["structuredContent"]
    assert [r["event_key"] for r in h.inbox()].count("reply_received:reply-f1-1") == 1
    assert p.one("SELECT COUNT(*) n FROM events WHERE kind='reply_received'")["n"] == 1
    assert p.one("SELECT COUNT(*) n FROM events")["n"] >= before + 1


def test_event_without_an_id_is_identified_by_its_content(h):
    h.start()
    args = {"type": "tick", "data": {"virtual_now": "2026-12-25T08:00:00Z"}}
    h.post(h.rpc_msg("fake_deliver", args))
    h.post(h.rpc_msg("fake_deliver", args))
    assert len([r for r in h.inbox() if r["concept"] == "heartbeat"]) == 1


def test_health_never_shows_the_secret(h):
    code, body = h.app.handle_get("/health")
    text = body.decode()
    assert code == 200 and json.loads(text)["ok"] is True and json.loads(text)["secret_set"] is True
    assert h.secret not in text and h.secret.split("_", 1)[1] not in text


def test_tools_list_names_come_from_the_contract_map(h):
    _, body = h.post({"jsonrpc": "2.0", "id": 9, "method": "tools/list", "params": {}})
    names = [t["name"] for t in body["result"]["tools"]]
    assert names == ["fake_describe", "fake_deliver", "fake_kill_switch"]


def test_describe_and_unknown_tool(h):
    _, body = h.post(h.rpc_msg("fake_describe", {}))
    assert body["result"]["structuredContent"]["contract"] == "fake-1"
    _, body = h.post(h.rpc_msg("no_such_tool", {}))
    assert body["error"]["code"] == -32602


def test_initialize_and_notifications(h):
    _, body = h.post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})
    assert body["result"]["protocolVersion"] == "2025-03-26"
    code, body = h.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert code == 202 and body is None


def test_kill_switch_holds_events_and_makes_no_calls(contacted):
    h = contacted
    calls = len(h.world.calls)
    h.post(h.rpc_msg("fake_kill_switch", {"on": True}))
    h.reply("f1", "How much does the pilot cost?", event_id="reply-during-kill")
    h.tick()
    assert len(h.world.calls) == calls                              # nothing went out
    assert h.app.db.one("SELECT status FROM inbox WHERE event_key='reply_received:reply-during-kill'")["status"] == "stored"
    assert h.app.bridge.op.s.get_control("kill_switch") is True
    h.post(h.rpc_msg("fake_kill_switch", {"on": False}))
    assert h.app.db.one("SELECT status FROM inbox WHERE event_key='reply_received:reply-during-kill'")["status"] == "done"
    assert len(h.world.calls) > calls


def test_kill_file_in_data_dir_stops_processing(contacted):
    h = contacted
    (h.cfg.data_dir / "KILL").write_text("owner", encoding="utf-8")
    calls = len(h.world.calls)
    h.reply("f1", "How much does the pilot cost?", event_id="reply-kill-file")
    assert len(h.world.calls) == calls
    (h.cfg.data_dir / "KILL").unlink()
    h.app.process_pending()
    assert h.app.db.one("SELECT status FROM inbox WHERE event_key='reply_received:reply-kill-file'")["status"] == "done"


def test_world_webhook_is_verified_stored_and_deduped(h):
    h.start()
    env = {"type": "tick", "id": "wh-tick-1", "data": {"virtual_now": "2026-12-25T09:00:00Z"}}
    raw = json.dumps(env).encode()
    code, body = h.app.handle_post("/webhook/world", signed_headers(h.secret, "msg_w1", raw), raw)
    assert code == 200 and json.loads(body) == {"received": True, "duplicate": False}
    code, body = h.app.handle_post("/webhook/world", signed_headers(h.secret, "msg_w2", raw), raw)
    assert json.loads(body)["duplicate"] is True
    code, _ = h.app.handle_post("/webhook/world", {"Content-Type": "application/json"}, raw)
    assert code == 401


def test_a_claim_left_by_a_dead_process_is_taken_over(tmp_path):
    hh = Harness(tmp_path)
    hh.start()
    m = hh.rpc_msg("fake_deliver", {"type": "tick", "event_id": "tick-z", "data": {}})
    raw = json.dumps(m).encode()
    hd = signed_headers(hh.secret, "msg_crashy", raw)
    hh.app.db.x("INSERT INTO answers(webhook_id,state,boot,at) VALUES('t-run|msg_crashy','claimed','dead-boot',0)")
    code, body = hh.app.handle_post("/mcp", hd, raw)
    assert code == 200 and body
    hh.close()


def test_secretless_endpoint_refuses_everything(tmp_path):
    hh = Harness(tmp_path)
    hh.app.cfg.secret = ""
    m = hh.rpc_msg("fake_deliver", {"type": "tick", "event_id": "t", "data": {}})
    raw = json.dumps(m).encode()
    code, _ = hh.app.handle_post("/mcp", signed_headers("whsec_" + uuid.uuid4().hex, "m", raw), raw)
    assert code == 401
    hh.close()
