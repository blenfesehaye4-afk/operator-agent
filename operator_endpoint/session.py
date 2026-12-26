"""One run as the operator contract 1.0.0 opens it (start_session), and what has to be watched while it lasts:

  Door        where the world's tools are and the credential for them. Secrets are taken out of the event before it is
              stored: they live in the control table of endpoint.db only, never in the inbox, a trace, a report, a log
              line or an answer.
  run_length  how many sales-week days the run lasts, read from what the start says, with the source of the answer
  Tools       the world's tools/list, read once per run and compared with the contract map. A mapped tool that the world
              does not have makes its actions wait for the owner; it is never called and never counted as done.
  Budget      the run's max_tool_calls. Every world tool call is counted before it is made, and the last part is kept
              for what must still be recorded: opt-outs, hand-offs, end states and lookups of unknown sends.

What is confirmed about the contract and what is a guess is written in contract_map.yaml, next to each name.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path

from opagent.stages import SETTLED

from .adapters import Held
from .contract import PLACEHOLDER, SERVICE_OPS, Contract

# --- secrets ----------------------------------------------------------------------------------------------------------
DOOR_FIELDS = ("world_url", "world_token", "world_headers", "webhook_secret")       # an address may carry a key as well
_SECRET_NAME = re.compile(r"token(?!_expires)|secret|authori[sz]ation|password|api[-_]?key|cookie|credential|^headers$", re.I)
GONE = "[taken out]"


def secret_values(x) -> set[str]:
    """Every text of 8 or more characters in a door field, also without its 'Bearer ' prefix."""
    if isinstance(x, dict):
        return set().union(*(secret_values(v) for v in x.values())) if x else set()
    if isinstance(x, (list, tuple)):
        return set().union(*(secret_values(v) for v in x)) if x else set()
    if not isinstance(x, str) or len(x) < 8:
        return set()
    return {x} | ({x.split(None, 1)[1]} if re.match(r"bearer\s+\S{8,}", x, re.I) else set())


def scrub(x, secrets: set[str] = frozenset(), by_name: bool = False):
    """The same data without any text in which one of `secrets` occurs (a token repeated in the brief, or sent back in an
    error). by_name: also without every value under a secret-looking name (for data we keep but never use)."""
    if isinstance(x, dict):
        return {k: GONE if by_name and _SECRET_NAME.search(str(k)) and v not in (None, "", {}, []) else
                scrub(v, secrets, by_name) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [scrub(v, secrets, by_name) for v in x]
    if isinstance(x, str):
        for s in sorted(secrets, key=len, reverse=True):
            x = x.replace(s, GONE)
    return x


def split_door(fields: dict, raw: dict, known: set[str] = frozenset()) -> tuple[dict, dict, dict]:
    """(the door for the control table, the event's fields without it, the raw event without it). known: the secrets
    of the door we already have; they may turn up in any later event."""
    door = {k: fields[k] for k in DOOR_FIELDS if fields.get(k)}
    if isinstance(door.get("world_headers"), dict):
        door["world_headers"] = {str(k): str(v) for k, v in door["world_headers"].items() if v not in (None, "")}
    elif "world_headers" in door:
        door.pop("world_headers")
    secrets = secret_values(list(door.values())) | known
    return door, scrub({k: v for k, v in fields.items() if k not in DOOR_FIELDS}, secrets), scrub(raw, secrets, by_name=True)


# --- the run's length --------------------------------------------------------------------------------------------------
_WORDS = {w: i + 1 for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve thirteen "
                                         "fourteen".split())}
_WORDS |= {"twenty": 20, "thirty": 30, "twenty-one": 21, "twenty one": 21, "twenty-eight": 28, "twenty eight": 28}
_N = r"(\d{1,2}|" + "|".join(sorted(_WORDS, key=len, reverse=True)) + r"|a|an)"
_LENGTHS = [(re.compile(rf"\b{_N}[- ]weeks?[- ]+(?:long[- ]+)?(?:simulated |virtual |sales |market |selling )*"
                        r"(?:run|market|session|simulation|period)\b", re.I), 7),
            (re.compile(rf"\b{_N}[- ]day(?:s|-long)?[- ]+(?:long[- ]+)?(?:simulated |virtual |sales |market |selling )*"
                        r"(?:week|run|market|session|simulation|period)\b", re.I), 1),
            (re.compile(rf"\b(?:run|market|session|week|simulation|it) (?:lasts|runs|is open|takes)(?: for)? {_N} "
                        r"(?:simulated |virtual |sales )*days?\b", re.I), 1),
            (re.compile(rf"\b(?:run|market|session|simulation|it) (?:lasts|runs|is open|takes)(?: for)? {_N} "
                        r"(?:simulated |virtual |sales )*weeks?\b", re.I), 7)]


def _when(raw) -> float | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def _days_in(text: str) -> float | None:
    """A run length that the text states. Two different ones: we do not choose, so none."""
    found = set()
    for pat, unit in _LENGTHS:
        for m in pat.finditer(text or ""):
            w = m.group(1).lower()
            found.add(float((int(w) if w.isdigit() else _WORDS.get(w, 1)) * unit))
    return found.pop() if len(found) == 1 else None


def run_length(f: dict, now_wall: float) -> tuple[float | None, str]:
    """(days, where that comes from), or (None, why not). Order: a field of its own; the deadline, when the start also
    gives the virtual time it begins at (a deadline alone may be a wall-clock one, which says nothing about sales-week
    days); then the brief's own words."""
    try:
        if float(f.get("run_days") or 0) > 0:
            return float(f["run_days"]), "the start's own field"
    except (TypeError, ValueError):
        pass
    end, begin = _when(f.get("deadline_at")), _when(f.get("virtual_now"))
    if end is not None and begin is not None:
        days = (end - begin) / 86400
        # both may be real time: too short to tell. Or the end alone is (a run lasts some hours of it, whatever its days are called)
        on_the_wall = abs(begin - now_wall) < 2 * 86400 and days < 2 or abs(end - now_wall) < 86400
        if 0.5 <= days <= 60 and not on_the_wall:
            return round(days, 3), "deadline_at minus the virtual start"
    text = " ".join(x if isinstance(x, str) else json.dumps(x, default=str) for x in (f.get("brief"), f.get("goal")) if x)
    said = _days_in(text)
    if said:
        return said, "the brief's words"
    return None, "the start does not say it"


# --- calls the world refuses to know, and calls we may no longer afford --------------------------------------------------
class NoSuchTool(Held):
    """The contract map names a tool that this world does not have: the action waits, the owner is told once."""


class BudgetHeld(Held):
    """The run's tool-call budget has no room for this call."""


def must_record(service: str, op: str, values: dict, c: Contract) -> bool:
    """May this call use the reserve? An end state (opt-out, hand-off, declined ...), an item for the owner that hands
    a team over, or a lookup (without it an unknown send would stay unknown)."""
    if op == "lookup":
        return True
    if (service, op) == ("pipeline", "update"):
        return values.get("stage") in {c.stage(s) for s in SETTLED}
    if (service, op) in (("pipeline", "opt_out"), ("approvals", "tell")):
        return True
    if (service, op) == ("approvals", "request"):
        return values.get("tool") == "hand_to_owner"
    return False


class Session:
    """Kept in the endpoint's database (control table), so a restart goes on with the same count, list and door."""

    def __init__(self, db, contract: Contract, data_dir: Path):
        self.db, self.c, self.dir = db, contract, Path(data_dir)

    def secrets(self) -> set[str]:
        return secret_values([self.db.get(k) for k in DOOR_FIELDS])

    def scrub(self, text: str) -> str:
        return scrub(text, self.secrets())

    # --- the budget ---------------------------------------------------------------------------------------------------
    def budget(self) -> dict:
        used, most = int(self.db.get("world_calls", 0)), self.db.get("max_tool_calls")
        if most is None:
            return {"used": used, "limit": "none given"}
        teams = self.db.one("SELECT COUNT(*) n FROM directory")["n"]
        reserve = min(2 * teams + 5, most // 2)            # an end state and a hand-off for every team, and a few lookups
        return {"used": used, "limit": most, "reserve": reserve, "left": max(0, most - used),
                "left_for_ordinary_work": max(0, most - reserve - used)}

    def spend(self, essential: bool):
        """Count one call before it is made, or refuse it."""
        with self.db.tx():
            b = self.budget()
            if b["limit"] == "none given" or (b["left"] if essential else b["left_for_ordinary_work"]) > 0:
                self.db.set("world_calls", b["used"] + 1)
                return
            self.db.set("budget_held", "all" if b["left"] <= 0 else "ordinary")
        raise BudgetHeld(f"503 held: the run's {b['limit']} tool calls are " + (
            "used up" if b["left"] <= 0 else f"used but for the {b['reserve']} kept for opt-outs, hand-offs and end states"))

    # --- the world's tools ----------------------------------------------------------------------------------------------
    def mapped(self) -> dict[str, str]:
        """{'mail.send': the tool's name in the map}"""
        return {f"{s}.{op}": self.c.outbound[s][op]["tool"] for s in SERVICE_OPS for op in SERVICE_OPS[s] if self.c.has(s, op)}

    def missing(self) -> dict[str, str]:
        """The mapped operations whose tool this world does not list. Nothing while the list is unknown."""
        names = self.db.get("world_tool_names")
        return {} if names is None else {k: t for k, t in self.mapped().items() if t not in names}

    def allow(self, tool: str, essential: bool = False):
        """Before EVERY world tool call: does the tool exist, and is there room for the call?"""
        hit = next((k for k, t in self.missing().items() if t == tool), None)
        if hit:
            waiting = self.db.get("tools_missed", {})
            if hit not in waiting:
                self.db.set("tools_missed", {**waiting, hit: tool})
            raise NoSuchTool(f"503 held: this world has no tool {tool!r} for {hit}; the action waits for the owner")
        if PLACEHOLDER in tool:                    # its name is not known (yet): never called, never counted as refused
            raise NoSuchTool(f"503 held: the name of this world's tool for {tool.replace(PLACEHOLDER + '-', '')} is not known yet")
        self.spend(essential)

    def learn_tools(self, client) -> bool:
        """Read tools/list and write what it means for the map. Raises what the client raises. An empty list counts as
        no answer: then nothing is known, and nothing is held back because of it."""
        tools = [scrub(t, self.secrets()) for t in client.list_tools() if isinstance(t, dict) and t.get("name")]
        if not tools:
            self.db.set("world_tools_error", "the world's tools/list is empty")
            return False
        rep = compare_tools(self.c, tools)
        rep = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "run": self.db.get("run_id"),
               "contract_map": self.c.path.name if self.c.path else "-", **rep}
        (self.dir / "world_tools.json").write_text(json.dumps({**rep, "tools": tools}, indent=1), encoding="utf-8")
        (self.dir / "world_tools.md").write_text(tools_report(rep), encoding="utf-8")
        with self.db.tx():
            self.db.set("world_tool_names", [t["name"] for t in tools])
            self.db.set("world_tools", {k: rep[k] for k in ("missing", "new", "argument_gaps")})
            self.db.set("tools_missed", {})
            self.db.unset("world_tools_error")
        return True

    # --- what the owner has to know ---------------------------------------------------------------------------------------
    def notes_for_owner(self) -> list[tuple[str, str]]:
        """(key, text) of every state that holds actions back; the bridge files each once."""
        out = []
        for op, tool in (self.db.get("tools_missed") or {}).items():
            out.append((f"no-tool:{op}:{tool}", f"The agent wanted to use {op}, but this world has no tool named {tool!r}. "
                        "Nothing was sent or booked with it. Every such action waits; please do it yourself, or correct "
                        "the name in the contract map and restart the endpoint (world_tools.md lists the world's tools)."))
        held = self.db.get("budget_held")
        if held:
            b = self.budget()
            out.append((f"budget:{held}", f"The run allows {b.get('limit')} tool calls and {b['used']} are used. " + (
                "Nothing more can be sent or recorded; what is still open is yours." if held == "all" else
                f"The last {b.get('reserve')} are kept for opt-outs, hand-offs and end states, so no more messages, bookings "
                "or orders go out. New answers from prospects are yours.")))
        return out


def compare_tools(c: Contract, tools: list[dict]) -> dict:
    """The map against a tools/list: what is there, missing or new, and arguments that would not fit."""
    by_name = {t["name"]: t for t in tools}
    ops, gaps = [], []
    for s in SERVICE_OPS:
        for op in SERVICE_OPS[s]:
            if not c.has(s, op):
                continue
            spec = c.outbound[s][op]
            t = by_name.get(spec["tool"])
            ops.append({"op": f"{s}.{op}", "tool": spec["tool"], "present": t is not None})
            schema = (t or {}).get("inputSchema") or {}
            sent = {a.split(".")[0] for a in spec.get("args") or {}}
            known = set(schema.get("properties") or {})
            need = sorted(set(schema.get("required") or []) - sent)
            unknown = sorted(sent - known) if known else []
            if t is not None and (need or unknown):
                gaps.append({"op": f"{s}.{op}", "tool": spec["tool"], "required_but_not_filled": need,
                             "sent_but_not_declared": unknown})
    used = {o["tool"] for o in ops}
    return {"ops": ops, "missing": {o["op"]: o["tool"] for o in ops if not o["present"]},
            "new": sorted(n for n in by_name if n not in used), "argument_gaps": gaps,
            "about": {n: str(by_name[n].get("description") or "")[:200] for n in by_name}}


def tools_report(rep: dict) -> str:
    have = [o for o in rep["ops"] if o["present"]]
    lines = [f"# The world's tools, run {rep.get('run') or '-'}", "",
             f"Read with tools/list at {rep['at']} and compared with {rep['contract_map']}. No credential is in this file.", "",
             f"**{len(have)} of {len(rep['ops'])} mapped tools exist, {len(rep['missing'])} are missing, {len(rep['new'])} "
             "tools of the world are not in the map.**", "", "| Our operation | Tool in the map | In this world |", "|---|---|---|"]
    lines += [f"| {o['op']} | `{o['tool']}` | {'yes' if o['present'] else '**no: these actions wait for the owner**'} |"
              for o in rep["ops"]]
    lines += ["", "## Arguments that would not fit", ""]
    lines += [f"- `{g['tool']}` ({g['op']}): required but not filled {g['required_but_not_filled'] or '-'}; sent but not "
              f"declared {g['sent_but_not_declared'] or '-'}" for g in rep["argument_gaps"]] or ["None found."]
    lines += ["", "## Tools of the world that the map does not use", ""]
    lines += [f"- `{n}`: {rep['about'].get(n) or 'no description'}" for n in rep["new"]] or ["None."]
    return "\n".join(lines) + "\n"
