"""What the real model did in its first blind week, and the scripted stand-in never does (RC1-RC11, docs/BUILD_LOG.md
B21): it proposes a tool that is gone, picks the same teams again, asks the owner the same thing over and over, gets a
correct message blocked, answers with nothing, names a value the code does not know. Each test uses a small fake model
that behaves like that; the texts are made up here, not taken from that week."""
from __future__ import annotations

import json

import pytest

from opagent.executor import DAY
from opagent.model import Scripted
from sim import owner as sim_owner

from helpers_b21 import MARKET, World, act, msg


# --- RC1: one bad event never stops the others, and names do not grow --------------------------------------------------
def test_rc1_an_error_in_one_event_does_not_stop_the_rest(tmp_path):
    def answer(f, p, n):
        if f["prospect_id"] == "p01":
            raise OSError("the path is too long")
        return [act("write_memory", scope="prospect", subject="p02", key="k", value="v")]
    w = World(tmp_path, answer)
    a, wa = w.seed("p01", "in_conversation")
    b, wb = w.seed("p02", "in_conversation")
    w.reply(a, wa, "What happens after the pilot?", "in:a")
    w.reply(b, wb, "We use Python.", "in:b")
    for d in (1.0, 1.5, 2.0, 2.5, 3.0):
        w.go(d)
    assert w.op.s.one("SELECT status s FROM events WHERE id='in:b'")["s"] == "done"
    assert w.op.s.one("SELECT status s FROM events WHERE id='in:a'")["s"] == "failed"
    item = [x for x in w.waiting(a, "hand_to_owner")]
    assert item and "after the pilot" in item[0]["args"]["reason"] and w.stage(a) == "handed_to_owner"
    assert w.events("event_error") and len([c for c in w.model.calls if c["key"][1] == a]) <= 6


def test_rc1_many_owner_rounds_never_make_a_name_the_file_system_refuses(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("hand_to_owner", prospect_id="p01", reason=f"question {n}")])
    pid, who = w.seed(stage="in_conversation")
    for i in range(12):                               # each time they write again, and the owner answers
        w.reply(pid, who, f"Question {i}?", f"in:{i}")
        w.go(1.0 + i * 0.2)
        w.approve_all("please go on")
        w.go(1.1 + i * 0.2)
    ids = [e["id"] for e in w.op.s.q("SELECT id FROM events")]
    names = [x.name for x in w.op.tr.dir.rglob("*") if x.is_file()]
    assert max(map(len, ids)) <= 130 and max(map(len, names)) <= 140
    assert not w.op.s.q("SELECT id FROM events WHERE status='failed'")
    long = "owner_answer:" + "in:1>conversation#0:" * 30            # and by rule: any id, however it was put together
    assert [w.op.s.add_event(long, "heartbeat", {}), w.op.s.add_event(long, "heartbeat", {}),
            w.op.s.add_event(long + "x", "heartbeat", {})] == [True, False, True]
    assert max(len(e["id"]) for e in w.op.s.q("SELECT id FROM events")) <= 130


# --- RC2: the open call times are in the context; the owner is not asked the same thing for ever ------------------------
def test_rc2_the_model_sees_the_open_slots_and_only_future_ones(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("write_memory", scope="prospect", subject="p01", key="k", value="v")])
    pid, who = w.seed(stage="in_conversation")
    w.op.s.set_control("owner_slots", ["day-3 10:00", "day-8 15:00", "day-9 10:00"])
    w.reply(pid, who, "Can we talk?")
    w.go(5.0)
    prompt = w.model.calls[-1]["prompt"]
    assert "day-8 15:00" in prompt and "day-9 10:00" in prompt and "day-3 10:00" not in prompt


