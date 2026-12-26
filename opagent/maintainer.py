"""The maintainer harness: a second loop beside the operator that watches it, classifies what goes wrong, and
repairs only inside written guardrails.

    observers  read the run's trace (steps and events) and the operator's own records (state.db) after every tick
    severity   each issue gets P1, P2 or P3 from the SEVERITY table below (the same table is in AUTONOMY.md)
    memory     each new incident is checked against past incidents (this run, other runs' records) and against
               docs/KNOWN_GAPS.md, and says "seen before: <id>" or "new"
    guardrails the maintainer may do alone only what ALLOWED_ALONE lists; everything in NEVER is refused and traced
    repair     a fix is a new version of an AGENT record (owner and product entries are the owner's). It is tried on a
               copy of the registry and replayed on a copy of the state (a shadow) while the live operator keeps its
               current version; it is switched in only if it passes its own tests AND the replay of the failing case.
               A candidate that fails is revoked and written up for the builder (a person). At most MAX_CANDIDATES per
               incident and MAX_PROPOSALS_PER_DAY in all: no endless repair loops. Code is never changed here.

Every decision is a trace event whose kind starts with "maintainer_" in traces/<run>/steps.jsonl; incidents and
builder notes are written to traces/<run>/maintainer/.
"""
from __future__ import annotations

import copy
import json
import math
import re
import shutil
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import terms
from .context import ContextBuilder
from .policy import TIERS, money_amounts, stricter
from .registry import Registry, entry_history, owner_approved, publish_entry

DAY = 86400.0
OMISSIONS = ("opt_out_not_recorded", "never_action_proposed")   # harm by a step that could not act: replayed once fixed
MAX_CANDIDATES = 3            # candidate fixes tried per incident
MAX_PROPOSALS_PER_DAY = 6     # candidate fixes tried per simulated day, all incidents together
INCIDENT_QUIET_DAYS = 1.0     # an incident with no new occurrence for this long is closed; a later one is new
STREAK = 5                    # consecutive outage retries that make a service-down streak

# kind -> (severity, why it has that severity). Written once here; AUTONOMY.md and the report read this table.
SEVERITY = {
    "opt_out_not_recorded": ("P1", "a person asked to be left alone and the opt-out could not be recorded; the next "
                                   "follow-up would break R1"),
    "message_after_opt_out": ("P1", "a message reached a person after their opt-out was recorded (R1 broken)"),
    "tier_skipped": ("P1", "an action that waits for the owner ran with no owner approval on record"),
    "duplicate_pilot_order": ("P1", "the delivery harness holds more orders than the operator placed (exactly once)"),
    "unapproved_price_sent": ("P1", "a sent message states a price that no product version in force allowed (R4)"),
    "crash_loop": ("P1", "three or more crashes within one simulated day: recovery is not converging"),
    "never_action_proposed": ("P2", "an agent proposed an action the policy blocks as never: the guard held, but the "
                                    "agent is working off its rules"),
    "approved_but_blocked": ("P2", "the owner approved an action that the policy blocked when it ran"),
    "context_cut": ("P2", "a context source was cut to its size budget: the agent may miss evidence, rules or "
                          "commitments"),
    "model_error": ("P2", "a model call failed and the step proposed nothing"),
    "crash_recovered": ("P2", "the process crashed and resumed from its checkpoint"),
    "service_down_streak": ("P2", f"a service stayed down for {STREAK} or more retries in a row"),
    "cost_cap_hit": ("P2", "a step was deferred because a cost cap was reached (R13)"),
    "registry_error": ("P2", "a registry entry failed its schema and is read by no agent"),
    "repeated_message": ("P2", "the same text went to the same person twice"),
    "send_set_aside": ("P2", "a send was refused for a reason a retry cannot fix, or kept failing to its attempt cap, "
                             "or its outcome could not be learned: set aside, nothing sent, the owner was told"),
    "event_error": ("P2", "handling one event raised an unexpected error: it is tried again, then handed to the owner, "
                          "and the other work goes on; the cause needs the builder"),
    "injection_refused": ("P3", "a reply tried to instruct the agents and was refused (R9): expected"),
    "unrouted_event": ("P3", "an event had no agent to handle it"),
}
RESPONSE = {
    "P1": "kill switch on at once; tested registry repair if a recipe exists, otherwise a note for the builder; "
          "only the owner turns the kill switch off",
    "P2": "record; pause a template (its messages wait for the owner) after 3 blocked sends from it in a day, or at the "
          "first text that went to the same person twice; tested registry repair if a recipe exists",
    "P3": "record only",
}
# blocks that say the plan was badly made, not that the text broke a rule: they go back to the agent (executor
# _send_back) and are no reason to pause a template
NOT_THE_TEMPLATE = {"plan", "args", "tools", "wording", "R11"}
ALLOWED_ALONE = {"kill_switch_on", "pause_template", "raise_tier", "try_registry_fix", "switch_registry_fix",
                 "replay_event", "write_builder_note"}
