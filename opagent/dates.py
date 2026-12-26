"""From which day does somebody want to hear from us? Read out of words, against the run's own calendar.

Practice market 10 (25 Dec 2026, the first one of 28 days): thirteen of twenty companies had said when they want to be written to ("First contact from
19 January", "write to me again in two weeks, any day from Monday 24 January"). Eight were written to before the day; five were parked with the
date in the reason, and nobody ever came back. An agent decides what to say; that a day has come is for code to notice.

`not_before(text, today)` gives that day, or None. Two things have to stand together in one part of a sentence: a word about being written to (or about
being away) and a date with a word that says "from then on" ("from", "not before", "away until", "again in two weeks"). "We open on 19 January"
says nothing about us, and "write to me before 19 January" is the other way round. When several are named the latest counts: too late costs days,
too early costs the customer. In a public profile, where most sentences are about their own business, fewer words count."""
from __future__ import annotations

import re
from datetime import date, timedelta

MONTHS = "january february march april may june july august september october november december".split()
_M = r"(?P<m{n}>" + "|".join(f"{m[:3]}(?:{m[3:]})?" if m != "may" else "may" for m in MONTHS) + r"|sept)\b\.?"
_DAY = r"(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day|(?:mon|tue|wed|thu|fri|sat|sun)\.?),?\s+(?:the\s+)?"
_ORD = r"(?:st|nd|rd|th)?"
_PART = {"start": 1, "beginning": 1, "early": 1, "mid": 15, "middle": 15, "end": 25, "late": 25}
_DATE = re.compile(rf"(?:{_DAY})?(?:(?P<iso>\d{{4}}-\d{{2}}-\d{{2}})|(?!24/7)(?<![\d/.])(?P<a>\d{{1,2}})(?P<sep>[/.])(?P<b>\d{{1,2}})(?:(?P=sep)(?P<c>\d{{4}})|(?<=\d)\.(?!\d)|(?<=/\d)(?![\d/.])|(?<=/\d\d)(?![\d/.]))|"
                   rf"(?P<d1>\d{{1,2}}){_ORD}\s+(?:of\s+)?{_M.format(n=1)}(?:,?\s+(?P<y1>\d{{4}}))?|{_M.format(n=2)}\s+(?P<d2>\d{{1,2}}){_ORD}(?![\d:])(?:,?\s+(?P<y2>\d{{4}}))?|"
                   rf"(?:the\s+)?(?P<part>{'|'.join(_PART)})[\s-]+(?:of\s+|in\s+)?(?:(?P<this>the month|this month)\b|{_M.format(n=3)})|(?<=\bin )(?-i:(?=[A-Z])){_M.format(n=4)}(?!\s*\d)|(?:(?<=\buntil )|(?<=\bbefore )|(?<=\bfrom )|(?<=\bafter ))(?-i:(?=[A-Z])){_M.format(n=5)}(?!\s*\d))", re.I)
_COUNT = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "fourteen": 14, "a couple of": 2, "a few": 3}
_SOON = re.compile(r"\bin\s+(?:about\s+|around\s+)?(?P<n>\d{1,2}|a couple of|a few|" + "|".join(k for k in _COUNT if " " not in k) + r")\s+(?P<u>day|week|month)s?(?:['\u2019]?s? time)?\b|\bin (?P<fort>a fortnight)\b|\bnext\s+(?P<next>week|month)\b", re.I)
# is this part of the sentence about writing to them?
_ABOUT_US = re.compile(r"\b(?:contact\w*|writ(?:e|es|ing|ten)|hear(?:s|ing)? (?:from|again|back)|e-?mail(?:s|ed|ing)?|mail(?:s|ed|ing)?|messages?|reach(?:ing)?(?: out)?|approach\w*|call(?:s|ed|ing)?|ring|phone|talk|speak|(?:in|be in) touch|"
                       r"(?:get|come|check|circle|be|report) back|try (?:me|us|them|him|her|again)|(?:me|us) again|alone|chas\w+|disturb\w*|follow(?:ing)?[ -]?up|remind\w*|knock\w*|a line|hold off|wait|earliest)\b", re.I)
_PLAINLY_US = re.compile(r"\b(?:first contact|(?:no|vendor|supplier|sales|outside) contact|reach(?:ed)? out|contact (?:before|until|till|after)|(?:not |to be |only be |may be |be )contact\w*|contact (?:them|her|him|only|from|not)|(?:write|mail|e-?mail|call) (?:to )?(?:them|her|him|only|from|not)|hear from|left alone|leave (?:them|her|him|us|me) alone|"
                         r"approach(?:ed)?|do not disturb|(?:asked|asks|wants?|wish\w*|prefers?) (?:\w+ ){0,3}?(?:to be )?(?:contacted|written to|approached|called|mailed)|asked (?:\w+ ){0,6}?for a (?:line|call|mail|message))\b", re.I)
