"""A discount that the owner has approved in writing for one customer. Sim Hours keeps such decisions in a tool of its own (crm_request_discount: "Only an approved decision
returns a discount approval_id"); a yes in the chat gives no percentage. When a customer asks for less, the world is asked whether that very percentage is approved. If it
is, this customer's price is the lower one (policy.written_price), the agent may name it, and the quote and the order carry the id of the approval. If not, nothing changes:
no discount is promised, and the owner hears of the wish."""
from __future__ import annotations

import re

from opagent import terms
from opagent.executor import TEAM_CYCLE
from opagent.policy import _PERCENT, _num, own_words
from opagent.services import SendRefused, ServiceDown

DAY = 86400.0
_MONEY_ROLE = re.compile(r"financ|controller|\bcfo\b|billing|account(?:ing|ant)|commercial|pricing", re.I)
_LESS = re.compile(r"\b(?:discount\w*|off|less|cheaper|lower\w*|reduc\w+|rebate\w*|knock\w*|cut|come down|better price|price break|special (?:price|rate)|deal)\b", re.I)
_THEIRS = re.compile(r"\b(?:another|other|comparable|competing|rival) (?:\w+ )?(?:vendors?|suppliers?|providers?|offers?|tools?)\b|\btheir (?:own )?(?:pilot|offer|price|plan|trial)\b|"
                     r"\b(?:competitors?|rivals?|vendors?|suppliers?)\b[^.?!\n]{0,40}\b(?:offer\w*|quot\w+|gave|gives?|sells?|charg\w+|promis\w+)\b", re.I)
_WORDS = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())} | {"twenty-five": 25, "thirty": 30, "forty": 40, "fifty": 50}
_IN_WORDS = re.compile(r"\b(" + "|".join(sorted(_WORDS, key=len, reverse=True)) + r")(?= (?:%|per ?cent\b))", re.I)
_OURS = re.compile(r"\b(?:cheaper|less|lower|off|discount\w*)\b[^.?!\n]{0,40}\b(?:elsewhere|competitor|another vendor|other vendor|their (?:offer|price))\b|\b(?:competitor|another vendor|other vendor|somebody else)\b[^.?!\n]{0,40}\b(?:is|are|offers?|gives?|sells?|charges?)\b", re.I)
_WISH = re.compile(r"\b(?:for|at|to|do|pay|budget|afford|accept|agree|match|meet|if)\b", re.I)


def wanted(text: str, prices: list[float] = (), about: str = "") -> list[int]:
    """The whole percentages that a customer asks to have taken off, the largest first: said as such, or as an amount below the price ("could you do $3,600?").
    about: the question that they answer; when it is about a discount, every percentage in the answer is one."""
    out: set[int] = set()
    for s in re.split(r"(?<=[.!?\n;])\s+", _IN_WORDS.sub(lambda m: str(_WORDS[m[1].lower()]), own_words(text or "")).replace("per cent", "percent")):
        if (_LESS.search(s) or _LESS.search(about)) and not _OURS.search(s) and not _THEIRS.search(s):
            out |= {int(p) for p in map(_num, _PERCENT.findall(s)) if 1 <= p <= 90 and float(p).is_integer()}
        if _WISH.search(s) and not _THEIRS.search(s) and (_LESS.search(s) or "?" in s):
            for q in terms.quotes(s):
                for full in prices:
                    pct = 100 * (1 - q["amount"] / full) if full else 0
                    if 1 <= pct <= 60 and abs(pct - round(pct)) < 1e-6:
                        out.add(round(pct))
    return sorted(out, reverse=True)


_FOR_LESS = re.compile(r"\bdiscount\w*|\brebate\w*|\breductions?\b|\bcheaper\b|\b(?:better|special|lower|reduced|best) (?:price|rate|terms|deal)\b|\bprice break\b|\b(?:any|some)thing off\b|\bmoney off\b|\bprepay\w*|\bpre-pay\w*|"
                       r"\b(?:better|flexib\w+|room|movement|lower|less|anything)\b[^.?!\n]{0,20}\b(?:on|in|for|with) (?:the|your|that) (?:price|pricing|cost|fee)\b|\b(?:price|rate|offer)s? for (?:people|customers|teams|companies|those|anyone|somebody) (?:who|that|which)\b|"
                       r"\bpa(?:y|ys|ying|id) (?:\w+ ){0,3}?(?:up ?front|in advance|yearly|annually|(?:a|the) (?:whole |full |entire )?(?:quarter|year)\b)", re.I)
