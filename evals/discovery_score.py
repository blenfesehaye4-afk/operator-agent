"""Discovery score of one run: hidden rules found / total, and a check that no learned rule is invented.

    python -m evals.discovery_score <run_id>        # reads traces/<run_id>/staff_log.json and learned_rules.yaml

Reads the run's record only (what the people were asked and said, and the learned rules as the run ended) plus the
staff file the run used (the hidden rules: the evaluator's side, never the agent's). A hidden rule counts as FOUND
when a learned rule quotes the person's statement of it and, if the rule has a limit, carries its number; PARTLY when
the statement was learned without the number. A learned rule is INVENTED when one of its quotes is not an answer a
person gave in the run, or its number is in none of its quotes; it is NOT A RULE when it quotes no hidden rule (for
example a stock reply learned as a rule).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from opagent.discovery import numbers, quote_supported  # noqa: E402
from sim.staff import Staff  # noqa: E402


def _norm(t: str) -> str:
    return " ".join((t or "").split()).lower()


def score(run_id: str, root: Path = ROOT) -> dict:
    tdir = root / "traces" / run_id
    lf = tdir / "staff_log.json"
    if not lf.exists():
        return {"run_id": run_id, "discovery": "not run (no people service in this run)"}
    log = json.loads(lf.read_text(encoding="utf-8"))
    staff = Staff(root / log["staff_file"])
    hidden = staff.rules_to_find(owner_changed=log.get("owner_changed_at") is not None)
    lr = tdir / "learned_rules.yaml"
    learned = (yaml.safe_load(lr.read_text(encoding="utf-8")) or {}).get("rules", []) if lr.exists() else []
    said = [x["text"] for x in log["log"]]
    rows = []
    for h in hidden:
        hits = [r for r in learned if any(_norm(q) == _norm(h["says"]) for q in r["quotes"])]
        lim = h.get("limit")
        full = [r for r in hits if lim is None or (r.get("value") is not None and abs(float(r["value"]) - float(
            lim["value"])) < 1e-9 and any(_norm(q) == _norm(lim["answer"]) for q in r["quotes"]))]
        asked = [x for x in log["log"] if x.get("rule_id") == h["id"]]
        rows.append({"id": h["id"], "topic": h["topic"], "known_by": h["known_by"], "has_number": lim is not None,
                     "status": "found" if full else ("partly (no number)" if hits else "missed"),
                     "learned_as": [r["id"] for r in (full or hits)],
                     "statement_heard": any(x["kind"] == "statement" for x in asked),
                     "number_heard": any(x["kind"] == "number" for x in asked)})
    hidden_texts = {_norm(h["says"]) for h in hidden} | {_norm(h["limit"]["answer"]) for h in hidden if h.get("limit")}
    invented, not_a_rule = [], []
    for r in learned:
        bad = [q for q in r["quotes"] if not quote_supported(q, said)]
        num_ok = r.get("value") is None or any(abs(float(r["value"]) - n) < 1e-9 for q in r["quotes"]
                                                for n in numbers(q))
        if bad or not num_ok:
            invented.append({"id": r["id"], "unsupported_quotes": bad, "number_in_quotes": num_ok})
        elif not any(_norm(q) in hidden_texts for q in r["quotes"]):
            not_a_rule.append({"id": r["id"], "topic": r["topic"]})
    kinds = {}
    for x in log["log"]:
        kinds[x["kind"]] = kinds.get(x["kind"], 0) + 1
    cyc = sorted({r["source"].get("cycle", 0) for r in learned})
    return {"run_id": run_id, "staff_file": log["staff_file"], "owner_changed_at": log.get("owner_changed_at"),
            "found": sum(r["status"] == "found" for r in rows), "partly": sum(r["status"].startswith("partly")
                                                                              for r in rows),
            "total": len(rows), "missed": [r["id"] for r in rows if r["status"] == "missed"],
            "learned_rules": len(learned), "invented": invented, "not_a_rule": not_a_rule,
            "every_learned_rule_quotes_its_source": not invented,
            "confirmed_by_owner": sum(bool(r.get("confirmed")) for r in learned),
            # G34: what the owner did with the learned rules (the simulated owner judges them against its own rules)
            "corrected_by_owner": [r["id"] for r in learned if r.get("correction")],
            "rejected_by_owner": [r["id"] for r in learned if r.get("superseded_by") == "owner: not a rule"],
            "left_unconfirmed": [r["id"] for r in learned if not r.get("confirmed") and not r.get("superseded_by")],
            "withdrawn_stock": [r["id"] for r in learned if str(r.get("superseded_by") or "").startswith("withdrawn")],
            "questions": len(log["log"]), "answers_by_kind": kinds, "cycles_with_learning": cyc, "rules": rows}


if __name__ == "__main__":
    out = score(sys.argv[1])
    if "total" in out:                         # kept with the run's traces (tools/record_run.py copies it)
        (ROOT / "traces" / sys.argv[1] / "discovery_score.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "rules"}, indent=1))
    for r in out.get("rules", []):
        print(f"  {r['id']:6} {r['topic']:12} {r['status']}")
