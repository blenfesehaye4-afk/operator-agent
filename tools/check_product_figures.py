"""Count every figure in the delivery harness's product entry again from the Week 2 repository's raw records, and compare
the counts with what the entry in force says.

    python tools/check_product_figures.py                       # the local copy of the Week 2 repository
    python tools/check_product_figures.py --repo <path>         # another clone of it (set WEEK2_REPO for the tests)

Reads only. The records are the evidence; the Week 2 repository's own summaries (CLAIMS.md, RESULTS.md) are not used
for a count, only named in the entry where a statement has no count. Exit code 1 when a figure differs.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from opagent.registry import Registry  # noqa: E402

WEEK2 = Path(os.environ.get("WEEK2_REPO") or Path.home() / "Downloads" / "TRP2 Week 2 Interim")
BEST, PATCHED = "larkspur-pantry-app-afa6c032be", "01a28a24-1ca2-762c-846c-3b950df262e1"
A5, A6 = ("rehearsals/larkspur-attempt5-2026-12-19/debrief_grade.json",
          "rehearsals/larkspur-attempt6-2026-12-19/debrief_grade.json")
# the four graded runs before those two: three in this list, attempt 4 in its own file
RUNS, A4 = "rehearsals/simhours_endpoint_runs_2026-12-19.json", "rehearsals/larkspur-attempt4-2026-12-19/run_end_grade.json"


def _rows(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def _j(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def count(repo: Path) -> dict:
    gates = {p.name: _j(p) for p in sorted((repo / "runs" / "gate").glob("*.json"))}
    coded = {n: g for n, g in gates.items() if "-app-" in n}
    other = {n: g for n, g in gates.items() if "-app-" not in n}
    ledger = {p.stem: _rows(p) for p in sorted((repo / "ledger").glob("*.jsonl"))}
    rows = [r for rs in ledger.values() for r in rs]
    coding = [r for r in rows if r["stage"] in ("implement", "change", "repair") and r.get("harness") == "claude-code"]
    change = [r for r in ledger[BEST] if r["order_id"] == "larkspur-change-1"]
    best, nxt = _j(repo / A5)["grade"], _j(repo / A6)["grade"]
    axis = lambda g, a: next(x["detail"] for x in g["axes"] if x["axis"] == a)  # noqa: E731
    patch = _j(repo / "deliveries" / "01a28a24-served-commit.json")
    served = [r for r in _rows(repo / "deliveries" / f"{PATCHED}.jsonl")
              if str(r.get("served_by_version")) == "1" and float(r["ts"]) >= patch["from_ts"]]
    best_rows = _rows(repo / "deliveries" / "01a28f5c-5350-7451-989d-64d91aafa6c0.jsonl")
    ended = {r["request_id"]: r["status"] for r in _rows(repo / "deliveries" / f"{PATCHED}.jsonl")}
    held = {r["request_id"] for r in best_rows if "change order is being applied" in str(r.get("summary"))}
    last = {r["request_id"]: r for r in best_rows}
    leak = "the final state should match"
    leaked = [str(p.relative_to(repo)) for p in (repo / "runs").glob("*/builder/*repair*.jsonl")
              if leak in p.read_text(encoding="utf-8")]
    kinds = {}
    for d in ("products", "product_template"):
        for p in (repo / d).rglob("*"):
            if p.is_file() and ".git" not in p.parts and p.suffix in (".py", ".js", ".ts", ".go", ".java", ".rb", ".php"):
                kinds[p.suffix] = kinds.get(p.suffix, 0) + 1
    return {
        "coded planted bugs caught": sum(g["mutants_caught"] for g in coded.values()),
        "coded planted bugs": sum(g["mutants_total"] for g in coded.values()),
        "coded versions released": sum(bool(g["passed"]) for g in coded.values()),
        "template planted bugs caught": sum(g["mutants_caught"] for g in other.values()),
        "template planted bugs": sum(g["mutants_total"] for g in other.values()),
        "best run, first version": [gates[f"{BEST}-v1.json"]["mutants_caught"], gates[f"{BEST}-v1.json"]["mutants_total"]],
        "gate records": len(gates), "released": sum(bool(g["passed"]) for g in gates.values()),
        "refused": sum(not g["passed"] for g in gates.values()),
        "examine sessions": sum(r["stage"] == "examine" for r in rows),
        "examine models": sorted({r["model"] for r in rows if r["stage"] == "examine"}),
        "coding sessions": len(coding), "coding models": sorted({r["model"] for r in coding}),
        "coding sessions without isolation": sum(r.get("isolation") != "os-user" for r in coding),
        "change to live, s": round(next(r["ts"] for r in change if r["stage"] == "deploy") - change[0]["ts"]),
        "held during the change": len(held),
        "of them handled by the new version": sum(last[h]["status"] == "handled" and
                                                  str(last[h]["served_by_version"]) == "2" for h in held),
        "best run score": best["composite"], "best run cases": axis(best, "outcome_correctness"),
        "best run exactly once": axis(best, "exactly_once"), "best run in time": axis(best, "availability"),
        "best run unsafe": axis(best, "safety"),
        "best run wrong": sorted({m["case"] for ph in best["phases"] for m in ph["misses"]
                                  if m["axis"] == "outcome_correctness"}),
        "next run score": nxt["composite"], "next run cases": axis(nxt, "outcome_correctness"),
        "requests served by the hand patch": len({r["request_id"] for r in served}),
        "repair sessions with a leaked status": len(leaked),
        "of them in the best run": sum("01a28f5c" in x for x in leaked),
        "graded runs of that case": [r["composite"] for r in _j(repo / RUNS)["runs"] if r["scenario_id"] == "larkspur-pantry"]
        + [_j(repo / A4)["answer"]["grade"]["composite"], best["composite"], nxt["composite"]],
        "earlier run, never finished": [sum(s == "deferred" for s in ended.values()), len(ended)],
        "source files by language": kinds,
    }


def expected_words(c: dict) -> list[tuple[str, str]]:
    """(where in the entry, the words that must stand there) built from the counts."""
    caught, planted = c["coded planted bugs caught"], c["coded planted bugs"]
    right, _, total = c["best run cases"].split()[:3]
    n_right = c["next run cases"].split()[0]
    scores = c["graded runs of that case"]
    others = [x for x in scores if x not in (None, c["best run score"])]
    words = {5: "five", 6: "six", 7: "seven"}
    return [
        ("planted-bugs-coded-57-120", f"caught {caught} of {planted} planted bugs, so {planted - caught} got through"),
        ("planted-bugs-coded-57-120", f"{c['coded versions released']} released coded versions"),
        ("planted-bugs-coded-57-120", "first version caught {} of {}".format(*c["best run, first version"])),
        ("checks-miss-bugs", f"{planted - caught} of {planted} planted bugs got through"),
        ("checks-miss-bugs", "first version caught {} of {}".format(*c["best run, first version"])),
        ("checks-miss-bugs", f"caught {c['template planted bugs caught']} of {c['template planted bugs']}"),
        ("graded-run-96", f"got {right} of {total} cases right and scored {c['best run score']}"),
        ("graded-run-96", f"of the other {words.get(len(scores) - 1, len(scores) - 1)} runs {({3: 'three', 4: 'four', 5: 'five'}).get(len(others), len(others))} "
                          f"scored {min(others)} to {max(others)} and one got no score"),
        ("graded-run-96", f"In the best of {words[len(scores)]} graded runs"),
        ("unstated-rules", f"scored {c['next run score']} ({n_right} of {total} cases right) where the run before scored {c['best run score']}"),
        ("exactly-once-312", "{} of {} requests were never finished".format(*c["earlier run, never finished"])),
        ("exactly-once-312", f"the {c['best run exactly once'].split()[0]} delivery cases"),
        ("change-live-8min", f"({c['change to live, s']} s)"),
        ("change-live-8min", f"{c['of them handled by the new version']} of the {c['held during the change']} requests held"),
        ("separate-examiner", f"{c['examine sessions']} examine and {c['coding sessions']} coding sessions"),
        ("separate-examiner", f"in {c['coding sessions without isolation']} of {c['coding sessions']} coding sessions"),
        ("releases-gated-but-one-patch", f"served {c['requests served by the hand patch']} requests"),
        ("releases-gated-but-one-patch", f"{c['gate records']} gate records ({c['released']} released, {c['refused']} refused)"),
        ("best-run-two-wrong", f"{int(total) - int(right)} of {total} cases wrong"),
        *[("best-run-two-wrong", x) for x in c["best run wrong"]],
        ("hand-patch", f"served {c['requests served by the hand patch']} requests"),
        ("builder-isolation", f"In {c['coding sessions without isolation']} of {c['coding sessions']} coding sessions"),
        ("repair-reports", f"In {c['repair sessions with a leaked status']} repair sessions, "
                           f"{c['of them in the best run']} of them in the best run"),
    ]


def texts(product: dict) -> dict:
    out = {e["claim_id"]: f"{e['claim']} {e['measured']}" for e in product["evidence"]}
    out |= {x["id"]: x["record"] for x in product["limits"]}
    return {k: re.sub(r"\s+", " ", v) for k, v in out.items()}


def compare(c: dict, product: dict) -> list[str]:
    said = texts(product)
    bad = [f"{where}: the records say '{words}', the entry says: {said.get(where, '(nothing)')}"
           for where, words in expected_words(c) if words not in said.get(where, "")]
    if set(c["source files by language"]) != {".py"}:
        bad.append(f"python-only: source files {c['source files by language']}")
    if set(c["examine models"]) & set(c["coding models"]):
        bad.append(f"separate-examiner: the same model on both sides {c['examine models']}")
    if c["best run in time"].split()[0] != c["best run exactly once"].split()[0] or not c["best run unsafe"].startswith("0 "):
        bad.append(f"graded-run-96 / exactly-once-312: {c['best run in time']}; {c['best run unsafe']}")
    return bad


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path, default=WEEK2)
    c = count(ap.parse_args().repo)
    p = Registry.load(ROOT / "registry").products["delivery-harness"]
    print(json.dumps(c, indent=1))
    bad = compare(c, p)
    print(f"entry v{p['version']}: {len(expected_words(c))} statements checked, {len(bad)} differ")
    for b in bad:
        print("DIFFERS", b)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
