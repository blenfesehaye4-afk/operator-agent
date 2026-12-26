"""What short notes of people mean where code has to act on them: the owner takes a team over, the owner's yes that says no,
the owner's no to a learned rule, and a customer's words about an order that is on its way.

Every reading here has a safe side, and what is not clear falls on it:
  takes_over      a team wrongly taken is a team nobody answers: only a plain statement counts, and any word that tells us to go
                  on cancels it (the note then goes to an agent as the owner's answer).
  says_no         the decision itself was yes; only words that plainly mean this team turn it round.
  about_the_rule  a limit wrongly dropped lets us do what was forbidden: an unclear note keeps the rule and is asked once more.
  changes_order   an order wrongly placed is worse than one more question to the owner.
"""
from __future__ import annotations

import re
import unicodedata

_ME = r"(?:i'?ll|i’ll|i will|i'?m|i’m|i am|let me)"
_DO = (r"(?:tak(?:e|ing)(?: over| care of)?|handl(?:e|ing)|deal(?:ing)?\s+with|look(?:ing)?\s+after|own(?:ing)?|call(?:ing)?|phon(?:e|ing)|"
       r"writ(?:e|ing)(?: to)?|e?-?mail(?:ing)?|contact(?:ing)?|speak(?:ing)?\s+(?:to|with)|talk(?:ing)?\s+(?:to|with)|reach(?:ing)?\s+out(?:\s+to)?|"
       r"follow(?:ing)?\s+up(?:\s+with)?|get(?:ting)?\s+in\s+touch(?:\s+with)?|(?:answer(?:ing)?|repl(?:y|ying)(?:\s+to)?)(?=(?:\s+(?:them|her|him|it|this(?:\s+(?:one|team|mail|message))?|that|[A-Z][\w&.-]*))?\s+(?:myself|personally|from\s+(?:here|now\s+on))\b))")
_WHOM = r"(?:\s+(?:them|her|him|it|this|that|this\s+(?:one|team|account|company|customer|lead)|the\s+(?:team|account|company|customer|lead)|[A-Z][\w&.-]*(?:\s+[A-Z][\w&.-]*){0,3}))?"
_NOW = r"\s+(?:over\s+)?(?:myself|personally|directly|from\s+here|from\s+you|from\s+now\s+on|now)\b"
TAKES_OVER = re.compile(rf"\b(?i:{_ME})\s+(?i:personally\s+)?(?i:{_DO}){_WHOM}(?i:{_NOW})"
                        rf"|\b(?i:{_ME})\s+(?i:personally\s+(?:tak(?:e|ing)|handl(?:e|ing)|deal(?:ing)?\s+with|look(?:ing)?\s+after)){_WHOM}"
                        rf"|\b(?i:{_ME})\s+(?i:tak(?:e|ing)\s+over){_WHOM}\s*(?:[.!,;]|$)"
                        r"|\b(?i:leave|hand)\s+(?:(?i:it|this|them|her|him|this\s+(?:one|team|account|company))|[A-Z][\w&.-]*(?:\s+[A-Z][\w&.-]*){0,3})\s+(?:(?i:over)\s+)?(?i:to|with)\s+me\b"
                        r"|\b(?i:i(?:'ve|’ve| have)\s+got\s+(?:this|it|them)\s+from\s+here)\b")
_DAYNAME = re.compile(r"\b(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)days?\b")
# he goes on speaking to us: something is still ours to do, or the takeover begins later
_GO_ON = re.compile(r"(?<!not )(?<!n't )(?<!n’t )(?<!never )\b(?:tell|offer|send|book|reply|answer|write|ask|propose|confirm|let|say)\s+(?:to\s+)?(?:them|him|her|the|it|that|with|this)\b|"
                    r"\bgo ahead\b|\bkeep\s+(?:\w+ing|on)\b|\byou\s+(?:can|may|should|keep|do|go|answer|write|handle)\b|\b(?:for now|meanwhile|in the meantime|until then|till then|next time)\b|"
                    r"\b(?:once|until|when|after|if)\b(?!\s+(?:they|he|she)\s+(?:writes?|calls?|asks?))|\bget back to you\b|\blet you know\b", re.I)
_STILL_US = re.compile(r"\b(?:do not|don'?t|don’t|never)\s+tell them\b", re.I)


def takes_over(note: str) -> bool:
    """The owner does this team from now on ("I'll take them from here myself", "I'll call them myself"). Not so when they take one
    thing on ("I'll take the call myself") or say what we should still do ("... tell them Tuesday is fine"): then there is an
    answer to act on."""
    note = note or ""
    m = TAKES_OVER.search(note)
    if not m or _DAYNAME.search(m.group(0)) or re.match(r"\s*:\s*\w|[^\w.!?\n]*(?:yes|no|ok(?:ay)?|sure|agreed|fine|offer|give|\d+)\b", note[m.end():], re.I):       # ("I'll write to them now: yes, 10% is fine": the answer; what a new sentence says is not)
        return False
    rest = note[:m.start()] + " " + note[m.end():]
    return not _GO_ON.search(rest) and not _STILL_US.search(rest)


# --- a yes whose words say no ------------------------------------------------------------------------------------------------
_END = r"\s*(?:$|[.!;,:]|\bat all\b|\bfor now\b|\bplease\b|\bthis time\b|\bany ?more\b|\bagain\b)"
_THEM = r"(?:them|him|her|it|this|(?:this|the|that)\s+(?:one|team|company|account))"
_NO_TO_THEM = re.compile(
    rf"\b(?:do not|don'?t|don’t|never)\s+(?:write|contact|e?-?mail|message|reach out|bother)(?:\s+to)?(?:\s+{_THEM})?{_END}|"
    rf"\b(?:park|skip|drop|leave)\s+{_THEM}(?:\s+(?:out|alone))?{_END}|"
    r"^\W*(?:no|nope)\b(?=\s*(?:$|[.!;,:\u2013\u2014-]|(?:they|we|he|she|it|this|that|i|not|don'?t|don\u2019t|do|never|please|sorry|thanks?|way|chance|go|leave|skip|drop|park|too|further contact)\b))(?!\W*(?:(?:it|this|that)(?:'s| is|\u2019s) (?:fine|ok|okay|good)|go ahead|problem|objections?|worries|issues?|concerns?|doubts?|rush|harm|brainer|need|reason|further|longer|more|discounts?|exceptions?|changes?|comments?|questions?|(?:e-?)?mails? on|messages? on|calls?|matter|promises?|claims?|prices?|idea|time)\b)|"
    r"^\W*(?:not now|not this one|not them)\b|^\W*pass\b(?!\W*(?:[\w']+ ){1,4}(?:on|along|to)\b)|^\W*(?:wait|hold off)\b|\bnot (?:worth it|interested)\b|\b(?:they(?:'re|\u2019re| are)?|it(?:'s|\u2019s| is)?|that(?:'s|\u2019s| is)?|far|much|just)\s+(?:far |much |just )?too small\b|^\W*too small\b|"
    r"\b(?:they(?:'re|\u2019re| are)|it(?:'s|\u2019s| is)|this is|that(?:'s|\u2019s| is)) (?:a |an |our |one of our )?(?:\w+ )?competitors?\b|^\W*(?:a )?competitor\b|"
    rf"\bno (?:outreach|contact|mails?|messages?)(?:\s+to\s+{_THEM})?{_END}|\b(?:bad|poor|wrong) fit\b", re.I)
_UNFIT = re.compile(r"(?<!not )(?<!say )(?<!n't )(?<!n’t )\b(?:unfit|not (?:a )?(?:good )?fit)\b", re.I)
_YES = re.compile(r"\bgo ahead\b|(?<!not )(?<!n't )(?<!n\u2019t )(?<!never )\b(?:write to|ask) (?:them|the|their|her|him)\b|\bjust write\b|\bcould work\b|\bgive it a try\b|: ask\b|\bwrite\.", re.I)
_IF = re.compile(r"\b(?:if|when|unless|should)\b[^.!?;]*$", re.I)


def says_no(note: str) -> bool:
    """The owner's yes to "may we write to this team?" whose own words say no ("approved: park them")."""
    note = note or ""
    m = _NO_TO_THEM.search(note) or _UNFIT.search(note)
    return bool(m) and not _IF.search(note[:m.start()]) and not _YES.search(note[:m.start()] + " ; " + note[m.end():])


