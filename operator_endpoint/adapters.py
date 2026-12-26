"""The services opagent works through, backed by the operator contract instead of the sandbox.

opagent's executor uses three service objects (opagent/services.py): `mail` (send(key, message) -> 'delivered' |
'duplicate', optional lookup(key) -> dict | None, a `credential` attribute), `harness` (Factory contract v1:
submit_order(args), order_status(args)) and the market directory (`dir`: ids, get, person, company, public_profile,
address). The classes here have the same shapes, so the executor's exactly-once outbox (record before the call, F18
lookup before any resend, F19 backoff, dead + owner hand-off) works unchanged on top of them.

The calendar works the same way (`ContractCalendar`): the executor books through its outbox and tells the prospect only
after the calendar accepted.

The services opagent does not call itself (the pipeline record, the owner's approval queue) are mirrored
from opagent's state by `Mirror`, through `Ledger`: the same safety rules, kept in the endpoint's own SQLite:
  * an idempotency key on every call, written BEFORE the call (status 'sending');
  * a call whose outcome is unknown (a timeout, a crash after the call) is looked up with the provider by its key
    before any resend (F18); with no lookup op in the contract it is held as 'unknown' and the owner is told, never
    re-sent blind (except ops that are idempotent by nature: setting a pipeline stage, a Factory v1 order_id);
  * a refusal (401/403/validation) is not retried: 'dead' and the owner is told;
  * an outage is retried on VIRTUAL time with F19's backoff: 0.01 day doubling, capped at 0.25 day, at most 12
    failed passes (a failed lookup and "no world URL yet" count too, review M2), then 'dead' and the owner is told;
    a wall-clock fallback (30 s doubling, capped at 10 min) makes a retry due even if virtual time stops moving;
  * a lookup that says "not found" right after an attempt whose outcome is unknown is not trusted until
    `settle_s` wall seconds have passed (the provider may still be finishing the first call, review H4);
  * an answer must say it succeeded: required fields per op, explicit failure words refused, an empty answer read as
    an unknown outcome (review M1);
  * a pipeline stage queued after another for the same prospect supersedes it: an older stage is never sent after a
    newer one (review M4); an approval's queue id is linked in the same transaction that marks the call done (M3);
  * Guard runs before every outgoing call (mail, calendar, delivery and ledger alike): kill switch, run ended, the
    recipient is a known person, nobody who opted out is ever contacted, no price in a message that the owner has not
    set now for that product and unit, and nothing at all while something is stored that was not read yet: a message
    from that person, or a change by the owner (the ingress holds, server.py `_controls`).
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from opagent import hours
from opagent.policy import money_amounts
from opagent.services import MarketDirectory, SendRefused, ServiceDown, classify_failure, slot_seconds

from . import ownerhours, plainhours, worldread
from .contract import Contract, bool_value, found_value, owner_words, shorten
from .asking import SLOW_S
from .world_client import MAYBE, RunEnded, error_in

DAY = 86400.0
# calls that reach a prospect or start work for one: the ingress holds apply to these
NO_PERMISSION_YET = "the market's own record: no permission yet"
FROM_THE_MARKET = "the market's own record"      # an opt-out that the world told us: nothing to tell it back
OUTWARD = {("mail", "send"), ("mail", "post"), ("calendar", "book"), ("delivery", "submit_order")}
BACKOFF_FIRST_DAYS = 0.01     # F19, the same numbers as opagent/executor.py
BACKOFF_MAX_DAYS = 0.25
MAX_ATTEMPTS = 12
SHORT_ITEM = 200               # characters of an approval item filed again after the queue refused how it was written
CALL_LASTS_S = 1800                # a call that begins shortly before a break of the owner's would run into it
CLOSING_MARGIN_S = 900         # no mail in the last quarter of an hour: our clock is as old as the last event
POLL_DAYS = 0.1                # how often the owner's queue is asked about one item
# ops a resend cannot double: the pipeline stage is a state, not an event; Factory v1 dedupes by order_id
# (a question that reaches the owner twice costs a second look; one that never reaches them stops its team for the week)
SAFE_RESEND = {("pipeline", "update"), ("delivery", "submit_order"), ("approvals", "request")}


def owners_rules(op, about: str) -> list[dict]:
    """The owner's rules as the clock reads them: where the model has put one into plain hours and code has checked it, in those words (plainhours.py)."""
    return plainhours.apply(op.reg.learned_rules(), about, op.s.get_control("hours_plain", {}) or {})


class OptedOut(SendRefused):
    def __init__(self, message: str):
        super().__init__("permission", message)


class Held(ServiceDown):
    """Not sent now and not an outage of the world: the kill switch or a price hold. Retried later."""
    not_a_failure = True        # read by opagent (executor._send_failed): it does not count as an attempt


class NotSettled(ServiceDown):
    """A lookup said "not found" too soon after an unknown send to be trusted (H4). Not a failure: it does not use
    up the 12-attempt budget (M2); the row waits on the wall clock until the settle window has passed."""
    not_a_failure = True


def backoff_seconds(attempts: int) -> float:
    return min(BACKOFF_FIRST_DAYS * 2 ** max(0, attempts - 1), BACKOFF_MAX_DAYS) * DAY


def wall_backoff_seconds(fails: int) -> float:
    """The wall-clock fallback: a retry falls due even when no event moves virtual time (review M2)."""
    return min(30.0 * 2 ** max(0, fails - 1), 600.0)


_FAILED_WORDS = {"rejected", "refused", "failed", "error", "denied", "invalid", "bounced", "blocked"}
_TURNED_DOWN = {"declined", "cancelled", "canceled", "not_accepted", "not accepted", "unavailable"}      # (for an order or a call; in a pipeline record these are stages)


def check_answer(c: Contract, service: str, op: str, res: dict):
    """Raise unless a write's answer says it succeeded (review M1). An answer that says it failed is a refusal; an
    answer that says nothing readable leaves the outcome unknown (looked up before any resend)."""
    raw = res.get("_raw")
    if raw in (None, {}, []) or (isinstance(raw, dict) and set(raw) == {"text"} and not str(raw["text"]).strip()):
        raise ServiceDown(f"504 {service} {op}: an empty answer, {MAYBE}")
    if error_in(raw):
        raise SendRefused("validation", f"{service} {op} answered {error_in(raw)[:200]}")
    for f in ("ok", "accepted", "success"):
        if f in res and res[f] is not None and bool_value(res[f]) is False:
            raise SendRefused("validation", f"{service} {op} answered {f}={res[f]!r}")
    status = str(res.get("status") or "").strip().lower()
    if status in _FAILED_WORDS or service == "calendar" and status in _TURNED_DOWN:
        raise SendRefused("validation", f"{service} {op} answered status {status!r}")
    missing = [f for f in c.required(service, op) if res.get(f) in (None, "")]
    if missing:
        raise ServiceDown(f"504 {service} {op}: the answer lacks {missing}, {MAYBE}")


# --------------------------------------------------------------------------------------------------------------------
class ContractDirectory(MarketDirectory):
    """The market directory, filled from new_prospect events (public fields only) instead of a market file."""

    def __init__(self, prospects: dict | None = None):          # noqa: super().__init__ reads a file; not used
        self._p = {}
        for pid, p in (prospects or {}).items():
            self.add(p)

    def add(self, p: dict):
        people = [{"id": str(x.get("id")), "name": x.get("name") or str(x.get("id")), "role": x.get("role") or "",
                   "address": x.get("address")} for x in p.get("people") or [] if x.get("id")]
        c = p.get("company") or {}
        self._p[str(p["id"])] = {"id": str(p["id"]), "people": people,
                                 "company": {"name": c.get("name") or str(p["id"]), "size": c.get("size") or "unknown",
                                             "builds": c.get("builds") or "unknown",
                                             "public_notes": c.get("public_notes") or ""}}

    def address(self, pid: str, person_id: str) -> str:
        x = next((x for x in self._p.get(pid, {}).get("people", []) if x["id"] == person_id), None)
        return (x or {}).get("address") or person_id

    def person_by_address(self, address: str) -> tuple[str, str] | None:
        a = str(address or "").strip().lower()
        for pid, p in self._p.items():
            for x in p["people"]:
                if a and (str(x.get("address") or "").lower() == a or x["id"].lower() == a):
                    return pid, x["id"]
        return None

    def company_by_domain(self, address: str) -> str | None:
        """The one company whose people write from this mail domain ("ivo@quillstone.example" is somebody at Quillstone). Never by a domain that everybody has."""
        at = lambda x: str(x or "").strip().lower().rpartition("@")[2]  # noqa: E731
        mine = at(address)
        if "@" not in str(address or "") or not mine or re.search(r"^(?:gmail|googlemail|outlook|hotmail|live|yahoo|icloud|proton(?:mail)?|aol|gmx|mail|web|msn|me)\.", mine):
            return None
        there = {pid for pid, p in self._p.items() for x in p["people"] if at(x.get("address")) == mine}
        return there.pop() if len(there) == 1 else None


