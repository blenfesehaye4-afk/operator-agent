#!/usr/bin/env python3
"""Build the interim upload bundle: world.yaml plus the active scenarios (folders without RETIRED.md).

    .venv/Scripts/python.exe interim/make_package.py

Writes interim/dist/interim-package.zip and prints what went in, with sha256 of each file. It never
calls Sim Hours. The zip holds sealed halves (sealed.yaml, rubric.yaml): upload it only through the Sim
Hours authoring tools, never attach it to a chat, an issue or a PR. Run check_local.py first.
"""

from __future__ import annotations

import hashlib
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "dist" / "interim-package.zip"
FILES = ("scenario.yaml", "sealed.yaml", "rubric.yaml")


def main() -> int:
    entries: list[tuple[Path, str]] = [(HERE / "world.yaml", "world.yaml")]
    for sdir in sorted((HERE / "scenarios").iterdir()):
        if not sdir.is_dir() or (sdir / "RETIRED.md").exists():
            continue
        for name in FILES:
            p = sdir / name
            if not p.exists():
                print(f"missing {p}")
                return 1
            entries.append((p, f"scenarios/{sdir.name}/{name}"))
    OUT.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        for p, arc in entries:
            data = p.read_bytes()
            z.writestr(zipfile.ZipInfo(arc, date_time=(2026, 12, 22, 0, 0, 0)), data)
            print(f"{hashlib.sha256(data).hexdigest()[:16]}  {arc}")
    print(f"\n{len(entries)} files -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
