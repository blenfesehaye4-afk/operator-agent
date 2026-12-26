"""MCP client (streamable HTTP, JSON-RPC 2.0) for the world's service tools, stdlib only.

Trimmed from the student's own Week 2 client (TRP2 Week 2 Interim, harness/mcp_client.py): initialize handshake and
Mcp-Session-Id, JSON or SSE answers, in-band outage detection ({"status": "unavailable"} inside a successful call),
JSON-RPC errors other than bad-method/bad-params read as outages (Week 2 saw {"code": 0, "message": ""} during a
Sim Hours slow stretch), "run_ended" stops all further calls.

What changed for Week 3: no sleeping retry loop inside a call. A failed call raises at once, classified the way
opagent's executor reads failures (opagent.services.ServiceDown / SendRefused, classify_failure): the caller's
durable ledger retries on VIRTUAL time with F19's backoff, so a restart never loses a retry and a slow world never
blocks the endpoint.

Which failures leave a write's outcome unknown (review H4; these say "no response (the call may have arrived)", which
opagent's classify_failure reads as maybe-delivered, so a write is looked up by its key before any resend):
  a timeout, a reset or cut answer, HTTP 500/502/504 and other 5xx except 503, an empty or unreadable answer, an answer
  for another request id, a JSON-RPC error other than bad-request/method/params (code 0, internal error).
Read as NOT done (retried later without a lookup): connection refused or never made (nothing sent; a connection that gets lost is made anew after
1.5 seconds and then slower, while the call has time), HTTP 408/425/429/503, an in-band
{"status": "unavailable"}, a tool error that says unavailable/try again. Refusals (4xx, bad params, isError with no
outage words) are never retried. These are assumptions about the world's meaning to confirm on Wednesday (open risk 9).

SSE answers are read line by line (LF or CRLF) and returned as soon as the matching JSON-RPC answer arrives (H8); the
protocol version the server chose in `initialize` is sent on every later call.
"""
from __future__ import annotations

import http.client
import json
import re
import select
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from opagent.services import SendRefused, ServiceDown

PROTOCOL_VERSION = "2025-06-18"
_ENDED = re.compile(r"run_ended|run has ended|run is over|run is closed|token_expired|token has expired", re.I)
_TRANSIENT_WORDS = ("503", "502", "504", "service unavailable", "temporarily", "try again", "timeout", "timed out",
                    "429", "rate limit", "overloaded", "unavailable", "busy", "is down", "are down", "offline", "maintenance", "outage")
_BUSINESS_WORDS = ("stock", "inventory", "backorder", "sold out", "discontinued")


# "This time is unavailable.", "The owner is busy at that time.": the calendar's answer about a time, not about itself. Only asked when a call is booked:
# "Mail is busy, try again at another time" is an outage
_TAKEN = re.compile(r"\b(?<!at this )(?<!at the )(?:slot|time|hour|appointment|owner|date|window)s?\b[^.;]{0,40}\b(?:unavailable|not available|busy|taken|booked|occupied|no longer)\b|"
                    r"\balready (?:taken|booked|reserved|occupied)\b|\b(?:another|a different|some other) (?:time|slot|date)\b|\b(?:busy|unavailable|not available|not free) (?:at|on|in) that\b|"
                    r"\b\d{1,2}[:.]\d{2}\b[^.;]{0,30}\b(?:unavailable|not available|busy|taken|booked)\b|\bconflicts?\b|\boverlap\w*|\bno availability\b|\bheld by\b|"
                    r"(?-i:\b(?!(?:Calendar|Booking|Scheduling|Mail|It|This|That|The|Tool|Request|Currently|Api)\b)[A-Z][a-z]+) is (?:busy|booked|unavailable|away|not available)\b", re.I)
_THE_SERVICE = re.compile(r"\bservice\b|\bserver\b|\bsystem\b|\bbackend\b|\bupstream\b|\bgateway\b|\bapi\b|\bprovider\b|\bdown\b|\boffline\b|outage|maintenance|\b(?:429|50[234])\b|"
                          r"rate.?limit|too many (?:requests|calls)|overload|temporar|timed? ?out", re.I)


