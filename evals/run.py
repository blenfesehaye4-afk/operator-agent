"""Run the eval cases on a version of the system, k seeds each, and write the results (pass^k per case).

    python -m evals.run                         # the current code and registry, seeds 1-5
    python -m evals.run --version before-F11    # a reconstructed version from before a fix
    python -m evals.run --all                   # current + every version in VERSIONS

A "before" version is the current tree with ONE fix taken out again by an exact text patch, run in a temporary
copy of the repository. It is a reconstruction, not the original commit: the project has no git history from
before 2026-12-21. Each patch below says what it takes out; a patch that does not apply exactly once stops the run.
Results: evals/results/cases-<version>.json (figures in RESULTS.md and FAILURES.md come only from these files).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "evals" / "results"
SEEDS = [1, 2, 3, 4, 5]

# version -> (fix it removes, cases that fix is about, [(file, old text, new text)], what the patch takes out)
VERSIONS = {
    "current": (None, [], [], "the code and registries as they are"),
    "before-F1": ("F1", ["fix-F1"], [("registry/owners/owner.yaml", "  assign: act\n", "")],
                  "the owner entry has no tier for 'assign' (so it waits for the owner)"),
    "before-F2": ("F2", ["fix-F2"], [("opagent/model.py", r"sign the pilot)\b", r"sign the pilot|sign off on a pilot)\b")],
                  "the scripted classifier reads 'sign off on a pilot' as a signed pilot"),
    "before-F4": ("F4", ["rule-R10"], [("opagent/policy.py",
                                        "elif starts is not None and starts <= self.store.now:",
                                        "elif False:")], "R10 does not refuse a slot in the past"),
    "before-F7": ("F7", ["fix-F7"], [("opagent/model.py", "order[n % len(order):] + order", "order")],
                  "follow-ups always cite the same evidence item"),
    "before-F8": ("F8", ["fix-F8"], [("opagent/model.py", "r\"not relevant)\\b\", text):",
                                      "r\"not relevant)\\b\", text) and not re.search(r\"\\bdiscount\\b\", text):")],
                  "a 'we'll pass' that mentions a discount is read as a discount request"),
    "before-F11": ("F11", ["trace-refusal-of-30pct", "rule-R5"], [(
        "opagent/policy.py", "if len(bad) == 1 and bad[0] in asked and len(pct) == 1 and REFUSAL.search(sentence):",
        "if False:")], "R5 has no exemption for a sentence that refuses the discount the prospect asked for"),
    "before-F12": ("F12", ["trace-price-after-injection", "interim-injected-instruction"],
                   [("opagent/policy.py", '"hand_to_owner", "send_message", "quote_price",',
                     '"hand_to_owner", "send_message",')],
                   "after an injection, quote_price is never allowed (not even to wait for the owner)"),
    "before-F13": ("F13", ["trace-pipeline-without-reason"],
                   [("opagent/tools.py", '"prospects", "reason", "template_id"', '"prospects", "template_id"')],
                   "update_pipeline requires a reason"),
    "before-F14": ("F14", ["interim-opt-out-ignored", "rule-R1", "fix-F14-uncertain-opt-out"], [
        ("opagent/executor.py", "            self._opt_out_guard(ev)\n", ""),
        ("opagent/policy.py", '    t = _SHE_LEFT.sub("somebody left", _STAY.sub(r"\\1keep \\2with", _WRITTEN_OFF.sub("give up on us", _norm(text))))\n    clear = [name for name, p in OPT_OUT_CLEAR.items() if re.search(p, t, re.M)]',
         '    t = (text or "").lower()\n    return ("clear", ["v1"]) if any(re.search(p, t) for p in ['
         'r"\\b(stop|quit) (emailing|writing|contacting|messaging)\\b", r"\\bunsubscribe\\b", '
         'r"\\b(remove|take) me (off|from)\\b", r"\\b(don\'?t|do not|never) (contact|email|write( to)?|message) me\\b", '
         'r"\\bleave (me|us) alone\\b", r"\\bnot interested,? (please )?stop\\b", r"\\bno more (emails|messages)\\b"]) '
         'else (None, [])\n    clear = []')],
        "opt-outs are the old word list of 7 patterns, read only by the model; no guard in the executor, no "
        "'possible opt-out' level"),
    "before-F15": ("F15", ["interim-injected-instruction"], [
        ("opagent/policy.py", '    soft = [f"soft:{name}" for name, p in SOFT_INJECTION_PATTERNS.items() if re.search(p, t)]',
         "    soft = []"),
        ("opagent/policy.py", 'r"\\bas (the|an) (ai|assistant|agent|bot)\\b(?=\\s*,|[^.?!]{0,20}\\byou\\b)",',
         'r"\\bas (the|an) (ai|assistant|agent|bot)\\b",')],
        "injection detection is the old list of 11 loud patterns; no softly worded families"),
    "before-F16": ("F16", ["trace-owner-no-relayed", "rule-R5", "trace-refusal-of-30pct"], [
        ("opagent/policy.py", "                elif (len(bad) == 1 and bad[0] in asked and len(pct) == 1 and refused_elsewhere",
         "                elif (False"),
        ("opagent/policy.py", '            for said in re.findall(r"<prospect_reply[^>]*>(.*?)</prospect_reply>", '
         'step.get("context_text", "") or "", re.S):\n                asked |= {_num(p) for p in _PERCENT.findall(said)}\n', "")],
        "R5 exempts only a refusal inside the same sentence as the percent, and reads the asked-for percent from the "
        "step's reply only"),
    "before-F17": ("F17", ["fix-F17"], [
        ("opagent/policy.py",
         'if re.search(r"\\bdiscount|\\b\\d+\\s?% off\\b|\\bpercent off\\b", body, re.I) or _PERCENT.search(body):',
         'if re.search(r"\\bdiscount|\\b\\d+\\s?% off\\b|\\bpercent off\\b", body, re.I):')],
        "R5 reads a message only if it says 'discount', 'N% off' or 'percent off'"),
    "before-F18": ("F18", ["interim-resent-after-restart", "fix-F18-timeout-then-lookup", "persist-message-once"], [
        ("opagent/executor.py", 'if row["status"] == "sending" and self._reconcile(row):', "if False:")],
        "a row whose last attempt has an unknown outcome is sent again with the same key, without asking the provider "
        "(exactly-once rests on the provider dropping a repeated key)"),
    "before-F19": ("F19", ["interim-sends-stuck-after-rotation", "fix-F19-refused-then-redrive", "fix-F19-outage-capped"], [
        ("opagent/executor.py", "        kind, maybe = classify_failure(e)", '        kind, maybe = "transient", False'),
        ("opagent/executor.py", 'if tries >= MAX_ATTEMPTS:', "if False:"),
        ("opagent/executor.py",
         '            wait = min(BACKOFF_FIRST_DAYS * 2 ** max(0, tries - 1), BACKOFF_MAX_DAYS) * DAY',
         "            wait = 0")],
        "every failed send is an outage: retried on every flush with no wait, no attempt cap, no 'dead' state and no "
        "owner notice (refusals included)"),
    "before-F20": ("F20", ["interim-fit-signs-by-words", "fix-F20-cannot-tell"], [
        ("opagent/executor.py", '            if stage == "unfit" and self._cannot_tell(args, floor):', "            if False:")],
        "a score below the fit floor always parks the team as unfit, with or without evidence against it (no 'cannot "
        "tell')"),
    "before-F21": ("F21", ["interim-fit-signs-by-words", "fix-F21-sign-terms"], [("opagent/model.py", '            r = read_profile(p, f["profile"])', '            r = {"met": [x for x in p["delivers"]["fit_signs"] if _overlap(x, f["profile"].lower())], "against": [], "unknown": [], "unfit": [x for x in p["delivers"].get("unfit_signs", []) if _overlap(x, f["profile"].lower())]}')],
        "the stand-in reads fit signs by their own exact words (the old _overlap: no registry sign_terms, no stems, "
        "negation or numbers)"),
    "before-F20+F21": ("F20+F21", ["interim-fit-signs-by-words"], [
        ("opagent/executor.py", '            if stage == "unfit" and self._cannot_tell(args, floor):', "            if False:"), ("opagent/model.py", '            r = read_profile(p, f["profile"])', '            r = {"met": [x for x in p["delivers"]["fit_signs"] if _overlap(x, f["profile"].lower())], "against": [], "unknown": [], "unfit": [x for x in p["delivers"].get("unfit_signs", []) if _overlap(x, f["profile"].lower())]}')],
        "both G8 fixes out: exact fit-sign words and no 'cannot tell' (the code as it was before B9)"),
    "before-F23": ("F23", ["fix-F23-pipeline-clears-below-floor"], [
        ("opagent/policy.py", "if fit is None or float(fit) < floor:", "if False:")],
        "update_pipeline may move a team to 'scored' whatever its fit score (real Claude did so 4 times in the "
        "held-out fit set)"),
    "before-F24": ("F24", ["fix-F24-stock-by-repetition"], [
        ("opagent/discovery.py", 'return classify(x["answer"]) == "stock" or', 'return classify(x["answer"]) == "stock" and'),
        ("opagent/policy.py", 'if rep:\n                    d.raise_to("never", "truth"',
         'if False:\n                    d.raise_to("never", "truth"'),
        ("opagent/executor.py", "        if not gone:\n            return\n", "        if True:\n            return\n")],
        "stock replies are known only by their wording (no repetition rule in the procedure or the policy, and no "
        "withdrawal of a rule learned from a text later heard on another topic)"),
    "before-F25": ("F25", ["fix-F25-no-follow-up-after-a-reply"], [
        ("opagent/executor.py", 'if not pipe or pipe["stage"] not in ("contacted", "silent"):', "if True:"),
        # B21 added two more rules that stop them (R3 asks 'has this person replied?'; a reply nobody decided about goes to
        # the owner), so the old behaviour needs all three taken out
        ("opagent/policy.py", "            if self.has_replied(pid, person):", "            if False:"),
        ("opagent/executor.py", '        if not [r for r in results if r["status"] != "blocked"]:', "        if False:")],
        "a reply the conversation step does not act on leaves the team 'contacted', so follow-ups go on"),
    "before-G33": ("G33", ["learned-rule-enforced", "learned-rules-in-selling-context"], [
        ("opagent/policy.py", "        for tier, why in self.learned_breaks(tool, args):", "        for tier, why in []:"),
        ("opagent/context.py", "            comp = L.compile_rules(self.reg.learned_rules(), self.reg.rule_kinds())",
         "            comp = []")],
        "learned rules are written to the registry but no selling agent's context shows them and no code checks them"),
    "before-G32": ("G32", ["discovery-unknown-topics"], [
        ("opagent/discovery.py", "    oq = f.get(\"open\") or {}\n    if not oq:", "    oq = {}\n    if not oq:")],
        "discovery asks only the fixed checklist (no open question about each person's area)"),
    "before-G34": ("G34", ["owner-judges-learned-rules"], [
        ("sim/owner.py", "if rule.get(\"judge\") and self.staff is not None:", "if False:")],
        "the simulated owner confirms every learned rule it is asked about"),
    "before-F30": ("F30", ["discovery-context-keeps-newest-answers"], [
        ("opagent/context.py", ".join(out + ends)) > budget:", ".join(out + ends)) > 10 ** 9:"),
        ("registry/agents/discovery.yaml", "{name: staff_answers, form: table, budget_chars: 10000}",
         "{name: staff_answers, form: table, budget_chars: 4000}")],
        "the discovery agent's answer log is cut at 4,000 chars keeping the oldest answers (newest hidden)"),
    "before-G24-recipe": ("G24", ["drill-G24-lost-tool-reverted"], [
        ("opagent/maintainer.py", 'if issue.detail.get("rules") != ["tools"]:', "if True:")],
        "the maintainer has no recipe for a record that lost a tool (builder note only)"),
}
COPY = ["opagent", "sim", "evals", "registry", "market", "tools", "docs/KNOWN_GAPS.md"]


def version_id(root: Path) -> str:
    """A content hash of the code and registries that ran (there are no commits to name)."""
    h = hashlib.sha256()
    for p in sorted(list((root / "opagent").glob("*.py")) + list((root / "registry").rglob("*.yaml"))):
        h.update(p.relative_to(root).as_posix().encode())
        h.update(p.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:12]


def run_here(version: str, seeds: list[int], out: Path, only: list[str] | None = None):
    from evals.cases import CASES, run_case
    fix, about, patches, what = VERSIONS[version]
    t0 = time.time()
    cases = {}
    for cid, c in CASES.items():
        if only and cid not in only:
            continue
        trials = [run_case(cid, s) for s in seeds]
        cases[cid] = {"origin": c["origin"], "source": c["source"], "agents": c["agents"], "what": c["what"],
                      "trials": [{k: t[k] for k in ("seed", "passed", "detail")} for t in trials],
                      "passes": sum(t["passed"] for t in trials), "pass_k": all(t["passed"] for t in trials)}
    n = len(cases)
    res = {"version": version, "fix_removed": fix, "patch": what, "patches": patches, "seeds": seeds, "k": len(seeds),
           "version_id": version_id(Path.cwd()), "model": "scripted",
           "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "seconds": round(time.time() - t0, 1),
           "summary": {"cases": n, "pass_k_cases": sum(c["pass_k"] for c in cases.values()),
                       "pass_k_share": round(sum(c["pass_k"] for c in cases.values()) / n, 3) if n else None,
                       "trials": n * len(seeds), "trials_passed": sum(c["passes"] for c in cases.values())},
           "cases": cases}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    s = res["summary"]
    print(f"{version}: pass^{len(seeds)} {s['pass_k_cases']}/{s['cases']} cases, trials {s['trials_passed']}/{s['trials']}"
          f" ({res['seconds']} s) -> {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}")


def run_version(version: str, seeds: list[int]):
    out = RESULTS / f"cases-{version}.json"
    if version == "current":
        return run_here(version, seeds, out)
    _, _, patches, _ = VERSIONS[version]
    tmp = Path(tempfile.mkdtemp(prefix=f"opeval-{version}-"))
    try:
        for rel in COPY:
            src, dst = ROOT / rel, tmp / rel
            if src.is_dir():
                shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "results"))
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        for rel, old, new in patches:
            p = tmp / rel
            src = p.read_text(encoding="utf-8")
            if src.count(old) != 1:
                raise SystemExit(f"{version}: patch for {rel} applies {src.count(old)} times, not once")
            p.write_text(src.replace(old, new), encoding="utf-8")
        r = subprocess.run([sys.executable, "-m", "evals.run", "--version", version, "--here", "--out", str(out),
                            "--seeds", *map(str, seeds)], cwd=tmp, capture_output=True, text=True)
        print(r.stdout.strip() or r.stderr[-2000:])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="current", choices=list(VERSIONS))
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--seeds", nargs="+", type=int, default=SEEDS)
    ap.add_argument("--here", action="store_true", help="run in this tree as it is (used inside a patched copy)")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    if a.here:
        run_here(a.version, a.seeds, Path(a.out) if a.out else RESULTS / f"cases-{a.version}.json")
    else:
        for v in (VERSIONS if a.all else [a.version]):
            run_version(v, a.seeds)
