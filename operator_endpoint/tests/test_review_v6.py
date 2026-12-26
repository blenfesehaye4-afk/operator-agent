"""24 Dec 2026: what a second reader (Claude Opus) found in version 6 of the endpoint, each proof turned the other way round."""
import copy
import shutil
import time

import pytest

from operator_endpoint import automap, brief, worldread
from operator_endpoint.adapters import check_answer
from operator_endpoint.contract import Contract
from operator_endpoint.model_gate import PLAIN, EndpointModel, ModelGaveUp, ModelRetryLater
from operator_endpoint.world_client import WorldClient, error_in
from opagent.model import ModelResult
from opagent.registry import Registry
from opagent.services import SendRefused, ServiceDown

from .conftest import REAL_MAP, REGISTRY
from .test_unknown_world import BRIEF, form

NOTHING = {"products": []}


class World:
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def call(self, name, args, essential=False):
        self.calls.append((name, dict(args)))
        out = self.answers[name](args) if callable(self.answers[name]) else self.answers[name]
        if isinstance(out, Exception):
            raise out
        return out

    def names(self):
        return [n for n, _ in self.calls]


def soon(b):
    """The waits between two tries are over."""
    for r in b.db.q("SELECT k FROM kv WHERE k LIKE 'next_wall:%'") if b.db.one("SELECT name FROM sqlite_master WHERE name='kv'") else []:
        b.db.set(r["k"], 0)
    b.db.set("market_next_wall", 0)


def waiting_brief(b, monkeypatch, **parts):
    seen = []
    b.db.set("brief_state", "waiting")
    b.db.set("brief_parts", {"owner_brief_id": "OB-1", **parts})
    monkeypatch.setattr(b, "_asker", lambda *a: (lambda s, p, sc: {}))
    monkeypatch.setattr(brief, "read_brief", lambda text, ask: (seen.append(text), (NOTHING, ["empty"]))[1])
    monkeypatch.setattr(b, "_read_staff", lambda: None)
    monkeypatch.setattr(b, "_read_market", lambda: None)
    return seen


# --- 1: a brief that is only an id waits until the world can give it --------------------------------------------------------
def test_a_brief_in_the_world_waits_for_the_worlds_tools(h, monkeypatch):
    b = h.app.bridge
    seen = waiting_brief(b, monkeypatch)
    monkeypatch.setattr(b, "_learn_tools", lambda: None)
    monkeypatch.setattr(b, "_find_tools", lambda: None)
    b._tools_next = time.time() + 30                                     # tools/list was down
    assert b._prepare() is False and seen == [] and b.db.get("brief_state") == "waiting"
    b._tools_next = None                                                 # it was read
    b.c.outbound["brief"] = {"read": {"tool": "get_brief", "args": {"id": "owner_brief_id"}}}
    w = World({"get_brief": {"text": "We sell audits."}})
    monkeypatch.setattr(b, "client", lambda: w)
    b._prepare()
    assert len(seen) == 1 and "We sell audits." in seen[0]


def test_a_brief_tool_that_is_down_is_asked_again_and_one_that_refuses_is_not(h, monkeypatch):
    b = h.app.bridge
    seen = waiting_brief(b, monkeypatch, goal="book calls")
    b.c.outbound["brief"] = {"read": {"tool": "get_brief", "args": {"id": "owner_brief_id"}}}
    w = World({"get_brief": ServiceDown("HTTP 503 unavailable")})
    monkeypatch.setattr(b, "client", lambda: w)
    assert b._read_brief() is False and seen == []
    assert b._read_brief() is False and len(w.calls) == 1                 # not at once
    b.db.set("next_wall:brief", 0)
    w.answers["get_brief"] = SendRefused("validation", "no such brief")
    assert b._read_brief() is True and len(w.calls) == 2 and len(seen) == 1 and "book calls" in seen[0]


def test_an_empty_start_is_never_given_to_the_model(h, monkeypatch):
    b = h.app.bridge
    seen = waiting_brief(b, monkeypatch)
    assert b._read_brief() is True and seen == [] and b.db.get("brief_state") == "failed" and b.op.s.get_control("rules_unread")


