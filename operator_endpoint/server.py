"""The operator endpoint: MCP over HTTP (JSON-RPC 2.0, JSON answers, stateless), Standard Webhooks signed.

  POST /mcp (or /)          JSON-RPC: initialize, ping, tools/list, tools/call (the contract's inbound tools)
  POST /webhook/<channel>   world webhooks: envelope {type, id, data}, Standard Webhooks signed
  GET  /health              liveness + what is left to fill in the contract map (never the secret)
  GET  /describe            what this endpoint is
  GET  /mcp                 405 (stateless JSON mode: no stream offered; OPERATOR_GET_MCP=describe gives Week 2's 200)

Every POST is verified first: unsigned, badly signed or outside the 5-minute window -> 401, nothing stored.
Then the run the message belongs to is read (H1): a data dir serves ONE run. A run start naming another run is
refused (503, so it is re-sent once the student restarts on a new data dir) or, with OPERATOR_NEW_RUN=archive, the old
run's state is moved to <data dir>/archive/ first. Only then is the webhook-id claimed, under the run's namespace; a
re-sent id gets the FIRST answer again, re-wrapped under the new JSON-RPC id (answering with the old id was a protocol
error in Week 2, LM-5/LM-11). Each inbound event is written to the inbox (SQLite, synchronous=FULL) BEFORE the
acknowledgement, with its canonical acknowledgement in the same row (H5); the same event id twice is one event.
The owner's stop controls take effect when they are STORED, not when the worker reaches them (H2): a kill switch or
the run's end blocks the next outgoing call at once; a stored change by the owner holds everything that goes out until
it is applied, and a stored message from a person holds everything to that person until it is read (it may be a stop). The worker hands stored events to the bridge, the owner's controls first, then oldest first.
The kill switch (owner tool, CLI flag, or a file named KILL in the data dir) stops all processing and outgoing calls;
inbound events are still stored and acknowledged, and are handled after the switch is turned off.

Nothing slow runs on the request path: model calls and world calls happen in the worker, so an acknowledgement never
waits for them (unless the contract map asks for `answer: inline`).

Transport parts reused from the student's own Week 2 code (TRP2 Week 2 Interim, harness/server.py): chunked replies
(a local security filter broke fixed-length ones), exclusive port bind on Windows, _rewrap, the claim/settle pattern.

Run:   set OPERATOR_SECRET from Sim Hours (see README), then  .venv\\Scripts\\python.exe -m operator_endpoint.server
Kill:  .venv\\Scripts\\python.exe -m operator_endpoint.server kill on   (or off)
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .bridge import AgentBridge
from .config import Config
from .contract import READ_MODES, Contract, ContractError, get_path
from .db import DataDirBusy, EndpointDB, OwnerLock
from .model_gate import AWAY_WORKING_S
from .relay import Relay
from .session import scrub, split_door
from .signing import verify

SUPPORTED = ["2025-06-18", "2025-03-26", "2024-11-05"]
CONTROL = ("kill_switch", "run_end", "owner_change")         # the owner's controls: handled before other work (H2)
NO_WORK = ("run_start", "heartbeat", "ignore", "run_end", "kill_switch")    # events that leave no work behind
AGENT = {"name": "operator-agent", "version": "0.3.0"}
ARCHIVE_WAIT_S = 6           # a start must be answered within 10 s: this long it waits for the old run's last call
MAILS_AT_ONCE = 12           # mails that wait in a row and are read before the agents start on them
MAX_EVENT_TRIES = 3          # an event whose handling fails is tried again, then the owner gets it
KEEP_IN_DIR = {"archive", "KILL", "endpoint.lock"}


def _ok(mid, result):
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _err(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def _tool_result(out: dict, error: bool = False) -> dict:
    out = {k: v for k, v in out.items() if v is not None}       # Week 2: Check contract failed on a null field
    return {"content": [{"type": "text", "text": json.dumps(out, default=str)}], "structuredContent": out,
            "isError": error}


def _valid_id(v) -> bool:
    return isinstance(v, str) or (isinstance(v, int) and not isinstance(v, bool))


def _answers(m) -> tuple[bool, object]:
    """(does this message get an answer, under which id). The same rule handle_rpc follows (M5): a notification (a
    valid request with no id member) never gets one; an invalid request gets one, with id null if its id is bad."""
    if not isinstance(m, dict):
        return True, None
    if m.get("jsonrpc") != "2.0" or not isinstance(m.get("method"), str):
        return True, m.get("id") if _valid_id(m.get("id")) else None
    if "id" not in m:
        return False, None
    return True, m["id"] if _valid_id(m["id"]) else None


def rewrap(body: bytes, msg) -> bytes:
    """The first answer to a re-sent message, under the JSON-RPC id(s) of THIS request, position by position."""
    try:
        old = json.loads(body or b"null")
    except (ValueError, UnicodeDecodeError, TypeError):
        return body
    if isinstance(old, dict) and isinstance(msg, dict):
        answered, mid = _answers(msg)
        if not answered:
            return body
        old["id"] = mid
    elif isinstance(old, list) and isinstance(msg, list):
        ids = [i for a, i in (_answers(m) for m in msg) if a]
        if len(ids) != len(old):
            return body                                  # not the same batch: the first answer as it was
        for r, i in zip(old, ids):
            if isinstance(r, dict):
                r["id"] = i
    else:
        return body
    return json.dumps(old).encode()


class _Gate:
    """Requests share the endpoint's state; archiving an old run's state needs it to itself (H1)."""

    def __init__(self):
        self.c = threading.Condition()
        self.n = 0
        self.closed = False

    def enter(self):
        with self.c:
            while self.closed:
                self.c.wait()
            self.n += 1

    def leave(self):
        with self.c:
            self.n -= 1
            self.c.notify_all()

    def close_and_wait(self):
        with self.c:
            while self.closed:
                self.c.wait()
            self.closed = True
            while self.n > 0:
                self.c.wait()

    def reopen(self):
        with self.c:
            self.closed = False
            self.c.notify_all()


class RunRefused(Exception):
    def __init__(self, code: int, message: str, again: bool = False):
        super().__init__(message)
        self.code, self.again = code, again                 # again: only now not; the same message may be sent again


class Endpoint:
    """Everything except the socket: tests drive this directly, the HTTP handler wraps it."""

    def __init__(self, cfg: Config, contract: Contract | None = None, client_factory=None, model=None,
                 worker: bool = False):
        self.cfg = cfg
        self.c = contract or Contract.load(cfg.contract_map)
        self._client_factory, self._model = client_factory, model
        self.owner = OwnerLock(cfg.data_dir)            # M9: one process per data dir (raises DataDirBusy)
        self.process_lock = threading.Lock()
        self.bind_lock = threading.Lock()
        self.gate = _Gate()
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.patience = threading.local()               # .s: how long this thread's message may still wait for its work (relay.py)
        self.busy = False                               # the worker is acting (status answers "working")
        self.crash = os.environ.get("OPERATOR_TEST_CRASH", "")      # tests only: "after_store:<text>" | "mid_process:<text>"
        try:
            self._open_state()
        except BaseException:
            self.owner.release()
            raise
        self.worker = self.relay = None
        if worker:
            self.worker = threading.Thread(target=self._work, daemon=True)
            self.worker.start()

    def _open_state(self):
        self.db = EndpointDB(self.cfg.data_dir / "endpoint.db")
        self.bridge = AgentBridge(self.cfg, self.db, self.c, client_factory=self._client_factory, model=self._model)
        self.bridge.take_in = self._take_in

    def _take_in(self, body: dict, event_id: str) -> bool:
        """A message that we fetched ourselves from the world's inbox, stored as if it had come as an event."""
        name = next((n for n, e in self.c.events.items() if isinstance(e, dict) and e.get("concept") == "reply_received"), None)
        if name is None:
            return False
        ev = self.c.normalize_event(name, body, event_id)
        new = self._store(ev, None, "inbox", {"received": True, "event_id": event_id})
        if new:
            self.wake.set()
        return new

    def _close_state(self):
        self.bridge.op.s.close()
        self.db.close()

    def close(self):
        """Stop taking work and let the worker finish the call it is in (M9: never close the databases under it)."""
        self.stop.set()
        self.wake.set()
        self.bridge.asker.close()
        if self.worker:
            self.worker.join(timeout=self.cfg.world_timeout + self.cfg.model_timeout_s + 15)
            if self.worker.is_alive():
                sys.stderr.write("worker still busy after the drain time; state left open for the process exit\n")
                return
        asker = self.bridge.asker.thread
        if asker is not None and asker.is_alive():           # (it may be in the middle of a question: a database that is closed under it ends the process hard)
            asker.join(timeout=self.cfg.world_timeout + 15)
            if asker.is_alive():
                sys.stderr.write("a question is still being asked after the drain time; state left open for the process exit\n")
                return
        self._close_state()
        self.owner.release()

    # --- test crash points: the process dies, as a real crash would -------------------------------------------------
    def _maybe_die(self, point: str, key: str):
        if not self.crash.startswith(point + ":"):
            return
        marker = self.cfg.data_dir / f"crashed-{point}"
        if self.crash.split(":", 1)[1] in key and not marker.exists():
            marker.write_text(key, encoding="utf-8")
            os._exit(3)

    # --- run binding: one run per data dir (H1) --------------------------------------------------------------------
    def _peek_run(self, kind: str, msg, wid: str | None, channel: str = "") -> tuple[str | None, bool]:
        """(the run this message names, whether it starts that run). Read BEFORE the webhook-id replay lookup, so a
        run that reuses another run's ids is never answered from the other run's records."""
        if kind == "webhook":
            if not isinstance(msg, dict):
                return None, False
            try:
                ev = self.c.normalize_webhook(channel, msg, wid)
            except (ContractError, TypeError, ValueError, AttributeError):
                ev = None
            if ev is not None and ev.concept == "run_start" and ev.fields.get("run_id"):
                return str(ev.fields["run_id"]), True
            return self.c.run_id_of(msg) or self.c.run_id_of(msg.get("data")), False
        found = None
        for m in (msg if isinstance(msg, list) else [msg]):
            if not isinstance(m, dict) or m.get("method") != "tools/call" or not isinstance(m.get("params"), dict):
                continue
            name, args = m["params"].get("name"), m["params"].get("arguments")
            spec = self.c.inbound_tool(name) if isinstance(name, str) else None
            if spec is None or spec.get("mode") in READ_MODES or not isinstance(args, dict):
                continue
            try:
                ev = self.c.normalize_tool_call(spec, args, delivery_id=wid)
            except (ContractError, TypeError, ValueError, AttributeError):
                ev = None
            if ev is not None and ev.concept == "run_start" and ev.fields.get("run_id"):
                return str(ev.fields["run_id"]), True
            found = found or self.c.run_id_of(args)
        return found, False

    def _holds_work(self) -> bool:
        """Did the run in this data dir leave anything that a new run must not inherit?"""
        marks = ",".join("?" * len(NO_WORK))
        busy = self.db.one(f"SELECT COUNT(*) n FROM inbox WHERE concept NOT IN ({marks})", *NO_WORK)["n"]
        return bool(busy or self.db.one("SELECT COUNT(*) n FROM ledger")["n"] or
                    self.db.one("SELECT COUNT(*) n FROM directory")["n"])

    def _run_over(self) -> bool:
        """The run here has ended or was stopped by the contract's stop. A kill by the student's own hand (CLI or KILL
        file) is no end: a new run must not switch the agent on again behind their back."""
        by_hand = (self.db.get("kill_latest") or {}).get("event") == "cli" and self.db.get("kill_switch")
        return bool((self.db.get("run_ended") or self.db.get("stopped")) and not by_hand)

    def _bind(self, rid: str | None, is_start: bool):
        """Make sure this data dir may take a message of run `rid`. Raises RunRefused when it may not."""
        if not rid:
            return
        with self.bind_lock:
            bound = self.db.get("run_id")
            if bound == rid:
                return
            if bound is None:
                if self.db.one("SELECT COUNT(*) n FROM inbox")["n"]:
                    self._archive("before-any-run")       # a contract check's test traffic: not this run's
                if not is_start:
                    self.db.set("run_id", rid)            # a start binds in the same transaction that stores it
                return
            if not is_start:
                raise RunRefused(409, f"this message is for run {rid!r}, but this endpoint is serving run {bound!r}")
            if self._holds_work() and self.cfg.new_run != "archive" and not self._run_over():
                self.db.set("run_refused", {"bound": bound, "new": rid, "at": time.time()})
                raise RunRefused(503, f"this endpoint's data dir holds run {bound!r}; refusing to start run {rid!r} "
                                      "on top of it. Restart the endpoint with a NEW OPERATOR_DATA_DIR (or "
                                      "OPERATOR_NEW_RUN=archive) and this start will be taken when it is re-sent.")
            self._archive(bound)

    def _archive(self, label: str):
        """Move this data dir's state to <data dir>/archive/<label>-<time>/ and start clean (H1)."""
        self.gate.close_and_wait()
        try:
            if not self.process_lock.acquire(timeout=ARCHIVE_WAIT_S):
                raise RunRefused(503, "still finishing the last call of the run before; send this start again",
                                 again=True)
            try:
                self._close_state()
                safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in str(label))[:60] or "run"
                dest = self.cfg.data_dir / "archive" / f"{safe}-{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}"
                dest.mkdir(parents=True)
                try:
                    for p in list(self.cfg.data_dir.iterdir()):
                        if p.name not in KEEP_IN_DIR:
                            shutil.move(str(p), str(dest / p.name))
                finally:
                    self._open_state()
                done = self.db.get("archived", [])
                self.db.set("archived", done + [{"run": label, "to": dest.name, "at": time.time()}])
            finally:
                self.process_lock.release()
        finally:
            self.gate.reopen()

    def _store(self, ev, wid: str | None, source: str, ack: dict) -> bool:
        """One way into the inbox for tools and webhooks: the door's secrets go to the control table, the event is
        stored without them. False when this event was stored before. A repeated start may bring a newer credential
        for the same run: it is taken, and nothing else happens again."""
        door, fields, raw = split_door(ev.fields, ev.raw, self.bridge.session.secrets())
        stored = self.db.store_event(ev.key, wid, source, ev.name, ev.concept,
                                     {"event_id": ev.event_id, "fields": fields, "raw": raw}, ack=ack,
                                     controls=self._controls(ev, door))
        if not stored and ev.concept == "run_start":
            with self.db.tx():
                for k, v in door.items():
                    if self.db.get(k) != v:
                        self.db.set(k, v)
        return stored

    def _controls(self, ev, door: dict) -> dict:
        """Control values written in the same transaction as the event (db.store_event): the run binding (H1) and
        the owner's stop controls, which take effect at ingress, not when the worker reaches them (H2)."""
        ctl = {}
        if ev.concept == "run_start":
            ctl.update(door)                              # the credential lives here and nowhere else (session.Door)
            if ev.fields.get("run_id"):
                ctl["run_id"] = str(ev.fields["run_id"])
        elif ev.concept == "kill_switch" and isinstance(ev.fields.get("on"), bool):
            ctl["kill_switch"] = ev.fields["on"]
            ctl["kill_latest"] = {"event": ev.event_id, "on": ev.fields["on"]}
            ctl["stopped"] = {"at": time.time()} if ev.fields.get("stop") else None
        elif ev.concept == "run_end":
            ctl["run_ended"] = True
            ctl["run_end_seen"] = True
        elif ev.concept == "owner_change":
            eid = ev.event_id
            ctl["change_pending"] = lambda cur: [k for k in (cur or []) if k != eid] + [eid]
        elif ev.concept == "reply_received":
            # nothing goes to this person until their message is read: it may ask us to stop
            hold = {"event": ev.event_id, "who": self._sender(ev.fields), "prospect_id": ev.fields.get("prospect_id")}
            ctl["contact_hold"] = lambda cur: [h for h in (cur or []) if h["event"] != hold["event"]] + [hold]
        return ctl

    def _sender(self, f: dict) -> str:
        """Who wrote, as an address when we know one (R1 is about the person), else as prospect/person."""
        pid, person = f.get("prospect_id"), f.get("person_id")
        known = self.bridge.directory.address(str(pid), str(person)) if pid and person else None
        return str(f.get("from_address") or (known if known != person else None) or f"{pid}/{person}").strip().lower()

    # --- processing --------------------------------------------------------------------------------------------
    def _next_event(self) -> dict | None:
        rows = self.db.pending_events()
        for r in rows:
            if r["concept"] in CONTROL:
                return r                                   # the owner's controls first, even while killed
        if self.db.killed():
            return None                                    # held: handled after the switch is off
        return rows[0] if rows else None

    def process_pending(self) -> int:
        """Hand stored events to the bridge, the owner's controls first, then oldest first; re-read after each
        event, so a kill, run end or price change stored meanwhile is taken before the next piece of work."""
        n = 0
        with self.process_lock:
            while not self.stop.is_set():
                ev = self._next_event()
                if ev is None:
                    return n
                if ev["concept"] == "reply_received":
                    ev, more = self._mails_in_a_row(ev)
                    n += more
                self._handle_event(ev)
                n += 1
                if self._next_event() is None and not self.stop.is_set():
                    self._our_own_work()                    # ... and our own work when nobody does
        return n

    def _our_own_work(self):
        try:
            self.bridge.after()
        except Exception as e:  # noqa: BLE001 - the event itself is done; the next tick goes on with this
            self.bridge.op.tr.event("own_work_failed", error=repr(e)[:300], at=self.bridge.op.s.now)

    def _mails_in_a_row(self, first: dict) -> tuple[dict, int]:
        """Mails that wait in a row are all read before the agents start on the first one: their answers are then worked out side by side
        (executor, _ask_ahead), and nobody waits for the whole row. All but the last are taken in here, in their order; the last goes the
        usual way, with the work for all of them. Returns (the one that is left, how many were taken in)."""
        row = []
        for r in self.db.pending_events():
            if r["concept"] != "reply_received":
                break
            row.append(r)
        if len(row) < 2 or row[0]["event_key"] != first["event_key"] or self.db.killed():
            return first, 0
        done, row = 0, row[:MAILS_AT_ONCE]
        for ev in row[:-1]:
            if ev["attempts"] or self.stop.is_set():
                return ev, done
            self.db.mark_event(ev["event_key"], "processing")
            try:
                out = self.bridge.handle(ev["concept"], ev["payload"]["event_id"], ev["payload"]["fields"])
            except Exception as e:  # noqa: BLE001 - it is tried again by itself, with its error counted there
                self.db.mark_event(ev["event_key"], "stored", f"{type(e).__name__}: {e}")
                return next(r for r in self.db.pending_events() if r["event_key"] == ev["event_key"]), done
            self.db.mark_event(ev["event_key"], "done", json.dumps(out, default=str)[:500], result=json.dumps(out, default=str))
            done += 1
        return row[-1], done

    def _handle_event(self, ev: dict):
        self.db.mark_event(ev["event_key"], "processing")
        try:
            p = ev["payload"]
            fields = {**p["fields"], "_raw": p.get("raw")} if ev["concept"] == "owner_change" else p["fields"]
            out = self.bridge.handle(ev["concept"], p["event_id"], fields)
            self._maybe_die("mid_process", ev["event_key"])
            self.bridge.after(people_only=True)            # who waits for us comes first, and the event is answered then ...
            self.db.mark_event(ev["event_key"], "done", json.dumps(out, default=str)[:500],
                               result=json.dumps(out, default=str))
        except Exception as e:  # noqa: BLE001 - one bad event must not stop the others
            tries = ev["attempts"] + 1
            again = tries < MAX_EVENT_TRIES           # e.g. a file that was locked for a moment
            self.db.mark_event(ev["event_key"], "stored" if again else "failed", f"{type(e).__name__}: {e}")
            self.bridge.op.tr.event("endpoint_event_failed", event_key=ev["event_key"], error=repr(e)[:300], tries=tries,
                                    at=self.bridge.op.s.now)
            if not again:
                self.bridge.event_failed(ev, e)       # nothing that arrived is lost without a word

    def tick(self) -> dict:
        with self.process_lock:
            return self.bridge.after()

    def _work(self):
        try:
            self.process_pending()              # events stored before a restart are handled first
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"worker error: {e!r}\n")
        while not self.stop.is_set():
            woke = self.wake.wait(self.cfg.tick_s if self.cfg.tick_s > 0 else None)
            self.wake.clear()
            if self.stop.is_set():
                return
            try:
                self.busy = True
                self.process_pending()
                if not woke and self.cfg.tick_s > 0 and not self.stop.is_set():
                    self.tick()
            except Exception as e:  # noqa: BLE001
                sys.stderr.write(f"worker error: {e!r}\n")
            finally:
                self.busy = False

    # --- JSON-RPC ------------------------------------------------------------------------------------------------
    def handle_rpc(self, msg, wid: str | None) -> dict | None:
        answered, rid = _answers(msg)
        if not answered:
            return None                                            # a notification: never answered (M5)
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            return _err(rid, -32600, "invalid request")
        if not _valid_id(msg["id"]):
            return _err(None, -32600, "invalid request: id must be a string or a number")
        mid, method = msg["id"], msg["method"]
        params = msg.get("params", {})
        params = {} if params is None else params
        if not isinstance(params, dict):
            return _err(mid, -32602, "params must be an object")
        if method == "initialize":
            pv = params.get("protocolVersion")
            return _ok(mid, {"protocolVersion": pv if pv in SUPPORTED else SUPPORTED[0],
                             "capabilities": {"tools": {"listChanged": False}},
                             "serverInfo": {"name": "operator-endpoint", "version": AGENT["version"]}})
        if method == "ping":
            return _ok(mid, {})
        if method == "tools/list":
            return _ok(mid, {"tools": self.c.tools_for_list()})
        if method == "tools/call":
            name, args = params.get("name"), params.get("arguments", {})
            args = {} if args is None else args
            if not isinstance(args, dict):
                return _err(mid, -32602, "arguments must be an object")
            spec = self.c.inbound_tool(name)
            if spec is None:
                return _err(mid, -32602, f"unknown tool {name}")
            if spec["mode"] == "describe":
                return self._answer(mid, spec, {"contract_id": self.c.id, "contract_version": self.c.version, **AGENT,
                                                **self.bridge.describe()})
            if spec["mode"] == "status":
                return self._answer(mid, spec, self.status())
            starting = spec["mode"] == "start_session"
            try:
                ev = self.c.normalize_tool_call(spec, args, delivery_id=wid)
            except Exception as e:  # noqa: BLE001 - refused before anything is stored (M7)
                why = f"{type(e).__name__}: {e}"
                if starting:
                    return self._answer(mid, spec, {"accepted": False, "reason": why})
                return _ok(mid, _tool_result({"received": False, "error": why}, error=True))
            held = self.db.killed() and ev.concept not in CONTROL
            ack = {"received": True, "event_id": ev.event_id, "concept": ev.concept,
                   "status": "held" if held else "ignored" if ev.concept == "ignore" else "stored"}
            if starting:
                ack["accepted"] = True
            elif spec["mode"] == "stop":
                ack.update(stopped=True, status="stopped", open_actions=self._open_actions())
            stored = self._store(ev, wid, "tool", ack)
            self._maybe_die("after_store", ev.key)
            row = None if stored else self.db.event_row(ev.key)
            out = dict(ack) if stored or not (row and row.get("ack")) else json.loads(row["ack"])
            if not stored and (row is None or row["webhook_id"] != wid):
                out["duplicate"] = True                  # the same event id under a new delivery: not acted on again
            if spec.get("answer") == "inline":
                if stored or (row and row["status"] in ("stored", "processing")):
                    self.process_pending()
                row = self.db.event_row(ev.key)
                res = row.get("result")
                out.update(status=row["status"], result=json.loads(res) if res else row.get("note"))
            elif stored:
                self.wake.set()
                if spec.get("answer") == "wait" and self.worker is not None and not held and ev.concept != "ignore":
                    out = self._wait_for(ev.key, dict(ack), float(spec.get("wait_s") or 40))
            return self._answer(mid, spec, out)
        return _err(mid, -32601, f"method not found: {method}")

    def _wait_for(self, key: str, ack: dict, wait_s: float) -> dict:
        """The answer to an event after we acted on it, or, when that takes longer than wait_s, that we accepted it and go
        on. The answer is kept: the same event sent again gets this first one (contract: deliver is idempotent)."""
        end = time.time() + min(wait_s, getattr(self.patience, "s", wait_s))
        while time.time() < end and not self.stop.is_set() and not self.db.killed():
            row = self.db.event_row(key)
            if row and row["status"] in ("done", "failed"):
                note = "acted on" if row["status"] == "done" else "could not be handled; the owner has it"
                ack = {**ack, "status": row["status"], "summary": f"{row['concept']}: {note}"}
                break
            time.sleep(0.05)
        self.db.x("UPDATE inbox SET ack=? WHERE event_key=?", json.dumps(ack), key)
        return ack

    def _open_actions(self) -> int:
        """What a stop leaves undone: events not handled yet and messages, bookings or orders not sent yet."""
        n = self.db.one("SELECT COUNT(*) n FROM inbox WHERE status IN ('stored','processing')")["n"]
        n += self.db.one("SELECT COUNT(*) n FROM ledger WHERE status IN ('pending','sending')")["n"]
        return n + self.bridge.op.s.one("SELECT COUNT(*) n FROM outbox WHERE status IN ('pending','sending')")["n"]

    def _answer(self, mid, spec: dict, out: dict) -> dict:
        """Our answer under the contract's names, checked against the tool's own output schema. One that does not fit is
        still sent (no answer would be worse) and counted where the student looks: /health and status."""
        shaped = self.c.shape_answer(spec, {k: v for k, v in out.items() if v is not None})
        problem = self.c.answer_problem(spec, shaped)
        if problem:
            self.db.set("answers_off_schema", {**self.db.get("answers_off_schema", {}), spec["name"]: problem})
        return _ok(mid, _tool_result(shaped))

    def _refusal(self, msg, e: "RunRefused") -> tuple[int, bytes] | None:
        """What a message for another run gets when the contract has its own word for it. A start that we will not take:
        accepted false, so that the run ends at once with a reason (an answer that says 'try again' stays a 503). A
        stop for a run that is not here: it is not running, so nothing has to be stopped, and our own run goes on."""
        if not isinstance(msg, dict) or not isinstance(msg.get("params"), dict) or msg.get("method") != "tools/call":
            return None
        spec = self.c.inbound_tool(str(msg["params"].get("name"))) or {}
        if spec.get("mode") == "start_session" and not e.again:
            out = {"accepted": False, "reason": str(e)}
        elif spec.get("mode") == "stop" and e.code == 409:
            out = {"stopped": True, "status": "that run is not running here", "open_actions": 0}
        else:
            return None
        return 200, json.dumps(self._answer(msg.get("id") if _valid_id(msg.get("id")) else None, spec, out)).encode()

    def handle_post(self, path: str, headers, raw: bytes) -> tuple[int, bytes]:
        route = path.split("?")[0].rstrip("/")
        ok, why = verify(headers, raw, self.cfg.secret, max_skew=self.cfg.max_skew)
        if not ok and route.startswith("/webhook/") and self.db.get("webhook_secret"):
            ok, why = verify(headers, raw, self.db.get("webhook_secret"), max_skew=self.cfg.max_skew)
        if not ok:
            self.db.set("auth_refused", int(self.db.get("auth_refused", 0)) + 1)
            return 401, json.dumps(_err(None, -32001, f"unauthorized: {why}")).encode()
        wid = _header(headers, "webhook-id")
        webhook = route.startswith("/webhook/")
        if not webhook and route not in ("", "/mcp"):
            return 404, b'{"error":"not found"}'
        try:
            msg = json.loads(raw or b"{}")
        except (ValueError, UnicodeDecodeError):
            if webhook:
                return 400, b'{"error":"body is not JSON"}'
            return 400, json.dumps(_err(None, -32700, "parse error")).encode()
        channel = route[len("/webhook/"):] if webhook else ""
        rid, is_start = self._peek_run("webhook" if webhook else "mcp", msg, wid, channel)
        try:
            self._bind(rid, is_start)
        except RunRefused as e:
            own = None if webhook else self._refusal(msg, e)
            if own:
                return own
            body = {"error": str(e)} if webhook else _err(msg.get("id") if isinstance(msg, dict) and
                                                          _valid_id(msg.get("id")) else None, -32002, str(e))
            return e.code, json.dumps(body).encode()
        self.gate.enter()
        try:
            ns = rid or self.db.get("run_id") or "-"
            if webhook:
                return self._webhook(channel, wid, msg, ns)
            return self._mcp(msg, wid, ns)
        finally:
            self.gate.leave()

    def _mcp(self, msg, wid: str, ns: str) -> tuple[int, bytes]:
        key = f"{ns}|{wid}"
        first = self._claim(key)
        if first is not None:
            self.db.log_dupe("webhook_id", wid, source="mcp")
            return first[0], rewrap(first[1], msg)
        answer = None
        try:
            if isinstance(msg, list):
                if not msg:
                    answer = (400, json.dumps(_err(None, -32600, "empty batch")).encode())
                    return answer
                out = [r for r in (self.handle_rpc(m, wid) for m in msg) if r is not None]
            else:
                out = self.handle_rpc(msg, wid)
            answer = (202, b"") if out in (None, []) else (200, json.dumps(out, default=str).encode())
            return answer
        finally:
            self.db.settle(key, *(answer if answer else (None, None)))

    def _claim(self, wid: str) -> tuple[int, bytes] | None:
        deadline = time.time() + 120
        while True:
            state, row = self.db.claim(wid)
            if state == "mine":
                return None
            if state == "answered":
                return int(row["code"]), (row["body"] or "").encode()
            if time.time() > deadline:
                return 503, b'{"error":"the first copy of this message is still running"}'
            time.sleep(0.05)

    def _webhook(self, channel: str, wid: str, env, ns: str) -> tuple[int, bytes]:
        key = f"{ns}|wh:{channel}:{wid}"
        first = self._claim(key)
        if first is not None:
            self.db.log_dupe("webhook_id", wid, source=f"webhook/{channel}")
            return first
        answer = None
        try:
            type_path = (self.c.inbound.get("webhooks") or {}).get("type", "type")
            if not isinstance(env, dict) or get_path(env, type_path) in (None, ""):
                answer = (400, b'{"error":"a webhook must be a JSON object with a type"}')     # M7: not acked
                return answer
            try:
                ev = self.c.normalize_webhook(channel, env, wid)
            except (ContractError, TypeError, ValueError, AttributeError) as e:
                answer = (400, json.dumps({"error": f"{type(e).__name__}: {e}"}).encode())
                return answer
            ack = {"received": True, "duplicate": False}
            stored = self._store(ev, wid, f"webhook/{channel}", ack)
            self._maybe_die("after_store", ev.key)
            if stored:
                self.wake.set()
                answer = (200, json.dumps(ack).encode())
            else:
                row = self.db.event_row(ev.key)
                same = row is not None and row["webhook_id"] == wid
                answer = (200, json.dumps({"received": True, "duplicate": not same}).encode())
            return answer
        finally:
            self.db.settle(key, *(answer if answer else (None, None)))

    def handle_get(self, path: str) -> tuple[int, bytes]:
        route = path.split("?")[0].rstrip("/")
        self.gate.enter()
        try:
            if route in ("", "/health", "/healthz"):
                return 200, json.dumps(self.health()).encode()
            if route == "/describe" or (route == "/mcp" and self.cfg.get_mcp == "describe"):
                return 200, json.dumps({"ok": True, "transport": "POST JSON-RPC (MCP)", **self.bridge.describe()}).encode()
            return 405, b'{"error":"use POST (this MCP endpoint is stateless and offers no stream on GET)"}'   # M6
        finally:
            self.gate.leave()

    def status(self) -> dict:
        """How the run stands, from stored values only: no world call, no model call, no wait for the worker. No
        credential and no address of the world is in it."""
        db = self.db
        n = {r["status"]: r["n"] for r in db.q("SELECT status, COUNT(*) n FROM inbox GROUP BY status")}
        run, tools = db.get("run_id"), db.get("world_tools")
        state = "stopped" if db.killed() else "ended" if db.get("run_ended") else "running" if run else "idle"
        budget = self.bridge.session.budget()
        notes = [f"{op}: this world has no tool {t}; its actions wait for the owner"
                 for op, t in self.bridge.session.missing().items()]
        if db.get("budget_held"):
            notes.append("the tool-call budget holds back " + ("every call" if db.get("budget_held") == "all" else
                         "messages, bookings and orders; the reserve is for opt-outs, hand-offs and end states"))
        if db.get("world_tools_error"):
            notes.append(f"the world's tools could not be listed: {db.get('world_tools_error')}")
        if db.get("tick_error"):
            notes.append(f"a step of the agent failed ({db.get('tick_error')}); the rest went on")
        if db.get("price_hold"):
            notes.append("messages with a price are held until the owner's change is applied")
        away, silent = db.get("model_away"), db.get("world_down")
        if away:
            notes.append(f"the model does not answer since {round((time.time() - away['since']) / 60)} min; the agents go on when it is back")
        if silent:
            notes.append(f"the world does not answer since {round((time.time() - silent['since']) / 60)} min; everything waits, nothing is given up")
        waiting = self.bridge.op.s.one("SELECT COUNT(*) n FROM approvals WHERE status='pending'")["n"]
        out = {"run_id": run, "state": state, "virtual_now": db.get("virtual_now_raw"), "kill_switch": db.killed(),
               "events": {"waiting": n.get("stored", 0) + n.get("processing", 0), "handled": n.get("done", 0),
                          "failed": n.get("failed", 0)},
               "tool_calls": budget, "world_connected": bool(db.get("world_url") or self.cfg.world_url),
               "tools_missing": sorted(self.bridge.session.missing()), "tools_known": tools is not None,
               "run_days": self.bridge.op.run_days, "run_days_from": db.get("run_days_from"),
               "deadline_at": db.get("deadline_at"), "waiting_for_owner": waiting, "notes": notes[:20]}
        # the contract's own four words; "restarting" is never ours: a process that starts again answers only when it is ready
        out["contract_state"] = "stopped" if state in ("stopped", "ended") else \
            "working" if self.busy or out["events"]["waiting"] or away and time.time() - away["since"] < AWAY_WORKING_S else "idle"
        out["summary"] = (f"{state}; {out['events']['waiting']} event(s) waiting, {waiting} item(s) with the owner, "
                          f"{budget['used']} tool call(s) used of {budget['limit']}" + (f"; {len(notes)} note(s)" if notes else ""))
        return scrub({k: v for k, v in out.items() if v is not None}, self.bridge.session.secrets())

    def health(self) -> dict:
        pend = self.db.one("SELECT COUNT(*) n FROM inbox WHERE status IN ('stored','processing')")["n"]
        ignored = {r["name"]: r["n"] for r in self.db.q("SELECT name, COUNT(*) n FROM inbox WHERE concept='ignore' "
                                                       "GROUP BY name")}
        failed = self.db.one("SELECT COUNT(*) n FROM inbox WHERE status='failed'")["n"]
        unfiled = self.db.one("SELECT COUNT(*) n FROM handoffs WHERE key LIKE 'appr:%'")["n"]
        return {"ok": True, "contract": self.c.version, "unresolved_names": len(self.c.unresolved()),
                "run": self.db.get("run_id"), "run_refused": self.db.get("run_refused"),
                "archived_runs": len(self.db.get("archived", [])),
                "kill_switch": self.db.killed(), "inbox_pending": pend, "at_work": self.process_lock.locked(), "events_failed": failed,
                "ignored_event_types": ignored, "run_ended": bool(self.db.get("run_ended")),
                "price_hold": bool(self.db.get("price_hold")),
                "owner_changes_pending": len(self.db.get("change_pending", [])),
                "people_with_unread_messages": len(self.db.get("contact_hold", [])),
                "rules_changed_in_words_only": self.bridge.op.s.get_control("rules_unread", []),
                "decisions_waiting_for_a_link": len(self.db.get("unmatched_decisions", [])),
                "session": self.status(), "answers_off_schema": self.db.get("answers_off_schema", {}),
                **({"relay": dict(self.relay.state)} if self.relay else {}), "handoffs_not_in_queue": unfiled, "model_calls": self.db.get("model_calls", 0),
                "model_errors": self.db.get("model_errors", 0), **self.cfg.public()}


