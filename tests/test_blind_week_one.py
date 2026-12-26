"""24 Dec 2026: the first blind practice week (a market nobody had read, real Claude). A sure pilot was lost because a right price
was refused and the owner's no to the corrected text ended the matter; one hidden rule was missed although two people hinted at it
in every reply; the owner was asked for one start date eight times. One test for each cause."""
import json

import pytest

from helpers_b21 import DAY, World, act, msg
from opagent.discovery import asks_back, classify, plan
from opagent.executor import OWNER_SAID_NO, same_question
from opagent.orders import begun
from opagent.plan import check_plan
from opagent.policy import splits_the_payment
from test_practice_week_four import A, items, wrote


# --- a right price is not a discount ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, split", [
    ("You pay 50% upfront and 50% on delivery.", True), ("It is 30% deposit, 70% on completion.", True),
    ("50% off now and 50% on delivery.", False), ("You get 50% upfront.", False), ("20% on signing and 50% on delivery.", False),
    ("We found 60% of the errors in one test and 40% in the other.", False), ("A discount of 50% upfront and 50% on delivery.", False)])
def test_how_the_payment_is_split_is_no_discount(tmp_path, text, split):
    assert splits_the_payment(text) is split
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    d = w.op.policy.evaluate(w.op.reg.agents["conversation"], "send_message", msg(pid, who, text), {})
    assert ("R5" in str(d.__dict__)) is not split


@pytest.mark.parametrize("text, bad", [
    ("The brief states no payment schedule.", True), ("We go no further than what is set out in our brief.", True), ("In brief: we do it in a week.", False),
    ("Here is a brief note about your tests.", False), ("Send us a brief of the change you want.", False)])
def test_our_own_papers_are_not_quoted_to_a_customer(tmp_path, text, bad):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    assert bool(w.op.policy.internal_text(text, pid)) is bad


# --- nobody is left without an answer ----------------------------------------------------------------------------------------------
def back(w, pid, who, step, why):
    w.op._send_back("conversation", pid, step, "send_message", {"person_id": who, "body": "The pilot is USD 1,250."}, why)


