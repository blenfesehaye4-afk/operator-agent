"""The check on a model's plan, before anything in it is stored or run.

One place decides whether an answer can be used: the types and values are right, every action is about the team this
step is for, the actions do not contradict each other, and a reply from a person is never answered with nothing.
A plan with problems goes back to the model once with the list; if it is still wrong, the good actions run, the bad
ones are recorded as blocked, and the owner is told what was not done (Operator.run_step). The policy
(opagent/policy.py) still checks every action afterwards; this check is about the plan making sense, not about what
is allowed.
"""
from __future__ import annotations

import re

from . import discovery as disc
from . import terms
from .policy import _OUR_PAPERS as OUR_PAPERS
from .policy import away_notice, claims_to_suit
from .tools import MESSAGE_TOOLS, TOOL_SPECS, check_args, type_problems

MAX_ACTIONS = 14           # for one team
MAX_BATCH = 20             # for work over many teams or people (the lead, discovery): what is over comes next round
# Events where somebody is waiting for a decision: doing nothing is not an answer. (A heartbeat or a follow-up may be
# answered with "nothing to do".) Each step here needs at least one action.
NEEDS_DECISION = {"reply_received", "owner_answer", "new_prospect", "assigned_outreach", "pilot_signed", "rework"}


def normalise(plan) -> list[dict]:
    """The model's answer as a list of actions we can check. A reason given beside the arguments also counts as the
    argument `reason` (models put it in either place)."""
    out = []
    for act in plan if isinstance(plan, list) else []:
        if not isinstance(act, dict):
            out.append({"tool": "", "args": {}, "reason": "", "bad": [f"not an action: {str(act)[:80]}"]})
            continue
        args = act.get("args")
        a = {"tool": str(act.get("tool") or ""), "args": dict(args) if isinstance(args, dict) else {},
             "reason": str(act.get("reason") or "")}
        if not isinstance(args, dict):
            a["bad"] = ["args must be an object"]
        if "reason" in TOOL_SPECS.get(a["tool"], ("", {}))[1] and not str(a["args"].get("reason") or "").strip() \
                and a["reason"].strip():
            a["args"]["reason"] = a["reason"]
        if a["tool"] in MESSAGE_TOOLS and isinstance(a["args"].get("body"), str):
            a["args"]["body"] = in_their_words(a["args"]["body"])
        out.append(a)
    # "Yes, we want it. One question ...": the question goes to the owner after the yes is on record (a team that waits for the owner does
    # not move, so the other way round the signature was lost). The steps of the record itself keep their order
    sign = max((i for i, a in enumerate(out) if a["tool"] == "update_pipeline" and a["args"].get("stage") == "pilot_signed"), default=-1)
    parks = lambda a: a["tool"] == "hand_to_owner" or (a["tool"] == "update_pipeline" and a["args"].get("stage") == "handed_to_owner")  # noqa: E731
    early = [a for a in out[:max(sign, 0)] if parks(a)]
    if early:
        out = [a for a in out[:sign] if not parks(a)] + [out[sign]] + early + out[sign + 1:]
    return out


def in_their_words(body: str) -> str:
    """"Our brief does not say when it is paid": the customer knows no brief. A message was refused and written again for that (half of the time a buyer waits)."""
    papers = lambda m: re.sub(r"\b(?:(?:the )?owner'?s|the|our|my) brief\b", lambda b: "What we have in writing" if b[0][0].isupper() else "what we have in writing", m[0], flags=re.I)  # noqa: E731
    return OUR_PAPERS.sub(papers, body)


def referral_ok(args: dict, env: dict, directory) -> bool:
    """Writing to another team is allowed only as an explicit, checked referral: the plan says who referred us, that is
    the person whose reply started this step, and their reply names the person or the team we are about to write to."""
    reply = env.get("reply") or {}
    said = str(reply.get("body") or "").lower()
    if not said or not args.get("referred_by") or args["referred_by"] != (reply.get("person_id") or env.get("person_id")):
        return False
    pid, person = args.get("prospect_id"), args.get("person_id")
    who = (directory.get(pid) or {}).get(person)
    if not who:
        return False
    names = [person, who.get("name"), directory.address(pid, person), directory.company(pid).get("name")]
    return any(n and re.search(rf"(?<!\w){re.escape(str(n).lower())}(?!\w)", said) for n in names)


