"""When may somebody be written to, and on which days may a call be? Read out of the owner's rules, checked by code.

A run's brief or the owner's people say it in words ("Write only Monday to Friday between 08:00 and 19:00 UTC", "Never put a
call on a Friday"). In practice week 3 (24 Dec 2026) the agents had such a rule in their context and still three mails left
outside the hours: an agent decides what to say, not at which moment the outbox sends it. So code reads the days and hours out
of every live learned rule: a mail waits in the outbox until the hours begin, and a call time on a closed day is not offered.

`read(rules, about)` gives seven entries, Monday first: (first second, last second) of the day, or None for a closed day; None
when no rule limits the hours. Only a sentence that clearly limits is read (only, never, not, a stated window); what cannot be
read (a time zone by its city's name, a rule for one customer) stays with the agents, as before. Rules that together leave no
hour at all are not enforced here: a week without one mail would be the worse mistake, and the agents still have the words.
"""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta, timezone

from . import dates

NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_DAY = r"(?:(?i:monday|tuesday|wednesday|thursday|friday|saturday|sunday)s?|(?:Mon|Tues?|Wed|Thu(?:rs)?|Fri|Sat|Sun)\b)"
_RANGE = re.compile(rf"({_DAY})\s*(?:to|until|till|through|thru|-|–|—)\s*({_DAY})")
_ONE = re.compile(_DAY)
_WORKDAYS, _WEEKEND = re.compile(r"\b(weekdays?|working days?|business days?)\b", re.I), re.compile(r"\bweekends?\b", re.I)
_CLOCK = r"(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?"
_SPAN = re.compile(rf"\b{_CLOCK}\s*(?:and|to|until|till|-|–|—)\s*{_CLOCK}(?!\s*(?:days?|weeks?|minutes?|hours?|%|percent|people|times|e?-?mails?|messages?|calls?|prospects?|compan\w+|teams?|words?|per\b|usd|lines?|sentences?|pages?|items?|flows?|tickets?|docs?|documents?|files?|polic(?:y|ies)|changes?|fixes|chars?|characters?|dollars?|euros?|pounds?|users?|seats?|employees?|questions?|months?|years?))(?=(\s*(?:utc|gmt|o'?clock|h\b))?)", re.I)
_EDGE = re.compile(rf"\b(before|earlier than|after|later than|past)\s+{_CLOCK}(?!\s*(?:days?|weeks?|minutes?|hours?|%|percent|people|times))(?=(\s*(?:utc|gmt|o'?clock|h\b))?)", re.I)
_STARTS = re.compile(rf"\b(starts?|stops?|ends?|closes?)\s+at\s+{_CLOCK}", re.I)
_CITY = re.compile(rf"\d\s*(?:am|pm|a\.m\.|p\.m\.)?\s+(?:in )?(?!UTC|GMT|{_DAY}|Week|Daily|Always|Please|Only|Sharp|Latest|Earliest|Holiday|Thank|Every|Each|Except|Never|Nobody|Business|Office|Working)"
                   r"(?:(?:New|Los|San|Sao|Hong|Tel|Cape|Abu|Addis|Buenos|Kuala) )?[A-Z][a-z]{3,}(?=\s*(?:[.,;)]|$)|\s+time\b)")        # "9:00-17:00 London": another clock
_ZONE = re.compile(r"\b(?:UTC|GMT)\s*([+-]\s?\d{1,2})?\b")
_OTHER_ZONE = re.compile(r"\b(CES?T|E[SD]?T|C[SD]T|M[SD]T|P[SD]?T|EES?T|WES?T|MSK|TRT|BST|IST|EAT|WAT|CAT|SAST|PKT|GST|SGT|HKT|JST|KST|A[EWC][SD]T|NZ[SD]T|BRT|ART|Eastern|Pacific|Mountain|Central(?= time|[.,;]|$)|(?!UTC|GMT)[A-Z]{2,4} time|[A-Z][a-z]+ (?i:time)|local time|their time|(?:his|her|our|my) time)\b")
_WRITE = re.compile(r"\b(writ(?:e|es|ing|ten)|e-?mail(?:s|ing)?|mails?|messages?|send(?:s|ing)?|sent|contact(?:s|ing)?|reach(?:ing)? out|outreach|no (?:more |other )?letters?|letters? (?:go(?:es)? out|only (?:on|between|from|after|before)))\b", re.I)
_CALL = re.compile(r"\b(calls?|meetings?|demos?|slots?|appointments?)\b", re.I)
_NO = re.compile(r"\b(never|not|no|none|nobody|nothing|don['’]?t|won['’]?t|can['’]?t|\w+n['’]t|cannot|avoid|(?<!never )(?<!not )(?<!n't )skip|closed|off[- ]limits|(?:hold|stop|pause|suspend)(?= (?:all |any |the |our |every |sending |writing |further |taking |booking )*(?:e-?mails?|mails?|letters?|messages?|outreach|calls?|meetings?|writing|sending|calling|mailing)\b)|free of|kept? (?:\w+ ){0,2}(?:free|clear))\b", re.I)
_ONLY = re.compile(r"\b(only|exclusively)\b", re.I)
_A_KIND = r"(?:calls?|demos?|meetings?|e-?mails?|mails?|letters?|messages?|outreach)"
_BUT = re.compile(r"\b(?:outside(?: of)?|except(?:ing)?|other than|apart from|aside from|besides|unless|save (?:for|on|at|between)|barring|excluding)\b", re.I)
_ANY = re.compile(r"\b(?:any|every|all)\s*(?:time|day|days|hour|hours)\b|\balways\b|\bwhenever\b", re.I)
# "Calls are Tuesday to Thursday", "Outreach goes out Monday to Friday", "Write Mon-Fri": a plain statement of the days
_STATED = re.compile(rf"^\W*(?:(?:we|i|please)\s+)?(?:\w+\s+){{0,3}}?(?:are|is|go(?:es)? out|run|happen|take place|write|e-?mail|send(?:\s+\w+)?|book(?:\s+\w+)?|call)\s+"
                     rf"(?:sent\s+|held\s+|out\s+|always\s+)?(?:from\s+|on\s+)?{_DAY}\s*(?:to|until|till|through|thru|-|–|—)\s*{_DAY}", re.I)
# the rest of the sentence starts a limit of its own: "only on weekdays, never before 9:00"
_CLAUSE = re.compile(r"\s*(?:,|;|\s[-–—]\s|\band\b|\bbut\b)\s*(?:and\s+|but\s+)?(?=(?:never|on no|not|no|only|don['’]?t|do not|avoid)\b)", re.I)
# somebody else's writing, or only a part of ours
_NOT_OURS = re.compile(r"\b(?:customers?|people|prospects?|anyone|somebody|someone|teams?|those|they) (?:who|that)\b|\bto the owner\b|\b(?:reports?|invoices?|contracts?|newsletters?)\b|"
                       r"\bonly (?:the|our|my|a) (?:\w+ ){0,2}(?:lead|owner|manager|desk|team|founder|cto|ceo)\b|\bonly (?-i:[A-Z])\w+ (?:writes|contacts|sends|calls|books|joins|takes)\b|\bbefore the (?:call|meeting|demo|pilot)\b|\bby phone\b", re.I)
_ONE_CUSTOMER = re.compile(rf"\b(?:[Cc]ontact|[Ww]rite to|[Ee]-?mail|[Cc]all|[Mm]eet|with|(?:[Ee]-?[Mm]ails?|[Mm]ails?|[Mm]essages?|[Nn]otes?|[Oo]utreach|[Cc]alls) (?:to|with))\s+(?!{_DAY})[A-Z][a-z]\w+")
_FEW = re.compile(r"\b(?:second|discounts?|quotes?|enterprise|banks?|existing) ?", re.I)
_A_PART = re.compile(r"\b(?:first (?:messages?|mails?|e-?mails?|contact)|second|cold|follow-?ups?|repl(?:y|ies)|answers?|discounts?|quotes?|enterprise|banks?|existing|new) ?", re.I)
# not a limit on when we write or call: a condition, somebody's own habits, or a rule about repeats
_NOT_THIS = re.compile(r"^\s*(?:if|when|whenever|once)\b|\breads?\b|\b(?:e-?mail|send|write)\s+(?:\w+\s+){1,2}(?:questions?|documents?|quotes?|attachments?|files?)\b|\bour (?:support|help ?desk)\b|\bchecks?\b|\bqueue\b|\btwice\b|\bsame (?:day|person|week)\b|\bmore than\b|\breply within\b|\banswers? within\b|"
                       r"\bnot (?:just|only)\b|\bmention\w*\b|\b(?:promis|announc)\w*\b|\bonly\s+(?:\w+\s+)?(?:after|before|once|if|when)\s+(?!\d|noon|midday)", re.I)
# "no emails before Monday" names a day, once: it closes no day of every week. A range ("Monday until Friday") is not meant
_A_POINT = re.compile(rf"\b(?:before|until|till|after|by|since|starting|as of)\s+(?:(?:next|this|the|on)\s+)?{_DAY}")
# one kind of mail or call that is not our selling ("renewal emails", "our internal meetings", "the weekly update"), or one third party
# ("email the CFO", "calls with banks"). Everything else is ours: the calls here are the owner's, and a cold mail is a mail
_NOUN = r"(?:e-?mails?|mails?|messages?|calls?|meetings?|demos?|slots?|appointments?|updates?|reminders?)"
_OTHER_KIND = re.compile(rf"\b(?:renewals?|invoic\w+|billing|internal|kick-?offs?|support|status|onboarding|training|weekly|monthly|daily|quarterly|yearly|board|legal|hr|payroll|handover|retro\w*|stand-?ups?|"
                         rf"press|recruit\w+|vendor|supplier|partner|investor|renewing)\s+(?:\w+\s+)?{_NOUN}\b|\bstand-?ups?\b|\b(?:staff|team) meetings?\b", re.I)
_ADDRESSEE = re.compile(r"\b(?:e-?mails?|mails?|messages?|writ(?:e|ing)|contact(?:s|ing)?|calls?|meetings?|demos?)\s+(?:(?:(?:with|to)\s+)?(?:the|our|a|an|their|existing)\s+|(?:with|to)\s+)([A-Za-z][\w'’-]*)")
_ANYBODY = set("prospect prospects customer customers client clients team teams company companies people person lead leads buyer buyers contact contacts market business businesses anyone anybody someone everybody everyone them us me you any all every each new "
               "owner owners boss founder decision decider deciders potential prospective small go be leave start take happen the calendar weekend weekends weekday weekdays week day days morning mornings afternoon afternoons evening evenings night nights same next first last hour hours working office lunch noon midday "
               "monday tuesday wednesday thursday friday saturday sunday mondays tuesdays wednesdays thursdays fridays saturdays sundays".split())


def _one_kind(sentence: str) -> bool:
    return bool(_OTHER_KIND.search(sentence)) or any(w.lower() not in _ANYBODY and not w[0].isupper() or w.isupper() and len(w) > 1 for w in _ADDRESSEE.findall(sentence))     # (a name is the owner's or their people's)


# "eight to five", "between noon and two", "never after half past four": hours in words, as people say them (practice market 12: such a rule was in no code, and
# mails went out at half past five in the morning)
_HOURS = {w: i for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)} | {"noon": 12, "midday": 12}
_HW = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
_AT = r"(?:(?P<p{i}>half past|(?:a )?quarter past|(?:a )?quarter to) )?(?:(?P<w{i}>" + _HW + r")|(?P<noon{i}>(?:12 )?(?:noon|midday))|(?P<d{i}>\d{{1,2}})(?!\d|:|\.\d))(?P<c{i}> ?o['’]?clock)?(?P<h{i}> (?:in the (?:morning|afternoon|evening)|at night))?"
_ENDS = r"(?=\s*(?:[.,;:!?)–—-]|$|(?:and|or|on|in the|at|sharp|utc|gmt|by|every|each|daily|town|our|my|local|harbou?r|only|to anybody|please|either|too|as well|again|at all)\b|(?-i:[A-Z])))"
_WORD_SPAN = re.compile(rf"\b(?P<pre>(?:between|from|are|is|hours:?|open|times?:?|only) )?{_AT.format(i=1)} (?:to|until|till|and|through) {_AT.format(i=2)}{_ENDS}", re.I)
_WORD_EDGE = re.compile(rf"\b(?P<pre>(?:(?:(?:never|not|don['\u2019]?t|nothing|nobody)(?: (?:please|write|call|ring|phone|mail|e-?mail|send|book|make|take|calls|anything|anybody|anyone|them|me|us|people|customers|to|a|any|be|goes|go|out)){{0,4}}|no (?:calls?|e-?mails?|mails?|messages?|letters?)|calls?|only) )?(?:earlier than|later than|before|after|until|till|past|by|at|from) ){_AT.format(i=1)}(?P<or> or (?:later|earlier|after|before)\b)?{_ENDS}", re.I)


def _minutes_said(m: re.Match, i: int, half: str | None) -> int:
    """Minutes since midnight. `half`: am, pm, or None for noon and for a figure above twelve."""
    n = 12 if m[f"noon{i}"] else int(m[f"d{i}"]) if m[f"d{i}"] else _HOURS[m[f"w{i}"].lower()]
    n = n + 12 if half == "pm" and n < 12 else n
    past = (m[f"p{i}"] or "").lower()
    return n * 60 + (30 if "half" in past else 15 if "past" in past else -15 if past else 0)


def _half_said(m: re.Match, i: int) -> str | None:
    said = (m[f"h{i}"] or "").lower()
    return "am" if "morning" in said else "pm" if said else None


_ON_DAYS = re.compile(rf"\s+(?:on|every|each|at)\s+(?:an?\s+|the\s+)?(?:(?i:weekdays?|weekends?|working days?|workdays?)|{_DAY}s?)(?!\s*,?\s*(?:the\s+)?\d)")
_FORBIDS = re.compile(r"\b(?:no|only|never|not|nobody|nothing)\b|n['\u2019]t\b", re.I)
_HOURS_END = re.compile(rf"\s*(?:$|[.,;!?)\n]|(?:on|and|or|every|each|only|please|UTC|GMT|local|weekdays?|at weekends?|at the weekend|daily|our time|in the|from {_DAY}|{_DAY})(?:\b|$))", re.I)


def in_figures(text: str) -> str:
    """The same text with its hours as "08:00". Only what is plainly a time of the day: a pair as office hours are said ("eight to five"), a pair after "between"
    or "from", noon, or a word with "o'clock", "in the morning" or a no before it ("never before nine"). "Two to four hours" stays."""
    def pair(m):
        if _TREND.search(m.string[:m.start()]):
            return m[0]
        if not (m["w1"] or m["w2"] or m["noon1"] or m["noon2"]):          # "between 9 and 5", "from 8 to 5": figures that can only be office hours
            a, b = int(m["d1"]), int(m["d2"])
            said = m["pre"] or re.search(rf"(?:{_DAY}|(?i:weekdays?|daily|every day|week)),?\s+$", m.string[:m.start()])
            before, behind = re.split(r"[.!?;\n]", m.string[:m.start()])[-1], m.string[m.end():]
            if not (m["h1"] or m["h2"]) and (6 <= a < b <= 22 or a == 12 and b == 1) and (_WRITE.search(before) or _CALL.search(before) or re.search(r"\bphone\b", before, re.I)) and not re.search(rf"\b(?i:{'|'.join(x for n in dates.MONTHS for x in (n, n[:4], n[:3]))})\.?\s*(?:the\s*)?$", before) and not re.search(r"\d\s*$|\b(?:last|for|than|least|most|keep|under|over|about)\b[^,]*$", before, re.I) and _HOURS_END.match(behind):          # "Calls from 9 to 12.", "no calls between 12 and 1" (not: "calls last between 10 and 15 minutes")
                return f"{m['pre'] or ''}{a:02d}:00 {'and' if (m['pre'] or '').strip().lower() == 'between' else 'to'} {13 if b == 1 else b}:00"
            return m[0] if not (said and 6 <= a <= 11 and 1 <= b <= 7) or m["h1"] or m["h2"] else f"{m['pre'] or ''}{a:02d}:00 {'and' if (m['pre'] or '').strip().lower() == 'between' else 'to'} {b + 12}:00"
        a, b = (12 if m[f"noon{i}"] else int(m[f"d{i}"]) if m[f"d{i}"] else _HOURS[m[f"w{i}"].lower()] for i in (1, 2))
        sure = m["noon1"] or m["noon2"] or any(m[f"{k}{i}"] for k in "cph" for i in (1, 2)) or 6 <= a <= 11 and 1 <= b < a and b <= 9 or a == b and 6 <= a <= 9 and m["pre"] and m["pre"].strip().lower() != "between"
        if not sure and not (m["pre"] and m["pre"].strip().lower() in ("between", "from") and a != b) or max(a, b) > 12 or re.search(r"\b(?:one|two|or) $", m.string[:m.start()], re.I):
            return m[0]
        first, last = _half_said(m, 1), _half_said(m, 2)
        if last and not first:
            first = "am" if last == "am" or a > b and a != 12 else "pm"
        elif not last:
            first = first or ("am" if a > b and a != 12 or a >= 7 and a != 12 else "pm")
            last = "pm" if first == "pm" or b <= a or b == 12 else "am"
        x, y = _minutes_said(m, 1, first), _minutes_said(m, 2, last)
        return f"{m['pre'] or ''}{_hhmm(x)} {'and' if (m['pre'] or '').strip().lower() == 'between' else 'to'} {_hhmm(y)}" if x < y or x > y and m["h1"] and m["h2"] else m[0]

    def edge(m):
        if m["d1"] and not (m["c1"] or m["h1"]) and _ON_DAYS.match(m.string[m.end():]) and _FORBIDS.search(re.split(r"[.!?;\n]", m.string[:m.end()])[-1]) and 1 <= int(m["d1"]) <= 12:          # "No calls after 5 on weekdays."
            n, late = int(m["d1"]), re.search(r"\b(?:after|past|later than)\b", m["pre"], re.I)
            return f"{m['pre']}{n + 12 if n < (9 if late else 6) else n:02d}:00{m['or'] or ''}"
        if m["d1"] and not (m["c1"] or m["h1"]) or m["noon1"] and m["p1"]:
            return m[0]
        word, n = m["pre"].lower().split(), 12 if m["noon1"] else int(m["d1"]) if m["d1"] else _HOURS[m["w1"].lower()]
        no = len(word) > 1 and word[0].replace("\u2019", "'") in ("never", "not", "don't", "dont", "nothing", "nobody", "no") or \
            bool(_NO.search(said := re.split(r"[.!?;\n]", m.string[:m.start()])[-1]) and re.search(r"\b(?:before|after|until|till|past|than)\b[^,]*\b(?:or|nor|and)\s+$", said, re.I))          # "never before nine or after six"
        if not (m["noon1"] or m["c1"] or m["h1"] or m["p1"] or m["or"] or no) or n > 12:
            return m[0]
        late = word[-1] in ("after", "past", "until", "till") or word[-2:] == ["later", "than"]
        half = _half_said(m, 1) or ("am" if n >= (12 if late and no else 7) or word[-1] == "before" and n >= 5 or word[-2:] == ["earlier", "than"] and n >= 5 else "pm")
        return f"{m['pre']}{_hhmm(_minutes_said(m, 1, None if n == 12 else half))}{m['or'] or ''}"
    text = re.sub(r"\b(to|until|till|and|before)( 12)? midnight\b", r"\1 24:00", text, flags=re.I)
    text = re.sub(r"\b(from|after|between)( 12)? midnight\b", r"\1 00:00", text, flags=re.I)
    text = _FROM_MIDNIGHT.sub(lambda m: m[0] if (n := _of_day(m)) is None else f"00:00 {m['to']} {_hhmm(n)}", text)          # "between midnight and six"
    text = _TO_MIDNIGHT.sub(lambda m: m[0] if (n := _of_day(m)) is None else f"{_hhmm(n)} {m['to']} 24:00", text)              # "from six in the morning until midnight"
    return _PART_OF_DAY.sub(_part_in_figures, _WORD_EDGE.sub(edge, _WORD_SPAN.sub(pair, text)))


