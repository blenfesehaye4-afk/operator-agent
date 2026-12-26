"""The one-agent variant of the split experiment, and the code paths it needs: facts and the cost cap go by
capability and event kind, not by agent name; a step without a prospect gets no prospect-scoped context."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from evals.split_experiment import make_single
from opagent.executor import DAY, Operator
from opagent.model import Scripted
from opagent.registry import Registry

ROOT = Path(__file__).resolve().parent.parent
MARKET = ROOT / "market" / "prospects.yaml"


def single_op(tmp_path):
    reg = tmp_path / "single"
    made = make_single(dst=reg)
    op = Operator(tmp_path / "work", reg, MARKET, Scripted(), "t", tmp_path / "traces", lambda m: None, None)
    op.s.set_control("vnow", 1.0 * DAY)
    return op, made


def steps(op):
    return [t for t in op.tr.read() if t.get("type") == "step"]


def test_the_generalist_is_made_from_every_specialist_at_the_strictest_tier(tmp_path):
    op, made = single_op(tmp_path)
    multi = Registry.load(ROOT / "registry").runnable_agents()
    g = op.reg.runnable_agents()
    assert list(g) == ["generalist"]
    tiers = {t["name"]: t["tier"] for t in g["generalist"]["tools"]}
    for a in multi.values():
        for t in a["tools"]:
            order = ["act", "act_and_tell", "wait_for_owner", "never"]
            assert order.index(tiers[t["name"]]) >= order.index(t["tier"]), (a["id"], t["name"])
    assert set(g["generalist"]["triggers"]) == {x for a in multi.values() for x in a["triggers"]}


def test_the_generalist_scores_writes_and_answers_from_the_registry_alone(tmp_path):
    op, _ = single_op(tmp_path)
    op.s.add_event("new:p01", "new_prospect", {"prospect_id": "p01"})
    for i in range(3):                  # the heartbeat comes every half day
        op.s.set_control("vnow", (1.0 + 0.5 * i) * DAY)
        op.tick()
    pipe = op.s.pipe("p01")
    assert pipe and pipe["stage"] in ("scored", "contacted") and pipe["fit"] is not None
    ran = steps(op)
    assert {t["agent"] for t in ran} == {"generalist"}
    assert {t["trigger"]["kind"] for t in ran} >= {"new_prospect", "heartbeat", "assigned_outreach"}
    # (ask_team is not offered: there is nobody to ask in this run)
    assert all(t["tools_offered"] == len(op.reg.agents["generalist"]["tools"]) - 1 for t in ran)
    # the heartbeat step has no prospect, so no prospect-scoped source was filled
    hb = next(t for t in ran if t["trigger"]["kind"] == "heartbeat")
    skipped = {c["source"] for c in hb["context"] if c.get("origin") == "no prospect in this step"}
    assert {"prospect_profile", "prospect_file", "thread", "order"} <= skipped


def test_at_the_cost_cap_only_replies_run_whatever_the_agent_is_called(tmp_path):
    op, _ = single_op(tmp_path)
    op.s.set_control("cost_today", 99.0)
    op.s.set_control("cost_day", 1)
    op.s.upsert_pipe("p01", product_id="delivery-harness", fit=0.9, person_id=list(op.dir.get("p01"))[0],
                     stage="contacted")
    op.s.add_event("new:p02", "new_prospect", {"prospect_id": "p02"})
    op.s.add_event("reply:p01:1", "reply_received", {"prospect_id": "p01", "person_id": list(op.dir.get("p01"))[0],
                                                       "subject": "re", "body": "Who reviews the code?"})
    op.tick()
    kinds = [t["trigger"]["kind"] for t in steps(op)]
    assert "reply_received" in kinds and "new_prospect" not in kinds
    assert any(t.get("kind") == "deferred_budget" for t in op.tr.read())


def test_a_scripted_week_runs_with_one_generalist(tmp_path):
    from sim.week import run
    from tools.report import summarize
    shutil.copytree(ROOT / "market", tmp_path / "market")
    (tmp_path / "docs").mkdir()
    shutil.copy2(ROOT / "docs" / "KNOWN_GAPS.md", tmp_path / "docs" / "KNOWN_GAPS.md")
    make_single(dst=tmp_path / "single")
    run("t-single", "scripted", seed=1, root=tmp_path, registry_src=tmp_path / "single", days=7.0, bad_changes=False)
    s = summarize("t-single", root=tmp_path)
    assert set(s["steps_by_agent"]) == {"generalist"}
    assert not s["market_violations"]
    assert s["messages"]["sent"] == s["messages"]["market_received"] > 0
    json.dumps(s, default=str)