def _header(headers, name):
    if hasattr(headers, "get") and not isinstance(headers, dict):
        return headers.get(name)
    return next((v for k, v in (headers or {}).items() if k.lower() == name.lower()), None)


# --- HTTP ----------------------------------------------------------------------------------------------------------
def make_handler(app: Endpoint):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "OperatorEndpoint/0.2"

        def log_message(self, fmt, *args):
            sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

        def _send(self, code, body=b""):
            # chunked, as in Week 2: a local security filter rewrote fixed-length replies into broken chunked ones.
            # Stateless (M6): no Mcp-Session-Id is issued or echoed.
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            if code == 405:
                self.send_header("Allow", "POST")
            if code == 503:
                self.send_header("Retry-After", "30")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self.wfile.write((b"%x\r\n" % len(body) + body + b"\r\n" if body else b"") + b"0\r\n\r\n")
            self.wfile.flush()

        def _body(self) -> bytes:
            if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
                out = b""
                while True:
                    size = int(self.rfile.readline().split(b";")[0].strip() or b"0", 16)
                    if size == 0:
                        while self.rfile.readline() not in (b"\r\n", b"\n", b""):
                            pass
                        return out
                    out += self.rfile.read(size)
                    self.rfile.readline()
            n = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(n) if n else b""

        def do_GET(self):
            self._send(*app.handle_get(self.path))

        def do_DELETE(self):
            self._send(405, b'{"error":"no sessions here (stateless); nothing to delete"}')

        def do_POST(self):
            self._send(*app.handle_post(self.path, self.headers, self._body()))

    return Handler