_FROM_MIDNIGHT = re.compile(rf"\b00:00 (?P<to>and|to|until|till) {_AT.format(i=1)}{_ENDS}", re.I)
_TO_MIDNIGHT = re.compile(rf"(?<=\s){_AT.format(i=1)} (?P<to>and|to|until|till) 24:00\b", re.I)


def _of_day(m: re.Match) -> int | None:
    """The hour that stands beside midnight: "midnight and six" is the morning, "eight to midnight" the evening unless somebody says so."""
    n = 12 if m["noon1"] else int(m["d1"]) if m["d1"] else _HOURS[m["w1"].lower()]
    return None if n > 12 else _minutes_said(m, 1, _half_said(m, 1) or (None if n == 12 else "am" if m[0].startswith("00:00") else "pm"))


# "down from eleven to three", "we keep between nine and five on the shelf": figures of something else
_TREND = re.compile(r"\b(?:down|dropp?(?:ed|ing|s)?|f[ae]ll(?:s|en)?|fell|cut|reduc\w+|shr\w+nk|gr[eo]w\w*|r[io]se\w*|went|scor\w+|rated|lower\w*|rais\w+|increas\w+|chang\w+|move[sd]?)\b(?:\s+(?!calls?|hours|times?)\w+){0,3}\s*$|\b(?:pack|keep|have|hold|carry|sell|make|use|need|weighs?|cost|costs)\s+$", re.I)
_PARTS = {"morning": ("00:00", "12:00"), "afternoon": ("12:00", "18:00"), "evening": ("17:00", "24:00")}
_PART_OF_DAY = re.compile(rf"(?P<day>\b{_DAY})\s+(?P<a>mornings?|afternoons?|evenings?)\b|(?P<date>\b\d{{1,2}}(?:st|nd|rd|th)?(?:\s+[A-Z][a-z]+)?(?:\s+\d{{4}})?|\b[A-Z][a-z]+\s+\d{{1,2}}(?:st|nd|rd|th)?)\s+(?:in the\s+)?(?P<b>(?i:morning|afternoon|evening))\b|"
                          rf"(?<=\s)(?:(?:in|on) the\s+(?P<c>mornings?|afternoons?|evenings?)|(?P<d>mornings|afternoons|evenings))\b")


def _part_in_figures(m: re.Match) -> str:
    """"Tuesday afternoons" as "Tuesday between 12:00 and 18:00": a part of a day is not the whole of it."""
    s, word = m.string, (m["a"] or m["b"] or m["c"] or m["d"]).lower().rstrip("s")
    around = s[max(s.rfind(x, 0, m.start()) for x in ".;!?\n") + 1:m.start()]
    whole = around + re.split(r"[.;!?\n]", s[m.start():])[0]          # ("on 19 September morning nobody works"; "our demo is on 19 September morning" stays as it was said)
    whole = around + re.split(r",\s*(?=not\b)", whole[len(around):], flags=re.I)[0]          # ("our demo is on 19 September morning, not the afternoon")
    if re.search(r"\d:\d\d\s*$", around) or not m["day"] and not m["date"] and re.search(r"\d:\d\d", re.split(r"[.;!?\n]", s[m.start() - len(around):])[0]) or not (_NO.search(around) or _ONLY.search(around) or re.match(r"\s*(?:only|and at no other time)\b", s[m.end():], re.I) or _AWAY.search(around) or m["b"] and (_NO.search(whole) or _ONLY.search(whole) or _AWAY.search(whole))) or re.search(r"\b(?:open|first thing|early|late)\s*$", around, re.I):
        return m[0]
    a, b = _PARTS[word]
    a = "08:00" if a == "00:00" and _ONLY.search(around) else a
    return f"{m['day'] or m['date'] or ''} between {a} and {b}".lstrip() if m["day"] or m["date"] else f"between {a} and {b}"


def _hhmm(n: int) -> str:
    return f"{n // 60:02d}:{n % 60:02d}"


_ASKS = re.compile(r"\W*(?:(?:and|but|so|well|ok|okay|hm+|also)\W+)*(?:(?:do|does|did|is|are|am|was|were|can|could|would|will|shall|should|may|might|must|has|have|had)(?:n['\u2019]?t)?|why|when|what|which|who|whom|whose|how|where)\b(?! not\b)", re.I)


_TAG = re.compile(r"(?:,|\s-|\u2013|\u2014)\s*(?:ok|okay|right|understood|yes|agreed|please|clear|all right|alright|got it|will you|deal|is that (?:ok|clear)|if you please|you hear|see|eh|no)\W*$", re.I)


def is_question(sentence: str) -> bool:
    """It begins as one: "do we sell to banks?". "We never sell to banks, understood?" and "no calls after 17:00, ok?" are limits, and so is
    "don't call before 9:00, ok?"."""
    return sentence.rstrip().endswith("?") and bool(_ASKS.match(sentence) or not _TAG.search(sentence)) and not re.match(r"\W*(?:please\W+)?don['\u2019]?t\b(?! (?:we|you|they|i)\b)", sentence, re.I)


FULL = (0, 86400)


def _day(name: str) -> int:
    return next(i for i, n in enumerate(NAMES) if n.startswith(name.lower()[:3]))


def _days(text: str) -> set[int]:
    out = set()
    for a, b in _RANGE.findall(text) + re.findall(rf"\b[Bb]etween\s+({_DAY})\s+and\s+({_DAY})", text):
        i, j = _day(a), _day(b)
        out |= {(i + k) % 7 for k in range((j - i) % 7 + 1)}
    out |= {_day(x) for x in _ONE.findall(text)}
    return out | (set(range(5)) if _WORKDAYS.search(text) else set()) | ({5, 6} if _WEEKEND.search(text) else set())


def _seconds(h, m, half) -> int | None:
    h, m, half = int(h), int(m or 0), (half or "").lower().replace(".", "")
    if half == "pm" and h < 12:
        h += 12
    elif half == "am" and h == 12:
        h = 0
    return h * 3600 + m * 60 if h * 60 + m <= 1440 and m < 60 else None


def _span(text: str) -> tuple[int, int] | None:
    return next((x[2:] for x in _spans(text)), None)


def _spans(text: str) -> list[tuple]:
    """Every (where it starts in the text, where it ends, from, until), in order."""
    out = []
    for m in _SPAN.finditer(text):
        h1, m1, p1, h2, m2, p2, mark = m.groups()
        if not (m1 or p1 or m2 or p2 or mark) and not (5 <= int(h1) <= 11 and 13 <= int(h2) <= 22):
            continue                                       # two bare numbers are a time of day only when they look like office hours
        if p2 and not p1 and p2.lower().startswith("p") and int(h1) < int(h2) != 12:
            p1 = p2                                        # "1 to 5 pm"
        a, b = _seconds(h1, m1, p1), _seconds(h2, m2, p2)
        if a is not None and b is not None and a != b:
            out.append((m.start(), m.end(), a, b))
    return out


# "Friday until 13:00" beside "Monday to Thursday 09:00-17:00"
_TILL = re.compile(rf"\b(?:until|till|up to|to)\s+{_CLOCK}", re.I)
_EVERY = re.compile(r"\b(?:every|each|any|all) days?\b|\bdaily\b", re.I)
_OTHERS = re.compile(r"\b(?:on )?(?:(?:the|all|any|every|on) )?(?:other|remaining) (?:week)?days?\b|\b(?:the )?(?:rest|remainder) of the (?:working )?week\b", re.I)
_ALSO = re.compile(r"\b(?:also|too|as well|additionally|plus|another)\b", re.I)
_PAUSE = re.compile(r"\b(?:lunch|breaks?|pause|closed)\b[^.;:]{0,25}$", re.I)
_A_DATE = re.compile(r"\b(?:the )?\d{1,2}(?:st|nd|rd|th)\b[^,;]{0,20}$", re.I)
_LISTED = re.compile(r"[\s,/&()]*(?:\b(?:and|or)\b)?[\s,/&()]*")


def _pieces(text: str) -> tuple[list[dict], list[tuple]]:
    """The days and the stretches of hours a text names, in its order, and its breaks."""
    out, pauses = [], []
    for start, end, a, b in _spans(text):
        if _PAUSE.search(text[:start]):
            pauses.append((a, b))
        elif not _A_DATE.search(text[:start]):               # ("on the 24th only 09:00-12:00" says nothing about the weeks)
            out.append({"at": start, "end": end, "hours": (a, b)})
    taken = [(start, end) for start, end, _, _ in _spans(text)]
    for m in _TILL.finditer(text):
        t = _seconds(*m.groups()) if m.group(2) or m.group(3) else None
        if t and not any(a <= m.start() < b for a, b in taken) and not any(x["at"] - 1 <= m.start() < x["end"] or m.start() <= x["at"] < m.end() for x in out) and not _A_DATE.search(text[:m.start()]):
            out.append({"at": m.start(), "end": m.end(), "hours": (None, t)})
    days = [(m.start(), m.end(), kind) for kind, at in (("every", _EVERY), ("others", _OTHERS)) for m in at.finditer(text)]
    days += [(m.start(), m.end(), "named") for at in (_RANGE, _ONE, _WORKDAYS, _WEEKEND) for m in at.finditer(text)]
    last = None
    for start, end, kind in sorted(days, key=lambda x: (x[0], -x[1])):
        if last and start < last["end"]:
            continue
        if last and last["kind"] == kind == "named" and _LISTED.fullmatch(text[last["end"]:start]):       # "Monday, Wednesday and Friday" is one group
            last["end"] = end
            continue
        last = {"at": start, "end": end, "kind": kind}
        out.append(last)
    return sorted(out, key=lambda x: x["at"]), pauses


def _blocks(text: str) -> list[list] | None:
    """"Monday and Friday from 10:00 to 12:00, and Tuesday from 14:00 to 16:00": for each day its own hours, one or more stretches. None when
    the text has not at least two stretches of hours, or they are not in our clock, or it is not clear which belong to which days. (Blind
    practice week 7: every day had the hours of the first.)"""
    got, _ = _pieces(text)
    zone = _ZONE.search(text)
    if sum("hours" in x for x in got) < 2 or _OTHER_ZONE.search(text) or _CITY.search(text) or zone and zone.group(1):
        return None
    named = {d for x in got if x.get("kind") == "named" for d in _days(text[x["at"]:x["end"]])}
    for x in got:
        if "kind" in x:
            x["days"] = set(range(7)) if x["kind"] == "every" else _days(text[x["at"]:x["end"]]) if x["kind"] == "named" else set(range(5)) - named
    runs, before = [], []                                   # each run of stretches with the day groups before it; the groups after the last one
    for x in got:
        if "days" in x:
            before.append(x)
        elif runs and not before and "hours" in x:
            runs[-1][1].append(x)
        else:
            runs.append((before, [x]))
            before = []
    groups, bound = [], None                                # [(days, stretches, beside what holds already)]
    if before:                                              # "10:00-12:00 on Monday and 14:00-16:00 on Tuesday": the days stand behind the hours
        if runs[0][0]:
            bound = set().union(*(x["days"] for x in runs[0][0]))
        behind = [r[0] for r in runs[1:]] + [before]
        if not all(behind):
            return None
        groups = [(set().union(*(x["days"] for x in d)), s) for d, (_, s) in zip(behind, runs)]
    else:
        for i, (d, s) in enumerate(runs):
            if i == 0 and not d and len(runs) > 1 and len(runs[1][0]) > 1:          # "09:00-17:00, Monday to Thursday; on Friday until 13:00"
                d, runs[1] = runs[1][0][:-1], (runs[1][0][-1:], runs[1][1])
            elif len(d) > 1 and d[-1]["days"] < set().union(*(x["days"] for x in d[:-1])):       # "only Monday and Thursday; Thursday 09:00-11:00"
                bound, d = set().union(*(x["days"] for x in d[:-1])) | (bound or set()), d[-1:]
            if bound and any(x["kind"] == "others" for x in d):
                d = [{"days": bound - set().union(*(g[0] for g in groups))}]
            groups.append((set().union(*(x["days"] for x in d)) if d else set(range(7)), s))
    out, held, start = [[] for _ in range(7)], [], 0
    for days, stretches in groups:
        days = days & bound if bound else days
        also = _ALSO.search(text[max([x["end"] for x in got if x["end"] <= stretches[0]["at"] and "hours" in x] or [0]):stretches[-1]["end"] + 12])
        fresh = not also and any(days & h and days != h for h in held)               # its own hours, in place of those said for more days
        for s in stretches:
            a, b = s["hours"]
            start = a if a is not None else start
            for d in days:
                out[d] = ([] if fresh else out[d]) + [(start, b)]
            fresh = False
        held.append(days)
    return [sorted(set(x)) for x in out]


def _wrapped(blocks: list[list]) -> list[list]:
    """"Between 18:00 and 08:00": the evening and the morning of a day."""
    return [sorted(y for a, b in x for y in ([(a, b)] if a < b else [(0, b), (a, 86400)])) for x in blocks]


def _gaps(blocks: list[list]) -> list[list]:
    return [[(a[1], b[0]) for a, b in zip(x, x[1:]) if a[1] < b[0]] for x in blocks]


def _edges(text: str) -> tuple[int | None, int | None]:
    """(nothing before, nothing after) in a sentence that forbids; the other way round in one that allows."""
    before = after = None
    if not _NO.search(text) and not _ONLY.search(text):    # "outreach stops at 18:00", "calls start at 10:00": a limit without a no
        for word, h, m, half in _STARTS.findall(text):
            t = _seconds(h, m, half) if m or half else None
            if t is not None:
                before, after = (t, after) if word.lower().startswith("start") else (before, t)
    for x in _EDGE.finditer(text):
        word, h, m, half, mark = x.groups()
        t = _seconds(h, m, half) if m or half or mark else None
        if t is not None and not (m or half) and int(h) <= 7 and word.lower() not in ("before", "earlier than"):          # "or after 5 UTC": five in the afternoon
            t += 12 * 3600
        if t is None and re.match(r"\s*(?:[.,;:!]|$|or\b|and\b)", text[x.end():]) and not (m or half):     # "never before 8", "not after 5"
            early = word.lower() in ("before", "earlier than")
            t = int(h) * 3600 if (5 <= int(h) <= 11 if early else 13 <= int(h) <= 23) else (int(h) + 12) * 3600 if not early and 3 <= int(h) <= 10 else None
        if t is not None:
            before, after = (t, after) if word.lower() in ("before", "earlier than") else (before, t)
    return before, after


# "Calls only 10:00-16:00 and emails only 9:00-17:00": two limits of two kinds
_NEXT_KIND = re.compile(r"\s*(?:,|;|\band\b|\bbut\b)\s*(?:and\s+|but\s+)?(?=(?:(?:no|never|only) )?(?:e-?mails?|mails?|messages?|calls?|meetings?|demos?)\b)", re.I)


def _about(sentence: str, word: re.Pattern) -> str:
    """The part of a sentence that speaks of one kind of thing, when each of its parts has hours of its own."""
    parts = _NEXT_KIND.split(sentence)
    ours = [p for p in parts if word.search(p)]
    return " and ".join(ours) if len(parts) > 1 and ours and len(ours) < len(parts) and all(_spans(p) or _edges(p) != (None, None) for p in parts) else sentence


def _plain(sentence: str) -> str:
    """"Weekdays 09:00-17:00 except Wednesday 09:00-12:00": the exception is only other hours for a day."""
    m = _BUT.search(sentence)
    head, tail = (sentence[:m.start()], sentence[m.end():]) if m else (sentence, "")
    return f"{head.rstrip(' ,')}, {tail.lstrip()}" if m and not _NO.search(sentence) and _spans(head) and _days(tail) and (_spans(tail) or _TILL.search(tail)) else sentence


