"""contract.py and contract_map.yaml: placeholders are visible, both directions are mapping-only."""
import copy

import pytest
import yaml

from operator_endpoint.contract import Contract, ContractError, get_path

from .conftest import FAKE_MAP, REAL_MAP, Harness


def test_real_map_loads_and_lists_its_placeholders():
    c = Contract.load(REAL_MAP)
    left = c.unresolved()
    assert len(left) > 10 and all("TODO-CONTRACT" in x for x in left)


def test_fake_map_is_fully_filled():
    assert Contract.load(FAKE_MAP).unresolved() == []


def test_real_and_fake_map_cover_the_same_concepts_and_services():
    real, fake = Contract.load(REAL_MAP), Contract.load(FAKE_MAP)
    assert {v["concept"] for v in fake.events.values()} <= {v["concept"] for k, v in real.events.items() if k != "guess"} | {"run_start"}      # a real run starts with a tool
    for svc in ("mail", "pipeline", "calendar", "approvals", "delivery"):
        for op in fake.outbound.get(svc, {}):
            assert real.has(svc, op), f"{svc}.{op} missing in the real map"


def test_bad_map_is_refused():
    data = yaml.safe_load(FAKE_MAP.read_text(encoding="utf-8"))
    bad = copy.deepcopy(data)
    bad["inbound"]["events"]["tick"]["concept"] = "teleport"
    with pytest.raises(ContractError):
        Contract(bad)
    bad = copy.deepcopy(data)
    bad["outbound"]["mail"]["send"]["args"]["to"] = "nonsense_field"
    with pytest.raises(ContractError):
        Contract(bad)


def test_paths_alternatives_and_constants():
    assert get_path({"a": {"b": [{"c": 5}]}}, "a.b.0.c") == 5
    assert get_path({"x": 1}, ["y", "x"]) == 1
    data = yaml.safe_load(FAKE_MAP.read_text(encoding="utf-8"))
    data["outbound"]["mail"]["send"]["args"] = {"message.to": "to", "message.text": "body", "channel": "=email"}
    tool, args = Contract(data).build_call("mail", "send", {"to": "a@b.example", "body": "hi"})
    assert tool == "fake_mail_send" and args == {"message": {"to": "a@b.example", "text": "hi"}, "channel": "email"}


def test_envelope_and_webhook_normalisation():
    c = Contract.load(FAKE_MAP)
    ev = c.normalize_tool_call(c.inbound_tool("fake_deliver"),
                               {"type": "mail.received", "event_id": "e1", "data": {"from": "x@y.example", "body": "hi"}})
    assert (ev.concept, ev.event_id, ev.fields["from_address"], ev.fields["body"]) == ("reply_received", "e1", "x@y.example", "hi")
    ev = c.normalize_webhook("world", {"type": "order.status", "id": "w9", "data": {"order_id": "o1", "state": "live"}}, "msg")
    assert (ev.concept, ev.event_id, ev.fields["state"]) == ("pilot_status", "w9", "live")
    ev = c.normalize_tool_call(c.inbound_tool("fake_deliver"), {"type": "something.new", "event_id": "e2", "data": {}})
    assert ev.concept == "ignore"


def test_one_tool_per_event_contract_needs_only_a_map_edit(tmp_path):
    """If the contract turns out to give each event its own tool (on_reply, on_tick, ...), the map says so and the
    same endpoint code handles it."""
    data = yaml.safe_load(FAKE_MAP.read_text(encoding="utf-8"))
    data["inbound"]["tools"] += [
        {"name": "on_prospect", "mode": "concept", "concept": "new_prospect", "event": "prospect.created",
         "id": "company.id"},
        {"name": "on_tick", "mode": "concept", "concept": "heartbeat", "event": "tick", "id": "virtual_now"},
        {"name": "on_reply", "mode": "concept", "concept": "reply_received", "event": "mail.received", "id": "message_id"},
    ]
    hh = Harness(tmp_path, contract=Contract(data))
    from .conftest import MARKET, iso
    p = MARKET[0]
    hh.post(hh.rpc_msg("on_prospect", {"company": p["company"], "people": p["people"], "virtual_now": iso(0)}))
    for i in range(1, 5):
        hh.world.vday = i * 0.25
        hh.post(hh.rpc_msg("on_tick", {"virtual_now": iso(i * 0.25)}))
        hh.approve_all()
    assert [m["to"] for m in hh.world.mail] == [p["people"][0]["email"]]
    hh.post(hh.rpc_msg("on_reply", {"message_id": "m1", "from": p["people"][0]["email"], "body": "Thanks, noted."}))
    assert hh.app.bridge.op.s.one("SELECT COUNT(*) n FROM events WHERE kind='reply_received'")["n"] == 1
    hh.close()


def test_decision_words_and_stage_names():
    c = Contract.load(REAL_MAP)
    assert c.decision("Approve") == "approved" and c.decision("declined") == "rejected" and c.decision("pending") is None
    assert c.stage("call_booked") == "call_booked" and c.stage("not_a_stage") is None
