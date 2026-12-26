"""26 Dec 2026, third practice run: every tenth connection to Sim Hours was lost and hung for 15 seconds, and a question to a person took 20 to 40 seconds
while every other call of the run waited for it. No model calls here; the servers are on this machine."""
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer

import pytest

from opagent.services import ServiceDown, classify_failure
from operator_endpoint import world_client
from operator_endpoint.asking import Asker
from operator_endpoint.model_gate import ModelRetryLater
from operator_endpoint.world_client import HttpTransport, _Lines


class Served:
    """A small server that keeps its lines open and counts them."""

    def __init__(self, reply=None, status=200, headers=(), close_after=False):
        self.lines, self.seen, me = set(), [], self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                me.lines.add(self.client_address)
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                me.seen.append((self.path, dict(self.headers), body))
                out = (reply or (lambda b: json.dumps({"jsonrpc": "2.0", "id": b.get("id"), "result": {}}).encode()))(body)
                if out is None:
                    self.connection.close()
                    return
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                for k, v in headers:
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(out)
                self.close_connection = close_after

            def log_message(self, *a):
                pass
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/mcp?x=1"

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.srv.shutdown()
        self.srv.server_close()


def test_the_same_line_is_used_again():
    with Served() as s:
        t = HttpTransport(s.url, "tok", timeout=5)
        for i in range(5):
            assert json.loads(t.post({"id": i})[2])["id"] == i
        assert len(s.lines) == 1 and len(t.lines.free) == 1
        path, head, body = s.seen[-1]
        assert path == "/mcp?x=1" and head["Authorization"] == "Bearer tok" and body == {"id": 4}


def test_a_line_they_closed_is_not_used_again():
    with Served(close_after=True) as s:
        t = HttpTransport(s.url, timeout=5)
        assert [(t.post({"id": i})[0], time.sleep(0.1))[0] for i in range(3)] == [200] * 3
        assert len(s.lines) == 3
    with Served() as s:
        t = HttpTransport(s.url, timeout=5)
        t.post({"id": 1})
        _, line = t.lines.free[0]
        line.sock.close()                                    # broken on our side
        line.sock = None
        assert t.post({"id": 2})[0] == 200


def test_a_line_that_stood_idle_for_long_is_made_anew(monkeypatch):
    with Served() as s:
        t = HttpTransport(s.url, timeout=5)
        t.post({"id": 1})
        monkeypatch.setattr(world_client, "IDLE_S", -1.0)
        t.post({"id": 2})
        assert len(s.lines) == 2


def test_two_calls_at_once_have_two_lines():
    with Served(reply=lambda b: time.sleep(0.2) or json.dumps({"id": b["id"], "result": {}}).encode()) as s:
        t, out = HttpTransport(s.url, timeout=5), []
        ts = [threading.Thread(target=lambda i=i: out.append(json.loads(t.post({"id": i})[2])["id"] == i)) for i in range(4)]
        [x.start() for x in ts]
        [x.join() for x in ts]
        assert out == [True] * 4 and len(s.lines) == 4


def test_a_lost_connection_is_made_anew_soon_and_nothing_was_sent(monkeypatch):
    """The first two connections get lost: the call goes out over the third, once."""
    real, tries = world_client.http.client.HTTPConnection.connect, []

    def connect(self):
        tries.append(self.timeout)
        if len(tries) <= 2:
            raise TimeoutError("timed out")
        real(self)
    monkeypatch.setattr(world_client.http.client.HTTPConnection, "connect", connect)
    with Served() as s:
        assert HttpTransport(s.url, timeout=30).post({"id": 1})[0] == 200
        assert len(s.seen) == 1 and tries == [1.5, 2.5, 4.0]


def test_no_connection_at_all_is_not_sent(monkeypatch):
    def connect(self):
        time.sleep(0.05)
        raise TimeoutError("timed out")
    monkeypatch.setattr(world_client.http.client.HTTPConnection, "connect", connect)
    began = time.monotonic()
    with pytest.raises(ServiceDown) as e:
        HttpTransport("http://127.0.0.1:9/mcp", timeout=0.4).post({"id": 1})
    assert "not sent" in str(e.value) and classify_failure(e.value) == ("transient", False)
    assert 0.3 < time.monotonic() - began < 3


def test_a_door_that_refuses_is_told_at_once():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    with pytest.raises(ServiceDown) as e:
        HttpTransport(f"http://127.0.0.1:{port}/mcp", timeout=20).post({"id": 1})
    assert "refused, not sent" in str(e.value) and classify_failure(e.value) == ("transient", False)


def test_an_answer_that_never_comes_may_have_arrived():
    with Served(reply=lambda b: time.sleep(1.5) or b"{}") as s:
        t = HttpTransport(s.url, timeout=0.3)
        with pytest.raises(ServiceDown) as e:
            t.post({"id": 1})
        assert classify_failure(e.value) == ("transient", True) and not t.lines.free
    with Served(reply=lambda b: None) as s:                  # cut in the middle
        with pytest.raises(ServiceDown) as e:
            HttpTransport(s.url, timeout=3).post({"id": 1})
        assert classify_failure(e.value)[1] is True


def test_the_answers_time_is_not_the_connections(monkeypatch):
    """A connection may take 1.5 seconds; the answer itself may take as long as the call allows."""
    monkeypatch.setattr(world_client, "CONNECT_S", (0.2,))
    with Served(reply=lambda b: time.sleep(0.6) or b"{}") as s:
        assert HttpTransport(s.url, timeout=5).post({"id": 1})[0] == 200


