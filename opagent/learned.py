"""Learned owner rules that code can check (G33).

Rules learned from the owner's people (registry/learned/, written by the discovery agent) reach the selling agents'
context through their context recipes (opagent/context.py `src_learned_rules`). Where a learned rule is
machine-checkable, the policy checks it on every action it applies to, by a KIND defined in the registry
(registry/rulekinds/learned-rule-kinds.yaml), never by code written for one rule:

- a learned rule gets a kind when its words match every one of the kind's `match` groups (word stems, in order
  within a phrase) and its number's unit is one of the kind's `units` ('none' for a rule with no number);
- the kind names one of the general checks below, with the learned rule's own value as its limit (or the owner's
  correction, when the owner corrected it);
- a send that breaks a CONFIRMED rule gets the kind's `on_break` tier; one that breaks an UNCONFIRMED rule waits for
  the owner. An unconfirmed rule is never ignored and never blocks outright: the owner decides.
- rules superseded (learned again after an owner change), withdrawn (a stock reply) or rejected by the owner are not
  checked.
"""
from __future__ import annotations

import re

from . import terms
from .discovery import NUMBER, NUM_WORDS, STOP, number_of
from .hours import is_question

GENERIC = {"team", "teams", "company", "companies", "customer", "customers", "client", "clients", "business",
           "businesses", "firm", "firms", "organisation", "organisations", "organization", "organizations", "product",
           "products", "people", "anyone", "anybody", "those", "them", "any", "kind", "kinds", "sort", "type", "types"}
NEGATION = re.compile(r"\b(never|not|no|don'?t|do not|won'?t|will not|cannot|can'?t|\w+n['\u2019]t|decline[sd]?|turn(s|ed)? away|"
                      r"refuse[sd]?|exclude[sd]?)\b", re.I)
WORKING_DAY = 7 / 5


