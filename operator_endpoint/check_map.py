"""Check the contract map before any Sim Hours call (free, offline).

    .venv\\Scripts\\python.exe -m operator_endpoint.check_map                       # the real map
    .venv\\Scripts\\python.exe -m operator_endpoint.check_map --map fixtures\\contract_map.fake.yaml
    .venv\\Scripts\\python.exe -m operator_endpoint.check_map --tools names.txt     # names copied from the contract page

Prints: the map loads and is consistent; every TODO-CONTRACT placeholder left; and, with --tools (a text file with one
tool name per line, or the JSON of a tools/list answer), every name in the map that the contract page does not list
and every listed name the map does not use. Exit code 0 only when nothing is left to fill.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .contract import SERVICE_OPS, Contract, ContractError

PKG = Path(__file__).resolve().parent


def _names(path: Path) -> set[str]:
    text = path.read_text(encoding="utf-8").strip()
    try:
        data = json.loads(text)
        tools = data.get("result", data).get("tools", data) if isinstance(data, dict) else data
        return {t["name"] if isinstance(t, dict) else str(t) for t in tools}
    except ValueError:
        return {line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--map", default=str(PKG / "contract_map.yaml"))
    ap.add_argument("--tools", help="tool names from the Sim Hours contract page (one per line, or tools/list JSON)")
    a = ap.parse_args(argv)
    try:
        c = Contract.load(a.map)
    except ContractError as e:
        print(f"MAP ERROR: {e}")
        return 2
    print(f"map {a.map}: loads, contract {c.version}")
    print(f"inbound tools (Sim Hours calls us): {[t['name'] for t in c.inbound_tools()]}")
    out = {f"{s}.{op}": (c.outbound.get(s) or {}).get(op, {}).get("tool") for s in SERVICE_OPS for op in SERVICE_OPS[s]
           if c.has(s, op)}
    print(f"outbound ops (we call Sim Hours): {out}")
    missing = [f"{s}.{op}" for s in SERVICE_OPS for op in SERVICE_OPS[s] if not c.has(s, op)]
    print(f"ops not in the map (never called): {missing}")
    left = c.unresolved()
    print(f"{len(left)} TODO-CONTRACT placeholders left")
    for x in left:
        print("  ", x)
    if a.tools:
        listed = _names(Path(a.tools))
        used = {t["name"] for t in c.inbound_tools()} | {v for v in out.values() if v}
        print(f"names in the map but not on the contract page: {sorted(used - listed)}")
        print(f"names on the contract page the map does not use: {sorted(listed - used)}")
    return 0 if not left else 1


if __name__ == "__main__":
    sys.exit(main())