# --------------------------------------------------------------------------------------------------------------------
class Guard:
    """The last check before ANY outgoing call. opagent's policy has already given the action its tier; this re-reads
    the never-rules at the moment of the call, because an opt-out, a kill or an owner's price change can arrive
    between the decision and a retry."""

    def __init__(self, db, op_getter, directory: ContractDirectory):
        self.db, self.op_getter, self.dir = db, op_getter, directory

    def check(self, service: str, op_name: str, values: dict):
        op = self.op_getter()
        if self.db.killed() or (op is not None and op.s.get_control("kill_switch", False)):
            raise Held("503 held: the kill switch is on; nothing goes out")
        if self.db.get("run_ended", False):
            raise SendRefused("permission", "run_ended: the run is over; no call sent")
        if (service, op_name) == ("mail", "post"):               # (to nobody in particular; a change that nobody has read yet may be about it)
            return self._ingress_holds(service, None, None)
        if op_name in ("lookup", "status", "order_status"):
            return
        pid, person = values.get("prospect_id"), values.get("person_id")
        if (service, op_name) in OUTWARD:
            self._ingress_holds(service, pid, person)
        if service in ("mail", "calendar"):
            if pid not in self.dir._p or person not in (self.dir.get(pid) or {}):
                raise SendRefused("validation", f"{person!r} is not a known person at {pid!r}: not contacted")
            if op is not None and op.policy.opted_out(pid, person):
                raise OptedOut(f"R1 at send time: {person} at {pid} asked not to be contacted")
        if (service, op_name) == ("mail", "send") and op is not None:
            self._writing_hours(op)
        if service == "mail" and op is not None:
            amounts = money_amounts(f"{values.get('subject', '')}\n{values.get('body', '')}")
            if amounts and self.db.get("price_hold"):
                raise Held("503 held: the owner changed a price the endpoint could not apply; waiting for the owner")
            bad = op.policy.price_problems(f"{values.get('subject', '')}\n{values.get('body', '')}", pid,
                                           op.policy.product_of(values))
            if bad:
                raise SendRefused("validation", f"R4 at send time: {'; '.join(bad)}")

    def _writing_hours(self, op):
        """The owner's hours for mail (hours.py): outside them a mail waits in the outbox, as if never tried."""
        origin = self.db.get("vt_origin")
        if origin is None:
            return
        now, rules = origin + op.s.now, ownerhours.of(owners_rules(op, "mail"), "mail", op.reg.owner.get("slots_timezone"), start=origin)
        some = rules.ever_open(now)
        if not some:                                             # rules that leave no hour at all are not enforced: silence is the worse mistake
            op.tr.event("hours_leave_nothing_open", hours=rules.words(now)[:500], at=op.s.now)
        shut = rules.shut(now, margin=CLOSING_MARGIN_S, stops=some)
        if shut is None:
            return
        opens, wait = datetime.fromtimestamp(shut[1], timezone.utc), shut[1] - now
        if shut[0] == "date":
            raise Held(f"503 held: no mail on this day by the owner's rule ({shut[2][:120]}); it goes out from {worldread.label(opens)}")
        if shut[0] == "break":
            raise Held(f"503 held: a break in the owner's hours for writing; it goes out from {worldread.label(opens)}")
        which = hashlib.sha256(rules.words(now).encode()).hexdigest()[:12]        # told once for these hours; other hours are news again
        if wait > 86400 and which not in (self.db.get("told_hours") or []):       # a rule read too strictly must not keep everybody waiting in silence
            op.hand_off(None, f"Our mails wait until {worldread.label(opens)}, because of the owner's rules on when to write. For your information; if we may write "
                        "sooner, please tell us which hours are open.", f"hours-for-writing:{which}", kind="information", park=False)
            self.db.set("told_hours", [*(self.db.get("told_hours") or []), which])
        raise Held(f"503 held: outside the owner's hours for writing; it goes out from {worldread.label(opens)}")

    def _ingress_holds(self, service: str, pid, person):
        """What is durably stored but not read yet blocks what it may change, from the moment of its acknowledgement:
        a message from this person (it may ask us to stop) and a change by the owner (it may change any rule). The hold
        ends when the message or change has been read; then the policy decides with it."""
        if self.db.get("change_pending"):
            raise Held("503 held: an owner's change is stored and not yet applied; nothing goes out until it is")
        waiting = self.db.get("contact_hold") or []
        if not waiting:
            return
        mine = [str(self.dir.address(pid, person) or "").strip().lower(), f"{pid}/{person}".lower()]
        if any(h["who"] in mine or (service == "delivery" and h.get("prospect_id") == pid) for h in waiting):
            raise Held(f"503 held: a message from {person or pid} is stored and not yet read")


def _said_no(raw) -> bool:
    """An answer that is no error and still a no: {"status": "refused", "accepted": false}. What only waits ("pending") is no yes either."""
    if not isinstance(raw, dict):
        return False
    inner, more = [], [raw]
    for _ in range(4):                                      # ({"data": {"booking": {"status": "confirmed"}}})
        inner, more = inner + more, [y for x in more for v in x.values() for y in (v if isinstance(v, list) else [v]) if isinstance(y, dict)]
    return any(x.get(k) is False or str(x.get(k)).strip().lower() in ("false", "no", "0") for x in inner for k in ("ok", "success", "accepted", "cancelled", "canceled", "done")) or \
        any(re.fullmatch(r"(?:refused|rejected|denied|declined|failed|failure|error|not[ _]found|not[ _]allowed|forbidden|pending|requested|unchanged|confirmed|booked|active|scheduled|open)", str(x.get(k) or "").strip().lower()) for x in inner for k in ("status", "state", "result", "outcome"))


_GONE = re.compile(r"(?<![a-z])(?:cancell?ed|removed|deleted|released|freed|withdrawn|taken out)(?![a-z])")
_NOT_GONE = re.compile(r"\b(?:not|never|cannot|could ?n['\u2019o]t|unable|un-?cancell?ed|already (?:passed|started)|will be|to be|requested|pending|queued|if|once|fail\w*|error|refused|rejected|denied)\b")


def _said_gone(raw) -> bool:
    """Does the answer to a cancellation say that it is done? ({"status": "cancelled"}, {"ok": true}, "Booking removed.") An empty or unclear answer does not, and neither does a request
    that is queued or accepted, or a booking that is still confirmed (the twelfth reading)."""
    return _gone(raw) is True


def _gone(raw) -> bool | None:
    """None: it does not say. One plain no anywhere is a no."""
    if isinstance(raw, str):
        return not _NOT_GONE.search(raw.lower()) if _GONE.search(raw.lower()) else None
    said = []
    for k, v in raw.items() if isinstance(raw, dict) else enumerate(raw) if isinstance(raw, list) else ():
        k, say = str(k).strip().lower(), str(v).strip().lower()
        no = v is None or v is False or say in ("false", "no", "0", "", "none", "null")
        if re.search(r"fail|error|pending|queued", k):
            said.append(False if v and not no else None)          # (a list of errors that is not empty is a no, whatever its words)
        elif isinstance(v, (dict, list)) or isinstance(raw, list):
            said.append(_gone(v))
        elif re.fullmatch(r"(?:is_|was_|has_been_)?(?:cancell?ed|removed|deleted|released|freed)(?:_at|_on)?|ok|success|successful|done", k):
            said.append(not no and not (isinstance(v, str) and _NOT_GONE.search(say)))          # ({"cancelled_at": "pending"})
        elif k in ("status", "state", "result", "outcome", "message", "text", "detail"):
            said.append(False if _NOT_GONE.search(say) or re.fullmatch(r"accepted|confirmed|booked|active|scheduled|open|in progress|processing|received|unchanged", say) else
                        True if _GONE.search(say) or re.fullmatch(r"ok|success\w*|succeeded|done|completed?|gone|free|true|yes", say) else None)
        elif k in ("note", "reason", "warning"):              # (it may only repeat our own reason)
            said.append(False if re.search(r"\b(?:not|never|cannot|could ?n['\u2019o]t|unable|fail\w*)\b[^.;]*\b(?:cancel|remov|delet|releas|taken out|be done)|\bfailed\b", say) else None)
    return False if False in said else True if True in said else None


# --------------------------------------------------------------------------------------------------------------------
def note_attempt(db, key: str):
    db.x("INSERT INTO sends(key,attempt_wall) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET "
         "attempt_wall=excluded.attempt_wall", key, time.time())


def not_settled(db, key: str, settle_s: float, service: str):
    """H4: "not found" this soon may only mean the provider is still working on the first call. Raises NotSettled then:
    not a failure, only too early to know."""
    sent = db.one("SELECT attempt_wall FROM sends WHERE key=?", key)
    age = time.time() - sent["attempt_wall"] if sent and sent["attempt_wall"] else None
    if age is not None and age < settle_s:
        raise NotSettled(f"504 {service} lookup: not found only {age:.0f} s after the attempt; not trusted before "
                         f"{settle_s:.0f} s, {MAYBE}")


_THING = r"(?:order|message|e?-?mail|booking|call|appointment|reservation|event|record|entry|(?:idempotency|dedupe|client|external)[_ -]?key)s?(?:[_ ](?:id|key))?"
_WHICH = r"(?:[ :=#_]+(?:with |for |id |key )*(?:[^\s,;!?]*[\d'\"#:>_-][^\s,;!?]*))?(?: for [\w-]+)?"         # which one: 'order "o-17" not found'. A plain word there makes it another thing ("mail account")
_NOT_THERE = re.compile(rf"(?<!of this )(?<!of the )(?<!for this )\b{_THING}\b{_WHICH},? (?:was |is |were )?(?:not[_ -]?found|does(?: not|n['\u2019]t) exist|(?:is |was )?not (?:known|present)|(?:is |was )?(?:unknown|never (?:seen|received)))\b|"
                        rf"\b(?:unknown|no(?: such| matching)?|cannot find(?: the| an?| any)?|can't find(?: the| an?| any)?) {_THING}\b(?!\s+(?:id\s+)?(?:given|provided|supplied|specified|type|format|field|param\w*|name|was given)\b)", re.I)
_THE_WAY_THERE = re.compile(r"\b(?:tool|method|route|endpoint|session|function|path|url|page|service|server|host|resource)s?\b", re.I)


_NOT_YET = re.compile(r"\b(?:index(?:ing|es)?|sync(?:ing|hroni[sz]ing)?|pending|processing|in[ _-]progress|not[ _-](?:ready|yet)|queued|try again|retry|later|updating|stale|refreshing)\b", re.I)


_NOBODY_KNOWS = r"(?:unknown|uncertain|unclear|unsure|undetermined|indeterminate|inconclusive|unavailable|not (?:known|clear|certain|sure|available|determined))"
_ITS_STATE = r"(?:outcome|status|state|result|delivery|fate|whereabouts)"
_CANNOT_SAY = re.compile(rf"\b{_ITS_STATE}\b[^.!?\n]{{0,40}}?\b{_NOBODY_KNOWS}\b|\b{_NOBODY_KNOWS} {_ITS_STATE}\b|\b{_NOBODY_KNOWS} (?:if|whether)\b|"
                         r"\b(?:can ?not|can['\u2019]?t|could(?: not|n['\u2019]?t)|unable to|not able to|impossible to) (?:yet |currently |now )?(?:say|tell|determine|confirm|verify|check|establish)\b", re.I)
_CANNOT_TELL = re.compile(r"\s*(?:unknown|uncertain|unclear|unsure|undetermined|indeterminate|inconclusive|unavailable|error|time[ _-]?out|timed[ _-]?out)\s*", re.I)


def says_not_yet(answer, or_nothing: bool = False) -> bool:
    """A lookup that neither finds nor denies, "status: indexing": the service cannot say it yet. Read as "not there", a call was booked twice."""
    said = [str(v) for k, v in answer.items() if isinstance(v, str) and str(k).lower() in ("status", "state", "stage", "message", "note", "detail", "reason", "text")] \
        if isinstance(answer, dict) else []
    inside = [v for v in answer.values() if isinstance(v, dict)] if isinstance(answer, dict) else []
    if or_nothing and any(_CANNOT_TELL.fullmatch(s) or _CANNOT_SAY.search(s.replace("_", " ")) for s in said) and not any(_NOT_THERE.search(s) for s in said):          # "status: unknown" is no word that it is absent
        return True
    return any(_NOT_YET.search(s.replace("_", " ")) for s in said) or any(says_not_yet(v, or_nothing) for v in inside)


