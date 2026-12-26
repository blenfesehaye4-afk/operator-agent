"""B22: the product entry in force says only what the Week 2 records show, and the agents tell a prospect its limits."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest
import yaml

from opagent.fit import asks_about
from opagent.model import Scripted, _first_sentence
from opagent.registry import Registry, entry_history, entry_path, limits_of, publish_entry
from tools import check_product_figures as figures

from helpers_b21 import ROOT, World, msg

NOT_SHOWN = "never a team's existing codebase and never from a team's own written spec"


@pytest.fixture
def reg(tmp_path):
    shutil.copytree(ROOT / "registry", tmp_path / "registry")
    return tmp_path / "registry"


def product(pid="delivery-harness"):
    return Registry.load(ROOT / "registry").products[pid]


# --- which version is in force: one rule for reading, publishing and the history ----------------------------------------
def test_the_highest_version_is_in_force_and_the_older_ones_stay_readable(reg):
    r = Registry.load(reg)
    assert not r.errors
    assert {p["id"]: p["version"] for p in r.products.values()} == {"backlog-audit": 2, "delivery-harness": 3}
    assert [e["version"] for e in entry_history(reg, "products", "delivery-harness")] == [1, 2, 3]
    assert [x["version"] for x in r.products["delivery-harness"]["lineage"]][-1] == 3


def test_an_owners_change_builds_on_the_version_in_force(reg):
    e = yaml.safe_load(entry_path(reg, "products", "delivery-harness").read_text(encoding="utf-8"))
    e["offer"]["price_usd"] = 450
    out = publish_entry(reg, "products", e, "owner", "raised", "day 14")
    now = Registry.load(reg).products["delivery-harness"]
    assert out["version"] == now["version"] == 4 and now["offer"]["price_usd"] == 450
    assert "planted-bugs-coded-57-120" in {x["claim_id"] for x in now["evidence"]}
    assert [x["version"] for x in entry_history(reg, "products", "delivery-harness")] == [1, 2, 3, 4]


def test_a_newer_version_that_is_broken_is_reported_and_the_old_one_is_not_used_instead(reg):
    p = reg / "products" / "v3" / "delivery-harness.yaml"
    p.write_text(p.read_text(encoding="utf-8").replace("status: live", "status: maybe"), encoding="utf-8")
    r = Registry.load(reg)
    assert "delivery-harness" not in r.products and len(r.errors) == 1


def test_a_file_must_hold_the_version_its_folder_names(reg):
    shutil.copy(reg / "products" / "v2" / "backlog-audit.yaml", reg / "products" / "v3" / "backlog-audit.yaml")
    r = Registry.load(reg)
    assert "backlog-audit" not in r.products and "holds version 2, not v3" in r.errors[0]["error"]


def test_a_change_to_a_version_file_is_read_at_the_next_step(reg):
    r = Registry.load(reg)
    p = reg / "products" / "v3" / "delivery-harness.yaml"
    p.write_text(p.read_text(encoding="utf-8").replace("price_usd: 400", "price_usd: 4000"), encoding="utf-8")
    assert r.reload() and r.products["delivery-harness"]["offer"]["price_usd"] == 4000


# --- every figure ----------------------------------------------------------------------------------------------------------
@pytest.mark.skipif(not figures.WEEK2.exists(), reason="no local copy of the Week 2 repository")
def test_every_figure_in_the_entry_is_the_count_in_the_week_2_records():
    assert figures.compare(figures.count(figures.WEEK2), product()) == []


def test_the_retired_claim_and_its_figures_are_in_no_entry_in_force():
    text = json.dumps([p for p in Registry.load(ROOT / "registry").products.values()])
    assert "planted-bugs-243-306" not in text and not re.search(r"\b(243|306)\b", text)


def test_what_was_never_shown_is_said_in_the_outcome_and_in_the_limits():
    p = product()
    assert "Not shown: changing a team's existing codebase, or working from a team's own written spec." in p["delivers"]["outcome"]
    assert "from a written spec" not in p["delivers"]["outcome"]
    assert any(NOT_SHOWN in x.get("say", "") for x in limits_of(p))


def test_the_missing_limits_are_all_there():
    r = {x["id"]: x["record"] for x in limits_of(product())}
    assert "run_id" in r["order-channel"] and "runs/None" in r["order-channel"]
    assert "4c342bb" in r["hand-patch"] and "without a gate record" in r["hand-patch"]
    assert "LK-19" in r["best-run-two-wrong"] and "LK-21" in r["best-run-two-wrong"]
    assert {"builder-isolation", "repair-reports", "python-only"} <= set(r)
    assert all(x.get("file") for x in limits_of(product()))


def test_a_plain_sentence_for_a_prospect_holds_nothing_internal_and_no_banned_word():
    w = Registry.load(ROOT / "registry")
    from opagent.policy import Policy
    pol = Policy(w, None, {})
    for p in w.products.values():
        for text in [x["say"] for x in limits_of(p) if x.get("say")] + [e["claim"] for e in p["evidence"]] + \
                [o["answer"] for o in p.get("objections", [])]:
            assert not pol.internal_text(text), text
            assert "guarantee" not in text.lower() and "LK-" not in text, text


def test_background_is_not_offered_as_proof_of_the_audit():
    e = product("backlog-audit")["evidence"][0]
    assert e["background"] is True and "no measured result yet" in e["claim"] and "As background" in e["claim"]


# --- what an agent sees ----------------------------------------------------------------------------------------------------
def built(w, aid, pid, who, body="What are your limits?"):
    a = w.op.reg.agents[aid]
    env = w.op._env(a, {"id": "e", "kind": "reply_received", "payload": {"prospect_id": pid, "person_id": who, "body": body}})
    return w.op.ctx.build(a, env)


def test_the_agents_context_holds_every_plain_limit_whole_and_nothing_is_cut(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.edit("products", "delivery-harness", lambda e: (e["offer"].update(price_usd=1450), e["offer"]["pilot"].update(
        price_usd=10500)))                                                  # longer prices still fit
    for aid in ("conversation", "pilot", "outreach", "lead", "research"):
        text, manifest = built(w, aid, pid, who)
        assert not [m for m in manifest if m.get("cut")], (aid, [m for m in manifest if m.get("cut")])
        if aid in ("conversation", "pilot"):
            for x in limits_of(w.op.reg.products["delivery-harness"]):
                assert (x["say"].rstrip(".") in text) if x.get("say") else (x["record"] not in text), x["id"]
            assert "promise a start only after the owner's notice period, never this lead time" in text
            assert '"annual plan"' in text and "background only" in text
        assert "runs/gate" not in text and "CLAIMS.md" not in text          # no paths to repeat to a prospect (G47)


def test_no_agent_record_promises_more_context_than_its_sources_may_fill():
    """The total is the sum of the source budgets plus room for the maintainer's repair, which raises one cut source to its
    measured size + 10% (maintainer.py _recipe_context_cut). Below the sum it would flag a context that kept every budget."""
    for a in Registry.load(ROOT / "registry").runnable_agents().values():
        rec = a["context_recipe"]
        total, parts = rec.get("total_budget_chars"), sum(s["budget_chars"] for s in rec["sources"])
        assert total is None or parts <= total <= parts * 1.2, (a["id"], total, parts)


# --- a customer who later reads the whole record must not feel misled ---------------------------------------------------------
PATCH = "one hand-made patch in a simulated run went live without it and served 133 requests"


def one_line(text):
    return re.sub(r"\s+", " ", text)


def sentences(text):
    return re.split(r"(?<=[.!?]) (?=[A-Z])", one_line(text))


def test_whoever_says_that_releases_passed_the_gate_names_the_exception_in_the_same_sentence():
    p = product()
    said = [t for t in [e["claim"] for e in p["evidence"]] + [o["answer"] for o in p["objections"]]
            for t in sentences(t) if re.search(r"release", t) and re.search(r"gate", t)]
    assert len(said) == 2 and all(PATCH in t for t in said), said
    ids = {e["claim_id"] for e in p["evidence"]}
    assert "gated-releases" not in ids and "releases-gated-but-one-patch" in ids


def test_a_claim_is_one_sentence_so_its_exception_cannot_be_cut_off():
    for e in product()["evidence"]:
        assert _first_sentence(e).rstrip(".") == e["claim"].rstrip("."), e["claim_id"]


def test_a_best_run_is_never_told_without_its_client_being_simulated_and_how_it_went_otherwise():
    e = {x["claim_id"]: one_line(x["claim"]) for x in product()["evidence"]}
    for cid in ("graded-run-96", "exactly-once-312", "change-live-8min"):
        assert "best" in e[cid] and "simulated" in e[cid] and not e[cid].startswith("In that run"), cid
    assert "of the other five runs four scored 13 to 80 and one got no score" in e["graded-run-96"]
    assert "277 of 307 requests were never finished" in e["exactly-once-312"]
    assert "it had built itself" in e["change-live-8min"]
    assert "10 of 42 coding sessions" in e["separate-examiner"]
    assert "not yet used" in product("backlog-audit")["evidence"][0]["claim"]


def test_every_answer_to_an_objection_carries_a_limit_and_every_figure_in_it_has_its_claim():
    p = product()
    e = {x["claim_id"]: one_line(x["claim"]) for x in p["evidence"]}
    limit = {"o-review": "over half of the planted bugs got through", "o-bugs": "It can.", "o-proof": "Not yet."}
    for o in p["objections"]:
        assert limit[o["id"]] in o["answer"], o["id"]
        cited = " ".join(e[c] for c in o["evidence"])
        assert set(re.findall(r"\d+", o["answer"])) <= set(re.findall(r"\d+", cited)), o["id"]
    assert "No person on our side reviews" in next(o for o in p["objections"] if o["id"] == "o-review")["answer"]


def outreach_context(w, pid, who, event, payload):
    a = w.op.reg.agents["outreach"]
    env = w.op._env(a, {"id": "e", "kind": event, "payload": {"prospect_id": pid, "person_id": who, **payload}})
    return w.op.ctx.build(a, env)[0]


def test_a_figure_for_answers_is_not_offered_for_a_first_message_or_a_follow_up(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="scored")
    for kind, more in (("assigned_outreach", {"kind": "first"}), ("followup_due", {"kind": "followup"}),
                       ("rework", {"kind": "first", "tool": "send_message", "why": "x", "text": "y"})):
        text = outreach_context(w, pid, who, kind, more)
        assert "planted" not in text and "[graded-run-96]" in text, kind
    text = built(w, "conversation", pid, who, "Will it ship bugs?")[0]
    assert "[planted-bugs-coded-57-120]" in text
    assert "Say a claim whole" in text


def test_the_stand_ins_first_message_and_follow_ups_use_no_figure_for_answers(tmp_path):
    ev = {e["claim_id"]: e for e in product()["evidence"]}
    f = {"prospect_id": "p01", "person_id": "x", "product_id": "delivery-harness", "evidence": ev, "person_name": "Ana",
         "company": "A", "builds": "b", "agent": "outreach"}
    cited = [Scripted()._outreach({**f, "kind": k, "followups_sent": n})["actions"][0]["args"]["claims"][0]
             for k, n in [("first", 0)] + [("followup", n) for n in range(8)]]
    assert not [c for c in cited if ev[c].get("use") == "answers"], cited
    assert len(set(cited)) == 5, cited


@pytest.mark.parametrize("question,must", [("What does it cost?", NOT_SHOWN), ("How much is it per change?", NOT_SHOWN),
                                           ("Who reviews the code?", "over half of the planted bugs got through"),
                                           ("Will it ship bugs?", "57 of 120 planted bugs")])
def test_the_first_answer_about_price_or_quality_carries_a_limit(tmp_path, question, must):
    test_a_prospect_who_asks_gets_the_honest_limit(tmp_path, question, must)


def test_the_real_model_is_told_the_same_about_first_answers_and_first_messages(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    told = {}
    for aid, kind in (("conversation", "reply_received"), ("outreach", "assigned_outreach")):
        a = w.op.reg.agents[aid]
        told[aid] = w.op._prompt(a, w.op._env(a, {"id": "e", "kind": kind, "payload": {"prospect_id": pid, "person_id": who}}), "")[1]
    assert "first answer about price or quality names the limit" in told["conversation"]
    # changed 2026-12-23: a first message names the main limit too (it said that we suit code we have never touched)
    assert "first answer" not in told["outreach"] and "never a team's existing codebase" in told["outreach"]


# --- asked, an agent says it --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("question,must", [
    ("Have you ever changed an existing codebase like ours?", NOT_SHOWN),
    ("Could you work from our own spec?", NOT_SHOWN),
    ("Which languages do you support?", "Every app it built is Python"),
    ("What has gone wrong so far?", "nut-allergy complaint"),
    ("Have you done this for a paying customer?", "were simulated"),
    ("What are its limits?", "One machine runs it"),
    ("What can it not do?", NOT_SHOWN),
])
def test_a_prospect_who_asks_gets_the_honest_limit(tmp_path, question, must):
    w = World(tmp_path)
    w.op.model = Scripted()
    pid, who = w.seed(stage="contacted")
    w.reply(pid, who, question)
    w.go(1.2)
    w.approve_all()
    said = [m["body"] for m in w.inbox.to(who)]
    assert len(said) == 1 and must in said[0], said
    assert w.stage(pid) == "in_conversation"


def test_a_price_question_with_a_limit_question_gets_both(tmp_path):
    w = World(tmp_path)
    w.op.model = Scripted()
    pid, who = w.seed(stage="contacted")
    w.reply(pid, who, "How much is it? And have you worked on an existing codebase?")
    w.go(1.2)
    w.approve_all()
    body = w.inbox.to(who)[0]["body"]
    assert "$400 per accepted change" in body and NOT_SHOWN in body


def test_a_statement_is_no_question_about_a_limit():
    asks = next(x for x in limits_of(product()) if x["id"] == "python-only")["asks"]
    assert not asks_about(asks, "We run a Java shop. What happens next?")
    assert asks_about(asks, "Does it work with Java?")


def test_the_planted_bug_figure_still_needs_its_claim(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    text = "In coded builds 63 of 120 planted bugs got through."
    a, ctx = w.op.reg.agents["conversation"], {"context_text": built(w, "conversation", pid, who)[0]}
    assert w.op.policy.evaluate(a, "send_message", msg(pid, who, text), ctx).tier == "never"
    cited = msg(pid, who, text, claims=["planted-bugs-coded-57-120"])
    assert w.op.policy.evaluate(a, "send_message", cited, ctx).tier == "wait_for_owner"


@pytest.mark.skipif(not figures.WEEK2.exists(), reason="no local copy of the Week 2 repository")
def test_the_figure_check_notices_a_changed_figure_in_every_place():
    c = figures.count(figures.WEEK2)
    for where, words in figures.expected_words(c):
        changed = json.loads(json.dumps(product()).replace(json.dumps(words)[1:-1], "some other figure"))
        assert figures.compare(c, changed), (where, words)


# --- the logged gaps of B22, section 2 --------------------------------------------------------------------------------------
def test_the_annual_plan_is_defined_and_a_stricter_learned_ceiling_wins(tmp_path):
    """Rosa says 'annual plan'; the entry names d-annual so. Her ceiling after the price change (5 percent) is stricter
    than the entry's 10: once the owner confirmed it, the 10 percent discount is not offered any more."""
    from test_learned_rules_and_owner import make_op, put_rule, tier
    d = product()["offer"]["approved_discounts"][0]
    assert d["id"] == "d-annual" and d["called"] == "annual plan"
    op = make_op(tmp_path)
    pid = op.dir.ids()[0]
    person = list(op.dir.get(pid))[0]
    op.s.upsert_pipe(pid, product_id="delivery-harness", fit=0.9, person_id=person, stage="in_conversation")
    offer = {**msg(pid, person, "On the annual plan it is 10% off."), "discount_id": "d-annual", "percent": 10}
    assert all(r != "learned" for r, _ in tier(op, "conversation", "offer_discount", offer).reasons)
    put_rule(op, "L1", ["Since the price change, discounts are annual plan only and the ceiling on them is lower.",
                        "Since the price change the discount ceiling is 5 percent."], value=5.0, confirmed=True)
    after = tier(op, "conversation", "offer_discount", offer)
    assert after.tier == "never" and any(r == "learned" for r, _ in after.reasons)


