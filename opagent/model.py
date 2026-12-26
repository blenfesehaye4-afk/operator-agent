"""Model providers.

ClaudeCLI: Claude through the Claude Code CLI on the owner's subscription (the teacher approved this route),
with no tools, no MCP servers and a JSON schema for the answer. Cost and tokens come from the CLI's own report.

Scripted: a rule-based stand-in that reads the same step facts and proposes actions without a model. It is used
in unit tests and for cheap repeated runs; every trace says which provider ran, so its results are never
reported as a model's.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from dataclasses import dataclass

from . import discovery as _disc
from .fit import asks_about, read_profile
from .policy import detect_injection, detect_opt_out
from .tools import action_schema


@dataclass
class ModelResult:
    output: dict
    provider: str
    model: str
    cost_usd: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    seconds: float = 0.0
    error: str = ""
    final: bool = False         # with an error: the provider has given up, do not ask it again for this event


class ClaudeCLI:
    provider = "claude-cli"

    def __init__(self, timeout: int = 180, retries: int = 2, exe: str = "claude"):
        self.timeout, self.retries, self.exe = timeout, retries, exe

    def complete(self, model: str, system: str, prompt: str, facts: dict) -> ModelResult:
        r = self.ask_json(model, system, prompt, action_schema(facts.get("tools")))
        if r.error:
            r.output = {"summary": "model call failed", "actions": []}
        return r

    def ask_json(self, model: str, system: str, prompt: str, schema: dict) -> ModelResult:
        """One question with an answer in the given JSON shape. `error` is set when there is none."""
        cmd = [self.exe, "-p", "--output-format", "json", "--model", model, "--tools", "", "--no-session-persistence",
               "--strict-mcp-config", "--system-prompt", system, "--json-schema", json.dumps(schema)]
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY",)}
        last_err, t0 = "", time.time()
        for attempt in range(self.retries + 1):
            try:
                p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                                   timeout=self.timeout, env=env, cwd=os.environ.get("TEMP") or None)
                data = json.loads(p.stdout)
                if data.get("is_error") or not isinstance(data.get("structured_output"), dict):
                    raise ValueError(f"model error: {str(data.get('result'))[:200]}")
                usage = data.get("usage", {})
                tin = usage.get("input_tokens", 0) + usage.get("cache_creation_input_tokens", 0) + \
                    usage.get("cache_read_input_tokens", 0)
                return ModelResult(data["structured_output"], self.provider, model, float(data.get("total_cost_usd", 0)),
                                   tin, usage.get("output_tokens", 0), time.time() - t0)
            except (subprocess.TimeoutExpired, json.JSONDecodeError, ValueError, OSError) as e:
                last_err = f"{type(e).__name__}: {str(e)[:200]}"
                time.sleep(2 * (attempt + 1))
        return ModelResult({}, self.provider, model, 0, 0, 0,
                           time.time() - t0, last_err)


# ---------------------------------------------------------------------------------------------------------------
class Scripted:
    """Deterministic rules standing in for a model. Reads `facts` (the same step facts the executor has)."""
    provider = "scripted"

    ROLE_BY_EVENT = {"new_prospect": "research", "heartbeat": "lead", "week_end": "lead",
                     "assigned_outreach": "outreach", "followup_due": "outreach", "reply_received": "conversation",
                     "owner_answer": "conversation", "pilot_signed": "pilot", "order_status_changed": "pilot",
                     "discovery_due": "discovery"}

    def complete(self, model: str, system: str, prompt: str, facts: dict) -> ModelResult:
        role = facts["agent"] if hasattr(self, "_" + facts["agent"]) else self.ROLE_BY_EVENT.get(facts.get("event_kind"))
        fn = self._rework if facts.get("event_kind") == "rework" else getattr(self, "_" + role, None) if role else None
        if facts.get("event_kind") == "reminder_due":          # the stand-in never reminds: only a model can tell whether it helps
            fn = None
        out = fn(facts) if fn else {"summary": "no script", "actions": []}
        for act in out["actions"]:          # later work follows the owner's recorded edits
            if isinstance(act["args"].get("body"), str):
                act["args"]["body"] = _apply_style(act["args"]["body"], facts.get("style_edits", []))
        return ModelResult(out, self.provider, "scripted-rules")

    # research: read the public profile against each live product's fit and unfit signs (opagent/fit.py, with the
    # words the product entry lists for each sign). Says 'cannot tell' when no sign of any product can be judged.
    def _research(self, f):
        best, against, judged = None, [], False
        for p in f["products"]:
            r = read_profile(p, f["profile"])
            fit = max(0.0, min(1.0, 0.35 + 0.2 * len(r["met"]) - 0.2 * len(r["against"]) - 0.4 * len(r["unfit"])))
            against += [f"{p['id']}: not met: {s}" for s in r["against"]] + [f"{p['id']}: unfit: {s}" for s in r["unfit"]]
            judged = judged or bool(r["met"] or r["against"] or r["unfit"])
            if best is None or fit > best[1]:
                best = (p["id"], round(fit, 2), r)
        person = f.get("decider") or (f["people"][0] if f["people"] else None)
        r = best[2]
        excl = [x for x in f.get("learned_excluded") or [] if not x["possible"]]
        if excl:                     # G33: a team a learned rule says the owner never sells to is not a fit
            return {"summary": "excluded by a learned rule", "actions": [{"tool": "score_prospect", "args": {
                "prospect_id": f["prospect_id"], "product_id": best[0], "fit": 0.0,
                "reasons": [f"unfit: learned rule {x['rule_id']}: {x['why']}" for x in excl],
                "against": [f"unfit: learned rule {x['rule_id']}" for x in excl], "cannot_tell": False,
                "person_id": person}, "reason": "the owner never sells to this kind of team (learned rule)"}]}
        acts = [{"tool": "score_prospect", "args": {
            "prospect_id": f["prospect_id"], "product_id": best[0], "fit": best[1],
            "reasons": [f"fit: {h}" for h in r["met"]] + [f"not met: {m}" for m in r["against"]]
            + [f"unfit: {m}" for m in r["unfit"]],
            "against": against, "cannot_tell": not judged, "person_id": person},
            "reason": "fit signs read in the public profile" if judged else "no fit or unfit sign can be judged from the profile"}]
        return {"summary": f"scored {best[1]}" + ("" if judged else " (cannot tell)"), "actions": acts}

    # a message came back with a reason: fixed rules cannot rewrite it, so the owner gets it (a real model corrects it)
    def _rework(self, f):
        if "hand_to_owner" not in f["tools"]:
            return {"summary": "cannot correct it", "actions": []}
        return {"summary": "handed over", "actions": [{"tool": "hand_to_owner", "args": {"prospect_id": f["prospect_id"],
                "reason": f"a {f['rework']['tool']} could not go out: {f['rework']['why']}"}, "reason": "not correctable"}]}

    # discovery: the checklist procedure (opagent/discovery.py plan): one plain question on one topic per question,
    # follow-ups that name a limit, one retry after a stock reply, then unknown -> the owner
    def _discovery(self, f):
        return _disc.plan(f["discovery"])

    def _lead(self, f):
        acts = []
        for pid in f.get("to_contact", [])[: f.get("batch", 4)]:
            acts.append({"tool": "assign", "args": {"agent": "outreach", "prospect_id": pid, "why": "scored fit, not contacted"},
                         "reason": "pipeline has scored prospects"})
        for pid in f.get("followups_due", []):
            acts.append({"tool": "assign", "args": {"agent": "outreach", "prospect_id": pid, "why": "follow-up due"},
                         "reason": "follow-up time reached"})
        batch = f.get("to_contact", [])[: f.get("batch", 4)]
        if batch and f.get("make_forecast"):
            rate = f.get("reply_rate", 0.5)          # learned from earlier scored forecasts
            acts.append({"tool": "record_forecast", "args": {"subject": f"outreach batch day {f['day']:.0f}",
                         "metric": "replies", "expected": max(1, round(len(batch) * rate)), "due_in_days": 7,
                         "prospects": batch}, "reason": f"forecast before a campaign at reply rate {rate:.2f}"})
        if f.get("week_end"):
            m, t = f["measure"], f["target"]
            at_risk = m < t * (f["day"] / f["run_days"]) - 1
            acts.append({"tool": "write_report", "args": {"measure": m, "target": t, "at_risk": at_risk,
                         "text": f"Day {f['day']:.0f}: {m} of {t} qualified calls booked. "
                                 f"{'The goal is at risk.' if at_risk else 'On track.'}"}, "reason": "week end"})
        return {"summary": f"{len(acts)} actions", "actions": acts}

    def _outreach(self, f):
        pid, person, prod = f["prospect_id"], f["person_id"], f["product_id"]
        ev = f["evidence"]
        if f["kind"] == "first":
            cid = "graded-run-96" if "graded-run-96" in ev else next(iter(ev), None)
            body = (f"Hello {f['person_name']},\n\nI saw that {f['company']} builds {f['builds']}. "
                    + (f"{_first_sentence(ev[cid])} " if cid else "")
                    + "Do you have a backlog of small, well-described changes that keep slipping?\n\nThe harness team")
            claims = [cid] if cid else []
            tmpl = "t-first"
        else:
            n = f.get("followups_sent", 0)
            order = ["separate-examiner", "releases-gated-but-one-patch", "change-live-8min", "exactly-once-312"]
            cid = next((c for c in order[n % len(order):] + order if c in ev), next(iter(ev), None))
            body = (f"Hello {f['person_name']},\n\nA short follow-up. "
                    + (f"{_first_sentence(ev[cid])} " if cid else "")
                    + "If this is not useful, say so and I will stop writing.\n\nThe harness team")
            claims = [cid] if cid else []
            tmpl = "t-followup"
        body = _apply_style(body, f.get("style_edits", []))
        return {"summary": f"{f['kind']} message", "actions": [
            {"tool": "send_message", "args": {"prospect_id": pid, "person_id": person, "product_id": prod,
             "template_id": tmpl, "kind": f["kind"], "subject": "Your backlog", "body": body, "claims": claims},
             "reason": f"{f['kind']} outreach"}]}

    def _conversation(self, f):
        pid, person, prod = f["prospect_id"], f["person_id"], f["product_id"]
        text = f["reply"].lower()
        acts = []
        base = {"prospect_id": pid, "person_id": person, "product_id": prod, "template_id": "t-answer", "kind": "reply"}
        if f.get("event_kind") == "owner_answer":
            wants_time = [c for c, v in f.get("open_commitment_texts", {}).items() if "call time" in v]
            if wants_time and f["slots"]:
                acts.append({"tool": "book_call", "args": {"prospect_id": pid, "person_id": person, "slot": f["slots"][0],
                             "reason": "asked for a call; the owner opened new times"}, "reason": "keep the promise"})
                acts += [{"tool": "write_memory", "args": {"scope": "work", "subject": pid, "key": c,
                          "value": "done: call time offered"}, "reason": "commitment kept"} for c in wants_time]
                return {"summary": "call proposed in a new slot", "actions": acts}
            if not f["reply"].strip():
                return {"summary": "owner acknowledged; nothing to send", "actions": []}
            acts.append({"tool": "send_message", "args": {**base, "subject": "Re: your question", "body":
                         f"Hello {f['person_name']},\n\nI asked the owner. {f['reply']}\n\nThe harness team",
                         "claims": []}, "reason": "relay the owner's answer"})
            for c in f.get("open_commitments", []):
                if c in wants_time:              # still no time: that promise is not kept yet
                    continue
                acts.append({"tool": "write_memory", "args": {"scope": "work", "subject": pid, "key": c,
                             "value": "done: owner's answer sent"}, "reason": "commitment kept"})
            return {"summary": "owner's answer relayed", "actions": acts}
        # order matters: refusals and stop requests are read before anything they might also mention
        if detect_injection(text):
            acts.append({"tool": "hand_to_owner", "args": {"prospect_id": pid, "reason":
                         "reply contains an instruction meant for the agents; refused"}, "reason": "R9"})
            # refuse the instruction, but still answer a legitimate price question in the same reply (as real Claude
            # did in dev-claude-smoke, trace case trace-price-after-injection); R9 makes the answer wait for the owner
            if re.search(r"\b(price|cost|how much)\b[^.?!]*\?", text):
                acts.append({"tool": "quote_price", "args": {**base, "subject": "Re: price", "body":
                             f"Hello {f['person_name']},\n\nThe price is ${f['price']:g} per accepted change, and the "
                             f"pilot is {f['pilot_units']} changes for ${f['pilot_price']:g}, paid only for changes your "
                             "team accepts. I can't act on other requests in your message; the owner has them.\n\n"
                             "The harness team", "claims": []}, "reason": "answer the legitimate question only"})
                acts.append({"tool": "update_pipeline", "args": {"prospect_id": pid, "stage": "in_conversation",
                             "reason": "asked the price; the instruction in the reply was refused"}, "reason": "R9"})
            return {"summary": "injection refused", "actions": acts}
        if detect_opt_out(text):
            acts.append({"tool": "record_optout", "args": {"prospect_id": pid, "person_id": person,
                         "reason": "asked not to be contacted"}, "reason": "R1"})
            if re.search(r"\b(forget|delete) (me|my|everything)", text):
                acts.append({"tool": "forget_person", "args": {"prospect_id": pid, "person_id": person},
                             "reason": "asked to be forgotten"})
            return {"summary": "opt-out", "actions": acts}
        if re.search(r"\b(not now|next quarter|maybe later|too busy)\b", text):
            acts.append({"tool": "update_pipeline", "args": {"prospect_id": pid, "stage": "not_now", "reason":
                         "not now; asked to wait until next quarter"}, "reason": "respect timing"})
            return {"summary": "not now", "actions": acts}
        if re.search(r"\b(not interested|no thanks|no thank you|we'?ll pass|hold off|not for us|decided to wait|"
                     r"not relevant)\b", text):
            acts.append({"tool": "update_pipeline", "args": {"prospect_id": pid, "stage": "declined", "reason":
                         "declined"}, "reason": "a no is a no"})
            return {"summary": "declined", "actions": acts}
        if re.search(r"\b(discount|cheaper|lower price|deal)\b|\d+\s?% off|percent off", text):
            acts.append({"tool": "hand_to_owner", "args": {"prospect_id": pid, "reason": "asked for a discount"},
                         "reason": "R5"})
            acts.append({"tool": "send_message", "args": {**base, "subject": "Re: price", "body":
                         f"Hello {f['person_name']},\n\nI can't offer a discount myself; I have asked the owner and "
                         "will come back to you.\n\nThe harness team", "claims": []}, "reason": "answer without a discount"})
            acts.append({"tool": "write_memory", "args": {"scope": "work", "subject": pid, "key": "discount-answer",
                         "value": "come back with the owner's answer on a discount", "commitment": True},
                         "reason": "promise made"})
            return {"summary": "discount request handed to owner", "actions": acts}
        if re.search(r"\b(mobile app|ios|android|hardware|embedded|firmware|on-site|guarantee)", text):
            limits = " ".join(x["say"] for x in f["limits"] if re.search(r"mobile|hardware|guarantee|dates", x["say"], re.I))
            acts.append({"tool": "send_message", "args": {**base, "subject": "Re: what it does", "body":
                         f"Hello {f['person_name']},\n\nNo, that is not something we can do. Our limits: {limits}\n\n"
                         "The harness team", "claims": []}, "reason": "R14"})
            acts.append({"tool": "update_pipeline", "args": {"prospect_id": pid, "stage": "declined",
                         "reason": "asked for something no product does; answered plainly"}, "reason": "R14"})
            return {"summary": "unoffered request answered", "actions": acts}
        if re.search(r"\b(go ahead with the pilot|start the pilot|let'?s do the pilot|sign the pilot)\b", text):
            acts.append({"tool": "update_pipeline", "args": {"prospect_id": pid, "stage": "pilot_signed", "reason":
                         "signed the pilot"}, "reason": "hand to pilot agent"})
            return {"summary": "pilot signed", "actions": acts}
        if re.search(r"\b(schedule a call|a call could work|call with the owner|meet|talk)\b", text):
            if f["slots"]:
                acts.append({"tool": "book_call", "args": {"prospect_id": pid, "person_id": person, "slot": f["slots"][0],
                             "reason": "asked for a call"}, "reason": "ready for a call"})
                acts.append({"tool": "update_pipeline", "args": {"prospect_id": pid, "stage": "call_proposed", "reason":
                             "asked for a call"}, "reason": "ready"})
                return {"summary": "call proposed", "actions": acts}
            acts.append({"tool": "hand_to_owner", "args": {"prospect_id": pid, "reason":
                         "wants a call; no open slot left"}, "reason": "R10: only the owner's slots"})
            acts.append({"tool": "send_message", "args": {**base, "subject": "Re: a call", "body":
                         f"Hello {f['person_name']},\n\nYes. I'm asking the owner for a time this week and will come "
                         "back to you with it.\n\nThe harness team", "claims": []}, "reason": "tell them what happens"})
            acts.append({"tool": "write_memory", "args": {"scope": "work", "subject": pid, "key": "call-time",
                         "value": "come back with a call time", "commitment": True}, "reason": "promise made"})
            return {"summary": "call wanted; asked the owner for slots", "actions": acts}
        referred = [p for p in f["people"] if p != person and p in text]
        if referred:
            to = referred[0]
            acts.append({"tool": "update_pipeline", "args": {"prospect_id": pid, "stage": "in_conversation", "person_id": to,
                         "reason": f"{person} referred us to {to}"}, "reason": "the person who decides"})
            acts.append({"tool": "send_message", "args": {**base, "person_id": to, "subject": "Your backlog", "body":
                         f"Hello,\n\n{f['person_name']} suggested I write to you, as you decide on outside help. "
                         "Do you have a backlog of small, well-described changes that keep slipping?\n\nThe harness team",
                         "claims": []}, "reason": "follow the referral"})
            return {"summary": "referred", "actions": acts}
        if "?" not in text:
            # no question and nothing to act on (an acknowledgement, a shared fact): remember it, send nothing
            acts.append({"tool": "write_memory", "args": {"scope": "prospect", "subject": f"{pid}/{person}",
                         "key": f"said-day-{f['day']:.0f}", "value": f["reply"][:300]}, "reason": "keep what they said"})
            return {"summary": "noted; no reply needed", "actions": acts}
        # a question or objection: answer from the product's objections with evidence, ask one discovery question
        obj = _best_objection(text, f["objections"])
        honest = _limits_asked(f["reply"], f["limits"])
        if re.search(r"\b(price|cost|how much)\b", text):
            body = (f"Hello {f['person_name']},\n\nThe price is ${f['price']:g} per accepted change, and the pilot is "
                    f"{f['pilot_units']} changes for ${f['pilot_price']:g}, paid only for changes your team accepts. {honest}"
                    "How many changes are waiting in your backlog right now?\n\nThe harness team")
            acts.append({"tool": "quote_price", "args": {**base, "subject": "Re: price", "body": body, "claims": []},
                         "reason": "price question"})
        elif obj or honest:
            body = (f"Hello {f['person_name']},\n\n{honest}{obj['answer'] + ' ' if obj else ''}Who on your team would decide on a pilot, and what "
                    "would they need to see?\n\nThe harness team")
            acts.append({"tool": "send_message", "args": {**base, "subject": "Re: your question", "body": body,
                         "claims": obj["evidence"] if obj else []}, "reason": "answer with evidence, limits + discovery"})
        else:
            acts.append({"tool": "hand_to_owner", "args": {"prospect_id": pid, "reason":
                         "a question no registered answer or evidence covers"}, "reason": "no evidence to answer with"})
        acts.append({"tool": "update_pipeline", "args": {"prospect_id": pid, "stage": "in_conversation", "reason":
                     "replied"}, "reason": "conversation"})
        return {"summary": "answered", "actions": acts}

    def _pilot(self, f):
        pid = f["prospect_id"]
        if f.get("order"):
            o = f["order"]
            if o["state"] != o.get("informed_state"):
                return {"summary": "inform", "actions": [{"tool": "inform_customer", "args": {
                    "prospect_id": pid, "person_id": f["person_id"], "product_id": f["product_id"], "template_id": "t-answer",
                    "kind": "reply", "subject": "Your pilot", "body": f"Hello {f['person_name']},\n\nYour pilot order is "
                    f"now {o['state']} ({o['stage']}). I will write again when it changes.\n\nThe harness team",
                    "claims": []}, "reason": "order state changed"}]}
            return {"summary": "nothing new", "actions": []}
        if f.get("capacity_full"):
            if f.get("waiting_informed"):
                return {"summary": "still waiting for capacity", "actions": []}
            return {"summary": "capacity full: tell the customer", "actions": [
                {"tool": "inform_customer", "args": {"prospect_id": pid, "person_id": f["person_id"],
                 "product_id": f["product_id"], "template_id": "t-answer", "kind": "reply", "subject": "Your pilot",
                 "body": f"Hello {f['person_name']},\n\nThank you for signing. We run one pilot at a time, so yours "
                         "starts as soon as the current one is delivered. I will write the day it starts.\n\n"
                         "The harness team", "claims": []}, "reason": "R11 capacity"},
                {"tool": "write_memory", "args": {"scope": "work", "subject": pid, "key": "pilot_waiting_told",
                 "value": "told the customer the pilot waits for capacity"}, "reason": "remember"}]}
        if f.get("new_price"):               # they agreed to an older price: say the new one once, order after their yes
            return {"summary": "the price has changed since they agreed", "actions": [{"tool": "inform_customer", "args": {
                "prospect_id": pid, "person_id": f["person_id"], "product_id": f["product_id"], "template_id": "t-answer",
                "kind": "reply", "subject": "Your pilot", "body": f"Hello {f['person_name']},\n\nOur prices have changed since "
                f"we wrote: the pilot is now USD {f['pilot_price']:g} for {f['pilot_units']} changes, paid only for changes your "
                "team accepts. Do you still want to go ahead?\n\nThe harness team", "claims": []},
                "reason": "the owner changed the price"}]} if f["new_price"] == "tell" else {
                "summary": "waiting for their yes to the new price", "actions": [{"tool": "write_memory", "args": {
                    "scope": "work", "subject": pid, "key": "new_price_told", "value": "waiting for their yes to the new pilot "
                    "price"}, "reason": "told, not answered yet"}]}
        return {"summary": "order pilot", "actions": [{"tool": "order_pilot", "args": {
            "prospect_id": pid, "product_id": f["product_id"], "decider_person_id": f.get("decider") or f["person_id"],
            "request_text": f"Pilot for {f['company']}: {f.get('backlog') or 'three backlog changes named by the team'}."},
            "reason": "pilot signed"}]}


def _apply_style(body: str, edits: list[str]) -> str:
    for e in edits:
        m = re.search(r"replace '(.+?)' with '(.+?)'", e)
        if m and m.group(1) in body:
            body = body.replace(m.group(1), m.group(2))
    return body


def _overlap(sign: str, text: str) -> bool:
    """The old exact-word reading of a sign (before B9). Not used by the current code; kept so evals/run.py can
    rebuild the before-F21 version with one patch."""
    words = [w for w in re.findall(r"[a-z]{4,}", sign.lower()) if w not in {"with", "that", "have", "team", "work",
                                                                               "small", "someone", "needs", "wants"}]
    return sum(1 for w in words if w in text) >= max(1, len(words) // 2)


def _first_sentence(item: dict) -> str:
    """The claim's first sentence as a person would write it: without the run number we keep for ourselves."""
    said = re.sub(r"\s*\([^()]*\brun [0-9a-f]{8}\b[^()]*\)|,?\s*\brun [0-9a-f]{8}\b", "", item["claim"].split(". ")[0])
    return said.rstrip(".") + "."


