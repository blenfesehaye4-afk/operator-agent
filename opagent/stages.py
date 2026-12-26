"""The pipeline's stages and the one rule for moving a team between them (used by Operator.move, the only writer).

Who may set what:
  service   contacted, call_booked and pilot_ordered are facts of the outside world: the mail, calendar or delivery
            service acknowledged something. An agent cannot claim them.
  agent     the other stages. A routine reply never moves a team backwards (a booked call stays booked), but a team
            may always leave: declined, not_now, unfit, a hand-off to the owner.
  owner     the owner's word also reopens a parked team.
Reopening: a team that said no, went quiet or was handed over comes back only after it wrote to us again.
Opted out is final for the agents, the services and the owner's word; only a colleague of that person who writes to us for themselves opens the team again.
"""
from __future__ import annotations

PROGRESS = {"new": 0, "needs_review": 1, "scored": 1, "contacted": 2, "in_conversation": 3, "call_proposed": 4,
            "call_booked": 5, "pilot_signed": 6, "pilot_ordered": 7}
SERVICE_BACKED = {"contacted", "call_booked", "pilot_ordered"}
PARKED = {"declined", "not_now", "silent", "unfit", "handed_to_owner"}      # a disposition; can be reopened
WITHDRAWN = {"declined", "not_now", "unfit", "opted_out"}   # they said no, or we did: nothing already queued may go out
FINAL = {"opted_out"}
# a team in one of these needs nothing more from the agents before the run ends
SETTLED = {"call_booked", "pilot_ordered", "opted_out"} | PARKED
AGENT_STAGES = ("scored", "unfit", "in_conversation", "call_proposed", "declined", "handed_to_owner", "pilot_signed",
                "silent", "not_now")


def refuse(current: str, new: str, by: str, wrote_since: bool = False) -> str | None:
    """Why this move is not allowed, or None. `wrote_since`: the team wrote to us after the current stage was set."""
    if new not in PROGRESS and new not in PARKED and new not in FINAL:
        return f"unknown stage {new!r}"
    if current in FINAL and new != current:
        if by == "colleague" and new == "in_conversation":       # (somebody else there wrote to us for themselves: the stop of one person is about that person)
            return None
        return f"{current} is final"
    if by == "agent" and new in SERVICE_BACKED:
        return f"only the service that did it can set {new}"
    if new in PARKED or new in FINAL:
        if current == "pilot_ordered" and new != "opted_out" and not (new == "handed_to_owner" and by == "service"):       # (the service said that the order failed)
            return "a pilot is ordered: changing that is the owner's decision"
        if new == "silent" and PROGRESS.get(current, 0) > PROGRESS["contacted"] and by != "clock":      # clock: a reminder had no answer either
            return f"{current}: they have answered, so they are not silent"
        if new == "unfit" and by == "agent" and PROGRESS.get(current, 0) >= PROGRESS["call_booked"]:
            return f"{current}: they are past the fit question"
        return None
    if current in PARKED:
        if by == "service" and (new == "contacted" or current in WITHDRAWN):
            return f"{current}: a late acknowledgement does not reopen them"
        if by in ("service", "owner") or wrote_since or by == "clock" and current == "not_now":          # (the day they named has come)
            return None
        return f"{current}: reopened only when they write again"
    if PROGRESS[new] < PROGRESS.get(current, 0):
        return f"{new} would undo {current}"
    return None
