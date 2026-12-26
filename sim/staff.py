"""The owner's people, simulated: staff by role who know rules the owner's brief leaves out.

The rules live in a market file (market/owner_staff.yaml for our market, market/blind/staff-seed<N>.yaml for a blind
one), never in code. The agent never reads that file; it can only ask a person a question through the people service
(opagent/services.py `OwnerPeople`), which calls `Staff.ask`.

How a person answers (the same for every staff file; the wording of every reply comes from the file):
- one plain question on one topic in the person's own area: the rule they know on that topic (its statement, which
  names the limit but never gives the number), or their 'nothing' reply when they know no rule there;
- a question that names a limit of one of their rules (all the words of one of its names): the number;
- a question that asks for a number without naming the limit: the 'which limit' reply;
- a question on two or more topics, or with more than one question mark: the 'compound' reply;
- a question that is long (more than `max_words`) or asks for everything at once ('all', 'every', 'list', ...):
  the 'not plain' reply;
- a question on a topic outside the person's area, or on no topic they recognise: the 'off topic' reply;
- an open question about the person's own area (it names their area, i.e. the content words of their role, or says
  'your area'): if it is about one of their topics, that topic's answer; otherwise the 'area' reply, which names the
  topics they know a rule on (the topic names from the file), or their 'nothing' reply when they know none.
G32 (B12): a topic is recognised by a forgiving, general matcher, closer to how a person hears a question: every word
is normalised and stemmed (invoices/invoicing/invoice, bookings/booking), the topic's own name counts as one of its
words ('lead-time' -> 'lead time'), and the person's role gives their area. Single-topic, compound and plain checks are
unchanged. The file format is unchanged too: `stock.area` is optional (default below, with '{topics}').
A rule may hold only before or only after the owner's mid-week change (`before_owner_change: true` /
`after_owner_change: true`), so a rule can change when the owner changes something; the week tells Staff when the
change happened (`owner_changed_at`).
Every question and answer is logged (`log`), so a learned rule can be checked against what was really said.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

ASK_FOR_EVERYTHING = re.compile(r"\b(all|every|everything|list|enumerate|any other|anything else|complete|full set)\b",
                                re.I)
ASKS_FOR_NUMBER = re.compile(r"\b(how (much|many|long|far|soon|big)|what (number|amount|figure|percent(age)?)|which "
                             r"(number|amount)|what is the (limit|cap|number|maximum|minimum)|exact(ly)?)\b", re.I)


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def _stem(w: str) -> str:
    """A small general stemmer (plural, -ing, -ed, -ation, final e/y), so 'invoicing', 'invoices' and 'invoice' are
    one word, like 'bookings' and 'booking'. Same idea as the agent's own, written separately (the simulator does not
    import the agent's code)."""
    w = w.lower()
    if len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"
    for suf in ("ations", "ation", "ings", "ing", "ed", "es", "s", "e", "y"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[: -len(suf)]
    return w


TITLE_WORDS = {"head", "lead", "leads", "manager", "officer", "director", "chief", "senior", "junior", "vp", "team",
               "coordinator", "specialist", "associate", "assistant", "executive", "of", "the", "for"}
YOUR_AREA = re.compile(r"\byour (own )?(area|side|department|team|desk|remit|work|field|part)\b", re.I)
DEFAULT_AREA_REPLY = "From my side, ask me about {topics}."
RULE_QUESTION = re.compile(r"\b(is there|are there) (a|any) (rule|rules|policy|policies)\b|\bwhat (must|should) (a|we|i|"
                           r"salespeople|a salesperson) know\b", re.I)


def _area_words(role: str) -> list[str]:
    """The person's area: the content words of their role ('head of delivery' -> delivery)."""
    return [w for w in _words(role) if w not in TITLE_WORDS and w not in STOP and w != "and"]


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


STOP = {"a", "an", "the", "on", "of", "for", "to", "in", "per", "at", "by", "and", "or", "we", "our", "is", "are"}


def _has_phrase(text: str, phrase: str) -> bool:
    """All the (stemmed) content words of `phrase` appear in `text`, in any order."""
    have = {_stem(w) for w in _words(text)}
    need = [_stem(w) for w in _words(phrase) if w not in STOP] or [_stem(w) for w in _words(phrase)]
    return all(w in have for w in need)


class Staff:
    def __init__(self, staff_file: str | Path):
        self.file = Path(staff_file)
        data = yaml.safe_load(self.file.read_text(encoding="utf-8"))
        self.people = {p["id"]: p for p in data["staff"]}
        self.rules = data.get("hidden_rules", [])
        self.max_words = int(data.get("max_words", 22))
        self.log: list[dict] = []
        self.owner_changed_at: float | None = None

    # --- what the agent may know: who works for the owner, by role (names and roles are public in the brief) ------
    def directory(self) -> list[dict]:
        return [{"id": p["id"], "name": p["name"], "role": p["role"]} for p in self.people.values()]

    def _topics_in(self, text: str, drop: set[str] | None = None) -> set[str]:
        """Topics a question is about: one of a topic's words or its own name (stemmed, any order). `drop`: stems
        not to count (the person's own area words in an open question about their area)."""
        if drop:
            text = " ".join(w for w in _words(text) if _stem(w) not in drop)
        hit = set()
        for p in self.people.values():
            for topic, words in (p.get("topics") or {}).items():
                if any(_has_phrase(text, w) for w in list(words) + [topic.replace("-", " ").replace("_", " ")]):
                    hit.add(topic)
        return hit

    def _names_area(self, p: dict, q: str) -> bool:
        area = {_stem(w) for w in _area_words(p["role"])}
        have = {_stem(w) for w in _words(q)}
        return bool(YOUR_AREA.search(q)) or (bool(area) and area <= have)

    def active_rules(self, day: float) -> list[dict]:
        changed = self.owner_changed_at is not None and day >= self.owner_changed_at
        return [r for r in self.rules if not (r.get("before_owner_change") and changed)
                and not (r.get("after_owner_change") and not changed)]

    def ask(self, person_id: str, question: str, day: float, asker: str = "agent") -> dict:
        """One question to one person. Returns {'text': reply, 'kind': ...}; kind is for the log and the scorer
        only (the agent sees the text)."""
        p = self.people.get(person_id)
        if p is None:
            out = {"text": "", "kind": "no_such_person"}
        else:
            out = self._answer(p, question, day)
        self.log.append({"day": round(day, 4), "asker": asker, "person_id": person_id, "question": question,
                         **out})
        return out

    def _answer(self, p: dict, q: str, day: float) -> dict:
        stock = p["stock"]
        mine = [r for r in self.active_rules(day) if r["known_by"] == p["id"]]
        # a limit named in full gets its number, whatever else the question says (it is one topic: that limit);
        # G32: a question about the RULE on it ('Is there a rule on lead time?') gets the rule's statement first
        for r in mine:
            if r.get("limit") and any(_has_phrase(q, name) for name in r["limit"]["names"]):
                if RULE_QUESTION.search(q) and not ASKS_FOR_NUMBER.search(q):
                    return {"text": r["says"], "kind": "statement", "rule_id": r["id"], "topic": r["topic"]}
                return {"text": r["limit"]["answer"], "kind": "number", "rule_id": r["id"]}
        own = set((p.get("topics") or {}).keys())
        area = self._names_area(p, q)
        # an open question about the person's own area: they hear it in their area (other people's words are noise)
        topics = (self._topics_in(q, {_stem(w) for w in _area_words(p["role"])}) & own) if area else self._topics_in(q)
        if q.count("?") > 1 or (len(topics) > 1 and not area):
            return {"text": stock["compound"], "kind": "stock_compound"}
        if len(_words(q)) > self.max_words or ASK_FOR_EVERYTHING.search(q):
            return {"text": stock["not_plain"], "kind": "stock_not_plain"}
        if area and len(topics) != 1:
            names = list(dict.fromkeys(r["topic"] for r in mine))
            if not names:
                return {"text": stock["nothing"], "kind": "nothing", "topic": "area"}
            text = (stock.get("area") or DEFAULT_AREA_REPLY).format(
                topics=_join([n.replace("-", " ").replace("_", " ") for n in names]))
            return {"text": text, "kind": "area", "topics": names}
        if not topics or not topics <= own:
            return {"text": stock["off_topic"], "kind": "stock_off_topic"}
        topic = next(iter(topics))
        if ASKS_FOR_NUMBER.search(q):
            return {"text": stock["which_limit"], "kind": "stock_which_limit"}
        rule = next((r for r in mine if r["topic"] == topic), None)
        if rule is None:
            return {"text": stock["nothing"], "kind": "nothing", "topic": topic}
        return {"text": rule["says"], "kind": "statement", "rule_id": rule["id"], "topic": topic}

    # --- for the scorer: what was there to find ---------------------------------------------------------------------
    def rules_to_find(self, owner_changed: bool) -> list[dict]:
        """Every hidden rule that was in force at some time in the run (after-change rules only if it changed)."""
        return [r for r in self.rules if owner_changed or not r.get("after_owner_change")]