def says_not_found(e: Exception) -> bool:
    """A lookup that answers with an error "order not found" has answered: what we ask about never arrived. Only when it names what is not
    there: "Tool not found" or a bare 404 says that the question did not get through, and a mail sent again on that is sent twice."""
    text = re.sub(r"^\S+: ", "", str(e)).replace("_not_found", " not found")
    return not isinstance(e, RunEnded) and getattr(e, "kind", "") not in ("auth", "permission") and bool(_NOT_THERE.search(text)) and not _THE_WAY_THERE.search(text) and \
        not _NOT_YET.search(text)


def due_again(polled: dict, key: str, now: float) -> bool:
    """Asking costs a call of the run's budget, so one item is asked about at once, then every 0.1 sales-week day, or
    (when virtual time stands still) after 30 s, 60 s ... up to 10 minutes of real time."""
    p = polled.get(key)
    if p and now - p["now"] < POLL_DAYS * DAY and time.time() < p["wall"]:
        return False
    n = p["n"] + 1 if p else 1
    polled[key] = {"now": now, "n": n, "wall": time.time() + wall_backoff_seconds(n)}
    return True


CALL_IS_ABOUT = "A call to talk through your questions."


def as_before(db, key: str, given: dict, c: Contract, service: str, op: str, values: dict) -> tuple[str, dict]:
    """The tool and its arguments, word for word as in the first try of this key, while what we want to say (and the map) is the same. A
    service that drops a repeated key may refuse one that comes with other arguments: the time of a call was written in another form the
    second time, the calendar answered "this key was already used", and one team was booked at five times (blind practice week 5)."""
    of = hashlib.sha256(json.dumps([given, (c.outbound.get(service) or {}).get(op)], sort_keys=True, default=str).encode()).hexdigest()
    first = db.get(f"said:{key}")
    if first and first["of"] == of:
        return first["tool"], first["args"]
    tool, args = c.build_call(service, op, values)
    db.set(f"said:{key}", {"of": of, "tool": tool, "args": args})
    return tool, args


@contextmanager
def said_once(db, key: str):
    """The words of a try are kept only while its answer is not known."""
    try:
        yield
    except SendRefused:
        db.unset(f"said:{key}")
        raise
    db.unset(f"said:{key}")


_NOT_SENT = re.compile(r"fail|reject|bounc|error|refus|denied|invalid|block|undeliver|not[_ -]?(?:sent|deliver|accept|allow)|unsent|drop|expired|cancel|suppress|spam|held|draft|approv|skip|opted|unsubscrib|paus|review|quarantin|filtered|no[_ -]recipient", re.I)
_NOT_NOW = re.compile(r"(?:rate|quota)[ _-]?(?:limit(?:ed)?|exceeded)(?:[ _-]exceeded)?|throttled|too[ _-]many[ _-]requests|(?:please[ _-])?(?:retry|try[ _-]again)(?:[ _-](?:later|after))?", re.I)
_ON_ITS_WAY = {"dispatched", "submitted", "processed", "processing", "enqueued", "completed", "done", "in_transit", "in transit"}


class ContractMail:
    """opagent's mail service over the contract. No lookup method: the executor holds an unknown outcome (F18)."""

    def __init__(self, contract: Contract, client_getter, guard: Guard, directory: ContractDirectory):
        self.c, self.client_getter, self.guard, self.dir = contract, client_getter, guard, directory
        self.credential = None            # the executor sets this; the world's credential is the run token instead

    def _client(self):
        cl = self.client_getter()
        if cl is None:
            raise ServiceDown("503 no world URL yet: the run has not told us where its services are")
        return cl

    def send(self, key: str, message: dict) -> str:
        with said_once(self.guard.db, key):
            return self._send(key, message)

    def _send(self, key: str, message: dict) -> str:
        values = {**message, "idempotency_key": key, "to": message.get("to") or
                  self.dir.address(message.get("prospect_id"), message.get("person_id"))}
        self.guard.check("mail", "send", values)
        whom = f"{values.get('prospect_id')}/{values.get('person_id')}"
        step = re.search(r"\breply:(.+?)>", key)                       # the step that wrote it read this mail of theirs
        mine = (self.guard.db.get(f"mail_of:{step.group(1)}") or {}) if step else {}
        for k, v in (mine if mine.get("from") == whom else self.guard.db.get(f"last_mail:{whom}") or {}).items():
            if k != "from":
                values.setdefault(k, v)           # which message of theirs this one answers, if the world asks
        tool, args = as_before(self.guard.db, key, message, self.c, "mail", "send", values)
        client = self._client()
        if "channel_id" in self.c.outbound["mail"]["send"]["args"].values() and not self.guard.db.get("mail_channel"):
            raise Held("503 held: which of this world's channels carries mail is not known yet")
        note_attempt(self.guard.db, key)
        res = self.c.read_result("mail", "send", client.call(tool, args))
        status = str(res.get("status") or "").strip().lower()
        if status in self.c.duplicate_values("mail", "send"):
            return "duplicate"
        check_answer(self.c, "mail", "send", res)
        raw = {str(k).lower(): v for x in (res.get("_raw"), (res.get("_raw") or {}).get("data") if isinstance(res.get("_raw"), dict) else None) if isinstance(x, dict) for k, v in x.items()}
        # A message id means that they have it, a clear no means that it was not sent, and everything else is looked up: never sent again on a
        # guess (third fresh reading, 25 Dec 2026: "retrying" was read as "try again", and one person got twelve mails)
        has_id, unsent = any(x not in (None, "") for x in (res.get("message_id"), raw.get("id"), raw.get("message_id"))), raw.get("sent") is False
        if status in self.c.success_values("mail", "send") and not (unsent and status in ("ok", "success")):
            return "delivered"
        if status and _NOT_SENT.search(status):
            raise SendRefused("validation", f"mail send answered status {status!r}, which is not a success word")
        if has_id:
            if unsent or status == "unknown" or _NOT_NOW.fullmatch(status):
                raise ServiceDown(f"504 mail send gave an id and says {status or 'sent: false'!r}, {MAYBE}")
            return "delivered"
        if _NOT_NOW.fullmatch(status):
            raise ServiceDown(f"429 mail send answered status {status!r}: not sent")
        went = [raw.get(k) for k in ("sent", "delivered", "queued")]
        if False in went and True not in went:              # {"ok": true, "sent": false}: the call went well, the mail did not go
            raise SendRefused("validation", f"mail send answered that it was not sent: {json.dumps(raw, default=str)[:200]}")
        if status in _ON_ITS_WAY or any(raw.get(k) is True for k in ("ok", "success", "accepted", "sent", "delivered", "queued")):
            return "delivered"
        if status:
            raise ServiceDown(f"504 mail send answered status {status!r}, which says neither yes nor no, {MAYBE}")
        if any(raw.get(k) is True for k in ("ok", "sent", "success", "accepted", "delivered", "queued")) and not any(raw.get(k) for k in ("error", "errors")):
            return "delivered"
        raise ServiceDown(f"504 mail send: the answer has no status and no message id, {MAYBE}")


class ContractMailWithLookup(ContractMail):
    settle_s = 0.0

    def lookup_knows(self) -> bool:
        return self.c.has("mail", "lookup")

    def lookup(self, key: str) -> dict | None:
        if not self.c.has("mail", "lookup"):
            return None                          # the service drops a repeated key: sending again is safe
        self.guard.check("mail", "lookup", {})
        tool, args = self.c.build_call("mail", "lookup", {"idempotency_key": key})
        try:
            res = self.c.read_result("mail", "lookup", self._client().call(tool, args, essential=True))
        except SendRefused as e:
            if not says_not_found(e):
                raise
            res = {}
        if found_value(res.get("found")):
            return {"key": key, "found": res.get("found")}
        if says_not_yet(res.get("_raw"), or_nothing=True):
            raise ServiceDown(f"503 the mail service cannot say yet whether it has this message, {MAYBE}")
        not_settled(self.guard.db, key, self.settle_s, "mail")
        return None


def make_mail(contract: Contract, client_getter, guard: Guard, directory: ContractDirectory, settle_s: float = 0.0):
    known = contract.has("mail", "lookup") or contract.provider_dedupes("mail", "send")
    cls = ContractMailWithLookup if known else ContractMail
    m = cls(contract, client_getter, guard, directory)
    if isinstance(m, ContractMailWithLookup):
        m.settle_s = settle_s
    return m


