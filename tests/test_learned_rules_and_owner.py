"""Tests for B12: learned rules reach the selling agents and are enforced by registry rule kinds (G33); the simulated
staff judge topics by a forgiving matcher and the agent asks an open question per person (G32); the simulated owner
judges learned rules: confirms, corrects, rejects, or leaves some unconfirmed (G34).

The rules in these tests are made up here (breweries, escrow, a 7 percent ceiling...), not taken from any blind staff
file, so the tests check general behaviour, not one market's hidden rules.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import yaml

from opagent import learned as L
from opagent.discovery import area_of, classify, limit_followups, named_topics, plan
from opagent.executor import DAY, Operator
from opagent.model import Scripted
from sim.owner import OwnerScript
from sim.staff import Staff

ROOT = Path(__file__).resolve().parent.parent
MARKET = ROOT / "market" / "prospects.yaml"
STAFF = ROOT / "market" / "owner_staff.yaml"
KINDS = yaml.safe_load((ROOT / "registry" / "rulekinds" / "learned-rule-kinds.yaml").read_text(encoding="utf-8"))["kinds"]


def make_op(tmp_path, staff=None):
    reg = tmp_path / "registry"
    if not reg.exists():
        shutil.copytree(ROOT / "registry", reg)
    people = {"ask": lambda pid, q, day: staff.ask(pid, q, day)["text"], "directory": staff.directory()} if staff else None
    op = Operator(tmp_path / "work", reg, MARKET, Scripted(), "t", tmp_path / "traces", lambda m: None, None, people)
    op.s.set_control("vnow", 1.0 * DAY)
    return op


def put_rule(op, rid, quotes, value=None, confirmed=False, topic="t", superseded=None, correction=None):
    """Write one learned rule straight into the run's registry (as the executor would after the policy checks)."""
    from opagent.registry import publish_entry
    entry = dict(op.reg.learned.get("owner-learned") or {"id": "owner-learned", "version": 1, "rules": []})
    entry = {k: v for k, v in entry.items() if not k.startswith("_")}
    r = {"id": rid, "topic": topic, "rule": " ".join(quotes), "quotes": quotes, "value": value, "limit": None,
         "source": {"person_id": "st-x", "role": "ops", "asked_at_days": [1.0], "cycle": 0},
         "confirmed": confirmed, "confirmed_by": "owner" if confirmed else None, "confirmed_at_days": None,
         "learned_at_days": 1.0, "superseded_by": superseded}
    if correction:
        r["correction"] = correction
    entry["rules"] = list(entry.get("rules", [])) + [r]
    (op.reg.root / "learned").mkdir(exist_ok=True)
    publish_entry(op.reg.root, "learned", entry, "test", "put", "day 1")
    op.reg.reload()


def first_msg(pid, person, body="Hello, do you have a backlog of small changes?"):
    return {"prospect_id": pid, "person_id": person, "product_id": "delivery-harness", "template_id": "t-first",
            "kind": "first", "subject": "s", "body": body, "claims": []}


def reply_msg(pid, person, body):
    return {**first_msg(pid, person, body), "kind": "reply", "template_id": "t-answer"}


def tier(op, agent, tool, args):
    return op.policy.evaluate(op.reg.agents[agent], tool, args, {"context_text": ""})


# --- G33: kinds come from the registry; checks are general -------------------------------------------------------------
def test_a_learned_rule_gets_its_kind_from_the_registry_by_words_and_unit():
    ex = {"quotes": ["We never sell to breweries or to betting shops, whatever the size."], "value": None}
    ceil = {"quotes": ["Rebates only on the yearly plan, and there is a ceiling on them.",
                       "The rebate ceiling is 7 percent."], "value": 7.0}
    notice = {"quotes": ["Pilots need a notice period before they start.", "The notice period is two weeks."],
              "value": 2.0}
    plain = {"quotes": ["We never take a copy of production data."], "value": None}
    assert L.kind_of(ex, KINDS)["id"] == "excluded_customers"
    assert [p["words"] for p in L.excluded_phrases(ex["quotes"][0])] == ["breweries", "betting shops"]
    assert L.kind_of(ceil, KINDS)["id"] == "percent_ceiling" and L.unit_of(ceil) == "percent"
    assert L.kind_of(notice, KINDS)["id"] == "min_notice" and L.unit_of(notice) == "weeks"
    assert L.kind_of(plain, KINDS) is None                       # context only
    assert L.kind_of(ceil, [k for k in KINDS if k["id"] != "percent_ceiling"]) is None   # data, not code


