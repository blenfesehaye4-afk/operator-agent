"""Questions to people, one at a time, beside our other work.

In Sim Hours one question to a person (ask_person) took 20 to 40 seconds, and while it ran every other call of the run waited for it (measured in the
practice run of 26 Dec 2026: ten questions to the owner stood between a customer's "please stop" and our answer). So a question is put here and asked by
a thread of its own, over a connection of its own that may wait long. What is waited for by nobody stands back while somebody waits for us: the
next question is not begun then. An answer stays here until it is fetched.
"""
from __future__ import annotations

import threading
import time

from .model_gate import ModelRetryLater

LONGEST_S = 90.0                 # so long an answer may take
FORGOTTEN_S = 60.0               # an answer that nobody fetched for so long
SLOW_S = 6.0                     # an answer that took longer than this: each question costs a good part of a sales day


class Asker:
    def __init__(self, call, hold=lambda: False, took=lambda seconds: None):
        self.call, self.hold, self.took = call, hold, took          # call(tool, args) -> answer; hold(): does somebody wait for us?; took(seconds)
        self.c = threading.Condition()
        self.waiting: list[tuple[str, str, dict]] = []
        self.said: dict[str, tuple[str, object]] = {}                # key -> ("ok", answer) | ("down", error)
        self.came: dict[str, float] = {}                             # key -> when its answer came
        self.first: set[str] = set()                                 # these are asked although somebody waits: it is their own step that needs them
        self.fronts: set[str] = set()                                # these stand before the others, in the order in which they came
        self.now: str | None = None
        self.stop = False
        self.thread: threading.Thread | None = None

    def put(self, key: str, tool: str, args: dict, first: bool = False, front: bool = False):
        """front: before every other question that waits (an order waits for this one)."""
        with self.c:
            if first:
                self.first.add(key)
            if front and key not in self.fronts:
                self.fronts.add(key)
                self.waiting = [w for w in self.waiting if w[0] != key]
            if key not in self.said and key != self.now and not any(w[0] == key for w in self.waiting):
                self.waiting.insert(sum(w[0] in self.fronts for w in self.waiting) if front else len(self.waiting), (key, tool, args))
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._work, daemon=True, name="asker")
                self.thread.start()
            self.c.notify_all()

    def fetch(self, key: str) -> tuple[str, object] | None:
        """("ok", answer) or ("down", error), once; None while there is none."""
        with self.c:
            got = self.said.pop(key, None)
            if got:
                self.first.discard(key)
            return got

    def drop(self, key: str):
        """Not to be asked any more, when it was not begun yet."""
        with self.c:
            self.waiting = [w for w in self.waiting if w[0] != key]
            self.first.discard(key)

    def ask(self, key: str, tool: str, args: dict, stand_back=lambda: False, first: bool = False):
        """The answer. Raises what the call raised, and ModelRetryLater when somebody writes meanwhile: the question goes on, and its answer is there when the
        same is asked again."""
        self.put(key, tool, args, first)
        while True:
            got = self.fetch(key)
            if got:
                if got[0] == "ok":
                    return got[1]
                raise got[1]
            if stand_back():
                raise ModelRetryLater("somebody wrote meanwhile: this question goes on after them")
            with self.c:
                if self.stop:
                    raise ModelRetryLater("the endpoint stops")
                if key not in self.said:
                    self.c.wait(0.2)

    def answered(self) -> bool:
        """Is there an answer that somebody waits for (put with `first`), not fetched yet? One that lies here for longer than FORGOTTEN_S is waited for by nobody: it holds up nothing."""
        with self.c:
            return any(k in self.said and time.monotonic() - self.came.get(k, 0) < FORGOTTEN_S for k in self.first)

    def cancel(self, key: str) -> bool:
        """Nobody waits for this question any more. False while it is being asked: its answer still comes."""
        with self.c:
            self.waiting = [w for w in self.waiting if w[0] != key]
            if key == self.now:
                return False
            self.said.pop(key, None)
            self.first.discard(key)
            return True

    def close(self):
        with self.c:
            self.stop = True
            self.waiting.clear()
            self.c.notify_all()

    def _next(self) -> tuple[str, str, dict] | None:
        i = next((i for i, w in enumerate(self.waiting) if w[0] in self.first), None)
        if i is None and self.waiting and not self.hold():
            i = 0
        return None if i is None else self.waiting.pop(i)

    def _work(self):
        while True:
            with self.c:
                item = None if self.stop else self._next()
                if self.stop:
                    return
                if item is None:
                    self.c.wait(0.2)
                    continue
                self.now = item[0]
            began = time.monotonic()
            try:
                got = ("ok", self.call(item[1], item[2]))
            except Exception as e:  # noqa: BLE001 - whoever fetches the answer hears it
                got = ("down", e)
            if got[0] == "ok" or time.monotonic() - began >= SLOW_S:
                self.took(time.monotonic() - began)
            with self.c:
                self.said[item[0]], self.came[item[0]], self.now = got, time.monotonic(), None
                self.c.notify_all()