# --- 2: ids ------------------------------------------------------------------------------------------------------------------
def test_ids_that_come_as_numbers_are_the_same_ids():
    c = Contract.load(REAL_MAP)
    tool = next(t for t in c.inbound["tools"] if t.get("name") == "deliver")
    ev = c.normalize_tool_call(tool, {"event_id": 5, "kind": "mail.received", "payload": {"company_id": 7, "contact_id": 42.0, "message_id": 9, "body": "Yes"}})
    assert (ev.event_id, ev.fields["prospect_id"], ev.fields["person_id"], ev.fields["message_id"]) == ("5", "7", "42", "9")
    ch = c.normalize_tool_call(tool, {"event_id": 6, "kind": "owner.changed", "payload": {"product_id": 3, "price_usd": 900}})
    assert ch.fields["product_id"] == "3" and ch.fields["price_usd"] == 900


# --- 3 and 8: lists --------------------------------------------------------------------------------------------------------------
def market(b, monkeypatch, answers):
    b.c.outbound["market"] = {"companies": {"tool": "list_cos"}, "company": {"tool": "get_co", "args": {"id": "prospect_id"}}}
    w = World(answers)
    monkeypatch.setattr(b, "client", lambda: w)
    return w


THREE = {"companies": [{"id": "c1", "name": "One"}, {"id": "c2", "name": "Two"}, {"id": "c3", "name": "Three"}]}


def page(args, bad):
    return bad if args["id"] == "c1" else {"id": args["id"], "name": "x", "people": [{"id": "p", "name": "P"}]}


def test_a_company_page_that_is_refused_hides_no_other_company(h, monkeypatch):
    b = h.app.bridge
    w = market(b, monkeypatch, {"list_cos": THREE, "get_co": lambda a: page(a, SendRefused("validation", "not found"))})
    b._read_market()
    b._read_market()
    assert {"c1", "c2", "c3"} <= set(b.directory.ids()) and len(w.calls) == 4 and b.directory.company("c1")["name"] == "One"


def test_a_company_page_that_is_down_is_read_later_and_not_for_ever(h, monkeypatch):
    b = h.app.bridge
    w = market(b, monkeypatch, {"list_cos": THREE, "get_co": lambda a: page(a, ServiceDown("HTTP 503"))})
    b._read_market()
    assert {"c2", "c3"} <= set(b.directory.ids()) and "c1" not in b.directory.ids()
    b._read_market()
    assert len(w.calls) == 4                                               # it waits before it asks again
    for _ in range(6):
        b.db.set("market_next_wall", 0)
        b._read_market()
    assert "c1" in b.directory.ids() and w.names().count("get_co") <= 7


def test_a_list_of_companies_that_is_refused_is_asked_once_a_day(h, monkeypatch):
    b = h.app.bridge
    w = market(b, monkeypatch, {"list_cos": SendRefused("permission", "not allowed")})
    for _ in range(5):
        b.db.set("market_next_wall", 0)
        b._read_market()
    assert len(w.calls) == 1
    b.op.s.set_control("vnow", 1.2 * 86400)
    b._read_market()
    assert len(w.calls) == 2


def test_a_staff_list_that_is_refused_is_asked_once(h, monkeypatch):
    b = h.app.bridge
    b.c.outbound["people"] = {"ask": {"tool": "ask_staff", "args": {"who": "person_id", "q": "question"}}, "directory": {"tool": "list_staff"}}
    b.db.set("brief_people", [{"id": "ops", "name": "Ola", "role": "operations"}])
    w = World({"list_staff": SendRefused("validation", "missing argument")})
    monkeypatch.setattr(b, "client", lambda: w)
    monkeypatch.setattr(b.session, "missing", lambda: set())
    for _ in range(5):
        b._read_staff()
    assert len(w.calls) == 1 and [p["id"] for p in b.db.get("staff_directory")] == ["ops"]


