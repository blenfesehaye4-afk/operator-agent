"""A measured "before" for the repairs that were made after graded run 1: each repair is taken out of today's code again (the entries "V6: 31" to "V6: 37" of tools/mutation_check.py), and its tests must fail.

    python tools/late_repairs.py [workers]          # writes evals/results/late-repairs.json

Every worker plays in a copy of its own, so the code here is never changed. The "after" is the same test files on the code as it is (evals/results/pytest.json)."""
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
sys.path.insert(0, str(ROOT / "tools"))
from mutation_check import MUTANTS  # noqa: E402

WHICH = re.compile(r"V6: 3[1-7] ")
TESTS = ["operator_endpoint/tests/test_graded_run_one.py", "operator_endpoint/tests/test_fifth_reading.py", "operator_endpoint/tests/test_month_world.py"]
OUT = ROOT / "evals" / "results" / "late-repairs.json"
LEAVE = shutil.ignore_patterns(".git", ".venv", "work", "traces", "records", "memory", "rehearsals", "__pycache__", ".pytest_cache")


def one(entry, copies: Queue) -> dict:
    name, rel, old, new = entry
    here = copies.get()
    p = here / rel
    src = p.read_bytes()
    try:
        text = src.decode("utf-8")
        if text.count(old) != 1:
            return {"repair": name, "file": rel, "result": "not applied: the text is not there once"}
        p.write_bytes(text.replace(old, new).encode("utf-8"))
        for t in TESTS:
            r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", t], cwd=here, capture_output=True, text=True, encoding="utf-8", errors="replace")
            bad = re.findall(r"^(?:FAILED|ERROR) (\S+)", r.stdout, re.M)
            if r.returncode == 1 and bad:
                return {"repair": name, "file": rel, "result": "fails without the repair", "test": bad[0]}
            if r.returncode not in (0, 1):
                return {"repair": name, "file": rel, "result": f"pytest ended with {r.returncode}"}
        return {"repair": name, "file": rel, "result": "these test files pass without it"}
    finally:
        p.write_bytes(src)
        copies.put(here)


def main(workers: int = 8) -> dict:
    todo, copies = [m for m in MUTANTS if WHICH.match(m[0])], Queue()
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(workers):
            shutil.copytree(ROOT, Path(tmp) / f"c{i}", ignore=LEAVE)
            copies.put(Path(tmp) / f"c{i}")
        rows = []
        with ThreadPoolExecutor(workers) as ex:
            for row in ex.map(lambda m: one(m, copies), todo):
                rows.append(row)
                print(row["result"], "|", row["repair"], "|", row.get("test", ""), flush=True)
    res = {"what": "each repair made after graded run 1, taken out of today's code again; run on its own test files", "tests": TESTS, "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "repairs": len(rows), "fail_without_it": sum(r["result"].startswith("fails") for r in rows), "rows": rows}
    OUT.write_text(json.dumps(res, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return res


if __name__ == "__main__":
    d = main(int(sys.argv[1]) if len(sys.argv) > 1 else 8)
    print(f"{d['fail_without_it']} of {d['repairs']} fail without the repair")
