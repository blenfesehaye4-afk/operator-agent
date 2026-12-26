"""The real model behind the endpoint (the student's decision for Friday: real Claude), with the endpoint's limits.

opagent's ClaudeCLI calls Claude through the Claude Code CLI (`claude -p ... --json-schema`), logged in as the student
on this PC (the CLI's own login; ANTHROPIC_API_KEY is removed from its environment, so it never bills an API key).
This wrapper adds what an endpoint run needs:

  * a hard cap on model calls per RUN, kept in the endpoint's SQLite (a restart does not reset it). Past the cap every
    step gets an empty plan, no call is made, and the owner is told once (the executor also hands over each
    team that was waiting for an answer: opagent/executor.py, _undecided);
  * a failed call (timeout, CLI error, unreadable answer) is NOT read as "the agent decided to do nothing": it raises
    ModelRetryLater, so opagent's event stays due and the next tick tries again. After `max_failures` failures in a
    row for the same agent, prospect and event kind the result is final: the executor hands the waiting team to
    the owner, and this wrapper tells the owner itself when the step was about no team;
  * when the model itself is away (a usage limit, no network, an overloaded service), that is no failure of the question: a plain
    question tells the two apart. Then nothing is counted, nobody is handed over, every step waits, and the model is asked again
    after 15 s, 30 s ... at most every 4 minutes. The owner hears of it once, after 15 minutes. Only in the last hours
    of a run nothing waits any more;
  * nothing here runs on the request path: events are stored and acknowledged before any model call (server.py), so a
    slow call (10-60 s, up to the timeout) only delays the worker, never an acknowledgement.

Tests and the fake market use opagent's Scripted model instead; no test makes a real model call.
"""
from __future__ import annotations

import copy
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as NotYet

from opagent.model import ModelResult


PLAIN = {"type": "object", "additionalProperties": False, "required": ["ok"], "properties": {"ok": {"type": "boolean"}}}
AWAY_FIRST_S, AWAY_MOST_S, AWAY_TOLD_S = 15.0, 240.0, 900.0
AWAY_WORKING_S = 480.0       # so long our status goes on saying "working" while the model is away


class ModelRetryLater(Exception):
    """The model call failed; the event stays due and is tried again on a later tick."""
    passes_through = True       # the executor lets it leave the tick: it is not that event's own error


class ModelGaveUp(Exception):
    """The same question failed too often (or the run's model calls are used up): do without the answer."""