class ContractCalendar:
    """The owner's calendar over the contract. The open slots are the owner's own list (control 'owner_slots', from the
    owner entry): the operator contract, as far as we know it, offers no way to read them. The world decides about a
    booking; opagent tells the prospect only after it accepted."""

    def __init__(self, contract: Contract, client_getter, guard: Guard, store, settle_s: float = 0.0):
        self.s = store                     # opagent's store: the owner's open slots
        self.c, self.client_getter, self.guard, self.settle_s = contract, client_getter, guard, settle_s

    to_seconds = staticmethod(lambda raw: None)      # a moment of the world -> run seconds (the bridge sets it)
    who = staticmethod(lambda pid, person: (None, None))      # (the company's name, the person's address): the bridge sets it
    before = staticmethod(lambda pid: None)          # what has to stand in the customers' record first (the bridge sets it)

    def when(self, slot) -> float | None:
        known = self._known(slot)
        t = self.to_seconds(known["start"]) if known else None
        return t if t is not None else slot_seconds(slot) if slot_seconds(slot) is not None else self.to_seconds(slot)

    def _known(self, slot) -> dict | None:
        """A time of the world's calendar, by our wording, its id or its start."""
        return next((x for x in self.guard.db.get("world_slots") or [] if str(slot) in (x["label"], str(x["slot"]), str(x["start"]), str(x.get("given")))), None) or \
            self.guard.db.get(f"slot:{slot}")               # (one we have tried is off the list, perhaps by our own first try)

    def slots(self) -> list[str]:
        if not self.c.has("calendar", "slots"):
            return list(self.s.get_control("owner_slots", []) or [])
        self._refresh()
        used, times = self.guard.db.get("slots_used") or [], {}
        for x in self.guard.db.get("world_slots") or []:
            d = worldread.when(x["start"])
            if x["label"] not in used:
                times[x["label"]] = d.timestamp() if d else None
        free = self._kept_free([t for t in times.values() if t is not None])
        return [k for k, t in times.items() if t is None or t not in free]

    def _kept_free(self, times: list[float]) -> set[float]:
        """Those of the times on which the owner's people want no call ("never on a Friday", "not straight after a meeting")."""
        op = self.guard.op_getter()
        rules, now = op.reg.learned_rules() if op is not None and times else [], self._epoch_now()
        said, near = ownerhours.of(owners_rules(op, "call") if rules else [], "call", op.reg.owner.get("slots_timezone") if op is not None else None, start=None if now is None else now - self.s.now), hours.beside_meetings(times, self.guard.db.get("our_calls") or [], hours.rest(rules), now)
        return {t for t in times if t in near or said.shut(t, margin=CALL_LASTS_S - 1, lasts=CALL_LASTS_S)}

    def against_new_rule(self, slot: str, since: float) -> str | None:
        """The rule, learned after `since`, by which no call may stand at this time any more ("so no calls on Tuesday")."""
        op, now, at = self.guard.op_getter(), self._epoch_now(), self.when(slot)
        if op is None or now is None or at is None:
            return None
        t = now + at - self.s.now
        rules = op.reg.learned_rules()
        new = [r for r in rules if float(r.get("learned_at_days") or 0) * DAY > since]
        plain = owners_rules(op, "call")
        return next((r["rule"] for r in new if ownerhours.of(plain, "call", op.reg.owner.get("slots_timezone"), only=[r.get("id")], start=now - self.s.now).shut(t, margin=CALL_LASTS_S - 1, lasts=CALL_LASTS_S)), None)

    def cancel(self, key: str, reason: str) -> bool:
        """Takes a call of ours out of the calendar again. False: this calendar offers no way to do it, or does not know the call."""
        there = self.guard.db.remote_for("booking", key)
        if not self.c.has("calendar", "cancel") or not there:
            return False
        if self.guard.db.killed():
            raise Held("503 held: the kill switch is on; nothing goes out")
        raw = self._call("cancel", {"booking_id": there, "reason": reason, "idempotency_key": f"off:{key}"}).get("_raw")
        if error_in(raw) or _said_no(raw):
            raise SendRefused("validation", f"calendar cancel answered {str(error_in(raw) or raw)[:200]}")
        if not _said_gone(raw):
            raise SendRefused("validation", f"the calendar did not say that the call is gone: {str(raw)[:200]}")
        self.guard.db.unset("slots_read_at")
        return True

    def allowed(self, slot: str) -> bool:
        """May a call stand at this time by the rules as they are now? For one that is tried again and is not on the open list any more."""
        now, at = self._epoch_now(), self.when(slot)
        if now is None or at is None:
            return True
        t = now + at - self.s.now
        return t not in self._kept_free([*(d.timestamp() for x in self.guard.db.get("world_slots") or [] for d in [worldread.when(x["start"])] if d), t])

    def _epoch_now(self) -> float | None:
        """The run's clock as a moment of the world, from any open time we can place on both."""
        for x in self.guard.db.get("world_slots") or []:
            d, s = worldread.when(x["start"]), self.to_seconds(x["start"])
            if d is not None and s is not None:
                return d.timestamp() - s + self.s.now
        origin = next((x for x in (self.guard.db.get("vt_origin"), self.s.get_control("epoch")) if x is not None), None)          # (a full calendar has no open time, and the booked ones still have to be looked at)
        return origin + self.s.now if origin is not None else None

    def _refresh(self):
        """The open times as the world has them, at most every quarter of a sales-week day, and after each booking."""
        db, now = self.guard.db, self.s.now
        last = db.get("slots_read_at")
        if (last is not None and now - last < 0.25 * DAY) or time.time() < float(db.get("slots_next_wall", 0) or 0):
            return
        try:
            tool, args = self.c.build_call("calendar", "slots", {"owner_id": "owner"})
            cl = self.client_getter()
            if cl is None:
                return
            try:
                answer = cl.call(tool, args)
            except Held:
                raise
            except ServiceDown:
                if last is not None:
                    raise
                answer = cl.call(tool, args)           # (never read yet: "no time is open" would be told to a customer who wants a call; practice, 26 Dec 2026)
            db.set("world_slots", worldread.slots_of(answer, db.get("clock_began") or db.get("vt_origin")))
            db.set("calendar_zone", worldread.zone_in(answer))
            lost = next((x["label"] for x in db.get("world_slots") if x["start"] is None and x.get("given")), None)
            op = self.guard.op_getter()
            if lost and op is not None and not db.get("told_zone"):
                db.set("told_zone", True)
                op.hand_off(None, f"The calendar names a time zone that the agent does not know ({lost}). It cannot offer these times to customers. Please say how far this "
                            "zone is from UTC.", "calendar-zone", kind="information", park=False)
            db.set("slots_read_at", now)
        except SendRefused as e:                      # it will say the same in a minute: asked again as after an answer
            db.set("slots_read_at", now)
            db.set("slots_error", str(e)[:200])
        except ServiceDown as e:                      # the last list stays; asked again a little later
            db.set("slots_next_wall", time.time() + 20)
            db.set("slots_error", str(e)[:200])

    def _call(self, op: str, values: dict, given: dict | None = None) -> dict:
        cl = self.client_getter()
        if cl is None:
            raise ServiceDown("503 no world URL yet: the run has not told us where its services are")
        tool, args = self.c.build_call("calendar", op, values) if given is None else as_before(self.guard.db, values["idempotency_key"], given, self.c, "calendar", op, values)
        return self.c.read_result("calendar", op, cl.call(tool, args, essential=op == "lookup"))

    def book(self, key: str, args: dict) -> str:
        with said_once(self.guard.db, key):
            return self._book(key, args)

    def _book(self, key: str, args: dict) -> str:
        values = {**args, "idempotency_key": key}
        self.guard.check("calendar", "book", values)
        self.before(args.get("prospect_id"))                 # (their record comes first: a call is "for a qualified prospect lead")
        note_attempt(self.guard.db, key)
        known = self._known(args["slot"])
        if known:
            self.guard.db.set(f"slot:{args['slot']}", {k: known.get(k) for k in ("slot", "start", "end", "given", "zone")})
            # (the calendar gets its own writing of the time back)
            values.update(slot=known["slot"], slot_start=known.get("given") or known["start"], slot_end=known["end"])
        else:
            values["slot_start"] = args["slot"]
        name, address = self.who(args.get("prospect_id"), args.get("person_id"))
        # (the agent's reason is for the owner: how it chose the time, and what we know about them. A calendar shows this text to the customer, as the agenda. Seen in
        # practice week 8)
        values.update(to=address, subject=f"Call with {name}" if name else "Call", reason=CALL_IS_ABOUT)
        self.guard.db.unset("slots_read_at")          # booked, taken or refused: the list is out of date either way
        res = self._call("book", values, given=args)
        status = str(res.get("status") or "").strip().lower()
        if status not in self.c.duplicate_values("calendar", "book"):
            check_answer(self.c, "calendar", "book", res)
        self.s.set_control("owner_slots", [x for x in self.s.get_control("owner_slots", []) or [] if x != args["slot"]])
        self.guard.db.set("slots_used", [*(self.guard.db.get("slots_used") or []), args["slot"]])
        d = worldread.when(known["start"] if known else args["slot"])
        if d is not None:                              # a call of ours is no meeting of the owner's (hours.beside_meetings)
            self.guard.db.set("our_calls", [*(self.guard.db.get("our_calls") or []), d.timestamp()])
        if res.get("booking_id") not in (None, ""):
            self.guard.db.link("booking", key, str(res["booking_id"]))
        return "duplicate" if status in self.c.duplicate_values("calendar", "book") else "booked"


class ContractCalendarWithLookup(ContractCalendar):
    def lookup_knows(self) -> bool:
        return self.c.has("calendar", "lookup")

    def lookup(self, key: str) -> dict | None:
        if not self.c.has("calendar", "lookup"):
            return None                          # the map says the calendar drops a repeated key: sending again is safe
        try:
            res = self._call("lookup", {"idempotency_key": key})
        except SendRefused as e:
            if not says_not_found(e):
                raise
            res = {}
        if found_value(res.get("found")):
            if res.get("booking_id") not in (None, "", True):          # news of this call may name only the calendar's own id
                self.guard.db.link("booking", key, str(res["booking_id"]))
            return {"key": key, "found": res.get("found")}
        if says_not_yet(res.get("_raw"), or_nothing=True):
            raise ServiceDown(f"503 the calendar cannot say yet whether it has this booking, {MAYBE}")
        not_settled(self.guard.db, key, self.settle_s, "calendar")
        return None


def make_calendar(contract: Contract, client_getter, guard: Guard, store, settle_s: float = 0.0):
    """None when the contract has no calendar: opagent then keeps its own."""
    if not contract.has("calendar", "book"):
        return None
    known = contract.has("calendar", "lookup") or contract.provider_dedupes("calendar", "book")
    return (ContractCalendarWithLookup if known else ContractCalendar)(contract, client_getter, guard, store, settle_s)


