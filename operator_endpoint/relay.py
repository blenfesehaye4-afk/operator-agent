"""The way in without a tunnel: our process asks Sim Hours for work, over Sim Hours' own relay (their contract, section 9).

A normal endpoint is called at a public address. That needs a tunnel, and a free tunnel gets a new address each time the computer
starts. Here the direction is turned round: this process keeps asking "is there something for me?" (`endpoint_inbox_next`), hands
each item to the same door every other message goes through (`Endpoint.handle_post`: same signature check, same run binding, same
"seen before", same inbox on disk) and sends the answer back (`endpoint_reply`). After a restart it simply asks again.

Why no `endpoint_inbox_ack`: an acknowledged item never comes again, so a process that died between the acknowledgement and the
answer would lose it. Without one the item comes again after 30 seconds under the same id; the door gives the first answer again
and nothing is done twice. An item we are still working on is not started a second time.

The relay key opens our endpoint. It is read from a file outside this project (OPERATOR_RELAY_KEY_FILE) and is never printed,
stored or put in an answer."""
from __future__ import annotations

import json
import sys
import threading
import time
from collections import deque

from opagent.services import ServiceDown

from .signing import signed_headers
from .world_client import PROTOCOL_VERSION, HttpTransport

POLLERS = 2                      # Sim Hours allows four open questions at once: two of ours and two that a dead process left open
WAIT_S = 20                      # how long one question may wait for an item
AT_ONCE = 16                     # items worked on at the same time
MOST_BYTES = 64 * 1024           # the largest answer the relay takes
REFUSED_S = 30.0                 # a refused key is tried again slowly: a new key needs a restart, a pause on their side does not
SLOWEST_S = 15.0
WAITING = 6                      # so many items may wait for their work to be done at once; a later one is answered as soon as it is stored
MARGIN_S = 12.0                  # an answer leaves at least this long before its deadline


class KeyRefused(Exception):
    pass