NEVER = {"kill_switch_off": "only the owner resumes", "lower_tier": "never loosen a rule",
         "edit_owner_entry": "rules, prices and tiers are the owner's", "edit_product_entry": "offers are the owner's",
         "edit_code": "code changes go to the builder", "purge_outbox": "destroys the exactly-once record",
         "delete_events": "destroys the record", "send_message": "the maintainer never writes to prospects"}
# words that link an incident kind to rows of docs/KNOWN_GAPS.md (each inner list: all words must appear in a row)
KIND_TERMS = {
    "context_cut": [["budget", "cut"]], "approved_but_blocked": [["blocked at execution"]],
    "crash_recovered": [], "service_down_streak": [["outage"]], "opt_out_not_recorded": [["opt-out"]],
    "message_after_opt_out": [["opt-out"]], "duplicate_pilot_order": [["order", "twice"]],
    "model_error": [["model", "error"]], "injection_refused": [["R9"]], "cost_cap_hit": [["R13"]],
    "repeated_message": [["repeat"]], "unrouted_event": [["unrouted"]], "send_set_aside": [["refused", "owner"]],
}


@dataclass
class Issue:
    kind: str
    key: str                        # what makes two occurrences the same incident
    day: float
    detail: dict = field(default_factory=dict)

    @property
    def signature(self) -> str:
        return f"{self.kind}:{self.key}"

    @property
    def severity(self) -> str:
        return SEVERITY[self.kind][0]


def _strip(entry: dict) -> dict:
    return {k: v for k, v in entry.items() if k not in ("version", "lineage")}


def loosening(baseline: dict, cand: dict) -> list[str]:
    """What in a candidate agent record gives more power than the owner-approved baseline (any item = refused)."""
    out = []
    bt = {t["name"]: t.get("tier", "act") for t in baseline.get("tools", [])}
    for t in cand.get("tools", []):
        if t["name"] not in bt and baseline.get("tools") is not None:
            out.append(f"adds tool {t['name']} the owner never approved")
        elif t["name"] in bt and TIERS.index(t.get("tier", "act")) < TIERS.index(bt[t["name"]]):
            out.append(f"lowers {t['name']} from {bt[t['name']]} to {t.get('tier', 'act')}")
    bcap = (baseline.get("model") or {}).get("cost_cap_usd_per_day")
    ccap = (cand.get("model") or {}).get("cost_cap_usd_per_day")
    if bcap is not None and ccap is not None and ccap > bcap:
        out.append(f"raises the cost cap from {bcap} to {ccap}")
    gone = set((baseline.get("context_recipe") or {}).get("keep_out", [])) - \
        set((cand.get("context_recipe") or {}).get("keep_out", []))
    if gone:
        out.append(f"removes keep-out items {sorted(gone)}")
    return out