@pytest.mark.parametrize("answer,props,ask_for", [
    ({"items": [1], "next_cursor": "abc"}, {"cursor": {}}, {"cursor": "abc"}), ({"items": [1], "next_page": 2}, {"page": {}}, {"page": 2}),
    ({"items": [1], "has_more": True}, {"page": {}}, {"page": 2}), ({"items": [1], "total": 9}, {"offset": {}, "limit": {}}, {"offset": 1}),
    ({"data": {"items": [1], "nextPageToken": "t"}}, {"pageToken": {}}, {"pageToken": "t"}), ({"items": [1], "next": "/cos?page=2"}, {"page": {}}, {"page": 2}),
    ({"items": [1], "page": 1, "total_pages": 3}, {"page": {}}, {"page": 2}), ({"items": [1], "has_more": True}, {}, None)])
def test_a_list_in_parts_is_seen(answer, props, ask_for):
    assert worldread.next_page(answer, props, 1, 1) == (True, ask_for)


@pytest.mark.parametrize("answer", [{"items": [1]}, {"items": [1], "next_cursor": None}, {"items": [1], "has_more": False, "cursor": "x"},
                                    {"items": [1], "total": 1}, [1], {"items": [1], "page": 3, "total_pages": 1}])
def test_a_whole_list_is_not_asked_for_again(answer):
    assert worldread.next_page(answer, {"cursor": {}, "page": {}}, 1, 1)[0] is False


def test_every_part_of_the_market_is_read(h, monkeypatch):
    import json
    b = h.app.bridge
    (b.cfg.data_dir / "world_tools.json").write_text(json.dumps({"tools": [{"name": "list_cos", "inputSchema": {"properties": {"cursor": {}}}}]}))
    parts = {None: {"items": [{"id": "c1", "name": "One"}], "next_cursor": "b"}, "b": {"items": [{"id": "c2", "name": "Two"}], "next_cursor": "c"},
             "c": {"items": [{"id": "c3", "name": "Three"}]}}
    market(b, monkeypatch, {"list_cos": lambda a: parts[a.get("cursor")], "get_co": lambda a: page(a, SendRefused("validation", "x"))})
    b._read_market()
    assert {"c1", "c2", "c3"} <= set(b.directory.ids())


def test_records_under_their_ids_are_the_records():
    got = worldread.rows({"c1": {"name": "One", "people": [{"id": "ann"}]}, "c2": {"name": "Two", "people": [{"id": "bo"}]}})
    assert [r["id"] for r in got] == ["c1", "c2"]
    assert [r["id"] for r in worldread.rows({"companies": {"c1": {"name": "One", "people": [{"id": "ann"}]}}})] == ["c1"]
    assert worldread.rows({"data": {"name": "all", "companies": [{"id": "c9"}]}}) == [{"id": "c9"}]


# --- 4 and 5: the model is overloaded for a moment ----------------------------------------------------------------------------------
def test_a_change_in_words_waits_for_the_model_with_its_hold(h, monkeypatch):
    h.start()
    b, n = h.app.bridge, []
    monkeypatch.setattr(b, "_asker", lambda *a: (lambda s, p, sc: {}))

    def read_change(*a, **k):
        n.append(1)
        if len(n) < 3:
            raise ModelRetryLater("overloaded")
        return {"prices": [], "honour": None, "later": "", "at": "", "else": "", "rules": [
            {"replaces": "", "rule": "Never offer more than 5% off.", "quote": "never offer a discount above five percent", "value": 5, "about": "discounts"}]}, []
    monkeypatch.setattr(brief, "read_change", read_change)
    h.event("owner.changed", {"text": "From now on never offer a discount above five percent to anyone."}, event_id="oc-1")
    assert len(n) == 1 and not b.op.s.get_control("rules_unread") and b.db.get("change_pending") == ["oc-1"]
    h.tick(0.01)
    assert len(n) == 1                                                   # a few seconds later, not at once
    b.db.set("changes_due", [{**c, "wall": 0} for c in b.db.get("changes_due")])
    h.tick(0.01)
    assert len(n) == 2 and b.db.get("change_pending") == ["oc-1"] and b.db.get("changes_due")[0]["tries"] == 2      # still overloaded: still there
    b.db.set("changes_due", [{**c, "wall": 0} for c in b.db.get("changes_due")])
    h.tick(0.01)
    assert len(n) == 3 and not b.db.get("change_pending") and not b.db.get("changes_due")
    assert any("5%" in r["rule"] for r in b.op.reg.learned_rules()) and not b.op.s.get_control("rules_unread")