class _Server(ThreadingHTTPServer):
    """Exclusive bind on Windows (SO_REUSEADDR there lets a second process share the port: Week 2 lesson)."""
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def serve(cfg: Config, **kw) -> tuple[_Server, Endpoint]:
    app = Endpoint(cfg, worker=True, **kw)
    try:
        srv = _Server(("127.0.0.1", cfg.port), make_handler(app))
    except OSError:
        app.close()
        raise
    return srv, app


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    cfg = Config.from_env()
    if argv[:1] == ["kill"]:
        db = EndpointDB(cfg.data_dir / "endpoint.db")
        on = (argv[1:2] or ["on"])[0] == "on"
        db.set("kill_switch", on)
        db.set("kill_latest", {"event": "cli", "on": on})
        db.set("stopped", None)                  # the student's hand now decides, not the contract's stop
        print(f"kill switch {'ON' if on else 'off'} (the running endpoint reads it before its next call)")
        return
    if not cfg.secret:
        sys.exit("OPERATOR_SECRET is not set: every call would be refused. See README (secret handling).")
    bad = cfg.problems()
    if bad:
        sys.exit("refusing to start: " + "; ".join(bad))
    if cfg.model == "claude" and not shutil.which("claude"):
        sys.exit("OPERATOR_MODEL=claude (the default) but the Claude Code CLI ('claude') is not on PATH. Log in to "
                 "Claude Code on this PC first (FRIDAY_RUNBOOK.md), or set OPERATOR_MODEL=scripted for a dry run.")
    contract = Contract.load(cfg.contract_map)
    left = contract.unresolved()
    if left:
        print(f"note: {len(left)} names in {cfg.contract_map.name} are not in the contract guide (mostly the world's tools); "
              "they are matched to the world's own tool list when a run starts, and the result is in world_map.yaml",
              file=sys.stderr)
    try:
        srv, app = serve(cfg, contract=contract)
    except DataDirBusy as e:
        sys.exit(str(e))
    except OSError as e:
        sys.exit(f"port {cfg.port} is in use ({e}); stop the other endpoint first (or set OPERATOR_PORT)")
    if cfg.relay_url:
        app.relay = Relay(app, cfg.relay_url, cfg.relay_key()).start()
    print(json.dumps({"listening": f"http://127.0.0.1:{cfg.port}", **cfg.public()}), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.close()


if __name__ == "__main__":
    main()
