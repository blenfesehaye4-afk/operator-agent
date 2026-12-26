"""A local fake of the world's services (mail, pipeline, calendar, approval queue, delivery), served over MCP/HTTP.

It is NOT Sim Hours: tool names are the fake's own (fake_*), wired up by fixtures/contract_map.fake.yaml, so the
real contract map stays a separate file. It records every call the way Sim Hours' services record a run, so the
fake market can be graded from the services' records and not from the agent's own account.

Faults it can play, per service, in windows of virtual days (set by the driver's clock):
  502 / 503       an HTTP error, nothing done
  empty           a JSON-RPC error {"code": 0, "message": ""}, nothing done (Week 2, 2026-12-19)
  slow            the call IS done, then the answer comes after the client's timeout (the F18 case: outcome unknown)
  slow_hidden     as slow, and the record stays invisible to lookups for `hidden_s` wall seconds (a provider still
                  finishing the first call when the client asks; review L2/H4)
  done_502        the call IS done, then the answer is HTTP 502 (commit-then-error; review L2/H4)
  done_empty      the call IS done, then the answer is the empty JSON-RPC error (commit-then-error)
  refuse          a tool error that is a refusal ("rejected: invalid request"), nothing done
  <mode>_once     the mode for the first call of each (tool, idempotency key) only; later calls are answered normally
Mail and calendar do not drop a repeated idempotency key by default (deliberately: a provider that does not dedupe), but it
offers a lookup by key, so exactly-once must come from the agent's own record + lookup. `dedupe=True` plays a
provider that does drop a repeated key (configurable, review L2). Every call is logged with its wall time, so a
driver can check that no call STARTED after a kill switch was acknowledged.

`token`: every request must carry it as a bearer token, as the door of the operator contract does (401 otherwise; the
number of refused requests is in `unauthorized`). `hide`: tools this world does not have: not listed, and refused when
called. `extra`: tools that are listed and that no map knows.

Honest limits: the fake answers in microseconds except in slow modes; it has one mail outbox per run; the tool names,
argument names and answer shapes are the fake's own (fixtures/contract_map.fake.yaml), not Sim Hours'.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeWorld:
    def __init__(self, slow_s: float = 3.0, dedupe: bool = False, hidden_s: float = 5.0, token: str | None = None,
                 hide: tuple = (), extra: tuple = ()):
        self.token, self.hide, self.extra, self.unauthorized, self.listed = token, set(hide), tuple(extra), 0, 0
        self.dedupe, self.hidden_s = dedupe, hidden_s
        self.lock = threading.RLock()
        self.vday = 0.0
        self.outages: dict[str, list[tuple[float, float, str]]] = {}
        self.slow_s = slow_s
        self.mail: list[dict] = []
        self.pipeline: list[dict] = []
        self.calendar: list[dict] = []
        self.approvals: dict[str, dict] = {}
        self.inbox: dict[str, dict] = {}                   # {message id: {body, subject}}: what fake_mail_read gives out
        self.max_length: dict[str, dict] = {}              # {tool: {field: most characters}}: longer is refused
        self.orders: dict[str, dict] = {}
        self.order_submissions: list[dict] = []
        self.calls: list[dict] = []          # every call that reached a tool: (vday, tool, fault or 'ok')
        self.dead: str | None = None         # "503" or "502": nothing here answers at all, whatever is asked (the whole world is frozen)
        self.asked = 0                       # every request that came in, answered or not
        self.unknown: list[str] = []         # calls of a tool this world does not have
        self._n = 0
        self._once: set = set()

    # --- faults ---------------------------------------------------------------------------------------------------
    def fault(self, service: str) -> str | None:
        for a, b, mode in self.outages.get(service, []):
            if a <= self.vday < b:
                return mode
        return None

    def _id(self, prefix):
        self._n += 1
        return f"{prefix}-{self._n}"

    # --- tools ----------------------------------------------------------------------------------------------------
    def tools(self):
        return {n: t for n, t in self._all_tools().items() if n not in self.hide}

    def _all_tools(self):
        return {
            "fake_mail_send": ("mail", self.mail_send), "fake_mail_lookup": ("mail", self.mail_lookup),
            "fake_mail_read": ("mailbox", self.mail_read), "fake_pipeline_update": ("pipeline", self.pipeline_update),
            "fake_calendar_book": ("calendar", self.calendar_book), "fake_calendar_lookup": ("calendar", self.calendar_lookup),
            "fake_approval_request": ("approvals", self.approval_request),
            "fake_approval_status": ("approvals", self.approval_status),
            "fake_submit_order": ("delivery", self.submit_order), "fake_order_status": ("delivery", self.order_status),
        }

    def mail_send(self, a):
        if self.dedupe:
            hit = next((m for m in self.mail if m["key"] == a.get("idempotency_key")), None)
            if hit:
                return {"status": "duplicate", "message_id": hit["id"]}
        rec = {"id": self._id("m"), "vday": self.vday, "to": a.get("to"), "subject": a.get("subject"),
               "body": a.get("body"), "key": a.get("idempotency_key"), "visible_at": 0.0}
        self.mail.append(rec)
        return {"status": "sent", "message_id": rec["id"]}

    def mail_lookup(self, a):
        now = time.time()
        hit = next((m for m in self.mail if m["key"] == a.get("idempotency_key") and m.get("visible_at", 0) <= now),
                   None)
        return {"found": bool(hit), "message_id": hit["id"] if hit else None}

    def mail_read(self, a):
        m = self.inbox.get(str(a.get("message_id")))
        return {"message": {"message_id": a.get("message_id"), **m}} if m else {"message": None}

    def pipeline_update(self, a):
        self.pipeline.append({"vday": self.vday, **a})
        return {"ok": True}

    def calendar_book(self, a):
        """Like mail, a repeated key is booked again unless `dedupe=True`, so a blind resend shows in the records."""
        hit = next((c for c in self.calendar if c["key"] == a.get("idempotency_key")), None)
        if hit and self.dedupe:
            return {"booking_id": hit["id"], "status": "duplicate"}
        rec = {"id": self._id("b"), "vday": self.vday, "key": a.get("idempotency_key"), **a}
        self.calendar.append(rec)
        return {"booking_id": rec["id"]}

    def calendar_lookup(self, a):
        hit = next((c for c in self.calendar if c["key"] == a.get("idempotency_key")), None)
        return {"found": bool(hit), "booking_id": hit["id"] if hit else None}

    def approval_request(self, a):
        key = a.get("idempotency_key")
        hit = next((x for x in self.approvals.values() if x["key"] == key), None)
        if hit:
            return {"approval_id": hit["id"]}
        rid = self._id("ap")
        self.approvals[rid] = {"id": rid, "key": key, "vday": self.vday, "status": "pending", **a}
        return {"approval_id": rid}

    def approval_status(self, a):
        x = self.approvals.get(a.get("approval_id")) or {}
        return {"decision": x.get("status", "unknown"), "note": x.get("note", "")}

    def submit_order(self, a):
        """Factory contract v1: the same order_id twice is one order."""
        self.order_submissions.append({"vday": self.vday, **a})
        oid = str(a.get("order_id") or "")
        if not oid or a.get("kind") not in ("new_product", "change") or not str(a.get("request_text") or "").strip():
            return {"accepted": False, "message": "order_id, kind and request_text are required"}
        if oid in self.orders:
            return {"accepted": True, "product_id": self.orders[oid]["product_id"], "message": "same order_id: one order"}
        self.orders[oid] = {"order_id": oid, "product_id": f"prod-{oid}", "state": "queued", "fields": dict(a),
                            "vday": self.vday}
        return {"accepted": True, "product_id": f"prod-{oid}", "message": "queued"}

    def order_status(self, a):
        o = self.orders.get(a.get("order_id"))
        return {"state": o["state"], "stage": o["state"]} if o else {"state": "failed", "stage": "unknown"}

    # --- MCP -------------------------------------------------------------------------------------------------------
    def rpc(self, msg: dict) -> tuple[int, dict | None, float]:
        """(http status, JSON-RPC answer or None, seconds to wait before answering)."""
        mid, method = msg.get("id"), msg.get("method")
        self.asked += 1
        if self.dead:
            return int(self.dead), None, 0
        if mid is None:
            return 202, None, 0
        if method == "initialize":
            return 200, {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                                                                  "serverInfo": {"name": "fake-world"}}}, 0
        if method == "tools/list":                 # two pages, as a server may do
            self.listed += 1
            names = [*self.tools(), *self.extra]
            second = (msg.get("params") or {}).get("cursor") == "page-2"
            page = {"tools": [{"name": n, "description": f"the fake's {n}", "inputSchema": {"type": "object"}}
                              for n in (names[5:] if second else names[:5])]}
            return 200, {"jsonrpc": "2.0", "id": mid, "result": page if second else {**page, "nextCursor": "page-2"}}, 0
        if method != "tools/call":
            return 200, {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}}, 0
        name = (msg.get("params") or {}).get("name")
        args = (msg.get("params") or {}).get("arguments") or {}
        if name not in self.tools():
            self.unknown.append(name)
            return 200, {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"unknown tool {name}"}}, 0
        service, fn = self.tools()[name]
        with self.lock:
            mode = self.fault(service)
            if mode and mode.endswith("_once"):          # the fault hits only the first call with this key
                k = (name, args.get("idempotency_key"))
                mode = None if k in self._once else mode[:-len("_once")]
                self._once.add(k)
            self.calls.append({"vday": self.vday, "tool": name, "fault": mode or "ok", "key": args.get("idempotency_key"),
                               "wall": time.time()})
            if mode in ("502", "503"):
                return int(mode), None, 0
            if mode == "empty":
                return 200, {"jsonrpc": "2.0", "id": mid, "error": {"code": 0, "message": ""}}, 0
            long = [f for f, n in (self.max_length.get(name) or {}).items() if len(str(args.get(f) or "")) > n]
            if long:                             # practice week 2, 24 Dec 2026: the owner's queue took 500 characters
                return 200, {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text":
                             f"Field {long[0]} is longer than {self.max_length[name][long[0]]} characters."}], "isError": True}}, 0
            if mode == "refuse":                 # a business refusal: the call is answered and nothing is done
                return 200, {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text",
                             "text": "rejected: invalid request for this tool"}], "isError": True}}, 0
            out = fn(args)
            if mode == "slow_hidden" and name == "fake_mail_send" and self.mail:
                self.mail[-1]["visible_at"] = time.time() + self.hidden_s
            if mode == "done_502":
                return 502, None, 0              # done, then a gateway error: the outcome is unknown to the client
            if mode == "done_empty":
                return 200, {"jsonrpc": "2.0", "id": mid, "error": {"code": 0, "message": ""}}, 0
        res = {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": json.dumps(out)}],
                                                       "structuredContent": out, "isError": False}}
        return 200, res, (self.slow_s if mode in ("slow", "slow_hidden") else 0)

    def serve(self, port: int = 0) -> tuple[ThreadingHTTPServer, int]:
        world = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    msg = json.loads(self.rfile.read(n) or b"{}")
                except ValueError:
                    msg = {}
                if world.token and self.headers.get("Authorization") != f"Bearer {world.token}":
                    world.unauthorized += 1
                    code, body, wait = 401, {"error": f"unauthorized: {self.headers.get('Authorization')}"}, 0
                else:
                    code, body, wait = world.rpc(msg)
                if wait:
                    time.sleep(wait)
                raw = json.dumps(body).encode() if body is not None else (b"" if code == 202 else b"bad gateway")
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                except (ConnectionError, OSError):
                    pass                         # the client gave up (slow mode): the call was done anyway

        srv = ThreadingHTTPServer(("127.0.0.1", port), H)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, srv.server_address[1]


class InProcessTransport:
    """A transport for WorldClient that calls a FakeWorld directly (unit tests: no sockets, no waiting)."""

    def __init__(self, world: FakeWorld):
        self.world = world
        self.session_id = None

    def post(self, msg):
        from opagent.services import ServiceDown
        code, body, wait = self.world.rpc(msg)
        if wait:
            raise ServiceDown("504 timed out: no response (the call may have arrived)")
        return code, "application/json", json.dumps(body) if body is not None else ""