def test_a_change_that_breaks_the_code_goes_to_the_owner_and_stops_nothing_else(h, monkeypatch):
    h.start()
    b = h.app.bridge
    b.db.set("changes_due", [{"eid": "oc-9", "at": 0, "f": {"text": "x"}, "raw": {"text": "x"}, "scheduled": True}])
    monkeypatch.setattr(b, "_apply_change", lambda *a: 1 / 0)
    h.tick(0.01)
    assert not b.db.get("changes_due") and b.op.s.get_control("rules_unread") and b.db.event_row([
        r["event_key"] for r in h.app.db.q("SELECT event_key FROM inbox")][-1])["status"] == "done"


class Flaky:
    def __init__(self, ok_first):
        self.ok_first, self.n = ok_first, 0

    def ask_json(self, model, system, prompt, schema):
        if schema is PLAIN:                                                   # it is there, only this question fails
            return ModelResult({"ok": True}, "x", "m")
        self.n += 1
        return ModelResult({"maps": []}, "x", "m", error=None if prompt == "p" and self.ok_first else "overloaded")


def test_the_second_step_of_a_question_gives_up_too(h):
    inner = Flaky(True)
    g, out = EndpointModel(inner, h.app.db, 10_000, lambda *a: None), []
    for _ in range(3):
        try:
            g.ask_json("tools", "m", "s", "p", {})
            g.ask_json("tools", "m", "s", "p again", {})
        except (ModelRetryLater, ModelGaveUp) as e:
            out.append(type(e).__name__)
    assert out == ["ModelRetryLater", "ModelRetryLater", "ModelGaveUp"] and inner.n == 4


def test_the_first_reading_counts_when_the_second_fails():
    f = form(price_usd=800)                                                   # one mistake: the price is not in the brief

    def ask(system, prompt, schema):
        if "mistakes" in prompt:
            raise ModelGaveUp("overloaded")
        return copy.deepcopy(f)
    out, bad = brief.read_brief(BRIEF, ask)
    assert [p["id"] for p in out["products"]] == ["access-audit"] and bad


def test_matched_tools_stay_when_the_second_question_fails():
    c = Contract.load(REAL_MAP)
    tools = [{"name": "list_cos", "description": "companies", "inputSchema": {"properties": {}}}]

    def ask(system, prompt, schema):
        if "mistakes" in prompt:
            raise ModelGaveUp("overloaded")
        return {"maps": [{"op": "market.companies", "tool": "list_cos", "args": [], "values": [], "why": ""}]}
    over, rep = automap.find(c, tools, ask)
    assert rep["found"] == {"market.companies": "list_cos"} and "mail.send" in rep["open"]


# --- 6: words of a decision -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("word,ours", [("denied", "rejected"), ("Deny", "rejected"), ("accept", "approved"), ("allow", "approved"), ("approved with changes", "edited"),
                                       ("cancelled", "rejected"), ("expired", "rejected"), ("pending", None), ("", None), ("maybe", None)])
def test_decision_words(word, ours):
    c = Contract.load(REAL_MAP)
    assert c.decision(word) == ours and c.undecided(word) is (word in ("pending", ""))


def test_a_decision_nobody_understands_goes_to_the_owner(h):
    b = h.app.bridge
    b._on_owner_decision("d1", {"remote_id": "a1", "decision": "pending"})
    assert not b.db.q("SELECT 1 FROM handoffs WHERE key LIKE 'decision-word:%'")
    b._on_owner_decision("d2", {"remote_id": "a1", "decision": "perhaps next week"})
    assert len(b.db.q("SELECT 1 FROM handoffs WHERE key LIKE 'decision-word:%'")) == 1