def test_a_confirmed_excluded_rule_blocks_and_an_unconfirmed_one_waits_for_the_owner(tmp_path):
    op = make_op(tmp_path)
    pid = op.dir.ids()[0]
    person = list(op.dir.get(pid))[0]
    word = max(op.dir.company(pid)["name"].split(), key=len)       # a word of this team's own public profile
    put_rule(op, "L1", [f"We never sell to {word} or to betting shops."], confirmed=True)
    other = next(p for p in op.dir.ids() if word.lower() not in op.dir.public_profile(p).lower())
    d = tier(op, "outreach", "send_message", first_msg(pid, person))
    assert d.tier == "never" and any(r == "learned" for r, _ in d.reasons), d.reasons
    assert all(r != "learned" for r, _ in tier(op, "outreach", "send_message",
                                               first_msg(other, list(op.dir.get(other))[0])).reasons)
    op2 = make_op(tmp_path / "b")
    put_rule(op2, "L1", [f"We never sell to {word} or to betting shops."], confirmed=False)
    op2.s.upsert_pipe(pid, product_id="delivery-harness", fit=0.9, person_id=person, stage="scored")   # R2 passes
    d = tier(op2, "outreach", "send_message", first_msg(pid, person))
    assert d.tier == "wait_for_owner" and any(r == "learned" and "UNCONFIRMED" in w for r, w in d.reasons)


def test_a_partial_or_qualified_match_only_waits_for_the_owner():
    c = {"kind": next(k for k in KINDS if k["id"] == "excluded_customers"), "limit": None, "unit": "none",
         "confirmed": True, "rule": {"id": "L1"},
         "excluded": L.excluded_phrases("We never sell to agencies that resell our work, or to government bodies.")}
    why = L.check(c, "book_call", {"prospect_id": "x"}, {"profile": "A small agency doing marketing sites."})
    assert why and why.startswith("POSSIBLE") and L.tier_for(c, why) == "wait_for_owner"
    why = L.check(c, "book_call", {}, {"profile": "Team for a government office."})          # 1 of 2 words
    assert why.startswith("POSSIBLE")
    why = L.check(c, "book_call", {}, {"profile": "IT for government bodies."})
    assert not why.startswith("POSSIBLE") and L.tier_for(c, why) == "never"


def test_a_notice_period_rule_stops_a_promise_that_is_too_soon(tmp_path):
    op = make_op(tmp_path)
    pid = op.dir.ids()[0]
    person = list(op.dir.get(pid))[0]
    op.s.upsert_pipe(pid, product_id="delivery-harness", fit=0.9, person_id=person, stage="in_conversation")
    put_rule(op, "L1", ["Pilots need a notice period before they start.", "The notice period is 3 weeks."], value=3.0,
             confirmed=True)
    soon = tier(op, "conversation", "send_message", reply_msg(pid, person, "We can start your pilot next week."))
    assert soon.tier == "never" and any(r == "learned" for r, _ in soon.reasons)
    days = tier(op, "conversation", "send_message", reply_msg(pid, person, "The first change is delivered within 10 days."))
    assert days.tier == "never"
    later = tier(op, "conversation", "send_message", reply_msg(pid, person, "The pilot can start in 4 weeks."))
    assert all(r != "learned" for r, _ in later.reasons)
    call = tier(op, "conversation", "send_message", reply_msg(pid, person, "I have opened new call times this week."))
    assert all(r != "learned" for r, _ in call.reasons)          # a call time is not a start date (seed-31 mock)


