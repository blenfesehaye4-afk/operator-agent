"""Which products does the owner close for new orders, and which open again? A model reads the owner's message (brief.CHANGE, `sales`); these plain words are the second reading
of it, and the only one when no model answers. A price, a discount or a limit for some customers closes nothing (Claude Opus found eight sentences that did, 26 Dec 2026)."""
from __future__ import annotations

import re

from opagent import terms

_CUT = re.compile(r"\s*(?:,|\s-\s|\u2013|\u2014|\(|\))\s*|\s+(?=(?:but|while|whereas|yet)\b)|\s+(?=and\s+(?:it|we|you|i|they|please|do|tell|nobody|(?:the\s+)?qq\d+qq\s+(?:is|are|was|has|stays?|remains?|can|will|may|opens?|reopens?))\b)", re.I)
_TIL = re.compile(r"\b(?:until|till|before|unless)\b.*", re.I | re.S)
_IF = re.compile(r"\b(?:once|when(?:ever)?|if|as soon as|in case)\b.*", re.I | re.S)
_SAY = re.compile(r"\b(?:say|tell|answer|reply)\b", re.I)
_IT = re.compile(r"\b(?:it|this|that|the (?:product|service|report|plan)|new orders|orders|sales|quotes)\b|^\s*(?:re-?opened|open|paused|closed)\b", re.I)
_ALL = re.compile(r"\b(?:both|all|every|each)\b(?: (?:of )?(?:our|the|two|new))* (?:products?|sales|orders|services?|offers?)\b|\beverything\b", re.I)
# not about the product as a whole: a price, a discount, some customers, one start week
_PART = re.compile(r"\b(?:discount|rebate|pric(?:e|ing)|free(?:bie)?\b|fedramp|reduction|terms?|upgrade|feature|refund)\w*\b|%|\b(?:for|to|with|from)\s+(?:\w+\s+){0,2}?(?:compan(?:y|ies)|teams?|customers?|firms?|buyers?|organi[sz]ations?|"
                   r"starts?|prospects?|businesses)\s+(?:with|under|over|below|above|of|in|that|who|which|smaller|larger|outside|between|from)\b|\b(?:under|below|over|above|fewer than|more than|less than)\s+[^\w\s]?\s?\d|\b(?:on|at|over|during)\s+(?:the\s+)?(?:weekends?|nights?|holidays?|(?:mon|tues|wednes|thurs|fri|satur|sun)days)\b|\bwithout\s+(?:my|our|a|the)\b|\b(?:start|begin)\w*\s+(?:in|before)\b|\bstarts?\s+in\b", re.I)
_BE = r"(?:(?:is|are|was|has been|have been|had been|stays?|remains?|goes|gets?|will be|must be|be)\s+(?:(?:now|also|again|therefore|currently|both|hereby|back)\s+)*)?"
_PAUSED = r"(?:paused|suspended|frozen|halted|on hold|on pause|off sale|off the market|unavailable|withdrawn|discontinued|sold out|closed)"
_STRONG = re.compile(rf"^\W*(?:(?:and|but|so|then|both|now|from today)\s+)*qq\d+qq\s+{_BE}{_PAUSED}\b", re.I)
_NOT = r"(?:not|never|no longer|cannot|\w+n['\u2019]t|stop|no more)"
_ENDS = r"\s*(?:[.!;:]|$|(?:and|or)\b|for (?:now|the moment|new|the time)|at (?:the moment|all|this time|present)|any ?more|any longer|right now|today|this week|to any(?:one|body)?\b|to new|in the meantime|from (?:today|now|day))"
_THING = r"(?:orders?|quotes?|sales?|business|work|pilots?|customers?)"
_PAUSE = re.compile(rf"\b(?:paus(?:e[sd]?|ing)|suspend(?:ed|s|ing)?|frozen|freez(?:e|es|ing)|halt(?:ed|s|ing)?|on hold|on pause|off sale|off the market|unavailable|withdrawn|withdraw|discontinued?|sold out)\b|"
                    rf"\bhold\b(?=[^.]{{0,25}}\b(?:orders?|sales?)\b)|\bclosed (?:for|to)\b|\bclosed\s*$|\bclose qq|"
                    rf"\bno (?:new |more |further )*{_THING}\b(?! (?:of|at) the old)|"
                    rf"\b{_NOT}\s+(?:\w+\s+)?(?:sell|offer|quote|order|selling|offering|quoting|ordering|market|promote)\s+(?:any\s+|the\s+|new\s+|more\s+)*(?:qq\d+qq|it|this){_ENDS}|"
                    rf"\b{_NOT}\s+(?:\w+\s+)?(?:take|accept|place|send|submit|taking|accepting|placing|write)\s+(?:any\s+|the\s+|new\s+|more\s+|further\s+)*{_THING}\b|"
                    rf"\bstop\s+(?:all\s+|the\s+|any\s+|new\s+)*{_THING}\b|"
                    rf"\b{_NOT}\s+(?:be\s+|to be\s+|yet\s+|currently\s+)*(?:sold|ordered|offered|quoted|for sale|on sale|open|available){_ENDS}|\b(?:not|n['\u2019]t)\s+(?:open|available|on sale|for sale)\s+(?:again\s+)?yet\b", re.I)