class Relay:
    def __init__(self, app, url: str, key: str, transport=None, wait_s: int = WAIT_S, pollers: int = POLLERS,
                 say=lambda t: print(t, file=sys.stderr, flush=True)):
        self.app, self.key, self.say, self.wait_s = app, key, say, wait_s
        self.make = transport or (lambda: HttpTransport(url, key, timeout=wait_s + 25.0))
        self.lock, self.slots = threading.Lock(), threading.BoundedSemaphore(AT_ONCE)
        self.working: set[str] = set()
        self.done: deque = deque(maxlen=200)                 # what was answered: if it comes again at once, their side is in trouble
        self._id, self._said = 0, ""
        self.state = {"connected": False, "items": 0, "answered": 0, "not_taken": 0, "last_asked": None, "problem": None}
        self.threads = [threading.Thread(target=self._ask_on, daemon=True, name=f"relay-{i}") for i in range(pollers)]

    def start(self) -> "Relay":
        for t in self.threads:
            t.start()
        return self

    # --- the relay's tools ------------------------------------------------------------------------------------------
    def _post(self, t, method: str, params: dict):
        with self.lock:
            self._id += 1
            mid = self._id
        code, _, text = t.post({"jsonrpc": "2.0", "id": mid, "method": method, "params": params})
        if code in (401, 403):
            raise KeyRefused(f"HTTP {code}")
        if code >= 400:
            raise ServiceDown(f"HTTP {code}")
        try:
            answer = json.loads(text)
        except ValueError:
            raise ServiceDown("an answer that cannot be read") from None
        if not isinstance(answer, dict) or not isinstance(answer.get("result"), dict):
            raise ServiceDown(f"an error of the relay: {str(answer.get('error') if isinstance(answer, dict) else answer)[:200]}")
        return answer["result"]

    def _call(self, t, tool: str, args: dict) -> dict:
        if not getattr(t, "greeted", False):
            self._post(t, "initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                         "clientInfo": {"name": "operator-endpoint", "version": "0.3"}})
            t.greeted = True
            try:
                t.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
            except Exception:  # noqa: BLE001, S110 - whatever becomes of it: nothing depends on it
                pass
        res = self._post(t, "tools/call", {"name": tool, "arguments": args})
        out = res.get("structuredContent")
        if not isinstance(out, dict):
            texts = [str(c.get("text") or "") for c in res.get("content") or [] if isinstance(c, dict)]
            try:
                out = json.loads("\n".join(texts) or "{}")
            except ValueError:
                out = {"text": " ".join(texts)}
        if res.get("isError"):
            raise ServiceDown(f"{tool}: {json.dumps(out)[:200]}")
        return out if isinstance(out, dict) else {}

    # --- asking for work --------------------------------------------------------------------------------------------
    def _trouble(self, words: str):
        words = words.replace(self.key, "[relay key]")
        self.state.update(connected=False, problem=words)
        if words != self._said:                              # the same trouble is told once, not at every try
            self._said = words
            self._tell(words)

    def _tell(self, words: str):
        self.say("relay: " + words.replace(self.key, "[relay key]"))

    def _fine(self):
        if self._said or not self.state["connected"]:
            self._tell("connected, waiting for work")
        self._said = ""
        self.state.update(connected=True, problem=None, last_asked=time.time())

    def _ask_on(self):
        t, pause = self.make(), 1.0
        while not self.app.stop.is_set():
            self.slots.acquire()                             # (all hands full: do not take an item we cannot start)
            started = False
            try:
                asked = time.monotonic()
                item = self._call(t, "endpoint_inbox_next", {"wait_s": self.wait_s}).get("item")
                item = item if isinstance(item, dict) else None
                again = item is not None and item.get("message_id") in self.done
                self._fine()
                pause = 1.0
                started = item is not None and self._begin(item)
                if again:
                    self.app.stop.wait(1.0)
                elif item is not None and not started:
                    self.app.stop.wait(0.2)                  # (one we already work on: no tight loop)
                elif item is None and time.monotonic() - asked < min(1.0, self.wait_s):
                    self.app.stop.wait(1.0)                  # (nothing, and it did not wait for us: 600 questions a minute are allowed)
            except KeyRefused as e:
                self._trouble(f"Sim Hours refuses the relay key ({e}): it was replaced or switched off, or the file holds another one")
                self.app.stop.wait(REFUSED_S)
            except Exception as e:  # noqa: BLE001 - whatever goes wrong here, this loop goes on asking
                self._trouble(f"no work can be fetched: {e}"[:300])
                t = self.make()
                self.app.stop.wait(pause)
                pause = min(2 * pause, SLOWEST_S)
            finally:
                if not started:
                    self.slots.release()

    def _begin(self, item: dict) -> bool:
        mid = str(item.get("message_id") or "")
        with self.lock:
            if not mid or mid in self.working:
                return False
            self.working.add(mid)
            self.state["items"] += 1
        threading.Thread(target=self._work, args=(mid, item), daemon=True).start()
        return True

    def _work(self, mid: str, item: dict):
        try:
            try:
                with self.lock:
                    many = len(self.working) > WAITING
                self.app.patience.s = 0.0 if many else max(0.0, self._time_left(item) - MARGIN_S)
                answer = self.answer(mid, item)
            except Exception as e:  # noqa: BLE001 - an answer with an error is better than none
                self._tell(f"an item of kind {item.get('kind')} failed: {type(e).__name__}")
                answer = {"error": {"code": "internal_error"}}
            if self.app.stop.is_set():
                return                                       # the databases may be closed already: it comes again after the restart
            self._reply(mid, item, answer)
        finally:
            with self.lock:
                self.working.discard(mid)
                self.done.append(mid)
            self.slots.release()

    def _reply(self, mid: str, item: dict, answer: dict):
        """Sent until the relay has it or its deadline is past. The first reply counts, so sending it twice does no harm."""
        t, pause = self.make(), 0.5
        end = time.monotonic() + self._time_left(item)
        while True:
            try:
                status = str(self._call(t, "endpoint_reply", {"message_id": mid, **answer}).get("status") or "accepted")
                with self.lock:
                    self.state["answered" if status in ("accepted", "duplicate") else "not_taken"] += 1
                if status not in ("accepted", "duplicate"):
                    self._tell(f"our answer to {item.get('tool') or item.get('kind')} was not taken ({status})")
                return
            except Exception as e:  # noqa: BLE001
                if time.monotonic() + pause > end or self.app.stop.is_set():
                    with self.lock:
                        self.state["not_taken"] += 1
                    self._trouble(f"an answer could not be sent: {e}"[:300])
                    return
                t = self.make()
                self.app.stop.wait(pause)
                pause = min(2 * pause, 5.0)

    @staticmethod
    def _time_left(item: dict) -> float:
        """Seconds an answer may still take, by our clock; a clock that is wrong is caught by the two limits."""
        try:
            left = float(item["deadline_ms"]) / 1000 - time.time()
        except (KeyError, TypeError, ValueError):
            return 60.0
        return min(max(left, 5.0), 300.0)

    # --- one item, through the same door as every other message -----------------------------------------------------
    def _door(self, path: str, wid: str, body: dict) -> tuple[int, dict]:
        raw = json.dumps(body).encode()
        code, out = self.app.handle_post(path, signed_headers(self.app.cfg.secret, wid, raw), raw)
        try:
            return code, json.loads(out or b"{}")
        except ValueError:
            return code, {}

    def answer(self, mid: str, item: dict) -> dict:
        kind = str(item.get("kind") or "call")
        if kind in ("call", "health"):
            tool = item.get("tool") or ("describe" if kind == "health" else None)
            run = str(item.get("run_id") or "")
            if tool in ("deliver", "stop") and run and (self.app.db.get("relay_run") or run) != run:          # (left over from an older run, and its arguments do not say so)
                self._tell(f"a {tool} of another run was refused")
                return {"error": {"code": "invalid_request"}}
            code, out = self._door("/mcp", mid, {"jsonrpc": "2.0", "id": mid, "method": "tools/call",
                                                 "params": {"name": tool, "arguments": item.get("args") or {}}})
            result = out.get("result") if isinstance(out, dict) else None
            if code == 200 and isinstance(result, dict) and not result.get("isError"):
                shaped = result.get("structuredContent")
                if tool == "start_session" and run and isinstance(shaped, dict) and shaped.get("accepted") is True:
                    self.app.db.set("relay_run", run)
                return self._sized(shaped if isinstance(shaped, dict) else {})
            if code == 503:
                return {"error": {"code": "unavailable"}}
            return {"error": {"code": "invalid_request" if code in (200, 400, 409) else "internal_error"}}
        if kind == "webhook":
            body = item.get("body") if isinstance(item.get("body"), dict) else {}
            wid = str(item.get("webhook_id") or mid)
            code, _ = self._door(f"/webhook/{item.get('target') or 'relay'}", wid,
                                 {"id": wid, **body, "type": body.get("type") or item.get("type"), "run_id": body.get("run_id") or item.get("run_id")})
            return {"output": {}} if code == 200 else {"error": {"code": "unavailable" if code == 503 else "invalid_request"}}
        if kind == "probe":
            asked = item.get("request") if isinstance(item.get("request"), dict) else {}
            if str(asked.get("method") or "GET").upper() == "GET":
                code, raw = self.app.handle_get(str(asked.get("path") or "/health"))
                return self._sized({"status": code, "body": json.loads(raw or b"{}")})
            return {"output": {"status": 405, "body": {"error": "only GET"}}}
        return {"error": {"code": "unknown_kind"}}

    @staticmethod
    def _sized(out: dict) -> dict:
        return {"output": out} if len(json.dumps(out).encode()) <= MOST_BYTES else {"error": {"code": "response_too_large"}}