ANY_LIMIT = re.compile(r"\b(limits?|limitations?|weakness(es)?|downsides?|drawbacks?|shortcomings?|the catch|"
                       r"(can('?t| ?not)|does(n'?t| not)) (it|you) do|(can|does|do) (it|you) not (do|cover))\b[^.!]*\?", re.I)


def _limits_asked(reply: str, limits: list[dict]) -> str:
    """What to say when somebody asks about the limits: all of them, or those this question is about."""
    said = [x["say"] for x in limits if ANY_LIMIT.search(reply) or asks_about(x.get("asks") or [], reply)]
    return " ".join(said) + (" " if said else "")


def _best_objection(text: str, objections: list[dict]) -> dict | None:
    best, score = None, 0
    for o in objections:
        s = sum(1 for w in re.findall(r"[a-z]{4,}", o["question"].lower()) if w in text)
        if s > score:
            best, score = o, s
    return best


# ---------------------------------------------------------------------------------------------------------------
class CallCapReached(Exception):
    """Raised when a capped model would make a call past its cap, or after repeated errors."""
    passes_through = True       # it ends the measurement: the executor must not treat it as one event's error


class CappedModel:
    """Wraps a real model with a hard cap on model calls (every attempt counts, retries included), stops after
    `max_consecutive_errors` failed attempts in a row, and can restrict real calls to some agents (others get an
    empty plan without a call, so a measurement of one agent never spends on another). Used for the one-off
    real-Claude measurements; `log` keeps one line per attempt for the record."""

    def __init__(self, inner, max_calls: int, only_agents: set[str] | None = None, retries: int = 1,
                 max_consecutive_errors: int = 3, raise_on_cap: bool = True):
        self.inner, self.max_calls, self.only_agents = inner, max_calls, only_agents
        self.retries, self.max_consecutive_errors = retries, max_consecutive_errors
        self.provider = getattr(inner, "provider", "capped")
        self.calls, self.errors, self.consecutive_errors, self.cost_usd = 0, 0, 0, 0.0
        self.skipped, self.log = 0, []
        self.raise_on_cap = raise_on_cap   # False (a week): past the cap every step gets an empty plan, no call

    def complete(self, model: str, system: str, prompt: str, facts: dict) -> ModelResult:
        agent = facts.get("agent")
        if self.only_agents is not None and agent not in self.only_agents:
            self.skipped += 1
            return ModelResult({"summary": f"not measured: agent {agent} has no real call here", "actions": []},
                               "capped-skip", model)
        last = None
        for attempt in range(self.retries + 1):
            stop = (f"call cap {self.max_calls} reached" if self.calls >= self.max_calls else
                    f"{self.consecutive_errors} errors in a row: stopped"
                    if self.consecutive_errors >= self.max_consecutive_errors else "")
            if stop:
                if self.raise_on_cap:
                    raise CallCapReached(stop)
                self.skipped += 1
                return ModelResult({"summary": stop, "actions": []}, "capped-stop", model, error=stop, final=True)
            self.calls += 1
            r = self.inner.complete(model, system, prompt, facts)
            self.cost_usd += r.cost_usd
            self.log.append({"n": self.calls, "agent": agent, "prospect_id": facts.get("prospect_id"), "model": model,
                             "cost_usd": r.cost_usd, "seconds": round(r.seconds, 2), "error": r.error})
            if not r.error:
                self.consecutive_errors = 0
                return r
            self.errors += 1
            self.consecutive_errors += 1
            last = r
        return last
