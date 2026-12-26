"""Loader for contract_map.yaml: every Sim Hours name (tool, event type, argument, result field) in one file.

Two directions are supported, so whichever the operator contract turns out to be is a mapping edit:
  inbound   Sim Hours calls tools on OUR endpoint (MCP tools/call), or posts world webhooks to /webhook/<channel>;
            each call or webhook becomes one event with a concept (reply_received, owner_decision, ...) and our fields
  outbound  our agent calls Sim Hours' service tools (mail, pipeline, calendar, approvals, delivery, people);
            each op names the contract tool, how our values fill its arguments, and where our fields sit in its answer

Paths are dotted ("from.person_id", "people.0.id"); a list of paths means the first one present. In outbound args a
value starting with '=' is a constant ("=operator"). Any string containing TODO-CONTRACT is a placeholder still to be
filled from the contract page; unresolved() lists them and the endpoint reports the count on /health.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

from opagent.ownerwords import RAN_OUT
from opagent.services import SendRefused

from . import worldread

PLACEHOLDER = "TODO-CONTRACT"

CONCEPTS = {
    "run_start": "a run begins: run id, virtual time, and the world's service URL and credential if it sends them",
    "new_prospect": "a company and its people become visible (public fields only)",
    "reply_received": "a prospect wrote to us",
    "owner_decision": "the owner decided an item in the approval queue",
    "owner_change": "the owner changed a price or a rule partway through the week",
    "call_status": "the calendar reports a change to a call with the owner (confirmed, moved, cancelled, held)",
    "pilot_status": "the delivery service reports a pilot order's state",
    "heartbeat": "time passes: the agent runs whatever is due (follow-ups, retries, polls)",
    "kill_switch": "the owner turns the agent off or on",
    "run_end": "the run is over: no further outgoing calls",
    "ignore": "an event type we acknowledge and keep but do not act on",
}

SERVICE_OPS = {
    "mail": {"send": ["to", "prospect_id", "person_id", "subject", "body", "idempotency_key", "in_reply_to", "thread_id", "channel_id"],
             "lookup": ["idempotency_key"], "read": ["message_id", "thread_id"], "channels": [], "inbox": ["channel_id"],
             "post": ["post_channel", "body", "evidence", "idempotency_key"]},
    "pipeline": {"update": ["prospect_id", "stage", "reason", "person_id", "idempotency_key"],
                 "opt_out": ["prospect_id", "person_id", "to", "reason", "message_id", "idempotency_key"],
                 "inbound": ["prospect_id", "person_id", "to", "subject", "body", "message_id", "idempotency_key"],
                 "quote": ["prospect_id", "person_id", "product_id", "price", "price_cents", "summary", "discount_pct", "approval_id", "idempotency_key"],
                 "discount": ["prospect_id", "product_id", "discount_pct", "reason", "idempotency_key"],
                 "owner_policy": ["product_id", "price", "price_cents", "summary", "change_id", "free_size", "idempotency_key"]},
    "calendar": {"book": ["prospect_id", "person_id", "to", "slot", "slot_start", "slot_end", "subject", "reason", "idempotency_key"],
                 "lookup": ["idempotency_key"], "slots": ["owner_id"], "cancel": ["booking_id", "reason", "idempotency_key"]},
    "approvals": {"request": ["approval_id", "kind", "tool", "prospect_id", "person_id", "summary", "args",
                              "idempotency_key", "title", "amount_cents", "queue"],
                  "tell": ["approval_id", "kind", "prospect_id", "summary", "title", "queue", "idempotency_key"],
                  "status": ["approval_id", "remote_id"]},
    "delivery": {"submit_order": ["order_id", "run_id", "kind", "product_id", "client_name", "request_text",
                                  "virtual_now", "idempotency_key", "prospect_id", "person_id", "price", "price_cents", "start_week", "approval_id"],
                 "order_status": ["order_id"]},
    "people": {"ask": ["person_id", "question", "idempotency_key"], "directory": []},
    # what the world lets us read about the market and the owner's brief (worldread.py)
    "market": {"companies": [], "company": ["prospect_id"], "people": ["prospect_id"]},
    "brief": {"read": ["owner_brief_id"], "documents": [], "document": ["document_id"]},
    "clock": {"now": []},
}
COMMON_FIELDS = ["run_id", "virtual_now"]          # may fill an argument of any call

# describe, status: answered from what is stored, nothing is recorded. start_session: a run_start whose id is the run's id.
# stop: the kill switch, turned on. envelope, concept, kill_switch: one event per call.
INBOUND_MODES = {"describe", "status", "start_session", "stop", "envelope", "concept", "kill_switch"}
READ_MODES = {"describe", "status"}


# outbound ops that write: an ambiguous failure of one of these leaves its outcome unknown (review H4)
WRITE_OPS = {("mail", "send"), ("mail", "post"), ("pipeline", "update"), ("pipeline", "opt_out"), ("pipeline", "inbound"), ("pipeline", "quote"), ("pipeline", "discount"), ("pipeline", "owner_policy"), ("calendar", "book"), ("calendar", "cancel"), ("approvals", "request"), ("approvals", "tell"),
             ("delivery", "submit_order"), ("people", "ask")}
# what a successful answer of each write must carry (review M1); a map entry `required: [...]` replaces these
DEFAULT_REQUIRED = {("calendar", "book"): ["booking_id"]}
SUCCESS_WORDS = ["sent", "delivered", "queued", "accepted", "ok", "success", "scheduled", "created"]
_FALSE_WORDS = {"", "false", "0", "no", "none", "null", "not_found", "not found", "missing", "unknown"}


class ContractError(ValueError):
    pass


def found_value(v) -> bool:
    """A lookup's `found`: True, an id, or a non-empty record. "false", 0, "" and None are NOT found (review M1)."""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    if isinstance(v, str):
        return v.strip().lower() not in _FALSE_WORDS
    if isinstance(v, (list, dict)):
        return bool(v)
    return False