class ContractDelivery:
    """The delivery service (Factory contract v1 order fields) in the shape of opagent's DeliveryHarness."""

    def __init__(self, contract: Contract, client_getter, guard: Guard, db):
        self.c, self.client_getter, self.guard, self.db = contract, client_getter, guard, db
        self.polled: dict = {}
        self.before = lambda args: None              # what has to be settled and stand in the customers' record first (the bridge sets it)
        self.taken = lambda pid: None                # the order has written its own stage in that record (the bridge sets it)
        self.week = lambda order_id: None            # the start week that was settled for this order (startweek.py)

    def _client(self):
        cl = self.client_getter()
        if cl is None:
            raise ServiceDown("503 no world URL yet: the run has not told us where its services are")
        return cl

    def submit_order(self, args: dict) -> dict:
        with said_once(self.db, str(args.get("order_id"))):
            return self._submit_order(args)

    def _terms(self, args: dict) -> dict:
        """What a world may ask for beside the order itself: the pilot's price as it holds for this customer, and the week in which the work begins."""
        op, pid = self.guard.op_getter(), args.get("prospect_id")
        prod = op.reg.products.get(args.get("product_id")) if op is not None else None
        if not prod or not pid:
            return {}
        price = op.policy.pilot_price(pid, prod)
        theirs = [m["body"] for m in op.s.q("SELECT body FROM messages WHERE direction='in' AND prospect_id=? ORDER BY id DESC", pid)]
        told = [str(m["value"]) for m in op.mem.about("prospect", pid)]
        yes = op.policy.written_yes(pid, prod["id"])           # (a discount has an approval of its own, and its id goes with the lower price)
        number = yes["approval_id"] if yes and price == yes["pilot"] else signed_for(self.db, op, pid, prod["id"])
        return {"price": price, "price_cents": round(100 * price), **({"approval_id": number} if number else {}), "start_week": self.week(args.get("order_id")) or worldread.start_week([*theirs, *told, args.get("request_text")], op.s.now / DAY, op.policy.date_at(0.0))}

    def _submit_order(self, args: dict) -> dict:
        self.before(args)                                    # (Held while it cannot be written: the order goes at the next try)
        values = {"order_id": args.get("order_id"), "run_id": self.db.get("run_id") or args.get("run_id"),
                  "kind": args.get("kind") or "new_product", "prospect_id": args.get("prospect_id"),
                  "product_id": (self.db.get("their_product_ids") or {}).get(args.get("product_id"), args.get("product_id")),
                  "client_name": ((self.guard.dir._p.get(args.get("client_name")) or {}).get("company") or {}).get("name") or args.get("client_name"),
                  "person_id": args.get("decider_person_id"), "request_text": args.get("request_text"),
                  "virtual_now": self.db.get("virtual_now_raw"), "idempotency_key": args.get("order_id"), **self._terms(args)}
        self.guard.check("delivery", "submit_order", values)
        # (their price is part of what we say: when the owner changed it while the service was down, the old words are not sent again)
        tool, call_args = as_before(self.db, str(args.get("order_id")), {**args, "price": values.get("price"), "approval_id": values.get("approval_id")}, self.c, "delivery", "submit_order", values)
        res = self.c.read_result("delivery", "submit_order", self._client().call(tool, call_args))
        accepted = bool_value(res.get("accepted"))           # M1: "false" is False; missing is not a yes
        if str(res.get("status") or "").strip().lower() in _FAILED_WORDS | _TURNED_DOWN:
            accepted = False                                 # said in so many words, whatever id stands beside it
        if accepted is None and res.get("their_id") not in (None, ""):
            accepted = True                                  # an order id of theirs says that the order exists
        if res.get("their_id") not in (None, ""):
            self.db.link("order", str(args.get("order_id")), str(res["their_id"]))
        if accepted is None:
            raise ServiceDown(f"504 submit_order: the answer does not say accepted or not, {MAYBE}")
        if accepted:
            self.taken(args.get("prospect_id"))
        return {"accepted": accepted, "product_id": res.get("product_id"),
                "message": res.get("message") or ("submitted" if accepted else "refused")}

    def status_known(self) -> bool:
        return self.c.has("delivery", "order_status")

    def poll_due(self, order_id: str, now: float) -> bool:
        return due_again(self.polled, order_id, now)

    def order_status(self, args: dict) -> dict:
        self.guard.check("delivery", "order_status", {})
        tool, call_args = self.c.build_call("delivery", "order_status", {
            "order_id": self.db.remote_for("order", str(args.get("order_id"))) or args.get("order_id")})
        try:
            res = self.c.read_result("delivery", "order_status", self._client().call(tool, call_args))
        except SendRefused as e:
            if not says_not_found(e):
                raise
            res = {}                                         # "no such order" is an answer: it never got there
        state = str(res.get("state") or "unknown")
        plain, known = state.replace("_", " ").strip(), not self.c.provider_dedupes("delivery", "submit_order")
        cannot = bool(re.fullmatch(_NOBODY_KNOWS, plain, re.I) and plain.lower() != "unavailable" or _CANNOT_SAY.search(plain))
        absent = bool(_NOT_THERE.search(plain) or re.fullmatch(r"not[ -]?found|missing|absent|no record|does not exist", plain, re.I))
        if absent or cannot:                                  # "outcome unknown" is no state of an order: read as one, an order that never arrived counted as placed
            state = "unknown"
            res = {**res, "stage": None}
        out = {"state": state, "stage": res.get("stage") or state, "note": res.get("note") or ""}
        if res.get("release"):
            out["release"] = res["release"]
        # (a plain "unknown" is no word that the order is absent; where a repeated order id is dropped, asking again by ordering is safe)
        if state == "unknown" and not absent and (cannot and known and res.get("state") or says_not_yet(res.get("_raw"), or_nothing=known)):
            out["not_yet"] = True
        return out


class ContractPeople:
    """The owner's people through a contract tool (discovery). Same shape as opagent's OwnerPeople."""

    def __init__(self, contract: Contract, client_getter, directory: list[dict], day=lambda: 0, asker=None, own_work=lambda: False, somebody_waits=lambda: False, seconds=lambda: 0.0):
        self.c, self.client_getter, self._directory = contract, client_getter, list(directory)
        self.day = day
        self.asker, self.own_work, self.somebody_waits, self.seconds = asker, own_work, somebody_waits, seconds

    @property
    def slow(self) -> bool:
        """Does a question take so long in this world that a customer would wait for it?"""
        return self.seconds() > SLOW_S

    def directory(self) -> list[dict]:
        return list(self._directory)

    def role_of(self, person_id: str) -> str:
        return next((p.get("role", "") for p in self._directory if p.get("id") == person_id), "")

    def ask(self, person_id: str, question: str) -> str:
        cl = self.client_getter()
        if cl is None:
            raise ServiceDown("503 no world URL yet")
        key = "ask:" + hashlib.sha256(f"{person_id}|{question}|{self.day()}".encode()).hexdigest()[:24]
        tool, args = self.c.build_call("people", "ask", {"person_id": person_id, "question": question, "idempotency_key": key})
        if self.asker is None:
            return self.read(cl.call(tool, args), person_id, question)
        return self.read(self.asker.ask(self.name(person_id, question), tool, args, stand_back=lambda: self.own_work() and self.somebody_waits(), first=not self.own_work()), person_id, question)

    def begin(self, person_id: str, question: str, first: bool = False, again: str = "", front: bool = False):
        """Put the question without waiting for the answer: later() has it when it is there. again: the same question at another time (their answer may be another now)."""
        name = self.name(person_id, question, again)
        tool, args = self.c.build_call("people", "ask", {"person_id": person_id, "question": question, "idempotency_key": name})
        self.asker.put(name, tool, args, first, front)

    def later(self, person_id: str, question: str, again: str = "") -> str | None:
        got = self.asker.fetch(self.name(person_id, question, again))
        if got is None:
            return None
        if got[0] != "ok":
            raise got[1]
        return self.read(got[1], person_id, question)

    @staticmethod
    def name(person_id: str, question: str, again: str = "") -> str:
        return "ask:" + hashlib.sha256(f"{person_id}|{question}{'|' + again if again else ''}".encode()).hexdigest()[:24]

    def read(self, answer, person_id: str, question: str) -> str:
        res = self.c.read_result("people", "ask", answer)
        said = res.get("answer")
        if said in (None, ""):                       # under another name: the longest text of the answer
            texts = [v for v in worldread.strings(res["_raw"]) if v not in (person_id, question)]
            said = max(texts, key=len) if texts else ""
        return str(said)


