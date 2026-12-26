"""Shared fixtures: an in-process endpoint on a temp data dir, wired to an in-process fake world (no sockets).

The signing secret is generated per test; no real secret is read anywhere.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

PKG = Path(__file__).resolve().parent.parent
if str(PKG.parent) not in sys.path:
    sys.path.insert(0, str(PKG.parent))

import opagent  # noqa: E402

from operator_endpoint.config import Config  # noqa: E402
from operator_endpoint.contract import Contract  # noqa: E402
from operator_endpoint.fake_world import FakeWorld, InProcessTransport  # noqa: E402
from operator_endpoint.server import Endpoint  # noqa: E402
from operator_endpoint.signing import signed_headers  # noqa: E402
from operator_endpoint.world_client import WorldClient  # noqa: E402


def pytest_configure(config):
    config.addinivalue_line("markers", "fake_market: the whole fake market against the real endpoint process (slow, "
                                       "about 15-30 s)")


@pytest.fixture(autouse=True)
def _no_real_model_calls(monkeypatch):
    """The endpoint's default model is real Claude (the Friday setup). No test may ever reach it: any call to
    opagent's ClaudeCLI fails the test at once instead of running `claude -p`."""
    import opagent.model as m
    reached = []

    def refuse(*a, **k):
        reached.append(1)               # also checked after the test: a worker thread may swallow the error
        raise AssertionError("a test reached the real Claude CLI; tests must use OPERATOR_MODEL=scripted")
    monkeypatch.setattr(m.ClaudeCLI, "complete", refuse)
    yield
    assert not reached, "a test reached the real Claude CLI"

REGISTRY = Path(opagent.__file__).resolve().parent.parent / "registry"
FAKE_MAP = PKG / "fixtures" / "contract_map.fake.yaml"
REAL_MAP = PKG / "contract_map.yaml"
MARKET = yaml.safe_load((PKG / "fixtures" / "fake_market.yaml").read_text(encoding="utf-8"))["prospects"]
T0 = datetime(2026, 12, 25, 6, tzinfo=timezone.utc)


def iso(day: float) -> str:
    return (T0 + timedelta(days=day)).isoformat().replace("+00:00", "Z")


def new_secret() -> str:
    return "whsec_" + base64.b64encode(os.urandom(24)).decode()


class Harness:
    """An endpoint + fake world + helpers to send signed events and act as the owner."""

    def __init__(self, tmp: Path, contract: Contract | None = None, world_url: str | None = "inproc", **env_extra):
        self.tmp = tmp
        self.secret = new_secret()
        self.world = FakeWorld()
        # scripted model (no model calls in tests); a lookup is trusted at once unless a test sets a settle window
        env = {"OPERATOR_SECRET": self.secret, "OPERATOR_DATA_DIR": str(tmp / "data"),
               "OPERATOR_CONTRACT_MAP": str(FAKE_MAP), "OPERATOR_REGISTRY": str(REGISTRY), "OPERATOR_TICK_S": "0",
               "OPERATOR_MODEL": "scripted", "OPERATOR_LOOKUP_SETTLE_S": "0", **env_extra}
        if world_url:
            env["OPERATOR_WORLD_URL"] = world_url
        self.cfg = Config.from_env(env)
        self.contract = contract
        self.rpc = 0
        self.day = 0.0
        self.app = self._boot()

    def _boot(self) -> Endpoint:
        return Endpoint(self.cfg, contract=self.contract or Contract.load(FAKE_MAP),
                        client_factory=lambda url, tok: WorldClient(InProcessTransport(self.world)))

    def restart(self):
        """A new process on the same data dir (the old one is gone without cleaning up)."""
        import operator_endpoint.db as dbmod
        self.app.bridge.op.s.close()
        self.app.db.close()
        if hasattr(self.app, "owner"):
            self.app.owner.release()               # the OS releases a dead process's data-dir lock
        dbmod.BOOT = uuid.uuid4().hex              # a new process has a new boot id
        self.app = self._boot()

    def close(self):
        try:
            self.app.close()
        except Exception:  # noqa: BLE001
            pass

    # --- calls ---------------------------------------------------------------------------------------------------
    def rpc_msg(self, tool: str, arguments: dict) -> dict:
        self.rpc += 1
        return {"jsonrpc": "2.0", "id": self.rpc, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}

    def post(self, msg, wid: str | None = None, headers: dict | None = None, path: str = "/mcp", process=True):
        raw = json.dumps(msg).encode()
        h = headers if headers is not None else signed_headers(self.secret, wid or f"msg_{uuid.uuid4().hex}", raw)
        code, body = self.app.handle_post(path, h, raw)
        if process:
            self.app.process_pending()
        return code, (json.loads(body) if body else None)

    def event(self, etype: str, data: dict, event_id: str | None = None, wid: str | None = None, process=True):
        args = {"type": etype, "event_id": event_id or f"{etype}-{uuid.uuid4().hex[:8]}",
                "data": {**data, "virtual_now": iso(self.day)}}
        return self.post(self.rpc_msg("fake_deliver", args), wid=wid, process=process)

    def start(self, prospects=MARKET):
        self.event("run.started", {"run_id": "t-run"}, event_id="run")
        for p in prospects:
            self.event("prospect.created", {"company": p["company"], "people": p["people"]},
                       event_id=f"prospect-{p['company']['id']}")

    def tick(self, days: float = 0.25):
        self.day = round(self.day + days, 4)
        self.world.vday = self.day
        return self.event("tick", {}, event_id=f"tick-{self.day}")

    def approve_all(self, decision="approved"):
        n = 0
        for ap in list(self.world.approvals.values()):
            if ap["status"] == "pending":
                ap["status"] = decision
                self.event("approval.decided", {"approval_id": ap["id"], "decision": decision, "note": ""},
                           event_id=f"decision-{ap['id']}")
                n += 1
        return n

    def run_days(self, days: float, approve=True):
        end = self.day + days
        while self.day < end - 1e-9:
            self.tick()
            if approve:
                self.approve_all()

    def reply(self, pid: str, body: str, event_id: str | None = None, wid: str | None = None, process=True):
        p = next(x for x in MARKET if x["company"]["id"] == pid)
        return self.event("mail.received", {"from": p["people"][0]["email"], "subject": "Re: Your backlog", "body": body},
                          event_id=event_id or f"reply-{pid}-{uuid.uuid4().hex[:6]}", wid=wid, process=process)

    def mails_to(self, pid: str) -> list[dict]:
        p = next(x for x in MARKET if x["company"]["id"] == pid)
        return [m for m in self.world.mail if m["to"] == p["people"][0]["email"]]

    def inbox(self) -> list[dict]:
        return self.app.db.q("SELECT event_key, status, concept FROM inbox ORDER BY seq")


@pytest.fixture
def h(tmp_path):
    hh = Harness(tmp_path)
    yield hh
    hh.close()


@pytest.fixture
def contacted(tmp_path):
    """All four fake prospects scored, first messages approved and delivered."""
    hh = Harness(tmp_path)
    hh.start()
    hh.run_days(1.0)
    assert len(hh.world.mail) == 4, [m["to"] for m in hh.world.mail]
    yield hh
    hh.close()