def bool_value(v) -> bool | None:
    """A typed yes/no: True/False, or the words true/false/on/off/yes/no. Anything else: None (not a boolean)."""
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        w = v.strip().lower()
        if w in ("true", "on", "yes"):
            return True
        if w in ("false", "off", "no"):
            return False
    return None


_ENVELOPE = {"event_id", "kind", "type", "event_type", "virtual_now", "run_id", "at", "occurred_at", "timestamp", "source", "version", "prospect_id"}


def _plain_name(k) -> str:
    return re.sub(r"[_\s-]", "", str(k)).lower()


def get_path(obj, path):
    """Value at a dotted path, or None. A list of paths: the first that is present."""
    if path is None:
        return None
    if isinstance(path, list):
        for p in path:
            v = get_path(obj, p)
            if v is not None:
                return v
        return None
    if path in ("", "."):
        return obj
    cur = obj
    for part in str(path).split("."):
        if isinstance(cur, dict):                     # ("message_id" also finds "messageId")
            cur = cur[part] if part in cur else next((v for k, v in cur.items() if _plain_name(k) == _plain_name(part)), None)
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
        if cur is None:
            return None
    return cur


def set_path(obj: dict, path: str, value):
    parts = path.split(".")
    cur = obj
    for p in parts[:-1]:
        cur = cur.setdefault(p, {})
    cur[parts[-1]] = value


DECISIONS = {"approved": ["approved", "approve", "yes", "accepted", "accept", "granted", "grant", "ok", "okay", "allowed", "allow", "confirmed", "confirm",
                          "authorized", "authorised"],
             "rejected": ["rejected", "reject", "no", "refused", "refuse", "declined", "decline", "denied", "deny", "disallowed", "not_approved",
                          "cancelled", "canceled", "withdrawn", "expired", "timed_out", "timeout", "lapsed"],
             "edited": ["edited", "approved_with_edits", "approved_with_changes", "approved_with_modifications", "modified", "amended", "changed"]}
UNDECIDED = {"", "pending", "open", "waiting", "queued", "submitted", "requested", "in_review", "new", "created", "none", "null", "unknown", "deferred", "on_hold"}


# a queue may close a question with one of these. For a question that is an answer; for a mail it is neither a yes nor a no
ANSWERED = {"answered", "resolved", "closed", "done", "handled", "replied", "completed", "acknowledged", "seen", "noted"}
_NOTES = ("note", "notes", "comment", "comments", "owner_note", "owner_comment", "rationale", "decision_note", "response", "answer", "reply", "feedback", "instruction", "instructions",
          "explanation")
_NEW_TEXT = ("edited_text", "new_text", "final_text", "revised_text", "edited_body", "new_body", "final_body", "edited_message", "new_message", "edited")
_EDITS = ("edited_args", "edited", "edits", "changes", "edited_details", "modifications", "final_args")
_THE_TEXT = ("text", "message", "content", "new_text", "final_text", "edited_text")