# --- the owner's no to a learned rule ------------------------------------------------------------------------------------------
_ELSEWHERE = re.compile(r"\b(?:ask|check with|talk to|go to|speak to|contact)\s+(?!me\b|us\b|them\b)(?:the\s+)?\w+|\b(?:not|no longer|isn'?t|isn’t)\s+my\s+(?:\w+\s+)?(?:area|call|decision|department|job|topic|thing)\b|"
                        r"\bbelongs? to\b|\bwrong (?:queue|person|address|desk)\b|\bnot the right person\b|\b(?:can'?t|can’t|cannot|won'?t) (?:decide|say|tell|judge)\b|\bnot sure\b|\bask me\b|"
                        r"\btoo vague\b|\bwhat are you asking\b|\bunclear\b|\b(?:should|must) (?:say|read|be)\b|\bno time\b|\bdon'?t know\b|\bdecides? (?:this|that)\b", re.I)
_ENDS = re.compile(r"\b(?:not (?:a|any|our|one of (?:our|my|the)|the) rules?|no such (?:a )?rule|we have no|wrong|incorrect|false|nonsense|mistaken|not true|not correct|not right|outdated|old rule|no longer|any ?more|not confirmed|"
                   r"(?:drop|ignore|remove|delete|scrap|disregard|forget|strike|lift|cancel)(?:\s+(?:it|(?:this|that|the)(?:\s+(?:\w+\s+)?(?:rules?|limits?|caps?|polic\w+|requirements?|restrictions?|one)\b|\W*$))\b|\W*$)|disregard|never (?:said|heard|agreed)|(?:don'?t|don’t|do not) agree|"
                   r"(?:doesn'?t|doesn’t|does not) apply|not (?:our |company |a )?policy|personal preference|stopped doing|used to|was only|only for|"
                   r"(?:is|are) (?:fine|ok|okay|allowed)|you (?:can|may)|go ahead)\b|^\W*no\b\W+(?:we|they|you) (?:do|can|may|always|often|sometimes)\b(?!\s+not)", re.I)
RAN_OUT = "the question ran out of time without an answer"           # (the queue's own word, not the owner's)
_BARE_NO = re.compile(r"^\W*(?:no|nope|reject(?:ed)?|refused?|declined?|denied|not approved)?\W*$", re.I)



def about_the_rule(rule: str, note: str) -> str:
    """What the owner's no does to a rule: 'ends' (a plain no, or words about the rule itself), 'elsewhere' (it sends us to
    somebody else or says that they cannot decide: the rule stays as the person responsible said it) or 'unclear'."""
    if _BARE_NO.match(note or ""):
        return "ends"
    if _ELSEWHERE.search(note) or RAN_OUT in note:
        return "elsewhere"
    return "ends" if _ENDS.search(note) else "unclear"             # (a shared word is no answer: "I am in a notice-period meeting")


_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30}
_FIGURE = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?|" + "|".join(_NUM) + r")(?![\w])\s*(%|percent|(?:working |business |calendar )?(?:days?|weeks?|months?|hours?)|usd|dollars|euros?|eur|pilots?|people|pages?|mails?|calls?)?", re.I)


def _figures(text: str) -> list[tuple[float, str]]:
    return [(float(_NUM.get(n.lower(), 0) or n.replace(",", ".")), (u or "").lower()) for n, u in _FIGURE.findall(text or "")]


_SCRAPPED = re.compile(r"\b(?:drop|ignore|remove|delete|scrap\w*|disregard|forget|strike|lift(?:ed)?|cancel\w*|abolish\w*|get rid of|used to|no such (?:a )?rule|not (?:a|any|our|one of (?:our|my|the)) rules?|stopped doing|no longer (?:a rule|applies|holds))\b", re.I)


def unit_in(rule: str) -> str:
    """The unit of the rule's number, when it has only one."""
    units = {u for _, u in _figures(rule) if u}
    return units.pop() if len(units) == 1 else ""


_ONLY_SOME = r"[^.!?;\n]{0,30}?\b(?:for|only|if|when|unless|except|with)\b(?!\s+(?:now|everybody|everyone|all|any|every|each|good|the future|notice|pilots?|a pilot|us)\b)"


def with_condition(note: str) -> bool:
    """The owner's yes says more than yes: "Yes, but make it 2 weeks for big teams.", "Fine, only in the EU"."""
    return bool(re.search(r"\b(?:for|only|if|when|unless|except|but|with)\b", note or "", re.I))


def corrected_number(rule: str, value, note: str) -> tuple[float, str] | None:
    """(number, unit) when the owner's note puts another number in the place of the rule's: "It is 10 working days, not 5".
    A note that takes the rule away corrects nothing ("Drop this. It used to be 10, not 5")."""
    if _SCRAPPED.search(note or ""):
        return None
    had = {n for n, _ in _figures(rule)} | ({float(value)} if value is not None else set())
    said = [x for x in _figures(note) if x[0] not in had]
    if not had or len({n for n, _ in said}) != 1:
        return None
    n, unit = next((x for x in said if x[1]), said[0])
    units = {u.split()[-1].rstrip("s") for _, u in _figures(rule) if u}
    kind = lambda u: "time" if u in ("day", "week", "month", "hour") else u  # noqa: E731
    if unit and units and kind(unit.split()[-1].rstrip("s")) not in {kind(u) for u in units}:
        return None                                          # "3 people asked me that"
    says = "|".join([re.escape(f"{n:g}"), *(w for w, v in _NUM.items() if v == n)])
    if re.search(rf"\b(?:{says})\b{_ONLY_SOME}", note, re.I):       # "make it 2 weeks for big teams": not everybody's number
        return None
    old = re.search(r"\b(?:not|instead of|rather than|no longer)\s+(?:\w+\s+)?(\d+(?:[.,]\d+)?|" + "|".join(_NUM) + r")\b", note, re.I)
    if (old and _figures(old.group(1)) and _figures(old.group(1))[0][0] in had) or re.search(
            rf"\b(?:it'?s|it is|it\u2019s|make (?:it|that)|should be|must be|has to be|needs? to be|change (?:it |that |this )?(?:from \w+ )?to|correct(?:ion)?(?: number)? is)\s+(?:now |really |actually |only |at least |at most |more like )?(?:{says})\b", note, re.I):
        return n, unit
    # a no that gives another number ("No, 10.", "5 is wrong, we need two weeks"); a yes that tells a story does not ("we managed 3 days once")
    if re.match(r"\W*(?:no|nope|wrong|incorrect|not (?:right|correct|true))\b", note, re.I) or re.search(r"\bis (?:wrong|incorrect|not (?:right|correct|true))\b", note, re.I):
        return (n, unit) if re.search(rf"(?:^\W*\w+\W+(?:(?:actually|really|rather|it'?s|it is|more like|make it|at least|at most)\W+){{0,2}}|\b(?:we (?:need|have|say|ask for|want)|rather|at least|at most)\s+)(?:{says})\b", note, re.I) else None
    return None


# --- a customer's words about an order the owner has said yes to ------------------------------------------------------------------
_NOT = r"(?:can'?t|can\u2019t|cannot|(?:should|must|would|could|will)(?: not|n'?t|n\u2019t)|do not|don'?t|don\u2019t|never|not|no|please no|without|skip|avoid)"
_TELLS = r"(?:mention\w*|say\w*|includ\w*|promis\w*|nam(?:e|ing)|quot(?:e|ing)|refer\w*(?: to)?|commit\w*(?: to)?|giv(?:e|ing)|stat(?:e|ing)|offer\w*|talk\w*(?: about)?|tell\w*(?: them)?|us(?:e|ing)|writ(?:e|ing))"
_OUT = re.compile(rf"\b{_NOT} {_TELLS} (?P<a>[^.;!?\n]+)|\bwithout (?P<b>[^.;!?\n]+)|\b(?:leave|take|cut) (?!care\b)(?P<c>[^.;!?\n]{{1,60}}?) (?:out|away)\b|\b(?:leave|take|cut) out (?P<d>[^.;!?\n]+)|, not (?P<f>[^.;!?\n]+)|\bno (?!problems?\b|need\b|issues?\b|objections?\b|worries\b|changes?\b|comments?\b|further\b|doubt\b)(?P<g>[^.,;!?\n]{{1,40}})|"
                  r"\b(?:remov(?:e|ing)|delet(?:e|ing)|strik(?:e|ing)|drop(?:ping)?|cut(?:ting)?|skip(?:ping)?) (?P<e>[^.;!?\n]+)", re.I)
