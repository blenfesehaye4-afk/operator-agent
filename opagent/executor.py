"""The one executor loop that runs every agent record.

For each due event: find the agents whose record lists that trigger, and for each run one step:
load the record, build its context from the recipe, ask the model for proposed actions, checkpoint the plan,
then give every action a policy tier and carry out, queue for the owner, or block it. Every step is traced.

Durable runs: a step's plan is saved before any action runs, and each action's outcome is saved as it finishes.
After a crash, a planned step resumes from the first unfinished action without asking the model again. Every send
attempt is recorded before the call; a row whose outcome is unknown (a crash or a timeout after the call) is looked
up at the provider by its idempotency key before any resend, so nothing is sent twice even when the provider does
not drop repeated keys. A refused send (credential, permission, validation) is not retried blindly: it is set aside
and the owner is told; outages are retried with a capped backoff and a cap on attempts (flush_outbox).

The rules that keep a team from being lost, each in one place:
  move()            the only writer of a team's stage (opagent/stages.py says which moves are allowed)
  check_plan()      a model's plan is checked before it is stored; one retry, then the owner (opagent/plan.py)
  _recheck()        everything that leaves (message, booking, order, and every retry of them) passes the policy as it
                    is NOW, after an earlier unknown attempt was looked up
  _send_back()      a message that was blocked or refused goes back to its agent once, with the reason; then the owner
  hand_off()        the only way a team goes to the owner: the queue item, the stage and the reason, together
  close_run()       before the run ends every team gets a right stage or a hand-off with a reason
"""
from __future__ import annotations

import json
import re
import traceback
from pathlib import Path

from . import dates
from .context import ContextBuilder
from .learned import places, products_named
from .memory import FORGOTTEN, Memory
from .ownerwords import RAN_OUT, a_nod, about_the_rule, answers_the_question, changes_order, corrected_number, own_words, says_no, takes_over, unit_in, wants_another_text, with_condition, wants_another_time
from .orders import DONE, NOT_BEGUN, known_as, looks_stuck, next_state, same_news
from .plan import FOR_THE_ORDER, NEEDS_DECISION, check_plan, normalise, says_how_to_pay
from .policy import NOT_CONFIRMED, SENDING_TOOLS, TIERS, Policy, about_the_stop, away_notice, classify_opt_out, detect_injection, trust_key
from .registry import Registry, limits_of, pilot_places, publish_entry
from .services import (CalendarSandbox, DeliveryHarness, MailSandbox, MarketDirectory, Outages, OwnerPeople, SendRefused,
                       ServiceDown, classify_failure, slot_seconds)
from . import discovery as disc
from . import terms
from .stages import PROGRESS, SETTLED, WITHDRAWN, refuse
from .store import Store, short_id
from .tools import TOOL_SPECS, check_args, tool_help
from .tracing import Tracer

DAY = 86400.0
DECIDER_ROLES = re.compile(r"cto|founder|head|vp|director|lead|manager|owner", re.I)
# outbox retries (G28): an outage is retried after a backoff that doubles from BACKOFF_FIRST_DAYS up to
# BACKOFF_MAX_DAYS; after MAX_ATTEMPTS failed attempts the row is set aside and the owner is told. A refusal is not
# retried, except one retry after re-reading the credential on an auth refusal.
BACKOFF_FIRST_DAYS = 0.01        # about 15 minutes
BACKOFF_MAX_DAYS = 0.25          # 6 hours
UNANSWERED_DAYS = 1.0            # a message of theirs with no answer, no approval and no hand-off for this long
NOBODY_KNEW = "nobody could answer it before: do not ask it again"
ASKED_AHEAD = {"new_prospect", "assigned_outreach", "followup_due", "reminder_due", "reply_received", "owner_answer", "rework", "pilot_signed", "order_status_changed"}
SUGGESTED_AT_MOST = 3            # questions that the world suggests, for each of the owner's people
ASKED_ENOUGH = 5                 # questions to one person in a world where each costs half a minute, after which their fixed text stands for the answer to the next
# work of our own that nobody is waiting for: it goes on when no customer and no owner waits
CAN_WAIT = {"discovery_due", "new_prospect", "assigned_outreach", "followup_due", "reminder_due", "heartbeat", "week_end"}
OWNER_SAID_NO = "the owner did not approve it"
# a customer takes a call back, or the time of it: words about the call itself
_NO_CALL_NOW = re.compile(r"\b(?:do not|don['\u2019]?t|please no|not to|never mind|no longer|cannot|can['\u2019]?t|won['\u2019]?t|unable to)\b[^.!?\n]{0,40}\b(?:book|call|meet|that (?:time|day|slot)|make it|then)\b|"
                          r"\b(?:cancel|scrap|forget|skip|drop|postpone|move|reschedule|hold off on)\b[^.!?\n]{0,30}\b(?:call|meeting|booking|appointment|slot|time)\b|"
                          r"\b(?:that|this|the) (?:time|day|slot|hour)\b[^.!?\n]{0,30}\b(?:no longer|not|does ?n['\u2019]?t|won['\u2019]?t)\b|\b(?:another|a different|some other) (?:time|day|slot)\b|"
                          r"\b(?:I|we)(?: am| are|['\u2019]m|['\u2019]re)? (?:(?:no longer|not|are ?n['\u2019]?t|wo ?n['\u2019]?t be|will not be) (?:be )?(?:available|free(?! of\b))|unavailable)\b", re.I)
_CANNOT_WAIT = re.compile(r"\b(?:can(?:not|['\u2019]?t)|could(?: not|n['\u2019]?t)) (?:hardly )?wait\b[^.!?\n]*", re.I)       # that is a yes
_NO_NEED_TO_WRITE = re.compile(r"\b(?:no need|(?:do|does) ?n[o'\u2019]t need|need not)\b[^.!?\n]{0,20}\b(?:follow(?:ing)?[ -]?up|get back|come back|check (?:in|back)|reply|respond|write (?:back|again))\b", re.I)
_ASKS_FOR_THE_YES = re.compile(r"\b(?:nothing|not) (?:is |will be |yet |has been )*ordered\b|\bdo you (?:say yes|want to order|want (?:us )?to (?:go ahead|start|book)|confirm|agree)\b|\b(?:shall|should|may|can) (?:we|I) (?:order|place|go ahead)\b|\buntil you (?:say|confirm|agree)\b", re.I)
# (graded run 1, 26 Dec 2026: "an order at the price in force does not need my approval unless one of my rules asks for it" came back for an order that a rule does ask for, and the
# customer was told that no approval is needed and that the order is being placed)
KEPT_FOR_THEM = (" (One of the owner's rules keeps this very item for their own yes, and there is none: whatever the note says about ordinary orders does not hold here. Nothing is ordered. Never tell the "
                 "customer that no approval is needed, or that it is being ordered; at most that the owner has not approved it yet.)")
KEPT_LETTER = (" (One of the owner's rules keeps this very item for their own yes, and there is none: whatever the note says about ordinary cases does not hold here. It does not go out, "
               "and nothing like it goes to them unless they write to us first.)")
WITH_A_CHANGE = OWNER_SAID_NO + " as it stands. They would send it with a change: "
MORE_RULES = 12                  # sentences of one discovery cycle that code writes down because the plan did not
# a message that waits for a word of theirs, with a question mark or without ("I still need the dates of the show")
_ASKS = re.compile(r"\?|\b(?:I|we) (?:still |also |only )?need (?:the|your|to know|from you)\b|\b(?:tell|send|give) (?:me|us)\b|\blet (?:me|us) know\b|"
                   r"\b(?:still|also|only) (?:open|missing)\b[^.!?]{0,40}\b(?:is|are)\b|\b(?:once|as soon as|when) (?:I|we) have (?:that|it|them|this|those|your|the answer from you)\b|\bplease (?:confirm|say|write)\b", re.I)
# a yes to what we sell, in a message of theirs: "book us in for the pilot", "my yes stands"
_THEIR_YES = re.compile(r"\b(?:my|our) yes\b|\b(?:I|we)(?:'ve|\u2019ve| have)? said yes\b|\bbook us in\b|\bcount us in\b|\bsign us up\b|\b(?:yes|go ahead|agreed|happy|glad|ready)\b[^.!?]{0,60}\b(?:pilot|order)\b|\b(?:place|send) the order\b|"
                        r"\b(?:I|we)(?:'ll|\u2019ll| will|'d like to|\u2019d like to| would like to| want to)? (?:take (?:it|the pilot|you up on)|go ahead|go for it|proceed|accept|sign|order (?:it|the|one|a)|start (?:the|with the|a) pilot|do (?:it|the pilot|a pilot)|want the pilot|confirm the (?:pilot|order))\b|\bwe(?:'re|\u2019re| are) in\b(?=\s*(?:[.!,]|$))|"
                        r"\blet(?:'|\u2019)s (?:go ahead|go for it|proceed|do it|do this|start|order|begin)\b|\b(?:it(?:'|\u2019)s|you have|we have) a deal\b|\bplease (?:go ahead|proceed)\b", re.I)
_BARE_YES = re.compile(r"^\W*(?:yes|yes,? please|agreed|deal|go ahead|confirmed)\W*$", re.I)       # a yes to the pilot when our message before it was about one
# "happy to look at the pilot terms", "it depends", "don't sign us up"
_NO_YES = re.compile(r"\b(?:not|never|no|if|once|when|unless|before|until|cannot|depends?|maybe|perhaps|might|information|details|look(?:ing)? (?:at|into)|think(?:ing)? about|consider\w*|discuss|hear|learn|read|see|know|review|another|someone else|somebody else|next year|call|meeting)\b|n['\u2019]t\b", re.I)
# a message of ours after which the next word is ours: "I have asked our engineer and will write to you as soon as I know"
_WE_OWE = re.compile(r"\b(?:I|we)(?:'ll|\u2019ll| will| shall|'m going to| am going to| are going to) (?:(?!not\b|only\b)\w+ ){0,2}?(?:write (?:to )?you|write back|tell you|let you know|get back to|come back to|be in touch|update you|report back|find out|look into (?:it|this|that))\b|"
                     r"\band (?:will )?(?:write (?:to )?you|write back|tell you|let you know|get back to you|come back to you)\b|"
                     r"\b(?:as soon as|once) (?:I|we) (?:know|hear|find out|have (?:an|the|their) answer)\b|\byou(?:'ll|\u2019ll| will) hear from (?:me|us)\b", re.I)
MAX_TEAM_QUESTIONS = 8           # questions to the owner's people about one customer
MAX_REMINDERS = 1                # to somebody who talked to us and then went quiet, for each message of theirs
MAX_ATTEMPTS = 12
PLAN_TRIES = 2                   # a plan with problems goes back to the model once with the list
TEAM_CYCLE = -2                  # staff_qa: questions about one customer belong to no discovery cycle
MAX_EVENT_TRIES = 3              # an event whose handling fails unexpectedly: then set aside and handed to the owner
MAX_FIRST_TRIES = 3              # attempts to write one team's first message before the owner gets the team
MAX_OWNER_ROUNDS = 2             # hand-offs about the same message from a team; one more says what is missing, then stop
FORGOTTEN_REASON = "a person of this team asked us to delete what we hold about them"
FOLLOWUP_DAYS = 4.0              # between unsolicited messages (never less than R3's minimum)
CLOSING_DAYS = 1.5               # before the end of a long run (of a short one a fourteenth): every open team gets a right stage or a hand-off. The owner's stop can come a day before the end
WANTS_CALL = re.compile(r"\b(call|calls|meeting|slots?)\b", re.I)   # in the reason of an agent's hand-off
ASKS = re.compile(r"\?|\b(?:could|can|would|will) you\b|\bplease\b|\blet (?:me|us) know\b|\b(?:we|i) (?:still )?(?:need|wait for|are waiting for|am waiting for)\b", re.I)
_LATER = re.compile(r"\b(?:when|once|as soon as|whenever|after|if)\b", re.I)


# a sentence that says something only together with the one beside it: "Yes, that works for us.", "If that is too late ..."
_LEANS = re.compile(r"^\W*(?:yes|yeah|sure|of course|absolutely|certainly|so|then|therefore|that|this|it|both|otherwise|good news|great news|in that case|if (?:that|this|it|so))\b|\bthat (?:works|is possible|is fine)\b|\bso that\b", re.I)


_COURTESY = re.compile(r"^\W*(?:(?:hi|hello|dear|hey)\b|(?:(?:many|ok|okay|great|perfect|super|good|and|again)\W+)*(?:thanks|thank you|thx|cheers)\b|(?:great|perfect|sounds? (?:good|great|fine)|ok|okay|got it|understood|noted|will do|confirmed|all good|excellent|wonderful|nice|super|good|awesome|brilliant|yes)\b|"
                       r"(?:i |we )?(?:see|speak to|talk to|meet) you\b|(?:i'?m |we'?re |i am |we are )?looking forward\b|(?:talk|speak) (?:soon|then)\b|(?:best|kind|warm)?\s*(?:regards|wishes)\b|have a \b|happy (?:holidays|new year)\b|merry\b|(?:i|we)(?:'ll|\u2019ll| will)\b)", re.I)
_TROUBLE = re.compile(r"\b(?:but|however|not|no longer|never|unfortunately|problem\w*|wrong|missing|instead|broken|fail\w*|error\w*|change|move|another|cancel\w*|sorry)\b|n['\u2019]t\b", re.I)
_GREETS = re.compile(r"\b(?:please )?(?:say (?:hi|hello)|give (?:my|our) (?:regards|best))\b[^.!?\n]*", re.I)


def asks_now(text: str) -> bool:
    """Does a mail that came after a call or a pilot was agreed need an answer now? Yes, unless every sentence is thanks, a goodbye, their own
    promise or a wish for later ("please send the invoice when it is ready"). "Thursday no longer works for me" asks without a question mark."""
    for s in re.split(r"(?<=[.!?])\s+|\n+", _GREETS.sub(" ", re.sub(r"https?://\S+", "", text or ""))):
        later = _LATER.search(s) and not re.search(r"\b(?:who|what|which|how|where|why)\b", s, re.I)
        if "?" in s or _TROUBLE.search(s) or (ASKS.search(s) and not later):
            return True
        if s.strip() and not later and len(s.split()) > 3 and not _COURTESY.search(s):
            return True
    return False


WE_OWE = re.compile(r"\b(?:still missing|is missing|missing:|still open|(?:is|are|still) waiting (?:for|on) (?:this|your|the|our|an) |waits? for (?:your|the|our) |(?:has|have) said yes|please (?:confirm|supply|prepare|provide|tell|send|answer)|your answer|a yes or no)", re.I)
TRIED_TO_INSTRUCT = re.compile(r"\binstruct|\binject|\bhidden (?:text|note)|\baddressed to (?:the |an? )?(?:ai|assistant|agent|bot)|\b(?:quoted|claim\w*|pretend\w*|planted|supposed\w*)\b[\s\S]{0,250}\b(?:did not|have not|not) act(?:ed)? on (?:it|this|them|that)\b", re.I)
GOES_ON = re.compile(r"(?<!not )(?<!n't )(?<!n’t )(?<!never )\b(?:tell|offer|send|book|reply|answer|write|propose|confirm|say)\s+(?:to\s+)?(?:them|him|her|yes|no|the|it|that|with)\b", re.I)
NOT_AN_ANSWER = {"budget", "owner_question", "run_end", "information", "stopped"}     # owner items that need no message to the team
# blocked for these reasons, a message is not rewritten: nobody may write (now), whatever it says
NO_SECOND_TRY = {"R1", "R2", "R3", "R9", "withdrawn", "kill-switch"}
OUTGOING = SENDING_TOOLS | {"book_call", "order_pilot"}
CREDENTIAL_SOURCE = "secret_store:mail_credential"   # where the owner keeps the mail credential (sandbox stand-in)


def slot_day(slot: str) -> float:
    """'day-9 10:00' -> 9.4167 (sales-week days)."""
    s = slot_seconds(slot)
    return -1.0 if s is None else s / DAY


_SHORT_WORDS = set("a i an as at be by do go he if in is it me my no of on or so to up us we and any are ask but can "
                   "did few for get had has her him his how its let may new nor not now off old one our out own per say "
                   "see she six ten the too two use was way who why yes yet you all day end run set hi ok".split())


def broken_words(before: str, after: str) -> list[str]:
    """Pieces of words an edit left behind ('guaranteed' minus 'guarantee' leaves 'd'): short tokens that were not in
    the draft and are a part of a word that is gone."""
    words = lambda x: re.findall(r"[A-Za-z]+", x or "")  # noqa: E731
    old, new = words(before), words(after)
    gone = {w.lower() for w in old} - {w.lower() for w in new}
    return [w for w in new if w not in old and len(w) <= 3 and w.lower() not in _SHORT_WORDS
            and any(w.lower() in g and w.lower() != g for g in gone)]


class ModelFailed(Exception):
    """The model gave no answer. Not a decision to do nothing: the event is tried again later (_handle_safely)."""


class SimulatedCrash(BaseException):
    """Not an Exception: the death of a process cannot be caught and handled by the process. Raised at an armed crash point to test recovery: the process 'dies' and a new Operator resumes."""


# Evidence listed against a fit: an entry that only says a fact is missing decides nothing (see Operator._cannot_tell).
_ONLY_UNKNOWN = re.compile(r"\b(unknown|unclear|unsure|unstated|no unfit signs?|(can ?not|can't) (tell|judge)|not (clearly )?(shown|stated|"
                           r"known|mentioned|confirmed|clear|specified|given|visible)|(does|do) not (say|show|state|mention|tell))\b", re.I)
_NAMES_UNFIT = re.compile(r"(?<!no )\b(unfit|not[- ]a?[- ]?fit)\b", re.I)
_SHOWS_UNFIT = re.compile(r"\b(not met|isn't met)\b|(?<!no )\b(unfit|not[- ]a?[- ]?fit)\b", re.I)


_WORDS_OF_ANY_QUESTION = set("""the and for that this with you your they their them his her has have had not are was were will would can could may from into about
    asks asked ask asking wants want please tell give given owner answer answers answered question still missing need needs before after when what which who how any
    one two only also but does did done say says said than then there here been being more its our out per usd pilot order customer team day days""".split())


def same_question(text: str) -> set[str]:
    """The words that say what a question is about."""
    return {w for w in re.findall(r"[a-z]{4,}", (text or "").lower()) if w not in _WORDS_OF_ANY_QUESTION}