_NO_PAUSE = re.compile(r"\b(?:no longer|not|never|\w+n['\u2019]t|without|instead of|neither|un-?)\s*(?:be\s+|been\s+|being\s+|going to\s+)*(?:paus|suspend|fro?ze?n|freez|halt|on hold|on pause|closed|withdrawn|unavailable|sold out|off sale)\w*|\bun-?(?:paus|suspend|freez|froz)\w+", re.I)
_LIFTED = re.compile(r"\b(?:pause|stop|freeze|hold|halt|suspension|closure)\b[^.]{0,70}\b(?:over|lifted|ended|ends?|ending|gone|removed)\b|\b(?:lift|end|remov|cancel)\w*\s+(?:the\s+)?(?:\w+\s+)?(?:pause|stop|freeze|hold|halt|suspension)\b", re.I)
_OPEN = re.compile(rf"\bre-?open\w*|\bresum\w+|\bopen(?:s|ed)?\b[^.]{{0,40}}\bagain\b|\b(?:sell|sold|selling|order|ordered|orders?|offer|offered|quoted?|available|on sale|for sale|sale|take|taking|taken|live|start\w*|begin\w*)\b[^.]{{0,40}}\bagain\b|\bback (?:on|in) (?:sale|the market|stock)\b|"
                   rf"\b(?:keep|continue|carry on|go on)\w*\s+(?:to\s+)?(?:sell|offer|order|tak|quot)\w*|(?:qq|\bit|\bthis|\bthey|\bsales|\borders)\s+(?:(?:is|are|stays?|remains?|has|have|been|now|also|fully|both)\s+)+(?:open|opened|available|back|live|on sale|for sale)\b|^\s*(?:now\s+)?open(?:ed)?\b", re.I)
_NEGATED = re.compile(r"\b(?:not|never|no|cannot|neither)\b|n['\u2019]t\b", re.I)
_LATER = re.compile(r"\b(?:will|going to|plan(?:ned)? to|expect|hope|intend|should)\b|\b(?:from|on|in|by|next)\s+(?:about\s+)?(?:next\s+)?(?:week|month|monday|tuesday|wednesday|thursday|friday|saturday|sunday|day|tomorrow|\d)", re.I)
_BARE = re.compile(r"^[\s:]*(?:(?:and|both|the|or|also|for|as|product|products|pilot|pilots|qq\d+qq)[\s:]*)*$", re.I)
_ELLIPSIS = re.compile(r"qq\s+(?:is|are|does|do|has)(?:\s+not|n['\u2019]t)\s*[.!]?\s*$", re.I)


_UNTIL_DAY = re.compile(r"\b(until|till|through|up to|before)\s+(?:the\s+)?(?:(start|end)\s+of\s+)?(day|week)[\s-]*(\d{1,3})\b", re.I)


def ends_on(text: str) -> float | None:
    """"Product-b is paused until day 20": the day on which it opens by itself. None when the owner keeps that for themself ("until day 20 or until I say so"), or names none."""
    if re.search(r"\b(?:until|till|unless|before)\s+(?:i|we|he|she|they|you|further|told|notice|it)\b|\b(?:at least|earliest|probably|perhaps|maybe|about|around)\b", text or "", re.I):
        return None
    hits = [m for s in re.split(r"(?<=[.!?;])\s+|\n+", text or "") if _PAUSE.search(s) or _STRONG.search(s) or re.search(rf"\b{_PAUSED}\b", s, re.I) for m in _UNTIL_DAY.finditer(s)]
    if len(hits) != 1:
        return None
    m = hits[0]
    after = m[1].lower() in ("through", "up to") or (m[2] or "").lower() == "end"
    n = int(m[4]) + after
    return float(n) if m[3].lower() == "day" else 7.0 * (n - 1)


