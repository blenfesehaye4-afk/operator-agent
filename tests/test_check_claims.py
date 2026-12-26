"""tools/check_claims.py: a gap that is not told, a file that is not there and a claim without a file are each found."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import check_claims as cc  # noqa: E402


def make(root, claims, gaps="| G1 | a gap |\n"):
    (root / "docs").mkdir(exist_ok=True)
    (root / "a").mkdir(exist_ok=True)
    (root / "a" / "x.json").write_text("1")
    (root / "docs" / "KNOWN_GAPS.md").write_text(gaps)
    (root / "CLAIMS.md").write_text(claims)
    return cc.problems(root)


GOOD = "| 1 | Five of five | `a/x.json`, `work/run/state.db` |\n\n## Known gaps (1 open)\n\n| G1 | a gap |\n"


def test_all_is_well(tmp_path):
    assert make(tmp_path, GOOD) == []


def test_what_is_missing_is_named(tmp_path):
    assert make(tmp_path, GOOD, "| G1 | a gap |\n| F2b | another |\n") == ["gap F2b is not in CLAIMS.md"]
    assert make(tmp_path, GOOD.replace("a/x.json", "a/y.json")) == ["CLAIMS.md: `a/y.json` is not there"]
    assert make(tmp_path, GOOD.replace("`a/x.json`, ", "")) == ["claim 1 names no kept file: Five of five"]
    (tmp_path / "RESULTS.md").write_text("See `a/z.md` and `a/*.json` and `http://a/b.md`.")
    assert make(tmp_path, GOOD) == ["RESULTS.md: `a/z.md` is not there"]


def test_what_counts_as_a_file():
    assert cc.paths("`a/b.py: there`, `a/b.py::test_x`, `tools/x.py --check`, `x.py`, `a/`, `/etc/x.md`, `a or b/c`") == ["a/b.py", "a/b.py", "tools/x.py", "a/"]
