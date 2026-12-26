"""A world whose tool names and record shapes nobody told us: automap.py, worldread.py and brief.py. No model calls: the
model's answer is given by the test, the code's checks are what is tested."""
import copy
import shutil
from datetime import timezone

import pytest

from opagent.registry import Registry, pilot_places
from operator_endpoint import automap, brief, worldread
from operator_endpoint.contract import Contract

from .conftest import REAL_MAP, REGISTRY


def tool(name, props, required=(), desc=""):
    return {"name": name, "description": desc, "inputSchema": {"type": "object", "properties": props, "required": list(required)}}


S = {"type": "string"}
TOOLS = {t["name"]: t for t in [
    tool("post_letter", {"recipient": S, "text": S, "dedup_key": S}, ["recipient", "text", "dedup_key"]),
    tool("diary_free", {"day": S}),
    tool("diary_book", {"start": S, "who": S, "client_key": S}, ["start", "who"]),
    tool("card_move", {"company": S, "column": {"type": "string", "enum": ["new", "talking", "won", "lost"]}}, ["company", "column"]),
]}


def m(op, name, args, values=()):
    return {"op": op, "tool": name, "why": "", "args": [{"arg": a, "from": f, "const": c} for a, f, c in args],
            "values": [{"arg": a, "ours": o, "theirs": t} for a, o, t in values]}


@pytest.fixture
def real():
    return Contract.load(REAL_MAP)


# --- which tool does what -------------------------------------------------------------------------------------------------
def test_a_right_proposal_gets_our_key(real):
    spec, bad = automap.check(real, m("mail.send", "post_letter", [("recipient", "to", ""), ("text", "body", "")]), TOOLS)
    assert bad == [] and spec["args"]["dedup_key"] == "idempotency_key" and spec["provider_dedupes"] is True


@pytest.mark.parametrize("proposal, why", [
    (m("mail.send", "no_such_tool", []), "no tool named"),
    (m("mail.send", "post_letter", [("recipient", "to", "")]), "requires 'text'"),
    (m("mail.send", "post_letter", [("recipient", "to", ""), ("colour", "body", "")]), "no argument 'colour'"),
    (m("mail.send", "post_letter", [("recipient", "to", ""), ("text", "price", "")]), "not a field"),
    (m("calendar.slots", "diary_book", [("start", "", "x"), ("who", "", "y")]), "changes something"),
    (m("pipeline.update", "card_move", [("company", "prospect_id", ""), ("column", "stage", "")]), "takes only"),
    (m("pipeline.update", "card_move", [("company", "prospect_id", ""), ("column", "stage", "")], [("column", "*", "maybe")]), "takes only"),
])
def test_a_wrong_proposal_is_refused_with_its_reason(real, proposal, why):
    spec, bad = automap.check(real, proposal, TOOLS)
    assert spec is None and any(why in b for b in bad), bad


def test_a_status_question_may_have_order_in_its_name(real):
    tools = {**TOOLS, "delivery_order_status": tool("delivery_order_status", {"order_id": S}, ["order_id"])}
    spec, bad = automap.check(real, m("delivery.order_status", "delivery_order_status", [("order_id", "order_id", "")]), tools)
    assert bad == [] and spec["tool"] == "delivery_order_status"


def test_a_closed_list_of_product_ids_needs_no_translation(real):
    """Practice week 1, 2026-12-24: the order tool took only the two product ids of the brief, and no order could be placed."""
    tools = {**TOOLS, "submit": tool("submit", {"order_id": S, "product_id": {"type": "string", "enum": ["one", "two"]}, "what": S}, ["order_id", "product_id", "what"])}
    spec, bad = automap.check(real, m("delivery.submit_order", "submit", [("order_id", "order_id", ""), ("product_id", "product_id", ""), ("what", "request_text", "")],
                                      [("product_id", "*", "one")]), tools)
    assert bad == [] and "values" not in spec