_SOME_DAYS = rf"(?:{_DAY}|(?i:the weekends?|weekends?))"
_SHUT_ON = re.compile(rf"[,;]?\s*(?:(?i:and|but)\s+)?(?i:we are\s+)?\b(?i:closed|shut|nothing|none|not open)\s+(?i:on\s+|at\s+|over\s+)?({_SOME_DAYS}(?:\s*(?:,|/|&|-|–|(?i:and|or|to)\b)\s*(?i:on\s+)?{_SOME_DAYS})*)(?!\s*(?i:from |between |only |until |till )?\d)")
_DAY_SHUT = re.compile(rf"[,;]?\s*(?:(?i:and|but|on)\s+)*({_SOME_DAYS}(?:(?:\s*,\s*{_SOME_DAYS})*\s*(?:&|(?i:and|to)\b)\s*{_SOME_DAYS}|\s*[-–/]\s*{_SOME_DAYS})?)\s+(?i:is |are |we are )?(?i:closed|shut|off)\b")
_LUNCH = re.compile(r"\b(?:closed|shut|free|off|away)\s+(?:for|at|over)\s+(?:a\s+)?lunch\b", re.I)
_SHUT_WORD = re.compile(r"\b(?:closed|shut|nothing)\b", re.I)
_BUT_THAT_DAY = re.compile(rf",?\s*\b(?i:but|and)\s+(?i:on\s+)?({_DAY}(?:\s*(?:,|(?i:and|or)\b)\s*{_DAY})*)\s+(?i:not|never)\s+(?=(?i:before|after)\b)")


def _shut(sentence: str) -> tuple[str, set[int]]:
    """"Monday to Thursday 09:00-17:00, closed on Fridays" without the closed days, and those days. The word closed beside open hours
    once turned the open hours into the closed ones (Claude Fable's second reading)."""
    text, days = _BUT_THAT_DAY.sub(r", never on \1 ", _LUNCH.sub("lunch break", sentence)), set()
    for at in (_SHUT_ON, _DAY_SHUT):
        for m in list(at.finditer(text)):
            rest = text.replace(m.group(0), " ", 1)
            if _spans(rest):
                days |= _days(m.group(1))
                text = rest
    parts = re.split(r"(\s*[,;]\s*|\s+(?=(?i:and|but)\s+(?i:(?:we )?are |the \w+ is |otherwise )?(?i:closed|shut|nothing)\b))", text)
    for i in range(0, len(parts), 2):                      # "closed on public holidays", "all other days closed", "closed 12:00-13:00": beside open hours these only take away
        if _SHUT_WORD.search(parts[i]) and _spans("".join(parts[:i] + parts[i + 1:])):
            if _spans(parts[i]):
                parts[i] = _SHUT_WORD.sub("lunch break", parts[i])
            elif i:
                days |= _days(parts[i])
                parts[i - 1:i + 1] = ["", ""]
    return _only_beside("".join(parts), days)


_STARTER = re.compile(r"\W*(?:(?:and|but)\s+)?(?:never|on no|not|no|only|don['\u2019]?t|do not|avoid)\b", re.I)          # (these begin a limit of their own, see `_CLAUSE`)
_BARE_NO = re.compile(r"\W*(?:(?:and|but|so|then|there (?:are|is)|we (?:take|do)|i (?:take|do)|please)\s+)*(?:never|no|not|nothing|don['\u2019]?t|do not)(?:\s+(?:any|a|us|me|please|calls?|meetings?|demos?|e-?mails?|mails?|messages?|write|send|book|take|then|for|(?:in|at|during) (?:that|this|those|these) (?:time|hours?)))*\W*", re.I)
_MORE = re.compile(r"\b(?:earlier|later|longer|before|after|others?|else|outside|more|move|change|lunch|noon|midday|without|about|mornings?|afternoons?|early|late|between)\b", re.I)
# the part with the hours speaks of calls, mails or being open; or it is only days and hours
_SPEAKS_OPEN = re.compile(r"\b(?:open|otherwise|only|reachable|available|fine|good|ok|okay|best|welcome|possible|(?:opening|office|working|business) hours|hours are)\b", re.I)
_BUSY = re.compile(r"\b(?:lunch|breaks?|pause|busy|away|asleep|(?:is|are|am|be|['\u2019](?:s|re|m)) out|out of|(?:is|are) off|empty|gone|on (?:site|the road)|(?:in|at|our|a|every) (?:\w+ )?meeting)\b", re.I)
_DENIES = re.compile(r"\b(?:call\w*|answer\w*|pick\w*|talk\w*|reach\w*|phones?|speak\w*|meet\w*|demos?|read\w*|writ\w*|e-?mail\w*|mail\w*|messages?|respond\w*|possible|available|then|time|come|there|in)\b", re.I)
_NO_TROUBLE = re.compile(r"\b(?:no|not a|not any) (?:problem|issue|trouble|limit|difference)\b|\b(?:not|\w+n['\u2019]t) mind\b", re.I)
_A_YEAR_DATE = re.compile(r"\d|\b(?:january|february|march|april|may|june|july|august|september|october|november|december|this|next)\b", re.I)
_OPEN_AGAIN = re.compile(r"\b(?:otherwise|else|open|available|only)\b", re.I)
_A_TIME_OFF = re.compile(r"\b(?:holidays?|christmas|easter|new year|nights?|evenings?|weekends?)\b", re.I)


def _is_open(part: str) -> bool:
    """These hours are the ones for calls or mails, and not what somebody does at that time ("we are on the road 08:00-12:00")."""
    if _BUSY.search(part):
        return False
    bare = _SPAN.sub(" ", part)
    for at in (_RANGE, _ONE, _WORKDAYS, _WEEKEND, _EVERY, _ZONE, re.compile(r"\b(?:from|to|until|till|between|and|on|in|the|is|are|every|each|week)\b", re.I)):
        bare = at.sub(" ", bare)
    return bool(_CALL.search(part) or _WRITE.search(part) or _SPEAKS_OPEN.search(part) or not re.search(r"\w", bare))


def _forbidden(part: str, no: str) -> str:
    """"The owner is on site 09:00-12:00 on Mondays" + "nobody takes calls then": never calls Monday 09:00-12:00."""
    if _OTHER_ZONE.search(part) or _CITY.search(part):
        return ""
    what = {"calls" for _ in _CALL.findall(no)} | {"mails" for _ in _WRITE.findall(no)}
    clock = " and ".join(f"{a // 3600:02d}:{a % 3600 // 60:02d}-{b // 3600:02d}:{b % 3600 // 60:02d}" for _, _, a, b in _spans(part))
    shift = _ZONE.search(part)
    return f"never {' and '.join(sorted(what))} {' and '.join(NAMES[d].capitalize() for d in sorted(_days(part)))} {clock} {shift.group(0) if shift else ''}"


def _only_beside(text: str, days: set[int]) -> tuple[str, set[int]]:
    """A no in another part of the sentence than the hours. Beside open hours ("calls Monday to Friday 09:00-17:00, nobody is in on Saturdays", "...,
    I cannot do earlier") it does not forbid these: it closes the days it names, or says nothing about the week. Behind what somebody does at a time
    ("we are on the road 08:00-12:00, I can't take calls") it forbids that time. What is not clear is left to the agents: the text is then empty.
    (Claude Fable's fourth and fifth reading: each of the two had been taken for the other.)"""
    if _BUT.search(text):
        return text, days
    parts = re.split(r"(\s*[,;]\s*|(?<!\d):\s+|\s+(?=(?i:and|but|so)\s+(?:(?!(?:and|but)\b|\d)[\w'\u2019]+\s+){0,3}?(?i:never|not|nobody|cannot|can['\u2019]?t|don['\u2019]?t|won['\u2019]?t|\w+n['\u2019]t|nothing|closed)\b))", text)
    said = lambda i: _spans(parts[i]) and not _NO.search(parts[i])
    plain = lambda i: _DENIES.search(parts[i]) and not (_days(parts[i]) or _A_TIME_OFF.search(parts[i]) or _MORE.search(parts[i]) or _NO_TROUBLE.search(parts[i]))
    for i in range(2, len(parts), 2):                      # what somebody does at a time, and the no behind it
        if said(i - 2) and not _is_open(parts[i - 2]) and _NO.search(parts[i]) and not _spans(parts[i]) and _edges(parts[i]) == (None, None):
            if not plain(i):
                if any(said(k) and _is_open(parts[k]) for k in range(0, len(parts), 2)):
                    continue                               # ("weekdays 09:00-17:00, lunch 12:00-13:00, no calls on Friday")
                return "", days
            time, no = parts[i - 2], parts[i]
            for k in range(i + 2, len(parts), 2):          # "... we can't take calls and don't read mails then"
                if not _NO.search(parts[k]) or _spans(parts[k]) or not plain(k):
                    break
                no, parts[k], parts[k - 1] = f"{no} {parts[k]}", "", ""
            parts[i - 2], parts[i] = _forbidden(time, no), " "
    at = next((i for i in range(0, len(parts), 2) if said(i)), None)
    if at is None:
        return "".join(parts), days
    ours, gone = parts[at], set()
    for i in range(0, len(parts), 2):
        if i == at or not _NO.search(parts[i]) or _edges(parts[i]) != (None, None):
            continue
        if i < at and (_BARE_NO.fullmatch(parts[i]) or not (_WRITE.search(ours) or _CALL.search(ours) or _OPEN_AGAIN.search(ours) or
                       (_RANGE.search(ours) or _WORKDAYS.search(ours)) and (_days(parts[i]) or _A_TIME_OFF.search(parts[i])))):
            return text, days                              # "never, under any circumstances, call between 12:00 and 13:00", "never on Monday, Wednesday or Friday between 12:00 and 13:00": one limit
        if i > at and _BARE_NO.fullmatch(parts[i]):         # "between 12:00 and 13:00, no calls please"
            return f"never {text}" if not _NO.match(text) else text, days
        if _spans(parts[i]):
            if i > at and not _STARTER.match(parts[i]):     # "the lunch hour 12:00-13:00 is kept free"
                parts[i] = "never " + _NO.sub(" ", parts[i])
        elif i > at and not _STARTER.match(parts[i]) and plain(i) and i - 2 not in gone:
            return "", days                                # "from 12:00 to 16:00 calls are forwarded, nobody picks up": not clear which it is
        elif i < at or not _STARTER.match(parts[i]):
            days = days if _NO_TROUBLE.search(parts[i]) or _A_YEAR_DATE.search(parts[i]) else days | _days(parts[i])
            parts[i] = ""
            parts[i - 1 if i else 1] = " "
            gone.add(i)                                    # (a no that goes on: "the buyers don't work on Saturdays and wouldn't read them")
    return "".join(parts).strip(), days


def _own_hours(sentence: str) -> tuple[str, str] | None:
    """"09:00-13:00 Mon-Wed and 13:00-17:00 Thu-Fri, except Wednesday 09:00-11:00": the rule, and the day that has other hours."""
    m = _BUT.search(sentence)
    head, tail = (sentence[:m.start()], sentence[m.end():]) if m else (sentence, "")
    return (head, tail) if m and not _NO.search(sentence) and _spans(head) and _days(tail) and _spans(tail) and not _ALSO.search(tail) else None


def _limit(sentence: str) -> list | None:
    """The seven days one sentence allows, with the days it closes and the ones that have hours of their own."""
    sentence, shut = _shut(sentence)
    two = _own_hours(sentence)
    if two:
        week, own = _limit_said(two[0]), _limit_said(f"only {two[1]}")
        week = [own[d] if own and d in _days(two[1]) else week[d] for d in range(7)] if week else None
    else:
        week = _limit_said(sentence)
    return [None if d in shut else (week or [FULL] * 7)[d] for d in range(7)] if shut else week


def _limit_said(sentence: str) -> list | None:
    """The seven days one sentence allows, or None when it does not limit them. A sentence with two limits is read as two; an
    exception ("no mails at the weekend, except replies") does not lift the limit: a mail that waits is the smaller mistake."""
    but = re.search(r",?\s*\b(?:but|though|however)\b(?=[^.;]*\b(?:any ?time|whenever|at all hours|round the clock)\b)", sentence, re.I)
    if but and _NO.search(sentence[:but.start()]) and _days(sentence[but.end():]):          # "no calls Monday to Friday, but calls any time Saturday"
        return _limit_said(sentence[:but.start()])
    if re.search(r"\b(?:but|though|however|still)\b[^.;]*\b(?:any ?time|whenever|at all hours|round the clock)\b", sentence, re.I) and not _NO.search(re.split(r"\b(?:but|though|however|still)\b", sentence, flags=re.I)[-1]):          # "the office is open nine to five, but write any time"
        return None
    if _NOT_THIS.search(sentence) or _A_POINT.search(_RANGE.sub(" ", sentence)) or _one_kind(sentence):
        return None
    sentence = _plain(sentence)
    m = _BUT.search(sentence)
    if m:
        head, tail = sentence[:m.start()], sentence[m.end():]
        if _NOT_OURS.search(head):
            return None
        first = _clauses(head)
        if _NO.search(head):                                # "no calls outside 9-17" allows the rest; "no calls on Fridays, except ..." does not
            left = _clause("only " + tail) if not _ONLY.search(head) and len(_spans(tail)) == 1 and not _days(tail) else None
            if first and left and _spans(head) == [] and _edges(head) == (None, None):          # "no calls on Fridays, except between 10:00 and 12:00"
                return [left[d] if first[d] is None else first[d] for d in range(7)]
            return first if first else _clause("only " + tail) if not _ONLY.search(head) else None
        if _ANY.search(head) or (_ONLY.search(head) and first):
            hole = _clause("not " + tail)
            return _together([x for x in (first, hole) if x]) if first or hole else None
        return None
    return None if _NOT_OURS.search(sentence) else _clauses(sentence)


def _clauses(sentence: str) -> list | None:
    parts = _CLAUSE.split(sentence)
    for i, p in enumerate(parts):                          # "not on weekends or after 19:00": two limits, not one on weekends
        two = re.match(r"(.*?)\s+(?:or|nor)\s+(?=(?:before|after|earlier|later)\b)(.*)$", p, re.I | re.S)
        if two and _NO.search(two[1]) and _days(two[1]) and _edges(two[1]) == (None, None) and _span(two[1]) is None:
            parts[i:i + 1] = [two[1], "not " + two[2]]
            break
    # "do not write before 8 and not after 19": one limit in two parts, read together below; "only to the decider, not to engineers": none
    got = [x for p in parts for x in [_clause(p)] if x]
    return _together(got) if got else None


# "a call has to end by 12:00 or start at 13:30 or later", "only before 12:00 or after 13:30": one break, with time open on both sides of it
_BREAK = re.compile(rf"\b(?:(?:end|ends|finish|finishes|stop|stops|over|done)\s+(?:by|before|at)|before|until|till|up to)\s+{_CLOCK}\s*(?:utc|gmt)?,?\s+(?:or|and)\s+(?:only\s+|again\s+)?"
                    rf"(?:(?:to\s+)?(?:start|starts|begin|begins)(?:\s+(?:again\s+)?(?:at|after|from))?|after|from)\s+{_CLOCK}", re.I)


def _break(clause: str) -> list | None:
    """The hours of a break in the middle of the day, for each of the seven days (None: no break), or None when the clause names none."""
    m = _BREAK.search(clause)
    if m and not _NO.search(clause):
        a, b = _seconds(*m.groups()[:3]), _seconds(*m.groups()[3:])
    elif not m and _NO.search(clause) and not _ONLY.search(clause) and _span(clause):
        a, b = _span(clause)
    elif not m and _ONLY.search(clause) and len(_spans(clause)) == 1 and _span(clause)[0] > _span(clause)[1]:          # "only between 23:00 and 01:00": the rest of the day is closed
        b, a = _span(clause)
    else:
        return None
    days, zone = _days(clause), _ZONE.search(clause)
    if a is None or b is None or a >= b or zone and zone.group(1) or _OTHER_ZONE.search(clause) or _CITY.search(clause) or _FEW.search(clause) or _ONE_CUSTOMER.search(clause):
        return None
    return [(a, b) if not days or d in days else None for d in range(7)]


def _breaks_of(clause: str) -> list[list] | None:
    """The breaks of a clause with two or more stretches of hours: the time between them, or, where it forbids, the stretches themselves."""
    blocks = None if _FEW.search(clause) or _ONE_CUSTOMER.search(clause) else _blocks(clause)
    if blocks and _NO.search(clause) and not _ONLY.search(clause):
        return _wrapped(blocks)
    gaps = _gaps(blocks) if blocks and all(a < b for x in blocks for a, b in x) else None
    pauses = [] if _OTHER_ZONE.search(clause) or _CITY.search(clause) or _FEW.search(clause) or _ONE_CUSTOMER.search(clause) else _pieces(clause)[1]
    return [x + [p for p in pauses if p[0] < p[1]] for x in gaps or [[]] * 7] if gaps or pauses else None


_PLAIN_UTC = re.compile(r"\b(?:UTC|GMT)\b(?!\s?[+-]\s?\d)")
_AWAY_WORDS = re.compile(r"\b(?:away|closed|shut(?! (?:the|a|our|this|that) )|out of (?:the )?office|on (?:holiday|leave|vacation)|travell?ing|not (?:here|in|available|around)|unavailable|unreachable|(?:whole|entire) day off)\b", re.I)
# "on the 22nd truck 2 goes away for its annual test": a machine is away, and the owner answers the phone
_A_THING = re.compile(r"\b(?:trucks?|vans?|lorr(?:y|ies)|cars?|vehicles?|trailers?|boats?|bikes?|machines?|shredders?|press(?:es)?|ovens?|kilns?|kits?|units?|tools?|printers?|scanners?|servers?|systems?|websites?|calendars?|lifts?|cranes?|forklifts?|equipment|"
                      r"roads?|bridges?|motorway|line|gear|stock|samples?)(?:\s+(?:\d+|[A-Z]))?\s+(?:(?:is|are|was|were|will be|be|goes|go|going|will go|has to go|have to go|must go|stays?|gets?|may be)\s+)+(?:\w+\s+)?$", re.I)