def says_taken(text: str) -> bool:
    return bool(_TAKEN.search(text)) and not _THE_SERVICE.search(text)


class RunEnded(SendRefused):
    def __init__(self, message: str):
        super().__init__("permission", message)


def _inband_outage(parsed) -> bool:
    """Week 2: Halden 2.0.0 answered {"ok": true, "data": {"status": "unavailable", "response": {"status": 503}}}."""
    if not isinstance(parsed, dict):
        return False
    d = parsed.get("data") if isinstance(parsed.get("data"), dict) else parsed
    st = str(d.get("status") or "").strip().lower()
    resp = d.get("response") if isinstance(d.get("response"), dict) else {}
    err = str(resp.get("error") or d.get("error") or "").strip().lower()
    code = resp.get("status") if isinstance(resp.get("status"), int) else None
    hit = st in ("unavailable", "service_unavailable", "timeout") or \
        err in ("service_unavailable", "unavailable", "timeout", "overloaded", "rate_limited") or code in (429, 502, 503, 504)
    return hit and not any(w in json.dumps(parsed).lower() for w in _BUSINESS_WORDS)


def _slot_taken(parsed) -> bool:
    """{"status": "unavailable", "message": "Slot already taken"}: refused, though the answer is not marked as an error."""
    if not isinstance(parsed, dict):
        return False
    d = parsed.get("data") if isinstance(parsed.get("data"), dict) else parsed
    return str(d.get("status") or "").strip().lower() in ("unavailable", "taken", "busy", "conflict") and \
        says_taken(" ".join(str(d.get(k) or "") for k in ("message", "error", "reason", "detail", "note")))


_ERROR_KEYS = ("error", "errors", "error_message")
_AROUND_AN_ERROR = {*_ERROR_KEYS, "ok", "success", "accepted", "status", "code", "error_code", "message", "detail", "details", "hint", "request_id",
                    "retryable", "trace_id"}


def error_in(parsed) -> str | None:
    """The error an answer consists of, though it is not marked as one ({"error": "person_id unknown"}). A record that has
    an error field among its own facts (an order that failed) is not an error: it is the record."""
    if not isinstance(parsed, dict) or not any(parsed.get(k) for k in _ERROR_KEYS):
        return None
    if any(parsed.get(k) is True for k in ("ok", "success", "accepted")) or {str(k).lower() for k in parsed} - _AROUND_AN_ERROR:
        return None
    return json.dumps(parsed, default=str)


_ENVELOPE = {"ok", "data", "error", "grade"}


def opened(parsed) -> tuple[object, str | None]:
    """(what the tool itself said, its error in words). Every answer of Sim Hours comes in {"ok", "data", "error", "grade"}, and that of a service once
    more in {"status", "replayed", "response", "tool"} (all runs of Week 2). Read as it came, "ap_1" was nowhere and an error looked like a success."""
    if not isinstance(parsed, dict) or not _ENVELOPE <= set(parsed):
        return parsed, None
    err, data = parsed["error"], parsed["data"]
    if err or parsed["ok"] is False:
        return parsed, " ".join(str(err.get(k)) for k in ("code", "message") if err.get(k)) or "error" if isinstance(err, dict) else str(err or "error")
    if isinstance(data, dict) and {"status", "response"} <= set(data):
        said = data["response"]
        if str(data["status"]).strip().lower() not in ("ok", "success"):
            return said, json.dumps(said, default=str) if said else str(data["status"])
        return said, None
    return data, None


_THEIR_FAULT = re.compile(r"\b(?:service|internal|server) error\b")
_NOT_NOW = re.compile(r"\bphase closed\b|\brate limited\b|\bquota\b|\btoo many\b|\bdaily limit\b")