def _in_words(v) -> str:
    """A note in words: a text, or the texts of a list of comments."""
    if isinstance(v, list):
        return " ".join(x for x in map(_in_words, v) if x)
    if isinstance(v, dict):
        return _in_words(next((v[k] for k in ("text", "body", "note", "comment", "message") if v.get(k)), ""))
    return " ".join(v.split()) if isinstance(v, str) else ""


def _new_value(v):
    """The new one of {"old": ..., "new": ...}; everything else as it is."""
    if isinstance(v, dict) and ({"new", "to", "after"} & set(v)) and ({"old", "from", "before"} & set(v)):
        return next(v[k] for k in ("new", "to", "after") if k in v)
    return v


def _as_record(v):
    """A record that a queue wrote as text ('{"body": "..."}')."""
    if isinstance(v, str) and v.strip().startswith("{"):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


_A_PRICE_IN_CENTS = re.compile(r"(?:new_)?(?P<pilot>pilot_)?(?:(?:unit|list|base|change|standard|normal)_)?(?:price|fee|amount)(?:_usd|_eur|_gbp)?_(?:in_)?(?:cents|minor_units?)", re.I)


def _prices_in_cents(body) -> dict:
    """{"new_pilot_price_cents": 450000} -> {"pilot_price_usd": 4500.0} (the owner's change in the practice run of 26 Dec 2026)"""
    out = {}
    for k, v in body.items() if isinstance(body, dict) else ():
        if isinstance(v, dict) and str(k).lower() in ("new", "to", "after", "change", "price", "prices"):
            out = {**_prices_in_cents(v), **out}
        m = _A_PRICE_IN_CENTS.fullmatch(str(k))
        if m and not isinstance(v, bool) and re.fullmatch(r"\d+", str(v)):
            out["pilot_price_usd" if m["pilot"] else "price_usd"] = int(v) / 100
    return out


def owner_words(body, note=None, edited=None, was_edited: bool = False) -> tuple[str, dict | None]:
    """(the owner's note, their change of our arguments), wherever a queue writes them. What changes the action and is not found would be
    lost in silence: the text would go out as we wrote it."""
    body = body if isinstance(body, dict) else {}
    places = [body, *(body[k] for k in ("approval", "item", "data", "decision", "result", "record", "owner_decision") if isinstance(body.get(k), dict))]
    seen = lambda w: re.sub(r"[\s-]+", "_", w.lower()) in ANSWERED | UNDECIDED      # noqa: E731 - (a word of the queue's, no answer)
    note = _in_words(note) if not seen(_in_words(note)) else ""
    note = note or next((w for p in places for k in _NOTES for w in [_in_words(p.get(k))] if w and not seen(w)), "")
    if not note and isinstance(body.get("decision"), dict):
        note = _in_words(body["decision"].get("reason"))
    edited = _as_record(edited)
    if not isinstance(edited, dict):
        edited = next((r for p in places for k in (*_EDITS, *(["payload", "args", "arguments"] if was_edited else [])) for r in [_as_record(p.get(k))] if isinstance(r, dict) and r), None)
    if was_edited:                                           # a new text of its own is the change; the record beside it may be ours, sent back
        said = next((p[k] for p in places for k in _NEW_TEXT if isinstance(p.get(k), str) and p[k].strip() and not p[k].strip().startswith("{")), None)
        own = isinstance(edited, dict) and any(edited == _as_record(p.get(k)) for p in places for k in ("payload", "args", "arguments"))
        if said and (edited is None or own or "body" not in edited):
            edited = {**({} if own else edited or {}), "body": said}
    if edited is None:                                       # [{"field": "body", "value": "..."}]
        for r in (r for p in places for k in _EDITS if isinstance(p.get(k), list) for r in p[k] if isinstance(r, dict)):
            name, new = (next((r[k] for k in names if isinstance(r.get(k), str)), None) for names in (("field", "name", "path", "key"), ("value", "new", "new_value", "to", "after")))
            if name and new is not None:
                edited = {**(edited or {}), name.strip("/").split(".")[-1].split("/")[-1]: new}
    if edited is None:
        said = next((p[k] for p in places for k in (*_NEW_TEXT, *(["body", "replacement", "text"] if was_edited else [])) if isinstance(p.get(k), str) and p[k].strip()), None)
        edited = {"body": said} if said else None
    for k in ("args", "arguments", "details", "payload", "data", "message"):
        if edited is not None and "body" not in edited and isinstance(edited.get(k), dict):
            edited = edited[k]
    if edited is not None and "body" not in edited:
        k = next((k for k in _THE_TEXT if isinstance(edited.get(k), str) and edited[k].strip()), None)
        if k:
            edited = {**{x: v for x, v in edited.items() if x != k}, "body": edited[k]}
    if edited is not None:
        edited = {k: _new_value(v) for k, v in edited.items()}
        edited = {k: v for k, v in edited.items() if not (k in ("body", "subject") and not isinstance(v, str))}
    asked = [w for p in places for k in ("changes", "edits", "modifications") if isinstance(p.get(k), str) for w in [_in_words(p[k])] if w and w not in note]
    return " ".join([*([note] if note else []), *asked]), edited or None


