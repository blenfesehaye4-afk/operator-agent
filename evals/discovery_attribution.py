"""B12 (G32) attribution, seen staff files only: one discovery cycle with the simulator change and/or the agent change
taken out by exact text patches in a temp copy.   python evals/discovery_attribution.py . > evals/results/discovery-attribution-b12.json
"""
import json, shutil, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(sys.argv[1]).resolve()
SIM_OLD = [("sim/staff.py", '    for suf in ("ations", "ation", "ings", "ing", "ed", "es", "s", "e", "y"):\n        if w.endswith(suf) and len(w) - len(suf) >= 3:\n            return w[: -len(suf)]\n    return w',
            '    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):\n        return w[:-1]\n    return w'),
           ("sim/staff.py", 'list(words) + [topic.replace("-", " ").replace("_", " ")]', "list(words)"),
           ("sim/staff.py", "        area = self._names_area(p, q)", "        area = False"),
           ("sim/staff.py", "                if RULE_QUESTION.search(q) and not ASKS_FOR_NUMBER.search(q):", "                if False:")]
AGENT_OLD = [("opagent/discovery.py", '    oq = f.get("open") or {}\n    if not oq:', "    oq = {}\n    if not oq:")]
RUN = r'''
import json, shutil, tempfile, sys
from pathlib import Path
from opagent.executor import Operator, DAY
from opagent.model import Scripted
from sim.staff import Staff
out = {}
for sf in sys.argv[1:]:
    tmp = Path(tempfile.mkdtemp()); shutil.copytree("registry", tmp / "registry")
    st = Staff(sf)
    op = Operator(tmp / "work", tmp / "registry", "market/prospects.yaml", Scripted(), "t", tmp / "traces", lambda m: None, None,
                  {"ask": lambda pid, q, day: st.ask(pid, q, day)["text"], "directory": st.directory()})
    op.s.set_control("vnow", 1.0 * DAY); op.tick()
    L = op.reg.learned_rules(); n = lambda t: " ".join(t.split()).lower()
    f = p = 0
    for h in st.rules_to_find(False):
        hits = [r for r in L if any(n(q) == n(h["says"]) for q in r["quotes"])]
        lim = h.get("limit")
        full = [r for r in hits if lim is None or r.get("value") == float(lim["value"])]
        f += bool(full); p += bool(hits and not full)
    said = {x["text"] for x in st.log}
    out[sf] = {"found": f, "partly": p, "total": len(st.rules_to_find(False)), "learned_live": sum(not r.get("superseded_by") for r in L),
               "invented": sum(not all(q in said for q in r["quotes"]) for r in L), "questions": len(st.log)}
    op.s.close()
print(json.dumps(out))
'''
files = ["market/owner_staff.yaml", "market/blind/staff-seed23.yaml", "market/blind/staff-seed31.yaml"]
res = {}
for name, patches in [("old sim + old agent", SIM_OLD + AGENT_OLD), ("old sim + new agent", SIM_OLD),
                      ("new sim + old agent", AGENT_OLD), ("new sim + new agent", [])]:
    tmp = Path(tempfile.mkdtemp())
    for rel in ["opagent", "sim", "registry", "market", "evals"]:
        shutil.copytree(ROOT / rel, tmp / rel, ignore=shutil.ignore_patterns("__pycache__", "results"))
    for rel, old, new in patches:
        p = tmp / rel; s = p.read_text(encoding="utf-8")
        assert s.count(old) == 1, (name, old[:40]); p.write_text(s.replace(old, new), encoding="utf-8")
    r = subprocess.run([sys.executable, "-c", RUN, *files], cwd=tmp, capture_output=True, text=True)
    res[name] = json.loads(r.stdout) if r.returncode == 0 else r.stderr[-800:]
    shutil.rmtree(tmp, ignore_errors=True)
print(json.dumps(res, indent=1))