def _refusal_kind(text: str) -> str:
    t = text.lower()
    if re.search(r"\b401\b|unauthori[sz]ed|credential|invalid token|token (expired|revoked)", t):
        return "auth"
    if re.search(r"\b403\b|forbidden|not permitted|permission|not allowed", t):
        return "permission"
    return "validation"


NOT_FROM_THE_DOOR = {"host", "content-length", "content-type", "accept", "transfer-encoding", "connection",
                     "mcp-session-id", "mcp-protocol-version"}
MAYBE = "no response (the call may have arrived)"     # classify_failure reads this as maybe-delivered (F18)


def _read_sse(resp, want_id):
    """Read an SSE answer line by line (LF or CRLF) and return the JSON text of the message that answers `want_id`
    as soon as it arrives: a stream the server keeps open after the result must not run into our timeout (H8)."""
    data: list[str] = []

    def dispatch():
        payload = "\n".join(data)
        data.clear()
        if not payload:
            return None
        try:
            obj = json.loads(payload)
        except ValueError:
            return None
        if isinstance(obj, dict) and "id" in obj and obj.get("id") == want_id and ("result" in obj or "error" in obj):
            return payload
        return None

    while True:
        raw = resp.readline()
        if not raw:
            return dispatch()
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line == "":
            hit = dispatch()
            if hit is not None:
                return hit
            continue
        if line.startswith(":"):
            continue
        if line.startswith("data:"):
            v = line[5:]
            data.append(v[1:] if v.startswith(" ") else v)


CONNECT_S = (1.5, 2.5, 4.0)      # a connection that is not there after this long is tried anew (the last one again and again): every tenth one to Sim Hours was lost and hung for 15 s (26 Dec 2026)
IDLE_S = 20.0                    # a line kept open longer than this is not trusted any more


class _Lines:
    """The open connections to one server, used again for the next call: fewer to set up, fewer that can get lost."""

    def __init__(self, url: str):
        u = urllib.parse.urlsplit(url)
        self.tls, self.host, self.port = u.scheme == "https", u.hostname or "", u.port or (443 if u.scheme == "https" else 80)
        self.path = (u.path or "/") + (f"?{u.query}" if u.query else "")
        self.free: list[tuple[float, http.client.HTTPConnection]] = []
        self.lock = threading.Lock()

    def take(self, patience: float) -> http.client.HTTPConnection:
        while True:
            with self.lock:
                at, line = self.free.pop() if self.free else (0.0, None)
            if line is None:
                return self._new(patience)
            # (something to read on a line where we asked nothing: they have hung up)
            if time.monotonic() - at < IDLE_S and line.sock is not None and not select.select([line.sock], [], [], 0)[0]:
                return line
            line.close()

    def _new(self, patience: float) -> http.client.HTTPConnection:
        until, last, n = time.monotonic() + max(patience, 0.1), None, 0
        while last is None or time.monotonic() < until:
            wait = max(0.1, min(CONNECT_S[min(n, len(CONNECT_S) - 1)], until - time.monotonic()))
            n += 1
            line = http.client.HTTPSConnection(self.host, self.port, timeout=wait, context=_tls()) if self.tls else http.client.HTTPConnection(self.host, self.port, timeout=wait)
            try:
                line.connect()
                return line
            except (ssl.SSLCertVerificationError, ConnectionRefusedError, socket.gaierror) as e:
                line.close()
                raise ServiceDown(f"503 connection refused, not sent: {str(e)[:150]}") from None
            except OSError as e:                             # lost on the way: nothing of the call was sent yet
                line.close()
                last = e
        raise ServiceDown(f"503 no connection, not sent: {str(last).replace('timed out', 'nobody answered')[:150]}")

    def give_back(self, line: http.client.HTTPConnection):
        with self.lock:
            if line.sock is not None and len(self.free) < 8:
                self.free.append((time.monotonic(), line))
                return
        line.close()


_TLS = None


def _tls() -> ssl.SSLContext:
    global _TLS
    if _TLS is None:
        _TLS = ssl.create_default_context()
    return _TLS