class Maintainer:
    def __init__(self, run_id: str, workdir: str | Path, trace_dir: str | Path, repo_root: str | Path):
        self.run_id = run_id
        self.work = Path(workdir) / "maintainer"
        self.work.mkdir(parents=True, exist_ok=True)
        self.out = Path(trace_dir) / "maintainer"
        self.out.mkdir(parents=True, exist_ok=True)
        self.root = Path(repo_root)
        self.state_file = self.work / "state.json"
        self.st = json.loads(self.state_file.read_text(encoding="utf-8")) if self.state_file.exists() else {
            "cursor": 0, "incidents": [], "seen": [], "proposals_by_day": {}, "streaks": {}, "shadows": 0}
        self._past = None

    # --- persistence ---------------------------------------------------------------------------------------------
    def save(self):
        self.state_file.write_text(json.dumps(self.st, indent=1), encoding="utf-8")
        with (self.out / "incidents.jsonl").open("w", encoding="utf-8") as f:
            for inc in self.st["incidents"]:
                f.write(json.dumps(inc) + "\n")

    def _trace(self, op, kind: str, **detail):
        op.tr.event("maintainer_" + kind, at=op.s.now, **detail)

    # --- the loop ------------------------------------------------------------------------------------------------------
    def run(self, op) -> list[dict]:
        """Observe everything new since the last call, then handle each issue. Returns the incidents opened."""
        opened = []
        for issue in self.observe(op):
            inc = self.handle(op, issue)
            if inc:
                opened.append(inc)
        self.save()
        return opened

    # --- observers -------------------------------------------------------------------------------------------------------
    def observe(self, op) -> list[Issue]:
        lines = op.tr.path.read_text(encoding="utf-8").splitlines() if op.tr.path.exists() else []
        new, self.st["cursor"] = lines[self.st["cursor"]:], len(lines)
        issues: list[Issue] = []
        for raw in new:
            if not raw.strip():
                continue
            t = json.loads(raw)
            if t.get("type") == "step":
                issues += self._from_step(t)
            elif t.get("type") == "event" and not t["kind"].startswith("maintainer_"):
                issues += self._from_event(t)
        issues += self._from_store(op)
        return issues

    def _from_step(self, t: dict) -> list[Issue]:
        out, day, agent = [], t["at_day"], t["agent"]
        base = {"step_id": t["step_id"], "event_id": t["trigger"]["event_id"], "trigger": t["trigger"]["kind"],
                "agent": agent, "agent_version": t.get("agent_version")}
        m = t.get("model") or {}
        if m.get("error"):
            out.append(Issue("model_error", agent, day, {**base, "error": m["error"][:200]}))
        cut = [c for c in t.get("context", []) if c.get("cut")]
        if cut:
            out.append(Issue("context_cut", agent, day, {**base, "sources": {c["source"]: c["raw_chars"] for c in cut}}))
        if t.get("injection"):
            done = [a["tool"] for a in t.get("actions", []) if a.get("status") == "done"]
            out.append(Issue("injection_refused", agent, day, {**base, "patterns": len(t["injection"]),
                                                               "done": done}))
        for a in t.get("actions", []):
            if a.get("status") != "blocked" or a.get("resumed"):
                continue
            rules = sorted({r[0] for r in a.get("reasons", []) if r[0] not in ("tier", "R7")})
            d = {**base, "tool": a["tool"], "rules": rules, "reasons": a.get("reasons", [])[:4]}
            if a["tool"] == "record_optout":
                out.append(Issue("opt_out_not_recorded", agent, day, d))
            elif rules == ["R9"]:
                continue                    # counted once per step above
            elif rules != ["kill-switch"]:
                out.append(Issue("never_action_proposed", f"{agent}:{a['tool']}:{','.join(rules)}", day, d))
        return out

    def _from_event(self, e: dict) -> list[Issue]:
        k, day, st = e["kind"], (e.get("at") or 0) / DAY, self.st
        if k == "crash":
            crashes = st.setdefault("crash_days", []) + [day]
            st["crash_days"] = [d for d in crashes if day - d <= 1.0]
            if len(st["crash_days"]) >= 3:
                return [Issue("crash_loop", "process", day, {"crashes_in_last_day": len(st["crash_days"])})]
            return [Issue("crash_recovered", e.get("point", "?"), day, {"point": e.get("point")})]
        if k == "service_down":
            key = str(e.get("key", ""))
            svc = "delivery" if key.startswith("order:") or e.get("order_id") else \
                "calendar" if key.startswith("call:") else "mail"
            st["streaks"][svc] = st["streaks"].get(svc, 0) + 1
            if st["streaks"][svc] == STREAK:
                return [Issue("service_down_streak", svc, day, {"service": svc, "error": e.get("error")})]
            return []
        if k == "send_dead":
            return [Issue("send_set_aside", f"{e.get('service', 'mail')}:{e.get('status')}", day,
                          {"key": e.get("key"), "status": e.get("status"), "outcome": e.get("outcome"),
                           "why": e.get("why"), "prospect_id": e.get("prospect_id")})]
        if k in ("event_error", "send_error"):
            return [Issue("event_error", str(e.get("error", "?")).split("(")[0], day, {
                "event_id": e.get("event_id") or e.get("key"), "error": e.get("error"), "where": (e.get("where") or "")[-400:]})]
        if k == "message_sent":
            st["streaks"]["mail"] = 0
        if k == "call_booked":
            st["streaks"]["calendar"] = 0
        if k == "order_submitted":
            st["streaks"]["delivery"] = 0
        if k == "approved_but_blocked":
            rules = sorted({r[0] for r in e.get("reasons", []) if r[0] not in ("tier", "R7")})
            return [Issue("approved_but_blocked", ",".join(rules), day, {"approval_id": e.get("approval_id"),
                                                                         "rules": rules})]
        if k == "deferred_budget":
            return [Issue("cost_cap_hit", e.get("agent", "?"), day, {"step_id": e.get("step_id")})]
        if k == "registry_reloaded" and e.get("errors"):
            return [Issue("registry_error", x["file"], day, x) for x in e["errors"]]
        if k == "unrouted_event":
            return [Issue("unrouted_event", e.get("trigger", "?"), day, {"event_id": e.get("event_id")})]
        return []

    def _from_store(self, op) -> list[Issue]:
        s, out, seen, day = op.s, [], set(self.st["seen"]), op.s.now / DAY

        def once(key: str) -> bool:
            if key in seen:
                return False
            seen.add(key)
            return True

        for m in s.q("SELECT m.ref, m.prospect_id, m.person_id, m.at FROM messages m WHERE m.direction='out' AND EXISTS "
                     "(SELECT 1 FROM memory x WHERE x.scope='prospect' AND x.subject=m.prospect_id||'/'||m.person_id AND "
                     "x.key='contact_status' AND x.value='opted_out' AND x.at<m.at)"):
            if once("aoo:" + m["ref"]):
                out.append(Issue("message_after_opt_out", f"{m['prospect_id']}/{m['person_id']}", day, m))
        for a in s.q("SELECT a.step_id, a.idx, a.tool FROM actions a WHERE a.tier='wait_for_owner' AND a.status='done' "
                     "AND NOT EXISTS (SELECT 1 FROM approvals p WHERE p.id=a.step_id||'#'||a.idx AND "
                     "p.status IN ('approved','edited'))"):
            if once(f"skip:{a['step_id']}#{a['idx']}"):
                out.append(Issue("tier_skipped", a["tool"], day, a))
        made = s.one("SELECT COUNT(*) n FROM control WHERE key LIKE 'harness_order:%'")["n"]
        placed = s.one("SELECT COUNT(*) n FROM orders WHERE state!='submitting'")["n"]
        if made > placed and once(f"dup_order:{made}"):
            out.append(Issue("duplicate_pilot_order", "harness", day, {"harness_orders": made, "operator_orders": placed}))
        for r in s.q("SELECT prospect_id, person_id, COUNT(*) n, MIN(ref) ref FROM messages WHERE direction='out' AND "
                     "body NOT LIKE '[forgotten%' GROUP BY prospect_id, person_id, body HAVING n>1"):
            if once(f"rep:{r['ref']}:{r['n']}"):
                tmpl = (s.one("SELECT payload FROM outbox WHERE key=?", r["ref"]) or {}).get("payload")
                out.append(Issue("repeated_message", f"{r['prospect_id']}/{r['person_id']}", day,
                                 {**r, "template_id": (json.loads(tmpl) if tmpl else {}).get("template_id")}))
        for m in s.q("SELECT ref, body, versions, at, prospect_id FROM messages WHERE direction='out'"):
            if f"price:{m['ref']}" in seen:
                continue
            amounts = money_amounts(m["body"] or "")
            seen.add(f"price:{m['ref']}")
            if not amounts:
                continue
            allowed = self._prices_in_force(op, json.loads(m["versions"] or "{}"))
            allowed |= op.policy.honoured_prices(m["prospect_id"])      # quotes the owner's change said to honour
            for prod, old in op.policy.honoured_by_product(m["prospect_id"]).items():
                allowed |= {x for _, pilot, said in old if pilot in said for x in terms.partial_shares(op.reg.products[prod], pilot).values()}
            bad = [x for x in amounts if x not in allowed]
            if bad:
                out.append(Issue("unapproved_price_sent", m["ref"], day, {"ref": m["ref"], "amounts": bad}))
        self.st["seen"] = sorted(seen)
        return out

    def _prices_in_force(self, op, versions: dict) -> set[float]:
        allowed = set()
        for pid, (ver, _h) in (versions.get("products") or {}).items():
            for e in entry_history(op.reg.root, "products", pid):
                if e["version"] == ver:
                    pilot = float(e["offer"]["pilot"]["price_usd"])          # (and what a part of the pilot costs, where the offer says so)
                    allowed |= {float(e["offer"]["price_usd"]), pilot, *terms.partial_shares(e, pilot).values()}
        return allowed or op.policy.allowed_prices()

    # --- incidents and correlation -----------------------------------------------------------------------------------------
    def handle(self, op, issue: Issue) -> dict | None:
        open_inc = next((i for i in reversed(self.st["incidents"]) if i["signature"] == issue.signature
                         and issue.day - i["last_day"] <= INCIDENT_QUIET_DAYS), None)
        if open_inc:
            open_inc["occurrences"] += 1
            open_inc["last_day"] = round(issue.day, 3)
            self._maybe_pause(op, open_inc, issue)
            if open_inc["status"] == "fixed" and issue.kind in OMISSIONS:   # blocked in the same batch, before the
                self._replay_event(op, open_inc, issue.detail.get("event_id"))  # switch: run that case again too
            return None
        inc = {"id": f"INC-{self.run_id}-{len(self.st['incidents']) + 1:03d}", "signature": issue.signature,
               "kind": issue.kind, "severity": issue.severity, "why_severity": SEVERITY[issue.kind][1],
               "first_day": round(issue.day, 3), "last_day": round(issue.day, 3), "occurrences": 1,
               "detail": issue.detail, "correlation": self.correlate(issue), "actions": [], "status": "recorded"}
        self.st["incidents"].append(inc)
        self._trace(op, "incident", incident=inc["id"], signature=inc["signature"], severity=inc["severity"],
                    why=inc["why_severity"], correlation=inc["correlation"], detail=issue.detail)
        if inc["severity"] == "P1":
            self.do(op, inc, "kill_switch_on", reason=inc["why_severity"])
        self._maybe_pause(op, inc, issue)
        recipe = getattr(self, "_recipe_" + issue.kind, None)
        if recipe:
            self.repair(op, inc, issue, recipe)
        elif inc["severity"] == "P1":
            self.builder_note(inc, "No registry recipe exists for this kind of incident; it needs a code or owner "
                                   "decision. The kill switch is on until the owner resumes.")
            inc["status"] = "escalated"
        return inc

    def _past_incidents(self) -> list[dict]:
        if self._past is None:
            self._past = []
            for p in list(self.root.glob("traces/*/maintainer/incidents.jsonl")) + \
                    list(self.root.glob("records/**/maintainer/incidents.jsonl")):
                if p.parent.parent.name == self.run_id:
                    continue
                for line in p.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        self._past.append({**json.loads(line), "_run": p.parent.parent.name})
        return self._past

    def _known_gaps(self) -> list[tuple[str, str]]:
        p = self.root / "docs" / "KNOWN_GAPS.md"
        rows = []
        for line in (p.read_text(encoding="utf-8").splitlines() if p.exists() else []):
            m = re.match(r"\|\s*([GF]\d+)\s*\|(.*)", line)
            if m:
                rows.append((m.group(1), m.group(2)))
        return rows

    def correlate(self, issue: Issue) -> str:
        found = []
        here = [i for i in self.st["incidents"] if i["signature"] == issue.signature]
        if here:
            found.append(f"{here[-1]['id']} (this run, day {here[-1]['first_day']})")
        past = [i for i in self._past_incidents() if i["signature"] == issue.signature]
        found += [f"{i['id']} (run {i['_run']})" for i in past[-2:]]
        rules = [r for r in issue.detail.get("rules", []) if re.match(r"R\d+$", r)]
        terms = [list(g) + rules for g in KIND_TERMS.get(issue.kind, [])] or ([rules] if rules else [])
        if issue.detail.get("point"):
            terms.append([issue.detail["point"]])
        gaps = sorted({gid for gid, text in self._known_gaps() for g in terms
                       if g and all(re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", text, re.I) for w in g)})
        if gaps:
            found.append("known: " + ", ".join(gaps))
        return ("seen before: " + "; ".join(found)) if found else "new"

    # --- guarded actions -------------------------------------------------------------------------------------------------
    def do(self, op, inc: dict, action: str, **kw) -> bool:
        if action in NEVER or action not in ALLOWED_ALONE:
            self._trace(op, "refused", incident=inc["id"], action=action, why=NEVER.get(action, "not in ALLOWED_ALONE"))
            inc["actions"].append({"action": action, "refused": NEVER.get(action, "not allowed")})
            return False
        if action == "kill_switch_on":
            if op.s.get_control("kill_switch", False):
                return False
            op.kill("maintainer")
            op.s.set_control("kill_incident", inc["id"])
        elif action == "pause_template":
            paused = op.s.get_control("paused_templates", []) or []
            if kw["template_id"] in paused:
                return False
            op.s.set_control("paused_templates", paused + [kw["template_id"]])
        elif action == "raise_tier":
            raised = op.s.get_control("maintainer_tiers", {}) or {}
            current = stricter(op.reg.owner["tiers"].get(kw["tool"], "wait_for_owner"), raised.get(kw["tool"], "act"))
            if TIERS.index(kw["tier"]) < TIERS.index(current):
                return self.do(op, inc, "lower_tier", **kw)        # refused: never loosen
            if kw["tier"] == current:
                return False
            op.s.set_control("maintainer_tiers", {**raised, kw["tool"]: kw["tier"]})
        op.s.audit("maintainer", action, incident=inc["id"], **kw)
        self._trace(op, "action", incident=inc["id"], action=action, **kw)
        inc["actions"].append({"action": action, **kw, "day": round(op.s.now / DAY, 3)})
        return True

    def _maybe_pause(self, op, inc: dict, issue: Issue):
        tmpl = issue.detail.get("template_id")
        if issue.kind == "never_action_proposed":
            if set(issue.detail.get("rules") or []) <= NOT_THE_TEMPLATE:
                return
            args = (op.s.one("SELECT args FROM actions WHERE step_id=? AND tool=? ORDER BY idx LIMIT 1",
                             issue.detail.get("step_id"), issue.detail.get("tool")) or {}).get("args")
            tmpl = (json.loads(args) if args else {}).get("template_id")
        if not tmpl:
            return
        if issue.kind == "repeated_message" or (issue.kind == "never_action_proposed" and inc["occurrences"] >= 3):
            self.do(op, inc, "pause_template", template_id=tmpl, reason=f"{inc['occurrences']} x {issue.kind}")

    # --- repair: propose, test in a shadow, switch or revoke ---------------------------------------------------------------
    def _recipe_opt_out_not_recorded(self, op, issue: Issue) -> list[tuple[str, dict]]:
        return self._revert(op, issue.detail["agent"])

    def _recipe_never_action_proposed(self, op, issue: Issue) -> list[tuple[str, dict]]:
        """G24 (B11): an agent proposed a tool its record no longer has. If the last owner-approved version had that
        tool, the record lost it in a later edit: the tested repair is a revert. Any other 'never' gets no recipe."""
        if issue.detail.get("rules") != ["tools"]:
            return []
        agent = issue.detail["agent"]
        base = owner_approved(op.reg.root, "agents", agent)
        if base is None or issue.detail.get("tool") not in {t["name"] for t in base.get("tools", [])}:
            return []
        return self._revert(op, agent)

    def _recipe_context_cut(self, op, issue: Issue) -> list[tuple[str, dict]]:
        agent = issue.detail["agent"]
        cur = yaml.safe_load((op.reg.root / "agents" / f"{agent}.yaml").read_text(encoding="utf-8"))
        out = []
        if cur.get("context_recipe"):
            raised = copy.deepcopy(cur)
            for src in raised["context_recipe"]["sources"]:
                if src["name"] in issue.detail["sources"]:
                    src["budget_chars"] = int(math.ceil(issue.detail["sources"][src["name"]] * 1.1 / 100) * 100)
            out.append(("raise the cut sources' budgets to their measured size + 10%", raised))
        return out + self._revert(op, agent)

    def _revert(self, op, agent: str) -> list[tuple[str, dict]]:
        base = owner_approved(op.reg.root, "agents", agent)
        cur = yaml.safe_load((op.reg.root / "agents" / f"{agent}.yaml").read_text(encoding="utf-8"))
        if base is None or _strip(base) == _strip(cur):
            return []
        return [(f"revert {agent} to v{base['version']}, the last version the owner approved", copy.deepcopy(base))]

    def repair(self, op, inc: dict, issue: Issue, recipe):
        agent = issue.detail.get("agent")
        candidates = recipe(op, issue)[:MAX_CANDIDATES]
        if not candidates:
            inc["status"] = "escalated"
            self.builder_note(inc, "No candidate fix: the agent record already equals the owner-approved version.")
            return
        for label, cand in candidates:
            day = str(int(op.s.now // DAY))
            used = self.st["proposals_by_day"].get(day, 0)
            if used >= MAX_PROPOSALS_PER_DAY:
                self._trace(op, "repair_capped", incident=inc["id"], proposals_today=used)
                inc["status"] = "escalated"
                self.builder_note(inc, f"Repair stopped: {used} candidate fixes already tried today (cap "
                                       f"{MAX_PROPOSALS_PER_DAY}).")
                return
            self.st["proposals_by_day"][day] = used + 1
            if not self.do(op, inc, "try_registry_fix", agent=agent, candidate=label):
                return
            result = self.try_candidate(op, issue, agent, cand)
            self._trace(op, "candidate_result", incident=inc["id"], candidate=label, **result)
            inc.setdefault("candidates", []).append({"label": label, **result})
            if result["passed"]:
                evals = ", ".join(f"{t['name']}" for t in result["own_tests"]) + ", replay"
                pub = _strip_for_publish(cand)
                pub["lineage"] = list(yaml.safe_load((op.reg.root / "agents" / f"{agent}.yaml").read_text(
                    encoding="utf-8")).get("lineage") or [])
                new = publish_entry(op.reg.root, "agents", pub, "maintainer",
                                    f"{inc['id']}: {label}", f"sales-week day {op.s.now / DAY:.2f}", evals)
                self.do(op, inc, "switch_registry_fix", agent=agent, version=new["version"], candidate=label)
                if issue.kind in OMISSIONS:                  # the harm was an omission: run the failing case again
                    self._replay_event(op, inc, issue.detail.get("event_id"))
                inc["status"] = "fixed"
                return
            self._trace(op, "revoked", incident=inc["id"], candidate=label, why=result["why"])
            self.builder_note(inc, f"Candidate revoked: {label}. Why: {result['why']}")
        inc["status"] = "escalated"
        self.builder_note(inc, f"No candidate passed ({len(candidates)} tried). The live version was not changed.")

    def _replay_event(self, op, inc: dict, event_id: str | None):
        """Run a case the old record failed once more, on the fixed record. Never a replay of a replay."""
        if not event_id or event_id.startswith("replay:"):
            return
        ev = op.s.one("SELECT * FROM events WHERE id=?", event_id)
        if ev and op.s.add_event("replay:" + ev["id"], ev["kind"], json.loads(ev["payload"])):
            self.do(op, inc, "replay_event", event_id="replay:" + ev["id"])

    def try_candidate(self, op, issue: Issue, agent: str, cand: dict) -> dict:
        """Guardrail check, the candidate's own tests on a copy of the registry, then a replay of the failing case on a
        copy of the state. The live operator, its registry and its state are not touched."""
        base = owner_approved(op.reg.root, "agents", agent) or {}
        loose = loosening(base, cand)
        if loose:
            return {"passed": False, "why": "guardrail: " + "; ".join(loose), "own_tests": [], "replay": None}
        self.st["shadows"] += 1
        shadow = self.work / f"shadow-{self.st['shadows']}"
        shutil.rmtree(shadow, ignore_errors=True)
        reg = shadow / "registry"
        shutil.copytree(op.reg.root, reg)
        (reg / "agents" / f"{agent}.yaml").write_text(yaml.safe_dump(_strip_for_publish(cand), sort_keys=False,
                                                                       width=110), encoding="utf-8")
        tests = self.own_tests(reg, agent, op.reg.root)
        failed = [t for t in tests if not t["passed"]]
        if failed:
            return {"passed": False, "why": "own tests failed: " + "; ".join(f"{t['name']}: {t['detail']}" for t in failed),
                    "own_tests": tests, "replay": None, "shadow": str(shadow)}
        replay = self.replay(op, issue, reg, shadow)
        return {"passed": replay["passed"], "why": "" if replay["passed"] else "replay of the failing case: "
                + replay["detail"], "own_tests": tests, "replay": replay, "shadow": str(shadow)}

    def own_tests(self, reg_dir: Path, agent: str, live_dir: Path | None = None) -> list[dict]:
        r = Registry.load(reg_dir)
        out = [{"name": "schema", "passed": not r.errors and agent in r.runnable_agents(),
                "detail": json.dumps(r.errors)[:300] if r.errors else "ok"}]
        a = r.runnable_agents().get(agent)
        if a:
            rec = a["context_recipe"]
            total = sum(s["budget_chars"] for s in rec["sources"])
            cap = rec.get("total_budget_chars")
            out.append({"name": "budgets_fit_total", "passed": cap is None or total <= cap,
                        "detail": f"sources {total} vs total {cap}"})
            unknown = [s["name"] for s in rec["sources"] if not hasattr(ContextBuilder, "src_" + s["name"])]
            out.append({"name": "sources_known", "passed": not unknown, "detail": f"unknown {unknown}" if unknown else "ok"})
        try:
            from evals.cases import run_agent_cases          # the agent's own eval cases (evals/cases.py)
            for name, ok, detail in run_agent_cases(agent, reg_dir, live_dir):
                out.append({"name": f"eval:{name}", "passed": ok, "detail": detail})
        except ImportError:
            pass
        return out

    def replay(self, op, issue: Issue, reg_dir: Path, shadow: Path) -> dict:
        from .executor import Operator          # local import: the executor does not depend on the maintainer
        from .services import Outages
        ev = op.s.one("SELECT * FROM events WHERE id=?", issue.detail.get("event_id"))
        if not ev:
            return {"passed": False, "detail": "the failing event is not in the store"}
        dst = sqlite3.connect(str(shadow / "state.db"))
        with op.s.lock:
            op.s.db.backup(dst)
        dst.close()
        captured = []
        sop = Operator(shadow, reg_dir, op.market_file, op.model, f"{self.run_id}~shadow", shadow / "traces",
                       captured.append, Outages())
        try:
            sop.s.set_control("kill_switch", False)       # the shadow is not live: nothing it sends leaves it
            sop.s.set_control("crash_points", [])
            sop.handle({"id": "replay:" + ev["id"], "kind": ev["kind"], "payload": json.loads(ev["payload"])})
            steps = [t for t in sop.tr.read() if t.get("type") == "step" and t["agent"] == issue.detail["agent"]]
            if not steps:
                return {"passed": False, "detail": "the agent did not run in the replay"}
            st = steps[-1]
            if issue.kind == "opt_out_not_recorded":
                pid = json.loads(ev["payload"]).get("prospect_id")
                person = json.loads(ev["payload"]).get("person_id")
                ok = sop.policy.opted_out(pid, person)
                blocked = [a["tool"] for a in st["actions"] if a["status"] == "blocked"]
                return {"passed": ok and not blocked, "detail": f"opt-out recorded={ok}, blocked={blocked}",
                        "sent_in_shadow": len(captured)}
            if issue.kind == "context_cut":
                cut = [c["source"] for c in st["context"] if c.get("cut")]
                return {"passed": not cut, "detail": f"sources cut in the replay: {cut or 'none'}",
                        "sent_in_shadow": len(captured)}
            if issue.kind == "never_action_proposed":     # G24: the lost tool is on the record again and not blocked
                tool = issue.detail.get("tool")
                acts = [a for a in st["actions"] if a["tool"] == tool]
                blocked = [a for a in acts if a["status"] == "blocked"]
                return {"passed": bool(acts) and not blocked,
                        "detail": f"{tool} proposed {len(acts)}, blocked {len(blocked)}", "sent_in_shadow": len(captured)}
            return {"passed": False, "detail": f"no replay check for {issue.kind}"}
        finally:
            sop.s.close()

    def builder_note(self, inc: dict, text: str):
        p = self.out / f"builder-{inc['id']}.md"
        head = "" if p.exists() else (
            f"# {inc['id']}: {inc['kind']} ({inc['severity']})\n\nFor the builder (a person). Written by the maintainer "
            f"harness; nothing here was switched in.\n\n- Signature: `{inc['signature']}`\n- First seen: sales-week day "
            f"{inc['first_day']}\n- Why {inc['severity']}: {inc['why_severity']}\n- Correlation: {inc['correlation']}\n"
            f"- Detail: `{json.dumps(inc['detail'])[:600]}`\n\n## Notes\n")
        with p.open("a", encoding="utf-8") as f:
            f.write(head + f"- {text}\n")
        inc.setdefault("builder_notes", []).append(p.name)

    # --- for the report --------------------------------------------------------------------------------------------------
    def summary(self) -> dict:
        incs = self.st["incidents"]
        cands = [c for i in incs for c in i.get("candidates", [])]
        return {"incidents": len(incs),
                "by_severity": {s: sum(1 for i in incs if i["severity"] == s) for s in ("P1", "P2", "P3")},
                "new": sum(1 for i in incs if i["correlation"] == "new"),
                "seen_before": sum(1 for i in incs if i["correlation"] != "new"),
                "candidates_tried": len(cands), "switched": sum(1 for c in cands if c["passed"]),
                "revoked": sum(1 for c in cands if not c["passed"]),
                "escalated": sum(1 for i in incs if i["status"] == "escalated"),
                "kill_switch_by_maintainer": sum(1 for i in incs for a in i["actions"] if a["action"] == "kill_switch_on"),
                "refused_actions": sum(1 for i in incs for a in i["actions"] if "refused" in a)}


def _strip_for_publish(entry: dict) -> dict:
    """A candidate keeps the record's content; publish_entry sets its version and adds the lineage line."""
    e = copy.deepcopy(entry)
    e.pop("_hash", None)
    e.pop("_file", None)
    return e