_GONE = re.compile(r"\b(?:away|out of (?:the )?office|out until|on (?:\w+ )?(?:leave|holiday|vacation)|closed|shut|busy|tied up|not (?:in|available|reachable)|unavailable|no time|back (?:on|from|in|at|the week)|back(?= \d)|return(?:s|ing)?)\b", re.I)
_NO = re.compile(r"\b(?:not|no|nobody|nothing|never|cannot|no earlier)\b|n['\u2019]t\b", re.I)
_STILL = re.compile(r"\b(?:not|no|alone|wait|hold(?:ing)? off|never|nothing|nobody)\b|n['\u2019]t\b", re.I)
_DAYS_WORD = re.compile(r"(?:\b(?:the|on|at|by|about|around)\s*|\b(?:the )?week (?:of|commencing|beginning|starting)\s*(?:the\s*)?)+$", re.I)
_BACK = re.compile(r"\b(?:back|return(?:s|ing)?)\b[^,;]{0,25}$", re.I)                    # "back from leave on the 17th"
_AFTER_SOMETHING = re.compile(r"\b(?:after|once)\s+(?:the|our|my|that|this)\b[^,;]{0,40}$", re.I)       # "after the board meeting on the 21st"
_STARTS_WITH_NOT = re.compile(r"^\W*(?:(?:but|sorry|please)\W+)*(?:not|no) (?:before|until|till|earlier than)\b", re.I)
_NEW_YEAR = re.compile(r"\b(?:in|until|after|from) the (?:new year|holidays|christmas break|christmas holidays)\b|\bafter (?:christmas|new year)\b", re.I)
_ALWAYS_FROM = re.compile(r"\b(?:any (?:day|time) (?:from|after)|on or after|(?:no|not) earlier than|(?:again|contact|earliest)(?: \w+)?(?: \w+)?(?: from)?|from .{0,3}on)\s*$", re.I)
_FROM = re.compile(r"\b(?:from|as of|as from|starting|beginning|earliest(?: is)?|between|in|back|again|wait for|reach out|return\w*|(?:contact|write|call|mail|try|speak|talk|hear|come|get|ring|phone)(?: (?!before|by|until|till|after)\w+){0,4}?)\s*$", re.I)
_BEFORE, _UNTIL_AFTER, _UNTIL, _AFTER = (re.compile(rf"\b(?:{w})\s*$", re.I) for w in ("before|ahead of|prior to|earlier than|by", "(?:until|till|til) after", "until|till|til|through", "after|past|once"))
MOST_DAYS = 200          # a date further off is no plan of this run


def _made(day: int, month: int, today: date, year: str | None = None) -> date | None:
    """The next such day, also when the year does not say it ("29 February")."""
    for y in ([int(year)] if year else range(today.year, today.year + 5)):
        try:
            d = date(y, month, day)
        except ValueError:
            continue
        if year or d >= today - timedelta(days=60):
            return d
    return None


def _month(word: str) -> int:
    return next(i for i, x in enumerate(MONTHS, 1) if x.startswith(word.lower()[:3]))


def _written(m: re.Match) -> slice:
    """"12/10 and 14/10": the second one can only be a day and a month, so the first one is read the same way."""
    others = [(int(x["a"]), int(x["b"])) for x in _DATE.finditer(m.string) if x["a"] and x["sep"] == m["sep"]]
    day_first, month_first = any(a > 12 for a, _ in others), any(b > 12 for _, b in others)
    return slice(0, 2) if day_first == month_first else slice(0, 1) if day_first else slice(1, 2)


def either_way(m: re.Match, today: date) -> list[date]:
    """Both days that "12/10" may be, when nothing says which."""
    if not m["a"] or m["sep"] != "/" or _written(m) != slice(0, 2) or max(int(m["a"]), int(m["b"])) > 12:
        return []
    return [d for x, y in ((m["a"], m["b"]), (m["b"], m["a"])) for d in [_made(int(x), int(y), today, m["c"])] if d]