def names_of(product: dict) -> set[str]:
    pid = str(product["id"])
    return {pid, pid.replace("-", " "), str(product.get("name") or pid), terms.short_name(product) or pid}


def _mark(text: str, names: dict[str, set[str]]) -> tuple[str, list[str]]:
    ids = list(names)
    for n, i in sorted(((n, i) for i, ns in names.items() for n in ns if n), key=lambda x: -len(x[0])):
        text = re.sub(rf"(?<![\w-])(?:the\s+)?{re.escape(n)}s?(?![\w-]|\s+(?:pric|discount)\w*)(?:['\u2019]s)?(?:\s+(?:pilots?|plans?|product|reports?)\b(?!\s+(?:pric|discount)\w*))?", f"qq{ids.index(i)}qq", text, flags=re.I)
        text = re.sub(rf"(?<![\w-])(?:the\s+)?{re.escape(n)}(?![\w-])", f"qq{ids.index(i)}qq", text, flags=re.I)
    return text, ids


def _state(c: str) -> str | None:
    """What one clause says of the product it is about."""
    if _PART.search(c) and not (_STRONG.search(c) and not re.search(r"\b(?:for|to|with)\s+(?:\w+\s+){0,2}?(?:compan|teams?|customers?|firms?|buyers?|organi|starts?)\w*\s+(?!any|for|at|until|$)\w+", c, re.I)):
        return None
    if _NO_PAUSE.search(c) or _LIFTED.search(c) and not _NEGATED.search(c):
        return "open"
    if _OPEN.search(c) and not _NEGATED.search(c):
        return "open"
    return "paused" if _PAUSE.search(c) or _STRONG.search(c) else None


def _come(clause: str, today: float | None) -> str:
    """The clause without the days that have come ("open again from day 20", said on day 20)."""
    return clause if today is None else re.sub(r"\b(?:from|on|since|as of|effective)\s+day[\s-]*(\d{1,3})\b", lambda m: " " if int(m[1]) <= int(today + 0.5) else m[0], clause, flags=re.I)


def read(text: str, names: dict[str, set[str]], about: str | None = None, begun: bool = False, today: float | None = None) -> dict[str, str]:
    """product id -> "paused" or "open", for every product that the owner's words close or open. The last clause about it counts; "until I reopen it" opens nothing.
    about: the product that the event itself names, for words that name none. begun: the day of the change has come, so "it opens on day 20" is now; so it is when today
    (the day of the run) is that day or a later one."""
    marked, ids = _mark(text or "", names)
    out: dict[str, str] = {}
    last = [about] if about in ids else []
    for s in re.split(r"(?<=[.!?;:])\s+|\n+", marked):
        if s.rstrip().endswith("?"):
            continue
        waits, held, before = False, [], None                # (a condition at the head of the sentence; names that stand alone; the state of the clause before)
        for c in [x for x in _CUT.split(s) if x and x.strip()]:
            here = [ids[int(n)] for n in re.findall(r"qq(\d+)qq", c)]
            if _BARE.match(c):                               # ("product-a, product-b and ...", or "we pause product-a, and product-b")
                if before:
                    out.update({i: before for i in here})
                held += here
                last = here or last
                continue
            head = bool(_IF.match(c.lstrip()))
            now = _IF.sub("", _TIL.sub("", c))
            if head:
                waits = True
                last = here or last
                continue
            subjects = [*held, *([ids[int(n)] for n in re.findall(r"qq(\d+)qq", now)])]
            if not subjects and _ALL.search(now):
                subjects = list(ids)
            if not subjects and _IT.search(now):
                subjects = last
            held = []
            if subjects:
                last = subjects
            state = _state(now)
            if state is None and before and _ELLIPSIS.search(now):
                state = "open" if before == "paused" else "paused"
            if state == "open" and _IF.search(c):
                state = None                                 # ("it is open again when I say so")
            if waits and (state == "open" or not _SAY.search(now)):
                state = None
            if state == "open" and _LATER.search(_come(now, today)) and not re.search(r"\b(?:now|today)\b", now, re.I) and (not begun or any(out.get(i) == "paused" for i in subjects)):
                state = None                                 # ("we expect to reopen it in week-3" opens nothing today)
            if state:
                out.update({i: state for i in subjects})
                before = state
    return out