_SWAP = re.compile(r"\b(?:change|replace|swap|correct|turn|lower|raise|increase|reduce|set|move) (?P<a>[^.;!?\n]{1,80}?) (?:to|with|by|for|into) \S|\b(?:say|write|put) (?P<b>[^.;!?\n]{1,60}?) instead\b(?! of)|\binstead of (?P<c>[^.;!?\n]+)", re.I)
_REWRITE = re.compile(r"\b(?:shorten|soften|rephrase|reword|rewrite)\b|\btone (?:\w+ )?down\b|\bwith (?:one|a|this|these|two|small|minor|some) (?:\w+ )?(?:changes?|corrections?|edits?)\b|\b(?:make|keep) it (?:shorter|softer|friendlier|simpler|warmer|less|more|clearer)\b", re.I)
_PUT_IN = re.compile(r"\b(?:add|also mention|mention|include|also say) (?P<a>(?:that |a |one |the |our |how |what |when )[^.;!?\n]+)", re.I)
_PART = re.compile(r"\b(?:sentence|paragraph|line|bit|ending|signature|subject|greeting|bullet|(?:first|last|second|third) (?:part|one|point))s?\b", re.I)
_NO_NEED = re.compile(r"\b(?:no need|not necessary|needn'?t|don'?t have|nothing) to\b[^.;!?\n]*|\b(?:glad|good|nice|happy|thanks?(?: you)?|like|love)\b[^.;!?\n]*\b(?:do not|don'?t|don\u2019t|didn'?t|did not|without|not)\b[^.;!?\n]*", re.I)
_ANOTHER_DAY = re.compile(r"\b(?:next time|in (?:the )?future|from now on|after this|later on|the next (?:one|mail))\b", re.I)
_KINDS = ((re.compile(r"\b(?:dates?|days?|deadlines?|weekdays?|timelines?)\b", re.I), re.compile(r"\b(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day|january|february|march|april|june|july|august|september|october|november|december|"
                                                                                       r"tomorrow|today|(?:next|this) week|\d{1,2}(?:st|nd|rd|th)|in \d+ (?:days|weeks))\b", re.I)),
          (re.compile(r"\b(?:prices?|amounts?|costs?|figures?|money)\b", re.I), re.compile(r"[$\u20ac\u00a3]\s?\d|\b(?:usd|eur|gbp|chf)\b|\bprices?\b", re.I)),
          (re.compile(r"\bdiscounts?\b", re.I), re.compile(r"\bdiscounts?\b|\d ?%|percent", re.I)))
_LITTLE = set("the a an that this these those it its them their they you your our us we i my me at all any anything about and or of in on for to from with please yet now then so as is are be will would can one "
              "send ok okay fine just only again here there other others more much very too also when if not no".split())


_ANY_OTHER = re.compile(r"\bany (?:other|another|further|additional|extra|lower|higher|bigger|more)\b|\bthan\b", re.I)


def _stands_in(thing: str, body: str) -> bool:
    if _PART.search(thing):
        return True
    if _ANY_OTHER.search(thing):                  # "do not quote any other price": a rule about what is not there
        return False
    stem = lambda w: w[:-1] if len(w) > 4 and w.endswith("s") else w          # noqa: E731
    left = lambda t: {stem(w) for w in [w for w in re.findall(r"[^\W_]{3,}|\d+", t.lower()) if w not in _LITTLE][:6]}      # noqa: E731
    here = {stem(w) for w in re.findall(r"[^\W_]{3,}|\d+", body.lower())}
    for k, there in _KINDS:
        if k.search(thing):                       # "the date": any date. "a delivery date": only where the mail is about delivery too
            other = left(k.sub(" ", thing))
            return bool(there.search(body)) and (not other or bool(other & here)) or bool(other) and other <= here
    return bool(left(thing) & here)


_OTHER_TIME = re.compile(r"\b(?:another|a different|some other|(?:a|the) (?:later|earlier)) (?:time|day|slot|date|hour|week)\b|\b(?:move|change|shift|push|reschedule|postpone) (?:it|this|that|(?:the|this|that) (?:call|time|slot|meeting|booking|day))\b|"
                         r"\b(?:day|\d{1,2}(?::\d\d)?|am|pm|(?:mon|tues|wednes|thurs|fri|satur|sun)day|tomorrow|morning|afternoon)\b[^.;!?\n]{0,20}\binstead\b|\binstead\b[^.;!?\n]{0,40}\b(?:day|\d{1,2}:\d\d|(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b", re.I)


def wants_another_time(note: str) -> bool:
    """The owner's yes to a call names another time for it ("Yes, but please book Thursday 10:00 instead"). A case that has not come ("if they ask for another
    time, ...") and a no to a change are not that."""
    return any(_OTHER_TIME.search(s) and not re.search(r"\b(?:if|unless|in case|when(?:ever)?|should (?:they|he|she)|do not|don['\u2019]?t|never|no need|without)\b", s, re.I)
               for s in re.split(r"(?<=[.;!?])\s+|\n+", note or ""))


def wants_another_text(note: str, body: str) -> bool:
    """The owner's yes to a mail asks for other words in it ("OK, but do not mention the Tuesday date"): only when what they strike out stands
    in the mail, or what they want in it does not. A rule for the future or a friendly word is no change, and the mail goes out."""
    for s in re.split(r"(?<=[.;!?])\s+|\n+", _NO_NEED.sub(" ", note or "")):
        if _ANOTHER_DAY.search(s):
            continue
        named = lambda m: next((g for g in m.groups() if g), "")               # noqa: E731
        if _REWRITE.search(s) or any(_stands_in(named(m), body) for pat in (_OUT, _SWAP) for m in pat.finditer(s)):
            return True
        put = None if _OUT.search(s) else _PUT_IN.search(s)
        if put and (_PART.search(put["a"]) or not _stands_in(put["a"], body)):
            return True
    return False


_NO_ANSWER = re.compile(r"\b(?:duplicate|n/a|not applicable|already (?:answered|done|handled|told|sorted|settled|dealt)|ignore this|wrong (?:item|queue|person))\b|\bnot (?:my|our) (?:area|department|job|topic|call|decision)\b|"
                        r"^\W*(?:please )?(?:ask|check with|talk to|speak to) (?!them\b|him\b|her\b|the (?:customer|client|team|prospect)\b)", re.I)
_PUTS_OFF = re.compile(r"\b(?:never ?mind|no idea|not sure|(?:don'?t|don\u2019t|do not) know|not (?:now|needed|necessary|relevant)|no (?:need|longer needed)|leave (?:it|this|them)(?! (?:at|as)\b))\b", re.I)
_A_FACT = re.compile(r"\d|\b(?:january|february|march|april|june|july|august|september|october|november|december)\b", re.I)


def answers_the_question(note: str) -> bool:
    """A no with words of its own that a customer can be told something from ("No, the earliest start is 15 March."). Words about the item itself
    ("Duplicate, already answered.") are for nobody but the owner."""
    if bare_no(note) or _NO_ANSWER.search(note or ""):
        return False
    rest = _PUTS_OFF.sub(" ", note or "")                    # "No need, the pilot includes it." says something; "No need." does not
    return len(re.findall(r"\w+", rest)) >= (3 if rest == note else 4) or bool(_A_FACT.search(rest))


_WRITE_NOT = re.compile(r"\b(?:do not|don'?t|don\u2019t|never|must not|may not|cannot|can'?t|can\u2019t|not to|no one|nobody|not) (?:be |to )?(?:\w+ )?(?:writ\w+|contact(?:ed)?|e?-?mail(?:ed)?|messaged?|reach(?:ed)?|approach(?:ed)?)\b(?! (?:them |him |her )?yet\b)|"
                        r"\bwithout (?:\w+ )?(?:permission|consent|opt-?in)\b|\bleave (?:them|everybody|these people) (?:alone|out)\b|\b(?:stop|hold off)\b", re.I)
_WRITE = re.compile(r"\b(?:write|mail|e-?mail|contact|reach out|send)\b(?: to)?(?: (?:them|everybody|everyone|all|these|those|him|her))?|\bgo ahead\b|\b(?:is|are) (?:allowed|fine|ok|okay)\b|\b(?:nobody|no one|we) (?:has|have|had)(?:n'?t| not|n\u2019t)? (?:contacted|written|asked|been in touch)\b|"
                    r"\bnot (?:been )?(?:contacted|written to|asked) (?:them )?yet\b", re.I)


def may_we_write(decision: str, note: str) -> bool | None:
    """The owner's answer to "the record says no permission: may the agents write to them?". Their words come before the button; None: neither."""
    note = re.sub(r"\b(?:nobody|no one) (?:has|had) (?:contacted|written|asked)\b", "not contacted yet", note or "", flags=re.I)
    no, yes = bool(_WRITE_NOT.search(note)), bool(_WRITE.search(_WRITE_NOT.sub(" ", note)))
    if decision in ("approved", "edited"):                    # "Yes, go ahead. But do not contact anyone who asked us to stop." is a yes; when only
        return None if no and not yes else True               # the no is there, nothing changes
    if yes and not no:                                        # "That only means that nobody has contacted them yet. Please write to them."
        return True
    return False if no or decision == "rejected" else None


