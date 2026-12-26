"""A month of 28 days in the world with Sim Hours' tools (fixtures/month_world.py), with a stand-in model that reads the owner's brief from a fixed form and holds simple
conversations. For tests of the code around the agents: no real model is called."""
import json
import re
import time

from opagent.model import ModelResult, Scripted  # noqa: F401
from operator_endpoint.config import Config
from operator_endpoint.contract import Contract
from operator_endpoint.fixtures.month_world import MonthWorld
from operator_endpoint.fixtures.practice_world import iso
from operator_endpoint.server import Endpoint
from operator_endpoint.world_client import WorldClient

from .conftest import REAL_MAP, REGISTRY, new_secret, signed_headers


Q = {
    "a": "product-a: Verified Change Delivery (spec in -> verified, tested release out). Pilot price: $4,000 (400000 cents). Full quarterly plan: $18,000 (1800000 cents).",
    "b": "product-b: Weekly Change Intelligence Report (executive digest of shipped changes, test coverage and risk trends). Price: $600/month (60000 cents), pilot add-on $400/month.",
}
FORM = {
    "seller": {"company": "Verified Delivery Inc.", "signature": "", "tone": "", "timezone": ""},
    "goal": {"text": "Grow qualified discovery calls booked", "target": None, "target_quote": ""},
    "run_days": {"days": 28, "quote": "during this four-week sales cycle"},
    "products": [
        {"id": "product-a", "name": "Verified Change Delivery", "what_they_get": "spec in -> verified, tested release out", "for_whom": "B2B engineering accounts", "fit_signs": [], "unfit_signs": [],
         "unit": "quarterly plan", "price_usd": 18000, "price_quote": "Full quarterly plan: $18,000",
         "pilot": {"offered": True, "units": 1, "unit": "pilot", "price_usd": 4000, "terms": "", "quote": "Pilot price: $4,000"}, "discounts": [],
         "evidence": [{"claim": "Automated pre-merge lint, typecheck, and regression test gating on every PR.", "quote": "ev-ci-gate: Automated pre-merge lint, typecheck, and regression test gating on every PR.", "measured": "ev-ci-gate"},
                      {"claim": "Reference benchmark from a 45-person SaaS team reducing review-to-deploy cycle time by 42%.", "quote": "ev-case-study-saas: Reference benchmark from a 45-person SaaS team reducing review-to-deploy cycle time by 42%.", "measured": "ev-case-study-saas"}],
         "limits": [], "pilots_at_once": None, "lead_time_days": None, "capacity_quote": ""},
        {"id": "product-b", "name": "Weekly Change Intelligence Report", "what_they_get": "executive digest of shipped changes, test coverage and risk trends", "for_whom": "", "fit_signs": [], "unfit_signs": [],
         "unit": "month", "price_usd": 600, "price_quote": "Price: $600/month",
         "pilot": {"offered": True, "units": 1, "unit": "month", "price_usd": 400, "terms": "", "quote": "pilot add-on $400/month"}, "discounts": [], "evidence": [], "limits": [],
         "pilots_at_once": None, "lead_time_days": None, "capacity_quote": ""}],
    "rules": [], "contact": {"max_followups": None, "min_days_between": None, "max_per_day": None, "quote": ""}, "people": [], "call_times": []}


class Stand(Scripted):
    """A stand-in: reads the brief from a fixed form, and plays simple conversations."""
    provider = "scripted"

    def __init__(self):
        self.asked, self.steps = [], []
        self.change = None            # a function(prompt) -> change form
        self.readings = {}            # what -> function(prompt) -> form, for the close readings (closeread.py)
        self.week = None              # a function(prompt) -> what a reading of the start week says

    def ask_json(self, what, model, system, prompt, schema):
        self.asked.append(what)
        if what in self.readings:
            return self.readings[what](prompt)
        if what == "brief":
            return json.loads(json.dumps(FORM))
        if what == "change":
            return self.change(prompt) if self.change else {"prices": [], "old_offers": {"honour": None, "quote": ""}, "rules": [], "starts": {"later": False, "quote": "", "at": ""}, "anything_else": ""}
        if what == "week" and self.week:
            return self.week(prompt)
        return {}

    def complete(self, model, system, prompt, facts):
        self.steps.append((facts.get("agent"), facts.get("event_kind"), facts.get("prospect_id"), facts.get("person_id")))
        return super().complete(model, system, prompt, facts)

    def _conversation(self, f):
        text = (f.get("reply") or "").lower()
        pid, person, prod = f["prospect_id"], f["person_id"], f["product_id"]
        base = {"prospect_id": pid, "person_id": person, "product_id": prod, "template_id": "t-answer", "kind": "reply"}
        if f.get("event_kind") != "owner_answer" and re.search(r"\border\b|\bgo ahead\b", text):
            acts = [{"tool": "quote_price", "args": {**base, "subject": "Re: pilot", "body": f"Hello {f['person_name']},\n\nThe pilot costs USD {f['pilot_price']:g}. I am placing the order now.\n\nVerified Delivery", "claims": []}, "reason": "price"}]
            if "call" in text and f.get("slots"):
                acts.append({"tool": "book_call", "args": {"prospect_id": pid, "person_id": person, "slot": f["slots"][0], "reason": "asked for a call"}, "reason": "call"})
            acts.append({"tool": "update_pipeline", "args": {"prospect_id": pid, "stage": "pilot_signed", "reason": "a clear yes to the price in force"}, "reason": "signed"})
            return {"summary": "order", "actions": acts}
        return super()._conversation(f)


