"""Services the agents work through. Everything is a sandbox: no message, order or payment leaves this process.

MarketDirectory  public profiles and sandbox addresses only (hidden facts and behaviour stay in sim/market.py)
MailSandbox      sends land in the simulated market; dedupes by idempotency key (dedupe=False: a provider that
                 does not); keeps a delivery log a client can query by key (lookup), as real providers do; checks the
                 client's credential when one is set; can be down for a while
DeliveryHarness  a sandbox of the Week 2 harness's Factory contract v1 front door (submit_order, order_status);
                 the same order_id twice is one order, as in the real harness (harness/factory.py, submit_order)
CalendarSandbox  the owner's calendar: open slots, one booking per slot, dedupes by key, answers lookups by key
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml


class ServiceDown(Exception):
    """A service answered with an outage (5xx, timeout, empty error). Never read as an answer: retry later."""


class SendRefused(ServiceDown):
    """The service answered and refused the request: kind 'auth' (credential rejected), 'permission' or
    'validation'. The same request cannot succeed on a retry. A subclass of ServiceDown so code that only knows
    outages still never reads it as success; classify_failure() tells the two apart."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


_STATUS = re.compile(r"\b([45]\d\d)\b")
_AUTH = re.compile(r"unauthori[sz]ed|authenticat|credential|api key|token (expired|revoked|invalid)|invalid (key|token)",
                   re.I)
_PERMISSION = re.compile(r"forbidden|not permitted|permission|not allowed|suspended", re.I)
_VALIDATION = re.compile(r"invalid|malformed|required|rejected|unprocessable|bad request", re.I)
_MAYBE_DELIVERED = re.compile(r"time(d)? ?out|timeout|connection (reset|closed)|no response", re.I)


def classify_failure(exc: Exception) -> tuple[str, bool]:
    """A failed call -> (class, maybe_delivered). class is 'transient' (outage, 5xx, 408, 429, timeout: retry with
    backoff) or a refusal that a retry cannot fix: 'auth' (401), 'permission' (403), 'validation' (other 4xx).
    maybe_delivered: the service may have acted before the failure (a timeout or a cut connection), so the outcome
    is unknown and must be looked up before any resend. A typed SendRefused wins; otherwise an HTTP status in the
    message decides; otherwise the words of the error."""
    text = str(exc)
    maybe = bool(_MAYBE_DELIVERED.search(text))
    if isinstance(exc, SendRefused):
        return exc.kind, False
    m = _STATUS.search(text)
    if m:
        code = int(m.group(1))
        if code == 401:
            return "auth", False
        if code == 403:
            return "permission", False
        if code in (408, 429) or code >= 500:
            return "transient", maybe or code in (408, 504)
        return "validation", False
    if _AUTH.search(text):
        return "auth", False
    if _PERMISSION.search(text):
        return "permission", False
    if _VALIDATION.search(text) and not maybe:
        return "validation", False
    return "transient", maybe


class Outages:
    """Windows of virtual time when a service is down: {service: [(start, end), ...]}."""

    def __init__(self, windows: dict | None = None):
        self.windows = windows or {}

    def check(self, service: str, now: float):
        for a, b in self.windows.get(service, []):
            if a <= now < b:
                raise ServiceDown(f"{service} unavailable (simulated outage day {a / 86400:.2f}-{b / 86400:.2f})")


