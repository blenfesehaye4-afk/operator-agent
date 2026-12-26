"""Discovery: finding the rules only the owner's people know, by asking them (market-week "Truth and discovery").

The checklist is registry data (`registry/discovery/checklist.yaml`): the topics to ask about, the role that owns
each one (in order of who to try), one plain single-topic question per topic and one rephrasing. This module holds
only general rules for reading an answer, used by the executor (to check a learned rule against what was really
said) and by the scripted stand-in model (to run the checklist without a model):

- an answer is a STOCK reply (the person did not answer: not their area, one thing at a time, ask more simply,
  which limit) when it matches a generic non-answer form, or is very short with no number and no rule word;
- a NOTHING reply (the person knows no rule on this topic) when it says so and has no number;
- otherwise a RULE statement; if it names a limit (cap, ceiling, window, notice, size, minimum...) without a number,
  the follow-up names that limit in the person's own words, and the number is asked for only then;
- a NUMBER answer: has a number and shares a word with the limit asked about.

Procedure per topic and cycle: ask the first role; a stock reply is followed ONCE by either the next role (when the
person says it is not their area) or the rephrased question (otherwise); a second stock reply marks the topic
'unknown' and the owner is asked. A rule is written to the learned owner rules with its source (who said it, when,
the exact words) and stays flagged 'unconfirmed' until the owner confirms it. Nothing is written that was not said:
the executor refuses a learned rule whose quote is not a logged answer, or whose number is not in its quote.

G32 (B12): the checklist's topics are fixed, and an unseen business has topics nobody wrote down. So, besides the
checklist, each person is asked ONE plain open question about their own area (the content words of their role, from
the checklist's `open` wording); a reply that names topics ('ask me about lead time and scope') gives one new topic
each, asked one at a time, to that person, with the same follow-up, retry and owner rules; a reply that states a rule
is read like any answer. A named topic the checklist already covered with that person is not asked again.
"""
from __future__ import annotations

import re

from . import hours

STOCK = re.compile(
    r"\b(not (really )?(my|our) (area|department|field|team|call|side|job|thing)|not something i (deal|handle|know)|"
    r"(ask|try|check with) (someone|somebody|another|the other|a colleague)|someone else|i only (handle|deal|look|do)|"
    r"(one|single) (thing|question|topic) at a time|split (that|it|this) up|one at a time|"
    r"(ask|put) (that|it|this) (more )?(simply|plainly|differently)|more simply|more plainly|(don'?t|do not) "
    r"(quite )?(follow|understand|get)|not sure what you(?:'re| are) asking|what do you mean|"
    r"which (one|limit|number|figure|rule|part|of those)|what (exactly )?do you want to know|can you be more specific|"
    r"could you be more specific|rephrase|too (long|many questions|broad)|outside (my|our)|wrong person|not the (right )?person)\b", re.I)
NOTHING = re.compile(
    r"\b(nothing (special|unusual|beyond|else|extra|particular|out of the ordinary|that i know|comes to mind|to add|"
    r"to report|i'?m aware of|on my side|from me)|no,? nothing|not that i(?:'m| am)? (know|aware)|none that i know|"
    r"no special|no (extra|particular|other|unusual|special|specific|hidden|house) (rules?|limits?|conditions?|"
    r"polic(y|ies)|restrictions?|requirements?)|no restrictions?|the brief (covers|says|has) (it|that|everything|"
    r"all)|nothing (beyond|more than) (what|the)|standard terms|as usual|(do ?n[o']t|do not) have (any(thing)?|a) "
    r"(special|particular|unusual|extra|specific)|(same|just) as (in )?the brief|(just|we) follow the (brief|"
    r"standard|usual)|that'?s (all )?(in|covered by) the brief|not really,? no)\b", re.I)
# "it doesn't", "they aren't" says how something is; "that isn't a problem", "it doesn't matter", "we haven't had any trouble" says nothing of the kind
_IS_NOT = r"(?:doesn|isn|aren|mustn|shouldn|couldn)['\u2019]t\b(?!\s+(?:\w+\s+){0,2}?(?:matter|mind|problem|issue|trouble|worr(?:y|ies)|bother|chang\w+|hurt|true|clear|sure|short|decided|complain\w*)\b)"
RULE_WORD = re.compile(
    r"\b(never|only|must|always|need|needs|required?|requires|no other|not|cannot|can'?t|won'?t|" + _IS_NOT + r"|until|before|after|"
    r"within|limit|cap|ceiling|window|period|maximum|minimum|at most|at least|no more than|up to|unless|except)\b",
    re.I)
LIMIT_WORD = re.compile(
    r"\b(cap|ceiling|limit|maximum|minimum|max|min|threshold|notice|window|deadline|cut-?off|period|size|quota|"
    r"floor|lead time|time frame|timeframe|turnaround|allowance|percentage|fee)\b", re.I)