# "I'm off on Friday", "Marisol takes Mondays off" (not: "the pilot is off", "20% off", "I am off to the fair")
_OFF = re.compile(r"(?:\b(?:i|we|he|she|they)(?:['\u2019](?:m|re|s|ll be)| am| are| is| will be)|(?-i:\b(?!It|That|This|Everything|Nothing|Which|What|Here|There)[A-Z]\w+)(?:['\u2019]s| is| will be))\s+(?:(?:also|always|usually)\s+)?off\b(?!\s+(?:to|the|with)\b)|"
                  r"\b(?:we|(?:the|our) (?:office|shop|workshop|company|business|yard))\s+(?:will\s+|also\s+)?(?:close|closes|shuts?)\b(?=\s+(?:on|from|for|over|during|all|in|between|down)\b)(?![^.;]*\b(?:at|early|by)\b)|"          # ("We close for stocktaking on 21 September")
                  r"\b(?:take|takes|taking|have|has|having|got)\s+(?:(?!\d+ (?:dollars|euros|pounds|usd|percent))[\w,]+\s+){1,6}off\b(?!\s+(?:the|your|our)\b)", re.I)


_NOT_AT_ALL = re.compile(r"(?:\b(?:not|never|no longer|hardly|rarely|(?:nobody|no one|none of us) (?:is|will be))|n['\u2019]t)\s+(?:\w+\s+)?$", re.I)          # "I am not away on Friday"


class _Away:
    """Somebody is away, or a place is closed (not: a machine)."""

    @staticmethod
    def search(s: str) -> re.Match | None:
        return next((m for m in _AWAY_WORDS.finditer(s) if not _A_THING.search(s[:m.start()]) and not _NOT_AT_ALL.search(s[:m.start()])), None) or _OFF.search(s) or _NOBODY_IN.search(s)


_AWAY = _Away
_TO, _RUNS_ON = re.compile(r"\s*(?:to|until|till|through|thru|-|\u2013|\u2014)\s*", re.I), re.compile(r"\b(?:from|since|as of|as from|starting(?: on)?|beginning(?: on)?)\s*(?:the\s*)?$", re.I)
_LINK = r"(?:,\s*(?:and|or|&)?|and|&|or)"
_MORE_DAYS = re.compile(rf"((?:(?<![\d/.:-])\b\d{{1,2}}(?:st|nd|rd|th)?\s*{_LINK}\s*(?:the\s*)?)+)$", re.I)                    # "on 24, 25 and 26 December"
_DAYS_AFTER = re.compile(rf"((?:\s*{_LINK}\s*(?:the\s*)?\d{{1,2}}(?:st|nd|rd|th)?(?![\d:/.]*\d|\s*(?:am|pm|o'clock|utc|gmt|h\b|{'|'.join(m[:3] for m in dates.MONTHS)})))+)", re.I)          # "September 19, 21 and 23"
_LAST_AFTER = re.compile(rf"\s*(?:-|\u2013|to|until|till|through)\s*(?:the\s*)?(\d{{1,2}})(?:st|nd|rd|th)?(?![\d:/.]*\d|\s*(?:am|pm|o'clock|utc|gmt|h\b|{'|'.join(m[:3] for m in dates.MONTHS)}))", re.I)          # "September 19 to 21"
_FIRST_OF_TWO = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s*(?:-|\u2013|to|until|till|through)\s*(?:the\s*)?$", re.I)


def _named_dates(s: str) -> list:
    return [m for m in dates._DATE.finditer(s) if m["iso"] or m["a"] or m["d1"] or m["d2"]]


# "Tuesday the 19th", "the first Monday of the month": one day of a month, and not that day of every week
_ONE_OF_A_MONTH = re.compile(rf"\b(?P<wd>{_DAY}),?\s+the\s+(?P<n>\d{{1,2}})(?:st|nd|rd|th)\b(?!\s+(?:of\s+)?(?i:{'|'.join(m[:3] for m in dates.MONTHS)}))|"
                             rf"\b(?P<nth>(?i:first|second|third|fourth|last|1st|2nd|3rd|4th))\s+(?P<wd2>{_DAY})\s+(?i:of|in)\s+(?:(?i:the|each|every|a|any)\s+(?i:month)|(?P<mon>(?i:{'|'.join(dates.MONTHS)})))\b|"
                             r"\b(?P<count>(?i:first|second|third|last|\d{1,2}(?:st|nd|rd|th)))(?:\s+(?i:calendar\s+)?(?P<what>(?i:day|week|(?:working|business) day|weekday)))?\s+(?i:of|in)\s+(?i:the|each|every|a|any)\s+(?i:month)\b")
_MONTH = "|".join(m.capitalize() for m in dates.MONTHS)
# "no calls throughout November": the whole of a month, or of two
_WHOLE_MONTH = re.compile(rf"\b(?P<p>(?i:in|during|throughout|until|till|before|over|for|all of|all|all through|whole of|entire(?: month of)?|month of|from|between))\s+(?P<m>{_MONTH})\b(?:\s+(?P<y>\d{{4}}))?(?!\s*\d)"
                          rf"(?:\s*(?P<to>(?i:to|until|till|through|and|or|,|-|\u2013))\s*(?P<m2>{_MONTH})\b(?:\s+(?P<y2>\d{{4}}))?(?!\s*\d))?")


# "no calls on the 25th", "away from the 25th to the 27th": the next such day
_BARE_DAY = re.compile(r"\b(?P<p>on|from|between) the (?P<n>\d{1,2})(?:st|nd|rd|th)\b(?:\s*(?P<to>to|until|till|through|and|or|,|-|\u2013)\s*(?:on )?(?:the )?(?P<n2>\d{1,2})(?:st|nd|rd|th)\b(?P<more>(?:\s*(?:,|and|or|&)\s*(?:(?:and|or)\s+)?(?:on )?(?:the )?\d{1,2}(?:st|nd|rd|th)\b)*))?"
                       rf"(?!\s+(?:of|in|floor|street|avenue|call|customer|time|attempt|try|letter|{_MONTH})\b)", re.I)


def _bare_days(s: str, today: date, said: date | None = None) -> list[date]:
    """said: the day on which the rule was said; nobody knows it: the 25th of each month that may be meant."""
    out = []
    for m in () if _named_dates(s) or _ONE_OF_A_MONTH.search(s) else _BARE_DAY.finditer(s):
        for first in [d for k in range(62 if said else 75) for d in [(said or today) + timedelta(days=k)] if d.day == int(m["n"])][:1 if said else None]:
            last = next((d for k in range(1, 62) for d in [first + timedelta(days=k)] if d.day == int(m["n2"])), first) if m["n2"] else first
            if said and not m["n2"] and m["p"].lower() == "from":
                last = first + timedelta(days=dates.MOST_DAYS)
            two = m["n2"] and m["to"].lower() in ("and", "or", ",") and m["p"].lower() != "between"
            more = [d for n in re.findall(r"\d+", m["more"] or "") for d in [next((d for k in range(1, 62) for d in [first + timedelta(days=k)] if d.day == int(n)), None)] if d]          # ("the 20th, 21st and 22nd")
            out += [*([first, last] if two else [first + timedelta(days=k) for k in range((last - first).days + 1)]), *more]
    return out


# the words of a sentence that closes days and says nothing else: "Please send no e-mails to anybody in January, I am on holiday"
_PLAIN_WORDS = set("no not never nor none nobody nothing anything one do don don't doesn't won't can't cannot can isn't aren't please any anybody anyone everybody everyone more further new sales cold all every each whole entire e-mail e-mails email emails mail mails letter letters message messages "
                   "outreach call calls called calling meeting meetings demo demos slot slots appointment appointments write writes writing written send sends sent sending contact contacting go goes going out leave leaves to customers customer prospects prospect them book booked booking taking having got take taken takes place placed hold held "
                   "schedule scheduled make made have has we i i'm we're i'll we'll he he's she she's they am are is be will must may should shall want away closed close closes shut shuts down off the our my a an of office shop workshop company firm business holiday holidays leave vacation travelling traveling travel here in on at during until till "
                   "from to through throughout over for between before after since as starting beginning and or also either month months week weeks day days date dates year both this that's next coming then there time times long how half back also only just part public bank "
                   "utc gmt our's owner boss manager team everything nothing work works working available unavailable unreachable around skip avoid stop pause keep free clear sorry again yet still so now today owner's local mine own hours hour morning afternoon evening noon midday lunch out's whatsoever at all period entirely".split())
_WHY = re.compile(r"\s*[,;:()]\s*|\s+[-\u2013\u2014]\s+|\s+(?=(?:because|since|as|while|so|when|if)\s+(?!of\b|from\b|\d|the \d)|(?:because of|due to|owing to|on account of|thanks to)\b|(?:during|while) (?:the|our|my|we|i|they)\b(?! (?:week|month|day|night|first|last|whole|entire|period)s?\b))", re.I)


# "Marisol Vega is away", "my wife and I are on holiday"
_WHO_IS_AWAY = re.compile(r"^\W*(?:[A-Z][\w'\u2019-]+(?: [A-Z][\w'\u2019-]+)?|[Mm]y \w+)(?:\s+and\s+(?:I|[Mm]y \w+|[A-Z][\w'\u2019-]+(?: [A-Z][\w'\u2019-]+)?))?(?=\s+(?:is|are|will|has|have|takes?|goes|go)\b)")
# "nobody is in on Friday 22 September", "there is no one here on the 22nd"
_NOBODY_IN = re.compile(r"\b(?:nobody|no one|none of us)(?:['\u2019]s| is| are| will be)? (?:in|here|around|available|there|at work|working|works?|at the (?:office|shop|workshop))\b", re.I)


def _plain_part(s: str, about: str) -> str:
    """The parts of a sentence that say when nothing goes out, or no call may be, and nothing else; "" when there is none. "Never write that we can start in January", "no mails about the
    old price in January" and "not more than three mails per customer in January" are about what is written (the twelfth reading: each closed the whole month)."""
    out, s = [], re.sub(r"\b(away|closed|closes?|shut|shuts|off|out|holiday) for (?!(?:the )?(?:whole|all|two|three|four|\d|rest|customers?|prospects?|anybody|anyone)\b)(?:[a-z]+\s+){1,3}?(?=(?:on|in|from|until|till|during|between|all|the whole|this|next)\b)", r"\1 ", s, flags=re.I)          # ("closed for stocktaking on the first Monday")
    for p in _WHY.split(s):
        gone = _AWAY.search(p) if about == "call" else None      # (whoever is away is away, whatever for: "We are closed on 22 September for stocktaking", "I am away visiting suppliers from 25 to 27 September")
        words = dates._DATE.sub(" ", _ONE_OF_A_MONTH.sub(" ", _WHO_IS_AWAY.sub(" ", p) if about == "call" and not re.search(r"\b(?:closed|shut)\b", p, re.I) else p) if not gone else dates._DATE.sub(" ", _WHO_IS_AWAY.sub(" ", p[:gone.end()]) if not re.search(r"\b(?:closed|shut)\b", p, re.I) else p[:gone.end()]))
        words = [w for w in re.findall(r"[^\W\d_][\w'\u2019-]*", re.sub(rf"\b\d+(?:st|nd|rd|th|am|pm)?\b|\b(?:{_MONTH})\b|{_DAY}", " ", words)) if w.lower().replace("\u2019", "'") not in _PLAIN_WORDS]
        if re.search(r"\bnew (?:customers?|prospects?|companies|teams)\b", p, re.I) or _AWAY_WORDS.search(p) and not _AWAY.search(p):          # ("I am not away in January, call any time")
            continue
        if not words:
            out.append(p)
    said = ", ".join(x for x in out if x.strip())
    no = any(_NO.search(x) and (_WRITE if about == "mail" else _CALL).search(x) for x in out)
    no = no or about == "mail" and _NO.search(said) and re.search(r"\bgo(?:es)? out\b", said, re.I)
    return said if no or about == "call" and _NOBODY_IN.search(said) or about == "call" and _AWAY.search(said) and not re.search(r"\b(?:nobody|no one|never|no longer|customers?|prospects?|was|were)\b|(?:\bnot|n['\u2019]t)\s+(?!here\b|in\b|available\b|around\b)", said, re.I) else ""


def _closes_a_month(s: str, about: str) -> bool:
    s = _plain_part(s, about)
    return bool(_WHOLE_MONTH.search(s) and (_NO.search(s) and (_WRITE if about == "mail" else _CALL).search(s) or about == "call" and _AWAY.search(s)) and
                not (_ONLY.search(s) or _BUT.search(s) or _spans(s) or _edges(s) != (None, None) or _days(s) or _ONE_CUSTOMER.search(s) or _NOT_OURS.search(s) or _FEW.search(s) or _one_kind(s) or is_question(s)))


_KINDS = r"(?:calls|demos|meetings|e-?mails|mails|letters|messages|outreach|mailings)"
_THEM = r"(?:the\s+|our\s+|any\s+|all\s+)?(?:customers?|clients?|prospects?|people|anyone|anybody|everyone|everybody)"
_STOP_IT_ALL = re.compile(rf"^\W*(?:(?:ok|okay|please|also|for now|hello|hi)\W+)*(?:(?:pause|stop|hold(?: off(?: on)?)?|suspend|halt)\s+(?:(?:all|any|every|our|the|these|sales|further|outgoing|more|sending|doing|making)\s+)*(?:{_KINDS}|(?<=all ){_A_KIND})(?:\s*(?:,|and|or)\s*(?:all\s+)?{_KINDS})*(?:\s+(?:going out|to {_THEM}))?|(?:stop|quit|pause|hold off(?: on)?)\s+(?:e-?mailing|mailing|writing to|calling|contacting)\s+{_THEM})"
                         r"(?:\s*,?\s*(?:now|for now|for the moment|for the time being|immediately|at once|right away|please|until (?:further notice|(?:i|we) (?:say|tell|give|let you know)\b[^.!?;,\d]*|you hear (?:from|back from) (?:me|us)\b[^.!?;,\d]*)))*\W*$", re.I)          # "Pause all outreach."


def _stops_until_told(s: str, about: str) -> bool:
    if _STOP_IT_ALL.match(s):
        return bool((_WRITE if about == "mail" else _CALL).search(s) or re.search(r"\bmailings\b" if about == "mail" else r"\bcalling\b", s, re.I))
    said = _UNTIL_I_SAY.sub(" ", s)
    return said != s and bool(_plain_part(said, about)) and not (_ONLY.search(said) or _BUT.search(said) or _spans(said) or _edges(said) != (None, None) or _days(said) or _named_dates(said) or _ONE_CUSTOMER.search(said) or _NOT_OURS.search(said) or _FEW.search(said) or _one_kind(said) or is_question(s))


def _closes_a_bare_day(s: str, about: str) -> bool:
    s = _plain_part(s, about)
    return bool(_BARE_DAY.search(s) and not _named_dates(s) and not _ONE_OF_A_MONTH.search(s) and (_NO.search(s) and (_WRITE if about == "mail" else _CALL).search(s) or about == "call" and _AWAY.search(s)) and
                not (_ONLY.search(s) or _BUT.search(s) or _spans(s) or _edges(s) != (None, None) or _ONE_CUSTOMER.search(s) or _NOT_OURS.search(s) or _FEW.search(s) or _one_kind(s) or is_question(s)))


# "no mails between Christmas and New Year", "no calls for the first two weeks of January": with their dates
_FEASTS = [(re.compile(r"\bbetween christmas(?: day)? and (?:the )?new year(?:['\u2019]?s?(?: day| eve)?)?\b", re.I), "from 25 December to 1 January"), (re.compile(r"\bchristmas eve\b", re.I), "24 December"), (re.compile(r"\bboxing day\b", re.I), "26 December"),
           (re.compile(r"\b(?:over|at|during) christmas\b(?! (?:sale|offer|market|party|card)s?)", re.I), "from 24 December to 26 December"), (re.compile(r"\bchristmas day\b|(?<=\bon )christmas\b|(?<=\buntil )christmas\b|(?<=\bbefore )christmas\b|(?<=\bafter )christmas\b|(?<=\bfrom )christmas\b", re.I), "25 December"),
           (re.compile(r"\bnew year['\u2019]?s eve\b", re.I), "31 December"), (re.compile(r"\bnew year['\u2019]?s day\b|(?<=\bon )(?:the )?new year\b|(?<=\buntil )(?:after )?(?:the )?new year\b|(?<=\bbefore )(?:the )?new year\b|(?<=\bafter )(?:the )?new year\b|(?<=\bto )(?:the )?new year\b", re.I), "1 January")]
_WEEKS_OF = re.compile(rf"\b(?:(?P<p>in|for|during|over|within)\s+)?the\s+(?P<w>first|last|second|third)\s+(?:(?P<n>two|three|2|3)\s+)?(?P<u>weeks?|half)\s+(?:of|in)\s+(?P<m>{_MONTH})\b", re.I)