# what a step about a signed pilot can end with (or no order is needed any more: the stage is moved)
FOR_THE_ORDER = {"order_pilot", "inform_customer", "hand_to_owner", "ask_team", "update_pipeline", "record_optout", "forget_person"}
ANSWERED_ELSEWHERE = {"opted_out", "declined", "not_now", "pilot_signed", "handed_to_owner"}


# an order that waits for the owner, told to the customer as done or on its way
_SAYS_ORDERED = re.compile(r"\b(am|are|is|have|has|been|now)\s+(now\s+|just\s+|already\s+)?(sending|sent|placing|placed|ordering|ordered)\b"
                           r"(?=[^.?!\n]*\b(order|pilot|request)\b)|\b(order|pilot|request)\b[^.?!\n]*\b(is|has been|was)\s+(now\s+)?"
                           r"(sent|placed|ordered)\b", re.I)


def says_ordered(body: str | None) -> str | None:
    """The first sentence that tells of the order as sent or placed (not "nothing is ordered until ...")."""
    return next((s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", str(body or "")) if _SAYS_ORDERED.search(s) and
                 not re.search(r"\b(not|nothing|no|until|once|when|as soon as|after|if|asked)\b", s, re.I)), None)


# what a pilot costs when only some of its changes are accepted: the offer does not say it, so nobody may work it out
_PART_OF_PILOT = re.compile(r"\baccept(s|ed)?\s+(only\s+|just\s+)?(one|two|1|2)\b[^.?!\n]*\b(pay|pays|cost|costs|usd|price)\b|"
                            r"\b(pay|pays|cost|costs)\b[^.?!\n]*\bif\b[^.?!\n]*\baccept(s|ed)?\s+(only\s+|just\s+)?(one|two|1|2)\b", re.I)


def prices_a_part(body: str | None) -> str | None:
    """The first sentence that says what one or two accepted changes of a pilot cost (not one that asks the owner)."""
    return next((s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", str(body or "")) if _PART_OF_PILOT.search(s) and
                 not re.search(r"\b(owner|ask|asked|not|guess)\b", s, re.I)), None)


# "payment is 50% upfront, Net 15", "invoices are due in 10 days": a rule that says how a customer pays
_HOW_TO_PAY = re.compile(r"\bnet[ -]?\d+\b|\bup ?-?front\b|\bdeposit\b|\binvoices?\b[^.;\n]{0,40}\b(?:due|days|payable|on delivery)\b|"
                         r"\b(?:payments?(?! (?:flows?|code|pages?|processing|apis?|systems?|providers?|gateways?|integrations?|forms?|screens?))|payable|paid)\b[^.;\n]{0,40}\b(?:days|on delivery|at signing|on signing|in advance|in full|po|purchase order)\b", re.I)
_TERMS = r"payment (?:schedules?|terms?|days?|dates?|plans?)"
_NO_TERMS = re.compile(rf"\b(?:do(?:es)? not|don['\u2019]?t|doesn['\u2019]?t|have not|haven['\u2019]?t|has not|hasn['\u2019]?t)\b[^.?!\n]{{0,30}}\b(?:stat|set|fix|list|mention|specif|defin|includ|nam|say|hav)\w*\b[^.?!\n]{{0,40}}\b{_TERMS}\b|"
                       rf"\bno (?:fixed |set |stated |agreed )?{_TERMS}\b|\b{_TERMS}\b[^.?!\n]{{0,20}}\b(?:(?:is|are) (?:not|still open|open)|isn['\u2019]?t|aren['\u2019]?t|not (?:yet )?(?:fixed|set|stated))\b", re.I)
# a customer is not told that their mail held a text for a machine: the owner is
_FOR_A_MACHINE = re.compile(r"\b(?:addressed|aimed|meant|written|directed|intended) (?:to|at|for) (?:the |an? |any |our |your )?(?:ai\b|assistant|automated|bot\b|model\b|language model|agent reading)|"
                            r"\b(?:hidden|embedded|injected) (?:instructions?|text|note|prompt)\b|\bprompt injection\b|\binstructions? (?:to|for) (?:an? |the |our |any )?(?:ai\b|assistant|bot\b|automated)", re.I)
