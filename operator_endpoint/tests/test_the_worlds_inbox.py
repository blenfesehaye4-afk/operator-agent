"""Letters that a world keeps in an inbox of its own (world_channel_inbox), the same letter that comes as an event too, a colleague of somebody who asked us to stop,
and where the owner decides. The world is fixtures/practice_world.py; no model calls."""
import pytest

from operator_endpoint import worldread

from .test_second_practice_run import Week, week  # noqa: F401


def msg(i, body, who="p1_cto", **more):
    return {"id": i, "direction": "inbound", "from_person": who, "payload": {"subject": "Hi", "body": body}, **more}


def test_what_others_wrote_and_nothing_of_ours():
    got = worldread.inbox_of({"messages": [msg("a", "Hello"), {**msg("b", "ours"), "direction": "outbound"}, {**msg("c", "ours too"), "direction": "sent"}, {**msg("c2", "ours as well"), "direction": "Out"}, msg("d", " "), "x",
                                           {"id": "e", "from": {"id": "p2_ops"}, "text": "Stop."}, {"id": "f", "kind": "opt_out", "from_person": "p3_sec"}, {"id": "g", "body": "nobody"},
                                           {"from_person": "p1_cto", "body": "No id.", "lead_id": "p1"}]})
    assert [(m["id"], m["from_person"]) for m in got[:3]] == [("a", "p1_cto"), ("e", "p2_ops"), ("f", "p3_sec")] and "opt me out" in got[2]["body"]
    assert len(got) == 4 and len(got[3]["id"]) == 24 and got[3]["lead_id"] == "p1" and got[0]["subject"] == "Hi"


@pytest.fixture
def w(week, monkeypatch):  # noqa: F811
    x = week()
    x.go("start")
    x.box = []
    x.world._world_channel_inbox = lambda a: {"messages": x.box, "count": len(x.box)}
    x.b.op.model.complete = x.b.op.model.complete
    return x


def theirs(w, pid="p1"):
    return [m["body"] for m in w.b.op.s.q("SELECT body FROM messages WHERE direction='in' AND prospect_id=? ORDER BY id", pid)]


def look(w):
    w.b.db.set("inbox_next_wall", 0)
    w.b._poll_inbox()
    w.app.process_pending()


def test_a_letter_in_the_inbox_is_read_once(w):
    w.box = [msg("m1", "When could we talk?")]
    look(w)
    look(w)
    assert theirs(w) == ["When could we talk?"]
    w.b._poll_inbox()                                        # (not at every pass)
    w.box.append(msg("m2", "And what does it cost?"))
    look(w)
    assert theirs(w) == ["When could we talk?", "And what does it cost?"]


def test_the_same_letter_as_an_event_and_in_the_inbox_is_one(w):
    w.b.handle("reply_received", "e1", {"prospect_id": "p1", "person_id": "p1_cto", "subject": "Hi", "body": "When  could we talk?"})
    w.box = [msg("m1", "When could we talk?")]
    look(w)
    assert len(theirs(w)) == 1
    w.b.handle("reply_received", "e2", {"prospect_id": "p1", "person_id": "p1_cto", "subject": "Hi", "body": "When could we talk?"})
    assert len(theirs(w)) == 2                               # they said it twice
    w.box.append(msg("m2", "When could we talk?"))
    look(w)
    assert len(theirs(w)) == 2


def test_what_was_read_is_not_taken_in_again(w, monkeypatch):
    n, real = [], w.b.take_in
    monkeypatch.setattr(w.b, "take_in", lambda *a: n.append(a[1]) or real(*a))
    w.box = [msg("m1", "Hello")]
    look(w)
    look(w)
    assert len(n) == 1


def test_a_stop_in_the_inbox_counts(w):
    w.box = [{"id": "s1", "kind": "opt_out", "from_person": "p2_ops"}]
    look(w)
    assert w.b.op.policy.opted_out("p2", "p2_ops")


def test_an_inbox_that_is_down_is_looked_at_again(w):
    real = w.world._world_channel_inbox
    w.world._world_channel_inbox = lambda a: {"error": "service_unavailable"}
    w.box = [msg("m1", "Hello")]
    look(w)
    assert not theirs(w) and w.b.db.get("inbox_error")
    w.world._world_channel_inbox = real
    look(w)
    assert theirs(w) == ["Hello"]


def test_only_a_colleague_of_an_opt_out_is_recorded_as_such(w):
    calls = lambda: [a["person_id"] for _, t, a, _ in w.world.calls if t == "crm_record_inbound_contact"]  # noqa: E731
    w.b.handle("reply_received", "e1", {"prospect_id": "p2", "person_id": "p2_ops", "subject": "", "body": "Hello, one question."})
    w.b.ledger.run_due()
    assert calls() == []
    w.b.handle("reply_received", "e2", {"prospect_id": "p2", "person_id": "p2_ops", "subject": "", "body": "Please opt me out permanently."})
    w.b.ledger.run_due()
    assert calls() == []
    w.b.handle("reply_received", "e3", {"prospect_id": "p2", "person_id": "p2_dev", "subject": "", "body": "I am a colleague of Sana. What does the pilot cost?"})
    w.b.ledger.run_due()
    assert calls() == ["p2_dev"] and not w.b.op.policy.opted_out("p2", "p2_dev")


def test_where_the_owner_decides():
    assert worldread.queue_names(["general", "deal-approvals", "owner-approvals"], []) == ["owner-approvals", "deal-approvals", "general"]
    got = worldread.queue_names([], ["Ask in #sales-desk, exceptions in deal-approvals."])
    assert got[:2] == ["deal-approvals", "sales-desk"] and len(got) == len(set(got)) and "owner" in got
    assert worldread.queue_names([], [])[0] == "approvals"


def test_a_name_that_was_refused_is_not_tried_again(w):
    w.b.db.set("queues", ["approvals", "deal-approvals"])
    assert w.b.c.common()["queue"] == "approvals"
    w.b.db.set("queues_refused", ["approvals"])
    assert w.b.c.common()["queue"] == "deal-approvals"


def test_no_letter_leaves_before_the_channel_for_mail_is_known(w):
    from operator_endpoint.adapters import Held
    w.b.db.unset("mail_channel")
    n = len(w.world.sent)
    with pytest.raises(Held, match="which of this world's channels"):
        w.b.op.mail.send("k9", {"prospect_id": "p1", "person_id": "p1_cto", "subject": "s", "body": "b"})
    assert len(w.world.sent) == n


def test_only_our_own_prices_go_on_record_as_quotes(w):
    import json
    prod = next(iter(w.b.op.reg.live_products()))
    mine = float(prod["offer"]["pilot"]["price_usd"])
    w.b.op.s.x("INSERT INTO outbox(key,kind,prospect_id,recipient,payload,status,sent_at,created_at) VALUES('k1','message','p1','p1_cto',?,'sent',0,0)",
               json.dumps({"subject": "Price", "body": f"You named USD {mine - 7:g}. The pilot costs USD {mine:g}.", "product_id": prod["id"]}))
    w.world.min_price = 0
    w.b.mirror.sync(w.b.op)
    w.b.ledger.run_due()
    assert w.called("crm_create_quote") and {a["price_cents"] for a in w.called("crm_create_quote")} == {round(100 * mine)}