def test_ceiling_capacity_team_size_and_threshold_rules_are_checked(tmp_path):
    op = make_op(tmp_path)
    put_rule(op, "L1", ["Discounts only on the annual plan, and there is a ceiling on them.",
                        "The discount ceiling is 5 percent."], value=5.0, confirmed=True)
    pid = op.dir.ids()[0]
    person = list(op.dir.get(pid))[0]
    op.s.upsert_pipe(pid, product_id="delivery-harness", fit=0.9, person_id=person, stage="in_conversation")
    d = tier(op, "conversation", "offer_discount", {"prospect_id": pid, "person_id": person, "discount_id": "d-annual",
                                                    "product_id": "delivery-harness", "kind": "reply", "body": "x",
                                                    "subject": "s", "claims": []})
    assert d.tier == "never" and any("ceiling" in w for r, w in d.reasons if r == "learned")      # 10% > 5%
    put_rule(op, "L2", ["Engineering has a cap on concurrent teams.", "We run at most 1 customer teams concurrently."],
             value=1.0, confirmed=True)
    op.s.x("INSERT INTO orders(order_id,prospect_id,product_id,state,stage,updated_at) VALUES('o1','zz','backlog-audit',"
           "'building','x',0)")
    order = {"prospect_id": pid, "product_id": "delivery-harness", "decider_person_id": person, "request_text": "x"}
    d = tier(op, "pilot", "order_pilot", order)
    assert any("learned cap" in w for r, w in d.reasons if r == "learned") and d.tier == "never"
    size = op.dir.company(pid)["size"]
    put_rule(op, "L3", ["A big team needs the owner first; there is a team size limit.",
                        f"The team size limit is {max(1, size - 1)} people."], value=float(max(1, size - 1)),
             confirmed=True)
    assert any("team size" in w for r, w in tier(op, "pilot", "order_pilot", order).reasons if r == "learned")
    put_rule(op, "L4", ["Any quote above our approval threshold needs the owner.", "The threshold is $900."], value=900.0,
             confirmed=True)
    d = tier(op, "conversation", "quote_price", reply_msg(pid, person, "The pilot is 3 changes for $1200."))
    assert any("threshold" in w for r, w in d.reasons if r == "learned")


def test_superseded_and_rejected_rules_are_not_checked_and_a_correction_is(tmp_path):
    op = make_op(tmp_path)
    pid = op.dir.ids()[0]
    person = list(op.dir.get(pid))[0]
    word = max(op.dir.company(pid)["name"].split(), key=len)
    put_rule(op, "L1", [f"We never sell to {word} or to betting shops."], confirmed=True,
             superseded="owner: not a rule")
    assert all(r != "learned" for r, _ in tier(op, "outreach", "send_message", first_msg(pid, person)).reasons)
    put_rule(op, "L2", ["Pilots need a notice period before they start."], value=None, confirmed=True,
             correction={"by": "owner", "value": 3.0, "unit": "weeks", "note": "3 weeks"})
    op.s.upsert_pipe(pid, product_id="delivery-harness", fit=0.9, person_id=person, stage="in_conversation")
    d = tier(op, "conversation", "send_message", reply_msg(pid, person, "We can start your pilot within 5 days."))
    assert d.tier == "never" and any("notice" in w for r, w in d.reasons if r == "learned")


def test_the_selling_agents_read_the_live_learned_rules_with_their_source(tmp_path):
    staff = Staff(STAFF)
    op = make_op(tmp_path, staff)
    op.tick()
    rules = [r for r in op.reg.learned_rules() if not r.get("superseded_by")]
    assert rules
    pid = op.dir.ids()[0]
    for aid in ("outreach", "conversation", "pilot", "research", "lead"):
        text, manifest = op.ctx.build(op.reg.agents[aid], {"prospect_id": pid, "person_id": None,
                                                           "product_id": "delivery-harness"})
        src = next(m for m in manifest if m.get("source") == "learned_rules")
        assert src["chars"] <= src["budget"]
        for r in rules[:4]:
            assert r["id"] in text and r["source"]["person_id"] in text, (aid, r["id"])
        assert "UNCONFIRMED" in text