def _of(m: re.Match, today: date) -> date | None:
    if m["iso"]:
        try:
            return date.fromisoformat(m["iso"])
        except ValueError:
            return None
    if m["a"]:                                               # 24/01/2028, 24.1.; "03/02/2028" may be either: the later one, unless another date in the text says how they write them
        ways = _written(m)
        both = [d for x, y in ((m["a"], m["b"]), (m["b"], m["a"]))[ways] if 1 <= int(y) <= 12 for d in [_made(int(x), int(y), today, m["c"])] if d]
        near = [d for d in both if today < d <= today + timedelta(days=MOST_DAYS)] or both
        return (max(near) if m["sep"] == "/" else both[0]) if both else None
    if m["part"]:
        day = _PART[m["part"].lower()]
        return _made(day, today.month, today) if m["this"] else _made(day, _month(m["m3"]), today)
    if m["m4"] or m["m5"]:
        return _made(1, _month(m["m4"] or m["m5"]), today)
    day, word, year = (m["d1"], m["m1"], m["y1"]) if m["d1"] else (m["d2"], m["m2"], m["y2"])
    return _made(int(day), _month(word), today, year)


def _month_on(d: date, n: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(y, m + 1, min(d.day, 28))


def not_before(text: str, today: date, profile: bool = False) -> date | None:
    found = []
    for s in re.split(r"(?<=[.!?;])\s+(?=[A-Z\"'(\u201c])|\n+", str(text or "")):
        about, at = _PLAINLY_US if profile else _ABOUT_US, 0
        s = re.sub(r"\b(contact|write|call|mail|e-?mail)\s*:\s*", r"\1 ", s, flags=re.I)           # ("First contact: from 19.01.2028")
        for part in re.split(r"([,;:()\u2013\u2014]\s*|\s-\s|\s(?:and|but|so|because|as|since|while|when)\s)", s):
            start, at = at, at + len(part)
            says, gone = about.search(part) or not profile and _STARTS_WITH_NOT.search(part), not profile and _GONE.search(part)
            if (says or gone) and _NEW_YEAR.search(part) and today.month >= 10 and not re.search(r"\bbefore\b", part, re.I):
                found.append(date(today.year + 1, 1, 3))
            for m in _DATE.finditer(part):
                d, head = _of(m, today), _DAYS_WORD.sub("", part[:m.start()]).rstrip()
                if d is None:
                    continue
                if not says and not gone and not (_ALWAYS_FROM.search(head) and about.search(s[:start])):          # ("write to me again in two weeks, any day from Monday 24 January")
                    continue
                if _BEFORE.search(head):
                    if _NO.search(head) and not re.search(r"\bby\s*$", head, re.I):                    # "not before the 19th"
                        found.append(d)
                elif _UNTIL_AFTER.search(head):
                    found.append(d + timedelta(days=1))
                elif _UNTIL.search(head):                    # "welcome until the 19th" sets an end, "away until Friday" is still away on Friday
                    found += [d] if _STILL.search(head) else [d + timedelta(days=1 if m["m5"] is None else 0)] if gone else []
                elif _AFTER_SOMETHING.search(head) and says and not _NO.search(head):
                    found.append(d + timedelta(days=1))
                elif _AFTER.search(head) and not re.search(r"\bon or after\s*$", head, re.I):
                    if not _NO.search(head):                 # "do not write after the 15th" sets an end
                        found.append(_month_on(d, 1) if m["m5"] else d + timedelta(days=1))
                elif m["m4"] and _NO.search(head):          # "not in January": from the next month on
                    found.append(_month_on(d, 1))
                elif _ALWAYS_FROM.search(head) or _FROM.search(head) or m["m4"] or gone and _BACK.search(head):
                    found.append(d)
            for m in _SOON.finditer(part) if about.search(part) and not profile else ():
                if m.start() < about.search(part).start() or re.search(r"\b(?:before|within|by|until|for)\b", part[about.search(part).start():m.start()], re.I) or about.search(part[:m.start()]) is None:
                    continue                                 # ("write to me before the board meeting in 3 weeks")
                if m["fort"]:
                    found.append(today + timedelta(days=14))
                elif m["next"]:
                    found.append(today + timedelta(days=7 - today.weekday()) if m["next"].lower() == "week" else _month_on(today.replace(day=1), 1))
                else:
                    n, u = int(m["n"]) if m["n"].isdigit() else _COUNT[m["n"].lower()], m["u"].lower()
                    found.append(_month_on(today, n) if u == "month" else today + timedelta(days=n * (7 if u == "week" else 1)))
    ahead = [d for d in found if today < d <= today + timedelta(days=MOST_DAYS)]
    return max(ahead) if ahead else None


def said(d: date) -> str:
    return f"{d:%A} {d.day} {d:%B} {d.year}"