def test_a_polled_decision_nobody_understands_goes_to_the_owner(h, monkeypatch):
    b, told = h.app.bridge, []
    b.c.outbound["approvals"] = {**b.c.outbound["approvals"], "status": {"tool": "approval_status", "args": {}, "result": {"decision": "decision"}}}
    b.op.hand_off(None, "a question", "q1")
    b.db.link("approval", "q1", "a-9")
    m = b.mirror
    monkeypatch.setattr(m, "client_getter", lambda: World({"approval_status": {"decision": "perhaps next week"}}))
    monkeypatch.setattr(m, "_ask_again", lambda *a: True)
    monkeypatch.setattr(m.ledger, "handoff", lambda pid, key, text, *a, **k: told.append(text))
    assert m.poll_decisions(b.op) == [] and len(told) == 1 and "perhaps next week" in told[0]
    monkeypatch.setattr(m, "client_getter", lambda: World({"approval_status": {"decision": "Pending"}}))
    assert m.poll_decisions(b.op) == [] and len(told) == 1


# --- 7: an answer that is an error ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("svc,op", [("approvals", "request"), ("pipeline", "opt_out"), ("pipeline", "update"), ("mail", "send")])
def test_an_error_is_never_a_success(svc, op):
    with pytest.raises(SendRefused):
        check_answer(Contract.load(REAL_MAP), svc, op, {"_raw": {"error": "person_id unknown"}})


def test_what_is_an_error_and_what_is_a_record():
    assert error_in({"error": "x"}) and error_in({"ok": False, "errors": ["x"], "code": 4})
    for fine in ({"error": None, "id": "1"}, {"ok": True, "error": "late"}, {"order_id": "o1", "state": "failed", "error": "no repo"}, {"errors": []}, "error", []):
        assert error_in(fine) is None

    class T:
        def post(self, msg):
            import json
            return 200, "application/json", json.dumps({"jsonrpc": "2.0", "id": msg.get("id"), "result": {"structuredContent": {"error": self.text}}})
    t = T()
    c = WorldClient(t)
    c._initialized = True
    t.text = "person_id unknown"
    with pytest.raises(SendRefused):
        c.call("x", {})
    t.text = "service temporarily unavailable"
    with pytest.raises(ServiceDown) as e:
        c.call("x", {})
    assert not isinstance(e.value, SendRefused)


# --- 9: the owner's last word ------------------------------------------------------------------------------------------------------
def test_an_older_price_change_that_comes_late_does_not_win(h):
    h.start()
    b = h.app.bridge
    pid = b.op.reg.live_products()[0]["id"]
    offer = lambda: b.op.reg.products[pid]["offer"]                       # noqa: E731
    h.day = 2.0
    h.event("owner.changed", {"what": "price", "product_id": pid, "price_usd": 1500}, event_id="newer")
    h.day = 1.0
    h.event("owner.changed", {"what": "price", "product_id": pid, "price_usd": 1200}, event_id="older")
    assert offer()["price_usd"] == 1500
    h.event("owner.changed", {"what": "price", "product_id": pid, "price_usd": 1100, "pilot_price_usd": 77}, event_id="older-2")
    assert offer()["price_usd"] == 1500 and offer()["pilot"]["price_usd"] == 77      # the newer one said nothing about the pilot
    h.day = 3.0
    h.event("owner.changed", {"what": "price", "product_id": pid, "price_usd": 1300}, event_id="newest")
    assert offer()["price_usd"] == 1300


# --- 11 and 12 --------------------------------------------------------------------------------------------------------------------
def test_nothing_of_our_own_business_is_left_when_the_brief_is_silent(tmp_path):
    reg_dir = tmp_path / "registry"
    shutil.copytree(REGISTRY, reg_dir)
    reg = Registry(reg_dir)
    reg.reload(force=True)
    f = form()
    f["seller"] = {"company": "", "signature": "", "tone": "", "timezone": ""}
    brief.publish(reg_dir, reg, brief.check(f, BRIEF)[0], 0.0)
    reg.reload(force=True)
    assert reg.owner["open_slots"] == [] and "harness" not in reg.owner["voice"] and reg.owner["signature"] == "Best regards" and not reg.errors


