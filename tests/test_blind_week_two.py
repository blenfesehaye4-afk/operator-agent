"""24 Dec 2026: the second blind practice week (another market nobody had read, real Claude). Three pilots the owner had approved were
never ordered, because a small question to the owner had taken the signature off the record; a colleague a customer named was
never written to, and the customer was told that they had been; the owner was asked the same five questions again."""
import json

import pytest

from helpers_b21 import DAY, World, act, msg
from opagent.discovery import asks_back, named_topics
from opagent.ownerwords import changes_order, holds_back, own_words
from test_practice_week_four import A, items, wrote


def signs(w, pid, who, body="Let's go ahead with the pilot at that price. I can sign myself.", at=1.0):
    wrote(w, pid, who, "What does it cost?", at=at - 0.5)
    w.op.s.x("INSERT INTO outbox(key,kind,recipient,prospect_id,payload,status,sent_at) VALUES(?,'message',?,?,?,'sent',?)", f"q{at}", who, pid,
             json.dumps({"tool": "quote_price", "product_id": A, "body": "USD"}), (at - 0.2) * DAY)
    wrote(w, pid, who, body, at=at)
    return w.op._apply("conversation", f"s{at}", 0, "update_pipeline", {"prospect_id": pid, "stage": "pilot_signed", "product_id": A, "reason": "yes"}, None)


def order(w, pid, who):
    return w.op.policy.evaluate(w.op.reg.agents["pilot"], "order_pilot", {"prospect_id": pid, "product_id": A, "decider_person_id": who,
                                                                          "request_text": "three changes"}, {}).tier


# --- a signature is not lost ------------------------------------------------------------------------------------------------------
GOES_ON = ["Great, send over the NDA and the kickoff checklist when ready.", "Please write to me when that changes and tell me what happens next.",
           "Please write to me as soon as the owner gives a yes or no on change management and data retention.", "I'll wait for your update.",
           "Understood that the order is not yet placed. I can approve this myself.", "Thanks! Our team can't wait to start.",
           "All good.\n\nOn Mon, 18 Jan 2027 at 10:00, Ana wrote:\n> please wait, do not order yet"]
HOLDS = ["Wait, my cofounder has questions first.", "Please hold off until Thursday.", "We changed our minds, sorry.", "I need to check with legal before you order.",
         "Not yet, please.", "Could we postpone the start?", "Let me think about it once more.", "Actually, please don't order it.", "I am not sure any more."]


@pytest.mark.parametrize("text, doubt", [(t, False) for t in GOES_ON] + [(t, True) for t in HOLDS])
def test_a_question_after_a_signature_leaves_it_and_a_doubt_does_not(tmp_path, text, doubt):
    assert holds_back(text) is doubt
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    signs(w, pid, who)
    assert w.stage(pid) == "pilot_signed" and order(w, pid, who) == "wait_for_owner"
    wrote(w, pid, who, text, at=1.2)
    w.op._agent_hand_off(pid, "They ask for something: what shall we say?", "s9", 0, "conversation")
    assert w.stage(pid) == ("handed_to_owner" if doubt else "pilot_signed") and len(items(w, pid)) == 1
    assert order(w, pid, who) == ("never" if doubt else "wait_for_owner")
    w.op.decide(w.op.s.one("SELECT id FROM approvals WHERE tool='hand_to_owner'")["id"], "approved", "Go ahead.")     # and after the answer
    assert order(w, pid, who) == ("never" if doubt else "wait_for_owner")