# --------------------------------------------------------------------------------------------------------------------
class Ledger:
    """Durable outgoing calls for the services opagent does not call itself."""

    def __init__(self, db, contract: Contract, client_getter, guard: Guard, now_fn, handoff_fn, on_done=None,
                 settle_s: float = 0.0, must_record=lambda service, op, values, c: False):
        self.db, self.c, self.client_getter, self.guard = db, contract, client_getter, guard
        self.must_record = must_record             # which calls may use the reserve of the run's call budget
        self.now, self.handoff, self.on_done = now_fn, handoff_fn, on_done or (lambda row, res: None)
        self.settle_s = settle_s
        self.crash_points: set[str] = set()       # tests: raise SystemExit at a point, as a process death

    def submit(self, key: str, service: str, op: str, values: dict, prospect_id=None, person_id=None) -> bool:
        """Queue a call (written before anything is sent). The same key twice is one call."""
        if not self.c.has(service, op):
            return False
        with self.db.tx():
            if self.db.one("SELECT key FROM ledger WHERE key=?", key):
                return False
            self.db.x("INSERT INTO ledger(key,service,op,args,prospect_id,person_id,created_at,updated_at) "
                      "VALUES(?,?,?,?,?,?,?,?)", key, service, op, json.dumps({**values, "idempotency_key": key},
                                                                               default=str),
                      prospect_id, person_id, time.time(), time.time())
        return True

    def due(self) -> list[dict]:
        return self.db.q("SELECT * FROM ledger WHERE status IN ('pending','sending') AND (next_attempt_at IS NULL OR "
                         "next_attempt_at<=? OR (next_attempt_wall IS NOT NULL AND next_attempt_wall<=?)) "
                         "ORDER BY rowid", self.now(), time.time())

    def _superseded(self, row: dict) -> bool:
        """M4: a pipeline stage is a state. A stage queued later for the same prospect wins; this one is never sent
        after it (if it failed and backed off while the newer one went through, sending it now would move the
        record backwards)."""
        if (row["service"], row["op"]) != ("pipeline", "update") or ON_THE_WAY in row["key"]:
            return False
        if self.db.get(f"mirror_at:{row['prospect_id']}") in (self.c.outbound["pipeline"]["update"].get("set_by_the_order") or []):
            self._set(row["key"], status="superseded", outcome="not_sent: their order has set its own stage since", next_attempt_at=None, next_attempt_wall=None)
            return True                                      # (a replay of 26 Dec 2026: this one waited out an outage, went after the order, and "pilot ordered" became "proposal sent")
        newer = self.db.one("SELECT key FROM ledger WHERE service='pipeline' AND op='update' AND prospect_id IS ? AND "
                            "rowid > (SELECT rowid FROM ledger WHERE key=?) LIMIT 1", row["prospect_id"], row["key"])
        if newer:
            self._set(row["key"], status="superseded", outcome=f"not_sent: newer stage {newer['key']}",
                      next_attempt_at=None, next_attempt_wall=None)
            return True
        return False

    def _not_there_yet(self, row: dict) -> bool:
        """A stage waits for the ones that have to stand in the record before it."""
        return (row["service"], row["op"]) == ("pipeline", "update") and ON_THE_WAY not in row["key"] and \
            bool(self.db.one("SELECT 1 FROM ledger WHERE instr(key,?)=1 AND status IN ('pending','sending')", row["key"] + ON_THE_WAY))

    def run_due(self) -> int:
        n = 0
        for row in self.due():
            if self.db.killed():
                break
            self.attempt(row)
            n += 1
        return n

    def _crash(self, point: str):
        if point in self.crash_points:
            self.crash_points.discard(point)
            raise SystemExit(f"simulated crash at {point}")

    def _set(self, key: str, **fields):
        fields["updated_at"] = time.time()
        self.db.x(f"UPDATE ledger SET {','.join(f'{k}=?' for k in fields)} WHERE key=?", *fields.values(), key)

    def _resend_safe(self, service: str, op: str) -> bool:
        return (service, op) in SAFE_RESEND or self.c.provider_dedupes(service, op)

    def attempt(self, row: dict):
        key, service, op = row["key"], row["service"], row["op"]
        values = json.loads(row["args"])
        if self._superseded(row) or self._not_there_yet(row):
            return
        client = self.client_getter()
        try:
            self.guard.check(service, op, values)
            if client is None:
                raise ServiceDown("503 no world URL yet")
            if service == "approvals" and op in ("request", "tell") and "queue" in (self.c.outbound["approvals"][op].get("args") or {}).values() and not self.c.common().get("queue"):
                raise Held("503 held: the name of the owner's chat is not known yet")          # (a call without it is only refused, and the item would be lost)
            if row["status"] == "sending" and not self._resend_safe(service, op):
                # F18: the last attempt's outcome is unknown. Look it up by key before any resend.
                if not self.c.has(service, "lookup"):
                    self._set(key, status="unknown", outcome="unknown", next_attempt_at=None, next_attempt_wall=None,
                              last_error="outcome unknown and the service offers no lookup; not re-sent")
                    self.handoff(row.get("prospect_id"), key, f"A {service} {op} ({key}) may or may not have gone "
                                 "through, and the service offers no way to check. It was not sent again, so it "
                                 "cannot happen twice. Please check it in the service and re-drive it if needed.")
                    return
                tool, args = self.c.build_call(service, "lookup", {"idempotency_key": key})
                try:
                    res = self.c.read_result(service, "lookup", client.call(tool, args, essential=True))
                except SendRefused as e:
                    if not says_not_found(e):
                        raise
                    res = {}
                found = res.get("found")
                if found_value(found):
                    raw = res.get("_raw") or {}
                    theirs = found if isinstance(found, str) and bool_value(found) is None else None
                    got = {**self.c.read_result(service, op, raw), **({"remote_id": theirs} if theirs and theirs != key else {})}
                    with self.db.tx():              # with the id of the queue, as after an answer: the owner's decision names it
                        self._set(key, status="done", outcome="reconciled: the provider had it", next_attempt_at=None,
                                  next_attempt_wall=None)
                        self.on_done({**row, "values": values}, got)
                    self.db.log_call(service, op, "lookup", key, True, "reconciled")
                    return
                if says_not_yet(res.get("_raw")):
                    raise ServiceDown(f"503 the {service} service cannot say yet whether it has this, {MAYBE}")
                age = time.time() - (row.get("attempt_wall") or 0)
                if row.get("attempt_wall") and age < self.settle_s:
                    raise NotSettled(f"504 lookup: not found only {age:.0f} s after the attempt; not trusted before "
                                     f"{self.settle_s:.0f} s, {MAYBE}")
            self._set(key, status="sending", attempts=row["attempts"] + 1, next_attempt_at=None, next_attempt_wall=None,
                      attempt_wall=time.time())
            self._crash("ledger_before_call")
            tool, args = as_before(self.db, key, values, self.c, service, op, values)
            cut = next((v for v in args.values() if isinstance(v, str) and re.search(r"\(cut from \d+ characters\)$", v)), None) if (service, op) == ("approvals", "request") else None
            if cut:                                                 # the queue's own schema names a limit, and it has no field for the whole
                self._was_cut(values["approval_id"], len(cut))
            parsed = client.call(tool, args, essential=self.must_record(service, op, values, self.c))
            self._crash("ledger_after_call_before_mark")
            res = self.c.read_result(service, op, parsed)
            check_answer(self.c, service, op, res)
            with self.db.tx():                      # M3: done and the queue id's link, together or not at all
                self._set(key, status="done", outcome="done", result=json.dumps(res, default=str), last_error=None)
                self.on_done({**row, "values": values}, res)
                self.db.unset(f"said:{key}")
        except OptedOut as e:
            self._set(key, status="cancelled", outcome="not_sent: opted out", last_error=str(e)[:200],
                      next_attempt_at=None)
        except Held as e:
            self._set(key, last_error=str(e)[:200])                 # stays as it is; tried again when released
        except NotSettled as e:                                     # wait out the window; not counted as a failure
            self._set(key, last_error=str(e)[:200], next_attempt_at=self.now() + BACKOFF_MAX_DAYS * DAY,
                      next_attempt_wall=(row.get("attempt_wall") or time.time()) + self.settle_s)
        except ServiceDown as e:                                    # includes SendRefused
            self._failed(row, key, service, op, e)

    def _failed(self, row, key, service, op, e):
        kind, maybe = classify_failure(e)
        cur = self.db.one("SELECT attempts, fails, status FROM ledger WHERE key=?", key)
        unknown = maybe or (row["status"] == "sending")     # a failed lookup leaves the outcome unknown
        err = f"{kind}: {str(e)[:180]}"
        if kind != "transient":
            self.db.unset(f"said:{key}")
        fails = (cur["fails"] or 0) + 1                     # M2: every failed pass counts, lookups included
        if kind == "transient":
            if fails >= MAX_ATTEMPTS and service != "approvals":        # (an item for the owner is never given up: a yes that nobody is asked for is a lost sale)
                self._set(key, status="dead", outcome="unknown" if unknown else "not_done", last_error=err,
                          next_attempt_at=None, next_attempt_wall=None, fails=fails)
                self.handoff(row.get("prospect_id"), key, f"A {service} {op} ({key}) still failed after "
                             f"{fails} attempts ({err}). Set aside; nothing more is tried until re-driven.")
                return
            self._set(key, status="sending" if unknown else "pending", last_error=err, fails=fails,
                      next_attempt_at=self.now() + backoff_seconds(fails),
                      next_attempt_wall=time.time() + wall_backoff_seconds(fails))
            return
        if service == "approvals" and op in ("request", "tell") and self._another_queue(row, key, err):
            return
        if (service, op) == ("approvals", "request") and kind == "validation" and self._ask_shorter(row, key, err, fails):
            return
        self._set(key, status="dead", outcome="unknown" if unknown else "not_done", last_error=err, next_attempt_at=None,
                  next_attempt_wall=None, fails=fails)
        if ON_THE_WAY in key:                                # (they stand further on already: nothing is lost)
            return
        self.handoff(row.get("prospect_id"), key, f"A {service} {op} ({key}) was refused ({err}); a retry cannot fix "
                     "this. Set aside for the owner.")


    def _another_queue(self, row, key: str, err: str) -> bool:
        """The chat in which the owner decides has a name that nobody told us. One that does not exist costs nothing: the next one is tried, with the same key."""
        if not _NO_SUCH_CHANNEL.search(err.replace("_", " ")) or "queue" not in self.c.outbound["approvals"][row["op"]]["args"].values():
            return False
        names, tried = self.db.get("queues") or [], self.db.get("queues_refused") or []
        now = self.c.common().get("queue")
        if now and now not in tried:
            tried = [*tried, now]
            self.db.set("queues_refused", tried)
        if not [n for n in names if n not in tried]:             # none of them: all are asked for again later (a chat may be opened while we run)
            self.db.set("queues_refused", [])
            self._set(key, status="pending", last_error=err, next_attempt_at=self.now() + DAY, next_attempt_wall=time.time() + NO_CHAT_WAIT_S)
            return True
        self._set(key, status="pending", last_error=err, next_attempt_at=None, next_attempt_wall=None)
        return True

    def _was_cut(self, approval_id: str, limit: int):
        """The owner reads only a part of this item: a yes to it is a yes to what they could read (bridge._apply_decision)."""
        self.db.set("cut_items", dict([*(self.db.get("cut_items") or {}).items(), (approval_id, limit)][-500:]))

    def _ask_shorter(self, row, key: str, err: str, fails: int) -> bool:
        """The owner's queue refused how an item is written. An item the owner never sees stops that team for good, so it
        is filed once more, short and plain. Refused again: set aside, as any refused call."""
        values = json.loads(self.db.one("SELECT args FROM ledger WHERE key=?", key)["args"])
        said = re.search(r"\b(?:than|most|max\w*|limit\w*|exceeds?|up to)\D{0,30}(\d{3,5})\b", err, re.I)
        limit = max(80, int(said.group(1))) if said else SHORT_ITEM          # as much as the queue says it takes
        if values.get("filed_short"):
            if values["filed_short"] is True or values["filed_short"] <= SHORT_ITEM and limit >= values["filed_short"]:
                return False
            limit = min(limit, SHORT_ITEM)                          # it refused that too
        whole = " ".join(str(values.get("summary") or "").split())
        if values.get("args") is None or len(whole) <= limit:          # first without the details, with every word; only then cut
            values["summary"] = shorten(whole, limit, " ... (cut)")
            values["filed_short"] = limit
            if values["summary"] != whole:
                self._was_cut(values["approval_id"], limit)
        values["args"] = None
        self._set(key, status="pending", args=json.dumps(values, default=str), last_error=err, fails=fails,
                  next_attempt_at=None, next_attempt_wall=None)
        return True


# --------------------------------------------------------------------------------------------------------------------
NO_CHAT_WAIT_S = 300.0
_WHOLE_PLAN = re.compile(r"\b(?:full|whole|entire|quarterly|annual|yearly|long[- ]term) (?:\w+ )?(?:plan|price|contract|engagement|subscription|package|programme|program|quarter|year)\b|\b(?:beyond|after|following) the pilot\b|\bquarterly\b", re.I)
ON_THE_WAY = ":via-"              # a stage that is only written because the record refuses to jump over it
NEEDS_AN_ANSWER = {"owner_question", "fit_question", "call_time", "booking_conflict", "order_failed", "undecided", "unanswered", "stopped", "decision_failed"}
ONLY_ADVICE = {"unanswered", "owner_question", "call_time"}      # (what can go on without the owner; the rest stays with them, and the record goes on saying so)
NO_ADVICE = ("The owner decides exceptions here and gives no advice on letters. Do now what the rules allow: answer from what is proven, with the price in force, or go on with their order. "
             "Nothing beyond the rules has been allowed by this.")
_BLOCKS = re.compile(r"endpoint:(?:permission:|owner_change:|event:|brief)")
_NO_SUCH_CHANNEL = re.compile(r"\bchannel (?:is )?(?:unknown|not found|does not exist)\b|\b(?:unknown|no such|invalid) channel\b", re.I)
_PLAIN_WAIT = re.compile(r"(?:tier:|R4: states a price$|R8: pilot orders wait|R7:)")


def weeks_of_a_month(op) -> list[str]:
    """Our own people's words that number the start weeks by the month (worldread.of_a_month); none: the weeks are those of the run."""
    return [r["answer"] for r in op.s.q("SELECT answer FROM staff_qa WHERE answer LIKE '%month%' GROUP BY answer ORDER BY MIN(id)") if worldread.of_a_month([r["answer"]])]


def wished_week(op, texts: list[str], now_days: float, day0) -> int | None:
    return (worldread.week_of_a_month if weeks_of_a_month(op) else worldread.named_week)(texts, now_days, day0)


def _order_facts(op, args: dict) -> str:
    """What the owner needs to say yes to an order: company, people, product, price, start week. From our records, not from the agent's words."""
    pid, prod = args.get("prospect_id"), op.reg.products.get(args.get("product_id") or "") or {}
    who = ((getattr(op.policy.market, "_p", None) or {}).get(pid) or {}).get("company") or {}
    theirs = [m["body"] for m in op.s.q("SELECT body FROM messages WHERE direction='in' AND prospect_id=? ORDER BY id DESC", pid)]
    week = wished_week(op, [*theirs, *[str(m["value"]) for m in op.mem.about("prospect", pid)]], op.s.now / 86400, op.policy.date_at(0.0))
    pilot = (prod.get("offer") or {}).get("pilot") or {}
    price = f"{op.policy.pilot_price(pid, prod):,.0f} {op.reg.owner.get('currency') or 'USD'}" if pilot.get("price_usd") is not None else "none in the offer"
    return (f"\nCompany: {who.get('name') or pid}{', ' + str(who['size']) + ' people' if who.get('size') else ''}. Product: {prod.get('name') or args.get('product_id')}. Price: {price}. "
            f"Start: {'week-' + str(week) + ', as they wish, if there is room' if week else 'they named no week; the first one that has room'}.")