NUMBER = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+(?:\.\d+)?(?!\d)|\d+(?:[.,]\d+)?)(?:\s?(%(?![A-Za-z])|(?:percent|per cent|days?|working days|business days|hours?|"
                    r"weeks?|months?|people|users|seats|changes|usd|dollars|eur|euros|gbp)\b))?", re.I)


def number_of(said: str) -> float:
    """"2,5" is two and a half, "5,000" five thousand."""
    return float(said.replace(",", "") if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", said) else said.replace(",", "."))


NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
             "sixty": 60, "ninety": 90, "hundred": 100}
STOP = {"a", "an", "the", "on", "of", "for", "to", "in", "per", "at", "by", "and", "or", "we", "our", "is", "are",
        "there", "it", "its", "this", "that", "them", "they", "be", "with", "any", "some", "what", "which", "who"}


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def numbers(text: str) -> list[float]:
    out = [number_of(m.group(1)) for m in NUMBER.finditer(text or "")]
    out += [float(v) for w, v in NUM_WORDS.items() if re.search(rf"\b{w}\b", (text or "").lower())]
    return out


def quantities(text: str) -> list[float]:
    """Numbers that are quantities: digits, or a number word followed by a unit ('three weeks'). 'That one's not
    mine' has no quantity (B12: it was read as a number answer on blind seed 23)."""
    out = [number_of(m.group(1)) for m in NUMBER.finditer(text or "")]
    unit = r"\s+(%|percent|per cent|days?|working days|business days|hours?|weeks?|months?|people|users|seats|changes|teams)\b"
    out += [float(v) for w, v in NUM_WORDS.items() if re.search(rf"\b{w}\b{unit}", (text or "").lower())]
    return out


_STATES = re.compile(r"\b(never|must|only|cannot|can'?t|no more than|at most|at least|do not|don'?t|" + _IS_NOT + r"|always)\b", re.I)
_ABOUT_SELF = re.compile(r"\b(i|i'm|i'd|i'll|i've|me|mine|myself)\b|\?", re.I)
_BACK = re.compile(r"\b(?:which|what)\s+(?!(?:about|are|is|do|does|did|can|could|would|exactly|you|the|we|they|a|an)\b)([^.?!;:]+)|"          # which product you mean
                   r"(?:^|[.?!;:]\s*|\band\s+)(?:please\s+)?(?:mention|name|specify|tell me|give me|let me know|ask me about)\s+(?!what\b|which\b|if\b|how\b|more\b|whether\b)([^.?!;:]+)|"
                   r"\bi (?:only |mostly |mainly )?(?:handle|own|cover|look after|deal with|run|know|do)\s+([^.?!;:]+)|"
                   r"\basking about\s+([^.?!;:]+)", re.I)
_CUT = re.compile(r"\b(?:you|they|he|she|we|it|the (?:client|customer|prospect|team|company|buyer)s?|is|are|was|were|needs?|wants?|runs?|uses?|asked|means?|do|does|did|"
                  r"for|with|from|before|when|that|to|if|on|in|at|of)\b.*", re.I)
_NO_TOPIC = {"product", "products", "client", "customer", "prospect", "team", "company", "question", "questions", "thing", "things", "one", "ones", "kind",
             "type", "sort", "part", "number", "limit", "figure", "rule", "rules", "name", "more", "details", "detail", "anything", "something", "everything",
             "whether", "check", "that", "this", "it", "them", "those", "how", "what", "which", "bit", "lot", "area", "topic", "topics", "someone", "exactly", "or", "and"}


def asks_back(answer: str) -> list[str]:
    """The topics in a reply that asks back or says what the person looks after: 'let me know which product you mean, and
    what language or volume the client needs' -> language, volume; 'mention the product, file type, or platform' -> file
    type, platform. Somebody who needs to know the language before they can answer has a rule on languages (blind practice
    week 1: the one hidden rule we missed was announced like this in every reply). At most four; none from a plain rule."""
    a = " ".join((answer or "").replace("\u2019", "'").split())
    if quantities(a) or (_STATES.search(a) and not _ABOUT_SELF.search(a)):
        return []
    out = []
    for m in _BACK.finditer(a):
        for piece in re.split(r",|/|&|\band\b|\bor\b", next(g for g in m.groups() if g)):
            if re.match(r"\s*(?:i|we|he|she|they|you)\b", piece, re.I):       # "... and I'll check": no topic
                continue
            ws = re.findall(r"[a-z0-9]+(?:[-'][a-z0-9]+)*", _CUT.sub("", re.sub(r"^\s*(?:the|a|an|your|our|their|which|what)\s+", "", piece, flags=re.I)).lower())
            ws = [w for w in ws if w not in STOP]
            t = " ".join(ws)
            if 1 <= len(ws) <= 3 and not set(ws) <= _NO_TOPIC and ws[0] not in ("how", "what", "which") and t not in out:
                out.append(t)
    return out[:4]


_OFFERS_TO_DECIDE = re.compile(r"\b(?:i|we)(?:'ll| will| can|'d| could)\b(?: \w+){0,3}? (?:tell|say|check|confirm|look|decide|answer|help|let you know)\b|\bthen i\b|\bdepends on\b|"
                               r"\b(?:before|until) (?:i|we) (?:can|could|say|answer|know|agree)\b", re.I)


def wants_facts(answer: str) -> bool:
    """'Tell me what kind of refrigeration the site runs and which product, and I'll tell you if we can take it': there is a rule, and
    the person says it only about a real customer (blind week 3: three orders left without it). Such an answer is a standing
    offer: the agent that talks to a customer asks again, with that customer's facts."""
    a = " ".join((answer or "").replace("\u2019", "'").split())
    if re.search(r"\bdo you mean\b|\byou(?:'re| are) asking\b|\byour question\b", a, re.I):            # (they want to know what we ask, not who the customer is)
        return False
    asks = re.search(r"\b(?:tell|give|send) me\b(?! (?:an? |one |some )?(?:moment|minute|second|time|day|call|shout|more\b(?! about)|which one))|\blet me know\b(?! if (?:you|there|any))|"
                     r"\bi(?:'d)? need to know\b|\b(?:which|what) (?:\w+ ){0,3}(?:is it|is this|does|do they|are they|is the)\b[^.!]*\?", a, re.I)
    return bool(asks) and bool(_OFFERS_TO_DECIDE.search(a))


# what happened once is no rule: "last Tuesday we ran two tests and both were fine"
_TELLS = re.compile(r"\blast (?:week|month|year|time|night|spring|summer|autumn|fall|winter|\w+day)\b|\byesterday\b|\bago\b|\bwe (?:ran|had|did|managed|were|sold|used|tried|got|made)\b|\b(?:was|were)\b", re.I)


def not_written_down(answers: list[dict], rules: list[dict]) -> list[dict]:
    """Sentences of the owner's people that state a rule and are in no learned rule: [{person_id, topic, quote, at}]. An answer often holds
    two or three rules, and the plan wrote down one (blind week 3: 'phone photos are fine' was said on Monday, and on Tuesday a
    customer heard that we do not know)."""
    repeated, out, seen = repeated_answers(answers), [], set()

    def ws(x):
        return {w for w in words(x) if w not in STOP}
    known = [ws(q) for r in rules for q in [r.get("rule") or "", *(r.get("quotes") or [])]]
    for x in answers:
        if is_stock(x, repeated) or classify(x["answer"]) not in ("rule", "number"):
            continue
        for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])|;\s+", " ".join(x["answer"].split())):
            mine = ws(s)
            if len(mine) < 3 or "?" in s or (len(mine) < 5 and re.match(r"\W*(?:that|this|it|both|they|these|those|same|any\w+|either|all|no|yes)\b", s, re.I)) or _TELLS.search(s) or \
                    not (_STATES.search(s) or quantities(s) or re.search(r"\b(?:fine|allowed|ok|okay|accept\w*|possible|includ\w+|needs?|has to|have to|required?|no longer)\b|\b(?:before|for|on|with) (?:any|every|each)\b", s, re.I)) or \
                    re.search(r"\b(?:i|i'm|i'll|i'd|me|my)\b", s, re.I):
                continue
            if any(len(mine & k) >= 0.7 * len(mine) for k in known) or norm(s) in seen:
                continue
            seen.add(norm(s))
            out.append({"person_id": x["person_id"], "topic": x["topic"], "quote": s, "at": x.get("at")})
    return out


