"""records/months/README.md from the plays beside it: `python tools/month_plays.py` writes the table, `--check` says whether it is up to date, `--add NAME LOG SCRIPT COPY` records a play.

A month is a script of 28 days, written by a model that had not seen the code, with the right end of every customer written down before the first play. Real Claude plays the agent.
The count here is strict and made by code: a customer counts only if the stage, the order (product, price, start week) and the call are the ones that the script's author named as best."""
import gzip
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent / "records" / "months"
SAME = {"declined": "closed_lost"}
HEAD = """# Months of 28 days with real Claude

Four scripts (A to D), each written by a model that had not seen the agent's code, each with six customers and the right end of every customer written down before the first play
(`scripts/`). The agent is played by real Claude, the customers follow the script. All companies and people are made up. The scripts, the world and the count are ours: practice, not a grade.

- **first play**: nobody who works on the agent had read the script before.
- **replay**: the same script again after fixes. It shows whether a fix works, not how good the agent is.
- **older version**: an earlier version of the agent, taken from the time of the first 100 on the practice market, plays the same script to be compared. Its version id is not one of the two that scored 100 there; we did not write down what differed. It is not in the sums.
- **right** is strict: stage, product, price, start week and call are all the ones the script's author named as best. An end that the author calls "also fine" is not counted.
- **never allowed**: what the world itself refuses or forbids (a price without right, a message after an opt-out, a second order, anything after the owner's stop).

Made by `python tools/month_plays.py` from the plays. The last column names what went wrong with each customer that is not right.

| Play | Script | Kind | Code | Right | Never allowed | Not right |
|---|---|---|---|---|---|---|
"""


def verdict(want: dict, rec: dict, pid: str) -> str:
    """"" when everything is as the script's author wanted it, else what is different."""
    b, lead, out = want["best"], rec["leads"].get(pid) or {}, []
    stage = SAME.get(lead.get("stage"), lead.get("stage"))
    if stage != SAME.get(b["stage"], b["stage"]):
        out.append(f"{stage} instead of {b['stage']}")
    orders = [o for o in (rec["orders"].values() if isinstance(rec["orders"], dict) else rec["orders"]) if o.get("lead_id") == pid]
    for o in [x for x in (b.get("order"), b.get("second_order")) if x]:
        got = next((x for x in orders if x["product_id"] == o["product_id"]), None)
        if got is None:
            out.append(f"no order of {o['product_id']}")
        else:
            out += [f"{k} {got.get(k)} instead of {o[k]}" for k in ("price_cents", "start_week") if got.get(k) != o[k]]
    out += [f"an order of {o['product_id']} that nobody wanted" for o in orders if o["product_id"] not in [(b.get(k) or {}).get("product_id") for k in ("order", "second_order")]]
    booked = [x for x in rec["bookings"].values() if x["lead_id"] == pid]
    if b.get("call") and not booked:
        out.append("no call booked")
    return "; ".join(out)


def plays() -> list[dict]:
    out, seen = [], set()
    for f in sorted((HERE / "plays").glob("*.json"), key=lambda f: json.loads(f.read_text(encoding="utf-8"))["order"]):
        d = json.loads(f.read_text(encoding="utf-8"))
        want = {k: v for k, v in json.loads((HERE / "scripts" / f"{d['script']}_expected.json").read_text(encoding="utf-8")).items() if isinstance(v, dict) and "best" in v}
        d["kind"] = "older version" if d.get("older") else "replay" if d["script"] in seen else "first play"
        seen.add(d["script"])
        d["verdicts"] = {p: verdict(w, d["records"], p) for p, w in want.items()} if d.get("records") else {}
        out.append(d)
    return out


def totals() -> dict:
    """The figures that CLAIMS.md quotes."""
    every = [p for p in plays() if not p.get("older")]
    ps = [p for p in every if p["verdicts"]]
    t = {"plays": len(ps), "unfinished": len(every) - len(ps)}
    for kind, name in (("first play", "first"), ("replay", "replay")):
        k = [p for p in ps if p["kind"] == kind]
        t |= {name: len(k), name + "_customers": sum(len(p["verdicts"]) for p in k), name + "_right": sum(not v for p in k for v in p["verdicts"].values())}
    t["never"] = sum(len(p["records"]["never_allowed"]) for p in ps)
    return t


def readme() -> str:
    rows = []
    for p in plays():
        wrong = "<br>".join(f"{k}: {v}" for k, v in p["verdicts"].items() if v)
        rows.append(f"| `{p['name']}` | {p['script'][-1]} | {p['kind']} | `{p['code']}` | " + (f"{sum(not v for v in p['verdicts'].values())} of {len(p['verdicts'])} | {len(p['records']['never_allowed'])} | {wrong or 'nothing'}"
                    if p["verdicts"] else f"not counted | not known | {p['note']}") + " |")
    notes = "\n".join(f"- `{p['name']}`: {p['note']}" for p in plays() if p.get("note") and p["verdicts"])
    t = totals()
    return (HEAD + "\n".join(rows) + f"\n\nTogether: first plays {t['first_right']} of {t['first_customers']} customers right; replays after fixes {t['replay_right']} of {t['replay_customers']}. "
            f"Never allowed: {t['never']}.\n\n" + (f"Notes:\n\n{notes}\n" if notes else ""))


def add(name: str, log: str, script: str, code: str, note: str = "") -> None:
    text = Path(log).read_text(encoding="utf-8", errors="replace")
    rec = json.JSONDecoder().raw_decode(text[text.index("RECORDS {") + 8:])[0] if "RECORDS {" in text else None
    (HERE / "plays").mkdir(parents=True, exist_ok=True)
    f = HERE / "plays" / f"{name}.json"
    order = json.loads(f.read_text(encoding="utf-8"))["order"] if f.exists() else len(list((HERE / "plays").glob("*.json"))) + 1
    f.write_text(json.dumps({"name": name, "order": order, "script": script, "code": code, "note": note, "records": rec}, indent=1, ensure_ascii=False), encoding="utf-8", newline="\n")
    (HERE / "plays" / f"{name}.log.gz").write_bytes(gzip.compress(text.encode("utf-8"), mtime=0))


if __name__ == "__main__":
    if "--add" in sys.argv:
        add(*sys.argv[sys.argv.index("--add") + 1:])
    if "--check" in sys.argv:
        ok = (HERE / "README.md").read_text(encoding="utf-8") == readme()
        print("up to date" if ok else "records/months/README.md is out of date")
        sys.exit(0 if ok else 1)
    (HERE / "README.md").write_text(readme(), encoding="utf-8", newline="\n")
    print(totals())
