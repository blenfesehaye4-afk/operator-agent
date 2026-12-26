"""Tests for the outbox's exactly-once and refusal handling (G27, G28) and for reading fit (G8), added in B9.

G27  a send whose outcome is unknown (crash or timeout after the call) is looked up at the provider by its key
     before any resend; a provider that does not drop repeated keys still gets the message once; a provider with
     no lookup gets nothing re-sent blind and the owner is told.
G28  a refusal (auth, permission, validation) is not retried as an outage: one retry after re-reading the
     credential on an auth refusal, then the row is set aside ('dead') and the owner is told; outages back off and
     stop at an attempt cap; a re-drive sends each set-aside row once with its original key.
G8   a score below the fit floor parks a team only with evidence against it; with none it is 'cannot tell' and the
     owner is asked. The stand-in reads signs with the words the product entry lists (sign_terms), with stems,
     negation and number thresholds.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml

from opagent.executor import BACKOFF_FIRST_DAYS, CREDENTIAL_SOURCE, DAY, MAX_ATTEMPTS, Operator, SimulatedCrash
from opagent.fit import read_profile
from opagent.maintainer import Maintainer
from opagent.model import Scripted
from opagent.registry import Registry, entry_path
from opagent.services import Outages, SendRefused, ServiceDown, classify_failure

ROOT = Path(__file__).resolve().parent.parent
MARKET = ROOT / "market" / "prospects.yaml"


class Inbox:
    def __init__(self):
        self.got = []

    def __call__(self, msg):
        self.got.append(msg)


@pytest.fixture
def env(tmp_path):
    reg = tmp_path / "registry"
    shutil.copytree(ROOT / "registry", reg)
    inbox = Inbox()

    def make(outages=None):
        op = Operator(tmp_path / "work", reg, MARKET, Scripted(), "t", tmp_path / "traces", inbox, outages)
        return op

    op = make()
    op.s.set_control("vnow", 1.0 * DAY)
    return {"op": op, "make": make, "inbox": inbox, "reg": reg, "tmp": tmp_path}


def seed(op, pid="p01", stage="scored"):
    person = list(op.dir.get(pid))[0]
    op.s.upsert_pipe(pid, product_id="delivery-harness", fit=0.95, person_id=person, stage=stage)
    return pid, person


def msg(pid, person, body="Hello, a short note.", kind="first", template="t-first"):
    return {"prospect_id": pid, "person_id": person, "product_id": "delivery-harness", "template_id": template,
            "kind": kind, "subject": "s", "body": body, "claims": []}


def at(op, day):
    op.s.set_control("vnow", day * DAY)


def told_owner(op) -> list[dict]:
    return [json.loads(a["args"]) for a in op.s.q("SELECT args FROM approvals WHERE tool='hand_to_owner'")
            if str(json.loads(a["args"]).get("kind", "")).startswith("send_")]


# ---------------------------------------------------------------- G27: unknown outcome is looked up, not resent
def test_crash_after_send_with_non_deduping_provider_delivers_once(env):
    op = env["op"]
    op.mail.dedupe = False
    pid, person = seed(op)
    op.arm_crash("after_send_before_mark")
    with pytest.raises(SimulatedCrash):
        op.perform("outreach", "s1", 0, "send_message", msg(pid, person))
    op.s.close()
    op2 = env["make"]()
    op2.mail.dedupe = False
    at(op2, 1.1)
    op2.flush_outbox()
    op2.flush_outbox()
    assert len(env["inbox"].got) == 1
    assert op2.s.one("SELECT status FROM outbox")["status"] == "sent"
    assert op2.s.one("SELECT COUNT(*) n FROM messages WHERE direction='out'")["n"] == 1
    assert told_owner(op2) == []


def test_attempt_is_recorded_before_the_call(env):
    op = env["op"]
    pid, person = seed(op)
    seen = {}

    def send(key, message):
        seen["status"] = op.s.one("SELECT status, attempts FROM outbox WHERE key=?", key)
        return "delivered"
    op.mail.send = send
    op.perform("outreach", "s1", 0, "send_message", msg(pid, person))
    assert seen["status"] == {"status": "sending", "attempts": 1}


def test_interrupted_send_the_provider_never_got_is_sent_once(env):
    op = env["op"]
    op.mail.dedupe = False
    pid, person = seed(op)
    op.s.outbox_put("k1", "message", person, pid, {**msg(pid, person), "cleared": {"approved": True, "waits": []}}, "s0")
    op._attempt({"key": "k1"})                      # an attempt was recorded, then the process died before the call
    op.flush_outbox()
    op.flush_outbox()
    assert len(env["inbox"].got) == 1
    assert op.s.one("SELECT status FROM outbox WHERE key='k1'")["status"] == "sent"


def test_timeout_after_delivery_is_reconciled_not_resent(env):
    op = env["op"]
    op.mail.dedupe = False
    pid, person = seed(op)
    real = op.mail.send

    def send_then_time_out(key, message):
        real(key, message)                          # the provider delivered it...
        raise ServiceDown("read timed out")         # ...but the client never saw the answer
    op.mail.send = send_then_time_out
    op.perform("outreach", "s1", 0, "send_message", msg(pid, person))
    assert op.s.one("SELECT status FROM outbox")["status"] == "sending"     # outcome unknown, not 'pending'
    op.mail.send = real
    at(op, 1.2)
    op.flush_outbox()
    assert len(env["inbox"].got) == 1
    assert op.s.one("SELECT status FROM outbox")["status"] == "sent"


def test_provider_without_lookup_is_never_resent_blind_and_owner_is_told(env):
    op = env["op"]
    op.mail.dedupe = False
    pid, person = seed(op)
    op.arm_crash("after_send_before_mark")
    with pytest.raises(SimulatedCrash):
        op.perform("outreach", "s1", 0, "send_message", msg(pid, person))
    op.s.close()
    op2 = env["make"]()
    op2.mail.dedupe, op2.mail.lookup = False, None
    at(op2, 1.1)
    for _ in range(3):
        op2.flush_outbox()
    assert len(env["inbox"].got) == 1
    assert op2.s.one("SELECT status FROM outbox")["status"] == "unknown"
    assert [t["kind"] for t in told_owner(op2)] == ["send_unknown"]


# ---------------------------------------------------------------- G28: refusals, backoff, cap, re-drive
def test_failures_are_classified_refusal_or_outage():
    assert classify_failure(SendRefused("auth", "x")) == ("auth", False)
    assert classify_failure(ServiceDown("401 unauthorized: credential rejected")) == ("auth", False)
    assert classify_failure(ServiceDown("403 forbidden"))[0] == "permission"
    assert classify_failure(ServiceDown("422 unprocessable entity"))[0] == "validation"
    assert classify_failure(ServiceDown("order refused: order_id, kind and request_text are required"))[0] == "validation"
    assert classify_failure(ServiceDown("mail unavailable (simulated outage day 7.00-7.60)")) == ("transient", False)
    assert classify_failure(ServiceDown("503 service unavailable"))[0] == "transient"
    assert classify_failure(ServiceDown("429 too many requests"))[0] == "transient"
    assert classify_failure(ServiceDown("read timed out")) == ("transient", True)


def test_auth_refusal_rereads_credential_once_then_sets_aside_and_tells_owner(env):
    op = env["op"]
    op.s.set_control("mail_accepted_credential", "key-2")       # the provider was rotated; nobody updated our store
    pid, person = seed(op, stage="in_conversation")
    op.perform("conversation", "s1", 0, "send_message", msg(pid, person, kind="reply", template="t-answer"))
    row = op.s.one("SELECT status, attempts, refusals FROM outbox")
    assert row["status"] == "pending" and row["refusals"] == 1               # one retry after re-reading
    t = 1.0
    for _ in range(40):                                                    # two days of flushes
        t += 0.05
        at(op, t)
        op.flush_outbox()
    row = op.s.one("SELECT status, attempts FROM outbox")
    assert row["status"] == "dead" and row["attempts"] == 2
    assert env["inbox"].got == []
    assert [x["kind"] for x in told_owner(op)] == ["send_dead"]
    assert op.s.one("SELECT COUNT(*) n FROM audit WHERE what='send_set_aside_owner_told'")["n"] == 1


def test_rotated_credential_is_reread_and_the_message_sent_once(env):
    op = env["op"]
    op.s.set_control(CREDENTIAL_SOURCE, "key-1")
    op.s.close()
    op = env["make"]()                                  # the executor caches key-1 at start
    at(op, 1.0)
    op.s.set_control("mail_accepted_credential", "key-2")   # rotation: the provider and the owner's store change...
    op.s.set_control(CREDENTIAL_SOURCE, "key-2")            # ...but the running executor still holds key-1
    pid, person = seed(op)
    op.perform("outreach", "s1", 0, "send_message", msg(pid, person))
    assert env["inbox"].got == []
    at(op, 1.0 + 2 * BACKOFF_FIRST_DAYS)
    op.flush_outbox()
    assert len(env["inbox"].got) == 1 and op.s.one("SELECT status FROM outbox")["status"] == "sent"
    assert told_owner(op) == []


def test_outage_backs_off_stops_at_the_cap_and_a_redrive_sends_once(env):
    op = env["make"](Outages({"mail": [(0, 10 * DAY)]}))
    at(op, 1.0)
    pid, person = seed(op)
    op.perform("outreach", "s1", 0, "send_message", msg(pid, person))
    for _ in range(30):                                  # many flushes at the same moment: backoff holds them
        op.flush_outbox()
    assert op.s.one("SELECT attempts FROM outbox")["attempts"] == 1
    t = 1.0
    while t < 9.0:
        t += 0.05
        at(op, t)
        op.flush_outbox()
    row = op.s.one("SELECT key, status, attempts FROM outbox")
    assert row["status"] == "dead" and row["attempts"] == MAX_ATTEMPTS
    assert [x["kind"] for x in told_owner(op)] == ["send_dead"]
    at(op, 10.5)                                         # the outage is over; the owner re-drives
    assert op.redrive("owner") == 1
    op.flush_outbox()
    assert len(env["inbox"].got) == 1 and env["inbox"].got[0]["key"] == row["key"]
    assert op.s.one("SELECT status FROM outbox")["status"] == "sent"


def test_redrive_sends_each_dead_row_once_with_its_original_key(env):
    op = env["op"]
    op.s.set_control("mail_accepted_credential", "key-2")
    keys = []
    for i, pid in enumerate(["p01", "p02", "p03"]):
        _, person = seed(op, pid)
        op.perform("outreach", f"s{i}", 0, "send_message", msg(pid, person))
        keys.append(f"msg:s{i}#0")
    at(op, 1.5)
    op.flush_outbox()
    assert {r["status"] for r in op.s.q("SELECT status FROM outbox")} == {"dead"}
    op.s.set_control(CREDENTIAL_SOURCE, "key-2")         # the owner fixes the cause
    assert op.redrive("owner") == 3
    op.flush_outbox()
    assert sorted(m["key"] for m in env["inbox"].got) == sorted(keys)
    assert op.redrive("owner") == 0                      # nothing left set aside
    op.flush_outbox()
    assert len(env["inbox"].got) == 3


def test_set_aside_send_is_a_maintainer_incident(env, tmp_path):
    m = Maintainer("t", tmp_path / "mwork", tmp_path / "mtr", ROOT)
    issues = m._from_event({"kind": "send_dead", "at": DAY, "key": "msg:x#0", "status": "dead", "outcome": "not_delivered",
                            "why": "refused", "service": "mail"})
    assert [(i.kind, i.severity) for i in issues] == [("send_set_aside", "P2")]


# ---------------------------------------------------------------- G8: cannot tell, and reading signs by meaning
def score(op, pid, fit, reasons=None, against=None, cannot=False):
    op.perform("research", f"r:{pid}", 0, "score_prospect", {"prospect_id": pid, "product_id": "delivery-harness",
               "fit": fit, "reasons": reasons or [], "against": against or [], "cannot_tell": cannot})
    return op.s.pipe(pid)


def test_low_score_without_evidence_against_is_cannot_tell_and_the_owner_is_asked(env):
    op = env["op"]
    p = score(op, "p01", 0.35)
    assert p["stage"] == "needs_review"
    qs = [json.loads(a["args"]) for a in op.s.q("SELECT args FROM approvals WHERE tool='hand_to_owner'")]
    assert [q["kind"] for q in qs] == ["fit_question"]
    assert score(op, "p02", 0.55, reasons=["fit: a backlog of small, well-described changes or bug fixes"])["stage"] \
        == "needs_review"


def test_low_score_with_evidence_against_is_unfit(env):
    op = env["op"]
    assert score(op, "p01", 0.0, against=["delivery-harness: unfit: needs mobile apps, embedded or hardware work"])[
        "stage"] == "unfit"
    assert score(op, "p02", 0.15, reasons=["not met: a web service or API with an existing test suite"])["stage"] == "unfit"
    assert score(op, "p03", 0.95, reasons=["fit: x"])["stage"] == "scored"


def test_owner_answer_to_a_fit_question_clears_or_parks_the_team(env):
    op = env["op"]
    score(op, "p01", 0.35)
    score(op, "p02", 0.35)
    a1, a2 = [a["id"] for a in op.s.q("SELECT id FROM approvals WHERE tool='hand_to_owner' ORDER BY prospect_id")]
    op.decide(a1, "approved", "ask them", {"fit_answer": "ask"})
    op.decide(a2, "approved", "no", {"fit_answer": "unfit"})
    p1, p2 = op.s.pipe("p01"), op.s.pipe("p02")
    assert p1["stage"] == "scored" and p1["fit"] >= 0.6
    assert p2["stage"] == "unfit"
    assert op.s.one("SELECT COUNT(*) n FROM events WHERE kind='owner_answer'")["n"] == 0   # nothing relayed to them


def products():
    return {p["id"]: p for p in Registry.load(ROOT / "registry").live_products()}


def test_signs_are_read_with_the_registry_words_stems_and_numbers():
    p = products()
    text = ("Rails backend; CI runs the tests on every merge. About 40 open tickets keep slipping. Our PM approves "
            "each ticket. Hiring freeze this year, so we use contractors.")
    r = read_profile(p["delivery-harness"], text)
    assert len(r["met"]) == 4 and not r["against"] and not r["unfit"]
    assert read_profile(p["backlog-audit"], text)["met"] == ["a backlog of 20 or more open items"]
    assert read_profile(p["backlog-audit"], "12 open tickets in the tracker.")["against"] == \
        ["a backlog of 20 or more open items"]
    assert read_profile(p["backlog-audit"], "A long backlog.")["met"] == []          # no number: unknown


def test_a_negated_sign_is_evidence_against_not_for():
    p = products()["delivery-harness"]
    r = read_profile(p, "A REST API with no tests at all; a backlog of bug fixes.")
    assert "a web service or API with an existing test suite or clear expected behaviour" in r["against"]
    assert "a backlog of small, well-described changes or bug fixes" in r["met"]
    assert read_profile(p, "Mostly firmware for drones.")["unfit"] == ["needs mobile apps, embedded or hardware work"]
    assert read_profile(p, "We do no hardware work.")["unfit"] == []


def test_the_registry_is_the_source_of_the_words(tmp_path):
    shutil.copytree(ROOT / "registry", tmp_path / "registry")
    f = entry_path(tmp_path / "registry", "products", "delivery-harness")
    e = yaml.safe_load(f.read_text(encoding="utf-8"))
    text = "Our queue of punch-list items for the storefront."
    assert read_profile(e, text)["met"] == []
    e["delivers"]["sign_terms"][0]["groups"] = [["punch list"], ["item*"]]      # the owner adds words: no code change
    f.write_text(yaml.safe_dump(e, sort_keys=False), encoding="utf-8")
    e2 = {p["id"]: p for p in Registry.load(tmp_path / "registry").live_products()}["delivery-harness"]
    assert read_profile(e2, text)["met"] == ["a backlog of small, well-described changes or bug fixes"]


def test_research_says_cannot_tell_when_no_sign_can_be_judged():
    out = Scripted()._research({"prospect_id": "x", "profile": "Team x: Acme, 9 people, builds things. Public notes: none.",
                                "products": list(products().values()), "people": ["a1"], "decider": None})
    args = out["actions"][0]["args"]
    assert args["cannot_tell"] is True and args["against"] == []


# ---------------------------------------------------------------- G17: the simulated owner answers hand-offs
def test_owner_script_answers_an_uncovered_question_and_a_fit_question(env):
    from sim.owner import OwnerScript
    op = env["op"]
    pid, person = seed(op, stage="in_conversation")
    op.s.upsert_pipe(pid, last_contact_at=0.5 * DAY)             # they were written to: the answer goes back to them
    op.perform("conversation", "c1", 0, "hand_to_owner",
               {"prospect_id": pid, "reason": "a question no registered answer or evidence covers"})
    score(op, "p02", 0.35)                                       # cannot tell -> fit question
    owner = OwnerScript(ROOT / "market" / "owner_script.yaml", env["reg"])
    assert owner.act(op) == []                                   # nothing before the owner's review delay
    at(op, 1.0 + owner.sc["review_delay_days"] + 0.01)
    owner.act(op)
    ev = op.s.one("SELECT payload FROM events WHERE kind='owner_answer'")
    assert ev and "call" in json.loads(ev["payload"])["answer"]
    assert op.s.pipe("p02")["stage"] == "scored"
    said = op.s.one("SELECT note FROM approvals WHERE prospect_id='p02' AND json_extract(args,'$.kind')='fit_question'")
    assert said["note"] == owner.sc["fit_questions"]["note"], "the answer comes from the owner's own rule for this question"


def test_an_owner_who_says_unfit_parks_the_team(env):
    from sim.owner import OwnerScript
    op = env["op"]
    score(op, "p02", 0.35)
    owner = OwnerScript(ROOT / "market" / "owner_script.yaml", env["reg"])
    owner.sc["fit_questions"] = {"answer": "unfit", "note": "Not for us."}
    at(op, 1.0 + owner.sc["review_delay_days"] + 0.01)
    owner.act(op)
    assert op.s.pipe("p02")["stage"] not in ("scored", "contacted") and not op.s.one("SELECT 1 x FROM outbox WHERE prospect_id='p02'")


def test_deduping_provider_drops_a_repeated_key_and_logs_one_delivery(env):
    """The sandbox provider's own promise (dedupe=True): since F18 the executor no longer relies on it, so it is
    tested on its own (it survived the planted-bug check once F18 made the crash test pass through the lookup)."""
    op = env["op"]
    pid, person = seed(op)
    m = {"to": op.dir.address(pid, person), "prospect_id": pid, "person_id": person, "subject": "s", "body": "b"}
    assert op.mail.send("k1", m) == "delivered"
    assert op.mail.send("k1", m) == "duplicate"
    assert len(env["inbox"].got) == 1 and op.mail.lookup("k1")["count"] == 1
    op.mail.dedupe = False
    assert op.mail.send("k1", m) == "delivered" and op.mail.lookup("k1")["count"] == 2