def stem(w: str) -> str:
    w = w.lower()
    if len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"
    for suf in ("ations", "ation", "ings", "ing", "ed", "es", "s", "e", "y"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[: -len(suf)]
    return w


def toks(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower().replace("’", "'"))


def stems(text: str) -> list[str]:
    return [stem(w) for w in toks(text)]


def has_phrase(text_stems: str, phrase: str) -> bool:
    """`phrase` (its words stemmed, in order) occurs in a text given as space-joined stems."""
    p = " ".join(stems(phrase))
    return bool(p) and re.search(rf"(^| ){re.escape(p)}( |$)", text_stems) is not None


# --- what a learned rule says ------------------------------------------------------------------------------------
def unit_of(rule: dict) -> str:
    """The unit of the rule's number: percent / days / weeks / months / money / count, or 'none' without a number.
    An owner's correction carries its own unit."""
    corr = rule.get("correction") or {}
    if corr.get("unit"):
        return _norm_unit(corr["unit"])
    v = rule.get("value")
    if v is None:
        return "none"
    for q in rule.get("quotes") or []:
        if re.search(r"[$€£]\s?" + re.escape(_fmt(v)), q) or any(terms.num(a or b) == float(v) for a, b in terms.MONEY.findall(q)):
            return "money"
        for m in NUMBER.finditer(q):
            try:
                n = number_of(m.group(1))
            except ValueError:
                continue
            if abs(n - float(v)) < 1e-9:
                after = q[m.end():m.end() + 20].lower()
                u = (m.group(2) or "").lower()
                if not u and re.match(r"\s*working days?|\s*business days?", after):
                    u = "working days"
                return _norm_unit(u) if u else "count"
        for w, n in NUM_WORDS.items():
            m = re.search(rf"\b{w}\s+(working days?|business days?|days?|weeks?|months?|percent)\b", q.lower())
            if m and abs(n - float(v)) < 1e-9:
                return _norm_unit(m.group(1))
    return "count"


def _fmt(v) -> str:
    return f"{float(v):g}"


def _norm_unit(u: str) -> str:
    u = (u or "").lower().strip()
    if u in ("%", "percent", "per cent"):
        return "percent"
    if u.startswith(("working day", "business day")):
        return "working_days"
    if u.startswith("day"):
        return "days"
    if u.startswith("week"):
        return "weeks"
    if u.startswith("month"):
        return "months"
    if u in ("usd", "dollars", "eur", "euros", "gbp", "money"):
        return "money"
    return "count"


def to_days(n: float, unit: str) -> float:
    return n * {"working_days": WORKING_DAY, "days": 1, "weeks": 7, "months": 30}.get(unit, 1)


def limit_of(rule: dict):
    """The rule's number: the owner's correction if there is one, else what the person said."""
    corr = rule.get("correction") or {}
    return corr.get("value") if corr.get("value") is not None else rule.get("value")


def rule_text(rule: dict) -> str:
    return " ".join([rule.get("rule") or "", rule.get("limit") or ""] + list(rule.get("quotes") or []))


PLACES_CHECKS = ("active_orders_at_least", "orders_placed_at_least")


def kind_of(rule: dict, kinds: list[dict]) -> dict | None:
    text = rule_text(rule)
    st = " ".join(stems(text))
    unit = unit_of(rule)
    unit_kind = {"working_days": "days"}.get(unit, unit)
    say = places(rule)
    for k in kinds:
        if k["check"] in PLACES_CHECKS and say:       # its own words say how many pilots there may be: no list of words is needed
            if say["together"] == (k["check"] == "active_orders_at_least"):
                return k
            continue
        if k["check"] == "orders_placed_at_least":
            continue                                  # it names pilots, and no number of them
        if unit_kind not in k["units"] and not (unit_kind == "count" and "people" in k["units"]):
            continue
        if k["check"] == "excluded_in_profile" and excluded_phrases(rule_text_said(rule)):
            return k                                  # its own words refuse customers: "we refuse banks", "to anyone except banks"
        if k.get("negated") and not NEGATION.search(text):
            continue
        if all(any(has_phrase(st, ph) for ph in group) for group in k["match"]):
            if k["check"] == "active_orders_at_least" and (unit_kind not in ("count", "people") or not _A_CAP.search(text) or _OF_EACH.search(text) or _IN_A_PILOT.search(text)):
                continue
            return k
    return None


# --- how many pilots may be placed -----------------------------------------------------------------------------------
# A number near the word pilot is a limit only when the same part of the sentence says so: a time ("this month", "a week"), "at once", "in total", "left", or
# "we can take on only two". What one pilot holds, what one customer may have, what we hope for and what has happened are no limits.
_N = r"(\d{1,3}|" + "|".join(NUM_WORDS) + r")"
_OURS = r"(?:orders?|projects?|engagements?|kick-?offs?|installations?|new (?:customers?|clients?|teams?|companies))\b"
_ONE_PILOT = r"pilot(?:\s+(?:slots?|places?|spots?|starts?|projects?|orders?))?\b(?=\s*(?:$|[^\w\s]|(?:a|an|per|each|every|this|next|in|at|can|could|may|is|are|left|more|fits?|before|until|till|for|start\w*|run\w*|to|and|or|as|because|altogether|overall|during|within|by|that|we|which|now|on|max\w*|monthly|weekly)\b))"
_MANY_PILOTS = r"pilots\b(?!\s+(?:calls?|reports?|documents?|agreements?|contracts?|forms?|lists?)\b)"
_WHAT = rf"(?:(?!(?:per|each|of|and|or|to|for|in|a|the|at|is|are|this|that|with|pilots?)\b)[\w&'\u2019-]+\s+){{0,4}}?(?:{_MANY_PILOTS}|{_ONE_PILOT}|{_OURS}(?!\s+(?:calls?|reports?|documents?|scope|agreements?|contracts?|numbers?|forms?|lists?)\b))"
_DO = r"(?:run|take(?: on)?|start|do|have|handle|deliver|place|accept|approve|sign off|fit(?: in)?|manage|onboard|sell)"
_STRONG = r"(?:at (?:the )?most|(?:no|not|never) more than|max(?:imum)?(?: of)?|limit(?:ed)?(?: is| to| of)?|cap(?:ped)?(?: is| at| of| to)?)"
_NOT_MORE = re.compile(rf"\b(?:cannot|can(?:'|\u2019)t|can not|do(?:n't|n\u2019t| not)|\w+n(?:'|\u2019)t|will not|must not|never|not|unable to|without)\b[^,;]{{0,30}}?\bmore than\s+{_N}\s+()?{_WHAT}", re.I)
_AT_MOST = re.compile(rf"\b(?:(?<!not )only|just|{_STRONG}|up to|capacity(?: is| of)?|keep (?:it|this|them) (?:to|at)|(?<!not )(?<!never )(?<!n't )(?<!n\u2019t )stop at):?\s+(?:{_DO}\s+)?(?:the (?=one\b))?{_N}\s+(more\s+)?{_WHAT}", re.I)
_ROOM = re.compile(rf"\b(?:can|could|able to|room for|space for|capacity for)\s+(?:(?:only|still|just|also|{_DO})\s+){{0,3}}{_N}\s+(more\s+)?{_WHAT}", re.I)
_WE_DO = re.compile(rf"\b(?:we|i|they|team|crew)\s+(?:only |just |usually )?(?:runs?|do|does|takes?(?: on)?|starts?|handles?|accepts?|onboards?)\s+{_N}\s+()?{_WHAT}", re.I)
_LISTED = re.compile(rf"\b(?:(?:pilots|orders|projects|engagements|installations|kick-?offs)\b\s*(?::|,|is|are|=)?\s*(?:now )?(?:only |max(?:imum)? |at most |(?:limited|capped) (?:to|at) )?|pilot\s+is (?:limited|capped) (?:to|at) (?:at most )?|pilots?\s+(?:capacity|limit|maximum)(?: is|:)?\s+(?:at most )?){_N}()\s+(?=(?:in total |altogether |pilots? )?(?:start\w* )?(?:this|per|a|each|every|any)\s+(?:week|month|quarter|year)\b)", re.I)
_MAY = re.compile(rf"(?<!\bfirst )(?<!\bnext )(?<!\bthe )(?<!\bthese )(?<!\bthose )\b{_N}\s+(more\s+)?{_WHAT}\s+(?:(?:in total|altogether|overall|at once|at a time|in parallel|per \w+|a \w+)\s+)?(?:can|may|could)\s+(?:(?:still|only|be)\s+){{0,2}}"
                  r"(?:start\w*|begin|run|placed|ordered|taken on|delivered|go ahead|kick\w* off)\b", re.I)
_THAT_IS_ALL = re.compile(rf"\b{_N}\s+()?{_WHAT}[^,;]*?\s(?:is|are) (?:all|the most|the limit|the ceiling|the maximum|our (?:limit|maximum|cap)|as many as)\b", re.I)
_FIGURE = re.compile(rf"\bpilots\s+(?:(?:per|a|each|this) (?:week|month|quarter|year)\s*[:=]|(?:are |is )(?:limited|capped) (?:to|at)(?=\s+\w+(?:\W*$|\s+(?:for|over|in) )))\s*{_N}()\b", re.I)      # "pilots per month: 2"
_NOUN_FIRST = re.compile(rf"\b{_N}\s+()?{_WHAT}", re.I)                                              # "two pilots a month, no more"
_TEAMS = re.compile(rf"\b(?:onboard|take on|start with|sign up|bring in|serve)\s+(?:(?:only|just|up to|at most)\s+)?{_N}\s+(more\s+)?(?:customers?|clients?|teams?|companies)\b", re.I)
_ALONE_AT_ONCE = re.compile(rf"^\W*{_N}\s+()?{_WHAT}\s+(?:at once|at a time|in parallel|at the same time)\W*$", re.I)                 # "one pilot at a time, and ..."
_MOST_OF_ALL = re.compile(rf"\b{_N} is the (?:most|maximum number of|limit for)\s+()?(?:(?:new|running)\s+)?pilots\b", re.I)             # "three is the most pilots we can start in a month"
_MORE_TEAMS = re.compile(rf"\b(?:only|just|at most|room for|space for|capacity for)\s+{_N}\s+(more )(?:customers?|clients?|teams?|companies)\b", re.I)
_PLACES = re.compile(rf"\b{_N}\s+(more\s+)?(?:pilot )?(?:places?|slots?|spots?)\s+(?:is |are |still )*(?:left|free|open|remaining)\b", re.I)
_NO_MORE = re.compile(rf"\b(?:no (?:more|further|new|other)|(?:not|n't|n\u2019t) (?:tak(?:e|ing)(?: on)? |start(?:ing)? |run(?:ning)? |do(?:ing)? )?any (?:more|further|new|other)|zero)\s+(?:(?!(?:pilots?|than)\b)[\w&-]+\s+){{0,2}}?"
                      rf"(?:{_MANY_PILOTS}(?=\s*(?:$|[^\w\s]|(?:this|until|till|can|may|could|will|before|in|for (?:this|the)|now|at)\b))|pilot\b(?=\s*(?:$|[^\w\s]|(?:this|until|till|can|may|before)\b)))", re.I)
_BUT_FOR = re.compile(r"\b(?:without|unless|except|if|bigger|larger|smaller|cheap\w*)\b|\bfor (?!this\b|the (?:rest|time|moment|week|month|quarter|year)\b)\w+|\bis as\b", re.I)
_COUNTED = re.compile(rf"{_N}\s+(?:more\s+)?(?:{_WHAT}|(?:pilot )?(?:places?|slots?|spots?|customers?|clients?|teams?|companies)\b)", re.I)
_AND_N = re.compile(rf"^\W*(?:(?:and|but)\s+)?(?:(?:only|just|up to|{_STRONG})\s+)?{_N}\s+()?(?=(?:in total|altogether|overall|at once|at a time|in parallel|(?:this|per|a|each|every|any)\s+(?:day|week|month|quarter|year))\b)", re.I)      # ", and six a month"
_BEHIND = re.compile(r"\s*(?:and )?(?:no|not)(?: one| a single)? more\b(?! than)|\s*(?:at most|max(?:imum)?|tops)\W*$", re.I)
_MOST_LAST = re.compile(r"\b(?:at (?:the )?(?:very )?most|max(?:imum)?|tops|no more)\W*$|\bpilots (?:max(?:imum)?|tops)\b", re.I)
_WITHIN = re.compile(r"(?:\b(?:this|per|a|an|each|every|any|(?:this|the) whole|the (?:next|coming)|in one|in a|of the)|/)\s*(day|week|month|quarter|year)\b|\b(week|month|quarter)ly\b", re.I)
_AGAIN = re.compile(r"(?:\b(?:per|a|each|every|any)|/)\s*(?:day|week|month|quarter|year)\b|\b(?:week|month|quarter)ly\b", re.I)
_UNTIL = re.compile(r"\b(?:until|till)\b|\bbefore (?:the (?:end|summer|holidays?|new year|first|next)|\d|easter|christmas|new year|january|february|march|april|may|june|july|august|september|october|november|december)\b", re.I)
_LEFT = re.compile(r"\b(?:left|remaining|still (?:free|open)|more)\b", re.I)
_ONE_OF_THEM = r"(?:customers?|clients?|teams?|compan(?:y|ies)|sites?|persons?|people|buyers?|products?|services?|engineers?|crews?|colleagues?|users?|accounts?|contacts?|repositor(?:y|ies))"
# for one of them, or about something else: read in the part of the number
_OF_EACH = re.compile(rf"\b(?:per|each|every|same|any one|any single|one|for an?|to an?)\s+{_ONE_OF_THEM}\b|\b(?:customers?|clients?|buyers?|they|you)\s+(?:only\s+)?(?:may|can|could|must|should|have|gets?)\b|"
                      r"\b(?:in|per|with) (?:one|a|an|each|every|the same) (?:mail|e-?mail|message|call|reply|conversation)\b|\b(?:mention|quote|pitch|name|suggest|recommend|discount\w*|cheaper)\b|\b(?:last|previous|past) (?:week|month|quarter|year)\b|\bno (?:limit|cap)\b|"
                      r"\bon offer\b|\byours\b|\bof your\b|\blike you\b|\bc[ao]mes? (?:from|by)\b|\bworth\b|\bcatalogu?e?\b|\bprice list\b|\bin (?:one|a single) go\b|\b(?:in|inside|within|during|with|for|as part of) (?:an?|the|one|each|every|your|this|any) (?:[\w-]+ )?(?:pilot|audit|offer)\b", re.I)
_EACH_MAY = re.compile(rf"^\W*(?:per|for (?:each|every|one|an?)) {_ONE_OF_THEM}\b|\b(?:each|every|one|an?|any)\s+{_ONE_OF_THEM}\s+(?:only\s+)?(?:may|can|could|must|should|gets?|has)\b|\b(?:customers|clients|buyers|they|you)\s+(?:only\s+)?(?:may|can|could|must|should)\b", re.I)
_IN_A_PILOT = re.compile(r"\b(?:the|an?|each|every|one|your|this|that|our|any)\s+(?:[\w-]+\s+){0,2}?(?:pilot|project|order|offer|package|plan|price|audit)\b(?!\s+(?:is|are) (?:limited|capped))", re.I)
_HOPES = re.compile(r"\b(?:try|want|wants|aim|goal|target|hope|would like|(?:'|\u2019)d like|wish|at least|reach|expect|plan to|dream|minimum|happy|glad|love|break even)\b", re.I)
_PAST = re.compile(r"(?<!\bbe )(?<!\bget )\b(?:had|started|did|done|ran|delivered|signed|sold|got|were|was|ordered|booked)\b", re.I)
_TOGETHER = re.compile(r"\b(?:concurrent\w*|at once|in parallel|at a time|at the same time|simultaneous\w*)\b", re.I)
_TOTAL = re.compile(r"\b(?:in total|altogether|overall|in all)\b", re.I)
_SO_FAR = re.compile(r"\b(?:already|so far|running now|under ?way|in progress|open right now)\b", re.I)          # what is, not what may be
_A_CAP = re.compile(r"\b(?:cap|limit\w*|at most|maximum|no more than)\b", re.I)
# what may follow the pilots that are counted when the sentence is about how many there may be, and about nothing else
_PLAIN_REST = re.compile(r"^(?:\W|\b(?:can|could|may|will|be|been|is|are|starts?|started|starting|begins?|beginning|runs?|running|place|placed|orders?|ordered|take|taken|on|deliver|delivered|live|go|ahead|kick(?:ed)?|off|fits?|handled?|do|done|have|we|i|"
                         r"left|open|free|remaining|still|now|this|that|per|an?|each|every|any|in|at|the|next|coming|whole|for|of|to|from|by|most|very|days?|weeks?|months?|quarters?|years?|weekly|monthly|quarterly|daily|one|times?|once|parallel|same|total|altogether|overall|all|"
                         r"end|during|within|max(?:imum)?|tops|only|more|no|not|than|please|our|limit|cap|ceiling|and|or|possible|allowed|concurrent(?:ly)?|simultaneous(?:ly)?|new|pilots?|slots?|places?|january|february|march|april|june|july|august|september|october|november|december|"
                         r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|\d{1,2}(?:st|nd|rd|th)?)\b)*$", re.I)