def states_a_must(sentence: str) -> bool:
    return bool(_STATES.search(sentence or ""))


def classify(answer: str) -> str:
    """'stock' | 'nothing' | 'number' | 'rule' (general rules only; no staff wording is known in code)."""
    a = (answer or "").strip()
    if not a:
        return "stock"
    if NOTHING.search(a) and not quantities(a):
        return "nothing"
    if STOCK.search(a) and not quantities(a):
        return "stock"
    if len(words(a)) < 6 and not quantities(a) and not RULE_WORD.search(a):
        return "stock"
    if re.search(r"\b(tell me|let me know) (which|what)\b|\bdo you (want|need) to know\b", a, re.I) and not _STATES.search(a) and not quantities(a):
        return "stock"
    if asks_back(a) and not _STATES.search(a) and re.search(r"\?|\b(let me know|tell me|mention|specify)\b", a, re.I):
        return "stock"                                           # 'what volume the client needs' is a question, not a rule
    return "number" if quantities(a) else "rule"


_SENDS_ELSEWHERE = re.compile(r"\b(?:ask|go to|go through|talk to|speak to|check with|get (?:it|that|this) from|comes? from|turn to|raise (?:it|that|this) with|"
                              r"take (?:it|that|this) (?:to|up with))\s+(?:the |your |our )?(?:owner|founder|boss|manager|\w+ (?:team|desk|lead|department)|someone|somebody)\b|"
                              r"\bnot something (?:this|that|the|our)\b|\bthis (?:desk|team|department|office) (?:can ?not|can't|does not|doesn't|is not)\b", re.I)


def states_a_rule(answer: str) -> bool:
    """A plain rule in so many words: it forbids, limits or demands something, and says nothing about the speaker and asks
    nothing back. Fixed replies talk about the speaker ('I would be guessing') or ask ('can you be more specific?')."""
    return len(words(answer)) >= 8 and not _SENDS_ELSEWHERE.search(answer) and classify(answer) in ("rule", "number") and bool(_STATES.search(answer)) \
        and not _ABOUT_SELF.search(answer)