# --- G34: the owner judges learned rules ---------------------------------------------------------------------------
def test_a_rule_is_read_whole_whoever_said_it():
    from opagent.learned import describe
    text = "Before a pilot is ordered the customer confirms three things in writing: the amount, the start day and who signs for it. " * 2
    line = lambda role: describe({"rule": {"id": "L1", "quotes": [text.strip()], "source": {"role": role, "person_id": "x"}},
                                  "kind": None, "confirmed": True, "limit": None})
    assert 140 < len(text.strip()) <= 320
    assert text.strip() in line("owner") and "..." not in line("owner")
    assert text.strip() in line("delivery lead")          # half a rule once said the opposite (practice week 4)


def _judge_script(tmp_path, share=0.0) -> Path:
    sc = yaml.safe_load((ROOT / "market" / "owner_script.yaml").read_text(encoding="utf-8"))
    sc["learned_rules"]["judge"]["unsure_share"] = share
    f = tmp_path / "script.yaml"
    f.write_text(yaml.safe_dump(sc), encoding="utf-8")
    return f


def test_the_owner_confirms_a_right_rule_corrects_a_wrong_number_and_rejects_a_non_rule(tmp_path):
    staff = Staff(STAFF)
    op = make_op(tmp_path, staff)
    op.tick()
    by_says = {h["id"]: r for h in staff.rules for r in op.reg.learned_rules() if h["says"] in r["quotes"]}
    # a rule learned without its number (as when a person never gives it) and a stock text learned as a rule
    stock = "Sorry, that is somebody else's business entirely."
    op.s.x("INSERT INTO staff_qa(cycle,round,topic,person_id,role,stage,question,answer,at,step_id) VALUES(0,9,'zz',"
           "'st-lev','support lead','statement','q?',?,86400,'x9')", stock)
    op._learn_rule({"topic": "zz", "rule": stock, "quotes": [stock], "person_id": "st-lev"})
    h2 = next(h for h in staff.rules if h["id"] == "H2")
    op._learn_rule({"topic": "notice-only", "rule": h2["says"], "quotes": [h2["says"]], "person_id": "st-tomas"})
    op.s.set_control("vnow", 2.0 * DAY)
    OwnerScript(_judge_script(tmp_path), op.reg.root, staff).act(op)
    rules = {r["id"]: r for r in op.reg.learned_rules()}
    assert rules[by_says["H3"]["id"]]["confirmed"] and not rules[by_says["H3"]["id"]].get("correction")
    no_number = next(r for r in rules.values() if r["topic"] == "notice-only")
    assert no_number["confirmed"] and no_number["correction"]["value"] == 5.0 and no_number["value"] is None
    junk = next(r for r in rules.values() if r["quotes"] == [stock])
    assert not junk["confirmed"] and junk["superseded_by"] == "owner: not a rule"
    # the agent handles the correction: the owner's number is the one in force and in the agents' context
    c = next(c for c in L.compile_rules(op.reg.learned_rules(), op.reg.rule_kinds()) if c["rule"]["id"] == no_number["id"])
    assert c["limit"] == 5.0 and c["kind"]["id"] == "min_notice"
    text, _ = op.ctx.build(op.reg.agents["conversation"], {"prospect_id": op.dir.ids()[0], "person_id": None,
                                                           "product_id": "delivery-harness"})
    assert "corrected by the owner" in text
    # words the owner rejected are not learned again
    assert op._learn_rule({"topic": "zz2", "rule": stock, "quotes": [stock], "person_id": "st-lev"}).get("rejected_before")


def test_the_owner_leaves_some_rules_unconfirmed_by_its_script(tmp_path):
    staff = Staff(STAFF)
    op = make_op(tmp_path, staff)
    op.tick()
    op.s.set_control("vnow", 2.0 * DAY)
    OwnerScript(_judge_script(tmp_path, share=1.0), op.reg.root, staff).act(op)
    assert not any(r["confirmed"] for r in op.reg.learned_rules())
    assert op.s.q("SELECT * FROM approvals WHERE tool='confirm_rule' AND status='pending'")
    OwnerScript(_judge_script(tmp_path, share=1.0), op.reg.root, staff).act(op)       # asked again: still unsure
    assert not any(r["confirmed"] for r in op.reg.learned_rules())


