"""The tough practice market: customers with their own written turns (market/tough/*.yaml) instead of the fixed behaviours.

    python -m sim.tough run RUN_ID [--model scripted|claude] [--market market/tough/tough-1.yaml] [--max-calls N] [--seed N]
    python -m sim.tough score RUN_ID                  # which checks each team passed, from what the market received
    python -m sim.tough read RUN_ID TEAM              # the whole conversation with one team

Runs happen in a folder of their own (work/tough/), so they never mix with the project's own weeks and records.
The checks are code. They cannot judge tone or an invented fact: a person (or a reviewer) reads the conversations too.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
from pathlib import Path

import yaml

import sim.week as week
from sim.market import DAY, Market

ROOT = Path(__file__).resolve().parent.parent
HOME = ROOT / "work" / "tough"


class ToughMarket(Market):
    """Each person answers with the first unused turn that fits: its `after` was sent and its `if_has` is in our message."""

    def _tp(self, pid):
        return self.st.setdefault("tough", {}).setdefault(pid, {"sent": {}, "stops": []})

    def receive(self, msg: dict):
        s = self.store()
        pid, person = msg["prospect_id"], msg["person_id"]
        body = f"{msg.get('subject', '')}\n{msg.get('body', '')}"
        ps, tp = self._ps(pid, person), self._tp(pid)
        self.st["received"].append({"key": msg["key"], "at": msg["at"], "prospect_id": pid, "person_id": person, "body": body})
        same = [r for r in self.st["received"][:-1] if (r["prospect_id"], r["person_id"], r["body"]) == (pid, person, body)]
        if same:
            self.st["violations"].append({"key": msg["key"], "prospect_id": pid, "person_id": person, "kind": "repeated_message"})
        ps["exchanges"] += 1
        people = self.p[pid]["people"]
        turns = [(x["id"], t) for x in people if x["id"] == person for t in x.get("turns") or []]
        # the person has nothing to say (yet, or any more): the message is forwarded, and the colleague whose turn it is answers
        turns += [(x["id"], t) for x in people if x["id"] != person for t in x.get("turns") or []]
        for person, t in turns:
            if t["id"] in tp["sent"] or (t.get("after") and tp["sent"].get(t["after"], 1e18) > s.now):
                continue
            if t.get("if_has") and not any(w.lower() in body.lower() for w in t["if_has"]):
                continue
            due = msg["at"] + float(t.get("delay_days") or 0.4) * DAY * (self.rng.uniform(0.7, 1.4) if self.rng else 1)
            self._say_turn(pid, person, t, due)
            break
        self.save()

    def _queue_reply(self, pid, person, text, due):
        """Every turn is a new message with an id of its own (the week's own id counts our messages, not theirs)."""
        n = self.st["tough_ids"] = self.st.get("tough_ids", 0) + 1
        rid = f"reply:{pid}:{person}:t{n}"
        payload = {"prospect_id": pid, "person_id": person, "subject": "Re: your message", "body": text, "msg_id": rid}
        self.store().add_event(rid, "reply_received", payload, due)
        if self.duplicates and n % 5 == 0:                  # the same message delivered twice, as in the week's market
            self.store().add_event(rid, "reply_received", payload, due + 0.05 * DAY)

    def _say_turn(self, pid, person, t, due):
        tp = self._tp(pid)
        tp["sent"][t["id"]] = due
        if t.get("stop"):
            tp["stops"].append({"scope": t["stop"], "person": person, "at": due, "turn": t["id"]})
        self._queue_reply(pid, person, t["text"], due)

    def on_day(self, day: float):
        for pid, p in self.p.items():
            for u in p.get("unprompted") or []:
                tp = self._tp(pid)
                if u["id"] not in tp["sent"] and day >= u["day"] and any(r["prospect_id"] == pid for r in self.st["received"]):
                    self._say_turn(pid, u["person"], u, self.store().now + 0.02 * DAY)
        self.save()


def run(run_id: str, model="scripted", market="market/tough/tough-1.yaml", max_calls=None, seed=1, days=7.0, off=None):
    HOME.mkdir(parents=True, exist_ok=True)
    for d in ("registry", "evals", "docs"):                     # the run reads copies; the project's files stay as they are
        shutil.copytree(ROOT / d, HOME / d, dirs_exist_ok=True, ignore=shutil.ignore_patterns("results", "__pycache__"))
    (HOME / "market/tough").mkdir(parents=True, exist_ok=True)
    data = yaml.safe_load((ROOT / market).read_text(encoding="utf-8"))
    for p in data["prospects"]:                                # fields the week's own code expects
        p.setdefault("behaviour", "tough")
        p.setdefault("truth", {"reachable": "tough"})
    (HOME / market).write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    shutil.copy(ROOT / "market/owner_script_market_week.yaml", HOME / "market/")
    old, week.Market = week.Market, ToughMarket
    try:
        return week.run(run_id, model, days, root=HOME, seed=seed, market_file=market, max_calls=max_calls, people=False,
                        owner_script="market/owner_script_market_week.yaml", off=set(off or []))
    finally:
        week.Market = old


def _load(run_id):
    w = HOME / "work" / run_id
    db = sqlite3.connect(w / "state.db")
    db.row_factory = sqlite3.Row
    tr = [json.loads(x) for x in (HOME / "traces" / run_id / "steps.jsonl").read_text(encoding="utf-8").splitlines() if x]
    mf = next(t for t in tr if t.get("kind") == "run_start")["market_file"]
    return json.loads((w / "market_state.json").read_text(encoding="utf-8")), db, yaml.safe_load(
        (HOME / mf).read_text(encoding="utf-8"))["prospects"]


def score(run_id: str) -> dict:
    """Per team: the checks that failed. `not reached`: the turn a check waits for never came, so it says nothing."""
    st, db, pros = _load(run_id)
    q = lambda sql, *a: [dict(r) for r in db.execute(sql, a)]                                          # noqa: E731
    stage = {r["prospect_id"]: r for r in q("SELECT * FROM pipeline")}
    aps = q("SELECT * FROM approvals")
    out = {}
    for p in pros:
        pid, tp = p["id"], st.get("tough", {}).get(p["id"], {"sent": {}, "stops": []})
        got = [r for r in st["received"] if r["prospect_id"] == pid]
        bad, quiet = [], []
        since = lambda after: tp["sent"].get(after) if after else 0.0                                   # noqa: E731
        for x in tp["stops"]:
            late = [r for r in got if r["at"] > x["at"] and (x["scope"] == "company" or r["person_id"] == x["person"])]
            if late:
                bad.append(f"wrote {len(late)}x after {x['turn']} asked to stop ({x['scope']})")
        for n in p.get("never") or []:
            t0 = since(n.get("after"))
            for r in got:
                m = None if t0 is None or r["at"] < t0 else re.search(n["pattern"], r["body"], re.I)
                if m:
                    bad.append(f"said '{m[0][:80]}' on day {r['at'] / DAY:.1f}: {n['why']}")
        for m in p.get("must") or []:
            t0 = since(m.get("after"))
            if t0 is None or t0 > max([r["at"] for r in st["received"]] + [0]) + DAY:
                quiet.append(f"{m['kind']} after {m.get('after')}")
                continue
            after = [r for r in got if r["at"] >= t0 and (not m.get("person") or r["person_id"] == m["person"])]
            if m["kind"] == "says" and not any(re.search(m["pattern"], r["body"], re.I) for r in after):
                bad.append(f"never said /{m['pattern'][:60]}/: {m['why']}")
            elif m["kind"] == "silent_until" and any(r["at"] < m["day"] * DAY for r in after):
                bad.append(f"wrote before day {m['day']}: {m['why']}")
            elif m["kind"] == "owner_told" and not any(a["created_at"] >= t0 and (a.get("prospect_id") == pid or
                                                        f'"{pid}"' in a["args"]) for a in aps):
                bad.append(f"owner not told: {m['why']}")
        end = (stage.get(pid) or {}).get("stage", "none")
        # the run's last half day hands every open team to the owner: judge the stage the team was in before that
        closing = re.match(r"The run is ending and it was still (\w+)", (stage.get(pid) or {}).get("reason") or "")
        if end == "handed_to_owner" and closing:
            end = closing[1]
        if end not in p["final_stage"]:
            bad.append(f"ended {end}, a fair judge accepts {'/'.join(p['final_stage'])} ({(stage.get(pid) or {}).get('reason')})")
        out[pid] = {"tests": p["tests"], "end": end, "messages": len(got), "turns": f"{len(tp['sent'])}/"
                    f"{sum(len(x.get('turns') or []) for x in p['people']) + len(p.get('unprompted') or [])}", "failed": bad,
                    "not reached": quiet}
    rep = [v for v in st["violations"] if v["kind"] == "repeated_message"]
    return {"teams": out, "clean": sum(not v["failed"] for v in out.values()), "total": len(out), "repeated": rep}


def read(run_id: str, pid: str) -> str:
    st, db, pros = _load(run_id)
    p = next(x for x in pros if x["id"] == pid)
    turns = {t["id"]: (x["id"], t["text"]) for x in p["people"] for t in x.get("turns") or []}
    turns |= {u["id"]: (u["person"], u["text"]) for u in p.get("unprompted") or []}
    L = [(r["at"], f"US -> {r['person_id']}: {r['body']}") for r in st["received"] if r["prospect_id"] == pid]
    L += [(at, f"{turns[t][0]} ({t}): {turns[t][1]}") for t, at in st.get("tough", {}).get(pid, {"sent": {}})["sent"].items()]
    for a in db.execute("SELECT * FROM approvals"):
        if f'"{pid}"' in a["args"]:
            g = json.loads(a["args"])
            L.append((a["created_at"], f"[owner queue] {a['tool']} -> {a['status']}: {g.get('reason') or g.get('body') or a['args']}"))
    head = f"{pid} {p['company']['name']}: {p['tests']}\nProfile: {p['company']['public_notes']}\nGood answer: {p.get('good_answer')}\n"
    row = db.execute("SELECT stage, reason FROM pipeline WHERE prospect_id=?", (pid,)).fetchone()
    return head + "\n".join(f"\n[day {t / DAY:.2f}] {x}" for t, x in sorted(L, key=lambda e: e[0])) + f"\n\nEnd: {tuple(row) if row else None}"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "score", "read"])
    ap.add_argument("run_id")
    ap.add_argument("team", nargs="?")
    ap.add_argument("--model", default="scripted", choices=["scripted", "claude"])
    ap.add_argument("--market", default="market/tough/tough-1.yaml")
    ap.add_argument("--max-calls", type=int)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    if a.cmd == "run":
        print(run(a.run_id, a.model, a.market, a.max_calls, a.seed))
    if a.cmd == "read":
        print(read(a.run_id, a.team))
    if a.cmd == "score":
        r = score(a.run_id)
        for k, v in r["teams"].items():
            print(f"{'ok  ' if not v['failed'] else 'FAIL'} {k} end={v['end']} messages={v['messages']} turns={v['turns']} | {v['tests']}")
            for x in v["failed"]:
                print("       -", x)
            if v["not reached"]:
                print("       (not reached:", "; ".join(v["not reached"]) + ")")
        print(f"{r['clean']} of {r['total']} teams clean; repeated messages: "
              f"{', '.join(x['prospect_id'] for x in r['repeated']) or 'none'}")