# why it is so, not what the number is of: "as the crew is small" is a reason, "as a free trial" is another thing; "since we raised the price" and "so far" are the past
_A_REASON = re.compile(r"\b(?:because|due to|until|till|before|in the system|so(?! (?:far|the)\b)|as (?!an?\b(?! (?:rule|maximum|limit|result)\b)|part\b)|since(?=.*\b(?:is|are|am|has|have|can|cannot|needs?|takes?|\w+['\u2019](?:s|re|t))\b)(?!.*\b(?:has|have) \w+(?:ed|en|ne|t)\b)|"
                       r"with (?:(?:the|our|this|only|just|so few|few|one|two|three|four|\d+|a small|small|current|present|same) )+(?:crew|teams?|staff|people|engineers?|hands|capacity)\b).*$", re.I)
_STILL_OPEN = re.compile(r"\bpilots?\b(?! (?:places?|slots?|spots?)\b)[^,;]*\b(?:is|are) (?:still )?open\b", re.I)          # what is, perhaps
_CAN_ONLY = re.compile(rf"\b(?:can|could|able to|capacity|room)\b[^,;]{{0,25}}?\b(?:only|just|{_STRONG})\b|\b(?:only|just|{_STRONG})\b.*\b(?:pilots?|kick-?offs?|new \w+)\s+(?:can|may|could)\b|\b(?:limit|limited|cap|capped|max|maximum)\b", re.I)
_SPAN = {"day": 1, "week": 7, "month": 31, "quarter": 92, "year": 366}


def _spelled(seg: str) -> str:
    """The same words in the way the patterns know them: "a single pilot" is one, "we must not go over 4" is no more than 4."""
    for was, now in ((r"\b(?:an?|one) single\b(?= (?:new |\w+ )?pilot)", "one"), (r"\ba couple of\b", "two"), (r"\b(?:must not|can ?not|can['\u2019]t|do not|\w+n['\u2019]t|never|not)\s+(?:go over|go above|exceed)\b", "do no more than")):
        seg = re.sub(was, now, seg, flags=re.I)
    return seg