# --- G32: a forgiving simulator and an open question per person ------------------------------------------------------
def _made_up_staff() -> dict:
    """A business with topics no checklist lists (made up here)."""
    stock = {"off_topic": "Not mine, sorry.", "compound": "One at a time?", "not_plain": "Shorter, please?",
             "which_limit": "Which figure?", "nothing": "Nothing special there."}
    return {"max_words": 22, "staff": [
        {"id": "s-a", "name": "A", "role": "head of trust", "topics": {"escrow": ["escrow", "holdback"],
                                                                     "audit-trail": ["audit log", "evidence log"]},
         "stock": dict(stock)},
        {"id": "s-b", "name": "B", "role": "localisation lead", "topics": {"translations": ["translation", "language"]},
         "stock": dict(stock, off_topic="Ask the trust desk.")}],
        "hidden_rules": [
            {"id": "X1", "topic": "escrow", "known_by": "s-a",
             "says": "Pilot fees sit in escrow until the team accepts the changes, and there is a release window.",
             "limit": {"names": ["release window"], "value": 10, "unit": "days",
                       "answer": "The release window is 10 days after acceptance."}},
            {"id": "X2", "topic": "audit-trail", "known_by": "s-a",
             "says": "We never delete an audit trail entry, even when a customer asks."},
            {"id": "X3", "topic": "translations", "known_by": "s-b",
             "says": "Only machine translations are free; a human review has a minimum order.",
             "limit": {"names": ["minimum order"], "value": 3, "unit": "changes",
                       "answer": "The minimum order for a human review is 3 changes."}}]}


def test_the_simulated_staff_hear_stems_topic_names_and_their_own_area(tmp_path):
    f = tmp_path / "s.yaml"
    f.write_text(yaml.safe_dump(_made_up_staff()), encoding="utf-8")
    st = Staff(f)
    assert st.ask("s-a", "Are there rules on escrows?", 1)["kind"] == "statement"               # stem
    assert st.ask("s-a", "Is there a rule on audit trail?", 1)["kind"] == "statement"           # topic name
    area = st.ask("s-a", "Is there any rule in trust a salesperson must know before promising anything?", 1)
    assert area["kind"] == "area" and "escrow" in area["text"] and "audit trail" in area["text"]
    assert st.ask("s-a", "Are there rules on escrow and on audit logs?", 1)["kind"] == "stock_compound"
    assert st.ask("s-a", "Tell me every rule you have?", 1)["kind"] == "stock_not_plain"
    assert st.ask("s-b", "Are there rules on escrow?", 1)["kind"] == "stock_off_topic"
    assert st.ask("s-a", "What is the release window?", 1)["kind"] == "number"
    assert st.ask("s-a", "Are there rules on auditing logs?", 1)["kind"] == "statement"           # -ing and plural
    assert st.ask("s-a", "Is there a rule on the release window?", 1)["kind"] == "statement"     # the rule first
    # the blind staff files and ours load unchanged (the file format did not change)
    for p in [STAFF, *sorted((ROOT / "market" / "blind").glob("staff-seed2*.yaml")),
              ROOT / "market" / "blind" / "staff-seed31.yaml"]:
        assert Staff(p).directory()


def test_an_open_question_finds_topics_the_checklist_does_not_list(tmp_path):
    f = tmp_path / "s.yaml"
    f.write_text(yaml.safe_dump(_made_up_staff()), encoding="utf-8")
    staff = Staff(f)
    op = make_op(tmp_path, staff)
    op.tick()
    rules = op.reg.learned_rules()
    got = {h["id"]: [r for r in rules if h["says"] in r["quotes"]] for h in staff.rules}
    assert all(got.values()), {k: len(v) for k, v in got.items()}
    assert got["X1"][0]["value"] == 10.0 and got["X3"][0]["value"] == 3.0
    for x in staff.log:
        assert x["kind"] not in ("stock_compound", "stock_not_plain"), x