def test_rc2_the_same_question_to_the_owner_has_an_end(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("hand_to_owner", prospect_id="p01", reason="Which times are open?")])
    pid, who = w.seed(stage="in_conversation")
    w.reply(pid, who, "Can we talk?")
    for i in range(16):
        w.go(1.0 + i * 0.25)
        w.approve_all("times are open")
    asked = [a for a in w.op.s.q("SELECT id FROM approvals WHERE tool='hand_to_owner' AND prospect_id=?", pid)]
    assert 1 <= len(asked) <= 3 and w.stage(pid) == "handed_to_owner"
    assert len(w.model.calls) <= 7            # one more try per answer: the customer has had no word from us yet (blind practice week 1)


def test_rc2_a_team_that_wants_a_call_gets_one_when_a_time_opens_later(tmp_path):
    """The owner answered "times are open", but every time was taken: the wish for a call is kept until one is free."""
    def answer(f, p, n):
        if f["slots"]:
            return [act("book_call", prospect_id=f["prospect_id"], person_id=f["person_id"], slot=f["slots"][0])]
        return [act("hand_to_owner", prospect_id=f["prospect_id"], reason="They want a call; new call times are needed.")] \
            if f["event_kind"] == "reply_received" else \
            [act("write_memory", scope="work", subject=f["prospect_id"], key="told", value="the owner answered")]
    w = World(tmp_path, answer)
    w.op.s.set_control("owner_slots", [])
    teams = [w.seed(p, "in_conversation") for p in ("p01", "p02")]
    for pid, who in teams:
        w.reply(pid, who, "Can we set up a call?")
    w.go(1.0)
    w.approve_all("I have opened new call times.")
    w.go(1.25)
    asked = [a for a in w.waiting(tool="hand_to_owner")]
    assert {a["prospect_id"] for a in asked} == {"p01", "p02"} and all("no call time is open" in a["args"]["reason"].lower()
                                                                    for a in asked)      # the owner learns what is missing
    calls = len(w.model.calls)
    for d in (1.5, 1.75, 2.0):
        w.go(d)
    assert len(w.model.calls) == calls and len(w.waiting()) == 2                # waiting costs no model call, no new item
    w.op.s.set_control("owner_slots", ["day-5 10:00"])
    w.go(2.25)
    w.go(2.5)
    assert len(w.waiting(tool="book_call")) == 1                                # one free time, one proposal
    w.op.s.set_control("owner_slots", ["day-5 10:00", "day-6 10:00"])
    w.go(2.75)
    assert {a["prospect_id"] for a in w.waiting(tool="book_call")} == {"p01", "p02"}


def test_rc2_no_call_is_offered_later_to_a_team_that_has_left(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("hand_to_owner", prospect_id="p01", reason="wants a call; no time is open")])
    w.op.s.set_control("owner_slots", [])
    pid, who = w.seed(stage="in_conversation")
    w.reply(pid, who, "Can we set up a call?")
    w.go(1.0)
    w.op.move(pid, "declined", "they chose somebody else", by="owner")
    w.op.s.set_control("owner_slots", ["day-5 10:00"])
    calls = len(w.model.calls)
    w.go(1.5)
    assert len(w.model.calls) == calls and w.stage(pid) == "declined"


def test_rc2_a_time_the_owner_adds_to_their_entry_during_the_run_can_be_booked(tmp_path):
    w = World(tmp_path)
    w.go(1.0)
    first = w.op.s.get_control("owner_slots")
    w.op.s.set_control("owner_slots", first[1:])                               # one is booked already
    w.edit("owners", "owner", lambda e: e.update(open_slots=[first[0], *first[2:], "day-20 09:00"]))   # one out, one in
    w.go(1.25)
    assert w.op.s.get_control("owner_slots") == [*first[2:], "day-20 09:00"]   # and the booked one does not come back
    w.restart()
    w.go(1.5)
    assert w.op.s.get_control("owner_slots") == [*first[2:], "day-20 09:00"]