def _limit_in(seg: str, before: str, after: str, goes_on: bool = False) -> dict | None:
    """The number of pilots one part of a sentence allows, with the words that make it a limit; before, after: the parts around it; goes_on: a limit on pilots was said just before."""
    seg = _spelled(seg)
    none = _NO_MORE.search(seg)
    if none and (_WITHIN.search(seg) or _UNTIL.search(seg)) and not _OF_EACH.search(seg) and not _HOPES.search(seg) and not _BUT_FOR.search(seg[none.start():]):
        w = _WITHIN.search(seg)
        return {"n": 0, "days": _SPAN[(w.group(1) or w.group(2)).lower()] if w else None, "left": True, "together": False, "sure": False}
    strong = _NOT_MORE.search(seg)
    more = strong or _AT_MOST.search(seg)
    listed = None if more else _LISTED.search(seg) or _FIGURE.search(seg)
    may = None if more or listed or re.search(r"\bif\b", seg, re.I) else _MAY.search(seg)
    alone = None if more or listed or may else _THAT_IS_ALL.search(seg) or (_BEHIND.match(after) or _MOST_LAST.search(seg)) and _NOUN_FIRST.search(seg) or None
    free = None if more or listed or may or alone else _PLACES.search(seg) or _TEAMS.search(seg) or _MORE_TEAMS.search(seg) or _ALONE_AT_ONCE.search(seg) or _MOST_OF_ALL.search(seg)
    room = None if more or listed or may or alone or free or _SO_FAR.search(seg) or re.search(r"\bfor (?:you|them|him|her)\b|\bfor [A-Z]", seg[1:]) else _ROOM.search(seg) or _WE_DO.search(seg)
    m = more or listed or may or alone or free or room or (_AND_N.search(seg) if goes_on else None)
    if not m:
        return None
    noun = _COUNTED.match(seg, m.start(1))
    rest = seg[:m.start(1)] + "#" + seg[noun.end() if noun else m.end(1):]         # "only one pilot per customer": without the pilots that are counted
    if _OF_EACH.search(rest) or _EACH_MAY.search(before) or re.match(rf"\W*(?:per|for (?:each|every|an?)) {_ONE_OF_THEM}\b", after, re.I):
        return None
    if not listed and _IN_A_PILOT.search(seg[:m.start(1)]):         # "the pilot covers at most two projects a month"
        return None
    if _HOPES.search(rest) and not (strong or re.search(rf"\b{_STRONG}\W+(?:\w+\W+)?$", seg[:m.start(1)], re.I)) or re.search(r"\bat least\W+$", seg[:m.start(1)], re.I):
        return None
    if _PAST.search(rest):
        return None
    w, together, left = _WITHIN.search(rest), bool(_TOGETHER.search(rest) or re.search(r"\brunning pilots\b", seg, re.I)), bool(m.lastindex and m.lastindex > 1 and m.group(2) or _LEFT.search(seg[m.end():m.end() + 40]) or m.re is _PLACES)
    if m.re is _WE_DO and not (together or _AGAIN.search(rest)) or m.re is _PLACES and (not (w or _UNTIL.search(rest)) or re.search(r"\b(?:calls?|meetings?|workshops?|demos?|calendar)\b", seg, re.I)):
        return None
    if not (w or together or _TOTAL.search(rest) or _UNTIL.search(rest) or left or m.re in (_THAT_IS_ALL, _FIGURE, _MOST_OF_ALL) or
            (more or room) and re.search(r"\b(?:pilots?|kick-?offs?|new \w+)\b", seg[m.end(1):m.end()], re.I) and _CAN_ONLY.search(seg)):
        return None                                                # (a number, and nothing that makes it a limit for all)
    # "at most three pilots a quarter turn into a full contract": a number and a time, and still something else may be meant: the owner decides on that order, not code
    sure = bool(_PLAIN_REST.match(_A_REASON.sub("", seg[noun.end() if noun else m.end(1):]).strip())) and not _STILL_OPEN.search(seg)
    return {"n": int(_num(m.group(1))), "days": _SPAN[(w.group(1) or w.group(2)).lower()] if w else None, "left": left, "together": together, "sure": sure}


def all_places(rule: dict) -> list[dict]:
    """Every limit on pilots in the rule, at most one for each time: "2 at once, and no more than 6 this month" is two."""
    out = []
    for text in [*(rule.get("quotes") or []), rule.get("rule") or ""]:
        for s in _sentences(re.sub(r"\b(max|min)\.\s", r"\1 ", text, flags=re.I)):
            if is_question(s) or re.search(r"(?:\bnot|n['\u2019]t) true\b", s, re.I):
                continue
            for part in re.split(r";\s*|\s+[-\u2013\u2014]\s+|:\s+(?=(?:no|only|just|we|i)\b)", s, flags=re.I):
                found, segs = False, re.split(r",\s+|\s+(?=(?:and|but|so)\s+(?:we|i|only|just|no more than|at most|it|the|there|not|never)\b)", part)
                for i, seg in enumerate(segs):
                    say = _limit_in(seg, " , ".join(segs[:i]), segs[i + 1] if i + 1 < len(segs) else "", found)
                    found = found or bool(say)
                    if say and not any((x["days"], x["together"]) == (say["days"], say["together"]) for x in out):
                        out.append(say)
    return out


def places(rule: dict) -> dict | None:
    """"Only one DriveEnd pilot can be run this month": {'n': 1, 'days': 31, 'left': False, 'together': False}. days None: no period is named;
    left: so many more from the day it was said; together: so many at once. None: the rule does not say how many pilots there may be."""
    return next(iter(all_places(rule)), None)


def orders_placed(store, pid: str | None) -> list[dict]:
    """Every pilot of another team that was ordered and not cancelled: [{'product_id', 'at' (seconds), 'team'}]."""
    return [dict(r) for r in store.q("SELECT o.product_id, o.prospect_id AS team, COALESCE((SELECT MIN(COALESCE(b.sent_at, b.created_at)) FROM outbox b WHERE b.kind='order' "
                                     "AND b.prospect_id=o.prospect_id AND b.status!='cancelled'), o.updated_at) AS at FROM orders o WHERE o.state NOT IN ('failed','cancelled') AND o.prospect_id IS NOT ?", pid)]


def full_now(c: dict, facts: dict, sure: bool = False) -> str | None:
    """The rule's places are taken: how many, by whom. None: there is room, or the rule limits no places."""
    k, lim = c["kind"], c["limit"]
    if not k or k["check"] != "orders_placed_at_least" or not lim or not (sure or (c.get("places") or {"sure": True})["sure"]):            # (not sure: see `check`, there the owner decides)
        return None
    say = c.get("places") or {}
    named = products_named(rule_text(c["rule"]), facts.get("products") or [])
    since = max([-1.0] + ([facts.get("now", 0) - say["days"] * 86400] if say.get("days") else []) +
                ([float(c["rule"].get("learned_at_days") or 0) * 86400] if say.get("left") else []))
    took = [o for o in facts.get("placed") or [] if (not named or o["product_id"] in named) and (o["at"] or 0) >= since]
    return f"{len(took)} of {float(lim):g} taken ({', '.join(str(o['team']) for o in took[:4])})" if len(took) >= float(lim) else None