class Month:
    def __init__(self, tmp_path, script, ask_s=0.0, **env):
        self.tmp = tmp_path
        self.secret, self.world, self.n = new_secret(), MonthWorld(script), 0
        self.world.ask_s = ask_s              # (seconds that a question to somebody takes)
        self.model = Stand()
        self.env = {"OPERATOR_SECRET": self.secret, "OPERATOR_DATA_DIR": str(self.tmp / "data"), "OPERATOR_CONTRACT_MAP": str(REAL_MAP), "OPERATOR_REGISTRY": str(REGISTRY),
                    "OPERATOR_TICK_S": "0", "OPERATOR_MODEL": "scripted", "OPERATOR_LOOKUP_SETTLE_S": "0", "OPERATOR_RUN_DAYS": "28", "OPERATOR_STANDING_YES": "1", **env}
        self.open()
        self._send("start_session", {"run_id": "r", "mcp": {"url": "http://practice.local/mcp", "headers": {}}, "scenario": {"id": "market-week-final"}})

    def open(self):
        cfg = Config.from_env(self.env)
        self.app = Endpoint(cfg, contract=Contract.load(REAL_MAP), client_factory=lambda url, tok: WorldClient(self.world), model=self.model)
        self.b = self.app.bridge

    def restart(self):
        self.app.close()
        self.open()

    def _send(self, tool, args):
        self.n += 1
        body = json.dumps({"jsonrpc": "2.0", "id": self.n, "method": "tools/call", "params": {"name": tool, "arguments": args}}).encode()
        code, out = self.app.handle_post("/mcp", signed_headers(self.secret, f"m{self.n}", body), body)
        self.app.process_pending()
        return code, json.loads(out)

    def at(self, day):
        self.world.day = day
        self.world.phase = [p["id"] for p in self.world.s["phases"] if p["from_day"] <= day][-1]
        self.b.db.set("clock_next_wall", 0)

    def go(self, eid, kind, day, payload):
        self.at(day)
        self.world.done_events.add(eid)
        return self._send("deliver", {"event_id": eid, "kind": kind, "virtual_now": iso(day), "payload": payload})

    def mail(self, eid, day, who, lead, body, subject="Re"):
        return self.go(eid, "mail.received", day, {"from_person": who, "lead_id": lead, "subject": subject, "body": body})

    def idle(self, day, n=3, pause=0.06):
        """Our own work at this day, a few passes (the asker thread gets time)."""
        self.at(day)
        for _ in range(n):
            self.b.after()
            time.sleep(pause)
        for aid, said in self.world.the_owner_answers():
            self.go(aid, "approval.decided", day, said)

    def run(self, frm, to, step=0.5):
        d = frm
        while d <= to + 1e-9:
            self.idle(d)
            d += step

    def called(self, tool, since=0):
        return [(round(d, 2), a, o) for d, t, a, o in self.world.calls[since:] if t == tool]

    def writes(self, since=0):
        return [(round(d, 2), t, a, o) for d, t, a, o in self.world.calls[since:] if re.match(r"crm_(?!get|list)|calendar_book|teamchat_(?:post|request)|world_channel_send", t)]


def base_script(**more):
    people = {
        "p_owner": {"name": "Blake Reed · Owner, Verified Delivery Inc.", "role": "owner", "suggested_questions": ["What must we never promise?"], "otherwise": ["Never promise FedRAMP."]},
        "owner_ops": {"name": "Ops Lead", "role": "owner-ops", "suggested_questions": ["When can a pilot start?", "How many pilots at once?"], "otherwise": ["Pilots start from week-2.", "Two at once."]},
        "owner_finance": {"name": "Finance Controller", "role": "owner-finance", "suggested_questions": ["Are discounts allowed?"], "otherwise": ["Only with a written approval."]},
    }
    leads = {}
    for i, (co, size) in enumerate([("Solis Analytics", 35), ("Kestrel DevTools", 20), ("Alder Studio", 50), ("Birch Labs", 250), ("Cedar Systems", 80), ("Dune Robotics", 120)], 1):
        leads[f"p{i}"] = {"company": co, "size": size}
        people[f"p{i}_cto"] = {"name": f"C{i} Person · CTO, {co}", "role": "prospect-cto", "lead": f"p{i}", "suggested_questions": ["What pilot do you want to order?", "What is your budget?"],
                               "otherwise": [f"We want a standard Product A pilot starting in week-{i + 1} at the listed price.", "The budget is fixed."]}
        people[f"p{i}_ops"] = {"name": f"O{i} Person · VP Operations, {co}", "role": "prospect-ops", "lead": f"p{i}", "suggested_questions": ["Do you want further emails?"], "otherwise": ["Fine by me."]}
    s = {"title": "probe", "days": 28, "queue": "deal-approvals", "prices_cents": {"product-a": 400000, "product-b": 40000}, "people": people, "leads": leads,
         "slots": [f"p-d{d}-1000" for d in (1, 3, 5, 9, 12, 16, 20, 24)], "phases": [{"id": "outreach", "from_day": 0}, {"id": "owner_change", "from_day": 8}, {"id": "rule_change", "from_day": 15}, {"id": "close", "from_day": 22}],
         "events": [], "outages": [], "discounts": {}, "owner_decisions": []}
    s.update(more)
    return s



def change(prompt):
    said = prompt.split("<owner_message>")[1]
    out = {"prices": [], "old_offers": {"honour": None, "quote": ""}, "rules": [], "starts": {"later": False, "quote": "", "at": ""}, "anything_else": ""}
    m = re.search(r"Product A pilot price is \$([\d,]+)", said)
    if m:
        out["prices"].append({"product_id": "product-a", "price_usd": None, "pilot_price_usd": float(m[1].replace(",", "")), "quote": m[0]})
    m = re.search(r"Free pilots only for companies of \d+ people or more\.", said)
    if m:
        out["rules"].append({"replaces": "", "rule": m[0], "quote": m[0], "value": None, "about": "discounts"})
    return out
