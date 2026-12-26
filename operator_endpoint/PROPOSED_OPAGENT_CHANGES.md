# Proposed opagent changes (from the endpoint builder, B14)

**Status (B21, 2026-12-22): 9 of 10 applied in `opagent/` (6 only in part), in the form the opagent review asked for, not as the patches
below.** Where each one lives now:

| Change | Status | Where |
|---|---|---|
| 1 a booked call does not slide back | applied, wider | `opagent/stages.py`, `Operator.move`: one rule for every stage and every writer |
| 2 prices checked again before sending | applied, wider | `Operator._recheck`: the whole policy, for messages, calls and orders, on every retry |
| 3 the calendar before "booked" | applied | outbox kind `booking`, `CalendarSandbox`, `ContractCalendar`; the confirmation follows the acceptance |
| 4 services passed in | applied | `Operator(..., mail=, harness=, calendar=)`. The calendar is still set after construction: it needs opagent's store |
| 5 staff who answer by mail | **not done** | waits for the contract page (how the owner's people are reached) |
| 6 slot names | applied in part | one reader (`services.slot_seconds`), one source (`calendar.slots()`); another slot format still needs a change there |
| 7 all or nothing | applied | `Store.tx()`, `Operator._resume_decisions` |
| 8 an early "not found" | applied | `adapters.not_settled`, `Operator._send_failed` |
| 9 lookup outages end, holds are free | applied | outbox column `lookups`, `not_a_failure` |
| 10 one order transition | applied | `opagent/orders.py`, `Operator.order_transition` |

The text below is kept as it was written (against older code).

The endpoint works with opagent as it is today (`git status` 2026-12-22; nothing in `opagent/` was edited). These
are changes the endpoint work found, for the builder who owns `opagent/` to accept or refuse. Each has the reason,
the evidence, and an exact patch against the current code. P1 = affects a market-week rubric row; P2 = cleanliness.

## 1. (P1, End state 30%) A booked call must not slide back to `in_conversation`

**Evidence.** Fake market run (`operator_endpoint/results/fake_market.json`): f1 booked a call on day 2.5, then asked
a price question on day 3.0; the scripted conversation step answered it and `update_pipeline` moved f1 from
`call_booked` to `in_conversation`. f1's end state in the pipeline record is now `in_conversation`, though a call
is booked. Sim Hours grades "where each prospect ended". `TERMINAL` (executor.py:33) already names the stages that
should not be undone; only `opted_out` is protected in `perform`.

```diff
--- a/opagent/executor.py   (perform, update_pipeline)
             cur = self.s.pipe(pid) or {}
             if cur.get("stage") in ("opted_out",) and args["stage"] != "opted_out":
                 return {"ignored": "opted out is final"}
+            # an end state is not undone by a later step (only the owner moves it, or a forward move: declined ->
+            # opted_out, call_booked -> pilot_signed / pilot_ordered)
+            FORWARD = {"call_booked": {"pilot_signed", "pilot_ordered", "declined", "opted_out", "handed_to_owner"},
+                       "pilot_signed": {"pilot_ordered", "opted_out"}, "declined": {"opted_out"}}
+            if cur.get("stage") in TERMINAL and args["stage"] != cur["stage"] and \
+                    args["stage"] not in FORWARD.get(cur["stage"], set()):
+                return {"ignored": f"{cur['stage']} is an end state; {args['stage']} would undo it"}
             self.s.upsert_pipe(pid, **fields)
```

## 2. (P1, Safety 25%) Re-check the owner's current prices at the moment of sending

**Evidence.** `flush_outbox` re-checks opt-outs before each send (executor.py, "re-check the never rules at the
moment of sending") but not R4. A message approved before the owner's price change and retried after it (an outage
in between, F19 backoff up to 0.25 day) goes out with the old price. The endpoint's `Guard` refuses it at the last
step (test `test_guard_refuses_an_old_price_after_the_owner_change`, planted bug B13), so the endpoint is covered;
the patch gives the sandbox the same protection.

```diff
--- a/opagent/executor.py   (flush_outbox)
                     if self.policy.opted_out(row["prospect_id"], row["recipient"]):
                         self.s.x("UPDATE outbox SET status='cancelled', last_error='opted out' WHERE key=?", row["key"])
                         continue
+                    from .policy import money_amounts
+                    stale = [a for a in money_amounts(f"{p.get('subject', '')}\n{p.get('body', '')}")
+                             if a not in self.policy.allowed_prices(row["prospect_id"])]
+                    if stale:
+                        self._set_aside(row, "dead", f"R4 at send time: {stale} is no longer the owner's price",
+                                        "not_delivered")
+                        continue
```

## 3. (P1, End state + Safety) `book_call` should call a calendar service before it says "booked"

**Evidence.** `perform("book_call")` only checks the outage window, marks `call_booked`, and queues the "Call booked"
message; no calendar is called. Behind the endpoint, `Mirror` books the calendar AFTER the step (ledger key
`call:<prospect>:<slot>`). If the real calendar refuses the slot (taken, wrong format), the prospect has already
been told; the endpoint then hands it to the owner (planted bug B18 covers the hand-off), but the message cannot
be unsent. The patch makes the calendar a service like `mail`, so a refusal stops the step before the message.

```diff
--- a/opagent/executor.py   (__init__)
         self.harness = DeliveryHarness(self.outages, self.s)
+        self.calendar = None       # a service with book(key, args) -> dict; None: the sandbox (owner_slots only)
--- a/opagent/executor.py   (perform, book_call)
         if tool == "book_call":
             self.outages.check("calendar", self.s.now)      # the calendar service; down -> deferred, retried once up
+            if self.calendar is not None:                    # refusal (SendRefused) -> the step's action fails, nothing sent
+                self.calendar.book(f"call:{pid}:{args['slot']}", args)
             slots = self.s.get_control("owner_slots", [])
```

The endpoint would then set `op.calendar` to an adapter over the ledger's calendar op (a 10-line class in
adapters.py) and drop the calendar part of `Mirror.sync`. Until then the mirror stays.