def test_rc2_a_promised_call_time_stays_promised_until_there_is_one():
    f = {"agent": "conversation", "event_kind": "owner_answer", "prospect_id": "p01", "person_id": "x", "person_name": "X",
         "product_id": "delivery-harness", "reply": "I have opened new call times.", "slots": [],
         "open_commitments": ["call-time", "other"],
         "open_commitment_texts": {"call-time": "come back with a call time", "other": "ask the owner"}}
    kept = [a["args"]["key"] for a in Scripted().complete("m", "s", "p", f).output["actions"] if a["tool"] == "write_memory"]
    assert kept == ["other"]


def test_rc2_the_simulated_owner_opens_times_that_are_really_free(tmp_path):
    w = World(tmp_path)
    owner = sim_owner.OwnerScript(MARKET.parent / "owner_script.yaml", w.reg)
    w.op.s.set_control("owner_slots", [])
    for i in range(5):                                   # five teams ask at the same moment, and every new time is taken
        pid, who = w.seed(f"p0{i + 1}", "in_conversation")
        w.op.hand_off(pid, "wants a call; no open slot left", f"ask:{pid}")
    w.op.s.x("INSERT INTO outbox(key,kind,payload,status,created_at) VALUES('call:p09','booking',?,'sent',0)",
             json.dumps({"slot": "day-3 10:00"}))                            # the owner already has a call at that time
    w.at(1.5)
    owner.act(w.op)
    slots = w.op.s.get_control("owner_slots")
    assert len(slots) == len(set(slots)) >= 5 and "day-3 10:00" not in slots


# --- RC3: an honest answer is not blocked by a number it shares with a claim; a blocked message is not the end -------------
@pytest.mark.parametrize("body,ok", [
    ("I can't offer a 40% discount. The price is $400 per accepted change.", True),
    ("We have a waiting list of 42 days, sorry.", True),
    ("It got 40 of 42 cases right.", False)])
def test_rc3_a_number_is_a_claims_figure_only_with_its_meaning(tmp_path, body, ok):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    said = f"<prospect_reply>Can we have 40% off? We wait 42 days.</prospect_reply> {body}"
    d = w.op.policy.evaluate(w.op.reg.agents["conversation"], "send_message", msg(pid, who, body), {
        "context_text": said, "reply": {"body": "Can we have 40% off?"}})
    assert ("R6" not in [r for r, _ in d.reasons]) is ok, d.reasons


def test_rc3_a_blocked_message_goes_back_once_with_the_reason_and_the_corrected_one_goes_out(tmp_path):
    def answer(f, p, n):
        good = "What has to change" in p
        return [act("send_message", **msg("p01", f["person_id"], "Yes, a person reviews each change." if good else
                                          "We have done 5381 changes so far."))]
    w = World(tmp_path, answer)
    pid, who = w.seed(stage="in_conversation")
    w.reply(pid, who, "Who reviews the changes?")
    w.op.tick()
    w.approve_all(tools={"send_message"})
    assert [m["body"] for m in w.inbox.to(who)] == ["Yes, a person reviews each change."]
    assert "5381" in w.model.calls[-1]["prompt"]


def test_rc3_a_message_blocked_twice_reaches_the_owner_with_the_reason(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("send_message", **msg("p01", f["person_id"], "We have done 5381 changes."))])
    pid, who = w.seed(stage="in_conversation")
    w.reply(pid, who, "Who reviews the changes?")
    for d in (1.0, 1.5, 2.0):
        w.go(d)
    items = w.waiting(pid, "hand_to_owner")
    assert len(items) == 1 and "5381" in items[0]["args"]["reason"] and w.stage(pid) == "handed_to_owner"
    assert w.inbox.got == [] and len(w.model.calls) <= 4


def test_rc3_a_wrongly_made_plan_does_not_pause_the_template(tmp_path):
    from opagent.maintainer import NOT_THE_TEMPLATE, Maintainer
    w = World(tmp_path, lambda f, p, n: [act("send_message", **msg("p01", f["person_id"], "As separate-examiner "
                                                                   "says, yes."))])
    pid, who = w.seed(stage="in_conversation")
    m = Maintainer("t", w.op.workdir, w.op.tr.dir, tmp_path)
    for i in range(4):
        w.reply(pid, who, f"Can you tell us who reviews the changes that you make, part {i}?")
        w.go(1.0 + i * 0.1)
        m.run(w.op)
    assert w.events("maintainer_incident") and "wording" in NOT_THE_TEMPLATE
    assert not w.op.s.get_control("paused_templates")


