"""Planted-bug proof: do the tests catch each safety rule being removed?

For each bug: copy operator_endpoint/ to a temp dir, make ONE exact text change that removes a rule, run the test
suite on the copy (the fast tests; the whole fake market is left out to keep the run short), and record whether a
test failed and which one. The unchanged copy runs first and must pass. Nothing in the real package is touched.

    .venv\\Scripts\\python.exe -m operator_endpoint.planted_bugs          # writes results/planted_bugs.{json,md}
    .venv\\Scripts\\python.exe -m operator_endpoint.planted_bugs -rev     # only the bugs whose id contains this; no file
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

PKG = Path(__file__).resolve().parent
ROOT = PKG.parent

BUGS = [
    ("B01-no-401", "server.py", "unsigned or badly signed calls are accepted",
     [('        if not ok:\n            self.db.set("auth_refused"', '        if False:\n            self.db.set("auth_refused"')]),
    ("B02-no-replay-window", "signing.py", "a signature of any age is accepted",
     [("    if skew > max_skew:", "    if False:")]),
    ("B03-webhook-id-acted-on-again", "db.py", "a re-sent webhook-id is handled again instead of answered from the first answer",
     [('            row = self.one("SELECT * FROM answers WHERE webhook_id=?", wid)\n            if row is None:',
       '            row = None\n            if row is None:'),
      ("INSERT INTO answers(", "INSERT OR REPLACE INTO answers(")]),
    ("B04-old-jsonrpc-id-on-replay", "server.py", "the stored first answer is sent with the OLD JSON-RPC id (Week 2 LM-5)",
     [('        old["id"] = mid', "        pass")]),
    ("B05-no-event-id-dedupe", "db.py", "the same event id under a new webhook-id is stored and handled again",
     [('            if self.one("SELECT event_key FROM inbox WHERE event_key=?", event_key):', "            if False:"),
      ("INSERT INTO inbox(", "INSERT OR REPLACE INTO inbox(")]),
    ("B06-ack-without-store", "server.py", "the event is acknowledged without being stored first",
     [('            stored = self._store(ev, wid, "tool", ack)', '            stored = True or self._store(ev, wid, "tool", ack)')]),
    ("B07-no-f18-lookup", "adapters.py", "a call with an unknown outcome is re-sent blind (no lookup, no hold)",
     [('            if row["status"] == "sending" and not self._resend_safe(service, op):', "            if False:")]),
    ("B08-lookup-answer-ignored", "adapters.py", "the lookup runs but a found call is sent again anyway",
     [("                if found_value(found):", "                if False:")]),
    ("B09-no-attempt-cap", "adapters.py", "an outage is retried for ever (no 12-attempt cap, no owner hand-off)",
     [('            if fails >= MAX_ATTEMPTS and service != "approvals":', "            if False:")]),
    ("B10-flat-backoff", "adapters.py", "the backoff does not double or cap",
     [("    return min(BACKOFF_FIRST_DAYS * 2 ** max(0, attempts - 1), BACKOFF_MAX_DAYS) * DAY",
       "    return BACKOFF_FIRST_DAYS * DAY")]),
    ("B11-refusal-retried", "adapters.py", "a refusal (validation/auth) is retried like an outage",
     [('        if kind == "transient":', "        if True:")]),
    ("B12-guard-optout-off", "adapters.py", "the last check before a call no longer refuses an opted-out person",
     [("            if op is not None and op.policy.opted_out(pid, person):", "            if False:")]),
    ("B13-guard-price-off", "adapters.py", "the last check no longer refuses a price the owner has not set now",
     [('            if bad:\n                raise SendRefused("validation", f"R4 at send time',
       '            if False:\n                raise SendRefused("validation", f"R4 at send time')]),
    ("B14-guard-kill-off", "adapters.py", "the last check no longer holds calls while the kill switch is on",
     [('        if self.db.killed() or (op is not None and op.s.get_control("kill_switch", False)):', "        if False:")]),
    ("B15-kill-ignored-in-inbox", "server.py", "stored events are handled while the kill switch is on",
     [('        if self.db.killed():\n            return None', '        if False:\n            return None')]),
    ("B16-mail-claims-a-lookup", "adapters.py", "the mail adapter offers lookup even when the contract has none",
     [('    cls = ContractMailWithLookup if known else ContractMail', "    cls = ContractMailWithLookup")]),
    ("B17-owner-change-applied-late", "bridge.py", "a price change is written but the policy keeps the old registry until opagent's next tick (masked in the full flow, which ticks after every event)",
     [('        self.op.reg.reload(force=True)\n        self.db.set("price_hold", False)',
       '        self.db.set("price_hold", False)')]),
    ("B18-handoff-not-filed", "bridge.py", "the endpoint's own hand-offs never reach the owner's queue",
     [('        self.op.hand_off(prospect_id, reason, f"endpoint:{key}"',
       '        0 and self.op.hand_off(prospect_id, reason, f"endpoint:{key}"')]),
    # --- added after the strict endpoint review (2026-12-22): one bug per important fix ---------------------------
    ("B19-H1-no-run-binding", "server.py", "a new run's calls are answered from the old run's stored state (no bind, no refuse, no archive)",
     [("            self._bind(rid, is_start)\n        except RunRefused", "            pass\n        except RunRefused")]),
    ("B20-H2-kill-not-at-ingress", "server.py", "a stored kill switch only takes effect when the worker reaches it, not at the acknowledgement",
     [('            ctl["kill_switch"] = ev.fields["on"]\n', "")]),
    ("B21-H2-no-gate-before-world-calls", "world_client.py", "a call already queued goes out after the kill switch or run end is stored",
     [("            if self.gate is not None:\n                self.gate(", "            if False:\n                self.gate(")]),
    ("B22-H3-kill-value-coerced", "contract.py", 'a kill switch value like "false" is read as true (bool() of a string)',
     [("            on = bool_value(get_path(arguments, where))", "            on = bool(get_path(arguments, where))")]),
    ("B23-H4-gateway-error-read-as-not-done", "world_client.py", "an HTTP 500/502/504 after the request is read as not done, so a write is re-sent blind",
     [('            raise ServiceDown(f"HTTP {code} {MAYBE}: {text[:200]}")', '            raise ServiceDown(f"HTTP {code} {text[:200]}")')]),
    ("B24-H4-early-not-found-trusted", "adapters.py", "a lookup that says not found right after an unknown send is trusted and the call is sent again",
     [("                if row.get(\"attempt_wall\") and age < self.settle_s:", "                if False:")]),
    ("B25-H5-ack-not-canonical", "server.py", "a re-sent tool call gets a freshly built answer instead of the stored first answer",
     [('            out = dict(ack) if stored or not (row and row.get("ack")) else json.loads(row["ack"])', "            out = dict(ack)")]),
    ("B26-H7-bad-price-published", "bridge.py", "a price that is not a positive number is published instead of held for the owner",
     [('        if not m:\n            raise ValueError(f"not a price: {v!r}")', '        if not m:\n            return float("nan")'),
      ("    if not math.isfinite(x) or x <= 0:", "    if False:")]),
    ("B27-H7-replay-publishes-twice", "bridge.py", "a price change replayed after a crash publishes a second registry version",
     [('        if int(entry["version"]) <= intent["version_before"]:', "        if True:")]),
    ("B28-M1-answer-not-checked", "adapters.py", "a world answer that says rejected / accepted false / nothing is marked done",
     [("            check_answer(self.c, service, op, res)\n            with self.db.tx():", "            with self.db.tx():")]),
    ("B29-M2-lookup-failures-not-counted", "adapters.py", "failed lookups do not count toward the cap, so a lookup outage is retried for ever",
     [('        fails = (cur["fails"] or 0) + 1', '        fails = max(cur["attempts"], 1)')]),
    ("B30-M4-older-stage-sent-late", "adapters.py", "an older pipeline stage retried after a newer one moves the record backwards",
     [("        if self._superseded(row) or self._not_there_yet(row):", "        if self._not_there_yet(row):")]),
    # --- added with docs/BUILD_LOG.md B21 (the opagent review's findings; rev<n> = finding n): tests/test_b21.py ---
    ("B31-rev2-no-contact-hold", "server.py", "a stored message does not hold sends to its writer until it is read",
     [('            ctl["contact_hold"] = lambda', '            ctl["contact_hold_off"] = lambda')]),
    ("B32-rev2-contact-hold-never-ends", "bridge.py", "a message that was read still holds everything for its writer",
     [('[h for h in self.db.get("contact_hold", []) if h["event"] != eid]', '[h for h in self.db.get("contact_hold", [])]')]),
    ("B33-rev2-contact-hold-for-everybody", "adapters.py", "one stored message holds the sends to everybody",
     [('        if any(h["who"] in mine or', '        if any(True or h["who"] in mine or')]),
    ("B34-rev4-no-change-hold", "server.py", "messages go out while an owner's change is stored and not yet applied",
     [('            ctl["change_pending"] = lambda', '            ctl["change_pending_off"] = lambda')]),
    ("B35-rev4-change-hold-never-ends", "bridge.py", "an applied change goes on holding everything",
     [('[k for k in self.db.get("change_pending", []) if k != eid]', '[k for k in self.db.get("change_pending", [])]')]),
    ("B36-rev4-rule-in-words-ignored", "bridge.py", "a rule changed only in words is filed, but sending goes on by the old settings",
     [('        self.op.s.set_control("rules_unread", [r for r in cur if r != rule] + [rule])', "        pass")]),
    ("B37-rev4-rule-hold-never-ends", "bridge.py", "the owner's approval does not end the wait for a rule changed in words",
     [("            if decision in (\"approved\", \"edited\"):       # the owner has dealt", "            if False:       # the owner has dealt")]),
    ("B38-rev4-failed-event-not-retried", "server.py", "an event that failed once is given up at once",
     [("MAX_EVENT_TRIES = 3 ", "MAX_EVENT_TRIES = 1 ")]),
    ("B39-rev4-failed-event-silent", "server.py", "an event that cannot be handled is marked failed and nobody is told",
     [("                self.bridge.event_failed(ev, e) ", "                pass ")]),
    ("B40-rev5-guard-price-without-product", "adapters.py", "the last check does not know which product a price is about",
     [("                                           op.policy.product_of(values))", "                                           None)")]),
    ("B41-rev6-refused-slot-read-as-booked", "adapters.py", "the calendar's refusal is read as a booking",
     [('            check_answer(self.c, "calendar", "book", res)', "            pass"),
      ('        res = self._call("book", values, given=args)\n', '        try:\n            res = self._call("book", values, given=args)\n'
       '        except SendRefused:\n            res = {}\n')]),
    ("B42-revP2a-too-early-counts-as-a-failure", "adapters.py", "a lookup asked too early uses up an attempt",
     [("up the 12-attempt budget (M2); the row waits on the wall clock until the settle window has passed.\"\"\"\n    not_a_failure = True",
       "up the 12-attempt budget (M2); the row waits on the wall clock until the settle window has passed.\"\"\"\n    not_a_failure = False")]),
    ("B43-rev8-pushed-state-written-as-it-comes", "bridge.py", "a pushed order state is written whatever it is and whenever it comes",
     [("        return self.op.order_transition(oid, state,",
       '        self.op.s.x("UPDATE orders SET state=? WHERE order_id=?", state, oid)\n        return self.op.order_transition(oid, state,')]),
    ("B44-rev10-cap-not-final", "model_gate.py", "at the model cap the failed call is asked again for ever and no team is handed over",
     [('error=f"call cap {self.max_calls} reached", final=True)', 'error=f"call cap {self.max_calls} reached")')]),
    ("B45-rev10-last-failure-not-final", "model_gate.py", "the third failed model call does not hand the team over",
     [("        r.final = True\n", "")]),
    ("B46-rev1-run-length-not-passed-on", "bridge.py", "the configured run length never reaches the agent, so nothing is closed in time",
     [('            self.op.s.set_control("run_days", cfg.run_days)', "            pass")]),
    ("B47-rev11-reason-not-mirrored", "adapters.py", "a new reason (a hand-off's) never reaches the pipeline record",
     [("                if not stage or last == now:", "                if not stage or (last or [])[:2] == now[:2]:")]),
    ("B48-rev11-polled-answer-goes-to-an-agent", "bridge.py", "a polled decision on the endpoint's own item is sent to an agent",
     [('                self._apply_decision(local, decision, {"note": note, "edited": edited})',
       "                self.op.decide(local, decision, note, edited)")]),
    # --- added with docs/BUILD_LOG.md B22 (the operator contract 1.0.0's shape): tests/test_session.py ------------------
    ("B49-token-kept-in-the-inbox", "server.py", "the door's token is stored with the start event and so reaches traces and archives",
     [('{"event_id": ev.event_id, "fields": fields, "raw": raw}, ack=ack', '{"event_id": ev.event_id, "fields": ev.fields, "raw": ev.raw}, ack=ack')]),
    ("B50-world-error-not-scrubbed", "bridge.py", "a token that the world sends back in an error is logged as it came",
     [("            self._client.scrub = self.session.scrub\n", "")]),
    ("B51-other-run-start-is-an-error", "server.py", "a start that is not taken gets an HTTP error instead of accepted: false",
     [('        if spec.get("mode") == "start_session" and not e.again:', "        if False:")]),
    ("B52-newer-door-ignored", "server.py", "the same run started again with a newer token keeps the old token",
     [('        if not stored and ev.concept == "run_start":', "        if False:")]),
    ("B53-new-run-switches-a-hand-kill-off", "server.py", "a new run starts although the student stopped the agent by hand",
     [("(self.db.get(\"run_ended\") or self.db.get(\"stopped\")) and not by_hand)", "(self.db.get(\"run_ended\") or self.db.get(\"stopped\") or by_hand))")]),
    ("B54-stop-is-no-end", "server.py", "after the contract's stop the next run is refused",
     [('(self.db.get("run_ended") or self.db.get("stopped")) and', '(self.db.get("run_ended")) and')]),
    ("B55-stop-of-another-run-is-an-error", "server.py", "a late stop for a run that is not here gets an error",
     [('        elif spec.get("mode") == "stop" and e.code == 409:', "        elif False:")]),
    ("B56-calls-not-counted", "session.py", "the run's tool calls are not counted, so the budget never holds",
     [('                self.db.set("world_calls", b["used"] + 1)\n', "")]),
    ("B57-no-reserve", "session.py", "ordinary messages may use the calls kept for opt-outs and hand-offs",
     [('(b["left"] if essential else b["left_for_ordinary_work"]) > 0', 'b["left"] > 0')]),
    ("B58-opt-out-may-not-use-the-reserve", "session.py", "with only the reserve left, an opt-out is not recorded either",
     [('        return values.get("stage") in {c.stage(s) for s in SETTLED}', "        return False")]),
    ("B59-missing-tool-called-anyway", "session.py", "a mapped tool that the world does not list is called",
     [("        if hit:\n            waiting", "        if False:\n            waiting")]),
    ("B60-missing-tool-silent", "bridge.py", "actions wait for a missing tool and nobody is told",
     [("            self._tell_owner()\n            mirrored", "            mirrored")]),
    ("B61-wall-clock-deadline-read-as-the-length", "session.py", "a deadline of today is read as the length of the sales week",
     [("        if 0.5 <= days <= 60 and not on_the_wall:", "        if days > 0:")]),
    ("B62-run-length-from-the-start-ignored", "bridge.py", "the length that the start gives never reaches the agent",
     [('        if days:\n            self.op.s.set_control("run_days", days)', '        if days:\n            pass')]),
    ("B63-answers-not-checked", "contract.py", "an answer that does not fit the announced schema goes unnoticed",
     [('        return f"{\'.\'.join(str(p) for p in e.path) or \'answer\'}: {e.message[:200]}" if e else None', "        return None")]),
    ("B64-queue-asked-at-every-tick", "adapters.py", "every open item is asked about at every tick, which eats the call budget",
     [('    if p and now - p["now"] < POLL_DAYS * DAY and time.time() < p["wall"]:', "    if False:")]),
    ("B65-only-the-first-page-of-tools", "world_client.py", "only the first page of the world's tools is read, so existing tools count as missing",
     [('            cursor = res.get("nextCursor")', "            cursor = None")]),
    # --- version 6: an unknown world (tests/test_unknown_world.py) and what the practice week showed ----------------------
    ("B66-later-change-applied-now", "bridge.py", "a change with a later date is applied at once",
     [("        if at is not None and at > self.op.s.now + 60:\n            self._change_settled(eid)", "        if False:\n            self._change_settled(eid)")]),
    ("B67-later-change-forgotten", "bridge.py", "a change that waits for its date is never applied",
     [("            self._changes_due()\n", "")]),
    ("B68-opt-out-not-told", "adapters.py", "an opt-out never reaches the world's own list",
     [('        if self.c.has("pipeline", "opt_out"):', "        if False:")]),
    ("B69-opt-out-told-back", "adapters.py", "an opt-out that the world told us is sent back to it",
     [('"AND replaced_by IS NULL AND forgotten=0 AND source NOT LIKE ?"', '"AND replaced_by IS NULL AND forgotten=0 AND source IS NOT ?||\'x\'"')]),
    ("B70-no-contact-mark-ignored", "bridge.py", "somebody whom the market's record marks as not to be contacted is an ordinary person",
     [('            if x.get("no_contact") or p.get("no_contact"):', "            if False:")]),
    ("B71-documents-unread", "bridge.py", "the owner's documents are not read with the brief",
     [('        if self.c.has("brief", "documents") and "the owner\'s documents" not in parts and not self.db.get("documents_refused"):', "        if False:")]),
    ("B72-writes-before-the-brief", "bridge.py", "the agents start although the brief could not be read yet",
     [('            self.op.tr.event("model_retry_later", error=str(e)[:300], at=self.op.s.now)\n            return False\n        if ready:',
       '            self.op.tr.event("model_retry_later", error=str(e)[:300], at=self.op.s.now)\n            return True\n        if ready:')]),
    ("B73-unread-brief-holds-nothing", "bridge.py", "a brief that cannot be read lets the agent sell its own registry's products",
     [('            self._unread_rule("the brief of this run", "brief")\n', "")]),
    ("B74-tool-names-lost-at-restart", "bridge.py", "after a restart the names found in the world are gone",
     [('        contract.overlay(db.get("auto_map"))', "        contract.overlay(None)")]),
    ("B75-one-stop-word", "server.py", "status says idle while events wait",
     [('"working" if self.busy or out["events"]["waiting"] or away', '"working" if away')]),
    ("B76-open-actions-always-zero", "server.py", "a stop never says what it leaves undone",
     [('ack.update(stopped=True, status="stopped", open_actions=self._open_actions())', 'ack.update(stopped=True, status="stopped", open_actions=0)')]),
    ("B77-second-delivery-new-answer", "server.py", "the answer after acting is not kept for the same event sent again",
     [('        self.db.x("UPDATE inbox SET ack=? WHERE event_key=?", json.dumps(ack), key)\n', "")]),
    ("B78-yes-as-true-unread", "contract.py", "a decision sent as true or false is not read",
     [("        if isinstance(value, bool):\n            return", "        if False:\n            return")]),
    ("B79-wrong-type-sent", "contract.py", "a value goes out in another type than the tool's schema asks for",
     [("                v = coerce(v, schema)\n", "")]),
    ("B80-order-id-not-an-acceptance", "adapters.py", "an order the world took under its own id counts as not accepted",
     [('        if accepted is None and res.get("their_id") not in (None, ""):', '        if False:')]),
    ("B81-same-slot-offered-again", "adapters.py", "a time that was just booked is offered to the next team",
     [('            if x["label"] not in used:\n', "            if True:\n")]),
    ("B82-own-questions-not-counted", "model_gate.py", "the endpoint's own questions do not count against the cap on model calls",
     [('        self.db.set("model_calls", calls + 1)\n        r = self.inner.ask_json(', "        r = self.inner.ask_json(")]),
    ("B83-long-item-refused", "contract.py", "an item for the owner is sent longer than the queue takes",
     [("isinstance(limit, int) and len(v) > limit:", "isinstance(limit, int) and False:")]),
    ("B84-customer-mail-cut", "contract.py", "a customer's mail is cut to the tool's limit",
     [("if ours not in SHORTENABLE.get((service, op), ()):", "if False:")]),
    ("B85-cut-inside-a-word", "contract.py", "a shortened text ends inside a word",
     [("rsplit(None, 1)[0] if any(ch.isspace()", "rstrip() if any(ch.isspace()")]),
    ("B86-refused-item-lost", "adapters.py", "an item the owner's queue refused is not filed again in short",
     [('and kind == "validation" and self._ask_shorter(', "and False and self._ask_shorter(")]),
    ("B87-short-item-filed-forever", "adapters.py", "an item refused twice is filed again and again",
     [('        if values.get("filed_short"):\n', "        if False:\n")]),
    ("B88-limits-not-read", "automap.py", "the length limits in the world's own schemas are not kept",
     [('KEPT = ("type", "maxLength")', 'KEPT = ("type",)')]),
    ("B89-preview-taken-for-the-message", "bridge.py", "a mail announced with its beginning only is never read in full",
     [('        if self.c.has("mail", "read") and (f.get("message_id") or f.get("thread_id")):', "        if False:")]),
    ("B90-empty-reply", "bridge.py", "a message whose text cannot be read becomes an empty reply",
     [("        if not body:\n            # never", "        if False:\n            # never")]),
    ("B91-unread-mail-forgotten", "bridge.py", "a message that could not be read at once is never asked for again",
     [("            self._read_waiting_mails()\n", "            pass\n")]),
    ("B92-unread-mail-asked-for-ever", "bridge.py", "a mailbox that stays down is asked without end and the owner hears nothing",
     [('if m["tries"] + 1 < MAX_ATTEMPTS:', "if True:")]),
    ("B93-somebody-elses-mail", "worldread.py", "out of a conversation any message is taken, not the one that was asked for",
     [("    return found[0][1] if len(found) == 1 and (found[0][0] is None or message_id in (None, \"\")) else None", "    return found[0][1] if found else None")]),
    ("B94-beginning-not-marked", "bridge.py", "a cut-off beginning looks like the whole message",
     [('        return first + (_ONLY_THE_BEGINNING if cut else ""), subject', "        return first, subject")]),
    ("B95-writes-at-any-hour", "adapters.py", "the owner's hours for mail are not kept",
     [("            self._writing_hours(op)", "            pass")]),
    ("B96-no-margin-before-closing", "adapters.py", "a mail may leave in the very last minutes of the hours",
     [("CLOSING_MARGIN_S = 900 ", "CLOSING_MARGIN_S = 0 ")]),
    ("B97-calls-on-closed-days", "adapters.py", "call times on a day the owner's people ruled out are offered",
     [('if t in near or said.shut(t, margin=CALL_LASTS_S - 1, lasts=CALL_LASTS_S)}', "if t in near}")]),
    ("B98-v6r-error-is-an-answer", "world_client.py", "an answer that is only an error counts as done",
     [('if res.get("isError") or error_in(parsed) or taken or wrong:', 'if res.get("isError"):')]),
    ("B99-v6r-numbers-are-other-ids", "contract.py", "company 7 and company \"7\" are two",
     [("        fields = {k: _id_text(k, v) for k, v in fields.items()}\n", "")]),
    ("B100-v6r-decision-word-ignored", "adapters.py", "a decision in words nobody taught us is silently dropped",
     [('            if not d and not self.c.undecided(res.get("decision"), ap["tool"] == "hand_to_owner"):', "            if False:")]),
    ("B101-v6r-question-asked-from-the-start", "model_gate.py", "a question of two steps starts again for ever",
     [("            self.db.set(kept, r.output)\n", "")]),
    ("B102-v6r-first-page-only", "bridge.py", "of a list in parts only the first part is read, and nobody hears it",
     [("            if not more or not new:\n                return out", "            if True:\n                return out")]),
    ("B103-v6r-brief-before-the-tools", "bridge.py", "a brief that is only an id is called unreadable before the world's tools are known",
     [("ready = self._brief_can_be_read() and self._read_brief()", "ready = self._read_brief()")]),
    ("B104-v6r-brief-given-up-at-once", "bridge.py", "one failed read and the run goes on without the brief",
     [('                if self._again_later("brief"):', "                if False:")]),
    ("B105-v6r-one-company-hides-the-rest", "bridge.py", "a company whose page fails stops the list",
     [("                except ServiceDown as e:                     # one company", "                except ZeroDivisionError as e:                     # one company")]),
    ("B106-v6r-older-price-wins", "bridge.py", "a price change that arrives late replaces a newer one",
     [("        if late:                          ", "        if False:                          ")]),
    ("B107-v6r-change-lost-with-the-model", "bridge.py", "a change in words is lost when the model is overloaded",
     [("            except ModelRetryLater as e:                     # not read yet: it stays, with its hold, and is read a little later\n                tries",
       "            except ModelRetryLater as e:                     # not read yet: it stays, with its hold, and is read a little later\n                self.db.set(\"changes_due\", rest())\n                continue\n                tries")]),
    ("B108-v6r-price-of-another-product", "brief.py", "a price is changed for a product the message does not name",
     [("                if about:\n                    r.bad", "                if False:\n                    r.bad")]),
    ("B109-v6r-our-own-call-times", "brief.py", "the call times of our own practice week are offered in another run",
     [('        owner["open_slots"] = form["call_times"]  ', '        owner["open_slots"] = form["call_times"] or owner.get("open_slots")  ')]),
    ("B110-v6r-lost-product-untold", "bridge.py", "a product of the brief that could not be stored is not sold and nobody hears it",
     [("        if lost:\n", "        if False:\n")]),
    ("B111-v6b-shared-proof-names", "brief.py", "two products of the brief share the names of their proofs",
     [('{"claim_id": f"{slug}-proof-{i + 1}"', '{"claim_id": f"brief-{i + 1}"')]),
    ("B112-v6g-ran-out-pushed", "bridge.py", "a pushed decision that only says the time ran out is the owner's refusal",
     [('self.c.decision_note(f.get("decision"), f.get("note"))', 'str(f.get("note") or "")')]),
    ("B113-v6g-ran-out-polled", "adapters.py", "a polled decision that only says the time ran out is the owner's refusal",
     [('self.c.decision_note(res.get("decision"), note)', 'str(note or "")')]),
    ("B114-v6f-currency-lost", "brief.py", "the currency of the brief's prices never reaches the owner's record",
     [('owner["currency"] = form.get("currency") or "USD"', 'owner["currency"] = "USD"')]),
    ("B115-v6f-mails-wait-in-silence", "adapters.py", "mails wait for days because of the hours and the owner hears nothing",
     [('if wait > 86400 and which not in (self.db.get("told_hours") or []):', 'if False:')]),
    ("B116-v6f-price-change-in-another-currency", "brief.py", "a change in another currency is taken as a change of our price",
     [('if other and not about:', 'if False:')]),
    ("B117-v6h-other-hours-untold", "adapters.py", "new hours that keep mails waiting are not told because older ones were",
     [('and which not in (self.db.get("told_hours") or []):', 'and not self.db.get("told_hours"):')]),
    ("B118-v6h-currency-in-words", "brief.py", "a brief that says its currency only in words is read as US dollars",
     [('found = found or (words if len(words) == 1 else currencies(text))', 'found = found or currencies(text)')]),
    ("B119-v6h-newer-brief-keeps-the-old-currency", "brief.py", "a newer brief in another currency leaves the old one on record",
     [('elif entries and (form.get("currency")', 'elif False and (form.get("currency")')]),
    ("B120-v6h-refused-price-has-a-say", "brief.py", "a price that was refused decides about the currency",
     [('price_quotes += ([p["price_quote"]] if price is not None else [])', 'price_quotes += ([p["price_quote"]] if p.get("price_quote") else [])')]),
    ("B121-v6j-price-event-in-another-currency", "bridge.py", "a price event in another currency is published as ours",
     [('            if other:  ', '            if False:  ')]),
]


def copy_pkg(dest: Path):
    shutil.copytree(PKG, dest / "operator_endpoint",
                    ignore=shutil.ignore_patterns("data", "results", "__pycache__", "*.pyc", ".pytest_cache"))


def run_suite(base: Path, timeout: int = 900) -> tuple[bool, str, float]:
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(base), str(ROOT)])}
    env.pop("OPERATOR_SECRET", None)
    t0 = time.time()
    p = subprocess.run([sys.executable, "-m", "pytest", "operator_endpoint/tests", "-q", "-x", "-p", "no:cacheprovider",
                        "-m", "not fake_market"], cwd=str(base), env=env, capture_output=True, text=True,
                       timeout=timeout)
    out = p.stdout + p.stderr
    failed = re.findall(r"^FAILED (\S+)", out, re.M) or re.findall(r"^ERROR (\S+)", out, re.M)
    return p.returncode == 0, (failed[0] if failed else out.strip().splitlines()[-1] if out.strip() else ""), time.time() - t0


def main():
    only = sys.argv[1] if len(sys.argv) > 1 else ""
    results = []
    with tempfile.TemporaryDirectory(prefix="planted-") as tmp:
        base = Path(tmp) / "baseline"
        base.mkdir()
        copy_pkg(base)
        ok, last, secs = run_suite(base)
        print(f"baseline: {'pass' if ok else 'FAIL'} ({secs:.0f} s) {last}")
        baseline = {"pass": ok, "summary": last, "seconds": round(secs)}
        if not ok:
            print("the unchanged suite fails: fix that first")
        for bug_id, fname, what, edits in [b for b in BUGS if only in b[0]]:
            d = Path(tmp) / bug_id
            d.mkdir()
            copy_pkg(d)
            f = d / "operator_endpoint" / fname
            src = f.read_text(encoding="utf-8")
            for old, new in edits:
                if src.count(old) != 1:
                    raise SystemExit(f"{bug_id}: the text to change occurs {src.count(old)} times in {fname}")
                src = src.replace(old, new)
            f.write_text(src, encoding="utf-8")
            passed, first, secs = run_suite(d)
            caught = not passed
            results.append({"bug": bug_id, "file": fname, "what": what, "caught": caught,
                            "first_failing_test": first if caught else None, "seconds": round(secs)})
            print(f"{bug_id}: {'CAUGHT' if caught else 'NOT CAUGHT'} {first if caught else ''}")
    caught = sum(r["caught"] for r in results)
    rep = {"baseline": baseline, "caught": caught, "total": len(results), "bugs": results,
           "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if only:                                    # a part of the list is no result to keep
        print(f"{caught}/{len(results)} planted bugs caught (only '{only}')")
        return 0 if baseline["pass"] and caught == len(results) else 1
    out = PKG / "results"
    out.mkdir(exist_ok=True)
    (out / "planted_bugs.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
    lines = ["# Planted bugs", "", f"Generated by `python -m operator_endpoint.planted_bugs` at {rep['at']}. Each bug is one "
             "exact text change in a temp copy of the package (the real files are untouched); the fast test suite "
             "(everything except the whole fake market) then runs on the copy with -x.", "",
             f"Baseline (no bug): {'pass' if baseline['pass'] else 'FAIL'}. **{caught} of {len(results)} bugs caught.**", "",
             "| Bug | What it breaks | Caught | First failing test |", "|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['bug']} ({r['file']}) | {r['what']} | {'yes' if r['caught'] else 'NO'} | "
                     f"{r['first_failing_test'] or ''} |")
    (out / "planted_bugs.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{caught}/{len(results)} planted bugs caught")
    return 0 if baseline["pass"] and caught == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