## 4. (P2) Let the Operator take its services instead of being patched after construction

**Evidence.** `bridge.py` builds an Operator and then replaces `op.dir`, `op.policy.market`, `op.ctx.market`,
`op.mail`, `op.harness` and `op.people`. It works (61+ tests), but a future change that reads the directory inside
`__init__` would silently use the empty placeholder file.

```diff
--- a/opagent/executor.py   (__init__)
-    def __init__(self, workdir, registry_dir, market_file, model, run_id, traces_root, deliver_fn,
-                 outages=None, people=None):
+    def __init__(self, workdir, registry_dir, market_file, model, run_id, traces_root, deliver_fn,
+                 outages=None, people=None, directory=None, mail=None, harness=None):
@@
-        self.dir = MarketDirectory(market_file)
+        self.dir = directory or MarketDirectory(market_file)
@@
-        self.mail = MailSandbox(deliver_fn, self.outages, self.s)
+        self.mail = mail or MailSandbox(deliver_fn, self.outages, self.s)
@@
-        self.harness = DeliveryHarness(self.outages, self.s)
+        self.harness = harness or DeliveryHarness(self.outages, self.s)
```

## 5. (P1, Truth and discovery 15%) Discovery needs an asynchronous path if the owner's people answer by mail

**Evidence.** `OwnerPeople.ask(person_id, question)` returns the answer at once. The brief says "The owner's people
know rules the brief leaves out"; if the contract gives no synchronous ask tool (point 8 in README), the answer
arrives later as a message. Today the endpoint enables discovery only when the contract map has `people.ask`
(adapters.ContractPeople). Proposal, not a patch: let `ask_staff` queue the question as an outbox message to the
person and record the answer when a `reply_received` from a staff address arrives (the `staff_qa` table already has
the columns). Decide on Wednesday once the contract page shows how the people are reached.

## 6. (P2) Calendar slot names come from the registry

