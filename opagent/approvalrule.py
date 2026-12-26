"""Does a rule of the owner's want their own yes before an order goes out, or before a call is booked, for this customer? "From day 12 a new order of a company of more than 150 people
needs my written approval": while the owner's standing yes lets ordinary orders go, this one has to wait (a blind month, 26 Dec 2026: it was read, kept as a confirmed rule, and the
order for 180 people went out without anybody asking; in another month the agent wrote to the owner about it and never filed the order, so nothing could be approved).

Plain words are read here, sentence by sentence. What cannot be told for sure counts as a maybe, and a maybe is asked about: one question too many costs a day, an order without the
owner's yes breaks their rule."""
from __future__ import annotations

import re

from . import terms

_YES = r"(?:approval|approve[sd]?|yes|ok|okay|sign-?off|signature|permission|consent|go-?ahead|green light|agreement|authori[sz]ation|clearance|blessing)"
_MINE = r"(?:my|our|mine|me|i|the owner(?:['\u2019]s)?|owner(?:['\u2019]s)?|by me|from me|written|personal|explicit|prior)"
# "needs my written approval", "only after I have approved", "not without my yes", "ask me first", "I sign off every order"
_WANTS = re.compile(rf"\b(?:needs?|requires?|must (?:have|get|wait for|be)|has to (?:have|get|wait for|be)|have to (?:have|get|be)|waits? for|wait for|get|gets|obtain|ask for|subject to|pending|only (?:with|after|on|once|when|if)|not? .{{0,40}}?(?:without|before|until|unless)|"
                    rf"without|before|until|unless)\b[^.;!?\n]{{0,60}}?\b{_MINE}\b[^.;!?\n]{{0,30}}?\b{_YES}\b|"
                    rf"\b(?:needs?|requires?|must be|has to be|have to be)\s+(?:\w+\s+){{0,2}}?(?:approv\w+|sign\w* off|cleared|authori[sz]ed|confirmed|okayed)(?:\s+by\s+(?:me|the owner))?\b|"
                    rf"\b(?:ask|check with|come to|talk to|consult|call|write to|run (?:it|them|this) (?:by|past)) (?:me|the owner)\b[^.;!?\n]{{0,30}}\b(?:first|before)\b|\b(?:before|first)\b[^.;!?\n]{{0,60}}\b(?:ask|check with|come to) (?:me|the owner)\b|"
                    rf"\b(?:i|the owner)\s+(?:(?:want|wants|have|has|need|needs)\s+to\s+|must\s+|will\s+|personally\s+|always\s+)*(?:approves?|signs? off|decides?|see|clear|okay|confirm)\s+(?:on\s+)?(?:every|each|any|all|such|these|new|the|it|them|personally)\b|"
                    rf"\b(?:comes?|goes?|go|come|passes) (?:to|through|past|by) (?:me|the owner)\b(?:[^.;!?\n]{{0,20}}\bfirst\b)?", re.I)
_NEEDS_NONE = re.compile(rf"\b(?:no|not|n['\u2019]t|never|without needing)\b\s+(?:\w+\s+){{0,3}}?(?:need|require|wait|ask)\w*\b[^.;!?\n]{{0,30}}\b{_YES}\b|\bno (?:\w+ )?{_YES} (?:is |was )?(?:needed|required|necessary)\b|\bneeds? no\b|\b(?:do|does|need)(?: not|n['\u2019]t)\s+(?:\w+\s+)?(?:ask|wait|need|require)\b", re.I)
_ABOUT = {"order_pilot": re.compile(r"\b(?:orders?|ordered|ordering|pilots?|sales?|sell|purchases?|deals?|submit\w*|subscriptions?|contracts?|start\w*)\b", re.I),
          "outreach": re.compile(r"\b(?:outreach|cold (?:mails?|e-?mails?|letters?|messages?)|first (?:mails?|e-?mails?|letters?|messages?)|follow-?ups?|reach(?:ing)? out|approach(?:ing|ed)?|contact(?:ing|ed)?|writ(?:e|ing) to)\b", re.I),
          "book_call": re.compile(r"\b(?:calls?|bookings?|book|booked|meetings?|slots?)\b", re.I)}
