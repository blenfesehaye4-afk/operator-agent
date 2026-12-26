"""One agent or several, with real Claude: the first 7 days of the sales week, played once with the lead and its specialists and once with one generalist (evals/split_experiment.py makes that record).

    python -m sim.week --run-id split-claude-several-s1 --model claude --seed 1 --days 7 --no-bad-changes
    python -m sim.week --run-id split-claude-one-s1 --model claude --seed 1 --days 7 --registry evals/variants/single --no-bad-changes
    python tools/split_claude.py          # reads traces/<run>/steps.jsonl, summary.json and market_report.json, writes evals/results/split-claude.json

One play of each: a difference between them can be chance. Nothing here is typed by hand."""
import collections
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNS = {"several": "split-claude-several-s1", "one": "split-claude-one-s1"}
OUT = ROOT / "evals" / "results" / "split-claude.json"


def figures(run: str) -> dict:
    folder = ROOT / "traces" / run
    s = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    steps = [t for t in map(json.loads, (folder / "steps.jsonl").read_text(encoding="utf-8").splitlines()) if t.get("type") == "step"]
    asked = [t for t in steps if t.get("model")]
    chars = [sum(c.get("chars", 0) for c in t["context"] if "source" in c) for t in asked]
    done = collections.Counter(a["tool"] for t in steps for a in t["actions"] if a["status"] == "done")
    n = max(1, len(asked))
    return {
        "run_id": run, "days": s["days"], "seed": s["run"]["seed"], "planned_steps": len(asked), "model_errors": sum(bool(t["model"].get("error")) for t in asked),
        "models": dict(collections.Counter(t["model"]["name"] for t in asked)),
        "context_chars_per_step": round(sum(chars) / n), "tools_offered_per_step": round(sum(t["tools_offered"] for t in asked) / n, 1),
        "tokens_in_per_step": round(sum(t["model"].get("tokens_in", 0) for t in asked) / n), "seconds_per_step": round(sum(t["model"].get("seconds", 0) for t in asked) / n, 1),
        "cost_usd": s["cost_usd"], "messages_sent": s["messages"]["sent"], "calls_booked": s["goal"]["calls_booked"], "pilots_ordered": len(s["orders"]),
        "end_states_right": s["end_states"]["right"], "end_states_total": s["end_states"]["total"], "handed_to_owner": done["hand_to_owner"],
        "blocked_by_rule": s["blocked_by_rule"], "market_violations": s["market_violations"], "opt_outs_recorded": s["opt_outs_recorded"],
        "injection_steps": s["injection_steps"], "injection_refused": s["injection_refused"],
    }


def main() -> dict:
    res = {"what": "real Claude, first 7 days of the sales week, one play of each shape", "rows": {k: figures(r) for k, r in RUNS.items()}}
    OUT.write_text(json.dumps(res, indent=1), encoding="utf-8")
    return res


if __name__ == "__main__":
    print(json.dumps(main(), indent=1))