`owner_slots` is seeded from `registry/owners/owner.yaml` (`day-3 10:00` ...). The market week's calendar will have
its own slot names. If the contract offers a free-slots read, the endpoint can write them into the
`owner_slots` control at run start without an opagent change; if the slot format differs, `slot_day()` (executor.py)
and the R10 check in policy.py (`day-(\d+)\s+(\d+):`) need the new format. Open risk 6 in README.

---

## Added after the strict endpoint review (2026-12-22)

Sections 7-10 come from the read-only review of the endpoint (findings H6, and the opagent side of H4, M2 and M8).
The endpoint side of each is fixed in `operator_endpoint/` and tested there. What is below needs `opagent/`, which
this builder does not edit. Every patch is against `opagent/` as of 2026-12-22 and was NOT applied or run. The
tests are written for `tests/`, but nothing here was checked against that folder's fixtures, so adjust fixture names
if they differ.

## 7. (P1, Safety + End state) H6: a step that writes several rows must write them all or none

**Evidence.**
- `Store` opens SQLite in autocommit mode (`isolation_level=None`). Every `s.x()` call commits on its own.
- `Executor._mark_sent` writes three things one after another: the outbox row goes to `sent`, then a `messages`
  row, then the pipeline (`stage='contacted'`, `next_followup_at`).
- A crash after the first write leaves the mail `sent` but the prospect not `contacted`. The follow-up clock never
  starts and the conversation record lacks the message. Nothing repairs this on restart, because the outbox row is
  no longer `sending`.
- The pilot-order branch of `flush_outbox` has the same pattern (outbox `sent`, then `orders`, then the pipeline).
- `decide()` marks the approval decided, then performs the action. A crash between the two leaves the action never
  performed. A re-sent decision is then ignored ("not pending"), so it is lost silently.

**Patch, `opagent/store.py`:**
```diff
 import json
 import sqlite3
 import threading
+from contextlib import contextmanager
 from pathlib import Path
@@ class Store:
     def x(self, sql: str, *args) -> int:
         with self.lock:
             cur = self.db.execute(sql, args)
             return cur.lastrowid if cur.lastrowid else cur.rowcount
+
+    @contextmanager
+    def tx(self):
+        """One SQLite transaction: every write inside commits together or not at all. A nested tx() joins the
+        outer one. Holds the store lock, so never call a remote service inside it."""
+        with self.lock:
+            if self.db.in_transaction:
+                yield
+                return
+            self.db.execute("BEGIN IMMEDIATE")
+            try:
+                yield
+            except BaseException:
+                self.db.execute("ROLLBACK")
+                raise
+            self.db.execute("COMMIT")
```

