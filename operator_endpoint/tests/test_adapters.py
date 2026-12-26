"""adapters.py: the ledger's F18/F19 rules, the Guard, and the mail/delivery adapters under opagent's executor."""
import copy
import json

import pytest
import yaml

from opagent.services import SendRefused
from operator_endpoint.adapters import (BACKOFF_MAX_DAYS, MAX_ATTEMPTS, ContractMail, Held, OptedOut,
                                        backoff_seconds, make_mail)
from operator_endpoint.contract import Contract

from .conftest import FAKE_MAP, Harness

DAY = 86400.0


def _book(h, key="call:f1:day-3 10:00"):
    h.app.bridge.ledger.submit(key, "calendar", "book", {"prospect_id": "f1", "person_id": "ida",
                                                          "slot": "day-3 10:00", "reason": "test"}, "f1", "ida")
    return key


def _row(h, key):
    return h.app.db.one("SELECT * FROM ledger WHERE key=?", key)


def _calls(h, tool):
    return [c for c in h.world.calls if c["tool"] == tool]


def test_backoff_numbers_are_f19():
    assert backoff_seconds(1) == pytest.approx(0.01 * DAY)
    assert backoff_seconds(2) == pytest.approx(0.02 * DAY)
    assert backoff_seconds(5) == pytest.approx(0.16 * DAY)
    assert backoff_seconds(6) == pytest.approx(BACKOFF_MAX_DAYS * DAY)
    assert backoff_seconds(20) == pytest.approx(BACKOFF_MAX_DAYS * DAY)


def test_outage_backs_off_doubling_then_dead_and_owner_told(contacted):
    h = contacted
    op = h.app.bridge.op
    h.world.outages = {"calendar": [(0, 999, "503")]}
    key = _book(h)
    waits, last = [], op.s.now
    for _ in range(MAX_ATTEMPTS + 3):
        h.app.bridge.ledger.run_due()
        r = _row(h, key)
        if r["status"] == "dead":
            break
        waits.append(round((r["next_attempt_at"] - last) / DAY, 4))
        last = r["next_attempt_at"]
        op.s.set_control("vnow", r["next_attempt_at"])
    r = _row(h, key)
    assert r["status"] == "dead" and r["attempts"] == MAX_ATTEMPTS
    assert waits[:6] == [0.01, 0.02, 0.04, 0.08, 0.16, 0.25] and set(waits[6:]) == {0.25}
    assert len(_calls(h, "fake_calendar_book")) == MAX_ATTEMPTS
    hand = op.s.one("SELECT * FROM approvals WHERE id=?", f"endpoint:{key}")
    assert hand and hand["tool"] == "hand_to_owner" and "12 attempts" in json.loads(hand["args"])["reason"]


def test_refusal_is_not_retried_and_owner_is_told(contacted):
    h = contacted
    h.world.outages = {"calendar": [(0, 999, "refuse")]}
    key = _book(h)
    for _ in range(3):
        h.app.bridge.ledger.run_due()
        h.app.bridge.op.s.set_control("vnow", h.app.bridge.op.s.now + DAY)
    assert _row(h, key)["status"] == "dead" and _row(h, key)["attempts"] == 1
    assert len(_calls(h, "fake_calendar_book")) == 1
    assert h.app.db.one("SELECT reason FROM handoffs WHERE key=?", key)


def test_unknown_outcome_is_looked_up_before_any_resend(contacted):
    h = contacted
    h.world.outages = {"calendar": [(0, 999, "slow")]}
    key = _book(h)
    h.app.bridge.ledger.run_due()                                   # done by the world, answer lost (timeout)
    assert _row(h, key)["status"] == "sending"
    h.world.outages = {}
    h.app.bridge.op.s.set_control("vnow", _row(h, key)["next_attempt_at"])
    h.app.bridge.ledger.run_due()
    r = _row(h, key)
    assert r["status"] == "done" and r["outcome"].startswith("reconciled")
    assert len(_calls(h, "fake_calendar_book")) == 1 and len(_calls(h, "fake_calendar_lookup")) == 1


def test_unknown_outcome_without_a_lookup_is_held_never_resent(tmp_path):
    data = yaml.safe_load(FAKE_MAP.read_text(encoding="utf-8"))
    del data["outbound"]["calendar"]["lookup"]
    h = Harness(tmp_path, contract=Contract(data))
    h.start()
    h.run_days(1.0)
    h.world.outages = {"calendar": [(0, 999, "slow")]}
    key = _book(h)
    h.app.bridge.ledger.run_due()
    h.world.outages = {}
    for _ in range(5):
        h.app.bridge.op.s.set_control("vnow", h.app.bridge.op.s.now + DAY)
        h.app.bridge.ledger.run_due()
    r = _row(h, key)
    assert r["status"] == "unknown" and len(_calls(h, "fake_calendar_book")) == 1
    assert h.app.bridge.op.s.one("SELECT id FROM approvals WHERE id=?", f"endpoint:{key}")
    h.close()


def test_a_pipeline_stage_is_safe_to_resend_without_lookup(contacted):
    h = contacted
    h.world.outages = {"pipeline": [(0, 999, "slow")]}
    h.app.bridge.ledger.submit("pipe:test:1", "pipeline", "update", {"prospect_id": "f1", "stage": "x", "reason": ""}, "f1")
    h.app.bridge.ledger.run_due()
    h.world.outages = {}
    h.app.bridge.op.s.set_control("vnow", h.app.bridge.op.s.now + DAY)
    h.app.bridge.ledger.run_due()
    assert _row(h, "pipe:test:1")["status"] == "done"


