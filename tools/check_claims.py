"""Before a graded run or a hand-in: `python tools/check_claims.py`. (1) Is every gap of docs/KNOWN_GAPS.md in CLAIMS.md? (2) Does every file that the documents name as evidence exist? (3) Has every claim a
file? (4) Are the tables of the records the ones that their files give? A figure without a file must go, and a weakness that is not told must be told."""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ["CLAIMS.md", "README.md", "RESULTS.md", "OFFER.md", "AUTONOMY.md", "CONTEXT.md", "RULES.md", "FAILURES.md", "ARCHITECTURE.md", "CONTRIBUTION.md", "IMPLEMENTATION.md"]
NOT_KEPT = ("work/",)                     # (made again by a command, never part of the repository: a document may name it only beside a kept file)
ENDS = ("py", "md", "json", "jsonl", "yaml", "yml", "txt", "db", "sh", "log")


def paths(text: str) -> list[str]:
    """What stands in backticks and looks like a file or a folder of this project."""
    out = []
    for x in re.findall(r"`([^`\n]+)`", text):
        x = x.strip().split(" ")[0].split("::")[0].rstrip(":,;")
        if re.fullmatch(r"[\w.\-/*{}+]+", x) and ("/" in x and not x.startswith(("/", "http")) and (x.endswith("/") or x.rpartition(".")[2] in ENDS)):
            out.append(x)
    return out


def there(p: str, root: Path = ROOT) -> bool:
    p = re.sub(r"\{[^}]*\}", "*", p)
    return any(root.glob(p.rstrip("/"))) if "*" in p else (root / p).exists()


def problems(root: Path = ROOT) -> list[str]:
    out, claims = [], (root / "CLAIMS.md").read_text(encoding="utf-8")
    gaps = re.findall(r"^\| ([GF]\d+[a-z]?) \|", (root / "docs" / "KNOWN_GAPS.md").read_text(encoding="utf-8"), re.M)
    told = set(re.findall(r"^\| ([GF]\d+[a-z]?) \|", claims, re.M))
    out += [f"gap {g} is not in CLAIMS.md" for g in gaps if g not in told]
    for name in DOCS:
        text = (root / name).read_text(encoding="utf-8") if (root / name).exists() else ""
        out += [f"{name}: `{p}` is not there" for p in sorted(set(paths(text))) if not p.startswith(NOT_KEPT) and not there(p, root)]
    for row in re.findall(r"^\| (\d+ \|.*)\|$", claims.split("## Known gaps")[0].split("## The claims")[-1], re.M):
        cells = [x.strip() for x in re.split(r"(?<!\\)\|", row)]
        if not [p for p in paths(cells[-1]) if not p.startswith(NOT_KEPT)] and not re.search(r"`[A-Z_]+\.md`|[A-Z]+\.md", cells[-1]):
            out.append(f"claim {cells[0]} names no kept file: {cells[1][:80]}")
    for f in [root / d for d in DOCS] + sorted((root / "docs").rglob("*.md")) + [root / "records" / "graded-market" / "README.md"]:
        if f.exists() and re.search(r"\[RUN \d+: ", f.read_text(encoding="utf-8")):
            out.append(f"{f.relative_to(root).as_posix()}: a marked place still waits for a score")
    return out


def kept_out(root: Path = ROOT) -> list[str]:
    """A file that is on this computer but that git leaves out: a reader of the repository would not find it."""
    named = {(d, p) for d in DOCS for p in paths((root / d).read_text(encoding="utf-8") if (root / d).exists() else "") if "*" not in p and "{" not in p and not p.startswith(NOT_KEPT)}
    r = subprocess.run(["git", "check-ignore", "--stdin"], input="\n".join(sorted({p for _, p in named})).encode(), capture_output=True, cwd=root)
    out = set(r.stdout.decode().split("\n"))
    return [f"{d}: `{p}` is not in the repository (git leaves it out)" for d, p in sorted(named) if p in out]


if __name__ == "__main__":
    bad = problems() + kept_out()
    sys.path.insert(0, str(ROOT / "tools"))
    import graded_cost
    bad += [f"{p.name}: {x}" for p in sorted(graded_cost.OUT.glob("cost-run-*.json")) for x in graded_cost.check(json.loads(p.read_text(encoding="utf-8")))]
    for tool in ("practice_weeks", "month_plays", "practice_runs"):
        if subprocess.run([sys.executable, str(ROOT / "tools" / f"{tool}.py"), "--check"], capture_output=True).returncode:
            bad.append(f"the table of tools/{tool}.py is out of date")
    print("\n".join(bad) or "every gap is told, every named file is there, every claim has a file, every table is up to date")
    sys.exit(1 if bad else 0)