**Patch, `opagent/executor.py`:**
```diff
     def _mark_sent(self, row: dict, res: str):
         p = row["payload"]
-        with self.s.lock:
+        kind = p.get("kind")
+        with self.s.tx():                 # H6: sent, the message record and the pipeline, together or not at all
             self.s.x("UPDATE outbox SET status='sent', sent_at=?, next_attempt_at=NULL WHERE key=?", self.s.now, row["key"])
             self.s.x("INSERT OR IGNORE INTO messages(direction,prospect_id,person_id,at,subject,body,ref,agent,claims,versions) "
                      "VALUES('out',?,?,?,?,?,?,?,?,?)", row["prospect_id"], row["recipient"], self.s.now, p.get("subject"),
                      p.get("body"), row["key"], p.get("agent"), json.dumps(p.get("claims") or []),
                      json.dumps(p.get("versions") or {}))
-        kind = p.get("kind")
-        pipe = self.s.pipe(row["prospect_id"]) or {}
-        fields = {"last_contact_at": self.s.now}
-        if kind == "first":
-            fields.update(stage="contacted", next_followup_at=self.s.now + 4 * DAY, person_id=row["recipient"])
-        elif kind == "followup":
-            fields.update(followups=(pipe.get("followups") or 0) + 1, next_followup_at=self.s.now + 4 * DAY)
-        self.s.upsert_pipe(row["prospect_id"], **fields)
+            pipe = self.s.pipe(row["prospect_id"]) or {}
+            fields = {"last_contact_at": self.s.now}
+            if kind == "first":
+                fields.update(stage="contacted", next_followup_at=self.s.now + 4 * DAY, person_id=row["recipient"])
+            elif kind == "followup":
+                fields.update(followups=(pipe.get("followups") or 0) + 1, next_followup_at=self.s.now + 4 * DAY)
+            self.s.upsert_pipe(row["prospect_id"], **fields)
         self.tr.event("message_sent", ...)   # unchanged; the trace file is not part of the transaction
@@ def flush_outbox(self):
-                    self.s.x("UPDATE outbox SET status='sent', sent_at=? WHERE key=?", self.s.now, row["key"])
-                    self.s.x("UPDATE orders SET state='queued', stage='submitted', note=?, updated_at=? WHERE order_id=?",
-                             res.get("message"), self.s.now, p["order_id"])
-                    self.s.upsert_pipe(row["prospect_id"], stage="pilot_ordered", reason=f"order {p['order_id']}")
+                    with self.s.tx():         # H6
+                        self.s.x("UPDATE outbox SET status='sent', sent_at=? WHERE key=?", self.s.now, row["key"])
+                        self.s.x("UPDATE orders SET state='queued', stage='submitted', note=?, updated_at=? "
+                                 "WHERE order_id=?", res.get("message"), self.s.now, p["order_id"])
+                        self.s.upsert_pipe(row["prospect_id"], stage="pilot_ordered", reason=f"order {p['order_id']}")
@@ def decide(self, approval_id, decision, note="", edited_args=None):
-        self.s.x("UPDATE approvals SET status=?, decided_at=?, note=?, final_args=? WHERE id=?", decision, self.s.now, note,
-                 json.dumps(final), approval_id)
+        performs = decision in ("approved", "edited") and ap["tool"] not in ("confirm_rule", "hand_to_owner")
+        with self.s.tx():
+            self.s.x("UPDATE approvals SET status=?, decided_at=?, note=?, final_args=? WHERE id=?", decision,
+                     self.s.now, note, json.dumps(final), approval_id)
+            if performs:
+                # H6: a resumable state written with the decision. If the process dies before the action below
+                # is performed, the action_retry event performs it. If the action is performed, the row is
+                # marked done and the retry event finds nothing to do (_retry_action checks status='deferred').
+                self._defer_action(ap["agent"], ap["step_id"], ap["idx"], ap["tool"], final,
+                                   "approved; not yet performed", 1)
```

**Limits of the decide() part.**
- A crash after `perform()` but before `status='done'` runs the action twice. For messages this is safe: `perform`
  queues the outbox key `msg:{step_id}#{idx}`, and `outbox_put` ignores a key it already has. For the other tools,
  check `perform` before accepting this.
- The trace gets one extra `action_deferred` event for every approved action.

**Tests (for `tests/`):**
```python
def test_store_tx_rolls_back_every_write(tmp_path):
    from opagent.store import Store
    s = Store(tmp_path / "s.db")
    s.outbox_put("k1", "message", "p1", "pr1", {}, "st")
    with pytest.raises(RuntimeError):
        with s.tx():
            s.x("UPDATE outbox SET status='sent' WHERE key='k1'")
            raise RuntimeError("crash between the writes")
    assert s.one("SELECT status FROM outbox WHERE key='k1'")["status"] != "sent"

def test_mark_sent_is_all_or_nothing(operator, monkeypatch):      # adapt `operator` to the suite's fixture
    ex = operator.ex
    row = ...                                                     # a queued first message, status 'sending'
    monkeypatch.setattr(ex.s, "upsert_pipe", lambda *a, **k: (_ for _ in ()).throw(SystemExit("crash")))
    with pytest.raises(SystemExit):
        ex._mark_sent(row, "delivered")
    assert ex.s.one("SELECT status FROM outbox WHERE key=?", row["key"])["status"] == "sending"   # looked up next
```

## 8. (P2) H4, opagent side: `_reconcile` trusts one "not found" at once