# "Nothing goes out on Sundays", "never ring before 09:30", "don't bother customers on Sundays": the same in the words that the rest of this file reads
_OTHER_WORDS = [
    (re.compile(rf"\b(?P<when>(?:the\s+(?:first|second|third|fourth|last)\s+)?{_DAY}(?:\s+(?:of|in)\s+(?:(?:the|every|each)\s+)?\w+)?)\s+(?:is|are)\s+(?:always\s+)?(?:closed|off[- ]limits|shut)\s+(?:for|to)\s+(?P<what>(?:sales\s+)?{_A_KIND})\b", re.I), r"no \g<what> on \g<when>"),          # "The third Monday of October is closed for calls"
    (re.compile(rf"\b(?:keep|leave)\s+(?P<when>(?:(?:my|our|the)\s+)?(?:{_DAY}|weekends?)(?:\s+(?:mornings?|afternoons?|evenings?))?)\s+(?:free|clear)\s+(?:of|from)\s+(?P<what>(?:sales\s+)?(?:calls?|meetings?|demos?|e-?mails?|mails?))\b", re.I), r"no \g<what> on \g<when>"),
    (re.compile(r"\bnothing\s+(?:(?:may|should|must|can|will|is to|ever|at all)\s+)*(?:goes out|go out|leaves|leave|goes(?=\s+to\s+(?:customers?|clients?|prospects?|anybody|anyone)\b))\b(?!\s+(?:without|unless|before (?:i|you)\b))", re.I), "no e-mails go out"),
    (re.compile(r"\b(?:do not|don['\u2019]?t|never)\s+(?:disturb|bother|trouble|pester)\s+(?:the\s+|our\s+|any\s+)?(?:customers?|clients?|prospects?|people|anyone|anybody|them)\b", re.I), "no e-mails and no calls"),
    (re.compile(r"\bleave\s+(?:the\s+|our\s+)?(?:customers?|clients?|prospects?|people|everyone|everybody)\s+(?:alone|in peace)\b", re.I), "no e-mails and no calls"),
    (re.compile(r"\b(?:answer|pick up|take|get to|come to|am on|are on)\s+the (?:tele)?phone\b|\banswer (?:phone )?calls\b", re.I), "take calls"),
    (re.compile(r"\b(?P<no>never|not|don['\u2019]?t|only|may|can|please|nobody should)\s+(?:ring|phone|telephone|call up)\b(?:\s+(?:me|us|them|him|her|the office|anyone|anybody|customers?|clients?|prospects?)\b)?(?!\s*(?:number|line|system|calls?)\b)", re.I), r"\g<no> make calls"),
    (re.compile(r"\b(?:you|they|customers?|clients?|people) can (?:reach|get|call|ring|phone) (?:me|us)(?: (?:by|on the) phone)?\b(?=\s+(?:between|from|before|after|until|on|mon|tue|wed|thu|fri|sat|sun|\d))", re.I), "I take calls"),
    (re.compile(r"\b(?:the|our) phones?(?: lines?)? (?:is|are) (?:off|closed|not (?:staffed|answered))\b", re.I), "no calls"),
    (re.compile(r"\b(?:the|our) phones?(?: lines?)? (?:is|are) (?:open|staffed|answered)\b", re.I), "calls are possible"),
]
# "Saturdays are busy here, no calls please", "I have a dentist appointment on 22 September, no calls that day"
_THEN_NONE = re.compile(r"^(?P<when>[^,;:]+?)\s*(?:[,;:]|\s[-\u2013\u2014])\s*(?:(?:so|and|therefore|then|please)\s+)*(?P<none>no\s+(?:more\s+|new\s+|sales\s+)?(?:calls?|demos?|meetings?|e-?mails?|mails?|letters?|messages?|outreach)(?:\s+(?:and|or)\s+(?:no\s+)?(?:calls?|demos?|meetings?|e-?mails?|mails?|letters?|messages?|outreach))?)"
                        r"(?:\s+(?:please|then|at all|on (?:that|those|these) days?|(?:that|those) days?|for me))*\s*[.!]*\s*$", re.I)


def _none_then(s: str) -> str:
    m = _THEN_NONE.match(s)
    if not m or re.search(r"\b(?:if|when|unless|until|before|after|only|calls?|e-?mails?|mails?|never|not|nobody)\b|n['\u2019]t\b", m["when"], re.I) or is_question(m["when"]) or _spans(m["when"]) or _edges(m["when"]) != (None, None):
        return s
    named = _named_dates(m["when"])
    if len(named) == 1 and not re.search(r"\d", m["when"][:named[0].start()] + m["when"][named[0].end():]) and not re.search(r"\b(?:from|since|until|till|to|between)\s*(?:the\s*)?$", m["when"][:named[0].start()], re.I) and not re.match(r"\s*(?:to|until|till|-|\u2013|and)\b", m["when"][named[0].end():], re.I):
        return f"{m['none']} on {named[0][0]}."
    return f"{m['none']} on {' and '.join(DAY_NAMES[d] + 's' for d in sorted(_days(m['when'])))}." if not named and _days(m["when"]) and not re.search(r"\b(?:this|next|coming|first|second|third|last|morning|afternoon|evening|night)s?\b", m["when"], re.I) else s


_ANOTHER_KIND = re.compile(rf"\s*(?:,|;|\band\b|\bbut\b)\s*(?:(?:and|but|also)\s+)*(?=no\s+(?:sales\s+|new\s+)?{_A_KIND}\b)", re.I)


def _each_kind(s: str) -> list[str]:
    """"No calls on Fridays and no letters on Mondays": two rules, each with its own time."""
    m = _ANOTHER_KIND.search(s)
    if not m or not re.match(rf"\W*(?:please\W+)?no\s+(?:sales\s+|new\s+)?{_A_KIND}\b", s, re.I) or not all(_days(p) or _spans(p) or _edges(p) != (None, None) or _named_dates(p) for p in (s[:m.start()], s[m.end():])):
        return [s]
    return [s[:m.start()] + ".", *_each_kind(s[m.end():])]


def _with_dates(text: str) -> str:
    for what, ours in _OTHER_WORDS:
        text = what.sub(ours, text)
    for what, when in _FEASTS:
        text = what.sub(when, text)

    def weeks(m):
        days = calendar.monthrange(2027, dates._month(m["m"]))[1]
        long = 15 if m["u"].lower() == "half" else 7 * {"two": 2, "2": 2, "three": 3, "3": 3}.get((m["n"] or "").lower(), 1)
        first = {"first": 1, "second": 1 + long, "third": 1 + 2 * long, "last": days - long + 1}[m["w"].lower()]
        return f"from {first} {m['m']} to {min(days, first + long - 1)} {m['m']}"
    return _WEEKS_OF.sub(weeks, text) if re.search(r"\b(?:weeks?|half)\b", text, re.I) else text


# "Resume outreach", "you can write to customers again", "e-mails may go out again from Monday": the end of a stop
_AGAIN = re.compile(r"\b(?:resum\w+|restart\w*|re-?open\w*|again|continu\w+|carry on|go on|back on|start (?:up )?writing)\b", re.I)


_GO_ON = re.compile(r"\bunpause\w*|\b(?:the|your|our) (?:pause|stop|hold|break) (?:is|has been) (?:over|lifted|finished|off)\b|\blift(?:ed|ing)? the (?:pause|stop|hold|ban)\b|\bgo ahead (?:with|and)\b|\bstart(?:ing)?\b[^.;,]*\b(?:back )?up\b|"
                    r"\b(?:you|we) (?:can|may|could) (?:now )?(?:send|write|e-?mail|mail|call|go on|carry on|continue)\b[^.;,]*\bnow\b|\bfine to (?:send|write|e-?mail|call)\b", re.I)
# a word about later, about one of them, or about the other direction, ends no stop
_NOT_THE_END = re.compile(r"\b(?:when|once|if|unless|until|till|as soon as|provided|keep|kept|(?:will|['\u2019]ll) (?:tell|let|say)|tell you|not yet|to (?:us|me|our(?!\s+(?:customers?|clients?|prospects?|people)\b))|soon|later|after|before|some ?time|maybe|perhaps)\b", re.I)
_LATER_ON = re.compile(rf"\b(?:(?:from|on|starting|as of|only)\s+)*(?P<d>(?:the\s+)?(?:tomorrow|(?:(?:next|this|coming)\s+)*{_DAY}|\d|{'|'.join(m.capitalize() for m in dates.MONTHS)})[^.!;,]*)")


_ONLY_A_PART = re.compile(rf"\b(?:on|every|each)\s+{_DAY}s\b|\bin the (?:mornings?|afternoons?|evenings?)\b|\b(?:weekends?|weekdays)\b|\b(?:ban|stop|hold|pause)\s+(?:on|of|for)\s+(?!(?:all\s+|the\s+|our\s+)?(?:{_KINDS}|{_A_KIND}|writing|sending|calling))\w+|"
                          r"\b(?:outreach|e-?mails?|mails?|letters?|messages?|calls?|writ(?:e|ing)|send(?:ing)?|call(?:ing)?)\s+(?:to|with)\s+(?!(?:(?:our|the|all|any|your|new|every)\s+)*(?:customers?|clients?|prospects?|people|everyone|everybody|anyone|anybody|them|teams?|companies|firms|leads|buyers)\b)\w+", re.I)


def _end_of_a_stop(s: str, about: str) -> str | None:
    """None: this sentence ends no stop. "": it ends now. Otherwise the words of the day from which it is over."""
    s = re.split(r",?\s+(?:but|except|only not)\b", s)[0]
    kind = _WRITE if about == "mail" else _CALL
    if _ONLY_A_PART.search(s):                               # ("e-mails on Sundays are fine again", "outreach to banks may start again")
        return None
    both = not _WRITE.search(s) and not _CALL.search(s) and re.search(r"\bresume\b(?=\s*(?:[.,!;]|$|now|from|on|next|tomorrow|today|immediately|at once|again|as\b))|\bunpause|\b(?:pause|stop|hold|break) (?:is|has been)\b|\blift", s, re.I)
    if not (kind.search(s) or both) or not (_AGAIN.search(s) or _GO_ON.search(s)) or _NO.search(s) or is_question(s) or _stops_until_told(s, about) or _NOT_THE_END.search(s) or _ONE_CUSTOMER.search(s):
        return None
    day = _LATER_ON.search(s)
    if day and (_days(day["d"]) or _named_dates(day["d"]) or _BARE_DAY.search("on " + day["d"]) or re.search(r"\btomorrow\b", day["d"], re.I)):
        return day["d"].strip()
    return None if re.search(r"\b(?:next|weekend|month|week|year|spring|summer|autumn|winter)\b", s, re.I) or _LATER_ON.search(s) or re.search(r"\d", s) else ""


def told_again(rules: list[dict], about: str, one_by_one) -> list[dict]:
    """A stop "until I say so" ends when the owner says so in a later rule, at once or from the day named there. Without this an owner who says "resume outreach" would never see another
    letter leave (the thirteenth reading). one_by_one: what a sentence of a rule means on the day on which it was said (see `one_day`)."""
    out = []
    for r in rules:
        text = str(r.get("rule") or "")
        parts = re.split(r"(?<=[.!?;])\s+|\n+", text)
        stops = [s for s in parts if _stops_until_told(s, about)]
        later = [(q, s) for q in rules if q is not r and float(q.get("learned_at_days") or 0) >= float(r.get("learned_at_days") or 0) and rules.index(q) > rules.index(r) and not q.get("superseded_by")
                 for s in re.split(r"(?<=[.!?;])\s+|\n+", str(q.get("rule") or "")) if stops and _end_of_a_stop(s, about) is not None]
        if later:
            q, s = later[-1]
            day = _end_of_a_stop(s, about)
            what = "e-mails" if about == "mail" else "calls"
            until = one_by_one(q, f"No {what} until {day}.") if day else ""
            r = {**r, "rule": " ".join([*(x for x in parts if x not in stops), *([until] if until else [])]), "quotes": [x for x in r.get("quotes") or [] if not any(_stops_until_told(y, about) for y in re.split(r"(?<=[.!?;])\s+|\n+", str(x)))]}
        out.append(r)
    return out


# "Stop all outreach until further notice": until the owner says something else
_UNTIL_I_SAY = re.compile(r"\buntil (?:further notice|(?:i|we) (?:(?:say|tell|give|write|let you know)\b|(?:am|are|get) back\b(?![^.!?;,]*(?:\d|\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|\btomorrow\b)))[^.!?;,]*|you hear from (?:me|us)\b[^.!?;,]*)", re.I)


def _whole_months(s: str, today: date) -> list[date]:
    out = []
    for m in _WHOLE_MONTH.finditer(s):
        if _named_dates(s) and not re.search(r"(?:\b(?:and|or|calls?|e-?mails?|away|closed)|,)\s*$", s[:m.start()], re.I):          # ("no calls on 19 September, the busiest day in September")
            continue
        start = dates._made(1, dates._month(m["m"]), today.replace(day=1), m["y"])
        end = dates._made(1, dates._month(m["m2"]), start, m["y2"]) if m["m2"] and start else start
        if start and not m["m2"] and m["p"].lower() in ("until", "till", "before"):
            start, end = today, start - timedelta(days=1)
        elif start and not m["m2"] and m["p"].lower() == "from":
            end = start + timedelta(days=dates.MOST_DAYS)
        if not start or not end or (end - start).days > dates.MOST_DAYS:
            continue
        end = end if m["p"].lower() in ("until", "till", "before") else (end.replace(day=1) + timedelta(days=31)).replace(day=1) - timedelta(days=1)
        for at, last in [(start, end)] if not m["m2"] or m["to"].lower() not in ("and", "or", ",") or m["p"].lower() == "between" else [(start, (start + timedelta(days=31)).replace(day=1) - timedelta(days=1)), (end.replace(day=1), end)]:
            while at <= last:
                out, at = [*out, at], at + timedelta(days=1)
    return out


def _days_of_months(s: str, today: date) -> list[date]:
    out = []
    for m in _ONE_OF_A_MONTH.finditer(s):
        for k in range(12 if m["mon"] else 3):
            y, mon = divmod(today.year * 12 + today.month - 1 + k, 12)
            if m["mon"] and mon + 1 != dates._month(m["mon"]):          # "the first Monday of October"
                continue
            days = [d for n in range(31) for d in [date(y, mon + 1, 1) + timedelta(days=n)] if d.month == mon + 1]
            if m["count"]:                                   # "the first day of every month", "the 1st of each month", "the last week of the month"
                say, what = m["count"].lower(), (m["what"] or "day").lower()
                at = {"first": 1, "second": 2, "third": 3, "last": 0}.get(say) if not say[0].isdigit() else int(re.match(r"\d+", say)[0])
                of = [d for d in days if d.weekday() < 5] if what not in ("day", "week") else days
                found = (of[-7:] if at == 0 else of[7 * at - 7:7 * at]) if what == "week" else of[-1:] if at == 0 else of[at - 1:at]
                others = re.search(r"(?:\b\d{1,2}(?:st|nd|rd|th)\s*(?:,|and|or|&)\s*(?:(?:and|or)\s+)?(?:on )?(?:the )?)+$", s[:m.start()], re.I) if what == "day" and at else None
                found = [*found, *(d for n in re.findall(r"\d+", others[0] if others else "") for d in days if d.day == int(n))]          # "the 1st and 15th of the month"
            elif m["n"]:
                found = [d for d in days if d.day == int(m["n"]) and d.weekday() == _day(m["wd"])]
            else:
                of = [d for d in days if d.weekday() == _day(m["wd2"])]
                found = [of[-1] if m["nth"].lower() == "last" else of[{"f": 0, "s": 1, "t": 2, "1": 0, "2": 1, "3": 2, "4": 3}[m["nth"].lower()[0]] if m["nth"].lower() != "fourth" else 3]]
            out += [d for d in found if d >= today]
            if m["n"] and out:
                break
    return out


def _weekly_beside(s: str, m: re.Match) -> bool:
    """"From 22 September, no emails on Fridays", "no calls on Fridays until 22 September": the date says how long the rule for a day of every week holds. In
    "no calls from 19 to 21 September, and never on a Sunday" there are two rules."""
    apart = r"[,;]|\s+(?:and|but)\s+"
    begins = re.match(r"\W*(?:from|since|as of|as from|starting|beginning|until|till|up to|through|between)\b", s, re.I)
    return bool(_EVERY_SUCH.search(re.split(apart, s[:m.start()])[-1]) or _EVERY_SUCH.search(s[m.end():] if begins else re.split(apart, s[m.end():])[0]))


def _on_dates(s: str, about: str) -> bool:
    """"No calls on Tuesday 19 September", "he is away from 3 to 7 October": this closes these days, and not that day of every week (practice market 12)."""
    but = _BUT.search(s)
    if but and _named_dates(s[:but.start()]):                    # "away all day on 19 September, except calls before 09:00": the day is closed (a call less is the smaller mistake)
        s = s[:but.start()]
    ours = ((_WRITE if about == "mail" else _CALL).search(s) or about == "mail" and re.search(r"\bgoes out\b", s)) and _NO.search(s) or about == "call" and _AWAY.search(s)
    return bool(ours) and bool(_plain_part(s, about)) and not (_ONLY.search(s) or _BUT.search(s) or _ONE_CUSTOMER.search(s) or _NOT_OURS.search(s) or _FEW.search(s) or _one_kind(s) or is_question(s)) and any(
        not (_RUNS_ON.search(s[:m.start()]) and (_spans(s[:m.start()] + s[m.end():]) or _edges(s) != (None, None) or _days(s[:m.start()]) or _weekly_beside(s, m)) or
             re.search(r"\b(?:until|till|up to|through|to)\s*(?:the\s*)?$", s[:m.start()], re.I) and _weekly_beside(s, m)) for m in _named_dates(s))


_THE_PERIOD = re.compile(r"\W*(?:from|since|as of|as from|starting(?: on)?|beginning(?: on)?|(?P<between>between)|until|till|up to|through)\s+(?:the\s+)?(?P<two>\d{1,2}(?:st|nd|rd|th)?\s*(?:to|until|till|and|-|\u2013)\s*(?:the\s+)?)?", re.I)


def _after_the_period(s: str, about: str) -> str:
    """"From 25 September to 4 October, no calls between 12:00 and 13:00": what holds on the days of that period ("no calls between 12:00 and 13:00"), and "" when the
    sentence only names the days ("From 25 September to 4 October no calls"). See `in_force`."""
    named = _named_dates(s)
    head = _THE_PERIOD.fullmatch(s[:named[0].start()]) if named else None
    if not head:
        return ""
    two = len(named) > 1 and re.fullmatch(r"\s*,?\s*(?:to|until|till|through|thru|up to|and|-|\u2013|\u2014)\s*(?:the\s+)?", s[named[0].end():named[1].start()], re.I)
    if head["between"] and not two and not head["two"] or len(named) != (2 if two else 1):
        return ""
    rest = s[named[1 if two else 0].end():].lstrip(" ,:")
    return rest if (_WRITE if about == "mail" else _CALL).search(rest) and (_spans(rest) or _edges(rest) != (None, None) or _EVERY_SUCH.search(rest) or _ONLY.search(rest)) else ""