def test_guard_never_contacts_an_opted_out_person(contacted):
    h = contacted
    op = h.app.bridge.op
    op._record_optout("f1", "ida", "test opt-out", "test")
    key = _book(h)
    h.app.bridge.ledger.run_due()
    assert _row(h, key)["status"] == "cancelled" and not _calls(h, "fake_calendar_book")
    with pytest.raises(OptedOut):
        op.mail.send("k-optout", {"prospect_id": "f1", "person_id": "ida", "subject": "hi", "body": "hello"})
    assert not [m for m in h.world.mail if m["key"] == "k-optout"]


def test_guard_refuses_unknown_recipients(contacted):
    with pytest.raises(SendRefused):
        contacted.app.bridge.op.mail.send("k-x", {"prospect_id": "f1", "person_id": "stranger", "subject": "s",
                                                   "body": "b"})


def test_guard_refuses_an_old_price_after_the_owner_change(contacted):
    h = contacted
    op = h.app.bridge.op
    old = op.reg.products["delivery-harness"]["offer"]["pilot"]["price_usd"]
    h.event("owner.changed", {"what": "price", "product_id": "harness-service", "price_usd": 210,
                              "pilot_price_usd": 530, "why": "test"}, event_id="chg-1")
    with pytest.raises(SendRefused) as e:
        op.mail.send("k-old", {"prospect_id": "f2", "person_id": "max", "subject": "Re: price",
                               "body": f"The pilot is ${old:g}."})
    assert "R4" in str(e.value)
    assert op.mail.send("k-new", {"prospect_id": "f2", "person_id": "max", "subject": "Re: price",
                                  "body": "The pilot is $530."}) == "delivered"


def test_guard_holds_everything_while_killed(contacted):
    h = contacted
    h.app.db.set("kill_switch", True)
    key = _book(h)
    h.app.bridge.ledger.run_due()
    assert _row(h, key)["status"] == "pending" and not _calls(h, "fake_calendar_book")
    with pytest.raises(Held):
        h.app.bridge.op.mail.send("k-kill", {"prospect_id": "f1", "person_id": "ida", "subject": "s", "body": "b"})


def test_mail_adapter_has_lookup_only_when_the_contract_offers_one(contacted):
    h = contacted
    assert callable(getattr(h.app.bridge.op.mail, "lookup", None))
    data = yaml.safe_load(FAKE_MAP.read_text(encoding="utf-8"))
    del data["outbound"]["mail"]["lookup"]
    m = make_mail(Contract(data), lambda: None, h.app.bridge.guard, h.app.bridge.directory)
    assert type(m) is ContractMail and getattr(m, "lookup", None) is None


def test_executor_reconciles_a_slow_first_message_without_resending(tmp_path):
    h = Harness(tmp_path)
    h.start()
    h.world.outages = {"mail": [(0, 0.8, "slow")]}
    h.run_days(1.5)
    keys = [m["key"] for m in h.world.mail]
    assert len(keys) == 4 and len(set(keys)) == 4
    assert len(_calls(h, "fake_mail_lookup")) >= 4
    rows = h.app.bridge.op.s.q("SELECT status FROM outbox")
    assert {r["status"] for r in rows} == {"sent"}
    h.close()


def test_executor_holds_an_unknown_send_when_mail_has_no_lookup(tmp_path):
    data = yaml.safe_load(FAKE_MAP.read_text(encoding="utf-8"))
    del data["outbound"]["mail"]["lookup"]
    h = Harness(tmp_path, contract=Contract(data))
    h.start()
    h.world.outages = {"mail": [(0, 0.8, "slow")]}
    h.run_days(2.0)
    keys = [m["key"] for m in h.world.mail]
    assert len(keys) == len(set(keys)) == 4                         # each arrived once, none re-sent blind
    assert {r["status"] for r in h.app.bridge.op.s.q("SELECT status FROM outbox")} == {"unknown"}
    assert h.app.bridge.op.s.one("SELECT COUNT(*) n FROM approvals WHERE tool='hand_to_owner' AND "
                                 "json_extract(args,'$.kind')='send_unknown'")["n"] == 4
    h.close()


def test_mail_outage_modes_are_retried_until_delivered_once(tmp_path):
    h = Harness(tmp_path)
    h.start()
    h.world.outages = {"mail": [(0.5, 0.8, "503"), (0.8, 1.05, "502"), (1.05, 1.3, "empty")]}
    h.run_days(2.0)
    # since review H4 a 502 means "maybe done": the next mail call is a lookup, so a later fault window may meet the
    # lookup rather than a send. Every mode must still have been met, and the 502'd sends looked up.
    faults = {c["fault"] for c in _calls(h, "fake_mail_send") + _calls(h, "fake_mail_lookup")}
    assert {"503", "502", "empty"} <= faults
    assert _calls(h, "fake_mail_lookup")
    keys = [m["key"] for m in h.world.mail]
    assert len(keys) == len(set(keys)) == 4
    h.close()


def test_delivery_adapter_uses_factory_v1_fields_and_one_order(contacted):
    h = contacted
    d = h.app.bridge.op.harness
    args = {"order_id": "pilot-f4", "kind": "new_product", "product_id": "delivery-harness", "client_name": "f4",
            "request_text": "Pilot for Fernhook", "run_id": "r"}
    assert d.submit_order(args)["accepted"] is True
    assert d.submit_order(args)["accepted"] is True
    assert len(h.world.orders) == 1
    fields = h.world.orders["pilot-f4"]["fields"]
    for k in ("order_id", "run_id", "kind", "product_id", "client_name", "request_text"):
        assert fields.get(k), k
    assert d.order_status({"order_id": "pilot-f4"})["state"] == "queued"