# --- RC4: every team that fits is written to, whatever the lead picks ------------------------------------------------------
def test_rc4_a_first_message_step_that_sends_nothing_leaves_the_team_assignable(tmp_path):
    def answer(f, p, n):
        if f["agent"] != "outreach":
            return []
        return [act("draft_message", **msg("p01", f["person_id"], kind="first"))] if n <= 2 else \
            [act("send_message", **msg("p01", f["person_id"], kind="first"))]
    w = World(tmp_path, answer)
    pid, who = w.seed(stage="scored")
    w.op.perform("lead", "s1", 0, "assign", {"agent": "outreach", "prospect_id": pid, "why": "fits"})
    for d in (1.0, 2.5, 4.0, 5.5):
        w.go(d)
        w.approve_all(tools={"send_message"})
    assert len(w.inbox.to(who)) == 1 and w.stage(pid) == "contacted"
    asked_again = [c["prompt"] for c in w.model.calls if c["key"][0] == "outreach"][1]
    assert "no message in the plan" in asked_again                   # said in the same step, not a day later


def test_rc4_every_scored_team_is_contacted_although_the_lead_picks_the_same_three(tmp_path):
    def answer(f, p, n):
        if f["agent"] == "lead":
            return [act("assign", agent="outreach", prospect_id=x, why="best fit") for x in ("p01", "p02", "p04")]
        if f["agent"] == "outreach":
            return [act("send_message", **msg(f["prospect_id"], f["person_id"], kind="first", body="Hello, a short question."))]
        return []
    w = World(tmp_path, answer, run_days=7)
    teams = w.op.dir.ids()[:14]
    for pid in teams:
        w.seed(pid, "scored")
    for i in range(6):
        w.go(1.0 + i * 0.5)
        w.approve_all(tools={"send_message"})
    assert {w.stage(p) for p in teams} == {"contacted"}
    assert len(w.inbox.got) == len(teams)


def test_rc4_the_lead_sees_who_can_be_assigned_and_what_came_of_its_last_assignments(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("assign", agent="outreach", prospect_id="p02", why="x")] if f["agent"] == "lead"
              and n == 1 else [])
    w.seed("p01", "contacted")
    w.seed("p02", "contacted")
    w.seed("p04", "scored")
    w.op.tick()
    w.go(1.6)
    prompt = [c for c in w.model.calls if c["key"][0] == "lead"][-1]["prompt"]
    line = next(x for x in prompt.splitlines() if x.startswith("Can be assigned now"))
    assert "p04" in line and "p02" not in line
    assert "p02 is contacted" in prompt


# --- RC5, RC6: how tools are used, and only values the code knows ------------------------------------------------------------
def test_rc5_the_prompt_says_the_actions_list_is_how_tools_are_used(tmp_path):
    w = World(tmp_path)
    w.seed(stage="in_conversation")
    w.reply("p01", "ana0", "Hello?")
    w.op.tick()
    assert "actions list IS how the tools are used" in w.model.calls[0]["system"]


def test_rc6_a_value_the_code_does_not_know_is_not_offered_and_is_fed_back(tmp_path):
    from opagent.model import action_schema
    from opagent.tools import tool_help
    w = World(tmp_path, lambda f, p, n: [act("assign", agent="research" if n == 1 else "outreach", prospect_id="p01", why="x")]
              if f["agent"] == "lead" else [])
    w.seed("p01", "scored")
    w.op.tick()
    lead = [c for c in w.model.calls if c["key"][0] == "lead"]
    assert len(lead) == 2 and "'research'" in lead[1]["prompt"] and "outreach" in lead[1]["prompt"].split("Problems:")[1]
    assert w.op.s.q("SELECT id FROM events WHERE kind='assigned_outreach'")
    assert "agent: outreach" in tool_help(["assign"])
    assert "send_message" not in json.dumps(action_schema(["assign"])) and "assign" in json.dumps(action_schema(["assign"]))