def test_named_topics_area_and_limit_words():
    assert named_topics("From my side, ask me about lead time, scope and examiner.") == ["lead time", "scope", "examiner"]
    assert named_topics("We never sell to agencies about anything.") == []           # a rule, not a list
    assert named_topics("Nothing special there.") == []
    assert area_of("head of delivery") == "delivery" and area_of("customer success manager") == "customer success"
    assert limit_followups("There is a lead time before the next opening.", "x")[0] == "What is the lead time?"
    assert limit_followups("We only quote at or above our minimum order.", "x")[0] == "What is the minimum order?"
    assert limit_followups("The lead time is shorter now, but there still is one.", "x")[0] == "What is the lead time?"
    assert classify("That one's not mine to answer.") != "number"       # 'one' is not a quantity here
    assert classify("Ask someone else about that one.") == "stock"


def test_an_unknown_named_topic_goes_to_the_owner():
    oq = {"question": "Q {area}?", "rephrase": "R {area}?", "named_question": "N {topic}?", "named_rephrase": "M {topic}?"}
    f = {"checklist": [], "open": oq, "directory": [{"id": "s1", "name": "A", "role": "ops lead"}],
         "learned_this_cycle": [], "closed_topics": ["open:s1"],
         "answers": [{"topic": "open:s1", "person_id": "s1", "stage": "statement", "question": "Q ops?",
                      "answer": "From my side, ask me about escrow.", "at": 1.0},
                     {"topic": "named:s1:escrow", "person_id": "s1", "stage": "statement", "question": "N escrow?",
                      "answer": "Shorter, please?", "at": 1.0},
                     {"topic": "named:s1:escrow", "person_id": "s1", "stage": "statement", "question": "M escrow?",
                      "answer": "Shorter, please?", "at": 1.0}]}
    acts = plan(f)["actions"]
    assert [a["tool"] for a in acts] == ["ask_owner"] and acts[0]["args"]["topic"] == "named:s1:escrow"


def test_research_parks_a_team_a_learned_rule_excludes(tmp_path):
    op = make_op(tmp_path)
    pid = op.dir.ids()[0]
    word = max(op.dir.company(pid)["name"].split(), key=len)
    put_rule(op, "L1", [f"We never sell to {word} or to betting shops."], confirmed=True)
    op.s.add_event(f"new:{pid}", "new_prospect", {"prospect_id": pid})
    op.tick()
    assert op.s.pipe(pid)["stage"] == "unfit"


# --- F30: a long discovery cycle never hides the newest answers from the discovery agent ---------------------------
def test_a_long_answer_log_leaves_out_closed_topic_answers_then_the_oldest_never_the_newest(tmp_path):
    op = make_op(tmp_path)
    cycle = op.s.get_control("disc_cycle", 0)
    for i in range(120):                                   # far more than one cycle's budget: 120 answers
        topic = f"topic-{i % 12}"
        op.s.x("INSERT OR IGNORE INTO staff_qa(cycle,round,topic,person_id,role,stage,question,answer,at,step_id) "
               "VALUES(?,?,?,?,?,?,?,?,?,?)", cycle, i // 12, topic, f"st-{i % 5}", "ops", "first",
               f"Is there a rule on {topic}?", f"Answer number {i:03d} about {topic}, with some words to fill it out.",
               float(i) * 600, f"s{i}")
    for t in range(6):                                     # half the topics are closed
        op.s.x("INSERT OR REPLACE INTO staff_topics(cycle,topic,status,note,at) VALUES(?,?,?,?,?)", cycle,
               f"topic-{t}", "learned", "rule recorded", 1.0)
    text, manifest = op.ctx.build(op.reg.agents["discovery"], {"payload": {"cycle": cycle}})
    src = next(m for m in manifest if m.get("source") == "staff_answers")
    assert not src["cut"] and src["chars"] <= src["budget"]
    assert "Answer number 119 about topic-11" in text      # the newest answer on an open topic is always shown
    assert "Answer number 000" not in text                 # the oldest goes before any newer one
    assert "Answer number 114 about topic-6" in text       # an open topic's recent answer stays
    assert "Answer number 108 about topic-0" not in text   # a closed topic's answer goes first
    assert "older answers left out" in text and "topic topic-0 closed" in text
