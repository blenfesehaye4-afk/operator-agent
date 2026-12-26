"""An exam with real Claude for the readings of operator_endpoint/closeread.py: does an owner's rule keep an order (or a call) for the owner's own yes, which products did a customer
order, what does the owner's note say about this item, does a customer agree to a new price, and what does a message of the owner's change. The sentences were made up by two judges (Claude Opus, Claude Fable, 26 Dec 2026) who had read the older, pattern-only code
and tried to break it, and by a third one (Gemini Helium) later; `expect` lists the answers that are right.

    python -m evals.close_reading [--only rule|ordered|note|pays|change] [--jobs 8]      -> evals/results/close-reading.json

"plain" beside it is what the pattern reader alone says, which counts only while no model answers."""
from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

from opagent import approvalrule
from opagent.model import ClaudeCLI
from operator_endpoint import brief, closeread

HERE = Path(__file__).parent
PRODUCTS = [{"id": "product-a", "name": "Verified Change Delivery", "offer": {"unit": "quarterly plan", "price_usd": 18000.0, "pilot": {"unit": "pilot", "price_usd": 4000.0, "units": 1}}},
            {"id": "product-b", "name": "Weekly Change Intelligence Report", "offer": {"unit": "month", "price_usd": 600.0, "pilot": {"unit": "month", "price_usd": 600.0, "units": 1}}}]
FACTS = {"size": 180, "price": 4000.0, "product": "product-a", "day": 20.0}


def reader():
    model, bad = ClaudeCLI(), []

    def ask(system, prompt, schema):
        for _ in range(3):
            r = model.ask_json(brief.MODEL, system, prompt, schema)
            if not r.error:
                return r.output
            time.sleep(3)
        bad.append(str(r.error)[:200])
        return None
    kept = {}
    b = SimpleNamespace(db=SimpleNamespace(get=lambda k, d=None: kept.get(k, d), set=kept.__setitem__), _asker=lambda what: ask, op=SimpleNamespace(tr=SimpleNamespace(event=lambda *a, **k: None), s=SimpleNamespace(now=0)))
    r = closeread.CloseReader(b)
    r.ask = ask
    return r, bad


def one(r, case: dict) -> dict:
    kind, plain, form = case["kind"], None, None
    if kind == "rule":
        rule, facts = {"id": case["id"], "rule": case["text"], "quotes": [case["text"]]}, {**FACTS, **case.get("facts", {}), "products": PRODUCTS}
        tool = case.get("tool", "order_pilot")
        plain = (approvalrule.why([rule], tool, None, **facts) or [None, None])
        plain = None if plain[0] is None else "maybe" if plain[1].startswith("this may be meant: ") else "yes"
        kept = {}
        got = approvalrule.why([rule], tool, lambda a, b: kept.setdefault("f", r.rules(a, b)), **facts)
        got, form = None if got is None else "maybe" if got[1].startswith("this may be meant: ") else "yes", (kept.get("f") or {}).get(case["id"]) if "f" in kept else "not asked"
    elif kind == "ordered":
        x = r.ordered(case["letters"], PRODUCTS)
        got = None if x is None else sorted(x)
    elif kind == "note":
        x = r.note(case["item"], case.get("waits", []), case["text"], not any("approval-rule" in w for w in case.get("waits", [])))
        got, form = x and x[0], x
        if "general" in case:
            got = [got, x and x[1]]
    elif kind == "pays":
        got = r.pays(case["text"], case["price"])
    else:                                                    # a message of the owner's: only what `expect` names is compared
        reg = SimpleNamespace(owner={"currency": "USD"}, live_products=lambda: PRODUCTS, learned_rules=lambda: [])
        form, bad = brief.read_change(case["text"], reg, r.ask, "Mon 4 January 2027 09:00 UTC, day 9")
        form = {**form, "bad": bad}
        got = {"sales": form["sales"] or {}, "prices": {p["product_id"]: p.get("pilot_price_usd") or p.get("price_usd") for p in form["prices"]}, "honour": form["honour"], "later": bool(form["later"]), "rules": len(form["rules"])}
        return {**case, "got": got, "plain": None, "form": form, "ok": all(got[k] in v for k, v in case["expect"].items())}
    return {**case, "got": got, "plain": plain, "form": form, "ok": got in case["expect"]}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--only")
    p.add_argument("--jobs", type=int, default=8)
    p.add_argument("--out", default=str(HERE / "results" / "close-reading.json"))
    a = p.parse_args()
    cases = [c for c in json.loads((HERE / "data" / "close_reading.json").read_text(encoding="utf-8")) if not a.only or c["kind"] == a.only]
    r, bad = reader()
    for i, c in enumerate(cases):
        c["id"] = f"R{i + 1}"
    rules = [[(c["id"], c["text"]) for c in cases if c["kind"] == "rule"][i::20] for i in range(20)]          # (about eight together, like the rules of one owner; one that the gate leaves out is not asked)
    with ThreadPoolExecutor(a.jobs) as ex:
        list(ex.map(lambda some: r.rules([x for x in some if approvalrule.speaks_of_a_yes(x[1])], PRODUCTS), [x for x in rules if x]))
    with ThreadPoolExecutor(a.jobs) as ex:
        rows = list(ex.map(lambda c: one(r, c), cases))
    sums = {k: {"cases": len(x), "right": sum(c["ok"] for c in x), "plain_right": sum(c["plain"] in c["expect"] for c in x) if k == "rule" else None}
            for k in ("rule", "ordered", "note", "pays", "change") if (x := [c for c in rows if c["kind"] == k])}
    Path(a.out).write_text(json.dumps({"model": brief.MODEL, "summary": sums, "model_errors": bad, "rows": rows}, indent=1, ensure_ascii=False), encoding="utf-8")
    for c in rows:
        if not c["ok"]:
            print("WRONG", c["kind"], c["got"], "expected", c["expect"], "|", c.get("text") or c.get("letters"), "|", json.dumps(c["form"], ensure_ascii=False)[:400])
    print(json.dumps(sums), "model errors:", len(bad))


if __name__ == "__main__":
    main()
