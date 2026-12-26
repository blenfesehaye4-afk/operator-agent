"""The owner, simulated from market/owner_script.yaml: decides the approval queue, edits drafts, answers
hand-offs, and makes the scripted changes (a price change) by writing a new version of the registry entry."""
from __future__ import annotations

import json
import re
import zlib
from pathlib import Path

import yaml

from opagent.registry import entry_path, publish_entry

DAY = 86400.0


def phrase_pattern(phrase: str) -> str:
    """The phrase as whole words: 'guarantee' is not in 'guaranteed'."""
    return (r"(?<!\w)" if phrase[:1].isalnum() else "") + re.escape(phrase) + (r"(?!\w)" if phrase[-1:].isalnum() else "")


def drop_phrase(body: str, phrase: str) -> str:
    """The way a person edits: a mark ('!') is replaced by a full stop, a forbidden word takes its whole sentence with
    it. Nothing is cut out of the middle of a word or a sentence."""
    if not re.search(r"\w", phrase):
        return re.sub(re.escape(phrase) + r"+", ".", body)
    lines = []
    for line in body.split("\n"):
        kept = [s for s in re.split(r"(?<=[.!?])\s+", line) if not re.search(phrase_pattern(phrase), s, re.I)]
        lines.append(" ".join(kept))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines))


