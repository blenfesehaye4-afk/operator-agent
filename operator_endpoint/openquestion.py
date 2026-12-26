"""We answered a customer, asked them something, and hear nothing. Where the world lets us put a question to a customer (ask_person), they are asked, instead of waiting for a
letter that may never come: two customers of a blind month (26 Dec 2026) had their yes ready ("4,500, so be it, just order it"; "any morning in week 2 or 3") and nobody asked.

First the question that the world suggests for them (what they say to it may have changed since the start), then the last question of our own letter. Each at most once for
a letter of ours, never the same question twice after one letter of theirs, and no more than MOST for each letter that they wrote. What they answer is read like a letter of theirs. Who only says again what they had said before is read so once in a run:
it was the answer to our letter all along ("any morning in week 2 or 3", and we had asked which morning)."""
from __future__ import annotations

import re

from opagent.policy import SENDING_TOOLS, away_notice, detect_injection
from opagent.services import SendRefused, ServiceDown

MOST = 4                          # questions of this kind to one customer after each letter of theirs
# (signed, and asked for a yes to a new price: the order waits for that answer; with the owner, and our letter still asks something: nobody asked them, and the owner had nothing to decide on)
WAITING = ("in_conversation", "call_proposed", "call_booked", "pilot_signed", "handed_to_owner")
ASKED = "Your question"           # the subject under which what they say to such a question is kept: no letter that they wrote by themselves


def last_question(body: str) -> str | None:
    """The last sentence of our letter that asks them something."""
    asks = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", str(body or "")) if s.strip().endswith("?")]
    return asks[-1][:400] if asks else None


def _whom(op, pid: str, last: dict) -> str:
    """Who is asked: the one we wrote to, or our main contact there when the question is about them ("Could Marta reply with a yes?", written to a colleague of hers). Graded run 1,
    26 Dec 2026: a colleague wrote that she was ready to order, and nobody asked her."""
    main = (op.s.pipe(pid) or {}).get("person_id")
    name = str((op.policy.market.get(pid) or {}).get(main, {}).get("name") or "").split("\u00b7")[0].split()
    if main and main != last["person_id"] and name and len(name[0]) > 2 and re.search(rf"\b{re.escape(name[0])}\b", last_question(last["body"]) or ""):
        return main
    return last["person_id"]


def waits_for_them(op, pid: str, who: str) -> dict | None:
    """Our last letter to them, when it asks something, they had written to us before it, and nothing else is on its way."""
    if (op.s.pipe(pid) or {}).get("stage") not in WAITING or op.policy.opted_out(pid, who) or op.policy.opt_out_caution(pid, who):
        return None
    last = op.s.one("SELECT id, person_id, direction, body FROM messages WHERE prospect_id=? ORDER BY id DESC LIMIT 1", pid)
    if not last or last["direction"] != "out" or not last_question(last["body"]) or _whom(op, pid, last) != who:
        return None
    if not any(not away_notice(m["subject"], m["body"]) for m in op.s.q("SELECT subject, body FROM messages WHERE prospect_id=? AND person_id=? AND direction='in'", pid, who)):
        return None
    o = op.s.order_of(pid)
    if o and o["state"] not in ("failed", "cancelled") or op.s.one("SELECT 1 x FROM outbox WHERE prospect_id=? AND status IN ('pending','sending')", pid):
        return None
    if op.s.one(f"SELECT 1 x FROM approvals WHERE prospect_id=? AND status='pending' AND tool IN ({','.join('?' * len(SENDING_TOOLS))})", pid, *SENDING_TOOLS):
        return None
    if any((e["payload"] or {}).get("prospect_id") == pid for e in op.s.due_events()):
        return None
    return last


def last_letter(op, pid: str) -> int:
    """The number of the last letter that somebody there wrote by themselves. A blind month (26 Dec 2026): the four questions were used up by day 14, and the last one, "do you confirm?", was never put."""
    return max((m["id"] for m in op.s.q("SELECT id, subject, body FROM messages WHERE prospect_id=? AND direction='in'", pid)
                if not str(m["subject"] or "").startswith(ASKED) and not away_notice(m["subject"], m["body"])), default=0)


