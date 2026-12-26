"""Run the promise tests and write the counts to evals/results/pytest.json (read by tools/gen_docs.py), so the
figure in the docs comes from a run, not from typing.

    python tools/run_tests.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    xml = Path(tempfile.mkdtemp()) / "junit.xml"
    t0 = time.time()
    rc = subprocess.run([sys.executable, "-m", "pytest", "-q", f"--junitxml={xml}"], cwd=ROOT).returncode
    suite = ET.parse(xml).getroot()
    suite = suite if suite.tag == "testsuite" else suite.find("testsuite")
    total, failures, errors, skipped = (int(suite.get(k, 0)) for k in ("tests", "failures", "errors", "skipped"))
    by_file: dict = {}
    for tc in suite.iter("testcase"):
        f = tc.get("classname", "").rsplit(".", 1)[-1] + ".py"
        bad = any(ch.tag in ("failure", "error") for ch in tc)
        d = by_file.setdefault(f, {"passed": 0, "failed": 0})
        d["failed" if bad else "passed"] += 1
    res = {"passed": total - failures - errors - skipped, "failed": failures + errors, "skipped": skipped,
           "total": total, "seconds": round(time.time() - t0, 1), "by_file": by_file,
           "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    out = ROOT / "evals" / "results" / "pytest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(f"pytest: {res['passed']} passed, {res['failed']} failed of {total} -> {out.relative_to(ROOT)}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