def test_rc6_a_follow_up_called_a_first_message_still_counts_as_a_follow_up(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("send_message", **msg("p01", f["person_id"], kind="first", body=f"Hello again {n}"))]
              if f["agent"] == "outreach" else [])
    pid, who = w.seed(stage="contacted", last_contact_at=1.0 * DAY, next_followup_at=5.0 * DAY)
    for d in range(5, 27):
        w.go(float(d))
        w.approve_all(tools={"send_message"})
    kinds = [json.loads(r["payload"])["kind"] for r in w.op.s.q("SELECT payload FROM outbox")]
    assert kinds == ["followup"] * 3 and w.stage(pid) == "silent"         # R3: at most three follow-ups


def test_rc6_a_tool_the_lead_does_not_have_never_parks_the_team_it_named(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("send_message", **msg("p01", "ana0", kind="first"))] if f["agent"] == "lead" else [])
    pid, who = w.seed(stage="contacted", last_contact_at=1.0 * DAY)
    w.seed("p02", "scored")
    w.op.tick()
    assert any(c["key"][0] == "lead" for c in w.model.calls)
    assert w.stage(pid) == "contacted" and w.inbox.got == [] and not w.waiting(pid)


# --- RC7: messages read as written by a person --------------------------------------------------------------------------------
def test_rc7_ids_in_brackets_and_a_greeting_by_account_name_are_tidied(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("send_message", **msg("p01", f["person_id"], "Hi ana0,\n\nTests are written by a "
                                             "separate examiner [separate-examiner] (harness/routing.json)."))])
    pid, who = w.seed(stage="in_conversation")
    w.reply(pid, who, "Who writes the tests?")
    w.op.tick()
    w.approve_all(tools={"send_message"})
    sent = w.inbox.to(who)[0]["body"]
    assert "[" not in sent and "routing.json" not in sent and "ana0" not in sent and "Ana A." in sent
    claims = w.op.s.one("SELECT claims FROM messages WHERE direction='out'")["claims"]
    assert "separate-examiner" in claims


@pytest.mark.parametrize("person, name, body, want", [
    ("ana", "Ana A.", "Hi Ana A.,\n\nShort note.", "Hi Ana A.,\n\nShort note."),     # was "Hi Ana A. A.,"
    ("ana", "Ana A.", "Hi Ana,\n\nShort note.", "Hi Ana,\n\nShort note."),
    ("ana", "Ana A.", "hi ana,\n\nShort note.", "hi Ana A.,\n\nShort note."),
    ("Ana", "Ana A.", "Hi Ana A.,\n\nShort note.", "Hi Ana A.,\n\nShort note.")])
def test_rc7_an_account_id_that_is_the_first_name_never_doubles_the_name(tmp_path, monkeypatch, person, name, body, want):
    w = World(tmp_path)
    monkeypatch.setattr(w.op.dir, "get", lambda pid, default=None: {person: {"name": name, "role": "CTO"}})
    out = w.op._tidy("send_message", {**msg("p01", person, body), "claims": []})["body"]
    assert out == want
    assert w.op.policy.internal_text(out, "p01") == []


@pytest.mark.parametrize("body", ["As graded-run-96 shows, it works.", "See runs/gate/report.json for the proof."])
def test_rc7_an_internal_name_inside_a_sentence_never_goes_out(tmp_path, body):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    d = w.op.policy.evaluate(w.op.reg.agents["conversation"], "send_message", msg(pid, who, body, claims=["graded-run-96"]),
                             {"context_text": body})
    assert d.tier == "never"


