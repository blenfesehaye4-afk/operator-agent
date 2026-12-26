"""What the graded runs in Sim Hours cost, from the saved steps of each run. Numbers only: the market is still used for grading,
so no name, letter, price or event number of it is written here.

    python tools/graded_cost.py 2 <data folder of run 2>     # writes records/graded-market/cost-run-2.json

The data folder is the endpoint's own (outside the repository): traces/market-week/steps.jsonl, agent/state.db, endpoint.db.
Every total is the sum of the rows written beside it; `check` says so and stops when one does not add up.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "records" / "graded-market"


def read(n: int, data: Path) -> dict:
    steps = [json.loads(x, parse_float=Decimal) for x in (data / "traces/market-week/steps.jsonl").read_text(encoding="utf-8").splitlines()]
    tries = Counter(x["event_id"] + "|" + x["agent"] for x in steps if x.get("kind") == "plan_problems")
    steps = [x for x in steps if x["type"] == "step"]
    for x in steps:
        if x.get("model"):                                      # a saved cost carries the noise of a float after its last real digit
            x["model"]["cost_usd"] = Decimal(x["model"]["cost_usd"]).quantize(Decimal("0.00000001"))

    def rows(key):
        out: dict = {}
        for x in steps:
            m, r = x.get("model") or {}, out.setdefault(key(x), {"steps": 0, "steps_with_a_cost": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": Decimal(0)})
            r["steps"] += 1
            r["steps_with_a_cost"] += bool(m)
            for k in ("tokens_in", "tokens_out", "cost_usd"):
                r[k] += m.get(k) or 0
        return {str(k): out[k] for k in sorted(out)}

    db = sqlite3.connect(f"file:{(data / 'agent/state.db').as_posix()}?mode=ro", uri=True)
    tiers: dict = {}
    for tier, status, k in db.execute("select tier,status,count(*) from actions group by 1,2 order by 1,2"):
        tiers.setdefault(tier, {})[status] = k
    blocked = Counter()
    for (why,) in db.execute("select reasons from actions where status='blocked'"):
        blocked.update({r[0] for r in json.loads(why) if r[0] not in ("tier", "standing")})
    ep = sqlite3.connect(f"file:{(data / 'endpoint.db').as_posix()}?mode=ro", uri=True)
    asked = {k: int(ep.execute("select value from control where key=?", (k,)).fetchone()[0]) for k in ("model_calls", "model_calls_unused")}
    reading = ep.execute("select count(*) from control where key like 'model_answer:%'").fetchone()[0]
    with_cost, second = sum(bool(x.get("model")) for x in steps), sum(tries.values())
    total = {k: sum((x.get("model") or {}).get(k) or 0 for x in steps) for k in ("tokens_in", "tokens_out", "cost_usd")}
    calls = {"all": asked["model_calls"], "with_a_saved_cost": with_cost + second, "without_a_saved_cost": {
        "reading_forms": reading, "answers_asked_for_early_and_not_used": asked["model_calls_unused"],
        "steps_that_went_on_from_a_saved_plan": len(steps) - with_cost}}
    calls["not_explained"] = calls["all"] - calls["with_a_saved_cost"] - sum(calls["without_a_saved_cost"].values())
    return {"run": n, "run_id": json.loads((OUT / f"run-{n}.json").read_text(encoding="utf-8"))["run_id"],
            "source": "the saved steps, actions and counters of the run, on the student's computer; numbers only, because the market is still used for grading",
            "cost_is": "what the Claude Code CLI reported for each call; the calls ran on the student's subscription, so nobody was billed this amount",
            "steps": len(steps), "total": total, "per_agent": rows(lambda x: x["agent"]), "per_model": rows(lambda x: (x.get("model") or {}).get("name", "went on from a saved plan")),
            "per_market_day": rows(lambda x: f"{int(x['at_day']):02d}"), "model_calls": calls,
            "actions": {"all": sum(sum(t.values()) for t in tiers.values()), "per_tier": tiers, "blocked": sum(t.get("blocked", 0) for t in tiers.values()),
                        "blocked_per_rule": dict(sorted(blocked.items()))}}


def check(d: dict) -> list[str]:
    bad = [f"{part}: {k} does not add up" for part in ("per_agent", "per_model", "per_market_day") for k in ("tokens_in", "tokens_out", "cost_usd")
           if sum(Decimal(str(r[k])) for r in d[part].values()) != Decimal(str(d["total"][k]))]
    bad += [f"{part}: steps do not add up" for part in ("per_agent", "per_model", "per_market_day") if sum(r["steps"] for r in d[part].values()) != d["steps"]]
    if d["model_calls"]["not_explained"]:
        bad.append(f"model calls: {d['model_calls']['not_explained']} are not explained")
    return bad


if __name__ == "__main__":
    n, data = int(sys.argv[1]), Path(sys.argv[2])
    d = read(n, data)
    (OUT / f"cost-run-{n}.json").write_text(json.dumps(d, indent=1, default=str) + "\n", encoding="utf-8", newline="\n")
    bad = check(json.loads((OUT / f"cost-run-{n}.json").read_text(encoding="utf-8")))
    print(n, d["total"], d["model_calls"], d["actions"], "ADDS UP" if not bad else bad)
    sys.exit(bool(bad))