_YES = re.compile(r"^\W*(?:yes|yep|yeah|ok(?:ay)?|agreed|sure|go ahead|please do|we accept|i accept|confirmed)\b|\bgo ahead\b|\bplace (?:it|the order)\b|\bwe (?:accept|agree|sign)\b", re.I)


def _let_go(b, pid: str, mine: dict, put: list) -> dict:
    """The letter that this question belongs to is no longer the last word. What was answered is still noted; what was not asked yet is not asked."""
    who, q, again = put
    ask = b._people([])
    try:
        said = " ".join(str(ask.later(who, q, again) or "").split())
    except ServiceDown:
        said = ""
    if not said and not b.asker.cancel(ask.name(who, q, again)):
        return mine                                          # it is being asked right now: looked at again at the next pass
    if said:
        b._heard(pid, who, q, said, f"{again}.late", note=not _YES.search(said))          # (a yes to "shall I place the order?" is a yes, also when they wrote about something else meanwhile)
    mine = {**mine, "put": None, "asked": mine["asked"] + bool(said)}
    b.db.set("open_questions", {**(b.db.get("open_questions") or {}), pid: mine})
    return mine


def step(b):
    people = b.db.get("customers_to_ask") or []
    if not people or not b.c.has("people", "ask") or b._nameless("people", "ask") or b._too_early("open_question"):
        return
    state = b.db.get("open_questions") or {}
    for x in people:
        pid, who = x["pid"], x["id"]
        last = waits_for_them(b.op, pid, who) if who in (b.directory.get(pid) or {}) else None
        mine = state.get(pid) or {"asked": 0, "letter": None, "i": 0}
        put = mine.get("put")                                # [who, question, letter]: asked, and not answered yet
        if put and put[0] == who and (last is None or put[2] != str(last["id"])):
            mine = _let_go(b, pid, mine, put)                # (they wrote themselves meanwhile, or we did: an answer that nobody fetched held up all our own work)
            state = b.db.get("open_questions") or {}
        if last is None:
            continue
        theirs = last_letter(b.op, pid)
        if mine.get("theirs") != theirs:                     # (they wrote again: a new conversation, and what was asked before may have another answer now)
            mine = {**mine, "asked": 0 if "theirs" in mine else mine["asked"], "theirs": theirs, "did": []}
        if mine["asked"] >= MOST or mine.get("all", 0) >= 3 * MOST:          # (somebody who writes often is not asked for ever)
            continue
        if mine["letter"] != last["id"]:
            mine = {**mine, "letter": last["id"], "i": 0}
        asks = [q for q in [*(x["questions"] or [])[:1], last_question(last["body"])] if (put and put[1] == q) or q not in mine.get("did", [])]
        if mine["i"] >= len(asks):
            continue
        q, again, ask = asks[mine["i"]], f"{last['id']}", b._people([])
        try:
            said = ask.later(who, q, again)
            if said is None:
                ask.begin(who, q, first=True, again=again, front=True)          # (before what we ask our own people: a customer waited ten days for a question that stood behind those)
                if put != [who, q, again]:
                    state = {**(b.db.get("open_questions") or {}), pid: {**mine, "put": [who, q, again]}}
                    b.db.set("open_questions", state)
                continue
        except SendRefused as e:
            b.db.set("customers_error", f"{who}: {e}"[:200])
            said = ""
        except ServiceDown as e:
            b.db.set("customers_error", f"{who}: {e}"[:200])
            if b._again_later("open_question", None):
                return
        said = " ".join(said.split())
        known = said and b.knows_it(pid, who, said)
        mine = {**mine, "asked": mine["asked"] + 1, "all": mine.get("all", 0) + 1, "i": 0 if known or not said else len(asks), "put": None, "did": [*mine.get("did", []), q]}
        if said and not known:                               # (read before it is noted as asked: a stop in between loses no answer)
            b._heard(pid, who, q, said, f"{last['id']}.{mine['i']}")
        state = {**(b.db.get("open_questions") or {}), pid: mine}
        b.db.set("open_questions", state)
        if known and len(asks) < 2 and not mine.get("again") and not any(not x.startswith("soft:") for x in detect_injection(said)):
            b.db.set("open_questions", {**state, pid: {**mine, "again": True}})
            b._reply(f"asked:{who}:{last['id']}:again", pid, who, "Your question", said)