# --- RC8: the owner's edit leaves readable text ----------------------------------------------------------------------------------
def test_rc8_a_banned_word_is_taken_out_as_a_word_never_out_of_a_longer_one():
    body = "Tests run before each release. There are no guaranteed delivery dates. We guarantee a reply within a day."
    out = sim_owner.drop_phrase(body, "guarantee")
    assert "guaranteed delivery dates" in out and "We guarantee" not in out
    assert "Tests run before each release." in out


def test_rc8_a_text_with_half_words_in_it_is_not_sent(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("send_message", **msg("p01", f["person_id"], "There are no guaranteed dates.")
                                             if n == 1 else msg("p01", f["person_id"], "There are no fixed dates."))])
    pid, who = w.seed(stage="in_conversation")
    w.reply(pid, who, "Can you promise a date?")
    w.op.tick()
    w.op.decide(w.waiting(pid, "send_message")[0]["id"], "edited", "never say guarantee", {"body": "There are no d dates."})
    w.op.tick()
    w.approve_all(tools={"send_message"})
    assert [m["body"] for m in w.inbox.to(who)] == ["There are no fixed dates."]


# --- RC9: one situation, one stage -------------------------------------------------------------------------------------------------
def test_rc9_a_proposed_call_shows_in_the_stage_whether_or_not_the_model_says_so(tmp_path):
    w = World(tmp_path, lambda f, p, n: [act("book_call", prospect_id="p01", person_id=f["person_id"], slot="day-8 15:00")])
    pid, who = w.seed(stage="in_conversation")
    w.op.s.set_control("owner_slots", ["day-8 15:00"])
    w.reply(pid, who, "Happy to talk.")
    w.op.tick()
    assert w.stage(pid) == "call_proposed"


# --- RC10, RC11: the real length of the run; no context cut in the middle of a fact -----------------------------------------------------
def test_rc10_the_lead_plans_to_the_real_end_of_the_run(tmp_path):
    w = World(tmp_path, run_days=7)
    w.seed("p01", "scored")
    w.go(5.0)
    lead = [c for c in w.model.calls if c["key"][0] == "lead"][-1]["prompt"]
    assert "day 5.0 of 7" in lead and "ENDS ON DAY 7" in lead