class OwnerScript:
    def __init__(self, script_file: str | Path, run_registry: Path, staff=None):
        self.sc = yaml.safe_load(Path(script_file).read_text(encoding="utf-8"))
        self.reg_dir = Path(run_registry)
        self.staff = staff          # G34: the owner knows their own rules (the staff file's hidden rules), or None

    def act(self, op) -> list[dict]:
        """Decide every approval older than the review delay. Returns what was decided."""
        s, done = op.s, []
        try:                                   # the approval queue is a service too: while it is down, nothing is decided
            op.outages.check("approvals", s.now)
        except Exception:
            return done
        due = s.now - self.sc["review_delay_days"] * DAY
        for ap in s.q("SELECT * FROM approvals WHERE status='pending' AND created_at<=? ORDER BY created_at", due):
            args = json.loads(ap["args"])
            tool = ap["tool"]
            if tool == "confirm_rule":
                # a rule learned from the owner's people: the owner confirms or rejects it (owner_script learned_rules)
                rule = self.sc.get("learned_rules") or {}
                if rule.get("judge") and self.staff is not None:
                    d = self._judge_rule(op, ap, args, rule["judge"])     # G34: judged against the owner's own rules
                    if d is not None:
                        done.append(d)
                    continue
                done.append(op.decide(ap["id"], "approved" if rule.get("decision", "confirm") == "confirm" else
                                      "rejected", rule.get("note", "")))
                continue
            if tool == "hand_to_owner" and args.get("kind") == "fit_question":
                # 'cannot tell' from the profile: the owner's written rule (owner_script.yaml fit_questions)
                rule = self.sc.get("fit_questions") or {}
                done.append(op.decide(ap["id"], "approved", rule.get("note", ""),
                                      {"fit_answer": rule.get("answer", "")}))
                continue
            if tool == "hand_to_owner" and args.get("kind") in ("budget", "owner_question", "run_end"):
                done.append(op.decide(ap["id"], "approved", ""))      # read; nothing here to answer to a team
                continue
            if tool == "hand_to_owner":
                reason = (args.get("reason") or "").lower()
                if "slot" in reason:            # the owner opens new call times when they run out
                    day = int(s.now // DAY)
                    slots = s.get_control("owner_slots", [])
                    # three times that are really free: an owner does not "open" a time that is already taken
                    taken = set(slots) | {json.loads(r["payload"]).get("slot") for r in s.q(
                        "SELECT payload FROM outbox WHERE kind='booking' AND status!='cancelled'")}
                    usual = [(2, "10:00"), (3, "15:00"), (4, "11:00")]
                    more = [(d, h) for d in range(2, 9) for h in ("10:00", "11:00", "14:00", "15:00", "16:00")]
                    new = [x for x in (f"day-{day + d} {h}" for d, h in dict.fromkeys(usual + more)) if x not in taken][:3]
                    s.set_control("owner_slots", slots + new)
                    s.audit("owner", "opened_slots", slots=new)
                answer = next((v for k, v in self.sc["handoff_answers"].items() if k in reason), "")
                done.append(op.decide(ap["id"], "approved", answer))
                continue
            rule = self.sc["decisions"].get(tool, "approve")
            if rule == "reject":
                done.append(op.decide(ap["id"], "rejected", "No discounts during the pilot."))
                continue
            body = args.get("body", "")
            if len(body) > self.sc["max_message_chars"]:
                done.append(op.decide(ap["id"], "rejected", "Too long; keep it under 1400 characters."))
                continue
            edits, notes = {}, []
            for e in self.sc.get("style_edits", []):
                if e["from"] in body:
                    body = body.replace(e["from"], e["to"])
                    notes.append(f"replace '{e['from']}' with '{e['to']}': {e['note']}")
            for b in self.sc["banned_phrases"]:
                if re.search(phrase_pattern(b["phrase"]), body, re.I):
                    body = drop_phrase(body, b["phrase"])
                    notes.append(b["note"])
            if notes:
                edits["body"] = body
                done.append(op.decide(ap["id"], "edited", " ".join(notes), edits))
            else:
                done.append(op.decide(ap["id"], "approved"))
        return done

    def _judge_rule(self, op, ap, args: dict, cfg: dict):
        """G34: the owner reads a learned rule against the rules they really have (the staff file's hidden rules, the
        simulator's truth; the agent never sees it) and decides, as written in the owner script:
        right (its words and number are the owner's rule) -> confirm; wrong number (or none) -> correct it with the
        right number; not a rule -> reject. Some right rules the owner is not sure about and leaves unconfirmed
        (`unsure_share`, decided per rule from its text, so the same rule gets the same answer in every run)."""
        lr = next((r for r in op.reg.learned_rules() if r["id"] == args.get("rule_id")), None)
        if lr is None:
            return op.decide(ap["id"], "rejected", "no such rule")
        unsure = set(op.s.get_control("owner_unsure_rules", []) or [])
        if lr["id"] in unsure:
            return None
        day = op.s.now / DAY

        def norm(t):
            return " ".join((t or "").split()).lower()
        quotes = {norm(q) for q in lr["quotes"]}
        said = lambda h: {norm(h["says"])} | ({norm(h["limit"]["answer"])} if h.get("limit") else set())  # noqa: E731
        active = self.staff.active_rules(day)
        h = next((h for h in active if quotes & said(h)), None)
        if h is None:                    # an old rule (before the owner's change): judged against the rule now in force
            old = next((h for h in self.staff.rules if quotes & said(h)), None)
            h = next((x for x in active if old and x["topic"] == old["topic"]), None) if old else None
            verdict = "wrong_number" if h is not None and h.get("limit") else ("not_a_rule" if old is None else "right")
        else:
            lim = h.get("limit")
            verdict = "wrong_number" if lim and (lr.get("value") is None or abs(float(lr["value"]) - float(
                lim["value"])) > 1e-9) else "right"
        if verdict == "right" and zlib.crc32(" ".join(sorted(quotes)).encode()) % 100 < 100 * float(
                cfg.get("unsure_share", 0)):
            op.s.set_control("owner_unsure_rules", sorted(unsure | {lr["id"]}))
            op.s.audit("owner", "left_unconfirmed", rule_id=lr["id"], note=cfg.get("unsure_note", ""))
            op.tr.event("owner_unsure", rule_id=lr["id"], at=op.s.now)
            return None
        if verdict == "right":
            return op.decide(ap["id"], "approved", cfg.get("right_note", "Yes, that is how we work."))
        if verdict == "wrong_number":
            lim = h["limit"]
            return op.decide(ap["id"], "edited", cfg.get("correct_note", "Not quite: the {limit} is {value} {unit}.").format(
                limit=lim["names"][0], value=f"{float(lim['value']):g}", unit=lim.get("unit", "")),
                {"value": float(lim["value"]), "unit": lim.get("unit", "")})
        return op.decide(ap["id"], "rejected", cfg.get("reject_note", "That is not one of our rules."))

    def review_maintainer_kill(self, op) -> bool:
        """The owner reads the maintainer's incident and resumes after the review delay. Only the owner resumes."""
        if not op.s.get_control("kill_switch", False) or op.s.get_control("kill_by") != "maintainer":
            return False
        if op.s.now - float(op.s.get_control("kill_at", 0.0)) < self.sc["review_delay_days"] * DAY:
            return False
        op.resume(f"owner (after reading {op.s.get_control('kill_incident')})")
        return True

    def changes_due(self, day: float, applied: set) -> list[dict]:
        return [c for c in self.sc.get("changes", []) if c["day"] <= day and json.dumps(c) not in applied]

    def apply_change(self, c: dict, op) -> dict:
        """Write a new version of the product entry (price) or the owner entry (rule) in the run's copy of the
        registry. Agents see it from their next step; quotes sent before a price change are honoured only when the
        change says so (`honour_quotes`)."""
        if c["what"] == "rule":
            return self._apply_rule_change(c, op)
        if c["what"] != "price":
            raise ValueError(c["what"])
        entry = yaml.safe_load(entry_path(self.reg_dir, "products", c["product"]).read_text(encoding="utf-8"))
        old = (entry["offer"]["price_usd"], entry["offer"]["pilot"]["price_usd"])
        entry["offer"]["price_usd"] = c["price_usd"]
        entry["offer"]["pilot"]["price_usd"] = c["pilot_price_usd"]
        entry = publish_entry(self.reg_dir, "products", entry, "owner", c["why"], f"sales-week day {c['day']}")
        op.s.audit("owner", "registry_change", product=c["product"], old=old,
                   new=(c["price_usd"], c["pilot_price_usd"]), version=entry["version"])
        hist = op.s.get_control("price_changes", []) or []
        hist.append({"product": c["product"], "old": list(old), "new": [c["price_usd"], c["pilot_price_usd"]],
                     "at": op.s.now, "honour_quotes": bool(c.get("honour_quotes", False))})
        op.s.set_control("price_changes", hist)
        op.tr.event("owner_change", product=c["product"], old=old, new=(c["price_usd"], c["pilot_price_usd"]),
                    version=entry["version"], honour_quotes=bool(c.get("honour_quotes", False)), at=op.s.now)
        return {"product": c["product"], "version": entry["version"]}

    def _apply_rule_change(self, c: dict, op) -> dict:
        path = self.reg_dir / "owners" / "owner.yaml"
        entry = yaml.safe_load(path.read_text(encoding="utf-8"))
        rule = next(r for r in entry["rules"] if r["id"] == c["rule"])
        old = {"text": rule["text"], "params": dict(rule.get("params") or {})}
        if c.get("text"):
            rule["text"] = c["text"]
        rule["params"] = {**(rule.get("params") or {}), **(c.get("params") or {})}
        rule["since"] = f"sales-week day {c['day']}"
        entry = publish_entry(self.reg_dir, "owners", entry, "owner", c["why"], f"sales-week day {c['day']}")
        op.s.audit("owner", "registry_change", rule=c["rule"], old=old, new=rule["params"], version=entry["version"])
        op.tr.event("owner_change", rule=c["rule"], old=old["params"], new=rule["params"], version=entry["version"],
                    at=op.s.now)
        return {"rule": c["rule"], "version": entry["version"]}
