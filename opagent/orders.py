"""The states of a pilot order and the one rule for moving between them.

Three writers change an order: the submission's answer, the delivery service's pushed updates and our own polls. All
go through Operator.order_transition, which asks `next_state` here, so the rule is the same for each:
  * an order only moves forward: a late 'building' after 'live' changes nothing;
  * a finished order (live, failed, cancelled) stays finished;
  * another service may have its own words. A word we know as a synonym counts as ours (known_as). Any other word is the
    news of the day: it is stored as it is, the order still holds its place, and the customer is told; when it sounds like
    trouble (looks_stuck) the owner is told as well.
"""
from __future__ import annotations

import re

RANK = {"submitting": 0, "submitted": 1, "queued": 1, "accepted": 1, "received": 1, "confirmed": 1, "scheduled": 1, "planned": 1,
        "discovering": 2, "onboarding": 2, "started": 2, "building": 3, "in_progress": 3, "testing": 4, "in_review": 4,
        "first_results": 5, "deploying": 5, "live": 9, "failed": 9, "cancelled": 9}
SAME = {"completed": "live", "complete": "live", "done": "live", "delivered": "live", "finished": "live", "released": "live",
        "canceled": "cancelled", "rejected": "failed", "refused": "failed", "declined": "failed", "pending": "queued", "review": "in_review",
        "running": "in_progress", "active": "in_progress", "working": "in_progress", "ongoing": "in_progress"}
_STUCK = re.compile(r"(?:^|_)(?:hold|pause|block|delay|error|problem|issue|suspend|stuck|late(?:_|$)|expir|lost|fail|a?wait|"
                    r"need|attention|action|clos|stop|halt)")
DONE = ("live", "failed", "cancelled")
NOT_DONE_SQL = "state NOT IN ('live','failed','cancelled')"      # an order that still holds a pilot place (capacity)

# what each state means, in the words an agent can pass on (opagent/context.py: the pilot agent's order source)
MEANS = {"submitting": "approved by the owner, being sent to the delivery service", "submitted": "waiting for its turn",
         "queued": "waiting for its turn", "accepted": "waiting for its turn",
         "discovering": "we are working out what each change needs, before building", "building": "being built",
         "in_progress": "being worked on", "received": "received, not started yet", "confirmed": "confirmed, not started yet",
         "scheduled": "planned, not started yet", "planned": "planned, not started yet", "onboarding": "being set up",
         "started": "the work has started", "in_review": "being checked", "first_results": "the first results are there", "testing": "being tested", "deploying": "being released",
         "live": "released; the team now looks at each change and accepts or rejects it"}


THEIR_WORD = "the delivery service's own word: pass it on in plain words and explain no more than it says"


def known_as(state) -> str:
    """The service's word for a state, written the way we write states, and our own word where it means the same."""
    word = re.sub(r"[\s\-]+", "_", str(state or "").strip().lower())[:60]
    return SAME.get(word, word)


def looks_stuck(state: str) -> bool:
    """A word we do not know that sounds as if the order does not go on by itself."""
    return state not in RANK and bool(_STUCK.search(state))


NOT_BEGUN = {"submitted", "queued", "received", "accepted", "confirmed"}


def same_news(told: str, new: str, note: str | None) -> bool:
    """Two words for 'we have it and have not begun': a customer who heard the first needs no message about the second
    (practice week 7: two messages in an hour that said the same), unless the service adds a figure, such as a date."""
    return told in NOT_BEGUN and new in NOT_BEGUN and not re.search(r"\d", note or "")


def begun(state: str) -> bool:
    return RANK.get(state, 0) >= 2 and state not in ("failed", "cancelled")


def next_state(current: str | None, new: str) -> tuple[bool, str]:
    """May an order in `current` move to `new`? Returns (yes/no, why not)."""
    if not new:
        return False, "no state given"
    if current in DONE:
        return False, f"the order is already {current}"
    if new == current:
        return False, "unchanged"
    if RANK.get(new, 9) < RANK.get(current or "", -1):
        return False, f"{new} is older than {current}"
    return True, ""
