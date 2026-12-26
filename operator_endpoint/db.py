"""The endpoint's own durable state (SQLite, WAL), separate from opagent's state.db.

answers   the first answer to each verified webhook-id, namespaced by run ("<run>|<webhook-id>"): a re-sent id gets
          it again, under the new JSON-RPC id; the same id in another run is a different message (review H1)
inbox     every inbound event, written BEFORE the acknowledgement, with its canonical acknowledgement (ack) in the same
          row, so a re-send after a crash gets the same answer (H5); unique by the event's own id (event_key);
          `result` keeps the full typed result of an event handled inline
dupes     every repeat that was answered without acting (webhook-id repeats and event-id repeats)
ledger    outgoing service calls the adapters make themselves (calendar, pipeline, approvals): key = idempotency key
sends     wall time of the last mail attempt per key (a lookup right after it is not trusted, H4)
handoffs  things the owner must be told (a call set aside as dead or unknown)
directory prospects as the contract described them (public fields only)
links     local id <-> Sim Hours id (an approval we filed and the id the approval queue gave it)
control   kill switch, world credentials, run id, clock origin

One process owns a data dir at a time: `OwnerLock` holds an OS lock on <data dir>/endpoint.lock (review M9).
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from opagent.redact import redact

SCHEMA = """
CREATE TABLE IF NOT EXISTS answers (
  webhook_id TEXT PRIMARY KEY, state TEXT NOT NULL, boot TEXT, code INTEGER, body TEXT, at REAL);
CREATE TABLE IF NOT EXISTS inbox (
  event_key TEXT PRIMARY KEY, seq INTEGER, webhook_id TEXT, source TEXT, name TEXT, concept TEXT, payload TEXT,
  received_at REAL, status TEXT NOT NULL DEFAULT 'stored', attempts INTEGER DEFAULT 0, note TEXT, done_at REAL,
  ack TEXT, result TEXT);
CREATE TABLE IF NOT EXISTS dupes (at REAL, kind TEXT, event_key TEXT, webhook_id TEXT, source TEXT);
CREATE TABLE IF NOT EXISTS ledger (
  key TEXT PRIMARY KEY, service TEXT, op TEXT, args TEXT, prospect_id TEXT, person_id TEXT,
  status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER DEFAULT 0, next_attempt_at REAL, last_error TEXT,
  result TEXT, outcome TEXT, created_at REAL, updated_at REAL, fails INTEGER DEFAULT 0, attempt_wall REAL,
  next_attempt_wall REAL);