def rules_for_all(person: str, answer: str, names: list[str], rules: list[dict], at: float) -> list[dict]:
    """The rules in an answer about ONE customer that hold for everybody. A sentence about this customer (a name of theirs, "they", "this
    site", "it") says nothing about the next one."""
    out = []
    for x in not_written_down([{"person_id": person, "topic": "customer:", "answer": answer, "at": at}], rules):
        about = [n for n in names for w in [n, n.split()[0]] if len(w) > 2 and re.search(rf"(?<!\w){re.escape(w)}(?!\w)", x["quote"], re.I)]
        if not about and not re.search(r"\b(?:they|them|their|it|he|she|his|her)\b|\b(?:this|that|these|those)\b(?=\W*$|[,;:]| (?:one|ones|site|customer|company|client|team|order|job|case|pilot|place)\b)",
                                       re.sub(r"\b(?:put|write|add|state|note) it (?:in|on|down)\b", " ", x["quote"]), re.I):
            out.append(x)
    return out


def repeated_answers(answers: list[dict]) -> set[tuple[str, str]]:
    """F24: a stock reply is a fixed text. (person, answer) pairs that one person gave, word for word, to questions on
    two or more different topics are stock replies, whatever their wording (blind seed 23: 20 of 22 answers were
    'not my area' replies in words the patterns did not know, and 8 were learned as rules).
    The same holds for a text given word for word on two or more topics by different people: a rule is about one
    topic, so a fixed text heard on several topics is not a rule (F24b: a person asked on only one topic outside
    their area gives the shared stock text once).
    Not so for ONE person who answers two related questions with the same plain rule (practice week 2, 24 Dec 2026: a
    delivery lead gave the one rule that mattered to both questions, and it was thrown away as a stock reply). It stays a
    rule to confirm: the owner still decides. A text that sends us to somebody else, or comes a third time, is a fixed one."""
    seen: dict[tuple[str, str], set[str]] = {}
    by_text: dict[str, set[str]] = {}
    for x in answers:
        t = norm(x["answer"])
        if str(x.get("topic", "")).startswith(("open:", "customer:")):
            # G32: the open question is about a person's whole area, not one topic: a rule they state there and again
            # on its own topic is the same rule, not a fixed text heard on two topics
            seen.setdefault((x["person_id"], t), set())
            by_text.setdefault(t, set())
            continue
        seen.setdefault((x["person_id"], t), set()).add(x["topic"])
        by_text.setdefault(t, set()).add(x["topic"])
    speakers: dict[str, set[str]] = {}
    for person, t in seen:
        speakers.setdefault(t, set()).add(person)
    return {k for k, topics in seen.items() if (len(topics) >= 2 or len(by_text[k[1]]) >= 2)
            and not (len(topics) == 2 and len(speakers[k[1]]) == 1 and states_a_rule(k[1]))}


def norm(answer: str) -> str:
    return " ".join((answer or "").split()).lower()


def is_stock(x: dict, repeated: set[tuple[str, str]]) -> bool:
    return classify(x["answer"]) == "stock" or (x["person_id"], " ".join(x["answer"].split()).lower()) in repeated


def not_my_area(answer: str) -> bool:
    return bool(re.search(r"\b(not (really )?(my|our) (area|department|field|team|side|job|thing)|someone else|"
                          r"i only (handle|deal|look|do)|(ask|try|check with) (someone|somebody|another|a colleague)|"
                          r"outside (my|our)|wrong person|not the (right )?person|not something i (deal|handle))\b",
                          answer or "", re.I))


def limit_phrase(statement: str) -> str | None:
    """The limit a rule statement names without its number, in the speaker's own words: the limit word with the
    words next to it (up to two before, one after, never across a small word or a rule word) and an 'on/for/of X'
    tail, e.g. 'the customer has a payment window' -> 'payment window', 'a ceiling on them' -> 'ceiling'.
    'but there still is one' is no number (B12: it hid the lead time of seed 31's after-change rule)."""
    if quantities(statement):
        return None
    for clause in re.split(r"[.;:!?]|,\s*(?:and|but)\s+|\s+and\s+(?=there|it|the|a|an)\b", statement):
        toks = words(clause)
        two = next((i for i in range(len(toks) - 1) if LIMIT_WORD.fullmatch(f"{toks[i]} {toks[i + 1]}")), None)
        idx = next((i for i, w in enumerate(toks) if LIMIT_WORD.fullmatch(w)), None)
        if two is not None and (idx is None or two <= idx):       # 'lead time', 'time frame', 'cut off'
            idx = two
        if idx is None:
            continue
        def plain(w):
            return w not in STOP and not RULE_WORD.fullmatch(w) and w not in {"without", "with", "than", "has",
                                                                              "have", "had", "no"}
        lo = idx
        while lo > 0 and idx - lo < 2 and plain(toks[lo - 1]):
            lo -= 1
        hi = idx + (2 if idx == two else 1)
        if hi < len(toks) and LIMIT_WORD.fullmatch(toks[hi]):      # two-word limits: 'notice period', 'size limit'
            hi += 1
        elif hi < len(toks) and toks[idx] in ("minimum", "maximum", "min", "max") and plain(toks[hi]) \
                and toks[hi] not in ("on", "for", "of", "per"):
            hi += 1                                                  # 'minimum order', 'maximum spend'
        phrase = toks[lo:hi]
        if hi < len(toks) and toks[hi] in ("on", "for", "of", "per"):
            phrase += [w for w in toks[hi + 1: hi + 3] if plain(w)][:2]
        return " ".join(phrase)
    return None