def test_the_agents_own_word_for_a_doubt_counts_and_a_new_yes_ends_it(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    signs(w, pid, who)
    wrote(w, pid, who, "Our board meets on Thursday, let us see what they say.", at=1.2)
    w.op._apply("conversation", "s2", 0, "update_pipeline", {"prospect_id": pid, "stage": "handed_to_owner", "reason": "the board decides"}, None)
    assert w.stage(pid) == "handed_to_owner" and order(w, pid, who) == "never"
    w.op.decide(w.op.s.one("SELECT id FROM approvals WHERE tool='hand_to_owner'")["id"], "approved", "Fine, let them.")
    assert order(w, pid, who) == "never"
    signs(w, pid, who, "The board said yes. Please order the pilot.", at=2.0)
    assert w.stage(pid) == "pilot_signed" and order(w, pid, who) == "wait_for_owner"


def test_an_order_the_owner_approves_is_placed_although_a_question_was_open(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    signs(w, pid, who)
    w.op.s.upsert_pipe(pid, stage="handed_to_owner")                       # as an older record could still say
    assert order(w, pid, who) == "wait_for_owner"
    w.op.s.x("UPDATE pipeline SET stage='declined'")
    assert order(w, pid, who) == "never"
    w.op.s.x("UPDATE pipeline SET stage='in_conversation'")
    w.op.s.x("DELETE FROM events WHERE kind='pilot_signed'")
    assert order(w, pid, who) == "never", "nobody signed"


def test_asking_the_owner_too_often_does_not_take_a_signature_away(tmp_path):
    w = World(tmp_path)
    pid, who = w.seed(stage="in_conversation")
    signs(w, pid, who)
    for i in range(5):
        w.op._agent_hand_off(pid, "May the papers go out?", f"h{i}", 0, "conversation")
        w.op.s.x("UPDATE approvals SET status='approved', decided_at=? WHERE status='pending'", (1.1 + i / 10) * DAY)
    assert w.stage(pid) == "pilot_signed" and len(items(w, pid)) == 3


@pytest.mark.parametrize("text, changes", [("We also need change management covered.", False), ("Tell me when that changes.", False), ("I hold $4,000 this quarter.", False),
                                           ("Can we change the scope?", True), ("Please hold the order.", True), ("Not yet, please.", True)])
def test_a_word_of_their_trade_is_no_change_to_the_order(text, changes):
    assert changes_order(text) is changes
    assert own_words("Yes.\n> no, wait\nThanks") == "Yes.\nThanks"


# --- a colleague somebody names -----------------------------------------------------------------------------------------------------
def two(w):
    pid = next(p for p in w.op.dir.ids() if len(w.op.dir.get(p)) > 1)
    a, b = list(w.op.dir.get(pid))[:2]
    w.seed(pid, stage="in_conversation", person=a)
    return pid, a, b


def test_a_named_colleague_is_written_to_on_the_same_day(tmp_path):
    w = World(tmp_path)
    pid, a, b = two(w)
    w.op.s.upsert_pipe(pid, last_contact_at=0.9 * DAY)                     # we wrote to the first one hours ago
    wrote(w, pid, a, "Please write to my colleague, who decides.")
    agent = w.op.reg.agents["conversation"]
    env = {"kind": "reply_received", "prospect_id": pid, "event_id": "e1", "reply": {"person_id": a}, "context_text": ""}
    out = w.op.execute(agent, "e1>conversation", 0, act("send_message", **msg(pid, b, kind="first")), env)
    assert out["status"] == "waiting"
    asked = json.loads(w.op.s.one("SELECT args FROM approvals WHERE tool='send_message'")["args"])
    assert asked["kind"] == "reply" and asked["person_id"] == b
    w.approve_all(tools={"send_message"})
    assert [m["person_id"] for m in w.inbox.got] == [b]


def test_a_cold_message_stays_a_cold_message(tmp_path):
    w = World(tmp_path)
    pid, a, b = two(w)
    w.op.s.upsert_pipe(pid, last_contact_at=0.9 * DAY, stage="contacted")
    assert not w.op.policy.in_dialogue(pid, b) and not w.op.policy.in_dialogue(pid, a)
    wrote(w, pid, a, "Automatic reply: I am out of the office until Monday.")
    assert not w.op.policy.in_dialogue(pid, b)
    out = w.op.execute(w.op.reg.agents["outreach"], "f>outreach", 0, act("send_message", **msg(pid, b, kind="first")),
                       {"kind": "assigned_outreach", "prospect_id": pid, "event_id": "f", "context_text": ""})
    assert out["status"] == "blocked" and any(r[0] == "R3" for r in out["reasons"])
    wrote(w, pid, a, "I am back. What is this about?", at=1.1)
    assert w.op.policy.in_dialogue(pid, a) and w.op.policy.in_dialogue(pid, b)
    w.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('out',?,?,?,'Re','hello','o1')", pid, b, 1.2 * DAY)
    assert not w.op.policy.in_dialogue(pid, b), "they have our message and have not answered: no second one"


def test_we_never_say_that_we_wrote_to_somebody_we_did_not_reach(tmp_path):
    w = World(tmp_path)
    pid, a, b = two(w)
    name = w.op.dir.get(pid)[b]["name"]
    first = name.split()[0]
    never = lambda text: any("have written to" in x[1] for x in w.op.policy.evaluate(                                   # noqa: E731
        w.op.reg.agents["conversation"], "send_message", msg(pid, a, text), {}).reasons if x[0] == "truth")
    for text in (f"I have now written to {name} and said you sent me.", f"I wrote to {first} on Wednesday.", f"I've just emailed {first}.", f"We sent a note to {first}."):
        assert never(text), text
    for text in (f"I am writing to {name} now.", f"Has {first} written to you?", f"I will write to {first}.", "I wrote to you on Monday."):
        assert not never(text), text
    w.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('out',?,?,?,'Hi','hello','o1')", pid, b, DAY)
    assert not never(f"I have now written to {name}.")


def test_an_answer_blocked_by_the_pacing_rule_comes_back_to_its_agent(tmp_path):
    w = World(tmp_path)
    pid, a, b = two(w)
    w.op.s.upsert_pipe(pid, last_contact_at=0.9 * DAY)
    w.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('out',?,?,?,'Hi','hello','o1')", pid, b, 0.9 * DAY)
    w.model.answer = lambda f, p, n: [act("send_message", **msg(pid, b, kind="first")), act("write_memory", scope="prospect", subject=pid, key="k", value="v")] if n == 1 else []
    w.reply(pid, a, "Please ask my colleague again.")
    w.go(1.05)
    assert [e["kind"] for e in w.op.s.q("SELECT kind FROM events WHERE id LIKE 'rework:%'")] == ["rework"]


# --- the same question to the owner and to their people ------------------------------------------------------------------------------
class People:
    def __init__(self, answer):
        self.said, self.answer = [], answer

    def directory(self):
        return [{"id": "k", "name": "K", "role": "delivery manager"}]

    def role_of(self, p):
        return "delivery manager"

    def ask(self, p, q):
        self.said.append(q)
        return self.answer


def asks_owner(w, topic, n):
    return w.op.execute(w.op.reg.agents["discovery"], f"disc:0:{n}>discovery", 0, act("ask_owner", question=f"Is there a rule on {topic}?", topic=topic),
                        {"event_id": f"disc:0:{n}"})


def test_the_owner_is_asked_about_a_topic_once_in_a_run(tmp_path):
    w = World(tmp_path)
    w.op.people = People("x")
    count = lambda: w.op.s.one("SELECT COUNT(*) n FROM approvals WHERE tool='hand_to_owner'")["n"]                      # noqa: E731
    asks_owner(w, "refunds", 1)
    w.approve_all("Fine, go ahead.")
    w.op.s.set_control("disc_cycle", 1)
    asks_owner(w, "refunds", 2)
    assert count() == 1 and w.op.s.one("SELECT status FROM staff_topics WHERE cycle=1 AND topic='refunds'")["status"] == "unknown"
    asks_owner(w, "approvals", 3)
    assert count() == 2


def test_what_somebody_only_asked_back_is_no_question_for_the_owner(tmp_path):
    w = World(tmp_path)
    for i, a in enumerate(["Which product and start timeline is the prospect asking about?", "From my side, ask me about lead time and scope."]):
        w.op.s.x("INSERT INTO staff_qa(cycle,round,topic,person_id,role,stage,question,answer,at,step_id) VALUES(0,1,?,'k','r','statement','q',?,0,?)", f"t{i}", a, f"s{i}")
    assert [w.op._no_owner_question(t) for t in ("named:k:start-timeline", "named:k:product", "named:k:lead-time", "named:k:other", "refunds")] == \
        [True, True, False, False, False]


def test_a_topic_nobody_knew_is_not_asked_of_them_again(tmp_path):
    w = World(tmp_path)
    w.op.people = People("We never do that without a written order from the customer.")
    from opagent.executor import NOBODY_KNEW
    w.op.s.x("INSERT INTO staff_topics(cycle,topic,status,note,at) VALUES(1,'refunds','unknown',?,0),(1,'data','unknown','two stock replies',0)", NOBODY_KNEW)
    ask = lambda t: w.op._ask_staff("disc:1:1>discovery", {"person_id": "k", "topic": t, "question": f"Rules on {t}?"})   # noqa: E731
    assert "ignored" in ask("refunds") and "answer" in ask("data") and w.op.people.said == ["Rules on data?"]


@pytest.mark.parametrize("answer, topics", [
    ("Ask me about a specific standard, exclusion, or product scope and I'll check.", ["specific standard", "exclusion", "product scope"]),
    ("Tell me whether you're asking about quoting rules, discounts, or billing terms.", ["quoting rules", "discounts", "billing terms"]),
    ("Which country or entity type are you asking about? Happy to confirm eligibility.", ["country", "entity type"])])
def test_small_words_are_no_topics(answer, topics):
    assert asks_back(answer) == topics and all(t in topics for t in named_topics(answer))