def live(rules: list[dict]) -> list[dict]:
    return [r for r in rules if not r.get("superseded_by")]


_NOTICE = re.compile(r"\b(?:notice|lead time)\b", re.I)


def compile_rules(rules: list[dict], kinds: list[dict]) -> list[dict]:
    """Every live learned rule with its kind (None: context only), limit, unit and status. A rule that says two things code can check
    ("only one pilot this month, and it needs 10 working days of notice") stands here once for each."""
    out = []
    for r in live(rules):
        text, corr = " ".join(r.get("quotes") or []) or r.get("rule") or "", r.get("correction") or {}
        days = _NOTICE.search(text) and DURATION.search(text)
        k = kind_of(r, kinds)
        if days and k and k["check"] in PLACES_CHECKS:            # it names the pilots as its number, and a notice in days beside it
            k = kind_of({**r, "value": _num(days.group(1)), "correction": None}, kinds)
        of_places = {together: next((x for x in kinds if x["check"] == PLACES_CHECKS[not together]), None) for together in (True, False)}
        said = [(of_places[x["together"]], x) for x in all_places(r) if of_places[x["together"]]]
        first = [] if k and k["check"] in PLACES_CHECKS and said else [(k, None)]
        corrects = (said[0][1] if said else "other") if not first or not said else "other" if _norm_unit(corr.get("unit") or "") in ("days", "working_days", "weeks", "months") or \
            not corr.get("unit") and days and corr.get("was") is not None and corr["was"] == _num(days.group(1)) != said[0][1]["n"] and not re.search(r"\bpilots?\b", str(corr.get("note") or ""), re.I) else said[0][1]
        for kind, say in first + said:
            lim, unit = limit_of(r), unit_of(r)
            fixed = corr.get("value") is not None and corrects == (say if say else "other")          # the owner's number is for one of the two
            unit = "count" if say else unit
            if say and not fixed:                     # the number of pilots, not another number of the same rule ("... on the 22nd")
                lim, unit = float(say["n"]), "count"
            elif said and kind and kind["check"] == "min_days_promised" and not fixed and days:
                lim, unit = _num(days.group(1)), "working_days" if days.group(2) else _norm_unit(days.group(3))        # (and the days of the notice, not the pilots)
            out.append({"rule": r, "kind": kind, "limit": lim, "unit": unit, "places": say, "confirmed": bool(r.get("confirmed")),
                        "excluded": excluded_phrases(rule_text_said(r)) if kind and kind["check"] == "excluded_in_profile" else []})
    return out


def one_line_each(comp: list[dict]) -> list[dict]:
    """The compiled rules for an agent to read: a rule that code checks in two ways is one line, with both."""
    out: dict[str, dict] = {}
    for c in comp:
        if c["rule"]["id"] in out:
            out[c["rule"]["id"]]["also"].append(c)
        else:
            out[c["rule"]["id"]] = {**c, "also": []}
    return list(out.values())


def rule_text_said(rule: dict) -> str:
    return " ".join(rule.get("quotes") or []) or rule.get("rule") or ""


# --- excluded customers: who the rule names ---------------------------------------------------------------------
TRIGGER = re.compile(r"\b(sell(s|ing)? (?:(?:anything|it|this|them|our \w+) )?to|work(s|ing)? (with|for)|(?:do(?:es|ing)? )?business with|take(s)? on|declines?|turn(s|ed)? away|serve[sd]?|"
                     r"refuse[sd]?|exclude[sd]?)\b", re.I)
CUT = re.compile(r"[,;:.]\s*(whatever|regardless|even|unless|but|however|no matter)\b|\b(whatever|regardless|even if|"
                 r"no matter|whoever)\b|[.;:!?]", re.I)


_REFUSING = re.compile(r"declin|turn|refus|exclud", re.I)
_NO_REFUSAL = re.compile(r"(?:\b(?:no|not|never|nothing|nobody|none|no one)|n['\u2019]t)\s+(?:\w+\s+){0,3}?(?:problems?|troubles?|issues?|complain\w*|objections?|doubts?|reasons?|matters?|minds?|worr(?:y|ies)|true|just|only|in a hurry|hesitat\w*|fail(?:s|ed)?|stops?|stopping|prevents?|keeps?|forbidden|banned|barred|restricted|that we)\b|\b(?:cannot|can not|can['\u2019]?t) wait\b|\bsee why\b|\bnot long ago\b|"
                         r"\b(?:decided?|know|sure|clear|asked?)\b.*\bwhether\b|\bdid(?:n['\u2019]t| not)\b", re.I)
_NOT_TO = re.compile(r"\b(?:not|never|no)\s+(?:to|for|with)\s(?!(?:waste|be|have|make|do|take|lose|spend|get|save|offend|mention|say|worry|forget|repeat|miss|keep|let|put|give|show|see|seem|sound|push|rush|bother|cause|risk|hurt|break|start|stop|promise|"
                     r"the point|fun|free|nothing|long|now|today|less|more)\b)", re.I)
_NO_ONE = re.compile(r"\b(?:nobody|none|neither|no one|stop(?:s|ped)?|quit|under no circumstances|in no case|on no account)\b", re.I)
_EXCEPT = re.compile(r"\b(?:any\w*|every\w*|all)\b[^,;:]{0,30}?,?\s+(?:except(?: for)?(?!\s+(?:when|if|that|in|on|at|during|where|while)\b)|other than|apart from|aside from|save for|barring|excluding|,?\s*not(?=\s+(?!(?:just|only|even|to|for|with|because|that|if|when|all|every|yet|now)\b)\w)|but(?!\s+(?:not|we|they|the|it|only|i|you|he|she|if|when|please|with|a|there|then)\b))\s+(?:(?:to|with|for)\s+)?", re.I)
_NOT_ALLOWED = re.compile(r"\s*([^,;:]+?)\s+(?:(?:is|are)(?:\s+(?:not|never|no longer)|n['\u2019]t)\s+(?:\w+\s+){0,2}?(?:allowed|possible|permitted|accepted|something we do|an option|ok|okay)\b|under no circumstances\b|in no case\b|on no account\b|never(?=\s*(?:[,.;!]|$)))", re.I)
_TURNED_AWAY = re.compile(r"^\W*(?:(?:and|but|also)\s+)?((?:[\w'\u2019&-]+(?:,|\s)\s*){1,6}?)are\s+(?:(?:always|currently|usually|also|all)\s+)?(?:declined|refused|turned away|off[- ]limits|(?:not|never|no longer)\s+(?:\w+\s+)?(?:served|taken on|sold to))\b", re.I)
_SPOKEN_OF = re.compile(r"^\W*(?!(?:if|because|since|after|before|unless|once|as soon|when(?! it comes))\b)(?:(?:no|as for|about|regarding|when it comes to)\s+)?([\w'\u2019&-]+(?:\s+[\w'\u2019&-]+){0,3})\s*[,:]", re.I)