def limit_followups(statement: str, topic_term: str) -> list[str]:
    """Up to two follow-ups that NAME the limit (never 'what is the number?'): the limit in the person's own
    words, then the limit word with the checklist's topic term."""
    phrase = limit_phrase(statement)
    if not phrase:
        return []
    out = [f"What is the {phrase}?"]
    m = LIMIT_WORD.search(statement)
    alt = f"What is the {m.group(0).lower()} for {topic_term}?" if m else None
    if alt and alt.lower() != out[0].lower():
        out.append(alt)
    return out


def quote_supported(quote: str, answers: list[str]) -> bool:
    """A learned rule's quote must be (part of) an answer a person really gave."""
    q = " ".join((quote or "").split()).lower()
    return bool(q) and any(q in " ".join(a.split()).lower() for a in answers)


def value_supported(value, quotes: list[str]) -> bool:
    if value is None or value == "":
        return True
    try:
        v = float(value)
    except (TypeError, ValueError):
        return False
    return any(abs(v - n) < 1e-9 for q in quotes for n in numbers(q))


_AT_MOST = re.compile(r"\b(at most|no more than|not more than|maximum|max|up to|cap(ped)?|ceiling|within|never more)\b", re.I)
_AT_LEAST = re.compile(r"\b(at least|no less than|no fewer than|not less than|minimum|min|or more|starts? at)\b", re.I)


def direction(text: str) -> str | None:
    """'max' for a rule that sets an upper limit, 'min' for a lower one, None when the words say neither or both."""
    hi, lo = bool(_AT_MOST.search(text or "")), bool(_AT_LEAST.search(text or ""))
    return None if hi == lo else ("max" if hi else "min")


def evidence_rows(person_id: str, quotes: list[str], rows: list[dict]) -> list[dict] | None:
    """The stored answers a learned rule rests on: for every quote, an answer that THIS person gave. None when a quote
    has no such answer. The rule's source (who, when, which round) is read from these rows, not from the model."""
    out = []
    for q in quotes:
        hit = [r for r in rows if r["person_id"] == person_id and quote_supported(q, [r["answer"]])]
        if not hit:
            return None
        out += [r for r in hit if r not in out]
    return out


# --- the scripted procedure (the stand-in model's discovery step) ----------------------------------------------------
def plan(f: dict) -> dict:
    """Read the checklist, the directory and every question and answer of this cycle; propose the next questions,
    the learned rules and the owner questions. Pure function of the step facts (see Operator._discovery_facts)."""
    acts = []
    max_q = int(f.get("max_questions_per_topic", 4))
    repeated = repeated_answers(f.get("all_answers") or f["answers"])

    def kind_of(x):                 # a person's fixed 'nothing here' reply may repeat too: it still closes the topic
        c = classify(x["answer"])
        return c if c == "nothing" else ("stock" if is_stock(x, repeated) else c)
    learned_ids = {r.get("topic") for r in f.get("learned_this_cycle", [])}
    closed = set(f.get("closed_topics", []))
    # open questions and the topics people named come first (a step proposes at most 8 actions): they find what the
    # fixed checklist cannot; the checklist follows
    for t in open_topics(f, kind_of, learned_ids, closed) + list(f["checklist"]):
        tid = t["id"]
        qa = [x for x in f["answers"] if x["topic"] == tid]
        if tid in learned_ids or tid in closed:
            continue
        people = [t["person"]] if t.get("person") else candidates(t["roles"], f["directory"])
        if not people:
            acts.append(_ask_owner(t, "no one in the directory has the role that owns this topic"))
            continue
        if t.get("quiet") and qa and kind_of(qa[-1]) == "stock":
            acts.append(_unknown(t, "they could not say more about it"))
            continue
        if len(qa) >= max_q and kind_of(qa[-1]) not in ("number",):
            acts.append(_unknown(t, f"no answer after {len(qa)} questions"))
            continue
        if not qa:
            acts.append(_ask(t, people[0], t["question"], t.get("why") or "first question on this topic"))
            continue
        last = qa[-1]
        kind = kind_of(last)
        if t.get("open") and kind not in ("stock", "nothing", "number") and named_topics(last["answer"]):
            acts.append({"tool": "close_topic", "args": {"topic": tid, "result": "named topics: " + ", ".join(
                named_topics(last["answer"])), "person_id": last["person_id"], "quote": last["answer"]},
                "reason": "the person named the topics in their area that have rules; each is asked one at a time"})
            continue
        stated = [x for x in qa if x.get("stage") == "statement" and kind_of(x) == "rule"]
        if last.get("stage") == "followup":
            if kind == "number":
                acts.append(_learn(t, stated[-1] if stated else last, last))
                continue
            tries = [x for x in qa if x.get("stage") == "followup"]
            ups = limit_followups(stated[-1]["answer"], t["term"]) if stated else []
            if len(tries) < len(ups):
                acts.append(_ask(t, last["person_id"], ups[len(tries)], "name the limit in other words", "followup"))
            else:
                acts.append(_learn(t, stated[-1], None))
                acts.append(_ask_owner(t, f"{last['person_id']} named a limit but did not give its number"))
            continue
        if kind == "nothing":
            acts.append({"tool": "close_topic", "args": {"topic": tid, "result": "no rule",
                         "person_id": last["person_id"], "quote": last["answer"]},
                         "reason": "the person who owns this topic knows no rule beyond the brief"})
            continue
        if kind in ("rule", "number"):
            ups = limit_followups(last["answer"], t["term"]) if kind == "rule" else []
            if ups:
                acts.append(_ask(t, last["person_id"], ups[0], "a limit was named: ask for it by name", "followup"))
            else:
                acts.append(_learn(t, last, None))
            continue
        # a stock reply. 'Not my area': the next person who may own the topic (the roles that own it first, then the
        # rest of the directory). Any other stock reply: the same person, once, in the checklist's other wording.
        # A second stock reply that is not 'not my area' -> unknown -> ask the owner.
        asked = [x["person_id"] for x in qa]
        nxt = next((p for p in people if p not in asked), None)
        rephrased = any(x["question"] == t["rephrase"] for x in qa)
        if (not_my_area(last["answer"]) or (last["person_id"], " ".join(last["answer"].split()).lower()) in repeated) \
                and nxt:
            acts.append(_ask(t, nxt, t["question"], "not their area (or their stock reply): the next person who may "
                                                    "own this topic"))
        elif not rephrased:
            acts.append(_ask(t, last["person_id"], t["rephrase"], "stock reply: asked once in other words"))
        else:
            stocks = [x["answer"] for x in qa if kind_of(x) == "stock"]
            acts.append(_unknown(t, "stock replies: " + " / ".join(stocks[-2:])))
    return {"summary": f"{sum(a['tool'] == 'ask_staff' for a in acts)} questions, "
                       f"{sum(a['tool'] == 'record_learned_rule' for a in acts)} rules", "actions": acts}