class MarketDirectory:
    """What a researcher could find in public: company profile and the people's roles. No hidden facts."""

    PUBLIC_COMPANY = ("name", "size", "builds", "public_notes")
    PUBLIC_PERSON = ("name", "role")

    def __init__(self, prospects_file: str | Path):
        data = yaml.safe_load(Path(prospects_file).read_text(encoding="utf-8"))
        self._p = {p["id"]: p for p in data["prospects"]}

    def ids(self) -> list[str]:
        return list(self._p)

    def get(self, pid: str, default=None):
        """prospect_id -> {person_id: public person} (used by the policy's sandbox recipient check)."""
        p = self._p.get(pid)
        if not p:
            return default
        return {x["id"]: {k: x.get(k) for k in self.PUBLIC_PERSON} for x in p["people"]}

    def person(self, pid: str, person_id: str) -> dict:
        return (self.get(pid) or {}).get(person_id, {})

    def company(self, pid: str) -> dict:
        p = self._p[pid]
        return {k: p["company"].get(k) for k in self.PUBLIC_COMPANY}

    def public_profile(self, pid: str) -> str:
        c = self.company(pid)
        # the name is what a message greets; the id is only for the plan's arguments
        people = "; ".join(f"{x['id']} = {x.get('name') or x['id']} ({x['role']})" for x in self._p[pid]["people"])
        return (f"Team {pid}: {c['name']}, {c['size']} people, builds {c['builds']}. Public notes: "
                f"{c.get('public_notes') or 'none'}. People: {people}.")

    def address(self, pid: str, person_id: str) -> str:
        return f"{person_id}@{pid}.sandbox"


class MailSandbox:
    """The mail provider. Its own records (delivery log, accepted credential) live under control keys starting
    'mail_' in the same state file, standing in for the provider's side; the executor reads them only through
    send() and lookup(), never directly."""

    def __init__(self, deliver_fn, outages: Outages, store, dedupe: bool = True):
        self.deliver_fn = deliver_fn      # sim market's receive(message) -> None
        self.outages = outages
        self.s = store
        self.dedupe = dedupe              # False: a provider that delivers a repeated idempotency key again
        self.credential = None            # the client's credential, set by the executor from its secret source
        self.delivered: dict[str, dict] = {}

    def _call(self):
        """Every call: the service must be up and, when the provider has a credential set, accept ours."""
        self.outages.check("mail", self.s.now)
        accepted = self.s.get_control("mail_accepted_credential")
        if accepted is not None and self.credential != accepted:
            raise SendRefused("auth", "401 unauthorized: credential rejected")

    def send(self, key: str, message: dict) -> str:
        """Returns 'delivered' or 'duplicate'. Raises ServiceDown during an outage, SendRefused on a refusal."""
        self._call()
        if not message["to"].endswith(".sandbox"):
            raise ValueError("refusing to send outside the sandbox")
        prior = self.s.get_control(f"mail_delivered:{key}") if self.dedupe else None
        if prior:
            return "duplicate"
        self.deliver_fn({**message, "key": key, "at": self.s.now})
        self.s.set_control(f"mail_delivered:{key}", True)
        log = self.s.get_control(f"mail_receipt:{key}") or {"key": key, "count": 0, "first_at": self.s.now}
        self.s.set_control(f"mail_receipt:{key}", {**log, "count": log["count"] + 1, "last_at": self.s.now})
        return "delivered"

    def lookup(self, key: str) -> dict | None:
        """The provider's delivery log for one idempotency key (sent as a message header): None if it never
        delivered a message with that key. Real providers offer this as a message search or event log."""
        self._call()
        return self.s.get_control(f"mail_receipt:{key}")


def slot_seconds(slot) -> float | None:
    """When a slot starts, in sales-week seconds: 'day-9 10:30' -> 9 days and 10.5 hours. None: not a time we can
    read (never guessed)."""
    m = re.fullmatch(r"\s*day-(\d+)\s+(\d{1,2}):(\d{2})\s*", str(slot or ""))
    if not m or int(m.group(2)) > 23 or int(m.group(3)) > 59:
        return None
    return int(m.group(1)) * 86400.0 + int(m.group(2)) * 3600 + int(m.group(3)) * 60


