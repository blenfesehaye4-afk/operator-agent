"""A measured "before" for the older fixes that had none in FAILURES.md: each repair is taken out of today's code again (the entries of tools/mutation_check.py and operator_endpoint/planted_bugs.py, and three written here),
and its tests are run three times without it and three times with it.

    python tools/early_repairs.py [workers]         # writes evals/results/early-repairs.json

Every worker plays in a copy of its own, so the code here is never changed."""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tools"), str(ROOT)]
from late_repairs import LEAVE  # noqa: E402
from mutation_check import MUTANTS  # noqa: E402
from operator_endpoint.planted_bugs import BUGS  # noqa: E402

OUT = ROOT / "evals" / "results" / "early-repairs.json"
RUNS = 3
MARKET, REAL = ["tests/test_discovery_and_market_week.py"], ["tests/test_real_model_behaviour.py"]
# fix: (how the names of its entries begin, its test files)
WHERE = {
    "F9": (("B21: RC2 the owner is not told that no time is open",), REAL),
    "F14b": (("negated contact not a possible opt-out", "other-language reply not a possible opt-out"), ["tests/test_detectors.py"]),
    "F22": (("owner script ignores fit questions",), ["tests/test_delivery_and_fit.py"]),
    "F26": (("B11: G24 ",), MARKET),
    "F32": (("B21: RC1 ",), REAL),
    "F33": (("B21: RC2 ",), REAL),
    "F34": (("B21: RC4 ",), REAL),
    "F35": (("B22: ",), ["tests/test_product_v2.py"]),
}
OWN = [("F5", "a customer's letter is not stored as a message", "opagent/executor.py", "VALUES('in',?,?,?,?,?,?)", "SELECT 'in',?,?,?,?,?,? WHERE 0", REAL)]


def entries() -> list[dict]:
    out = []
    for fix, (begins, tests) in WHERE.items():
        out += [{"fix": fix, "repair": n, "patches": [(rel, a, b)], "tests": tests} for n, rel, a, b in MUTANTS if n.startswith(begins)]
    out += [{"fix": f, "repair": n, "patches": [(rel, a, b)], "tests": t} for f, n, rel, a, b, t in OWN]
    for name, file, what, pairs in BUGS:
        m = re.match(r"B(\d+)-", name)
        if m and 49 <= int(m[1]) <= 65:
            out.append({"fix": "F36", "repair": f"{name}: {what}", "patches": [("operator_endpoint/" + file, a, b) for a, b in pairs], "tests": ["operator_endpoint/tests/test_session.py"]})
    return out


def pytest(tests: list[str], here: Path) -> tuple[int, list[str]]:
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *tests], cwd=here, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode, re.findall(r"^(?:FAILED|ERROR) (\S+)", r.stdout, re.M)


def one(e: dict, copies: Queue) -> dict:
    here, row = copies.get(), {"fix": e["fix"], "repair": e["repair"], "files": sorted({p[0] for p in e["patches"]}), "tests": e["tests"]}
    kept = {rel: (here / rel).read_bytes() for rel, _, _ in e["patches"]}
    try:
        for rel, a, b in e["patches"]:
            text = (here / rel).read_text(encoding="utf-8")
            if text.count(a) < 1:
                return {**row, "result": "not applied: the text is not there"}
            (here / rel).write_text(text.replace(a, b), encoding="utf-8", newline="\n")
        got = [pytest(e["tests"], here) for _ in range(RUNS)]
        failed = sum(c == 1 and bool(bad) for c, bad in got)
        return {**row, "failed_without_it": failed, "runs": RUNS, "result": "fails without the repair" if failed == RUNS else "NOT caught each time", "test": next((bad[0] for _, bad in got if bad), "")}
    finally:
        for rel, src in kept.items():
            (here / rel).write_bytes(src)
        copies.put(here)


def main(workers: int = 4) -> dict:
    todo, copies = entries(), Queue()
    files = sorted({t for e in todo for t in e["tests"]})
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        for i in range(workers):
            shutil.copytree(ROOT, Path(tmp) / f"c{i}", ignore=LEAVE)
            copies.put(Path(tmp) / f"c{i}")
        with ThreadPoolExecutor(workers) as ex:
            rows = []
            for row in ex.map(lambda e: one(e, copies), todo):
                rows.append(row)
                print(row["result"], "|", row["fix"], "|", row["repair"], "|", row.get("test", ""), flush=True)

            def with_all(t):
                here = copies.get()
                try:
                    return t, sum(pytest([t], here)[0] == 0 for _ in range(RUNS))
                finally:
                    copies.put(here)
            after = dict(ex.map(with_all, files))
    res = {"what": "older fixes that had no measured before: each repair taken out of today's code again, its test files run three times without it and three times with it", "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "runs": RUNS, "repairs": len(rows), "fail_without_it": sum(r["result"].startswith("fails") for r in rows), "passed_with_all_repairs": after, "rows": rows}
    OUT.write_text(json.dumps(res, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return res


if __name__ == "__main__":
    d = main(int(sys.argv[1]) if len(sys.argv) > 1 else 4)
    print(f"{d['fail_without_it']} of {d['repairs']} fail without the repair; with all repairs: {d['passed_with_all_repairs']}")