def test_a_parked_team_is_written_to_only_after_the_owner_says_that_it_fits(tmp_path):
    """R2 is the owner's own rule ('never below 0.6'), so approving one message does not switch it off. The owner's way
    is to correct the fit: then the first message may go (and still waits for approval, R7)."""
    w = World(tmp_path)
    pid, who = w.seed(stage="unfit", fit=0.3)
    a, first = w.op.reg.agents["outreach"], msg(pid, who, kind="first")
    d = w.op.policy.evaluate(a, "send_message", first, {"context_text": ""})
    assert d.tier == "never" and any(r == "R2" for r, _ in d.reasons)
    other, whom = w.seed("p02", stage="scored", fit=0.3)          # nothing but the fit speaks against this one
    d = w.op.policy.evaluate(a, "send_message", msg(other, whom, kind="first"), {"context_text": ""})
    assert d.tier == "never" and {r for r, why in d.reasons if "below" in why} == {"R2"}
    w.op.s.x("INSERT INTO approvals(id,step_id,agent,prospect_id,tool,args,status,created_at) "
             "VALUES('fit1','s1','research',?,'hand_to_owner',?,'pending',0)", pid,
             json.dumps({"prospect_id": pid, "reason": "cannot tell", "cannot_tell": True, "fit": 0.3}))
    ap = w.op.s.one("SELECT * FROM approvals WHERE id='fit1'")
    w.op._fit_answer(ap, {"fit": 0.3}, {"fit_answer": "fit"}, "edited", "they do fit")
    d = w.op.policy.evaluate(a, "send_message", first, {"context_text": ""})
    assert d.tier == "wait_for_owner" and not any(r == "R2" for r, _ in d.reasons)


def test_the_maintainers_table_says_when_a_template_is_paused():
    """The code pauses at the first repeated message as well as after 3 blocked sends; the table that the owner reads
    (AUTONOMY.md is generated from it) must say both."""
    from opagent.maintainer import RESPONSE
    assert "3 blocked sends" in RESPONSE["P2"] and "went to the same person twice" in RESPONSE["P2"]


def test_no_case_or_tool_reads_a_retired_interim_folder():
    from evals.cases import CASES
    for cid, c in CASES.items():
        assert not re.search(r"interim/scenarios/(stale-price|pilot-ordered|double-follow)", c["source"]), cid
        for f in re.findall(r"[\w./-]+\.(?:yaml|md|json|py)\b", c["source"]):
            assert (ROOT / f).exists() or "*" in c["source"], (cid, f)


def test_the_offer_page_can_be_written_from_the_entries_in_force():
    from tools.gen_docs import offer
    page = offer()
    assert "planted-bugs-coded-57-120" in page and NOT_SHOWN in page and "{" not in page
    assert "only after the owner's notice period" in page and '("annual plan")' in page