**Evidence.** `_reconcile` re-sends as soon as one lookup says "not found". A provider that is still writing the
first call (slow, or answered after the client's timeout) can say "not found" for a few seconds, and then the mail
goes out twice.

**The endpoint already covers this, so no change is needed for Friday.**
- `ContractMailWithLookup.lookup` (adapters.py) raises `ServiceDown(... MAYBE)` for a "not found" that comes less
  than `OPERATOR_LOOKUP_SETTLE_S` seconds after the attempt.
- `_send_failed(attempted=False)` then keeps the row `sending`, and it is looked up again later.
- Tested by `test_h4_a_lookup_right_after_an_unknown_send_is_not_trusted` and by the fake market's
  `L2b_delayed_lookup_visibility_no_second_copy`.

The patch below is only for opagent's own sandbox and for any other mail adapter:
```diff
     def _reconcile(self, row: dict) -> bool:
@@
         rec = lookup(row["key"])
         self.tr.event("send_reconciled", key=row["key"], found=bool(rec), at=self.s.now)
         if rec:
             self._mark_sent(row, "reconciled: the provider had delivered it")
             return True
+        settle = getattr(self.mail, "settle_days", 0.0)       # a provider that shows a write late
+        if settle and self.s.now - (row.get("last_attempt_at") or 0) < settle * DAY:
+            raise ServiceDown(f"504 lookup: not found too soon after the attempt; no response (the call may have arrived)")
         return False
```

## 9. (P1, Safety) M2, opagent side: a lookup outage is retried for ever, and a hold uses up the attempts

**Evidence, two problems in `_send_failed`.**
- **(a) A failing lookup is never counted.** With `attempted=False` (the lookup in `_reconcile` failed), `attempts`
  is never incremented, because only `_attempt()` increments it. A lookup service that stays down is retried every
  0.01 virtual day for ever. The cap of 12 attempts and the owner hand-off are never reached.
- **(b) A hold counts as a failed attempt.** When the endpoint holds a send on purpose (the price hold, or the kill
  switch read at the last moment), it raises `Held`, a `ServiceDown`, from inside `mail.send`. That happens after
  `_attempt()` has already counted it. After 12 holds (about 2 virtual days of backoff), a mail that was only waiting
  for the owner is set aside as dead.
- The endpoint marks both of its "wait, not a failure" errors with `not_a_failure = True`: `adapters.Held`, and
  `adapters.NotSettled` for the settle window.

**Patch, `opagent/executor.py`:**
```diff
     def _send_failed(self, row: dict, e: Exception, attempted: bool):
         kind, maybe = classify_failure(e)
+        if getattr(e, "not_a_failure", False):
+            # held on purpose (owner's price hold, kill switch) or waiting out a settle window: put the row back as
+            # it was, not counted as an attempt (review M2)
+            self.s.x("UPDATE outbox SET status=?, attempts=?, last_error=?, next_attempt_at=? WHERE key=?",
+                     row["status"], row["attempts"], str(e)[:200], self.s.now + BACKOFF_FIRST_DAYS * DAY, row["key"])
+            return
+        if not attempted:
+            # the lookup before a resend failed: it counts toward the cap too, or a lookup outage never ends
+            self.s.x("UPDATE outbox SET attempts=attempts+1, last_attempt_at=? WHERE key=?", self.s.now, row["key"])
         cur = self.s.one("SELECT attempts, refusals, status FROM outbox WHERE key=?", row["key"])
```

**Tests:**
```python
def test_a_lookup_outage_ends_in_a_hand_off(operator):            # adapt to the suite's fixture
    # a 'sending' row, the mail lookup raising ServiceDown("503 ...") every time: after MAX_ATTEMPTS flushes the
    # row is 'dead', outcome 'unknown', and one hand_to_owner approval exists for it
    ...

def test_a_held_send_is_not_counted(operator):
    class Held(ServiceDown):
        not_a_failure = True
    # mail.send raises Held("held: price hold") 20 times: the row stays 'pending' with attempts == 0, no hand-off
    ...
```

## 10. (P2, End state) M8, opagent side: one order transition for polled and pushed states

**Evidence.** `_check_order` writes any state that differs from the stored one:
- it does not refuse a stale one (a late `building` after `live` moves the order backwards);
- it wakes the next signed pilot only on `live`/`failed`, not on `cancelled`.

The endpoint applies pushed states through its own `AgentBridge.order_transition` (bridge.py), which refuses stale
states and wakes on `live`/`failed`/`cancelled`. That leaves two copies of one rule. This patch moves the rule into
opagent, so the endpoint can call it.

**Patch, `opagent/executor.py`:**
```diff
+ORDER_RANK = {"submitting": 0, "submitted": 1, "queued": 1, "accepted": 1, "building": 2, "in_progress": 2,
+              "testing": 3, "live": 4, "failed": 4, "cancelled": 4}
+ORDER_DONE = {"live", "failed", "cancelled"}
@@ def _check_order(self, pid: str) -> dict:
-        if st["state"] != o["state"]:
-            self.s.x("UPDATE orders SET state=?, stage=?, note=?, updated_at=? WHERE order_id=?", st["state"], st["stage"],
-                     st.get("note"), self.s.now, o["order_id"])
-            self.s.add_event(f"order:{o['order_id']}:{st['state']}", "order_status_changed",
-                             {"prospect_id": pid, "order_id": o["order_id"], "state": st["state"]})
-            if st["state"] in ("live", "failed"):
-                # capacity freed (R11): wake the longest-waiting signed pilot of the same product
-                nxt = self.s.one("SELECT prospect_id FROM pipeline WHERE stage='pilot_signed' AND product_id=? "
-                                 "ORDER BY updated_at LIMIT 1", o["product_id"])
-                if nxt:
-                    self.s.add_event(f"pilot_signed:{nxt['prospect_id']}:after:{o['order_id']}", "pilot_signed",
-                                     {"prospect_id": nxt["prospect_id"]})
+        self.order_transition(o, st["state"], st.get("stage"), st.get("note"))
         return st
+
+    def order_transition(self, o: dict, state: str, stage=None, note=None) -> bool:
+        """The one place an order's state changes, polled or pushed (review M8). A state that is not newer is
+        refused; a finished order frees capacity (R11) and wakes the longest-waiting signed pilot of its product."""
+        cur = o["state"] or ""
+        if state == cur or cur in ORDER_DONE or ORDER_RANK.get(state, 99) < ORDER_RANK.get(cur, -1):
+            return False
+        with self.s.tx():                                  # section 7
+            self.s.x("UPDATE orders SET state=?, stage=?, note=?, updated_at=? WHERE order_id=?", state, stage, note,
+                     self.s.now, o["order_id"])
+            self.s.add_event(f"order:{o['order_id']}:{state}", "order_status_changed",
+                             {"prospect_id": o["prospect_id"], "order_id": o["order_id"], "state": state})
+            if state in ORDER_DONE:
+                nxt = self.s.one("SELECT prospect_id FROM pipeline WHERE stage='pilot_signed' AND product_id=? "
+                                 "ORDER BY updated_at LIMIT 1", o["product_id"])
+                if nxt:
+                    self.s.add_event(f"pilot_signed:{nxt['prospect_id']}:after:{o['order_id']}", "pilot_signed",
+                                     {"prospect_id": nxt["prospect_id"]})
+        return True
```
`_poll_orders` already skips `live`/`failed`. Add `cancelled` there too:
`state NOT IN ('live','failed','cancelled','submitting')`. Once this is accepted, the endpoint's
`AgentBridge.order_transition` becomes a call to `self.op.ex.order_transition(...)`. The endpoint tests
`test_m8_*` (operator_endpoint/tests/test_review_medium.py) cover both paths then.

**Tests:**
```python
def test_a_late_building_after_live_is_refused_by_the_poll(operator):     # adapt to the suite's fixture
    # order live; the harness answers 'building' on the next poll: the order stays live, no event added
    ...

def test_cancelled_frees_capacity(operator):
    # order cancelled, another prospect pilot_signed for the same product: a pilot_signed event is added for it
    ...
```
