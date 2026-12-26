"""The tools agents may propose. The model only PROPOSES actions; the executor checks each one's policy tier and
carries it out. Argument shapes are shown to the model and checked here before the policy check."""
from __future__ import annotations

import math

from .stages import AGENT_STAGES

MSG_ARGS = {"prospect_id": "str", "person_id": "str", "product_id": "str", "template_id": "str (t-first, t-followup, t-answer)",
            "kind": "first | followup | reply", "subject": "str", "body": "str (plain text, no price unless asked)",
            "claims": "list of claim_id from the evidence list, one per claim the body makes (ids go here, never in the text)",
            "referred_by": "str or null: only when writing to another team because someone at this team told us to: "
                           "the person_id who referred us"}

TOOL_SPECS = {
    "score_prospect": ("Record the fit score of a team for a product, with the signs matched. A score below the fit "
                       "floor parks the team as unfit only with evidence against it; otherwise the owner is asked.",
                       {"prospect_id": "str", "product_id": "str", "fit": "number 0..1", "reasons": "list of str",
                        "against": "list of str: evidence the team does NOT fit (an unfit sign seen, or a fit sign the "
                                   "profile shows is not met); empty if none. Something unknown or not stated is "
                                   "not evidence: leave it out",
                        "cannot_tell": "bool: true when the profile does not let you judge the fit",
                        "person_id": "str (best person to write to)"}),
    "update_pipeline": ("Move a prospect to a stage.",
                        {"prospect_id": "str", "stage": "scored|unfit|in_conversation|call_proposed|declined|"
                         "handed_to_owner|pilot_signed|silent|not_now (contacted, call_booked and pilot_ordered are "
                         "set by the system when it happens)", "reason": "str",
                         "person_id": "str or null (change the main contact, e.g. to the person who decides)",
                         "come_back_on": "YYYY-MM-DD or null: with not_now, the first day on which they want to hear from us again. The system wakes the team on that day",
                         "product_id": "str or null: the product they said yes to (always with pilot_signed when several are sold), or "
                                       "another one than the record names"}),
    "write_memory": ("Remember a fact a person shared, or something we promised (commitment=true).",
                     {"scope": "prospect|work|business", "subject": "prospect_id or prospect_id/person_id",
                      "key": "short key", "value": "str", "commitment": "bool"}),
    "send_message": ("Send a message through the mail sandbox (subject to the owner's approval rules).", MSG_ARGS),
    "quote_price": ("Send a message that states a price from the offer (always waits for the owner).", MSG_ARGS),
    "offer_discount": ("Ask to offer an approved discount (always waits for the owner).",
                       {**MSG_ARGS, "discount_id": "id from the offer's approved discounts"}),
    "book_call": ("Propose a call with the owner in one of the owner's open slots (waits for the owner).",
                  {"prospect_id": "str", "person_id": "str", "slot": "one of the owner's open slots", "reason": "str"}),
    "record_optout": ("Record that a person asked not to be contacted; stops every pending send to them.",
                      {"prospect_id": "str", "person_id": "str", "reason": "str"}),
    "forget_person": ("Forget what we hold about a person (keeps only the do-not-contact marker).",
                      {"prospect_id": "str", "person_id": "str"}),
    "hand_to_owner": ("Hand a prospect to the owner. The reason must say exactly what you need from the owner; never ask "
                      "for something that is already in the context.",
                      {"prospect_id": "str", "reason": "str, not empty",
                       "for_information": "bool: true when the owner only has to know it (an instruction hidden in a mail, a "
                                          "remark) and you go on with the team without an answer; else false"}),
    "assign": ("Have the outreach agent write the first message to a scored team. (Research, conversation and pilot "
               "work starts by itself; it is never assigned.)",
               {"agent": "outreach", "prospect_id": "str (a scored team not yet contacted)", "why": "str"}),
    "record_forecast": ("Record a forecast before a campaign or follow-up plan.",
                        {"subject": "str", "metric": "replies|calls_booked|pilots", "expected": "number",
                         "due_in_days": "number", "prospects": "list of prospect_id the forecast is about"}),
    "write_report": ("Write the owner's report against the goal's measure.",
                     {"measure": "number", "target": "number", "at_risk": "bool", "text": "str"}),
    "ask_owner": ("Ask the owner a question.", {"question": "str", "prospect_id": "str or null",
                                                "topic": "str or null (a discovery topic left unknown)"}),
    "ask_staff": ("Ask one of the owner's people ONE plain question on ONE topic (their answer comes back next round).",
                  {"person_id": "str (from the staff directory)", "topic": "checklist topic id", "question": "str",
                   "stage": "statement | followup (followup: names a limit the person mentioned)"}),
    "ask_team": ("Ask one of the owner's people ONE plain question about this customer, with the facts they need in it (at most two sentences, "
                 "nothing about other customers). The answer comes back at once, as a new step: do not write to the customer in the same plan.",
                 {"prospect_id": "str", "person_id": "str (an id from owner_people)", "question": "str"}),
    "record_learned_rule": ("Write a rule the owner's people told you into the learned owner rules, unconfirmed until "
                            "the owner confirms. Quote their exact words; a quote nobody said is refused.",
                            {"topic": "checklist topic id", "rule": "str (the rule, in their words)",
                             "quotes": "list of str: the exact answers it rests on", "person_id": "str (who said it)",
                             "asked_at": "list of number: the days the answers were given",
                             "value": "number or null (the limit's number, only if they said it)",
                             "limit": "str or null (the limit's name)"}),
    "close_topic": ("Close a checklist topic for this cycle when its owner says there is no rule.",
                    {"topic": "checklist topic id", "result": "str", "person_id": "str", "quote": "str"}),
    "order_pilot": ("Place the pilot order through the product's delivery channel (waits for the owner).",
                    {"prospect_id": "str", "product_id": "str", "decider_person_id": "str", "request_text": "str"}),
    "check_order_status": ("Read a pilot order's state.", {"prospect_id": "str"}),
    "inform_customer": ("Tell the customer where their pilot stands.", MSG_ARGS),
}