class HttpTransport:
    """POST one JSON-RPC message to the world URL. Returns (status, content_type, text) or raises ServiceDown.
    A failure before anything was sent (connection refused, name not found) is 'not sent'; a failure after the
    request may have reached the world (timeout, reset, cut answer) says MAYBE, so a write is looked up before any
    resend (H4)."""

    def __init__(self, url: str, token: str | None = None, timeout: float = 45.0, headers: dict | None = None):
        self.url, self.token, self.timeout = url, token, timeout
        # the door's own headers (contract 1.0.0: mcp.headers with the run's bearer token); ours below win, except that
        # an Authorization header of the door is used as it came
        self.headers = {str(k): str(v) for k, v in (headers or {}).items()
                        if re.fullmatch(r"[A-Za-z0-9-]+", str(k)) and not re.search(r"[\r\n]", str(v))
                        and str(k).lower() not in NOT_FROM_THE_DOOR}
        self.session_id = None
        self.protocol_version = PROTOCOL_VERSION
        # (behind a proxy of the machine's own urllib does it, which knows how)
        self.lines = None if urllib.request.getproxies().get(urllib.parse.urlsplit(url).scheme) else _Lines(url)

    def post(self, msg: dict) -> tuple[int, str, str]:
        headers = {**self.headers, "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "MCP-Protocol-Version": self.protocol_version}
        if self.token and not any(k.lower() == "authorization" for k in self.headers):
            headers["Authorization"] = f"Bearer {self.token}"
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        if self.lines is not None:
            return self._post(json.dumps(msg, default=str).encode(), headers, msg.get("id"))
        req = urllib.request.Request(self.url, data=json.dumps(msg, default=str).encode(), headers=headers,
                                     method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                sid = resp.headers.get("Mcp-Session-Id")
                if sid:
                    self.session_id = sid
                ctype = resp.headers.get("Content-Type", "") or ""
                if "text/event-stream" in ctype.lower():
                    hit = _read_sse(resp, msg.get("id"))
                    return resp.status, "application/json", hit or ""
                return resp.status, ctype, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "replace")[:300]
            except Exception:  # noqa: BLE001
                pass
            return e.code, "", body
        except urllib.error.URLError as e:
            raise _connection_error(e.reason)
        except (OSError, http.client.HTTPException) as e:   # socket timeout, reset, cut answer
            raise _connection_error(e)

    def _post(self, body: bytes, headers: dict, want_id) -> tuple[int, str, str]:
        line = self.lines.take(self.timeout)                 # nothing is sent before there is a line: a lost connection is no lost call
        whole = False
        try:
            line.sock.settimeout(self.timeout)
            line.request("POST", self.lines.path, body=body, headers=headers)
            resp = line.getresponse()
            sid, ctype = resp.headers.get("Mcp-Session-Id"), resp.headers.get("Content-Type", "") or ""
            if resp.status >= 300:                           # (a redirect is not followed: our key goes to nobody else)
                return resp.status, "", resp.read(300).decode("utf-8", "replace")
            if sid:
                self.session_id = sid
            if "text/event-stream" in ctype.lower():
                return resp.status, "application/json", _read_sse(resp, want_id) or ""
            text = resp.read().decode("utf-8", "replace")
            whole = not resp.will_close
            return resp.status, ctype, text
        except (OSError, http.client.HTTPException) as e:    # timeout, reset, cut answer: it may have arrived
            raise _connection_error(e) from None
        finally:
            if whole:
                self.lines.give_back(line)
            else:
                line.close()


def _connection_error(reason) -> ServiceDown:
    text = str(reason)
    if isinstance(reason, (ConnectionRefusedError, socket.gaierror)):
        return ServiceDown(f"503 connection refused, not sent: {text[:150]}")
    if isinstance(reason, TimeoutError) or "timed out" in text:
        return ServiceDown(f"504 timed out: {MAYBE}")
    return ServiceDown(f"503 connection failed, {MAYBE}: {text[:150]}")


SILENT_CALLS = 3                 # so many calls in a row without an answer: ask the world whether it is there at all


class WorldClient:
    def __init__(self, transport, on_call=None, gate=None, scrub=None):
        self.t = transport
        self.scrub = scrub or (lambda text: text)      # takes the door's secrets out of whatever the world sends back
        self.on_call = on_call            # (tool, ok, note) -> None, for the endpoint's call log
        self.gate = gate                  # (tool, essential) -> None or raises: kill switch, run end, missing tool, budget
        self.ended = False
        self.books = lambda tool: False   # (tool) -> does it book a call? Only then "that time is taken" is an answer (the bridge sets it)
        self._id = 0
        self._lock = threading.Lock()
        self._initialized = False
        self.silent = 0                   # calls in a row without a usable answer, whichever tool
        self.on_silence = None            # () -> None, told from the third one on: is it one service or the whole world? (the bridge asks)

    def _next(self) -> int:
        with self._lock:
            self._id += 1
            return self._id

    def _rpc(self, method: str, params: dict | None = None, notify: bool = False):
        if self.ended:
            raise RunEnded("run_ended: the run is over; no call sent")
        msg = {"jsonrpc": "2.0", "method": method}
        if not notify:
            msg["id"] = self._next()
        if params is not None:
            msg["params"] = params
        code, ctype, text = self.t.post(msg)
        text = self.scrub(text)
        if code in (408, 425, 429):
            raise ServiceDown(f"HTTP {code} {text[:200]}")                  # refused before acting: not done
        if code == 503:
            raise ServiceDown(f"HTTP 503 unavailable {text[:200]}")          # the service says it is down: not done
        if code >= 500:
            raise ServiceDown(f"HTTP {code} {MAYBE}: {text[:200]}")         # a gateway error after the request: unknown
        if code == 404 and getattr(self.t, "session_id", None):
            self.t.session_id, self._initialized = None, False      # session expired: initialize again next call
            raise ServiceDown("503 session expired (HTTP 404), re-initializing")
        if code >= 400:
            if _ENDED.search(text):
                self.ended = True
                raise RunEnded(f"run_ended: HTTP {code} {text[:200]}")
            raise SendRefused(_refusal_kind(f"{code} {text}"), f"HTTP {code} {text[:200]}")
        if notify:
            return None
        resp = None
        if text.strip():
            try:
                resp = json.loads(text)
            except ValueError:
                raise ServiceDown(f"504 unreadable answer, {MAYBE}: {text[:120]}")
        if resp is None:
            raise ServiceDown(f"504 empty answer from the world, {MAYBE}")
        if not isinstance(resp, dict) or resp.get("id") != msg["id"]:          # M7: an array, or another call's answer
            raise ServiceDown(f"504 the answer is not for this call, {MAYBE}: {text[:120]}")
        if "error" in resp:
            err = resp["error"] if isinstance(resp["error"], dict) else {"message": str(resp["error"])}
            code_ = err.get("code")
            msg_ = str(err.get("message") or "")
            if _ENDED.search(msg_):
                self.ended = True
                raise RunEnded(f"run_ended: {msg_}")
            if code_ in (-32600, -32601, -32602, -32700) or self.books((params or {}).get("name")) and says_taken(msg_):
                raise SendRefused("validation", f"JSON-RPC {code_}: {msg_[:200]}")
            # empty / code 0 / internal / server errors: the world may have acted before it failed (H4), so the
            # outcome is unknown: a write is looked up by its key before any resend (Week 2: {"code": 0,
            # "message": ""} during a slow stretch).
            raise ServiceDown(f"503 world error (code {code_}), {MAYBE}: {msg_[:150] or 'empty error'}")
        if "result" not in resp:
            raise ServiceDown(f"504 an answer with no result, {MAYBE}")
        return resp.get("result")

    def initialize(self):
        if self._initialized:
            return
        res = self._rpc("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                       "clientInfo": {"name": "operator-endpoint", "version": "0.2"}})
        pv = res.get("protocolVersion") if isinstance(res, dict) else None
        if isinstance(pv, str) and pv and hasattr(self.t, "protocol_version"):
            self.t.protocol_version = pv                     # H8: the version the server chose, on every later call
        try:
            self._rpc("notifications/initialized", notify=True)
        except SendRefused:
            pass                                             # a server that refuses the notification still serves
        self._initialized = True

    def list_tools(self) -> list[dict]:
        """Every page of the world's tools/list."""
        self.initialize()
        tools, cursor, seen = [], None, set()
        for _ in range(20):
            res = self._rpc("tools/list", {"cursor": cursor} if cursor else {})
            res = res if isinstance(res, dict) else {}
            tools += res.get("tools") if isinstance(res.get("tools"), list) else []
            cursor = res.get("nextCursor")
            if not cursor or str(cursor) in seen:              # the same mark again: this list goes round in a circle
                break
            seen.add(str(cursor))
        return tools

    def call(self, tool: str, args: dict, essential: bool = False):
        """One attempt. Returns the parsed answer; raises ServiceDown (retry later) or SendRefused (do not).
        essential: may use the part of the run's call budget that is kept back (session.must_record)."""
        try:
            if self.gate is not None:
                self.gate(tool, essential)                   # H2: kill switch / run end, re-read before every call
            self.initialize()
            res = self._rpc("tools/call", {"name": tool, "arguments": args})
            if res is None:
                res = {}
            if not isinstance(res, dict):
                raise ServiceDown(f"504 {tool}: unreadable result, {MAYBE}")
            parsed = self._parse(res)
            taken = self.books(tool) and _slot_taken(parsed)
            if _inband_outage(parsed) and not taken:
                raise ServiceDown(f"503 {tool}: service unavailable (in the answer): {json.dumps(parsed)[:200]}")
            parsed, wrong = opened(parsed)
            if res.get("isError") or error_in(parsed) or taken or wrong:
                text = wrong or (parsed if isinstance(parsed, str) else json.dumps(parsed))
                if _ENDED.search(text):
                    self.ended = True
                    raise RunEnded(f"run_ended: {text[:200]}")
                low = text.lower().replace("_", " ")
                if _THEIR_FAULT.search(low):
                    raise ServiceDown(f"500 {tool}: {MAYBE}: {text[:200]}")
                if _NOT_NOW.search(low):
                    raise ServiceDown(f"429 {tool}: {text[:200]}")
                if any(w in low for w in _TRANSIENT_WORDS) and not any(w in low for w in _BUSINESS_WORDS) and not (self.books(tool) and says_taken(text)):
                    raise ServiceDown(f"503 {tool}: {text[:200]}")
                raise SendRefused(_refusal_kind(text), f"{tool}: {text[:200]}")
        except (ServiceDown, SendRefused) as e:
            if self.on_call:
                self.on_call(tool, False, str(e))
            if isinstance(e, SendRefused):
                self.silent = 0
            elif not getattr(e, "not_a_failure", False):
                self.silent += 1
                if self.silent >= SILENT_CALLS and self.on_silence:
                    self.on_silence()
            raise
        self.silent = 0
        if self.on_call:
            self.on_call(tool, True, "")
        return parsed

    def answers(self, tool: str, args: dict) -> bool:
        """Is this tool there at all? Asked past the gate, which is shut while the world is silent. Any word about the question is an answer."""
        try:
            self.initialize()
            res = self._rpc("tools/call", {"name": tool, "arguments": args})
            return isinstance(res, dict) and not _inband_outage(self._parse(res))
        except (SendRefused, RunEnded):
            return True
        except ServiceDown:
            return False

    @staticmethod
    def _parse(res: dict):
        if res.get("structuredContent") is not None:
            return res["structuredContent"]
        content = res.get("content") if isinstance(res.get("content"), list) else []     # M7: null or not a list
        texts = [str(c.get("text") or "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
        joined = "\n".join(texts).strip()
        if not joined:
            return {}
        try:
            return json.loads(joined)
        except ValueError:
            return joined