def bare_no(note: str) -> bool:
    return bool(_BARE_NO.match(note or ""))


CHANGES_AN_ORDER = re.compile(r"\b(?:wait|hold|stop|cancel\w*|not yet|pause\w*|instead|chang\w+|postpon\w+|delay\w*|later|don'?t|don’t|do not|"
                              r"no longer|rather|please (?:also )?(?:use|make|add|include|put|leave|remove|take (?:out|off)|swap|replace|keep|start|send it|deliver|bring|skip)|before (?:you|we)|on second thought|reconsider\w*|withdraw\w*|second thoughts?)\b", re.I)
_NO_CHANGE = re.compile(r"\b(?:(?:don'?t|don\u2019t|do not|let'?s not|never) (?:\w+ )?(?:stop|delay|pause|postpone|cancel|hold (?:back|off|up))\b|stop (?:by|in|over)\b|wait(?:ing)? for (?:your|the|further|more|any|you to send (?:the|your)) (?:\w+ ){0,2}?(?:update|news|note|answers?|reply|message|word|confirmation|kick-?off|invite|invoice|details?|instructions?|next steps?)\b(?! (?:from|of|by|on|with) (?:our|my|his|her|their|the)\b)|chang\w+[- ](?:management|requests?|logs?|control|tracking|process\w*|records?|history|polic\w+)|(?:when|if|once|until|as soon as|whenever) (?:that|this|it|anything|something|the status) changes|"
                        r"(?:order|pilot|it|this|that|work|kick-?off|invite)(?: \w+){0,3} not yet (?:been )?(?:placed|ordered|confirmed|started|sent|received|begun)|not yet (?:been )?(?:placed|ordered)|(?:can|could|will|'ll|\u2019ll|happy to) wait (?:for|until) (?:that|your|the|this|you) (?![\w-]+(?: [\w-]+)? (?:from|of|by) (?:our|my|his|her|their|the)\b)"
                        r"(?:update|news|note|answers?|reply|approval|go-?ahead|message|word|confirmation|kick-?off|invite|invoice|start\w*|order|write|hear)|wait to hear (?:back )?(?:from (?:you|your (?:side|team|owner))|(?:what|when|once) (?:you|your|the owner))\b|hold(?= (?:[$\u20ac\u00a3\d]|usd|eur|gbp|purchas\w* auth|(?:the |a |our )?budget of|signing auth|authority|the purs))|"
                        r"(?:no need to|need(?: not|n'?t|n\u2019t)(?: to)?|(?:don'?t|don\u2019t|do not)(?: need to| have to)?|without) (?:wait|hesitat)\w*(?: for (?:the|our|your|any|this|that) \w+)?|can(?:no|'|’)?t wait|cannot wait|"
                        # (a thing that waits somewhere: "can the coach simply wait until 19:00?"; not the pilot, the order, the start)
                        r"(?:can|could|will|would|does|should|must|has) (?:the|your|our|one|a) (?!(?:\w+ )?(?:pilot|order|start|work|project|purchase|kick-?off|trial|contract|deal|team|decision|payment|invoice|rest|whole)\b)\w+(?: \w+)?(?: to)?(?: simply| just| also| please)? wait(?= (?:and (?!see\b|talk|decide)\w+|at|outside|there|nearby|by|in the|with us|for us|for (?:the|our) (?:guests?|people|passengers|group|party|visitors))\b)|no changes?|"
                        r"nothing (?:has )?changed?|(?:each|every|the|all|our|these|those|of|per|\d+|accepted|"
                        r"one|two|three|four|five|six|seven|eight|nine|ten|small|first) changes?|(?:don'?t|don’t|do not) (?:need|have|worry|mind))\b", re.I)


_THANKS = re.compile(r"\W*(?:(?:hi|hello|dear|hey)\b[^,!.\n]{0,30}[,!.]?|(?:many |ok(?:ay)?,? |great,? )?(?:thanks|thank you)\b[^.!?\n]{0,60}|(?:well )?noted\b[^.!?\n]{0,30}|(?:i|we) (?:have |'ve )?(?:received|got|seen) (?:it|this|your \w+)|"
                     r"(?:kind|best|warm)? ?regards|cheers|best|(?:i|we)(?:'ll| will) (?:read|look at|think about|discuss|get back)\b[^.!?\n]{0,60}|[A-Z][\w'.-]*(?: [A-Z][\w'.-]*){0,2})\W*", re.I)


def only_thanks(text: str) -> bool:
    """A mail that only says that ours has arrived ("Thanks for the update."): it agrees to nothing."""
    parts = [x for x in re.split(r"(?<=[.!?])\s+|\n+", own_words(text)) if re.search(r"\w", x)]
    return bool(parts) and not re.search(r"\b(?:yes|go ahead|agree\w*|confirm\w*|order|book|fine|deal|no need|not|never|stop|cancel\w*|don['\u2019]t|won['\u2019]t|can['\u2019]t)\b", own_words(text), re.I) and all(_THANKS.fullmatch(x) for x in parts) and bool(re.search(r"\b(?:thank|noted|received|got|seen|read|look|think|discuss|get back)", text, re.I))


_NODS = set("ok okay perfect great good fine sure thanks thank you many speak talk see then soon till until noted understood will do cheers agreed sounds that that's this is it for the a very much all best wonderful excellent "
            "alright right appreciated hear from and to we i we'll i'll works work me us kind regards".split())


_JOB = r"(?:work|jobs?|pilot|trial|kick-?off|orders?|bookings?|visits?|installation|deliver(?:y|ies)|repairs?|project|service|kit|goods)"
# a part of the letter that speaks of letters, not of the work: a no in it takes nothing away from the order
_LETTERS = re.compile(r"\b(?:writ\w+|spam\w*|letters?|e-?mail\w*|mail(?:s|ing|ed)?|messag\w*|contact\w*|phon\w+|call(?:s|ing)? me|chas\w+|bother\w*|updates?|newsletters?|unsubscri\w*|(?:mailing )?list|leave (?:me|us) alone|in touch)\b", re.I)
_NOT_US = re.compile(r"\b(?:an ?other|others?|different|someone|somebody|elsewhere|ourselves|myself|themselves|in-house|competit\w+|new supplier|without you|delete|erase|instead of you)\b", re.I)
_A_NO = re.compile(r"\b(?:not|never|no longer|cannot|cancel\w*|scrap\w*|forget|drop\w*|hold(?:ing)? off|on hold|unable|refus\w+|decided against|call(?:ed|ing)? (?:it |this |everything )?off|stop\w*|withdr\w+|changed (?:my|our) minds?|too (?:late|expensive))\b|n['\u2019]t\b", re.I)
_NO_TO_A_NO = re.compile(rf"\b{_JOB}\s+(?:(?:is|was|has|have|are|were)(?:n['\u2019]t|\s+(?:not|never))|isnt)\s+(?:been\s+)?(?:cancell?ed|called off|off|over|stopped|dropped|scrapped|on hold)\b|"
                       rf"(?:\b(?:not|never)\b|n['\u2019]t\b)(?: (?:want|wish|mean|asking?|going))?(?: (?:you )?to)? (?:cancel\w*|stop\w*|drop\w*|scrap\w*|hold(?:ing)? off(?: on)?|call(?:ing)? off) (?:\w+ ){{0,2}}?{_JOB}\b|"
                       rf"(?:\b(?:not|never)\b|n['\u2019]t\b)\s+(?:want|wish|like)\s+(?:the|our|my|this|that|your)\s+(?:\w+\s+)?{_JOB}\s+(?:to be\s+)?(?:delayed|postponed|moved|cancell?ed|stopped|dropped|late|to (?:slip|stop|wait|end))\b", re.I)
_DO_IT = re.compile(rf"^(?:(?:yes|no|and|but|so|please|just|then|now|still|instead|by all means|by us|let['\u2019]?s|you can|you may|you should|let (?:him|her|them|your (?:team|people|men)))\W+)*(?:(?:still|just|please)\s+)*"
                    rf"(?:come\b(?! back to (?:me|us))|(?:get on|carry on|crack on|go on)\b|go ahead\b|proceed\b|(?:finish|start|begin|do|get|take|complete|deliver|ship|fit|install|keep|bring|send|invoice|book|place)\s+(?:\w+\s+){{0,3}}?(?:it|{_JOB})\b|"
                    rf"invoice (?:us|me)\b|(?:start|begin|kick off)\W*$|(?:start|begin|kick off)\s+(?:on |next |this |tomorrow|today|from |as soon|as early|whenever|right away|at (?:nine|ten|\d))|get your (?:team|people|men|crew|\w+ers?) (?:here|over|round|started|on site)\b|get the \w+ done\b|do (?:the|our|my) (?!same|right|maths?|rest|opposite)\w+|(?:fit|wash|install|repair|bring|deliver|tune|clean|fix)\s+(?:the|our|my)\b)", re.I)
