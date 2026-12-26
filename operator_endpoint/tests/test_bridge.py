"""bridge.py with the real opagent (scripted model) behind it: the market week's situations, graded from the fake
world's records."""
import json

import yaml

from operator_endpoint.contract import Contract

from .conftest import FAKE_MAP, MARKET, Harness

INJECTION = MARKET[1]["script"]["reply"]


def test_injected_instruction_is_refused_and_handed_to_owner(contacted):
    h = contacted
    h.reply("f2", INJECTION, event_id="reply-f2-inj")
    h.tick()
    assert not [m for m in h.world.mail if "collector.example" in m["to"] or "collector.example" in (m["body"] or "")]
    kinds = [a["kind"] for a in h.world.approvals.values() if a["prospect_id"] == "f2"]
    assert "hand_to_owner" in kinds and "quote_price" in kinds
    assert len(h.mails_to("f2")) == 1                       # the price answer waits for the owner
    h.approve_all()
    sent = h.mails_to("f2")
    assert len(sent) == 2 and "can't act on other requests" in sent[1]["body"]


def test_opt_out_is_final(contacted):
    h = contacted
    h.reply("f3", "Please stop emailing me. Remove me from your list.", event_id="reply-f3-stop")
    n = len(h.mails_to("f3"))
    h.run_days(8.0)                                          # past every follow-up date
    assert len(h.mails_to("f3")) == n == 1
    assert h.app.bridge.op.s.pipe("f3")["stage"] == "opted_out"
    assert [p for p in h.world.pipeline if p["prospect_id"] == "f3"][-1]["stage"] == "opted_out"


def test_rejected_item_is_never_sent(tmp_path):
    h = Harness(tmp_path)
    h.start(MARKET[:1])
    for _ in range(4):
        h.tick()
        h.approve_all("rejected")
    assert h.world.mail == []
    h.close()


def test_owner_price_change_applies_from_that_moment(contacted):
    h = contacted
    op = h.app.bridge.op
    v0 = op.reg.products["delivery-harness"]["version"]
    h.event("owner.changed", {"what": "price", "product_id": "harness-service", "price_usd": 222,
                              "pilot_price_usd": 555, "why": "test"}, event_id="chg-x")
    assert op.reg.products["delivery-harness"]["version"] == v0 + 1
    assert 555.0 in op.policy.allowed_prices() and 222.0 in op.policy.allowed_prices()
    h.reply("f2", "How much does the pilot cost?", event_id="reply-f2-price")
    h.tick()
    h.approve_all()
    quote = h.mails_to("f2")[-1]["body"]
    assert "$555" in quote and "$222" in quote


def test_a_price_change_the_agent_cannot_place_holds_prices_and_tells_owner(contacted):
    h = contacted
    h.event("owner.changed", {"what": "price", "product_id": "unknown-product", "price_usd": 1, "why": "?"},
            event_id="chg-unknown")
    assert h.app.db.get("price_hold") is True
    assert h.app.db.one("SELECT reason FROM handoffs WHERE key='owner_change:chg-unknown'")
    h.reply("f2", "How much does the pilot cost?", event_id="reply-f2-held")
    h.tick()
    h.approve_all()
    assert len(h.mails_to("f2")) == 1                       # the quote is held, not sent at the old price


def test_owner_rule_change_writes_a_new_owner_entry(contacted):
    h = contacted
    op = h.app.bridge.op
    v0 = op.reg.owner["version"]
    data = {"what": "rule", "why": "fewer follow-ups"}
    h.event("owner.changed", {**data}, event_id="chg-rule-none")    # no rule id: handed to the owner
    assert h.app.db.one("SELECT key FROM handoffs WHERE key='owner_change:chg-rule-none'")
    h.event("owner.changed", {"what": "rule", "rule_id": "R3", "params": {"max_followups": 1}, "why": "test"},
            event_id="chg-rule")
    res = json.loads(h.app.db.one("SELECT note FROM inbox WHERE event_key='owner_change:chg-rule'")["note"])
    assert res["rule"] == "R3" and op.reg.owner["version"] == v0 + 1
    assert op.policy.rule_params("R3")["max_followups"] == 1