TWO = [{"id": "access-audit", "name": "Access audit"}, {"id": "speed-check", "name": "Speed check"}]


@pytest.mark.parametrize("quote,text,ok", [
    ("The access audit now costs $950", "The access audit now costs $950.", True), ("The speed check is $95 now", "The speed check is $95 now.", False),
    ("It costs $950 from today", "About the access audit. It costs $950 from today.", True), ("It costs $950", "It costs $950.", False),
    ("The audit is $950", "The audit is $950.", True)])
def test_a_price_goes_to_the_product_the_owner_names(quote, text, ok):
    assert (brief.names_product(quote, text, "access-audit", TWO) is None) is ok
    assert brief.names_product(quote, text, "access-audit", TWO[:1]) is None


def test_a_change_of_a_product_the_message_does_not_name_is_not_used():
    """The model writes down a price for the wrong product: the quote names the other one."""
    text = "The access audit costs $950 from now on."
    x = lambda pid: {"prices": [{"product_id": pid, "price_usd": 950, "pilot_price_usd": None, "quote": text}], "old_offers": {}, "rules": [],      # noqa: E731
                     "starts": {}, "anything_else": ""}

    class known:
        live_products = staticmethod(lambda: [{**p, "offer": {"price_usd": 900, "unit": "audit", "pilot": {"price_usd": 300}}} for p in TWO])
        learned_rules, owner = staticmethod(list), {}
    right, _ = brief.read_change(text, known, lambda *a: copy.deepcopy(x("access-audit")))
    wrong, bad = brief.read_change(text, known, lambda *a: copy.deepcopy(x(next(p["id"] for p in TWO if p["id"] != "access-audit"))))
    assert [p["product_id"] for p in right["prices"]] == ["access-audit"]
    assert wrong["prices"] == [] and any("names" in b for b in bad)


# --- the whole way: a brief in the world becomes what the agents sell and follow ---------------------------------------------
def test_a_brief_read_from_the_world_reaches_the_registry(h, monkeypatch):
    b = h.app.bridge
    b.c.outbound["brief"] = {"read": {"tool": "get_brief", "args": {}}}
    b.db.set("brief_state", "waiting")
    b.db.set("brief_parts", {"owner_brief_id": "OB-1"})
    world = World({"get_brief": {"text": BRIEF}})
    monkeypatch.setattr(b, "client", lambda: world)
    monkeypatch.setattr(b, "_asker", lambda *a: (lambda system, prompt, schema: form() if BRIEF[:40] in prompt else pytest.fail(prompt)))
    assert b._read_brief() and b.db.get("brief_state") == "read"
    reg = Registry.load(b.reg_dir)
    assert not reg.errors and [p["id"] for p in reg.live_products()] == ["access-audit"]
    assert reg.products["access-audit"]["offer"]["pilot"]["price_usd"] == 300 and [r["rule"] for r in reg.learned_rules()] == ["Never promise a delivery date."]
    assert reg.owner["goal"]["text"] == "Book four calls" and b.op.reg.products["access-audit"]["status"] == "live"
    assert b.db.get("their_product_ids") == {"access-audit": "access-audit"}
    assert b._read_brief() and world.names() == ["get_brief"]          # read once


def test_a_product_of_the_brief_we_cannot_store_is_told_to_the_owner(h, monkeypatch):
    b = h.app.bridge
    b.db.set("brief_state", "waiting")
    b.db.set("brief_parts", {"brief": BRIEF})
    monkeypatch.setattr(b, "_asker", lambda *a: (lambda system, prompt, schema: form()))
    real = brief._product_entry
    monkeypatch.setattr(brief, "_product_entry", lambda *a: {**real(*a), "colour": "red"})
    told = []
    monkeypatch.setattr(b, "handoff", lambda pid, key, text, **k: told.append(text))
    assert b._read_brief() and any("could not be put on sale: access-audit" in t for t in told)
