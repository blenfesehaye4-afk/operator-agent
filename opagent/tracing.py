"""Traces: one JSON line per step (trigger, agent and its version, what entered its context, model and cost,
each action with its tier and reason), and the exact context text per step in a side file.

Message bodies in traces are the sandbox copies; no message ever leaves the sandbox (services.MailSandbox).
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from .store import short_id


class Tracer:
    def __init__(self, root: str | Path, run_id: str):
        self.dir = Path(root) / run_id
        (self.dir / "context").mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "steps.jsonl"
        self.run_id = run_id

    def context_file(self, step_id: str) -> Path:
        # bounded: a step id can hold the ids of earlier steps; the full id stays in the step's record
        return self.dir / "context" / f"{short_id(re.sub(r"[^\w.#-]", "_", step_id))}.txt"

    def write_context(self, step_id: str, text: str) -> str:
        p = self.context_file(step_id)
        p.write_text(text, encoding="utf-8")
        return str(p.relative_to(self.dir.parent.parent)) if self.dir.parent.parent in p.parents else str(p)

    def step(self, record: dict):
        record = {"run_id": self.run_id, "wall": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **record}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")

    def event(self, event_kind: str, **detail):
        """Non-agent events (restarts, kill switch, owner decisions, duplicates, faults) in the same file."""
        self.step({"type": "event", "kind": event_kind, **detail})

    def read(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