def coerce(v, schema: dict | None):
    """A value in the type the tool's own input schema asks for (a text for an object, a list for one value)."""
    t = (schema or {}).get("type")
    t = next((x for x in t if x != "null"), None) if isinstance(t, list) else t
    if t == "string" and not isinstance(v, str):
        return json.dumps(v, default=str) if isinstance(v, (dict, list)) else str(v)
    if t in ("number", "integer") and isinstance(v, str):
        try:
            return int(v) if t == "integer" else float(v)
        except ValueError:
            return v
    if t == "array" and not isinstance(v, list):
        return [v]
    if t == "object" and not isinstance(v, dict):
        return {"text": v}
    return v


# Texts for the owner or for our own records may be cut to a tool's length limit, with a mark. A message to a customer is
# never cut: a mail that ends in the middle is worse than one the owner is asked about.
SHORTENABLE = {("approvals", "request"): {"summary"}, ("approvals", "tell"): {"summary"}, ("pipeline", "update"): {"reason"}, ("pipeline", "opt_out"): {"reason"},
               ("pipeline", "inbound"): {"body", "subject"}, ("pipeline", "quote"): {"summary"}, ("pipeline", "owner_policy"): {"summary"}}


def shorten(text: str, limit: int, mark: str) -> str:
    """At most `limit` characters, cut between words, with a mark that says so."""
    if len(text) <= limit:
        return text
    if limit <= len(mark):
        return text[:limit]
    room = limit - len(mark)
    cut = text[:room + 1].rsplit(None, 1)[0] if any(ch.isspace() for ch in text[:room + 1].strip()) else text[:room]
    return cut[:room].rstrip() + mark


def _id_text(name: str, v):
    """An id is a text everywhere in here, however a world writes it (7 and "7" are one company)."""
    if isinstance(v, list):
        return [{k: _id_text(k, x) for k, x in it.items()} if isinstance(it, dict) else it for it in v]
    if (name == "id" or name.endswith("_id")) and isinstance(v, (int, float)) and not isinstance(v, bool):
        return str(int(v)) if float(v).is_integer() else str(v)
    return v


def _walk(node, where=""):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _walk(k, f"{where}/{k}(key)")
            yield from _walk(v, f"{where}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk(v, f"{where}[{i}]")
    elif isinstance(node, str):
        yield where, node


@dataclass
class NormalEvent:
    concept: str
    event_id: str
    fields: dict
    name: str                        # the contract's event type or tool name
    raw: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.concept}:{self.event_id}"


