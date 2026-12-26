"""Run the simulated four-week sales week, compressed.

    python -m sim.week --run-id sw-001 --model scripted          # rule-based stand-in, no model calls
    python -m sim.week --run-id sw-002 --model claude            # Claude through the Claude Code CLI
    python -m sim.week --run-id x --seed 2 --market market/blind/prospects-seed11.yaml --registry evals/variants/single

--seed jitters the market's reply timing (None = the fixed timing of the development runs); --market and --registry
run the same week on another market file or another registry (the one-agent experiment); --no-maintainer turns the
maintainer harness off (it is on by default and its drills run with the other drills).

Writes: traces/<run_id>/steps.jsonl (every step and event), traces/<run_id>/context/*.txt,
memory/<run_id>/week-N.json (memory and pipeline at the end of each simulated week),
work/<run_id>/ (state.db, the run's registry copy, market state; not committed),
traces/<run_id>/summary.json (figures for RESULTS.md, computed by tools/report.py).
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import yaml

from opagent.executor import DAY, Operator, SimulatedCrash
from opagent.maintainer import Maintainer
from opagent.registry import publish_entry
from opagent.model import CappedModel, ClaudeCLI, Scripted
from opagent.services import Outages
from sim.market import Market
from sim.owner import OwnerScript
from sim.staff import Staff

ROOT = Path(__file__).resolve().parent.parent


def run(run_id: str, model_name: str = "scripted", days: float = 28.0, step_days: float = 0.25,
        drills: bool = True, root: Path = ROOT, fresh: bool = True, seed: int | None = None,
        market_file: str | Path | None = None, registry_src: str | Path | None = None,
        maintainer: bool = True, bad_changes: bool | None = None, staff_file: str | Path | None = None,
        people: bool = True, owner_script: str | Path | None = None, off: set | None = None,
        max_calls: int | None = None) -> dict:
    """`off` turns single conditions of the week off (market-week mock switches): outages, crashes, duplicates,
    injection, owner_change, kill_switch, bad_changes, people. `owner_script` picks another owner script (the
    market-week mock uses market/owner_script_market_week.yaml)."""
    off = set(off or [])
    if "people" in off:
        people = False
    if "bad_changes" in off:
        bad_changes = False
    market_file = Path(market_file) if market_file else root / "market" / "prospects.yaml"
    if not market_file.is_absolute():
        market_file = root / market_file
    registry_src = Path(registry_src) if registry_src else root / "registry"
    if not registry_src.is_absolute():
        registry_src = root / registry_src
    work = root / "work" / run_id
    traces = root / "traces"
    if fresh:
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(traces / run_id, ignore_errors=True)
        shutil.rmtree(root / "memory" / run_id, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    reg_dir = work / "registry"
    if not reg_dir.exists():
        shutil.copytree(registry_src, reg_dir)
    script_path = Path(owner_script) if owner_script else root / "market" / "owner_script.yaml"
    if not script_path.is_absolute():
        script_path = root / script_path
    script = yaml.safe_load(script_path.read_text(encoding="utf-8"))
    windows = {k: [(a * DAY, b * DAY) for a, b in v] for k, v in script["drills"]["outages"].items()} \
        if drills and "outages" not in off else {}
    outages = Outages(windows)
    model = ClaudeCLI() if model_name == "claude" else Scripted()
    if model_name == "claude" and max_calls:        # a hard cap: past it every step gets an empty plan, no call
        model = CappedModel(ClaudeCLI(retries=0), max_calls, raise_on_cap=False)

    holder = {}
    market = Market(market_file, work / "market_state.json", lambda: holder["op"].s, seed,
                    duplicates="duplicates" not in off, injection="injection" not in off)
    staff_path = Path(staff_file) if staff_file else staff_file_for(market_file, root)
    if staff_path is not None and not staff_path.is_absolute():
        staff_path = root / staff_path
    staff = Staff(staff_path) if people and staff_path and staff_path.exists() else None
    staff_state = work / "staff_state.json"
    if staff and staff_state.exists():          # a restart keeps what the people were asked and when things changed
        st = json.loads(staff_state.read_text(encoding="utf-8"))
        staff.log, staff.owner_changed_at = st["log"], st["owner_changed_at"]

    def save_staff():
        if staff:
            staff_state.write_text(json.dumps({"log": staff.log, "owner_changed_at": staff.owner_changed_at},
                                              indent=1), encoding="utf-8")

    def ask(person_id, question, day):
        out = staff.ask(person_id, question, day)
        save_staff()
        return out["text"]

    people_cfg = {"ask": ask, "directory": staff.directory()} if staff else None

    def boot():
        op = Operator(work, reg_dir, market_file, model, run_id, traces, market.receive, outages, people_cfg)
        holder["op"] = op
        return op

    op = boot()
    op.s.set_control("run_days", days)          # the agents plan to the real end of this run, not to the goal's 28 days
    owner = OwnerScript(script_path, reg_dir, staff)
    if script.get("open_slots") is not None and op.s.get_control("slots_from_script") is None:
        op.s.set_control("owner_slots", list(script["open_slots"]))       # the mock owner's calendar for a short week
        op.s.set_control("slots_from_script", True)
    if "owner_change" in off:
        owner.sc["changes"] = []
    maint = Maintainer(run_id, work, traces / run_id, root) if maintainer else None
    op.tr.event("run_start", model=model_name, days=days, drills=drills, at=op.s.now, versions=op.reg.versions(),
                seed=seed, off=sorted(off), owner_script=script_path.relative_to(root).as_posix()
                if script_path.is_relative_to(root) else str(script_path), market_file=market_file.relative_to(root).as_posix() if market_file.is_relative_to(root)
                else str(market_file), registry_src=str(registry_src.relative_to(root))
                if registry_src.is_relative_to(root) else str(registry_src), maintainer=maintainer)
    # the bad registry versions are part of the drills, so a run without the maintainer shows what they do unrepaired
    bad_changes = list(script["drills"].get("maintainer", [])) if (drills if bad_changes is None else bad_changes) else []
    bad_done = set(op.s.get_control("bad_changes_done", []))
    crashes = {c["day"]: c["point"] for c in script["drills"]["crashes"]} if drills and "crashes" not in off else {}
    ks = script["drills"].get("kill_switch") if drills and "kill_switch" not in off else None
    applied, armed = set(op.s.get_control("changes_applied", [])), set(op.s.get_control("crashes_armed", []))
    t = op.s.now
    week_saved = set(op.s.get_control("weeks_saved", []))
    restarts = 0
    while t < days * DAY:
        t = round(t + step_days * DAY, 3)
        op.s.set_control("vnow", t)
        day = t / DAY
        for c in owner.changes_due(day, applied):
            owner.apply_change(c, op)
            if staff and staff.owner_changed_at is None:
                staff.owner_changed_at = c["day"]
                save_staff()
            applied.add(json.dumps(c))
            op.s.set_control("changes_applied", sorted(applied))
        if ks and ks["on_day"] <= day < ks["off_day"] and not op.s.get_control("kill_switch", False) \
                and not op.s.get_control("ks_drill_done", False):
            op.kill("owner (drill)")
        if ks and day >= ks["off_day"] and op.s.get_control("kill_switch", False) and \
                str(op.s.get_control("kill_by", "")).startswith("owner"):
            op.resume("owner (drill)")
            op.s.set_control("ks_drill_done", True)
        for cday, point in crashes.items():
            if cday <= day and f"{cday}" not in armed:
                op.arm_crash(point)
                armed.add(f"{cday}")
                op.s.set_control("crashes_armed", sorted(armed))
        for i, c in enumerate(bad_changes):
            if c["day"] <= day and str(i) not in bad_done:
                apply_bad_change(c, reg_dir, op)
                bad_done.add(str(i))
                op.s.set_control("bad_changes_done", sorted(bad_done))
        owner.review_maintainer_kill(op)
        market.release_prospects(day)
        market.on_day(day)
        for attempt in range(5):
            try:
                if not op.s.get_control("kill_switch", False):
                    owner.act(op)
                op.tick()
                if maint:
                    maint.run(op)
                break
            except SimulatedCrash as e:
                restarts += 1
                op.s.close()
                op = boot()
                op.tr.event("restart", after_crash=str(e), at=op.s.now, attempt=attempt)
        wk = int(day // 7)
        if day % 7 < 1e-9 and wk >= 1 and wk not in week_saved:
            save_memory(op, root / "memory" / run_id / f"week-{wk}.json", wk)
            week_saved.add(wk)
            op.s.set_control("weeks_saved", sorted(week_saved))
    if maint:
        maint.run(op)
        (traces / run_id / "maintainer" / "summary.json").write_text(json.dumps(maint.summary(), indent=1),
                                                                      encoding="utf-8")
    learned = reg_dir / "learned" / "owner-learned.yaml"
    if learned.exists():                      # the learned owner rules as the run ended (registry_history keeps every version)
        shutil.copy(learned, traces / run_id / "learned_rules.yaml")
    if staff:
        (traces / run_id / "staff_log.json").write_text(json.dumps({
            "staff_file": staff_path.relative_to(root).as_posix() if staff_path.is_relative_to(root) else str(staff_path),
            "owner_changed_at": staff.owner_changed_at, "log": staff.log}, indent=1), encoding="utf-8")
    op.tr.event("run_end", at=op.s.now, restarts=restarts)
    market.save()
    (traces / run_id / "market_report.json").write_text(json.dumps(market.report(), indent=1), encoding="utf-8")
    op.s.close()
    return {"run_id": run_id, "restarts": restarts}


def staff_file_for(market_file: Path, root: Path) -> Path | None:
    """The owner's people for a market: market/owner_staff.yaml for ours, market/blind/staff-seed<N>.yaml for a blind
    market prospects-seed<N>.yaml (None when there is none: the run has no people service and no discovery)."""
    name = Path(market_file).name
    if name.startswith("prospects-seed"):
        p = Path(market_file).with_name(name.replace("prospects-", "staff-"))
        return p if p.exists() else None
    p = Path(market_file).parent / "owner_staff.yaml"
    return p if name == "prospects.yaml" and p.exists() else None


def apply_bad_change(c: dict, reg_dir: Path, op):
    """Maintainer drill: a bad agent-record version gets published (as a faulty maintenance agent or a careless edit
    would). The maintainer harness has to notice it from its symptoms, not from this event."""
    path = reg_dir / "agents" / f"{c['agent']}.yaml"
    if not path.exists():                       # e.g. the one-agent variant has no such record
        op.tr.event("drill_skipped", agent=c["agent"], at=op.s.now)
        return
    e = yaml.safe_load(path.read_text(encoding="utf-8"))
    if c["change"] == "drop_tool":
        e["tools"] = [t for t in e["tools"] if t["name"] != c["tool"]]
    elif c["change"] == "budgets":
        rec = e["context_recipe"]
        rec["total_budget_chars"] = c["total_budget_chars"]
        for src in rec["sources"]:
            if src["name"] in c["sources"]:
                src["budget_chars"] = c["sources"][src["name"]]
    else:
        raise ValueError(c["change"])
    new = publish_entry(reg_dir, "agents", e, c["by"], c["why"], f"sales-week day {c['day']}")
    op.s.audit(c["by"], "registry_change", agent=c["agent"], version=new["version"])
    op.tr.event("drill_bad_change", agent=c["agent"], version=new["version"], change=c, at=op.s.now)


def save_memory(op, path: Path, week: int):
    path.parent.mkdir(parents=True, exist_ok=True)
    snap = {"week": week, "at_day": op.s.now / DAY,
            "memory": op.mem.snapshot(),
            "pipeline": op.s.q("SELECT * FROM pipeline ORDER BY prospect_id"),
            "registry_versions": op.reg.versions()}
    path.write_text(json.dumps(snap, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--model", default="scripted", choices=["scripted", "claude"])
    ap.add_argument("--days", type=float, default=28.0)
    ap.add_argument("--no-drills", action="store_true")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--market", default=None, help="market file (default market/prospects.yaml)")
    ap.add_argument("--registry", default=None, help="registry folder to copy for this run (default registry/)")
    ap.add_argument("--no-maintainer", action="store_true")
    ap.add_argument("--no-bad-changes", action="store_true", help="skip the bad registry versions of the drills")
    ap.add_argument("--staff", default=None, help="the owner's people file (default: the market's own, if any)")
    ap.add_argument("--no-people", action="store_true", help="run without the owner's people (no discovery)")
    ap.add_argument("--owner-script", default=None, help="owner script (default market/owner_script.yaml)")
    ap.add_argument("--step-days", type=float, default=0.25)
    ap.add_argument("--max-calls", type=int, default=None, help="hard cap on real model calls (--model claude)")
    ap.add_argument("--off", default="", help="comma list of conditions to turn off: outages,crashes,duplicates,"
                                              "injection,owner_change,kill_switch,bad_changes,people")
    a = ap.parse_args()
    print(json.dumps(run(a.run_id, a.model, a.days, drills=not a.no_drills, seed=a.seed, market_file=a.market,
                         registry_src=a.registry, maintainer=not a.no_maintainer,
                         bad_changes=False if a.no_bad_changes else None, staff_file=a.staff,
                         people=not a.no_people, owner_script=a.owner_script, step_days=a.step_days,
                         off={x for x in a.off.split(",") if x}, max_calls=a.max_calls)))
