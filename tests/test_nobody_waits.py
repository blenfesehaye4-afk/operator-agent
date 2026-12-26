"""Practice week 3, 24 Dec 2026: answers nobody noticed for five days, and one product's mail for teams that needed the other."""
import json

from helpers_b21 import DAY, World
from opagent.context import ContextBuilder


def waiting_items(w):
    return [json.loads(a["args"]) for a in w.op.s.q("SELECT args FROM approvals WHERE tool='hand_to_owner'")
            if json.loads(a["args"]).get("kind") == "unanswered"]


def unanswered(w, body="What does the pilot cost?", at=1.0):
    pid, who = w.seed(stage="in_conversation")
    w.at(at)
    w.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('in',?,?,?,?,?,?)", pid, who, at * DAY, "Re", body, "r1")
    return pid, who


def test_a_message_without_an_answer_goes_to_the_owner_after_a_day_and_once(tmp_path):
    w = World(tmp_path)
    unanswered(w)
    w.at(1.9)
    w.op._ensure_answers()
    assert waiting_items(w) == []
    for day in (2.1, 2.6, 4.0):
        w.at(day)
        w.op._ensure_answers()
    items = waiting_items(w)
    assert len(items) == 1 and "What does the pilot cost?" in items[0]["reason"]


def test_the_clock_itself_looks_for_them(tmp_path):
    """(all tests called the check by hand; a planted bug took it out of the clock and nobody noticed)"""
    w = World(tmp_path)
    unanswered(w, body="")                    # (an empty mail: no agent's plan answers it)
    w.go(1.9)
    assert waiting_items(w) == []
    w.go(2.1)
    assert len(waiting_items(w)) == 1


def test_an_answer_an_approval_or_a_mail_on_its_way_is_no_silence(tmp_path):
    w = World(tmp_path)
    pid, who = unanswered(w)
    w.at(2.5)
    w.op.s.x("INSERT INTO outbox(key,kind,recipient,prospect_id,payload,status) VALUES('k','message',?,?,'{}','pending')", who, pid)
    w.op._ensure_answers()
    assert waiting_items(w) == []
    w.op.s.x("DELETE FROM outbox")
    w.op.s.x("INSERT INTO messages(direction,prospect_id,person_id,at,subject,body,ref) VALUES('out',?,?,?,?,?,?)", pid, who, 1.1 * DAY, "Re", "USD 900.", "o1")
    w.op._ensure_answers()
    assert waiting_items(w) == []


def scored(w, *rows):
    pid, _ = w.seed(stage="scored")
    for i, (product, fit, against) in enumerate(rows):
        w.op.s.x("INSERT INTO actions(step_id,idx,tool,args,status) VALUES(?,?,?,?,'done')", "s", i, "score_prospect",
                 json.dumps({"prospect_id": pid, "product_id": product, "fit": fit, "reasons": [], "against": against}))
    return pid


def file_text(w, pid, kind="assigned_outreach"):
    w.op.s.upsert_pipe(pid, product_id="delivery-harness")
    return w.op.ctx.src_prospect_file({}, {"prospect_id": pid, "kind": kind}, "full", 1600)[0]


def test_a_first_message_names_the_other_product_only_when_the_choice_is_a_guess(tmp_path):
    a, b = "delivery-harness", "backlog-audit"
    for i, (rows, want) in enumerate([([(a, 0.5, []), (b, 0.3, [])], True), ([(a, 0.9, []), (b, 0.3, [])], False),
                                      ([(a, 0.5, []), (b, 0.1, ["no written backlog"])], False), ([(a, 0.5, [])], False)]):
        w = World(tmp_path / str(i))
        pid = scored(w, *rows)
        assert ("Not ruled out either" in file_text(w, pid)) is want, rows
    w = World(tmp_path / "later")
    pid = scored(w, (a, 0.5, []), (b, 0.3, []))
    assert "Not ruled out either" not in file_text(w, pid, "reply_received")
    assert ContextBuilder is type(w.op.ctx)
