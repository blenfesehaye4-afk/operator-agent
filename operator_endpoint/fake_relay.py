"""A local fake of Sim Hours' relay (their contract, section 9), for the tests: an inbox that keeps an item until it is answered or its
deadline is past, gives an unanswered one again after `again_s` under the same id, and takes the first answer only."""
from __future__ import annotations

import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeRelay:
    def __init__(self, key: str, again_s: float = 0.5):
        self.key, self.again_s = key, again_s
        self.items: dict[str, dict] = {}
        self.replies: dict[str, dict] = {}
        self.calls: list[tuple[str, dict]] = []
        self.polls = self.most_polls = 0
        self.fail: list[int | str] = []              # what the next calls get instead of an answer: an HTTP code, or "error" / "text"
        self.lock = threading.Condition()

    def offer(self, kind="call", tool=None, args=None, seconds=60.0, message_id=None, run_id="run-1", **more) -> str:
        mid = message_id or f"relay-{uuid.uuid4().hex[:10]}"
        now = time.time()
        item = {"message_id": mid, "run_id": run_id, "kind": kind, "deadline": "", "deadline_ms": int((now + seconds) * 1000), "sent_at": now,
                "delivery": 0, **({"tool": tool, "args": args or {}} if kind in ("call", "health") else {}), **more}
        with self.lock:
            self.items[mid] = {"item": item, "next": 0.0}
            self.lock.notify_all()
        return mid

    def wait(self, mid: str, seconds: float = 20.0) -> dict:
        with self.lock:
            assert self.lock.wait_for(lambda: mid in self.replies, seconds), f"no answer to {mid}"
            return self.replies[mid]

    def ask(self, tool: str, args: dict | None = None, **kw) -> dict:
        return self.wait(self.offer(tool=tool, args=args, **kw))

    # --- the relay's tools
    def endpoint_inbox_next(self, a: dict) -> dict:
        end = time.time() + float(a.get("wait_s", 20))
        with self.lock:
            self.polls += 1
            self.most_polls = max(self.most_polls, self.polls)
            try:
                while True:
                    now = time.time()
                    for mid, x in self.items.items():
                        if mid not in self.replies and x["next"] <= now and x["item"]["deadline_ms"] > now * 1000:
                            x["next"] = now + self.again_s
                            x["item"]["delivery"] += 1
                            return {"item": dict(x["item"])}
                    if now >= end:
                        return {"item": None}
                    self.lock.wait(min(0.05, end - now))
            finally:
                self.polls -= 1

    def endpoint_reply(self, a: dict) -> dict:
        mid = a["message_id"]
        assert ("output" in a) != ("error" in a)
        with self.lock:
            if mid not in self.items:
                return {"status": "unknown"}
            if mid in self.replies:
                return {"status": "duplicate"}
            if self.items[mid]["item"]["deadline_ms"] < time.time() * 1000:
                return {"status": "expired"}
            self.replies[mid] = {k: v for k, v in a.items() if k != "message_id"}
            self.lock.notify_all()
        return {"status": "accepted"}

    def serve(self) -> tuple[ThreadingHTTPServer, str]:
        me = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code: int, body: bytes):
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.headers.get("Authorization") != f"Bearer {me.key}":
                    return self._send(401, b'{"error":"unauthorized"}')
                if "id" not in msg:
                    return self._send(202, b"")
                if msg["method"] == "initialize":
                    result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "relay", "version": "1"}}
                else:
                    name, args = msg["params"]["name"], msg["params"]["arguments"]
                    me.calls.append((name, args))
                    wrong = me.fail.pop(0) if me.fail else None
                    if isinstance(wrong, int):
                        return self._send(wrong, f"key {me.key} went wrong".encode())
                    if wrong == "text":
                        return self._send(200, b"<html>gateway</html>")
                    if wrong == "error":
                        return self._send(200, json.dumps({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32000, "message": f"busy {me.key}"}}).encode())
                    out = getattr(me, name)(args)
                    result = {"content": [{"type": "text", "text": json.dumps(out)}]}
                    if name != "endpoint_inbox_next":            # (one tool with, one without structured content: both are allowed)
                        result["structuredContent"] = out
                self._send(200, json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}).encode())

        class S(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, client_address):
                pass                                             # a client that was killed in the middle of a question

        srv = S(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        return srv, f"http://127.0.0.1:{srv.server_address[1]}/api/mcp/relay"