class Contract:
    def __init__(self, data: dict, path: Path | None = None):
        self.data = data or {}
        self.path = path
        self.inbound = self.data.get("inbound") or {}
        self.outbound = self.data.get("outbound") or {}
        self.events = self.inbound.get("events") or {}
        self.common = lambda: {}                  # COMMON_FIELDS as they are now (the bridge sets it)
        self._own_outbound = None                 # the map as written, while names found in this run's world lie over it
        self._validate()

    @classmethod
    def load(cls, path: str | Path) -> "Contract":
        p = Path(path)
        return cls(yaml.safe_load(p.read_text(encoding="utf-8")), p)

    # --- checks ---------------------------------------------------------------------------------------------
    def _validate(self):
        errs = []
        for t in self.inbound.get("tools") or []:
            if not t.get("name"):
                errs.append("an inbound tool has no name")
            if t.get("mode") not in INBOUND_MODES:
                errs.append(f"inbound tool {t.get('name')}: mode must be one of {sorted(INBOUND_MODES)}")
            if t.get("mode") == "concept" and t.get("concept") not in CONCEPTS:
                errs.append(f"inbound tool {t.get('name')}: unknown concept {t.get('concept')!r}")
            if t.get("mode") == "start_session" and not {"run_id", "world_url"} <= set(t.get("fields") or {}):
                errs.append(f"inbound tool {t.get('name')}: fields must say where run_id and world_url are")
            if t.get("answer", "ack") not in ("ack", "inline", "wait"):
                errs.append(f"inbound tool {t.get('name')}: answer must be ack, inline or wait")
        for name, ev in self.events.items():
            if name == "guess":
                continue
            if (ev or {}).get("concept") not in CONCEPTS:
                errs.append(f"event {name}: unknown concept {(ev or {}).get('concept')!r}")
        for svc, ops in self.outbound.items():
            if svc in ("stages", "decisions"):
                continue
            if svc not in SERVICE_OPS:
                errs.append(f"outbound service {svc!r} is not one of {sorted(SERVICE_OPS)}")
                continue
            for op, spec in (ops or {}).items():
                if op not in SERVICE_OPS[svc]:
                    errs.append(f"outbound {svc}.{op} is not one of {sorted(SERVICE_OPS[svc])}")
                elif not (spec or {}).get("tool"):
                    errs.append(f"outbound {svc}.{op} has no tool name")
                else:
                    for arg, ours in ((spec or {}).get("args") or {}).items():
                        if isinstance(ours, str) and not ours.startswith("=") and ours not in SERVICE_OPS[svc][op] + COMMON_FIELDS:
                            errs.append(f"outbound {svc}.{op}: arg {arg} maps from unknown field {ours!r}")
        if errs:
            raise ContractError("; ".join(errs))

    def overlay(self, found: dict | None):
        """Names found in the world of this run (automap.py) over the ones in the file: {"mail": {"send": {...}}}, None
        for an operation this world does not have. Without `found`: the map as it was written."""
        if self._own_outbound is not None:
            self.data["outbound"] = self.outbound = self._own_outbound
            self._own_outbound = None
        if not found:
            return
        self._own_outbound = self.outbound
        new = copy.deepcopy(self.outbound)
        for svc, ops in found.items():
            if svc == "stages":
                new["stages"] = dict(ops)
                continue
            for op, spec in ops.items():
                if spec is None:
                    (new.get(svc) or {}).pop(op, None)
                else:
                    new.setdefault(svc, {})
                    new[svc][op] = {**(new[svc].get(op) or {}), **spec}
        self.data["outbound"] = self.outbound = new
        self._validate()

    def unresolved(self) -> list[str]:
        """Every placeholder still in the map (TODO-CONTRACT)."""
        return [f"{where}: {v}" for where, v in _walk(self.data) if PLACEHOLDER in v]

    @property
    def id(self) -> str:
        c = self.data.get("contract") or {}
        return str(c.get("id") or c.get("name") or "unknown")

    @property
    def version(self) -> str:
        return str((self.data.get("contract") or {}).get("version") or "unknown")

    @property
    def time_unit(self) -> str:
        return str(((self.data.get("contract") or {}).get("time") or {}).get("unit") or "iso")

    # --- inbound ----------------------------------------------------------------------------------------------
    def inbound_tools(self) -> list[dict]:
        return list(self.inbound.get("tools") or [])

    def inbound_tool(self, name: str) -> dict | None:
        return next((t for t in self.inbound_tools() if t.get("name") == name), None)

    def tools_for_list(self) -> list[dict]:
        out = []
        for t in self.inbound_tools():
            out.append({"name": t["name"], "description": t.get("description") or CONCEPTS.get(t.get("concept"), t["mode"]),
                        "inputSchema": t.get("input_schema") or {"type": "object", "additionalProperties": True},
                        **({"outputSchema": t["output_schema"]} if t.get("output_schema") else {})})
        return out

    @staticmethod
    def shape_answer(tool: dict, out: dict) -> dict:
        """Our answer under the contract's names: `output: {their name: our name}` ('=x' is a constant), with
        `output_values: {their name: {our word: their word}}`. A tool without `output` answers in our own names."""
        if not tool.get("output"):
            return out
        shaped = {}
        for theirs, ours in tool["output"].items():
            v = ours[1:] if isinstance(ours, str) and ours.startswith("=") else get_path(out, ours)
            words = (tool.get("output_values") or {}).get(theirs) or {}
            if v is not None:
                shaped[theirs] = words.get(v, v) if isinstance(v, str) else v
        return shaped

    @staticmethod
    def answer_problem(tool: dict, shaped: dict) -> str | None:
        """Why this answer would not pass the tool's own output schema (Sim Hours checks answers against it), or None."""
        if not tool.get("output_schema"):
            return None
        e = next(iter(Draft202012Validator(tool["output_schema"]).iter_errors(shaped)), None)
        return f"{'.'.join(str(p) for p in e.path) or 'answer'}: {e.message[:200]}" if e else None

    def _event_spec(self, etype: str) -> dict | None:
        spec = self.events.get(etype)
        return spec if isinstance(spec, dict) else None

    def _normal(self, concept: str, spec: dict, body: dict, event_id, name: str) -> NormalEvent:
        fields = {}
        for ours, path in (spec.get("fields") or {}).items():
            if isinstance(path, dict) and "path" in path:          # a list of items, each mapped (people)
                items = get_path(body, path["path"])
                if items is None:
                    items = []
                if not isinstance(items, list):                    # review M7: refuse before the ack, not later
                    raise ContractError(f"{name}: {path['path']} must be a list, got {type(items).__name__}")
                fields[ours] = [{k: get_path(it, p) for k, p in (path.get("item") or {}).items()}
                                for it in items if isinstance(it, dict)]
            else:
                fields[ours] = get_path(body, path)
        fields = {k: _id_text(k, v) for k, v in fields.items()}
        if concept == "owner_decision":
            fields["note"], fields["edited"] = owner_words(body, fields.get("note"), fields.get("edited"), self.decision(fields.get("decision")) == "edited")
        elif concept == "owner_change":
            for ours, value in _prices_in_cents(body).items():
                fields[ours] = value if fields.get(ours) is None else fields[ours]
        elif concept == "new_prospect":                        # a mark that says "do not write to them" counts under any name
            self._marks(spec, body, fields)
        for k, v in (spec.get("const") or {}).items():
            fields.setdefault(k, v)
        if event_id in (None, ""):
            # no id in the event: its content is its identity, so an identical re-send is still one event
            event_id = "h-" + hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:24]
        return NormalEvent(concept, str(event_id), fields, name, body if isinstance(body, dict) else {"value": body})

    @staticmethod
    def _marks(spec: dict, body, fields: dict):
        company = body.get("company") if isinstance(body, dict) and isinstance(body.get("company"), dict) else {}
        alone = [worldread.without_people(x) for x in (body, company) if isinstance(x, dict)]            # (a mark on one of the people is theirs)
        fields["no_contact"] = any(worldread.no_contact(x) for x in alone)
        path = (spec.get("fields") or {}).get("people")
        raw = [r for r in get_path(body, path["path"]) or [] if isinstance(r, dict)] if isinstance(path, dict) and "path" in path else []
        fields["not_yet"] = next((got for x in alone for got in [worldread.not_allowed_yet(x)] if got), None)
        for ours, theirs in zip(fields.get("people") or [], raw):
            ours["no_contact"], ours["not_yet"] = worldread.no_contact(theirs), worldread.not_allowed_yet(theirs)
        # the map names the fields we expect; what stands there under other names ("contacts", "primary_contact", "description") is read by its meaning
        seen = worldread.company_of({k: v for k, v in body.items() if worldread._key(k) not in _ENVELOPE}, fields.get("prospect_id") or "?") if isinstance(body, dict) else None
        if not seen:
            return
        fields["people"] = worldread.each_once([x for x in fields.get("people") or [] if x.get("id")] + [{k: v for k, v in x.items() if k != "notes"} for x in seen["people"]])
        there = seen["company"]
        for ours, k in (("company_name", "name"), ("size", "size"), ("builds", "builds"), ("public_notes", "public_notes")):
            if ours in fields and fields[ours] in (None, "") and there[k] not in (None, "", "?"):
                fields[ours] = there[k]
        said = [f"{x['name']}: {x['notes']}" for x in seen["people"] if x["notes"] and x["notes"] not in str(fields.get("public_notes") or "")]
        if said and "public_notes" in fields:
            fields["public_notes"] = ". ".join(str(x).rstrip(". ") for x in (fields["public_notes"], *said) if x)

    def normalize_tool_call(self, tool: dict, arguments: dict, delivery_id: str | None = None) -> NormalEvent | None:
        """One tools/call -> one event (None for describe). `delivery_id` (the webhook-id) identifies an owner
        control that carries no id of its own: on/off/on are three events, not one (review H3)."""
        mode = tool.get("mode")
        if mode in READ_MODES:
            return None
        if mode == "start_session":
            ev = self._normal("run_start", tool, arguments, None, tool["name"])
            rid = ev.fields.get("run_id")
            if rid in (None, "") or isinstance(rid, (dict, list)):
                raise ContractError("the start names no run")
            ev.fields["run_id"] = ev.event_id = str(rid)        # the same run started twice is one session
            return ev
        if mode == "stop":
            eid = get_path(arguments, tool.get("id")) if tool.get("id") else None
            return self._normal("kill_switch", {"fields": tool.get("fields") or {}, "const": {"on": True, "stop": True}},
                                arguments, eid or (f"stop-{delivery_id}" if delivery_id else None), tool["name"])
        if mode == "kill_switch":
            where = tool.get("on") or "on"
            on = bool_value(get_path(arguments, where))
            if on is None:                                      # review H3: "false" must not turn it on
                raise ContractError(f"kill switch: {where} must be true or false, got "
                                    f"{get_path(arguments, where)!r}")
            eid = get_path(arguments, tool.get("id")) if tool.get("id") else None
            if eid in (None, "") and delivery_id:
                eid = f"delivery-{delivery_id}"
            return self._normal("kill_switch", {"const": {"on": on}}, arguments, eid, tool["name"])
        body = get_path(arguments, tool.get("data", "")) if tool.get("data") not in (None, "") else arguments
        body = body if isinstance(body, dict) else {"value": body}
        if mode == "concept":
            spec = self._event_spec(tool.get("event") or "") or {"concept": tool["concept"],
                                                               "fields": tool.get("fields") or {}}
            eid = get_path(arguments, tool.get("id")) if tool.get("id") else None
            return self._normal(tool["concept"], spec, body, eid, tool["name"])
        etype = str(get_path(arguments, tool.get("type") or "type") or "")
        spec = self._event_spec(etype) or {"concept": "ignore", "fields": {}}
        eid = get_path(arguments, tool.get("id")) if tool.get("id") else None
        if eid in (None, ""):
            eid = get_path(body, spec.get("id")) if spec.get("id") else None
        ev = self._normal(spec["concept"], spec, body, eid, etype or tool["name"])
        for ours, path in (tool.get("fields") or {}).items():     # what the envelope itself says (the virtual time)
            if ev.fields.get(ours) is None:
                ev.fields[ours] = get_path(arguments, path)
        return ev

    def normalize_event(self, name: str, body: dict, event_id: str) -> NormalEvent:
        spec = self._event_spec(name)
        return self._normal(spec["concept"], spec, body, event_id, name)

    def normalize_webhook(self, channel: str, envelope: dict, webhook_id: str | None) -> NormalEvent:
        wh = self.inbound.get("webhooks") or {}
        etype = str(get_path(envelope, wh.get("type", "type")) or "")
        body = get_path(envelope, wh.get("data", "data"))
        body = body if isinstance(body, dict) else {}
        spec = self._event_spec(etype) or {"concept": "ignore", "fields": {}}
        eid = get_path(body, spec.get("id")) if spec.get("id") else None
        if eid in (None, ""):
            eid = get_path(envelope, wh.get("id", "id")) or webhook_id
        return self._normal(spec["concept"], spec, body, eid, etype or channel)

    def run_id_of(self, body) -> str | None:
        """The run a message names, if the map says where every message carries it (inbound.run_id)."""
        paths = self.inbound.get("run_id")
        if not paths or not isinstance(body, dict):
            return None
        v = get_path(body, paths)
        return str(v) if v not in (None, "") else None

    # --- outbound -----------------------------------------------------------------------------------------------
    def has(self, service: str, op: str) -> bool:
        spec = (self.outbound.get(service) or {}).get(op)
        return bool(spec and spec.get("tool"))

    def build_call(self, service: str, op: str, values: dict) -> tuple[str, dict]:
        spec = (self.outbound.get(service) or {}).get(op)
        if not spec:
            raise ContractError(f"the contract map has no {service}.{op}")
        args, values = {}, {**{k: v for k, v in self.common().items() if v is not None}, **values}
        for arg, ours in (spec.get("args") or {}).items():
            if isinstance(ours, str) and ours.startswith("="):
                v = ours[1:]
            else:
                v = values.get(ours)
                words = (spec.get("values") or {}).get(arg)       # their word for ours ('*': every other one)
                if words and v is not None:
                    v = words.get(str(v), words.get("*", v))
            if v is not None:
                schema = (spec.get("types") or {}).get(arg) or {}
                v = coerce(v, schema)
                limit = schema.get("maxLength")
                if isinstance(v, str) and isinstance(limit, int) and len(v) > limit:
                    if ours not in SHORTENABLE.get((service, op), ()):
                        raise SendRefused("validation", f"{spec['tool']} takes at most {limit} characters in {arg!r}; this one has "
                                            f"{len(v)}. It was not cut and not sent")
                    whole = any(x == "args" for x in (spec.get("args") or {}).values())
                    v = shorten(v, limit, " ... (cut; full text in the details)" if whole else f" ... (cut from {len(v)} characters)")
                set_path(args, arg, v)
        return spec["tool"], args

    def read_result(self, service: str, op: str, parsed) -> dict:
        spec = (self.outbound.get(service) or {}).get(op) or {}
        body = parsed if isinstance(parsed, dict) else {"text": parsed}
        out = {ours: get_path(body, path) for ours, path in (spec.get("result") or {}).items()}
        for wrap in ("data", "result", "record", "item"):          # {"ok": true, "data": {...}}: the answer is inside
            if isinstance(body.get(wrap), dict):
                for ours, path in (spec.get("result") or {}).items():
                    if out[ours] is None:
                        out[ours] = get_path(body[wrap], path)
        out["_raw"] = body
        return out

    def required(self, service: str, op: str) -> list[str]:
        spec = (self.outbound.get(service) or {}).get(op) or {}
        if "required" in spec:
            return list(spec.get("required") or [])
        return list(DEFAULT_REQUIRED.get((service, op), []))

    def success_values(self, service: str, op: str) -> set[str]:
        spec = (self.outbound.get(service) or {}).get(op) or {}
        return {str(v).lower() for v in spec.get("success_values") or SUCCESS_WORDS}

    def provider_dedupes(self, service: str, op: str) -> bool:
        """The map says the provider itself drops a repeated idempotency key: a resend is safe (review H4)."""
        return bool(((self.outbound.get(service) or {}).get(op) or {}).get("provider_dedupes"))

    def duplicate_values(self, service: str, op: str) -> set[str]:
        spec = (self.outbound.get(service) or {}).get(op) or {}
        return {str(v).lower() for v in spec.get("duplicate_values") or ["duplicate", "already_sent", "already sent"]}

    def stage(self, opagent_stage: str) -> str | None:
        """opagent pipeline stage -> the pipeline record's stage name (None: not mirrored)."""
        stages = self.outbound.get("stages") or {}
        if not stages:
            return opagent_stage
        return stages.get(opagent_stage)

    def undecided(self, value, question: bool = False) -> bool:
        """Does this word say that nobody has decided yet? A word that is neither this nor a decision goes to the owner."""
        return re.sub(r"[\s-]+", "_", str(value if value is not None else "").strip().lower()) in (UNDECIDED | ANSWERED if question else UNDECIDED)

    @staticmethod
    def decision_note(value, note) -> str:
        """The owner's note; when the queue closed the item because nobody answered, that is what it says (it is no refusal of
        the owner's: a rule is kept, a team is asked about once more, a text is put to them again)."""
        v = re.sub(r"[\s-]+", "_", str(value or "").strip().lower())
        return str(note or "") or (RAN_OUT if v in ("expired", "timed_out", "timeout", "lapsed") else "")

    def decision(self, value, question: bool = False, note=None) -> str | None:
        """The approval queue's decision word -> approved | rejected | edited (None: not a decision yet). question: the item is one of our
        questions, so "answered" settles it when an answer came with it. "Seen" alone settles nothing: the answer may still come."""
        table = {k: [*((self.outbound.get("decisions") or {}).get(k) or []), *words] for k, words in DECISIONS.items()}
        if isinstance(value, dict):                          # {"value": "approved", "reason": ...}
            value = next((value[k] for k in ("value", "decision", "status", "outcome", "result") if value.get(k) is not None), None)
        if isinstance(value, bool):
            return "approved" if value else "rejected"
        v = re.sub(r"[\s-]+", "_", str(value or "").strip().lower())
        v = {"true": "approved", "false": "rejected"}.get(v, v)
        if question and v in ANSWERED and str(note or "").strip():
            return "approved"
        for ours, words in table.items():
            # YAML reads a bare yes or no in the map as true or false: the word that was written counts
            if v in [("yes" if w else "no") if isinstance(w, bool) else re.sub(r"[\s-]+", "_", str(w).lower()) for w in words]:
                return ours
        return None
