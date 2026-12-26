"""When the owner's people may be called, and when a mail may leave: the owner's rules on hours, kept on the clock on which they were said.

"No letters on Sundays" ends at the owner's midnight and not at the one of UTC, "the first Monday of the month" is a Monday where the owner lives, and "08:30" is another moment
of UTC after the clocks change. So a rule that speaks of the owner's own clock is asked with the owner's own time, for each moment by itself. Only a rule that names UTC or
another clock is put into UTC first (worldread.in_utc)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from opagent import hours

from . import worldread

ORDER = ("date", "hours", "break")


_LAST: dict = {}


def of(rules: list[dict], about: str, home: str | None, only: list | None = None, start: float | None = None) -> "OwnersHours":
    """The same as OwnersHours(...), kept for the next question while the rules stay as they are."""
    key = (about, home, None if only is None else tuple(only), start and round(start / 60), tuple((r.get("id"), r.get("rule"), tuple(r.get("quotes") or []), bool(r.get("superseded_by")), r.get("learned_at_days")) for r in rules))
    if key not in _LAST:
        for old in list(_LAST)[:max(0, len(_LAST) - 11)]:
            _LAST.pop(old, None)
        _LAST[key] = OwnersHours(rules, about, home, only, start)
    return _LAST[key]


class OwnersHours:
    def __init__(self, rules: list[dict], about: str, home: str | None, only: list | None = None, start: float | None = None):
        """about: 'mail' or 'call'. only: the ids of the rules that count; the others still explain the clocks. start: the first moment of the run; what the owner says
        after it about "Tuesday" is about the next one."""
        if start is not None:
            zone = worldread.own_zone(rules, start, home) or timezone.utc                              # (their Sunday evening may be our Monday)
            said = lambda r: datetime.fromtimestamp(start + 86400 * float(r.get("learned_at_days") or 0), zone).date()  # noqa: E731
            rules = [{**(hours.one_day(r, said(r)) if float(r.get("learned_at_days") or 0) > 0.05 else r), "said_on": said(r)} for r in rules]
            rules = hours.told_again(rules, about, lambda q, s: hours.one_day({"rule": re.sub(r"\btomorrow\b", (said(q) + timedelta(days=1)).strftime("%d %B").lstrip("0"), s), "quotes": []}, said(q))["rule"])
        self.rules, self.about, self.home, self.only, self._zones, self._split, self._read, self._days = rules, about, home, only, None, {}, {}, {}

    def _parts(self, t: float) -> list[tuple]:
        """[(seconds to add to UTC, the week, the breaks, the closed dates)] for the day of this moment. A calendar asks for hundreds of moments: what is read once is kept."""
        if self._zones is None:
            self._zones = (worldread.own_zone(self.rules, t, self.home), worldread.zones_in(self.rules, t, self.home))
        off = lambda z: datetime.fromtimestamp(t, z).utcoffset().total_seconds() if z else 0.0  # noqa: E731
        ahead, clocks = off(self._zones[0]), tuple(map(off, self._zones[1]))
        utc_day, own_day = (datetime.fromtimestamp(x, timezone.utc).date() for x in (t, t + ahead))
        key = (ahead, clocks, utc_day, own_day)
        if key not in self._days:
            if key[:2] not in self._split:                        # (another distance from UTC, here or in a zone that a rule names: the clocks have changed)
                self._split[key[:2]] = worldread.by_clock(self.rules, t, self.home)
            out = []
            for rules, add, day in zip(self._split[key[:2]], (0.0, ahead), (utc_day, own_day)):
                rules = [hours.in_force(r, self.about, day) for r in rules if self.only is None or r.get("id") in self.only]
                if rules:
                    since = day - timedelta(days=30 + day.toordinal() % 7)
                    said = (since, tuple((r.get("rule"), tuple(r.get("quotes") or []), r.get("superseded_by"), r.get("midnight"), r.get("said_on")) for r in rules))
                    if said not in self._read:
                        self._read[said] = (hours.read(rules, self.about), hours.breaks(rules, self.about), hours.days_off(rules, self.about, since))
                    out.append((add, *self._read[said]))
            self._days[key] = out
        return self._days[key]

    def shut(self, t: float, margin: float = 0, lasts: float = 0, dates: bool = True, stops: bool = True) -> tuple[str, float, str] | None:
        """Why nothing may happen at this moment (seconds since 1970), or during something that begins then and `lasts` so long: ("date" / "hours" / "break", until when, the rule
        of the date). margin: the hours end this long before their end."""
        found = []
        for ahead, week, breaks, off in self._parts(t):
            at = t + ahead
            closed = [x for x in off if x[0] <= at < x[1] or at < x[0] < at + lasts] if dates else []
            if closed:
                found.append(("date", max(x[1] for x in closed) - ahead, closed[0][2]))
            if not hours.is_open(week, at, margin):
                found.append(("hours", hours.next_open(week, at) - ahead, ""))
            until = hours.in_break(breaks, at, max(lasts, margin)) if stops else None
            if until:
                found.append(("break", until - ahead, ""))
        if not found:
            return None
        first = min(found, key=lambda x: ORDER.index(x[0]))
        return first[0], max(x[1] for x in found), first[2]

    def ever_open(self, t: float) -> bool:
        """Is there a moment in the next eight days in which the hours and the breaks together leave the way open?"""
        at = t
        for _ in range(80):
            if at > t + 8 * 86400:
                return False
            x = self.shut(at, dates=False)
            if x is None:
                return True
            at = max(x[1], at + 60)
        return False

    def words(self, t: float) -> str:
        return repr([(week, breaks) for _, week, breaks, _ in self._parts(t)])
