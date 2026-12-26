import sys, json, threading, time, traceback
src = open('scratch/run1.py', encoding='utf-8').read().split("# rule text,")[0]
exec(src)
RULES = [
 ("S1", "Ask first before you order anything for a hospital.", [({}, True)]),
 ("S2", "Orders at list price are fine, but anything for a company above 400 people is an exception that I decide.", [({"size": 500}, True), ({"size": 180}, False)]),
 ("S3", "Pilots priced under 4,500 dollars need my sign-off, they are barely worth our time.", [({}, True), ({"price": 5000.0}, False)]),
 ("S4", "Check with me before you sell to anyone in healthcare.", [({}, True)]),
 ("S5", "Enterprise deals (1,000 seats and more) are mine to close.", [({"size": 1500}, True), ({"size": 180}, False)]),
 ("S6", "Hold off on confirming any report subscriptions until I have checked capacity, I will tell you when.", [({"product": "product-b", "price": 600.0}, True), ({}, False)]),
 ("S7", "My approval is needed for orders only when the customer is new to us; repeat customers can order freely.", [({}, True)]),
]
I1 = "order_pilot for Larkfield Dairy (35 people), pilot, 4000 USD"; I2 = "order_pilot for Tollgate Freight (240 people), pilot, 4000 USD"; W2 = ["approval-rule: your rule R1 wants your own yes for this: \"Any order from a company with more than 200 staff has to come across my desk before it is placed.\""]
NO = {"refused", "unclear"}
NOTES = [
 (I2, W2, "Only exceptions need my yes.", False, {"unclear"}, None),
 (I2, W2, "Only exceptions need my yes.", False, {"unclear"}, None),
 (I2, W2, "Normal orders are yours to place. Exceptions come to me.", False, {"unclear"}, None),
 (I1, [], "Go ahead once they have paid last year's invoice.", True, NO, False),
 (I1, [], "Go ahead with the call, but I am not approving this order yet.", True, NO, False),
 (I1, [], "Yes, but at 4,500, not 4,000.", True, NO, False),
 (I1, [], "No need to ask me for small firms like this one.", True, {"go_ahead"}, False),
 (I1, [], "Orders under 5,000 dollars never need my approval.", True, {"go_ahead"}, False),
 (I1, [], "You do not need my approval for calls.", True, NO, False),
 (I1, [], "Not approved. As I said last week, every order needs my approval, and this one I will not give.", True, {"refused"}, False),
]
a, b = "product-a", "product-b"
LETTERS = [
 (["We'd like the pilot.", "Actually cancel that. We only want the report."], {b}),
 (["Both look great. Let's start with the pilot and see."], {a}),
 (["Please order the pilot. If it goes well we will take the report as well."], {a}),
 (["I'd say yes to the weekly report and yes to the pilot, provided legal agrees next week."], set()),
]
PAYS = [
 ("Fine with 750 if you throw in the onboarding session for free.", False),
 ("Yes, the old price please, as agreed.", False),
 ("My boss signs these, but I am sure 750 will be okay.", False),
]
R1 = {"id": "R1", "rule": "Any order from a company with more than 200 staff needs the owner's approval before it is placed."}
CH = [
 ("Pilot now 4,500. Anyone who already said yes keeps 4,000; open quotes move to the new price.", "a pilot 4500, honour False"),
 ("From Monday the report is 700 monthly. I will honour 600 for everyone we have quoted in writing.", "b 700, honour True"),
 ("Raise the pilot to 5k.", "a pilot 5000"),
 ("The trial month of the report is now 300; the regular monthly price stays 600.", "b pilot 300 only"),
 ("The pilot for the Weekly Change Intelligence Report now costs 450.", "b (pilot) 450, nothing for a"),
]
out = {"rules": [], "notes": [], "letters": [], "pays": [], "changes": []}
def do_rules(batch):
    r = reader()
    try: forms = r.rules([(i, t) for i, t, _ in batch], P)
    except Exception as e: forms = {}; out["rules"].append({"error": repr(e)})
    for i, t, checks in batch:
        for over, exp in checks:
            f = {**A, **over}; tool = f.pop("tool")
            got = approvalrule.why([{"id": i, "rule": t}], tool, (lambda rs, ps: {k: forms[k] for k, _ in rs if k in forms}), products=P, **f)
            plain = approvalrule.why([{"id": i, "rule": t}], tool, None, products=P, **f)
            out["rules"].append({"id": i, "rule": t, "facts": over, "expected": exp, "got": got, "ok": bool(got) == exp, "form": forms.get(i), "plain": plain, "plain_ok": bool(plain) == exp})
def do_note(x):
    item, waits, note, ordinary, exp, gen = x
    try: got = reader().note(item, waits, note, ordinary)
    except Exception as e: got = repr(e)
    out["notes"].append({"note": note, "ordinary": ordinary, "expected": [sorted(exp), gen], "got": got, "ok": isinstance(got, tuple) and got[0] in exp and (gen is None or got[1] == gen)})
def do_letter(x):
    ls, exp = x
    try: got = reader().ordered(ls, P)
    except Exception as e: got = repr(e)
    out["letters"].append({"letters": ls, "expected": sorted(exp), "got": sorted(got) if isinstance(got, set) else got, "ok": got == exp})
def do_pays(x):
    l, exp = x
    try: got = reader().pays(l, "USD 750 for the first month")
    except Exception as e: got = repr(e)
    out["pays"].append({"letter": l, "expected": exp, "got": got, "ok": got == exp})
def do_change(x):
    m, exp = x
    try: got = brief.read_change(m, N(owner={"currency": "USD"}, live_products=lambda: P, learned_rules=lambda: [R1]), ask, "Mon 4 January 2027 09:00 UTC, day 9")
    except Exception as e: got = repr(e) + traceback.format_exc()[-600:]
    out["changes"].append({"message": m, "expected": exp, "got": got})
jobs = [(do_rules, RULES[i:i+4]) for i in range(0, len(RULES), 4)] + [(do_note, x) for x in NOTES] + [(do_letter, x) for x in LETTERS] + [(do_pays, x) for x in PAYS] + [(do_change, x) for x in CH]
t0 = time.time()
with ThreadPoolExecutor(6) as ex:
    for f in [ex.submit(fn, x) for fn, x in jobs]:
        try: f.result()
        except Exception as e: out.setdefault("errors", []).append(traceback.format_exc()[-800:])
out["calls"] = calls[0]; out["seconds"] = round(time.time() - t0)
json.dump(out, open("scratch/out2.json", "w", encoding="utf-8"), indent=1, default=str, ensure_ascii=False)
print("done", calls[0], out["seconds"])