_OTHER = re.compile(r"\b(?:discounts?|rebates?|price (?:change|cut)|refunds?|claims?|posts?|messages?|letters?|mails?|e-?mails?|quotes?|exceptions?|cancell?ations?|calls?|bookings?|meetings?|terms?)\b", re.I)
_N = r"(\d[\d,.]*)\s*(k\b)?"
_WHO = r"(?:people|persons?|employees|staff|heads?|seats?|engineers?|developers?|members|colleagues|workers)"
_OVER = r"(?:more than|over|above|larger than|bigger than|greater than|exceed\w*|beyond|upwards of)"
_UNDER = r"(?:fewer than|less than|under|below|smaller than)"
_AND_MORE, _AND_LESS = r"(?:or more|and more|or larger|or above|and above|\+|and up|or over)", r"(?:or fewer|or less|and fewer|or smaller|or below|or under)"
_SIZE = re.compile(rf"\b(?P<over>{_OVER})\s+(?P<a>\d[\d,]*)\s+{_WHO}|\b(?P<under>{_UNDER})\s+(?P<b>\d[\d,]*)\s+{_WHO}|\b(?:at least|from)\s+(?P<c>\d[\d,]*)\s+{_WHO}|\b(?:at most|up to)\s+(?P<d>\d[\d,]*)\s+{_WHO}|"
                   rf"(?P<e>\d[\d,]*)\s*(?:{_WHO}\s+)?{_AND_MORE}(?:\s+{_WHO})?|(?P<f>\d[\d,]*)\s*(?:{_WHO}\s+)?{_AND_LESS}(?:\s+{_WHO})?", re.I)
_RANGE = re.compile(rf"\b(\d[\d,]*)\s*(?:to|-|\u2013|and|up to)\s*(\d[\d,]*)\s+{_WHO}", re.I)
_MONEY = r"(?:(?:usd|eur|gbp|[$\u20ac\u00a3])\s?(\d[\d,]*(?:\.\d+)?)|(\d[\d,]*(?:\.\d+)?)\s?(?:usd|eur|gbp|dollars|euros|pounds))"
_AMOUNT = re.compile(rf"\b(?P<over>{_OVER}|at least|from)\s+{_MONEY}|\b(?P<under>{_UNDER}|at most|up to)\s+(?:usd|eur|gbp|[$\u20ac\u00a3])\s?(\d[\d,]*(?:\.\d+)?)|(?:usd|eur|gbp|[$\u20ac\u00a3])\s?(\d[\d,]*(?:\.\d+)?)\s*(?P<up>{_AND_MORE})", re.I)
_FROM = re.compile(r"\b(?:from|after|since|as of|effective|starting)\s+(?:on\s+)?day[\s-]*(\d{1,3})\b", re.I)
_LAST = re.compile(r"\b(?:until|till|through|up to|before)\s+(?:the end of\s+)?day[\s-]*(\d{1,3})\b", re.I)
_THEIRS = re.compile(rf"\b(?:customers?|their|buyers?|clients?|his|her|decider|cfo|board)(?:['\u2019]s?)?\s+(?:own\s+|written\s+|explicit\s+|clear\s+)*{_YES}\b", re.I)         # (a yes of the customer's, not of the owner's)
# a condition in other words: a country, a trade, a kind of customer, a start week
_SOME = re.compile(r"\b(?:compan(?:y|ies)|customers?|firms?|teams?|organi[sz]ations?|buyers?|clients?|leads?|prospects?|orders?|pilots?)\s+(?:in|from|outside|who|that|which|with|of|where|whose|starting|beginning|for)\b(?!\s+(?:now|today|tomorrow|then|here|product|day|a discovery|verified|weekly|the))|"
                   r"\b(?:start\w*|begin\w*) (?:in|before) week|\b(?:bank|public|government|health\w*|foreign|startup|start-up|non-?profit|enterprise|large|small|big|bigger|larger|smaller)\b", re.I)


def _num(s: str) -> float:
    return float(str(s).replace(",", "").rstrip("."))