TITLE_WORDS = {"head", "lead", "leads", "manager", "officer", "director", "chief", "senior", "junior", "vp", "team",
               "coordinator", "specialist", "associate", "assistant", "executive", "of", "the", "for"}


_AT_THE_START = {"and", "runs", "run", "handles", "owns", "manages", "keeps", "does", "looks", "after", "leading", "who", "s"}


def area_of(role: str) -> str:
    """A person's area, from their role: its content words ('head of delivery' -> 'delivery', 'customer success
    manager' -> 'customer success', 'compliance and operations' stays)."""
    out = []
    for part in re.split(r"[,;:(){}\u2013\u2014]|\s-\s", role or ""):      # 'chief of staff (runs Ana's calendar)' -> "Ana's calendar"
        ws = [w for w in re.findall(r"[A-Za-z0-9]+(?:['\u2019][a-z]+)?", part)]
        ws = [w if re.search(r"['\u2019]", w) else w.lower() for w in ws if w.lower() not in TITLE_WORDS]
        while ws and ws[0].lower() in _AT_THE_START:
            ws.pop(0)
        while ws and ws[-1] == "and":
            ws.pop()
        if ws:
            out.append(" ".join(ws))
    return " and ".join([x for x in out if x != "staff"] or ([] if out == ["staff"] else out))


def named_topics(answer: str) -> list[str]:
    """Topics a person names in reply to the open question ('From my side, ask me about lead time, scope and
    examiner' -> ['lead time', 'scope', 'examiner']): the short items of a list after 'about' / 'regarding' / ':'.
    Empty for a rule statement (a number or a rule word), a stock reply or a 'nothing' reply."""
    a = (answer or "").strip()
    if not a or numbers(a) or RULE_WORD.search(a) or classify(a) in ("stock", "nothing"):
        return []
    m = re.search(r":\s*(.+)$", a) or re.search(r"\b(?:about|regarding|concerning)\s+(.+)$", a, re.I)
    if not m:
        return []
    rest = re.split(r"[.!?]", m.group(1))[0]
    out = []
    for piece in re.split(r",|;|\band\b|\bor\b|&", rest):
        if re.match(r"\s*(?:i|we|he|she|they|you)\b", piece, re.I):       # "... and I'll check": no topic
            continue
        ws = [w for w in words(piece) if w not in STOP]
        if 1 <= len(ws) <= 4 and " ".join(ws) not in out:
            out.append(" ".join(ws))
    return out


def _slug(text: str) -> str:
    return "-".join(words(text))[:40] or "topic"


def matter(text: str) -> set[str]:
    """The words that say what a text is about, shortened to compare them."""
    return {w[:5] for w in words(text) if w not in STOP and w not in _SMALL and (len(w) > 2 or re.search(r"\d", w))}


_SMALL = {"never", "not", "only", "always", "must", "can", "cannot", "will", "has", "have", "had", "from", "into", "than", "then", "there", "their", "every", "each", "all", "other", "also",
          "but", "one", "two", "was", "were", "been", "out", "about", "when", "before", "after", "does", "don", "should", "would", "could", "because", "still", "just", "more", "most"}


def alike(a: str, b: str) -> float:
    """How much two rules speak of the same matter: the shared words, as a part of all of theirs (0 to 1). "Before" and "after" count: a
    rule about one says nothing about the other."""
    side = lambda t: matter(t) | ({"before", "after"} & set(words(t)))      # noqa: E731
    x, y = side(a), side(b)
    return len(x & y) / len(x | y) if x and y else 0.0