def _dated(s: str, about: str) -> tuple[str, str]:
    """(the part of a sentence that closes a date, what it says about every week): "Calls Monday to Friday 09:00-17:00, nobody is in on Friday 1 January"."""
    if _stops_until_told(s, about):
        return s, ""
    if _after_the_period(s, about):
        return "", _after_the_period(s, about)
    on = _on_dates(s, about)
    if not on:
        if _ONE_OF_A_MONTH.search(s) and _NO.search(s):          # (see `days_off`)
            return (s, "") if _ONE_OF_A_MONTH.search(_plain_part(s, about)) else ("", "")
        if _closes_a_month(s, about) or _closes_a_bare_day(s, about):
            return s, ""
        if not _named_dates(s) or _RUNS_ON.search(s[:_named_dates(s)[0].start()]) or re.search(r"^\W*(?:until|till|up to|through)\s+(?:the\s+)?$", s[:_named_dates(s)[0].start()], re.I) or not (_NO.search(s) or _AWAY.search(s) or _BUT.search(s)):
            first = _named_dates(s)[:1]
            if len(_named_dates(s)) > 1 and re.fullmatch(r"\s*(?:to|until|till|through|thru|and|-|\u2013|\u2014)\s*(?:the\s+)?", s[first[0].end():_named_dates(s)[1].start()], re.I) and re.fullmatch(r"\W*(?:from|between)\s+(?:the\s+)?", s[:first[0].start()], re.I):
                return "", s[_named_dates(s)[1].end():].lstrip(" ,:")          # "From 22 September to 5 October, calls only 09:00-12:00"
            # "From 22 September, calls only ...": the day is no part of the hours (see `in_force`)
            return "", s[first[0].end():].lstrip(" ,:") if first and re.fullmatch(r"\W*(?:from|since|as of|as from|starting(?: on)?|beginning(?: on)?|until|till|up to|through)\s+(?:the\s+)?", s[:first[0].start()], re.I) else s
        named = _named_dates(s)
        prep = re.search(r",?\s*\b(?:from|since|as of|as from|starting(?: on)?|beginning(?: on)?|until|till|up to|through|between)\s+(?:the\s+)?$", s[:named[0].start()], re.I) if len(named) == 1 or len(named) == 2 and re.fullmatch(r"\s*(?:to|until|till|through|and|-|\u2013)\s*(?:the\s+)?", s[named[0].end():named[1].start()], re.I) else None
        if prep and (_EVERY_SUCH.search(s[:prep.start()]) or _ONLY.search(s)):          # "No calls on Fridays until 22 September": the day is when it ends (see `in_force`)
            return "", s[:prep.start()] + s[named[-1].end():]
    parts = re.split(r"\s*[,;]\s*|\s+(?:and|but)\s+(?=\D)", s)
    for i in range(len(parts) - 1, -1, -1):                    # "no calls Tuesday 19 September, 09:00 to 11:00": these are the hours of that date
        alone = parts[i] if (_spans(parts[i]) or _edges(parts[i]) != (None, None)) and not re.search(r"[A-Za-z]{3,}", re.sub(rf"\b(?:UTC|GMT|between|from|until|till|and|before|after|local|time|only)\b|(?-i:{_OTHER_ZONE.pattern})", "", parts[i], flags=re.I)) else None
        if alone and not _ONLY.search(alone) and i and _named_dates(parts[i - 1]):
            parts[i - 1:i + 1] = [f"{parts[i - 1]} {alone}"]
        elif alone and not _ONLY.search(alone) and i + 1 < len(parts) and _named_dates(parts[i + 1]):
            parts[i:i + 2] = [f"{alone} {parts[i + 1]}"]
        elif _spans(parts[i]) and not _named_dates(parts[i]) and not _days(parts[i]) and _NO.search(parts[i]) and i + 1 < len(parts) and dates._DATE.fullmatch(parts[i + 1].strip(" .!")):          # "no calls 09:00 to 11:00, 19 September"
            parts[i:i + 2] = [f"{parts[i]} on {parts[i + 1]}"]
    word = "e-mails" if about == "mail" else "calls"
    weekly = [p if (_WRITE if about == "mail" else _CALL).search(p) else f"{word} {p}" if _spans(p) else f"no {word} {p}" for p in parts if not _named_dates(p) and (_spans(p) or _RANGE.search(p) or _WORKDAYS.search(p) or _EVERY_SUCH.search(p))]
    if not on:
        return "", ", ".join(weekly)
    parts = [p for p in parts if _named_dates(p)] if weekly else parts
    but = _BUT.search(s)
    if but:                                                  # (what is excepted is no closed hour)
        return s[:but.start()], ", ".join(p for p in weekly if s.find(p) < but.start() and p in s[:but.start()])
    return (", ".join(parts), ", ".join(weekly)) if weekly else (s, "")


_EVERY_SUCH = re.compile(rf"\b(?:(?i:monday|tuesday|wednesday|thursday|friday|saturday|sunday)s|(?i:every|any|each|a)\s+{_DAY}|(?i:weekends?|weekdays|working days))(?!\s*,?\s*(?:the\s+)?\d)\b")


def days_off(rules: list[dict], about: str, today: date) -> list[tuple[float, float, str]]:
    """The dates on which the owner's people want no call, or no mail to go out: (from, until, the rule), as moments of the world."""
    out = []
    for r in rules:
        if r.get("superseded_by"):
            continue
        for text in (r.get("rule") or "", " ".join(r.get("quotes") or [])):
            got = []
            zone = 60 * float(r.get("midnight") or 0)               # (a day of the owner's begins at their midnight, not at the one of UTC)
            for s in (d for s in _sentences(text) for d in [_dated(s, about)[0]] if d):
                parts = _NEXT_KIND.split(s)
                ours = [p for p in parts if (_WRITE if about == "mail" else _CALL).search(p)]
                s = " and ".join(ours) if len(parts) > 1 and ours and all(_named_dates(p) for p in parts) else s          # ("no mails on Tuesday 19 September and no calls on Wednesday the 20th")
                shift, plain = 0 if _PLAIN_UTC.search(s) else zone, _plain_part(s, about)
                if _stops_until_told(s, about):
                    got.append((datetime(today.year, today.month, today.day, tzinfo=timezone.utc).timestamp() - 86400, datetime(today.year, today.month, today.day, tzinfo=timezone.utc).timestamp() + 86400 * dates.MOST_DAYS, s.strip()))
                    continue
                got += [(at, at + 86400, s.strip()) for d in [*_days_of_months(plain, today), *(_whole_months(plain, today) if _closes_a_month(s, about) else ()), *(_bare_days(plain, today, r.get("said_on")) if _closes_a_bare_day(s, about) else ()), *(x for m in _named_dates(s) if not _spans(s) and _edges(s) == (None, None) and not _RUNS_ON.search(s[:m.start()]) for x in dates.either_way(m, today))] for at in [datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() - shift]]
                named = [(m, dates._of(m, today)) for m in _named_dates(s)]
                bare = s
                for m, _ in reversed(named):
                    bare = bare[:m.start()] + " " * (m.end() - m.start()) + bare[m.end():]       # (the figures of a date are no hours)
                spans, (before, after), skip = [x[2:] for x in _spans(bare)], _edges(bare), False
                hours_of_day = [x for x in spans if x[0] < x[1]] or ([(0, before)] if before else []) + ([(after, 86400)] if after else []) or [FULL]
                hours_of_day = [_to_midnight(x, shift) for x in hours_of_day]
                for i, (m, d) in enumerate(named):
                    if d is None or skip:
                        skip = False
                        continue
                    head, first, last = s[named[i - 1][0].end() if i else 0:m.start()], d, d
                    tail = s[m.end():named[i + 1][0].start() if i + 1 < len(named) else len(s)]
                    more, until = (_DAYS_AFTER.match(tail), _LAST_AFTER.match(tail)) if m["d2"] else (None, None)
                    for x in {int(n) for n in re.findall(r"\d{1,2}", more[1])} if more else ():
                        if d.day < x <= calendar.monthrange(d.year, d.month)[1]:
                            at = datetime(d.year, d.month, x, tzinfo=timezone.utc).timestamp()
                            got += [(at + a - (shift if hours_of_day == [FULL] else 0), at + b - (shift if hours_of_day == [FULL] else 0), s.strip()) for a, b in hours_of_day]
                    if until and d.day < int(until[1]) <= calendar.monthrange(d.year, d.month)[1]:
                        last = d.replace(day=int(until[1]))
                    elif i + 1 < len(named) and named[i + 1][1] and named[i + 1][1] >= d and (_TO.fullmatch(s[m.end():named[i + 1][0].start()]) or
                                                                                           re.search(r"\bbetween\s*(?:the\s*)?$", head, re.I) and re.fullmatch(r"\s*and\s*(?:the\s*)?", s[m.end():named[i + 1][0].start()])):
                        last, skip = named[i + 1][1], True
                        first = d + timedelta(days=1) if re.search(r"\bafter\s*(?:the\s*)?$", head, re.I) else d
                    elif _FIRST_OF_TWO.search(head) and 0 < int(_FIRST_OF_TWO.search(head)[1]) < d.day:
                        first = d.replace(day=int(_FIRST_OF_TWO.search(head)[1]))
                    elif re.search(r"\bweek (?:of|from|beginning|starting|commencing)\s+(?:the\s+|(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day),?\s+(?:the\s+)?)?$", head, re.I):
                        first = d - timedelta(days=d.weekday()) if re.search(r"\bweek of\b", head, re.I) else d          # ("the week starting Thursday 21 September" has seven days from there)
                        last = first + timedelta(days=6)
                    elif re.search(r"\bbetween\s*(?:the\s*)?\d{1,2}(?:st|nd|rd|th)?\s*and\s*(?:the\s*)?$", head, re.I) and 0 < int(re.findall(r"\d{1,2}", head)[-1]) < d.day:
                        first = d.replace(day=int(re.findall(r"\d{1,2}", head)[-1]))
                    elif _MORE_DAYS.search(head):
                        for x in {int(n) for n in re.findall(r"\d{1,2}", _MORE_DAYS.search(head)[1])} - {0, d.day}:
                            if x < d.day:
                                at = datetime(d.year, d.month, x, tzinfo=timezone.utc).timestamp()
                                got += [(at + a - (shift if hours_of_day == [FULL] else 0), at + b - (shift if hours_of_day == [FULL] else 0), s.strip()) for a, b in hours_of_day]
                    elif re.search(r"\b(?:before|until|till|earlier than)\s*(?:the\s*)?$", head, re.I):
                        first, last = today, d if hours_of_day != [FULL] and re.search(r"\b(?:until|till)\s*(?:the\s*)?$", head, re.I) else d - timedelta(days=1)
                    elif _RUNS_ON.search(head) or re.search(r"\bafter\s*(?:the\s*)?$", head, re.I):
                        first = d if _RUNS_ON.search(head) else d + timedelta(days=1)
                        last = first + timedelta(days=dates.MOST_DAYS)
                    if last < first or (last - first).days > dates.MOST_DAYS:
                        continue
                    for n in [0] if hours_of_day == [FULL] else range((last - first).days + 1):
                        at = datetime(first.year, first.month, first.day, tzinfo=timezone.utc).timestamp() + n * 86400
                        whole = ((last - first).days + 1) * 86400
                        at -= shift if hours_of_day == [FULL] else 0
                        got += [(at + a, at + (whole if hours_of_day == [FULL] else b), s.strip()) for a, b in hours_of_day]
            if got:
                out += [x for i, x in enumerate(got) if x not in got[:i]]
                break
    return out


_AWAY_ON = re.compile(rf"\b(?P<pre>(?i:(?:on |the whole (?:of )?|all (?:of |day )?(?:on )?)?(?:(?:the|this|next|coming) )*))(?P<wd>{_DAY})(?!s)\b(?!\s*,?\s*(?:the\s+)?\d)")


DAY_NAMES = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()


# "I am away on Tuesday", "Ivo is out of the office on Friday": somebody's one day. "We are closed on Sunday" is every week
_SOMEBODY_AWAY = re.compile(r"\b(?:i(?:['\u2019]m| am|['\u2019]ll be| will be)|(?:he|she|we|the (?:owner|boss|manager)|my \w+|(?-i:(?!Customers?|Clients?|People|Prospects?|Nobody|They|Everybody|Everyone|Office|Shop|Workshop|Buyers?|Companies)[A-Z][a-z]+))(?:['\u2019](?:s|re|ll be)| is| are| will be))\s+"
                            r"(?:\w+\s+){0,2}?(?:away|out of (?:the )?office|on (?:holiday|leave|vacation)|travell?ing|not (?:here|in|available|around)|unavailable|unreachable|off)\b", re.I)
_TOMORROW = re.compile(r"\b(?P<d>today|tomorrow|the day after tomorrow)\b", re.I)


_UNTIL_THE_NTH = re.compile(rf"\b(?P<p>(?i:until|till|before|after|since|from))\s+(?:(?i:{_DAY}),?\s+)?the\s+(?P<n>\d{{1,2}})(?:st|nd|rd|th)\b(?!\s+(?:of\b|(?i:{'|'.join(m[:3] for m in dates.MONTHS)})|(?:to|until|till|through|and|-|\u2013)\s*(?:the\s+)?\d))")


# "No e-mails until I am back on Monday": until Monday
_UNTIL_BACK_ON = re.compile(rf"\b(?P<p>until|till)\s+(?:i|we|he|she|(?:the|my|our)\s+\w+)(?:['\u2019](?:m|re|s)|\s+(?:am|are|is))?\s+(?:back|return(?:s|ing)?|get(?:s)?\s+back|come(?:s)?\s+back)\b(?:\s+(?:to (?:you|them|customers|our customers)|at work|in the office|here|home|from\s+(?:\w+\s+){{1,3}}?))?\s*,?\s*(?:some\s?time\s+)?(?:on\s+)?(?=(?:(?:next|this|coming|the)\s+)*(?:{_DAY}|\d+(?:st|nd|rd|th)?|tomorrow|{'|'.join(dates.MONTHS)})\b)", re.I)


def one_day(rule: dict, said_on: date | None) -> dict:
    """A rule that the owner says in the middle of the run about one day to come ("I am away the whole of Tuesday", "no calls next Friday"), with the date of that day.
    "The office is closed on Sunday", "never write on Friday" and what the brief says stay as they are: every week (a day too many costs a day, a Sunday too few a letter)."""
    if said_on is None:
        return rule
    named = lambda d: f"{d.day} {dates.MONTHS[d.month - 1].capitalize()} {d.year}"  # noqa: E731

    def the_nth(m):                                            # "no e-mails until the 25th", "outreach goes on from the 30th"
        d = next((d for k in range(0, 62) for d in [said_on + timedelta(days=k)] if d.day == int(m["n"])), None)
        return f"{m['p']} {named(d)}" if d else m[0]

    def dated(s):
        s = _UNTIL_THE_NTH.sub(the_nth, _UNTIL_BACK_ON.sub(lambda m: m["p"] + " ", s))
        found = [m for m in _AWAY_ON.finditer(s) if not m["wd"].lower().endswith("days")]
        coming = [m for m in found if re.search(r"\b(?:this|next|coming)\b", m["pre"], re.I) or re.search(rf"(?<!\d)\b(?:until|till|before)\s*$", s[:m.start()], re.I) and not re.search(rf"(?:{_DAY}|\d)\s+(?i:until|till|before)\s*$", s[:m.start()])]          # ("no calls until Tuesday")
        if _named_dates(s) or _ONLY.search(s) or re.search(r"\b(?:every|each|always|any|weekly|as a rule|never)\b", s, re.I):
            return s
        if not found and (_NO.search(s) or _AWAY.search(s)):
            return _TOMORROW.sub(lambda m: f"on {named(said_on + timedelta(days=(len(m['d']) > 5) + (len(m['d']) > 8)))}", s)
        for a, b in zip(found, found[1:]):                     # ("next Monday and Tuesday")
            if a in coming and b not in coming and re.fullmatch(r"\s*(?:,|and|or|&)\s*(?:on\s+)?", s[a.end():b.start()], re.I):
                coming.append(b)
        coming.sort(key=lambda m: m.start())
        if not (coming or _SOMEBODY_AWAY.search(s) or _OFF.search(s)):
            return s
        for m in reversed(coming or found):
            d = said_on + timedelta(days=(_day(m["wd"]) - said_on.weekday()) % 7 or 7)
            s = f"{s[:m.start()]}{re.sub(r'(?i)(?:the )?\b(?:this|next|coming) ', '', s[m.start():m.start('wd')])}{m['wd']} {named(d)}{s[m.end():]}"
        return s
    put = lambda t: "".join(map(dated, re.split(r"((?<=[.!?;])\s+|\n+)", str(t or ""))))  # noqa: E731
    return {**rule, "rule": put(rule.get("rule")), "quotes": [put(q) for q in rule.get("quotes") or []]}


_NEVER_AWAY = re.compile(rf"(?:\b(?:never|not|no longer|hardly|nobody is|rarely)\b|n['\u2019]t\b)\s+(?:\w+\s+)?(?:away|closed|shut|out of (?:the )?office|on (?:holiday|leave|vacation)|travell?ing|unavailable|unreachable)\b", re.I)
_FROM_THEN = re.compile(rf"\b(?:from|as of|since)\s+{_CLOCK}(?!\s*(?:to|until|till|-|\u2013)\s*\d)", re.I)


def _closed_for_calls(s: str) -> str:
    """"The office is closed on Wednesdays", "I am away on Friday afternoon": nobody is there for a call. "We are closed after 17:00 Monday to Friday" leaves the day open until then."""
    if _CALL.search(s) or _WRITE.search(s) or not _AWAY.search(s) or _NEVER_AWAY.search(s) or _named_dates(s) and not (_EVERY_SUCH.search(s) and not _on_dates(s, "call")) or _ONLY.search(s) or _ONE_CUSTOMER.search(s) or is_question(s) or \
            re.search(r"\b(?:customers?|clients?|prospects?|guests?|visitors?|they|their|if|when|whoever)\b", s.partition(":")[0], re.I):
        return s
    if _ONE_OF_A_MONTH.search(s):                              # "We are closed for stocktaking on the first Monday of every month"
        return f"no calls on the {_ONE_OF_A_MONTH.search(s)[0]}"
    for m in reversed(_named_dates(s)):                       # ("I am away on Fridays until 22 September": see `in_force`)
        s = s[:m.start()] + s[m.end():]
    spans, (before, after) = [x[2:] for x in _spans(s) if x[2] < x[3]], _edges(s)
    if not spans:
        till, on = _TILL.search(s), _FROM_THEN.search(s)
        before = before or (_seconds(*till.groups()) if till and (till[2] or till[3]) else None)
        after = after or (_seconds(*on.groups()) if on and (on[2] or on[3]) else None)
    edges = [x for x in (f"before {_hhmm(before // 60)}" if before else "", f"after {_hhmm(after // 60)}" if after else "") if x]
    if not _days(s) and not (spans or edges) or not _days(s) and re.search(r"\b(?:today|tomorrow|tonight|this|next)\b", s, re.I):
        return s
    on = " on " + " and ".join(DAY_NAMES[d] for d in sorted(_days(s))) if _days(s) else ""
    return ", ".join(f"no calls{on} between {_hhmm(a // 60)} and {_hhmm(b // 60)}" for a, b in spans) or ", ".join(f"no calls {x}{on}" for x in edges) or f"no calls{on}"


