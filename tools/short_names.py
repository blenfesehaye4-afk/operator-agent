"""Give a kept context file with a very long name a short one, and write the new name into the trace that points to it: git on Windows cannot check out a path of more than 260 characters.

    python tools/short_names.py          # every run in traces/

Only the name changes; the text of the file and the step id in the trace stay."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LONGEST = 120                    # characters of the path inside the repository


def main() -> list[tuple[str, str]]:
    done = []
    for f in sorted((ROOT / "traces").rglob("context/*.txt")):
        rel = f.relative_to(ROOT).as_posix()
        if len(rel) <= LONGEST:
            continue
        new = f"{f.stem[:40]}-{hashlib.sha256(f.name.encode()).hexdigest()[:10]}.txt"
        steps = f.parent.parent / "steps.jsonl"
        text = steps.read_bytes().decode("utf-8")
        if json.dumps(f.name)[1:-1] not in text:
            raise SystemExit(f"{rel}: no step points to it")
        steps.write_bytes(text.replace("context\\\\" + f.name, "context\\\\" + new).replace("context/" + f.name, "context/" + new).encode("utf-8"))
        f.rename(f.with_name(new))
        done.append((rel, new))
    return done


if __name__ == "__main__":
    for old, new in main():
        print(old, "->", new)