class CalendarSandbox:
    """The owner's calendar. The open slots are the owner's (control 'owner_slots'); a slot is taken in the same
    transaction that records its booking, so it can neither be booked twice nor be lost to a crash. The same key twice
    is one booking."""

    def __init__(self, outages: Outages, store):
        self.outages = outages
        self.s = store

    when = staticmethod(slot_seconds)

    def slots(self) -> list[str]:
        """Slots the owner has open now (past ones included: the caller drops them)."""
        return list(self.s.get_control("owner_slots", []) or [])

    def book(self, key: str, args: dict) -> str:
        """Returns 'booked' or 'duplicate'. Raises SendRefused when the slot is not open (any more)."""
        self.outages.check("calendar", self.s.now)
        with self.s.tx():
            if self.s.get_control(f"calendar_booking:{key}"):
                return "duplicate"
            open_now = self.slots()
            if args["slot"] not in open_now and not args.get("owner_chose_slot"):
                raise SendRefused("validation", f"slot {args['slot']!r} is not open in the owner's calendar")
            self.s.set_control("owner_slots", [x for x in open_now if x != args["slot"]])
            self.s.set_control(f"calendar_booking:{key}", {"slot": args["slot"], "prospect_id": args["prospect_id"],
                                                            "person_id": args["person_id"], "at": self.s.now})
        return "booked"

    def lookup(self, key: str) -> dict | None:
        self.outages.check("calendar", self.s.now)
        return self.s.get_control(f"calendar_booking:{key}")


class DeliveryHarness:
    """Sandbox of Factory contract v1. Orders move queued -> discovering -> building -> testing -> deploying -> live
    over virtual days."""

    STAGES = [("queued", 0.0), ("discovering", 0.3), ("building", 1.0), ("testing", 2.0), ("deploying", 2.6),
              ("live", 3.0)]

    def __init__(self, outages: Outages, store):
        self.outages = outages
        self.s = store

    def submit_order(self, args: dict) -> dict:
        self.outages.check("delivery", self.s.now)
        oid = str(args.get("order_id") or "")
        if not oid or args.get("kind") not in ("new_product", "change") or not str(args.get("request_text") or "").strip():
            return {"accepted": False, "product_id": None, "message": "order_id, kind and request_text are required"}
        key = f"harness_order:{oid}"
        prev = self.s.get_control(key)
        self.s.set_control("harness_submit_calls", int(self.s.get_control("harness_submit_calls", 0)) + 1)
        if prev:
            return {"accepted": True, "product_id": prev["product_id"], "message": "same order_id: one order"}
        rec = {"order_id": oid, "product_id": f"pilot-{args.get('client_name', 'client')}".lower().replace(" ", "-"),
               "at": self.s.now, "request_text": args["request_text"], "submissions": 1}
        self.s.set_control(key, rec)
        self.s.set_control("harness_orders_created", int(self.s.get_control("harness_orders_created", 0)) + 1)
        return {"accepted": True, "product_id": rec["product_id"], "message": "queued"}

    def order_status(self, args: dict) -> dict:
        self.outages.check("delivery", self.s.now)
        rec = self.s.get_control(f"harness_order:{args.get('order_id')}")
        if not rec:
            return {"state": "failed", "stage": "unknown", "note": "unknown order_id"}
        days = (self.s.now - rec["at"]) / 86400
        state = [s for s, d in self.STAGES if days >= d][-1]
        out = {"state": state, "stage": state if state != "live" else "deployed", "note": f"{days:.1f} days in"}
        if state == "live":
            out["release"] = "1.0.0"
        return out


class OwnerPeople:
    """The owner's people (staff by role), reached through a question channel (in the market week: mail to the
    owner's staff or the platform's ask-a-person tool). The sandbox stand-in calls the simulated staff
    (sim/staff.py) through `ask_fn`; the agent sees only each person's id, name and role and their answers. Can be
    down for a while like any service ('people')."""

    def __init__(self, ask_fn, directory: list[dict], outages: Outages, store):
        self.ask_fn = ask_fn              # (person_id, question, day) -> answer text
        self._directory = list(directory)
        self.outages = outages
        self.s = store

    def directory(self) -> list[dict]:
        return list(self._directory)

    def role_of(self, person_id: str) -> str:
        return next((p["role"] for p in self._directory if p["id"] == person_id), "")

    def ask(self, person_id: str, question: str) -> str:
        self.outages.check("people", self.s.now)
        return self.ask_fn(person_id, question, self.s.now / 86400.0)