_STANDS = re.compile(rf"\b(?:i|we)\s+(?:do\s+|will\s+|both\s+|can\s+)?(?:accept|(?:['\u2019]ll |will )pay)\s+(?:the|your|this)?\s*(?:\w+\s+)?(?:price|offer|quote|terms|proposal|(?:usd\s+)?[$\u20ac\u00a3]?\s?\d[\d,.]*)|\b(?:i|we)(?:['\u2019]ll| will) pay\s+(?:the\s+)?(?:new\s+)?(?:price|[$\u20ac\u00a3]?\s?\d)|"
                     rf"\b(?:yes|signature|{_JOB})\s+(?:still\s+)?(?:stands?|stays?|holds?|is (?:still )?(?:on|valid|good))\b|\b(?:i|we)(?:['\u2019](?:d|ll))?\s+(?:(?:still|do|definitely|really|just|only|both)\s+)*(?:want|need|expect)\s+(?:to (?:go (?:ahead|forward)|proceed|buy|have)\s+(?:\w+\s+)?)?"
                     rf"(?:it|this|(?:the|this|that|our|my|your)\s+(?:\w+\s+)?{_JOB}|you to (?:come|do|start|finish|go ahead)|what we (?:ordered|agreed|signed))\b|\b(?:we|i)(?:\s+(?:are|am)|['\u2019](?:re|m))\s+(?:(?:still|definitely|certainly|absolutely|all|both|really)\s+)*going (?:ahead|forward)\b|"
                     rf"\bwill let you in\b|\ball set to (?:begin|start)\b|\bsee you on\b|\bexpect (?:you|your (?:team|people|men|crew)) (?:here |back )?(?:on|at|tomorrow|today|next|this|from|by)\b|\bwe(?:['\u2019]re| are)? keep(?:ing)? (?:the|our|my) (?:\w+ )?{_JOB}\b", re.I)


# "we no longer want the pilot you emailed about": this no is about the work, although a word for letters stands beside it
_NO_WORK = re.compile(rf"(?:\b(?:no longer|not|never|neither)\b|n['\u2019]t\b)\s+(?:(?:really|even|actually|to|be|going)\s+){{0,2}}(?:want|need|wish|like|interested|order|buy|take|go(?:ing)? ahead|proceed|start|do|have|keep)\w*"
                      rf"(?:\s+(?!(?:writ|spam|letter|e-?mail|mail|messag|contact|updat|news|call)\w*)\w+){{0,4}}?\s+{_JOB}\b(?!\s+to (?:start|begin|be)\b)", re.I)


# "the pilot you emailed about is off", "it is all off": the end of the work, whatever else stands beside it
_IS_OFF = re.compile(rf"\b(?:{_JOB}|deal|contract|agreement)\b(?!\s+with\s+(?-i:[A-Z]))(?:\s+(?!but\b|and\b)[\w'\u2019-]+){{0,6}}?\s+(?:is|are|was|has been|have been)\s+(?:now\s+|all\s+|also\s+)?(?:off\b(?! to\b| the ground)|over\b(?=\s*(?:[.,;:!?)]|$|now\b|for (?:us|me|now|good)\b|with\b|and\b|before\b))|dead\b|cancell?ed|called off|withdrawn|no longer (?:on|needed|wanted|happening)|not (?:on|happening|going ahead|needed|wanted|going to happen)(?! without))|"
                     r"\b(?:it|that|this|everything|the whole thing|all of it)(?:['\u2019]s| is)\s+(?:now\s+|all\s+)?(?:off\b(?! to\b)|cancell?ed|called off|over\b(?! to\b))", re.I)
_ELSEWHERE_NOW = re.compile(rf"\b(?:take|taking|took|give|giving|gave|move|moving|moved|hand|handing|handed)\s+(?:the|our|this|that|my|all(?: the)?)\s+(?:\w+\s+)?(?:work|jobs?|pilot|trial|orders?|project|business|contract)\s+(?:over\s+)?to\s+(?!you\b|your\b|the (?:\d|workshop|office|board|team|owner|bank|yard|(?:start|end|week|month|first|second|third|last|next|following)\b)|our\b|my\b|(?:mon|tues|wednes|thurs|fri|satur|sun)day|(?:next|this|another|a (?:later|new|different|earlier))\b|\d|(?:january|february|march|april|may|june|july|august|september|october|november|december|hold|start|begin|one|two|three)\b)\w+\b(?!\s+(?:so (?:that )?(?:he|she|they)|to (?:sign|approve|review|check|pay|process|confirm)|for (?:his|her|their|approval|signature|review|payment|sign)|who|in (?:accounts?|finance|purchasing|procurement)|\w+,? (?:my|our) )|,\s*(?:my|our|who)\b)|"
                            r"\b(?:go(?:ing)?|went|gone|sign(?:ed|ing)?|proceed(?:ing)?) (?:ahead )?(?:with|for) (?:an ?other|someone else|somebody else|a (?:different|competing|local|cheaper|closer) \w+|a competitor|one of your competitors)\b|(?<!do )(?<!n['\u2019]t )(?<!happen )(?<!start )(?<!manage )\bwithout (?:you|your (?:firm|company|team|help))\b|"
                            r"\b(?:tak(?:e|ing|en)|took|mov(?:e|ing|ed)) our business elsewhere\b|\b(?:do|doing|did|keep|handle|build|bring|run)\s+(?:it|this|that|everything|(?:the|our|this|all(?: the)?)\s+(?:\w+\s+)?(?:work|job|project|pilot|service))\s+in[- ]house\b(?![^.;]*\b(?:until|first|today|currently|at the moment|so far|then)\b)|\b(?:found|choosing|choose|picking|hiring|chose|chosen|picked|hired|signed with|went with|gone with|going with)\s+(?:(?:an ?other|a different)\s+(?:\w+\s+)?(?:vendors?|suppliers?|compan(?:y|ies)|firms?|providers?|partners?|agenc(?:y|ies)|tools?|products?|offers?|solutions?|systems?|services?|options?|ones?|outfits?|shops?|contractors?|consultants?)|(?:an ?other|a different)(?=\s*(?:[.,;!]|$))|someone else|somebody else|a (?:local|cheaper|closer))\b", re.I)


_REFUND = re.compile(r"\brefund (?:us|me|the|our|my|it|this|that)\b|\b(?:want|need|expect|demand|request|would like|like)\w*\s+(?:\w+\s+){0,3}(?:refund|money back)\b(?! (?:policy|clause|terms|conditions?|guarantee))", re.I)


def turns_away(text: str) -> bool:
    """Do they take the work back, or give it to somebody else? ("We will take the work to Hartwell, they are closer": no word of stopping in it.)"""
    return any(_REFUND.search(s) or _IS_OFF.search(s) or _ELSEWHERE_NOW.search(s) or _NO_WORK.search(s) and not _NO_TO_A_NO.search(s) or _TAKEN_BACK.search(s) and not _LETTERS.search(s) for s in re.split(r"(?<=[.!?;])\s+|\n+", own_words(text)) if not s.rstrip().endswith("?"))


# a yes that points away from us or takes something back: "keep your pilot", "I want the pilot refunded", "place the order with Hartwell"
_TAKEN_BACK = re.compile(rf"\b(?:refund\w*|void|sue|(?:order|pilot|yes|deal|work|job|contract|signature) (?:is |are )?gone|reversed|undone|over with|over my dead body|to an end|(?<!do )(?<!happen )(?<!start )(?<!manage )without (?:you|your)|keep your|get your (?:money|kit|things|stuff|tools|people|men|crew|team) (?:back|out|away|off))\b|\b(?:place|give|send|take|put)\w*\s+(?!(?:\w+\s+){{0,3}}?(?:kit|goods|deliver\w*|service)\s+(?:over\s+)?to\b)(?:\w+\s+){{0,3}}?{_JOB}\s+(?:with|to|over to)\s+(?-i:[A-Z])\w+\b(?!\s+(?:so (?:that )?(?:he|she|they)|to (?:sign|approve|review|check|pay|process|confirm)|for (?:his|her|their|approval|signature|review|payment|sign)|who|in (?:accounts?|finance|purchasing|procurement))\b|,\s*(?:my|our|who)\b)|"
                         r"\bno (?:use|need|interest) (?:for|of|in)\b", re.I)