def test_a_refusal_keeps_its_words_and_a_redirect_is_not_followed():
    with Served(reply=lambda b: b"no such key", status=401) as s:
        assert HttpTransport(s.url, timeout=5).post({"id": 1}) == (401, "", "no such key")
    with Served() as other, Served(status=307, headers=[("Location", other.url)]) as s:
        assert HttpTransport(s.url, "tok", timeout=5).post({"id": 1})[0] == 307 and not other.seen


def test_the_session_id_goes_along_with_the_next_call():
    with Served(headers=[("Mcp-Session-Id", "s-1")]) as s:
        t = HttpTransport(s.url, timeout=5)
        t.post({"id": 1})
        t.post({"id": 2})
        assert "Mcp-Session-Id" not in s.seen[0][1] and s.seen[1][1]["Mcp-Session-Id"] == "s-1"


def test_behind_a_proxy_urllib_does_it(monkeypatch):
    monkeypatch.setattr(world_client.urllib.request, "getproxies", lambda: {"https": "http://p:1"})
    assert HttpTransport("https://x.example/mcp").lines is None and HttpTransport("http://x.example/mcp").lines is not None


def test_https_checks_the_certificate():
    x = _Lines("https://a.example/api/mcp?k=1")
    assert (x.tls, x.host, x.port, x.path) == (True, "a.example", 443, "/api/mcp?k=1")
    ctx = world_client._tls()
    assert ctx.check_hostname and ctx.verify_mode == world_client.ssl.CERT_REQUIRED and world_client._tls() is ctx


def test_a_stream_of_events_is_read_to_its_answer():
    class S(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(b'event: message\ndata: {"id": 7, "result": {"a": 1}}\n\n')

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), S)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        t = HttpTransport(f"http://127.0.0.1:{srv.server_address[1]}/", timeout=5)
        code, kind, text = t.post({"id": 7})
        assert (code, kind, json.loads(text)["result"]) == (200, "application/json", {"a": 1}) and not t.lines.free
    finally:
        srv.shutdown()
        srv.server_close()


# --- questions beside the other work ------------------------------------------------------------------------------------------
@pytest.fixture
def asker():
    made = []

    def make(call, **k):
        made.append(Asker(call, **k))
        return made[-1]
    yield make
    [a.close() for a in made]


def wait_for(what, s=3.0):
    end = time.monotonic() + s
    while not what():
        assert time.monotonic() < end, "it never came"
        time.sleep(0.01)


def test_a_question_is_asked_once_and_its_answer_fetched_once(asker):
    calls, took = [], []
    a = asker(lambda tool, args: calls.append((tool, args)) or "yes", took=took.append)
    for _ in range(3):
        a.put("k", "ask", {"q": 1})
    wait_for(lambda: "k" in a.said)
    a.put("k", "ask", {"q": 1})
    assert a.fetch("k") == ("ok", "yes") and a.fetch("k") is None and calls == [("ask", {"q": 1})] and len(took) == 1


def test_one_question_at_a_time(asker):
    now, most = [], []

    def call(tool, args):
        now.append(1)
        most.append(len(now))
        time.sleep(0.05)
        now.pop()
    a = asker(call)
    [a.put(f"k{i}", "ask", {}) for i in range(4)]
    wait_for(lambda: len(a.said) == 4)
    assert max(most) == 1


def test_while_somebody_waits_no_question_is_begun_but_theirs(asker):
    waits, calls = [True], []
    a = asker(lambda tool, args: calls.append(args["q"]), hold=lambda: bool(waits))
    a.put("a", "ask", {"q": "a"})
    a.put("b", "ask", {"q": "b"})
    a.put("b", "ask", {"q": "b"}, first=True)
    wait_for(lambda: "b" in a.said)
    time.sleep(0.4)
    assert calls == ["b"]
    waits.clear()
    wait_for(lambda: "a" in a.said)


def test_who_waits_for_an_answer_stands_back_and_the_question_goes_on(asker):
    go = threading.Event()
    calls = []
    a = asker(lambda tool, args: calls.append(1) or go.wait(3) and "late")
    began = time.monotonic()
    with pytest.raises(ModelRetryLater):
        a.ask("k", "ask", {}, stand_back=lambda: bool(calls))
    assert time.monotonic() - began < 1.5
    go.set()
    assert a.ask("k", "ask", {}) == "late" and len(calls) == 1


def test_an_error_is_told_to_who_asked_and_asked_again_later(asker):
    said = [ServiceDown("503"), "well"]
    took = []

    def call(tool, args):
        x = said.pop(0)
        if isinstance(x, Exception):
            raise x
        return x
    a = asker(call, took=took.append)
    with pytest.raises(ServiceDown):
        a.ask("k", "ask", {})
    assert not took and a.ask("k", "ask", {}) == "well"


def test_a_question_that_was_not_begun_can_be_dropped(asker):
    calls, hold = [], [1]
    a = asker(lambda tool, args: calls.append(args["q"]), hold=lambda: bool(hold))
    a.put("a", "ask", {"q": "a"})
    a.put("b", "ask", {"q": "b"})
    a.drop("a")
    hold.clear()
    wait_for(lambda: "b" in a.said)
    assert calls == ["b"]


def test_the_asker_stops_with_the_endpoint(asker):
    a = asker(lambda tool, args: time.sleep(0.05), hold=lambda: True)
    a.put("a", "ask", {})
    a.close()
    wait_for(lambda: not a.thread.is_alive())
    with pytest.raises(ModelRetryLater):
        a.ask("a2", "ask", {})