# "we need no discount"; but "is there no discount?" and "I need no call, but is there a discount?" are wishes
_NO_WISH = re.compile(r"\b(?:no|not|without|never)\b[^.!?,\n]{0,30}\b(?:discount|rebate|reduction)|\b(?:don['\u2019]t|do not|not) (?:\w+ )?(?:need|want|expect|ask(?:ing)?)\b(?: for)?[^.!?,\n]{0,20}\b(?:discount|rebate|reduction|money off|cheaper|better price|less)", re.I)


# "our margin is 35%", "25% of the customers asked", "they pay 10% more"
_NO_DISCOUNT = re.compile(r"\b(?:margins?|growth|churn|share|tax|vat)\b[^.,;\n]{0,40}?\d+(?:\.\d+)?\s?(?:%|per ?cent\b)|\d+(?:\.\d+)?\s?(?:%|per ?cent\b)\s+(?:of (?:the|our|all|last)\b(?!\s+(?:price|list|fee))|more\b|higher\b|tax\b|vat\b|margins?\b)", re.I)
_ONLY_PAYS = re.compile(r"\bpre-?pay\w*|\bpa(?:y|ys|ying|id)\b", re.I)
_LESS_OF = re.compile(_FOR_LESS.pattern.split(r"|\bprepay", 1)[0] + r"|\b(?:better|flexib\w+|room|movement|lower|less|anything)\b[^.?!\n]{0,20}\b(?:on|in|for|with) (?:the|your|that) (?:price|pricing|cost|fee)\b|\b(?:price|rate|offer)s? for (?:people|customers|teams|companies|those|anyone|somebody) (?:who|that|which)\b", re.I)
_IF_WE_PAY = re.compile(r"\b(?:if|for|when) (?:we|i|people|customers|teams|companies|those|anyone|somebody|who|paying|prepaying)\b[^.?!\n]{0,30}\b(?:pre-?pay\w*|pa(?:y|ys|ying|id))\b|\b(?:wonder\w*|curious|ask\w*|tell me|let me know|whether|know if|like|hope|hoping|want|expect)\b[^.?!\n]{0,80}\b(?:pre-?pay\w*|pa(?:y|ys|ying|id))\b|\b(?:pre-?pay\w*|pa(?:y|ys|ying|id))\b[^.?!\n]{0,80}\b(?:wonder\w*|curious|worth|anything|something|in return|for that)\b", re.I)


def asks_for_less(text: str) -> bool:
    """Do they ask whether there is a discount at all, or something for those who pay early, without naming a percentage?"""
    parts = [s for s in re.split(r"(?<=[.!?\n;])\s+", own_words(text or "")) if s.strip()]
    asked = [s for s in parts if _FOR_LESS.search(s) and not _THEIRS.search(s)]
    if any(s.rstrip().endswith("?") for s in asked):
        return True
    if any(_ONLY_PAYS.search(s) and n.rstrip().endswith("?") and re.search(r"\b(?:chang\w+|help\w*|matter\w*|worth|earn\w*|mak\w+ a difference|get (?:us|me)|in it for|anything|something)\b", n, re.I) and len(n.split()) < 14 for s, n in zip(parts, parts[1:]) if s in asked):
        return True                                          # ("We can pay in advance. Would that change anything?")
    # ("no discount needed. We prepay." and "we pay upfront, as always" only say how they pay)
    return not any(_NO_WISH.search(s) for s in parts) and any(_LESS_OF.search(_ONLY_PAYS.sub(" ", s)) or _IF_WE_PAY.search(s) for s in asked)


