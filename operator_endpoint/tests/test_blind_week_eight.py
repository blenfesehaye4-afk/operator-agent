"""25 Dec 2026, practice week 8: the calendar's agenda, which the customer reads, held the agent's own words to the owner about how it chose the time."""
from operator_endpoint.adapters import CALL_IS_ABOUT

from .conftest import MARKET
from .test_blind_week_five import week


def test_the_customer_does_not_read_the_agents_reasons_in_the_invitation(h):
    h.start()
    cal, all_of = week(h)
    sent = []
    cal._call = lambda op, values, given=None: sent.append(values) or {"status": "booked", "ok": True, "booking_id": "b1", "_raw": {"ok": True}}
    args = {"prospect_id": MARKET[0]["company"]["id"], "person_id": MARKET[0]["people"][0]["id"], "slot": next(iter(all_of)),
            "reason": "This takes the place of the request for Thu 15:00. The owner only takes calls on the hour."}
    cal.book("call:x", args)
    assert sent[0]["reason"] == CALL_IS_ABOUT and args["reason"].startswith("This takes the place")