def test_two_writes_never_share_a_tool(real):
    maps = [m("mail.send", "post_letter", [("recipient", "to", ""), ("text", "body", "")]),
            m("approvals.request", "post_letter", [("recipient", "tool", ""), ("text", "summary", "")])]
    good, bad = automap.check_all(real, maps, TOOLS, ["mail.send", "approvals.request"])
    assert good == {} and any("both use post_letter" in b for b in bad)


def test_a_mistake_goes_back_once_and_the_rest_stays_open(real):
    asked = []

    def ask(system, text, schema):
        asked.append(text)
        if len(asked) == 1:
            return {"maps": [m("mail.send", "post_letter", [("recipient", "to", "")])]}
        return {"maps": [m("mail.send", "post_letter", [("recipient", "to", ""), ("text", "body", "")])]}
    over, rep = automap.find(real, list(TOOLS.values()), ask)
    assert len(asked) == 2 and "requires 'text'" in asked[1]
    assert over["mail"]["send"]["tool"] == "post_letter" and rep["found"] == {"mail.send": "post_letter"}
    assert "delivery.submit_order" in rep["open"]                      # nothing invents a tool for an order


# --- reading records --------------------------------------------------------------------------------------------------------
def test_a_company_is_read_under_other_names_and_nothing_is_lost():
    c = worldread.company_of({"account": {"account_id": "a7", "company_name": "Fern Works", "headcount": 14, "about": "a booking app",
                                          "budget_note": "ask in spring", "contacts": [
                                              {"contact_id": "k1", "full_name": "Ada Lee", "job_title": "CTO", "email": "ada@fern.test"},
                                              {"contact_id": "k2", "full_name": "Bo Day", "do_not_contact": True, "email": "bo@fern.test"}]}})
    assert (c["id"], c["company"]["name"], c["company"]["size"]) == ("a7", "Fern Works", "14")
    assert "ask in spring" in c["company"]["public_notes"]
    assert [(p["id"], p["no_contact"]) for p in c["people"]] == [("k1", False), ("k2", True)]


def test_only_open_times_are_offered_and_a_time_without_a_zone_is_utc():
    got = worldread.slots_of({"slots": [{"slot_id": "s1", "start": "2026-12-28T10:00:00"}, {"slot_id": "s2", "start": "2026-12-28T11:00:00Z", "status": "booked"},
                                        {"slot_id": "s3", "start": "2026-12-28T12:00:00+03:00", "available": True}]})
    assert [s["slot"] for s in got] == ["s1", "s3"]
    assert got[0]["label"] == "Mon 28 December 2026 10:00 UTC" and got[1]["label"].endswith("UTC+3")
    assert worldread.when("2026-12-28T10:00:00").tzinfo == timezone.utc and worldread.when("soon") is None


# --- the owner's brief -----------------------------------------------------------------------------------------------------
BRIEF = ("We are Northpole Audits. An access audit costs $900 per audit. A trial audit of one site is $300, refunded if we find nothing. "
         "In 2026 we found problems on 41 of 50 sites. Never promise a delivery date. At most 2 follow-ups. Book four calls.")


def form(**over):
    p = {"id": "access-audit", "name": "Access audit", "what_they_get": "a report", "for_whom": "small shops", "fit_signs": [], "unfit_signs": [],
         "unit": "audit", "price_usd": 900, "price_quote": "An access audit costs $900 per audit.",
         "pilot": {"offered": True, "units": 1, "unit": "audit", "price_usd": 300, "terms": "refunded if we find nothing",
                   "quote": "A trial audit of one site is $300, refunded if we find nothing."},
         "discounts": [], "evidence": [{"claim": "We found problems on 41 of 50 sites.", "quote": "In 2026 we found problems on 41 of 50 sites.", "measured": "2026"}],
         "limits": [], "pilots_at_once": None, "lead_time_days": None, "capacity_quote": ""}
    f = {"seller": {"company": "Northpole Audits", "signature": "", "tone": "", "timezone": ""},
         "goal": {"text": "Book four calls", "target": 4, "target_quote": "Book four calls."}, "run_days": {"days": None, "quote": ""},
         "products": [{**p, **over}], "rules": [{"rule": "Never promise a delivery date.", "quote": "Never promise a delivery date.", "value": None, "about": "dates"}],
         "contact": {"max_followups": 2, "min_days_between": None, "max_per_day": None, "quote": "At most 2 follow-ups."}, "people": [], "call_times": []}
    return f


