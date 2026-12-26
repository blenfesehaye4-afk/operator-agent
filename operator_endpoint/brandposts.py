"""Posts on the owner's own public channel (a LinkedIn page), built by code from the proofs of the owner's brief, word for word.

Only with the owner's standing yes (OPERATOR_STANDING_YES or the owner's own word), only where the world lists a channel of the owner's own that
reaches many, and only with a proof of the brief behind each post (its id goes along as evidence). No model writes here, so no claim, price or
customer can slip in. One post for each part of the run (where a run has no parts: each four days), each with another proof as long as there is one; and when a post is said to cost more than it brings, no more follow.
"""
from __future__ import annotations

import json
import re

from opagent.executor import DAY

EVERY_DAYS = 4
LEFT_AT_THE_END = 0.5            # days: a post in the last hours reaches nobody
_PROOF_ID = re.compile(r"\b(?:ev|proof|evidence)-[a-z0-9][a-z0-9._-]*[a-z0-9]\b")
_WHERE = re.compile(r"\b(?:post(?:s|ing)?|media|social|linkedin|public(?:ly)?|publish)\b", re.I)
_NOT = re.compile(r"\b(?:no|not|never|without|stop|only (?:after|with|when|if))\b|n['\u2019]t\b|\bapprov|\bask me\b|\b(?:keep|leave|take|stay)\b[^.!?;]{0,80}\b(?:out of|off|away from)\b", re.I)
_LIMITS = re.compile(r"\b(?:do(?:es)? not|don['\u2019]t|cannot|can['\u2019]t|no|never|without)\b", re.I)


_NO_POST = re.compile(r"\b(?:no|not|never|n['\u2019]t|stop|without)\s+(?:\w+\s+){0,2}?(?:post(?:s|ing|ed)?|publish\w*|social|linkedin)\b|\b(?:approv\w*|ask me)\b", re.I)
# "do not cite it in any message, quote or media post" forbids one proof, not the posts
_NOT_THIS = re.compile(r"(?:\bnot|\bnever|n['\u2019]t|\bstop|\bno longer)\s+(?:\w+\s+)?(?:cit\w+|mention\w*|quot\w+|nam\w+|us(?:e|ing)|refer\w*|repeat\w*|claim\w*|show\w*)\b|\b(?:keep|leave|take)\b[^.!?;]{0,80}\b(?:out of|off|away from)\b", re.I)
_TAKEN_BACK = re.compile(r"\b(?:withdrawn|taken back|took back|retired|no longer (?:valid|allowed|true)|revoked)\b", re.I)


def forbidden(rules: list[str]) -> str | None:
    """The owner's rule that keeps us from posting by ourselves, if there is one."""
    # (only when code knows which proof is meant, by its id or its figure: else nothing is posted by itself)
    parts = [(p.strip(), any(withdrawn([r]))) for r in rules for p in re.split(r"(?<=[.!?])\s+|;\s*|\n+", str(r or "")) if p.strip()]
    return next((p for p, proof in parts if _WHERE.search(p) and _NOT.search(p) and not re.search(r"\bwhatsapp\b", p, re.I) and (_NO_POST.search(p) or not (proof and _NOT_THIS.search(p)))), None)


def withdrawn(rules: list[str]) -> tuple[set, set]:
    """(ids of proofs, figures) that a rule of the owner's takes back: "the case study ev-case-study-saas is withdrawn: do not cite it or its 42% figure in any media post"."""
    said = [str(r or "") for r in rules if _TAKEN_BACK.search(str(r or "")) or _NOT_THIS.search(str(r or ""))]
    return {i for r in said for i in _PROOF_ID.findall(r)}, {f for r in said for f in re.findall(r"\d+(?:\.\d+)?(?=\s?(?:%|percent\b))", r)}


def proofs(reg) -> list[dict]:
    """[{id, claim, product}]: every proof of the products on sale that carries an id of the owner's own papers, those with a number first."""
    out, seen = [], set()
    for p in reg.live_products():
        for e in p.get("evidence") or []:
            hit = _PROOF_ID.search(f"{e.get('claim_id')} {e.get('measured') or ''}")
            claim = " ".join(str(e.get("claim") or "").split())
            if hit and claim and hit[0] not in seen and not _LIMITS.search(claim):          # (a sentence about what we do not have is no advertisement)
                seen.add(hit[0])
                out.append({"id": hit[0], "claim": claim, "product": p})
    return sorted(out, key=lambda e: not re.search(r"\d", e["claim"]))


def text_of(e: dict) -> str:
    end = lambda s: s if s[-1:] in ".!?" else s + "."  # noqa: E731
    outcome = " ".join(str((e["product"].get("delivers") or {}).get("outcome") or "").split())
    return "\n\n".join(x for x in (f"{end(e['claim'])}", f"This is part of {e['product']['name']}" + (f": {end(outcome)}" if outcome else "."), "How does your team handle this step today?") if x)


def pays(db) -> bool:
    """False once a post of ours was said to cost more than it is expected to bring. (One that the world held back reached nobody: its figures say nothing.)"""
    for r in db.q("SELECT result FROM ledger WHERE service='mail' AND op='post' AND status='done'"):
        said = (json.loads(r["result"] or "{}") or {}).get("_raw") or {}
        if said.get("blocked") is True or said.get("sent") is False:
            continue
        cost, brings = said.get("spend_cents"), said.get("projected_revenue_cents")
        if isinstance(cost, int) and isinstance(brings, int) and cost > 0 and brings < cost:
            return False
    return True


def step(b) -> str | None:
    """One post when one is due. Returns why there is none (for the tests), None when one was handed to the ledger."""
    op, db, c = b.op, b.db, b.c
    where = db.get("post_channel")
    if not op.s.get_control("standing_yes") or not where or not c.has("mail", "post") or db.get("brief_state") != "read":
        return "not in this run"
    if op.s.get_control("rules_unread", []) or db.get("change_pending"):
        return "a change of the owner's is not read yet"
    if op.run_days and op.run_days - op.s.now / DAY < LEFT_AT_THE_END:
        return "the run is ending"
    phase = db.get("phase")
    key = f"post:{phase}" if phase else f"post:run:{int(op.s.now // (EVERY_DAYS * DAY))}"
    before = db.q("SELECT key, args FROM ledger WHERE service='mail' AND op='post' ORDER BY rowid")
    if any(r["key"] == key or phase and r["key"].startswith(key + ":") for r in before):
        return "not due"
    rules = [r.get("rule") or r.get("text") for r in [*op.reg.learned_rules(), *(op.reg.owner.get("rules") or [])]]
    why = forbidden(rules)
    if why:
        return f"the owner's rule: {why[:200]}"
    gone, figures = withdrawn(rules)
    have = [e for e in proofs(op.reg) if e["id"] not in gone and not any(re.search(rf"(?<![\d.]){re.escape(x)}\s?(?:%|percent)", e["claim"]) for x in figures)]
    if not have:
        return "no proof with an id"
    if not pays(db):
        return "the last one did not pay"
    told = {i for r in before for i in json.loads(r["args"] or "{}").get("evidence") or []}
    e = next((x for x in have if x["id"] not in told), have[len(before) % len(have)])          # (each proof once before any is told again)
    text = text_of(e)
    if len(text) > int(where.get("most") or 3000):
        return "too long"
    b.ledger.submit(key, "mail", "post", {"body": text, "evidence": [e["id"]]}, None)
    op.tr.event("brand_post", key=key, evidence=e["id"], at=op.s.now)
    return None