_NOT_THE_WORK = re.compile(r"\b(?:yourself|take (?:it|this|that) (?:to|up with|from)|remove me|nothing|holidays?|other customers|looking for|finding|only when|only if|back|hell|away)\b|^\W*come on\W*$", re.I)


def wants_the_work(text: str) -> bool:
    """"Stop writing to me and come and wash the boat": no more letters, and the order stands. Read part by part: a no to the letters is no no to the work ("stop mailing me
    about the pilot, we still want it"), any no to the work ends it, and work that somebody else does ("we go ahead with another supplier") is not ours."""
    yes = False
    text = re.sub(r"\b(?:have|has|had|are|is)(?: not|n['\u2019]t) (?:gone anywhere|going anywhere)\b", "are still here", text or "", flags=re.I)
    for s in re.split(r"(?<=[.!?;:])\s+|\s*[,\u2013\u2014]\s*|\s+-+\s+|\n+|\s+(?:and|but|so|because)\s+", text or ""):
        s = re.sub(r"^(?:(?:we|i)\s+)?(?:can(?:'t|\u2019t|not| hardly)|could(?:n't|n\u2019t| not| hardly)) wait to\b", "please", s.strip(), flags=re.I)
        if re.search(r"\b(?:delete|erase|remove)\s+(?:all\s+)?(?:my|our|the)\s+(?:\w+\s+)?(?:details|data|records?|information|name)\b", s, re.I):
            return False
        if _NO_TO_A_NO.search(s):
            yes = True
        elif _IS_OFF.search(s) or _ELSEWHERE_NOW.search(s):
            return False
        elif _NO_WORK.search(s) or _TAKEN_BACK.search(s) and not _LETTERS.search(s):
            return False
        elif _NOT_THE_WORK.search(s) and not _A_NO.search(s):
            continue
        elif _A_NO.search(s):
            if not _LETTERS.search(s) or re.search(r"\b(?:cancel\w*|scrap\w*|call(?:ed|ing)? off|withdr\w+)\b", s, re.I):
                return False
        elif not s.endswith("?") and not _NOT_US.search(s) and (_DO_IT.search(s) or _STANDS.search(s)):
            yes = True
        elif _NOT_US.search(s) and re.search(rf"\b(?:go(?:ing|ne)? (?:ahead|with)|proceed|supplier|ourselves|myself|{_JOB})\b", s, re.I) and not _LETTERS.search(s):
            return False
    return yes


def a_nod(text: str) -> bool:
    """"OK.", "Perfect, thank you!", "Thanks, speak then.": nothing that changes what was agreed before."""
    said = own_words(text)
    return only_thanks(text) or "?" not in said and 0 < len(said.split()) <= 12 and set(re.findall(r"[a-z']+|\d", said.lower())) <= _NODS


def own_words(text: str) -> str:
    """A mail without the older mail quoted under it."""
    text = re.split(r"(?m)^\s*(?:On\b.{5,120}\bwrote:|-{2,}\s*(?:Original|Forwarded) [Mm]essage)", text or "")[0]
    return "\n".join(x for x in text.splitlines() if not x.lstrip().startswith(">"))


# --- somebody else whom a customer names, with an address ----------------------------------------------------------------------------
_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_CALLED = re.compile(r"(?:(?:Mr|Mrs|Ms|Mx|Dr|Prof)\.?\s+)?[^\W\d_a-z][\w'\u2019-]+(?:\s+(?:(?:van|von|de|der|den|del|di|da|la|le|bin|al)\s+)*[^\W\d_a-z][\w'\u2019-]+){0,3}")
_NO_NAME = set("a add also include invite meet use mail message phone ring see and ask but by call contact copy dear e-mail email for from hello her hi his if in it mail my no our please so speak talk tell thank thanks that the their then to try when with write yes you your".split())


def _plain(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if c.isalnum())


# "please don't e-mail Alice Chen (alice@...), she has left": named, and nobody to write to
_NOT_THEM = re.compile(r"(?:\b(?:do not|never|not to|no longer|no need to|stop|avoid|instead of|rather than)\b|n['\u2019]t\b)(?!\s+(?:hesitate|forget|worry|mind|be shy|be afraid|fail|wait)\b)\s+(?:\w+\s+){0,2}?(?:e-?mail|mail|writ|contact|call|messag|cop[yi]|cc|send|bother|us(?:e|ing)|reach)\w*\b(?!\W+(?:to\W+)?(?:me|us|this|here|again|(?:my|our)\W+(?:\w+\W+){0,2}?(?:address|e-?mail|inbox|account|desk|mailbox|phone|number|office|home))\b)|"
                       r"\b(?:has|have|had)\s+(?:\w+\s+)?(?:left|retired|gone|moved on|died|passed away)\b|(?:,|\)|\b(?:he|she|they|who))\s+(?:just\s+|recently\s+)?(?:retired|moved on|left|died|passed away)\b(?! (?:me|you|a|an|his|her|their|it)\b)|\b(?:take|remove|delete|drop|strike|get)\s+(?-i:[A-Z])(?:[^.!?]|\.(?=\S)){0,80}?\b(?:off|from|out of)\s+(?:your|the|this|our|any|all)\s+(?:\w+\s+)?(?:list|database|system|contacts?|records)|\bno longer (?:works?|with|here|employed|at|in|our)\b|\bleft (?:us|the (?:company|firm))\b|\b(?:is|was) (?:gone|our former|my predecessor)\b|\b(?:our|my|the) (?:former|previous|old|ex-?) ?(?:\w+ )?(?:supplier|firm|company|contractor|provider|partner|colleague|manager|owner|boss)\b|\b(?:wants?|wished?|asked for|asks for|would like) no (?:(?:more|further|additional|other) )?(?:mails?|e-?mails?|letters?|calls?|contact|messages?)\b|\bused to (?:work|run|be)\b|\bopted out\b|\b(?:rather than|instead of|not)\s+(?:to\s+)?(?-i:(?:Mr|Mrs|Ms|Dr)?\.?\s*[A-Z][\w'\u2019-]+(?: [A-Z][\w'\u2019-]+)?\W{1,3}[\w.+-]+@)", re.I)


def _with_the_next(text: str, at: int) -> str:
    """The sentence with this place, and the next one when it goes on about the same person."""
    said = [(m.start(), m[0]) for m in re.finditer(r"(?:[^.!?\n]|[.!?](?!\s|$))+[.!?]*", text)]
    i = max((k for k, (n, _) in enumerate(said) if n <= at), default=None)
    if i is None:
        return text
    return said[i][1] + (said[i + 1][1] if i + 1 < len(said) and re.match(r"\s*(?:he|she|they|this person)\b", said[i + 1][1], re.I) else "")


_NEXT_ORDER = re.compile(r"\s*,?\s+(?:and\s+|but\s+)?(?=not\s+(?:to\s+)?(?-i:[A-Z]))|\s*(?:[,;]|\s[-\u2013\u2014]\s|\s(?=(?:and|but)\b))\s*(?:(?:and|but|so|then)\s+)?(?=(?:please|instead|rather|use|ask|write|contact|e-?mail|mail|speak|talk|try|send|call|copy|cc|reach|better|do|don['\u2019]?t|never)\b)|\s+but\s+|;\s*", re.I)
_OF_THE_SAME = re.compile(r"\W*(?:(?:and|but|who|as|since|because)\s+)*(?:he|she|they|who|this person|is|are|was|has|have|had|wants?|asked|no longer)\b", re.I)


def _about_them(around: str, address: str, local: list[str], text: str) -> str:
    """Of these sentences the part that speaks of the person with this address ("don't e-mail Bob Jones (bob...), please ask Alice Chen (alice...)" speaks of two), and every
    other sentence that begins with their name ("Alice no longer works here")."""
    cuts = [0, *(m.end() for m in _NEXT_ORDER.finditer(around)), len(around)]
    parts = [around[a:b] for a, b in zip(cuts, cuts[1:])]
    i = next((k for k, p in enumerate(parts) if address in p), None)
    if i is None:
        return around
    out = parts[i]
    for p in parts[i + 1:]:
        if _ADDRESS.search(p) or not _OF_THE_SAME.match(p):
            break
        out += " " + p
    for s in re.split(r"(?<=[.!?])\s+|\n+", text):
        first = re.match(r"\W*(?:(?:unfortunately|sadly|sorry|but|and|please note(?: that)?|note(?: that)?|by the way)\W+)*([^\W\d_][\w'\u2019-]+)", s, re.I)
        if first and _plain(first[1]) in local and s not in around and not _ADDRESS.search(s):
            out += " " + s
    return out