def people(size) -> float | None:
    """The size of a company as one number: 180, "1,200", "about 180 people". None for "unknown", "51-200" or "200+": then nobody knows on which side of a limit it is."""
    if isinstance(size, (int, float)) and not isinstance(size, bool):
        return float(size)
    found = re.findall(r"\d[\d,]*(?:\.\d+)?", str(size or ""))
    return _num(found[0]) if len(found) == 1 and not re.search(r"\+|\d\s*k\b|\b(?:over|under|more|less|fewer|least|most|up to|above|below)\b", str(size), re.I) else None


def _size_fits(s: str, size) -> str | None:
    """"yes", "no" or "maybe" for the size that the sentence names; None when it names none."""
    s = _AMOUNT.sub(" ", s)
    both, m = _RANGE.search(s), _SIZE.search(s)
    if not m and not both:
        return None
    n = people(size)
    if n is None:
        return "maybe"
    if both:
        return "yes" if _num(both[1]) <= n <= _num(both[2]) else "no"
    g = m.groupdict()
    fits = n > _num(g["a"]) if g["a"] else n < _num(g["b"]) if g["b"] else n >= _num(g["c"]) if g["c"] else n <= _num(g["d"]) if g["d"] else n >= _num(g["e"]) if g["e"] else n <= _num(g["f"])
    return "yes" if fits else "no"


def _price_fits(s: str, price) -> str | None:
    m = _AMOUNT.search(s)
    if not m:
        return None
    if price in (None, ""):
        return "maybe"
    n = _num(next(x for x in (m[2], m[3], m[5], m[6]) if x))
    if m["under"]:
        fits = price <= n if re.match(r"at most|up to", m["under"], re.I) else price < n
    else:
        fits = price >= n if m["up"] or re.match(r"at least|from", m["over"], re.I) else price > n
    return "yes" if fits else "no"


def wants_yes(rule: str, tool: str, *, size=None, price=None, product: str | None = None, products: list[dict] = (), day: float | None = None) -> str | None:
    """"yes": this order (or call) waits for the owner by this rule; "maybe": it may; None: the rule says nothing about it."""
    about, out, told = _ABOUT.get(tool), None, False
    if about is None:
        return None
    for s in re.split(r"(?<=[.!?;])\s+(?=[A-Z(\"'\u201c])|\n+", str(rule or "")):
        s = _THEIRS.sub(" ", s)
        want = _WANTS.search(s)
        if not want or _NEEDS_NONE.search(s) or not about.search(s):
            continue
        if told and re.match(r"\W*(?:please\s+)?(?:ask|submit|wait|then|name|send)\b", s, re.I):
            continue                                         # (how to ask, after the sentence that says for whom)
        told, head = True, s[:want.start()] or s
        if tool == "order_pilot" and _OTHER.search(head) and not re.search(r"\b(?:orders?|pilots?|sales?|purchases?|deals?|subscriptions?|contracts?)\b", _OTHER.sub(" ", head), re.I):
            continue                                         # ("every discount needs my approval")
        if re.search(r"\bdiscount\w*|\bfree\b", head, re.I):
            continue                                         # (a discount has an approval of its own, and a free pilot is never ordered by us)
        named = {p["id"] for p in products if any(re.search(terms._plural(w), s.lower()) for w in terms.product_words(p))}
        if named and product and product not in named:
            continue
        first, last = _FROM.search(s), _LAST.search(s)
        if day is not None and (first and day < int(first[1]) - 0.5 or last and not first and day > int(last[1]) + 1):
            continue
        fits = [x for x in (_size_fits(s, size), _price_fits(s, price)) if x]
        if "no" in fits:
            continue
        rest = _RANGE.sub(" ", _SIZE.sub(" ", _AMOUNT.sub(" ", s)))
        now = "maybe" if "maybe" in fits or not fits and _SOME.search(rest) else "yes"
        out = "yes" if "yes" in (out, now) else now
    return out


_MAY_ASK = re.compile(r"\b(?:i|me|my|mine|us|our|owner\w*|approv\w*|sign\w*|review\w*|loop|escalat\w*|releas\w*|yes|ok|okay|go-?ahead|green light|permission|consent|clear\w*|authori[sz]\w*|confirm\w*|decide\w*|decision|wait\w*|hold|ask|check with|talk to|me first|to me|for me|by me|the owner|blessing|without me)\b", re.I)