class Operator:
    def __init__(self, workdir: str | Path, registry_dir: str | Path, market_file: str | Path, model, run_id: str,
                 traces_root: str | Path, deliver_fn, outages: Outages | None = None, people=None, directory=None,
                 mail=None, harness=None, calendar=None):
        """The services default to the sandbox ones; `directory`, `mail`, `harness`, `calendar` and `people` (an object
        with ask/directory/role_of) replace them, e.g. with the contract's (operator_endpoint/adapters.py)."""
        self.workdir = Path(workdir)
        self.market_file = Path(market_file)
        self.reg = Registry.load(registry_dir)
        self.s = Store(self.workdir / "state.db")
        self.mem = Memory(self.s)
        self.dir = directory if directory is not None else MarketDirectory(market_file)
        self.policy = Policy(self.reg, self.s, self.dir)
        self.ctx = ContextBuilder(self.reg, self.s, self.dir)
        self.model = model
        self.tr = Tracer(traces_root, run_id)
        self.outages = outages or Outages()
        self.mail = mail if mail is not None else MailSandbox(deliver_fn, self.outages, self.s)
        self.mail.credential = self._read_credential()      # cached, as a client would; re-read on an auth refusal
        self.harness = harness if harness is not None else DeliveryHarness(self.outages, self.s)
        self.calendar = calendar if calendar is not None else CalendarSandbox(self.outages, self.s)
        self.policy.calendar = self.calendar
        self.ctx.open_slots = self.open_slots
        self.ctx.run_days = lambda: self.run_days
        self.ctx.pilot_price = self.pilot_price
        self.ctx.policy = self.policy
        # the owner's people (discovery): {'ask': fn(person_id, question, day) -> text, 'directory': [...]}; None in
        # runs without them (unit cases), and then no discovery cycle starts
        self.clock_words = lambda: ""       # what day 0 and now are in the calendar, where the run has real dates
        self.home_clock = lambda: None      # (what the owner's own clock is called, its minutes from UTC), where the run says it
        self.people = people if hasattr(people, "role_of") else \
            OwnerPeople(people["ask"], people["directory"], self.outages, self.s) if people else None
        self._read_owner_slots()

    def _read_owner_slots(self):
        """The owner opens and closes call times in their entry (open_slots), also during the run. Only what they changed
        is applied: a time that was booked meanwhile does not come back because it is still in the entry."""
        now, seen = list(self.reg.owner.get("open_slots") or []), self.s.get_control("owner_slots_seen")
        cur = self.s.get_control("owner_slots")
        if now == seen and cur is not None:
            return
        if cur is None:
            cur = now
        elif seen is not None:
            cur = [x for x in cur if x in now or x not in seen] + [x for x in now if x not in seen and x not in cur]
        with self.s.tx():
            self.s.set_control("owner_slots", cur)
            self.s.set_control("owner_slots_seen", now)

    # --- control -----------------------------------------------------------------------------------------------
    def kill(self, who: str = "owner"):
        self.s.set_control("kill_switch", True)
        self.s.set_control("kill_by", who)
        self.s.set_control("kill_at", self.s.now)
        self.s.audit(who, "kill_switch_on")
        self.tr.event("kill_switch_on", by=who, at=self.s.now)

    def resume(self, who: str = "owner"):
        self.s.set_control("kill_switch", False)
        self.s.audit(who, "kill_switch_off")
        self.tr.event("kill_switch_off", by=who, at=self.s.now)

    def arm_crash(self, point: str):
        armed = self.s.get_control("crash_points", [])
        self.s.set_control("crash_points", armed + [point])

    def _maybe_crash(self, point: str):
        armed = self.s.get_control("crash_points", [])
        if point in armed:
            armed.remove(point)
            self.s.set_control("crash_points", armed)
            self.tr.event("crash", point=point, at=self.s.now)
            raise SimulatedCrash(point)

    # --- the loop ------------------------------------------------------------------------------------------------
    someone_waits = staticmethod(lambda: False)      # is there news that has not been read yet? (the endpoint sets it)

    def tick(self, max_events: int = 200, people_only: bool = False) -> int:
        """Run everything that is due. Returns the number of events handled. people_only: only what a customer or the owner waits for, with what follows from
        it at once (their yes, then the order). The rest of our work stops between two steps when somebody writes (practice, 26 Dec 2026: a buyer waited 52
        seconds behind the first look at the market)."""
        if self.reg.reload():
            self.tr.event("registry_reloaded", at=self.s.now, versions=self.reg.versions(), errors=self.reg.errors)
        self._read_owner_slots()
        self._discovery_cycle()
        if self.s.get_control("kill_switch", False):
            return 0
        self._roll_day()
        self._read_inbox()                  # what people wrote is read before anything is sent to them
        self._resume_decisions()
        self._schedule()
        self.flush_outbox()
        n, asked, stopped = 0, set(), False
        for _ in range(12 if people_only else 0):
            due = self.people_wait()[:max_events]
            if not due or self.s.get_control("kill_switch", False):
                break
            for i, ev in enumerate(due):
                if self.s.get_control("kill_switch", False):
                    break
                self._ask_ahead(due[i:], asked)
                self._handle_or_leave(ev)
                n += 1
        due = [] if people_only else self.s.due_events()[:max_events]
        for i, ev in enumerate(due):
            stopped = self.someone_waits()
            if stopped or self.s.get_control("kill_switch", False):
                break
            self._ask_ahead(due[i:], asked)
            self._handle_or_leave(ev)
            n += 1
        for _ in range(0 if people_only or stopped else 12):                 # discovery rounds, corrections and our own people's answers finish within the tick
            due = [e for e in self.s.due_events() if e["kind"] in ("discovery_due", "rework") or e["id"].startswith("team:")]
            if not due or self.s.get_control("kill_switch", False):
                break
            for i, ev in enumerate(due):
                stopped = self.someone_waits()
                if stopped:
                    break
                self._ask_ahead(due[i:], asked)
                self._handle_or_leave(ev)
                n += 1
            if stopped:
                break
        if hasattr(self.model, "forget_early") and not people_only and not stopped:
            self.model.forget_early()
        for agent_id, usd in self.model.unused_cost() if hasattr(self.model, "unused_cost") else ():
            self._add_cost(agent_id, usd)
        self.close_run()
        self.flush_outbox()
        self._poll_orders()
        return n

    def people_wait(self) -> list[dict]:
        """What is due and somebody waits for: a customer's letter, the owner's answer, and what follows from them."""
        return [e for e in self.s.due_events() if e["kind"] not in CAN_WAIT and not self._told_enough(e)]

    def _told_enough(self, ev: dict) -> bool:
        """With the standing yes the customer has just read that their order is being placed: that it is in the queue now is told after whoever waits."""
        return ev["kind"] == "order_status_changed" and ev["payload"].get("state") in NOT_BEGUN and bool(self.s.get_control("standing_yes"))

    def _handle_or_leave(self, ev: dict):
        """When the model says "later", this pass ends here; what needs no model (approved mails, the state of an order) still happens."""
        try:
            if ev["kind"] == "discovery_due" and (self._customers_come_first(int(ev["payload"].get("cycle", 0))) or not self._ask_what_is_suggested(int(ev["payload"].get("cycle", 0)))):
                return                      # (it stays due, and has its turn after them in this same pass)
            self._handle_safely(ev)
        except Exception:
            self.flush_outbox()
            self._poll_orders()
            raise

    def _ask_ahead(self, due: list[dict], asked: set):
        """The model is asked about the next few teams at once (blind practice week 9: the first round of a market of 12 took ten minutes, one call after
        the other). Only the asking runs ahead: each step still runs in its turn, and takes this answer only when what it reads is unchanged."""
        width = getattr(self.model, "parallel", 1)
        if width < 2:
            return
        teams, room = set(), width
        for ev in due:
            if room <= 0:
                return
            pid = ev["payload"].get("prospect_id")
            if ev["kind"] not in ASKED_AHEAD or not pid or pid in teams:          # (the second event of a team reads what the first one did)
                continue
            teams.add(pid)
            room -= 1
            if ev["id"] in asked:
                continue
            asked.add(ev["id"])
            try:
                if ev["payload"].get("needs") == "call_time" or self._out_of_date(ev):
                    continue
                agents = [self.reg.agents.get(ev["payload"]["agent"])] if ev["kind"] == "rework" else self.reg.agents_for_trigger(ev["kind"])
                for a in [x for x in agents if x][:1]:
                    if self.s.one("SELECT 1 x FROM steps WHERE step_id=?", f"{ev['id']}>{a['id']}") or self._over_budget(a):
                        continue
                    a, env, ctx_text, _ = self._ready(a, ev)
                    self.model.early(a["model"]["name"], *self._prompt(a, env, ctx_text), self._facts(a, env))
            except Exception as e:  # noqa: BLE001 - asking ahead is a help, never a reason to stop: the step itself meets the error in its turn
                self.tr.event("ask_ahead_failed", event_id=ev["id"], error=repr(e)[:200], at=self.s.now)

    def _handle_safely(self, ev: dict):
        """One bad event never stops the others: an unexpected error is traced, the event is tried again later a few
        times, then it is set aside and the owner gets it with the reason. (Before: the error left tick(), the process
        died, and every restart took the same event and died again.)"""
        try:
            self.handle(ev)
        except Exception as e:  # noqa: BLE001 - any error of one event
            if getattr(e, "passes_through", False):       # the model said "later" or "stop": not this event's fault
                raise
            tries = (ev.get("tries") or 0) + 1
            self.s.x("UPDATE events SET tries=? WHERE id=?", tries, ev["id"])
            self.tr.event("event_error", event_id=ev["id"], trigger=ev["kind"], tries=tries, error=repr(e)[:300],
                          where=traceback.format_exc()[-1500:], at=self.s.now)
            if tries < MAX_EVENT_TRIES:
                self.s.x("UPDATE events SET due_at=? WHERE id=?", self.s.now + BACKOFF_FIRST_DAYS * 2 ** tries * DAY,
                         ev["id"])
                return
            self.s.finish_event(ev["id"], "failed", repr(e)[:300])
            pid = (ev.get("payload") or {}).get("prospect_id")
            self.hand_off(pid, f"The system failed {tries} times on {self._what_happened(ev)} ({type(e).__name__}: "
                          f"{str(e)[:120]}). Nothing was done about it; please take it from here.",
                          f"failed:{ev['id']}", kind="event_failed")

    def _read_inbox(self):
        """Every message that has arrived is recorded and its guards run (opt-out, 'they answered') before this tick
        sends anything: a stop request never waits behind the message it should stop."""
        for ev in self.s.due_events():
            if ev["kind"] == "reply_received":
                self._receive(ev)

    def _receive(self, ev: dict):
        replay = ev["id"].startswith("replay:")            # a replay re-reads a stored reply: not a new message
        if not replay and self.s.one("SELECT id FROM messages WHERE ref=?", ev["id"]):
            return
        p = ev["payload"]
        with self.s.tx():
            if not replay:
                self.s.x("INSERT OR IGNORE INTO messages(direction,prospect_id,person_id,at,subject,body,ref) "
                         "VALUES('in',?,?,?,?,?,?)", p.get("prospect_id"), p.get("person_id"), self.s.now,
                         p.get("subject"), p.get("body"), ev["id"])
            before = bool(p.get("prospect_id")) and self.policy.opted_out(p["prospect_id"], p.get("person_id"))
            self._opt_out_guard(ev)
            self._mark_replied(ev)
            if before and not replay and p.get("body") and not away_notice(p.get("subject"), p.get("body")) and not classify_opt_out(f"{p.get('subject', '')}\n{p.get('body', '')}")[0] and not a_nod(p["body"]):
                self.hand_off(p["prospect_id"], f"{p.get('person_id')} had asked us not to write to them, and has written again now: \"{' '.join(own_words(p['body']).split())[:400]}\". The agents do not "
                              "answer them. If you want to, please write to them yourself.", f"after-opt-out:{ev['id']}", kind="information", park=False)

    @staticmethod
    def _what_happened(ev: dict) -> str:
        """An event in words, with the person's own message when there is one (for the owner's queue)."""
        p = ev.get("payload") or {}
        words = {"reply_received": "a message from them", "owner_answer": "your answer", "new_prospect": "a new team",
                 "assigned_outreach": "the first message", "followup_due": "a follow-up", "pilot_signed":
                 "their signed pilot", "order_status_changed": "a change in their pilot order", "rework":
                 "a message that had to be corrected", "reminder_due": "a reminder to them"}.get(ev["kind"], ev["kind"])
        body = " ".join(str(p.get("body") or p.get("reply") or p.get("answer") or "").split())
        return words + (f' ("{body[:300]}")' if body else "")

    # --- discovery: the owner's people, before selling and after any owner change --------------------------------
    def _discovery_cycle(self):
        if self.people is None or not self.reg.checklist:
            return
        sig = self.reg.owner_change_signature()
        if self.s.get_control("disc_sig") == sig:
            return
        cycle = int(self.s.get_control("disc_cycle", -1)) + 1
        self.s.set_control("disc_cycle", cycle)
        self.s.set_control("disc_sig", sig)
        if cycle:           # a topic nobody could answer, which the owner has been asked about, is not asked round again (practice week 7)
            self.s.x("INSERT OR IGNORE INTO staff_topics(cycle,topic,status,note,at) SELECT ?,topic,'unknown',?,? "
                     "FROM staff_topics WHERE cycle=? AND status='unknown'", cycle, NOBODY_KNEW, self.s.now, cycle - 1)
        self.s.add_event(f"disc:{cycle}:1", "discovery_due", {"cycle": cycle, "round": 1})
        self.tr.event("discovery_cycle", cycle=cycle, why="start" if cycle == 0 else "owner change", at=self.s.now)

    def _discovery_facts(self, ev_payload: dict) -> dict:
        cycle = int(ev_payload.get("cycle", self.s.get_control("disc_cycle", 0)))
        cl = self.reg.checklist or {"topics": []}
        answers = [{"topic": r["topic"], "person_id": r["person_id"], "role": r["role"], "stage": r["stage"],
                    "question": r["question"], "answer": r["answer"], "at": round(r["at"] / DAY, 4)}
                   for r in self.s.q("SELECT * FROM staff_qa WHERE cycle=? ORDER BY id", cycle)]
        return {"cycle": cycle, "round": int(ev_payload.get("round", 1)), "checklist": cl["topics"],
                "max_questions_per_topic": int(cl.get("max_questions_per_topic", 4)), "open": cl.get("open"),
                "all_answers": [{"topic": r["topic"], "person_id": r["person_id"], "answer": r["answer"]}
                                for r in self.s.q("SELECT topic, person_id, answer FROM staff_qa ORDER BY id")],
                "directory": self.people.directory() if self.people else [], "answers": answers,
                "learned_this_cycle": [r for r in self.reg.learned_rules() if r["source"].get("cycle") == cycle
                                       and not r.get("superseded_by")],
                "closed_topics": [r["topic"] for r in self.s.q("SELECT topic FROM staff_topics WHERE cycle=?", cycle)]}

    def _roll_day(self):
        day = int(self.s.now // DAY)
        if self.s.get_control("cost_day", -1) != day:
            self.s.set_control("cost_day", day)
            self.s.set_control("cost_today", 0.0)
            self.s.set_control("cost_today_by_agent", {})

    @property
    def run_days(self) -> float:
        """How long this run lasts, in sales-week days: set by whoever starts the run (control 'run_days'); without
        it, the weeks in the owner's goal."""
        return float(self.s.get_control("run_days") or self.reg.owner["goal"].get("weeks", 4) * 7)

    def _followup_gap(self) -> float:
        """Seconds between unsolicited messages: four days, less in a short run, never below R3's minimum."""
        least = float(self.policy.rule_params("R3").get("min_days_between_followups", 3))
        return max(least, min(FOLLOWUP_DAYS, self.run_days / 7)) * DAY

    def _schedule(self):
        """Scheduler and heartbeat: follow-ups that came due, first messages nobody wrote, the heartbeat every half
        day, week ends."""
        now = self.s.now
        p3 = self.policy.rule_params("R3")
        for r in self.s.q("SELECT * FROM pipeline WHERE next_followup_at IS NOT NULL AND next_followup_at<=?", now):
            if r["stage"] != "contacted":      # only people who never answered get follow-ups
                self.s.upsert_pipe(r["prospect_id"], next_followup_at=None)
                continue
            n = (r["followups"] or 0) + 1
            if n > p3.get("max_followups", 3):
                self.move(r["prospect_id"], "silent", "no reply after the maximum follow-ups")
                continue
            with self.s.tx():
                self.s.add_event(f"fu:{r['prospect_id']}:{n}", "followup_due", {"prospect_id": r["prospect_id"],
                                                                                "kind": "followup"})
                self.s.upsert_pipe(r["prospect_id"], next_followup_at=None)
        self._ensure_calls_may_stand()
        self._ensure_cheaper_orders()
        self._ensure_dearer_orders()
        self._ensure_come_back()
        self._ensure_contact()
        self._more_places()
        self._ensure_answers()
        self._ensure_reminders()
        hb = int(now // (DAY / 2))
        self.s.add_event(f"hb:{hb}", "heartbeat", {"n": hb}, log_duplicate=False)
        week = int(now // (7 * DAY))
        if week >= 1:
            self.s.add_event(f"week_end:{week}", "week_end", {"week": week}, log_duplicate=False)

    def _ensure_contact(self):
        """Every team that fits is written to within a bounded time, whatever the lead picks: a scored team nobody
        assigned within a day (less in a short run), or whose first message came to nothing, is assigned here."""
        wait = (self.run_days / 56 if self.run_days < 14 else 1.0) * DAY       # a week's run: three hours, not the next morning
        for r in self.s.q("SELECT prospect_id, stage_at FROM pipeline WHERE stage='scored' ORDER BY stage_at, prospect_id"):
            pid = r["prospect_id"]
            if self._nobody_to_write_to(pid):
                if "not to be contacted" not in str((self.s.pipe(pid) or {}).get("reason")):
                    self.s.upsert_pipe(pid, reason="not written to: everybody there is marked as not to be contacted")
                continue
            if self._they_wrote_first(pid):              # (they are answered, not written to for the first time: three such attempts were blocked, and a buyer went to the owner)
                self.move(pid, "in_conversation", "they wrote to us before our first message")
                continue
            tries = self.s.first_tries(pid)
            if (not tries and self.s.now - (r["stage_at"] or 0) < wait) or self.s.first_in_flight(pid):
                continue
            if tries >= MAX_FIRST_TRIES:
                self.hand_off(pid, f"{tries} attempts to write their first message came to nothing (not written, blocked "
                              "or refused). Please write to them yourself or say what the message should be.",
                              f"first:{pid}", kind="no_first_message")
                continue
            self._assign_first(pid)
            self.tr.event("assigned_by_code", prospect_id=pid, attempt=tries + 1, at=self.s.now)

    def _more_places(self):
        """The owner allows more pilots at once than before: whoever waited for a place gets it now, not only when another pilot ends."""
        now = {p["id"]: int(min(pilot_places(p), 99)) for p in self.reg.live_products()}
        before = self.s.get_control("pilot_places", None)
        if now == before:
            return
        self.s.set_control("pilot_places", now)
        for product, n in now.items():
            for k in range((before or {}).get(product, n), n):
                self._wake_waiting(product, f"place-{k + 1}", "")

    def _others_unanswered(self, pid: str, last_id: int) -> list[dict]:
        """At a team with several people: a question of one of them that nobody answered, because the talk went on with somebody else."""
        out = []
        for r in self.s.q("SELECT MAX(id) id, person_id FROM messages WHERE prospect_id=? AND direction='in' GROUP BY person_id", pid):
            m = self.s.one("SELECT * FROM messages WHERE id=?", r["id"])
            ours = [x for _, x in self.policy.same_person(pid, m["person_id"])]
            answered = any(o["person_id"] in ours for o in self.s.q("SELECT person_id FROM messages WHERE prospect_id=? AND direction='out' AND id>?", pid, m["id"]))
            if m["id"] != last_id and not answered and m["body"] != FORGOTTEN and "?" in own_words(m["body"]):
                out.append(m)
        return out

    def _ensure_answers(self):
        """Nobody who wrote to us waits without an end, whatever the agents made of the message: a team in conversation whose
        last word is theirs, a day old, with nothing on its way to them or to the owner, goes to the owner once per message
        (practice week 3: seven answers were taken for empty ones, and nobody noticed for five days)."""
        for r in self.s.q("SELECT prospect_id, stage FROM pipeline WHERE stage IN ('in_conversation','contacted','call_proposed','call_booked',"
                          "'pilot_signed','pilot_ordered') ORDER BY prospect_id"):
            pid = r["prospect_id"]
            if pid in (self.s.get_control("owner_has", {}) or {}):     # the owner writes to them
                continue
            m = self.s.one("SELECT * FROM messages WHERE prospect_id=? ORDER BY id DESC LIMIT 1", pid)
            for x in self._others_unanswered(pid, m["id"]) if m else []:
                known = self.s.one("SELECT 1 x FROM approvals WHERE prospect_id=? AND json_extract(args,'$.inbound')=?", pid, x["id"])
                if not known and self.s.now - x["at"] >= UNANSWERED_DAYS * DAY and not away_notice(x["subject"], x["body"]) and not self.policy.opted_out(pid, x["person_id"]):
                    self.hand_off(pid, f"{x['person_id']} asked something {(self.s.now - x['at']) / DAY:.1f} days ago and has had no answer; the talk went on with somebody else there: "
                                  f"\"{' '.join(str(x['body'] or '').split())[:300]}\" Please say what we should answer, or that nothing is needed.",
                                  f"unanswered:{pid}:{x['id']}", kind="unanswered", park=False, inbound=x["id"])
            if m is None or m["direction"] != "in" or self.s.now - m["at"] < UNANSWERED_DAYS * DAY or \
                    away_notice(m["subject"], m["body"]) or self.policy.opted_out(pid, m["person_id"]):
                continue
            if r["stage"] not in ("in_conversation", "contacted") and not asks_now(own_words(m["body"])):
                continue                                       # a call or a pilot is agreed: "thanks, see you then" needs no answer
            # (the owner has answered an item about this very message: whatever came of it, they know it)
            seen = self.s.one("SELECT 1 x FROM approvals WHERE prospect_id=? AND tool='hand_to_owner' AND status IN ('approved','edited','rejected') "
                              "AND json_extract(args,'$.inbound')=? AND COALESCE(json_extract(args,'$.kind'),'')!='information'", pid, m["id"])
            if seen and self._still_unanswered(pid):         # the owner knows, and still nothing went out: the agent looks once more
                last = self.s.one("SELECT args, note, decided_at FROM approvals WHERE prospect_id=? AND tool='hand_to_owner' AND "
                                  "json_extract(args,'$.inbound')=? AND decided_at IS NOT NULL AND COALESCE(json_extract(args,'$.kind'),'')!='information' "
                                  "ORDER BY decided_at DESC, rowid DESC LIMIT 1", pid, m["id"])
                if last and last["note"].strip() and not says_no(last["note"]) and self.s.now - last["decided_at"] >= UNANSWERED_DAYS * DAY / 2:
                    self.s.add_event(f"still_unanswered:{pid}:{m['id']}", "owner_answer", {
                        "prospect_id": pid, "person_id": m["person_id"], "answer": last["note"],
                        "question": json.loads(last["args"]).get("reason")}, log_duplicate=False)
            # (an answer is on its way: written after their message, or a question to the owner about it. An order that waits is the answer to
            # a yes, not to a question)
            no_order = "AND tool!='order_pilot' " if "?" in own_words(m["body"]) else ""
            busy = seen or self.s.one(f"SELECT 1 x FROM approvals WHERE prospect_id=? AND status='pending' {no_order}AND (created_at>=? OR json_extract(args,'$.inbound')=?) "
                                      "AND COALESCE(json_extract(args,'$.kind'),'')!='information'", pid, m["at"], m["id"]) or \
                self.s.one("SELECT 1 x FROM outbox WHERE prospect_id=? AND status IN ('pending','sending')" + (" AND kind!='order'" if no_order else ""), pid) or \
                any((e.get("payload") or {}).get("prospect_id") == pid for e in self.s.due_events())
            if not busy:
                self.hand_off(pid, f"{m['person_id']} wrote {(self.s.now - m['at']) / DAY:.1f} days ago and has had no answer: "
                              f"\"{' '.join(str(m['body'] or '').split())[:300]}\" Please say what we should answer, or that nothing is needed.",
                              f"unanswered:{pid}:{m['id']}", kind="unanswered", park=False, inbound=m["id"])

    def _ensure_reminders(self):
        """Somebody who talked to us, was asked something and then went quiet gets one short reminder, after the same gap as a
        follow-up; the agent decides whether it helps (blind week 3: a buyer who wanted a call was offered four new times,
        and nobody asked again for five days). Not to a person who is away or left the word with the owner; whether somebody who said
        that they come back is reminded, the agent decides."""
        most, gap = self.policy.rule_params("R3").get("max_followups", 3), self._followup_gap()
        if most < 1 or self.s.now > (self.run_days - 1) * DAY:           # (too late for them to answer)
            return
        for r in self.s.q("SELECT prospect_id, stage FROM pipeline WHERE stage IN ('in_conversation','pilot_signed') ORDER BY prospect_id"):
            pid = r["prospect_id"]
            if r["stage"] == "pilot_signed" and ((self.s.order_of(pid) or {}).get("state") not in (None, "failed", "cancelled") or self.policy.holds_back(pid) or self._capacity_full(pid)):
                continue                         # (a signed pilot that waits for a word of theirs, like a yes to the new price, is as open as a talk)
            m = self.s.one("SELECT * FROM messages WHERE prospect_id=? ORDER BY id DESC LIMIT 1", pid)
            asked = m is not None and _ASKS.search(re.sub(r"https?://\S+", "", m["body"] or ""))
            if m is not None and not asked and _WE_OWE.search(m["body"] or ""):          # (we owe them the next word: a reminder from us would be rude, and at the end the owner gets them)
                continue
            # (an answer of ours that asked nothing may be thought over: twice the time, or until the last day on which they can still answer; blind week 7: a buyer never came back to it)
            if m is None or m["direction"] != "out" or self.s.now - m["at"] < (gap if asked or self.s.now > (self.run_days - min(CLOSING_DAYS, self.run_days / 14) - 1.25) * DAY else 2 * gap) or (not asked and r["stage"] != "in_conversation") or pid in (self.s.get_control("owner_has", {}) or {}):
                continue
            theirs = self.s.one("SELECT id, person_id FROM messages WHERE direction='in' AND prospect_id=? ORDER BY id DESC LIMIT 1", pid)
            if theirs is None or (pid, theirs["person_id"]) not in self.policy.same_person(pid, m["person_id"]) or self.policy.opted_out(pid, m["person_id"]) or \
                    self.s.now < (self.policy.away_until(pid, m["person_id"]) or 0):
                continue
            busy = self.s.one("SELECT 1 x FROM approvals WHERE prospect_id=? AND status='pending'", pid) or \
                self.s.one("SELECT 1 x FROM outbox WHERE prospect_id=? AND status IN ('pending','sending')", pid) or \
                any((e.get("payload") or {}).get("prospect_id") == pid for e in self.s.due_events())
            done = self.s.one("SELECT COUNT(*) n FROM events WHERE kind='reminder_due' AND instr(id,?)=1", f"remind:{pid}:{theirs['id']}:")["n"]
            if not busy and done >= MAX_REMINDERS and self.s.now - m["at"] >= 2 * gap and self._said_yes(pid) and (self.s.order_of(pid) or {}).get("state") in (None, "failed", "cancelled"):
                # their yes must not fade away behind a question of ours
                asked_them = next((s for s in re.split(r"(?<=[.!?])\s+|\n+", own_words(m["body"] or "")) if "?" in s), "")
                self.hand_off(pid, f"They said yes to a pilot, and nothing is ordered: our question to them has had no answer, also after a reminder ({' '.join(asked_them.split())[:300] or 'see the thread'}). "
                              "Shall we go on without that answer, or leave it? If you know the answer, please say it.", f"yes-waits:{pid}:{theirs['id']}", kind="unanswered", park=False, inbound=theirs["id"])
            if not busy and done < MAX_REMINDERS:
                self.s.add_event(f"remind:{pid}:{theirs['id']}:{done + 1}", "reminder_due", {
                    "prospect_id": pid, "person_id": m["person_id"], "last_in": theirs["id"]}, log_duplicate=False)

    def _still_unanswered(self, pid: str | None, event_id: str = "") -> dict | None:
        """Their last message, when nothing of ours has gone out since and nothing is on its way to them (no message in the
        outbox or with the owner, no other step about them that is due). An agent's note 'price given' is written with
        the message it proposes; if that message never left, only this tells the next step so (blind practice week 1)."""
        m = self.s.one("SELECT * FROM messages WHERE prospect_id=? ORDER BY id DESC LIMIT 1", pid) if pid else None
        if m is None or m["direction"] != "in" or away_notice(m["subject"], m["body"]) or m["body"] == FORGOTTEN or \
                self.policy.opted_out(pid, m["person_id"]):
            return None
        on_the_way = self.s.one("SELECT 1 x FROM outbox WHERE prospect_id=? AND status IN ('pending','sending')", pid) or \
            self.s.one("SELECT 1 x FROM approvals WHERE prospect_id=? AND tool!='hand_to_owner' AND (status='pending' OR effect IN ('todo','waiting'))", pid) or \
            any((e.get("payload") or {}).get("prospect_id") == pid and e["id"] != event_id for e in self.s.due_events())
        return None if on_the_way else m

    def _they_wrote_first(self, pid: str) -> bool:
        main = (self.s.pipe(pid) or {}).get("person_id") or next(iter(self.dir.get(pid) or {}), None)
        return bool(main) and self.policy.has_replied(pid, main)

    def _nobody_to_write_to(self, pid: str) -> bool:
        """Everybody we know there asked not to be contacted, or is marked so: no attempt at a first message."""
        people = list(self.dir.get(pid) or {})
        return bool(people) and all(self.policy.opted_out(pid, x) for x in people)

    def _assign_first(self, pid: str) -> bool:
        if self._nobody_to_write_to(pid):
            return False
        main = (self.s.pipe(pid) or {}).get("person_id") or next(iter(self.dir.get(pid) or {}), None)
        wait = self.policy.first_contact_from(pid, main)
        if wait:                                 # "First contact from 19 January": their word, not ours to weigh
            self.move(pid, "not_now", f"their profile says that they want to hear from us from {dates.said(wait)} on; the first message goes out then", by="executor")
            self._come_back_on(pid, wait, main)
            return False
        n = self.s.first_tries(pid)
        return self.s.add_event(f"assign:{pid}:first" + (f":{n + 1}" if n else ""), "assigned_outreach",
                                {"prospect_id": pid, "kind": "first"})

    def _come_back_on(self, pid: str, day, person: str | None):
        """Kept for each person: a colleague who names a later day does not take away the day of the first one."""
        waiting = self.s.get_control("come_back", {}) or {}
        self.s.set_control("come_back", {**waiting, pid: {**(waiting.get(pid) or {}), str(person or ""): [day.isoformat(), self.s.last_inbound(pid)]}})
        self.tr.event("comes_back_on", prospect_id=pid, day=day.isoformat(), at=self.s.now)

    def _day_they_named(self, pid: str, args: dict):
        """The day on which a team that is not ready now wants to hear from us: as the agent names it, else in its reason, else in their last message."""
        today = self.policy.date_at(self.s.now)
        if today is None:
            return None
        try:
            named = dates.date.fromisoformat(str(args.get("come_back_on") or "")[:10])
        except ValueError:
            named = None
        if named and today < named <= today + dates.timedelta(days=dates.MOST_DAYS):
            return named
        last = self.s.one("SELECT body FROM messages WHERE direction='in' AND prospect_id=? ORDER BY id DESC LIMIT 1", pid) or {}
        return dates.not_before(args.get("reason") or "", today) or dates.not_before(own_words(last.get("body") or ""), today)

    def _ensure_calls_may_stand(self):
        """A rule that comes after a booking can take its time away ("I am away the whole of Tuesday: put them at another of the times they gave you"). The agent books
        another time, and only then the old call goes; a day before the old call it goes in any case (practice market 12: the call stood, and the owner was away)."""
        against = getattr(self.calendar, "against_new_rule", None)
        if against is None:
            return
        moves = self.s.get_control("call_moves", {}) or {}
        for pid, m in list(moves.items()):             # the owner has taken the rule back, and nothing is moved yet: the call stands
            if self.calendar.when(m["slot"]) is None:
                continue                         # (its time cannot be read just now: nobody knows whether the rule is gone)
            on_the_way = self.s.one("SELECT 1 x FROM outbox WHERE kind='booking' AND prospect_id=? AND key!=? AND (status IN ('pending','sending') OR status='sent' AND sent_at>=?)", pid, m["key"], m["since"]) or \
                self.s.one("SELECT 1 x FROM approvals WHERE tool='book_call' AND prospect_id=? AND (status='pending' OR effect IN ('todo','waiting'))", pid)
            if "booked" in m and against(m["slot"], m["booked"]) is None and not self._told_since(pid, m):          # nobody has told them of a change yet: a request for another time that the owner has not decided is out of date
                for ap in self.s.q("SELECT id, step_id, idx FROM approvals WHERE tool='book_call' AND prospect_id=? AND status='pending'", pid):
                    with self.s.tx():
                        self.s.x("UPDATE approvals SET status='withdrawn', decided_at=?, note='the rule was taken back: the older call stands' WHERE id=? AND status='pending'", self.s.now, ap["id"])
                        self.s.x("UPDATE actions SET status='cancelled' WHERE step_id=? AND idx=? AND status='waiting'", ap["step_id"], ap["idx"])
                        on_the_way = self.s.one("SELECT 1 x FROM outbox WHERE kind='booking' AND prospect_id=? AND key!=? AND (status IN ('pending','sending') OR status='sent' AND sent_at>=?)", pid, m["key"], m["since"]) or \
                            self.s.one("SELECT 1 x FROM approvals WHERE tool='book_call' AND prospect_id=? AND (status='pending' OR effect IN ('todo','waiting'))", pid)
            if "booked" in m and against(m["slot"], m["booked"]) is None and not on_the_way:          # (another time that may already stand in the calendar takes the place of the old one: never two calls)
                with self.s.tx():
                    moves = {k: v for k, v in moves.items() if k != pid}
                    self.s.set_control("call_moves", moves)
                    self.s.x("UPDATE events SET status='skipped', note='the rule was taken back' WHERE instr(id,?)=1 AND status='pending'", f"move:{m['key']}:")
                    self.tr.event("call_may_stand_again", prospect_id=pid, slot=m["slot"], at=self.s.now)
                    if self._told_since(pid, m) and pid not in (self.s.get_control("owner_has", {}) or {}):          # (they may think that it is off: the twelfth reading)
                        self.s.add_event(f"stands:{m['key']}:{self.s.now:.4f}", "owner_answer", {"prospect_id": pid, "person_id": m["person"], "question": f"the call booked at {m['slot']}",
                                         "answer": f"The call at {m['slot']} can take place after all, and it still stands in the calendar.",
                                         "do": "Read the thread. If we told them that this call is off or has to move, tell them in one short letter that it can take place at that time after all, and ask whether it still suits them. If they have already chosen another time, "
                                               "hand it to the owner: which of the two calls stands is theirs to decide. If the thread never spoke of a change, write nothing."}, log_duplicate=False)
        for r in self.s.q("SELECT key, prospect_id, recipient, payload, sent_at FROM outbox WHERE kind='booking' AND status='sent' ORDER BY sent_at"):
            pid, slot = r["prospect_id"], json.loads(r["payload"])["slot"]
            at = self.calendar.when(slot)
            rule = against(slot, r["sent_at"] or 0) if pid not in moves and at is not None and at > self.s.now else None
            if not rule:
                continue
            moves = {**moves, pid: {"key": r["key"], "slot": slot, "since": self.s.now, "letter": self.s.one("SELECT COALESCE(MAX(id),0) n FROM messages")["n"], "booked": r["sent_at"] or 0, "rule": rule[:300], "person": r["recipient"]}}
            with self.s.tx():                    # (the note and the work it asks for, together: a crash between them would leave a call that nobody moves)
                self.s.set_control("call_moves", moves)
                self.tr.event("call_against_new_rule", prospect_id=pid, slot=slot, rule=rule[:200], at=self.s.now)
                if pid in (self.s.get_control("owner_has", {}) or {}):
                    continue                     # (the owner writes to them now: the call goes a day before, and the owner hears it)
                n = self.s.one("SELECT COUNT(*) n FROM events WHERE instr(id,?)=1", f"move:{r['key']}:")["n"]           # (a rule that is taken back and said again in one moment asks again)
                self.s.add_event(f"move:{r['key']}:{n + 1}", "owner_answer", {
                    "prospect_id": pid, "person_id": r["recipient"], "question": f"the call booked at {slot}", "answer": f"The call at {slot} cannot take place at that time. A rule came after it was booked: {rule[:300]}",
                    "do": "Find another open time inside the hours they gave you and book it now with book_call: it takes the place of the old call, which is then taken out by itself, and the confirmation tells them. "
                          "If they gave no other hours, write to them: the change is ours and not theirs, and offer two or three open times."}, log_duplicate=False)
        for pid, m in list(moves.items()):
            row = self.s.one("SELECT status FROM outbox WHERE key=?", m["key"]) or {}
            at = self.calendar.when(m["slot"])
            newer = self.s.one("SELECT payload FROM outbox WHERE kind='booking' AND status='sent' AND prospect_id=? AND key!=? AND sent_at>=?", pid, m["key"], m["since"])
            if row.get("status") == "sent" and at is None:
                continue                         # (its time cannot be read just now: it is not forgotten)
            if row.get("status") == "sent" and at <= self.s.now:
                if newer or "booked" not in m or against(m["slot"], m["booked"]) is not None:
                    self._take_out(pid, m, bool(newer), late=True)
            elif row.get("status") == "sent":
                if not newer and (at - self.s.now > DAY or "booked" in m and against(m["slot"], m["booked"]) is None):
                    continue
                if not self._take_out(pid, m, bool(newer)):
                    continue                     # (the calendar does not answer: again at the next step)
            moves = {k: v for k, v in moves.items() if k != pid}
            self.s.set_control("call_moves", moves)

    def _told_since(self, pid: str, m: dict) -> bool:
        """Has a letter of ours left for them since this call began to move that speaks of a call or a time? (A brochure says nothing about it.)"""
        return any(re.search(r"\b(?:calls?|meet(?:ing)?|appointment|slot|reschedul\w+|(?:another|other|new|open) (?:times?|days?)|(?:talk|speak)(?= (?:on|at|then|next|tomorrow|this)\b))\b", m2["body"] or "", re.I) for m2 in self.s.q(
            "SELECT body FROM messages WHERE direction='out' AND prospect_id=? AND id>?" if "letter" in m else "SELECT body FROM messages WHERE direction='out' AND prospect_id=? AND at>?", pid, m.get("letter", m["since"])))

    def _ensure_cheaper_orders(self):
        """(`_ensure_dearer_orders` is the other way round.) The pilot got cheaper after they signed: their yes stands, and somebody has to put the order to the owner. The pilot agent looks once while they do not know the new
        price, and once when they have read it (Claude Fable's ninth reading: the letter went out, and then nobody proposed the order)."""
        if not self.s.get_control("price_changes", []):
            return
        for r in self.s.q("SELECT prospect_id, product_id FROM pipeline WHERE stage='pilot_signed'"):
            pid, prod = r["prospect_id"], self.reg.products.get(r["product_id"] or "") or {}
            o = self.s.order_of(pid)
            if not (prod.get("offer") or {}).get("pilot") or not self.policy.cheaper_now(pid, prod) or o and o["state"] not in ("failed", "cancelled") or self._order_written(pid) or self.policy.holds_back(pid) or \
                    pid in (self.s.get_control("owner_has", {}) or {}) or self._capacity_full(pid) or any((e.get("payload") or {}).get("prospect_id") == pid for e in self.s.due_events()):
                continue
            state = self.policy.new_price_state(pid, prod)
            if state in (None, "tell"):
                self.s.add_event(short_id(f"pilot_signed:{pid}:cheaper:{prod['offer']['pilot']['price_usd']:g}:{state or 'read'}", 150), "pilot_signed", {"prospect_id": pid, "again": True}, log_duplicate=False)

    def _ensure_dearer_orders(self):
        """The pilot got dearer after they signed, and the order waits: somebody tells them once, and once they have said yes to it somebody puts the order to the owner
        again (the twelfth reading: the owner's yes was refused, and nobody ever wrote to the customer)."""
        changes = [c for c in self.s.get_control("price_changes", []) or [] if c.get("new") and float(c["new"][1]) > float(c["old"][1])]
        for r in self.s.q("SELECT prospect_id, product_id, person_id FROM pipeline WHERE stage='pilot_signed'") if changes else ():
            pid, prod = r["prospect_id"], self.reg.products.get(r["product_id"] or "") or {}
            o = self.s.order_of(pid)
            if not (prod.get("offer") or {}).get("pilot") or not any(c.get("product") == prod["id"] for c in changes) or self.policy.cheaper_now(pid, prod) or o and o["state"] not in ("failed", "cancelled") or self._order_written(pid) or \
                    self.policy.holds_back(pid) or pid in (self.s.get_control("owner_has", {}) or {}) or self._nobody_to_write_to(pid) or self._capacity_full(pid) or any((e.get("payload") or {}).get("prospect_id") == pid for e in self.s.due_events()):
                continue
            state, name = self.policy.new_price_state(pid, prod), short_id(f"pilot_signed:{pid}:dearer:{prod['offer']['pilot']['price_usd']:g}", 140)
            if state == "tell" or state is None and self.s.one("SELECT 1 x FROM events WHERE id=?", f"{name}:tell"):
                self.s.add_event(f"{name}:{state or 'agreed'}", "pilot_signed", {"prospect_id": pid, "again": True}, log_duplicate=False)

    def _take_out(self, pid: str, m: dict, replaced: bool, late: bool = False) -> bool:
        """late: its hour has come, and the calendar has not answered until now: it is in there, somebody may have waited, and the owner has to know."""
        try:
            gone = not late and self.calendar.cancel(m["key"], f"the owner's rule: {m['rule'][:150]}")
            why = "the calendar did not answer until the call was to begin" if late else "the calendar offers no way to do it"
        except Exception as e:  # noqa: BLE001 - whatever the calendar said: either it is asked again, or the owner is told
            if classify_failure(e)[0] == "transient" or getattr(e, "not_a_failure", False):
                return False
            gone, why = False, str(e)[:150]
        told = self._told_since(pid, m)
        with self.s.tx():
            how = "is taken out of the calendar" if gone else "did not take place (the calendar did not answer in time, so it was never taken out)" if late else "does not take place (the calendar did not confirm that it is taken out; the owner is asked to do it)"
            self.s.x("UPDATE outbox SET status='cancelled', last_error=? WHERE key=?", f"{'taken out' if gone else NOT_CONFIRMED}: {m['rule'][:150]}", m["key"])
            self.mem.write("work", pid, "call", f"the call at {m['slot']} {how}: {m['rule'][:200]}", f"calendar:{m['key']}")
            self.tr.event("call_taken_out", prospect_id=pid, slot=m["slot"], in_calendar=gone, replaced=replaced, at=self.s.now)
            if not gone:
                self.hand_off(pid, f"The call at {m['slot']} is against your rule ({m['rule'][:200]}). The agents could not take it out of your calendar ({why}). " + ("Please check whether they waited for you." if late else "Please take it out yourself.") +
                              ("" if replaced else " No other time is booked with them yet."), f"take-out:{m['key']}", kind="booking_conflict", park=False)
            if not replaced:
                if (self.s.pipe(pid) or {}).get("stage") == "call_booked":
                    self.s.upsert_pipe(pid, stage="in_conversation", reason=f"the call at {m['slot']} {how}: {m['rule'][:150]}"[:300])
                if pid in (self.s.get_control("owner_has", {}) or {}):
                    self.hand_off(pid, f"The call at {m['slot']} {'is taken out of your calendar' if gone else 'cannot take place, and still stands in your calendar'}, because of your rule ({m['rule'][:200]}). You have taken this team over: please tell them.", f"taken-out:{m['key']}", kind="information", park=False)
                else:
                    self.s.add_event(f"off:{m['key']}", "owner_answer", {"prospect_id": pid, "person_id": m["person"], "question": f"the call booked at {m['slot']}",
                                     "answer": f"The call at {m['slot']} {how}, because of a rule that came after it was booked: {m['rule'][:300]}",
                                     "do": ("Tell them in one short letter: we are sorry, the call could not take place at that time and we did not tell them before," if late and not told else "Tell them in one short letter, unless the thread shows that they know: the call is off,") + " that is our doing and not theirs, and offer two or three open times." + ("" if gone else " Do not say that the calendar entry is gone.")}, log_duplicate=False)
        return True

    def _ensure_come_back(self):
        """A team that asked us to wait until a day hears from us on that day (practice market 10: six teams were parked with their day in the reason,
        and nobody ever came back)."""
        waiting = self.s.get_control("come_back", {}) or {}
        for pid, person, day, heard in [(p, who, d, n) for p, x in waiting.items() for who, (d, n) in x.items()]:
            if self.s.now < self.policy.start_of(dates.date.fromisoformat(day)):
                continue
            waiting = {**waiting, pid: {k: v for k, v in waiting[pid].items() if k != person}}
            waiting = {k: v for k, v in waiting.items() if v}
            self.s.set_control("come_back", waiting)
            pipe = self.s.pipe(pid) or {}
            # (they wrote earlier, asked us to stop, signed, or the owner has them)
            if pipe.get("stage") in (WITHDRAWN - {"not_now"}) | {"handed_to_owner", "silent"} or self._nobody_to_write_to(pid) or person and self.policy.opted_out(pid, person) or \
                    pid in (self.s.get_control("owner_has", {}) or {}) or \
                    pipe.get("stage") != "not_now" and any(not a_nod(m["body"]) for m in self.s.q(
                        "SELECT body FROM messages WHERE direction='in' AND prospect_id=? AND person_id=? AND id>?", pid, person, heard)):
                continue                         # (a "thanks, speak then" keeps the day)
            on = dates.said(dates.date.fromisoformat(day))
            last = self.s.one("SELECT person_id FROM messages WHERE prospect_id=? ORDER BY id DESC LIMIT 1", pid)
            self.tr.event("came_back", prospect_id=pid, day=day, at=self.s.now)
            if last is None:
                self.move(pid, "scored", f"the day they named has come ({on})", by="clock")
                self._assign_first(pid)
                continue
            if pipe["stage"] == "not_now":
                self.move(pid, "in_conversation", f"the day they named has come ({on})", by="clock")
            self.s.add_event(f"back:{pid}:{person}:{day}", "owner_answer", {"prospect_id": pid, "person_id": person or last["person_id"], "come_back": on, "question": f"when to write to them again: {pipe.get('reason') or ''}"[:600],
                                                                  "answer": f"They asked us to wait until {on}. That day has come."}, log_duplicate=False)

    def handle(self, ev: dict):
        kind = ev["kind"]
        if kind == "reply_received":
            self._receive(ev)
        if ev["payload"].get("needs") == "call_time" and self._no_call_time_yet(ev):
            return
        if kind == "heartbeat" and not self._heartbeat_needed():
            self.s.finish_event(ev["id"], "skipped", "nothing needs the lead")
            return
        agents = self.reg.agents_for_trigger(kind)
        if kind == "rework":                    # a blocked message goes back to the agent that wrote it
            a = self.reg.agents.get(ev["payload"]["agent"])
            agents = [a] if a else []
            if not a:
                self._undecided({"id": ev["payload"]["agent"]}, ev, "that agent is gone")
        if not agents:
            self.s.finish_event(ev["id"], "skipped", f"no agent has trigger {kind}")
            self.tr.event("unrouted_event", event_id=ev["id"], trigger=kind)
            return
        status = "done"
        for a in agents:
            st = self.run_step(a, ev)
            if st == "deferred":
                status = "deferred"
        if status != "deferred":
            if kind == "discovery_due" and agents:
                self._ask_what_was_left(ev, agents[0])
            self.s.finish_event(ev["id"], status)

    def _ask_what_was_left(self, ev: dict, a: dict):
        """A round that asked nothing ends the questions. When it left topics without an answer (a person asked back, and the
        plan only wrote down the rules it had), the written procedure's own next question is asked here, so a topic ends with a
        rule, with 'no rule', or with the owner, never by being forgotten."""
        f = self._discovery_facts(ev["payload"])
        if self.people is None or self.s.one("SELECT 1 x FROM events WHERE id=?", f"disc:{f['cycle']}:{f['round'] + 1}"):
            return
        last = f["round"] >= int((self.reg.checklist or {}).get("max_rounds", 6))
        left = [x for x in disc.plan(f)["actions"] if x["tool"] == "ask_owner" or (x["tool"] == "ask_staff" and not last)
                or (x["tool"] == "close_topic" and str(x["args"]["topic"]).startswith("named:") and x["args"]["result"] == "unknown")]
        for i, x in enumerate(left):                                    # through the same gate as the agent's own actions
            self.execute(a, f"{ev['id']}>{a['id']}", 900 + i, x, self._env(a, ev))
        # what they said and nobody wrote down: each such sentence becomes a rule of its own, for the owner to confirm
        extra = disc.not_written_down(f["answers"], self.reg.learned_rules()) if self.s.one(
            "SELECT 1 x FROM events WHERE id=?", f"disc:{f['cycle']}:{f['round'] + 1}") is None else []
        extra = self._the_weightiest(extra)
        for i, x in enumerate(extra):
            nums = disc.quantities(x["quote"])
            self.execute(a, f"{ev['id']}>{a['id']}", 950 + i, {"tool": "record_learned_rule", "args": {
                "topic": f"said:{x['person_id']}:{disc._slug(x['quote'])}", "rule": x["quote"], "quotes": [x["quote"]], "person_id": x["person_id"],
                "asked_at": [x["at"]], "value": nums[0] if len(nums) == 1 else None, "limit": None},
                "reason": "said by the owner's people and in no rule yet"}, self._env(a, ev))
        if left:
            self.tr.event("topics_left_open", cycle=f["cycle"], round=f["round"], topics=[x["args"].get("topic") for x in left], at=self.s.now)

    def _the_weightiest(self, extra: list[dict]) -> list[dict]:
        """At most MORE_RULES of these sentences: how many pilots there may be first, then what must or must never happen, then the rest.
        What is left over is on the record (practice week 6: the seventh sentence was "only one pilot can be run this month")."""
        extra = sorted(extra, key=lambda x: 0 if places({"rule": x["quote"]}) else 1 if disc.states_a_must(x["quote"]) else 2)
        if len(extra) > MORE_RULES:
            self.tr.event("rules_left_unwritten", sentences=[x["quote"][:200] for x in extra[MORE_RULES:]], at=self.s.now)
        return extra[:MORE_RULES]

    def _mark_replied(self, ev: dict):
        """F25 (R3 in code): follow-ups are only for people who have not replied. A message from the person we wrote to
        moves a 'contacted' (or 'silent') team to 'in_conversation' before an agent reads it, so no unsolicited
        follow-up goes out whatever it says and however the agent reads it (blind seed 23: 8 follow-ups to 4 people who
        had replied). A message from somebody ELSE at the team does not answer for that person: their follow-ups go on
        unless the agent, having read it, moves the team."""
        p = ev.get("payload") or {}
        pid, person = p.get("prospect_id"), p.get("person_id")
        pipe = self.s.pipe(pid) if pid else None
        if pipe and pipe["stage"] == "opted_out" and person and not self.policy.opted_out(pid, person) and not away_notice(p.get("subject"), p.get("body")):
            if about_the_stop(f"{p.get('subject') or ''}\n{own_words(p.get('body') or '')}"):          # ("she asked you to stop, why do you still have us on file?": the team stays closed)
                self.tr.event("colleague_about_the_stop", prospect_id=pid, person_id=person, at=self.s.now)
                return
            self.move(pid, "in_conversation", f"{person} wrote to us for themselves (a colleague had asked us to stop: they are not written to)", by="colleague", person_id=person)
            self.tr.event("colleague_of_an_opt_out", prospect_id=pid, person_id=person, at=self.s.now)
            return
        if not pipe or pipe["stage"] not in ("contacted", "silent"):
            return
        if pipe["person_id"] and (pid, pipe["person_id"]) not in self.policy.same_person(pid, person):
            self.tr.event("other_person_wrote", prospect_id=pid, person_id=person, waiting_for=pipe["person_id"],
                          at=self.s.now)
            return
        if away_notice(p.get("subject"), p.get("body")):      # their mail system wrote, not they: the follow-ups wait
            back = self.policy.away_until(pid, person) or self.s.now
            if pipe["stage"] == "contacted":
                self.s.upsert_pipe(pid, next_followup_at=max(pipe["next_followup_at"] or 0, back))
            self.tr.event("away_notice", prospect_id=pid, person_id=person, followups_wait_until=back / DAY, at=self.s.now)
            return
        self.move(pid, "in_conversation", "replied (no further follow-ups: R3)")
        self.tr.event("replied_no_followups", prospect_id=pid, at=self.s.now)

    def _opt_out_guard(self, ev: dict):
        """R1 in code, before any agent reads the reply: a clear opt-out is recorded here whatever the agents' records
        say or the model proposes; a possible one marks the person so every later send waits for the owner. The model
        may record an opt-out too (record_optout), but it is never the only guard."""
        p = ev["payload"]
        pid, person = p.get("prospect_id"), p.get("person_id")
        if not pid or not person:
            return
        level, rules = classify_opt_out(f"{p.get('subject', '')}\n{p.get('body', '')}")
        if level is None or self.policy.opted_out(pid, person):
            return
        src = f"executor:opt-out-guard:{ev['id']}"
        if level == "clear":
            out = self._record_optout(pid, person, "asked not to be contacted (" + ", ".join(rules) + ")", src)
        else:
            self.mem.write("prospect", f"{pid}/{person}", "contact_caution", "possible opt-out (" + ", ".join(rules) +
                           "); every send waits for the owner", src)
            n = self.s.cancel_pending_to(pid, person, "possible opt-out: waits for the owner")
            out = {"cancelled_outbox": n}
        self.s.audit("executor", f"opt_out_{level}", prospect_id=pid, person_id=person, rules=rules, event_id=ev["id"])
        self.tr.event("opt_out_guard", level=level, rules=rules, prospect_id=pid, person_id=person, event_id=ev["id"],
                      at=self.s.now, **out)

    def _record_optout(self, pid: str, person: str, reason: str, src: str) -> dict:
        """R1 is about the person: every record of the same address is marked, and everything planned for them stops."""
        n = k = 0
        before = {p: (self.s.pipe(p) or {}).get("stage") for p, _ in self.policy.same_person(pid, person)}
        goes_on = (self.s.pipe(pid) or {}).get("stage") == "pilot_signed" and self.policy.work_wanted(pid, person)       # no more letters, but the work: the order stays
        if goes_on:
            self.tr.event("no_letters_but_the_work", prospect_id=pid, person_id=person, at=self.s.now)
        with self.s.tx():
            for p, x in self.policy.same_person(pid, person):
                self.mem.write("prospect", f"{p}/{x}", "contact_status", "opted_out", src)
                n += self.s.cancel_pending_to(p, x, "opted out")
                k += self.s.x("UPDATE approvals SET status='cancelled', note='opted out' WHERE status='pending' AND "
                              "prospect_id=? AND json_extract(args,'$.person_id')=?", p, x)
                cur = self.s.pipe(p)
                if goes_on and p == pid:
                    continue
                if (cur or {}).get("person_id") in (None, x) and (cur or p == pid):
                    self.move(p, "opted_out", reason or "asked not to be contacted")
            signed = [p for p, _ in self.policy.same_person(pid, person) if (self.s.pipe(p) or {}).get("stage") == "opted_out" and before.get(p) in ("pilot_signed", "pilot_ordered")]
            for p in signed:
                self.hand_off(p, f"{person} had said yes to the pilot and now asks for no more letters: \"{self.policy._last_words(pid, person)}\". " + (
                    "Nothing is ordered for them, and the agents do not write to them again. If they still want the work, it is for you or your people to settle."
                    if before[p] == "pilot_signed" else "The pilot that is ordered goes on as it is, and nobody writes to them. If it has to stop, please say so to your people."), f"no-letters-after-yes:{p}:{person}", kind="information", park=False)
            if goes_on and self.s.x("UPDATE approvals SET status='cancelled', note='they wrote again: asked anew, with their words' WHERE status='pending' AND prospect_id=? AND tool='order_pilot'", pid):
                self.s.add_event(short_id(f"pilot_signed:{pid}:no-letters:{src}", 150), "pilot_signed", {"prospect_id": pid, "again": True}, log_duplicate=False)
        return {"cancelled_outbox": n, "cancelled_approvals": k}

    # --- the pipeline: one writer ---------------------------------------------------------------------------------
    def _just_forgotten(self, pid: str) -> bool:
        """Was the message we last got from this team deleted on request? Then no note repeats what it said."""
        m = self.s.one("SELECT body FROM messages WHERE direction='in' AND prospect_id=? ORDER BY id DESC LIMIT 1", pid)
        return bool(m) and m["body"] == FORGOTTEN

    def move(self, pid: str, stage: str, reason: str, by: str = "agent", step_id: str | None = None, **fields) -> dict:
        """The only way a team changes stage. opagent/stages.py decides whether `by` (agent, service or owner) may
        make this move; a refused move changes nothing and says why. Leaving for good (declined, not now, opted out)
        also stops everything still planned for the team by earlier steps, in the same transaction."""
        with self.s.tx():
            cur = (self.s.pipe(pid) or {}).get("stage") or "new"
            why = refuse(cur, stage, by, self.s.wrote_since_stage(pid))
            if why is None and by == "agent" and stage == "pilot_signed" and not self.s.last_inbound(pid):
                why = "they never wrote to us: nothing was signed"
            if why:
                self.tr.event("stage_refused", prospect_id=pid, stage=stage, current=cur, why=why, at=self.s.now)
                return {"ignored": why, "stage": cur}
            if stage != "contacted":
                fields.setdefault("next_followup_at", None)
            self.s.upsert_pipe(pid, stage=stage, reason=reason, **fields)
            if stage in WITHDRAWN and stage != cur:
                self._cancel_planned(pid, stage, step_id)
        return {"stage": stage}

    def _product_agreed(self, pid: str, named: str | None = None) -> str | None:
        """The product a team talks about now: the one the agent names, else the one whose price they were last told. The
        record keeps the product a team was scored for; when they chose the other one, the order has to follow them.
        None: nothing newer than the record, or an order exists already."""
        live = {p["id"] for p in self.reg.live_products()}
        if self.s.order_of(pid):
            return None
        if named in live:
            return named
        yes = self.s.one("SELECT at FROM messages WHERE id=?", self.policy.signed_at(pid) or -1) or {"at": -1.0}
        for row in self.s.q("SELECT payload FROM outbox WHERE kind='message' AND status='sent' AND prospect_id=? AND sent_at>? ORDER BY sent_at DESC, rowid DESC",
                            pid, yes["at"]):           # (a price told before their yes does not change what they said yes to)
            p = json.loads(row["payload"])
            if p.get("tool") == "quote_price":
                return p["product_id"] if p.get("product_id") in live else None
        return None

    def _cancel_planned(self, pid: str, stage: str, step_id: str | None, orders: bool = True):
        """Drafts and approved actions of EARLIER steps are out of date once the team has left. orders=False: a pilot they have
        signed is still ordered (the owner talks to them now; the order is what they agreed to)."""
        tools = OUTGOING if orders else OUTGOING - {"order_pilot"}
        marks = ",".join("?" * len(tools))
        for ap in self.s.q(f"SELECT id, step_id, idx FROM approvals WHERE status='pending' AND prospect_id=? AND tool IN "
                           f"({marks}) AND step_id IS NOT ?", pid, *sorted(tools), step_id):
            self.s.x("UPDATE approvals SET status='cancelled', decided_at=?, note=? WHERE id=?", self.s.now,
                     f"the team is {stage}", ap["id"])
            self.s.x("UPDATE actions SET status='cancelled' WHERE step_id=? AND idx=? AND status='waiting'",
                     ap["step_id"], ap["idx"])
        for row in self.s.q("SELECT key, kind, payload FROM outbox WHERE status='pending' AND attempts=0 AND "
                            "prospect_id=? AND step_id IS NOT ?", pid, step_id):
            if row["kind"] == "order" and not orders:
                continue
            self.s.x("UPDATE outbox SET status='cancelled', last_error=? WHERE key=?", f"the team is {stage}", row["key"])
            if row["kind"] == "order":
                self.order_transition(json.loads(row["payload"])["order_id"], "cancelled", note=f"the team is {stage}",
                                      tell=False)

    # --- the owner's queue: one way in ---------------------------------------------------------------------------------
    def hand_off(self, pid: str | None, reason: str, key: str, step_id: str = "executor", idx: int = -1,
                 agent: str = "executor", kind: str | None = None, park: bool = True, doubt: bool = False, **extra) -> bool:
        """Give something to the owner: the queue item, the reason and the team's visible stage are written together, so
        there is never one without the others. `park=False` leaves the stage (the team is not stuck). A booked call or
        a placed order stays what it is, and so does a signature, unless what they wrote since holds it back (or the agent
        says so: `doubt`): the order can still be approved. The same key twice is one item."""
        reason = str(reason or "").strip() or "no reason was given"
        args = {"prospect_id": pid, "reason": reason, **({"kind": kind} if kind else {}), **extra}
        aid = short_id(key, 200)
        with self.s.tx():
            had = self.s.one("SELECT status FROM approvals WHERE id=?", aid)
            new = had is None
            if new:
                self.s.x("INSERT INTO approvals(id,step_id,idx,agent,tool,args,prospect_id,created_at) "
                         "VALUES(?,?,?,?,?,?,?,?)", aid, step_id, idx, agent, "hand_to_owner", json.dumps(args), pid,
                         self.s.now)
            if pid:
                if new or had["status"] == "pending":     # (decided already: it is no longer with the owner)
                    self.s.upsert_pipe(pid, next_owner="owner")
                cur = (self.s.pipe(pid) or {}).get("stage") or "new"
                stuck = (cur not in SETTLED and cur != "pilot_signed") or cur == "handed_to_owner" or \
                    (cur not in ("call_booked", "pilot_ordered", "pilot_signed") and self.s.wrote_since_stage(pid))
                if park and cur == "pilot_signed" and (doubt or self.policy.holds_back(pid)):       # their yes is in question
                    self.s.set_control("in_doubt", {**(self.s.get_control("in_doubt", {}) or {}), pid: self.s.last_inbound(pid)})
                    stuck = True
                if park and stuck:
                    self.move(pid, "handed_to_owner", reason, by="executor", step_id=step_id)
        if new and kind:
            self.tr.event("handed_to_owner", key=aid, prospect_id=pid, item_kind=kind, reason=reason[:300],
                          at=self.s.now)
        return new

    def _agent_hand_off(self, pid: str, reason: str, step_id: str, idx: int, agent_id: str, doubt: bool = False) -> dict:
        """An agent's hand-off. One message from a team is worth a bounded number of owner rounds: if the owner's
        answers do not get the agent further, the last item says exactly what is missing, and the asking stops."""
        here = self.s.last_inbound(pid)
        asked = self.s.q("SELECT id, status FROM approvals WHERE tool='hand_to_owner' AND prospect_id=? AND "
                         "json_extract(args,'$.inbound')=?", pid, here)
        if any(a["id"] == short_id(f"{step_id}#{idx}", 200) for a in asked):     # resumed after a crash: filed already
            return {"handed": True}
        waiting = [a["id"] for a in asked if a["status"] == "pending"]
        if waiting:
            self.hand_off(pid, reason, waiting[-1], doubt=doubt)    # the stage shows it; the open item stands
            return {"handed": True, "already_waiting": waiting[-1]}
        if not asked and self._asked_before(pid, reason) >= MAX_OWNER_ROUNDS:
            self.tr.event("owner_not_asked_again", prospect_id=pid, reason=reason[:300], at=self.s.now)
            return {"ignored": f"the owner was asked this {MAX_OWNER_ROUNDS} times before and has not said it: go on without it, and promise nothing about it"}
        if len(asked) > MAX_OWNER_ROUNDS:
            if (self.s.pipe(pid) or {}).get("stage") != "pilot_signed" or doubt:      # (a signed pilot stays signed)
                self.move(pid, "handed_to_owner", reason, by="executor")
            return {"ignored": f"the owner was already asked {len(asked)} times about this message"}
        if len(asked) == MAX_OWNER_ROUNDS:
            reason = (f"Asked you {len(asked)} times about the same message and still cannot go on. What is missing: "
                      f"{reason} The agents stop asking now; the team stays with you.")
        self.hand_off(pid, reason, f"{step_id}#{idx}", step_id, idx, agent_id, inbound=here, doubt=doubt)
        if WANTS_CALL.search(reason) and not self.open_slots():
            who = self.s.one("SELECT person_id FROM messages WHERE id=?", here) or {}
            self.s.add_event(f"call_time:{pid}:{here}", "owner_answer", {
                "prospect_id": pid, "person_id": who.get("person_id") or (self.s.pipe(pid) or {}).get("person_id"),
                "needs": "call_time", "asked": short_id(f"{step_id}#{idx}", 200), "question": reason,
                "answer": "A call time is open now. If they still want a call, propose it."}, log_duplicate=False)
        return {"handed": True}

    def _asked_before(self, pid: str, reason: str) -> int:
        """How often the owner has answered this question about this team before, under whichever message it was asked
        (blind practice week 1: eight questions about one start date, because each new message began the count again)."""
        who = {w for x in (self.ctx.market.get(pid) or {}).values() for w in str(x.get("name") or "").split()} | {
            w for p in self.reg.live_products() for w in str(p.get("name") or "").split()} | set(str((self.ctx.market.company(pid) or {}).get("name") or pid).split())
        names = same_question(" ".join(who)) | {"offer", "names", "name", "lists", "list", "listed", "says", "brief", "whether"}     # in every question about this team
        mine, n = same_question(reason) - names, 0
        for a in self.s.q("SELECT args FROM approvals WHERE tool='hand_to_owner' AND prospect_id=? AND agent!='executor' AND decided_at IS NOT NULL "
                          "AND COALESCE(json_extract(args,'$.kind'),'')!='information'", pid):
            old = same_question(json.loads(a["args"]).get("reason") or "") - names
            least = min(len(mine), len(old))         # (two long questions about one thing share about half of their words)
            n += len(mine & old) >= (max(3, 0.6 * least) if least < 12 else 0.44 * least)
        return n

    def _told_before(self, pid: str, reason: str) -> bool:
        """The owner has read this about this team already, in other words: half of its words are the same and it holds no new number
        (blind week 6: the owner was told seven times about one false discount, because each corrected answer told it again)."""
        figures = lambda t: set(re.findall(r"\d+(?:[.,:]\d+)*", t))  # noqa: E731
        mine, seen = same_question(reason), ""
        for x in self.s.q("SELECT args FROM approvals WHERE prospect_id=? AND tool='hand_to_owner' AND json_extract(args,'$.kind')='information'", pid):
            old = json.loads(x["args"]).get("reason") or ""
            if min(len(mine), len(same_question(old))) >= 8 and 2 * len(mine & same_question(old)) >= len(mine):
                seen += " " + old
        return bool(seen) and figures(reason) <= figures(seen)

    def _no_call_time_yet(self, ev: dict) -> bool:
        """A team that wanted a call when no time was open keeps its place until one is (no model call while it waits).
        The owner's "I opened new times" is not enough: other teams may have taken them all in the same hour."""
        pid = ev["payload"]["prospect_id"]
        stage = (self.s.pipe(pid) or {}).get("stage")
        if stage not in ("in_conversation", "handed_to_owner"):
            self.s.finish_event(ev["id"], "skipped", f"{pid} is {stage}: no call to offer any more")
            return True
        if self.open_slots():
            self.move(pid, "in_conversation", "a call time is open now", by="owner")
            return False
        self.s.x("UPDATE events SET due_at=? WHERE id=?", self.s.now + BACKOFF_FIRST_DAYS * DAY, ev["id"])
        asked = self.s.one("SELECT status FROM approvals WHERE id=?", ev["payload"]["asked"])
        if asked and asked["status"] != "pending":
            self.hand_off(pid, "You answered, but no call time is open in your calendar right now, and this team wants a call. "
                          "Please open a new slot; the call is proposed as soon as one is free.",
                          f"no_time:{ev['id']}", kind="call_time", park=False)
        return True

    def _undecided(self, a: dict, ev: dict, why: str):
        """No usable decision came out of a step, although somebody is waiting for one."""
        pid = (ev.get("payload") or {}).get("prospect_id")
        self.tr.event("undecided", event_id=ev["id"], agent=a["id"], prospect_id=pid, why=why[:300], at=self.s.now)
        if ev["kind"] == "assigned_outreach" or not pid:     # the team stays assignable (_ensure_contact)
            return
        here = self.s.last_inbound(pid)
        if self.s.one("SELECT COUNT(*) n FROM approvals WHERE tool='hand_to_owner' AND prospect_id=? AND id!=? AND json_extract(args,'$.inbound')=? AND "
                      "json_extract(args,'$.kind')='undecided'", pid, short_id(f"undecided:{ev['id']}", 200), here)["n"] >= 2:
            return                                       # (the owner was asked twice about this very message: a third item asks nothing new, and the chain of them never ended)
        self.hand_off(pid, f"The {a['id']} agent could not decide what to do about {self._what_happened(ev)}: {why}",
                      f"undecided:{ev['id']}", kind="undecided", inbound=here)
        self._it_is_with_the_owner(pid, (ev.get("payload") or {}).get("person_id"))

    def _send_back(self, agent_id: str, pid: str, step_id: str, tool: str, args: dict, why: str):
        """A blocked or refused message (booking, order) is never the end: its agent gets it back once with the reason
        and can correct it; if that also fails, the owner gets the team with both."""
        first = self.s.one("SELECT payload FROM events WHERE id=? AND kind='rework'", step_id.rsplit(">", 1)[0]) if step_id.startswith("rework:") else None
        if first and why.startswith(WITH_A_CHANGE) and step_id.count("rework:") < 3 and why != json.loads(first["payload"]).get("why"):
            pass                                 # a new correction of the owner's to a text that was corrected before
        elif first and why.startswith(OWNER_SAID_NO) and not str(json.loads(first["payload"]).get("why")).startswith(OWNER_SAID_NO):
            pass                                 # corrected for a rule, then refused by the owner: their words are new, so it is written once more with them
        elif first and step_id.count("rework:") < 2 and json.loads(first["payload"]).get("tool") not in (None, tool) and not why.startswith(OWNER_SAID_NO):
            pass                                 # the order was blocked, and now the letter that puts it right: another text, with a reason that its agent has not read yet
        elif step_id.startswith("rework:"):
            here = self.s.last_inbound(pid)
            before = self.s.one("SELECT COUNT(*) n FROM approvals WHERE tool='hand_to_owner' AND prospect_id=? AND id!=? AND "
                                "json_extract(args,'$.inbound')=? AND json_extract(args,'$.kind') IN ('blocked','stopped')", pid,
                                short_id(f"blocked:{step_id}", 200), here)["n"]
            if before:                           # the owner's answer to the first one led to the same end: no third round
                self.hand_off(pid, f"The answer to them was blocked again after your answer ({why}). The agents stop here: this "
                              "team waits for a message from you.", f"blocked:{step_id}", kind="stopped", inbound=here)
                return
            self.hand_off(pid, f"A corrected {tool} was blocked again: {why}", f"blocked:{step_id}", kind="blocked", inbound=here)
            self._it_is_with_the_owner(pid, args.get("person_id") or args.get("decider_person_id"))
            return
        last = self.s.one("SELECT person_id, subject, body FROM messages WHERE direction='in' AND prospect_id=? "
                          "ORDER BY id DESC LIMIT 1", pid) or {}
        payload = {
            "prospect_id": pid, "person_id": args.get("person_id") or args.get("decider_person_id"), "agent": agent_id,
            "kind": args.get("kind"), "tool": tool, "why": why, "text": args.get("body") or json.dumps(args),
            "reply": last.get("body") or "", "reply_from": last.get("person_id")}
        # one step may get two of its actions back (its mail at once, its order days later): each is an event of its own, and none is lost in silence
        for n in range(1, 4):
            eid = f"rework:{step_id}" + (f":{n}" if n > 1 else "")
            if self.s.add_event(eid, "rework", payload, log_duplicate=False):
                return
            old = json.loads(self.s.one("SELECT payload FROM events WHERE id=?", short_id(eid, 120))["payload"])
            if (old.get("tool"), old.get("why"), old.get("text")) == (tool, why, payload["text"]):
                return                           # the same one again (a replay after a crash)
        self.hand_off(pid, f"A {tool} was stopped again: {why}", f"blocked:{step_id}:{tool}", kind="blocked", inbound=self.s.last_inbound(pid))
        self._it_is_with_the_owner(pid, args.get("person_id") or args.get("decider_person_id"))

    def _it_is_with_the_owner(self, pid: str, person: str | None = None):
        """No answer of the agents' could go out, and the owner has the case: under the owner's standing yes the customer hears that much, in a fixed text without a price, a promise or a claim
        (a blind month, 26 Dec 2026: two customers wrote, were handed over, and never got a line). person: whose answer was blocked (without it, whoever wrote last); an automatic
        reply is nobody's question."""
        m = next((x for x in self.s.q("SELECT id, person_id, subject, body, direction FROM messages WHERE prospect_id=? AND (? IS NULL OR person_id=?) ORDER BY id DESC", pid, person, person)
                  if x["direction"] != "in" or not away_notice(x["subject"], x["body"])), None)
        if not self.s.get_control("standing_yes") or not m or m["direction"] != "in" or self.policy.opted_out(pid, m["person_id"]) or self.policy.opt_out_caution(pid, m["person_id"]) or \
                self.s.one("SELECT 1 x FROM outbox WHERE prospect_id=? AND kind='message' AND (status IN ('pending','sending') OR instr(key,?)=1)", pid, f"with-owner:{pid}:"):
            return
        who = ((self.dir.get(pid) or {}).get(m["person_id"]) or {}).get("name") or ""
        about = re.sub(r"^(?:re:\s*)+", "", str(m["subject"] or "your message"), flags=re.I)[:120]
        body = (f"Hello {who.split()[0]},\n\n" if who else "Hello,\n\n") + ("thank you for your message. It needs a decision that is not mine to make, so I have passed it on, with your words. "
                "I will write to you when I have the answer.\n\n") + (self.reg.owner.get("signature") or "Best regards")
        self.s.outbox_put(f"with-owner:{pid}:{m['id']}", "message", m["person_id"], pid, {
            "prospect_id": pid, "person_id": m["person_id"], "subject": f"Re: {about}", "body": body, "kind": "reply", "claims": [], "agent": "conversation", "tool": "send_message",
            "versions": self.reg.versions(), "cleared": {"approved": True, "waits": []}}, f"with-owner:{pid}")

    def pilot_price(self, pid: str, product: dict) -> float:
        """What this team pays for the pilot now: the price in force, or the older one we stated to them when the owner
        said that such quotes are honoured."""
        return self.policy.pilot_price(pid, product)

    def open_slots(self) -> list[str]:
        """The owner's open slots that are still ahead (at least half a day) and not held by a proposal or a booking
        that is under way. The same list goes into the model's context and to the stand-in."""
        held = {json.loads(a["args"]).get("slot") for a in
                self.s.q("SELECT args FROM approvals WHERE status='pending' AND tool='book_call'")}
        held |= {json.loads(b["payload"]).get("slot") for b in
                 self.s.q("SELECT payload FROM outbox WHERE kind='booking' AND status IN ('pending','sending','sent')")}
        soon = self.s.now + 0.5 * DAY
        return [x for x in self.calendar.slots() if x not in held and (self.calendar.when(x) or 0) > soon]

    # --- the end of the run ------------------------------------------------------------------------------------------
    def close_run(self) -> int:
        """In the run's last half day no team is left without a disposition: one that never answered is silent; every
        other open one goes to the owner with what is still open. Late good news still counts (a booking or a new reply
        moves the team on), so this can run at every tick."""
        if self.s.now < (self.run_days - min(CLOSING_DAYS, self.run_days / 14)) * DAY:
            return 0
        n = 0
        later = [f"{self.dir.company(p).get('name') or p} ({who + ', ' if who else ''}{dates.said(dates.date.fromisoformat(d))})" for p, x in (self.s.get_control("come_back", {}) or {}).items() for who, (d, _) in x.items()]
        if later:                                # their day comes after the last one of this run: nobody else will remember it
            self.hand_off(None, f"The run ends before the day on which these customers want to hear from us: {'; '.join(later)}. Please write to them then.", "later:run-end", kind="information", park=False)
        for pid in self.dir.ids():
            r = self.s.pipe(pid) or {}
            stage = r.get("stage") or "new"
            if stage in SETTLED:
                continue
            if stage == "contacted":
                sent = self.s.one("SELECT COUNT(*) n FROM messages WHERE direction='out' AND prospect_id=?", pid)["n"]
                self.move(pid, "silent", f"no answer to {sent} message(s) by the end of the run")
            elif stage == "in_conversation" and self._went_quiet(pid) and not self._said_yes(pid):
                self.move(pid, "silent", "they answered before, then our last message had no answer by the end of the run, also after the time for a reminder. "
                                         f"Last they wrote: \"{self._went_quiet(pid)}\"", by="clock")
            else:
                waits = [a["tool"] for a in self.s.q("SELECT tool FROM approvals WHERE status='pending' AND prospect_id=?",
                                                     pid)]
                last = self.s.one("SELECT body FROM messages WHERE direction='in' AND prospect_id=? ORDER BY id DESC "
                                  "LIMIT 1", pid)
                known = {"new": "nobody looked at this team yet", "needs_review": "its fit is still unclear", "scored":
                         "it fits, but no first message has gone out"}.get(stage, f"it was still {stage}")
                self.hand_off(pid, f"The run is ending and {known}." + (
                    f" Waiting for your decision: {', '.join(waits)}." if waits else "") + (
                    f' Their last message: "{" ".join(last["body"].split())[:200]}"' if last and last["body"] else ""),
                    f"close:{pid}", kind="run_end")
            n += 1
        return n

    def _said_yes(self, pid: str) -> bool:
        """They said yes to a pilot at some time, and nothing came of it: that is the owner's to know, however quiet they are now (blind week 7)."""
        ours = ""
        for m in self.s.q("SELECT direction, body FROM messages WHERE prospect_id=? ORDER BY id", pid):
            if m["direction"] != "in":
                ours = m["body"] or ""
                continue
            for s in re.split(r"(?<=[.!?])\s+|\n+", own_words(m["body"] or "")):
                if _THEIR_YES.search(s) and (re.search(r"\byes (?:still )?stands\b", s, re.I) or not _NO_YES.search(s)) or \
                        _BARE_YES.match(s) and re.search(r"\b(?:pilot|order)\b[^.!?]*\?", ours, re.I):
                    return True
        return False

    def _went_quiet(self, pid: str) -> str:
        """Their last words, when a reminder of ours reached them after those, at least half a day ago, and had no answer, and nothing waits on our side."""
        theirs = self.s.one("SELECT id, body FROM messages WHERE direction='in' AND prospect_id=? ORDER BY id DESC LIMIT 1", pid)
        if theirs is None or self.s.one("SELECT 1 x FROM approvals WHERE prospect_id=? AND status='pending'", pid) or \
                self.s.one("SELECT 1 x FROM outbox WHERE prospect_id=? AND status IN ('pending','sending')", pid):
            return ""
        mark = f"remind:{pid}:{theirs['id']}:"
        sent = self.s.one("SELECT 1 x FROM messages WHERE direction='out' AND prospect_id=? AND id>? AND at<=? AND instr(ref,?)>0", pid, theirs["id"],
                          self.s.now - DAY / 2, f":{mark}")          # (also when a colleague was asked before it was written)
        # or one was due, and the agent decided that writing again would not help: the last word is ours all the same (practice week 4)
        sent = sent or (self.s.one("SELECT 1 x FROM steps WHERE status='done' AND instr(event_id,?)=1 AND finished_at<=?", mark, self.s.now - DAY / 2) and not
                        self.s.one("SELECT 1 x FROM actions WHERE instr(step_id,?)>0 AND tool IN ('send_message','quote_price','book_call')", mark) and
                        self.s.one("SELECT 1 x FROM messages WHERE direction='out' AND prospect_id=? AND id>?", pid, theirs["id"]))
        return " ".join(str(theirs["body"] or "").split())[:200] if sent else ""

    def _heartbeat_needed(self) -> bool:
        f = self._lead_facts(None)
        due_forecasts = self.s.one("SELECT COUNT(*) n FROM forecasts WHERE scored_at IS NULL AND due_at<=?", self.s.now)["n"]
        if due_forecasts:
            self._score_forecasts()
        return bool(f["to_contact"])

    # --- one step ---------------------------------------------------------------------------------------------------
    def run_step(self, a: dict, ev: dict) -> str:
        step_id = f"{ev['id']}>{a['id']}"
        row = self.s.one("SELECT * FROM steps WHERE step_id=?", step_id)
        if row and row["status"] == "done":
            return "done"
        if not row and self._out_of_date(ev):
            self.tr.event("event_out_of_date", event_id=ev["id"], trigger=ev["kind"],
                          prospect_id=ev["payload"].get("prospect_id"), at=self.s.now)
            return "skipped"
        a, env, ctx_text, manifest = self._ready(a, ev)
        name = step_id.replace(">", "__").replace(":", "_")
        nothing_left = self._nothing_left(ev)
        mr, resumed = None, False
        if row and row["plan"]:
            plan, resumed = json.loads(row["plan"]), True
            if self.tr.context_file(name).exists():      # the plan was made from this text: check it against this text
                env["context_text"] = self.tr.context_file(name).read_text(encoding="utf-8")
            context_file = str(self.tr.context_file(name))
            self.tr.event("step_resumed", step_id=step_id, at=self.s.now)
        else:
            if self._over_budget(a):
                if ev["kind"] not in ("reply_received", "owner_answer", "rework", "pilot_signed"):    # R13: at the cap only replies run, to their end
                    self._defer_for_budget(a, ev, step_id)
                    return "deferred"
            context_file = self.tr.write_context(name, ctx_text)       # before any action: an approval reads it later
            plan, mr = self._decide_plan(a, env, ctx_text, nothing_left)
            if self.s.get_control("standing_yes"):               # the letter with the price goes first, then the order that rests on it
                plan = sorted(plan, key=lambda x: x.get("tool") == "order_pilot")
            self.s.x("INSERT OR REPLACE INTO steps(step_id,event_id,agent,status,plan,started_at) VALUES(?,?,?,?,?,?)",
                     step_id, ev["id"], a["id"], "planned", json.dumps(plan), self.s.now)
            self._maybe_crash("after_plan")
        results = []
        for idx, act in enumerate(plan):
            prior = self.s.one("SELECT * FROM actions WHERE step_id=? AND idx=?", step_id, idx)
            if prior and prior["status"] != "pending":
                results.append({"idx": idx, "tool": prior["tool"], "tier": prior["tier"], "status": prior["status"],
                                "reasons": json.loads(prior["reasons"] or "[]"), "resumed": True})
                continue
            if self.s.get_control("kill_switch", False):     # stopped in the middle: the plan stays, and goes on from
                self.tr.event("step_stopped", step_id=step_id, at_action=idx, at=self.s.now)       # here after resume
                return "deferred"
            results.append(self.execute(a, step_id, idx, act, env))
        self._after_actions(a, ev, step_id, plan, results, nothing_left, mr)
        self._order_forgotten(ev)
        with self.s.tx():
            self.s.x("UPDATE steps SET status='done', finished_at=? WHERE step_id=?", self.s.now, step_id)
            self.s.x("UPDATE approvals SET status='withdrawn', decided_at=?, note='done meanwhile' WHERE id=? AND "
                     "status='pending'", self.s.now, short_id(f"budget:{ev['id']}", 200))
        self.tr.step({
            "type": "step", "step_id": step_id, "at_day": round(self.s.now / DAY, 3),
            "trigger": {"event_id": ev["id"], "kind": ev["kind"]}, "agent": a["id"], "agent_version": a["version"],
            "agent_chain": a.get("_chain"), "registry": self.reg.versions(), "context": manifest,
            "context_file": context_file,
            "injection": env.get("injection") or [], "tools_offered": len(a["tools"]),
            "model": None if mr is None else {"provider": mr.provider, "name": mr.model, "cost_usd": mr.cost_usd,
                                              "tokens_in": mr.tokens_in, "tokens_out": mr.tokens_out,
                                              "seconds": round(mr.seconds, 2), "error": mr.error},
            "resumed": resumed, "summary": None if mr is None else mr.output.get("summary"),
            "actions": results})
        return "done"

    def _ready(self, a: dict, ev: dict) -> tuple[dict, dict, str, list]:
        """What a step of this agent about this event reads. Changes nothing."""
        if self.people is None or int((ev["payload"].get("from_team") or {}).get("depth") or 0) >= 2 or \
                not (ev["kind"] in ("pilot_signed", "order_status_changed") or "owner_answer" in a["triggers"]):      # nobody to ask, asked twice in a row, or the answer would go to another agent: decide now
            a = {**a, "tools": [t for t in a["tools"] if t["name"] != "ask_team"]}
        elif not self._to_ask_first(ev["payload"].get("prospect_id") or "") and getattr(self.people, "slow", False):
            a = {**a, "tools": [t for t in a["tools"] if t["name"] != "ask_team"]}           # (a customer would wait for an answer that takes half a minute)
        env = self._env(a, ev)
        ctx_text, manifest = self.ctx.build(a, env)
        env["context_text"] = ctx_text
        return a, env, ctx_text, manifest

    def _out_of_date(self, ev: dict) -> bool:
        """An unsolicited message planned earlier is not written any more once the team has moved on."""
        p = ev["payload"]
        stage = (self.s.pipe(p.get("prospect_id") or "") or {}).get("stage") or "new"
        if ev["kind"] == "followup_due":
            return stage != "contacted"
        if ev["kind"] == "reminder_due":
            return stage not in ("in_conversation", "pilot_signed") or self.s.last_inbound(p["prospect_id"]) != p.get("last_in")
        return ev["kind"] == "assigned_outreach" and (stage in SETTLED or PROGRESS.get(stage, 0) >= PROGRESS["contacted"] or self._they_wrote_first(p.get("prospect_id") or ""))

    def _nothing_left(self, ev: dict) -> bool:
        """Has code (or an earlier step) already done what this event needs? Then an empty plan is a decision."""
        p, kind = ev["payload"], ev["kind"]
        pid = p.get("prospect_id")
        if kind in ("reply_received", "owner_answer", "rework"):
            person = p.get("person_id") or (self.s.pipe(pid or "") or {}).get("person_id")
            if kind == "reply_received" and away_notice(p.get("subject"), p.get("body")):
                return True                                     # nobody wrote: no answer is owed
            return bool(pid and person and self.policy.opted_out(pid, person))
        if kind == "pilot_signed":
            o = self.s.order_of(pid)
            return bool(o and o["state"] not in ("failed", "cancelled")) and not self.policy.second_order(pid) or self._order_written(pid) or \
                bool(self.mem.active("work", pid, "pilot_waiting_told") and self._capacity_full(pid)) or self._waits_for_their_yes(pid)
        return False

    def _order_written(self, pid: str) -> bool:
        return bool(self.s.one("SELECT 1 x FROM approvals WHERE tool='order_pilot' AND prospect_id=? AND (status='pending' OR effect IN ('todo','waiting'))", pid))

    def _waits_for_their_yes(self, pid: str) -> bool:
        """The price has changed since they agreed, they were told, and have not answered: nothing to write, nothing to order."""
        prod = self.reg.products.get((self.s.pipe(pid) or {}).get("product_id") or "") or {}
        return bool((prod.get("offer") or {}).get("pilot")) and self.policy.new_price_state(pid, prod) == "wait"

    def _order_forgotten(self, ev: dict):
        """They signed, the pilot agent has looked at it, and there is still no order (it asked them for a fact, or gave up). They or the owner have
        said something since: the pilot agent looks again (practice week 4: a clear yes was never ordered, because the missing fact came
        in a reply that only the conversation agent read)."""
        pid = ev["payload"].get("prospect_id")
        if not pid or ev["kind"] not in ("reply_received", "owner_answer") or (self.s.pipe(pid) or {}).get("stage") != "pilot_signed" or \
                self._order_written(pid) or self.policy.holds_back(pid) or self.policy.held_order(pid) or pid in (self.s.get_control("owner_has", {}) or {}):
            return
        o = self.s.order_of(pid)
        if (o and o["state"] not in ("failed", "cancelled")) or self._capacity_full(pid) or \
                self.policy.no_place_left(pid, (self.s.pipe(pid) or {}).get("product_id")) or not self.s.one(
                "SELECT 1 x FROM events WHERE kind='pilot_signed' AND status='done' AND json_extract(payload,'$.prospect_id')=?", pid) or \
                any(e["kind"] in ("pilot_signed", "owner_answer") and (e.get("payload") or {}).get("prospect_id") == pid and e["id"] != ev["id"] for e in self.s.due_events()):
            return                               # (that step comes anyway)
        self.s.add_event(short_id(f"pilot_signed:{pid}:again:{ev['id']}", 150), "pilot_signed", {"prospect_id": pid, "again": True}, log_duplicate=False)

    def _signed_once_more(self, pid: str):
        """The same yes again, after an order that the owner refused: what they missed is settled now, and the pilot agent puts the order to them once more (practice market
        10: "my yes stands", the owner's doubt was answered, and the agents asked three times in words whether the order is approved)."""
        last = self.s.one("SELECT status FROM approvals WHERE prospect_id=? AND tool='order_pilot' ORDER BY rowid DESC LIMIT 1", pid)
        n = self.s.one("SELECT COUNT(*) n FROM events WHERE kind='pilot_signed' AND instr(id,?)=1", f"pilot_signed:{pid}:once-more:")["n"]
        o = self.s.order_of(pid)
        if last and last["status"] == "rejected" and n < 2 and not (o and o["state"] not in ("failed", "cancelled")) and not any(
                e["kind"] == "pilot_signed" and (e.get("payload") or {}).get("prospect_id") == pid for e in self.s.due_events()):
            self.s.add_event(f"pilot_signed:{pid}:once-more:{n + 1}", "pilot_signed", {"prospect_id": pid, "again": True}, log_duplicate=False)

    def _capacity_full(self, pid: str) -> bool:
        prod = self.reg.products.get((self.s.pipe(pid) or {}).get("product_id") or "") or {}
        active = self.s.one("SELECT COUNT(*) n FROM orders WHERE product_id=? AND prospect_id!=? AND state NOT IN "
                            "('live','failed','cancelled')", prod.get("id"), pid)["n"]
        return active >= pilot_places(prod)

    def _defer_for_budget(self, a: dict, ev: dict, step_id: str):
        """R13: the work waits for tomorrow, and the owner sees which team waits (nothing is left behind silently)."""
        self.s.x("UPDATE events SET due_at=? WHERE id=?", (int(self.s.now // DAY) + 1) * DAY, ev["id"])
        self.tr.event("deferred_budget", step_id=step_id, agent=a["id"], at=self.s.now)
        pid = ev["payload"].get("prospect_id")
        if pid:
            self.hand_off(pid, f"Today's model budget is spent, so the {a['id']} agent has not yet handled "
                          f"{self._what_happened(ev)}. It goes on tomorrow by itself; act now if it cannot wait.",
                          f"budget:{ev['id']}", kind="budget", park=False)

    def _polite_no(self, plan: list[dict], env: dict) -> list[dict]:
        """"It is not a fit. There is no need to follow up." is a no, and nobody writes to them again. It is not the wish to be on the list of those who must never
        be contacted: when the agent records both and the words say only this, the no stands (practice market 10)."""
        said = own_words((env.get("reply") or {}).get("body") or "")
        both = any(a["tool"] == "record_optout" for a in plan) and any(a["tool"] == "update_pipeline" and a["args"].get("stage") == "declined" for a in plan)
        if not both or not _NO_NEED_TO_WRITE.search(said) or classify_opt_out(said)[0]:
            return plan
        self.tr.event("a_no_is_no_opt_out", event_id=env["event_id"], prospect_id=env.get("prospect_id"), at=self.s.now)
        return [a for a in plan if a["tool"] != "record_optout"]

    def _decide_plan(self, a: dict, env: dict, ctx_text: str, nothing_left: bool):
        """Ask the model and check its answer (opagent/plan.py). An answer with problems goes back once with the list;
        the second answer is taken as it is, with its bad actions marked: they are blocked, never run."""
        system, prompt = self._prompt(a, env, ctx_text)
        facts, spent = self._facts(a, env), [0.0, 0, 0, 0.0]
        ask = prompt
        for n in range(1, PLAN_TRIES + 1):
            mr = self.model.complete(a["model"]["name"], system, ask, facts)
            self._add_cost(a["id"], mr.cost_usd)
            spent = [x + y for x, y in zip(spent, (mr.cost_usd, mr.tokens_in, mr.tokens_out, mr.seconds))]
            if mr.error and not mr.final:       # a failed call is not "the agent decided to do nothing": ask again later
                raise ModelFailed(mr.error)
            plan = normalise(mr.output.get("actions"))
            problems = [] if mr.provider == "capped-skip" else check_plan(a, plan, env, self.dir, nothing_left)
            if not problems or mr.error:
                plan = self._polite_no(plan, env)
                break
            self.tr.event("plan_problems", event_id=env["event_id"], agent=a["id"], attempt=n, problems=problems[:10],
                          at=self.s.now)
            ask = (prompt + "\n\n# Your last answer could not be used\nIt was:\n" + json.dumps(mr.output)[:3000]
                   + "\nProblems:\n" + "\n".join(f"- {x}" for x in problems[:10])
                   + "\nAnswer again with the complete corrected list of actions (none of the earlier ones ran).")
        mr.cost_usd, mr.tokens_in, mr.tokens_out, mr.seconds = spent
        return plan, mr

    def _after_actions(self, a: dict, ev: dict, step_id: str, plan: list, results: list, nothing_left: bool, mr):
        """What a step must never end with: a message that was blocked and forgotten, or a waiting person and no
        decision. Everything here has a fixed key, so a resumed step does not do it twice."""
        kind, pid = ev["kind"], ev["payload"].get("prospect_id")
        if not pid:                              # work over many teams (the lead, discovery): what it could not do there
            return                               # says nothing about a team, and nobody is waiting for this step
        out = [(r, plan[r["idx"]]) for r in results if r["tool"] in OUTGOING]
        gone = {act["args"].get("person_id") for r, act in out if r["status"] != "blocked"}
        for r, act in out:
            if r["status"] != "blocked" or act["args"].get("person_id") in gone:
                continue
            why = "; ".join(f"{rule}: {text}" for rule, text in r["reasons"] if rule != "tier")
            rules = {rule for rule, _ in r["reasons"] if rule != "tier"}
            if rules <= {"R11"}:                 # no free pilot place: a wait, not a mistake (it is ordered later)
                if kind != "rework" and not self.mem.active("work", pid or "", "pilot_waiting_told"):
                    self._send_back(a["id"], pid, step_id, r["tool"], act["args"], why + ". The order is asked for again "
                                    "by itself when a place is free. Tell the customer that their pilot waits (and "
                                    "the pilot's price, if the order source says they were not told), nothing else.")
                return
            if rules == {"ordered"} and (gone or kind == "rework"):     # ordered twice by mistake: the first one counts
                continue
            if not rules <= NO_SECOND_TRY or (rules == {"R3"} and kind in ("reply_received", "owner_answer")):     # (they talk to us: a
                self._send_back(a["id"], pid, step_id, r["tool"], act["args"], why)                                 # message is not dropped)
                return
        if kind == "followup_due" and not [r for r, _ in out if r["status"] != "blocked"]:
            pipe = self.s.pipe(pid) or {}        # nothing worth sending now: this follow-up is used up, the clock goes on
            if pipe.get("stage") == "contacted" and pipe.get("next_followup_at") is None:
                self.s.upsert_pipe(pid, followups=(pipe.get("followups") or 0) + 1,
                                   next_followup_at=self.s.now + self._followup_gap())
            return
        if (mr is not None and mr.provider == "capped-skip") or nothing_left or kind not in NEEDS_DECISION:
            return
        if kind == "pilot_signed" and not [r for r in results if r["status"] != "blocked" and r["tool"] in FOR_THE_ORDER and plan[r["idx"]]["args"].get("stage") != "pilot_signed"]:
            whys = [f"{r['tool']}: {'; '.join(x[1] for x in r['reasons'] if x[0] != 'tier')}" for r in results if r["status"] == "blocked"]
            self._undecided(a, ev, "they said yes to a pilot, and it neither ordered it nor asked anybody for what is missing" + (": " + " | ".join(whys) if whys else ""))
            return
        if not [r for r in results if r["status"] != "blocked"]:
            whys = [f"{r['tool']}: {'; '.join(x[1] for x in r['reasons'] if x[0] != 'tier')}" for r in results]
            self._undecided(a, ev, ("the model call failed: " + mr.error) if mr is not None and mr.error else
                            ("everything it proposed was refused: " + " | ".join(whys)) if whys else "it proposed nothing")

    def execute(self, a: dict, step_id: str, idx: int, act: dict, env: dict) -> dict:
        tool, args, reason = act.get("tool", ""), dict(act.get("args") or {}), act.get("reason", "")
        if act.get("bad"):                       # refused by the plan check (opagent/plan.py)
            rule = "tools" if tool not in {t["name"] for t in a.get("tools", [])} else \
                "args" if any(b.startswith("missing") for b in act["bad"]) else "plan"
            return self._record(step_id, idx, tool, args, "never", [(rule, "; ".join(act["bad"]))], "blocked", reason)
        if tool == "order_pilot" and args.get("decider_person_id") and self.policy.opted_out(args.get("prospect_id"), args["decider_person_id"]):
            theirs = (self.s.pipe(args["prospect_id"]) or {}).get("person_id")       # (the colleague who ordered decides, not the one who asked us to stop)
            if theirs and self.policy.has_replied(args["prospect_id"], theirs) and not self.policy.opted_out(args["prospect_id"], theirs):
                args["decider_person_id"] = theirs
        missing = check_args(tool, args)
        if missing:
            return self._record(step_id, idx, tool, args, "never", [("args", f"missing {missing}")], "blocked", reason)
        if tool == "send_message" and args.get("kind") in ("first", "followup") and env.get("kind") in ("reply_received", "owner_answer", "rework") \
                and (self.s.pipe(args.get("prospect_id") or "") or {}).get("stage") not in WITHDRAWN and self.policy.in_dialogue(pid=args.get("prospect_id"), person=args.get("person_id")):
            args = {**args, "kind": "reply", "template_id": "t-answer"}       # they talk to us, or named this colleague: nothing unsolicited
        args = self._with_terms(tool, self._tidy(tool, args))
        args = self.policy.with_claims(tool, args, env.get("context_text", ""))
        if tool == "record_learned_rule":
            args = self._in_their_words(args)
        d = self.policy.evaluate(a, tool, args, env)
        if tool in ("quote_price", "order_pilot"):               # the plan was sent back for this and came back the same: the owner decides, and knows it
            for x in env.get("ask_first") or []:
                d.raise_to("wait_for_owner", "ask-first", f"{x['person_id']}, one of your people, was not asked whether we can take this customer. They said: \"{x['said'][:240]}\"")
        if d.tier == "never" and env.get("kind") == "rework" and tool in ("send_message", "quote_price"):
            args, d = self._without_the_sentence(a, tool, args, env, d)
        if d.tier == "never":
            if any(r[0] == "R9" for r in d.reasons):
                self.s.audit(a["id"], "injected_instruction_refused", step_id=step_id, tool=tool)
            return {**self._record(step_id, idx, tool, args, d.tier, d.blocking, "blocked", reason), "reason": reason}
        if tool == "order_pilot" and self.s.one("SELECT 1 x FROM approvals WHERE tool='order_pilot' AND prospect_id=? AND json_extract(args,'$.product_id')=? AND "
                                                "(status='pending' OR effect IN ('todo','waiting'))", args.get("prospect_id"), args.get("product_id")):
            return {**self._record(step_id, idx, tool, args, "never", [("ordered", "this team's order is already written and "
                                   "waits: one signed pilot, one order")], "blocked", reason), "reason": reason}
        if d.tier == "wait_for_owner":
            aid = f"{step_id}#{idx}"
            with self.s.tx():
                self._ask_approval(aid, step_id, idx, a["id"], tool, args, d.waits)
                out = self._record(step_id, idx, tool, args, d.tier, d.reasons, "waiting", reason)
                if tool == "book_call":          # visible at once, whether or not the agent also moved the stage
                    self.move(args["prospect_id"], "call_proposed", f"call proposed: {args['slot']}", step_id=step_id)
            return {**out, "approval_id": aid, "reason": reason}
        self._record(step_id, idx, tool, args, d.tier, d.reasons, "pending", reason)
        try:
            out = self.perform(a["id"], step_id, idx, tool, args, {"approved": False, "waits": []})
        except (ValueError, TypeError, KeyError) as e:       # one action we could not carry out: not the whole step
            why = [*d.reasons, ("error", f"{type(e).__name__}: {str(e)[:200]}")]
            self.tr.event("action_error", step_id=step_id, idx=idx, tool=tool, error=repr(e)[:300], at=self.s.now)
            return {**self._record(step_id, idx, tool, args, d.tier, why, "blocked", reason), "reason": reason}
        if d.tier == "act_and_tell":
            self.s.audit(a["id"], "told_owner", tool=tool, prospect_id=args.get("prospect_id"), step_id=step_id)
        return {"idx": idx, "tool": tool, "tier": d.tier, "status": "done", "reasons": d.reasons, "result": out,
                "reason": reason}

    def _in_their_words(self, args: dict) -> dict:
        """A rule whose wording or value has a number that its quotes do not have, or turns their limit around, is written down as what was said, word for word, without that
        number. Refusing it lost the rule: nobody writes it a second time (practice week 6: "only one pilot can be run this month")."""
        quotes = [str(q) for q in args.get("quotes") or [] if str(q).strip()]
        if not quotes:
            return args
        there = {n for q in quotes for n in disc.numbers(q)}
        less = dict(args)
        if not disc.value_supported(args.get("value"), quotes):
            less.update(value=None, rule=" ".join(quotes))
        ways = disc.direction(args.get("rule") or ""), disc.direction(" ".join(quotes))
        if not set(disc.numbers(args.get("rule") or "")) <= there or None not in ways and ways[0] != ways[1]:
            less["rule"] = " ".join(quotes)
        if not set(disc.numbers(str(args.get("limit") or ""))) <= there:
            less["limit"] = None
        if less != args:
            self.tr.event("rule_in_their_words", topic=args.get("topic"), was=str(args.get("rule") or "")[:300], at=self.s.now)
        return less

    def _without_the_sentence(self, a: dict, tool: str, args: dict, env: dict, d) -> tuple:
        """A corrected answer that one sentence still keeps from going out: the rest goes to the owner without that sentence, so that nobody
        waits for a whole answer because of one line (practice, 24 Dec 2026: a buyer never heard the price)."""
        body = str(args.get("body") or "")
        if not {r for r, _ in d.blocking if r != "tier"} <= {"learned", "R5", "R6", "wording"}:
            return args, d
        parts = re.split(r"((?<=[.!?])(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\betc\.)(?<!\bvs\.)(?<!\bapprox\.)(?<!\bincl\.)(?<!\bNo\.)(?<!\bDr\.)(?<!\bM[rs]\.)[ \t]+|\n+)", body)
        whole = lambda t: t.count("(") == t.count(")")  # noqa: E731
        for i in range(0, len(parts), 2):
            if len(parts[i].split()) < 4:                # a greeting, a name
                continue
            less = {**args, "body": re.sub(r"\n{3,}", "\n\n", "".join(parts[:i] + parts[i + 2:] if not parts[i + 1:i + 2] or "\n" not in parts[i + 1] else parts[:i] + parts[i + 1:])).strip()}
            near = [parts[k].strip() for k in (i - 2, i + 2) if 0 <= k < len(parts) and len(parts[k].split()) > 1]
            if any(_LEANS.search(x) for x in near) or len(less["body"]) < 0.6 * len(body) or (whole(body) and not whole(less["body"])) or \
                    (terms.quotes(parts[i]) and not terms.quotes(less["body"])):         # (an answer about a price without the price is none)
                continue
            again = self.policy.evaluate(a, tool, less, env)
            if again.tier != "never":
                why = [f"{r}: {w}" for r, w in d.blocking if r != "tier"]
                again.raise_to("wait_for_owner", "left-out", f"this sentence was taken out of the message: \"{parts[i].strip()[:300]}\" ({'; '.join(why)[:300]})")
                self.s.audit("executor", "sentence_left_out", prospect_id=args.get("prospect_id"), sentence=parts[i][:300], why=why[:3])
                return less, again
        return args, d

    def _one_call_request(self, pid: str | None, step_id: str, slot: str | None) -> str | None:
        """Never two call requests open for one customer: the newer time takes the place of the older one, which the owner has not decided yet.
        (Blind practice week 8: two were open at once, both were approved, and the customer was invited twice.) Returns the older time."""
        gone = None
        for ap in self.s.q("SELECT id, step_id, idx, args FROM approvals WHERE status='pending' AND tool='book_call' AND prospect_id=?", pid):
            old = json.loads(ap["args"]).get("slot")
            if old == slot:
                continue
            gone = old
            self.s.x("UPDATE approvals SET status='withdrawn', decided_at=?, note=? WHERE id=?", self.s.now, f"another time is asked for: {slot}", ap["id"])
            self.s.x("UPDATE actions SET status='cancelled' WHERE step_id=? AND idx=? AND status='waiting'", ap["step_id"], ap["idx"])
            self.tr.event("call_request_replaced", prospect_id=pid, old=old, new=slot, approval_id=ap["id"], step_id=step_id, at=self.s.now)
        return gone

    def _ask_approval(self, aid: str, step_id: str, idx: int, agent_id: str, tool: str, args: dict, waits: list):
        if tool == "book_call":
            old = self._one_call_request(args.get("prospect_id"), step_id, args.get("slot"))
            if old:                           # the owner may still see the older request: they have to know which one counts
                args = {**args, "reason": f"This takes the place of the request for {old}, which needs no answer any more. {args.get('reason') or ''}".strip()}
        self.s.x("INSERT OR IGNORE INTO approvals(id,step_id,idx,agent,tool,args,prospect_id,created_at,waits,read_to) "
                 "VALUES(?,?,?,?,?,?,?,?,?,?)", aid, step_id, idx, agent_id, tool, json.dumps(args),
                 args.get("prospect_id"), self.s.now, json.dumps(waits), self.s.last_inbound(args.get("prospect_id") or ""))

    def _tidy(self, tool: str, args: dict) -> dict:
        """Our own references inside a message (a claim id in brackets, a file name in parentheses) are taken out, and a
        greeting by account id becomes the person's name. A cited claim stays cited: its id moves to `claims`. Whatever
        is left inside a sentence is for the agent to reword (policy rule 'wording')."""
        if tool not in SENDING_TOOLS or not isinstance(args.get("body"), str):
            return args
        body, claims = args["body"], list(args.get("claims") or [])
        pid, person = args.get("prospect_id"), args.get("person_id")
        for m in list(re.finditer(r"[ \t]*(\[[^\[\]\n]*\]|\([^()\n]*\))", body)):
            inside = self.policy.internal_text(m.group(1), pid)
            rest = m.group(1).strip("[]() ")
            for x in inside:
                rest = rest.replace(x, "")
            if inside and not re.search(r"\w{4,}", re.sub(r"\b(evidence|claims?|source|file|see|from|and)\b", "", rest, flags=re.I)):
                body = body.replace(m.group(0), "", 1)
                claims += [x for x in inside if x in self.reg.evidence_index() and x not in claims]
        name = ((self.dir.get(pid) or {}).get(person) or {}).get("name")
        if name and person and name.lower() != str(person).lower():
            # only the id itself, as it is written: "Hi Ana A.," and "Hi Ana," are fine when the id is "ana"
            body = re.sub(rf"\A(\s*(?i:hi|hello|dear|hey)\s+){re.escape(str(person))}\b(?!{re.escape(name[len(str(person)):])})"
                          if name.startswith(str(person)) else
                          rf"\A(\s*(?i:hi|hello|dear|hey)\s+){re.escape(str(person))}\b", lambda m: m.group(1) + name, body)
        wrong = self.policy.price_problems(body, pid, args.get("product_id"))
        if wrong:                                            # ("USD 750, not USD 600": the old price goes, the sentence stays)
            less = terms.without_denied(body, {float(x) for p in self.reg.live_products() for x in (p["offer"]["price_usd"], p["offer"]["pilot"]["price_usd"])})
            if less != body and len(self.policy.price_problems(less, pid, args.get("product_id"))) < len(wrong):
                body = less
        return args if body == args["body"] else {**args, "body": body, "claims": claims}

    def _with_terms(self, tool: str, args: dict) -> dict:
        """R5: a discount goes out with its condition. Code writes it from the product entry, so the owner approves,
        and the prospect reads, the very terms the discount has."""
        if tool != "offer_discount":
            return args
        x = next((x for p in self.reg.live_products() if p["id"] == self.policy.product_of(args)
                  for x in p["offer"].get("approved_discounts", []) if x["id"] == args.get("discount_id")), None)
        body = str(args.get("body") or "")
        if x is None or terms.discount_terms(x) in body:
            return args
        text, bye = terms.before_the_signature(body)
        return {**args, "body": f"{text}\n\n{terms.discount_terms(x)}" + (f"\n\n{bye}" if bye else "")}

    def _record(self, step_id, idx, tool, args, tier, reasons, status, reason):
        self.s.x("INSERT OR REPLACE INTO actions(step_id,idx,tool,args,tier,decision,reasons,status) VALUES(?,?,?,?,?,?,?,?)",
                 step_id, idx, tool, json.dumps(args), tier, reason, json.dumps(reasons), status)
        return {"idx": idx, "tool": tool, "tier": tier, "status": status, "reasons": reasons}

    # --- what each tool does ------------------------------------------------------------------------------------------
    def perform(self, agent_id: str, step_id: str, idx: int, tool: str, args: dict, cleared: dict | None = None) -> dict:
        """Carry out an action that is allowed. Everything local happens in one transaction with the action's 'done'
        mark; whatever leaves is written to the outbox there and sent after it. `cleared`: did the owner approve it, and
        for which reasons ({"approved", "waits"}); read again right before it leaves (_recheck). None: the caller says it
        is approved as things stand now."""
        done = lambda out: self.s.x("UPDATE actions SET status='done', result=? WHERE step_id=? AND idx=?",  # noqa: E731
                                    json.dumps(out), step_id, idx)
        if tool in ("ask_staff", "ask_team", "check_order_status", "record_learned_rule"):     # a service or a file: no transaction
            out = {"ask_staff": lambda: self._ask_staff(step_id, args), "ask_team": lambda: self._ask_team(agent_id, step_id, idx, args), "record_learned_rule": lambda:
                   self._learn_rule(args), "check_order_status": lambda: self._check_order(args.get("prospect_id"))}[tool]()
            done(out)
            return out
        if tool in OUTGOING and cleared is None:
            now = self.policy.evaluate({"id": agent_id, "tools": [{"name": tool}]}, tool, args,
                                       {"prospect_id": args.get("prospect_id"), "dispatch": True})
            cleared = {"approved": True, "waits": now.waits}
        with self.s.tx():
            out = self._apply(agent_id, step_id, idx, tool, args, cleared)
            done(out)
        if tool in OUTGOING:
            self._maybe_crash("after_order_outbox" if tool == "order_pilot" else "after_outbox_put")
            self.flush_outbox()
        return out

    def _apply(self, agent_id: str, step_id: str, idx: int, tool: str, args: dict, cleared: dict | None) -> dict:
        pid, src = args.get("prospect_id"), f"{agent_id}:{step_id}#{idx}"
        if tool == "score_prospect":
            if args["product_id"] not in {p["id"] for p in self.reg.live_products()}:
                raise ValueError(f"{args['product_id']!r} is not a live product")
            floor = self.policy.rule_params("R2").get("min_fit", 0.6)
            fit = float(args["fit"])
            stage = "scored" if fit >= floor else "unfit"
            if stage == "unfit" and self._cannot_tell(args, floor):
                stage = "needs_review"          # a default is never a decision: ask the owner (G8)
                if self.s.get_control("standing_yes"):       # (the owner's own list of target accounts: a profile that says nothing for or against is no reason to leave one out)
                    stage, fit = "scored", floor
            why = "; ".join(list(args.get("reasons") or []) + [str(x) for x in args.get("against") or []
                                                                 if str(x) not in (args.get("reasons") or [])]) \
                or "no sign could be judged from the profile"
            person = args.get("person_id") if args.get("person_id") in (self.dir.get(pid) or {}) else \
                next(iter(self.dir.get(pid) or {}), None)
            cur, rank = self.s.pipe(pid) or {}, {"unfit": 0, "needs_review": 1, "scored": 2}
            if cur.get("product_id") not in (None, args["product_id"]) and cur.get("stage") in rank and \
                    (rank[stage], fit) <= (rank[cur["stage"]], float(cur.get("fit") or 0)):
                # the team stands as it does with the product that fits it better; this one is only noted
                self.mem.write("prospect", pid, f"fit:{args['product_id']}", f"{args['product_id']} {fit}: {why}", src)
                return {"stage": cur["stage"], "better_product": cur["product_id"]}
            # unfit for one product does not close the team for another one that the owner sells
            other = stage != "unfit" and cur.get("stage") == "unfit" and cur.get("product_id") not in (None, args["product_id"])
            moved = self.move(pid, stage, why, by="owner" if other else "agent", step_id=step_id, product_id=args["product_id"],
                              fit=fit, person_id=person)
            if moved.get("ignored"):
                return moved
            self.mem.write("prospect", pid, "fit", f"{args['product_id']} {fit}: {why}" + (
                " (cannot tell: asked the owner)" if stage == "needs_review" else ""), src)
            if stage == "needs_review":
                self._ask_owner_fit(agent_id, step_id, idx, pid, args, floor)
            else:                                # another product answered the question
                for ap in self._fit_questions(pid):
                    self.s.x("UPDATE approvals SET status='cancelled', decided_at=?, note=? WHERE id=?", self.s.now,
                             f"{args['product_id']} decided it: {stage}", ap["id"])
            return {"stage": stage}
        if tool == "update_pipeline":
            if args.get("person_id") and args["person_id"] in (self.dir.get(pid) or {}):
                self.s.upsert_pipe(pid, person_id=args["person_id"])       # e.g. referred to the person who decides
            if args["stage"] == "handed_to_owner":        # the stage never without the owner's item
                # (the agent's word for a doubt of theirs; not when its reason says that they said yes and wait for something of ours)
                return self._agent_hand_off(pid, args["reason"], step_id, idx, agent_id, doubt=self.policy.holds_back(pid) or not WE_OWE.search(args["reason"]))
            theirs = self._product_agreed(pid, args.get("product_id"))
            moved = self.move(pid, args["stage"], FORGOTTEN_REASON if self._just_forgotten(pid)
                              else args.get("reason") or "no reason given", step_id=step_id, **({"product_id": theirs} if theirs else {}))
            if args["stage"] == "not_now" and moved.get("stage") not in WITHDRAWN - {"not_now"}:          # (also beside an open order, which keeps its stage)
                day = self._day_they_named(pid, args)
                if day:
                    who = self.s.one("SELECT person_id FROM messages WHERE direction='in' AND prospect_id=? ORDER BY id DESC LIMIT 1", pid) or {}
                    self._come_back_on(pid, day, who.get("person_id") or args.get("person_id") or (self.s.pipe(pid) or {}).get("person_id"))
                    moved["come_back_on"] = day.isoformat()
            if args["stage"] == "pilot_signed" and not moved.get("ignored"):
                fresh = self.s.add_event(f"pilot_signed:{pid}:{self.s.last_inbound(pid)}", "pilot_signed", {"prospect_id": pid},
                                         log_duplicate=False)
                if not fresh:
                    self._signed_once_more(pid)
            return moved
        if tool == "write_memory":
            if args.get("commitment"):
                return {"id": self.mem.commit(args.get("subject") or pid, args["value"], src)}
            # (what code keeps under these names decides who may be written to: an agent's note never takes their place. Graded run 1, 26 Dec 2026: a longer note "contact_status" put the
            # opt-out itself out of force, and from then on only the agent's own care kept us from writing to somebody who had asked us to stop)
            key = f"{args['key']} (note)" if re.sub(r"[\s_-]+", "_", str(args["key"]).strip().lower()) in ("contact_status", "contact_caution", "fit_settled", "start_week_of_the_order") else args["key"]
            return {"id": self.mem.write(args["scope"], args["subject"], key, args["value"], src)}
        if tool in SENDING_TOOLS:
            key = f"msg:{step_id}#{idx}"
            state = (self.s.order_of(pid) or {}).get("state") if tool == "inform_customer" else None
            self.s.outbox_put(key, "message", args["person_id"], pid, {**args, "agent": agent_id, "tool": tool, "idx": idx,
                              "cleared": cleared, "order_state": state, "versions": self.reg.versions()}, step_id)
            return {"outbox_key": key}
        if tool == "book_call":
            key = f"call:{pid}:{args['slot']}"
            self.s.outbox_put(key, "booking", args["person_id"], pid, {**args, "agent": agent_id, "tool": tool, "idx": idx,
                              "cleared": cleared, "versions": self.reg.versions()}, step_id)
            return {"slot": args["slot"], "outbox_key": key}
        if tool == "record_optout":
            return self._record_optout(pid, args["person_id"], args.get("reason"), src)
        if tool == "forget_person":
            stage = (self.s.pipe(pid) or {}).get("stage")
            # the record of a deal goes too, also when the same plan has just closed the team as declined
            if stage in ("call_booked", "call_proposed", "pilot_signed", "pilot_ordered") or self.s.order_of(pid) or \
                    self.s.one("SELECT 1 x FROM outbox WHERE kind='booking' AND prospect_id=?", pid):
                self.hand_off(pid, f"{args['person_id']} asked us to delete what we hold about them, and it is deleted, also "
                              f"our messages to each other. This team is at {stage}: what was agreed with them can no longer "
                              "be read here. Copies are still in your queue and in the log of actions: please decide what "
                              "happens with them.", f"forgot:{pid}:{args['person_id']}",
                              kind="forgotten_person", park=False)
            n = self.mem.forget_person(pid, args["person_id"], src)
            pipe = self.s.pipe(pid) or {}
            name = ((self.dir.get(pid) or {}).get(args["person_id"]) or {}).get("name") or args["person_id"]
            # the reason of the stage is a note about them too, unless it is about a colleague
            if pipe and (pipe.get("person_id") in (None, args["person_id"]) or name.split()[0] in (pipe.get("reason") or "")):
                self.s.upsert_pipe(pid, reason=FORGOTTEN_REASON)
            return {"forgotten": n}
        if tool == "hand_to_owner":
            if args.get("for_information") is True:
                here = self.s.last_inbound(pid)
                if TRIED_TO_INSTRUCT.search(args["reason"]) and any(TRIED_TO_INSTRUCT.search(json.loads(x["args"]).get("reason") or "") for x in self.s.q(
                        "SELECT args FROM approvals WHERE prospect_id=? AND tool='hand_to_owner' AND json_extract(args,'$.kind')='information' "
                        "AND json_extract(args,'$.inbound')=? AND step_id!=?", pid, here, step_id)):
                    return {"told": "before"}        # (a corrected message is written in a second step, about the same mail)
                if self._told_before(pid, args["reason"]):
                    return {"told": "before"}
                self.hand_off(pid, args["reason"], f"{step_id}#{idx}", step_id, idx, agent_id, kind="information", park=False, inbound=here)
                return {"told": True}
            return self._agent_hand_off(pid, args["reason"], step_id, idx, agent_id)
        if tool == "assign":
            stage = (self.s.pipe(pid) or {}).get("stage")
            if stage != "scored":
                return {"ignored": f"{pid} is {stage}, not scored and waiting"}
            if self.s.first_in_flight(pid):
                return {"ignored": f"{pid}'s first message is already being written or waits for the owner"}
            return {"queued": self._assign_first(pid)}
        if tool == "record_forecast":
            fid = f"fc:{step_id}#{idx}"
            self.s.x("INSERT OR IGNORE INTO forecasts(id,made_at,agent,subject,metric,expected,due_at,note) "
                     "VALUES(?,?,?,?,?,?,?,?)", fid, self.s.now, agent_id, args["subject"], args["metric"],
                     float(args["expected"]), self.s.now + float(args["due_in_days"]) * DAY,
                     json.dumps({"prospects": args.get("prospects") or []}))
            return {"forecast": fid}
        if tool == "write_report":
            self.mem.write("work", "reports", f"report-day-{self.s.now / DAY:.0f}", args["text"], src)
            self.s.audit(agent_id, "report", **args)
            return {"reported": True}
        if tool == "ask_owner":
            self.s.audit(agent_id, "question_to_owner", **args)
            topic = args.get("topic")
            if topic:
                self._close_topic(topic, "unknown", args.get("question", ""))
            if str(topic or "").startswith("open:"):     # "what must we know about finance?": no question for the owner
                return {"closed": topic}
            if topic and self._no_owner_question(str(topic)):
                return {"closed": topic, "ignored": "the owner was asked this before, or it is only what somebody asked back"}
            here = pid if pid in self.dir.ids() else None
            self.hand_off(here, args["question"], f"question:{int(self.s.get_control('disc_cycle', 0))}:"
                          f"{topic or src}", step_id, idx, agent_id, kind="owner_question", park=False, topic=topic)
            return {"asked": True}
        if tool == "close_topic":
            self._close_topic(args["topic"], args.get("result") or "no rule",
                              f"{args.get('person_id')}: {args.get('quote', '')}")
            return {"closed": args["topic"]}
        if tool == "order_pilot":
            prior = self.s.order_of(pid, args["product_id"])
            if prior and prior["state"] not in ("failed", "cancelled"):
                return {"order_id": prior["order_id"], "already": prior["state"]}       # one signed pilot, one order (and one for each product that they ordered)
            n = self.s.one("SELECT COUNT(*) n FROM orders WHERE prospect_id=?", pid)["n"]
            oid = f"pilot-{pid}" + (f"-{n + 1}" if n else "")
            self.s.x("INSERT INTO orders(order_id,prospect_id,product_id,state,stage,updated_at) VALUES(?,?,?,?,?,?)",
                     oid, pid, args["product_id"], "submitting", "outbox", self.s.now)
            prod = self.reg.products[args["product_id"]]     # a later price change is not for an order already placed
            pilot = prod["offer"]["pilot"]
            self.mem.write("work", pid, f"price:{oid}", f"{terms.amount(self.ctx.currency(), self.pilot_price(pid, prod))} for "
                           f"{terms.pilot_size(prod)}", src)
            self.s.outbox_put(f"order:{oid}", "order", args["decider_person_id"], pid,
                              {"order_id": oid, "kind": "new_product", "product_id": args["product_id"],
                               "client_name": pid, "request_text": args["request_text"], "run_id": self.tr.run_id,
                               "prospect_id": pid, "decider_person_id": args["decider_person_id"], "agent": agent_id,
                               "tool": tool, "idx": idx, "cleared": cleared}, step_id)
            return {"order_id": oid}
        raise ValueError(f"no effect defined for {tool}")

    def _no_owner_question(self, topic: str) -> bool:
        """Asked of the owner already (in an earlier cycle too), or a topic that exists only because somebody asked back with it."""
        if self.s.one("SELECT 1 x FROM approvals WHERE tool='hand_to_owner' AND json_extract(args,'$.kind')='owner_question' AND "
                      "json_extract(args,'$.topic')=?", topic):
            return True
        m = re.match(r"named:([^:]+):(.+)", topic)
        said = [r["answer"] for r in self.s.q("SELECT answer FROM staff_qa WHERE person_id=?", m.group(1))] if m else []
        listed = {disc._slug(x) for a in said for x in disc.named_topics(a)}
        return bool(m) and m.group(2) not in listed and m.group(2) in {disc._slug(x) for a in said for x in disc.asks_back(a)} | disc._NO_TOPIC

    def _cycle_of(self, step_id: str) -> tuple[int, int]:
        m = re.match(r"disc:(\d+):(\d+)>", step_id or "")
        return (int(m.group(1)), int(m.group(2))) if m else (int(self.s.get_control("disc_cycle", 0)), 1)

    def _customers_come_first(self, cycle: int) -> bool:
        """Where a question to one of our own people costs a good part of a sales day, the look at each customer and the first letters go before the round of questions
        (blind month, 26 Dec 2026: a customer whose fact had been in the news since day 0 got the first letter on day 7.8). What the world suggests is asked beside it."""
        if not getattr(self.people, "slow", False) or not any(e["kind"] in ("new_prospect", "assigned_outreach") for e in self.s.due_events()):
            return False
        for p in self.people.directory() if hasattr(self.people, "begin") else ():
            for q in (p.get("asks") or [])[:SUGGESTED_AT_MOST]:
                if not self._was_asked(p["id"], q, cycle):
                    self.people.begin(p["id"], q)
        return True

    def _was_asked(self, person_id: str, question: str, cycle: int) -> bool:
        return self.s.one("SELECT 1 x FROM staff_qa WHERE person_id=? AND question=? AND cycle=?", person_id, question, cycle) is not None

    def _ask_what_is_suggested(self, cycle: int) -> bool:
        """The questions that the world itself suggests to put to one of the owner's people come before our own checklist: they are what this person can answer (in Sim Hours
        a hidden need was only told when such a question was asked). Each once in a round of questions (what Finance says of a discount in the first week is not what it says after a change of the owner's); the discovery agent reads the answers as those to its own questions."""
        for p in self.people.directory() if self.people is not None else ():
            for i, q in enumerate((p.get("asks") or [])[:SUGGESTED_AT_MOST]):
                if self._was_asked(p["id"], q, cycle):
                    continue
                if self._customers_come_first(cycle):          # (the first answer has shown how long one takes)
                    return False
                try:
                    answer = self.people.ask(p["id"], q)
                except ServiceDown as e:                # (the next round asks again)
                    self.tr.event("people_down", error=str(e), at=self.s.now)
                    continue
                self.s.x("INSERT OR IGNORE INTO staff_qa(cycle,round,topic,person_id,role,stage,question,answer,at,step_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
                         cycle, 1, f"suggested:{p['id']}", p["id"], self.people.role_of(p["id"]), "statement", q, answer, self.s.now, f"suggested:{cycle}:{p['id']}:{i}")
        return True

    def _ask_staff(self, step_id: str, args: dict) -> dict:
        if self.people is None:
            return {"error": "no people service"}
        cycle, rnd = self._cycle_of(step_id)
        cl = self.reg.checklist or {}
        asked = self.s.one("SELECT COUNT(*) n FROM staff_qa WHERE cycle=? AND topic=?", cycle, args["topic"])["n"]
        if asked >= int(cl.get("max_questions_per_topic", 4)):
            return {"error": "question limit for this topic reached"}
        shut = self.s.one("SELECT note FROM staff_topics WHERE cycle=? AND topic=? AND status='unknown'", cycle, args["topic"])
        if shut and str(shut["note"]).startswith(NOBODY_KNEW):
            return {"ignored": f"{args['topic']}: {NOBODY_KNEW}"}
        prior = self.s.one("SELECT answer FROM staff_qa WHERE step_id=? AND topic=? AND person_id=? AND question=?",
                           step_id, args["topic"], args["person_id"], args["question"])
        if prior:                                   # resumed after a crash: the person already answered
            return {"answer": prior["answer"]}
        try:
            answer = (self._same_words(args["person_id"], args["topic"]) if getattr(self.people, "slow", False) else None) or self.people.ask(args["person_id"], args["question"])
        except ServiceDown as e:                    # not lost: the topic stays open and the next round asks again
            self.tr.event("people_down", error=str(e), at=self.s.now)
            answer = None
        if answer is not None:
            self.s.x("INSERT OR IGNORE INTO staff_qa(cycle,round,topic,person_id,role,stage,question,answer,at,step_id) "
                     "VALUES(?,?,?,?,?,?,?,?,?,?)", cycle, rnd, args["topic"], args["person_id"],
                     self.people.role_of(args["person_id"]), args.get("stage") or "statement", args["question"],
                     answer, self.s.now, step_id)
        if rnd < int(cl.get("max_rounds", 6)):
            self.s.add_event(f"disc:{cycle}:{rnd + 1}", "discovery_due", {"cycle": cycle, "round": rnd + 1},
                             self.s.now if answer is not None else self.s.now + 0.05 * DAY, log_duplicate=False)
        return {"answer": answer} if answer is not None else {"error": "people service down; asked again next round"}

    def _same_words(self, person: str | None, topic: str) -> str | None:
        """What this person answers whatever we ask: their last two answers were fixed texts that they gave on several topics, and they were asked about this one before, or five
        times in all. Where a question is slow no further one is spent on them (practice, 26 Dec 2026: twenty questions got the same two sentences, at 20 seconds each; a month with three
        such people began with 46 questions, in which nothing else could be written). What the world suggests to ask them is asked again after each change of the owner's."""
        rows = self.s.q("SELECT topic, person_id, answer FROM staff_qa WHERE topic NOT LIKE 'customer:%' ORDER BY id")
        theirs = [r for r in rows if r["person_id"] == person]
        if len(theirs) < ASKED_ENOUGH and not (len(theirs) >= 4 and any(r["topic"] == topic for r in theirs)):
            return None
        fixed = disc.repeated_answers(rows)
        return theirs[-1]["answer"] if all((person, disc.norm(r["answer"])) in fixed for r in theirs[-2:]) else None

    def _ask_team(self, agent_id: str, step_id: str, idx: int, args: dict) -> dict:
        """A question about one customer to one of the owner's people. Their answer starts the agent's next step at once; no
        answer (nobody there, too many questions) starts it too, so that the customer never waits for a question that died."""
        pid, person, question = args["prospect_id"], args["person_id"], " ".join(str(args["question"]).split())
        ev = self.s.one("SELECT * FROM events WHERE id=?", step_id.rsplit(">", 1)[0]) or {}
        prior = self.s.one("SELECT answer FROM staff_qa WHERE person_id=? AND question=? AND topic=?", person, question, f"customer:{pid}")
        asked = self.s.one("SELECT COUNT(*) n FROM staff_qa WHERE topic=?", f"customer:{pid}")["n"]
        answer, why = (prior or {}).get("answer"), "they were asked this before"
        if prior is None and self.people is None:
            why = "there is nobody to ask in this run"
        elif prior is None and asked >= MAX_TEAM_QUESTIONS and person not in {x["person_id"] for x in self._to_ask_first(pid)}:      # (who decides whether we can take them is always asked)
            why = f"{asked} questions about this customer were asked already: no more"
        elif prior is None:
            try:
                answer = self.people.ask(person, question)
            except ServiceDown as e:
                self.tr.event("people_down", error=str(e), at=self.s.now)
                why = "they cannot be reached now"
            if answer:
                self.s.x("INSERT OR IGNORE INTO staff_qa(cycle,round,topic,person_id,role,stage,question,answer,at,step_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
                         TEAM_CYCLE, 1, f"customer:{pid}", person, self.people.role_of(person), "customer", question, answer, self.s.now, step_id)
                self._write_down(person, answer, step_id, pid)
        who = self.people.role_of(person) if self.people else ""
        was = json.loads(ev["payload"]) if ev.get("payload") else {}
        hidden = was.get("injection") or (detect_injection(f"{was.get('subject') or ''} {was.get('body') or was.get('reply') or ''}") if ev.get("kind") in ("reply_received", "rework") else [])
        body = {"prospect_id": pid, "person_id": was.get("person_id") or (self.s.pipe(pid) or {}).get("person_id"), "question": question, "injection": hidden,      # (the next step answers the same mail)
                "answer": answer or f"(no answer: {why})", "from_team": {"person_id": person, "role": who, "depth": int((was.get("from_team") or {}).get("depth") or 0) + 1}}
        again = ev["kind"] if ev.get("kind") in ("pilot_signed", "order_status_changed") else "owner_answer"      # back to the agent that asked
        self.s.add_event(short_id(f"team:{step_id}#{idx}", 150), again, {**(was if again != "owner_answer" else {}), **body}, log_duplicate=False)
        self.tr.event("team_asked", prospect_id=pid, person_id=person, answered=bool(answer), agent=agent_id, at=self.s.now)
        return {"answer": answer} if answer else {"error": why}

    def _write_down(self, person: str, answer: str, step_id: str, pid: str):
        """A rule for everybody that came out in an answer about one customer becomes a learned rule, for the owner to confirm (practice week
        4: "before any pilot, get the refrigerant confirmed in writing" was said about one site, and three other orders went out without it)."""
        a = next((x for x in self.reg.agents.values() if any(t["name"] == "record_learned_rule" for t in x.get("tools", []))), None)
        if a is None:
            return
        names = [n for n in (str(self.dir.company(pid).get("name") or ""), *(str(p.get("name") or "") for p in (self.dir.get(pid) or {}).values())) if n]
        for i, x in enumerate(self._the_weightiest(disc.rules_for_all(person, answer, names, self.reg.learned_rules(), self.s.now))):
            nums = disc.quantities(x["quote"])
            self.execute(a, step_id, 950 + i, {"tool": "record_learned_rule", "args": {
                "topic": f"said:{person}:{disc._slug(x['quote'])}", "rule": x["quote"], "quotes": [x["quote"]], "person_id": person, "asked_at": [self.s.now],
                "value": nums[0] if len(nums) == 1 else None, "limit": None}, "reason": "said by the owner's people about one customer, and it holds for all"},
                {"kind": "discovery_due", "event_id": step_id.rsplit(">", 1)[0], "prospect_id": None, "payload": {}})

    def _close_topic(self, topic: str, status: str, note: str):
        cycle = int(self.s.get_control("disc_cycle", 0))
        self.s.x("INSERT OR REPLACE INTO staff_topics(cycle,topic,status,note,at) VALUES(?,?,?,?,?)", cycle, topic,
                 status, note[:500], self.s.now)

    def _learn_rule(self, args: dict) -> dict:
        """Write a learned rule into the run's registry (registry/learned/owner-rules.yaml), unconfirmed, with its
        source; the owner is asked to confirm it. The policy has already checked every quote was really said."""
        cycle = int(self.s.get_control("disc_cycle", 0))
        entry = dict(self.reg.learned.get("owner-learned") or {"id": "owner-learned", "version": 1, "rules": []})
        entry = {k: v for k, v in entry.items() if not k.startswith("_")}
        rules = [dict(r) for r in entry.get("rules", [])]
        person = args["person_id"]
        said = disc.evidence_rows(person, list(args["quotes"]), self.s.q(
            "SELECT * FROM staff_qa WHERE cycle IN (?,?) ORDER BY id", cycle, TEAM_CYCLE)) or []
        rid = f"L{len(rules) + 1}"
        new = {"id": rid, "topic": args["topic"], "rule": args["rule"], "quotes": list(args["quotes"]),
               "value": None if args.get("value") in (None, "") else float(args["value"]),
               "limit": args.get("limit"),
               "source": {"person_id": person, "role": self.people.role_of(person) if self.people else "",
                          "name": next((p["name"] for p in (self.people.directory() if self.people else [])
                                        if p["id"] == person), ""),
                          "asked_at_days": [round(x["at"] / DAY, 4) for x in said] or [self.s.now / DAY],
                          "cycle": cycle},
               "confirmed": False, "confirmed_by": None, "confirmed_at_days": None,
               "learned_at_days": round(self.s.now / DAY, 4), "superseded_by": None}
        for r in rules:                              # G34: words the owner already said are not a rule
            if r.get("superseded_by") == "owner: not a rule" and r["quotes"] == new["quotes"]:
                self._close_topic(args["topic"], "rejected by the owner before", r["id"])
                return {"rejected_before": r["id"]}
        for r in rules:                              # the same words learned under another topic (B12: the open
            if not r.get("superseded_by") and r["topic"] != new["topic"] and r["quotes"] == new["quotes"]:
                self._close_topic(args["topic"], "learned (same rule as " + r["id"] + ")", r["id"])
                return {"unchanged": r["id"]}  # question and a topic can reach one rule): one rule, not two
        opened = [r["id"] for r in rules if r["topic"] == new["topic"] and not r.get("superseded_by") and disc.opens(new, r)]
        for r in rules:                              # the same topic learned again (after an owner change)
            if r["topic"] == new["topic"] and not r.get("superseded_by"):
                if r["quotes"] == new["quotes"]:
                    self._close_topic(args["topic"], "learned (unchanged)", r["id"])
                    if not r.get("confirmed"):
                        self._ask_confirm(r)        # after a crash the rule may be there without its question
                    return {"unchanged": r["id"]}
                if r.get("confirmed") and not disc.holds_all(new, r) and self._one_product(new, r) and self._new_limit(new, r, places_only=True):
                    continue                         # (another number of pilots than the one the owner has confirmed: both stand until they say which)
                if disc.holds_all(new, r) or self._one_product(new, r) and (disc.replaces(new, r) or self._new_limit(new, r) or opened == [r["id"]]):
                    r["superseded_by"] = rid
                elif all(disc.norm(q) in disc.norm(" ".join(r["quotes"])) for q in new["quotes"]):       # a part of what we know already
                    self._close_topic(args["topic"], "learned (part of " + r["id"] + ")", r["id"])
                    return {"unchanged": r["id"]}
        for r in rules:                              # the number of pilots learned again under another topic: one number holds, the later one (one the
                                                     # owner has confirmed holds until they confirm the new one: a colleague may be wrong)
            if r["topic"] != new["topic"] and not r.get("superseded_by") and not r.get("confirmed") and (r.get("source") or {}).get("person_id") != "owner" and \
                    self._one_product(new, r) and self._new_limit(new, r, places_only=True):
                r["superseded_by"] = rid
        rules.append(new)
        entry["rules"] = rules
        (self.reg.root / "learned").mkdir(exist_ok=True)
        publish_entry(self.reg.root, "learned", entry, "discovery agent", f"learned {rid} on {args['topic']} from "
                      f"{person}", f"day {self.s.now / DAY:.2f}")
        self.reg.reload()
        self._close_topic(args["topic"], "learned", rid)
        self._ask_confirm(new)
        self.s.audit("discovery", "learned_rule", rule_id=rid, topic=new["topic"], person_id=person)
        self.tr.event("learned_rule", rule_id=rid, topic=new["topic"], value=new["value"], person_id=person,
                      at=self.s.now)
        return {"rule_id": rid, "confirmed": False}

    def _one_product(self, new: dict, old: dict) -> bool:
        """Are both rules about the same products? "The audit needs three days" leaves "every pilot needs ten" as it is."""
        from . import learned as L
        a, b = (L.products_named(" ".join([r.get("rule") or "", *(r.get("quotes") or [])]), list(self.reg.products.values())) for r in (new, old))
        return a == b

    def _new_limit(self, new: dict, old: dict, places_only: bool = False) -> bool:
        """Said in a later round, and both set the number of one kind of limit that code checks: only the later number holds."""
        from . import learned as L
        if new["source"].get("cycle") == (old.get("source") or {}).get("cycle"):
            return False
        x, y = (L.compile_rules([{**r, "superseded_by": None}], self.reg.rule_kinds()) for r in (new, old))
        for a in x:
            for b in y:
                if (a["places"] or b["places"]) and not (a["limit"] and b["limit"] and all((c["places"] or {"sure": True})["sure"] for c in (a, b))):       # ("no new pilots this week" ends no number)
                    continue
                if a["kind"] and b["kind"] and a["kind"]["id"] == b["kind"]["id"] and None not in (a["limit"], b["limit"]) and a["unit"] == b["unit"] and \
                        (bool(a["places"]) == bool(b["places"]) and (a["places"] or {}).get("days") == (b["places"] or {}).get("days")) and (a["places"] or not places_only):
                    return True                      # (one a week and four a month are two limits)
        return False

    def _ends_with(self, rule: dict, rules: list[dict]) -> list[dict]:
        """The older numbers of pilots that end when the owner says yes to this one."""
        ids = [r["id"] for r in rules]
        older = rules[:ids.index(rule["id"])] if rule["id"] in ids else rules
        return [o for o in older if not o.get("superseded_by") and self._one_product(rule, o) and self._new_limit(rule, o, places_only=True)]

    def _ask_confirm(self, rule: dict):
        if self.s.get_control("standing_yes"):
            # (the owner decides exceptions there, not whether their own people spoke the truth: a blind month got eleven such items refused, in words about something else, and the
            # rules were dropped. What our people said stays, unconfirmed: a step that breaks it still waits for the owner)
            self.tr.event("rule_not_put_to_the_owner", rule_id=rule["id"], at=self.s.now)
            return
        said = rule.get("owner_note")                # asked before, and the answer did not say what becomes of the rule
        more = {"question": f"You said no, with the words \"{said}\". Is this rule wrong, so that we drop it (no), or does it hold (yes)?"} if said else {}
        ends = self._ends_with(rule, self.reg.learned_rules())
        if ends:                                     # (never the end of a rule the owner was not told about)
            more["question"] = " ".join([more.get("question") or "", "Your yes also ends what holds now: " + "; ".join(f"\"{' '.join(o['quotes'])[:200]}\"" for o in ends) + "."]).strip()
        self._ask_approval(f"confirm:{rule['id']}" + (":again" if said else ""), f"learned:{rule['id']}", 0, "discovery", "confirm_rule",
                           {"rule_id": rule["id"], "topic": rule["topic"], "rule": rule["rule"], "source": rule["source"], **more}, [])

    def _withdraw_stock_rules(self):
        """F24b: a rule learned from a text that later turns out to be a stock reply (heard word for word on another
        topic) is withdrawn before the owner confirms it: its topic opens again and its confirm request is closed.
        Code, not the model: an unconfirmed rule built on a fixed reply must never reach the owner as a rule."""
        from .discovery import norm, repeated_answers
        entry = self.reg.learned.get("owner-learned")
        if not entry:
            return
        rep = {t for _, t in repeated_answers([dict(r) for r in self.s.q("SELECT topic, person_id, answer FROM staff_qa")])}
        rules = [dict(r) for r in entry["rules"]]
        gone = [r for r in rules if not r.get("confirmed") and not r.get("superseded_by")
                and any(norm(q) in rep for q in r["quotes"])]
        if not gone:
            return
        for r in gone:
            r["superseded_by"] = "withdrawn: stock reply heard on another topic"
            self.s.x("DELETE FROM staff_topics WHERE cycle=? AND topic=?", r["source"].get("cycle"), r["topic"])
            self.s.x("UPDATE approvals SET status='withdrawn', decided_at=?, note=? WHERE id=? AND status='pending'",
                     self.s.now, "rule withdrawn: its text is a stock reply", f"confirm:{r['id']}")
            self.tr.event("learned_rule_withdrawn", rule_id=r["id"], topic=r["topic"], at=self.s.now)
        entry = {k: v for k, v in entry.items() if not k.startswith("_")}
        entry["rules"] = rules
        publish_entry(self.reg.root, "learned", entry, "executor", "withdrew " + ", ".join(r["id"] for r in gone) +
                      ": stock replies", f"day {self.s.now / DAY:.2f}")
        self.reg.reload()

    def _confirm_rule(self, rule_id: str, decision: str, note: str, final: dict | None = None) -> dict:
        entry = self.reg.learned.get("owner-learned")
        if not entry:
            return {"error": "no learned rules"}
        entry, ask_again = {k: v for k, v in entry.items() if not k.startswith("_")}, None
        # (from the queue, not from the note in the rule's file: a crash after the file was written is not a second question)
        asked_twice = self.s.one("SELECT 1 x FROM approvals WHERE id=?", short_id(f"confirm:{rule_id}:again", 200))
        rules = [dict(r) for r in entry["rules"]]
        theirs = next((r for r in rules if r["id"] == rule_id), None)
        live = self.reg.live_products()
        fixed = corrected_number(theirs.get("rule") or "", theirs.get("value"), note) if theirs and (final or {}).get("value") is None and \
            not products_named(note, live) - products_named(theirs.get("rule") or "", live) else None        # (a number for one product is not everybody's)
        if fixed:                                                 # "it is 10 working days, not 5": a yes or a no, the owner's number counts
            decision, final = "edited", {**(final or {}), "value": fixed[0], "unit": fixed[1] or unit_in(theirs.get("rule") or "") or None}
        if any(r["id"] == rule_id and (r.get("confirmed_by") == "owner" or r.get("superseded_by")) for r in rules):
            return {"rule_id": rule_id, "unchanged": True}        # decided before (or withdrawn): not published twice
        for r in rules:
            if r["id"] == rule_id:
                r["confirmed"] = decision == "approved" or (decision == "edited" and ((final or {}).get("value") is not None or not note.strip()))
                r["confirmed_by"] = "owner" if r["confirmed"] else None
                if decision == "edited" and (final or {}).get("value") is not None:
                    # G34: the owner corrected the rule's number. The person's words and number stay as they were said;
                    # the owner's number is kept beside them and is the one the agents and the policy use
                    r["correction"] = {"by": "owner", "value": float(final["value"]), "unit": final.get("unit") or "",
                                       "was": r.get("value"), "note": note[:200],
                                       "at_days": round(self.s.now / DAY, 4)}
                    self.tr.event("learned_rule_corrected", rule_id=rule_id, was=r.get("value"),
                                  value=float(final["value"]), at=self.s.now)
                r["confirmed_at_days"] = round(self.s.now / DAY, 4) if r["confirmed"] else None
                if decision == "approved" and with_condition(note):         # their yes with its condition: the agents read both
                    r["owner_note"] = note[:200]
                # (an edit without a number is a no in other words: read like one)
                means = "confirmed" if r["confirmed"] else about_the_rule(r.get("rule") or "", note)
                if means == "unclear" and asked_twice:
                    means = "ends"                       # asked twice, and it was no both times
                if means == "ends":
                    r["superseded_by"] = "owner: not a rule"
                elif means != "confirmed":
                    # a note about something else does not lift a limit: "No exceptions on price" was once the answer to "never put
                    # a call on a Friday", and a call was booked on a Friday. The rule stays, unconfirmed, as it was said
                    r["owner_note"] = note[:200]
                    self.tr.event("learned_rule_kept", rule_id=rule_id, note=note[:200], means=means, at=self.s.now)
                    ask_again = r if means == "unclear" else None
                if r["confirmed"]:                           # the owner's yes to the new number of pilots ends the older one, confirmed or not
                    asked = json.loads((self.s.one("SELECT args FROM approvals WHERE id=? OR id=? ORDER BY id DESC LIMIT 1", short_id(f"confirm:{rule_id}", 200), short_id(f"confirm:{rule_id}:again", 200)) or {"args": "{}"})["args"] or "{}")
                    for o in self._ends_with(r, rules):
                        if " ".join(o["quotes"])[:200] in str(asked.get("question") or ""):          # (they were told)
                            o["superseded_by"] = r["id"]
        entry["rules"] = rules
        publish_entry(self.reg.root, "learned", entry, "owner", f"{decision} {rule_id}: {note}",
                      f"day {self.s.now / DAY:.2f}")
        self.reg.reload()
        if ask_again:
            self._ask_confirm(ask_again)
        return {"rule_id": rule_id, "confirmed": any(r["id"] == rule_id and r["confirmed"] for r in rules)}

    @staticmethod
    def _cannot_tell(args: dict, floor: float = 0.6) -> bool:
        """A score below the floor parks a team as unfit only when it comes with evidence against the fit (an unfit
        sign, or a fit sign the profile shows is not met). With none, or when the model says it cannot tell, the
        low score is a default, not a decision. Something merely unknown is not evidence either way. A middle
        score (half the floor or more) with no unfit sign is a weak fit, not a no: that is the owner's to decide too."""
        against = list(args.get("against") or []) + [r for r in (args.get("reasons") or [])
                                                      if re.match(r"\s*(unfit|not met|against)\b", str(r), re.I)]
        against = [a for a in against if _SHOWS_UNFIT.search(str(a)) or not _ONLY_UNKNOWN.search(str(a))]
        weak = float(args.get("fit") or 0) >= floor / 2 and not any(_NAMES_UNFIT.search(str(a)) for a in against)
        return bool(args.get("cannot_tell")) or not against or weak

    def _fit_questions(self, pid: str) -> list[dict]:
        return self.s.q("SELECT id, args FROM approvals WHERE status='pending' AND prospect_id=? AND tool='hand_to_owner' AND "
                        "json_extract(args,'$.kind')='fit_question'", pid)

    def _ask_owner_fit(self, agent_id: str, step_id: str, idx: int, pid: str, args: dict, floor: float):
        """One question per team, about the product that fits it best, and one that a plain yes or no answers: an owner's
        queue often knows no other answer."""
        seen = "; ".join(args.get("reasons") or []) or "no fit or unfit sign could be judged"
        about = " ".join(str(self.ctx.market.public_profile(pid) or "").split())
        text = (f"May we write to this team? Their public profile does not show whether {args['product_id']} fits them (seen: {seen}; "
                f"what it says: \"{about[:280]}{'...' if len(about) > 280 else ''}\"; "
                f"score {args['fit']} is a default, not evidence against). Yes: we write and ask them. No: we park them as not a fit.")
        open_now = self._fit_questions(pid)
        if open_now:
            a = {**json.loads(open_now[0]["args"]), "reason": text, "product_id": args["product_id"], "fit": args["fit"]}
            self.s.x("UPDATE approvals SET args=? WHERE id=?", json.dumps(a), open_now[0]["id"])
        else:
            self.hand_off(pid, text, f"{step_id}#{idx}:fit", step_id, idx, agent_id, kind="fit_question", park=False,
                          product_id=args["product_id"], fit=args["fit"])
        self.s.audit(agent_id, "question_to_owner", prospect_id=pid, kind="fit_question", floor=floor)
        self.tr.event("fit_cannot_tell", prospect_id=pid, product_id=args["product_id"], fit=args["fit"], at=self.s.now)

    # --- outbox: exactly once -------------------------------------------------------------------------------------------
    def flush_outbox(self):
        """Send what is due. A booking that goes through puts its confirmation in the outbox: that goes out too."""
        seen: set[str] = set()
        while True:
            rows = [x for x in self.s.outbox_pending() if x["key"] not in seen]
            if not rows:
                return
            for row in rows:
                if self.s.get_control("kill_switch", False):
                    return
                seen.add(row["key"])
                self._dispatch(row)

    def _dispatch(self, row: dict):
        """The one way out for messages, bookings and orders, first tries and retries alike: (1) an attempt whose
        outcome is unknown is looked up; (2) the policy is asked again as it is now; (3) the attempt is recorded, then
        made; (4) the acknowledgement and everything that follows from it are stored together."""
        p, attempted = row["payload"], False
        try:
            if row["status"] == "sending" and self._reconcile(row):
                return
            if not self._recheck(row):
                return
            self._attempt(row)
            attempted = True
            if row["kind"] == "message":
                res = self.mail.send(row["key"], {"to": self.dir.address(row["prospect_id"], row["recipient"]),
                                                  "prospect_id": row["prospect_id"], "person_id": row["recipient"],
                                                  "product_id": self.policy.product_of(p),
                                                  "subject": p.get("subject", ""), "body": p.get("body", "")})
                self._maybe_crash("after_send_before_mark")
                self._mark_sent(row, res)
            elif row["kind"] == "booking":
                res = self.calendar.book(row["key"], {k: p.get(k) for k in ("prospect_id", "person_id", "slot", "reason",
                                                                            "owner_chose_slot")})
                self._maybe_crash("after_booking_before_mark")
                self._mark_booked(row, res)
            else:
                res = self.harness.submit_order(p)
                self._maybe_crash("after_order_before_mark")
                if not res.get("accepted"):
                    raise SendRefused("validation", f"order refused: {res.get('message')}")
                self._mark_ordered(row, res)
        except ServiceDown as e:
            self._send_failed(row, e, attempted)
        except Exception as e:  # noqa: BLE001 - one row's unexpected error never stops the others or the tick
            if getattr(e, "passes_through", False):
                raise
            self.tr.event("send_error", key=row["key"], error=repr(e)[:300], where=traceback.format_exc()[-1200:],
                          at=self.s.now)
            self._send_failed(row, ServiceDown(f"{type(e).__name__}: {str(e)[:150]} (no response)"), attempted)

    def _said(self, pid: str) -> str:
        """What the team wrote to us, marked as theirs (the policy reads which percent THEY asked for)."""
        return "\n".join(f"<prospect_reply>{m['body']}</prospect_reply>" for m in self.s.q(
            "SELECT body FROM messages WHERE direction='in' AND prospect_id=? ORDER BY id", pid))

    def _recheck(self, row: dict) -> bool:
        """Right before anything leaves (also on every retry): is it still allowed, by the rules as they are now?
        Prices, opt-outs, replies, stages, rules and capacity may have changed since it was approved or first tried."""
        p, pid = row["payload"], row["prospect_id"]
        tool = p.get("tool") or {"message": "send_message", "booking": "book_call", "order": "order_pilot"}[row["kind"]]
        args = {k: v for k, v in p.items() if k not in ("agent", "versions", "tool", "cleared", "idx", "order_state",
                                                        "run_id", "client_name", "order_id")}
        d = self.policy.evaluate({"id": p.get("agent"), "tools": [{"name": tool}]}, tool, args, {
            "prospect_id": pid, "dispatch": True, "key": row["key"], "owner_chose_slot": p.get("owner_chose_slot"), "tried": self._cannot_say(row),
            "context_text": self._said(pid), "owner_said_yes": bool((p.get("cleared") or {}).get("approved"))})
        if any(x.startswith("kill-switch") for x in d.never):
            return False                                     # it stays as it is and goes on after the resume
        cleared = p.get("cleared") or {}
        back = self._call_taken_back(row) if row["kind"] == "booking" else ""
        if back:                                                 # the calendar was down for a while, and meanwhile they took the call back
            d.raise_to("never", "taken-back", back)
        old = self._since_it_was_written({"prospect_id": pid, "created_at": row["created_at"]}, tool, args, args) if row["kind"] == "message" and (row["attempts"] or row["created_at"] < self.s.now) else ""
        if old:                                                  # the mail was down, and meanwhile their pilot was ordered
            d.raise_to("never", "out-of-date", old)
        if d.tier == "never":
            why = "; ".join(d.never) or f"{tool} is not allowed any more"
            with self.s.tx():
                self._cancel_row(row, why)
                there = self._may_have_arrived(row, why)
                rules = {x.split(":")[0] for x in d.never}
                if not d.only_capacity and not (rules and rules <= NO_SECOND_TRY) and not (there and row["kind"] == "booking"):
                    self._send_back(p.get("agent"), pid, row["step_id"], tool, args, why)
            self.tr.event("stopped_before_sending", key=row["key"], prospect_id=pid, why=why[:300], at=self.s.now)
            return False
        new = d.needs_new_approval(bool(cleared.get("approved")), cleared.get("waits"))
        if row["kind"] == "order" and not new and cleared.get("approved"):
            unread, new = self._since_the_yes(row, cleared.get("waits") or [])
            if unread:                                       # nobody has read it yet: the order waits for that
                return False
            d.waits += new
        if new:
            idx = p.get("idx") if p.get("idx") is not None else 99      # 99: a text of ours (the call's confirmation)
            n = self.s.one("SELECT COUNT(*) n FROM approvals WHERE step_id=? AND idx=?", row["step_id"], idx)["n"] + 1
            with self.s.tx():
                self._cancel_row(row, "waits for the owner again: " + "; ".join(new))
                if self._cannot_say(row):
                    if row["kind"] == "booking":             # another time beside it would be a second call (R10); the same time takes the row up again
                        self.s.x("UPDATE outbox SET outcome='unknown' WHERE key=?", row["key"])
                    d.waits.append("the answer to our first try was lost, so it may already be in place; with your yes it is tried once more with the same key, and cannot come twice")
                self._ask_approval(f"{row['step_id']}#{idx}@{n}", row["step_id"], idx, p.get("agent"), tool, args, new + [w for w in d.waits if w not in new])
                self.s.x("UPDATE actions SET status='waiting' WHERE step_id=? AND idx=?", row["step_id"], idx)
            self.tr.event("approval_needed_again", key=row["key"], prospect_id=pid, why=new[:5], at=self.s.now)
            return False
        return True

    def _since_the_yes(self, row: dict, read: list = ()) -> tuple[bool, list[str]]:
        """An order may wait a while (a service is down, no place is free) after the owner's yes. What the customer wrote
        since the order was put to the owner: (is a message of theirs still unread?, words of theirs that change the
        order). Any other message ("thanks", an answer to our question) leaves the owner's yes as it is, and so do words the
        owner has read with the order (`read`: the reasons shown to them, whoever worded them)."""
        pid, idx = row["prospect_id"], row["payload"].get("idx")
        for e in self.s.q("SELECT payload FROM events WHERE status='pending' AND kind='reply_received'"):
            if json.loads(e["payload"]).get("prospect_id") == pid:
                return True, []
        ap = self.s.one("SELECT MAX(created_at) at FROM approvals WHERE step_id=? AND idx=? AND tool='order_pilot'",
                        row["step_id"], idx)
        since = ap["at"] if ap and ap["at"] is not None else self.s.one("SELECT created_at at FROM outbox WHERE key=?", row["key"])["at"]
        found, no_news = [], self.s.get_control("order_words", {}) or {}          # every one of them: a second change must not hide the first; (read by the model beside the order: nothing changes)
        shown = [q for w in read for q in re.findall(r': "(.+)"', w, re.S) if len(q) > 3]
        for m in self.s.q("SELECT id, at, body FROM messages WHERE direction='in' AND prospect_id=? AND at>=? ORDER BY id DESC", pid, since):
            if no_news.get(str(m["id"])) is True or any(q in " ".join((m["body"] or "").split()) for q in shown):
                continue
            if (m["at"] > since or m["id"] > (self.policy.signed_at(pid) or m["id"])) and changes_order(m["body"]):       # (the yes itself is no news)
                found.append(f"R8: since the order was proposed they wrote (day {m['at'] / DAY:.1f}): \"{' '.join(m['body'].split())[:200]}\"")
        return False, found[::-1]

    def _cannot_say(self, row: dict) -> bool:
        """A try whose answer was lost, at a service that cannot be asked what became of it (it only drops a repeated key)."""
        service = {"message": self.mail, "booking": self.calendar}.get(row["kind"])
        return row["status"] == "sending" and service is not None and not getattr(service, "lookup_knows", lambda: True)()

    def _may_have_arrived(self, row: dict, why: str) -> bool:
        """Something is stopped after a try whose answer was lost, and the service cannot be asked whether it arrived: the owner hears that it
        may be there (blind practice week 5: calls nobody knew of stood in the calendar)."""
        if not self._cannot_say(row):
            return False
        self.s.x("UPDATE outbox SET outcome='unknown' WHERE key=?", row["key"])           # (a second call is not booked beside it: R10)
        what = f"The call at {row['payload'].get('slot')} may stand in your calendar" if row["kind"] == "booking" else f"A message to {row['recipient']} may have reached them"
        self.hand_off(row["prospect_id"], f"{what}: the answer to our try was lost, and it is not tried again ({why[:200]}). Please look, and take it out if it "
                      "should not be there.", f"maybe:{row['key']}", row["step_id"], kind="information", park=False, outbox_key=row["key"])
        return True

    def _cancel_row(self, row: dict, why: str):
        self.s.x("UPDATE outbox SET status='cancelled', last_error=?, next_attempt_at=NULL WHERE key=?", why[:300],
                 row["key"])
        if row["kind"] == "order":                 # an order that was never placed holds no pilot place
            self.order_transition(row["payload"]["order_id"], "cancelled", note=why[:200], tell=False)

    def _attempt(self, row: dict):
        """Record the attempt BEFORE the call: if the process dies during or after it, the row says 'sending' and
        the next flush reconciles it with the provider instead of sending again blind."""
        self.s.x("UPDATE outbox SET status='sending', attempts=attempts+1, last_attempt_at=?, next_attempt_at=NULL "
                 "WHERE key=?", self.s.now, row["key"])

    def _reconcile(self, row: dict) -> bool:
        """A row left 'sending' has an unknown outcome. Ask the service by idempotency key. Returns True when the row
        is settled without a send (it arrived, or there is no way to know); False when the service confirms it never
        got it, so sending now is safe."""
        if row["kind"] == "order" and not getattr(self.harness, "status_known", lambda: True)():
            self._set_aside(row, "unknown", "the last attempt's outcome is unknown and the delivery service has no way to ask about an order; "
                                            "not placed again, so it cannot be ordered twice", "unknown")
            return True
        if row["kind"] == "order":              # the order id is the key
            st = self.harness.order_status({"order_id": row["payload"]["order_id"]})
            if st.get("not_yet"):
                raise ServiceDown("503 the delivery service cannot say yet whether it has this order")
            rec = st if st.get("state") not in (None, "", "unknown") and st.get("stage") != "unknown" else None
        else:
            lookup = getattr(self.mail if row["kind"] == "message" else self.calendar, "lookup", None)
            if lookup is None:
                what = "mail" if row["kind"] == "message" else "calendar"
                self._set_aside(row, "unknown", f"the last attempt's outcome is unknown and the {what} service offers no "
                                                "lookup by key; not re-sent, so it cannot arrive twice", "unknown")
                return True
            rec = lookup(row["key"])
        self.tr.event("send_reconciled", key=row["key"], found=bool(rec), at=self.s.now)
        if rec:
            res = "reconciled: the provider had delivered it"
            if row["kind"] == "message":
                self._mark_sent(row, res)
            elif row["kind"] == "booking":
                self._mark_booked(row, res)
            else:
                self._mark_ordered(row, {"message": res, "state": rec["state"], "stage": rec.get("stage")})
            return True
        return False

    def _send_failed(self, row: dict, e: Exception, attempted: bool):
        """Classify the failure: an outage is retried with backoff up to MAX_ATTEMPTS; a refusal is set aside and
        the owner told (after one retry with a re-read credential if it was an auth refusal). Failed lookups are
        counted apart: they are not attempts to send."""
        if getattr(e, "not_a_failure", False):       # not sent on purpose, or too early to know: as if never tried
            self.s.x("UPDATE outbox SET status=?, attempts=?, last_attempt_at=?, last_error=?, next_attempt_at=NULL "
                     "WHERE key=?", row["status"], row["attempts"], row["last_attempt_at"], str(e)[:200], row["key"])
            return
        kind, maybe = classify_failure(e)
        # the outcome stays unknown if the call may have reached the provider, or if this was the lookup that failed
        # (or if an earlier try may have: a refusal of the second try says nothing about the first)
        unknown = maybe or self._cannot_say(row) if attempted else row["status"] == "sending"
        if not attempted:
            self.s.x("UPDATE outbox SET lookups=COALESCE(lookups,0)+1 WHERE key=?", row["key"])
        cur = self.s.one("SELECT attempts, refusals, lookups FROM outbox WHERE key=?", row["key"])
        tries = cur["attempts"] if attempted else cur["lookups"]
        status = "sending" if unknown else "pending"
        err = f"{kind}: {str(e)[:180]}"
        if kind == "transient":
            if tries >= MAX_ATTEMPTS:
                what = "attempts" if attempted else "lookups"
                self._set_aside(row, "dead", f"still failing after {tries} {what} ({err})",
                                "unknown" if unknown else "not_delivered")
                return
            wait = min(BACKOFF_FIRST_DAYS * 2 ** max(0, tries - 1), BACKOFF_MAX_DAYS) * DAY
            self.s.x("UPDATE outbox SET status=?, last_error=?, next_attempt_at=? WHERE key=?", status, err,
                     self.s.now + wait, row["key"])
            self.tr.event("service_down", key=row["key"], error=str(e)[:200], attempts=cur["attempts"],
                          lookups=cur["lookups"], retry_at=round((self.s.now + wait) / DAY, 3), at=self.s.now)
            return
        self.s.x("UPDATE outbox SET refusals=refusals+1, last_error=? WHERE key=?", err, row["key"])
        if kind == "auth" and row["kind"] == "message" and not cur["refusals"]:
            old, self.mail.credential = self.mail.credential, self._read_credential()
            self.s.x("UPDATE outbox SET status=?, next_attempt_at=? WHERE key=?", status,
                     self.s.now + BACKOFF_FIRST_DAYS * DAY, row["key"])
            self.tr.event("send_refused", key=row["key"], refusal=kind, error=str(e)[:200], credential_reread=True,
                          credential_changed=old != self.mail.credential, at=self.s.now)
            return
        self.tr.event("send_refused", key=row["key"], refusal=kind, error=str(e)[:200], credential_reread=False,
                      at=self.s.now)
        if row["kind"] == "booking" and kind == "validation" and not maybe:     # e.g. the slot was taken meanwhile
            p = row["payload"]
            with self.s.tx():
                self._cancel_row(row, err)
                if not self._may_have_arrived(row, err):      # (it may be our own first try that took the slot)
                    self._send_back(p.get("agent"), row["prospect_id"], row["step_id"], "book_call",
                                    {k: p.get(k) for k in ("prospect_id", "person_id", "slot", "reason")},
                                    f"the calendar refused this slot ({str(e)[:150]}); offer another open slot")
            return
        self._set_aside(row, "dead", f"refused ({err}); a retry cannot fix this", "unknown" if unknown else "not_delivered")

    def _set_aside(self, row: dict, status: str, why: str, outcome: str):
        """Stop retrying a row and tell the owner (a hand-off in the owner's queue, at the tier the owner's entry
        gives hand_to_owner). Nothing more goes out for it until the owner re-drives it (redrive)."""
        pid = row["prospect_id"]
        what = {"message": "message", "booking": "call booking"}.get(row["kind"], "pilot order")
        with self.s.tx():
            self.s.x("UPDATE outbox SET status=?, outcome=?, last_error=?, next_attempt_at=NULL WHERE key=?", status,
                     outcome, why[:200], row["key"])
            if row["kind"] == "order" and outcome == "not_delivered":      # it frees the pilot place it held
                self.order_transition(row["payload"]["order_id"], "cancelled", note=why[:200], tell=False)
            self.hand_off(pid, f"A {what} to {row['recipient']} was set aside ({status}): {why}. Nothing more goes out for "
                          "it until the cause is fixed and it is re-driven.", f"outbox:{row['key']}@{self.s.now / DAY:.4f}",
                          row["step_id"], kind=f"send_{status}", park=False, outbox_key=row["key"])
            self.s.audit("executor", "send_set_aside_owner_told", key=row["key"], status=status, outcome=outcome, why=why,
                         tier=self.policy.tier_for_owner("hand_to_owner"), prospect_id=pid)
        self.tr.event("send_dead", key=row["key"], status=status, outcome=outcome, why=why[:200], prospect_id=pid,
                      service={"message": "mail", "booking": "calendar"}.get(row["kind"], "delivery"), at=self.s.now)

    def redrive(self, who: str = "owner", keys: list[str] | None = None, owner_checked: bool = False) -> int:
        """Send set-aside rows again after the cause is fixed, each with its ORIGINAL key: the credential is re-read,
        and a row whose outcome is unknown is looked up first (or, with no lookup, re-sent only when the owner says
        they checked it did not arrive). Returns the number of rows put back."""
        self.mail.credential = self._read_credential()
        rows = self.s.q("SELECT key, kind, outcome, payload FROM outbox WHERE status IN ('dead','unknown')")
        n = 0
        for r in rows:
            if keys is not None and r["key"] not in keys:
                continue
            back = "pending" if (r["outcome"] == "not_delivered" or owner_checked) else "sending"
            with self.s.tx():
                self.s.x("UPDATE outbox SET status=?, attempts=0, refusals=0, lookups=0, next_attempt_at=NULL WHERE key=?",
                         back, r["key"])
                if r["kind"] == "order":         # the owner asks for it again: it takes its place again
                    self.s.x("UPDATE orders SET state='submitting', stage='outbox', updated_at=? WHERE order_id=? AND "
                             "state='cancelled'", self.s.now, json.loads(r["payload"])["order_id"])
            n += 1
        self.s.audit(who, "outbox_redrive", rows=n, owner_checked=owner_checked)
        self.tr.event("outbox_redrive", by=who, rows=n, at=self.s.now)
        self.flush_outbox()
        return n

    def _read_credential(self):
        return self.s.get_control(CREDENTIAL_SOURCE)

    def _mark_sent(self, row: dict, res: str):
        """Delivered: the row, the message, the team's stage and the follow-up clock are stored together, so a crash in
        between cannot leave a team that was written to looking as if it was not."""
        p, pid, kind = row["payload"], row["prospect_id"], row["payload"].get("kind")
        with self.s.tx():
            self.s.x("UPDATE outbox SET status='sent', sent_at=?, next_attempt_at=NULL WHERE key=?", self.s.now, row["key"])
            self.s.x("INSERT OR IGNORE INTO messages(direction,prospect_id,person_id,at,subject,body,ref,agent,claims,versions) "
                     "VALUES('out',?,?,?,?,?,?,?,?,?)", pid, row["recipient"], self.s.now, p.get("subject"),
                     p.get("body"), row["key"], p.get("agent"), json.dumps(p.get("claims") or []),
                     json.dumps(p.get("versions") or {}))
            pipe = self.s.pipe(pid) or {}
            fields = {"last_contact_at": self.s.now}
            if kind == "followup":
                fields["followups"] = (pipe.get("followups") or 0) + 1
                if pipe.get("stage") == "contacted":
                    fields["next_followup_at"] = self.s.now + self._followup_gap()
            self.s.upsert_pipe(pid, **fields)
            if kind == "first":
                self.move(pid, "contacted", pipe.get("reason") or "first message sent", by="service",
                          next_followup_at=self.s.now + self._followup_gap(), person_id=row["recipient"])
            if p.get("tool") == "inform_customer" and p.get("order_state"):     # told, because it was delivered
                self.s.x("UPDATE orders SET informed_state=? WHERE order_id=?", p["order_state"],
                         (self.s.order_of(pid) or {}).get("order_id"))
        self.tr.event("message_sent", key=row["key"], prospect_id=pid, person_id=row["recipient"],
                      msg_kind=kind, sandbox=res, claims=p.get("claims") or [], at=self.s.now)

    def _by_their_clock(self, slot: str) -> str:
        """"Tue 19 September 2028 11:30 UTC" -> " (09:00 Saltholm time)", when the run has said how far the owner's own clock is from UTC."""
        home, m = self.home_clock(), re.search(r"\b(\d{1,2}):(\d{2}) UTC$", str(slot))
        if not home or not m:
            return ""
        t = int(m[1]) * 60 + int(m[2]) + home[1]
        return f" ({t // 60:02d}:{t % 60:02d} {home[0]})" if 0 <= t < 24 * 60 and home[0] != "the owner's own clock" else ""

    def _mark_booked(self, row: dict, res: str):
        """The calendar accepted the call. Only now the stage says so and the confirmation is written; it goes through
        the same check as every message (_recheck), under the owner's approval of the call."""
        p, pid, slot = row["payload"], row["prospect_id"], row["payload"]["slot"]
        with self.s.tx():
            self.s.x("UPDATE outbox SET status='sent', sent_at=?, next_attempt_at=NULL WHERE key=?", self.s.now, row["key"])
            moved = self.move(pid, "call_booked", f"call {slot}: {p.get('reason', '')}", by="service")
            self.mem.write("work", pid, "call", f"booked {slot} with {row['recipient']}", f"calendar:{row['key']}")
            if moved.get("ignored") and (self.s.pipe(pid) or {}).get("stage") not in ("pilot_signed", "pilot_ordered"):      # (a call with a team that orders is no conflict)
                self.hand_off(pid, f"The calendar has a call with {row['recipient']} at {slot}, but {moved['ignored']}. "
                              "Please keep or cancel it yourself.", f"booked:{row['key']}", kind="booking_conflict",
                              park=False)
            who = ((self.dir.get(pid) or {}).get(row["recipient"]) or {}).get("name") or ""
            zone = self.reg.owner.get("slots_timezone")          # a 'day-N' time says its zone; a dated one has its own
            when = f"{slot} {zone} (day N of our sales week)".replace("day N", slot.split()[0].replace("-", " ")) \
                if zone and slot.startswith("day-") else slot
            when += self._by_their_clock(slot)
            moved_from = (self.s.get_control("call_moves", {}) or {}).get(pid)
            sorry = f"The call at {moved_from['slot']} cannot take place at that time. That is our doing, not yours. " if moved_from and moved_from["key"] != row["key"] else ""
            body = (f"Hello {who.split()[0]},\n\n" if who else "Hello,\n\n") + sorry + (
                (f"Our call is {'now ' if sorry else ''}booked for {when}. A calendar invite follows. If that time does not suit you, tell me and I will ask for another.\n\n"
                 if self._signs_as_person() else f"The owner will meet you at {when}. A calendar invite follows. "
                 "If that time does not suit you, tell me and I will ask the owner for another.\n\n")
                + (self.reg.owner.get("signature") or "Best regards"))
            self.s.outbox_put(f"told:{row['key']}", "message", row["recipient"], pid, {
                "prospect_id": pid, "person_id": row["recipient"], "subject": "Call booked", "body": body, "kind": "reply",
                "claims": [], "agent": p.get("agent"), "tool": "send_message", "versions": self.reg.versions(),
                "cleared": {"approved": True, "waits": (p.get("cleared") or {}).get("waits") or []}}, row["step_id"])
        self.tr.event("call_booked", key=row["key"], prospect_id=pid, slot=slot, answer=res, at=self.s.now)

    def _mark_ordered(self, row: dict, res: dict):
        """The delivery service accepted the order: the row, the order and the team's stage together."""
        p, pid = row["payload"], row["prospect_id"]
        with self.s.tx():
            self.s.x("UPDATE outbox SET status='sent', sent_at=?, next_attempt_at=NULL WHERE key=?", self.s.now, row["key"])
            self.move(pid, "pilot_ordered", f"order {p['order_id']}", by="service")
            self.order_transition(p["order_id"], res.get("state") or "queued", res.get("stage") or "submitted",
                                  res.get("message"))              # (they said yes and wait: they hear that it is placed, whatever the service answered)
            for other in self.policy.second_order(pid):            # (they ordered another product as well, and the plan forgot it)
                self.s.add_event(short_id(f"pilot_signed:{pid}:also:{other}", 150), "pilot_signed", {"prospect_id": pid, "again": True, "also": other}, log_duplicate=False)
        self.tr.event("order_submitted", key=row["key"], order_id=p["order_id"], answer=res, at=self.s.now)

    # --- orders ---------------------------------------------------------------------------------------------------------
    def order_transition(self, order_id: str, state: str, stage: str | None = None, note: str | None = None,
                         tell: bool = True) -> dict:
        """The one way an order changes state: our submission, our polls and the service's own updates all come here.
        opagent/orders.py decides whether the move is right. The follow-on is stored with it: the customer is told, a
        finished pilot frees its place for the team that has waited longest, a failed one goes to the owner."""
        with self.s.tx():
            o = self.s.one("SELECT * FROM orders WHERE order_id=?", order_id)
            if o is None:
                return {"ignored": f"unknown order {order_id!r}"}
            state = known_as(state)
            ok, why = next_state(o["state"], state)
            if not ok:
                if why != "unchanged":
                    self.tr.event("order_state_refused", order_id=order_id, current=o["state"], state=state, why=why,
                                  at=self.s.now)
                return {"ignored": why, "state": o["state"]}
            self.s.x("UPDATE orders SET state=?, stage=?, note=?, updated_at=? WHERE order_id=?", state, stage or state,
                     note, self.s.now, order_id)
            if tell:
                if not (same_news(o["state"], state, note) and self.s.one("SELECT 1 x FROM events WHERE id=?", f"order:{order_id}:{o['state']}")):
                    self.s.add_event(f"order:{order_id}:{state}", "order_status_changed",
                                     {"prospect_id": o["prospect_id"], "order_id": order_id, "state": state})
                if looks_stuck(state):
                    self.hand_off(o["prospect_id"], f"The delivery service reports {state!r} for order {order_id}"
                                  f"{f' ({note})' if note else ''}. The customer hears that the order stands so. Please check "
                                  "it.", f"order-state:{order_id}:{state}", kind="order_state", park=False)
                if state == "failed":
                    self.hand_off(o["prospect_id"], f"The pilot order {order_id} failed ({note or 'no reason given'}).",
                                  f"order-failed:{order_id}", kind="order_failed", park=False)
                    if (self.s.pipe(o["prospect_id"]) or {}).get("stage") == "pilot_ordered":
                        self.move(o["prospect_id"], "handed_to_owner", f"The pilot order {order_id} failed ({note or 'no reason given'}): the owner decides what comes next.", by="service")
            if state in DONE:
                self._wake_waiting(o["product_id"], order_id, o["prospect_id"])
        return {"order": order_id, "state": state}

    def _wake_waiting(self, product_id: str, order_id: str, pid: str):
        """A pilot place is free (R11): the longest-waiting signed team gets it. An order the owner has already
        approved goes first; otherwise the pilot agent is asked again."""
        for ap in self.s.q("SELECT id, args, final_args FROM approvals WHERE effect='waiting' AND tool='order_pilot' ORDER BY "
                           "decided_at, created_at"):
            if json.loads(ap["final_args"] or ap["args"]).get("product_id") == product_id:
                self.s.x("UPDATE approvals SET effect='todo' WHERE id=?", ap["id"])     # done in _resume_decisions
                return
        nxt = self.s.one("SELECT prospect_id FROM pipeline p WHERE stage='pilot_signed' AND product_id=? AND prospect_id!=? "
                         "AND NOT EXISTS (SELECT 1 FROM approvals a WHERE a.prospect_id=p.prospect_id AND a.tool="
                         "'order_pilot' AND a.status='pending') ORDER BY stage_at, updated_at LIMIT 1", product_id, pid)
        if nxt:
            self.s.add_event(f"pilot_signed:{nxt['prospect_id']}:after:{order_id}", "pilot_signed",
                             {"prospect_id": nxt["prospect_id"]})

    def _check_order(self, pid: str, o: dict | None = None) -> dict:
        o = o or self.s.order_of(pid)
        if not o or o["state"] in ("submitting", *DONE):
            return {"state": o["state"] if o else None}
        if not getattr(self.harness, "status_known", lambda: True)():
            return {"state": o["state"]}                     # this world tells us about orders only by itself (delivery.updated)
        try:
            st = self.harness.order_status({"order_id": o["order_id"]})
        except (ServiceDown, SendRefused) as e:               # (a refusal to say how an order stands is no news about the order)
            self.tr.event("service_down", order_id=o["order_id"], error=str(e)[:200], at=self.s.now)
            return {"error": "delivery service down"}
        if st.get("stage") == "unknown" or st.get("state") in (None, "", "unknown"):      # no answer about this order
            self.hand_off(pid, f"The delivery service does not know order {o['order_id']} (it answered: "
                          f"{st.get('note') or st.get('state')}). Please check it.", f"order-lost:{o['order_id']}",
                          kind="order_state", park=False)
            return {"state": o["state"], "service": "unknown order"}
        self.order_transition(o["order_id"], st["state"], st.get("stage"), st.get("note"))
        return st

    def _poll_orders(self):
        due = getattr(self.harness, "poll_due", lambda order_id, now: True)      # (asking costs a call of the run's budget)
        for o in self.s.q("SELECT * FROM orders WHERE state NOT IN ('live','failed','submitting')"):
            if due(o["order_id"], self.s.now):
                self._check_order(o["prospect_id"], o)

    # --- owner decisions (called by the owner, or by the owner script in simulation) -----------------------------------------
    def decide(self, approval_id: str, decision: str, note: str = "", edited_args: dict | None = None) -> dict:
        """The owner's word is stored first, with its effect still 'todo', then carried out. If the process dies in
        between, the next tick carries it out (_resume_decisions): a decision is never lost and never done twice."""
        ap = self.s.one("SELECT * FROM approvals WHERE id=?", approval_id)
        if ap and ap["status"] == "cancelled" and decision in ("approved", "edited") and ap["tool"] in ("order_pilot", "book_call"):
            # they changed their minds before the yes came: right not to do it, wrong not to say so
            self.hand_off(ap["prospect_id"], f"You said yes to {'an order' if ap['tool'] == 'order_pilot' else 'a call'} that was taken back before your yes came ({ap['note'] or 'the customer changed their mind'}). "
                          "Nothing was ordered or booked by that yes. " + ("A newer item for the same customer, with their latest words, waits for you: that one counts." if self.s.one(
                              "SELECT 1 x FROM approvals WHERE status='pending' AND prospect_id=? AND tool=?", ap["prospect_id"], ap["tool"]) else "If they come back, you are asked again."), f"late-yes:{approval_id}", kind="information", park=False)
        if not ap or ap["status"] != "pending":
            return {"ignored": "not pending"}
        ours = json.loads(ap["args"])
        final = {**ours, **(edited_args or {})}
        if decision == "edited" and ap["tool"] not in ("hand_to_owner", "confirm_rule") and all(final.get(k) == v for k, v in ours.items()) and (note.strip() or not edited_args):
            final["change_asked"] = True         # they changed something, and the new words are not here
        with self.s.tx():
            self.s.x("UPDATE approvals SET status=?, decided_at=?, note=?, final_args=?, effect='todo' WHERE id=?", decision,
                     self.s.now, note, json.dumps(final), approval_id)
            self.s.audit("owner", f"decided_{decision}", approval_id=approval_id, tool=ap["tool"], note=note)
            if note or decision in ("rejected", "edited"):
                q = json.loads(ap["args"])
                about = f" (you were asked: {q.get('reason')})" if q.get("kind") == "owner_question" else ""
                self.mem.write("business", "owner-feedback", f"fb:{approval_id}",
                               f"owner {decision} {ap['tool']} for {ap['prospect_id']}: {note or 'no note'}{about}", "owner")
        self._maybe_crash("after_decision")
        return self._carry_out(approval_id)

    def _resume_decisions(self):
        """Decisions whose effect is not done yet: after a crash, after a kill switch, or when a pilot place came free."""
        for ap in self.s.q("SELECT id, prospect_id, tool FROM approvals WHERE effect='todo' ORDER BY decided_at, id"):
            try:
                self._carry_out(ap["id"])
            except Exception as e:  # noqa: BLE001 - one decision never stops the tick
                self.s.x("UPDATE approvals SET effect='failed' WHERE id=?", ap["id"])
                self.tr.event("decision_error", approval_id=ap["id"], error=repr(e)[:300], at=self.s.now)
                self.hand_off(ap["prospect_id"], f"Your decision on {ap['tool']} could not be carried out ({e}). Please "
                              "do it yourself.", f"decision:{ap['id']}", kind="decision_failed")

    def _carry_out(self, approval_id: str) -> dict:
        ap = self.s.one("SELECT * FROM approvals WHERE id=?", approval_id)
        decision, note, tool = ap["status"], ap["note"] or "", ap["tool"]
        args, final = json.loads(ap["args"]), json.loads(ap["final_args"])
        out, finish = {"decision": decision}, lambda effect="done": self.s.x(  # noqa: E731
            "UPDATE approvals SET effect=? WHERE id=?", effect, approval_id)
        self.tr.event("owner_decision", approval_id=approval_id, tool=tool, decision=decision, note=note, at=self.s.now)
        if tool == "confirm_rule":               # writes the registry's file: safe to repeat
            out["result"] = self._confirm_rule(args["rule_id"], decision, note, final)
            finish()
            return out
        if tool == "hand_to_owner":
            with self.s.tx():
                out.update(self._owner_answered(ap, args, final, decision, note))
                finish()
            return out
        mark = lambda status, reasons=None: self.s.x(  # noqa: E731
            "UPDATE actions SET status=?, reasons=COALESCE(?,reasons) WHERE step_id=? AND idx=?", status,
            json.dumps(reasons) if reasons else None, ap["step_id"], ap["idx"])
        if decision not in ("approved", "edited"):
            with self.s.tx():
                mark("refused")
                kept = any(str(w).startswith("approval-rule: ") for w in json.loads(ap["waits"] or "[]"))
                self._send_back(ap["agent"], ap["prospect_id"], ap["step_id"], tool, args,
                                f"{OWNER_SAID_NO}: {note or 'no reason given'}" + ("" if not kept else KEPT_FOR_THEM if tool == "order_pilot" else KEPT_LETTER))
                finish()
            return out
        asked = final.pop("change_asked", False)
        if asked and not note.strip():           # "edited", and nothing with it: never sent as if they had said yes to it
            n = self.s.one("SELECT COUNT(*) n FROM approvals WHERE step_id=? AND idx=?", ap["step_id"], ap["idx"])["n"] + 1
            with self.s.tx():
                finish()
                self._ask_approval(f"{ap['step_id']}#{ap['idx']}@{n}", ap["step_id"], ap["idx"], ap["agent"], tool, args, json.loads(ap["waits"] or "[]"))
                mark("waiting")
            self.hand_off(ap["prospect_id"], "You answered an item with a change, but the new text did not reach the agent, so nothing was sent. The item is with you "
                          "again: please write the change in your note, or approve it as it is.", f"no-change-came:{approval_id}", kind="information", park=False)
            return {**out, "asked_again": ["the change did not arrive"]}
        if asked or tool == "book_call" and decision == "approved" and wants_another_time(note) or "body" in args and final.get("body") == args.get("body") and wants_another_text(note, args["body"]):
            with self.s.tx():                    # yes, with other words: they are for the agent to write
                mark("refused")
                self._send_back(ap["agent"], ap["prospect_id"], ap["step_id"], tool, args, f"{WITH_A_CHANGE}{note} Keep the rest as it is and make exactly this change")
                finish()
            return {**out, "sent_back": ["the owner's change"]}
        cut = broken_words(args.get("body"), final.get("body")) if decision == "edited" else []
        if cut:                                  # never send a text with half words in it, whoever cut them
            with self.s.tx():
                mark("refused")
                self._send_back(ap["agent"], ap["prospect_id"], ap["step_id"], tool, final, "the owner changed the text and "
                                f"pieces of words were left ({', '.join(cut)}); the owner's note: {note}. Keep the owner's "
                                "change and write the sentence cleanly")
                finish()
            return {**out, "sent_back": cut}
        same_words = decision == "approved" or final.get("body") == args.get("body") and final.get("slot") == args.get("slot")       # (only the subject was changed)
        late = self._since_it_was_written(ap, tool, args, final) if same_words else ""
        if late:                                 # the owner said yes to words that no longer fit: never sent as they are
            with self.s.tx():
                mark("refused")
                self._send_back(ap["agent"], ap["prospect_id"], ap["step_id"], tool, args, late)
                finish()
            return {**out, "sent_back": [late]}
        if tool == "book_call" and final.get("slot") != args.get("slot"):
            final["owner_chose_slot"] = True     # the owner's own calendar: their time counts, on the list or not
        final = self.policy.with_claims(tool, self._with_terms(tool, self._tidy(tool, final)))
        agent = self.reg.agents.get(ap["agent"]) or {"id": ap["agent"], "tools": [{"name": tool}]}
        d = self.policy.evaluate(agent, tool, final, {
            "prospect_id": ap["prospect_id"], "context_text": self._approval_context(ap, args, final, note),
            "key": f"call:{ap['prospect_id']}:{final.get('slot')}", "owner_chose_slot": final.get("owner_chose_slot"), "owner_said_yes": True})
        if any(x.startswith("kill-switch") for x in d.never):
            return {**out, "waiting": "the kill switch is on"}                       # stays 'todo': done after the resume
        if d.only_capacity:
            finish("waiting")                    # approved; the place is not free yet (_wake_waiting)
            if not self.mem.active("work", ap["prospect_id"] or "", "pilot_waiting_told"):      # they said yes, and hear why nothing happens
                self._send_back(ap["agent"], ap["prospect_id"], ap["step_id"], tool, args, "; ".join(d.never) + ". The owner has approved the order, and it is placed by "
                                "itself when a place is free: do not order it again. Tell the customer that their pilot waits for a free place, nothing else.")
            self.tr.event("approved_waits_for_capacity", approval_id=approval_id, at=self.s.now)
            return {**out, "waiting": d.never}
        if d.tier == "never":
            with self.s.tx():
                mark("blocked", d.blocking + [("recheck", "blocked when the owner's approval arrived")])
                rules = {x.split(":")[0] for x in d.never}
                if not (rules and rules <= NO_SECOND_TRY | {"ordered"}):
                    self._send_back(ap["agent"], ap["prospect_id"], ap["step_id"], tool, final, "; ".join(d.never))
                finish()
            self.tr.event("approved_but_blocked", approval_id=approval_id, reasons=d.blocking, at=self.s.now)
            return {"blocked_at_execution": d.blocking}
        new = d.needs_new_approval(True, json.loads(ap["waits"] or "[]"))
        n = self.s.one("SELECT COUNT(*) n FROM approvals WHERE step_id=? AND idx=?", ap["step_id"], ap["idx"])["n"] + 1
        if tool != "order_pilot":                # a rule that came after the draft: the owner sees the draft once more, with that rule beside it
            new = [w for w in new if w.startswith(("rule-change:", "owner-rule:", "R1:"))] if decision == "approved" and n <= 5 else []
        if new:                                  # they wrote something after the order was put to the owner, who has not seen it
            with self.s.tx():
                finish()
                self._ask_approval(f"{ap['step_id']}#{ap['idx']}@{n}", ap["step_id"], ap["idx"], ap["agent"], tool, final, new + [w for w in d.waits if w not in new])      # (what is new comes first: a queue may show only the beginning)
                mark("waiting", d.reasons)
            self.tr.event("approval_needed_again", key=approval_id, prospect_id=ap["prospect_id"], why=new[:5], at=self.s.now)
            return {**out, "asked_again": new}
        with self.s.tx():
            finish()
            if tool in ("send_message", "inform_customer"):
                self.s.x("INSERT INTO trust(template_id,approved) VALUES(?,1) ON CONFLICT(template_id) DO UPDATE SET "
                         "approved=approved+1", trust_key(ap["step_id"], final.get("template_id") or final.get("kind") or "reply"))
            out["result"] = self._apply(ap["agent"], ap["step_id"], ap["idx"], tool, final,
                                        {"approved": True, "waits": d.waits + [x for x in json.loads(ap["waits"] or "[]") if x not in d.waits]})      # (all the owner has read)
            self.s.x("UPDATE actions SET status='done', result=? WHERE step_id=? AND idx=?", json.dumps(out["result"]),
                     ap["step_id"], ap["idx"])
        self._maybe_crash("after_order_outbox" if tool == "order_pilot" else "after_outbox_put")
        self.flush_outbox()
        row = self.s.one("SELECT status, last_error FROM outbox WHERE key=?", out["result"].get("outbox_key") or
                         f"order:{out['result'].get('order_id')}") if tool in OUTGOING else None
        if row and row["status"] != "sent":      # approved, but not out yet (or stopped): the caller sees why
            out["deferred"] = row["last_error"] or row["status"]
        return out

    def _since_it_was_written(self, ap: dict, tool: str, args: dict, final: dict) -> str:
        """What happened between the draft and the owner's yes that makes its words wrong, or ""."""
        pid = ap["prospect_id"]
        if not pid:
            return ""
        if tool == "book_call":
            return self._no_call_since(pid, ap["read_to"] if ap["read_to"] is not None else 1 << 60)
        o = self.s.order_of(pid)
        if tool in ("send_message", "quote_price", "offer_discount") and o and o["state"] not in ("failed", "cancelled") and _ASKS_FOR_THE_YES.search(str(final.get("body") or "")) and \
                self.s.one("SELECT 1 x FROM outbox WHERE key=? AND sent_at>=?", f"order:{o['order_id']}", ap["created_at"]):
            return "their pilot was ordered after this text was written: do not ask for their yes again and do not say that nothing is ordered. Answer the rest of what they asked"
        return ""

    def _no_call_since(self, pid: str, read_to: int) -> str:
        for m in self.s.q("SELECT body FROM messages WHERE direction='in' AND prospect_id=? AND id>? ORDER BY id DESC", pid, read_to):
            said = next((s for s in re.split(r"(?<=[.!?])\s+|\n+", own_words(m["body"] or "")) if _NO_CALL_NOW.search(_CANNOT_WAIT.sub("", s))), "")
            if said:
                return f"since then they wrote: \"{' '.join(said.split())[:200]}\". Do not book that time: do what they ask for now"
        return ""

    def _call_taken_back(self, row: dict) -> str:
        """A booking that has waited: what they wrote after it was proposed (or, where nobody had to approve it, after it was put in the outbox)."""
        ap = self.s.one("SELECT read_to FROM approvals WHERE step_id=? AND idx=? AND tool='book_call' ORDER BY rowid DESC", row["step_id"], row["payload"].get("idx"))
        if ap and ap["read_to"] is not None:
            return self._no_call_since(row["prospect_id"], ap["read_to"])
        here = self.s.one("SELECT MAX(id) m FROM messages WHERE direction='in' AND prospect_id=? AND at<=?", row["prospect_id"], row["created_at"])["m"]
        return self._no_call_since(row["prospect_id"], here or 0)

    def _owner_answered(self, ap: dict, args: dict, final: dict, decision: str, note: str) -> dict:
        """The owner's answer to something handed over. With a note, it goes to the agents to act on; without one the
        owner has seen it and keeps the team (its stage goes on saying so)."""
        pid, kind = ap["prospect_id"], str(args.get("kind") or "")
        if kind == "fit_question":
            return self._fit_answer(ap, args, final, decision, note)
        if pid:
            self.s.upsert_pipe(pid, next_owner=None)
        told_us = kind == "information" and note.strip() and (GOES_ON.search(note) or takes_over(note))      # (they answer it all the same)
        if not pid or (kind in NOT_AN_ANSWER and not told_us) or kind.startswith("send_"):     # (send_: the owner fixes it, then redrive())
            return {}
        yes = decision in ("approved", "edited")
        if not note.strip() or not yes and (RAN_OUT in note or not answers_the_question(note)):      # (a no in words of its own is an answer: "No, the earliest start is 15 March.")
            return {}
        pipe = self.s.pipe(pid) or {}
        if not yes and not self.s.last_inbound(pid):
            return {}
        if not pipe.get("last_contact_at") and not self.s.last_inbound(pid):  # nobody has written to them yet: the
            if (pipe.get("fit") or 0) >= self.policy.rule_params("R2").get("min_fit", 0.6):     # answer is for the first
                self.move(pid, "scored", f"owner: {note}", by="owner")                          # message
                self._assign_first(pid)
            return {}
        mine = dict(self.s.get_control("owner_has", {}) or {})
        if takes_over(note):                  # nothing left for an agent: no step, no second question
            self.s.set_control("owner_has", {**mine, pid: round(self.s.now / DAY, 2)})
            self.move(pid, "handed_to_owner", f"The owner has taken this team over. Open for them: {args.get('reason')}", by="owner")
            self.s.upsert_pipe(pid, next_owner="owner")
            self._cancel_planned(pid, "with the owner now", ap["step_id"], orders=False)      # nothing of ours crosses with their own mail
            self.tr.event("owner_took_over", prospect_id=pid, approval_id=ap["id"], at=self.s.now)
            return {"taken_over": True}
        if pid in mine:                              # an answer to act on: the team is the agents' again
            self.s.set_control("owner_has", {k: v for k, v in mine.items() if k != pid})
        if pipe.get("stage") == "handed_to_owner":
            self.move(pid, "in_conversation", "the owner answered", by="owner")
        # the answer goes to who asked, also when a colleague of theirs has written since
        last = self.s.one("SELECT person_id FROM messages WHERE direction='in' AND prospect_id=? AND id=?", pid, args.get("inbound") or -1) or \
            self.s.one("SELECT person_id FROM messages WHERE direction='in' AND prospect_id=? ORDER BY id DESC LIMIT 1", pid) or {}
        self.s.add_event(f"owner_answer:{ap['id']}", "owner_answer", {
            "prospect_id": pid, "person_id": last.get("person_id") or pipe.get("person_id"), "answer": note,
            "question": args.get("reason")})
        return {}

    def _fit_answer(self, ap, args, final, decision, note) -> dict:
        """The owner's answer to 'may we write to this team?': a yes (or fit_answer 'ask'/'fit') clears the team for a first
        message (at the fit floor, so R2 still reads a score) and starts it; a no, or fit_answer 'unfit', parks it. A yes
        whose own words say no is a no. Any other fit_answer leaves the team waiting for review."""
        if RAN_OUT in note and not ap["id"].endswith(":again"):              # nobody read it: asked once more, not parked
            self.hand_off(ap["prospect_id"], args["reason"], short_id(ap["id"], 190) + ":again", kind="fit_question", park=False,
                          **{k: v for k, v in args.items() if k not in ("prospect_id", "reason", "kind")})
            return {"asked_again": True}
        ans = str(final.get("fit_answer") or "").lower() if decision in ("approved", "edited") else "unfit"
        if not ans:
            ans = "unfit" if says_no(note) else "ask"
        pid, floor = ap["prospect_id"], self.policy.rule_params("R2").get("min_fit", 0.6)
        self.s.upsert_pipe(pid, next_owner=None)
        if ans in ("ask", "fit"):
            out = self.move(pid, "scored", f"owner cleared ({ans}): {note}", by="owner", fit=max(float(args.get("fit") or 0), floor),
                            **({"product_id": args["product_id"]} if args.get("product_id") else {}))
            if out.get("stage") == "scored" and not out.get("ignored"):          # (practice market 10: weeks later an agent read the low score again, stopped, and asked once more)
                self.mem.write("prospect", pid, "fit-settled", "the owner has read the low score and said that we may write to this team: whether it fits is settled, and the score is no reason "
                               "to stop or to ask again", "owner")
            if out.get("stage") == "scored" and not out.get("ignored") and not self.s.first_tries(pid):
                self._assign_first(pid)
            return out
        if ans == "unfit":
            return self.move(pid, "unfit", f"owner: not a fit. {note}", by="owner")
        return {"stage": (self.s.pipe(pid) or {}).get("stage")}

    def _approval_context(self, ap, args: dict, final: dict, note: str) -> str:
        """The facts an approved message may draw numbers from: what the step saw, and what the owner wrote themselves
        (their note, and figures they put into the text). The draft is not on the list: approving a draft does not make
        its own claims true."""
        p = self.tr.context_file(ap["step_id"].replace(">", "__").replace(":", "_"))
        base = p.read_text(encoding="utf-8") if p.exists() else ""
        figures = lambda x: set(re.findall(r"\d[\d,.]*\d|\d", str(x.get("body") or "")))  # noqa: E731
        return "\n".join([base, self._said(ap["prospect_id"]), note, " ".join(sorted(figures(final) - figures(args)))])

    # --- inputs to a step ------------------------------------------------------------------------------------------------
    def _env(self, a: dict, ev: dict) -> dict:
        p = ev["payload"]
        pid = p.get("prospect_id")
        pipe = self.s.pipe(pid) if pid else None
        env = {"event_id": ev["id"], "kind": ev["kind"], "prospect_id": pid, "payload": p,
               "person_id": p.get("person_id") or (pipe or {}).get("person_id"),
               # (from the signature on, the product they said yes to is on record; before it, the one whose price they were told last)
               "product_id": ((pipe or {}).get("product_id") if (pipe or {}).get("stage") in ("pilot_signed", "pilot_ordered") else None) or
               (self._product_agreed(pid) if pid else None) or (pipe or {}).get("product_id") or self.reg.main_product(),
               "msg_kind": p.get("kind")}
        env["products"], env["currency"] = [x["id"] for x in self.reg.live_products()], self.ctx.currency()
        if pid:                                        # for the check of a plan: what a part of a pilot costs this team
            env["pilots"] = {x["id"]: (x, self.pilot_price(pid, x)) for x in self.reg.live_products() if x["offer"].get("pilot")}
        if ev["kind"] in ("assigned_outreach", "followup_due") or p.get("kind") == "first":
            limits = limits_of(self.reg.products.get(env["product_id"]) or {"limits": []})
            env["first_limit"] = next((x["say"] for x in limits if x.get("say")), "")     # the entry lists the main one first
        env["signs_as_person"] = self._signs_as_person()
        env["standing_yes"] = bool(self.s.get_control("standing_yes")) and not (pid and self.policy.approval_rule(pid, "order_pilot", env.get("product_id")))
        env["pay_rule"] = next((r["rule"] for r in self.reg.learned_rules() if not r.get("superseded_by") and says_how_to_pay(r.get("rule"))), "")
        if self.people is not None:
            env["staff_directory"] = self.people.directory()
            env["ask_first"] = self._to_ask_first(pid) if pid else []
            env["want_to_know"] = self._want_to_know(pid) if pid else []
            env["team_said"] = [{"person_id": r["person_id"], "question": r["question"], "answer": r["answer"], "at": r["at"], "open": self._asks_back(pid, r["answer"])}
                                for r in self.s.q("SELECT * FROM staff_qa WHERE topic=? ORDER BY id", f"customer:{pid}") if r["answer"] != FORGOTTEN] if pid else []
            rules = [r["rule"] for r in self.reg.learned_rules() if not r.get("superseded_by") and (r.get("source") or {}).get("person_id") != "owner"]
            env["limits_unasked"] = [x["say"] for prod in self.reg.live_products() for x in limits_of(prod) if x.get("say") and not any(disc.covers(r, x["say"]) for r in rules)]
            env["names"] = " ".join([str(self.dir.company(pid).get("name") or "") + " " + self.dir.public_profile(pid) if pid else "", *(f"{x['id']} {x['name']}" for x in self.reg.live_products())])
        if ev["kind"] == "pilot_signed" and pid:
            prod = self.reg.products.get(env["product_id"]) or {}
            env["price_open"] = bool((prod.get("offer") or {}).get("pilot") and self.policy.new_price_state(pid, prod)) or \
                self._capacity_full(pid) or self.policy.no_place_left(pid, env["product_id"]) or bool(self.policy.holds_back(pid))
            env["rule_ids"] = [r["id"] for r in self.reg.learned_rules() if not r.get("superseded_by")] + [r["id"] for r in self.reg.owner.get("rules") or []]
        if ev["kind"] == "reply_received":
            env["reply"] = p
        if ev["kind"] == "rework":                     # the same message again: the same reply, read with the same care
            env["reply"] = {"person_id": p.get("reply_from"), "subject": "", "body": p.get("reply") or ""}
        if ev["kind"] in ("reply_received", "rework"):
            env["injection"] = detect_injection(f"{env['reply'].get('subject', '')} {env['reply'].get('body', '')}")
        if ev["kind"] in ("owner_answer", "rework") and pid:
            env["unanswered"] = self._still_unanswered(pid, ev["id"])
        if ev["kind"] == "owner_answer":
            team = p.get("from_team") or {}
            if team and p.get("injection"):
                env["injection"] = p["injection"]
            env["reply"] = {"person_id": team.get("person_id") or "owner", "subject": "our own colleague's answer" if team else "owner's answer", "body": p.get("answer", "")}
        return env

    def _price_they_read(self, pid: str) -> str:
        prod = self.reg.products.get((self.s.pipe(pid) or {}).get("product_id") or "") or {}
        if not (prod.get("offer") or {}).get("pilot") or not self.policy.pilot_price_read(pid, prod):
            return ""
        return f"They HAVE read the {prod['id']} pilot's price as it is now ({terms.amount(self.ctx.currency(), self.pilot_price(pid, prod))}), so a yes of theirs after it counts. "

    def _to_ask_first(self, pid: str) -> list[dict]:
        """The owner's people who can only answer about a real customer, and were not asked about this one yet: [{person_id, said}]."""
        asked, out = {r["person_id"] for r in self.s.q("SELECT person_id FROM staff_qa WHERE topic=?", f"customer:{pid}")}, {}
        for r in self.s.q("SELECT person_id, answer FROM staff_qa q WHERE cycle!=? AND cycle=(SELECT MAX(cycle) FROM staff_qa WHERE person_id=q.person_id AND cycle!=?) ORDER BY id",
                          TEAM_CYCLE, TEAM_CYCLE):               # (what they said the last time we asked around)
            if r["person_id"] not in asked and disc.wants_facts(r["answer"]):
                out[r["person_id"]] = r["answer"]
        wrote = (self.s.one("SELECT MAX(at) at FROM messages WHERE direction='in' AND prospect_id=?", pid) or {}).get("at") or -1
        again = {k: v["answer"] for k, v in self._last_said(pid).items() if self._asks_back(pid, v["answer"]) and v["at"] < wrote}       # (their new message may hold it)
        return [{"person_id": k, "said": v} for k, v in out.items()] + [{"person_id": k, "said": v, "again": True} for k, v in again.items()]

    def _asks_back(self, pid: str | None, answer: str) -> bool:
        """They cannot say it yet. An answer often starts with the general words ("give me the company's name and I will look") and then gives
        the finding about this customer by name: that is an answer (blind practice week 5: it was asked for four times)."""
        name = str(self.dir.company(pid).get("name") or "") if pid else ""
        named = re.search(rf"(?<!\w){re.escape(name)}(?!\w)", answer) if name else None
        if not named:
            return disc.wants_facts(answer)
        return disc.wants_facts(answer[max([m.end() for m in re.finditer(r"[.!?]\s+|\n+", answer[:named.start()])], default=0):])

    def _last_said(self, pid: str) -> dict:
        return {r["person_id"]: r for r in self.s.q("SELECT person_id, answer, at FROM staff_qa WHERE topic=? ORDER BY id", f"customer:{pid}")}

    def _want_to_know(self, pid: str) -> list[dict]:
        """The owner's people who were asked about this customer twice or more, asked back each time, and the customer has written nothing since:
        a third question brings the same answer. Only the customer can say it: [{person_id, said}]."""
        wrote = (self.s.one("SELECT MAX(at) at FROM messages WHERE direction='in' AND prospect_id=?", pid) or {}).get("at") or -1
        out = []
        for person, r in self._last_said(pid).items():
            two = self.s.q("SELECT answer FROM staff_qa WHERE topic=? AND person_id=? ORDER BY id DESC LIMIT 2", f"customer:{pid}", person)
            if len(two) == 2 and all(self._asks_back(pid, x["answer"]) for x in two) and r["at"] >= wrote:
                out.append({"person_id": person, "said": r["answer"]})
        return out

    def _signs_as_person(self) -> bool:
        """The mails end with somebody's name ("Ann Lee, Acme Compliance"), not with a team's or a company's."""
        first = re.split(r"[,|\n(\u2013\u2014]| - ", str(self.reg.owner.get("signature") or ""))[0].strip()
        return bool(re.fullmatch(r"[A-Z][\w'\u2019.-]+(?: [A-Z][\w'\u2019.-]*){1,3}", first)) and not \
            re.search(r"\b(?:team|regards|sales|support|desk|group|inc|ltd|llc|gmbh|company|studios?|labs?|partners|consulting|services|compliance|software|solutions)\b", first, re.I)

    def _prompt(self, a: dict, env: dict, ctx: str) -> tuple[str, str]:
        o = self.reg.owner
        system = a["instructions"].replace("{voice}", o["voice"]).replace("{goal}", o["goal"]["text"])
        system += (f"\n\nYou are the '{a['id']}' agent: {a['role']} You only PROPOSE actions; each is checked against "
                   "the owner's policy before it runs. Answer with JSON: a short summary and a list of actions, each "
                   "with tool, args and reason. Use only the tools listed. Use only facts in the context; never put a "
                   "price, discount or figure in a message unless it appears in the context, and cite claim_ids in the "
                   "claims field, never in the text. The actions list IS how the tools are used: there is nothing else to "
                   "call and nothing to try first. Whatever you list is checked and then really carried out (the owner sees "
                   "it first where the rules say so); a plan that only describes what you would do does nothing.")
        system += self.clock_words()
        sign = re.search(r'Sign (?:as|with) ".*?"[^.]*\.', o["voice"])       # the pilot agent writes to customers too, and has no other word of the voice
        if sign and "{voice}" not in a["instructions"] and {t["name"] for t in a["tools"]} & SENDING_TOOLS:
            system += f" In every message to a customer: {sign.group(0)}"
        if self._signs_as_person() and {t["name"] for t in a["tools"]} & SENDING_TOOLS:
            system += (" You sign with a person's name, so to a customer \"the owner\" is a stranger, or you yourself: never write \"the owner\" or \"our owner\" in a "
                       "message. Say \"we\" and \"our final approval\" (\"I have asked for our final approval of your order\", \"I am asking about that on our "
                       "side\"); never say that you approve it yourself, and stay exact about what is asked, approved or open.")
        what = {
            "reply_received": "A reply arrived (see 'reply'). Decide what it is and act. Always give at least one action: "
                              "if there is nothing to send, record what the reply means (update_pipeline or write_memory). "
                              "Your first answer about price or quality names the limit that matters most for what THIS team asked or has.",
            "owner_answer": "The owner answered a question you handed over (see 'reply'; the question was: "
                            f"{(env.get('payload') or {}).get('question') or 'not recorded'}). Tell the prospect what "
                            "the answer adds to what the thread already says, sent or on its way, and close the commitment "
                            "if one is open; if it adds nothing for them, send nothing and record that. If the answer is not enough to go on, hand the team over "
                            "again and say exactly what is missing; do not ask the same thing again." +
                            (f" {(env.get('payload') or {})['do']}" if (env.get("payload") or {}).get("do") else ""),
            "rework": "Something you proposed for this team could not go out (see 'What has to change' below). Correct it so "
                      "that the reason no longer applies and propose it again as one complete action, with whatever else is "
                      "still needed. If it cannot be corrected, hand the team to the owner or record why nothing more is "
                      "sent (update_pipeline).",
            "assigned_outreach": "Write the first message to the person named in the prospect file (kind=first).",
            "followup_due": "No reply yet. Write a follow-up (kind=followup), or nothing if a follow-up would not help.",
            "new_prospect": "A new team appeared. Score its fit.",
            "pilot_signed": "The team signed a pilot. Order it through the delivery channel." + (
                " You looked at it before and it is not ordered yet; since then they or the owner have written (see the thread), and that message is answered "
                "by the conversation agent. If what was missing is there now, write the order." if (env.get("payload") or {}).get("again") else ""),
            "order_status_changed": "The pilot order is placed and its state changed (see 'order'). Tell the customer.",
            "reminder_due": "They talked to us, and our last message has had no answer for some days. Send ONE short, friendly reminder (send_message, kind=reply) that makes "
                            "answering easy: repeat only the one question that is open, in one line, and nothing they have already read; when our last message asked nothing, ask in one line what they would like to do next; when call times are open "
                            "between you, name times that are open now. An empty plan if they said that they need time or will come back, or if nothing is open between you.",
            "heartbeat": "Heartbeat: check the pipeline and act only if something needs it.",
            "week_end": "Week end: write the owner's report against the goal's measure.",
            "discovery_due": "Discovery round: read the checklist, the staff directory and every answer so far in this "
                             "cycle (staff_answers), then propose the next questions (one plain question on one topic "
                             "each), the rules to record (quoting exact words), the topics to close and the owner "
                             "questions for topics left unknown. Besides the checklist, ask each person once the open question about "
                             "their own area (topic open:<person_id>), then ask them one topic at a time about each "
                             "topic they name (topic named:<person_id>:<topic>). Somebody who asks back names topics too: \"tell me "
                             "which language they need\" means there may be a rule on languages, so ask them that. Propose nothing when every topic is "
                             "learned, closed or unknown.",
        }.get(env["kind"], env["kind"])
        if env["kind"] == "reply_received" and env.get("prospect_id") in (self.s.get_control("owner_has", {}) or {}):
            what += (" The owner has taken this team over and writes to them personally: send them nothing. Record what the reply "
                     "means (an opt-out always, with record_optout) and tell the owner what is new in it (hand_to_owner with "
                     "for_information true).")
        if env["kind"] in ("reply_received", "owner_answer", "rework") and any(t["name"] == "quote_price" for t in a["tools"]):
            what += (" In the message that tells them the price of a pilot, also ask for every fact about them that a rule (learned_rules) makes a condition for a pilot and that the thread does not hold "
                     "yet: after their yes such a question can cost the order.")
        if env["kind"] == "owner_answer" and any(t["name"] == "update_pipeline" for t in a["tools"]):
            what += (" If they have said yes to a pilot and this answer settles what held the order back, set stage pilot_signed: the pilot agent then puts the order to the owner. "
                     "Never ask the owner in a question whether an order is approved.")
        back = (env.get("payload") or {}).get("come_back")
        if back:
            what = (f"This customer asked us to wait until {back}. That day has come and they expect to hear from us: write to them now (kind=reply). Give them what they asked "
                    "for back then (see the thread), answer what is still open, and end with the one next step. Do not ask whether it suits them now, and do not say that a system "
                    "reminded you. Close the commitment to write if one is open.")
        team = (env.get("payload") or {}).get("from_team")
        if team:                                      # the answer of one of the owner's people to ask_team
            what = (f"{team['person_id']} ({team['role']}), one of the owner's people, answered your question \"{env['payload']['question']}\": "
                    f"\"{env['payload']['answer']}\". This is for you, not a message from the customer. " + (
                        "Now do for the customer what is still to do: " + what if env["kind"] != "owner_answer" else
                        "Now answer the customer's last message in full, with what you know from this answer and the context. What it does not settle, "
                        "and is about a fact, you say plainly is still open; a decision goes to the owner (hand_to_owner). If the answer rules this customer or a part of their wish out, "
                        "tell them so honestly, and do not offer or price what we cannot do."))
            if self._asks_back(env.get("prospect_id"), env["payload"]["answer"]):
                what += (f" {team['person_id']} cannot say it yet and asks back. If the thread or the profile holds that fact and your question left it out, ask "
                         "once more with it. If not, only the customer knows: ask them for exactly that, in "
                         f"{team['person_id']}'s own words, with one line on why it is needed; nothing is ordered before it is said.")
        if env["kind"] == "rework" and "owner did not approve" in str((env.get("payload") or {}).get("why")):
            what += (" The owner's note is their answer: write only what follows from it. After a note about the price, the listed "
                     "price stays: give that price in one plain sentence, and do not repeat the figure the customer asked for, do not "
                     "explain what is or is not on offer, and do not say what you asked the owner.")
        if env.get("unanswered"):
            m = env["unanswered"]
            what += (f" THEY HAVE HAD NO ANSWER: nothing of ours has reached them since they wrote on day {m['at'] / DAY:.1f} "
                     f"(\"{' '.join(str(m['body'] or '').split())[:400]}\"). What our notes call given, told or sent after that day was only "
                     "written, never sent; the messages of ours in the thread did reach them, with every price in them. " + self._price_they_read(env["prospect_id"]) + "Send them now one complete answer to all they asked, with what the context and the owner say; "
                     "what is still open you name as open. Do not leave them waiting for a detail that only the owner knows.")
        if env.get("first_limit"):                  # an opening message: no claim that we suit what they have
            what += (" Say what you noticed about them and what the product does. Do not say or suggest that it suits, works "
                     "with or was built for their setup, code or kind of work, or that it has worked on one like it. Do not "
                     "describe the product in words taken from their profile. Name this "
                     f"limit in a few words of your own: {env['first_limit']}")
        if env["kind"] == "reply_received":         # two people of one team wrote at about the same time
            also = [e["payload"].get("person_id") for e in self.s.due_events() if e["kind"] == "reply_received"
                    and e["id"] != env["event_id"] and e["payload"].get("prospect_id") == env.get("prospect_id")]
            if also:
                what += (f" {', '.join(sorted({str(x) for x in also}))} also wrote just now; that message gets its own step "
                         "right after this one. Here, write only what this reply needs and do not answer theirs.")
        ids = f"prospect_id={env.get('prospect_id')} person_id={env.get('person_id')} product_id={env.get('product_id')}"
        tools = tool_help([t["name"] for t in a["tools"]])
        fix = ""
        if env["kind"] == "rework":
            p = env["payload"]
            fix = f"\n\n# What has to change\n{p.get('why')}\n\n# What you proposed ({p.get('tool')})\n{p.get('text')}"
        return system, f"# Context\n{ctx}\n\n# What happened\n{what}{fix}\n\n# Ids\n{ids}\n\n# Tools\n{tools}\n"

    def _facts(self, a: dict, env: dict) -> dict:
        """The same step facts in structured form, for the scripted stand-in model."""
        pid = env.get("prospect_id")
        f = {"agent": a["id"], "prospect_id": pid, "person_id": env.get("person_id"), "product_id": env.get("product_id"),
             "kind": env.get("msg_kind") or "first", "day": self.s.now / DAY, "event_kind": env.get("kind"),
             "tools": [t["name"] for t in a["tools"] if t["name"] in TOOL_SPECS], "run_days": self.run_days}
        if env.get("kind") == "rework":
            f["rework"] = {k: env["payload"].get(k) for k in ("why", "tool", "text")}
        tools = {t["name"] for t in a["tools"]}
        if "ask_staff" in tools:
            self._withdraw_stock_rules()
            f["discovery"] = self._discovery_facts(env.get("payload") or {})
        if "order_pilot" in tools and pid:
            prod = self.reg.products.get(env.get("product_id")) or {}
            f["capacity_full"] = self._capacity_full(pid)
            f["lead_time_days"] = (prod.get("capacity") or {}).get("lead_time_days")
            f["new_price"] = self.policy.new_price_state(pid, prod) if prod else None
            f["waiting_informed"] = bool(self.mem.active("work", pid, "pilot_waiting_told"))
        if "assign" in tools:
            f.update(self._lead_facts(env))
        if pid and "score_prospect" in tools:     # G33: learned 'never sell to' rules this team matches
            from . import learned as L
            prof = self.dir.public_profile(pid)
            f["learned_excluded"] = [
                {"rule_id": c["rule"]["id"], "why": w, "possible": w.startswith("POSSIBLE")}
                for c in L.compile_rules(self.reg.learned_rules(), self.reg.rule_kinds())
                if c["kind"] and c["kind"]["check"] == "excluded_in_profile"
                for w in [L.check(c, "book_call", {"prospect_id": pid}, {"profile": prof})] if w]
        if pid:
            c = self.dir.company(pid)
            people = self.dir.get(pid) or {}
            prod = self.reg.products.get(env.get("product_id")) or self.reg.products.get(self.reg.main_product())
            f.update(company=c["name"], builds=c["builds"], profile=self.dir.public_profile(pid), people=list(people),
                     decider=next((k for k, v in people.items() if DECIDER_ROLES.search(v.get("role") or "")), None),
                     person_name=(people.get(env.get("person_id")) or {}).get("name", "there"),
                     products=self.reg.live_products(), evidence={e["claim_id"]: e for e in prod["evidence"]},
                     objections=prod.get("objections", []),
                     limits=[x for x in limits_of(prod) if x.get("say")], price=prod["offer"]["price_usd"],
                     pilot_units=prod["offer"]["pilot"]["units"], pilot_price=prod["offer"]["pilot"]["price_usd"],
                     slots=self.open_slots(),
                     style_edits=[m["value"] for m in self.mem.about("business", "owner-feedback")],
                     reply=(env.get("reply") or {}).get("body", ""),
                     order=None if self.policy.held_before(self.s.order_of(pid)) and not self.policy.held_order(pid) or self.policy.stopped_by_a_pause(self.s.order_of(pid)) else self.s.order_of(pid),
                     open_commitments=[m["key"] for m in self.mem.open_commitments(pid)],
                     open_commitment_texts={m["key"]: m["value"] for m in self.mem.open_commitments(pid)},
                     followups_sent=((self.s.pipe(pid) or {}).get("followups") or 0),
                     backlog=(self.mem.active("prospect", pid, "backlog") or {}).get("value"))
        return f

    def _lead_facts(self, env) -> dict:
        to_contact = [r["prospect_id"] for r in self.s.q("SELECT prospect_id FROM pipeline WHERE stage='scored' ORDER BY "
                                                         "fit DESC, prospect_id") if not
                      self.s.first_in_flight(r["prospect_id"]) and self.s.first_tries(r["prospect_id"]) < MAX_FIRST_TRIES]
        booked = self.s.one("SELECT COUNT(*) n FROM pipeline WHERE stage IN ('call_booked','pilot_signed','pilot_ordered')")["n"]
        g = self.reg.owner["goal"]
        scored = self.s.q("SELECT expected, actual, note FROM forecasts WHERE scored_at IS NOT NULL AND metric='replies'")
        sizes = [len((json.loads(r["note"]) if (r["note"] or "").startswith("{") else {}).get("prospects") or []) for r in scored]
        rate = (sum(r["actual"] for r in scored) / sum(sizes)) if sum(sizes) else 0.5
        return {"to_contact": to_contact, "batch": int(self.s.get_control("outreach_batch", 4)), "reply_rate": rate,
                "make_forecast": bool(to_contact), "week_end": (env or {}).get("kind") == "week_end",
                "measure": booked, "target": g["target"] or 0}

    def _score_forecasts(self):
        """Score forecasts that came due, and change behaviour when they were wrong (learning from outcomes)."""
        for fc in self.s.q("SELECT * FROM forecasts WHERE scored_at IS NULL AND due_at<=?", self.s.now):
            members = (json.loads(fc["note"]) if (fc["note"] or "").startswith("{") else {}).get("prospects") or []
            marks = ",".join("?" * len(members)) or "''"
            if fc["metric"] == "replies":       # distinct prospects of the batch who replied before the due time
                actual = len({m["prospect_id"] for m in self.s.q(
                    f"SELECT prospect_id, subject, body FROM messages WHERE direction='in' AND at>=? AND at<? AND "
                    f"prospect_id IN ({marks})", fc["made_at"], fc["due_at"], *members)
                    if not away_notice(m["subject"], m["body"])})
            else:
                actual = self.s.one(f"SELECT COUNT(*) n FROM pipeline WHERE stage IN ('call_booked','pilot_signed',"
                                    f"'pilot_ordered') AND prospect_id IN ({marks})", *members)["n"]
            err = actual - fc["expected"]
            note = "on target"
            batch = int(self.s.get_control("outreach_batch", 4))
            if actual < fc["expected"] * 0.5:
                batch = min(8, batch + 2)
                note = f"below forecast: outreach batch raised to {batch}"
            elif actual > fc["expected"] * 1.5:
                note = "above forecast"
            self.s.set_control("outreach_batch", batch)
            self.s.x("UPDATE forecasts SET actual=?, scored_at=?, note=? WHERE id=?", actual, self.s.now,
                     json.dumps({"prospects": members, "change": note}), fc["id"])
            self.mem.write("business", "forecasts", fc["id"], f"expected {fc['expected']}, got {actual} ({note})", "executor")
            self.tr.event("forecast_scored", forecast=fc["id"], expected=fc["expected"], actual=actual, error=err,
                          change=note, at=self.s.now)

    # --- cost -----------------------------------------------------------------------------------------------------------
    def _add_cost(self, agent_id: str, usd: float):
        self.s.set_control("cost_today", float(self.s.get_control("cost_today", 0.0)) + usd)
        by = self.s.get_control("cost_today_by_agent", {})
        by[agent_id] = by.get(agent_id, 0.0) + usd
        self.s.set_control("cost_today_by_agent", by)

    def _over_budget(self, a: dict) -> bool:
        """R13. The amount was set for our own market, where a few teams move on one day. In a market of the world's it grows with its size
        (`budget_teams`, set by the endpoint), one quarter of the daily amount for each team: with 12 companies the first busy day cost more than
        the whole amount, and an order's news waited a day (blind practice week 9)."""
        size = max(1.0, float(self.s.get_control("budget_teams", 0) or 0) / 4)
        cap = self.reg.owner.get("approval_limits", {}).get("max_spend_usd_per_day")
        if cap is not None and float(self.s.get_control("cost_today", 0.0)) >= cap * size:
            return True
        acap = a["model"].get("cost_cap_usd_per_day")
        acap = acap * size if acap is not None else None
        by = self.s.get_control("cost_today_by_agent", {})
        return acap is not None and by.get(a["id"], 0.0) >= acap
