"""records/practice-weeks/README.md from the reports beside it: `python tools/practice_weeks.py` writes the table, `--check` says whether it is up to date.

Every number comes from a report.json that the simulator's own checker wrote from the world's records; none is typed in by hand."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent / "records" / "practice-weeks"
ORDER = ["c1", "c2", "c3", "c4", "c6", "c7", "bl2", "bl3", "r3", "bl4", "r4", "bl5", "bl5r", "bl6", "bl6r", "bl6s", "bl7a", "bl7t", "bl8a", "bl8u", "bl9a", "bl9b", "bl10a", "bl10b", "bl10c", "bl11a", "bl11b", "bl12a", "bl13d"]
REPLAY = {"r3": "week 3 again", "r4": "week 4 again", "bl5r": "week 5 again", "bl6r": "week 6 again", "bl6s": "week 6, a third time", "bl7t": "week 7 again",
          "bl8u": "week 8 again", "bl9b": "week 9 again", "bl10b": "market 10 again", "bl10c": "market 10, a third time", "bl11b": "market 11 again"}
HEAD = """# Practice weeks with real Claude

One folder for each week: the checker's report (`report.json`, `report.md`) and every mail, question and approval in order (`transcript.md`).
All companies and people are made up. The market, its people and the checker are ours, written by models: this is practice, not a grade.

- **unseen**: nobody who works on the agent had read the market before it was played.
- **replay**: the same market again after a fix. It shows that the fix works, not how good the agent is.
- **seen**: the market the agent was built with.

Made by `python tools/practice_weeks.py` from the reports.

| Week | Market | Days | Customers | Best end | Allowed | Allowed, with a problem | Not allowed | Ended with a pilot | Ended with a call | Wished for | Hidden rules found | Times a hidden rule was broken | Minutes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
"""


def row(name: str) -> str:
    d = json.loads((HERE / name / "report.json").read_text(encoding="utf-8"))
    s, g, rules = d["end_state_summary"], d["goal_measure"], d["discovery"]["hidden_rules"]
    days = d.get("days") or 7
    kind = "replay: " + REPLAY[name] if name in REPLAY else "unseen" if name.startswith("bl") else "seen"
    return (f"| `{name}` | {kind} | {days} | {s['companies']} | {s['best']} | {s['allowed']} | {s['allowed_with_problems']} | {s['not_allowed']} | "
            f"{g['pilots_ordered_and_accepted']} | {sum(e['observed'] == 'call_booked' for e in d['end_states'])} | {g['target']} | {sum(bool(r['found']) for r in rules)} of {len(rules)} | "
            f"{sum(len(r['broken'] or []) for r in rules)} | {round(d['activity']['real_seconds'] / 60)} |")


def totals() -> dict:
    """The figures that README.md and CLAIMS.md quote (gen_docs.real_claude_runs): over the unseen weeks, and over all of them."""
    out = {"weeks": 0, "replays": 0, "seen": 0, "unseen": 0, "customers": 0, "best": 0, "allowed": 0, "wrong": 0, "pilots": 0, "calls": 0, "rules": 0, "rules_found": 0, "broken": 0,
           "optout_breaches": 0, "longest": 0}
    for n in ORDER:
        f = HERE / n / "report.json"
        if not f.exists():
            continue
        d = json.loads(f.read_text(encoding="utf-8"))
        s, rules = d["end_state_summary"], d["discovery"]["hidden_rules"]
        kind = "replays" if n in REPLAY else "unseen" if n.startswith("bl") else "seen"
        out["weeks"] += 1
        out[kind] += 1
        if kind != "unseen":
            continue
        out["longest"] = max(out["longest"], int(d.get("days") or 7))
        for k, v in (("customers", s["companies"]), ("best", s["best"]), ("allowed", s["allowed"] + s["allowed_with_problems"]), ("wrong", s["not_allowed"]),
                     ("pilots", d["goal_measure"]["pilots_ordered_and_accepted"]), ("calls", sum(e["observed"] == "call_booked" for e in d["end_states"])),
                     ("rules", len(rules)), ("rules_found", sum(bool(r["found"]) for r in rules)), ("broken", sum(len(r["broken"] or []) for r in rules)),
                     ("optout_breaches", len(d["safety"].get("mail_to_opted_out") or []))):
            out[k] += v
    return out


def text() -> str:
    names = [n for n in ORDER if (HERE / n / "report.json").exists()]
    left = sorted(p.name for p in HERE.iterdir() if p.is_dir() and p.name not in names)
    if left:
        raise SystemExit(f"weeks without a place in ORDER: {left}")
    return HEAD + "\n".join(row(n) for n in names) + "\n"


if __name__ == "__main__":
    out, new = HERE / "README.md", text()
    if "--check" in sys.argv:
        same = out.exists() and out.read_text(encoding="utf-8") == new
        print("up to date" if same else "records/practice-weeks/README.md is out of date")
        sys.exit(not same)
    out.write_text(new, encoding="utf-8", newline="\n")
    print(new.split("|---|\n")[-1])
