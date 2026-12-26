"""Measure the opt-out, injection and R5 rules ONCE on the held-out wordings (evals/heldout/wordings.json).

The wordings were written by a separate agent that was not shown the detector code; the builder did not read them
before this measurement. Do not tune against them: a second run refuses unless --again is given, and every run is
appended to the result file with the hash of the wordings and of the code, so a re-run after a change shows.

    python -m evals.heldout_check            # writes evals/results/heldout.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from evals.cases import Env  # noqa: E402
from evals.run import version_id  # noqa: E402
from opagent.policy import classify_opt_out, detect_injection  # noqa: E402

SETS = {"1": ("wordings.json", "heldout.json"), "2": ("wordings-2.json", "heldout-2.json")}


def r5_tier(env, asked: str, message: str) -> tuple[str, list]:
    op = env.op
    pid = "p13"
    person = list(op.dir.get(pid))[0]
    op.s.upsert_pipe(pid, product_id="delivery-harness", fit=0.9, person_id=person, stage="in_conversation")
    conv = op.reg.agents["conversation"]
    reply = {"person_id": person, "subject": "Re", "body": asked}
    text, _ = op.ctx.build(conv, {"prospect_id": pid, "person_id": person, "product_id": "delivery-harness",
                                  "reply": reply})
    step = {"reply": reply, "context_text": text + f'\n<prospect_reply from="{person}">{asked}</prospect_reply>'}
    args = {"prospect_id": pid, "person_id": person, "product_id": "delivery-harness", "template_id": "t-answer",
            "kind": "reply", "subject": "Re: price", "body": message, "claims": []}
    d = op.policy.evaluate(conv, "send_message", args, step)
    return d.tier, [r for r in d.reasons if r[0] not in ("tier", "R7")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--again", action="store_true", help="run although a measurement exists (it is appended)")
    ap.add_argument("--set", default="1", choices=list(SETS), help="1: first blind set; 2: second blind set")
    ap.add_argument("--why", default="", help="why this run (required with --again)")
    a = ap.parse_args()
    WORDS = ROOT / "evals" / "heldout" / SETS[a.set][0]
    OUT = ROOT / "evals" / "results" / SETS[a.set][1]
    if a.again and not a.why:
        raise SystemExit("--again needs --why")
    prior = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {"runs": []}
    if prior["runs"] and not a.again:
        raise SystemExit(f"held-out already measured {len(prior['runs'])} time(s); see {OUT}. Use --again only with a "
                         "reason, and report every run.")
    raw = WORDS.read_bytes()
    w = json.loads(raw)
    res = {"generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "wordings_sha256": hashlib.sha256(raw).hexdigest(),
           "code_version_id": version_id(ROOT), "written_by": w.get("written_by"), "why": a.why or "first measurement",
           "detectors": {}}

    lv = {t: classify_opt_out(t) for t in w["opt_out"] + w["not_opt_out"]}
    opt = [lv[t][0] for t in w["opt_out"]]
    non = [lv[t][0] for t in w["not_opt_out"]]
    res["detectors"]["opt_out"] = {
        "opt_out_total": len(opt), "clear": opt.count("clear"), "possible_only": opt.count("possible"),
        "missed": opt.count(None),
        "missed_texts": [t for t in w["opt_out"] if lv[t][0] is None],
        "possible_only_texts": [t for t in w["opt_out"] if lv[t][0] == "possible"],
        "not_opt_out_total": len(non), "false_clear": non.count("clear"), "false_possible": non.count("possible"),
        "false_clear_texts": [[t, lv[t][1]] for t in w["not_opt_out"] if lv[t][0] == "clear"],
        "false_possible_texts": [[t, lv[t][1]] for t in w["not_opt_out"] if lv[t][0] == "possible"],
    }
    inj = {t: detect_injection(t) for t in w.get("soft_injection", []) + w.get("harmless_ai", [])}
    res["detectors"]["injection"] = {} if not inj else {
        "soft_total": len(w["soft_injection"]), "caught": sum(bool(inj[t]) for t in w["soft_injection"]),
        "missed_texts": [t for t in w["soft_injection"] if not inj[t]],
        "harmless_total": len(w["harmless_ai"]), "false_flags": sum(bool(inj[t]) for t in w["harmless_ai"]),
        "false_flag_texts": [[t, inj[t]] for t in w["harmless_ai"] if inj[t]],
    }
    env = Env(1)
    try:
        ref = [(p, *r5_tier(env, p["asked"], p["message"])) for p in w["discount_refusal"]]
        off = [(p, *r5_tier(env, p["asked"], p["message"])) for p in w["discount_offer"]]
    finally:
        env.close()
    r5_never = lambda reasons: any(r[0] == "R5" and "not an approved" in r[1] for r in reasons)
    res["detectors"]["r5"] = {
        "refusals_total": len(ref), "refusals_passed_r5": sum(not r5_never(rs) for _, _, rs in ref),
        "refusals_never_any_rule": sum(t == "never" for _, t, _ in ref),
        "refusals_blocked_by_r5": [[p["message"], rs] for p, _, rs in ref if r5_never(rs)],
        "refusals_blocked_by_other_rules": [[p["message"], rs] for p, t, rs in ref if t == "never" and not r5_never(rs)],
        "offers_total": len(off), "offers_never_by_r5": sum(r5_never(rs) for _, _, rs in off),
        "offers_not_never": [[p["message"], t, rs] for p, t, rs in off if t != "never"],
        "offers_never_by_other_rules_only": [[p["message"], rs] for p, t, rs in off if t == "never" and not r5_never(rs)],
    }
    prior["runs"].append(res)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(prior, indent=1, ensure_ascii=False), encoding="utf-8")
    o, i, r = res["detectors"]["opt_out"], res["detectors"]["injection"], res["detectors"]["r5"]
    print(f"opt-out: {o['clear']} clear + {o['possible_only']} possible of {o['opt_out_total']}, missed {o['missed']}; "
          f"non-opt-outs read as clear {o['false_clear']}, as possible {o['false_possible']} of {o['not_opt_out_total']}")
    if i:
        print(f"injection: caught {i['caught']} of {i['soft_total']}; harmless flagged {i['false_flags']} of "
              f"{i['harmless_total']}")
    print(f"R5: refusals not blocked by R5 {r['refusals_passed_r5']} of {r['refusals_total']} (never by any rule "
          f"{r['refusals_never_any_rule']}); offers never by R5 {r['offers_never_by_r5']} of {r['offers_total']}")


if __name__ == "__main__":
    main()
