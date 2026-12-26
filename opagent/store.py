"""Durable state in one SQLite file: events, checkpointed steps and actions, the outbox, approvals, pipeline,
memory, forecasts, audit log and control flags.

Exactly once: every outgoing message and pilot order is an outbox row with an idempotency key derived from the
step and action slot (not from model output), written BEFORE it is sent. Each attempt is recorded ('sending') before
the call, so after a crash a row whose outcome is unknown is looked up at the provider by its key before any resend
(executor.flush_outbox); it does not rely on the provider dropping a repeated key.

Outbox status: pending (to send) -> sending (an attempt is under way or its outcome is unknown) -> sent; or
cancelled (opt-out), dead (refused, or still failing after the attempt cap: set aside, the owner is told) or
unknown (outcome unknown and the provider offers no lookup: never re-sent blind, the owner is told).
"""
from __future__ import annotations

import json
import hashlib
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from .redact import redact

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL, due_at REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', created_at REAL NOT NULL, done_at REAL, note TEXT, tries INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS duplicates (event_id TEXT, seen_at REAL, payload TEXT);
CREATE TABLE IF NOT EXISTS steps (
  step_id TEXT PRIMARY KEY, event_id TEXT, agent TEXT, status TEXT NOT NULL, plan TEXT,
  started_at REAL, finished_at REAL);
CREATE TABLE IF NOT EXISTS actions (
  step_id TEXT, idx INTEGER, tool TEXT, args TEXT, tier TEXT, decision TEXT, reasons TEXT,
  status TEXT NOT NULL, result TEXT, PRIMARY KEY (step_id, idx));
CREATE TABLE IF NOT EXISTS outbox (
  key TEXT PRIMARY KEY, kind TEXT NOT NULL, recipient TEXT, prospect_id TEXT, payload TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', step_id TEXT, created_at REAL, sent_at REAL, attempts INTEGER DEFAULT 0,
  last_error TEXT, next_attempt_at REAL, last_attempt_at REAL, refusals INTEGER DEFAULT 0, outcome TEXT,
  lookups INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY, step_id TEXT, idx INTEGER, agent TEXT, tool TEXT, args TEXT, prospect_id TEXT,
  status TEXT NOT NULL DEFAULT 'pending', created_at REAL, decided_at REAL, note TEXT, final_args TEXT,
  effect TEXT, waits TEXT, read_to INTEGER);
CREATE TABLE IF NOT EXISTS pipeline (
  prospect_id TEXT PRIMARY KEY, product_id TEXT, stage TEXT NOT NULL, fit REAL, person_id TEXT,
  next_owner TEXT, next_followup_at REAL, followups INTEGER DEFAULT 0, last_contact_at REAL,
  updated_at REAL, reason TEXT, stage_at REAL, stage_msg INTEGER);
