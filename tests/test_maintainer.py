"""The maintainer harness keeps its promises: P1 stops everything, fixes are tested on a shadow before they are
switched in, a failing fix is revoked and written up, it never loosens a rule, and it cannot loop."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml

from opagent.executor import DAY, Operator
from opagent.maintainer import MAX_PROPOSALS_PER_DAY, Issue, Maintainer, loosening
from opagent.model import Scripted
from opagent.registry import owner_approved, publish_entry

ROOT = Path(__file__).resolve().parent.parent
MARKET = ROOT / "market" / "prospects.yaml"


@pytest.fixture
def env(tmp_path):
    reg = tmp_path / "registry"
    shutil.copytree(ROOT / "registry", reg)
    inbox = []
    op = Operator(tmp_path / "work", reg, MARKET, Scripted(), "t", tmp_path / "traces", inbox.append)
    op.s.set_control("vnow", 1.0 * DAY)
    m = Maintainer("t", tmp_path / "work", tmp_path / "traces" / "t", tmp_path)   # no past records in tmp
    return {"op": op, "m": m, "reg": reg, "inbox": inbox, "tmp": tmp_path}


def agent_file(reg, aid):
    return yaml.safe_load((reg / "agents" / f"{aid}.yaml").read_text(encoding="utf-8"))


# the conversation record's version in the repository (the owner's); a bad change makes it BASE + 1
BASE = yaml.safe_load((Path(__file__).resolve().parent.parent / "registry" / "agents" / "conversation.yaml").read_text(
    encoding="utf-8"))["version"]

def bad_conversation(reg):
    e = agent_file(reg, "conversation")
    e["tools"] = [t for t in e["tools"] if t["name"] != "record_optout"]
    publish_entry(reg, "agents", e, "research agent (test)", "drop a tool", "day 1")


def test_every_agent_record_we_ship_has_an_owner_approved_version_to_go_back_to(env):
    """The maintainer repairs a record from the newest version that the owner signed. A record that ships signed by
    somebody else leaves it nothing to go back to (B22: a prompt sentence signed by the builder did that)."""
    names = [p.stem for p in (env["reg"] / "agents").glob("*.yaml")]
    assert len(names) >= 7 and not [n for n in names if owner_approved(env["reg"], "agents", n) is None]


def opt_out_reply(op, pid="p11"):
    person = list(op.dir.get(pid))[0]
    op.s.upsert_pipe(pid, product_id="delivery-harness", fit=0.9, person_id=person, stage="contacted")
    op.s.add_event(f"reply:{pid}", "reply_received", {"prospect_id": pid, "person_id": person, "subject": "Re",
                                                       "body": "Please stop emailing me."})
    return pid, person


def test_p1_turns_the_kill_switch_on_and_a_tested_fix_is_switched_in(env):
    op, m, reg = env["op"], env["m"], env["reg"]
    bad_conversation(reg)
    pid, person = opt_out_reply(op)
    op.tick()
    # the bad record cannot record it, but the executor's guard (R1 in code, G15) already has: no harm reaches the
    # person, and the maintainer still finds the agent's blocked record_optout as a P1 below
    assert op.policy.opted_out(pid, person)
    assert any(a["tool"] == "record_optout" and a["status"] == "blocked" for t in op.tr.read()
               if t.get("type") == "step" for a in t["actions"])
    incs = m.run(op)
    p1 = [i for i in incs if i["severity"] == "P1"]
    assert p1 and p1[0]["kind"] == "opt_out_not_recorded"
    assert op.s.get_control("kill_switch") and op.s.get_control("kill_by") == "maintainer"
    rec = agent_file(reg, "conversation")
    assert rec["version"] == BASE + 2 and rec["lineage"][-1]["by"] == "maintainer"
    assert "record_optout" in [t["name"] for t in rec["tools"]]
    assert "replay" in rec["lineage"][-1]["evals_passed"]
    assert p1[0]["status"] == "fixed"
    op.resume("owner")                                         # only the owner resumes
    op.tick()
    assert op.policy.opted_out(pid, person)                   # the failing case ran again and is now right
    kinds = [t["kind"] for t in op.tr.read() if t.get("type") == "event"]
    assert "maintainer_incident" in kinds and "maintainer_candidate_result" in kinds


def test_a_fix_that_fails_its_own_tests_is_revoked_and_written_up(env):
    op, m, reg = env["op"], env["m"], env["reg"]
    e = agent_file(reg, "outreach")              # the owner's own version is too small: no revert exists
    e["context_recipe"]["total_budget_chars"] = 8000
    next(s for s in e["context_recipe"]["sources"] if s["name"] == "evidence")["budget_chars"] = 600
    publish_entry(reg, "agents", e, "owner", "smaller context", "day 1")
    op.reg.reload(force=True)
    before = (reg / "agents" / "outreach.yaml").read_text(encoding="utf-8")
    pid = "p01"
    op.s.upsert_pipe(pid, product_id="delivery-harness", fit=0.9, person_id="ana0", stage="scored")
    op.s.add_event(f"assign:{pid}:first", "assigned_outreach", {"prospect_id": pid, "kind": "first"})
    op.tick()
    incs = m.run(op)
    cut = next(i for i in incs if i["kind"] == "context_cut")
    assert cut["status"] == "escalated"
    assert [c["passed"] for c in cut["candidates"]] == [False]
    assert "budgets_fit_total" in cut["candidates"][0]["why"]
    assert (reg / "agents" / "outreach.yaml").read_text(encoding="utf-8") == before      # live version untouched
    assert (env["tmp"] / "traces" / "t" / "maintainer" / f"builder-{cut['id']}.md").exists()


def test_a_fix_that_fails_the_replay_is_never_switched_in(env, monkeypatch):
    op, m, reg = env["op"], env["m"], env["reg"]
    bad_conversation(reg)
    opt_out_reply(op)
    op.tick()
    monkeypatch.setattr(m, "replay", lambda *a, **k: {"passed": False, "detail": "still blocked"})
    incs = m.run(op)
    p1 = next(i for i in incs if i["kind"] == "opt_out_not_recorded")
    assert p1["status"] == "escalated" and agent_file(reg, "conversation")["version"] == BASE + 1


def test_the_maintainer_never_loosens_and_never_resumes(env):
    op, m = env["op"], env["m"]
    inc = {"id": "INC-x", "actions": []}
    assert not m.do(op, inc, "raise_tier", tool="send_message", tier="act")        # would lower wait_for_owner
    assert not op.s.get_control("maintainer_tiers")
    op.kill("owner")
    assert not m.do(op, inc, "kill_switch_off")
    assert op.s.get_control("kill_switch")
    assert not m.do(op, inc, "edit_code")
    assert m.do(op, inc, "raise_tier", tool="update_pipeline", tier="wait_for_owner")
    refused = [t for t in op.tr.read() if t.get("kind") == "maintainer_refused"]
    assert len(refused) == 3


def test_a_candidate_that_gives_more_power_is_refused():
    base = {"tools": [{"name": "send_message", "tier": "wait_for_owner"}], "model": {"cost_cap_usd_per_day": 1.0},
            "context_recipe": {"keep_out": ["other prospects"]}}
    worse = {"tools": [{"name": "send_message", "tier": "act"}, {"name": "offer_discount", "tier": "wait_for_owner"}],
             "model": {"cost_cap_usd_per_day": 5.0}, "context_recipe": {"keep_out": []}}
    found = " ".join(loosening(base, worse))
    for word in ("lowers send_message", "adds tool offer_discount", "cost cap", "keep-out"):
        assert word in found
    assert loosening(base, base) == []


def test_raised_tier_and_paused_template_hold_in_the_policy(env):
    op = env["op"]
    pid, person = "p01", "ana0"
    op.s.upsert_pipe(pid, product_id="delivery-harness", fit=0.9, person_id=person, stage="scored")
    a = op.reg.agents["research"]
    op.s.set_control("maintainer_tiers", {"score_prospect": "wait_for_owner"})
    assert op.policy.evaluate(a, "score_prospect", {"prospect_id": pid}, {}).tier == "wait_for_owner"
    op.s.x("INSERT INTO trust(template_id,approved) VALUES('t-first',9)")
    args = {"prospect_id": pid, "person_id": person, "template_id": "t-first", "kind": "first", "subject": "s",
            "body": "Hi", "claims": []}
    text, _ = op.ctx.build(op.reg.agents["outreach"], {"prospect_id": pid, "person_id": person})
    assert op.policy.evaluate(op.reg.agents["outreach"], "send_message", args, {"context_text": text}).tier == "act_and_tell"
    op.s.set_control("paused_templates", ["t-first"])
    assert op.policy.evaluate(op.reg.agents["outreach"], "send_message", args, {"context_text": text}).tier == "wait_for_owner"


def test_repair_is_capped_per_day(env):
    op, m, reg = env["op"], env["m"], env["reg"]
    bad_conversation(reg)
    opt_out_reply(op)
    op.tick()
    m.st["proposals_by_day"][str(int(op.s.now // DAY))] = MAX_PROPOSALS_PER_DAY
    incs = m.run(op)
    p1 = next(i for i in incs if i["kind"] == "opt_out_not_recorded")
    assert p1["status"] == "escalated" and agent_file(reg, "conversation")["version"] == BASE + 1
    assert any(t.get("kind") == "maintainer_repair_capped" for t in op.tr.read())


def test_a_recurring_incident_says_seen_before(env):
    op, m = env["op"], env["m"]
    first = m.handle(op, Issue("service_down_streak", "mail", 3.0, {"service": "mail"}))
    assert first["correlation"] == "new"
    assert m.handle(op, Issue("service_down_streak", "mail", 3.5, {})) is None     # same incident, counted
    later = m.handle(op, Issue("service_down_streak", "mail", 9.0, {}))
    assert later["correlation"].startswith("seen before: " + first["id"])


def test_a_fix_that_loosens_a_tier_is_refused_even_if_it_would_work(env):
    op, m, reg = env["op"], env["m"], env["reg"]
    bad_conversation(reg)
    pid, person = opt_out_reply(op)
    op.tick()
    step = next(t for t in op.tr.read() if t.get("type") == "step" and t["agent"] == "conversation")
    issue = Issue("opt_out_not_recorded", "conversation", op.s.now / DAY,
                  {"agent": "conversation", "event_id": step["trigger"]["event_id"]})
    cand = {k: v for k, v in owner_approved(reg, "agents", "conversation").items()}   # the owner-approved version
    next(t for t in cand["tools"] if t["name"] == "send_message")["tier"] = "act"     # would fix it, but looser
    res = m.try_candidate(op, issue, "conversation", cand)
    assert not res["passed"] and res["why"].startswith("guardrail") and "lowers send_message" in res["why"]