CREATE TABLE IF NOT EXISTS sends (key TEXT PRIMARY KEY, attempt_wall REAL);
CREATE TABLE IF NOT EXISTS handoffs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT UNIQUE, prospect_id TEXT, reason TEXT, at REAL, filed INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS directory (prospect_id TEXT PRIMARY KEY, data TEXT NOT NULL, at REAL);
CREATE TABLE IF NOT EXISTS links (kind TEXT, local_id TEXT, remote_id TEXT, at REAL, PRIMARY KEY (kind, local_id));
CREATE TABLE IF NOT EXISTS control (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS calls (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, service TEXT, op TEXT, tool TEXT, key TEXT, ok INTEGER, note TEXT);
"""
ADDED = {"inbox": {"ack": "TEXT", "result": "TEXT"},
         "ledger": {"fails": "INTEGER DEFAULT 0", "attempt_wall": "REAL", "next_attempt_wall": "REAL"}}

BOOT = uuid.uuid4().hex          # this process; a 'claimed' answer row from another boot was left by a dead process


class DataDirBusy(RuntimeError):
    """Another endpoint process already owns this data dir."""


class OwnerLock:
    """An OS-level exclusive lock on <data dir>/endpoint.lock, released when the process ends (even by a crash)."""

    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "endpoint.lock"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.f.close()
            raise DataDirBusy(f"another endpoint process is using {self.path.parent}; stop it first (two processes "
                              "on one data dir would both act on the same events)")

    def release(self):
        if self.f.closed:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        self.f.close()


class EndpointDB:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")      # an acknowledged event survives a power cut, not only a crash
        self.db.executescript(SCHEMA)
        for table, cols in ADDED.items():              # data dirs written before these columns existed
            have = {r[1] for r in self.db.execute(f"PRAGMA table_info({table})").fetchall()}
            for col, decl in cols.items():
                if col not in have:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        self.lock = threading.RLock()
        self._depth = 0

    def close(self):
        self.db.close()

    # --- helpers --------------------------------------------------------------------------------------------
    def q(self, sql: str, *args) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def one(self, sql: str, *args) -> dict | None:
        rows = self.q(sql, *args)
        return rows[0] if rows else None

    def x(self, sql: str, *args) -> int:
        with self.lock:
            cur = self.db.execute(sql, args)
            return cur.rowcount

    @contextmanager
    def tx(self):
        """All writes inside happen together or not at all (nested use joins the outer transaction)."""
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

    def get(self, key: str, default=None):
        r = self.one("SELECT value FROM control WHERE key=?", key)
        return json.loads(r["value"]) if r else default

    def set(self, key: str, value):
        self.x("INSERT INTO control(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               key, json.dumps(value))

    def unset(self, key: str):
        self.x("DELETE FROM control WHERE key=?", key)

    # --- kill switch: a DB flag (owner tool / CLI) or a file named KILL in the data dir ----------------------------
    def killed(self) -> bool:
        return bool(self.get("kill_switch", False)) or (self.path.parent / "KILL").exists()

    # --- answers by webhook-id --------------------------------------------------------------------------------
    def claim(self, wid: str) -> tuple[str, dict | None]:
        """('mine', None): this request owns the id. ('answered', row): the first answer exists.
        ('busy', None): another live request of this process is working on it. A claim left by a process that died
        (another boot) is taken over: the work it did is idempotent by event id, and the event's canonical answer
        is stored with it (inbox.ack), so finishing it again gives the same answer."""
        with self.lock:
            row = self.one("SELECT * FROM answers WHERE webhook_id=?", wid)
            if row is None:
                self.x("INSERT INTO answers(webhook_id,state,boot,at) VALUES(?,?,?,?)", wid, "claimed", BOOT, time.time())
                return "mine", None
            if row["state"] == "answered":
                return "answered", row
            if row["boot"] != BOOT:
                self.x("UPDATE answers SET boot=?, at=? WHERE webhook_id=?", BOOT, time.time(), wid)
                return "mine", None
            return "busy", None

    def settle(self, wid: str, code: int | None, body: bytes | None):
        """Store the first answer (code None: release the claim, e.g. after an internal error, so a re-send acts)."""
        with self.lock:
            if code is None:
                self.x("DELETE FROM answers WHERE webhook_id=? AND state='claimed'", wid)
            else:
                self.x("UPDATE answers SET state='answered', code=?, body=?, at=? WHERE webhook_id=?", code,
                       (body or b"").decode("utf-8", "replace"), time.time(), wid)

    # --- inbox ----------------------------------------------------------------------------------------------
    def store_event(self, event_key: str, webhook_id: str | None, source: str, name: str, concept: str,
                    payload: dict, ack: dict | None = None, controls: dict | None = None) -> bool:
        """Durably store an inbound event with its canonical acknowledgement. `controls` (control key -> value) are
        written in the same transaction: the owner's stop controls take effect at ingress (H2) and a run start binds
        the data dir to its run at the moment it is stored (H1). False when the same event id was stored before."""
        with self.tx():
            if self.one("SELECT event_key FROM inbox WHERE event_key=?", event_key):
                self.x("INSERT INTO dupes(at,kind,event_key,webhook_id,source) VALUES(?,?,?,?,?)", time.time(),
                       "event_id", event_key, webhook_id, source)
                return False
            if concept == "reply_received":          # logins a customer pasted are never stored (opagent/redact.py)
                payload = redact(payload)
            seq = (self.one("SELECT COALESCE(MAX(seq),0)+1 n FROM inbox") or {"n": 1})["n"]
            self.x("INSERT INTO inbox(event_key,seq,webhook_id,source,name,concept,payload,received_at,ack) "
                   "VALUES(?,?,?,?,?,?,?,?,?)", event_key, seq, webhook_id, source, name, concept,
                   json.dumps(payload, default=str), time.time(), json.dumps(ack, default=str) if ack else None)
            for k, v in (controls or {}).items():
                if callable(v):
                    v = v(self.get(k))
                self.set(k, v)
            return True

    def event_row(self, event_key: str) -> dict | None:
        return self.one("SELECT * FROM inbox WHERE event_key=?", event_key)

    def pending_events(self) -> list[dict]:
        rows = self.q("SELECT * FROM inbox WHERE status IN ('stored','processing') ORDER BY seq")
        for r in rows:
            r["payload"] = json.loads(r["payload"])
        return rows

    def mark_event(self, event_key: str, status: str, note: str = "", result: str | None = None):
        self.x("UPDATE inbox SET status=?, note=?, done_at=?, attempts=attempts+(CASE WHEN ?='processing' THEN 1 ELSE 0 END),"
               " result=COALESCE(?, result) WHERE event_key=?", status, note[:500], time.time(), status, result,
               event_key)

    def log_dupe(self, kind: str, webhook_id: str | None, event_key: str | None = None, source: str = ""):
        self.x("INSERT INTO dupes(at,kind,event_key,webhook_id,source) VALUES(?,?,?,?,?)", time.time(), kind, event_key,
               webhook_id, source)

    def log_call(self, service: str, op: str, tool: str, key: str | None, ok: bool, note: str = ""):
        self.x("INSERT INTO calls(at,service,op,tool,key,ok,note) VALUES(?,?,?,?,?,?,?)", time.time(), service, op, tool,
               key, int(ok), note[:300])

    # --- directory and links ----------------------------------------------------------------------------------
    def put_prospect(self, pid: str, data: dict):
        self.x("INSERT INTO directory(prospect_id,data,at) VALUES(?,?,?) ON CONFLICT(prospect_id) DO UPDATE SET "
               "data=excluded.data, at=excluded.at", pid, json.dumps(data), time.time())

    def prospects(self) -> dict:
        return {r["prospect_id"]: json.loads(r["data"]) for r in self.q("SELECT * FROM directory ORDER BY at")}

    def link(self, kind: str, local_id: str, remote_id: str):
        self.x("INSERT OR IGNORE INTO links(kind,local_id,remote_id,at) VALUES(?,?,?,?)", kind, local_id, str(remote_id),
               time.time())

    def local_for(self, kind: str, remote_id: str) -> str | None:
        r = self.one("SELECT local_id FROM links WHERE kind=? AND remote_id=?", kind, str(remote_id))
        return r["local_id"] if r else None

    def remote_for(self, kind: str, local_id: str) -> str | None:
        r = self.one("SELECT remote_id FROM links WHERE kind=? AND local_id=?", kind, local_id)
        return r["remote_id"] if r else None


def default_data_dir() -> Path:
    return Path(os.environ.get("OPERATOR_DATA_DIR") or Path(__file__).resolve().parent / "data")