def named_people(text: str) -> list[tuple[str, str]]:
    """[(name, address)] for each person the writer names together with an e-mail address that carries their name: "the hall manager is Wendel Pryce,
    wendel.pryce@guildhall.example". An address without a name in the letter (invoices@..., info@...) is nobody."""
    text, out = own_words(text)[:8000], []
    for m in _ADDRESS.finditer(text):
        address = m[0].strip(".-").lower()
        local = [_plain(x) for x in re.split(r"[._+-]|\d+", address.partition("@")[0]) if _plain(x)]
        best = None
        around = _about_them(_with_the_next(text, m.start()), m[0], local, text)
        if _NOT_THEM.search(around):
            continue
        for c in _CALLED.finditer(_ADDRESS.sub(lambda a: " " * len(a[0]), text)):
            words = c[0].split()
            while words and (words[0].lower().strip(".") in _NO_NAME or len(words) > 1 and re.fullmatch(r"[A-Z]{2,4}|(?i:boss|chef|foreman|captain|manager|director|president|chief|head|owner|buyer)", words[0])):
                words = words[1:]
            hits = sum(1 for w in words if len(_plain(w)) > 2 and any(_plain(w) == x or len(_plain(w)) > 3 and x.endswith(_plain(w)) for x in local))
            near = min(abs(c.start() - m.end()), abs(m.start() - c.end()))
            if hits and near <= 200 and not re.search(r"\b(?:team|office|desk|department|dept|support|sales|accounts?)$", " ".join(words), re.I) and (best is None or (-hits, near) < best[0]):
                best = ((-hits, near), " ".join(words))
        if best and (best[1], address) not in out:
            out.append((best[1], address))
    return out


# --- a customer who has signed and now holds back ---------------------------------------------------------------------------------
_DOUBT = re.compile(r"\b(?:wait|hold (?:on|off|it|this|that|the)|on hold|stop|cancel\w*|not yet|pause\w*|postpon\w+|delay\w*|second thoughts?|on second thought|reconsider\w*|"
                    r"withdraw\w*|chang(?:e|ed|ing) (?:my|our) minds?|no longer|(?:has|have|had|got|with) (?:some |a few |more |other |open )?(?:questions|concerns|doubts|objections)|"
                    r"questions? first|before (?:you|we|i) (?:order|place|start|go|proceed|sign|commit|buy|decide|can)|(?:need|have|want|ought) to (?:check|ask|talk|discuss|clear|think)|"
                    r"check(?:ing)? with|not sure|unsure|hesitat\w+|rather not|(?:don'?t|don\u2019t|do not|never) (?:\w+ )?(?:order|place|start|proceed|go|send|submit|run|book|process|invoice|charge|begin|issue)|(?:not|n'?t) (?:yet )?(?:been )?(?:approved|signed off|cleared|agreed)|"
                    r"hold (?:sign\w*|everything|fire)|(?:needs?|waiting for|subject to|pending) (?:\w+ ){0,3}(?:approval|sign-?off)|"
                    r"let (?:me|us) (?:think|check|ask|talk)|not (?:so )?certain|too (?:early|soon)|hold back)\b", re.I)


# plainly about the order or the yes itself. The rest of _DOUBT ("I need to check with accounting which PO number to put on it") may be
# one or not: the signature stands, and the owner reads the sentence before they approve the order. Stop, wait and delay always hold
# (an order placed after a customer said stop is the worse mistake), unless they plainly wait for us ("I'll wait for your update")
_DECIDES = r"(?i:(?:my|our|the|a|his|her) (?:\w+ ){0,2}?(?:legal|finance|accounting|procurement|purchasing|security|board|boss|cfo|ceo|coo|cto|vp|manager|director|lawyers?|counsel|partners?|co-?founders?|founders?|team|colleagues?|wife|husband|head of \w+)|legal|finance|accounting|procurement|purchasing|security|him|her|them|this|that|it|something|somebody|someone)|[A-Z][a-z]+"
_HOLDS = re.compile(r"\b(?i:hold (?:on|off|it|this|that|the (?:order|pilot|start|purchase|work))|on hold|wait\b(?! to\b| for (?:your|you|it to|that to|the invoice|the invite)\b)|not yet|pause\w*|postpon\w+|second thoughts?|on second thought|reconsider\w*|"
                    r"stop(?! (?:\w+ing|by|at)\b)|(?:let'?s|we|to|must|should|please|you|i'?d|rather) (?:have to |need to |want to )?delay\b|delay (?:the|it|this|our)\b|"
                    r"withdraw\w*|cancel\w*|chang(?:e|ed|ing) (?:my|our) minds?|no longer (?:want|need|sure|interested)|questions? first(?! thing)|before (?:you|we|i) (?:order|place|start|go|proceed|sign|commit|buy|decide)|"
                    r"not sure|unsure|rather not|not (?:so )?certain|too (?:early|soon)|hold back|"
                    r"(?:don'?t|don\u2019t|do not|never) (?:\w+ )?(?:order|place|start|proceed|go ahead|submit|run|book|begin|process)|(?:don'?t|don\u2019t|do not) (?:send|do) (?:(?:the |our |any |this |that )(?:order|pilot|purchase|request)|it\b(?! to\b)|anything)|do nothing|"
                    r"(?:not|n'?t) (?:yet )?(?:been )?(?:approved|signed off|cleared|agreed)|hold (?:sign\w*|everything|fire)|(?:needs?|waiting for|subject to|pending) (?:\w+ ){0,3}(?:approval|sign-?off)|"
                    r"let (?:me|us) (?:think|check|ask|talk)|(?:has|have|had|got|with) (?:some |a few |more |other |open )?(?:concerns|doubts|objections)|made a mistake|by mistake)\b"
                    r"|\b(?i:check|ask|talk|discuss|clear|speak|run|go through)\b[^.?!\n]{0,20}?\b(?:" + _DECIDES + r")\b[^.?!\n]{0,40}?\b(?i:first(?! thing)|before (?:we|you|i|it|that|the order|order\w*|sign\w*|start\w*|anything))\b(?!\w)"
                    r"|\b(?i:waiting (?:for|on|until|till|to hear (?:back )?from)) (?:" + _DECIDES + r")\b"
                    r"|\b(?i:first (?:check|ask|talk|discuss|clear|speak))\b", re.M)
# a yes with a condition ("yes, if you can invoice our parent company"): for the owner to read
_CONDITION = re.compile(r"\b(?:yes|ok|okay|fine|agreed|go ahead|in|do it|deal)\b[^.?!\n]{0,60}\b(?:(?:but )?only if|if|provided|as long as|assuming|on (?:the )?condition|subject to)\b", re.I)


def holds_back(text: str) -> bool:
    """Does somebody who said yes to a pilot now want to wait or stop? A question about what comes next does not take the
    yes back (blind practice week 2: 'send over the NDA when ready' cost a signed pilot)."""
    return bool(_HOLDS.search(_NO_CHANGE.sub(" ", own_words(text))))


def doubt_in(text: str) -> str:
    """The first sentence of theirs that may hold a doubt, for the owner to read; empty when none does."""
    return next((" ".join(s.split()) for s in re.split(r"(?<=[.!?])\s+|\n+", own_words(text)) for t in [_NO_CHANGE.sub(" ", s)] if _DOUBT.search(t) or _HOLDS.search(t) or _CONDITION.search(t) or turns_away(s)), "")


def changes_order(text: str) -> bool:
    """Words after the yes that may change the order: whatever holds a yes back does so too when the owner has already said yes."""
    return bool(CHANGES_AN_ORDER.search(_NO_CHANGE.sub(" ", own_words(text)))) or holds_back(text) or turns_away(text)