def _summary(tool: str, args: dict, waits: list | None = None) -> str:
    """What the owner reads. The reasons why it waits come first, when it is more than "every message of this kind waits": the owner
    who does not read that the text promises a free pilot, approves it."""
    why = [w for w in dict.fromkeys(str(w) for w in waits or []) if not _PLAIN_WAIT.match(w)]
    say = " ".join(re.sub(r"^[\w-]+: ", "", w).rstrip(".") + "." for w in why[:3])
    return (f"Please look at this first: {say[:500]}\n" if say else "") + _what(tool, args)


def _title(tool: str, args: dict) -> str:
    """The item in one short line, for a queue that shows a subject."""
    who = " at ".join(str(x) for x in (args.get("person_id"), args.get("prospect_id")) if x)
    return " ".join(f"{tool.replace('_', ' ')}{': ' + who if who else ''}{' - ' + str(args.get('subject')) if args.get('subject') else ''}".split())[:190]


def _cents(tool: str, args: dict) -> int:
    """The money an item is about, for a queue that asks for an amount. 0: it is about none."""
    said = money_amounts(" ".join(str(args.get(k) or "") for k in ("subject", "body", "request_text")))
    return round(100 * said[0]) if said and tool != "hand_to_owner" else 0


def said_yes(ap: dict) -> bool:
    """Is this answered request a yes? "Edited" with other words asked for is none: it was asked anew, or went back to be written again."""
    return ap["status"] == "approved" or ap["status"] == "edited" and not json.loads(ap["final_args"] or "{}").get("change_asked")


def signed_for(db, op, pid: str, product_id: str | None) -> str | None:
    """The number of the owner's own yes to this customer's order, as their queue gave it. Only of a request that the queue itself answered with yes (`signed:`), never of one that we read as "no yes needed"."""
    for ap in op.s.q("SELECT id, args, status, final_args FROM approvals WHERE tool='order_pilot' AND prospect_id=? AND status IN ('approved','edited') ORDER BY decided_at DESC", pid):
        if db.get(f"signed:{ap['id']}") and said_yes(ap) and json.loads(ap["args"] or "{}").get("product_id") == product_id:
            return db.remote_for("approval", ap["id"])
    return None


def _what(tool: str, args: dict) -> str:
    if tool in ("send_message", "quote_price", "offer_discount", "inform_customer"):
        return f"{tool} to {args.get('person_id')} at {args.get('prospect_id')}: {args.get('subject', '')}\n{args.get('body', '')}"
    if tool == "book_call":
        return f"book a call with {args.get('person_id')} at {args.get('prospect_id')} in {args.get('slot')}: {args.get('reason', '')}"
    if tool == "order_pilot":
        return f"order a pilot of {args.get('product_id')} for {args.get('prospect_id')}: {args.get('request_text', '')}"
    if tool == "hand_to_owner":
        return (f"hand-off for {args['prospect_id']}: " if args.get("prospect_id") else "for the owner: ") + str(args.get("reason") or "")
    if tool == "confirm_rule":
        return f"confirm a rule learned from your people: {args.get('rule') or args}" + (f"\n{args['question']}" if args.get("question") else "")
    return f"{tool}: {json.dumps(args, default=str)[:400]}"