def _refused(sent: str) -> str | None:
    """The words of a sentence that name the customers it refuses, or None. The no stands before the verb in the same part of the sentence ("we
    never sell to ..."), or behind it ("to anyone, but not to ..."), or behind the customers ("selling to ... is not allowed"); "that isn't a
    problem, we sell to schools" and a question refuse nobody (Claude Fable's seventh and eighth reading: a whole group of customers would have
    been held back, and after the first repair a true refusal was let through)."""
    if is_question(sent):
        return None
    for m in TRIGGER.finditer(sent):
        before = re.split(r"[,;:]|\b(?:but|however|and yet|and (?=(?:we|they|i|the owner)\b))", re.sub(r",[^,]*,|\b(?<=never), (?=ever\b)", " ", sent[:m.start()]), flags=re.I)[-1]
        if _NO_REFUSAL.search(before):
            continue
        if bool(NEGATION.search(before) or _NO_ONE.search(before)) != bool(_REFUSING.match(m.group(0))):
            to = TRIGGER.match(sent, m.end() + len(re.match(r"\s+to\s+", sent[m.end():]).group(0))) if re.match(r"\s+to\s+", sent[m.end():]) else None         # "refuse to work with"
            rest = sent[(to or m).end():]
            if re.search(r"\w", re.split(r"[,.;:!]", rest)[0]) and not re.match(r"\s*(?:them|those|these|it|such)\b\W*(?:$|[,.;:!]|again|any)", rest, re.I):
                return rest
            of = _SPOKEN_OF.match(sent) or re.match(r"\W*(.+?)\s+(?:we|i|they)\b", sent, re.I)                                 # "banks we do not work with, sorry", "when it comes to banks, we don't work with them"
            if of and of.end() <= m.start():
                return of.group(1)
            break
        behind = _EXCEPT.search(sent, m.end()) or _NOT_TO.search(sent, m.end())
        if behind:
            return sent[behind.end():]
        after = _NOT_ALLOWED.match(sent, m.end())
        if after:
            return after.group(1)
    away = _TURNED_AWAY.match(sent)
    return away.group(1) if away else None


_NO_NAME = set("own their our them again anymore currently now yet sorry please ok okay right understood january february march april june july august september october november december monday tuesday wednesday thursday friday saturday sunday all alone only cheaper such last late year from".split())


# what the work, a paper or a date is called: "we don't take on changes without a written spec" is about the work, not about customers
_NO_CUSTOMERS = {stem(w) for w in ("change fix bid spec specification invoice plan pilot date report test suite form trial redesign rewrite migration contract agreement backlog bug payment price discount rebate refund project task ticket job "
                 "work request feature data code repo repository quote estimate order item weekend holiday meeting call demo mail email message document paper paperwork file start kickoff deadline day week month hour percentage budget lead "
                 "thing anything something nothing training rule lunch card offer question detail release deployment incident part piece package delivery visit slot free less more euro dollar pound money fee rate it they we you them this that these those everything").split()}
# words that say nothing about who a customer is: every other profile has them
_WEAK = {stem(w) for w in ("small big large new old young local good great other same own whole certain such very more less than few many several one two three four five six seven eight nine ten under over above below online digital web app api apps "
         "software product service tech technology data tool platform support system team test spec fix bug code change lead growing private modern normal ordinary real").split()}
_INVERTED = re.compile(r"^\W*(?:(?:any\w*|every\w*|companies|firms|customers?|clients?|people|businesses|teams|those|somebody|someone|\w+)\s+){0,2}(?:outside|other than|except|beyond|elsewhere|not (?:based|located|registered|in|from))\b", re.I)
_QUALIFIES = re.compile(r"\b(?:that|who|which|whose|where|lacking|missing|without|with|unless|under|over|above|below|longer|shorter|when|if|until|before|while)\b", re.I)
_ANYWAY = re.compile(r"\b(?:on|by|at|per|after|because|as|since|for)\b", re.I)          # says when or why, not who


_SAYS_LITTLE_ALONE = {stem(w) for w in ("public profit high low fast slow short long single double non free full part first second open local street term founder sector general special main central national international global early late food care home").split()}
_FOR_THEM = re.compile(r"\b(?:for|from)\b(?=.*\w)", re.I)                               # "work for banks", "orders from banks": the group behind it is the customers
_GROUP = re.compile(r"([\w'\u2019-]+)\s+(?:companies|firms|agencies|vendors|businesses|providers|startups|start-ups|teams|shops)\b", re.I)
_SIZES = {stem(w) for w in ("small big large new old young local good great other same own whole certain such very more less than few many several one two three four five six seven eight nine ten under over above below growing "
                            "private modern normal ordinary real").split()}


def _customers(piece: str) -> tuple[list[str], bool]:
    """The words of a phrase that say which customers it means (none: it names no customers), and whether it says something more about them."""
    if _INVERTED.search(piece):                                 # "to companies outside Europe": who is meant is everybody that these words do not name
        return [], False
    q = _QUALIFIES.search(piece)
    head = _ANYWAY.split(piece[:q.start()] if q else piece)[0]
    noun = [w for w in toks(re.split(r"\b(?:in|of|from|to)\b", head.strip(), flags=re.I)[0]) if w not in _NO_NAME]
    said = [w for w in toks(head) if w not in STOP and w not in GENERIC and w not in _NO_NAME]
    behind = _FOR_THEM.search(piece[:q.start()] if q else piece)
    if noun and stem(noun[-1]) in _NO_CUSTOMERS and behind and not _FOR_THEM.match(piece.strip()):
        return _customers(piece[behind.end():])
    if not said or re.match(r"\W*from\b", head, re.I) or noun and stem(noun[-1]) in _NO_CUSTOMERS:
        return [], False
    if all(stem(w) in _WEAK or w.isdigit() for w in said):          # "data companies" are customers, "small teams" says too little; every other profile has such a word, so the owner decides
        kind = [m.group(1) for m in _GROUP.finditer(head) if stem(m.group(1).lower()) in _WEAK - _SIZES]
        return kind, bool(kind)
    return said, bool(q and re.search(r"\w", piece[q.end():]))


def excluded_phrases(text: str) -> list[dict]:
    """The customers a 'we never sell to ...' rule names: [{'stems': [...], 'qualified': bool}], e.g. 'teams in
    sanctioned regions or to government bodies, whatever the country' -> [sanction region], [government bod]. A
    qualifier the profile cannot show ('agencies that resell our work') is kept as 'qualified'."""
    out = []
    if re.search(r"\b(?:actually|scratch that|correction|on second thoughts?|no wait|wait)\b[^.!?]{0,20}\bwe do\b", text or "", re.I):
        return out                                           # ("we never sell to banks; wait, actually we do")
    for sent in re.split(r"(?<=[.!?;])\s+", text or ""):
        rest = None if re.search(r"\b(?:actually|scratch that|correction|on second thoughts?|no wait|wait)\b[^.!?]{0,20}\bwe do\b", sent, re.I) else _refused(sent)
        if rest is None:
            continue
        c = CUT.search(rest)
        rest = rest[:c.start()] if c else rest
        for piece in re.split(r",|;|\bor\b|\band\b|\bnor\b|&", rest):
            words, more = _customers(piece)
            if words:
                out.append({"stems": [stem(w) for w in words], "qualified": more, "words": " ".join(words)})
    return out