class EndpointModel:
    def __init__(self, inner, db, max_calls, handoff, max_failures: int = 3, parallel: int = 1, hurry=None):
        self.hurry = hurry or (lambda: False)
        self.inner, self.db, self._max, self.handoff = inner, db, max_calls, handoff
        self.parallel, self._early, self._pool, self._unused = max(1, int(parallel)), {}, None, []
        self.max_failures = max_failures
        self.gives_way = lambda: False         # is this work that nobody waits for? (the bridge sets both)
        self.someone_waits = lambda: False     # has news come in meanwhile?
        self.provider = getattr(inner, "provider", "model")

    @property
    def max_calls(self) -> int:
        return int(self._max() if callable(self._max) else self._max)

    @max_calls.setter
    def max_calls(self, n):
        self._max = n

    # --- questions asked side by side -----------------------------------------------------------------------------
    @staticmethod
    def _same(model: str, system: str, prompt: str, facts: dict) -> str:
        return hashlib.sha256(json.dumps([model, system, prompt, facts.get("tools")], default=str).encode()).hexdigest()

    def early(self, model: str, system: str, prompt: str, facts: dict) -> bool:
        """Start a question now that a step will ask in a moment. Its answer is used only when that step then asks exactly the same (the
        same context, word for word): when an earlier step has changed anything it reads, it is asked anew. So the steps still
        run one after the other, each on what is true then, and only the waiting for the model is shared."""
        same = self._same(model, system, prompt, facts)
        calls = int(self.db.get("model_calls", 0))
        if self.parallel < 2 or same in self._early or self.db.get("model_away"):
            return False
        if self.max_calls - calls <= 2 * self.parallel + len(self._early):      # the last calls belong to whoever is first in the row, with the correction they may need
            return False
        if self._pool is None:
            self._pool = ThreadPoolExecutor(self.parallel, thread_name_prefix="model")
        self.db.set("model_calls", calls + 1)                  # counted before it is made, as every call
        self._early[same] = self._pool.submit(self.inner.complete, model, system, prompt, facts)
        self._early[same].agent = facts.get("agent")
        return True

    def _wait(self, same: str, answer) -> ModelResult:
        """The answer to a question that was started. When somebody writes while our own work waits for it, that work stands back; the question goes on, and
        its answer is used when the step asks the same again."""
        while True:
            try:
                return answer.result(timeout=0.2)
            except NotYet:
                if answer.done():
                    return answer.result()
                if self.gives_way() and self.someone_waits():
                    self._early[same] = answer
                    raise ModelRetryLater("somebody wrote meanwhile: this goes on after them")

    def forget_early(self):
        """Answers nobody asked for in the end: what they were about has changed. They were paid for all the same."""
        if self._early:
            self.db.set("model_calls_unused", int(self.db.get("model_calls_unused", 0)) + len(self._early))
        self._unused += [f for f in self._early.values() if not f.cancel()]
        self._early = {}

    def unused_cost(self) -> list[tuple[str, float]]:
        """(agent, dollars) of such answers that are in by now, each once."""
        came, self._unused = [f for f in self._unused if f.done()], [f for f in self._unused if not f.done()]
        return [(f.agent, float(f.result().cost_usd or 0)) for f in came if not f.cancelled() and f.exception() is None and f.result().cost_usd]

    # --- the model itself is away --------------------------------------------------------------------------------
    def _wait_if_away(self):
        away = self.db.get("model_away")
        if away and time.time() < away["next"] and not self.hurry():
            raise ModelRetryLater(f"the model is away since {round((time.time() - away['since']) / 60)} min ({away['why'][:120]}); it is asked again soon")

    def _is_away(self, model: str, why: str, asked: int = 1) -> bool:
        """After a failed question: does the model answer a plain one? If not, it is away: noted, with the time of the next try."""
        lost = [same for same, f in self._early.items() if f.done() and (f.cancelled() or f.exception() is not None or f.result().error)]
        for same in lost:                                       # answers that failed with it are nobody's
            del self._early[same]
        if self.hurry() or not hasattr(self.inner, "ask_json"):
            return False
        plain = copy.copy(self.inner)
        if hasattr(plain, "timeout"):
            plain.timeout = min(plain.timeout, 45)
        if not plain.ask_json(model, "Answer the question.", "Are you there? Answer with ok: true.", PLAIN).error:
            self.db.unset("model_away")
            return False
        now, away = time.time(), self.db.get("model_away") or {"since": time.time(), "n": 0}
        away = {**away, "n": away["n"] + 1, "why": why[:200], "next": now + min(AWAY_FIRST_S * 2 ** min(away["n"], 8), AWAY_MOST_S)}
        self.db.set("model_away", away)
        self.db.set("model_calls", max(0, int(self.db.get("model_calls", 0)) - asked - len(lost)))        # a question nobody heard costs nothing
        if now - away["since"] >= AWAY_TOLD_S and not away.get("told"):
            self.db.set("model_away", {**away, "told": True})
            self.handoff(None, f"model:away:{int(away['since'])}", f"The model the agents think with has not answered for {round((now - away['since']) / 60)} minutes "
                         f"({why[:150]}). Nothing is lost and nobody is handed over: the agents go on when it is back. What cannot wait is yours meanwhile.")
        return True

    def _is_here(self):
        away = self.db.get("model_away")
        if away:
            self.db.unset("model_away")
            self.db.set("model_away_seconds", round(float(self.db.get("model_away_seconds", 0)) + time.time() - away["since"]))

    def _key(self, facts: dict) -> str:
        return f"{facts.get('agent')}|{facts.get('prospect_id') or '-'}|{facts.get('event_kind') or '-'}"

    def ask_json(self, what: str, model: str, system: str, prompt: str, schema: dict) -> dict:
        """One question of the endpoint itself (reading the brief, the world's tools, a change in words). An answer is kept:
        when the second step of a question fails, the next try starts there, and its failures count up to the end."""
        kept = f"model_answer:{hashlib.sha256(json.dumps([what, model, system, prompt], default=str).encode()).hexdigest()[:32]}"
        if self.db.get(kept) is not None:
            return self.db.get(kept)
        calls = int(self.db.get("model_calls", 0))
        if calls >= self.max_calls:
            raise ModelGaveUp(f"call cap {self.max_calls} reached")
        self._wait_if_away()
        self.db.set("model_calls", calls + 1)
        r = self.inner.ask_json(model, system, prompt, schema)
        if r.error and self._is_away(model, r.error):
            raise ModelRetryLater(f"the model is away: {r.error[:200]}")
        if not r.error:
            self._is_here()
            self.db.unset(f"model_fail:{what}")
            self.db.set(kept, r.output)
            return r.output
        self.db.set("model_errors", int(self.db.get("model_errors", 0)) + 1)
        fails = int(self.db.get(f"model_fail:{what}", 0)) + 1
        self.db.set(f"model_fail:{what}", fails if fails < self.max_failures else 0)
        if fails < self.max_failures:
            raise ModelRetryLater(f"model call failed ({fails} of {self.max_failures}) for {what}: {r.error[:200]}")
        raise ModelGaveUp(f"model call failed {fails} times for {what}: {r.error[:200]}")

    def complete(self, model: str, system: str, prompt: str, facts: dict) -> ModelResult:
        calls, same = int(self.db.get("model_calls", 0)), self._same(model, system, prompt, facts)
        if same not in self._early and self.gives_way():
            self.early(model, system, prompt, facts)           # beside this thread, so that it can stand back
            calls = int(self.db.get("model_calls", 0))
        asked = self._early.pop(same, None)
        if asked is None and calls >= self.max_calls:
            if not self.db.get("model_cap_told"):
                self.db.set("model_cap_told", True)
                self.handoff(None, "model:cap", f"The model call cap for this run ({self.max_calls} calls) is reached. "
                             "From now on the agents make no model calls: new replies and prospects wait for you.")
            return ModelResult({"summary": f"call cap {self.max_calls} reached", "actions": []}, "capped-stop", model,
                               error=f"call cap {self.max_calls} reached", final=True)
        t0, before = time.time(), int(self.db.get("model_calls", 0)) - (asked is not None)
        if asked is None:
            self._wait_if_away()
            self.db.set("model_calls", calls + 1)              # every attempt counts, before it is made
            r = self.inner.complete(model, system, prompt, facts)
        else:
            r = self._wait(same, asked)
            if r.error and calls < self.max_calls:             # it failed while others were asked too: that says nothing about now
                self._unused.append(asked)
                self._wait_if_away()
                self.db.set("model_calls", int(self.db.get("model_calls", 0)) + 1)
                r = self.inner.complete(model, system, prompt, facts)
        last = bool(r.error) and self.hurry()                  # there may be no later pass: asked once more now, then it is the owner's
        if last:
            self.db.set("model_calls", int(self.db.get("model_calls", 0)) + 1)
            r = self.inner.complete(model, system, prompt, facts)
        key = self._key(facts)
        self.db.set("model_seconds_total", round(float(self.db.get("model_seconds_total", 0.0)) + time.time() - t0, 2))
        if not r.error:
            self._is_here()
            self.db.unset(f"model_fail:{key}")
            return r
        if self._is_away(model, r.error, int(self.db.get("model_calls", 0)) - before):
            raise ModelRetryLater(f"the model is away: {r.error[:200]}")
        fails = int(self.db.get(f"model_fail:{key}", 0)) + 1
        self.db.set("model_errors", int(self.db.get("model_errors", 0)) + 1)
        if fails < self.max_failures and not last:
            self.db.set(f"model_fail:{key}", fails)
            raise ModelRetryLater(f"model call failed ({fails} of {self.max_failures}) for {key}: {r.error[:200]}")
        self.db.unset(f"model_fail:{key}")
        if not facts.get("prospect_id"):
            self.handoff(None, f"model:{key}:{calls + 1}",
                         f"The model failed {fails} times in a row for the {facts.get('agent')} agent "
                         f"({facts.get('event_kind')}): {r.error[:200]}. The agent did not act on it.")
        r.final = True
        return r                                               # an empty plan, with the error in the trace