def covers(rule: str, limit: str) -> bool:
    """Does a rule speak of what this limit is about (not only name the same product)?"""
    w = matter(limit)
    return len(w & matter(rule)) >= max(3, 0.5 * len(w))


_ANY_CUSTOMER = {"pilot", "custo", "compa", "team", "order", "produ", "clien", "asks", "asked", "wheth", "want", "wants", "know", "pleas"}


def same_question(a: str, b: str, names: str = "") -> bool:
    """Two questions to one person about one customer that ask for the same thing. The customer's and the product's names stand in every one."""
    asks = lambda t: " ".join(s for s in re.split(r"(?<=[.!?])\s+", t) if s.rstrip().endswith("?")) or t        # noqa: E731 - (what the customer wrote stands before both)
    x, y = (matter(asks(t)) - matter(names) - _ANY_CUSTOMER for t in (a, b))
    return len(x & y) >= 2 and len(x & y) >= 0.7 * min(len(x), len(y))


# "banks are fine now", "we can take four pilots from this week": something that was closed is open. "Calls are 45 minutes now" opens nothing
_CHANGED = re.compile(r"\b(?:now|no longer|nowadays|these days|chang\w+|from (?:now|today|this (?:week|month)))\b", re.I)
_OPEN = re.compile(r"\b(?:fine|okay|ok|can|may|able|accept\w*|allowed|welcome|possible|takes?|no longer (?:needs?|requires?|necessary|have to|a problem))\b", re.I)
_SHUT = re.compile(r"\b(?:cannot|can'?t|never|not|don'?t|won'?t|" + _IS_NOT + r"|only|no longer (?!needs?\b|requires?\b|necessary\b|have to\b|a problem\b))\b|\bno longer (?:takes?|accept\w*|works?|do|allow\w*)\b", re.I)


_BINDS = re.compile(_SHUT.pattern + r"|\b(?:needs?|requires?|must|refuse|decline|turn (?:away|down)|keep|leave)\b", re.I)
_NO_SUBJECT = {"now", "fine", "okay", "allow", "accep", "welco", "possi", "able", "take", "takes", "since", "work", "works", "longe", "long", "too", "owner", "calen", "call", "calls", "sales",
               "book", "pilot", "custo", "team", "teams", "need", "needs", "requi", "keep", "leave", "way", "today", "week", "month", "again"}
_COUNTS = re.compile(r"\b(\d+|two|three|four|five|six|seven|eight|nine|ten|twelve|fifteen|twenty|thirty|forty|fifty)\s+([a-z]{4,})", re.I)
_TIME = {"minut", "hours", "days", "worki", "busin", "weeks", "month", "perce", "dolla", "years"}


def opens(new: dict, old: dict) -> bool:
    """Said in a later round: what the old rule closed is open now ("banks are fine now"), or as many as it said is another number now
    ("we can take four pilots now"). Kept beside the new one, the old rule would go on turning customers away: code checks both. A rule that
    only shares a word with it stays: "sales calls can now be 45 minutes" says nothing about when to book one. (The caller takes the old rule out
    only when it is the one rule this can mean.)"""
    a, b = (" ".join(r.get("quotes") or [r.get("rule") or ""]) for r in (new, old))
    if (new.get("source") or {}).get("cycle") == (old.get("source") or {}).get("cycle") or not _CHANGED.search(a) or not _OPEN.search(a) or _SHUT.search(a):
        return False
    m, n = ({w[:5].lower(): NUM_WORDS.get(k.lower(), k) for k, w in _COUNTS.findall(t) if w[:5].lower() not in _TIME} for t in (a, b))
    if len(n) == 1 and any(w in m and str(m[w]) != str(n[w]) for w in n):
        return True
    one = lambda t: {w[:-1] if w.endswith("s") else w for w in matter(t) - _NO_SUBJECT}      # noqa: E731
    x, y = one(a), one(b)
    return bool(_BINDS.search(b) and x and y and 2 * len(x & y) >= min(len(x), len(y)))


def holds_all(new: dict, old: dict) -> bool:
    """Does the new rule say all that the old one says?"""
    a, b = " ".join(new.get("quotes") or [new.get("rule") or ""]), " ".join(old.get("quotes") or [old.get("rule") or ""])
    return norm(b) in norm(a) or all(norm(q) in norm(a) for q in old.get("quotes") or [b])


def replaces(new: dict, old: dict) -> bool:
    """Is `new` the later form of the same rule on one topic? One topic often has several rules: "no call straight after a meeting" and "the
    calendar is in UTC" are both about hours, and the second once wiped out the first (blind practice week 5). In one round of
    questions only a rule that holds all of the old one takes its place; in a later round, one that speaks of the same matter or
    sets the same days or hours."""
    a, b = " ".join(new.get("quotes") or [new.get("rule") or ""]), " ".join(old.get("quotes") or [old.get("rule") or ""])
    if holds_all(new, old):
        return True
    later = (new.get("source") or {}).get("cycle") != (old.get("source") or {}).get("cycle")
    return later and (alike(a, b) > 0.6 or hours.same_limit(new, old))


def _overlap(a: str, b: str) -> bool:
    def st(x):
        return {w[:5] for w in words(x) if w not in STOP and len(w) > 2}
    return bool(st(a) & st(b))