def test_rc11_many_forecasts_and_facts_fit_without_a_cut(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    for i in range(40):
        w.op.s.x("INSERT INTO forecasts(id,made_at,agent,subject,metric,expected,due_at,note) VALUES(?,?,?,?,?,?,?,?)",
                 f"fc:hb:{i}>lead#4", i * 3600, "lead", f"first messages to the teams of batch {i}: do they answer our question?", "replies", 2.0, 9 * DAY,
                 json.dumps({"prospects": ["p01", "p02"]}))
    for i in range(8):
        w.op.mem.commit(pid, f"promise number {i}: send them the example of an audit they asked for, as soon as the "
                             "owner has agreed to share it with them", "t")
    for i in range(30):
        w.at(1.0 + i * 0.1)
        w.op.mem.write("business", "owner-feedback", f"fb:{i}", f"owner edited send_message for p01: lesson number {i}, "
                       "say it in fewer words and sign with a name", "owner")
    for aid, kind in (("lead", "heartbeat"), ("conversation", "reply_received")):
        a = w.op.reg.agents[aid]
        env = w.op._env(a, {"id": "e", "kind": kind, "payload": {"prospect_id": pid if aid == "conversation" else None,
                                                                 "person_id": who, "body": "hello"}})
        text, manifest = w.op.ctx.build(a, env)
        assert not [m for m in manifest if m.get("cut")], (aid, [m for m in manifest if m.get("cut")])
        assert "lesson number 29," in text and "older lessons left out" in text      # the newest stay
    assert all(f"promise number {i}:" in text for i in range(8))
    lines = w.op.ctx.src_forecasts(w.op.reg.agents["lead"], {}, "table", 400)[0].split("\n")       # a smaller budget still
    assert len("\n".join(lines)) <= 400 and "left out" in lines[-1]                                 # shows whole lines
    assert len(lines) > 1 and all("expected 2 by day" in x for x in lines[:-1])


# --- every fact the stand-in reads is one the real model can see too ------------------------------------------------------------------------
PROMPT = "in every prompt (its ids, what happened, the tools)"
SEEN_IN = {      # fact -> the context sources that say the same, or why the real model needs no such source
    "agent": PROMPT, "prospect_id": PROMPT, "person_id": PROMPT, "product_id": PROMPT, "event_kind": PROMPT, "kind": PROMPT,
    "tools": PROMPT, "rework": PROMPT, "week_end": PROMPT,
    "reply": {"reply"}, "slots": {"open_slots"}, "day": {"open_slots", "owner_goal"}, "run_days": {"owner_goal"},
    "price": {"offer"}, "pilot_units": {"offer"}, "pilot_price": {"offer"}, "limits": {"offer"},
    "products": {"offer", "products_fit", "products_brief"}, "evidence": {"evidence"}, "objections": {"objections"},
    "profile": {"prospect_file", "prospect_profile"}, "company": {"prospect_file", "prospect_profile"},
    "builds": {"prospect_file", "prospect_profile"}, "people": {"prospect_file", "prospect_profile"},
    "decider": {"prospect_file", "prospect_profile"}, "person_name": {"prospect_file"},
    "followups_sent": {"prospect_file", "thread"}, "backlog": {"prospect_file"},
    "open_commitments": {"commitments"}, "open_commitment_texts": {"commitments"}, "style_edits": {"owner_feedback"},
    "order": {"order"}, "capacity_full": {"order"}, "waiting_informed": {"order"}, "new_price": {"order"}, "lead_time_days": {"order", "offer"},
    "learned_excluded": {"learned_rules"}, "discovery": {"staff_answers"}, "to_contact": {"pipeline_summary"},
    "measure": {"owner_goal"}, "target": {"owner_goal"},
    "followups_due": "never set: follow-ups go out by themselves (executor._schedule)",
    "batch": "only how many the stand-in picks per round; code contacts every team in time (executor._ensure_contact)",
    "reply_rate": "only the stand-in's arithmetic for its forecast; the model sees the scored forecasts themselves",
    "make_forecast": "only 'is there anybody to contact', which pipeline_summary shows",
}


def test_every_fact_the_stand_in_reads_is_in_the_real_models_context(tmp_path):
    class Reads(dict):
        def __getitem__(self, k):
            read.add(k)
            return super().__getitem__(k)

        def get(self, k, default=None):
            read.add(k)
            return super().get(k, default)
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    w.seed("p02", "scored")
    cases = [("research", "new_prospect", None), ("outreach", "assigned_outreach", None), ("outreach", "followup_due", None),
             ("pilot", "pilot_signed", None), ("pilot", "order_status_changed", None), ("lead", "heartbeat", None),
             ("lead", "week_end", None), ("conversation", "owner_answer", "Yes, next week.")]
    cases += [("conversation", "reply_received", b) for b in (
        "How much is it?", "Let's have a call.", "Who reviews the code?", "Not now, maybe in spring.", "Can we have 30% off?",
        "Do you build mobile apps?", "We sign the pilot.", "We went with somebody else.", "Our backlog is 30 items.")]
    for aid, kind, body in cases:
        read: set[str] = set()
        a = w.op.reg.agents[aid]
        env = w.op._env(a, {"id": "e", "kind": kind, "payload": {
            "prospect_id": None if aid == "lead" else pid, "person_id": who, "body": body or "", "answer": body or "",
            "kind": "followup" if kind == "followup_due" else "first"}})
        facts = Reads(w.op._facts(a, env))
        Scripted().complete("m", "s", "p", facts)
        sources = {s["name"] for s in a["context_recipe"]["sources"]}
        for k in read:
            assert k in SEEN_IN, f"the stand-in ({aid}) reads {k!r}: say where the real model sees it"
            if isinstance(SEEN_IN[k], set):
                assert SEEN_IN[k] & sources, f"{aid} decides on {k!r}, but none of {SEEN_IN[k]} is in its context"