CREATE TABLE IF NOT EXISTS memory (
  id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, subject TEXT NOT NULL, key TEXT NOT NULL,
  value TEXT NOT NULL, source TEXT NOT NULL, at REAL NOT NULL, replaced_by INTEGER, forgotten INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS forecasts (
  id TEXT PRIMARY KEY, made_at REAL, agent TEXT, subject TEXT, metric TEXT, expected REAL, due_at REAL,
  actual REAL, scored_at REAL, note TEXT);
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, who TEXT, what TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS control (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS trust (template_id TEXT PRIMARY KEY, approved INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT, direction TEXT NOT NULL, prospect_id TEXT, person_id TEXT, at REAL,
  subject TEXT, body TEXT, ref TEXT UNIQUE, agent TEXT, claims TEXT, versions TEXT);
CREATE TABLE IF NOT EXISTS staff_qa (
  id INTEGER PRIMARY KEY AUTOINCREMENT, cycle INTEGER, round INTEGER, topic TEXT, person_id TEXT, role TEXT,
  stage TEXT, question TEXT, answer TEXT, at REAL, step_id TEXT, UNIQUE(step_id, topic, person_id, question));
CREATE TABLE IF NOT EXISTS staff_topics (
  cycle INTEGER, topic TEXT, status TEXT, note TEXT, at REAL, PRIMARY KEY (cycle, topic));
CREATE TABLE IF NOT EXISTS orders (
  order_id TEXT PRIMARY KEY, prospect_id TEXT, product_id TEXT, state TEXT, stage TEXT, note TEXT,
  updated_at REAL, informed_state TEXT);
"""


# columns added since the first version: a state file written before them is brought up to date when it is opened.
#   outbox.lookups     failed lookups, counted apart from sends (a lookup is not a dispatch)
#   approvals.effect   'todo' from the moment the owner's decision is stored until its effect is done
#   approvals.read_to  the last message of theirs when it was proposed: what came later, its words do not know
#   approvals.waits    why the action needed the owner; a new reason at sending time needs a new approval
#   pipeline.stage_at  when the stage last changed (updated_at moves with every write); stage_msg: the last message
#                      we had from the team then, so "they wrote again since" needs no clock
#   events.tries       how often handling this event failed with an unexpected error
ADDED = {"outbox": {"next_attempt_at": "REAL", "last_attempt_at": "REAL", "refusals": "INTEGER DEFAULT 0",
                    "outcome": "TEXT", "lookups": "INTEGER DEFAULT 0"},
         "approvals": {"effect": "TEXT", "waits": "TEXT", "read_to": "INTEGER"},
         "pipeline": {"stage_at": "REAL", "stage_msg": "INTEGER"},
         "events": {"tries": "INTEGER DEFAULT 0"}}
MAX_ID = 90


def short_id(full: str, limit: int = MAX_ID) -> str:
    """An id or file name of bounded length: the full text while it is short, otherwise a readable prefix and a hash.
    Ids are built from other ids (an answer to a hand-off made in a step that answered a hand-off...), so without a
    bound they grow with every round until the file system refuses the name."""
    full = str(full)
    if len(full) <= limit:
        return full
    return full[:limit - 17] + "~" + hashlib.sha256(full.encode("utf-8")).hexdigest()[:16]


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        for table, cols in ADDED.items():
            have = {r[1] for r in self.db.execute(f"PRAGMA table_info({table})").fetchall()}
            for col, decl in cols.items():
                if col not in have:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        self.lock = threading.RLock()
        self._depth = 0

    def close(self):
        self.db.close()

    # --- helpers ---------------------------------------------------------------------------------------------
    def q(self, sql: str, *args) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def one(self, sql: str, *args) -> dict | None:
        rows = self.q(sql, *args)
        return rows[0] if rows else None

    def x(self, sql: str, *args) -> int:
        with self.lock:
            cur = self.db.execute(sql, args)
            return cur.lastrowid if cur.lastrowid else cur.rowcount

    @contextmanager
    def tx(self):
        """All writes inside happen together or not at all (nested use joins the outer one). Used for every local
        change that has a follow-on (a message marked sent and the stage it moves; a decision and its effect), so a
        crash can never leave one without the other. Never call an outside service inside it."""
        with self.lock:
            if self._depth:
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
                return
            self.db.execute("BEGIN IMMEDIATE")
            self._depth = 1
            try:
                yield
            except BaseException:
                self._depth = 0
                self.db.execute("ROLLBACK")
                raise
            self._depth = 0
            self.db.execute("COMMIT")

    # --- control: virtual clock and kill switch ---------------------------------------------------------------
    def get_control(self, key: str, default=None):
        r = self.one("SELECT value FROM control WHERE key=?", key)
        return json.loads(r["value"]) if r else default

    def set_control(self, key: str, value):
        self.x("INSERT INTO control(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               key, json.dumps(value))

    @property
    def now(self) -> float:
        return float(self.get_control("vnow", 0.0))

    def audit(self, who: str, what: str, **detail):
        self.x("INSERT INTO audit(at,who,what,detail) VALUES(?,?,?,?)", self.now, who, what, json.dumps(detail))

    # --- events ----------------------------------------------------------------------------------------------
    def add_event(self, event_id: str, kind: str, payload: dict, due_at: float | None = None,
                  log_duplicate: bool = True) -> bool:
        """Queue an event. The same event id twice is one event; the repeat is logged, not run.
        (The scheduler's own heartbeat and week-end ids are re-offered every tick and are not logged.)
        Ids are bounded here, in one place: the same long id always gives the same short one.
        A message from a person that comes under a used id but says something else is a new message (a sender that reuses
        ids must not cost us what a customer wrote): it is queued under an id of its own."""
        event_id = short_id(event_id, 120)
        if kind == "reply_received":                 # the one way in for what customers write: logins are never stored
            payload = {**payload, **{k: redact(payload[k]) for k in ("subject", "body") if k in payload}}
        words = lambda p: " ".join(str(p.get("body") or "").split())                                    # noqa: E731
        with self.lock:
            old = self.one("SELECT payload FROM events WHERE id=?", event_id)
            if old and kind == "reply_received" and words(payload) and words(json.loads(old["payload"])) != words(payload):
                event_id = short_id(event_id, 100) + ":" + hashlib.sha256(words(payload).encode()).hexdigest()[:12]
                old = self.one("SELECT payload FROM events WHERE id=?", event_id)
            if old:
                if log_duplicate:
                    self.x("INSERT INTO duplicates(event_id,seen_at,payload) VALUES(?,?,?)", event_id, self.now,
                           json.dumps(payload))
                return False
            self.x("INSERT INTO events(id,kind,payload,due_at,created_at) VALUES(?,?,?,?,?)", event_id, kind,
                   json.dumps(payload), self.now if due_at is None else due_at, self.now)
            return True

    def due_events(self) -> list[dict]:
        rows = self.q("SELECT * FROM events WHERE status='pending' AND due_at<=? ORDER BY due_at, created_at, id",
                      self.now)
        for r in rows:
            r["payload"] = json.loads(r["payload"])
        return rows

    def finish_event(self, event_id: str, status: str = "done", note: str = ""):
        self.x("UPDATE events SET status=?, done_at=?, note=? WHERE id=?", status, self.now, note, event_id)

    # --- pipeline --------------------------------------------------------------------------------------------
    def pipe(self, prospect_id: str) -> dict | None:
        return self.one("SELECT * FROM pipeline WHERE prospect_id=?", prospect_id)

    def first_tries(self, prospect_id: str) -> int:
        """How often this team's first message was assigned so far."""
        head = f"assign:{prospect_id}:first"
        return self.one("SELECT COUNT(*) n FROM events WHERE id=? OR substr(id,1,?)=?", head, len(head) + 1, head + ":")["n"]

    def first_in_flight(self, prospect_id: str) -> bool:
        """Is the first message being written or corrected, waiting for the owner, or on its way (or set aside, which the
        owner knows about)?"""
        return bool(self.one("SELECT 1 x FROM events WHERE status='pending' AND kind IN ('assigned_outreach','rework') AND "
                             "json_extract(payload,'$.prospect_id')=?", prospect_id)
                    or self.one("SELECT 1 x FROM approvals WHERE prospect_id=? AND (status='pending' OR effect='todo') AND "
                                "json_extract(args,'$.kind')='first'", prospect_id)
                    or self.one("SELECT 1 x FROM outbox WHERE prospect_id=? AND kind='message' AND status NOT IN "
                                "('sent','cancelled') AND json_extract(payload,'$.kind')='first'", prospect_id))

    def order_of(self, prospect_id: str, product_id: str | None = None) -> dict | None:
        """The team's latest pilot order, of this product where one is named. One that stands comes before one that was refused or cancelled, also when that one is newer: it may be of their other product."""
        return self.one("SELECT * FROM orders WHERE prospect_id=? AND (? IS NULL OR product_id=?) ORDER BY state IN ('failed','cancelled'), rowid DESC LIMIT 1", prospect_id, product_id, product_id)

    def upsert_pipe(self, prospect_id: str, **fields):
        cur = self.pipe(prospect_id)
        fields["updated_at"] = self.now
        if "stage" in fields and (cur is None or cur["stage"] != fields["stage"]):
            fields["stage_at"] = self.now
            fields["stage_msg"] = self.last_inbound(prospect_id)
        if cur is None:
            fields.setdefault("stage", "new")
            cols = ["prospect_id", *fields]
            self.x(f"INSERT INTO pipeline({','.join(cols)}) VALUES({','.join('?' * len(cols))})", prospect_id,
                   *fields.values())
        else:
            sets = ",".join(f"{k}=?" for k in fields)
            self.x(f"UPDATE pipeline SET {sets} WHERE prospect_id=?", *fields.values(), prospect_id)

    def last_inbound(self, prospect_id: str) -> int:
        """The id of the last message we received from this team (0: none)."""
        return self.one("SELECT COALESCE(MAX(id),0) n FROM messages WHERE direction='in' AND prospect_id=?",
                        prospect_id)["n"]

    def wrote_since_stage(self, prospect_id: str) -> bool:
        """Did the team write to us after its current stage was set?"""
        cur = self.pipe(prospect_id)
        return bool(cur) and self.last_inbound(prospect_id) > (cur["stage_msg"] or 0)

    # --- outbox ----------------------------------------------------------------------------------------------
    def outbox_put(self, key: str, kind: str, recipient: str, prospect_id: str, payload: dict, step_id: str) -> bool:
        """The same key twice is one row. A row that was cancelled before it was delivered comes back with the new text
        (the owner approved it again); if it had been tried, it is looked up before it is sent."""
        with self.lock:
            old = self.one("SELECT status, attempts FROM outbox WHERE key=?", key)
            if old and old["status"] == "cancelled":
                self.x("UPDATE outbox SET status=?, payload=?, recipient=?, attempts=0, lookups=0, refusals=0, outcome=NULL, "
                       "last_error=NULL, next_attempt_at=NULL WHERE key=?", "sending" if old["attempts"] else "pending",
                       json.dumps(payload), recipient, key)
                return True
            if old:
                return False
            self.x("INSERT INTO outbox(key,kind,recipient,prospect_id,payload,step_id,created_at) "
                   "VALUES(?,?,?,?,?,?,?)", key, kind, recipient, prospect_id, json.dumps(payload), step_id, self.now)
            return True

    def outbox_pending(self) -> list[dict]:
        """Rows to send or to reconcile now: pending or sending, and not waiting for a retry time (backoff), in the order
        they were written. A message never overtakes an earlier one to the same person that has not gone out yet (an
        outage, a retry): "as I said in my last note" would arrive before the note."""
        rows = self.q("SELECT * FROM outbox WHERE status IN ('pending','sending') AND (next_attempt_at IS NULL OR "
                      "next_attempt_at<=?) AND NOT EXISTS (SELECT 1 FROM outbox e WHERE outbox.kind='message' AND e.kind='message' "
                      "AND e.prospect_id=outbox.prospect_id AND e.recipient=outbox.recipient AND e.rowid<outbox.rowid AND "
                      "e.status IN ('pending','sending')) ORDER BY created_at, rowid", self.now)
        for r in rows:
            r["payload"] = json.loads(r["payload"])
        return rows

    def cancel_pending_to(self, prospect_id: str, person: str, reason: str) -> int:
        """Stop what is planned for a person. A row under way ('sending') is not touched here: nobody knows yet whether
        it arrived, so the dispatcher looks it up first and then stops it itself (Operator._recheck)."""
        return self.x("UPDATE outbox SET status='cancelled', last_error=? WHERE status IN ('pending','dead','unknown') AND "
                      "kind IN ('message','booking') AND prospect_id=? AND recipient=?", reason, prospect_id, person)