def in_force(rule: dict, about: str, day: date) -> dict:
    """The rule without its sentences that begin later or have ended ("From 22 September calls only on weekdays": before that day it closes nothing)."""
    def holds(s):
        s = _with_dates(s)
        named = _named_dates(s)
        month = None if named or _closes_a_month(s, about) or not (_WRITE if about == "mail" else _CALL).search(s) else next((m for m in _WHOLE_MONTH.finditer(s) if m["p"].lower() in ("in", "during", "throughout", "from", "until", "till", "between", "before")), None)
        clause = next((c for c in re.split(r"[,;]\s+|\s+-\s+", s) if month and month[0] in c), "")
        if month and (re.fullmatch(r"\W*" + re.escape(month[0]) + r"\W*", clause) or (_NO.search(clause) or _ONLY.search(clause)) and (_WRITE if about == "mail" else _CALL).search(clause)):          # "Calls only on Tuesdays in October", "From October, no calls on Fridays"
            n, last = dates._month(month["m"]), dates._month(month["m2"]) if month["m2"] else None
            start = rule.get("said_on") or day - timedelta(days=150)
            begins = date(start.year + (n < start.month), n, 1)
            if month["p"].lower() in ("until", "till", "before"):
                return day < begins
            if last:
                return (day.month - n) % 12 <= (last - n) % 12 if month["to"].lower() not in ("and", "or", ",") or month["p"].lower() == "between" else day.month in (n, last)
            return day >= begins if month["p"].lower() == "from" else day.month == n
        if not named or _dated(s, about)[0]:                     # (dates that are closed: see `days_off`)
            return True
        head, d = s[:named[0].start()], dates._of(named[0], day - timedelta(days=150))
        two = _FIRST_OF_TWO.search(head)
        if two and d and 0 < int(two[1]) < d.day:                # "from 19 to 21 September calls only in the morning"
            return d.replace(day=int(two[1])) <= day <= d
        if d and len(named) == 2 and (_TO.fullmatch(s[named[0].end():named[1].start()]) and not re.search(r"\b(?:until|till|before)\s*$", head, re.I) or
                                      re.search(r"\bbetween\s*(?:the\s*)?$", head, re.I) and re.fullmatch(r"\s*and\s*(?:the\s*)?", s[named[0].end():named[1].start()])):
            last = dates._of(named[1], d)
            return last is None or d <= day <= last          # "from 22 September to 5 October, calls only 09:00-12:00"
        if d is None or len(named) > 1:
            return True
        return day >= d if _RUNS_ON.search(head) else day <= d if re.search(r"\b(?:until|till|through|up to)\s*(?:the\s*)?$", head, re.I) else True
    keep = lambda t: "".join(x for x in re.split(r"(?<=[.!?;])(?=\s)|(?=\n)", str(t or "")) if holds(x))  # noqa: E731
    return {**rule, "rule": keep(rule.get("rule")), "quotes": [keep(q) for q in rule.get("quotes") or []]}


def _to_midnight(span: tuple, shift: float) -> tuple:
    """A part of the owner's day that begins or ends at their midnight, said in UTC: the hours before 00:00 or after 24:00 UTC belong to it ("no calls on 22 September
    in the morning", three hours ahead of UTC, begins on the 21st at 21:00)."""
    if span == FULL or not shift:
        return span
    return (-shift if span[0] == 0 and shift > 0 else span[0], 86400 - shift if span[1] == 86400 and shift < 0 else span[1])


def _but_not_then(s: str, about: str) -> str:
    """"Write any time except 02:00 to 04:00", "calls only 09:00-17:00 except 12:00-13:00": what is excepted is a break."""
    m = _BUT.search(s)
    if not m or _NO.search(s[:m.start()]) or not _spans(s[m.end():]) or not (_ANY.search(s[:m.start()]) or _spans(s[:m.start()]) or _days(s[:m.start()])) or not (_WRITE if about == "mail" else _CALL).search(s[:m.start()]):
        return s
    return f"no {'e-mails' if about == 'mail' else 'calls'} {re.sub(r'^\W*(?:on|at|for|in|between|from)?\s+(?=\d)', '', s[m.end():])}"


def breaks(rules: list[dict], about: str) -> list[list]:
    """For each day of the week the breaks [(first second, last second)] in which nobody is written to, or no call may be ("never between
    12:00 and 13:30"). `read` gives one stretch of hours a day; a break has open time on both sides (blind practice week 6: the half
    sentence "or start at 13:30" had closed every morning)."""
    word, out = _WRITE if about == "mail" else _CALL, [[] for _ in range(7)]
    for r in rules:
        if r.get("superseded_by"):
            continue
        for s in _sentences(" ".join([r.get("rule") or "", *(r.get("quotes") or [])])):
            s = _shut(_dated(s if about == "mail" else _closed_for_calls(s), about)[1])[0]
            two = _own_hours(s)
            other = _days(two[1]) if two else set()
            s = _but_not_then(two[0] if two else _plain(s), about)
            if not word.search(s) or _BUT.search(s) or _NOT_THIS.search(s) or _A_POINT.search(_RANGE.sub(" ", s)) or _one_kind(s) or _NOT_OURS.search(s) or \
                    (about == "mail" and _CALL.search(s) and not re.search(r"\b(write|writing|e-?mails?|mails?)\b", s, re.I)):
                continue
            for p in _CLAUSE.split(_about(s, word)):
                got, more = _break(p), _breaks_of(p)
                shift = 0 if _PLAIN_UTC.search(s) else 60 * float(r.get("midnight") or 0)
                for d in set(range(7)) - other:
                    for x in [*([got[d]] if got and not more and got[d] else []), *(more[d] if more else [])]:
                        a, b = _to_midnight(x, shift)                     # ("no letters in the evening", five hours behind UTC, goes on after 00:00 UTC)
                        for n, y in ((d, x), ((d - 1) % 7, (86400 + a, 86400)), ((d + 1) % 7, (0, b - 86400))):
                            if y[0] < y[1] and y not in out[n]:
                                out[n].append(y)
    # what would close the whole of a day's open hours is no break: some sentence was read the wrong way round, and nobody would hear from us ever again
    # (practice market 11: "between 06:00 and 15:00 UTC and at no other time" was read as a break, and 16 approved letters lay there for 28 days)
    week = read(rules, about)
    closes = [(60 * float(r["midnight"]), w) for r in rules if r.get("midnight") and not r.get("superseded_by") and not _PLAIN_UTC.search(f"{r.get('rule')} {' '.join(r.get('quotes') or [])}") for w in [read_rule(r, about)] if w] if week and None in week else []
    for d in range(7):
        zone = max((z for z, w in closes if w[d] is None), key=abs, default=0)          # ("no calls on Sundays UTC" ends at the midnight of UTC)
        n = (d + 1 if zone < 0 else d - 1) % 7                          # a closed day of the owner's ends, or begins, at their midnight
        if zone and week and week[d] is None and week[n]:
            x = (0, -zone) if zone < 0 else (86400 - zone, 86400)
            out[n] += [x] if x not in out[n] else []
    for d in range(7):
        if week and week[d]:
            left, at = 0, week[d][0]
            for a, b in sorted(out[d]):
                left, at = left + max(0, min(a, week[d][1]) - at), max(at, b)
            if left + max(0, week[d][1] - at) < 1800:            # (also two breaks that fill the day between them)
                out[d] = [(a, b) for a, b in out[d] if b - a <= 2 * 3600 and not (a <= week[d][0] and b >= week[d][1])]
    return out


def ever_open(week: list | None, stops: list[list], at: float) -> bool:
    """Is there a moment in the next eight days in which the hours and the breaks together leave the way open?"""
    t = at
    for _ in range(60):
        if t > at + 8 * 86400:
            return False
        if week is not None and not is_open(week, t):
            t = next_open(week, t)
            continue
        until = in_break(stops, t)
        if until is None:
            return True
        t = until
    return False


def in_break(week: list[list], at: float, long: float = 0) -> float | None:
    """The end of the break into which this moment falls, or something that begins now and takes `long` seconds."""
    t = datetime.fromtimestamp(at, timezone.utc)
    now = t.hour * 3600 + t.minute * 60 + t.second
    ends = [b for a, b in week[t.weekday()] if a <= now < b or now < a < now + long]
    return at - now + max(ends) if ends else None


def _clause(sentence: str) -> list | None:
    if _BREAK.search(sentence) and not _NO.search(sentence):
        return None                                        # (see `breaks`)
    said = re.split(r",\s+(?=[^,]*\b(?:is|are|can|works?)\b)", sentence)[0]
    if _NO.search(said) and _days(said):                    # "not on Friday, any other weekday is fine": the first part is the limit
        sentence = said
    days, span, (before, after) = _days(sentence), _span(sentence), _edges(sentence)
    if _OTHER_ZONE.search(sentence) or _CITY.search(sentence):
        span = before = after = None
    shift = _ZONE.search(sentence)
    if shift and shift.group(1) and (span or before is not None or after is not None):
        return None                                        # hours of another offset: a day could change with them
    no, only = _NO.search(sentence), _ONLY.search(sentence)
    if (only and _A_PART.search(sentence)) or _FEW.search(sentence) or _ONE_CUSTOMER.search(sentence):
        return None                                        # "first messages only on Tuesdays" says nothing about the others
    if only or (not no and (span or _STATED.search(sentence))):
        blocks = _blocks(sentence)
        if blocks and all(a < b for x in blocks for a, b in x):                    # what lies between two stretches of one day is a break (see `breaks`)
            return [(x[0][0], max(b for _, b in x)) if x else None for x in blocks]
        a, b = span or (after or 0, before or 86400)
        if not days and (a, b) == FULL or a >= b:
            return None
        return [(a, b) if not days or d in days else None for d in range(7)]
    if not no and before is None and after is None:
        return None
    if span:
        a, b = span
        if a < b and before is None and after is None:     # a break in the middle of the day (see `breaks`)
            return None
    if span and span[0] > span[1]:
        return [(b, a) if not days or d in days else FULL for d in range(7)]      # "never between 22:00 and 06:00"
    if before is not None and after is not None and before >= after:
        return None                                        # (no hour would be left: it was read wrongly, and the agents have the words)
    if before is not None or after is not None:
        return [(before or 0, after if after is not None else 86400) if not days or d in days else FULL for d in range(7)]
    return [None if d in days else FULL for d in range(7)] if days else None


def _together(limits: list[list]) -> list:
    out = [FULL] * 7
    for lim in limits:
        for d in range(7):
            if out[d] is None or lim[d] is None:
                out[d] = None
            else:
                a, b = max(out[d][0], lim[d][0]), min(out[d][1], lim[d][1])
                out[d] = (a, b) if a < b else None
    return out


# "Emails only on weekdays. Never before 9:00.": the second sentence goes on about the first one's subject
_GOES_ON = re.compile(r"^\W*(?:and |but )?(?:never|not|only|between|nothing|from)\s+(?:before|after|earlier|later|past|on|at|between|from|\d)", re.I)


# "Calls Monday to Thursday 09:00-17:00; Friday until 13:00": the days go on
_NEXT_DAYS = re.compile(rf"^\W*(?:(?:and|but|on|the|otherwise) )*(?:{_DAY}|(?i:weekdays?|weekends?|(?:the |all )?other (?:week)?days)|\d{{1,2}}:\d\d\s*(?:-|–|to)\s*\d{{1,2}}:\d\d (?:on )?{_DAY})")


_GOES_CLOSED = re.compile(r"^\W*(?:(?:and|but|we are|(?:the|our) \w+ is) )*(?:closed|shut|lunch)\b", re.I)


# "between 06:00 and 15:00 UTC and at no other time": that is an "only"
_NO_OTHER = re.compile(r"[,;]?\s*(?:(?:and|but|or)\s+)?(?:(?:at |on |in )?no|(?:not|never|nor) (?:at |on |in )?any)\s+other\s+(?:times?|hours?|days?|moments?)(?:\s+at all)?\b", re.I)
# a no that is none: "please don't hesitate to write between 8 and 18", "we don't mind mails at the weekend", "calls are not banned on Fridays any more".
# Such a sentence sets no hours (a rule that is not read is with the agents all the same; one read as its opposite silences everybody)
_NO_THAT_IS_NONE = re.compile(r"(?:\b(?:not|never|no longer|nothing|nobody|cannot)\b|n['\u2019]t\b)[^.;:!?]{0,25}?\b(?:hesitat\w*|forget|mind(?:s|ed)?|worry|skip|fail|be shy|be afraid|matters?|banned|barred|restricted|forbid\w*|forbidden|prohibit\w*|"
                             r"disallow\w*|off[- ]limits|out of bounds|a problem|an issue|a rule|true that|the case that|against|stops?|stopping|keeps?|prevents?|limited|refus\w*|hold(?:ing)? back)\b|\bno (?:reason not|\w+ (?:is|are) (?:off[- ]limits|banned|forbidden|closed))\b|\bno (?:objections?|problem|issue|ban|restrictions?)\b|"
                             r"\bonly (?:time|day|hours?|moment)s?\b[^.;!?]*(?:\b(?:not|no|never|cannot)\b|n['\u2019]t\b)", re.I)


def _without_idle_nos(s: str) -> str:
    """The sentence without the part whose no is none ("Calls weekdays 09:00-17:00, the owner doesn't mind a short notice": the hours stay)."""
    if not _NO_THAT_IS_NONE.search(s):
        return s
    parts = re.split(r"([,;]\s*|\s+(?:and|but)\s+(?!\d))", s)
    return "".join(p + (sep if i + 2 < len(parts) else "") for i, (p, sep) in enumerate(zip(parts, parts[1:] + [""])) if i % 2 == 0 and not _NO_THAT_IS_NONE.search(p))


def _or_between(s: str) -> str:
    """"Do not call on weekends or between 12:00 and 13:00": two limits of their own, not one on weekends."""
    m = re.search(r"\s+(?:or|nor|and)\s+(?:never\s+|not\s+)?(?=between\b)", s, re.I)
    head = s[:m.start()] if m else ""
    return f"{head}, not {s[m.end():]}" if m and _NO.search(head) and _days(head) and not _spans(head) and _edges(head) == (None, None) else s


_AFTER_AND_BEFORE = re.compile(r"\b(?:after (?P<a>\d?\d:\d\d)(?P<z>(?: UTC)?) and before (?P<b>\d?\d:\d\d)|before (?P<d>\d?\d:\d\d)(?P<y>(?: UTC)?) and after (?P<c>\d?\d:\d\d))\b", re.I)


def _after_and_before(m: re.Match) -> str:
    """"No calls after 12:00 and before 13:00": the hour between the two. "No calls after 17:00 and before 09:00" are two edges, and stay."""
    a, b = (m["a"] or m["c"]).zfill(5), (m["b"] or m["d"]).zfill(5)
    return f"between {a} and {b}{m['z'] or m['y'] or ''}" if a < b and _NO.search(re.split(r"[.!?;\n]", m.string[:m.start()])[-1]) else m[0]


# "Nobody is in on Saturday; do not write then."
_NOT_THEN = re.compile(r"^\W*(?:(?:so|and|please|therefore)\W+)*(?:do not|don['\u2019]?t|never|no)\b[^.!?;]*\b(?:then|(?:on|at|in) (?:that|those|these) (?:days?|times?|hours))\W*$", re.I)


# "Customers answer between 13:00 and 21:00 UTC; write only then."
_ONLY_THEN = re.compile(r"^\W*(?:(?:so|and|please|therefore)\W+)*(?=[^.!?;]*\bonly\b)[^.!?;\d]{0,40}\b(?:then|(?:in|at|during) (?:that|those|these) (?:time|times|hours))\W*$", re.I)


_THEY_READ = re.compile(r"\b(?:read|answer|check|open|see|look at)s?\s+(?:their\s+|the\s+)?(?:e-?mails?|mails?|messages?|post|inbox(?:es)?)\b", re.I)          # "Customers read mail from six to nine in the evening; write only then."
_A_TIME = rf"\d{{1,2}}(?::\d{{2}})?(?:\s?(?:am|pm|a\.m\.|p\.m\.))?(?!\d|:|\s*(?:st|nd|rd|th)\b|\s+(?:of\s+)?(?i:{'|'.join(m[:3] for m in dates.MONTHS)}))(?:\s+(?:UTC|GMT)\b)?"
_SOME_HOURS = re.compile(rf"(?:(?:over|during|at)\s+(?:the\s+)?(?:lunch(?:time|\s+break)?|night|dinner)\b(?:,?\s*\(?\s*(?:between\s+|from\s+)?{_A_TIME}\s*(?:-|\u2013|to|and|until|till)\s*{_A_TIME}\)?)?|(?:between|from)\s+{_A_TIME}\s*(?:and|to|until|till|-|\u2013)\s*{_A_TIME}|"
                         rf"{_A_TIME}\s*(?:-|\u2013|to|until|till)\s*{_A_TIME}|(?:before|after|from|until|till|past|(?:later|earlier) than)\s+{_A_TIME}(?:\s+onwards?\b)?)", re.I)
_ON, _SOME_DAYS = re.compile(r"(?:(?P<on>on|at|over|during|in)\s+)?(?:(?:the|any|every|a)\s+)?", re.I), re.compile(rf"(?:{_RANGE.pattern}|{_DAY}|(?i:weekends?|weekdays?|(?:working|business) days?|(?:(?:public|bank)\s+)?holidays)\b)")
_AND_THEN = re.compile(r"(?P<comma>\s*,)?\s*(?P<or>\b(?:or|nor|and)\b\s*)?(?P<no>(?:(?:also|then)\s+)?(?:never|not|none|no (?:calls?|meetings?|demos?|e-?mails?|mails?|letters?|messages?|outreach))\s+)?", re.I)


