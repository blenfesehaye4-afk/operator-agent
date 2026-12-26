"""A tool that takes only so many characters. In practice week 2 (24 Dec 2026) the owner's queue took 500 for a summary, every
first message waited there with its whole text, all were refused, and the agent wrote to nobody all week."""
import json

import pytest
import yaml

from opagent.services import SendRefused
from operator_endpoint import automap
from operator_endpoint.contract import Contract, shorten

from .conftest import FAKE_MAP, REAL_MAP, Harness
from .test_adapters import _calls, _row
from .test_unknown_world import S, m, tool

LONG = "send_message to ida at f1: A small batch\n" + "Your team lists many small changes, and we could take a few of them. " * 14


def fake_map(**types):
    data = yaml.safe_load(FAKE_MAP.read_text(encoding="utf-8"))
    for path, schema in types.items():
        svc, op, arg = path.split("__")
        data["outbound"][svc][op].setdefault("types", {})[arg] = schema
    return Contract(data)


def file_item(h, summary=LONG):
    h.app.bridge.ledger.submit("appr:x1", "approvals", "request", {"approval_id": "x1", "kind": "send_message", "tool": "send_message",
        "prospect_id": "f1", "person_id": "ida", "summary": summary, "args": {"body": summary}}, "f1")
    h.app.bridge.ledger.run_due()


@pytest.mark.parametrize("n", [1, 10, 40, 200, 499, 500, 5000])
def test_shorten_never_passes_the_limit_and_cuts_between_words(n):
    out = shorten(LONG, n, " ... (cut)")
    assert len(out) <= n
    if n >= 40 and len(LONG) > n:
        assert out.endswith(" ... (cut)") and LONG.startswith(out[:-len(" ... (cut)")])
        assert LONG[len(out) - len(" ... (cut)")].isspace()
    assert shorten("short", 500, "...") == "short"


def test_a_long_item_is_written_to_fit_and_the_whole_text_goes_in_the_details(tmp_path):
    h = Harness(tmp_path, contract=fake_map(approvals__request__summary={"type": "string", "maxLength": 500}))
    h.start()
    h.world.max_length = {"fake_approval_request": {"summary": 500}}
    file_item(h)
    assert _row(h, "appr:x1")["status"] == "done" and len(_calls(h, "fake_approval_request")) == 1
    item = next(a for a in h.world.approvals.values() if a.get("external_id") == "x1")
    assert len(item["summary"]) <= 500 and "full text in the details" in item["summary"] and item["details"]["body"] == LONG
    h.close()


def test_an_item_the_queue_refuses_is_filed_once_more_in_short(tmp_path):
    h = Harness(tmp_path)                       # the map knows no limit here
    h.start()
    h.world.max_length = {"fake_approval_request": {"summary": 500}}
    file_item(h)
    assert _row(h, "appr:x1")["status"] == "pending"
    h.app.bridge.ledger.run_due()               # with every word of it and without the details
    assert _row(h, "appr:x1")["status"] == "pending"
    h.app.bridge.ledger.run_due()               # then cut
    assert _row(h, "appr:x1")["status"] == "done"
    item = next(a for a in h.world.approvals.values() if a.get("external_id") == "x1")
    assert item["summary"].startswith("send_message to ida at f1") and 200 < len(item["summary"]) <= 500          # as much as the queue takes
    h.close()


def test_a_second_refusal_ends_it(tmp_path):
    h = Harness(tmp_path)
    h.start()
    h.world.max_length = {"fake_approval_request": {"summary": 5}}
    file_item(h)
    for _ in range(4):
        h.app.bridge.ledger.run_due()
    assert _row(h, "appr:x1")["status"] == "dead" and len(_calls(h, "fake_approval_request")) == 3
    h.close()


def test_a_customer_mail_is_never_cut(tmp_path):
    c = fake_map(mail__send__body={"type": "string", "maxLength": 100})
    with pytest.raises(SendRefused) as e:
        c.build_call("mail", "send", {"to": "a@b.test", "subject": "s", "body": "x " * 80, "idempotency_key": "k"})
    assert e.value.kind == "validation" and "at most 100" in str(e.value)


def test_limits_are_read_from_the_worlds_own_schema():
    real = Contract.load(REAL_MAP)
    limited = {"type": "string", "maxLength": 500, "description": "x"}
    spec, bad = automap.check(real, m("mail.send", "letter", [("to", "to", ""), ("text", "body", "")]), {"letter": tool("letter", {"to": S, "text": limited}, ["to", "text"])})
    assert bad == [] and spec["types"]["text"] == {"type": "string", "maxLength": 500}
    known = real.outbound["approvals"]["request"]["tool"]
    over = automap.known_limits(real, {known: tool(known, {"summary": limited})})
    assert over["approvals"]["request"]["types"]["summary"]["maxLength"] == 500
    assert over["approvals"]["request"]["args"] == real.outbound["approvals"]["request"]["args"]