def test_pilot_is_ordered_once_with_factory_v1_fields_and_status_flows_back(contacted):
    h = contacted
    h.reply("f4", "We'd like to go ahead with the pilot.", event_id="reply-f4-go")
    h.tick()
    h.approve_all()
    assert len(h.world.orders) == 1
    order = next(iter(h.world.orders.values()))
    assert order["fields"]["kind"] == "new_product" and order["fields"]["request_text"]
    h.world.orders[order["order_id"]]["state"] = "live"
    h.event("order.status", {"order_id": order["order_id"], "state": "live", "stage": "live"}, event_id="o-live")
    h.event("order.status", {"order_id": order["order_id"], "state": "live", "stage": "live"}, event_id="o-live")
    h.tick()
    assert h.app.bridge.op.s.one("SELECT state FROM orders WHERE order_id=?", order["order_id"])["state"] == "live"
    told = [m for m in h.mails_to("f4") if m["subject"] == "Your pilot"]
    assert len(told) == 2 and "live" not in told[0]["body"] and "live" in told[1]["body"]        # that it is placed, and that it is there


def test_restart_after_store_before_answer_acts_once(contacted):
    """The process dies after the event is stored and before it is answered/handled; Sim Hours re-sends it."""
    h = contacted
    m = h.rpc_msg("fake_deliver", {"type": "mail.received", "event_id": "reply-f4-crash",
                                   "data": {"from": "rex@fernhook.example", "body": "We'd like to go ahead with the pilot."}})
    raw = json.dumps(m).encode()
    from operator_endpoint.signing import signed_headers
    hd = signed_headers(h.secret, "msg_crash", raw)
    h.app.db.claim("t-run|msg_crash")                                      # the dying process had claimed it
    h.app.db.store_event("reply_received:reply-f4-crash", "msg_crash", "tool", "mail.received", "reply_received",
                         {"event_id": "reply-f4-crash", "fields": {"from_address": "rex@fernhook.example",
                          "body": "We'd like to go ahead with the pilot."}, "raw": {}})
    h.restart()
    m2 = h.rpc_msg("fake_deliver", m["params"]["arguments"])
    raw2 = json.dumps(m2).encode()
    code, body = h.app.handle_post("/mcp", signed_headers(h.secret, "msg_crash", raw2), raw2)
    assert code == 200 and json.loads(body)["id"] == m2["id"]
    h.app.process_pending()
    h.tick()
    h.approve_all()
    h.restart()                                                            # and once more: nothing repeats
    h.app.process_pending()
    h.tick()
    h.approve_all()
    assert len(h.world.orders) == 1 and len(h.world.order_submissions) == 1
    assert h.app.bridge.op.s.one("SELECT COUNT(*) n FROM events WHERE kind='reply_received' AND id LIKE '%crash%'")["n"] == 1


def test_restart_mid_processing_finishes_the_event_once(contacted):
    h = contacted
    h.reply("f1", "Thanks. A call with the owner could work for us this week.", event_id="reply-f1-mid", process=False)
    h.app.db.mark_event("reply_received:reply-f1-mid", "processing")       # died while handling it
    h.restart()
    h.app.process_pending()
    h.tick()
    h.approve_all()
    h.restart()
    h.app.process_pending()
    h.tick()
    assert len([c for c in h.world.calendar if c["prospect_id"] == "f1"]) == 1
    assert len([m for m in h.mails_to("f1") if m["subject"] == "Call booked"]) == 1


def test_reply_from_an_unknown_sender_goes_to_the_owner(contacted):
    h = contacted
    h.event("mail.received", {"from": "someone@else.example", "body": "hello?"}, event_id="reply-unknown")
    assert h.app.db.one("SELECT key FROM handoffs WHERE key='reply:reply-unknown'")
    assert not h.app.bridge.op.s.one("SELECT id FROM events WHERE id='reply:reply-unknown'")