def open_topics(f: dict, kind_of, learned_ids: set, closed: set) -> list[dict]:
    """G32: one open topic per person (their area), then one topic per item they named in reply, unless a checklist
    topic with the same words covers it (it is asked by the checklist; only when every answer there so far was a
    stock reply is the named topic asked of the person who named it)."""
    oq = f.get("open") or {}
    if not oq:
        return []
    out, named = [], []
    for p in f["directory"]:
        area = area_of(p["role"]) or "your area"
        tid = f"open:{p['id']}"
        out.append({"id": tid, "term": area, "roles": [p["role"]], "person": p["id"], "open": True,
                    "question": oq["question"].format(area=area), "rephrase": oq["rephrase"].format(area=area),
                    "why": "open question about their own area (topics the checklist may not have)"})
        for x in [x for x in f["answers"] if x["topic"] == tid]:
            if kind_of(x) in ("stock", "nothing", "number"):
                continue
            for phrase in named_topics(x["answer"]):
                covered = []
                for t in f["checklist"]:
                    if not _overlap(phrase, f"{t['id']} {t['term']}"):
                        continue
                    qa_t = [y for y in f["answers"] if y["topic"] == t["id"]]
                    if t["id"] in learned_ids or not qa_t or any(kind_of(y) != "stock" for y in qa_t):
                        covered.append(t["id"])
                if covered:
                    continue
                named.append({"id": f"named:{p['id']}:{_slug(phrase)}", "term": phrase, "roles": [p["role"]],
                            "person": p["id"], "question": oq["named_question"].format(topic=phrase),
                            "rephrase": oq["named_rephrase"].format(topic=phrase),
                            "why": f"{p['id']} named '{phrase}' as a topic with rules in their area"})
        mine = []                                                # what they asked back, or said they look after, in any reply
        for x in f["answers"]:
            if x["person_id"] == p["id"]:
                mine += [t for t in asks_back(x["answer"]) if t not in mine]
        have = [n["term"] for n in named if n["person"] == p["id"]] + [x["topic"].split(":", 2)[2] for x in f["answers"]
                                                                       if x["topic"].startswith(f"named:{p['id']}:")]
        for phrase in mine[:4]:
            tid = f"named:{p['id']}:{_slug(phrase)}"
            if not any(x["topic"] == tid for x in f["answers"]) and (any(_overlap(phrase, h) for h in have) or any(
                    _overlap(phrase, f"{t['id']} {t['term']}") for t in f["checklist"])):
                continue                                         # asked already, under its own name or the checklist's
            have.append(phrase)
            named.append({"id": tid, "term": phrase, "roles": [p["role"]], "person": p["id"], "quiet": True,
                          "question": oq["named_question"].format(topic=phrase), "rephrase": oq["named_rephrase"].format(topic=phrase),
                          "why": f"{p['id']} asked back about '{phrase}': there may be a rule on it"})
    return out + named


def _unknown(t, why):
    """An open question with no answer is recorded as unknown (closed); a checklist or named topic goes to the owner."""
    if t.get("open") or t.get("quiet"):
        return {"tool": "close_topic", "args": {"topic": t["id"], "result": "unknown", "person_id": t.get("person"),
                "quote": why}, "reason": "no answer to a question of our own making: recorded as unknown, nothing for the owner"}
    return _ask_owner(t, why)


def candidates(roles: list[str], directory: list[dict]) -> list[str]:
    """Who to ask about a topic, in order: people whose role contains all the words of a checklist role (in the
    checklist's order), then people sharing a word with one, then everyone else (a 'not my area' reply moves on)."""
    def ws(x):
        return {w for w in words(x) if w not in STOP and w not in {"lead", "head", "manager", "director", "team",
                                                                   "officer", "chief", "senior", "junior"}}
    out = []
    for r in roles:
        out += [p["id"] for p in directory if set(words(r)) <= set(words(p["role"])) and p["id"] not in out]
    for r in roles:
        out += [p["id"] for p in directory if ws(r) & ws(p["role"]) and p["id"] not in out]
    out += [p["id"] for p in directory if p["id"] not in out]
    return out


def _ask(t, person, q, why, stage="statement"):
    return {"tool": "ask_staff", "args": {"person_id": person, "topic": t["id"], "question": q, "stage": stage},
            "reason": why}


def _learn(t, said, number_answer):
    quotes = [said["answer"]] + ([number_answer["answer"]] if number_answer else [])
    nums = quantities(number_answer["answer"]) if number_answer else quantities(said["answer"])
    return {"tool": "record_learned_rule", "args": {
        "topic": t["id"], "rule": " ".join(quotes), "quotes": quotes, "person_id": said["person_id"],
        "asked_at": [said["at"]] + ([number_answer["at"]] if number_answer else []),
        "value": nums[0] if nums else None, "limit": limit_phrase(said["answer"])},
        "reason": "a rule the owner's brief leaves out, in the words of the person who knows it"}


def _ask_owner(t, why):
    return {"tool": "ask_owner", "args": {"question": f"Unknown after asking your people: is there a rule on "
                                                      f"{t['term']}? ({why})", "prospect_id": None, "topic": t["id"]},
            "reason": "unknown -> ask the owner"}