def test_a_true_form_passes_whole():
    out, bad = brief.check(form(), BRIEF)
    assert bad == [] and out["products"][0]["price_usd"] == 900 and out["goal"]["target"] == 4 and out["contact"] == {"max_followups": 2}


@pytest.mark.parametrize("over, word", [
    ({"price_usd": 800}, "price of"), ({"price_quote": "An audit is $900."}, "word for word"),
    ({"evidence": [{"claim": "We found problems on 45 of 50 sites.", "quote": "In 2026 we found problems on 41 of 50 sites.", "measured": ""}]}, "a number that its quote does not have"),
    ({"discounts": [{"percent": 10, "condition": "two sites", "quote": "An access audit costs $900 per audit."}]}, "discount of"),
])
def test_what_the_brief_does_not_show_is_left_out(over, word):
    out, bad = brief.check(form(**over), BRIEF)
    assert any(word in b for b in bad), bad
    p = out["products"][0]                                             # the trial's price is shown, so the product stays
    assert p["price_usd"] in (None, 900) and p["discounts"] == [] and all("45" not in e["claim"] for e in p["evidence"])


def test_a_product_without_any_shown_price_is_not_sold():
    f = form(price_usd=800)
    f["products"][0]["pilot"]["price_usd"] = 250
    out, bad = brief.check(f, BRIEF)
    assert out["products"] == [] and any("cannot be sold" in b for b in bad)


def test_the_brief_becomes_the_runs_registry_and_our_own_products_are_not_sold(tmp_path):
    reg_dir = tmp_path / "registry"
    shutil.copytree(REGISTRY, reg_dir)
    reg = Registry(reg_dir)
    reg.reload(force=True)
    out, _ = brief.check(form(), BRIEF)
    brief.publish(reg_dir, reg, copy.deepcopy(out), 0.0)
    reg = Registry(reg_dir)
    reg.reload(force=True)
    assert [p["id"] for p in reg.live_products()] == ["access-audit"]
    assert 'Sign as "Northpole Audits team"' in reg.owner["voice"] and reg.owner["goal"]["target"] == 4
    assert any("delivery date" in r["rule"] for r in reg.learned_rules())
    said = " ".join(r["text"] for r in reg.owner["rules"]) + reg.owner["name"] + str(reg.owner["goal"])
    assert "harness" not in said and "weeks': 4" not in said and not reg.errors
    assert reg.live_products()[0]["capacity"]["pilots_at_once"] is None and pilot_places(reg.live_products()[0]) == float("inf")
    before = sorted(p.name for p in reg_dir.rglob("*.yaml"))
    brief.publish(reg_dir, reg, copy.deepcopy(out), 0.0)       # a restart reads the same brief again
    assert sorted(p.name for p in reg_dir.rglob("*.yaml")) == before


def test_a_price_change_in_words_needs_its_number_in_the_message():
    class Reg:
        owner = {}

        def live_products(self):
            return [{"id": "access-audit", "name": "Access audit", "offer": {"price_usd": 900, "unit": "audit", "pilot": {"price_usd": 300}}}]

        def learned_rules(self):
            return []
    text = "From today the audit costs $950. Offers already made stay as they are."

    def answer(price):
        return lambda *a: {"prices": [{"product_id": "access-audit", "price_usd": price, "pilot_price_usd": None, "quote": "From today the audit costs $950."}],
                           "old_offers": {"honour": True, "quote": "Offers already made stay as they are."}, "rules": [],
                           "starts": {"later": False, "quote": ""}, "anything_else": ""}
    got, bad = brief.read_change(text, Reg(), answer(950))
    assert got["prices"] == [{"product_id": "access-audit", "price_usd": 950}] and got["honour"] is True and bad == []
    got, bad = brief.read_change(text, Reg(), answer(990))
    assert got["prices"] == [] and bad