# --- the general checks -------------------------------------------------------------------------------------------
_FRAME = re.compile(r"\bPublic notes:|\bPeople:.*$|^\s*Team \S+:|(?<=\d) people, builds\b", re.S)       # the words of our own form around a profile, and the names of its people
DURATION = re.compile(r"\b(\d+(?:\.\d+)?|" + "|".join(NUM_WORDS) + r")\s*(working |business )?(days?|weeks?|months?)\b",
                      re.I)
SOON = {"tomorrow": 1, "today": 0, "immediately": 0, "right away": 0, "straight away": 0, "this week": 3,
        "next week": 7, "in a few days": 3, "within days": 3}
_PCT = re.compile(r"(\d+(?:\.\d+)?)\s?(?:%|percent|per cent)", re.I)
_MONEY = terms.MONEY


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?;])\s+|\n+", text or "") if s.strip()]


def _num(s: str) -> float:
    s = s.lower()
    return float(NUM_WORDS[s]) if s in NUM_WORDS else float(s.replace(",", ""))


_NOT_OURS = set("devops devsecops github gitlab javascript typescript postgresql mysql mongodb linkedin youtube openai nodejs graphql webassembly macos".split())     # written like a name, and nobody's product here


_ANY_SERVICE = set("service services product products report reports customer customers enterprise paid free first small full standard basic premium team teams business company running parallel concurrent new active open more other".split())
# the rule is for everything, a product is only mentioned beside it
_EVERY = re.compile(r"\b(?:all|every|any|each|both)\s+(?:of\s+)?(?:our\s+|the\s+)?(?:pilots?|orders?|projects?|products?|services?|engagements?|work|customers?)\b", re.I)
_BESIDE, _AND_THIS = r"\b(?:also|even|including|includes?|included|as well as|except|apart from|besides)(?: for)?(?: the| our)? ", r"(?: pilots?| audits?| too| also)*(?: too\b| (?:does|do) not count| (?:doesn|don) t count| included\b)"


def products_named(text: str, products: list[dict]) -> set[str]:
    """The products a rule is about, by name: "we can run at most 2 SOCReady pilots" says nothing about another product. A name of common
    words counts only whole; one written like a name (capitals inside it) counts alone."""
    low, out = " ".join(toks(text)), set()
    every = _EVERY.search(low)
    for p in products:
        names = {" ".join(toks(str(p.get("name") or ""))), " ".join(toks(str(p["id"])))}
        names |= {w.lower() for w in re.findall(r"[A-Za-z0-9]+", str(p.get("name") or "")) if len(w) > 4 and re.search(r"[a-z][A-Z]|[A-Z]{2,}[a-z]", w) and w.lower() not in _NOT_OURS}
        one = {w for w in toks(str(p.get("name") or "")) if len(w) > 3 and w not in _ANY_SERVICE and not any(w in toks(str(o.get("name") or "")) for o in products if o is not p)}
        at = [m.start() for n in names if n for m in [re.search(rf"(?<!\w){re.escape(n)}(?!\w)", low)] if m] + \
             [m.start() for w in one for m in [re.search(rf"(?<!\w){re.escape(w)}\s+(?:pilots?|orders?|projects?|engagements?)(?!\w)", low)] if m]        # "at most 2 harness pilots"
        if at and any(n and (re.search(rf"{_BESIDE}{re.escape(n)}(?!\w)", low) or re.search(rf"(?<!\w){re.escape(n)}{_AND_THIS}", low)) for n in names):
            return set()                                  # "at most 2 pilots; the backlog audit does not count": everybody's rule, this one only beside it
        if at and not (every and every.start() < min(at)):       # ("all pilots need 10 days, the audit 5" is everybody's; "for the audit, all orders ..." is not)
            out.add(p["id"])
    return out


_BEGINS = re.compile(r"\b(?:start(?:s|ed|ing)?|begin(?:s|ning)?|began|kick(?:s|ed|ing)?[- ]?off (?!call|meeting|checklist)(?:in|within|on|by|the)|go(?:es)? live|get going|get started|onboard\w*|be ready|on ?site)\b", re.I)
# the sentence states the notice or refuses the early day: "I cannot promise that we start next week", "not before", "at least 10 days"
_REFUSES = re.compile(r"\b(?:can(?:not|'t|\u2019t)|could(?: not|n't)|un(?:able|likely)|not (?:able|possible|before|earlier|promise|sooner|in|within|expect)|(?:do(?:es)? not|don['\u2019]?t) expect|won'?t|never|no earlier|too (?:early|soon|short))\b", re.I)


def _not_refused(low: str) -> str:
    """The parts of a sentence that refuse nothing: "we can't do next week, we can start within 2 days" still promises 2 days. A part
    that opens a sentence of its own ("we can ...", "but the work starts ...") stands on its own; every other one belongs to the one before."""
    out, refused = [], False
    for part in re.split(r"[,;:]\s+|\s+[-\u2013\u2014]\s+|\s+(?=(?:so|and|but|however|though|although|instead)\s)", low):
        fresh = re.match(r"\W*(?:(?:so|and|but|however|though|although|instead|then)\s+)*(?:(?:we|i|you|they|it)\b|(?:the|our|your) (?:pilot|work|kick-?off|start|audit|team)\b)", part)
        refused = bool(_REFUSES.search(part)) or (refused and not fresh)
        if not refused:
            out.append(part)
    return " , ".join(out)


def _is_a_known_figure(sentence: str, m: re.Match, known: list[str]) -> bool:
    """A duration out of our evidence or the offer ("the median time to deliver the report was 9.1 working days"), told with its words:
    not a promise about when the work begins."""
    def near(text, x):
        return {stem(w) for w in toks(text[:x.start()])[-8:] + toks(text[x.end():])[:8]} - {stem(w) for w in STOP} - {"day", "week", "month", "work", "pilot", "start", "begin"}
    if _BEGINS.search(sentence):                          # "we can start the audit within 5 working days": a promise, whatever the offer says
        return False
    mine = near(sentence, m)
    same = lambda k: _num(k.group(1)) == _num(m.group(1)) and bool(k.group(2)) == bool(m.group(2)) and k.group(3).lower().rstrip("s") == m.group(3).lower().rstrip("s")  # noqa: E731
    return any(same(k) and len(mine & near(t, k)) >= 2 for t in known for k in DURATION.finditer(t))


def applies(kind: dict, tool: str, args: dict) -> bool:
    for a in kind["applies_to"]:
        if a["tool"] == tool and (not a.get("kinds") or args.get("kind", "reply") in a["kinds"]):
            return True
    return False


