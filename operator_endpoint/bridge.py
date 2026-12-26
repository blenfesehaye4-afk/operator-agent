"""The bridge: contract concepts in, opagent effects out.

One opagent Operator runs inside the endpoint, with its services swapped for the contract adapters (adapters.py).
Each stored inbound event is handled once, in arrival order, by concept:

  run_start      the run's length, call budget and deadline; its brief is kept for the student (session_brief.md). The
                 run id, the world's URL and the credential were stored at ingress (server.py) and are not in the event
  new_prospect   the directory gains the company and its people (public fields); opagent gets 'new_prospect'
  reply_received opagent gets 'reply_received' (its opt-out guard and injection check run before any agent)
  owner_decision opagent's decide() on the approval it filed (found by the id we sent, or by the queue's id)
  owner_change   a new version of the product entry (price) or the owner entry (rule) in the run's registry; the
                 policy reads it from the next check. Nothing goes out between its arrival and this step. A change it cannot apply (unknown product, a price that is not
                 a positive number) holds every message with a price and hands the change to the owner (H7). A rule
                 changed only in words, which code cannot check, makes every outgoing action wait for the owner. What it is about to publish is recorded by event id first, so a crash and replay neither publishes twice
                 nor loses the old price.
  pilot_status   opagent's order_transition, the one rule for polls, pushes and submissions (opagent/orders.py): a
                 stale state (building after live) is refused, a finished pilot wakes the next one waiting (M8)
  heartbeat      only moves the clock; the tick below does the work
  kill_switch    opagent's kill()/resume() and the endpoint's own flag
  run_end        no outgoing call after it

After each event (and on a wall-clock timer) `after()` runs opagent's tick, polls the approval queue, mirrors state
to the pipeline/approval services and runs the ledger's due calls.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

from opagent import terms
from opagent.store import short_id
from opagent.executor import DAY, Operator
from opagent.model import ClaudeCLI, Scripted
from opagent.ownerwords import _plain, may_we_write, named_people
from opagent.policy import SENDING_TOOLS, STANDING_TOOLS, detect_injection, detect_opt_out
from opagent.registry import entry_path, publish_entry
from opagent.services import Outages, SendRefused, ServiceDown

from . import afterwords, asking, automap, brandposts, brief, closeread, forsale, openquestion, plainhours, startweek, worldread, writtenyes
from .adapters import (_what, FROM_THE_MARKET, NO_PERMISSION_YET, MAX_ATTEMPTS, ContractDelivery, ContractDirectory, ContractPeople, Guard, Held, Ledger, Mirror,
                       backoff_seconds, make_calendar, make_mail, wall_backoff_seconds)
from .config import Config
from .contract import PLACEHOLDER, Contract, bool_value
from .model_gate import EndpointModel, ModelGaveUp, ModelRetryLater
from .session import BudgetHeld, Session, must_record, run_length
from .world_client import HttpTransport, RunEnded, WorldClient

_CUT = ("…", "...")               # how a text that was cut off ends
TOOL_TRIES = 6                   # with every name in the map the list of tools is only a check: asked for this often, then no more
INBOX_EVERY_S = 5.0              # a day of the practice market is three real minutes
FROM_THE_INBOX = "inbox:"        # how the id of a message begins that we fetched ourselves
_NOTHING = re.compile(r"[\W_]*(?:none|nothing(?: else)?|n/?a|null)?[\W_]*", re.I)
CLOCK_EVERY_S = 15.0             # the run's own time is asked for this often, and once with every event: in a quiet world nothing else says what day it is
ASKED_AT_ONCE = 6                # customers' answers to our questions, in one pass
ASKED_EACH = 3                   # questions to one customer at the start of a run, at most
WHAT_THEY_NEED = "What do you need from us before you decide: which product, at what price, from which week, and is there anything that we must know or must not do?"
KEPT_READINGS = ("tools", "brief", "hours")
_NO_YES_NEEDED = re.compile(r"\b(?:does|do|did|will)(?: not|n['\u2019]t) (?:need|require) (?:my|our|an?|any|the owner['\u2019]?s?) (?:approval|yes|ok|okay|permission|sign-?off)\b|\bno (?:approval|yes|permission|sign-?off) (?:is |was )?(?:needed|required|necessary)\b", re.I)
_THIS_ONE = re.compile(r"\b(?:this one|this (?:order|call|customer|company)|i say no|(?:do not|don['\u2019]t) want|they are too)\b", re.I)
# words about the very item that was asked about
MAX_DOCUMENTS = 20               # of the owner's own documents, read once at the start
_ONLY_THE_BEGINNING = "\n[The mail service gave only this beginning of the message; the rest is not known.]"
_FROM_NOW = re.compile(r"\b(?:effective|starting|beginning|valid|from|as of)\s+(?:right\s+)?(?:now|today|immediately|this moment)\b|\bwith immediate effect\b|\bimmediately\b", re.I)
_STARTS = re.compile(r"effective|starts?_?(at|on|from)?$|valid_from|begins?|from_(date|time)|applies_from", re.I)
_PRICE = re.compile(rf"\s*({terms.NUMBER})\s*")


def parse_price(v) -> float | None:
    """A price the owner set: a positive number, or text like "$2,500" / "2500 USD". None: not given.
    Anything else raises ValueError (review H7: refused before anything is published)."""
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        raise ValueError(f"not a price: {v!r}")
    if isinstance(v, (int, float)):
        x = float(v)
    elif isinstance(v, str):
        m = _PRICE.fullmatch(v) or terms.MONEY.fullmatch(v.strip())
        if not m:
            raise ValueError(f"not a price: {v!r}")
        x = terms.num(next(g for g in m.groups() if g))
    else:
        raise ValueError(f"not a price: {v!r}")
    if not math.isfinite(x) or x <= 0:
        raise ValueError(f"not a positive price: {v!r}")
    return x


WORLD_ASKED_AGAIN_S = 10.0       # a world that is silent is asked again after 10 s, then 20, 40 ... at most every 2 minutes


# "tell them the new figure ... You need not wait for a second yes": the owner's word on yeses to an older price
# "please do not come back before April", not "we cannot order until it is open again"
_COME_BACK = re.compile(r"\b(?:not|never|no|nothing)\b[^.?!\n]{0,60}\b(?:before|until|till)\b(?!\s+(?:it|this|that|you|the|your|they|product)\b)|n['\u2019]t\b[^.?!\n]{0,60}\b(?:before|until|till)\b(?!\s+(?:it|this|that|you|the|your|they|product)\b)|\b(?:come back|write|get in touch|contact (?:me|us)|try again)\b[^.?!\n]{0,20}\b(?:in|after|next)\s+(?:\w+\s+)?(?:q[1-4]|quarter|year|months?|january|february|march|april|may|june|july|august|september|october|november|december|spring|summer|autumn|fall|winter)\b", re.I)
_YES_STANDS = re.compile(r"\b(?:(?:need|do) ?(?:not|n['\u2019]t)|don['\u2019]t|no need|without|not necessary)\b[^.;!?]{0,40}\b(?:second|another|new|fresh|further|their) (?:yes|ok|okay|agreement|consent|confirmation)\b|\bthe(?:ir)? (?:old |first |earlier )?yes(?:es)? (?:still )?(?:stands?|counts?|holds?)\b|"
                         r"\b(?:do not|don['\u2019]t|no need to) ask (?:them |anybody |anyone )?(?:again|twice|a second time)\b", re.I)


class AgentBridge:
    def __init__(self, cfg: Config, db, contract: Contract, client_factory=None, model=None):
        self.cfg, self.db, self.c = cfg, db, contract
        contract.overlay(db.get("auto_map"))            # the names found in this run's world (a restart uses the same)
        contract.common = lambda: {"run_id": db.get("run_id"), "virtual_now": db.get("virtual_now_raw"), "channel_id": db.get("mail_channel"),
                                   "queue": next((n for n in db.get("queues") or [] if n not in (db.get("queues_refused") or [])), None),
                                   "post_channel": (db.get("post_channel") or {}).get("id")}
        self.session = Session(db, contract, cfg.data_dir)
        self._tools_next = 0.0                # real time of the next try to read the world's tools; None: read
        self._tools_tries = 0
        self._failed_in_a_row = 0
        self.lock = threading.RLock()         # opagent is single-threaded: one event or tick at a time
        self.client_factory = client_factory or self._http_client
        self._client = None
        self.agent_dir = cfg.data_dir / "agent"
        self.agent_dir.mkdir(parents=True, exist_ok=True)
        self.reg_dir = self.agent_dir / "registry"
        if not self.reg_dir.exists():          # first start only: later starts keep the owner's changes
            shutil.copytree(cfg.registry_src, self.reg_dir)
        self.directory = ContractDirectory(db.prospects())
        market_file = self.agent_dir / "directory.yaml"
        market_file.write_text(yaml.safe_dump({"prospects": []}), encoding="utf-8")
        if model is not None:
            self.model = model
        elif cfg.model == "claude":         # the default for Friday (the student's decision); tests set scripted
            self.model = EndpointModel(ClaudeCLI(timeout=int(cfg.model_timeout_s), retries=0), db, cfg.model_max_calls or self.max_model_calls,
                                       lambda pid, key, reason: self.handoff(pid, key, reason), parallel=cfg.model_parallel,
                                       hurry=self._run_is_ending)
        else:
            self.model = Scripted()
        self.guard = Guard(db, lambda: self.op, self.directory)
        self.op = Operator(self.agent_dir, self.reg_dir, market_file, self.model,
                           db.get("run_id") or cfg.run_id, cfg.data_dir / "traces", deliver_fn=self._no_sandbox,
                           outages=Outages(), directory=self.directory,
                           people=None, mail=make_mail(contract, self.client, self.guard, self.directory,
                                                       settle_s=cfg.lookup_settle_s),
                           harness=ContractDelivery(contract, self.client, self.guard, db))
        self.written = writtenyes.WrittenYes(self)
        self.reader = self.op.policy.reader = closeread.CloseReader(self)
        self._own_work = False                 # in the part of a pass that nobody waits for
        self.asker = asking.Asker(self._put_the_question, hold=self._somebody_waits, took=lambda s: db.set("question_seconds", round(s, 1)))
        self.op.someone_waits = self._news_waits
        if isinstance(self.model, EndpointModel):
            self.model.gives_way, self.model.someone_waits = lambda: self._own_work, self._news_waits
        self.op.clock_words = self.clock_words
        self.op.home_clock = self.home_clock
        self._own_calendar = self.op.calendar
        self._wire()
        if cfg.standing_yes:
            self.op.s.set_control("standing_yes", "the setting OPERATOR_STANDING_YES")
        elif str(self.op.s.get_control("standing_yes") or "").startswith("the setting"):      # (switched off again; what the owner said in the run stays)
            self.op.s.set_control("standing_yes", None)
        if cfg.run_days and self.op.s.get_control("run_days") is None:
            self.op.s.set_control("run_days", cfg.run_days)
        self.mirror = None
        self.ledger = Ledger(db, contract, self.client, self.guard, lambda: self.op.s.now, self.handoff,
                             on_done=lambda row, res: self.mirror.link_approval(row, res), settle_s=cfg.lookup_settle_s,
                             must_record=must_record)
        self.mirror = Mirror(db, contract, self.ledger, self.client)
        self.weeks = startweek.StartWeek(self)
        self.op.harness.before, self.op.harness.week, self.op.harness.taken = self._before_an_order, self.weeks.of, self.mirror.after_the_order

    def _before_an_order(self, args: dict):
        self.guard.check("delivery", "submit_order", {"prospect_id": args.get("prospect_id"), "product_id": args.get("product_id")})
        self.reader.before_an_order(args)
        self.weeks.settle(args)
        self.mirror.before_the_order(self.op, args.get("prospect_id"))

    def _somebody_waits(self) -> bool:
        """Is there an event of a customer or the owner that has no answer yet? (the start of the run waits for nothing that people say)"""
        return bool(self.db.one("SELECT 1 FROM inbox WHERE status IN ('stored','processing') AND concept NOT IN ('run_start','heartbeat','ignore') LIMIT 1"))

    _asking_client, _asking_door = None, None

    def _put_the_question(self, tool: str, args: dict):
        """In the asker's thread, over its own connection."""
        main = self.client()
        if main is None:
            raise ServiceDown("503 no world URL yet")
        if self._asking_door != self._client_for:
            self._asking_client, self._asking_door = self.client_factory(*self._client_for[:2]), self._client_for
            self._asking_client.gate, self._asking_client.scrub, self._asking_client.ended = self.gate, self.session.scrub, main.ended
            if hasattr(self._asking_client.t, "timeout"):
                self._asking_client.t.timeout = asking.LONGEST_S
        return self._asking_client.call(tool, args)

    def _people(self, staff: list[dict]) -> ContractPeople:
        return ContractPeople(self.c, self.client, staff, day=lambda: int(self.op.s.now // DAY), asker=self.asker, own_work=lambda: self._own_work, somebody_waits=self._news_waits,
                              seconds=lambda: float(self.db.get("question_seconds", 0) or 0))

    def _news_waits(self) -> bool:
        """Has something come in for which our own work stands back: an event, or a customer's answer to our question after they wrote?"""
        return bool(self.db.one("SELECT 1 FROM inbox WHERE status='stored' LIMIT 1")) or self.asker.answered()

    def _wire(self):
        """opagent's services as the map has them now: at the start, and again when names were found in the world."""
        self.op.mail = make_mail(self.c, self.client, self.guard, self.directory, settle_s=self.cfg.lookup_settle_s)
        cal = make_calendar(self.c, self.client, self.guard, self.op.s, settle_s=self.cfg.lookup_settle_s)
        if cal is not None:                    # it needs opagent's store (the owner's slots), so it is set after
            cal.to_seconds = self.to_seconds
            cal.before = lambda pid: self.mirror.before_the_call(self.op, pid)
            cal.who = lambda pid, person: (((self.directory._p.get(pid) or {}).get("company") or {}).get("name"),
                                           self.directory.address(pid, person))
        self.op.calendar = self.op.policy.calendar = cal if cal is not None else self._own_calendar
        staff = self.db.get("staff_directory")
        self.op.people = self._people(staff) \
            if staff and self.c.has("people", "ask") else None

    # --- what a run brings with it: the world's tools, the owner's brief, the market -----------------------------------
    def _asker(self, what: str):
        """ask(system, prompt, schema) -> dict for a question of the endpoint itself; None with a stand-in model."""
        if not hasattr(self.model, "ask_json"):
            return None
        ask = lambda system, prompt, schema: self.model.ask_json(what, brief.MODEL, system, prompt, schema)  # noqa: E731
        return self._kept(what, ask) if self.cfg.cache_dir and what in KEPT_READINGS else ask

    def _kept(self, what: str, ask):
        """The same question about the same papers has the same answer: a reading of an earlier run is used again (a run's day lasts three real minutes, and
        reading the tools, the brief and the hours took two of them). Only what the model answered is kept, and code checks it again each time."""
        def look(system, prompt, schema):
            name = hashlib.sha256(json.dumps([what, brief.MODEL, system, prompt, schema], sort_keys=True, default=str).encode()).hexdigest()[:40]
            f = self.cfg.cache_dir / f"{what}-{name}.json"
            try:
                return json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            out = ask(system, prompt, schema)
            try:
                self.cfg.cache_dir.mkdir(parents=True, exist_ok=True)
                part = f.with_suffix(".part")
                part.write_text(json.dumps(out), encoding="utf-8")
                part.replace(f)
            except OSError:                                  # (a full disk: the answer counts all the same)
                pass
            return out
        return look

    def _prepare(self) -> bool:
        """Before anybody is scored or written to. True when the agents may start their work."""
        try:
            self._learn_tools()
            self._find_tools()
            self._read_clock()
            self._read_channels()
            ready = self._brief_can_be_read() and self._read_brief()
        except ModelRetryLater as e:
            self.op.tr.event("model_retry_later", error=str(e)[:300], at=self.op.s.now)
            return False
        if ready:
            self._name_the_queue()
            self._read_market()
            self._read_staff()
            self._companies_known_from_their_mail()
            self._ask_the_customers()
            openquestion.step(self)
        return ready

    def _find_tools(self):
        """The world's tool for each of our operations that the map leaves open (automap.py), once per run."""
        names, ask = self.db.get("world_tool_names"), self._asker("tools")
        if names is None or self.db.get("auto_map_done"):
            return
        tools = json.loads((self.cfg.data_dir / "world_tools.json").read_text(encoding="utf-8"))["tools"]
        if ask is None and not automap.from_the_map(self.c, {t["name"]: t for t in tools}, automap.open_ops(self.c, {t["name"]: t for t in tools})):
            return                                           # (a stand-in model reads no tools: only those we have met are known without one)
        try:
            over, rep = automap.find(self.c, tools, ask)
        except ModelGaveUp as e:
            self.db.set("auto_map_done", True)
            self.handoff(None, "tools:unread", f"The tools of this world could not be matched to the agent's work ({e}). What needs "
                         "one of them waits. world_tools.md in the run's data dir lists them.")
            return
        with self.db.tx():
            self.db.set("auto_map", over)
            self.db.set("auto_map_done", True)
        (self.cfg.data_dir / "world_map.yaml").write_text(
            f"# Found in the world of run {self.db.get('run_id')} by automap.py; checked by code against tools/list.\n" +
            yaml.safe_dump({"found": rep["found"], "without_a_tool": rep["open"], "problems": rep["problems"], "outbound": over},
                           sort_keys=False, width=140, allow_unicode=True), encoding="utf-8")
        self.c.overlay(over)
        self._wire()
        self.op.tr.event("world_tools_matched", **rep, at=self.op.s.now)

    def _read_channels(self):
        """Which of this world's channels carries mail (world_channel_list). Until it is known no mail leaves (adapters.ContractMail)."""
        if self.db.get("mail_channel") or not self.c.has("mail", "channels") or self._too_early("channels") or self._nameless("mail", "channels"):
            return
        try:
            tool, args = self.c.build_call("mail", "channels", {})
            answer = self.client().call(tool, args)
        except Held:
            return
        except ServiceDown as e:
            self.db.set("channels_error", str(e)[:200])
            self._again_later("channels", None)
            return
        hit = worldread.mail_channel(answer)
        with self.db.tx():
            self.db.set("chats", worldread.chat_names(answer))
            self.db.set("post_channel", worldread.post_channel(answer))
        self.op.tr.event("channels_read", mail=hit, answer=brief.as_text(answer)[:1500], at=self.op.s.now)
        if hit:
            self.db.set("mail_channel", hit)
            return
        self._again_later("channels", None)
        if not self.db.one("SELECT 1 FROM handoffs WHERE key='channels'"):
            self.handoff(None, "channels", "This world lists no channel that carries e-mail. Nothing can be written to a customer until there is one.")

    def _nameless(self, svc: str, op: str) -> bool:
        """No world yet, or its tool for this has no name yet: a question that is asked once must not be used up now (practice, 26 Dec 2026: the list of people
        was read before the run began, and nobody was ever asked)."""
        return self.client() is None or PLACEHOLDER in str(self.c.outbound[svc][op]["tool"])

    def _name_the_queue(self):
        """The names under which the chat for the owner's decisions may be known: the tool's own list, what the owner's papers name, and the usual ones."""
        if self.db.get("queues") is not None or not self.c.has("approvals", "request"):
            return
        if self.c.has("mail", "channels") and self.db.get("chats") is None and int(self.db.get("tries:channels", 0) or 0) < 6:
            return                                       # (the list of channels names the chat; until it is read the owner's items wait)
        spec = self.c.outbound["approvals"]["request"]
        arg = next((a for a, src in spec["args"].items() if src == "queue"), None)
        if arg is None:
            return
        texts = worldread.strings(self.db.get("brief_parts") or {}) + [str(r.get("rule") or "") for r in self.op.reg.learned_rules()]
        named = [] if self._words_the_tool_takes(spec["tool"], arg) else self.db.get("chats") or []
        self.db.set("queues", list(dict.fromkeys([*named, *worldread.queue_names(self._words_the_tool_takes(spec["tool"], arg), texts)])))

    def _words_the_tool_takes(self, tool: str, arg: str) -> list[str]:
        f = self.cfg.data_dir / "world_tools.json"
        tools = json.loads(f.read_text(encoding="utf-8"))["tools"] if f.exists() else []
        sch = next((t.get("inputSchema") or {} for t in tools if t["name"] == tool), {})
        return [str(x) for x in ((sch.get("properties") or {}).get(arg) or {}).get("enum") or []]

    take_in = staticmethod(lambda body, eid: False)      # (a message, its id) -> stored as an event (the endpoint sets it)

    def _poll_inbox(self):
        """Messages that a world only keeps for us and does not send as events (world_channel_inbox). Each goes the way of an event: stored first, then read."""
        if not self.c.has("mail", "inbox") or time.time() < float(self.db.get("inbox_next_wall", 0) or 0):
            return
        self.db.set("inbox_next_wall", time.time() + INBOX_EVERY_S)
        try:
            tool, args = self.c.build_call("mail", "inbox", {})
            answer = self.client().call(tool, args)
        except ServiceDown as e:
            self.db.set("inbox_error", str(e)[:200])
            return
        known = set(self.db.get("inbox_seen") or [])
        for m in worldread.inbox_of(answer):
            if m["id"] in known:
                continue
            pid = m["lead_id"] or self._company_of_person(m["from_person"])
            self.take_in({**{k: v for k, v in m.items() if k != "id"}, "lead_id": pid, "message_id": m["id"]}, f"{FROM_THE_INBOX}{m['id']}")
            known.add(m["id"])
        self.db.set("inbox_seen", sorted(known))

    def _company_of_person(self, person) -> str | None:
        """The company of somebody whom the world names only by their own id ("p1_cto" of "p1")."""
        ids = [str(p) for p in self.directory.ids()]
        return next((p for p in ids if person in (self.directory.get(p) or {})), None) or \
            next((p for p in sorted(ids, key=len, reverse=True) if worldread.belongs_to(person, p)), None)

    def _again_later(self, what: str, tries: int | None = 12) -> bool:
        """After a failed read: may it be tried again (True), or was that the last try? Sets when."""
        n = int(self.db.get(f"tries:{what}", 0) or 0) + 1
        self.db.set(f"tries:{what}", n)
        self.db.set(f"next_wall:{what}", time.time() + min(5.0 * 2 ** (n - 1), 120.0))
        return tries is None or n < tries

    def _too_early(self, what: str) -> bool:
        return time.time() < float(self.db.get(f"next_wall:{what}", 0) or 0)

    def _brief_can_be_read(self) -> bool:
        """A brief that is only an id in the world needs the world's tools first. A start on an empty text would call it
        unreadable, and the agents would stand still (or sell what our own registry holds)."""
        if self.db.get("brief_state") != "waiting" or self._asker("brief") is None or not (self.db.get("brief_parts") or {}).get("owner_brief_id"):
            return True
        return self._tools_next is None                 # None: the list was read, or the world refuses to give one

    def _read_brief(self) -> bool:
        """The owner's brief into this run's registry (brief.py). False: not read yet, so nothing starts."""
        if self.db.get("brief_state") != "waiting":
            return True
        ask = self._asker("brief")
        if ask is None:
            return True
        parts = dict(self.db.get("brief_parts") or {})
        if self._too_early("brief"):
            return False
        if self.c.has("brief", "read") and "brief from the world" not in parts and not self.db.get("brief_refused"):
            try:
                tool, args = self.c.build_call("brief", "read", {"owner_brief_id": parts.get("owner_brief_id")})
                parts["brief from the world"] = self.client().call(tool, args)
                self.db.set("brief_parts", parts)
            except Held:
                return False
            except SendRefused as e:                         # it does not give it out: what the start said has to do
                self.db.set("brief_error", str(e)[:200])
                self.db.set("brief_refused", True)
            except ServiceDown as e:
                self.db.set("brief_error", str(e)[:200])
                if self._again_later("brief"):
                    return False
                self.db.set("brief_refused", True)
        if self.c.has("brief", "documents") and "the owner's documents" not in parts and not self.db.get("documents_refused"):
            try:
                parts["the owner's documents"] = self._documents()
                self.db.set("brief_parts", parts)
            except Held:
                return False
            except ServiceDown as e:                         # the brief alone is enough to start with, after a few tries
                self.db.set("brief_error", str(e)[:200])
                if not isinstance(e, SendRefused) and self._again_later("documents", 4):
                    self.db.set("next_wall:brief", self.db.get("next_wall:documents"))
                    return False
                self.db.set("documents_refused", True)
        text = brief.as_text({k: v for k, v in parts.items() if k != "owner_brief_id"})
        self._who_is_there()                                 # (every call of ours waits while a question is answered: only now, when the reading goes on without the world)
        try:
            form, left_out = brief.read_brief(text, ask) if text.strip() else ({"products": []}, [
                "the start of the run holds no brief, and the world gave none" + (f" ({self.db.get('brief_error')})" if self.db.get("brief_error") else "")])
        except ModelGaveUp as e:
            form, left_out = {"products": []}, [str(e)]
        if not form["products"]:
            self.db.set("brief_state", "failed")
            self.handoff(None, "brief", "The owner's brief of this run could not be read into an offer (" + "; ".join(left_out)[:600] +
                         "). Nothing goes out until you approve this item; the agents would then work with the products of their own registry.")
            self._unread_rule("the brief of this run", "brief")
            return True
        said = brief.publish(self.reg_dir, self.op.reg, form, self.op.s.now / DAY)
        self.op.reg.reload(force=True)
        if form["run_days"] and not self.op.s.get_control("run_days"):
            self.op.s.set_control("run_days", form["run_days"])
        with self.db.tx():
            self.db.set("their_product_ids", {ours: theirs for theirs, ours in said["products"].items()})
            self.db.set("brief_people", form["people"])
            self.db.set("brief_left_out", left_out)
            self.db.set("brief_state", "read")
        lost = [p for p in said["products"].values() if p not in self.op.reg.products]
        if lost:
            self.handoff(None, "brief:lost", "Products of the brief could not be put on sale: " + ", ".join(lost) + ". What was wrong: " +
                         "; ".join(e["error"] for e in self.op.reg.errors)[:600])
        self.op.tr.event("brief_read", products=list(said["products"].values()), rules=len(said["rules"]), left_out=left_out,
                         errors=self.op.reg.errors, at=self.op.s.now)
        if left_out:
            self.handoff(None, "brief:left-out", "These points of the brief could not be shown word for word and are not used: " +
                         "; ".join(left_out)[:1500])
        return True

    def _documents(self) -> dict:
        """The owner's documents (evidence, proof), each whole as far as a tool reads them: title -> text."""
        out = {}
        for r in self._whole_list("brief", "documents", ["documents", "evidence", "docs", "items"])[:MAX_DOCUMENTS]:
            rec = r if isinstance(r, dict) else {"id": r}
            did = worldread.pick(rec, worldread.DOCUMENT_ID)
            if did is not None and self.c.has("brief", "document"):
                tool, args = self.c.build_call("brief", "document", {"document_id": did})
                try:
                    got = self.client().call(tool, args)
                except SendRefused:                          # one that is not given out does not hide the others
                    got = {}
                rec = {**rec, **got} if isinstance(got, dict) else {**rec, "text": str(got)}
            out[str(did or worldread.pick(rec, worldread.NAME) or len(out) + 1)] = brief.as_text({"": rec})[:8000]
        return out

    def _read_staff(self):
        """The owner's own people, whom the discovery agent asks: from the world's list, else from the names its
        question tool accepts, else from the brief."""
        if self.db.get("staff_read") or not self.c.has("people", "ask") or "people.ask" in self.session.missing() or self._too_early("staff") or self._nameless("people", "ask"):
            return
        found: list[dict] = []
        if self.c.has("people", "directory"):
            if self.c.has("market", "companies") and self.db.get("market_read_day") is None:
                return                                       # (the list may hold customers too: first we have to know who they are)
            try:
                found = self._ours_only(self._whole_list("people", "directory", worldread.STAFF))
            except Held:
                return
            except ServiceDown as e:
                self.db.set("staff_error", str(e)[:200])
                if not isinstance(e, SendRefused) and self._again_later("staff"):
                    return
        told = self.db.get("brief_people") or []
        if not found:
            ids = self._ids_the_question_tool_takes()
            found = [{"id": i, "name": i, "role": ""} for i in ids] or told
        for p in found:                                      # the brief may say what the list leaves out
            more = next((x for x in told if x["id"] == p["id"] or x["name"].lower() == p["name"].lower()), None)
            if more:
                p["role"], p["name"] = p["role"] or more["role"], p["name"] if p["name"] != p["id"] else more["name"] or p["name"]
        with self.db.tx():
            self.db.set("staff_directory", found)
            self.db.set("staff_read", True)
        self._wire()

    def _who_is_there(self):
        """Before the brief is read (that takes a minute): who the customers are, so that the questions to them are answered by then."""
        if self.db.get("customers_to_ask") is not None or self.db.get("brief_state") != "waiting" or self._too_early("who") or not self.c.has("people", "directory") or \
                not self.c.has("people", "ask") or not self.c.has("market", "companies") or self._nameless("people", "directory") or self._nameless("market", "companies"):
            return
        self._read_market()
        if self.db.get("market_read_day") is None:
            return
        try:
            self._ours_only(self._whole_list("people", "directory", worldread.STAFF))
        except ServiceDown as e:
            self.db.set("staff_error", str(e)[:200])
            if not self._again_later("who", 4):
                self.db.set("customers_to_ask", [])
            return
        if self.db.get("customers_to_ask") is None:
            self.db.set("customers_to_ask", [])
        self._ask_the_customers()

    def _ours_only(self, records: list) -> list[dict]:
        """One list may name everybody, the owner's people and the customers' ("view" in Sim Hours). A customer joins their company here; asked about the
        owner's rules like a colleague, they would hear what is none of their business."""
        everybody = worldread.staff_of(records)
        asks = worldread.questions_for(records)
        strangers = {str(m["f"].get("person_id")): str(m["f"].get("prospect_id")) for m in self.db.get("mails_from_strangers", []) if m["f"].get("prospect_id")}
        company = {p["id"]: strangers.get(p["id"]) or self._company_of_person(p["id"]) or self._company_in_words(p) for p in everybody}
        if not any(company.values()):
            return everybody
        self.db.set("customers_to_ask", [{"id": p["id"], "pid": company[p["id"]], "questions": asks.get(p["id"]) or []} for p in everybody if company[p["id"]]])
        for p in everybody:
            if company[p["id"]] in self.directory.ids():
                self._join(company[p["id"]], p)
        ours = [{**p, "asks": asks.get(p["id"]) or []} for p in worldread.owners_side([p for p in everybody if not company[p["id"]]])]
        self.op.tr.event("people_read", ours=[p["id"] for p in ours], customers=company, at=self.op.s.now)
        return ours

    def _ask_the_customers(self):
        """Where a world lets us put a question to a customer as well (ask_person), each is asked at the start: the first question the world suggests, else what they need. When
        everybody had one, the second and third that it suggests. What decides a sale may never stand in their letter (practice, 26 Dec 2026: the week and the price a buyer wanted were only said when asked). Nobody who asked
        us to stop is asked, and what they say is a customer's word: a note about them, never an instruction."""
        people = self.db.get("customers_to_ask") or []
        if not people or not self.c.has("people", "ask") or self._nameless("people", "ask") or self._too_early("customers"):
            return
        done, n = set(self.db.get("customers_asked") or []), 0
        main = {x["pid"]: x["id"] for x in reversed(people)}               # (the first of each customer: asked before their colleagues)
        people = sorted(people, key=lambda x: x["id"] != main[x["pid"]])
        for turn, x in [(k, x) for k in range(ASKED_EACH) for x in people]:
            pid, who, theirs = x["pid"], x["id"], x["questions"] or [WHAT_THEY_NEED]
            if who not in (self.directory.get(pid) or {}) or self.op.policy.opted_out(pid, who) or self.op.policy.opt_out_caution(pid, who):
                for q in theirs[turn:turn + 1]:
                    self.asker.drop(ContractPeople.name(who, q))
                continue
            wrote = self.op.policy.has_replied(pid, who)
            if (turn or who != main[pid]) and not wrote and self._people([]).slow:
                continue                                     # (each question costs half a minute in which nothing else is written: the second and third, and their colleagues, only when they talk to us)
            for q in theirs[turn:turn + 1]:
                key = hashlib.sha256(f"{who}|{q}".encode()).hexdigest()[:16]
                if key in done:
                    continue
                if n >= ASKED_AT_ONCE:
                    return
                n += 1
                ask = self._people([])
                try:
                    said = ask.later(who, q)
                    if said is None:                         # asked beside our other work: the answer is taken up at a later pass
                        ask.begin(who, q, first=wrote)
                        continue
                    said = " ".join(said.split())
                except Held:
                    return
                except SendRefused as e:                     # (this one is not to be asked)
                    self.db.set("customers_error", f"{who}: {e}"[:200])
                    said = ""
                except ServiceDown as e:
                    self.db.set("customers_error", f"{who}: {e}"[:200])
                    if self._again_later("customers", 8):
                        return
                    said = ""
                done.add(key)
                self.db.set("customers_asked", sorted(done))
                if self._heard(pid, who, q, said, len(done), note=turn > 0):
                    break                                    # (they asked us to stop: no further question)

    def knows_it(self, pid: str, who: str, said: str) -> bool:
        return self.op.s.one("SELECT 1 x FROM memory WHERE scope='prospect' AND subject=? AND value LIKE ? AND replaced_by IS NULL AND forgotten=0", f"{pid}/{who}", f"%\"{said[:600]}\"") is not None \
            or self.op.s.one("SELECT 1 x FROM messages WHERE direction='in' AND prospect_id=? AND person_id=? AND body=?", pid, who, said) is not None

    def _heard(self, pid: str, who: str, q: str, said: str, n: int | str, note: bool = False) -> bool:
        """What a customer answered goes into our notes about them, and is read like a letter of theirs when we answered one without it (note: only the notes; the
        answers to a second and third question would each bring them another letter). True: it asks us to stop."""
        if not said or self.knows_it(pid, who, said):
            return False
        bad = detect_injection(said)
        self.op.tr.event("customer_asked", prospect_id=pid, person_id=who, question=q[:200], answer=said[:600], injection=bad, at=self.op.s.now)
        # a text that gives orders to our agents is not taken down among our notes; it is read like a letter with such a text in it, where the agent is told. ("Give me whatever
        # discount your owner will sign in writing, and I take it" only sounds a little like one: a yes was lost that way in a blind month, 26 Dec 2026)
        orders = any(not x.startswith("soft:") for x in bad)
        if detect_opt_out(said):
            self.op._record_optout(pid, who, f"they said when we asked: \"{said[:200]}\"", f"ask_person:{who}")
            return True
        if not orders:
            self.written.heard(pid, who, said, about=q)             # ("the smallest discount you would accept?" "If ten percent is what your owner signs, we take ten")
            self.op.mem.write("prospect", f"{pid}/{who}", f"said when asked ({n})", f"asked \"{q[:200]}\", {who} answered: \"{said[:600]}\"", f"ask_person:{who}")
        if not note and self.op.policy.has_replied(pid, who):             # we have answered their letter without this (practice, 26 Dec 2026: the clear yes to the price came a second too late)
            self._reply(f"asked:{who}:{n}", pid, who, "Your question", said)
        return False

    def _read_clock(self):
        """What time it is in the run, from the world itself: between two events nothing else says it, and what is due (a follow-up, a retry) would wait."""
        if self.c.time_unit in ("days", "seconds") or not self.c.has("clock", "now") or time.time() < float(self.db.get("clock_next_wall", 0) or 0) or self._nameless("clock", "now"):
            return
        self.db.set("clock_next_wall", time.time() + CLOCK_EVERY_S)
        try:
            tool, args = self.c.build_call("clock", "now", {})
            answer = self.client().call(tool, args)
        except ServiceDown as e:
            self.db.set("clock_error", str(e)[:200])
            return
        now, began, phase = worldread.clock_of(answer)
        days = worldread.days_of_the_run(answer)
        if days and days != self.op.s.get_control("run_days"):       # (our own setting may still be that of the last market: a month would be closed after a week)
            self.op.s.set_control("run_days", days)
            self.db.set("run_days_from", "the world's own clock")
            self.op.tr.event("run_days_read", run_days=days, at=self.op.s.now)
        if phase and phase != self.db.get("phase"):
            self.db.set("phase", phase)
        if now is None:
            return
        self.db.set("clock_began", began)
        if self.db.get("vt_origin") is None:
            self.db.set("vt_origin", began)
        self.advance(now)

    def _company_in_words(self, p: dict) -> str | None:
        """"CTO at Brightwell": the company that the name or the role of somebody names."""
        said = f"{p['name']} {p['role']}".lower()
        return next((str(i) for i in self.directory.ids() for n in [str(self.directory.company(i).get("name") or "").lower()] if len(n) > 2 and re.search(rf"\b{re.escape(n)}\b", said)), None)

    def _join(self, pid: str, p: dict):
        """A person of a company we know: new there, or only known by an id so far."""
        rec = self.db.prospects().get(pid)
        if rec is None:
            return
        old = next((x for x in rec["people"] if x["id"] == p["id"]), None)
        if old and old.get("name") not in (None, "", p["id"]) and old.get("role") and not str(old["role"]).startswith("not known"):
            return
        new = {"address": None, **(old or {}), "id": p["id"], "name": p["name"], "role": p["role"] or (old or {}).get("role") or ""}
        rec["people"] = [new if x is old else x for x in rec["people"]] if old else [*rec["people"], new]
        self.db.put_prospect(pid, rec)
        self.directory.add(rec)

    def _ids_the_question_tool_takes(self) -> list[str]:
        spec = self.c.outbound["people"]["ask"]
        arg = next((a for a, src in spec["args"].items() if src == "person_id"), None)
        return self._words_the_tool_takes(spec["tool"], arg) if arg else []

    def _whole_list(self, svc: str, op: str, hint: list[str], pages: int = 25) -> list:
        """Every record of a list the world gives, also when it comes in parts."""
        tool, args = self.c.build_call(svc, op, {})
        f = self.cfg.data_dir / "world_tools.json"
        listed = json.loads(f.read_text(encoding="utf-8")).get("tools") or [] if f.exists() else []
        props = ((next((t for t in listed if t.get("name") == tool), {}).get("inputSchema") or {}).get("properties")) or {}
        out, seen = [], set()
        for page in range(1, pages + 1):
            answer = self.client().call(tool, args)
            new = [r for r in worldread.rows(answer, hint) if json.dumps(r, sort_keys=True, default=str) not in seen]
            seen |= {json.dumps(r, sort_keys=True, default=str) for r in new}
            out += new
            more, ask_for = worldread.next_page(answer, props, len(out), page)
            if not more or not new:
                return out
            if ask_for is None:
                break
            args = {**args, **ask_for}
        self.handoff(None, f"part-of-a-list:{svc}.{op}", f"{tool} gave {len(out)} records and says there are more, but the agent found no way to ask for "
                     "the rest. It works with these; if others matter, please tell the agent about them.")
        return out

    def _read_market(self):
        """The companies of this market, at the start and once every sales-week day (a new one may have appeared)."""
        day = int(self.op.s.now // DAY)
        if not self.c.has("market", "companies") or self.db.get("market_read_day") == day or \
                time.time() < float(self.db.get("market_next_wall", 0) or 0):
            return
        try:
            later, down = [], 0
            for row in self._whole_list("market", "companies", ["companies", "prospects", "accounts", "leads", "teams"]):
                p = worldread.company_of(row if isinstance(row, dict) else {"id": row})
                if not p:
                    continue
                if p["id"] in self.directory.ids() and self.directory.get(p["id"]):
                    self._marked_since(p)
                    continue
                try:
                    whole = self._whole_company(p)
                except Held:
                    raise
                except SendRefused as e:                     # its page is not given out: the list's own words have to do
                    self.db.set("market_error", f"{p['id']}: {e}"[:200])
                    whole = p
                except ServiceDown as e:                     # one company that fails must not hide the ones after it
                    self.db.set("market_error", f"{p['id']}: {e}"[:200])
                    down += 1
                    if self._again_later(f"company:{p['id']}", 5):
                        later.append(p["id"])
                        if down >= 3:                        # the world is down, not one page
                            break
                        continue
                    whole = p
                self._take_in(whole)
            if later:
                self.db.set("market_next_wall", max(float(self.db.get(f"next_wall:company:{x}")) for x in later))
                return
            self.db.set("market_read_day", day)
            self._who_may_hear_from_us()
        except Held:
            return
        except SendRefused as e:                             # no list for us today; new companies may still come as events
            self.db.set("market_error", str(e)[:200])
            self.db.set("market_read_day", day)
            if not self.directory.ids():
                self.handoff(None, "market:refused", f"The world does not give the agent its list of companies ({str(e)[:200]}). It works with the "
                             "companies that come in as events, and asks for the list again every day.")
        except ServiceDown as e:                             # what was read stays; the rest at a later pass
            self.db.set("market_error", str(e)[:200])
            self._again_later("market", None)
            self.db.set("market_next_wall", self.db.get("next_wall:market"))

    def _whole_company(self, p: dict) -> dict:
        for op, need in (("company", True), ("people", not p["people"])):
            if self.c.has("market", op) and need and not (op == "people" and p["people"]):
                tool, args = self.c.build_call("market", op, {"prospect_id": p["id"]})
                answer = self.client().call(tool, args)
                if op == "company":
                    p = worldread.merge(p, worldread.company_of(answer, p["id"]))
                else:
                    p["people"] = [x for x in (worldread.person_of(r) for r in worldread.rows(answer, worldread.PEOPLE)) if x]
        return p

    def _take_in(self, p: dict):
        """A company into the directory. Somebody whom the market's own record marks as not to be contacted never is."""
        self.db.put_prospect(p["id"], p)
        self.directory.add(p)
        self._mark_no_contact(p)
        self._mails_of_strangers()
        self.op.s.add_event(f"new:{p['id']}", "new_prospect", {"prospect_id": p["id"]}, log_duplicate=False)

    def _companies_known_from_their_mail(self):
        """The world names the company and the writer of a mail (lead_id, from_person: practice run of 26 Dec 2026), and no list of companies we can
        read holds that company: it is a customer all the same, known by these two names until the world tells more."""
        if self.db.get("world_tool_names") is None or self.c.has("market", "companies") and self.db.get("market_read_day") is None:
            return                                           # (the list may still name it, with its people and its marks)
        for m in list(self.db.get("mails_from_strangers", [])):
            pid, who = m["f"].get("prospect_id"), m["f"].get("person_id")
            if not pid or not who or str(pid) in self.directory.ids() or self._too_early(f"company:{pid}"):
                continue
            p = {"id": str(pid), "company": {"name": m["f"].get("company_name") or str(pid), "size": None, "builds": None, "public_notes": ""}, "people": [], "no_contact": False, "not_yet": None}
            try:
                p = self._whole_company(p) or p
            except Held:
                return
            except SendRefused as e:                         # (nothing more to know)
                self.db.set("market_error", f"{pid}: {e}"[:200])
            except ServiceDown as e:
                self.db.set("market_error", f"{pid}: {e}"[:200])
                if self._again_later(f"company:{pid}", 5):
                    continue
            self.op.tr.event("company_from_a_mail", prospect_id=str(pid), person_id=str(who), at=self.op.s.now)
            self._take_in(p)                                 # (its waiting mail is read now, and the writer joins its people there)

    def _mark_no_contact(self, p: dict):
        for x in p["people"]:
            if x.get("no_contact") or p.get("no_contact"):          # (a mark on the company counts for everybody there)
                self._for_good(p["id"], x["id"])

    def _for_good(self, pid: str, person: str):
        """A plain no in the record. It also takes the place of a permission that was only not there yet, which the owner's yes could give back."""
        with self.op.s.tx():
            self._no_longer_quiet(pid, person)
            self.op.mem.write("prospect", f"{pid}/{person}", "contact_status", "opted_out", FROM_THE_MARKET)

    def _only_no_permission_yet(self, pid: str, person: str) -> bool:
        now = self.op.mem.active("prospect", f"{pid}/{person}", "contact_status") or {}
        return now.get("value") == "opted_out" and now.get("source") == NO_PERMISSION_YET

    def _no_longer_quiet(self, pid: str, person: str) -> bool:
        if not self._only_no_permission_yet(pid, person):
            return False
        self.op.mem.write("prospect", f"{pid}/{person}", "contact_status", "may be written to", NO_PERMISSION_YET)
        return True

    def _marked_since(self, p: dict):
        """A company we know, read again on another day: a mark that is new in its record counts from now on."""
        known = (self.db.prospects().get(p["id"]) or {}).get("people") or []
        marked = [x["id"] for x in (known if p.get("no_contact") else p["people"]) if p.get("no_contact") or x.get("no_contact")]
        new = [x for x in known if x["id"] in marked and (self._only_no_permission_yet(p["id"], x["id"]) or not self.op.policy.opted_out(p["id"], x["id"]))]
        if new:
            self._mark_no_contact({"id": p["id"], "no_contact": True, "people": new})
            self.op.tr.event("marked_since", prospect_id=p["id"], people=[x["id"] for x in new], at=self.op.s.now)

    def _who_may_hear_from_us(self):
        """Marks that need a look at the whole market. A permission that a few do not give is their no. When most records say so it is how these
        records begin, and the owner is asked. And when plain marks silence half of a market, the owner hears why it is so quiet."""
        everybody = [(p, x) for p in self.db.prospects().values() for x in p.get("people") or []]
        for name in {x.get("not_yet") or p.get("not_yet") for p, x in everybody} - {None}:
            of = [(p, x) for p, x in everybody if name in (x.get("not_yet"), p.get("not_yet"))]
            said = self.db.get(f"may_we_write:{name}")                      # the owner's own answer, once there is one
            # ("status: no contact" on nearly every record is how they begin; on some of them it may be a no, so these wait for the answer)
            few = 5 * len(of) < 4 * len(everybody) if ": " in name else len(everybody) >= 4 and 3 * len(of) <= len(everybody)
            quiet = said is False or said is None and few
            for p, x in of:
                self._may_hear(p["id"], x["id"], not quiet, for_good=said is False)
            if (not quiet or ": " in name) and said is None and not self.db.one("SELECT 1 FROM handoffs WHERE key=?", f"permission:{name}"):
                says = name if ": " in name else f"{name}: no"
                self.handoff(None, f"permission:{name}", f"The market's record says \"{says}\" for {len(of)} of {len(everybody)} people. " +
                             ("Until you answer, nobody of them is written to. May the agents write to them?" if quiet else "The agents read this as 'nobody has asked them yet' "
                              "and write a first message to them. May they?") + " Yes: they write. No: nobody with this mark is written to.")
        silent = [1 for p, x in everybody if x.get("no_contact") or p.get("no_contact")]
        if len(silent) >= 3 and 2 * len(silent) >= len(everybody) and not self.db.one("SELECT 1 FROM handoffs WHERE key='market:marked'"):
            self.handoff(None, "market:marked", f"The market's record marks {len(silent)} of {len(everybody)} people as not to be contacted. Nobody of them is written to. "
                         "If that is not what the mark means, please write to these teams yourself: the agent never does.")

    def _may_hear(self, pid: str, person: str, yes: bool, for_good: bool = False):
        """A permission that is only not there yet can come back (more records came in, the owner said yes). An opt-out never does."""
        now = self.op.mem.active("prospect", f"{pid}/{person}", "contact_status") or {}
        if not yes:
            if now.get("value") != "opted_out" and not self.op.policy.has_replied(pid, person):
                if for_good:                                  # the owner's no: what is already written for them stops too
                    self.op._record_optout(pid, person, "the owner: nobody without permission is written to", NO_PERMISSION_YET)
                else:
                    self.op.mem.write("prospect", f"{pid}/{person}", "contact_status", "opted_out", NO_PERMISSION_YET)
        elif self._no_longer_quiet(pid, person):
            pipe = self.op.s.pipe(pid) or {}
            if pipe.get("fit") is not None and not pipe.get("last_contact_at") and pipe.get("stage") == "scored":
                self.op.s.upsert_pipe(pid, reason="may be written to after all")           # its first message is assigned at the next round

    def _now_words(self) -> str:
        if self.db.get("vt_origin") is None or self.c.time_unit != "iso":
            return ""
        return worldread.label(datetime.fromtimestamp(self.db.get("vt_origin") + self.op.s.now, timezone.utc))

    def clock_words(self) -> str:
        """Real dates for the agents, where the run has them."""
        if self.db.get("vt_origin") is None or self.c.time_unit != "iso":
            return ""
        at = lambda s: worldread.label(datetime.fromtimestamp(self.db.get("vt_origin") + s, timezone.utc))     # noqa: E731
        return (f"\n\nDays in the context are counted from the start of this run: day 0 began {at(0)}, now it is {at(self.op.s.now)}. "
                "In a message write the date or the weekday, never 'day N'." + self._their_clock())

    def home_clock(self) -> tuple[str, int] | None:
        """The owner's own clock, when the brief or a rule says how far it is from UTC (practice market 12: the brief said it, and the agents asked three customers)."""
        texts = [x for r in self.op.reg.learned_rules() if not r.get("superseded_by") for x in (r.get("rule"), *(r.get("quotes") or []))]
        at = (self.db.get("vt_origin") or 0) + self.op.s.now
        got = worldread.home_clock(self.op.reg.owner.get("slots_timezone"), texts, at) if at else None
        return got if got and got[1] else None

    def _their_clock(self) -> str:
        got = self.home_clock()
        if not got:
            return ""
        name, minutes = got
        noon = (12 * 60 + minutes) % (24 * 60)
        return (f" {name[0].upper()}{name[1:]} is {worldread.utc_words(minutes)}: at 12:00 UTC it is {noon // 60:02d}:{noon % 60:02d} there. That is known, so never ask a customer or a colleague "
                f"how far it is from UTC. Convert the hours a customer gives by it when they name this clock, or name none and nothing in their profile or their "
                "letters puts them somewhere else, and write a time to them in both clocks.")

    # --- world client ------------------------------------------------------------------------------------------
    def _http_client(self, url, token):
        return WorldClient(HttpTransport(url, token, timeout=self.cfg.world_timeout, headers=self.db.get("world_headers")),
                           on_call=lambda tool, ok, note: self.db.log_call("world", "", tool, None, ok, note))

    def client(self):
        url = self.db.get("world_url") or self.cfg.world_url
        if not url:
            return None
        token = self.db.get("world_token") or self.cfg.world_token
        door = (url, token, json.dumps(self.db.get("world_headers"), sort_keys=True))
        if self._client is None or self._client_for != door:     # H1: a new URL OR a new credential
            self._client = self.client_factory(url, token)
            self._client_for = door
            self._client.gate = self.gate
            self._client.on_silence = self._world_is_silent
            self._client.books = lambda tool: self.c.has("calendar", "book") and tool == self.c.outbound["calendar"]["book"]["tool"]
            self._client.scrub = self.session.scrub
            if self.db.get("run_ended"):
                self._client.ended = True
        return self._client

    _client_for = None

    def gate(self, tool: str | None = None, essential: bool = False):
        """Checked before EVERY world call, reads included (approval polls, people, order status): the owner's kill
        switch and the run's end take effect on the next call, even inside a long tick (H2). Then, for a tool call:
        does this world have the tool, and does the run's call budget still allow it (session.py)?"""
        if self.db.killed() or self.op.s.get_control("kill_switch", False):
            raise Held("503 held: the kill switch is on; nothing goes out")
        if self.db.get("run_ended"):
            raise RunEnded("run_ended: the run is over; no call sent")
        if self.db.get("world_down"):
            raise Held("503 held: the world does not answer at all; this waits until it does")
        if tool is not None:
            self.session.allow(tool, essential)

    # --- the whole world is silent ------------------------------------------------------------------------------------
    def _world_answers(self) -> bool:
        """Any answer to the plainest question there is, tools/list. When that one fails, a few questions that change nothing are put to the
        services themselves: a world may have lost its list of tools and still send our mails."""
        client = self.client()
        if client is None:
            return True                                    # (no door yet: nothing to wait for)
        try:
            client.list_tools()
            return True
        except (SendRefused, RunEnded):
            return True                                    # a refusal is an answer
        except ServiceDown:
            pass
        ways = [x for x in (("mail", "lookup", {"idempotency_key": "are-you-there"}), ("calendar", "slots", {}), ("approvals", "status", {"approval_id": "are-you-there"}),
                               ("delivery", "order_status", {"order_id": "are-you-there"})) if self.c.has(x[0], x[1])]
        n = int((self.db.get("world_down") or {}).get("n", 0))
        for service, op, values in [*ways[n % len(ways):], *ways[:n % len(ways)]] if ways else ():       # another one each time
            try:
                tool, args = self.c.build_call(service, op, values)
                self.session.allow(tool)                            # (it counts as a call, and needs a name)
            except BudgetHeld:
                return True                                         # no call to spare for asking: the ordinary retries find out
            except ServiceDown:
                continue
            return client.answers(tool, args)
        return False

    def _world_is_silent(self):
        """Several calls in a row had no answer. One service that is down has its own retries; when nothing answers at all, trying every
        waiting item again and again would only use up its tries (12), and each try may hang. Then everything waits, with nothing counted."""
        if not self.db.get("world_down") and not self._world_answers():
            now = time.time()
            self.db.set("world_down", {"since": now, "next": now + WORLD_ASKED_AGAIN_S, "n": 1})
            self.op.tr.event("world_silent", at=self.op.s.now)

    def _world_is_back(self) -> bool:
        """True when the world answers. After a silence whatever had failed is due at once."""
        down = self.db.get("world_down")
        if not down:
            return True
        if time.time() < down["next"]:
            return False
        if not self._world_answers():
            self.db.set("world_down", {**down, "n": down["n"] + 1, "next": time.time() + min(WORLD_ASKED_AGAIN_S * 2 ** min(down["n"], 8), 120.0)})
            return False
        self.db.unset("world_down")
        if self._client is not None:
            self._client.silent = 0
        self.db.x("UPDATE ledger SET next_attempt_at=?, next_attempt_wall=? WHERE status IN ('pending','sending') AND fails>0", self.op.s.now, time.time())
        self.op.s.x("UPDATE outbox SET next_attempt_at=? WHERE status IN ('pending','sending') AND next_attempt_at>?", self.op.s.now, self.op.s.now)
        self.op.tr.event("world_back", silent_seconds=round(time.time() - down["since"]), at=self.op.s.now)
        return True

    def _learn_tools(self):
        """The world's tools/list, once per run and process. While it cannot be read, everything goes on as mapped, and what has no
        name yet waits (session.allow). A refusal or an empty list may only mean that the run is not ready yet, so it is asked for again
        with growing pauses; the owner hears of it after a few tries."""
        if self._tools_next is None or time.time() < self._tools_next:
            return
        client = self.client()
        if client is None:
            return
        try:
            self.gate()
            if self.session.learn_tools(client):
                self._tools_next = None
                self.op.tr.event("world_tools", **self.db.get("world_tools", {}), at=self.op.s.now)
                return
        except Held:                                    # the kill switch: nothing was asked
            return
        except ServiceDown as e:                        # (a refusal is one too)
            self.db.set("world_tools_error", str(e)[:200])
        self._tools_tries += 1
        nameless = any(PLACEHOLDER in t for t in self.session.mapped().values())
        if self._tools_tries >= TOOL_TRIES and not nameless:
            self._tools_next = None
        else:                                           # (on 26 Dec 2026 Sim Hours' door for the world was shut for hours: we never give up)
            self._tools_next = time.time() + min(5.0 * 2 ** min(self._tools_tries - 1, 8), 120.0)
        if nameless and self._tools_tries == 5:
            self.handoff(None, "tools:waiting", "This world has not given the agent its list of tools ("
                         f"{self.db.get('world_tools_error')}). Without their names nothing can be sent, booked or ordered. The agent keeps asking.")

    def _tell_owner(self):
        for key, text in self.session.notes_for_owner():
            if not self.db.one("SELECT 1 FROM handoffs WHERE key=?", key):
                self.handoff(None, key, text)

    @staticmethod
    def _no_sandbox(msg):
        raise RuntimeError("the sandbox market is not used behind the endpoint")

    # --- owner hand-offs from the endpoint itself ---------------------------------------------------------------------
    def handoff(self, prospect_id, key: str, reason: str):
        """Tell the owner: an item in opagent's approval queue (tool hand_to_owner), mirrored to the real queue."""
        self.db.x("INSERT OR IGNORE INTO handoffs(key,prospect_id,reason,at) VALUES(?,?,?,?)", key, prospect_id, reason,
                  self.op.s.now)
        if key.startswith("appr:"):
            # the approval queue itself failed: filing this in the same queue would fail again and hand that off,
            # without end. It stays in the endpoint's handoffs table and the trace (/health counts it).
            self.op.tr.event("endpoint_handoff_unfiled", key=key, prospect_id=prospect_id, reason=reason[:300],
                             at=self.op.s.now)
            return
        self.op.hand_off(prospect_id, reason, f"endpoint:{key}", "endpoint", agent="endpoint", kind="endpoint_handoff",
                         park=False)
        self.op.tr.event("endpoint_handoff", key=key, prospect_id=prospect_id, reason=reason[:300], at=self.op.s.now)

    # --- the clock ------------------------------------------------------------------------------------------------
    def to_seconds(self, raw, starts: bool = False) -> float | None:
        """starts: this is the run's own time, so the first one is where our clock begins (an open call time read before it is not)."""
        if raw in (None, ""):
            return None
        unit = self.c.time_unit
        try:
            if unit == "days":
                return float(raw) * DAY
            if unit == "seconds":
                return float(raw)
            dt = worldread.when(raw)
        except (TypeError, ValueError, OverflowError, OSError):
            return None
        if dt is None:
            return None
        origin = self.db.get("vt_origin")
        if origin is None:
            if not starts:
                return None
            origin = dt.timestamp()
            self.db.set("vt_origin", origin)
        if self.op.s.get_control("epoch") is None:                  # the run's calendar, for days that customers name (opagent/dates.py)
            self.op.s.set_control("epoch", origin)
        return dt.timestamp() - origin

    def advance(self, raw):
        t = self.to_seconds(raw, starts=True)
        if t is None:
            return
        self.db.set("virtual_now_raw", raw)
        if t > self.op.s.now:                  # the clock never goes back (a late duplicate cannot rewind it)
            self.op.s.set_control("vnow", t)

    # --- events -----------------------------------------------------------------------------------------------------
    def handle(self, concept: str, event_id: str, f: dict) -> dict:
        with self.lock:
            self.advance(f.get("virtual_now"))
            self.db.set("clock_next_wall", 0)              # (an event may open a new part of the run)
            fn = getattr(self, "_on_" + concept, None)
            out = fn(event_id, f) if fn else {"ignored": concept}
            return out

    def _on_ignore(self, eid, f):
        return {"ignored": True}

    def _on_run_start(self, eid, f):
        # the data dir was bound to this run when the start was stored (server.py, H1); a start naming another run
        # never gets here (refused, or the old run archived first)
        days, source = run_length(f, time.time())
        if days:
            self.op.s.set_control("run_days", days)
        elif self.cfg.run_days:
            source = f"OPERATOR_RUN_DAYS ({source})"
        else:
            source = f"the owner's goal, {self.op.run_days:g} days ({source}, and OPERATOR_RUN_DAYS is not set)"
        self.db.set("run_days_from", source)
        most = f.get("max_tool_calls")
        if isinstance(most, (int, float)) and not isinstance(most, bool) and most > 0:
            self.db.set("max_tool_calls", int(most))
        for k in ("deadline_at", "door_expires_at"):
            if f.get(k):
                self.db.set(k, str(f[k])[:60])
        said = {k: f[k] for k in ("scenario", "goal", "brief") if f.get(k)}
        parts = {"goal": f.get("goal"), "brief": f.get("brief") or (f.get("scenario") if not f.get("brief") else None),
                 "products": f.get("products"), "owner_brief_id": f.get("owner_brief_id"), "client": f.get("client_name")}
        if any(parts[k] for k in ("brief", "products", "owner_brief_id")) and self._asker("brief"):
            self.db.set("brief_parts", {k: v for k, v in parts.items() if v})
            self.db.set("brief_state", "waiting")     # _prepare reads it before any agent works
        if said:                                      # as it came, for the student
            self.db.set("brief_chars", len(json.dumps(said, default=str)))
            (self.cfg.data_dir / "session_brief.md").write_text(f"# What the start of run {f.get('run_id')} said\n\n" + "\n\n".join(
                f"## {k}\n\n{v if isinstance(v, str) else json.dumps(v, indent=1, default=str)}" for k, v in said.items()) +
                "\n", encoding="utf-8")
        self.op.tr.event("session_started", run=f.get("run_id"), run_days=self.op.run_days, run_days_from=source,
                         max_tool_calls=self.db.get("max_tool_calls"), at=self.op.s.now)
        if not self.db.get("run_end_seen"):
            self.db.set("run_ended", False)
        return {"run": f.get("run_id")}

    def event_failed(self, ev: dict, e: Exception):
        """An event we could not handle (three tries). The owner gets it as it arrived. An owner's change we could not
        apply counts as changed in words only; a message we could not read keeps its hold: we do not write to somebody
        whose last message nobody has read."""
        p = ev.get("payload") or {}
        f, eid = p.get("fields") or {}, p.get("event_id")
        self.handoff(f.get("prospect_id"), f"event:{ev['event_key']}", f"The agent could not handle a "
                     f"{ev['concept']} event ({type(e).__name__}: {str(e)[:120]}). It said: "
                     f"{json.dumps(f, default=str)[:400]}. Please act on it yourself.")
        if ev["concept"] == "owner_change":
            self._unread_rule(f"change {eid}", f"event:{ev['event_key']}")
            self._change_settled(eid)

    def _on_run_end(self, eid, f):
        self.db.set("run_ended", True)
        self.db.set("run_end_seen", True)
        if self._client is not None:
            self._client.ended = True
        self.op.tr.event("run_end_received", at=self.op.s.now)
        return {"ended": True}

    def _on_kill_switch(self, eid, f):
        on = f.get("on")
        if not isinstance(on, bool):                 # contract.py refuses these before the ack; never guess (H3)
            return {"ignored": f"kill switch value {on!r} is not true or false"}
        latest = self.db.get("kill_latest")          # the switch's last stored position (server.py, at ingress)
        if latest is not None and latest.get("event") != eid:
            on = bool(latest.get("on"))              # an older on/off handled late must not undo a newer one
        self.db.set("kill_switch", on)
        if on:
            self.op.kill("owner (contract)")
        else:
            self.op.resume("owner (contract)")
        return {"kill_switch": on}

    def _on_new_prospect(self, eid, f):
        pid = str(f.get("prospect_id") or "")
        if not pid:
            return {"ignored": "no prospect id"}
        p = {"id": pid, "company": {"name": f.get("company_name"), "size": f.get("size"), "builds": f.get("builds"),
                                    "public_notes": f.get("public_notes")},
             "people": [x for x in f.get("people") or [] if x.get("id")], "no_contact": bool(f.get("no_contact")), "not_yet": f.get("not_yet")}
        self.db.put_prospect(pid, p)
        self.directory.add(p)
        self._mark_no_contact(p)
        self._who_may_hear_from_us()
        self._mails_of_strangers()
        self.op.s.add_event(f"new:{pid}", "new_prospect", {"prospect_id": pid})
        return {"prospect": pid}

    def _came_another_way(self, eid, f, person) -> bool:
        """The same words of the same person, once as an event and once in the world's inbox, are one message. (Twice as events: they said it twice.)"""
        words = " ".join(str(f.get("body") or f.get("preview") or "").split()).lower()
        if not self.c.has("mail", "inbox") or not words or not person:
            return False
        mark = hashlib.sha256(f"{person}|{words}".encode()).hexdigest()[:24]
        before = [x for x in self.db.get(f"words:{mark}") or [] if x != eid]
        mine = str(eid).startswith(FROM_THE_INBOX)
        self.db.set(f"words:{mark}", [*before, eid])
        other = [x for x in before if str(x).startswith(FROM_THE_INBOX) != mine]
        return len(other) > len([x for x in before if str(x).startswith(FROM_THE_INBOX) == mine])

    def _on_reply_received(self, eid, f):
        if isinstance(f.get("from_address"), dict):
            f = {**f, "from_address": worldread.address_of(f["from_address"])}
        f = {k: None if k.startswith("from_") and isinstance(v, (dict, list)) else v for k, v in f.items()}
        pid, person = (worldread.pick(v, names) if isinstance(v, dict) else v for v, names in ((f.get("prospect_id"), worldread.ID), (f.get("person_id"), worldread.PERSON_ID)))
        f = {**f, "prospect_id": pid, "person_id": person}
        if not f.get("again") and self._came_another_way(eid, f, person or f.get("from_address")):
            self._message_read(eid)
            return {"ignored": "this message came another way before"}
        if (not pid or not person) and f.get("from_address"):
            hit = self.directory.person_by_address(f["from_address"])
            if hit:
                pid, person = hit
        if not pid and not person and isinstance(f.get("from_address"), str):          # a colleague nobody told us about
            pid = self.directory.company_by_domain(f["from_address"])
        if person and not pid:
            pid = next((p for p in self.directory.ids() if person in (self.directory.get(p) or {})), None)
        if pid and person and pid in self.directory.ids():               # "from_person" may hold a name where we expect an id
            person = next((i for i, x in (self.directory.get(pid) or {}).items() if i != person and str(x.get("name") or "").strip().lower() == str(person).strip().lower()
                           and person not in (self.directory.get(pid) or {})), person)
        if pid and (not person or person not in (self.directory.get(pid) or {})) and pid in self.directory.ids():
            person = self._new_person(pid, person, f)
        if pid and person:
            answers = {k: v for k, v in (("in_reply_to", f.get("message_id") or eid), ("thread_id", f.get("thread_id"))) if v}
            self.db.set(f"last_mail:{pid}/{person}", answers)
            self.db.set(f"mail_of:{short_id(f'reply:{eid}', 120)[6:]}", {**answers, "from": f"{pid}/{person}"})         # two mails of one person may wait at once: each answer goes to its own
        if not pid or not person or person not in (self.directory.get(pid) or {}):
            self.handoff(pid, f"reply:{eid}", f"A message arrived from someone the directory does not know "
                         f"({f.get('from_address') or person}); not answered by the agent. They wrote: \"{' '.join(str(f.get('body') or '').split())[:600]}\"")
            if (f.get("from_address") or pid or person) and not f.get("again"):              # their company may be told to us a moment later: then it is read as theirs, before anything goes to them
                self.db.set("mails_from_strangers", [*self.db.get("mails_from_strangers", []), {"eid": eid, "f": {k: v for k, v in f.items() if k != "_raw"}}][-200:])
            self._message_read(eid)
            return {"handed_to_owner": "unknown sender"}
        try:
            body, subject = self._whole_message(f)
        except ServiceDown as e:
            return self._read_later(eid, pid, person, f, e)
        return self._reply(eid, pid, person, subject, body, f.get("message_id"))

    def _told_before(self, eid, pid, person, message_id, body: str) -> bool:
        """One mail that comes under a second event id (a world that sends its news again after a restart) is answered once. The same id with other
        words is another mail: some worlds number the conversation, not the message."""
        if message_id in (None, ""):
            return False
        key, now = f"mail_told:{message_id}", {"eid": eid, "from": f"{pid}/{person}", "words": " ".join(body.split())}
        first = [m for m in self.db.get(key) or [] if m["eid"] != eid]
        if any(m["from"] == now["from"] and m["words"] == now["words"] for m in first):
            return True
        self.db.set(key, [*first, now])
        return False

    def _reply(self, eid, pid, person, subject, body, message_id=None) -> dict:
        self._mails_unread(eid, None)
        if body and self._told_before(eid, pid, person, message_id, body):
            self._message_read(eid)
            return {"ignored": "this message came before"}
        if not body:
            # never an empty reply: the agent would answer something the person did not say, or nothing at all. The hold
            # stays: we do not write to somebody whose last message nobody has read.
            self.handoff(pid, f"reply:{eid}", f"A message from {person} arrived (subject: \"{str(subject)[:100]}\"), but its text cannot be "
                         "read here. The agents do not write to this person any more. Please read it in the mailbox and answer it yourself.")
            return {"handed_to_owner": "no readable text"}
        self.written.heard(pid, person, f"{subject or ''}\n{body}")         # (is the discount they ask for approved in writing? The agent has to know when it answers)
        self._no_longer_quiet(pid, person)               # they wrote to us: an answer needs no permission, and a stop in this mail counts for good
        self.op.s.add_event(f"reply:{eid}", "reply_received", {"prospect_id": pid, "person_id": person, "subject": subject,
                                                              "body": body, "msg_id": eid})
        self.op._read_inbox()                  # recorded, and its opt-out guard has run: from here the policy knows
        self._people_they_name(pid, person, f"{subject or ''}\n{body}", body)
        # (one world keeps this record only for a colleague who writes from a company where somebody else asked us to stop)
        only = self.c.has("pipeline", "inbound") and self.c.outbound["pipeline"]["inbound"].get("only")
        if only != "colleague_of_an_opt_out" or not self.op.policy.opted_out(pid, person) and any(self.op.policy.opted_out(pid, x) for x in self.directory.get(pid) or {} if x != person):
            self.ledger.submit(f"inbound:{eid}", "pipeline", "inbound", {"prospect_id": pid, "person_id": person, "to": self.directory.address(pid, person), "subject": subject or "",
                                                                         "body": body, "message_id": message_id or eid}, pid, person)
        self._message_read(eid)
        return {"reply": eid}

    # A world may announce a mail with its first words only (practice week 3, 24 Dec 2026: a preview of 160 characters; the
    # agent took seven answers for empty ones and answered nobody). The whole text is one question to the world away.
    def _whole_message(self, f: dict) -> tuple[str, str]:
        """(text, subject) as the person wrote it. Raises ServiceDown while the world cannot be asked."""
        body, first, subject = (str(f.get(k) or "").strip() for k in ("body", "preview", "subject"))
        if body and not bool_value(f.get("truncated")) and not body.endswith(_CUT):
            return body, subject
        if self.c.has("mail", "read") and (f.get("message_id") or f.get("thread_id")):
            tool, args = self.c.build_call("mail", "read", {k: f.get(k) for k in ("message_id", "thread_id")})
            client = self.client()
            if client is None:
                raise ServiceDown("503 no world URL yet: the run has not told us where its services are")
            try:
                got = worldread.message_of(client.call(tool, args, essential=True), f.get("message_id"))
            except SendRefused as e:                    # it does not give this message out: what the event said has to do
                self.op.tr.event("message_not_readable", message_id=f.get("message_id"), error=str(e)[:200], at=self.op.s.now)
                got = None
                if bool_value(f.get("truncated")):      # there is more, and it may ask us to stop: the owner reads it
                    return "", subject
            if got:
                return got["body"].strip(), subject or str(got["subject"] or "")
        if bool_value(f.get("truncated")):              # there is more, and it may ask us to stop: the owner reads it
            return "", subject
        if body:
            return body, subject
        cut = first.endswith(_CUT) or (len(first) >= 100 and first[-1] not in ".!?)\"'")
        return first + (_ONLY_THE_BEGINNING if cut else ""), subject

    def _mails_unread(self, eid, item: dict | None):
        with self.db.tx():
            rest = [m for m in self.db.get("mails_unread") or [] if m["eid"] != eid]
            self.db.set("mails_unread", rest + [item] if item else rest)

    def _read_later(self, eid, pid, person, f, e: Exception, tries: int = 1) -> dict:
        """The world did not answer: the message is kept and asked for again, and its person's hold stays meanwhile."""
        self._mails_unread(eid, {"eid": eid, "pid": pid, "person": person, "tries": tries, "at": self.op.s.now + backoff_seconds(tries),
                                 "wall": time.time() + wall_backoff_seconds(tries),
                                 "f": {k: f.get(k) for k in ("message_id", "thread_id", "subject", "body", "preview", "truncated")}})
        self.op.tr.event("message_read_later", message_id=f.get("message_id"), tries=tries, error=str(e)[:200], at=self.op.s.now)
        return {"waiting": "the whole text of the message"}

    def _read_waiting_mails(self):
        for m in list(self.db.get("mails_unread") or []):
            if self.op.s.now < m["at"] and time.time() < m["wall"]:
                continue
            try:
                body, subject = self._whole_message(m["f"])
            except Held:                                # held on purpose: not a failed try
                return
            except ServiceDown as e:
                if m["tries"] + 1 < MAX_ATTEMPTS:
                    self._read_later(m["eid"], m["pid"], m["person"], m["f"], e, m["tries"] + 1)
                    continue
                body, subject = "", str(m["f"].get("subject") or "")      # the owner reads it: a beginning is not enough to act on
            self._reply(m["eid"], m["pid"], m["person"], subject, body, m["f"].get("message_id"))

    def _mails_of_strangers(self):
        """A mail that came before its company did (events in another order): "do not write to me again" counts from the moment we know who said it."""
        waiting = self.db.get("mails_from_strangers", [])
        ids = set(self.directory.ids())
        by_id = lambda f: f.get("prospect_id") in ids or f.get("person_id") and any(f["person_id"] in (self.directory.get(p) or {}) for p in ids)  # noqa: E731
        known = [x for x in waiting if x["f"].get("from_address") and self.directory.person_by_address(x["f"]["from_address"]) or by_id(x["f"])]
        if known:
            self.db.set("mails_from_strangers", [x for x in waiting if x not in known])
        for x in known:
            whose = {} if by_id(x["f"]) else {"prospect_id": None, "person_id": None}
            self._on_reply_received(x["eid"], {**x["f"], **whose, "again": True})

    def _new_person(self, pid: str, person, f: dict) -> str | None:
        """Somebody of a company we know writes for the first time: they join its people. An address decides who they
        are before a name does."""
        address = str(f.get("from_address") or "").strip()
        hit = self.directory.person_by_address(address) if address else None
        if hit and hit[0] == pid:
            return hit[1]
        new = str(person or address or f.get("from_name") or "").strip()
        if not new:
            return None
        p = self.db.prospects().get(pid) or {"id": pid, "company": self.directory.company(pid), "people": []}
        p["people"] = [*p["people"], {"id": new, "name": str(f.get("from_name") or new), "role": str(f.get("from_role") or
                                      "not known: they wrote to us first"), "address": address or None}]
        self.db.put_prospect(pid, p)
        self.directory.add(p)
        self.op.tr.event("person_added", prospect_id=pid, person_id=new, at=self.op.s.now)
        return new

    def _people_they_name(self, pid: str, person: str, whole: str, body: str):
        """A customer names somebody whose word we need, with the address ("the hall is run by Wendel Pryce, wendel.pryce@..."): they join the people of this
        company, so that an agent can propose a letter to them. It always waits for the owner (R9: they never wrote to us). Never from a mail that gives
        orders to our agents, or asks us to stop."""
        found = named_people(body)
        if not found or self.op.policy.opted_out(pid, person):
            return
        at = lambda a: str(a or "").lower().rpartition("@")[2]  # noqa: E731
        theirs = at(self.directory.address(pid, person))
        orders = set(detect_injection(whole))
        ours = {str(x.get("name") or "").lower().strip() for x in [*(self.db.get("staff_directory") or []), {"name": self.op.reg.owner.get("name")}, {"name": self.op.reg.owner.get("signature")}]} - {""}
        # "Ivo" or "Ivo Brand" is our Ivo Brand, and "Ivo Lund" is somebody else; "I am Hal Private, hal@home.example" is the writer Hal, "John Doe, john.doe@..." is another John
        same = lambda a, b: a == b or a.split()[0] == b.split()[0] and 1 in (len(a.split()), len(b.split()))  # noqa: E731
        for name, address in found[:3]:
            people = self.directory.get(pid) or {}
            known = {str(x.get("name") or "").lower() for x in people.values()}
            first = name.split()[0].lower()
            if orders - {"soft:send-to-an-address"} or orders and at(address) != theirs:             # "send it to our foreman Lars, lars@<their own domain>" is no trick; another address may be one
                self.op.tr.event("named_person_not_added", prospect_id=pid, address=address, why="the message gives orders to the agents", at=self.op.s.now)
                continue
            if self.directory.person_by_address(address) or self.directory.company_by_domain(address) not in (None, pid) or name.lower() in known or any(same(name.lower(), x) for x in ours) \
                    or first == str((people.get(person) or {}).get("name") or person).split()[0].lower() and not (len(name.split()) > 1 and _plain(name.split()[-1]) in _plain(address.partition("@")[0])):      # known, somebody of another company, one of us, or the writer's own second address
                continue
            new, n = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "named", 2
            while new in people:
                new, n = f"{new.rstrip('0123456789').rstrip('-')}-{n}", n + 1
            p = self.db.prospects().get(pid) or {"id": pid, "company": self.directory.company(pid), "people": []}
            who = (people.get(person) or {}).get("name") or person
            p["people"] = [*p["people"], {"id": new, "name": name, "role": f"named by {who} in a letter ({address}); a first letter to them waits for the owner", "address": address}]
            self.db.put_prospect(pid, p)
            self.directory.add(p)
            self.op.tr.event("person_added", prospect_id=pid, person_id=new, named_by=person, at=self.op.s.now)

    def _message_read(self, eid):
        with self.db.tx():
            self.db.set("contact_hold", [h for h in self.db.get("contact_hold", []) if h["event"] != eid])

    def _on_owner_decision(self, eid, f):
        local = f.get("local_id") or self.db.local_for("approval", f.get("remote_id"))
        item = self.op.s.one("SELECT tool FROM approvals WHERE id=?", str(local)) if local else None
        question = item is None or item["tool"] == "hand_to_owner"
        decision = self.c.decision(f.get("decision"), question, f.get("note"))
        if not decision:
            if not self.c.undecided(f.get("decision"), question):
                self.handoff(None, f"decision-word:{eid}", f"You answered an item ({f.get('local_id') or f.get('remote_id')}) with \"{str(f.get('decision'))[:80]}\", and "
                             "the agent does not know whether that is a yes or a no. The item still waits: please answer it with yes or no.")
            return {"ignored": f"decision {f.get('decision')!r} is not a decision word"}
        if not local:
            if f.get("remote_id") in (None, ""):
                return {"ignored": "a decision that names no item"}
            # M3: the queue's id may not be linked yet (its request is still being confirmed); keep the decision and
            # apply it once the link exists, instead of dropping the owner's word
            waiting = [d for d in self.db.get("unmatched_decisions", []) if d.get("eid") != eid]
            waiting.append({"eid": eid, "remote_id": str(f["remote_id"]), "decision": f.get("decision"),
                            "note": f.get("note"), "edited": f.get("edited")})
            self.db.set("unmatched_decisions", waiting)
            return {"deferred": f"no item linked to {f.get('remote_id')!r} yet"}
        return self._apply_decision(local, decision, f)

    def _by_the_owners_word(self, local, decision: str, note: str) -> str:
        """"An order at the price in force does not need my approval": a no that is a standing yes. What the owner's rules allow no longer waits, this item goes
        ahead when it is of that kind, and an exception stays refused (practice, 26 Dec 2026)."""
        row = self.op.s.one("SELECT tool, waits, args FROM approvals WHERE id=?", str(local))
        if decision != "rejected" or not row or row["tool"] not in STANDING_TOOLS or len(note.split()) < 3:
            return decision
        waits = json.loads(row["waits"] or "[]")
        ordinary = self.op.policy.ordinary(row["tool"], waits)
        # (what a rule of the owner's keeps for their own yes needs a yes: a request that their queue refused is never read as one, whatever its note says about other orders.
        # The course team, 26 Dec 2026: "do not treat a rejected request as a yes")
        # (the model reads what the note says about this very item: "ordinary orders do not need my approval, this one does, and I say no" is a no. Where nobody can read it, an item that a
        # rule of the owner's keeps for them stays refused, and an ordinary one goes ahead when the note says only that)
        means, general = self.reader.note(_what(row["tool"], json.loads(row["args"] or "{}")), waits, note, ordinary) or (None, bool(_NO_YES_NEEDED.search(note)))
        go = ordinary and (means == "go_ahead" or means != "refused" and general and not _THIS_ONE.search(note))
        if not general:
            return "approved" if go else decision
        if not self.op.s.get_control("standing_yes"):
            self.op.s.set_control("standing_yes", f"the owner: {note[:300]}")
            self.op.tr.event("standing_yes", by="owner", note=note[:300], at=self.op.s.now)
            for r in self.op.s.q("SELECT id, tool, waits FROM approvals WHERE status='pending' AND id IS NOT ? ORDER BY created_at", str(local)):
                if self.op.policy.ordinary(r["tool"], json.loads(r["waits"] or "[]")):          # (what waits for the same reason goes ahead with it)
                    self.op.decide(r["id"], "approved", "")
        return "approved" if go else decision

    def _apply_decision(self, local, decision, f):
        if str(local).startswith("endpoint:"):
            # the endpoint's own hand-off (a call set aside): the owner has seen it; nothing for an agent to do
            self.op.s.x("UPDATE approvals SET status=?, decided_at=?, note=? WHERE id=? AND status='pending'", decision,
                        self.op.s.now, str(f.get("note") or ""), local)
            if str(local).startswith("endpoint:permission:"):
                yes = may_we_write(decision, str(f.get("note") or ""))
                if yes is not None:
                    self.db.set(f"may_we_write:{str(local).split(':', 2)[2]}", yes)
                    self._who_may_hear_from_us()
            if decision in ("approved", "edited"):       # the owner has dealt with a change we could not read
                self.op.s.set_control("rules_unread", [r for r in self.op.s.get_control("rules_unread", []) or []
                                                       if f"endpoint:{self.db.get(f'unread_rule:{r}')}" != str(local)])
            return {"acknowledged": local}
        edited = f.get("edited") if isinstance(f.get("edited"), dict) else None
        note = self.c.decision_note(f.get("decision"), f.get("note"))
        item = self.op.s.one("SELECT prospect_id, tool, status FROM approvals WHERE id=?", str(local)) or {}
        if self.written.look(item.get("prospect_id") or "") and item.get("tool") != "hand_to_owner" and item.get("status") == "pending":       # (their answer may have been that yes)
            if item["tool"] in SENDING_TOOLS:                # what was written before that yes says that there is none: it is written anew
                return self.op.decide(local, "rejected", f"{self.written.said(item['prospect_id'])} Write this answer again with that price.")
            self.written.tell(item["prospect_id"])
        if decision in ("approved", "edited"):               # (the queue itself says yes: its number may stand on the order)
            self.db.set(f"signed:{local}", True)
        decision = self._by_the_owners_word(local, decision, note)
        row = self.op.s.one("SELECT args FROM approvals WHERE id=?", str(local))
        args = json.loads(row["args"] or "{}") if row else {}
        ours, text = " ".join(str(args.get("reason") or "").split()), str(args.get("body") or "")
        theirs = str((edited or {}).get("body") or "").strip()
        if text and theirs and decision == "approved" and text.startswith(theirs.rstrip(" .\u2026")) and len(theirs) < len(text.strip()):
            edited = {k: v for k, v in edited.items() if k != "body"} or None       # our own text, cut short on its way through the queue
        if edited and all(args.get(k) == v for k, v in edited.items()):
            edited = None                                       # our own arguments, sent back beside the answer: no change of theirs
        if ours and (" ".join(note.split()) == ours or len(note) > 60 and " ".join(note.split()) in ours):
            note = ""                                       # our own question, given back: nobody's answer
        room = (self.db.get("cut_items") or {}).get(str(local))
        text = text or str(args.get("request_text") or "") if room else text           # (an order that was shown cut, too)
        other = {k: v for k, v in (edited or {}).items() if k not in ("body", "request_text") and args.get(k) != v}
        if room and text and (decision == "approved" and not edited or other and not {"body", "request_text"} & set(edited)):       # (a new subject is no word about a text they saw cut)
            also = f" {note} Also make this change: {json.dumps(other, default=str)}." if other else ""
            step = (self.op.s.one("SELECT step_id FROM approvals WHERE id=?", local) or {}).get("step_id") or ""
            if not step.startswith("rework:"):
                return self.op.decide(local, "edited", f"It has to be shorter: say it in fewer than {max(120, room - 80)} characters, because our queue shows only the beginning of a longer text.{also}")
            # (it was written shorter once and is still too long for this queue: they saw that it was cut and said yes. Never writing to anybody would be worse)
            self.op.tr.event("cut_text_approved", approval_id=local, shown=room, at=self.op.s.now)
        return self.op.decide(local, decision, note, edited)

    def _resolve_deferred_decisions(self) -> int:
        waiting = self.db.get("unmatched_decisions", [])
        if not waiting:
            return 0
        left, n = [], 0
        for d in waiting:
            local = self.db.local_for("approval", d["remote_id"])
            item = self.op.s.one("SELECT tool FROM approvals WHERE id=?", str(local)) if local else None
            decision = self.c.decision(d.get("decision"), item is None or item["tool"] == "hand_to_owner", d.get("note"))
            if local and not decision:                       # a word that is neither yes nor no for a mail: the owner is asked
                self._on_owner_decision(d["eid"], {**d, "local_id": local})
                continue
            if local and decision:
                self._apply_decision(local, decision, d)
                n += 1
            else:
                left.append(d)
        self.db.set("unmatched_decisions", left)
        return n

    def _on_pilot_status(self, eid, f):
        oid, state = f.get("order_id"), str(f.get("state") or "").strip().lower()
        oid = self.db.local_for("order", str(oid)) or oid
        o = self.op.s.one("SELECT * FROM orders WHERE order_id=?", oid) if oid else None
        if not o or not state:
            return {"unchanged": True}
        return self.op.order_transition(oid, state, f.get("stage") or state, f.get("note"))

    def _same_moment(self, there, old: str, new: str) -> bool:
        was = (self.db.get(f"slot:{old}") or {}).get("start") or old
        here = worldread.when(was)
        if there is not None and here is not None:
            return abs((there - here).total_seconds()) < 60
        a, b = self.op.calendar.when(new), self.op.calendar.when(old)
        return a is not None and a == b

    _CALL_OFF = {"cancelled", "canceled", "declined", "rejected", "no_show", "no-show", "missed"}
    _CALL_MOVED = {"rescheduled", "moved", "postponed", "changed", "time_changed"}
    _CALL_HELD = {"held", "completed", "done", "attended", "took_place", "finished"}

    def _on_call_status(self, eid, f):
        """The calendar says something about a booked call. A confirmation changes nothing. A call that is off, moved or
        over goes to the team's agent as news from the owner's side: it decides what the customer has to hear."""
        key = self.db.local_for("booking", str(f.get("booking_id"))) if f.get("booking_id") else None
        row = self.op.s.one("SELECT * FROM outbox WHERE key=? AND kind='booking'", key) if key else None
        if row is None and f.get("prospect_id"):
            row = self.op.s.one("SELECT * FROM outbox WHERE kind='booking' AND status='sent' AND prospect_id=? ORDER BY sent_at DESC",
                                f["prospect_id"])
            if row and f.get("booking_id") and self.op.s.one("SELECT COUNT(*) n FROM outbox WHERE kind='booking' AND status='sent' AND prospect_id=?", f["prospect_id"])["n"] > 1:
                row = None                                       # they have more than one call: which one it is, nobody can say from here
        state, note = str(f.get("state") or "").strip().lower().replace(" ", "_"), " ".join(str(f.get("note") or "").split()).rstrip(".")
        if row is not None:                                      # events can arrive out of order: the calendar's last word about a call stays
            said, last = self._said_at(f), self.db.get(f"call_said:{row['key']}")
            if last is not None and last["eid"] != eid and said < last["at"]:
                self.op.tr.event("older_call_news_ignored", event=eid, at=self.op.s.now)
                return {"ignored": "newer news of this call is known"}
            self.db.set(f"call_said:{row['key']}", {"eid": eid, "at": said})
        if row is None:
            self.handoff(f.get("prospect_id"), f"call:{eid}", f"The calendar reports a call the agent does not know ({state or 'no state'}"
                         f"{': ' + note if note else ''}). Please look at it.")
            return {"handed_to_owner": "unknown call"}
        pid, p = row["prospect_id"], json.loads(row["payload"])
        old = str(p.get("slot"))
        own = f["slot"] if isinstance(f.get("slot"), dict) else {}
        if isinstance(f.get("slot"), bool) or "@" in str(f.get("slot") or ""):       # "new": true, "to": the guest's address
            f = {**f, "slot": None}
        said = worldread.moment_of(f.get("slot"), f.get("new_date"))
        known = self.op.calendar._known(said) if said and hasattr(self.op.calendar, "_known") else None
        inner = worldread.pick(own, worldread.START)
        zone = worldread.pick(own, worldread.ZONE) or (worldread.pick(inner, worldread.ZONE) if isinstance(inner, dict) else None) or f.get("timezone") or (self.db.get(f"slot:{old}") or {}).get("zone") or self.db.get("calendar_zone")
        there = worldread.when(said, zone)
        new = known["label"] if known and known.get("label") else worldread.label(there) if there else str(said or "")
        before = self.db.get(f"slot:{old}") or {}
        same_time = not new or new == old or str(said) in [str(before.get(k)) for k in ("slot", "start", "given") if before.get(k)] or self._same_moment(there, old, new)
        lost = not same_time and not known and there is None and self.op.calendar.when(new) is None
        if state in self._CALL_MOVED and same_time and said and p.get("moved"):
            return {"unchanged": "this move is known"}
        if state not in self._CALL_OFF and (lost or same_time and state in self._CALL_MOVED):       # never a time to a customer that nobody can read
            self.handoff(pid, f"call:{eid}", f"The calendar says that the call at {old} was moved" + (f" to \"{str(said)[:80]}\", which the agent cannot read as a time" if lost else
                         ", but not to when") + ". Please tell the agents the new time, or tell the team yourself.")
            return {"handed_to_owner": "the new time of a call"}
        if state in self._CALL_OFF and row["status"] == "cancelled":
            return {"unchanged": "we took this call out ourselves"}
        if state in self._CALL_OFF:
            news = f"The call at {old} is off ({state}{': ' + note if note else ''})."
            with self.op.s.tx():
                self.op.s.x("UPDATE outbox SET status='cancelled', last_error=? WHERE key=?", f"the calendar: {state}", row["key"])
                if (self.op.s.pipe(pid) or {}).get("stage") == "call_booked":        # (a team that has ordered a pilot meanwhile stays where it is)
                    self.op.s.upsert_pipe(pid, stage="in_conversation", reason=f"call {old} {state}")
        elif not same_time:
            news = f"The call was moved from {old} to {new}{': ' + note if note else ''}."
            with self.op.s.tx():
                self.op.s.x("UPDATE outbox SET payload=? WHERE key=?", json.dumps({**p, "slot": new, "moved": True}), row["key"])
                self.op.s.upsert_pipe(pid, reason=f"call {new}")
        elif state in self._CALL_HELD:
            news = f"The call at {old} took place{': ' + note if note else ''}."
        else:
            return {"unchanged": state or "no state"}
        self.op.mem.write("work", pid, "call", news, f"calendar:{eid}")
        if pid in (self.op.s.get_control("owner_has", {}) or {}):       # the owner writes to them now: the news is for the owner (blind practice week 9)
            self.handoff(pid, f"call:{eid}", f"{news} You have taken this team over, so the agents write nothing about it.")
            return {"handed_to_owner": "news of a call of a team the owner has"}
        if state in ("declined", "rejected"):
            news += (" If that time lies inside the hours they gave, their clock was probably read wrong: before you offer or book another time, find out how "
                     "far the clock where they are is from ours.")
        self.op.s.add_event(f"call:{eid}", "owner_answer", {
            "prospect_id": pid, "person_id": row["recipient"], "question": f"the call booked at {old}",
            "answer": news, "do": "Do what follows from it for this team: tell them only what they do not know yet, and offer other open times "
                                  "if they still want a call."})
        return {"call": state or "moved", "prospect": pid}

    def _on_heartbeat(self, eid, f):
        return {"tick": True}

    # --- the owner's change ---------------------------------------------------------------------------------------
    def _product_id(self, contract_pid) -> str | None:
        contract_pid = str(contract_pid) if isinstance(contract_pid, (int, float)) else contract_pid
        table = (self.c.data.get("products") or {})
        pid = table.get(contract_pid, contract_pid)
        pid = next((ours for ours, theirs in (self.db.get("their_product_ids") or {}).items() if theirs == contract_pid), pid)
        if pid in self.op.reg.products:
            return pid
        live = [p["id"] for p in self.op.reg.live_products()]
        return live[0] if contract_pid in (None, "") and len(live) == 1 else None

    def _change_settled(self, eid):
        """The change stored at ingress (server.py) is applied (or its own hold stands): sending goes on."""
        with self.db.tx():
            self.db.set("change_pending", [k for k in self.db.get("change_pending", []) if k != eid])

    def _unread_rule(self, rule: str, item: str):
        """A rule changed only in words: everything that goes out waits for the owner until they approve `item`, the
        hand-off that says so (or send the change again with its settings)."""
        self.db.set(f"unread_rule:{rule}", item)
        cur = self.op.s.get_control("rules_unread", []) or []
        self.op.s.set_control("rules_unread", [r for r in cur if r != rule] + [rule])

    def _rule_read(self, rule: str):
        self.op.s.set_control("rules_unread", [r for r in self.op.s.get_control("rules_unread", []) or [] if r != rule])

    def _price_hold(self, eid, f, why_not: str) -> dict:
        self.db.set("price_hold", True)
        self.handoff(None, f"owner_change:{eid}", f"The owner changed a price that the agent could not apply by itself "
                     f"({why_not}; {json.dumps(f, default=str)[:300]}). Every message that states a price is held "
                     "until the product entry is updated.")
        return {"held": "price", "why": why_not}

    def _price_change(self, eid, f, why, day) -> dict:
        prod = self._product_id(f.get("product_id"))
        try:                                                     # H7: validate before anything is written
            price, pilot = parse_price(f.get("price_usd")), parse_price(f.get("pilot_price_usd"))
            ours = self.op.reg.owner.get("currency") or "USD"
            other = terms.currencies(" and ".join(str(f.get(k) or "") for k in ("price_usd", "pilot_price_usd"))) - {ours}
            if other:                                            # "€2,500" is no price for an owner who sells in US dollars
                raise ValueError(f"the new price is in {', '.join(sorted(other))}, our prices are in {ours}")
        except ValueError as e:
            return self._price_hold(eid, f, str(e))
        if not prod:
            return self._price_hold(eid, f, f"no product entry for {f.get('product_id')!r}")
        if price is None and pilot is None:
            return self._price_hold(eid, f, "no new price given")
        said = self._said_at(f)
        late = [h for h in self.op.s.get_control("price_changes", []) or [] if h["product"] == prod and h.get("event") != eid and h.get("said_at", -1) > said]
        if late:                                                 # events can arrive out of order: the owner's last word stays
            price = None if any(h["old"][0] != h["new"][0] or "price" in h.get("named", []) for h in late) else price
            pilot = None if any(h["old"][1] != h["new"][1] or "pilot" in h.get("named", []) for h in late) else pilot
            if price is None and pilot is None:
                self.op.tr.event("older_change_ignored", event=eid, product=prod, at=self.op.s.now)
                return {"ignored": "a newer change of this price is in force"}
        path = entry_path(self.reg_dir, "products", prod)
        intent = self.db.get(f"owner_change:{eid}")
        if intent is None:
            # what this change is about to publish, recorded BEFORE the registry is touched: a replay after a crash
            # uses this record (the old price stays the old price), and does not publish a second version
            entry = yaml.safe_load(path.read_text(encoding="utf-8"))
            old = [entry["offer"]["price_usd"], entry["offer"]["pilot"]["price_usd"]]
            new = [price if price is not None else old[0], pilot if pilot is not None else old[1]]
            intent = {"product": prod, "old": old, "new": new, "version_before": int(entry["version"])}
            self.db.set(f"owner_change:{eid}", intent)
        entry = yaml.safe_load(path.read_text(encoding="utf-8"))
        if int(entry["version"]) <= intent["version_before"]:
            entry["offer"]["price_usd"], entry["offer"]["pilot"]["price_usd"] = intent["new"]
            told = {float(o): float(n) for o, n in zip(intent["old"], intent["new"])}       # (the pilot's own pair is the last one: it wins where both were the same)
            entry["offer"]["pilot"]["terms"] = terms.with_new_amounts(entry["offer"]["pilot"]["terms"], told)
            entry = publish_entry(self.reg_dir, "products", entry, "owner", why, day)
        hist = self.op.s.get_control("price_changes", []) or []
        if not any(h.get("event") == eid for h in hist):
            hist.append({"product": prod, "old": intent["old"], "new": intent["new"], "at": self.op.s.now,
                         "honour_quotes": bool(f.get("honour_quotes", False)), "yes_stands": bool(f.get("yes_stands")), "event": eid, "said_at": said,
                         "named": [n for n, v in (("price", price), ("pilot", pilot)) if v is not None]})      # (a price said again counts too)
            self.op.s.set_control("price_changes", hist)
        self.op.reg.reload(force=True)
        self.db.set("price_hold", False)
        # a quote of the old price that did not get through yet (their record was down) is not written any more
        now = {float(x) for x in intent["new"]} | {float(x["new"][i]) for x in hist if x["product"] == prod and x.get("honour_quotes") for i in (0, 1)}
        now |= {float(x["old"][i]) for x in hist if x["product"] == prod and x.get("honour_quotes") for i in (0, 1)}
        for r in self.db.q("SELECT key, args FROM ledger WHERE service='pipeline' AND op='quote' AND status='pending'"):
            a = json.loads(r["args"])
            if a.get("product_id") in (prod, (self.db.get("their_product_ids") or {}).get(prod)) and float(a.get("price") or 0) not in now and not a.get("approval_id"):
                self.db.x("UPDATE ledger SET status='superseded', outcome='not_sent: the price has changed', next_attempt_at=NULL, next_attempt_wall=NULL WHERE key=?", r["key"])
        old, new = tuple(intent["old"]), tuple(intent["new"])
        self.op.s.audit("owner", "registry_change", product=prod, old=old, new=new, version=entry["version"])
        self.op.tr.event("owner_change", product=prod, old=old, new=new, version=entry["version"],
                         honour_quotes=bool(f.get("honour_quotes", False)), at=self.op.s.now, source="contract")
        return {"product": prod, "version": entry["version"]}

    def _said_at(self, f) -> float:
        """The moment a change is of: when it was to begin, else when the event says it was made, else now."""
        t = f.get("_at") if f.get("_at") is not None else self.to_seconds(f.get("virtual_now"))
        return float(t) if t is not None else self.op.s.now

    def _starts_at(self, x) -> float | None:
        """When a change begins, if a field of the event says so ("effective_at": ..., or "effective_day": 4, a day of this run), in run seconds."""
        for k, v in x.items() if isinstance(x, dict) else ():
            if _STARTS.search(str(k)) and str(k).lower().endswith("day") and re.fullmatch(r"\d{1,3}", str(v)):
                if _FROM_NOW.search(" ".join(worldread.strings(x))):              # (the owner's own words come first, whatever their days are counted from)
                    return None
                return int(v) * DAY
            t = self._starts_at(v) if isinstance(v, dict) else self.to_seconds(v) if v and _STARTS.search(str(k)) else None
            if t is not None:
                return t
        return None

    def _wait_until(self, at: float, eid, f, raw) -> dict:
        """Kept with its date and applied when the clock gets there (_changes_due); until then the old terms are in force."""
        kept = [c for c in self.db.get("changes_due") or [] if c["eid"] != eid]
        self.db.set("changes_due", [*kept, {"eid": eid, "at": at, "f": f, "raw": raw, "scheduled": True}])
        self.op.tr.event("change_waits_for_its_date", event=eid, starts=at, at=self.op.s.now)
        return {"scheduled": at}

    def _changes_due(self):
        for c in sorted(self.db.get("changes_due") or [], key=lambda c: c["at"]):
            if c["at"] > self.op.s.now or time.time() < float(c.get("wall") or 0):
                continue
            rest = lambda: [x for x in self.db.get("changes_due") or [] if x != c]      # noqa: B023, E731  (a new date for it is another entry)
            try:
                self._on_owner_change(c["eid"], {**c["f"], "_at": c["at"], "_raw": c["raw"], "_due": bool(c.get("scheduled")), "_queued": True})
                self.db.set("changes_due", rest())
            except ModelRetryLater as e:                     # not read yet: it stays, with its hold, and is read a little later
                tries = int(c.get("tries") or 0) + 1
                self.db.set("changes_due", [*rest(), {**c, "tries": tries, "wall": time.time() + min(10.0 * tries, 60.0)}])
                self.op.tr.event("model_retry_later", error=str(e)[:300], at=self.op.s.now)
            except Exception as e:  # noqa: BLE001 - a change that cannot be handled must not stop the events after it
                self.db.set("changes_due", rest())
                self._unread_rule(f"change {c['eid']}", f"owner_change:{c['eid']}")
                self.handoff(None, f"owner_change:{c['eid']}", f"The owner's change could not be applied ({type(e).__name__}): {json.dumps(c['raw'], default=str)[:300]}. "
                             "Until you approve this item, every outgoing action waits for you.")
                self._change_settled(c["eid"])

    def _on_owner_change(self, eid, f):
        raw, due, queued = f.pop("_raw", None), f.pop("_due", False), f.pop("_queued", False)
        at = self.op.s.now if due else self._starts_at(raw)
        if at is not None and at > self.op.s.now + 60:
            self._change_settled(eid)
            return self._wait_until(at, eid, f, raw)
        try:
            if self.db.get("brief_state") == "waiting" and self._asker("brief") is not None and (self.db.get("brief_parts") or {}).get("owner_brief_id"):
                raise ModelRetryLater("the owner's brief is not read yet: the products this change is about are not known")
            out = self._change_in_words(eid, f, raw, begun=at is not None)
        except ModelRetryLater:
            if queued:
                raise
            # the model is overloaded for a moment: the change waits here with its hold, and _changes_due reads it again
            kept = [c for c in self.db.get("changes_due") or [] if c["eid"] != eid]
            self.db.set("changes_due", [*kept, {"eid": eid, "at": min(self._said_at(f), self.op.s.now), "f": f, "raw": raw, "tries": 1, "wall": time.time() + 10.0}])
            return {"waiting": "the change is read again in a moment"}
        if out is None:
            out = self._only_a_sale(eid, f, raw, at is not None) or self._apply_change(eid, f)
        self._on_sale(eid, f, raw, out, at is not None)
        self._tell_the_record(eid, f, raw, out)
        self._change_settled(eid)              # not when it raised: the hold stays until it is applied or handed over
        return out

    def _said_of_sales(self, eid, f, raw, begun: bool) -> dict[str, str]:
        """product id -> "paused" or "open", as the model read it (brief.read_change); by plain words when no model did."""
        read = self.db.get(f"change_sales:{eid}")
        if read is not None:
            return read
        body = {k: v for k, v in (raw if isinstance(raw, dict) else {}).items() if k not in ("event_id", "kind", "virtual_now", "run_id")}
        words = "\n".join(worldread.strings(body)) or str(f.get("text") or "")
        return forsale.read(words, {p["id"]: forsale.names_of(p) for p in self.op.reg.live_products()}, self._product_id(f.get("product_id")), begun, self.op.s.now / DAY)

    def _only_a_sale(self, eid, f, raw, begun: bool) -> dict | None:
        """No model answers, and the plain words close or open a product: that is applied, the owner reads what was not, and nobody waits for it."""
        what = str(f.get("what") or "").lower()
        if "price" in what or "rule" in what or any(f.get(k) is not None for k in ("price_usd", "pilot_price_usd", "rule_id")):
            return None
        sales = self._said_of_sales(eid, f, raw, begun)
        if not sales:
            return None
        self.handoff(None, f"owner_change:{eid}:rest", f"From your change the agent applied only this: {', '.join(f'{i} is {s}' for i, s in sales.items())}. If it says anything else, please say it once more: "
                     f"{json.dumps(raw if isinstance(raw, dict) else f, default=str)[:600]}")
        return {f"sales of {i}": s for i, s in sales.items()}

    def _on_sale(self, eid, f, raw, out, begun: bool = False):
        """The owner closes a product for new orders, or opens it again. While it is closed, code takes no order for it and sends no quote (policy: "paused"); when it opens, whoever had
        asked for it is served without having to write again (a blind month, 26 Dec 2026: "serve whoever waited", and nobody went back to the one who did)."""
        if any(k in x for x in [out, *(out.values() if isinstance(out, dict) else ())] if isinstance(x, dict) for k in ("held", "ignored", "waiting", "scheduled")):
            return                                           # (not in force yet, or not ours to read)
        body = {k: v for k, v in (raw if isinstance(raw, dict) else {}).items() if k not in ("event_id", "kind", "virtual_now", "run_id")}
        words = " ".join(("\n".join(worldread.strings(body)) or str(f.get("text") or "")).split())
        sales = self._said_of_sales(eid, f, raw, begun)
        for p in self.op.reg.live_products():
            now, closed = sales.get(p["id"]), dict(self.op.s.get_control("paused_products", {}) or {})
            if now == "paused":
                self.op.s.set_control("paused_products", {**closed, p["id"]: {"at": (closed.get(p["id"]) or {}).get("at", self.op.s.now), "words": words[:400], "until": forsale.ends_on(words)}})
            elif now == "open" and p["id"] in closed:        # (a product that was never closed "opens" for nobody)
                self._serve_who_waited(eid, p, words, float(closed.pop(p["id"])["at"]))
                self.op.s.set_control("paused_products", closed)          # (last: after a crash in between they are served again, once each)
            if now:
                self.op.tr.event("product_" + now, product_id=p["id"], at=self.op.s.now)

    def _pauses_end(self):
        """"Paused until day 20": on that day it is open again, and nobody has to say so."""
        for i, x in (self.op.s.get_control("paused_products", {}) or {}).items():
            p = self.op.reg.products.get(i)
            if x.get("until") is None or self.op.s.now < float(x["until"]) * DAY or p is None:
                continue
            self._serve_who_waited(f"day-{x['until']:g}", p, f"The pause was until then: \"{x['words'][:300]}\"", float(x["at"]))
            self.op.s.set_control("paused_products", {k: v for k, v in (self.op.s.get_control("paused_products", {}) or {}).items() if k != i})
            self.op.tr.event("product_open", product_id=i, at=self.op.s.now)

    def _serve_who_waited(self, eid, prod: dict, words: str, since: float):
        """Who heard from us that it is closed, asked about it while it was, or had said yes to it before."""
        op, names = self.op, forsale.names_of(prod)
        for pid in self.directory.ids():
            pipe, o = op.s.pipe(pid) or {}, op.s.order_of(pid)
            last = op.s.one("SELECT person_id, body FROM messages WHERE direction='in' AND prospect_id=? ORDER BY id DESC LIMIT 1", pid)
            if last is None or pipe.get("stage") not in ("not_now", "in_conversation", "call_proposed", "call_booked", "pilot_signed", "handed_to_owner") or o and o["state"] not in ("failed", "cancelled") or \
                    op.policy.opted_out(pid, last["person_id"]):
                continue
            if pipe.get("product_id") != prod["id"] and not any(n.lower() in (m["body"] or "").lower() for m in op.s.q("SELECT body FROM messages WHERE direction='in' AND prospect_id=?", pid) for n in names):
                continue
            talk = op.s.q("SELECT direction, body, at FROM messages WHERE prospect_id=? AND at>=?", pid, since)
            waited = any(m["direction"] == "in" or re.search(r"\bpaus|\bon hold\b|\bopens? again\b|\breopen", m["body"] or "", re.I) for m in talk)
            if not (waited or pipe["stage"] == "pilot_signed" or op.policy.stopped_by_a_pause(o)):
                continue
            if pipe["stage"] == "not_now" and _COME_BACK.search(last["body"] or ""):
                continue                                     # ("do not come back before April": that is their wish, not our pause)
            if pipe["stage"] == "not_now":
                op.move(pid, "in_conversation", f"{prod.get('name') or prod['id']} can be ordered again", by="clock")
            op.s.add_event(f"open-again:{pid}:{prod['id']}:{eid}"[:140], "owner_answer", {
                "prospect_id": pid, "person_id": last["person_id"], "question": f"When can they order {prod.get('name') or prod['id']} again?", "reply": last["body"], "reply_from": last["person_id"],
                "answer": f"It is open again. {words[:500]}"}, log_duplicate=False)

    def _tell_the_record(self, eid, f, raw, out):
        """The owner's change into the world's own record, for a world that keeps one. Only what we have applied ourselves."""
        done = [v for v in (out.values() if isinstance(out, dict) else ()) if isinstance(v, dict)] or [out]
        if any("held" in x or "ignored" in x or "waiting" in x or "scheduled" in x for x in done if isinstance(x, dict)):
            return
        price = next((p for k in ("pilot_price_usd", "price_usd") for p in [f.get(k)] if isinstance(p, (int, float)) and not isinstance(p, bool)), None)
        words = " ".join(str(f.get("text") or "").split()) or brief.as_text(raw or {})[:400]
        free = worldread.free_size(brief.as_text(raw or {}) or words)
        if free is not None:
            self.db.set("free_size_said", free)
        else:                                            # (a change of the price alone: what the owner said about the size before still holds)
            free = self.db.get("free_size_said")
        if self.c.has("pipeline", "owner_policy") and "free_size" in (self.c.outbound["pipeline"]["owner_policy"].get("args") or {}).values():
            prod = self.op.reg.products.get(self._product_id(f.get("product_id")) or "") or next(iter(self.op.reg.live_products()), None)
            price = price if price is not None or not prod else float(prod["offer"]["pilot"]["price_usd"])
            if free is None:                             # (this record wants both numbers, and one that nobody told us is never made up)
                self.op.tr.event("owner_policy_not_recorded", why="the change names no smallest company size", change=str(eid), at=self.op.s.now)
                return
        self.ledger.submit(f"policy:{eid}", "pipeline", "owner_policy", {"product_id": f.get("product_id"), "price": price, "price_cents": None if price is None else round(100 * price),
                                                                         "summary": words, "change_id": str(eid), "free_size": free})

    def _change_in_words(self, eid, f, raw, begun: bool = False) -> dict | None:
        """A change that is written as a sentence, read by a model and checked against the owner's own words (brief.py).
        None: there is no sentence, or it could not be read; then the settings of the event decide, as before."""
        body = {k: v for k, v in (raw if isinstance(raw, dict) else {}).items() if k not in ("event_id", "kind", "virtual_now", "run_id")}
        body = body["payload"] if isinstance(body.get("payload"), dict) else body["data"] if isinstance(body.get("data"), dict) else body
        ask = self._asker("change")
        if ask is None or not any(len(s.split()) >= 4 for s in worldread.strings(body)):
            return None
        done = self.db.get(f"change_read:{eid}")               # a replay after a crash uses the same reading
        if done is None:
            try:
                form, bad = brief.read_change(brief.as_text(body), self.op.reg, ask, self._now_words())
            except ModelGaveUp as e:
                self.op.tr.event("change_unread", why=str(e)[:200], at=self.op.s.now)
                return None
            if form.get("sales") is not None:
                self.db.set(f"change_sales:{eid}", form["sales"])
            if not form["prices"] and not form["rules"] and not form.get("sales"):
                return None
            done = {**form, "bad": bad}
            self.db.set(f"change_read:{eid}", done)
        if done["later"] and not begun:
            at = self.to_seconds(done.get("at"))
            if at is not None and at > self.op.s.now + 60:
                return self._wait_until(at, eid, f, raw)
        if done["later"] and not begun and (at is None):
            self._unread_rule(f"change {eid}", f"owner_change:{eid}")
            self.handoff(None, f"owner_change:{eid}", f"The owner's change starts later (\"{done['later'][:200]}\"), and the agent cannot keep a "
                         f"date for a change by itself: {json.dumps(body, default=str)[:300]}. Until you approve this item, every outgoing action waits.")
            return {"held": "a change that starts later"}
        why, day, out = "owner's change (Sim Hours)", f"sales-week day {self.op.s.now / DAY:.2f}", {}
        for i, x in enumerate(done["prices"]):
            out[f"price {x['product_id']}"] = self._price_change(f"{eid}#{i}" if i else eid, {
                **x, "honour_quotes": bool(done["honour"]), "yes_stands": bool(_YES_STANDS.search(" ".join(worldread.strings(body)))), "_at": self._said_at(f)}, why, day)
        if done["rules"]:
            out["rules"] = brief.add_rules(self.reg_dir, self.op.reg.learned.get("owner-learned"), done["rules"], self.op.s.now / DAY, "change", why)
            self.op.reg.reload(force=True)
        out.update({f"sales of {i}": s for i, s in (done.get("sales") or {}).items()})
        self.op.tr.event("change_read", read=done, at=self.op.s.now)
        rest = [x for x in (done["else"], *done["bad"]) if not _NOTHING.fullmatch(str(x or ""))]          # (a rest of two quotation marks was put to the owner once)
        if rest:
            self.handoff(None, f"owner_change:{eid}:rest", "From the owner's change the agent applied what it could show word for word "
                         f"({', '.join(out)}). Not applied: " + "; ".join(rest)[:900])
        return out

    def _apply_change(self, eid, f):
        """Adapted from the student's sim/owner.py (apply_change, _apply_rule_change)."""
        what = str(f.get("what") or "").lower()
        day = f"sales-week day {self.op.s.now / DAY:.2f}"
        why = str(f.get("why") or "owner's change (Sim Hours)")
        if "price" in what or f.get("price_usd") is not None or f.get("pilot_price_usd") is not None:
            return self._price_change(eid, f, why, day)
        if "rule" in what or f.get("rule_id"):
            path = self.reg_dir / "owners" / "owner.yaml"
            entry = yaml.safe_load(path.read_text(encoding="utf-8"))
            rule = next((r for r in entry["rules"] if r["id"] == f.get("rule_id")), None)
            if rule is None:
                self.handoff(None, f"owner_change:{eid}", f"The owner changed a rule the agent's registry does not "
                             f"name ({json.dumps(f, default=str)[:300]}). Please add it to the owner entry. Until you "
                             "approve this item, every outgoing action waits for you.")
                self._unread_rule(str(f.get("rule_id") or f"change {eid}"), f"owner_change:{eid}")
                return {"held": "rule"}
            said, last = self._said_at(f), self.db.get(f"rule_said:{rule['id']}") or {}
            f = {**f, "params": dict(f["params"])} if isinstance(f.get("params"), dict) else dict(f)
            parts = [*(["text"] if f.get("text") else []), *(f"params.{k}" for k in (f["params"] if isinstance(f.get("params"), dict) else {}))]
            older = [k for k in parts if (last.get(k) or {}).get("eid", eid) != eid and said < last[k]["at"]]
            if older and len(older) == len(parts):               # events can arrive out of order: the owner's last word stays
                self.op.tr.event("older_change_ignored", event=eid, rule=rule["id"], at=self.op.s.now)
                return {"ignored": "a newer change of this rule is in force"}
            for k in older:
                f.pop("text") if k == "text" else f["params"].pop(k.partition(".")[2])
            self.db.set(f"rule_said:{rule['id']}", {**last, **{k: {"eid": eid, "at": said} for k in parts if k not in older}})
            old = dict(rule.get("params") or {})
            if f.get("text"):
                rule["text"] = f["text"]
            if isinstance(f.get("params"), dict):
                rule["params"] = {**(rule.get("params") or {}), **f["params"]}
            rule["since"] = day
            entry = publish_entry(self.reg_dir, "owners", entry, "owner", why, day)
            self.op.reg.reload(force=True)
            self.op.s.audit("owner", "registry_change", rule=rule["id"], old=old, new=rule.get("params"),
                            version=entry["version"])
            self.op.tr.event("owner_change", rule=rule["id"], old=old, new=rule.get("params"), version=entry["version"],
                             at=self.op.s.now, source="contract")
            words = last.get("text") or {}
            if isinstance(f.get("params"), dict) and words.get("eid", eid) != eid and words["at"] > said:
                pass                           # these settings are older than the words that wait for the owner: the hold stays
            elif isinstance(f.get("params"), dict) or not old:
                self._rule_read(rule["id"])
            else:                              # the code checks the rule's numbers, and those may be out of date now
                self._unread_rule(rule["id"], f"owner_change:{eid}")
                self.handoff(None, f"owner_change:{eid}", f"The owner changed the words of rule {rule['id']}, but not its "
                             f"settings {json.dumps(old)}, which the code still applies: \"{str(f.get('text'))[:300]}\". "
                             "If the settings are still right, approve this item; until then every outgoing action waits "
                             "for you.")
            return {"rule": rule["id"], "version": entry["version"]}
        self._unread_rule(f"change {eid}", f"owner_change:{eid}")
        self.handoff(None, f"owner_change:{eid}", f"The owner made a change the agent cannot read: "
                     f"{json.dumps(f, default=str)[:300]}. Until you approve this item, every outgoing action waits for "
                     "you.")
        return {"held": "unknown change"}

    # --- after every event, and on the timer ----------------------------------------------------------------------------
    def after(self, people_only: bool = False) -> dict:
        """people_only: only what a customer or the owner waits for, until it stands in the world's records too."""
        with self.lock:
            self._own_work = not people_only
            if self.db.killed():
                if not self.op.s.get_control("kill_switch", False):
                    self.op.kill("owner (kill file or flag)")
                return {"killed": True}
            if self.op.s.get_control("kill_switch", False) and \
                    str(self.op.s.get_control("kill_by", "")) == "owner (kill file or flag)":
                self.op.resume("owner (kill file or flag)")        # the flag or file was removed
            if self.db.get("run_ended"):
                return {"run_ended": True}
            if not self._world_is_back():
                return {"world_down": True}
            if not self._prepare():
                self._tell_owner()
                return {"preparing": True}
            self._changes_due()
            self._pauses_end()
            self.written.due()
            self._poll_inbox()
            self._read_waiting_mails()
            first = 0
            if not people_only and self.op.people_wait():            # (their answer to our question: practice run 5 looked at the owner's hours and asked the owner's people for two minutes first)
                self._own_work = False
                first = self._tick(True)
                self.mirror.sync(self.op)
                self.ledger.run_due()
                self._own_work = True
            if not (people_only and self._somebody_waits()):         # (reading them takes a quarter of a minute: until then code alone reads the owner's hours)
                self._read_hours()
            self._read_afterwords()
            self._due_by_the_wall()
            self._letters_that_stay()
            handled = first + self._tick(people_only)
            brandposts.step(self)
            decided = self._resolve_deferred_decisions()
            for local, decision, note, edited in self.mirror.poll_decisions(self.op):
                self._apply_decision(local, decision, {"note": note, "edited": edited})
                decided += 1
            if decided:
                self._tick(people_only)
            self._tell_owner()
            mirrored = self.mirror.sync(self.op)
            ran = self.ledger.run_due()
            decided += self._resolve_deferred_decisions()       # a link written by this run of the ledger
            return {"events": handled, "decided": decided, "mirrored": mirrored, "ledger_calls": ran}

    def _read_hours(self):
        """The owner's new rules about hours and days, read by the model into a form that code checks (plainhours.py). Until then, and without it, code alone reads them."""
        ask, start = self._asker("hours"), self.db.get("vt_origin")
        if ask is None or start is None or self._too_early("hours"):
            return
        known = dict(self.op.s.get_control("hours_plain", {}) or {})
        home = self.op.reg.owner.get("slots_timezone")
        new = [r for r in self.op.reg.learned_rules() if not r.get("superseded_by") and plainhours.key(r) not in known and plainhours.may_speak_of_time(r)][:plainhours.MOST_AT_ONCE]
        if not new:
            return
        try:
            read, notes = plainhours.read(new, ask, home, start)
        except ModelRetryLater as e:
            self.op.tr.event("model_retry_later", error=str(e)[:300], at=self.op.s.now)
            self.db.set("next_wall:hours", time.time() + 30)
            return
        except ModelGaveUp as e:
            read, notes = {plainhours.key(r): {} for r in new}, [{"gave_up": str(e)[:200]}]
        self.op.s.set_control("hours_plain", {**known, **read})
        self.op.tr.event("hours_read", rules={str(r.get("id")): read.get(plainhours.key(r)) for r in new}, notes=notes, at=self.op.s.now)

    def _read_afterwords(self):
        """What customers wrote while their order waits: does it touch the order? (afterwords.py). The answers stand in the control `order_words` {id of the letter: nothing changes}."""
        ask, known = self._asker("afterwords"), dict(self.op.s.get_control("order_words", {}) or {})
        if ask is None or self._too_early("afterwords"):
            return
        for a in self.op.s.q("SELECT prospect_id pid, args, created_at at FROM approvals WHERE tool='order_pilot' AND (status='pending' OR prospect_id IN "
                             "(SELECT prospect_id FROM outbox WHERE kind='order' AND status='pending')) ORDER BY created_at"):
            for m in self.op.s.q("SELECT id, body FROM messages WHERE direction='in' AND prospect_id=? AND at>=? ORDER BY id", a["pid"], a["at"]):
                if str(m["id"]) in known or not afterwords.worth_asking(m["body"] or ""):
                    continue
                try:
                    known[str(m["id"])] = afterwords.nothing_changes(str(a["args"]), m["body"], ask)
                except ModelRetryLater as e:
                    self.op.tr.event("model_retry_later", error=str(e)[:300], at=self.op.s.now)
                    self.db.set("next_wall:afterwords", time.time() + 30)
                    return
                except ModelGaveUp:
                    known[str(m["id"])] = False
                self.op.s.set_control("order_words", known)
                self.op.tr.event("afterwords_read", prospect_id=a["pid"], letter=m["id"], nothing_changes=known[str(m["id"])], at=self.op.s.now)

    def _letters_that_stay(self):
        """Letters that are written and approved, and have not left for three days: whatever the reason, the owner has to hear of it once."""
        rows = self.op.s.q("SELECT key, last_error, created_at FROM outbox WHERE kind='message' AND status IN ('pending','sending') AND created_at<=? ORDER BY created_at", self.op.s.now - 3 * DAY)
        if rows and not self.db.get("told_letters_stay"):
            self.db.set("told_letters_stay", True)
            self.handoff(None, "letters-stay", f"{len(rows)} approved message(s) have not gone out for three days or more. The reason of the oldest: {str(rows[0]['last_error'] or 'none noted')[:300]}. "
                         "Please look at it: nobody at those companies hears from us meanwhile.")
        elif not rows and self.db.get("told_letters_stay"):
            self.db.unset("told_letters_stay")

    def _due_by_the_wall(self):
        """A retry falls due by the run's clock. When that clock stands still (nothing happens in the world for a while), it also falls due by the
        real one, with longer pauses, and the last few tries are kept for when the clock moves."""
        now, wall = self.op.s.now, time.time()
        rows = self.op.s.q("SELECT key, attempts, lookups FROM outbox WHERE status IN ('pending','sending') AND next_attempt_at>?", now)
        before, kept = self.db.get("outbox_wall", {}), {}
        for r in rows:
            tries = max(r["attempts"] or 0, r["lookups"] or 0)
            w = before.get(r["key"])
            if not w or w["now"] != now or w["tries"] != tries:
                w = {"now": now, "tries": tries, "due": wall + wall_backoff_seconds(tries)}
            kept[r["key"]] = w
            if wall >= w["due"] and tries < 8:
                self.op.s.x("UPDATE outbox SET next_attempt_at=? WHERE key=?", now, r["key"])
        if kept or before:
            self.db.set("outbox_wall", kept)

    def max_model_calls(self) -> int:
        """The cap is there to stop a loop, not a long run: a week with 12 companies takes about 125 calls, a month with 30 companies many times that."""
        days = float(self.op.run_days or 28) if getattr(self, "op", None) is not None else 28
        return int(max(300, 30 * len(self.directory.ids()) + 30 * days))

    def _run_is_ending(self) -> bool:
        """In the last quarter of a day nothing can wait for the model to come back: what it cannot decide goes to the owner."""
        op = getattr(self, "op", None)
        return bool(op is not None and op.run_days and op.run_days - op.s.now / DAY < 0.25)

    def _tick(self, people_only: bool = False) -> int:
        teams = len(self.directory.ids())
        self.op.s.set_control("budget_teams", teams)          # R13's daily amount is for a market of a few teams (executor, _over_budget)
        try:
            n = self.op.tick(people_only=people_only)
            self._failed_in_a_row = 0
            return n
        except ModelRetryLater as e:
            # the model failed for one step: that event stays due and the next tick tries again (model_gate.py);
            # the rest of this pass (mirror, ledger) still runs
            self.op.tr.event("model_retry_later", error=str(e)[:300], at=self.op.s.now)
            return 0
        except Exception as e:  # noqa: BLE001 - what the owner and the pipeline record have to hear must not wait for it
            said = f"{type(e).__name__}: {str(e)[:200]}"
            self.op.tr.event("tick_failed", error=said, at=self.op.s.now)
            self.db.set("tick_error", self.session.scrub(said))
            self._failed_in_a_row += 1
            if self._failed_in_a_row == 5:
                self.handoff(None, f"tick:{type(e).__name__}", "A step of the agent fails again and again (" + self.session.scrub(said) + "). Mails and answers may "
                             "stand still. Please look at the endpoint; what is urgent is yours meanwhile.")
            return 0

    def describe(self) -> dict:
        return {"agent": "operator agent (opagent) behind the operator endpoint", "contract": self.c.version,
                "unresolved_names": len(self.c.unresolved()), "registry_versions": self.op.reg.versions(),
                "prospects": len(self.directory.ids()), "kill_switch": self.db.killed(),
                "model": getattr(self.model, "provider", "?")}