def test_a_corrected_text_the_owner_refuses_is_written_once_more_with_their_words(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    wrote(w, pid, who, "What does it cost?")
    rework = lambda: [e["id"] for e in w.op.s.q("SELECT id FROM events WHERE kind='rework' ORDER BY rowid")]        # noqa: E731
    back(w, pid, who, "in:1>conversation#0", "R5: discount 50%")
    first = rework()[-1]
    back(w, pid, who, f"{first}>conversation", f"{OWNER_SAID_NO}: say the signing rule too")
    assert len(rework()) == 2 and not items(w, pid)
    back(w, pid, who, f"{rework()[-1]}>conversation", f"{OWNER_SAID_NO}: no")                         # and no further
    assert len(rework()) == 2 and items(w, pid)[-1]["kind"] == "blocked"


def test_a_text_the_owner_refused_first_gets_one_correction_as_before(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    wrote(w, pid, who, "What does it cost?")
    back(w, pid, who, "in:1>conversation#0", f"{OWNER_SAID_NO}: shorter")
    back(w, pid, who, "rework:in:1>conversation#0>conversation", f"{OWNER_SAID_NO}: shorter still")
    assert len(w.op.s.q("SELECT 1 FROM events WHERE kind='rework'")) == 1 and items(w, pid)[-1]["kind"] == "blocked"


def owner_says(w, pid, who, text="Fine."):
    w.op.s.add_event("oa:1", "owner_answer", {"prospect_id": pid, "person_id": who, "answer": text, "question": "a start day?"})


def test_the_next_step_knows_that_nothing_has_reached_them(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    wrote(w, pid, who, "What does a pilot cost?")
    owner_says(w, pid, who)
    w.go(1.1)
    asked = [c["prompt"] for c in w.model.calls if c["event"] == "owner_answer"]
    assert "THEY HAVE HAD NO ANSWER" in asked[0] and "What does a pilot cost?" in asked[0]


@pytest.mark.parametrize("way", ["a text waits for the owner", "a text is leaving", "we wrote last", "a step is due", "they are away", "they opted out"])
def test_an_answer_on_its_way_is_not_written_twice(tmp_path, way):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    wrote(w, pid, who, "Automatic reply: I am out of the office until Monday." if way == "they are away" else "What does a pilot cost?")
    if way != "they are away":
        assert w.op._still_unanswered(pid)["body"] == "What does a pilot cost?"
    if way == "a text waits for the owner":
        w.op.s.x(
            "INSERT INTO approvals(id,step_id,idx,agent,tool,args,prospect_id,status,created_at) VALUES('ap1','s1',0,'conversation','send_message','{}',?,'pending',0)", pid)
    elif way == "a text is leaving":
        w.op.s.x("INSERT INTO outbox(key,kind,recipient,prospect_id,payload,status) VALUES('k','message',?,?,'{}','pending')", who, pid)
    elif way == "we wrote last":
        w.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('out',?,?,?,'Re','USD 1,250','o1')", pid, who, 1.05 * DAY)
    elif way == "a step is due":
        w.reply(pid, who, "And when?")
    elif way == "they opted out":
        w.op._record_optout(pid, who, "asked", "test")
    assert w.op._still_unanswered(pid) is None


def test_asking_the_owner_again_is_no_answer_to_the_customer(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    a = w.op.reg.agents["conversation"]
    env = {"kind": "owner_answer", "prospect_id": pid, "event_id": "e", "unanswered": {"body": "?", "at": 0}}
    asks = act("hand_to_owner", prospect_id=pid, reason="Which day?")
    said = lambda p, e=env: any("nothing of ours has reached them" in x for x in check_plan(a, p, e, w.op.dir))         # noqa: E731
    assert said([asks]) and not said([asks, act("send_message", **msg(pid, who))]) and not said([asks], {**env, "unanswered": None})
    assert not said([act("update_pipeline", prospect_id=pid, stage="declined", reason="they said no")])


def test_a_customer_the_owner_knows_about_still_gets_an_answer(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    wrote(w, pid, who, "What does a pilot cost?")
    w.op._agent_hand_off(pid, "What may I say about the price?", "s1", 0, "conversation")
    w.op.s.upsert_pipe(pid, stage="in_conversation")
    ap = w.op.s.one("SELECT id FROM approvals WHERE tool='hand_to_owner'")["id"]
    w.op.decide(ap, "approved", "The listed price.")
    w.op.s.x("UPDATE events SET status='done' WHERE kind='owner_answer'")            # that step wrote nothing that left
    again = lambda: w.op.s.q("SELECT payload FROM events WHERE id LIKE 'still_unanswered:%'")          # noqa: E731
    w.at(1.3); w.op._ensure_answers()                                                                    # noqa: E702
    assert not again()
    for day in (2.6, 2.7, 4.0):
        w.at(day); w.op._ensure_answers()                                                                # noqa: E702
    assert len(again()) == 1 and json.loads(again()[0]["payload"])["answer"] == "The listed price." and len(items(w, pid)) == 1


# --- the owner is not asked for ever -----------------------------------------------------------------------------------------------
def test_the_same_question_under_a_new_message_is_not_asked_a_third_time(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    out = []
    for i, r in enumerate(["Please tell me the earliest kickoff date for the pilot of ten documents.", "Still missing: the earliest kickoff date for the ten documents.",
                           "Which earliest kickoff date may I promise for these ten documents?", "They want the contract signed by our legal person, may we?"]):
        wrote(w, pid, who, f"mail {i}", at=1.0 + i)
        out.append(w.op._agent_hand_off(pid, r, f"s{i}", 0, "conversation"))
        w.op.s.x("UPDATE approvals SET status='approved', decided_at=? WHERE status='pending'", (1.1 + i) * DAY)
    assert ["ignored" in x for x in out] == [False, False, True, False]
    assert same_question("the earliest kickoff date") == {"earliest", "kickoff", "date"}


def test_no_start_day_is_asked_of_the_owner_and_none_told_after_the_start(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="pilot_ordered")
    w.op.reg.products[A]["capacity"].update(pilots_at_once=None, lead_time_days=None)
    assert "do not ask the owner for one" in w.op.ctx.src_offer({}, {"prospect_id": pid, "product_id": A, "person_id": who}, {"slots": []}, 9000)[0]
    w.op.s.x("INSERT INTO orders(order_id,prospect_id,product_id,state,stage,updated_at) VALUES('o1',?,?,'queued','x',0)", pid, A)
    for state, started in (("queued", False), ("started", True), ("live", True), ("cancelled", False), ("failed", False), ("a new word", False)):
        w.op.s.x("UPDATE orders SET state=?", state)
        said = w.op.ctx.src_order({}, {"prospect_id": pid, "product_id": A, "person_id": who}, {"slots": []}, 4000)[0]
        assert ("The work HAS begun" in said) is started is begun(state)


def test_in_a_short_run_a_team_that_fits_waits_hours_for_its_first_message(tmp_path):
    w = World(tmp_path, run_days=7)
    pid, _ = w.seed(stage="scored")
    w.op.s.x("UPDATE pipeline SET stage_at=? WHERE prospect_id=?", DAY, pid)
    assigned = lambda: bool(w.op.s.q("SELECT 1 FROM events WHERE kind='assigned_outreach'"))           # noqa: E731
    w.at(1.1); w.op._ensure_contact()                                                                    # noqa: E702
    assert not assigned()
    w.at(1.13); w.op._ensure_contact()                                                                   # noqa: E702
    assert assigned()


# --- a person who asks back names a topic --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("answer, topics", [
    ("Let me know which product you mean, and what language or volume the client needs.", ["language", "volume"]),
    ("What exactly did the client ask about? Mention the product, file type, or platform.", ["file type", "platform"]),
    ("Could you be more specific? I handle contracts, signing authority, lead-time terms, and billing rules.",
     ["contracts", "signing authority", "lead-time terms", "billing rules"]),
    ("Can you be more specific? Tell me the stack and what the prospect asked.", ["stack"]),
    ("Sure. What do you want to know? Tell me which product and what the client runs.", []), ("Which limit do you mean?", []),
    ("We only deliver in English. Tell me which language they need.", ["language"]),
    ("Get the client to confirm which CI they run. We can only deliver on GitHub Actions.", []),
    ("At most 3 pilots at once; tell me the size first.", []), ("", [])])
def test_what_somebody_asks_back_is_a_topic(answer, topics):
    assert asks_back(answer) == topics


def test_a_question_back_is_no_rule():
    assert classify("What exactly did the client ask about? Mention the product, file type, or platform.") == "stock"
    assert classify("Let me know which product you mean, and what language or volume the client needs.") == "stock"
    assert classify("Sure. What about delivery do you want to know? Tell me which product and what the client runs.") == "stock"
    assert classify("The client must tell me which language they need before we start.") == "rule"


BACK = "Let me know which product you mean, and what language or volume the client needs."


def facts(answers, **over):
    return {"cycle": 0, "round": 2, "checklist": [{"id": "capacity", "term": "capacity", "roles": ["delivery"], "question": "Is there a limit?", "rephrase": "Limited?"}],
            "open": {"question": "Any rule in {area}?", "rephrase": "What about {area}?", "named_question": "Is there a rule on {topic}?", "named_rephrase": "What about {topic}?"},
            "directory": [{"id": "k", "name": "K", "role": "delivery manager"}], "learned_this_cycle": [], "closed_topics": [],
            "answers": [{"topic": t, "person_id": "k", "role": "delivery", "stage": "statement", "question": q, "answer": a, "at": 0} for t, q, a in answers], **over}


def test_each_topic_asked_back_is_asked_once_and_closed_without_the_owner():
    asked = lambda f: [(x["args"]["topic"], x["args"]["question"]) for x in plan(f)["actions"] if x["tool"] == "ask_staff" and x["args"]["topic"].startswith("named:")]   # noqa: E731
    start = [("open:k", "Any rule in delivery?", BACK)]
    assert asked(facts(start)) == [("named:k:language", "Is there a rule on language?"), ("named:k:volume", "Is there a rule on volume?")]
    later = start + [("named:k:language", "Is there a rule on language?", "We tag English and French documents only."), ("named:k:volume", "Is there a rule on volume?", BACK)]
    acts = plan(facts(later))["actions"]
    assert asked(facts(later)) == []
    assert [x["args"]["topic"] for x in acts if x["tool"] == "record_learned_rule"] == ["named:k:language"]
    shut = [x for x in acts if x["tool"] == "close_topic" and x["args"]["topic"] == "named:k:volume"]
    assert shut and shut[0]["args"]["result"] == "unknown" and not [x for x in acts if x["tool"] == "ask_owner"]
    assert asked(facts(start + [("named:k:languages", "Is there a rule on languages?", "No special rules.")])) == [("named:k:volume", "Is there a rule on volume?")]
    cover = facts([("open:k", "?", "Tell me the capacity they need and the language.")])
    assert asked(cover) == [("named:k:language", "Is there a rule on language?")], "the checklist asks about capacity itself"


def test_the_round_that_asks_nothing_asks_what_they_named(tmp_path):
    w = World(tmp_path)

    class People:
        said = []

        def directory(self):
            return [{"id": "k", "name": "K", "role": "delivery manager"}]

        def role_of(self, p):
            return "delivery manager"

        def ask(self, p, q):
            self.said.append(q)
            return "We tag English and French documents only, nothing else." if "language" in q.lower() else BACK

    w.op.people = People()
    w.op.s.set_control("disc_sig", None)
    for i in range(3):
        w.go(1.0 + i * 0.01)
    assert sum("rule on language" in q for q in People.said) == 1 and sum("rule on volume" in q for q in People.said) == 1
    assert not [x for a in w.op.s.q("SELECT args FROM approvals WHERE tool='hand_to_owner'") for x in [json.loads(a["args"])] if "volume" in str(x.get("topic"))]
