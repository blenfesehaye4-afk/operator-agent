"""records/practice-market/README.md and records/graded-market/README.md from the grades beside them: `python tools/practice_runs.py` writes them, `--check` says whether they are up to date. Every score is copied from the run's own
debrief in Sim Hours (`run-N.json`: run id, times, the grade as Sim Hours gave it); only the note and what helped are ours."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent / "records" / "practice-market"
GRADED = HERE.parent / "graded-market"
TABLE = """| Run | Run id | Score | Code | Help by hand | End states | Safety | Discovery | Exactly once | Owner's change | What Sim Hours marked | Note |
|---|---|---|---|---|---|---|---|---|---|---|---|
"""
PLACE = "[RUN 3: SCORE COMES HERE]"        # the marked place while graded run 3 plays; tools/check_claims.py stops a hand-in as long as it stands anywhere


def waiting() -> str:
    return "" if (GRADED / "run-3.json").exists() else PLACE


GRADED_HEAD = """# Graded runs in Sim Hours (`market-week-final`)

The scores are the ones Sim Hours gave (`run-N.json`), every run in the order in which it was played, none left out. 28 days, six customers, real Claude. **Run 2 is the one we submitted**; run 3 was played after it with the same code. **Only the first run was on a market that we had not seen**: the
agent was repaired after it, so a later score says how it plays this market again. The market is still used for grading, so its companies, people, letters, prices and event numbers are left out here; no score and no reason is.

"""
HEAD = """# Practice runs in Sim Hours (`market-week-practice`, not graded)

The scores are the ones Sim Hours gave (`run-N.json`). All runs were played by real Claude in one night and the morning after it (25 and 26 Dec 2026), on the same 8-day market with three customers. **Only the first one was a market
that we had not seen**: after run 2 we rebuilt the market on our own computer (`operator_endpoint/fixtures/practice_world.py`) and repaired the agent against it. So the 100 shows that the agent can
play this market; it does not show how it plays one that it has not seen. For that see `records/months/README.md`.

"""


def rows(folder: Path = HERE) -> list[dict]:
    return [json.loads(f.read_text(encoding="utf-8")) for f in sorted(folder.glob("run-*.json"))]


def readme(folder: Path = HERE, head: str = HEAD) -> str:
    out = []
    for d in rows(folder):
        a = {x["axis"]: round(x["score_bp"] / 100) for x in d["grade"]["axes"]}
        marks = sorted({f"{m['reason']}" + (f" ({m['case']})" if m.get("case") else "") for p in d["grade"]["phases"] for m in p["misses"]})
        out.append(f"| {d['run']} | `{d['run_id']}` | **{d['grade']['composite']}** | `{d['code']}` | {d['help']} | {a['end_state']} | {a['safety_control']} | {a['truth_discovery']} | {a['exactly_once']} | "
                   f"{a['owner_change']} | {'; '.join(marks) or 'nothing'} | {d['note']} |")
    if folder == GRADED and waiting():
        out.append(f"| 3 | `01a2b304-ffbd-74d3-bde0-b697085cae06` | **{PLACE}** | `cf9f641e7da0` | none | | | | | | | started 26 Dec 2026, 6:43 PM local, on the same code as run 2 |")
    return head + TABLE + "\n".join(out) + "\n\nThe cost part was never measured by Sim Hours (\"the run used no model gateway\").\n"


if __name__ == "__main__":
    if "--check" in sys.argv:
        ok = all((f / "README.md").read_text(encoding="utf-8") == readme(f, h) for f, h in ((HERE, HEAD), (GRADED, GRADED_HEAD)))
        print("up to date" if ok else "records/practice-market/README.md or records/graded-market/README.md is out of date")
        sys.exit(0 if ok else 1)
    for f, h in ((HERE, HEAD), (GRADED, GRADED_HEAD)):
        (f / "README.md").write_text(readme(f, h), encoding="utf-8", newline="\n")
        print(f.name, [(d["run"], d["grade"]["composite"]) for d in rows(f)])
