"""Shared by tests/test_review_p1.py and tests/test_real_model_behaviour.py (B21): a fresh operator on a copy of the
real registries, and small fake models that answer the way the real one did in the first blind week, which the
scripted stand-in never does."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import yaml

from opagent.executor import DAY, Operator
from opagent.model import ModelResult
from opagent.registry import entry_path

ROOT = Path(__file__).resolve().parent.parent
MARKET = ROOT / "market" / "prospects.yaml"


class Inbox:
    def __init__(self):
        self.got = []

    def __call__(self, msg):
        self.got.append(msg)

    def to(self, person):
        return [m for m in self.got if m["person_id"] == person]


class Says:
    """A model whose answers a test writes down. `answer(facts, prompt, n)` returns a list of actions, a ModelResult, or
    raises; `n` counts the calls about this agent and team."""
    provider = "says"

    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def complete(self, model, system, prompt, facts):
        key = (facts.get("agent"), facts.get("prospect_id"))
        n = 1 + sum(1 for c in self.calls if c["key"] == key)
        self.calls.append({"key": key, "event": facts.get("event_kind"), "system": system, "prompt": prompt})
        out = self.answer(facts, prompt, n)
        return out if isinstance(out, ModelResult) else ModelResult({"summary": "s", "actions": out or []}, self.provider,
                                                                    model)


def act(tool, reason="because", **args):
    return {"tool": tool, "args": args, "reason": reason}


def nothing(facts, prompt, n):
    return []


class World:
    """One operator in a temp dir; `restart` opens the same state again, as a new process would."""

    def __init__(self, tmp, answer=nothing, outages=None, run_days=None):
        self.tmp, self.inbox, self.model, self.outages = tmp, Inbox(), Says(answer), outages
        self.reg = tmp / "registry"
        shutil.copytree(ROOT / "registry", self.reg)
        self.op = self._open()
        self.at(1.0)
        if run_days:
            self.op.s.set_control("run_days", run_days)

    def _open(self):
        return Operator(self.tmp / "work", self.reg, MARKET, self.model, "t", self.tmp / "traces", self.inbox, self.outages)

    def restart(self):
        self.op.s.close()
        self.op = self._open()
        return self.op

    def at(self, day):
        self.op.s.set_control("vnow", day * DAY)

    def go(self, day):
        self.at(day)
        return self.op.tick()

    def seed(self, pid="p01", stage="scored", person=None, fit=0.95, **fields):
        person = person or list(self.op.dir.get(pid))[0]
        self.op.s.upsert_pipe(pid, product_id="delivery-harness", fit=fit, person_id=person, stage=stage, **fields)
        return pid, person

    def reply(self, pid, person, body, eid=None):
        eid = eid or f"in:{pid}:{len(self.op.s.q('SELECT id FROM events'))}"
        self.op.s.add_event(eid, "reply_received", {"prospect_id": pid, "person_id": person, "subject": "Re:",
                                                    "body": body, "msg_id": eid})
        return eid

    def waiting(self, pid=None, tool=None):
        return [{**a, "args": json.loads(a["args"])} for a in self.op.s.q(
            "SELECT * FROM approvals WHERE status='pending' ORDER BY created_at, id")
            if (pid is None or a["prospect_id"] == pid) and (tool is None or a["tool"] == tool)]

    def approve_all(self, note="", decision="approved", tools=None):
        n = 0
        for a in self.waiting():
            if tools is None or a["tool"] in tools:
                self.op.decide(a["id"], decision, note)
                n += 1
        return n

    def stage(self, pid):
        return (self.op.s.pipe(pid) or {}).get("stage")

    def row(self, pid, kind="message"):
        return self.op.s.one("SELECT * FROM outbox WHERE prospect_id=? AND kind=? ORDER BY rowid DESC LIMIT 1", pid, kind)

    def edit(self, folder, name, change):
        p = entry_path(self.reg, folder, name)
        e = yaml.safe_load(p.read_text(encoding="utf-8"))
        change(e)
        e["version"] += 1
        (self.reg / folder / f"{name}.yaml").write_text(yaml.safe_dump(e, sort_keys=False), encoding="utf-8")
        self.op.reg.reload(force=True)

    def events(self, kind):
        return [t for t in self.op.tr.read() if t.get("type") == "event" and t.get("kind") == kind]


def msg(pid, person, body="Hello, a short note about your small changes.", kind="reply", **extra):
    return {"prospect_id": pid, "person_id": person, "product_id": "delivery-harness",
            "template_id": {"first": "t-first", "followup": "t-followup"}.get(kind, "t-answer"), "kind": kind,
            "subject": "s", "body": body, "claims": [], **extra}