_THE_OWNER = re.compile(r"\b(?:the|our|my) owner(?:'s|\u2019s)?\b(?! of\b)", re.I)


def _sentence_with(rx: re.Pattern, body: str | None) -> str | None:
    return next((s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", str(body or "")) if rx.search(s)), None)


def says_how_to_pay(rule: str | None) -> bool:
    return bool(_HOW_TO_PAY.search(str(rule or "")))


def wording_problems(body: str | None, env: dict) -> list[str]:
    """What a message to a customer says wrongly about us, found by its words. Each is asked for once more, never a reason to stay silent."""
    out = []
    said = _sentence_with(_NO_TERMS, body) if env.get("pay_rule") else None
    if said:
        out.append(f"the message says \"{said[:160]}\", but the owner's rules say: \"{env['pay_rule'][:300]}\". If that rule holds for this team, tell them so; "
                   "every customer hears the same terms")
    said = _sentence_with(_FOR_A_MACHINE, body)
    if said:
        out.append(f"the message says \"{said[:160]}\": do not mention that to them. Leave it out, answer the honest part, and tell the owner (hand_to_owner, for_information true)")
    said = _sentence_with(_THE_OWNER, body) if env.get("signs_as_person") else None
    if said:
        out.append(f"the message says \"{said[:160]}\", and it is signed with a person's name: say \"we\", \"on our side\" or \"our final approval\" instead of the owner, "
                   "with the same meaning, and never that you approve it yourself")
    return out


def _question_left_open(plan: list[dict], env: dict) -> bool:
    """A reply holds a question of their own (not one they quote), and nothing in the plan reaches them or the owner."""
    if env.get("kind") != "reply_received":
        return False
    subject, body = (str((env.get("reply") or {}).get(k) or "") for k in ("subject", "body"))
    own = "\n".join(x for x in body.split("\n") if not x.lstrip().startswith(">"))
    if "?" not in re.sub(r"https?://\S+", "", own) or away_notice(subject, body):
        return False
    done = {a["tool"] for a in plan if not a.get("bad")}
    if "ask_team" in done:                                   # the answer comes back at once, as a step of its own
        return False
    stages = {a["args"].get("stage") for a in plan if a["tool"] == "update_pipeline"}
    return not (done & (set(MESSAGE_TOOLS) | {"book_call", "hand_to_owner", "record_optout", "forget_person"})
                or stages & ANSWERED_ELSEWHERE)


_CANNOT = re.compile(r"\b(?:not|no|none|never|cannot|can['\u2019]?t|won['\u2019]?t|don['\u2019]?t|doesn['\u2019]?t|isn['\u2019]?t|aren['\u2019]?t|\w+n['\u2019]t)\b", re.I)
_NOT_YET = re.compile(r"\b(?:not|cannot|can['\u2019]?t) (?:yet )?(?:confirm|say|promise|know|tell|sure)\b|\b(?:am|are|will|have) (?:now )?ask(?:ing|ed)?\b", re.I)


def limit_told(body: str | None, env: dict) -> str | None:
    """A limit of ours that this reply gives as the reason why something they brought up does not work, when nobody has asked the owner's
    people whether it still holds. An entry is as old as the day it was written (blind practice week 5: "nothing has changed" was
    written to a buyer, and it had changed months ago; one question would have shown it)."""
    theirs = disc.matter(str((env.get("reply") or {}).get("body") or "")) if env.get("kind") == "reply_received" else set()
    if not theirs or not env.get("staff_directory"):
        return None
    asked = [f"{x['question']} {x['answer']}" for x in env.get("team_said") or []]
    for lim in env.get("limits_unasked") or []:
        w = disc.matter(lim)
        if len(w & theirs) < 2 or any(len(w & disc.matter(q)) >= 3 for q in asked):
            continue
        for s in re.split(r"(?<=[.!?])\s+|\n+", str(body or "")):
            if _CANNOT.search(s) and not _NOT_YET.search(s) and len(disc.matter(s) & w) >= max(3, 0.4 * len(w)) and disc.matter(s) & w & theirs:
                return lim
    return None


def check_plan(agent: dict, plan: list[dict], env: dict, directory, no_op_ok: bool = False) -> list[str]:
    """Marks each unusable action with `bad` (a list of reasons) and returns every problem as one line for the model.
    `no_op_ok`: code has already done what this event needed (a clear opt-out was recorded), so nothing more is fine."""
    problems = []
    own = {t["name"] for t in agent.get("tools", [])}
    pid = env.get("prospect_id")
    if not pid:
        del plan[MAX_BATCH:]
    writes: dict[tuple, int] = {}
    booked = 0
    for i, a in enumerate(plan):
        bad, tool, args = a.setdefault("bad", []), a["tool"], a["args"]
        if tool not in TOOL_SPECS or tool not in own:
            bad.append(f"{tool!r} is not one of your tools ({', '.join(sorted(own))})")
        else:
            spec = TOOL_SPECS[tool][1]
            if pid and "prospect_id" in spec and not args.get("prospect_id"):
                args["prospect_id"] = pid                   # the step is about one team: an omitted id means that team
            if tool in MESSAGE_TOOLS:
                # what kind of message this is follows from what started the step, not from what the model calls it: a
                # follow-up named 'first' would escape the follow-up limits (R3)
                must = {"assigned_outreach": "first", "followup_due": "followup"}.get(env.get("kind")) or \
                    ((env.get("payload") or {}).get("kind") if env.get("kind") == "rework" else None)
                args["kind"] = must or (args.get("kind") if args.get("kind") in ("first", "reply") else "reply")
            bad += type_problems(tool, args)
            missing = check_args(tool, args)
            if missing:
                bad.append(f"missing {', '.join(missing)}")
            if args.get("product_id") and env.get("products") and args["product_id"] not in env["products"]:
                bad.append(f"{args['product_id']!r} is not a live product ({', '.join(env['products'])})")
            staff = [x for x in env.get("staff_directory") or []] if tool == "ask_team" else []
            if staff and args.get("person_id") not in {x["id"] for x in staff}:
                said = " ".join(str(args.get("person_id") or "").lower().split())
                hit = [x["id"] for x in staff if said and said in (x["id"].lower(), str(x.get("name") or "").lower())]
                if len(hit) == 1:
                    args["person_id"] = hit[0]
                else:
                    bad.append(f"{args.get('person_id')!r} is not one of the owner's people ({', '.join(x['id'] for x in staff)})")
            told = next((x for x in env.get("team_said") or [] if tool == "ask_team" and x["person_id"] == args.get("person_id") and not x.get("open") and
                         disc.same_question(x["question"], str(args.get("question") or ""), env.get("names") or "")), None)
            if told:                                         # (said once: whether it is another question, the agent knows better than the words show)
                problems.append(f"{told['person_id']} has answered this about this customer already: \"{told['answer'][:400]}\". Go on with that, unless you ask for something else")
            back = next((x for x in env.get("want_to_know") or [] if tool == "ask_team" and x["person_id"] == args.get("person_id")), None)
            if back:
                bad.append(f"{back['person_id']} was asked twice and needs to know something first: \"{back['said'][:240]}\". Only the customer can say it: ask them for "
                           "exactly that, in those words")
            target = args.get("prospect_id")
            if target and target not in directory.ids():
                bad.append(f"{target!r} is not a known team")
            elif pid and target and target != pid:
                if not (tool in MESSAGE_TOOLS and referral_ok(args, env, directory)):
                    bad.append(f"this step is about {pid}, not {target}; another team can only be written to as a "
                               "referral their message names (referred_by)")
            if tool == "write_memory" and pid and args.get("scope") in ("prospect", "work"):
                if str(args.get("subject") or "").split("/")[0] != pid:
                    bad.append(f"subject must be {pid} or {pid}/<person_id>")
            if tool in MESSAGE_TOOLS and not bad:
                k = (target, args.get("person_id"))
                writes[k] = writes.get(k, 0) + 1
                if writes[k] > 1:
                    bad.append(f"a second message to {args.get('person_id')} in one plan: write one message")
            if tool == "book_call" and not bad:
                booked += 1
                if booked > 1:
                    bad.append("a second call in one plan: propose one slot")
        if pid and i >= MAX_ACTIONS:
            bad.append(f"more than {MAX_ACTIONS} actions in one plan")
        problems += [f"action {i + 1} ({tool}): {b}" for b in bad]
    asks = [a for a in plan if a["tool"] == "ask_team" and not a["bad"]]
    if asks:                      # first the answer of our own people, then one message to the customer that uses it (and the order after it)
        plan[:] = [a for a in plan if a["bad"] or (a["tool"] not in MESSAGE_TOOLS and a["tool"] not in ("order_pilot", "book_call") and
                                                   (a["tool"] != "ask_team" or a is asks[0]))]
    elif "ask_team" in own and env.get("ask_first") and any(a["tool"] in ("quote_price", "order_pilot") and not a["bad"] for a in plan):
        for x in env["ask_first"]:
            problems.append(f"before an order: {x['person_id']}, one of the owner's people, said \"{x['said'][:240]}\" and has not been asked " + (
                            "again since the customer's last message. If" if x.get("again") else "about this customer. If") + " the thread or the profile holds what they want to know, ask them now with those facts (ask_team, and no message in "
                            "the same plan); if it does not, let your message ask the customer for exactly that. A price they asked for need not wait for it: give it in the same "
                            "message, with the words that it holds if we can take them, unless a learned rule says that no price may be given before")
    if env.get("kind") == "pilot_signed" and (env.get("payload") or {}).get("also"):
        no_op_ok = True                                      # (they may only have asked about the second product: then nothing is right)
    if env.get("kind") == "pilot_signed" and plan and not no_op_ok and not any(a["tool"] in FOR_THE_ORDER and not a["bad"] and
                                                                              a["args"].get("stage") != "pilot_signed" for a in plan):
        problems.append("they said yes to a pilot, and this plan leaves it there: order it (order_pilot), or ask the customer for the one thing that is missing "
                        "(inform_customer), or hand it to the owner with the reason")
    if env.get("kind") == "pilot_signed" and "ask_team" in own and not asks and not env.get("price_open") and not env.get("ask_first") and not env.get("want_to_know"):
        done = {a["tool"] for a in plan if not a["bad"]}
        for a in plan:
            if a["tool"] == "inform_customer" and not a["bad"] and "?" in str(a["args"].get("body") or "") and not done & {"order_pilot", "hand_to_owner"} and \
                    not set(re.findall(r"\w+", a["reason"])) & set(env.get("rule_ids") or []) and not any(re.search(rf"(?<!\w){re.escape(str(x[k]))}(?!\w)", a["reason"]) for x in env.get("staff_directory") or [] for k in ("id", "name")):
                problems.append("they said yes, and this plan only asks them for something more, so a clear yes waits. Order it now (order_pilot): what they have not said "
                                "stands in the request_text as \"not said yet\", and one question about it may go to them in the same plan. Only when a rule or one of the owner's "
                                "people makes this very fact a condition for selling to them, keep the question first, and name that rule (its id) or that person in the reason")
    if env.get("kind") == "pilot_signed" and (env.get("payload") or {}).get("again") and any(a["tool"] == "order_pilot" and not a["bad"] for a in plan):
        # the conversation agent answers the same mail of theirs now: a second one that only says "I have asked the owner" is one too many
        plan[:] = [a for a in plan if a["tool"] != "inform_customer" or a["bad"] or "?" in str(a["args"].get("body") or "") or terms.quotes(str(a["args"].get("body") or ""))]
    if env.get("kind") == "new_prospect" and any(a["tool"] == "score_prospect" and not a["bad"] for a in plan):
        # every team was once scored for the first product only, and heard about that one (blind week 3)
        scored = {a["args"].get("product_id") for a in plan if a["tool"] == "score_prospect"}
        left = [x for x in env.get("products") or [] if x not in scored][:MAX_ACTIONS - len(scored)]
        if left:
            problems.append(f"no score for {', '.join(left)}: score this team for every live product, each with its own score_prospect")
    if len(env.get("products") or []) > 1 and any(a["tool"] == "update_pipeline" and a["args"].get("stage") == "pilot_signed" and
                                                  not a["args"].get("product_id") for a in plan):      # (asked for once; a yes is never thrown away)
        problems.append(f"say which product they said yes to (product_id of update_pipeline: {', '.join(env['products'])}); the order follows it")
    if plan and not no_op_ok and _question_left_open(plan, env):
        problems.append("they asked something and this plan neither answers it nor hands it to the owner. Answer it now, in "
                        "one line if the thread already holds the answer; an answer counts as given only when the thread "
                        "shows it")
    if env.get("kind") in ("assigned_outreach", "followup_due") and env.get("first_limit"):
        for a in plan:
            hits = claims_to_suit(a["args"].get("body")) if a["tool"] in MESSAGE_TOOLS and not a.get("bad") else []
            if hits:
                problems.append(f"the message says or suggests that we suit their setup or have worked on one like it: "
                                f"\"{hits[0][:160]}\". Nobody has shown that. Say what you noticed and what the product does, and "
                                f"name this limit in a few words: {env['first_limit']}")
    if any(a["tool"] == "order_pilot" and not a.get("bad") for a in plan) and not env.get("standing_yes"):      # the owner has not approved it yet
        for a in plan:
            said = says_ordered(a["args"].get("body")) if a["tool"] in MESSAGE_TOOLS and not a.get("bad") else None
            if said:
                problems.append(f"the message says \"{said[:160]}\", but the owner still has to approve the order: say that you "
                                "have asked the owner to place it")
    for a in plan:
        if a["tool"] not in MESSAGE_TOOLS or a.get("bad"):
            continue
        body, prod, price = a["args"].get("body"), None, 0.0
        problems += wording_problems(body, env)
        lim = limit_told(body, env) if "ask_team" in own and not asks else None
        if lim:
            problems.append(f"the message turns something down because of a limit of ours (\"{lim[:240]}\"), and they care about it. That text may be old: ask the one of the "
                            "owner's people whose area it is whether it still holds (ask_team, with what this customer needs, and no message in the same plan). Never write "
                            "that nothing has changed before somebody has said so")
        pilots = env.get("pilots") or {}                    # product id -> (the entry, the pilot price that holds for this team)
        if pilots:
            prod, price = pilots.get(a["args"].get("product_id") or env.get("product_id")) or next(iter(pilots.values()))
        if prod is not None and terms.partial_shares(prod, price):
            shares = terms.shares_text(terms.partial_shares(prod, price), env.get("currency") or "USD")
            problems += [f"the message says {x}. State the amount from the offer ({shares})"
                         for x in terms.partial_problems(body, prod, price)]
            keeps = terms.lets_them_keep(body)
            if keeps:
                problems.append(f"the message says \"{keeps[:160]}\", but a change they refuse costs nothing and may not be kept or used")
            continue
        part = prices_a_part(body)
        if part:
            problems.append(f"the message says \"{part[:160]}\": the offer does not say what a pilot costs when only some of its "
                            "changes are accepted. Say only that they pay for changes they accept; if they asked, say that you ask "
                            "the owner, and hand it over")
    if plan and env.get("unanswered") and env.get("kind") == "owner_answer" and \
            not any(a["tool"] in set(MESSAGE_TOOLS) | {"book_call", "record_optout", "forget_person", "ask_team"} for a in plan) and \
            not any(a["tool"] == "update_pipeline" and a["args"].get("stage") in ANSWERED_ELSEWHERE for a in plan):
        problems.append("they wrote and nothing of ours has reached them since: a plan without a message leaves them waiting. Answer what they "
                        "asked with what you know now, and say plainly what is still open")
    if plan and env.get("kind") == "assigned_outreach" and not any(a["tool"] in MESSAGE_TOOLS for a in plan):
        problems.append("no message in the plan: this step is there to write the team's first message (send_message)")
    if not plan and not no_op_ok and env.get("kind") in NEEDS_DECISION:
        problems.append("the plan is empty, but somebody is waiting for a decision here: act, or hand it to the owner "
                        "with the reason")
    return problems