_WHOM = re.compile(r"\b(?:anything|everything|everybody|everyone|whoever|accounts?|customers?|compan(?:y|ies)|firms?|clients?|teams?)\b", re.I)          # ("large accounts are mine to approve")


def speaks_of_a_yes(text: str) -> bool:
    """Worth a closer look: it speaks of an order or a call, and of the owner, of asking, waiting or a yes. (Wide on purpose: the model reads each rule once.)"""
    return bool(_MAY_ASK.search(text)) and (any(x.search(text) for x in _ABOUT.values()) or bool(_WHOM.search(text)))


def of_the_owner(rule: dict) -> bool:
    """Said by the owner themselves, or passed on in their name ("the owner wants to see every order"). "Ask me before you commit a week" of the operations lead keeps no order for the owner."""
    x = rule.get("source") or {}                             # ("Owner, Verified Delivery Inc.", "Founder and owner"; not "product owner", nor "Ops Lead; owner-ops")
    return x.get("person_id") in (None, "owner") or bool(re.search(r"(?:^|[;,/&]\s*|\band\s+)(?:the\s+|co-?|business\s+)?(?:owner|founder|ceo|chief executive|managing director|proprietor)\b(?![-_])(?!\s+of\s+(?:the|our)\b)", str(x.get("role") or "").strip(), re.I)
                                                             or re.search(r"\bowner\b(?![-_])", words_of(rule), re.I))


def worth_reading(rules: list[dict]) -> list[dict]:
    return [r for r in rules if not r.get("superseded_by") and not r.get("withdrawn") and of_the_owner(r) and speaks_of_a_yes(words_of(r))]


def words_of(rule: dict) -> str:
    said, text = str((rule.get("quotes") or [None])[0] or ""), str(rule.get("rule") or rule.get("text") or "")
    return text if not said or " ".join(said.split()) == " ".join(text.split()) else f"{said}\n{text}"


def by_form(form: dict, text: str, tool: str, *, size=None, price=None, product: str | None = None, day: float | None = None, **_) -> str | None:
    """The same answer from the model's reading of the rule (operator_endpoint/closeread.py). A number that the rule does not hold makes a maybe of it."""
    if {"order_pilot": "order", "book_call": "call", "outreach": "outreach"}.get(tool) not in (form.get("needs") or []) or form.get("products") and product and product not in form["products"]:
        return None
    if day is not None and (form.get("day_from") is not None and day < form["day_from"] - 0.01 or form.get("day_to") is not None and day >= form["day_to"] + 1):
        return None
    there, out = {_num(x) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}, None
    if not form.get("cases"):
        return "yes"
    for c in form["cases"]:
        sure, fits = not str(c.get("other") or "").strip(), True
        for low, high, mine in ((c.get("people_from"), c.get("people_to"), people(size)), (c.get("usd_from"), c.get("usd_to"), price)):
            for n, way in ((low, 1), (high, -1)):            # ("more than 150" is 151, "fewer than 20" is 19: never a step to the other side)
                if n is not None and not any(0 <= (n - t) * way <= 1 for t in there):
                    sure = False
            if (low is not None or high is not None) and mine in (None, ""):
                sure = False
            elif low is not None and float(mine) < low or high is not None and float(mine) > high:
                fits = False
        if fits:
            out = "yes" if sure or out == "yes" else "maybe"
    return out


def why(rules: list[dict], tool: str, read=None, **facts) -> tuple[str, str] | None:
    """(the rule's id, its words) of the first live rule of the owner's that wants their yes for this, a certain one before a doubtful one. read(rules, products) -> {id: form}, the
    model's reading; where it says nothing, the plain words count."""
    mine = worth_reading(rules)
    forms, maybe = (read([(str(r["id"]), words_of(r)) for r in mine], facts.get("products") or []) if read and mine else {}) or {}, None
    for r in mine:
        text = " ".join(str((r.get("quotes") or [None])[0] or r.get("rule") or r.get("text") or "").split())
        form = forms.get(str(r["id"]))
        got = by_form(form, words_of(r), tool, **facts) if form is not None else wants_yes(text, tool, **facts) or wants_yes(str(r.get("rule") or ""), tool, **facts)
        if got == "yes":
            return str(r["id"]), text
        if got:
            maybe = maybe or (str(r["id"]), "this may be meant: " + text)
    return maybe