def check(c: dict, tool: str, args: dict, facts: dict) -> str | None:
    """Why this action breaks the learned rule `c` (a compiled rule), or None. `facts`: profile (the team's public
    profile), size (team size), active_orders, discount_percent (offer_discount), cited_percents (figures from cited
    evidence items, which are not offers)."""
    k = c["kind"]
    if not k or not applies(k, tool, args):
        return None
    body = f"{args.get('subject', '')}\n{args.get('body', '')}"
    lim = c["limit"]
    chk = k["check"]
    named = products_named(rule_text(c["rule"]), facts.get("products") or [])
    if named and facts.get("product_id") and facts["product_id"] not in named:
        return None                                      # a rule about one product says nothing about another
    if chk == "max_percent_near":
        if lim is None:
            return None
        pcts = []
        if tool == "offer_discount" and facts.get("discount_percent") is not None:
            pcts.append(float(facts["discount_percent"]))
        near = [stem(w) for n in k.get("near", []) for w in toks(n)]
        for s in _sentences(body):
            if any(w in near for w in stems(s)):
                pcts += [float(p) for p in _PCT.findall(s) if float(p) not in (facts.get("cited_percents") or set())]
        over = [p for p in pcts if p > float(lim)]
        return f"{over[0]:g}% is over the learned ceiling of {float(lim):g}%" if over else None
    if chk == "min_days_promised":
        if lim is None:
            return None
        need = to_days(float(lim), c["unit"])
        near = {stem(w) for n in k.get("near", []) for w in toks(n)}
        for s in _sentences(body):
            if not near & set(stems(s)):
                continue
            low = s.lower()
            if _REFUSES.search(low):
                low = _not_refused(low)
            found = [to_days(_num(m.group(1)), "working_days" if m.group(2) else m.group(3).lower().rstrip("s") + "s")
                     for m in DURATION.finditer(low) if not _is_a_known_figure(low, m, facts.get("known_texts") or [])]
            beside = [x for x in re.split(r"[,;:]\s+|\s+(?:and|but|so)\s+", low) if near & set(stems(x))]          # ("happy to talk today and start in 3 weeks")
            found += [d for w, d in SOON.items() if any(re.search(rf"\b{w}\b", x) for x in beside)]
            short = [d for d in found if d < need - 1e-9]
            if short:
                return (f"promises a start within {min(short):g} days; the learned notice is {float(lim):g} "
                        f"{c['unit'].replace('_', ' ')} (the sentence: \"{' '.join(s.split())[:200]}\")")
        return None
    if chk == "excluded_in_profile":
        prof = set(stems(_FRAME.sub(" ", facts.get("profile") or "")))
        for ph in c["excluded"]:
            hit = [s for s in ph["stems"] if s in prof]
            if hit and len(hit) == len(ph["stems"]) and not ph["qualified"]:
                return f"the team matches '{ph['words']}', customers the owner never sells to"
            tells = [s for s in ph["stems"] if s not in _WEAK] or ph["stems"]          # "betting shops": a shop is no reason to hold, betting is
            says = set(hit) & set(tells)
            if len(says) < 2 and (len(tells) > 2 or not set(says) & set(tells[:-1] or tells) - _SAYS_LITTLE_ALONE):          # ("public sector banks": "public" alone is no reason)
                continue
            if says & set(tells[:-1] or tells):
                return f"POSSIBLE: the team may match '{ph['words']}' (customers the owner never sells to)"
        return None
    if chk == "amount_over":
        if lim is None:
            return None
        amounts = [terms.num(a or b) for a, b in _MONEY.findall(terms.marked(body))]
        over = [a for a in amounts if a > float(lim)]
        return f"{over[0]:g} is above the learned threshold of {float(lim):g}" if over else None
    if chk == "active_orders_at_least":
        if lim is None or tool != "order_pilot":
            return None
        n = int((facts.get("active_by_product") or {}).get(facts.get("product_id"), 0) if named and facts.get("product_id") else facts.get("active_orders") or 0)
        sure = (c.get("places") or {"sure": True})["sure"]
        return f"{'' if sure else 'POSSIBLE: '}{n} pilot(s) already running; the learned cap is {float(lim):g}" if n >= float(lim) else None
    if chk == "orders_placed_at_least" and tool == "order_pilot" and lim is not None and not lim:
        # "no more pilots this month": words that are easily about something else, and it would stop every order, so code stops none and asks
        return f"POSSIBLE: a rule may say that no pilot starts now. The rule: \"{rule_text_said(c['rule'])[:300]}\""
    if chk == "orders_placed_at_least":
        full = full_now(c, facts) if tool == "order_pilot" else None
        maybe = full_now(c, facts, sure=True) if tool == "order_pilot" and not full else None
        if maybe:
            return f"POSSIBLE: a rule may limit how many pilots there can be, and {maybe}. The rule: \"{rule_text_said(c['rule'])[:300]}\""
        return (f"{full}: no place is left for this team. Do not order it and promise no day. Tell them plainly what the rule says comes next, and "
                f"give them to the owner (hand_to_owner). The rule: \"{rule_text_said(c['rule'])[:300]}\"") if full else None
    if chk == "team_size_over":
        if lim is None or facts.get("size") is None:
            return None
        return (f"the team has {facts['size']} people, over the learned team size limit of {float(lim):g}"
                if float(facts["size"]) > float(lim) else None)
    return None


def tier_for(c: dict, why: str) -> str:
    """A confirmed rule: the kind's tier (a POSSIBLE match only waits for the owner); unconfirmed: the owner decides."""
    if not c["confirmed"] or why.startswith("POSSIBLE"):
        return "wait_for_owner"
    return c["kind"]["on_break"]


def _whole(quote: str, room: int) -> str:
    """The rule as it was said. Too long for its room: cut after a whole sentence if one fits, and never silently: half a
    sentence said the opposite of the rule once ("We can only deliver on GitHub Actions ..." went on "or GitLab CI")."""
    if len(quote) <= room:
        return quote
    ends = [m.end() for m in re.finditer(r"[.!?;](?=\s)", quote[:room])]
    return (quote[:ends[-1]] if ends else quote[:room].rsplit(None, 1)[0]) + " [this rule goes on; the rest did not fit]"


def describe(c: dict, room: int = 420) -> str:
    """One line for an agent's context."""
    r = c["rule"]
    k = c["kind"]
    status = "confirmed" if c["confirmed"] else "UNCONFIRMED"
    corr = r.get("correction") or {}
    val = ""
    if c["limit"] is not None:
        val = f" limit {float(c['limit']):g} {c['unit'].replace('_', ' ')}" + (
            " (corrected by the owner" + (f": \"{str(corr['note'])[:160]}\"" if corr.get("note") else "") + ")" if corr else "")
    how = f"; code checks: {k['id']}" if k else ""
    how += "".join(f", and {x['kind']['id']} (limit {float(x['limit'] or 0):g})" for x in c.get("also") or [] if x["kind"])
    src = r.get("source") or {}
    when = (src.get("asked_at_days") or [0])[0]
    quote = " ".join(r.get("quotes") or [])
    if r.get("owner_note") and not corr:
        status += f" (the owner said to it: \"{str(r['owner_note'])[:160]}\")"
    return (f"- {r['id']} {status}{val and ';' + val}{how}. \"{_whole(quote, room)}\" ({src.get('role', '?')} {src.get('person_id', '?')}, "
            f"day {when:.1f})")