_DAY_AND_TIME = r"(?:(?P<d{n}>{day}),?\s+(?:at\s+|from\s+)?(?P<t{n}>\d{{1,2}}:\d{{2}})|(?P<u{n}>\d{{1,2}}:\d{{2}})(?:\s+UTC)?\s+(?:on\s+)?(?P<e{n}>{day}))(?:\s+(?P<z{n}>UTC)\b)?"
_OVER_DAYS = re.compile(rf"\b(?i:between|from|after)\s+(?:(?i:the)\s+)?{_DAY_AND_TIME.format(n=1, day=_DAY)}\s*(?i:and|to|until|till|-|\u2013)\s*(?:(?i:the)\s+)?{_DAY_AND_TIME.format(n=2, day=_DAY)}")


def _over_days(s: str) -> list[str]:
    """"No calls between Friday 16:00 and Monday 09:00": one long time over the weekend, and not two times on two days."""
    m = _OVER_DAYS.search(s)
    if not m or not _NO.search(s[:m.start()]) or _BUT.search(s) or _ONLY.search(s):
        return [s]
    a, b = (min(_days(m[f"d{n}"] or m[f"e{n}"])) for n in (1, 2))
    if a == b:
        return [s]
    z = " UTC" if "UTC" in m[0] else ""
    lead, between = s[:m.start()], [DAY_NAMES[(a + k) % 7] for k in range(1, (b - a) % 7)]
    out = [f"{lead}after {m['t1'] or m['u1']}{z} on {DAY_NAMES[a]}s.", *(f"{lead}on {d}s." for d in between)]
    return [*out, f"{lead}before {m['t2'] or m['u2']}{z} on {DAY_NAMES[b]}s{s[m.end():]}"]


def _one_by_one(s: str) -> list[str]:
    """"No calls after 16:00 or on Fridays", "no e-mails at weekends, before 09:00 or after 18:00": a list of times that are closed, and each is a sentence of its own. "After 16:00 on
    Fridays" and "before 10:00 or after 16:00 on Fridays" are one time (the twelfth reading: a mail could leave on a Sunday)."""
    s = re.sub(rf"((?i:{_SOME_HOURS.pattern}))\s+on\s+(?:(?:any|all|the|every)\s+)*other\s+(?:week)?days?\b(?!\s+than\b)", r"\1", s, flags=re.I) if _days(s) else s          # ("... and none before 10:00 on other days")
    no = _NO.search(s)
    if not no or not (_WRITE.search(s) or _CALL.search(s)) or _ONLY.search(s) or _BUT.search(s) or is_question(s) or re.search(r"\bother (?:days?|times?)\b", s, re.I):
        return [s]

    def atom(at):
        """("H" hours, "D" days of every week or "T" a date, where it ends, does it begin with "on") of what stands here, or None."""
        m, on = _SOME_HOURS.match(s, at), _ON.match(s, at)
        a_date = None if m else dates._DATE.match(s, on.end())
        day = a_date or _SOME_DAYS.match(s, on.end())
        return ("H", m.end(), False) if m else ("T" if a_date else "D", day.end(), bool(on["on"])) if day else None
    pos = next((m.start() for m in re.finditer(r"\b\w", s[no.end():]) for at in [no.end() + m.start()] if atom(at)), None)
    if pos is None:
        return [s]
    start, items = no.end() + pos, []                            # [(which kinds, begins with "on", where, until where, what stands before it)]
    at, before = start, None
    while True:
        kinds, begin, on = "", at, False
        while kind := atom(at):
            on, kinds, at = on or not kinds and kind[2], kinds + kind[0], kind[1]
            gap = re.match(r"\s+", s[at:])
            if not gap or not atom(at + gap.end()):
                break
            at += gap.end()
        items.append((kinds, on, begin, at, before))
        before = _AND_THEN.match(s, at)
        if not (before["comma"] or before["or"]) or not atom(before.end()):
            break
        at = before.end()
    lead, tail, groups = s[:start], s[items[-1][3]:], [[items[0][2], items[0][3], ""]]
    for i in range(1, len(items)):
        (a, _, _, _, _), (b, on, begin, end, sep) = items[i - 1], items[i]
        listed = bool(sep["or"]) or any(x[4]["or"] for x in items[i + 1:])
        apart = listed and (a in ("H", "DH", "TH") and b[0] in "DT" and (on or sep["no"]) or a in ("D", "T") and b[0] == "H" or {a, b} == {"D", "T"} or {a, b} <= {"HD", "DH", "HT", "TH"} or
                            a == "HD" and b == "D" and (sep["no"] or _WEEKEND.search(s[begin:end])))
        if apart:
            groups.append([begin, end, sep["no"] if re.search(r"calls?|mails?|meeting|demo|letter|message|outreach", sep["no"] or "", re.I) else ""])          # ("... and no e-mails on Fridays")
        else:
            groups[-1][1] = end
    if len(groups) == 1:
        return [s]
    return [f"{s[:no.start()] + own if own else lead}{s[a:b]}{tail if i == len(groups) - 1 else '.'}" for i, (a, b, own) in enumerate(groups)]


def _sentences(text: str) -> list[str]:
    out, text = [], _AFTER_AND_BEFORE.sub(_after_and_before, in_figures(_with_dates(text)))
    text = "\n".join("Only " + _NO_OTHER.sub("", s) if _NO_OTHER.search(s) and (_span(s) or _days(s)) and not _NO.search(_NO_OTHER.sub("", s)) else _or_between(s)
                     for s in map(_without_idle_nos, re.split(r"(?<=[.!?;])\s+|\n+", text)))
    for s in (y for x in re.split(r"(?<=[.!?;])\s+|\n+", re.sub(r"\b(?:12 )?(?:noon|midday)\b", "12:00", text, flags=re.I)) for w in _each_kind(x) for z in _over_days(w) for y in _one_by_one(_none_then(z))):
        if out and _ONLY_THEN.match(s) and not (_days(s) or _spans(s) or _NO.search(s)) and len(_spans(out[-1])) == 1 and not (_WRITE.search(_THEY_READ.sub(" ", out[-1])) or _CALL.search(out[-1]) or _named_dates(out[-1]) or is_question(out[-1]) or _NO.search(out[-1])):
            what = [w for at, w in ((_WRITE, "e-mails"), (_CALL, "calls")) if at.search(s)]
            s = f"{' and '.join(what)} only {' and '.join(DAY_NAMES[d] for d in sorted(_days(out[-1])))} {out[-1][_spans(out[-1])[0][0]:].rstrip(' .;')}." if what else s
        elif out and _NOT_THEN.match(s) and not (_days(s) or _spans(s)) and _days(out[-1]) and not (_WRITE.search(out[-1]) or re.search(r"\bcalls?\b", out[-1], re.I) or _named_dates(out[-1]) or is_question(out[-1])) and _edges(out[-1]) == (None, None):
            what, span = [w for at, w in ((_WRITE, "e-mails"), (_CALL, "calls")) if at.search(s)], _span(out[-1])
            s = f"no {' and '.join(what)} on {' and '.join(DAY_NAMES[d] for d in sorted(_days(out[-1])))}" + (f" between {_hhmm(span[0] // 60)} and {_hhmm(span[1] // 60)}" if span and span[0] < span[1] else "") + "." if what else s
        if out and _GOES_ON.match(s) and not _WRITE.search(s) and not _CALL.search(s) and not re.search(r"\bphone\b", out[-1], re.I):
            about = [w.group(0) for w in (_WRITE.search(out[-1]), _CALL.search(out[-1])) if w]
            s = f"{about[0]}: {s}" if len(about) == 1 else s
        elif out and _GOES_CLOSED.match(s) and _spans(s) and not _spans(out[-1]) and _edges(out[-1]) != (None, None) and not (_WRITE.search(s) or _CALL.search(s)):          # "No calls before 09:00 or after 17:00; lunch break 12:00-13:00"
            about = [w.group(0) for w in (_WRITE.search(out[-1]), _CALL.search(out[-1])) if w]
            s = f"no {about[0]} between {_hhmm(_spans(s)[0][2] // 60)} and {_hhmm(_spans(s)[0][3] // 60)}" if len(about) == 1 else s
        elif out and _NEXT_DAYS.match(s) and _spans(s) and not _spans(out[-1]) and _NO.search(out[-1]) and not _NO.search(s) and not (_WRITE.search(s) or _CALL.search(s)) and not out[-1].rstrip().endswith(":"):
            about = [w.group(0) for w in (_WRITE.search(out[-1]), _CALL.search(out[-1])) if w]          # "No emails on Sundays; Monday to Saturday eight to five."
            s = f"{about[0]} {s}" if len(about) == 1 else s
        elif out and _GOES_CLOSED.match(s) and _spans(s) and _spans(out[-1]) and (_WRITE.search(out[-1]) or _CALL.search(out[-1])):       # "... Closed 12:00-13:00 for lunch."
            out[-1] = f"{out[-1].rstrip(' .;')}, {s.lstrip()}"
            continue
        elif out and _NEXT_DAYS.match(s) and not _WRITE.search(s) and not _CALL.search(s) and not _NO.search(s + out[-1]) and (_spans(s) or _TILL.search(s)) and (_spans(out[-1]) or _days(out[-1])):
            out[-1] = f"{out[-1].rstrip(' .;')}, on {s.lstrip()}"
            continue
        out.append(s)
    return [s for s in out if not is_question(s)]


def read_rule(rule: dict, about: str) -> list | None:
    """about: 'mail' or 'call'."""
    word = _WRITE if about == "mail" else _CALL
    for text in (rule.get("rule") or "", " ".join(rule.get("quotes") or [])):
        said = _sentences(text) if about == "mail" else [_closed_for_calls(s) for s in _sentences(text)]
        dated = any(_dated(s, about)[0] for s in said)           # (what its quote leaves out, "so no calls on Tuesday", is said by the rule: a date)
        got = [x for s in said for s in [_dated(s, about)[1]] if word.search(s) for s in [_about(s, word)] if
               not (about == "mail" and _CALL.search(s) and not re.search(r"\b(write|writing|e-?mails?|mails?)\b", s, re.I)) for x in [_limit(s)] if x]
        if got:
            week = _together(got)
            plain = any(word.search(s) and _NO.search(s) and _days(s) == {0, 1, 2, 3, 4} and not (_spans(s) or _ONLY.search(s) or _BUT.search(s) or _edges(s) != (None, None)) for s in said)
            if not any(week[:5]) and week[5] == week[6] == FULL and not plain and not re.search(r"\b(?:weekends?|saturdays?|sundays?)\b", text, re.I):
                return None                                # closed from Monday to Friday and open at the weekend, and nobody spoke of a weekend: read wrongly
            return week
        if dated:
            return None
    return None


def same_limit(a: dict, b: dict) -> bool:
    """Do two rules both say on which days, or both between which hours, one kind of thing may happen?"""
    def days(week):
        return None in week
    for about in ("mail", "call"):
        x, y = read_rule(a, about), read_rule(b, about)
        if x and y and days(x) == days(y):
            return True
    return False


def read(rules: list[dict], about: str) -> list | None:
    got = [x for r in rules if not r.get("superseded_by") for x in [read_rule(r, about)] if x]
    out = _together(got) if got else None
    return out if out and any(out) and out != [FULL] * 7 else None


# "never book a call into the half hour straight after one of the owner's meetings", "leave 15 minutes between calls"
_LONG = r"\b(?:(?P<half>half (?:an )?hour)|(?P<quarter>quarter of an hour)|(?P<n>\d+|an|a|the|one|two)[- ]?(?P<unit>minutes?|mins?|hours?)\b)"
_MEET = r"(?:meetings?|calls?|appointments?)"
_AFTER = re.compile(rf"\b(?:straight|right|directly|immediately|just) (?:after|behind)\b[^.;]{{0,50}}\b{_MEET}\b", re.I)
_LONG_AFTER = re.compile(rf"{_LONG}[^.;,]{{0,20}}\bafter\b[^.;]{{0,50}}\b{_MEET}\b", re.I)
_BEFORE = re.compile(rf"\b(?:straight|right|directly|immediately|just) before\b(?! the call)[^.;]{{0,50}}\b{_MEET}\b", re.I)
_LONG_BEFORE = re.compile(rf"{_LONG}[^.;,]{{0,20}}\bbefore\b(?! the (?:next )?(?:sales )?call| you| (?:sending|writing|e?mailing))[^.;]{{0,50}}\b{_MEET}\b", re.I)
# "no calls right after a meeting", "30 minutes before the next call": the thing itself is a call of ours, whatever the verb
_OUR_CALL = re.compile(r"\b(?:no|never|not) (?:an? |any )?(?:sales |new |other )?calls?\b(?! (?:them|him|her|the|a|us|back)\b)|\bbefore (?:the|a|any) (?:next|new|other|sales) (?:sales )?call\b", re.I)
_BETWEEN = re.compile(rf"\bback[- ]to[- ]back\b|{_LONG}[^.;,]{{0,20}}\bbetween\b[^.;]{{0,30}}\b{_MEET}\b", re.I)
_KEEP = re.compile(r"\b(?:leave|keep|allow|needs?|wants?|there (?:must|has to|should) be)\b", re.I)


def rest(rules: list[dict]) -> tuple[float, float, bool]:
    """(seconds free after a meeting, before one, does a call of ours count as a meeting). A time without a length is one slot: -1."""
    after = before = 0.0
    ours = False
    for r in rules:
        if r.get("superseded_by"):
            continue
        for s in _sentences(" ".join(r.get("quotes") or []) or r.get("rule") or ""):
            both, one, ahead = _BETWEEN.search(s), _LONG_AFTER.search(s) or _AFTER.search(s), _LONG_BEFORE.search(s) or _BEFORE.search(s)
            if one and ahead and one.start() <= ahead.start() and not re.search(r"\bor\b", s[one.start():ahead.end()], re.I):
                ahead = None                                    # "leave 30 minutes after a meeting before a call": one gap, not two
            if not (both or one or ahead) or not (_NO.search(s) or _KEEP.search(s)) or not _CALL.search(s) or "?" in s or \
                    not (both or re.search(r"\b(?:book|put|place|schedul\w*|slots?|free|gaps?|breaks?|buffer|rest)\b", s, re.I) or _OUR_CALL.search(s)):
                continue
            n, g = -1.0, next((m.groupdict() for m in (both, one, ahead) if m and any(m.groupdict().values())), {})               # (only a length that belongs to the gap: "our demos are 60 minutes, so ..." is none)
            if any(g.values()):
                n = 1800.0 if g["half"] else 900.0 if g["quarter"] else (
                    float({"a": 1, "an": 1, "the": 1, "one": 1, "two": 2}.get(g["n"].lower(), g["n"]))) * (3600 if g["unit"].lower().startswith("h") else 60)
            if n > 4 * 3600:                                        # "48 hours after a call to prepare the offer" is no rest between calls
                continue
            if both or one:
                after = n if n > after or not after else after
            if both or ahead:
                before = n if n > before or not before else before
            if both:
                ours = ours or bool(re.search(r"\bcalls\b", s, re.I) and not re.search(r"\bwith\b[^.;]{0,25}\b(?:meeting|appointment)", s, re.I))
    return after, before, ours


def beside_meetings(times: list[float], our_calls: list[float], need: tuple[float, float, bool], now: float | None) -> set[float]:
    """The open times that lie too close to something in the owner's calendar. A calendar lists only what is free; what is there shows as a hole:
    a time of day that is open on other days and missing on this one. A hole that a call of ours made does not count, unless the rule says so."""
    after, before, ours = need
    if not (after or before) or len(times) < 3 or now is None:
        return set()
    here = sorted(set(times))
    gaps = [b - a for a, b in zip(here, here[1:])]
    step = max(set(gaps), key=lambda g: (gaps.count(g), -g))                  # the usual distance: one odd time changes nothing
    if not 300 <= step <= 7200:
        return set()
    days = {t // 86400 for t in here}
    daily = {x for x in {t % 86400 for t in here} if 2 * sum(d * 86400 + x in here for d in days) >= len(days)}      # open on most days
    # a meeting at the same hour every day is open on no day: a short hole between times that are open on most days
    known = sorted(daily)
    if step <= 3600 and known and len(known) >= 0.75 * ((known[-1] - known[0]) / step + 1):
        daily |= {a + k * step for a, b in zip(known, known[1:]) if step < b - a <= 3 * step for k in range(1, int((b - a) / step + 0.999))}
    free = set(here) | (set() if ours else set(our_calls))

    def held(t: float) -> bool:
        return t > now and t % 86400 in daily and t not in free

    def far(n: float) -> int:
        return 1 if n < 0 else -int(-n // step)
    return {t for t in here if any(held(t - k * step) for k in range(1, far(after) + 1)) or any(held(t + k * step) for k in range(1, far(before) + 1))}


def is_open(week: list | None, at: float, margin: float = 0) -> bool:
    """at: seconds since 1970 (UTC). margin: stop this long before the end; our clock is as old as the last event."""
    if week is None:
        return True
    t = datetime.fromtimestamp(at, timezone.utc)
    now, day, after = t.hour * 3600 + t.minute * 60 + t.second, week[t.weekday()], week[(t.weekday() + 1) % 7]
    return day is not None and day[0] <= now < day[1] - (margin if day[1] < 86400 or after is None or after[0] else 0)          # (a call that begins at 23:45 before a closed day)


def next_open(week: list, at: float) -> float:
    """When the hours begin next, from a moment at which they are closed."""
    t = datetime.fromtimestamp(at, timezone.utc)
    start = t.replace(hour=0, minute=0, second=0, microsecond=0)
    for i in range(8):
        d = start + timedelta(days=i)
        day = week[d.weekday()]
        if day is not None and d.timestamp() + day[0] > at:
            return d.timestamp() + day[0]
    return at + 86400