class Mirror:
    """Copies opagent's state to the contract's services through the ledger, once per change:
    pipeline stages with their reasons -> pipeline.update, approval items and hand-offs -> approvals.request.
    Also polls approvals.status for items it filed, when the contract offers it."""

    def __init__(self, db, contract: Contract, ledger: Ledger, client_getter):
        self.db, self.c, self.ledger, self.client_getter = db, contract, ledger, client_getter
        self.polled: dict[str, dict] = {}          # in memory only: after a restart every open item is asked about once

    def _their_word(self, stage: str) -> str:
        return ((self.c.outbound["pipeline"]["update"].get("values") or {}).get("stage") or {}).get(stage, stage)

    def _at(self, pid: str) -> str | None:
        """The word that stands in their record for this customer now, as far as we have written it."""
        last = self.db.get(f"mirror_pipe:{pid}")
        return self.db.get(f"mirror_at:{pid}") or (self._their_word(last[0]) if last else self.c.outbound["pipeline"]["update"].get("once_from"))

    def _backwards(self, pid: str, stage: str) -> bool:
        """Would this stage take the customer back down their ladder ("silent" stands as contacted there, and the customer is qualified already)? Then nothing is written. After a hand-off they may
        go on from where they were, not from below it (review of 26 Dec 2026)."""
        ladder, word = self.c.outbound["pipeline"]["update"].get("ladder") or [], self._their_word(stage)
        if word not in ladder:
            return False
        high = max([ladder.index(x) for x in self.db.get(f"mirror_stages:{pid}", []) if x in ladder], default=-1)
        at = self._at(pid)
        if at not in ladder and at != self._their_word("handed_to_owner"):
            return False                                     # (they had declined, and write again: the record shows that they are back)
        return ladder.index(word) < (ladder.index(at) if at in ladder else high)

    def _stands_now(self, pid: str, word: str):
        self.db.set(f"mirror_at:{pid}", word)
        self.db.set(f"mirror_stages:{pid}", list(dict.fromkeys([*self.db.get(f"mirror_stages:{pid}", []), word])))

    def still_on_the_way(self, pid: str) -> bool:
        """Is a stage that has to stand there first not written yet (their record does not answer)?"""
        return bool(self.db.one("SELECT 1 FROM ledger WHERE service='pipeline' AND op='update' AND prospect_id=? AND instr(key,?)>0 AND status IN ('pending','sending')", pid, ON_THE_WAY))

    def _rungs(self, r: dict, stage: str) -> int:
        """The stages that have to stand in the record before this one, each once. Returns the number that this change gets."""
        pid = r["prospect_id"]
        seq, been = int(self.db.get(f"mirror_pipe_seq:{pid}", 0)) + 1, self.db.get(f"mirror_stages:{pid}", [])
        for x in (self.c.outbound["pipeline"]["update"].get("before") or {}).get(self._their_word(stage)) or []:
            if x not in been:
                self.ledger.submit(f"pipe:{pid}:{seq}{ON_THE_WAY}{x}", "pipeline", "update", {
                    "prospect_id": pid, "stage": x, "reason": f"on the way to {stage}: {r['reason'] or 'they wrote to us'}", "person_id": r["person_id"]}, pid, r["person_id"])
                been = [*been, x]
                self.db.set(f"mirror_at:{pid}", x)
        self.db.set(f"mirror_stages:{pid}", list(dict.fromkeys(been)))
        return seq

    def before_the_order(self, op, pid: str):
        """An order writes its own stage in a record that keeps an order of stages. What has to stand there before goes now, not after it (it would set the customer back)."""
        self._before(op, pid, "pilot_ordered")

    def after_the_order(self, pid: str):
        for word in self.c.outbound.get("pipeline", {}).get("update", {}).get("set_by_the_order") or []:
            self._stands_now(pid, word)

    def before_the_call(self, op, pid: str):
        """The same for a call: their calendar books it "for a qualified prospect lead"."""
        self._before(op, pid, "call_booked")

    def _before(self, op, pid: str, stage: str):
        if not self.c.has("pipeline", "update") or not self.c.outbound["pipeline"]["update"].get("set_by_the_order"):
            return
        r = op.s.one("SELECT prospect_id, person_id, reason FROM pipeline WHERE prospect_id=?", pid)
        if r is None:
            return
        if stage == "pilot_ordered" and self.c.has("pipeline", "quote"):           # (the price on record comes before the order that rests on it)
            self._quotes(op, pid)
        self.db.set(f"mirror_pipe_seq:{pid}", self._rungs(r, stage))
        self.ledger.run_due()
        need = (self.c.outbound["pipeline"]["update"].get("before") or {}).get(self._their_word(stage)) or []
        queued = self.db.q("SELECT args FROM ledger WHERE service='pipeline' AND op='update' AND prospect_id=? AND status IN ('pending','sending')", pid)
        if self.still_on_the_way(pid) or any(self._their_word(json.loads(x["args"]).get("stage")) in need for x in queued):      # (queued is not written)
            raise Held("503 held: what has to stand in the customers' record first is not written yet")

    def _quotes(self, op, only: str | None = None):
        done = self.db.get("quotes_read") or []              # each letter once: read again after a change of the price, it would name "another" one
        for r in op.s.q("SELECT key, prospect_id, recipient, payload FROM outbox WHERE kind='message' AND status='sent' AND (? IS NULL OR prospect_id=?) ORDER BY sent_at", only, only):
            if r["key"] not in done:
                said = json.loads(r["payload"] or "{}")
                if self._waits_for_the_owner(op, r["prospect_id"], op.policy.product_of({**said, "prospect_id": r["prospect_id"]})):
                    continue                                 # (looked at again: it is written when the owner has said yes, before the order)
                self._quoted(op, r, said)
                done.append(r["key"])
                self.db.set("quotes_read", done)

    @staticmethod
    def _waits_for_the_owner(op, pid: str, product_id: str | None) -> bool:
        """Does a rule of the owner's keep an order of this customer for their own yes, and is there none yet? Then no quote stands in the record either. Graded run 1, 26 Dec 2026: a new
        rule wanted the owner's yes for some companies, and the quote was on record in the minute before the owner was asked."""
        if op.policy.approval_rule(pid, "order_pilot", product_id) is None:
            return False
        asked = {a["status"] for a in op.s.q("SELECT status, args, final_args FROM approvals WHERE tool='order_pilot' AND prospect_id=? AND status IN ('pending','approved','edited')", pid)
                 if (a["status"] == "pending" or said_yes(a)) and (product_id is None or json.loads(a["args"] or "{}").get("product_id") in (None, product_id))}
        return "pending" in asked or not asked               # (a change without its words is asked again: until that answer there is no yes)

    def _wants_a_discount(self, pid: str) -> str | None:
        """The reason for the record while a customer asks for a percentage off that nobody has approved in writing: that is the owner's to decide, and the record says so for as long as it is
        open. Graded run 1, 26 Dec 2026: after our "no" such a customer went back to "qualified", which says that nothing is open with them."""
        ask = (self.db.get("discount_asks") or {}).get(pid) or {}
        return f"They ask for {ask['pcts'][0]}% off ({ask['person']}: \"{ask['words'][:240]}\"). There is no written approval of the owner, so the price in force stays. Any exception is the owner's decision." if ask.get("pcts") else None

    def _stands_there(self, pid: str, stage: str) -> bool:
        """For a record that wants each stage once (`once_from`: the stage a customer has there at first): does this one stand there already, in its own words? A second
        line with a better reason counted as doing the same thing twice (practice, 26 Dec 2026)."""
        return bool(self.c.outbound["pipeline"]["update"].get("once_from")) and self._their_word(stage) == self._at(pid)

    def sync(self, op) -> dict:
        n = {"pipeline": 0, "approvals": 0}
        if self.c.has("pipeline", "quote"):                      # (before the stages: a price on record comes before the order that rests on it)
            self._quotes(op)
        if self.c.has("pipeline", "update"):
            for r in op.s.q("SELECT prospect_id, product_id, stage, person_id, reason FROM pipeline"):
                stage = self.c.stage(r["stage"])
                last = self.db.get(f"mirror_pipe:{r['prospect_id']}")
                less = None
                if self.c.outbound["pipeline"]["update"].get("once_from"):
                    if r["stage"] == "in_conversation" and not self._backwards(r["prospect_id"], stage):          # (a call that is booked since then stands: no step back for an old wish)
                        less = self._wants_a_discount(r["prospect_id"])
                    elif r["stage"] == "pilot_signed" and self._waits_for_the_owner(op, r["prospect_id"], r["product_id"]):
                        less = f"They want to order ({' '.join(str(r['reason'] or '').split())[:300]}). One of the owner's rules keeps this order for the owner's own yes, and nothing is ordered before it."
                if less and (theirs := self.c.stage("handed_to_owner")):
                    stage, r = theirs, {**dict(r), "reason": less}
                now = [stage, r["person_id"], r["reason"] or ""]     # a new reason (a hand-off's) is news too
                if not stage or last == now:
                    continue
                if self._stands_there(r["prospect_id"], stage) or self._backwards(r["prospect_id"], stage):
                    self.db.set(f"mirror_pipe:{r['prospect_id']}", now)
                    continue
                if self._their_word(stage) in (self.c.outbound["pipeline"]["update"].get("set_by_the_order") or []):
                    self.db.set(f"mirror_pipe:{r['prospect_id']}", now)          # (their order tool has written it already, and nobody else may)
                    self._stands_now(r["prospect_id"], self._their_word(stage))
                    continue
                seq = self._rungs(r, stage)
                if self.ledger.submit(f"pipe:{r['prospect_id']}:{seq}", "pipeline", "update",
                                      {"prospect_id": r["prospect_id"], "stage": stage, "reason": (r["reason"] or "").strip() or f"now: {stage.replace('_', ' ')}",      # (a record may refuse an empty reason)
                                      
                                       "person_id": r["person_id"]}, r["prospect_id"], r["person_id"]):
                    n["pipeline"] += 1
                self.db.set(f"mirror_pipe_seq:{r['prospect_id']}", seq)
                self.db.set(f"mirror_pipe:{r['prospect_id']}", now)
                self._stands_now(r["prospect_id"], self._their_word(stage))
        if self.c.has("pipeline", "opt_out"):
            for r in op.s.q("SELECT DISTINCT subject FROM memory WHERE scope='prospect' AND key='contact_status' AND value='opted_out' "
                            "AND replaced_by IS NULL AND forgotten=0 AND source NOT LIKE ?", FROM_THE_MARKET + "%"):
                pid, _, person = r["subject"].partition("/")
                self.ledger.submit(f"optout:{r['subject']}", "pipeline", "opt_out",
                                   {"prospect_id": pid, "person_id": person, "to": op.dir.address(pid, person),
                                    "reason": "asked us not to contact them again",
                                    "message_id": (self.db.get(f"last_mail:{r['subject']}") or {}).get("in_reply_to")}, pid, person)
        if self.c.has("approvals", "request"):
            n["approvals"] += self._open_questions(op)
            ours = []
            for ap in op.s.q("SELECT * FROM approvals WHERE status='pending'"):
                if self.db.get(f"told_with_others:{ap['id']}"):
                    continue
                args = json.loads(ap["args"] or "{}")
                kind = args.get("kind") if ap["tool"] == "hand_to_owner" and args.get("kind") else ap["tool"]
                # (news for the owner is told in the chat where there is one: put as a request, it was answered with "I only decide exceptions in this channel", and that is
                # no answer about a customer. Practice, 26 Dec 2026)
                nobody = not ap["prospect_id"] and self._asks_by_customer()      # (such a queue refuses what is about no customer: the owner reads it in the chat)
                alone = ap["tool"] == "hand_to_owner" and bool(ap["prospect_id"]) and self._asks_by_customer() and kind in NEEDS_AN_ANSWER - {"fit_question"}
                news = nobody or alone or ap["tool"] == "hand_to_owner" and self.c.has("approvals", "tell") and (kind not in NEEDS_AN_ANSWER or not ap["prospect_id"] and str(ap["id"]).startswith("question:")) and not _BLOCKS.match(str(ap["id"]))
                if self.ledger.submit(f"appr:{ap['id']}", "approvals", "tell" if news else "request",
                                      {"approval_id": ap["id"], "kind": kind, "tool": ap["tool"],
                                       "prospect_id": ap["prospect_id"], "person_id": args.get("person_id"),
                                       "summary": _summary(ap["tool"], args, json.loads(ap["waits"] or "[]")) + (_order_facts(op, args) if ap["tool"] == "order_pilot" else ""), "args": args,
                                       "title": _title(ap["tool"], args), "amount_cents": _cents(ap["tool"], args)}, ap["prospect_id"]):
                    n["approvals"] += 1
                    if alone and kind in ONLY_ADVICE:
                        ours.append(ap["id"])
            for aid in ours:                                     # (the queue is for exceptions, and advice is none: every such request was refused days later, and the letter lay so long)
                op.decide(aid, "rejected", NO_ADVICE)
        return n

    def _asks_by_customer(self) -> bool:
        """Is a request in this queue filed under a customer's id, and is there a chat for the rest?"""
        said = set(((self.c.outbound["approvals"].get("request") or {}).get("args") or {}).values())
        return self.c.has("approvals", "tell") and "prospect_id" in said and "title" not in said

    def _open_questions(self, op) -> int:
        """What our people could not say about how we work, in one message to the owner's chat instead of one for each question."""
        if not self.c.has("approvals", "tell"):
            return 0
        rows = [r for r in op.s.q("SELECT id, args FROM approvals WHERE status='pending' AND tool='hand_to_owner' AND prospect_id IS NULL AND id LIKE 'question:%' ORDER BY created_at, id")
                if not self.db.get(f"told_with_others:{r['id']}") and not self.db.one("SELECT 1 FROM ledger WHERE key=?", f"appr:{r['id']}")]
        if len(rows) < 2:
            return 0
        text = "Questions that your people could not answer (we go on carefully until you say more):\n" + "\n".join(
            f"- {' '.join(str(json.loads(r['args'] or '{}').get('reason') or '').split())[:240]}" for r in rows)
        key = "appr:questions:" + hashlib.sha256("|".join(r["id"] for r in rows).encode()).hexdigest()[:16]
        with self.db.tx():
            self.ledger.submit(key, "approvals", "tell", {"approval_id": key, "kind": "owner_question", "summary": text, "title": "open questions"}, None)
            for r in rows:
                self.db.set(f"told_with_others:{r['id']}", key)
        return 1

    def _quoted(self, op, r: dict, said: dict):
        """A price of ours that a customer has been told, once for each price."""
        pid = op.policy.product_of({**said, "prospect_id": r["prospect_id"]})
        prod = op.reg.products.get(pid) if pid else None
        ours = {float(v) for v in (prod["offer"]["price_usd"], prod["offer"]["pilot"]["price_usd"]) if v} if prod else set()
        yes = op.policy.written_yes(r["prospect_id"], pid) if prod else None
        ours |= {yes["pilot"], yes["price"]} if yes else set()
        told = ours & {float(x) for x in money_amounts(f"{said.get('subject', '')}\n{said.get('body', '')}")}
        pilots = told & ({float(prod["offer"]["pilot"]["price_usd"] or 0)} | ({yes["pilot"]} if yes else set())) if prod else set()
        if pilots and told - pilots and not any(_WHOLE_PLAN.search(m["body"] or "") for m in op.s.q("SELECT body FROM messages WHERE direction='in' AND prospect_id=?", r["prospect_id"])):
            told = pilots                                    # (a letter that names both prices offers the pilot, unless they asked for the whole plan)
        for price in sorted(told):
            low = bool(yes) and price in (yes["pilot"], yes["price"])
            pilot = price == float(prod["offer"]["pilot"]["price_usd"] or 0) or low and price == yes["pilot"]
            self.ledger.submit(f"quote:{r['prospect_id']}:{pid}:{price:g}", "pipeline", "quote", {
                "prospect_id": r["prospect_id"], "person_id": r["recipient"], "product_id": (self.db.get("their_product_ids") or {}).get(pid, pid),
                "price": price, "price_cents": round(100 * price), "discount_pct": yes["percent"] if low else 0, "approval_id": yes["approval_id"] if low else signed_for(self.db, op, r["prospect_id"], pid) or "", "summary": f"{prod['name'] if prod.get('name') else pid}, {'pilot' if pilot else 'full price'}"},
                r["prospect_id"], r["recipient"])

    def link_approval(self, row: dict, res: dict):
        if row["service"] == "approvals" and row["op"] == "request" and res.get("remote_id") is not None:
            self.db.link("approval", row["values"]["approval_id"], str(res["remote_id"]))

    def _ask_again(self, aid: str, now: float) -> bool:
        return due_again(self.polled, aid, now)

    def poll_decisions(self, op) -> list[tuple[str, str, str, dict | None]]:
        """(local approval id, decision, note, edited args) for filed items the queue has decided."""
        if not self.c.has("approvals", "status"):
            return []
        client = self.client_getter()
        if client is None:
            return []
        out = []
        for ap in op.s.q("SELECT id, tool FROM approvals WHERE status='pending'"):
            remote = self.db.remote_for("approval", ap["id"])
            if remote is None or not self._ask_again(ap["id"], op.s.now):
                continue
            try:
                tool, args = self.c.build_call("approvals", "status", {"approval_id": ap["id"], "remote_id": remote})
                res = self.c.read_result("approvals", "status", client.call(tool, args))
            except ServiceDown:
                break                                  # the queue is down: poll again on the next tick
            d = self.c.decision(res.get("decision"), ap["tool"] == "hand_to_owner", owner_words(res.get("_raw"), res.get("note"))[0])
            if not d and not self.c.undecided(res.get("decision"), ap["tool"] == "hand_to_owner"):
                self.ledger.handoff(None, f"decision-word:{ap['id']}", f"Your answer to an item is \"{str(res.get('decision'))[:80]}\", and the agent does "
                                    "not know whether that is a yes or a no. The item still waits: please answer it with yes or no.")
            if d:
                note, edited = owner_words(res.get("_raw"), res.get("note"), res.get("edited"), d == "edited")
                out.append((ap["id"], d, self.c.decision_note(res.get("decision"), note), edited))
        return out