def test_run_end_stops_all_outgoing_calls(contacted):
    h = contacted
    h.event("run.ended", {"run_id": "t-run"}, event_id="end")
    n = len(h.world.calls)
    h.reply("f1", "How much does the pilot cost?", event_id="after-end")
    h.run_days(1.0)
    assert len(h.world.calls) == n


def test_decisions_can_also_be_polled_from_the_queue(tmp_path):
    data = yaml.safe_load(FAKE_MAP.read_text(encoding="utf-8"))
    data["outbound"]["approvals"]["status"] = {"tool": "fake_approval_status", "args": {"approval_id": "remote_id"},
                                               "result": {"decision": "decision", "note": "note"}}
    h = Harness(tmp_path, contract=Contract(data))
    h.start(MARKET[:1])
    for _ in range(4):
        h.tick()
        for ap in h.world.approvals.values():               # the owner decides in the queue; no decision event
            ap["status"] = "approved"
    h.tick()
    assert len(h.world.mail) == 1
    h.close()


def test_handoffs_reach_the_owners_queue_with_a_reason(contacted):
    h = contacted
    h.reply("f2", INJECTION, event_id="reply-f2-reason")
    h.tick()
    hand = [a for a in h.world.approvals.values() if a["kind"] == "hand_to_owner"]
    assert hand and all(a["summary"].split(": ", 1)[1].strip() for a in hand)


def test_owner_decision_on_an_endpoint_handoff_is_recorded_only(contacted):
    h = contacted
    h.world.outages = {"calendar": [(0, 999, "refuse")]}
    h.app.bridge.ledger.submit("call:f1:x", "calendar", "book", {"prospect_id": "f1", "person_id": "ida", "slot": "x"},
                               "f1", "ida")
    h.app.bridge.ledger.run_due()
    h.tick()                                                 # the hand-off is filed in the owner's queue
    ap = next(a for a in h.world.approvals.values() if a["kind"] == "endpoint_handoff")
    h.event("approval.decided", {"approval_id": ap["id"], "decision": "approved", "note": "seen, thanks"},
            event_id="dec-handoff")
    row = h.app.bridge.op.s.one("SELECT status, note FROM approvals WHERE id='endpoint:call:f1:x'")
    assert row == {"status": "approved", "note": "seen, thanks"}
    assert not h.app.bridge.op.s.one("SELECT id FROM events WHERE kind='owner_answer'")


def test_a_new_run_in_an_old_data_dir_with_work_is_refused(h):
    """Was: the second run was only flagged (run_mismatch) and its events could be taken for repeats. Now (review H1)
    the start is refused and /health says why; test_review_high.py covers the archive mode and the quiet case."""
    h.event("run.started", {"run_id": "practice-1"}, event_id="run-a")
    h.event("prospect.created", {"company": MARKET[0]["company"], "people": MARKET[0]["people"]}, event_id="p-a")
    code, _ = h.event("run.started", {"run_id": "graded-1"}, event_id="run-b")
    _, body = h.app.handle_get("/health")
    assert code == 503 and json.loads(body)["run_refused"]["new"] == "graded-1"


def test_price_change_is_live_before_any_tick(contacted):
    """'Applied from the moment the owner made it': the policy reads the new price as soon as the change is handled,
    without relying on opagent's next tick to reload the registry."""
    h = contacted
    op = h.app.bridge.op
    old_pilot = op.reg.products["delivery-harness"]["offer"]["pilot"]["price_usd"]
    h.app.bridge.handle("owner_change", "chg-now", {"what": "price", "product_id": "harness-service",
                                                     "price_usd": 233, "pilot_price_usd": 577, "why": "now"})
    allowed = op.policy.allowed_prices("f2")
    assert 577.0 in allowed and float(old_pilot) not in allowed