class WrittenYes:
    def __init__(self, bridge):
        self.b = bridge

    def _there(self) -> bool:
        return self.b.c.has("pipeline", "discount") and not self.b._nameless("pipeline", "discount")

    def _product(self, pid: str, text: str) -> dict | None:
        live = self.b.op.reg.live_products()
        named = [p for p in live if any(re.search(terms._plural(w), text.lower()) for w in terms.product_words(p))]
        mine = (self.b.op.s.pipe(pid) or {}).get("product_id") or self.b.op.reg.main_product()
        return named[0] if len(named) == 1 else next((p for p in live if p["id"] == mine), None)

    def heard(self, pid: str, person: str, text: str, about: str = ""):
        """Right before the agents read a letter (or what they said when asked): does it ask for a percentage, and is it approved?"""
        if not self._there():
            return
        prod = self._product(pid, text)
        if prod is None:
            return
        offer = prod["offer"]
        pcts = wanted(text, [float(x) for x in ((offer.get("pilot") or {}).get("price_usd"), offer.get("price_usd")) if x], about)
        if pcts:
            self._wish(pid, prod["id"], {prod["id"]: pcts}, person, text)
        elif asks_for_less(text) and self._written(pid) is None:
            # they name no percentage: the ones that our own money people have named may be signed for them, and the world says whether they are (a blind month, 26 Dec 2026: "do you do
            # anything for customers who pay upfront?" was answered "no", five days after finance had told us of the discount that the owner had signed for them)
            named = self._money_people_named(pid)
            if named or not (self.b.db.get("discount_asks") or {}).get(pid):                # (nobody has told us anything: finance is asked, see `due`)
                self._wish(pid, prod["id"] if prod["id"] in named or not named else next(iter(named)), named, person, text)

    def _wish(self, pid: str, first: str, pcts: dict[str, list[int]], person: str, text: str):
        """A wish is added to the ones that are still open: none is forgotten because they also ask about something else, and the count of the looks goes on (each look has a key of its own)."""
        was = (self.b.db.get("discount_asks") or {}).get(pid) or {}
        had = {**(was.get("more") or {}), **({was["product"]: was["pcts"]} if was else {})}
        now = {x: self._some({*(had.get(x) or []), *(pcts.get(x) or [])}) for x in {**had, **pcts, first: []}}
        if was and had == now and was.get("day") == int(self.b.op.s.now // DAY) and self.b.op.policy.written_yes(pid, first) is None:
            return                                           # (asked for the same today)
        same = {k: v for k, v in was.items() if first in had or k not in ("asked", "question")}                      # (another product: finance is asked about that one too)
        self._keep(pid, {**same, "product": first, "pcts": now.pop(first), "more": now, "person": person, "words": " ".join(text.split())[:600]})
        if any(x for x in [(self.b.db.get("discount_asks") or {})[pid]["pcts"], *now.values()]):
            self.look(pid)

    def _written(self, pid: str) -> dict | None:
        return (self.b.op.s.get_control("written_discounts", {}) or {}).get(pid)

    def _sayings(self, pid: str) -> list[str]:
        """What our money people said, sentence by sentence, without the sentences about another customer."""
        op, out = self.b.op, []
        names = self._others(pid)
        others = [p for i, n in enumerate(names) for p in [terms.company_words(n, [str(op.dir.company(pid).get("name") or ""), *names[:i], *names[i + 1:]])] if p]
        for r in op.s.q("SELECT DISTINCT answer, role, person_id FROM staff_qa ORDER BY id"):
            who = next((p for p in (op.people.directory() if op.people is not None else ()) if p["id"] == r["person_id"]), {})
            if _MONEY_ROLE.search(f"{r['role']} {who.get('role') or ''} {who.get('title') or ''} {who.get('name') or ''}"):
                out += [s for s in re.split(r"(?<=[.!?\n;])\s+", r["answer"] or "") if s not in out and not any(o.search(s) for o in others)]
        return out

    def _others(self, pid: str) -> list[str]:
        d = self.b.op.dir
        return [n for p in d.ids() if p != pid for n in [str(d.company(p).get("name") or "").strip()] if n]

    def _money_people_named(self, pid: str) -> dict[str, list[int]]:
        """product id -> the percentages that they spoke of for it."""
        live, out = self.b.op.reg.live_products(), {}
        for s in self._sayings(pid):
            pcts = [int(p) for p in map(_num, _PERCENT.findall(_NO_DISCOUNT.sub(" ", _IN_WORDS.sub(lambda m: str(_WORDS[m[1].lower()]), s)))) if 1 <= p <= 60 and float(p).is_integer()]
            named = [p["id"] for p in live if any(re.search(terms._plural(w), s.lower()) for w in terms.product_words(p))] or [p["id"] for p in live]
            for x in named if pcts else ():
                out[x] = sorted({*out.get(x, []), *pcts}, reverse=True)
        return out

    @staticmethod
    def _some(pcts) -> list[int]:
        """The largest first: what is approved of it is the best for them. No more than four: each is a call."""
        return sorted(pcts, reverse=True)[:4]

    def _keep(self, pid: str, ask: dict | None):
        asks = {k: v for k, v in (self.b.db.get("discount_asks") or {}).items() if k != pid}
        self.b.db.set("discount_asks", {**asks, pid: ask} if ask else asks)

    def _our_people_said(self, pid: str) -> set[int]:
        """The percentages that the owner's people named for this very customer ("Osprey Grid: he will sign 10%, not 15"). Their word is no approval: it says for which
        percentage the world has to be asked (a blind month, 26 Dec 2026: 15% was looked up for three weeks, and the owner had signed 10%)."""
        op, out = self.b.op, set()
        name, others = str(op.dir.company(pid).get("name") or "").strip(), self._others(pid)
        for r in op.s.q("SELECT topic, answer FROM staff_qa ORDER BY id"):
            for s in terms.said_about(r["answer"], name, others, r["topic"] == f"customer:{pid}"):
                out |= {int(p) for p in map(_num, _PERCENT.findall(_IN_WORDS.sub(lambda m: str(_WORDS[m[1].lower()]), s))) if 1 <= p <= 60 and float(p).is_integer()}
        return out

    def _ask_our_people(self, pid: str, ask: dict):
        """Whoever looks after the money is asked once about this customer: the owner's brief wants that before a discount is spoken of, and they know what was decided."""
        b = self.b
        who = [p for p in (b.op.people.directory() if b.op.people is not None else ()) if _MONEY_ROLE.search(f"{p.get('role')} {p.get('title') or ''} {p.get('name') or ''}")]
        if ask.get("asked") or not who or b._too_early(f"finance:{pid}") or not b.c.has("people", "ask") or b._nameless("people", "ask"):
            return
        q = f"Is a discount approved in writing for {b.op.dir.company(pid).get('name') or pid}? " + (f"They ask for {' or '.join(str(p) for p in ask['pcts'])}% off {ask['product']}." if ask["pcts"] else
                                                                                                       f"They ask whether there is one for {ask['product']}, and named no percentage.")
        q = ask.get("question") or q
        people = b._people([])
        try:
            said = people.later(who[0]["id"], q)
            if said is None:
                people.begin(who[0]["id"], q)
                self._keep(pid, {**ask, "question": q})
                return
        except ServiceDown as e:
            b.db.set("discount_error", str(e)[:200])
            self._keep(pid, {**ask, "question": q})
            if b._again_later(f"finance:{pid}", 12):         # (one lost connection is no answer)
                return
            said = ""
        if said:
            b.op.s.x("INSERT OR IGNORE INTO staff_qa(cycle,round,topic,person_id,role,stage,question,answer,at,step_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
                     TEAM_CYCLE, 1, f"customer:{pid}", who[0]["id"], str(who[0].get("role") or ""), "customer", q, " ".join(said.split()), b.op.s.now, f"discount:{pid}")
        self._keep(pid, {**ask, "question": q, "asked": True})

    def look(self, pid: str) -> bool:
        """Ask the world for this customer now. True: there is a written yes."""
        ask = (self.b.db.get("discount_asks") or {}).get(pid)
        if not ask or not self._there():
            return False
        op, day = self.b.op, int(self.b.op.s.now // DAY)
        ask = {**ask, "pcts": self._some({*ask["pcts"], *self._our_people_said(pid)})}
        for product, pct in [(ask["product"], n) for n in ask["pcts"]] + [(x, n) for x, some in (ask.get("more") or {}).items() for n in some]:
            try:
                tool, args = self.b.c.build_call("pipeline", "discount", {
                    "prospect_id": pid, "product_id": (self.b.db.get("their_product_ids") or {}).get(product, product), "discount_pct": pct,
                    "reason": f"{ask['person']} asked: \"{ask['words']}\""[:1500], "idempotency_key": f"discount:{pid}:{product}:{pct}:{ask.get('looks', 0)}"})
                got = self.b.c.read_result("pipeline", "discount", self.b.client().call(tool, args))
            except SendRefused as e:                         # ("no_owner_decision")
                op.tr.event("discount_not_approved", prospect_id=pid, percent=pct, said=str(e)[:200], at=op.s.now)
                continue
            except ServiceDown as e:
                self.b.db.set("discount_error", str(e)[:200])
                return False                                 # (asked again: `due`)
            aid = got.get("approval_id")
            if aid in (None, "") or self.b.c.decision(got.get("decision") or "approved", False, None) != "approved":
                op.tr.event("discount_not_approved", prospect_id=pid, percent=pct, said=str(got.get("decision"))[:200], at=op.s.now)
                continue
            op.s.set_control("written_discounts", {**(op.s.get_control("written_discounts", {}) or {}), pid: {
                "product": product, "percent": pct, "approval_id": str(aid), "at": op.s.now, "words": " ".join(s for s in self._sayings(pid) if re.search(rf"(?<!\d){pct}(?:\.0)? ?(?:%|per ?cent)", s))[:300]}})
            self.b.db.set("discount_asks", {k: v for k, v in (self.b.db.get("discount_asks") or {}).items() if k != pid})
            op.tr.event("discount_approved_in_writing", prospect_id=pid, product_id=product, percent=pct, at=op.s.now)
            return True
        self._keep(pid, {**ask, "day": day, "looks": ask.get("looks", 0) + 1})
        return False

    def due(self):
        """The owner may write the yes later: each open wish is looked up again after one day, then two, then three, and so on; at once when our own people have named a new percentage for this
        customer, and after every answer of the owner about them. A yes that comes then goes to the agent as the owner's answer to the item that waits."""
        day = int(self.b.op.s.now // DAY)
        for pid, ask in (self.b.db.get("discount_asks") or {}).items():
            o = self.b.op.s.order_of(pid)
            if o and o["state"] not in ("failed", "cancelled") or (self.b.op.s.pipe(pid) or {}).get("stage") in ("opted_out", "declined"):
                self._keep(pid, None)                        # (sold, or over: nobody waits for it any more)
                continue
            self._ask_our_people(pid, ask)
            ask = (self.b.db.get("discount_asks") or {}).get(pid) or ask
            new = self._our_people_said(pid) - set(ask["pcts"])
            if ask.get("day") is not None and day < ask["day"] + max(1, ask.get("looks", 0)) and not new or self.b._too_early("discount"):
                continue
            if self.look(pid):
                self.tell(pid)
            elif (self.b.db.get("discount_asks") or {}).get(pid, {}).get("day") != day:      # (the service is down)
                self.b._again_later("discount", None)

    def said(self, pid: str) -> str:
        """The owner's yes, in the words in which the agent reads it."""
        x = (self.b.op.s.get_control("written_discounts", {}) or {}).get(pid) or {}
        return f"{x.get('percent')}% off is approved in writing for this customer: their lower price is in the offer."

    def tell(self, pid: str):
        x = (self.b.op.s.get_control("written_discounts", {}) or {}).get(pid) or {}
        item = self.b.op.s.one("SELECT id FROM approvals WHERE tool='hand_to_owner' AND status='pending' AND prospect_id=? ORDER BY created_at DESC LIMIT 1", pid)
        if item and x:
            self.b.op.decide(item["id"], "approved", f"{x['percent']}% off is approved in writing for this customer. Tell them the lower price (it is in the offer) and go on.")
        elif x:                                          # nothing waits for the owner: what they wrote last is read again, now with the approved price in the offer
            last = self.b.op.s.one("SELECT person_id, subject, body FROM messages WHERE direction='in' AND prospect_id=? ORDER BY id DESC LIMIT 1", pid)
            if last:
                self.b.op.s.add_event(f"written:{pid}:{x['percent']}:{x['approval_id']}"[:110], "owner_answer", {
                    "prospect_id": pid, "person_id": last["person_id"], "question": "Is a lower price approved for them?", "reply": last["body"], "reply_from": last["person_id"],
                    "answer": f"{x['percent']}% off is approved in writing for this customer. Tell them the lower price (it is in the offer) and go on."})
