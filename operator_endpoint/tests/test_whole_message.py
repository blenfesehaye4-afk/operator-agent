"""A world that announces a mail with its first words only. In practice week 3 (24 Dec 2026) every event carried a preview of
160 characters and no body; the agent took seven answers for empty ones and answered nobody all week."""
import pytest
import yaml

from operator_endpoint import automap, worldread
from operator_endpoint.contract import Contract

from .conftest import FAKE_MAP, MARKET, REAL_MAP, Harness
from .test_adapters import _calls
from .test_unknown_world import m, tool

ASK = ("Hello, thanks for your note. We read it together this morning, and it fits what we are doing this quarter with our backlog and the "
       "many small tickets in it. ")
STOP = ASK + "Even so, please stop emailing me, now and later."
WHO = MARKET[0]["company"]["id"]


def preview_map(read=True):
    data = yaml.safe_load(FAKE_MAP.read_text(encoding="utf-8"))
    data["inbound"]["events"]["mail.received"]["fields"].update(preview="preview", truncated="truncated", message_id="message_id")
    if read:
        data["outbound"]["mail"]["read"] = {"tool": "fake_mail_read", "args": {"message_id": "message_id"}}
    return Contract(data)


@pytest.fixture
def week(tmp_path):
    made = []

    def make(read=True):
        h = Harness(tmp_path, contract=preview_map(read))
        h.start()
        h.run_days(1.0)
        made.append(h)
        return h
    yield make
    for h in made:
        h.close()


def announce(h, text, mid="in-1", **more):
    h.world.inbox[mid] = {"body": text, "subject": "Re: Your backlog"}
    p = next(x for x in MARKET if x["company"]["id"] == WHO)
    h.event("mail.received", {"from": p["people"][0]["email"], "subject": "Re: Your backlog", "message_id": mid, "preview": text[:160], **more},
            event_id=mid)


def said(h):
    return [r["body"] for r in h.app.bridge.op.s.q("SELECT body FROM messages WHERE direction='in' ORDER BY id")]


def held(h):
    return h.app.db.get("contact_hold") or []


def owner_items(h):
    return [r["reason"] for r in h.app.db.q("SELECT reason FROM handoffs")]


def test_the_whole_text_is_read_and_its_end_counts(week):
    h = week()
    announce(h, STOP)
    assert said(h) == [STOP] and not held(h)
    person = MARKET[0]["people"][0]["id"]
    assert h.app.bridge.op.policy.opted_out(WHO, person)              # the request stood after the preview's 160 characters


def test_a_body_in_the_event_needs_no_question(week):
    h = week()
    announce(h, ASK, body="Could you tell me the price of the pilot?")
    assert said(h) == ["Could you tell me the price of the pilot?"] and not _calls(h, "fake_mail_read")


def test_a_body_marked_as_cut_is_read_in_full(week):
    h = week()
    announce(h, STOP, body=STOP[:120], truncated=True)
    assert said(h) == [STOP]


def test_while_the_mailbox_is_down_the_message_waits_and_nothing_goes_to_them(week):
    h = week()
    h.world.outages["mailbox"] = [(0, 1.6, "503")]
    before = len(h.mails_to(WHO))
    announce(h, STOP)
    assert said(h) == [] and held(h) and len(h.app.db.get("mails_unread")) == 1
    h.restart()                                                        # kept over a restart
    h.tick()
    assert said(h) == [] and held(h)
    h.run_days(1.0)
    assert said(h) == [STOP] and not held(h) and not h.app.db.get("mails_unread")
    assert len(h.mails_to(WHO)) == before


def test_a_mailbox_that_stays_down_ends_with_the_owner_and_the_hold_stays(week):
    h = week()
    h.world.outages["mailbox"] = [(0, 99, "503")]
    announce(h, STOP)
    for _ in range(16):
        h.tick()
    assert said(h) == [] and held(h) and not h.app.db.get("mails_unread")
    assert len([x for x in owner_items(h) if "cannot be read here" in x]) == 1
    assert len(_calls(h, "fake_mail_read")) == 12


def test_without_a_tool_to_read_it_a_beginning_is_marked_as_one(week):
    h = week(read=False)
    announce(h, ASK + "What does the pilot cost, and when could it begin?")
    assert said(h)[0].startswith(ASK[:100]) and "only this beginning" in said(h)[0]
    announce(h, "What does it cost?", mid="in-2")
    assert said(h)[1] == "What does it cost?"


def test_a_message_with_no_text_at_all_is_never_an_empty_reply(week):
    h = week(read=False)
    announce(h, "")
    assert said(h) == [] and held(h) and any("cannot be read here" in x for x in owner_items(h))


@pytest.mark.parametrize("answer, body", [
    ({"message": {"message_id": "m1", "subject": "Re", "body": "Yes."}}, "Yes."),
    ({"ok": True, "data": {"id": "m1", "body": {"text": "Yes.", "html": "<p>Yes.</p>"}}}, "Yes."),
    ({"thread_id": "t", "messages": [{"id": "m0", "body": "Our first note"}, {"id": "m1", "body": "Yes."}]}, "Yes."),
    ("Yes.", "Yes."),
    ({"text": "Yes."}, "Yes."),
    ({"messages": [{"id": "m0", "body": "Our first note"}, {"id": "m2", "body": "Other"}]}, None),
    ({"message": {"message_id": "m7", "body": "Somebody else's"}}, None),
    ({"message": None}, None), ({}, None)])
def test_only_the_message_asked_for_is_taken(answer, body):
    got = worldread.message_of(answer, "m1")
    assert (got or {}).get("body") == body


def test_the_worlds_reading_tool_is_found_and_the_map_knows_a_preview():
    c = Contract.load(REAL_MAP)
    t = tool("mailbox_open", {"message_id": {"type": "string"}}, ["message_id"])
    spec, bad = automap.check(c, m("mail.read", "mailbox_open", [("message_id", "message_id", "")]), {"mailbox_open": t})
    assert not bad and spec["args"] == {"message_id": "message_id"}
    ev = c._normal("reply_received", c.events["mail.received"], {"message_id": "m1", "preview": "Hi", "from": "a@b.example"}, "m1", "mail.received")
    assert ev.fields["preview"] == "Hi" and ev.fields["body"] is None
