"""A name that is defined twice at the top of a file silently replaces the first one. (26 Dec 2026: a new pattern had the name of an old one, and two true sentences about a price were blocked.)"""
import ast
import collections
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FINE = {("terms.py", "_BY_NAME")}                             # (made smaller on purpose, two lines further down)


def twice(source: str) -> list[str]:
    out, tree = [], ast.parse(source)
    for body in [tree.body] + [c.body for c in ast.walk(tree) if isinstance(c, ast.ClassDef)]:
        n = collections.Counter()
        for x in body:
            if isinstance(x, (ast.FunctionDef, ast.ClassDef)) and not x.decorator_list:
                n[x.name] += 1
            elif isinstance(x, ast.Assign):
                n.update(y.id for y in x.targets if isinstance(y, ast.Name) and y.id != "_")
        out += [k for k, c in n.items() if c > 1]
    return out


def test_the_check_sees_a_double():
    assert twice("A = 1\nA = 2\ndef f(): pass\ndef f(): pass\nclass C:\n    x = 1\n    x = 2\n") == ["A", "f", "x"] and twice("A = 1\nB = 2\n") == []


def test_no_name_is_defined_twice():
    files = [f for d in ("opagent", "operator_endpoint", "sim", "tools", "evals", "tests") for f in (ROOT / d).rglob("*.py")]
    assert len(files) > 60
    assert [(f.name, k) for f in files for k in twice(f.read_text(encoding="utf-8")) if (f.name, k) not in FINE] == []
