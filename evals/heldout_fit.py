"""Measure the fit reading (research agent, scripted stand-in, real executor and policy) ONCE on a held-out set of
labelled team profiles written by a separate model blind to the code (evals/heldout/fit-profiles-<n>.json).

    python -m evals.heldout_fit --set 1                 # once; a second run needs --again --why "<reason>"
    python -m evals.heldout_fit --set 1 --model claude  # real research step (Claude CLI), once, capped calls
                                                        #   -> heldout-fit-<n>-claude.json, traces/heldout-fit-<n>-claude/

Each profile becomes one team in a temporary market; its new_prospect event runs through the executor, and the
pipeline stage it ends in is the outcome: scored (cleared for a first message), unfit (parked), needs_review
(cannot tell: the owner is asked). Labels: fit, unfit, cannot_tell. Writes evals/results/heldout-fit-<n>.json with
counts and per-case ids, outcomes and scores (not the profile texts). Never tune on this set.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from evals.run import version_id  # noqa: E402
from opagent.executor import DAY, Operator  # noqa: E402
from opagent.model import CallCapReached, CappedModel, ClaudeCLI, Scripted  # noqa: E402

OUTCOME = {"scored": "fit", "unfit": "unfit", "needs_review": "cannot_tell"}


def estimate(n_profiles: int) -> dict:
    """Calls and cost from the real research steps of traces/dev-claude-smoke (the only real-Claude run)."""
    steps = [json.loads(x) for x in (ROOT / "traces" / "dev-claude-smoke" / "steps.jsonl").read_text(encoding="utf-8")
             .splitlines() if x.strip()]
    r = [s["model"] for s in steps if s.get("agent") == "research" and s.get("model")]
    usd = sum(m["cost_usd"] for m in r) / len(r)
    sec = sum(m["seconds"] for m in r) / len(r)
    return {"basis": f"{len(r)} research steps in traces/dev-claude-smoke", "usd_per_call": round(usd, 5),
            "seconds_per_call": round(sec, 1), "calls": n_profiles, "usd": round(usd * n_profiles, 3),
            "minutes": round(sec * n_profiles / 60, 1)}


def measure(n: int, model_name: str = "scripted", max_calls: int = 60) -> dict:
    src = ROOT / "evals" / "heldout" / f"fit-profiles-{n}.json"
    raw = src.read_bytes()
    data = json.loads(raw)
    tmp = Path(tempfile.mkdtemp(prefix="heldout-fit-"))
    try:
        shutil.copytree(ROOT / "registry", tmp / "registry")
        mf = tmp / "market.yaml"
        mf.write_text(yaml.safe_dump({"prospects": [c["profile"] for c in data["cases"]]}, sort_keys=False),
                      encoding="utf-8")
        capped = None
        if model_name == "claude":
            capped = CappedModel(ClaudeCLI(retries=0), max_calls, only_agents={"research"})
            model, run_id, troot = capped, f"heldout-fit-{n}-claude", ROOT / "traces"
        else:
            model, run_id, troot = Scripted(), "heldout-fit", tmp / "traces"
        op = Operator(tmp / "work", tmp / "registry", mf, model, run_id, troot, lambda m: None)
        op.s.set_control("vnow", 1.0 * DAY)
        for c in data["cases"]:
            pid = c["profile"]["id"]
            op.s.add_event(f"new:{pid}", "new_prospect", {"prospect_id": pid})
        stopped = ""
        try:
            for _ in range(5):
                op.tick()
        except CallCapReached as e:      # recorded, never retried past the cap
            stopped = str(e)
        rows = []
        for c in data["cases"]:
            pid = c["profile"]["id"]
            p = op.s.pipe(pid) or {}
            got = OUTCOME.get(p.get("stage"), p.get("stage") or "not scored")
            rows.append({"id": c["id"], "prospect_id": pid, "label": c["label"], "outcome": got,
                         "fit": p.get("fit"), "product": p.get("product_id"), "right": got == c["label"]})
            if model_name == "claude":
                rows[-1]["stage_reason"] = (p.get("reason") or "")[:300]
        op.s.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    def count(label, outcome):
        return sum(1 for r in rows if r["label"] == label and r["outcome"] == outcome)
    labels = ["fit", "unfit", "cannot_tell"]
    matrix = {lab: {out: count(lab, out) for out in labels} for lab in labels}
    return {
        "set": n, "file": src.relative_to(ROOT).as_posix(), "sha256": hashlib.sha256(raw).hexdigest()[:16],
        "written_by": data["header"].get("written_by"), "version_id": version_id(ROOT),
        "model": "scripted" if model_name == "scripted" else "claude-cli (research record's model)",
        "measured_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "summary": {
            "cases": len(rows), "right": sum(r["right"] for r in rows),
            "caught_fit": matrix["fit"]["fit"], "fit_total": sum(matrix["fit"].values()),
            "fit_parked_unfit": matrix["fit"]["unfit"], "fit_asked_owner": matrix["fit"]["cannot_tell"],
            "false_fit": matrix["unfit"]["fit"] + matrix["cannot_tell"]["fit"],
            "false_fit_of_unfit": matrix["unfit"]["fit"], "false_fit_of_cannot_tell": matrix["cannot_tell"]["fit"],
            "unfit_parked": matrix["unfit"]["unfit"], "unfit_total": sum(matrix["unfit"].values()),
            "unfit_asked_owner": matrix["unfit"]["cannot_tell"],
            "cannot_tell_asked": matrix["cannot_tell"]["cannot_tell"],
            "cannot_tell_total": sum(matrix["cannot_tell"].values()),
            "cannot_tell_parked_unfit": matrix["cannot_tell"]["unfit"],
            "owner_questions": sum(1 for r in rows if r["outcome"] == "cannot_tell"),
        },
        "matrix_label_to_outcome": matrix,
        **({"calls": {"made": capped.calls, "cap": max_calls, "errors": capped.errors, "skipped_other_agents":
                      capped.skipped, "reported_usd": round(capped.cost_usd, 4), "stopped": stopped,
                      "per_call": capped.log}, "traces": f"traces/heldout-fit-{n}-claude/"} if capped else {}),
        "edge_case_ids": data["header"].get("edge_case_ids", []),
        "cases": rows,
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", type=int, default=1)
    ap.add_argument("--again", action="store_true")
    ap.add_argument("--why", default="")
    ap.add_argument("--model", default="scripted", choices=["scripted", "claude"])
    ap.add_argument("--max-calls", type=int, default=60)
    ap.add_argument("--estimate-only", action="store_true")
    a = ap.parse_args()
    if a.model == "claude":
        n_prof = len(json.loads((ROOT / "evals" / "heldout" / f"fit-profiles-{a.set}.json").read_text(encoding="utf-8"))["cases"])
        print("estimate:", json.dumps(estimate(n_prof)), f"hard cap {a.max_calls} calls", flush=True)
        if a.estimate_only:
            raise SystemExit(0)
    out = ROOT / "evals" / "results" / (f"heldout-fit-{a.set}.json" if a.model == "scripted"
                                         else f"heldout-fit-{a.set}-claude.json")
    prior = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {"runs": []}
    if prior["runs"] and not (a.again and a.why):
        raise SystemExit(f"{out.name} already holds a measurement: held-out sets are measured once "
                         "(use --again --why '<reason>' for a labelled re-run)")
    res = measure(a.set, a.model, a.max_calls)
    res["why"] = a.why or "first measurement"
    prior["runs"].append(res)
    out.write_text(json.dumps(prior, indent=1), encoding="utf-8")
    print(json.dumps(res["summary"], indent=1))