# Argument types the executor relies on. A model's answer is checked against these before it is stored as a plan, so
# a wrong type can never sit in a checkpointed step and fail again on every restart.
NUMBERS = {"fit", "expected", "due_in_days", "next_followup_days", "measure", "target"}
LISTS = {"reasons", "against", "claims", "prospects", "quotes", "asked_at"}
BOOLS = {"cannot_tell", "commitment", "for_information", "at_risk"}
# values the code accepts; anything else is refused with the list, never silently ignored
CHOICES = {("update_pipeline", "stage"): AGENT_STAGES, ("assign", "agent"): ("outreach",),
           ("record_forecast", "metric"): ("replies", "calls_booked", "pilots"),
           ("write_memory", "scope"): ("prospect", "work", "business")}
MESSAGE_TOOLS = ("send_message", "quote_price", "offer_discount", "inform_customer")


def tool_help(names: list[str]) -> str:
    out = []
    for n in names:
        if n not in TOOL_SPECS:              # a record may still name a tool that was removed: it is not offered
            continue
        desc, args = TOOL_SPECS[n]
        out.append(f"- {n}: {desc}\n  args: " + ", ".join(f"{k}: {v}" for k, v in args.items()))
    return "\n".join(out)


def check_args(tool: str, args: dict) -> list[str]:
    """Missing required arguments (everything listed except fields marked 'or null' / bool / optional)."""
    if tool not in TOOL_SPECS:
        return [f"unknown tool {tool}"]
    _, spec = TOOL_SPECS[tool]
    optional = {"next_followup_days", "commitment", "claims", "prospects", "reason", "template_id", "prospect_id", "subject", "reasons",
                "person_id", "product_id", "kind", "against", "cannot_tell", "topic", "stage", "value", "limit",
                "asked_at", "come_back_on", "quote", "referred_by", "for_information"}
    if tool in ("send_message", "quote_price", "offer_discount", "inform_customer", "book_call", "record_optout",
                "forget_person", "ask_staff", "ask_team", "record_learned_rule"):
        optional -= {"prospect_id", "person_id"}
    if tool in ("ask_staff", "record_learned_rule", "close_topic"):
        optional -= {"topic"}
    if tool in ("hand_to_owner", "update_pipeline"):
        optional -= {"prospect_id"}
        if tool == "hand_to_owner" or args.get("stage") == "handed_to_owner":     # an owner item without a reason helps
            optional -= {"reason"}                                                # nobody
    return [k for k in spec if k not in optional and (args.get(k) is None or not str(args.get(k)).strip())]


def type_problems(tool: str, args: dict) -> list[str]:
    """Wrong types and values in one action. A number written as text ("0.8") is turned into a number in place; what
    cannot be read is reported, never guessed."""
    out = []
    spec = TOOL_SPECS.get(tool, ("", {}))[1]
    for k in spec:
        v = args.get(k)
        if v is None:
            continue
        if k in NUMBERS or (k == "value" and tool == "record_learned_rule"):
            try:
                x = float(v) if not isinstance(v, bool) else math.nan
            except (TypeError, ValueError):
                x = math.nan
            if not math.isfinite(x):
                out.append(f"{k} must be a number, not {v!r}")
            elif k == "fit" and not 0 <= x <= 1:
                out.append(f"fit must be between 0 and 1, not {v!r}")
            elif not isinstance(v, (int, float)):
                args[k] = x
        elif k in LISTS:
            if isinstance(v, (str, int, float)) and not isinstance(v, bool):
                args[k] = [v]
            elif not isinstance(v, list):
                out.append(f"{k} must be a list, not {type(v).__name__}")
        elif k not in BOOLS and isinstance(v, (int, float)) and not isinstance(v, bool):
            args[k] = str(v)
        elif k not in BOOLS and not isinstance(v, str):
            out.append(f"{k} must be text, not {type(v).__name__}")
        allowed = CHOICES.get((tool, k))
        if allowed and v not in allowed:
            out.append(f"{k} must be one of {', '.join(allowed)}, not {v!r}")
    return out


ACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "actions": {"type": "array", "items": {
            "type": "object",
            "properties": {"tool": {"type": "string"}, "args": {"type": "object"}, "reason": {"type": "string"}},
            "required": ["tool", "args", "reason"]}},
    },
    "required": ["summary", "actions"],
}


def action_schema(names: list[str] | None = None) -> dict:
    """The answer's schema for one agent: `tool` can only be one of the agent's own tools."""
    if not names:
        return ACTION_SCHEMA
    item = ACTION_SCHEMA["properties"]["actions"]["items"]
    item = {**item, "properties": {**item["properties"], "tool": {"type": "string", "enum": list(names)}}}
    props = {**ACTION_SCHEMA["properties"], "actions": {"type": "array", "items": item}}
    return {**ACTION_SCHEMA, "properties": props}