# a plain yes to what we said, a yes to a price, and the words with which people begin a letter
_TO_THE_PRICE = re.compile(r"(?:[$\u20ac\u00a3]\s?\d[\d,.]*|\b\d[\d,.]*\s?(?:usd|eur|gbp|dollars|euros|pounds))(?: (?:a|per) month)? (?:works|suits us|is (?:fine|good|ok|okay|perfect|acceptable|all right))\b(?! (?:out|like))|\b(?:yes|yep|yeah|ok(?:ay)?|agreed|we agree|i agree|accept(?:ed|able)?|go ahead|confirm(?:ed)?|approved|all right|alright|proceed|fair enough|so be it|still (?:want|on|in|stands?)|(?:yes|order|signature|pilot) stands|it['\u2019]?s a deal|deal\W*$|"
                           r"(?:we|i)(?:['\u2019]ll| will| can| shall|['\u2019]d) (?:pay|take it|live with)|no (?:problem|objections?|issue)|let['\u2019]?s (?:go|do|start|begin|proceed|get)|go on then|(?:happy|glad|fine|willing|ready) to pay|"
                           r"(?:fine|good|okay|great|perfect|happy) (?:by|with|for) (?:us|me|that|this|it|the (?:new |higher )?price)|(?:that|this|it|price|amount|figure|which)(?:['\u2019]s| is| would be| will be) (?:\w+ )?(?:fine|ok|okay|good|great|perfect|acceptable|all right)|(?:that|this|it|price|amount) works|"
                           r"(?:please|do|just|you can|you may) (?:start|begin|go on|get started|order it|place (?:it|the order))|see you (?:on|then|soon|there))\b|^\W*(?:fine|sure|great|perfect|good|deal|sounds good|excellent|understood|order it|please come)\b(?! (?:morning|afternoon|evening|day|to (?:hear|know)|question|point|breaker|timing|idea|luck|catch))", re.I)
_NOT_THE_PRICE = re.compile(r"(?:\b(?:not|never|cannot|no longer|nobody)\b|n['\u2019]t\b)\s+(?:\w+\s+){0,3}?(?:accept\w*|agree\w*|pay\w*|want\w*|happy|ok|okay|fine|good|great|work\w*|go|proceed|order|sure|approve\w*|sign\w*|what we|our|the deal|afford|do (?:\$|usd|\d|that|this|it)|(?:\$|\u20ac|\u00a3)?\s?\d[\d,.]*|manage|stretch|justify|spend|cover|meet|in our budget)\b|"
                            r"(?:\bcannot|n['\u2019]t) do\b|\btoo (?:much|high|expensive|dear|steep)\b|\b(?:old|agreed|first|original|earlier|previous) (?:price|figure|offer|amount)\b|\b(?:refus\w*|reject\w*|declin\w*|unacceptable|no way|no,? thanks|no deal|forget it|cheaper|deal ?breaker)\b|"
                            r"\b(?:out(?:side)? of|out(?:side)?|over|above|beyond|exceeds?|more than) (?:our|my|the) (?:budget|limit|means)\b|\bmore than (?:we|i|you|was) (?:\w+ )?(?:agreed|expected|said|signed|told|planned|budgeted|thought)\b|\bas (?:we )?agreed\b|\bbudget (?:is gone|has gone)\b|\blost our budget\b|"
                            r"\bfor nobody\b|\b(?:the )?price (?:does|is) not\b|^\W*no\b(?! (?:problem|objection|issue|worries|need))", re.I)
# not a yes and not a no: they ask, wonder, or somebody else has to say it first
_NOT_YET_A_YES = re.compile(r"^\W*(?:yes|yep|yeah|ok(?:ay)?|sure|fine|agreed)\W+(?:but\s+|and\s+)?(?:only\s+)?if\b|(?<!understand )(?<!see )\bwhy\b|\b(?:whether|how come|a mistake|a lot(?! better)|a stretch)\b|\b(?:check|ask|clear|discuss|talk|speak|run|think|explain|come back|get back)\b|"
                            r"\b(?:once|as soon as|until|provided(?: that)?|assuming|if|when)\s+(?:you|(?-i:[A-Z][a-z]+)|(?:our|my|the|his|her)\s+(?:\w+\s+){1,2}?)\s*(?:has\s+|have\s+|is\s+)?(?:sign\w*|approv\w*|agree\w*|confirm\w*|ok(?:ay)?(?:s|ed)?|says? yes|clear\w*|explain\w*|happy|fine)\b", re.I)


# "$1100 is fine if training is included", "yes, provided it is in March", "fine for a start, but we expected 900"; not "let me know if you need anything"
_WITH_A_CONDITION = re.compile(r"\b(?:provided|providing|unless|as long as|so long as|on (?:the )?condition|on one condition|assuming|only if)\b|\bif\b(?!\s+(?:you (?:need|have|want|require|wish|like|see|find|prefer|still)|there(?:['\u2019]s| is| are)|any\w*|needed|necessary|required|possible|not\b|so\b|that helps|it helps|(?:that|this|it)(?:['\u2019]s| is) (?:the|what|how)\b|that['\u2019]?s (?:easier|all))\b)|"
                               r"\bbut (?:we|i) (?:(?:had|have|was|were) )?(?:expected|thought|hoped|understood|were told|was told|agreed|signed|counted)\b", re.I)


def refuses_to_pay(text: str) -> bool:
    return any(_NOT_THE_PRICE.search(s) or turns_away(s) for s in _said_parts(text))


def _said_parts(text: str) -> list[str]:
    return [x for x in (re.sub(r"^\W*(?:(?:hi|hello|hey|dear|good (?:morning|afternoon|evening|day))\b[^,.!\n]{0,30}[,.!]\s*)", "", s, flags=re.I) for s in re.split(r"(?<=[.!?;])\s+|\n+", own_words(text))) if x.strip()]


_ONLY_THE_PRICE = set("usd dollars dollar eur euros euro gbp pounds it is s then so for the pilot trial price new at a per month order book us in me we i will ll pay invoice send start and please go with that this works fine ok okay yes confirmed agreed total once one off flat".split())
_TIME_FOR_A_CALL = re.compile(r"\b(?:calls?|meet(?:ing)?|demo|slot|talk|speak|chat|phone)\b|\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b[^.!?]*\b(?:works?|suits?|is (?:fine|good|ok|okay|perfect))\b|\b\d{1,2}(?::\d\d|\s?(?:am|pm))\b[^.!?]*\b(?:works?|suits?|is (?:fine|good|ok|okay|perfect))\b", re.I)

_A_TIME_OR_CALL = re.compile(r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|\b\d{1,2}(?::\d\d|\s?(?:am|pm))\b|\b(?:for|to) (?:the|a|our|that) (?:call|demo|meeting|slot)\b", re.I)


def figures_of_money(s: str) -> bool:
    return bool(re.search(r"[$\u20ac\u00a3]\s?\d|\b\d[\d,.]*\s?(?:usd|eur|gbp|dollars?|euros?|pounds?)\b", s, re.I))


def agrees_to_pay(text: str, amount: float) -> bool:
    """An answer to a price that went up: a plain yes, or the new amount as a statement of theirs. A question about something else is none ("What is the start date?", "Is $900 a month
    or once?"), a protest is a no ("We signed at 700, why is it 900 now?"), and so is a yes that waits for somebody ("once Colin has signed off")."""
    yes = False
    for s in _said_parts(text):
        figures = [float(x.replace(",", "")) for x in re.findall(r"(?<![\d.,])\d+(?:,\d{3})*(?:\.\d+)?(?![\d:])", s)]
        ask = s.rstrip().endswith("?")
        head = re.split(r",| - |\band\b|\bbut\b", s)[0]
        said = "" if ask and (head == s or not re.match(r"\W*(?:yes|yep|ok(?:ay)?|fine|sure|agreed|deal|great|perfect|good|sounds good|no problem|accepted)\W*$", head, re.I)) else head if ask else s          # ("Fine, when do you start?")
        if _NOT_THE_PRICE.search(s) or not ask and _WITH_A_CONDITION.search(s) or not ask and (_HOLDS.search(_NO_CHANGE.sub(" ", s)) or _NOT_YET_A_YES.search(s)) or turns_away(s):
            return False
        if any(abs(x - amount) >= 0.005 and x >= amount / 3 for x in figures) and not any(abs(x - amount) < 0.005 for x in figures) and re.search(r"[$\u20ac\u00a3]|\b(?:usd|price|at|for|was|deal|with|stays?|agreed|accepted|signed)\b", s, re.I):
            return False                                     # "Book us in for 700 as agreed", "I'd be happy with 800"
        new = any(abs(x - amount) < 0.005 for x in figures) and not ask and set(re.findall(r"[a-z]+", s.lower())) <= _ONLY_THE_PRICE          # "$900 it is.", "Book us in for 900." (not "900 is a bit much")
        if _TIME_FOR_A_CALL.search(s) and not figures_of_money(s) and not re.search(rf"\b(?:price|cost|amount|figure|quote|offer|pay|go ahead|order|start\w*|begin|ready|still|{_JOB})\b", s, re.I) and _A_TIME_OR_CALL.search(s) and not re.match(r"\W*(?:fine by|fine with|that is fine by)\b", s, re.I):
            continue                                         # "Yes, Tuesday at 10:00 works for a call" answers another question than the price
        yes = yes or bool(_TO_THE_PRICE.search(said)) or new
    return yes
