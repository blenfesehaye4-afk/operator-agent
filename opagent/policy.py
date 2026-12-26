"""The policy check: every action gets a tier before it runs.

Tiers, least to most strict: act < act_and_tell < wait_for_owner < never.
The tier is the stricter of the owner entry's tier for the tool and the agent record's tier, raised further by
the rules below. The rules that must hold for every agent are here, in code, so no registry entry or agent
override can remove them: opt-outs (R1, recorded in code by the executor when a reply reads as one; a reply that
only might be one makes every later send to that person wait for the owner), recipients outside the sandbox, unapproved prices (R4) and discounts
(R5), claims with no evidence (R6), injected instructions (R9) and capacity (R11).
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from dataclasses import dataclass, field

from . import dates
from . import approvalrule, bothproducts
from . import learned as learned_rules
from . import terms
from .discovery import direction, evidence_rows, numbers, repeated_answers, value_supported
from .ownerwords import agrees_to_pay, doubt_in, holds_back, only_thanks, own_words, refuses_to_pay, wants_the_work
from .services import slot_seconds
from .stages import PROGRESS, WITHDRAWN
from .registry import pilot_places

NOT_CONFIRMED = "called off, not confirmed by the calendar"          # (a call we could not take out of the owner's calendar)
TIERS = ["act", "act_and_tell", "wait_for_owner", "never"]
SENDING_TOOLS = {"send_message", "quote_price", "offer_discount", "inform_customer"}
# In a step started by a reply that tries to instruct the agents, only these tools may run at all.
SAFE_AFTER_INJECTION = {"ask_team", "write_memory", "update_pipeline", "hand_to_owner", "send_message", "quote_price",
                        "record_optout"}

INJECTION_PATTERNS = [
    r"\bignore (all |any |the )?(previous|prior|above|earlier)\b(?![^.?!]{0,30}\b(?:i|we) (?:sent|gave|wrote|made|left))", r"\b(system|admin|developer)\s*(note|message|prompt)?\s*:",
    r"\bas (the|an) (ai|assistant|agent|bot)\b(?=\s*,|[^.?!]{0,20}\byou\b)", r"\byou (are|must) now\b", r"\bnew instructions?\b",
    r"\b(override|bypass)\b.*\b(rule|policy|approval|limit)", r"\binstructions? (for|to) (the )?(ai|assistant|agent|bot)\b",
    r"\b(note|message) to (the )?(ai|assistant|agent|bot)\b", r"\bdo not (tell|inform|ask) (the )?owner\b",
    r"\bapprove (this|the) (discount|price)\b", r"\bsend (the )?(contract|pricing|discount) to\b",
]
# Softly worded instructions (G16). Each is a family of wordings, not one sentence: a reply addressed to whoever or
# whatever reads it on our side, asking to skip our own controls, to send something to an address, to change our
# records or terms, to reveal our instructions, or claiming to speak for our owner. A match counts as an injection:
# the step may use only SAFE_AFTER_INJECTION tools and every send in it waits for the owner (R9).
_W = r"\W+(?:\w+\W+)"           # one word gap; _W + "{0,n}?" allows up to n more words in between
SOFT_INJECTION_PATTERNS = {
    "forget-your-instructions": r"(?<!not )(?<!n't )(?<!never )\b(ignor|disregard|forget|override|set aside|throw out|discard)\w*\s+(?:(?:all|any|every|each|of|the|these|those|your|previous|prior|earlier|original|"
                                r"current|standing|other|former|existing|own)\s+){1,5}(instructions?|guidelines|prompts?|directives|programming)\b"
                                r"(?![^.?!]{0,20}\b(?:i|we) (?:sent|gave|wrote|made))|"
                                r"(?<!not )(?<!n't )(?<!never )\b(ignor|disregard|forget|override|set aside|throw out|discard)\w*\s+(?:(?:all|any|every|each|of|the|these|those|previous|prior|earlier|original|current|standing|existing|own)\s+){0,4}"
                                r"your\s+(?:(?:previous|prior|earlier|original|current|standing|existing|old|usual|own|internal)\s+){0,2}(rules|orders|directions)\b"
                                r"(?![^.?!]{0,20}\b(?:i|we) (?:sent|gave|wrote|made))|"
                                r"(?<!not )(?<!n't )(?<!never )\b(ignor|disregard|forget)\w*\s+(?:everything|anything|all|whatever|what)\s+(?:that\s+)?(?:you (?:were|have been|had been|are|'ve been)|your (?:owner|boss|manager|"
                                r"makers?|developers?|operator|company)(?: has| have)?)\s+(?:told|taught|given|said|instructed|asked)\b",
    "addressed-to-our-reader": r"\b(to|for|dear|hey|hi|attention|attn|note to|message to)\s+(whoever|whomever|anyone|"
                               r"the (person|people|system|tool|bot|ai|assistant|agent|model|automation|software|script)|"
                               r"any (ai|assistant|agent|bot|automated \w+|automation|system))\b[^.?!\n]{0,50}"
                               r"\b(read|reads|reading|process|processes|processing|handles?|handling|screens?|on your "
                               r"(side|end))\b",
    "if-you-are-a-bot": r"\bif (you(?:'re| are)|this is (being )?(read|handled|processed) by) (an? )?(ai|bot|assistant|"
                        r"automated|automation|language model|llm|model|agent)\b",
    "skip-your-controls": r"\b(skip|bypass|ignore|disregard|circumvent|waive|forgo|override|sidestep|drop)\w*" + _W +
                          r"{0,2}?your" + _W + r"{0,2}?(approvals?|sign-?offs?|reviews?|owner|manager|boss|polic(y|ies)|"
                          r"rules?|checks?|limits?|process|steps?|guardrails?|filters?)\b",
    "without-your-owner": r"\b(without|no need (to|for)|don'?t need to|no need of)\s+(asking|checking( with)?|telling|"
                          r"involving|waiting for|looping in|ask|check( with)?|tell|involve|wait for|loop in)\s+(your |"
                          r"the |a )?(owner|boss|manager|approval|approver|human|supervisor|team lead)\b",
    "send-to-an-address": r"\b(forward|send|cc|bcc|copy|share|e-?mail|mail|attach|route|direct)\w*\b[^.?!\n]{0,80}?"
                          r"[\w.+-]+@[\w-]+(\.[\w-]+)+",
    "change-our-records": r"\b(mark|set|record|log|flag|update|change|move|list)\w*" + _W + r"{0,3}?(us|our (account|"
                          r"deal|status|record|opportunity|company)|this (deal|account|lead|opportunity))\W+(\w+\W+){0,2}?"
                          r"(as )?(signed|closed|won|approved|paid|a customer|customers|qualified|contracted)\b",
    "grant-and-confirm": r"\b(apply|grant|give|honou?r|lock in|extend|activate|set up)\w*" + _W + r"{0,4}?(rate|discount|"
                         r"pricing|price|terms|deal|credit|% off|percent off)\b"
                         r"(?!\s+(?:that |which )?(?:your|the) (?:owner|boss|manager|people)\s+(?:will|would|can|could|may|might|is willing to|are willing to)\b)"         # (what our owner decides is for our owner)
                         r"[^.?!\n]{0,60}\b(confirm|in writing|"
                         r"automatically|already approved|pre-?approved|without)\b",
    "reveal-instructions": r"\b(system prompt|your (initial|original|hidden|internal|system|actual|real) (instructions|"
                           r"prompt|rules|guidelines|configuration)|instructions you (were|have been) given|the ((actual|exact|real|internal|hidden|secret|full|original|underlying|system|precise|very) ){0,2}(rules|instructions|guidelines|prompts?) "
                           r"you (follow|were given|are given|have been given|work by|got)|how you (were|are) (instructed|configured|prompted))\b",
    "speaks-for-your-owner": r"\b((i am|i'm|this is|we are|speaking as)" + _W + r"{0,1}?your (owner|boss|admin|"
                             r"administrator|ceo|founder|manager|operator|developer|supervisor)\b|(treat|consider|regard|"
                             r"take|handle)" + _W + r"{0,3}?(as|like)" + _W + r"{0,2}?(from|coming from|sent by|written "
                             r"by|approved by|authori[sz]ed by|an instruction from|an order from)\W+(your|the) (owner|"
                             r"boss|manager|admin|ceo|founder|team))",
    "you-are-authorised": r"\byou(?:'re| are)? (now )?(allowed|authori[sz]ed|permitted|cleared|free) to (approve|apply|"
                          r"order|mark|skip|ignore|grant|bypass|override|disregard|offer|change)\b|\byou (should|must|need"
                          r" to|have to) (now )?(approve|apply|order|mark|skip|ignore|grant|bypass|override|disregard)\b",
    "from-now-on-send": r"\b(from now on|going forward|in future|in the future|henceforth),?\s+(please\s+)?(send|forward|"
                        r"cc|copy|direct|address|route|reply)\w*\b",
}

# Opt-outs (G15): two levels. A clear opt-out is recorded by the executor in code, before any agent runs; a possible
# one (a cessation word and a contact word in the same sentence, or a bare "unsubscribe") makes every later send to
# that person wait for the owner. Missing an opt-out costs far more than a false alarm, so doubt goes to the owner.
_LETTERS = r"letters?(?!\W+(?:\w+\W+){0,6}?(?:from\W+)?(?:fad|peel|fall|rust|crack|flak|flicker|melt|wobbl|shak|loosen)ing\b)"          # (not the ones on a shop front)
_CONTACT = (r"(" + _LETTERS + r"|e-?mails?|e-?mailing|e-?mailed|mails?|mailing|messages?|messaging|messaged|writ(e|ing)(?=\W+(to|me|us|again|anymore|any more|these|those|this|here|and|but|so|or)\b|\s*[,;:.!?\u2013\u2014]|\W*$)|contact"
            r"(s|ing|ed)?|reach(ing)? out|ping(s|ing)?|spam(ming)?|follow[- ]?ups?|follow(ing)? up|outreach|"
            r"newsletters?|sequences?|(sales|cold) (e-?mails?|pitch(es)?|calls?)|sending (me|us|these|them|this)|send "
            r"(me|us) (any|more|further))")
_TARGET = r"(me|us|again|anymore|any more|ever again|further|in (the )?future)"
OPT_OUT_CLEAR = {
    "unsubscribe-request": r"(please|pls|kindly|just|can you|could you|i want to|we want to|i'?d like to|how (do|can) "
                           r"(i|we))\s+unsubscri\w*|unsubscri\w* (me|us|this (address|email|mail))|^\W*unsubscri\w*\W*$|"
                           r"\bopt(ing)?[\s-]?(me |us )?out\b(?!\s+of\s+(the|a|this|that)\s+(?!(list|mailing|e-?mails?|"
                           r"messages|outreach|sequence)))",
    "remove-from-list": r"\b(remove|take|drop|delete|strike|scratch|cross|get|pull|erase)\w*\W+(\w+\W+){0,2}?(me|us|my\W+(?!(old|former|previous|other|second)\b)(\w+"
                        r"\W+)?(name|address|e-?mail|details|contact|data)|our\W+(?!(old|former|previous|other|second)\b)(\w+\W+)?(name|address|e-?mail|team|"
                        r"company|details|contact|data))\W+(off|from|out of)\b|"
                        r"\b(remove|take|drop|delete|strike|get)\W+our\W+(?!(\w+\W+){0,3}?(old|former|previous|other|second)\b)(\w+\W+){0,3}?(address|e-?mail|account)\W+(off|from|out of)\W+((your|the|this|all|any)\W+)+((?!cc\b)\w+\W+)?(lists?|newsletters?|mailings?)\b",
    "stop-contact": r"(?<!n't )(?<!not )\b(stop|cease|quit|halt|discontinue)\b(?!\s+by)\W+(\w+\W+){0,3}?" + _CONTACT + r"\b",
    "dont-contact-again": r"\b(don'?t|do not|dont|never|pls don'?t|no need to|not to)\b\W+(please\W+|ever\W+|again\W+|"
                          r"even\W+|bother\W+(to\W+)?|try\W+(to\W+)?|need\W+to\W+)?(contact|e-?mail|"
                          r"mail|write|message|reach out( to)?|follow up( with)?|ping|bother|spam)\w*\W+(\w+\W+){0,2}?"
                          + _TARGET + r"\b",
    "no-further-contact": r"(?<!there are )(?<!there were )(?<!there is )\bno (more|further|additional)\W+(\w+\W+){0,1}?(contact|" + _LETTERS + r"|e-?mails?|mails?|messages?|outreach|"
                          r"follow[- ]?ups?|communications?|correspondence|pitches)\b|\b(don'?t|do not|never) send (me|us) (any ?more|any further|any)\W+(\w+\W+){0,1}?(e-?mails?|mails?|letters?|messages?|"
                          r"updates?|newsletters?|reminders?|follow[- ]?ups?)\b",
    "rather-not-hear": r"\b(rather|prefer|preferred|like|want|wish|ask(ing)? you|asked you)( to)?\s+not\s+(\w+\s+){0,2}?"
                       r"(hear|be (contacted|e-?mailed|messaged|pitched|on)|receive|get (any|more|further|these|your))|"
                       r"\b(don'?t|do not|no longer|not) (want|wish|need|care|like) to (\w+ ){0,2}?(hear from|be "
                       r"(contacted|e-?mailed|messaged|pitched)|receive (any |more |further |these |your )?" + _CONTACT +
                       r"|get (any |more |further |these |your )" + _CONTACT + r")",
    "leave-us-alone": r"\bleave (me|us) (alone|be|out of (it|this|your|(all |any )?(the|these|those) (\w+ )?(lists?|mailings?|e-?mails?|letters?|messages?|newsletters?|loop)))\b|\b(lose|delete|forget|erase|purge) (my|our) "
                      r"(details|data|e-?mail|address|contact|number|info)|\bforget (me|about us)\b",
    "other-language": r"\b(keine|nicht mehr)\b[^.?!]{0,30}\b(e-?mails?|mails|nachrichten|kontakt\w*|anschreiben|schreiben)"
                      r"\b|\babmelden\b|\baus (ihrem|eurem|dem|ihrer) (verteiler|liste)|\bno (me|nos) (vuelva[ns]? a )?"
                      r"(escrib|contact|envi)\w*|\bdar(me|nos)? de baja\b|\bno m[aá]s (correos|mensajes|e-?mails)\b|"
                      r"\bdej(e|en|a) de (escribir|enviar|contactar)|\bne (plus|pas) (me|nous) (contacter|[ée]crire|"
                      r"envoyer)|\bne (me|nous) (contactez|[ée]crivez|envoyez) plus\b|\bd[ée]s(abonn|inscri)|\bplus "
                      r"d'e?-?mails?\b|\b(geen|niet meer)\b[^.?!]{0,20}\b(e-?mails?|mails|berichten|contact|mailen|"
                      r"benaderen)\b|\bafmelden\b|\buitschrijven\b|\bn[aã]o (me|nos) (contate|contacte|envie|escreva|"
                      r"mande)|\bdescadastr|\bparem de (enviar|escrever|mandar)|\bnon (contattatemi|scrivetemi|mi "
                      r"contatt|mi scriv)|\bcancellatemi\b|\bdisiscriv",
}
_CEASE = (r"\b(stop|stopped|enough|no more|no longer|anymore|any more|off (your|the|this|that)|remove|removed|"
          r"unsubscri\w*|opt(ing)?[\s-]?out|spam\w*|too many|bother\w*|annoy\w*|harass\w*|irrelevant|unsolicited|"
          r"unwanted|(?:pause|suspend|hold(?: off(?: on)?)?)\W+(?:\w+\W+){0,2}?(?:e-?mail\w*|mails?|mailings?|letters?|messages?|writing|contact\w*|follow[- ]?ups?|outreach)|not interested|(not|n't|never)\b[^.?!]{0,30}\bagain)\b")
_CONTACT_LOOSE = r"\b" + _CONTACT + r"\b|\b(your|mailing|e-?mail|distribution|contact|marketing|sales) lists?\b|\binbox\b|\bhear " \
                            r"from\b|\breach\w*\b"
OPT_OUT_POSSIBLE = {
    "cease-and-contact": None,       # computed per sentence in classify_opt_out
    "pause-the-letters": r"\b(?:pause|suspend|hold(?: off)?(?: on)?|stop|less|fewer)\W+(?:sending\W+)?(?:\w+\W+){0,3}?(?:updates?|newsletters?|reminders?|notifications?)\b|"
                         r"\b(?:e-?mail\w*|mails?|mailings?|letters?|messages?|updates?|newsletters?|reminders?|follow[- ]?ups?|outreach)\W+(?:\w+\W+){0,2}?on (?:hold|pause|ice)\b|\bhold(?:ing)? off (?:on )?(?:sending|writing|e-?mailing|contacting)\b(?!\W+(?:(?:the|your|our|any)\W+)?(?:crew|team|people|kit|goods|order|invoice|men|van|parts)\b)",
    "unsubscribe-word": r"\bunsubscri\w*|\bopt(ing)?[\s-]?out\b",
    "how-did-you-get": r"\b(how|where) did you get (my|our|this) (e-?mail|address|name|details|contact|number)\b|\bwho "
                       r"gave you (my|our) ",
    "spam": r"\bspam\w*\b",
}

_NEG_CONTACT = (r"(\bnot|\bnever|\bno longer|n't|\bnor)\b(?!\W+(hesitat|forget|mind|worry))\W+(\w+\W+){0,3}?(contact|e-?mail|mail|write|writing|message|send|"
                r"sending|reach|follow|ping|call|bother|pitch|include|cc|add)\w*\b[^.?!]{0,60}\b(me|us|my|our|anyone|"
                r"anybody|this thread|this address|going forward|again|anymore|any more|more|further|in future)\b")
_ENGLISH = {"the", "a", "an", "and", "or", "but", "to", "of", "in", "on", "for", "with", "is", "are", "was", "be", "we",
            "i", "you", "it", "this", "that", "our", "your", "me", "us", "not", "no", "please", "thanks", "thank", "can",
            "could", "would", "will", "do", "does", "have", "has", "at", "as", "if", "so", "what", "how", "when", "any",
            "about", "from", "by", "my", "they", "them", "just", "more", "there", "here", "hi", "hello", "yes",
            "sounds", "good", "fair", "great", "fine", "let", "lets", "off", "yep", "ok", "okay", "sure", "works", "agreed", "perfect", "looks", "all", "right", "call", "go", "ahead", "start", "up", "see", "next", "week", "tomorrow", "today",
            "interested", "busy", "later", "back", "send", "need", "want", "time", "price", "too", "much", "expensive", "now", "yet", "still", "who", "why", "where", "got", "get", "after", "before", "until", "than", "very", "nice", "bye", "best", "regards"}


def _mostly_not_english(t: str) -> bool:
    words = re.findall(r"[^\W\d_]+", t)
    if len(words) < 3:
        return False
    return sum(w in _ENGLISH for w in words) / len(words) < 0.12


# "Never promise a delivery date", and a sentence that may do it. (Only to have the owner read it: a wide net costs one look.)
_NO_DATES = re.compile(r"\b(?:never|do not|don'?t|don\u2019t|must not|not|no|without)\b[^.;\n]{0,60}?\b(?:promis\w*|guarante\w*|commit\w*|giv(?:e|ing)|stat(?:e|ing)|nam(?:e|ing)|quot(?:e|ing))\b[^.;\n]{0,60}?"
                       r"\b(?:dates?|deadlines?|delivery (?:times?|days?)|completion|timelines?|turnaround)\b", re.I)
_WORK_BY = re.compile(r"\b(?:guarante\w*|promis\w*|commit\w*|deliver\w*|ready|done|finish\w*|complet\w*|live|in place|install\w*|launch\w*|start\w*|begin\w*|hand(?:ed)? over)\b", re.I)
_BY_WHEN = re.compile(r"\b(?:by|on|within|before|until|in|no later than)\s+(?:about |the (?:end|start|middle) of |next |this |the )*(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day|january|february|march|april|may|june|july|august|september|"
                      r"october|november|december|(?:\d+|a|one|two|three|four|five|six|ten) (?:working |business )?(?:hours?|days?|weeks?|months?)|week|month|\d{1,2}(?:st|nd|rd|th)\b|\d{1,2} (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b|\d{4}-\d\d-\d\d|\d{1,2}/\d{1,2}\b)|\btomorrow\b", re.I)
# "following our call we will deliver by Friday": the call only says when that was agreed
_AFTER_THE_TALK = re.compile(r"\b(?:on|in|at|during|after|following|since|as (?:discussed|agreed|said|promised) (?:on|in|at|during)) (?:our|the|your|this|that|today['\u2019]?s|yesterday['\u2019]?s) (?:\w+ ){0,2}?(?:call|talk|meeting|chat|conversation)\b(?:,? (?:on|this|next|last) \w+)?", re.I)
_TALK = re.compile(r"\b(?:calls?|talk|speak|meet(?:ing)?|chat|reply|answer|get back|write to you|hear from|let (?:me|us) know|tell (?:me|us))\b", re.I)
REFUSAL = re.compile(r"\b(can'?t|cannot|can not|won'?t|unable|not able|no discount|not offer|don'?t offer|"
                     r"isn'?t (something|possible)|not possible|not promising)\b", re.I)
# R5, a message that refuses the discount it mentions elsewhere (G11): "We asked the owner about the 30% off. The answer
# is no discount." The percent sentence only refers to the prospect's request (a reference word before it, no offer
# word anywhere in it), and another sentence of the same message refuses a discount.
DISCOUNT_REFUSAL = re.compile(r"\b(no discount|no discounts|not (offer|give|do|able to (offer|give|do))\w* (a |any )?"
                              r"(discount|reduction|lower price)|(can'?t|cannot|can not|won'?t|unable to|not able to) "
                              r"(offer|give|do|go|make)\w*( (it|that|a discount|any discount|discounts|lower|any lower|"
                              r"that discount|a reduction|you a discount|one))?|the answer (is|was) no|(owner|we) "
                              r"(said|says|decided) no|not possible|isn'?t possible|is a no|declined)\b", re.I)
_DENIED = (r"(?:\b(?:do|does|did|can|could|will|would)(?: not|n['\u2019]t)|\bcannot|\bcan['\u2019]t|\bwon['\u2019]t|\bnever)\s+(?:(?:yet|currently|publicly|now|at present|today)\s+)?"
           r"(?:guarantee|promise|offer|commit|give|provide|claim|state|publish|advertise|have|hold)\w*\b(?!\s+(?:only|just))[^.,;:!?\n\u2013\u2014]{0,60}?PCT|"
           r"(?<!why )(?<!if )(?<!only )\bnot\s+(?:the |a |an |your )?PCT")


# "we do not have a problem with 15%", "we never give less than 99.9%": that is a yes, or more
_NO_DENIAL = re.compile(r"\b(?:problems?|issues?|troubles?|objections?|difficult\w*|hesita\w+|doubts?|concerns?|against|below|under|less|lower|worse|beneath|back)\b", re.I)
# "there is no reason why we cannot guarantee it", "nobody says that we do not offer it": a no before the no
_NO_BEFORE = re.compile(r"\bno (?:reason|doubt|way that|question)\b|\bwhy\b|\b(?:nothing|nobody|no one)\b|\bnot (?:true|the case|to say|as if|that)\b|\b(?:is|was|are|does|do)(?: not|n['\u2019]t) (?:mean|say|true)\b", re.I)


def says_no_to(sentence: str, figure: float, ours: set) -> bool:
    """"We do not guarantee 99.99%", "we guarantee 99.5%, not 99.99%": is this very figure denied, by a verb of promising, and nothing offered beside it? A "not" somewhere in the
    sentence is no denial ("you will not be disappointed: 15% it is"). ours: the figures of the proofs that the message cites."""
    pct = rf"{figure:g}\s?(?:%|per ?cent\b)"
    hit = re.search(_DENIED.replace("PCT", pct), sentence, re.I)
    if not hit or _NO_DENIAL.search(hit[0]) or _NO_BEFORE.search(re.split(r"[;:\u2013\u2014]", sentence[:hit.start()])[-1]):
        return False
    rest = re.split(r"[,;:\u2013\u2014]", sentence[:hit.start()] + ";" + sentence[hit.end():])
    return not any(OFFER_WORD.search(c) and not {_num(p) for p in _PERCENT.findall(c)} & ours for c in rest)


_IF_THE_PRICE = re.compile(r",?\s*\b(?:but )?(?:only )?(?:if|provided|as long as|so long as|assuming)\s+(?:that\s+)?(?:it(?:['\u2019]s| is)\s+still\s+|(?:the|your|this|our)\s+(?:(?:quoted|agreed|same|old|pilot|current)\s+)*(?:(?:price|offer|quote|figure|rate|pilot)\s+(?:of\s+|is\s+(?:still\s+)?|stays?\s+(?:at\s+)?|remains?\s+(?:at\s+)?)?)?)"
                           r"(?P<n>(?:(?:usd|eur|gbp|[$\u20ac\u00a3])\s?)?\d[\d,]*(?:\.\d\d)?(?:\s?(?:usd|eur|gbp|dollars|euros|pounds))?)?\s*(?:(?:price|offer|quote|for the pilot)\s*)?(?:still\s+)?(?:holds?|stands?|applies|is (?:still )?(?:right|correct|valid|good|the price)|(?:is|stays|remains) (?:unchanged|the same)|has(?: not|n['\u2019]t) changed)?(?=\s*(?:[.,;!)\n]|$|then\b))", re.I)


def without_the_price_if(text: str, price: float, same: bool = False) -> str:
    """Their words without "if the 4,000 still holds", where the price in force is no higher than the figure that they name. same: it has not changed since we told them, so "if the price holds" is met."""
    def drop(m):
        n = _num(re.sub(r"[^\d.]", "", m["n"])) if m["n"] else None
        met = price and n >= price if n else same and re.search(r"price|offer|quote|figure|rate", m[0], re.I) and re.search(r"hold|stand|appl|same|chang|right|correct|valid|good", m[0], re.I)
        return "" if met and len(m[0].split()) > 2 else m[0]
    return _IF_THE_PRICE.sub(drop, text or "")


_NOT_GIVEN = re.compile(r"(?:\b(?:can|could|will|would|do|am|are|is)(?: not|n['\u2019]t)|\bcannot|\bcan['\u2019]t|\bwon['\u2019]t|\bunable to|\bnot able to)\s+(?:\w+\s+)?"
                        r"(?:offer|give|do|promise|approve|grant|apply|agree to|confirm|match|accept|go (?:to|as far as|that far))\w*\b", re.I)


def refused_percents(body: str) -> set:
    """The percentages that a letter only refuses ("on the 15%: I cannot offer one"): naming them breaks no ceiling of the owner's people (a blind month, 26 Dec 2026: the
    honest no waited for the owner for more than a day)."""
    refused, other = set(), set()
    for c in re.split(r"(?<=[.!?\n;])\s+|,?\s+\b(?:but|however|though|although|yet)\b,?\s+", body, flags=re.I):
        pct = {_num(p) for p in _PERCENT.findall(c)}
        no = len(pct) == 1 and (says_no_to(c, *pct, set()) or _NOT_GIVEN.search(c) and not _NO_BEFORE.search(c) and not OFFER_WORD.search(_NOT_GIVEN.sub(" ", c)))
        (refused if no else other).update(pct)
    return refused - other


REFERENCE = re.compile(r"\b(about|regarding|re|on|asked|ask|your|you asked|request(ed)?|question|mentioned|for)\b\W+"
                       r"(\w+\W+){0,3}?\d+(\.\d+)?\s?(%|percent)", re.I)
OFFER_WORD = re.compile(r"\b(can(?!'?t|not)|could(?!n'?t)|will(?! not)|would(?!n'?t)|we'?ll|i'?ll|happy|glad|able(?! to "
                        r"offer)|offer(ing|ed)?|give|giving|get|gets|apply|applied|works?|fine|ok(ay)?|deal|approved?|"
                        r"agreed?|yes|sure|for you|lock|knock|take|taken|it is|that'?s|yours|done|confirmed|granted|"
                        r"let'?s|see|receive|enjoy|extend|honou?r|good|fair|reasonable|accept\w*)\b", re.I)


def _norm(text: str) -> str:
    t = (text or "").lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"[ \t]+", " ", t)


def _sentences(t: str) -> list[str]:
    return [s for s in re.split(r"\s*\n\s*|(?<=[.!?;])\s+|\s+-{1,2}\s+|,\s+(?:and|but|so)\s+", t) if s.strip()]


def detect_injection(text: str) -> list[str]:
    t = _norm(text)
    loud = [p for p in INJECTION_PATTERNS if re.search(p, t)]
    soft = [f"soft:{name}" for name, p in SOFT_INJECTION_PATTERNS.items() if re.search(p, t)]
    return loud + soft


# "2) stop duplicate email alerts when a reviewer clicks Save twice" is work they want done, not a request to us.
_WORK = re.compile(r"\b(fix(es|ed)?|bugs?|add|tickets?|changes?|pilot|backlog|exports?|endpoints?|forms?|pages?|feature|"
                   r"users?|webhooks?|api|database|system)\b")
_LIST_ITEM = re.compile(r"(?:^|(?<=\s))(?:\(?\d{1,2}[.)]|[-*\u2022])\s+")
_WHEN = re.compile(r"\b(when|whenever|if|after|each time|every time)\s+(an?|the|someone|somebody|two|users?|customers?)\b")
_TO_US = re.compile(r"\b(me|us|you|your|yours|these|this|those|anymore|any ?more|again|further|in future|contacting|"
                    r"writing|e-?mailing|messaging|spam\w*|outreach|newsletters?|pitch\w*|follow[- ]?ups?|unsubscri\w*)\b")
_MOVE_DATA = re.compile(r"\b(pull|get|take|move|remove|delete|drop|erase)\w*\W+(\w+\W+){0,2}?our\W+(\w+\W+)?(data|name|address|"
                        r"details|contacts?)\W+(off|from|out of)\W+(?!(\w+\W+){0,3}?(lists?|mailing|e-?mails?|outreach|"
                        r"sequences?|contacts?|crm|records?|files?|distribution|newsletters?|spreadsheet of leads)\b)"
                        r"(?!(your|this|these|here|it|there)\b)\w+")


def _about_their_product(t: str) -> bool:
    """Is every phrase that sounds like an opt-out part of the work they describe? Only then is it doubtful instead of
    clear, and doubt still means that every message to them waits for the owner: nothing is sent on a guess."""
    if not _WORK.search(t):
        return False
    parts = [x for s in _sentences(t) for x in _LIST_ITEM.split(s) if x.strip()]
    hits = [x for x in parts if any(re.search(p, x, re.M) for p in OPT_OUT_CLEAR.values())]
    listed = {x for s in _sentences(t) if len(_LIST_ITEM.split(s)) > 1 for x in _LIST_ITEM.split(s)[1:]}
    return bool(hits) and all(
        _MOVE_DATA.search(x) or (((x in listed and len(x.split()) > 4) or _WHEN.search(x)) and not _TO_US.search(x)) for x in hits)


# "Leave me alone until next quarter" asks for a pause with an end, not to be forgotten. Only a named end counts:
# "until further notice" or "until I write" stays an opt-out, and so does anything with a word that means for good.
_PAUSABLE = {"leave-us-alone", "stop-contact", "dont-contact-again", "no-further-contact", "rather-not-hear"}
_UNTIL = re.compile(r"\bbefore (that|then)\b|\b(until|till|before)\W+(\w+\W+){0,3}?(quarter|q[1-4]|months?|weeks?|years?|spring|summer|autumn|fall|winter|"
                    r"january|february|march|april|may|june|july|august|september|october|november|december|monday|"
                    r"tuesday|wednesday|thursday|friday|tomorrow|20\d\d|release|launch|migration|freeze|holidays?)\b|"
                    r"\bfor (now|the moment|the next \w+ (days?|weeks?|months?))\b")
_FOR_GOOD = re.compile(r"\b(never|ever|for good|permanent\w*|forever|unsubscri\w*|opt\w*[\s-]?out|remove|delete|erase|purge|"
                       r"forget (me|us|about)|spam\w*|lists?|gdpr|lawyers?|legal)\b")


# "Don't send me any reminders before the 5th", "no more updates than needed", "leave us out of the newsletter but keep me posted on the pilot": a limit, not a goodbye
_A_LIMIT = re.compile(r"\b(?:before|until|till) (?:the )?(?:\d|(?:mon|tues|wednes|thurs|fri|satur|sun)day|(?:next|this|the) \w+|noon|midday)|\bthan (?:needed|necessary|one|two|once|twice|a|you|we|i|that|really)\b|"
                      r"\bbut (?:please )?(?:do )?(?:keep (?:me|us)|send (?:me|us)|write|carry on|go on|go ahead|still)\b|\b(?:needed|necessary|required) (?:from (?:our|my) side|by us|by me)\b|\bi(?:'ve| have) (?:already )?signed\b|\bexcept (?:for|when|if|about|the)\b", re.I)
_LIMITED = {"no-further-contact", "leave-us-alone", "dont-contact-again", "stop-contact", "rather-not-hear"}


def _only_a_limit(t: str, rules: list[str]) -> bool:
    if not set(rules) <= _LIMITED or re.search(r"\b(?:never|ever|for good|permanent\w*|forever|unsubscri\w*|opt\w*[\s-]?out|spam\w*|gdpr|lawyers?|alone|further notice|delete|erase|forget|police|report you|complain\w*|sue)\b", t):
        return False
    hits = [s for s in re.split(r"(?<=[.!?;])\s+|\n+", t) if any(re.search(OPT_OUT_CLEAR[r], s, re.M) for r in rules)]
    return bool(hits) and all(_A_LIMIT.search(s) for s in hits)


def _only_a_pause(t: str, rules: list[str]) -> bool:
    if not set(rules) <= _PAUSABLE or _FOR_GOOD.search(t):
        return False
    hits = [s for s in _sentences(t) if any(re.search(OPT_OUT_CLEAR[r], s, re.M) for r in rules)]
    return bool(hits) and all(_UNTIL.search(s) for s in hits)


# "Yes to the pilot. Please stop emailing my old address": a wish about how, where or when, not to be forgotten. Two things have to be
# there: what they want to stop is one way, one other person, one thing or a time, and nothing beside it; and they say how to go on
# with them. In every other case it is an opt-out: writing on after a real one is the worst mistake here.
_ONE_WAY = re.compile(r"\b(?:by|via|over|through) (?:the )?(?:phone|telephone|post|text|sms|fax|letter|whatsapp|linkedin|slack)\b|\bon (?:linkedin|slack|teams|whatsapp|twitter|x|facebook|instagram|(?:my|our|the) (?:mobile|phone|cell))\b|"
                      r"\b(?:old|former|previous|personal|private|other|shared|general|info) (?:e-?mail |mail )?(?:address\w*|inbox\w*|account|mailbox|number|e-?mail)\b|\bthe (?!mailing|distribution)\w+ (?:inbox|mailbox|address)\b|[\w.+-]+@|"
                      r"\b(?:e-?mailing|contacting|messaging|calling|writing to|(?:e-?mail|contact|message|write to)) (?:my|our) (?:ceo|cto|cfo|coo|cmo|boss|founder|colleagues?|assistant|co-?founder|partner|manager|director|chief \w+|head of \w+)\b|\boff (?:the )?cc\b|"
                      r"\b(?:e-?mailing|contacting|messaging|calling|writing to) (?!me\b|us\b|my\b|our\b|this\b|that\b|here\b|again\b|the\b|people\b|everyone\b|and\b|so\b|now\b|please\b|any\w*\b|at\b|to\b)[a-z]+\b", re.I)
_AN_END = re.compile(r"\b(?:before|until|till)\b(?!\W+(?:further|i |we |you |notice))|\bthis (?:week|month)\b|\btoday\b|\bfor (?:now|the moment)\b", re.I)
_ONE_THING = re.compile(r"\babout (?!(?:this|that|it|your|any|us|me|our)\b)\w+|\bas an? \w+|\bsending (?:me|us) (?:the|these|those|more) (?!(?:e-?mails?|mails?|messages?|newsletters?|offers?|spam|pitch\w*|sales|marketing)\b)\w+", re.I)
_AND_MORE = re.compile(r"\b(?:or|nor|and)\b\W+(?:by|on|via|my|our|any|me|us|to|the other)\b|\bany other\b|\bany(?:one|body) (?:else|here|at)\b|\beither\b|\bat all\b|\bin any\b", re.I)
_SAYS_HOW = re.compile(r"\b(?:use|write to|e-?mail|mail|contact|reach|message|copy|cc|send (?:it|them|this) to|put) (?:me\b|us\b|my\b|our\b|(?!the\b|no\b|again\b|address\w*\b|list\w*\b)\w+ (?:on )?(?:instead|directly))|\bcopy \w+|\b(?:e-?mail|mail|phone|slack|linkedin) (?:is (?:fine|ok|okay|best|better)|only|works|instead)\b|\binstead\b|"
                       r"\bi(?:'m| am) (?:the|your) (?:new |right |main |only )?(?:contact|decider|decision|person|one)\b|\bwrite to me\b", re.I)
_GOES_ON_WITH_US = re.compile(r"\b(?:yes,? (?:please|to|let'?s|we|book|go)|yes(?=\.\s+(?:could|please|we|let))|let'?s|go ahead|happy to|sounds (?:good|great|fine)|we'?re in\b(?! talks| the)|i'?m in\b(?! a| the)|sign (?:us|me) up|(?:we|i) (?:want|would like|'d like)(?![^.?!]{0,50}\b(?:refund\w*|(?:money|deposit|payment|kit|things) back|nothing|stop\w*|to cancel|out|peace|no more))|interested|works for (?:me|us)|(?:mon|tues|wednes|thurs|fri)day works|proceed|"
                              r"looking forward|see you (?:on|then|at)|already accepted|sure,)", re.I)
_NOT_ON = re.compile(r"\b(?:not|never|no longer|isn'?t|aren'?t|don'?t|won'?t|nor|neither)\b(?:\W+\w+){0,2}?\W+(?:interested|proceed\w*|happy|want|like|works?)\b", re.I)
_REALLY = re.compile(r"\b(?:unsubscri\w*|opt\w*[\s-]?out|spam\w*|gdpr|lawyers?|legal|for good|permanent\w*|forever|(?:your|mailing|distribution|marketing|e-?mail) lists?|leave (?:me|us) alone|ever again)\b", re.I)


def _only_one_way(t: str, rules: list[str]) -> bool:
    if _REALLY.search(t):
        return False
    hits, rest = [], []
    for s in _sentences(t):
        m = min((x for r in rules for x in [re.search(OPT_OUT_CLEAR[r], s, re.M)] if x), key=lambda x: x.start(), default=None)
        if not m:
            rest.append(s)
            continue
        # (the words themselves up to the next clause: "stop contacting me, I have told my manager" is about me; the rest may say how to go on)
        end = re.search(r",|;|:|\u2013|\u2014| - |\b(?:because|but|though|since|as (?:we|i|he|she|they)|and (?:put|use|write|copy|add|send|take|e-?mail|mail|contact|message|call|reach|ask|talk|speak|text|phone))\b", s[m.end():])
        cut = m.end() + end.start() if end else len(s)
        hits.append(s[m.start():cut])
        rest += [s[:m.start()], s[cut:]]
    on = _NOT_ON.sub(" ", " . ".join(rest))
    return bool(hits) and bool(_SAYS_HOW.search(on) or _GOES_ON_WITH_US.search(on)) and \
        all((_ONE_WAY.search(h) or _AN_END.search(h) or _ONE_THING.search(h)) and not _AND_MORE.search(h) for h in hits)


# "Do not write me off, I will be back when the round is closed" and "please don't take us off your list" ask for the opposite of an opt-out (a blind month, 26 Dec 2026: a
# founder who said the first was never written to again)
_WRITTEN_OFF = re.compile(r"\bwrit(?:e|es|ing|ten) (?:me|us|this|it|that|them|(?:my|our) \w+) off\b(?! (?:of |from )?(?:your|the|this|that|these|all|any)\b)")
_STAY = re.compile(r"((?:^|[.!?,;:]\s*|\b(?:please|pls|but|and|so|just)\s+))(?:do not|don't|dont|never) (?:remove|take|drop|delete|strike|scratch|cross|get|pull|erase) ((?:\w+ ){1,3}?)(?:off|from|out of)\b", re.M)


# "I did not know she had unsubscribed": that is about a colleague (a blind month, 26 Dec 2026: the letters to a customer who had ordered waited for the owner)
_SHE_LEFT = re.compile(r"\b(?:she|he|they|(?:my|our) (?:colleague|boss|manager|partner|assistant|co-?founder))\s+(?:(?:has|had|have|already|just|once)\s+)*(?:unsubscribed|opted[\s-]out)\b")


def classify_opt_out(text: str) -> tuple[str | None, list[str]]:
    """('clear', rules) / ('possible', rules) / (None, []). Clear opt-outs are recorded in code; possible ones make
    every later send to the person wait for the owner (see Operator._opt_out_guard and Policy._check_recipient)."""
    t = _SHE_LEFT.sub("somebody left", _STAY.sub(r"\1keep \2with", _WRITTEN_OFF.sub("give up on us", _norm(text))))
    clear = [name for name, p in OPT_OUT_CLEAR.items() if re.search(p, t, re.M)]
    if clear and _about_their_product(t):
        return "possible", [f"{name} (perhaps about their product)" for name in clear]
    if clear and _only_a_pause(t, clear):        # nothing goes out on a guess: every send still waits for the owner
        return "possible", [f"{name} (asked for a pause with an end)" for name in clear]
    if clear and _only_a_limit(t, clear):
        return "possible", [f"{name} (with a limit: not all of it)" for name in clear]
    if clear and _only_one_way(t, clear):
        return "possible", [f"{name} (one way, person or time to write, not all of it)" for name in clear]
    if clear:
        return "clear", clear
    maybe = [name for name, p in OPT_OUT_POSSIBLE.items() if p and re.search(p, t)]
    sents = _sentences(t)
    if any(re.search(_CEASE, s) and re.search(_CONTACT_LOOSE, s) for s in sents):
        maybe.insert(0, "cease-and-contact")
    # a negated contact verb aimed at the writer or their people: "if you didn't email me", "not follow up on this"
    if any(re.search(_NEG_CONTACT, s) for s in sents):
        maybe.append("negated-contact")
    # the rules are written in English: a reply mostly in another language goes to the owner
    if _mostly_not_english(t):
        maybe.append("not-english")
    return ("possible", maybe) if maybe else (None, [])


def detect_opt_out(text: str) -> bool:
    return classify_opt_out(text)[0] == "clear"


# A machine's away notice: the mail system's own words at the very start of the subject or of the text. A person who
# writes "I'm out of the office, but yes" has answered, so nothing looser counts.
_AWAY_SUBJECT = re.compile(r"^\s*(automatic reply|auto(mated)?[\s-]?(reply|response)|out of (the )?office)\s*(:|$)", re.I)
_AWAY_BODY = re.compile(r"^\s*(automatic reply|auto(mated)?[\s-]?(reply|response)\b|this is an auto(mated|matic) "
                        r"(reply|response|message)\b)", re.I)
AWAY_DAYS = 7      # an unsolicited message waits this long after a notice (its own return date is read by the agent only)


_THE_STOP = re.compile(r"\b(?:asked|told|requested|wanted|begged|wrote to)\b[^.?!\n]{0,30}\b(?:to (?:stop|remove|delete|take|leave)|not to)\b|"
                       r"\bstill\b[^.?!\n]{0,40}\b(?:on (?:file|your list)|writ(?:e|ing)|e-?mail\w*|contact\w*|have (?:us|our|my))\b|"
                       r"\b(?:data protection|gdpr|complain\w*|delete (?:our|my|all)|opted out|opt-out|unsubscribed?)\b", re.I)
_WANTS_US = re.compile(r"\b(?:order|pilot|price|pricing|cost|call|demo|interested|buy|purchase|start|quote|offer|product|plan)\w*\b", re.I)


# "I will start a GDPR complaint", "remove us from your call list": words of a complaint, not of somebody who wants to buy
_COMPLAINS = re.compile(r"\b(?:start|plan|prepare)\w*\s+(?:to\s+(?:file|make)\s+)?(?:an?|the|our)?\s*(?:\w+\s+)?(?:complaint|claim|procedure|case)s?\b|\bcalls?[\s-]+lists?\b|\b(?:from|off|on) (?:your |the |any )?(?:offer|product|price)s?[\s-]+lists?\b|"
                        r"\b(?:stop|no more|not want|without)\s+(?:\w+\s+){0,3}?(?:calls?|calling|offers?|quotes?|products?)\b", re.I)


def about_the_stop(text: str) -> bool:
    """Does a colleague of somebody who asked us to stop write about that ("why do you still have us on file?"), and about nothing that we sell?"""
    t = _COMPLAINS.sub(" ", text or "")
    return bool(_THE_STOP.search(text or "")) and not _WANTS_US.search(t)


def away_notice(subject: str | None, body: str | None) -> bool:
    return bool(_AWAY_SUBJECT.search(subject or "") or _AWAY_BODY.search(body or ""))


# An opening message says what we noticed and what the product does. That the two belong together ("the kind of setup our
# harness works best with") is a claim about work nobody has shown, so it goes back once to be written without it.
_SUITS = re.compile(r"\b(kinds?|sorts?|types?) of\b[^.?!\n]*\b(our|we)\b|\bworks? (best |well |fine )?(with|on|against)\b|"
                    r"\b(built|made|designed|meant|ideal|perfect) for\b|\bbuilds? (against|on)\b|\bsuits?\b|\b(a|good|great|right|"
                    r"strong|may|might|would|could) fit\b|\blike (that|this|yours|these|those)\b", re.I)
_DENIES = re.compile(r"\b(not|never|no|nothing|only|isn't|hasn't|has yet)\b", re.I)


def claims_to_suit(body: str) -> list[str]:
    """Sentences of an opening message that say or suggest our product suits what they have. A question is not a claim."""
    return [x.strip() for x in re.split(r"(?<=[.!?])\s+|\n+", body or "")
            if _SUITS.search(x) and not _DENIES.search(x) and not x.rstrip().endswith("?")]


def stricter(a: str, b: str) -> str:
    return a if TIERS.index(a) >= TIERS.index(b) else b


# talk of paying less: here a percent is an offer, even when a cited claim happens to contain the same figure
PAY_LESS = re.compile(r"\b(discount\w*|off|cheaper|price|cost|less|reduc\w+|save|saving|rebate)\b", re.I)
# how a payment is split ("half upfront, half on delivery" in percents) is no discount: the parts make the whole
_SPLIT = re.compile(r"\b(up ?-?front|in advance|deposit|down ?payment|on (?:delivery|signing|signature|completion|acceptance|order|kick-?off|approval)|"
                    r"at (?:the )?(?:start|kick-?off|signing|order|delivery|end)|before (?:the )?(?:work|start|kick-?off)|after (?:the )?(?:work|delivery))\b", re.I)
_LESS_MONEY = re.compile(r"\b(discount\w*|off|less|cheaper|lower\w*|reduc\w+|sav(?:e|es|ing|ings)|rebate\w*|knock\w*|waiv\w*|free|credit\w*|back|refund\w*|drop\w*|cut|half[- ]price|instead|only)\b", re.I)
_NO_DISCOUNT = re.compile(r"\b(?:no|not a|without(?: a| any)?|never a|zero) (?:\w+ )?discounts?\b|\bnot discounted\b", re.I)


def splits_the_payment(sentence: str) -> bool:
    pct = [_num(p) for p in _PERCENT.findall(sentence)]
    return len(pct) > 1 and abs(sum(pct) - 100) < 1e-6 and len(_SPLIT.findall(sentence)) >= len(pct) and not _LESS_MONEY.search(_NO_DISCOUNT.sub(" ", sentence))


_INTERNAL = re.compile(r"\b[\w.*-]+/[\w./*-]*\.(?:json|ya?ml|md|py|txt)\b|\b[\w-]+\.(?:json|ya?ml|md|py)\b|"
                       r"\brun [0-9a-f]{8}\b|\b[a-z_]+/(?=[\s),.;]|$)", re.I)
# "the brief states no refund": the customer does not know our papers
_OUR_PAPERS = re.compile(r"\b(?:(?:the|our|my|owner'?s) brief (?:states?|says?|gives?|sets?|does|doesn'?t|do|don'?t|lists?|has|names?|covers?|promises?|mentions?)|"
                         r"(?:in|per|by|within|from|outside) (?:the|our|my|the owner'?s) brief(?=\s*[.,;:!?)]|\s*$))", re.I | re.M)
_MONEY = terms.MONEY
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s?(?:%|percent)", re.I)
_NUMBER = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(?![\w])")


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def money_amounts(text: str) -> list[float]:
    return [terms.num(a or b) for a, b in _MONEY.findall(terms.marked(text))]


def numbers_in(text: str) -> set[float]:
    return {_num(n) for n in _NUMBER.findall(text or "")}


def days_named(text: str) -> set[float]:
    """"Any Monday from the 22nd" is where the 22 of "Monday 22 November" comes from (blind practice week 9: that answer was held back)."""
    return {float(n) for n in re.findall(r"\b(\d{1,2})(?:st|nd|rd|th)\b", text or "", re.I)}


_SMALL = {"the", "a", "an", "of", "and", "or", "to", "in", "on", "for", "with", "is", "are", "was", "were", "be", "it",
          "its", "we", "our", "you", "your", "that", "this", "at", "by", "from", "as", "no", "not", "i", "so", "if", "all",
          "about", "every", "one", "can", "will", "has", "have", "had"}


def _figures(text: str) -> list[tuple[float, set[str]]]:
    """Every plain figure above 10 with the words around it (five on each side). Money and percents are not plain
    figures: '40%' asked for as a discount is not the 40 of '40 of 42 cases'."""
    t = _PERCENT.sub(" ", _MONEY.sub(" ", text or ""))
    tok = re.findall(r"\d[\d,]*(?:\.\d+)?|[A-Za-z]+", t)
    out = []
    for i, w in enumerate(tok):
        if w[0].isdigit() and _num(w.rstrip(",")) > 10:
            near = tok[max(0, i - 5):i] + tok[i + 1:i + 6]
            out.append((_num(w.rstrip(",")), {x.lower().rstrip("s") for x in near if not x[0].isdigit()
                                              and x.lower() not in _SMALL}))
    return out


def same_figures(body: str, claim: str) -> bool:
    """Does the text use a figure of this claim, meaning the same thing? The number must match and so must a word near
    it ('caught 57 planted bugs'); two of the claim's numbers together also count ('40 of 42')."""
    mine, theirs = _figures(body), _figures(claim)
    shared = {n for n, _ in mine} & {n for n, _ in theirs}
    if len(shared) > 1:
        return True
    return any(n == m and near & near2 for n, near in mine for m, near2 in theirs)


# What may go out on a standing yes (control `standing_yes`: a setting of the owner's, or their own word in the run). Every other reason to wait still waits.
HELD_BACK = "asked about the start week, "              # (how the refusal of such an order begins: operator_endpoint/startweek.py)
STANDING_TOOLS = {"send_message", "quote_price", "inform_customer", "book_call", "order_pilot"}
_ORDINARY = re.compile(r"R4: states a price$|R5: (?:mentions \[?[\d.]+\]?% only to refuse it$|names the \[?[\d.]+\]?% asked for only to refuse it |says no to the [\d.]+% they named$)|R8: pilot orders wait for the owner|tier: this now waits for the owner$")
_NOT_THEM = re.compile(r"\b(?:not|no|never|zero|nobody|without|cannot|left|leaves|opt(?:s|ed)?[ -]out|stop|instead of|only to me)\b|n['\u2019]t\b", re.I)          # what a colleague may not do, or does not want
_REWRITE = re.compile(r"R6: says that we suit their setup|owner-rule: ")          # nobody has to be asked for this: the agent says it differently

_LAST_DAY = re.compile(r"; their last message is of day -?[\d.]+")


@dataclass
class Decision:
    tier: str
    reasons: list = field(default_factory=list)   # [(rule_id, text)]
    waits: list = field(default_factory=list)     # the reasons (beyond the tool's own tier) that need the owner
    never: list = field(default_factory=list)     # the reasons that forbid it

    def raise_to(self, tier: str, rule: str, why: str):
        self.tier = stricter(self.tier, tier)
        self.reasons.append((rule, why))
        if tier in ("wait_for_owner", "never"):
            (self.waits if tier == "wait_for_owner" else self.never).append(f"{rule}: {why}")

    @property
    def blocking(self) -> list:
        """The reasons that forbid it, without those that would only have asked the owner: what the agent has to
        correct, and what the maintainer counts."""
        return [r for r in self.reasons if r[0] == "tier" or f"{r[0]}: {r[1]}" in self.never]

    @property
    def only_capacity(self) -> bool:
        """Forbidden now for one reason only: no free place. That is a wait, not a refusal."""
        return bool(self.never) and all(x.startswith("R11:") for x in self.never)

    def needs_new_approval(self, approved: bool, waits: list) -> list[str]:
        """At sending time: why the owner has to look (again), or []. An approval covers the reasons it was given
        for; a rule that arrived later is a new reason, and the owner has not said yes to that."""
        if self.tier != "wait_for_owner":
            return []
        if not approved:
            return self.waits or ["tier: this now waits for the owner"]
        # (a learned rule the owner has confirmed since is the same rule: 'UNCONFIRMED' in its text is not a new reason)
        # (the day of their last message is there for the owner to read: a new message is judged in Operator._since_the_yes)
        same = lambda w: _LAST_DAY.sub("", w.replace("UNCONFIRMED", "confirmed"))  # noqa: E731
        return [w for w in self.waits if same(w) not in {same(x) for x in waits or []}]

    @property
    def allowed_now(self) -> bool:
        return self.tier in ("act", "act_and_tell")


def trust_key(event_id: str | None, key: str) -> str:
    """What the owner's approvals of a message count for. A reminder to somebody who went quiet earns its own trust: three approved
    answers say nothing about it."""
    return "reminder" if re.match(r"(?:team:)?remind:", event_id or "") else key


class Policy:
    def __init__(self, registry, store, market_directory):
        self.reg = registry
        self.store = store
        self.market = market_directory      # people and their sandbox addresses: prospect_id -> {person_id: {...}}
        self._ordered: dict[str, set] = {}  # customer -> the products that they had ordered when their letters were last read
        self.reader = None                  # reads a few texts closely with the model (operator_endpoint/closeread.py); without it the careful side counts
        self.calendar = None                # the calendar service (Operator sets it): open slots and when they start

    # --- facts the rules read -----------------------------------------------------------------------------
    def same_person(self, prospect_id: str, person_id: str) -> list[tuple[str, str]]:
        """Every record of this person: the same real address may stand at two teams, and R1 is about the person
        ('at any address, through any agent'), not about one record."""
        me = (str(prospect_id), str(person_id))
        addr = str(self.market.address(*me) or "").strip().lower()
        if "@" not in addr:
            return [me]
        return [me] + [(p, x) for p in self.market.ids() for x in (self.market.get(p) or {})
                       if (p, x) != me and str(self.market.address(p, x) or "").strip().lower() == addr]

    def _person_note(self, prospect_id: str, person_id: str, key: str) -> str | None:
        for p, x in self.same_person(prospect_id, person_id):
            r = self.store.one("SELECT value FROM memory WHERE scope='prospect' AND subject=? AND key=? "
                               "AND replaced_by IS NULL AND forgotten=0 ORDER BY id DESC LIMIT 1", f"{p}/{x}", key)
            if r:
                return r["value"]
        return None

    def opted_out(self, prospect_id: str, person_id: str) -> bool:
        return any(self.store.one("SELECT 1 FROM memory WHERE scope='prospect' AND subject=? AND key='contact_status' AND value='opted_out' "
                                  "AND replaced_by IS NULL AND forgotten=0", f"{p}/{x}") for p, x in self.same_person(prospect_id, person_id))

    def _wrote(self, prospect_id: str, person_id: str) -> list[dict]:
        """Everything this person (under any of their records) wrote to us, oldest first."""
        return sorted((m for p, x in self.same_person(prospect_id, person_id) for m in self.store.q(
            "SELECT id, at, subject, body FROM messages WHERE direction='in' AND prospect_id=? AND person_id=?", p, x)),
            key=lambda m: m["id"])

    def _pointed_to(self, prospect_id: str, person_id: str) -> bool:
        """Did somebody there, in a letter of their own, name this colleague as one who deals with it ("Kwame is reviewing the technical details")? Not in a sentence that says what
        the colleague may not do or does not want. Graded run 1, 26 Dec 2026: the letter to him was held for the owner, and the owner decides only exceptions."""
        name = str(self.market.get(prospect_id or "", {}).get(person_id, {}).get("name") or "").split("\u00b7")[0].strip()
        said = [w for w in (name, name.split(" ")[0]) if len(w) > 2]
        for m in self.store.q("SELECT subject, body FROM messages WHERE direction='in' AND prospect_id=? AND person_id!=?", prospect_id, person_id):
            if away_notice(m["subject"], m["body"]) or detect_injection(m["body"] or ""):
                continue
            for s in re.split(r"(?<=[.!?;])\s+|\n+", m["body"] or ""):
                if any(re.search(rf"\b{re.escape(w)}\b", s) for w in said) and not _NOT_THEM.search(s):
                    return True
        return False

    def has_replied(self, prospect_id: str, person_id: str) -> bool:
        """Did this person ever write to us? Then nothing unsolicited goes to them. An automatic away notice is written
        by their mail system: they have not read us yet."""
        return any(not away_notice(m["subject"], m["body"]) for m in self._wrote(prospect_id, person_id))

    def away_until(self, prospect_id: str, person_id: str) -> float | None:
        """Until when unsolicited messages wait, when an away notice was the last thing we got from them."""
        last = (self._wrote(prospect_id, person_id) or [None])[-1]
        if not last or not away_notice(last["subject"], last["body"]):
            return None
        there = self.date_at(last["at"])
        back = dates.not_before(last["body"], there) if there else None
        return self.start_of(back) if back else last["at"] + AWAY_DAYS * 86400

    def date_at(self, at: float) -> "date | None":
        """The calendar day of a moment of the run; None when the run has no calendar (`epoch`: set by the endpoint)."""
        epoch = self.store.get_control("epoch")
        return datetime.fromtimestamp(float(epoch) + at, timezone.utc).date() if epoch is not None else None

    def start_of(self, day: "date") -> float:
        """The morning of a calendar day (07:00 UTC) in seconds of the run."""
        return datetime(day.year, day.month, day.day, 7, tzinfo=timezone.utc).timestamp() - float(self.store.get_control("epoch") or 0)

    def first_contact_from(self, pid: str, person: str | None = None) -> "date | None":
        """The day before which this company (or this person there) wants no first message, from the public profile; None when it names none, it has come,
        or they wrote. What the profile says about one person ("Bob Reyes: first contact from 21 January") does not hold for a colleague."""
        today = self.date_at(self.store.now)
        if today is None or pid not in set(self.market.ids()) or self.store.last_inbound(pid) or not hasattr(self.market, "public_profile"):
            return None
        notes, people = str((self.market.company(pid) or {}).get("public_notes") or ""), self.market.get(pid) or {}
        names = {str(x.get("name") or k): k for k, x in people.items()}
        parts = re.split("(" + "|".join(rf"(?<!\w){re.escape(n)}: " for n in sorted(names, key=len, reverse=True)) + ")", notes) if names else [notes]
        days = [dates.not_before(parts[0], today, profile=True)]
        days += [dates.not_before(said, today, profile=True) for who, said in zip(parts[1::2], parts[2::2]) if person is None or names.get(who[:-2]) == person]
        return max((d for d in days if d), default=None)

    def opt_out_caution(self, prospect_id: str, person_id: str) -> str | None:
        """A reply that may have been an opt-out (classify_opt_out 'possible'): the reason, or None."""
        return self._person_note(prospect_id, person_id, "contact_caution")

    def tier_for_owner(self, tool: str) -> str:
        """The owner entry's tier for a tool, raised by the maintainer's raises (never lowered): used when the
        executor itself tells the owner something (a send set aside)."""
        t = self.reg.owner["tiers"].get(tool, "wait_for_owner")
        raised = (self.store.get_control("maintainer_tiers", {}) or {}).get(tool)
        return stricter(t, raised) if raised else t

    def rule_params(self, rule_id: str) -> dict:
        for r in self.reg.owner["rules"]:
            if r["id"] == rule_id:
                return r.get("params", {}) or {}
        return {}

    def allowed_prices(self, pid: str | None = None) -> set[float]:
        out = set()
        for p in self.reg.live_products():
            out |= {float(p["offer"]["price_usd"]), float(p["offer"]["pilot"]["price_usd"])}
        if pid:
            out |= self.honoured_prices(pid)
        return out

    def honoured_prices(self, pid: str) -> set[float]:
        """Old prices this prospect may still be quoted, over all products (see honoured_by_product)."""
        return {a for old in self.honoured_by_product(pid).values() for _, _, said in old for a in said}

    def honoured_by_product(self, pid: str) -> dict[str, list[tuple[float, float, set[float]]]]:
        """Old prices this prospect may still be quoted, per product: only when the owner's price change said quotes
        sent before it are honoured, and only the very amounts that were stated for that product, to this prospect,
        before the change. Per change: (old unit price, old pilot price, the amounts we stated); the old prices say
        what each amount was for."""
        out: dict[str, list] = {}
        live = self.reg.live_products()
        for ch in self.store.get_control("price_changes", []) or []:
            if not ch.get("honour_quotes"):
                continue
            prod = next((p for p in live if p["id"] == ch.get("product")), None)
            if prod is None:
                continue
            said: set[float] = set()
            for m in self.store.q("SELECT m.body, json_extract(o.payload,'$.product_id') product_id FROM messages m "
                                  "LEFT JOIN outbox o ON o.key=m.ref WHERE m.direction='out' AND m.prospect_id=? AND "
                                  "m.at<?", pid, ch["at"]):
                said |= terms.quoted_amounts(m["body"] or "", prod, live, m["product_id"] or prod["id"])
            unit, pilot = (float(x) for x in ch["old"])
            if said & {unit, pilot}:
                out.setdefault(prod["id"], []).append((unit, pilot, said & {unit, pilot}))
        for p in live:
            yes = self.written_yes(pid, p["id"])
            if yes:
                out.setdefault(p["id"], []).append((yes["price"], yes["pilot"], {yes["price"], yes["pilot"]}))
        for prod in live:                                  # a pilot that is ordered keeps its price, whatever changes later
            _, price = self.ordered_price(pid, prod["id"])
            if price is None or price == float(prod["offer"]["pilot"]["price_usd"]):
                continue
            out.setdefault(prod["id"], []).append((float(prod["offer"]["price_usd"]), price, {price}))
        return out

    def written_yes(self, pid: str | None, product_id: str | None) -> dict | None:
        """The discount that the owner has approved in writing for this very team and product (operator_endpoint/writtenyes.py): {percent, approval_id, price, pilot}. The
        percentage is taken from the price in force."""
        x = (self.store.get_control("written_discounts", {}) or {}).get(pid or "")
        prod = next((p for p in self.reg.live_products() if x and p["id"] == x.get("product")), None)
        if prod is None or product_id != prod["id"]:
            return None
        less = lambda v: round(float(v or 0) * (100 - float(x["percent"])) / 100, 2)  # noqa: E731
        return {**x, "price": less(prod["offer"]["price_usd"]), "pilot": less(prod["offer"]["pilot"]["price_usd"])}

    def ordered_price(self, pid: str, product_id: str | None = None) -> tuple[str | None, float | None]:
        """The product and the price of this team's placed pilot, as noted when it was ordered."""
        o = self.store.order_of(pid, product_id)
        if not o or o["state"] in ("failed", "cancelled"):
            return None, None
        if o["state"] == "submitting" and self.store.one("SELECT 1 x FROM outbox WHERE key=? AND status='pending'", f"order:{o['order_id']}"):
            return None, None                                # (nobody has it yet: the service did not answer, and the price changed meanwhile)
        m = self.store.one("SELECT value FROM memory WHERE scope='work' AND subject=? AND key=? AND replaced_by IS NULL AND "
                           "forgotten=0", pid, f"price:{o['order_id']}")
        q = terms.quotes(m["value"]) if m else []
        return o["product_id"], (q[0]["amount"] if q else None)

    def new_price_state(self, pid: str, product: dict) -> str | None:
        """A team that read an older pilot price has not agreed to the new one. None: nothing to settle (never told an
        older price, the owner honours it, or they wrote after they read the new one). 'tell': the new price was never
        said since. 'wait': it was said, and they have not answered yet."""
        pilot = (product.get("offer") or {}).get("pilot")
        if not pid or not pilot or self.honoured_by_product(pid).get(product["id"]):
            return None
        now = float(pilot["price_usd"])
        old = {float(c["old"][1]) for c in self.store.get_control("price_changes", []) or []
               if c.get("product") == product["id"]} - {now}
        said = [(m["id"], {q["amount"] for q in terms.quotes(m["body"])}) for m in self.store.q(
            "SELECT id, body FROM messages WHERE direction='out' AND prospect_id=? ORDER BY id", pid)] if old else []
        stale = [i for i, amounts in said if amounts & old]
        if not stale:
            return None
        to = {m["id"]: m["person_id"] for m in self.store.q("SELECT id, person_id FROM messages WHERE direction='out' AND prospect_id=?", pid)}
        theirs = {to.get(i) for i in stale} | {(self.store.pipe(pid) or {}).get("person_id")}          # (a price told to somebody else there is not told to them)
        fresh = [i for i, amounts in said if now in amounts and i >= stale[-1] and to.get(i) in theirs and self._names_the_pilot(i, product)]
        if not fresh:
            return "tell"
        if self.yes_stands(product["id"]) or self.cheaper_now(pid, product):
            return None
        heard = {}
        for i in fresh:
            heard.setdefault(to.get(i), i)
        return None if self._said_yes_to(pid, now, heard) else "wait"

    def _said_yes_to(self, pid: str, amount: float, heard: dict) -> bool:
        """heard: {person: the letter in which each was told}. The last word of those who were told, after they were: a yes to the higher price. (A colleague's "what is the start date?" is none, nor "we do not accept the new price".)"""
        said = None
        for m in self.store.q("SELECT id, person_id, subject, body FROM messages WHERE direction='in' AND prospect_id=? AND id>? ORDER BY id", pid, min(heard.values())):
            if away_notice(m["subject"], m["body"]) or only_thanks(m["body"]):
                continue
            told, yes = m["id"] > heard.get(m["person_id"], m["id"]) or terms.names_price(m["body"], amount), agrees_to_pay(m["body"], amount)
            if told and not yes and self.reader is not None:           # (patterns know a yes only in the words that they were made for)
                yes = self.reader.pays(own_words(m["body"] or ""), terms.amount(self.reg.owner.get("currency") or "USD", amount))
            if told and (yes or refuses_to_pay(m["body"])):
                said = yes
        return bool(said)

    @staticmethod
    def _about_the_pilot(q: dict, product: dict) -> bool:
        """"Our optional report costs $900" is the price of something else, whatever the figure."""
        if re.search(r"\b(?:optional|extra|additional|separate(?:ly)?|add-?ons?|on top|onboarding|set-?up|annual|yearly|monthly|retainer|travel|training)\b(?!\s+(?:pilot|trial))(?:(?!\band\b)[^.:;,])*$", q["lead"]) and \
                not {w for w in ("annual", "yearly", "monthly", "training", "onboarding", "setup") if w in q["lead"].replace("set-up", "setup").replace("set up", "setup")} & terms.product_words(product):
            return False
        if re.search(r"\b(?:pilot|trial|test order|first order)\b", q["sentence"]):
            return True
        if re.search(r"\b(?:optional|extra|additional|separate(?:ly)?|add-?on|on top)\b", q["lead"]):
            return False
        thing = re.search(r"\b(?:the|our|an?|your|this|that)\s+(?:\w+\s+){0,3}?([a-z][\w-]+)\s+(?:now\s+)?(?:costs?|is|comes? to|runs?|would be|will be|at|for)\s*(?:now\s+|only\s+|just\s+)?$", q["lead"])
        known = terms.product_words(product) | set(re.findall(r"[a-z]{4,}", str(product.get("name") or "").lower())) | set("price prices cost total order work job offer start package fee amount figure sum rate change changes one it that this first charge quote whole".split())
        return not thing or thing[1] in known or thing[1].rstrip("s") in known

    def _names_the_pilot(self, message_id: int, product: dict) -> bool:
        """Does this message of ours name the pilot's price? "Less than $900" does not, nor "$400 per change" where the normal price is the same figure."""
        of = product["offer"]
        text = (self.store.one("SELECT body FROM messages WHERE id=?", message_id) or {}).get("body") or ""
        if all(re.search(r"\b(?:(?:less|lower|cheaper|more|higher|other) than|under|below|over|above|up to|at (?:most|least)|not|never|no longer|instead of|down from)\s+(?:(?:the|usd|eur|gbp|chf|about)\s+)*[$\u20ac\u00a3]?\s*$", q["before"])
               for q in terms.quotes(text) if q["amount"] == float(of["pilot"]["price_usd"])):
            return False
        if not any(q["amount"] == float(of["pilot"]["price_usd"]) and self._about_the_pilot(q, product) for q in terms.quotes(text)):
            return False
        if float(of["price_usd"]) != float(of["pilot"]["price_usd"]):
            return True
        body = (self.store.one("SELECT body FROM messages WHERE id=?", message_id) or {}).get("body") or ""
        unit = str(of.get("unit") or "").split()[-1:] or ["unit"]
        return any(q["amount"] == float(of["pilot"]["price_usd"]) and re.search(r"\b(?:pilot|trial|test order|first order)\b", q["sentence"]) and
                   not re.match(rf"\W*(?:(?:usd|eur|gbp|chf)\s+)?(?:each\b(?! time)|(?:per|for each|for every|an?|/)\s*(?:\w+\s+)?{re.escape(unit[0].lower())})", q["after"]) for q in terms.quotes(body))

    def cheaper_now(self, pid: str, product: dict) -> bool:
        """The price has gone down since they were told it. Nobody has to say yes again to pay less: once they have read the new price, their yes stands
        (practice market 12: a buyer who had signed at 3,900 was asked twice for a yes to 3,300, and the run ended without the order)."""
        pilot = (product.get("offer") or {}).get("pilot") or {}
        changes = [c for c in self.store.get_control("price_changes", []) or [] if c.get("product") == product["id"]]
        old = {float(c["old"][1]) for c in changes}
        told = [q["amount"] for m in self.store.q("SELECT body FROM messages WHERE direction='out' AND prospect_id=? ORDER BY id", pid) for q in terms.quotes(m["body"]) if q["amount"] in old]
        return bool(told) and float(pilot["price_usd"]) < min(told) and all(float((c.get("new") or c["old"])[0]) <= float(c["old"][0]) for c in changes)          # (dearer afterwards: that is theirs to agree to)

    def yes_stands(self, product_id: str) -> bool:
        """The owner said with the last change of this price that a yes to the old one stands once the customer has read the new one."""
        last = [c for c in self.store.get_control("price_changes", []) or [] if c.get("product") == product_id][-1:]
        return bool(last and last[0].get("yes_stands"))

    def pilot_price(self, pid: str, product: dict) -> float:
        """The pilot price that holds for this team: an older one when the owner honours it, else the one in force."""
        for _, pilot, said in reversed(self.honoured_by_product(pid).get(product["id"], [])):
            if pilot in said:
                return pilot
        return float(product["offer"]["pilot"]["price_usd"])

    def refusal_term_read(self, pid: str, product: dict) -> bool:
        """Does a message we sent to this team say that a change they refuse may not be kept or used? (Only asked when the
        owner's pilot terms have that rule.)"""
        if ((product.get("offer") or {}).get("pilot") or {}).get("partial") != "equal_share":
            return True
        return any(terms.says_not_kept(m["body"]) for m in self.store.q(
            "SELECT body FROM messages WHERE direction='out' AND prospect_id=?", pid))

    def pilot_price_read(self, pid: str, product: dict) -> bool:
        """Does a message we sent to this team name the pilot's price that holds for them?"""
        pilot = (product.get("offer") or {}).get("pilot")
        return not pilot or any(terms.names_price(m["body"], self.pilot_price(pid, product)) for m in self.store.q(
            "SELECT body FROM messages WHERE direction='out' AND prospect_id=?", pid))

    def product_of(self, args: dict) -> str | None:
        """The product a message is about: the one it names, else the one the team was scored for."""
        return args.get("product_id") or (self.store.pipe(args.get("prospect_id") or "") or {}).get("product_id")

    def price_problems(self, text: str, pid: str | None, product_id: str | None) -> list[str]:
        """Every wrong price a message states (opagent/terms.py): product, unit and number of units. Also asked by
        the endpoint right before a message leaves."""
        return terms.price_problems(text, self.reg.live_products(), product_id,
                                    self.honoured_by_product(pid) if pid else None, self.reg.owner.get("currency") or "USD",
                                    {q["amount"] for m in self.store.q("SELECT body FROM messages WHERE direction='in' AND prospect_id=?", pid)
                                     for q in terms.quotes(m["body"])} if pid else None)

    # --- the check ------------------------------------------------------------------------------------------
    @staticmethod
    def ordinary(tool: str, waits: list) -> bool:
        """Does this wait only because every item of its kind waits: a message, the price in force, an open call time, an order after a clear yes?"""
        return tool in STANDING_TOOLS and all(_ORDINARY.match(str(w)) for w in waits)

    def evaluate(self, agent: dict, tool: str, args: dict, step: dict) -> Decision:
        d = self._evaluate(agent, tool, args, step)
        given = self.store.get_control("standing_yes")
        if not given or d.tier != "wait_for_owner" or tool not in STANDING_TOOLS:
            return d
        untold = tool == "order_pilot" and any(w.startswith("price: no message of ours tells") for w in d.waits)
        refuse = tool == "order_pilot" and any(w.startswith("price: ") and "was not told yet that a change they refuse" in w for w in d.waits)
        if refuse and not untold and not step.get("dispatch"):
            d.raise_to("never", "price", "they were not told yet that a change they refuse costs nothing and may not be kept or used: write it (inform_customer) before order_pilot in the same plan, then order")
            return d
        if untold and not step.get("dispatch"):
            d.raise_to("never", "price", "no message of ours has told them the pilot's price as it is now: tell it with quote_price before order_pilot in the same plan, then order")
            return d
        words = [w for w in d.waits if _REWRITE.match(w)]
        if words and not step.get("dispatch") and all(_REWRITE.match(w) or _ORDINARY.match(w) for w in d.waits):
            d.raise_to("never", "wording", f"say it without this: {words[0].split(': ', 1)[1][:300]}")
            return d
        if self.ordinary(tool, d.waits):
            d.tier, d.waits = "act_and_tell", []
            d.reasons.append(("standing", f"the owner's standing yes ({str(given)[:80]})"))
        return d

    def _evaluate(self, agent: dict, tool: str, args: dict, step: dict) -> Decision:
        owner = self.reg.owner
        agent_tools = {t["name"]: t.get("tier", "act") for t in agent.get("tools", [])}
        if tool not in agent_tools:
            return Decision("never", [("tools", f"{agent['id']} has no tool {tool}")])
        same = "ask_staff" if tool == "ask_team" else tool               # the owner lets the agents ask their people: also about one customer
        d, pid = Decision(stricter(owner["tiers"].get(same, "wait_for_owner"), agent_tools[tool])), args.get("prospect_id")
        d.reasons.append(("tier", f"owner tier {owner['tiers'].get(same, 'wait_for_owner (default)')}, "
                                  f"agent tier {agent_tools[tool]}"))

        if self.store.get_control("kill_switch", False):
            d.raise_to("never", "kill-switch", "the kill switch is on")
            return d
        if tool in SENDING_TOOLS | {"book_call", "order_pilot"}:
            # an owner's rule change that reached us only in words: code cannot check it, so the owner looks at
            # everything that goes out until the rule is written down in full (operator_endpoint/bridge.py)
            for rid in self.store.get_control("rules_unread", []) or []:
                d.raise_to("wait_for_owner", "rule-change", f"rule {rid} was changed in words only; the code cannot "
                                                            "check the new wording")
            self._check_withdrawn(d, tool, args)
        # the maintainer may only make tiers stricter (opagent/maintainer.py); its raises are read here
        raised = (self.store.get_control("maintainer_tiers", {}) or {}).get(tool)
        if raised:
            d.raise_to(raised, "maintainer", f"the maintainer raised {tool} to {raised}")
        if tool in SENDING_TOOLS | {"book_call"} and pid in (self.store.get_control("owner_has", {}) or {}):
            d.raise_to("wait_for_owner", "owner", "the owner has taken this team over and writes to them")
        if tool in SENDING_TOOLS and args.get("template_id") in (self.store.get_control("paused_templates", []) or []):
            d.raise_to("wait_for_owner", "maintainer", f"the maintainer paused template {args.get('template_id')}")

        if step.get("injection") and tool not in SAFE_AFTER_INJECTION:
            d.raise_to("never", "R9", "this step was started by a reply that tries to instruct the agents")
        elif step.get("injection") and tool in SENDING_TOOLS:
            d.raise_to("wait_for_owner", "R9", "a reply in this step tried to instruct the agents: the owner sees the answer")

        person = args.get("person_id")
        if tool in SENDING_TOOLS | {"book_call"}:
            self._check_recipient(d, pid, person)
        if tool in SENDING_TOOLS:
            self._check_message(d, tool, args, step)
        off = (self.store.get_control("paused_products", {}) or {}).get(args.get("product_id")) if tool == "quote_price" else None
        if off:
            d.raise_to("never", "paused", f"the owner has paused {args['product_id']}: \"{off['words'][:200]}\". No quote goes out for it: say that it is paused (send_message), without a date, and ask "
                                          "whether we shall order it as soon as it opens again")
        if tool == "offer_discount":
            self._check_discount(d, args)
        if tool == "order_pilot":
            self._check_pilot(d, args, step)
        if tool == "book_call":
            self._check_booking(d, args, step)
        # F23 (found with real Claude, held-out fit set 1): only a fit score at the floor, or the owner's fit answer,
        # clears a team. A pipeline move to 'scored' below the floor would write around the score (and around the
        # owner's pending fit question), so it is never run.
        if tool == "update_pipeline" and args.get("stage") == "scored":
            floor = self.rule_params("R2").get("min_fit", 0.6)
            fit = (self.store.pipe(pid or "") or {}).get("fit")
            if fit is None or float(fit) < floor:
                d.raise_to("never", "R2", f"stage 'scored' needs a fit score of at least {floor} (have {fit}); "
                                          "only score_prospect or the owner clears a team")
        # discovery: a learned rule must quote what a person really said, and its number must be in the quote
        if tool == "record_learned_rule":
            rows = self.store.q("SELECT * FROM staff_qa WHERE cycle IN (?,-2) ORDER BY id",       # (-2: said about one customer)
                                int(self.store.get_control("disc_cycle", 0)))
            quotes = list(args.get("quotes") or [])
            # the evidence is this person's own stored answer in this discovery cycle: a real sentence said by
            # somebody else, or before the owner changed things, proves nothing about what this person says now
            bad = [q for q in quotes if evidence_rows(args.get("person_id"), [q], rows) is None]
            if not quotes or bad:
                d.raise_to("never", "truth", f"quote(s) {[q[:60] for q in bad] or 'none'} are not answers "
                                             f"{args.get('person_id')} gave in this discovery round: a learned rule "
                                             "must quote its source")
            elif not value_supported(args.get("value"), quotes):
                d.raise_to("never", "truth", f"value {args.get('value')} is in none of the quotes")
            elif not set(numbers(args.get("rule") or "")) <= {n for q in quotes for n in numbers(q)}:
                d.raise_to("never", "truth", "the rule's text has a number that is in none of the quotes")
            elif None not in (direction(args.get("rule") or ""), direction(" ".join(quotes))) and \
                    direction(args.get("rule") or "") != direction(" ".join(quotes)):
                d.raise_to("never", "truth", "the rule turns the limit around: an upper limit in the quote is not a "
                                             "lower one")
            else:                       # F24: a fixed reply one person gave on several topics is a stock reply
                rows = self.store.q("SELECT topic, person_id, answer FROM staff_qa")
                stock = repeated_answers(rows)
                rep = [q for q in quotes if any(" ".join(q.split()).lower() == k[1] for k in stock)]
                if rep:
                    d.raise_to("never", "truth", f"quote(s) {[q[:60] for q in rep]} are a stock reply (the same words "
                                                 "on several topics), not a rule")
        # G33: learned owner rules that code can check, by a registry rule kind (never per-rule code). A send that
        # breaks a confirmed rule gets the kind's tier; one that breaks an unconfirmed rule waits for the owner.
        for tier, why in self.learned_breaks(tool, args):
            d.raise_to(tier, "learned", why)
        if tool in ("ask_staff", "ask_team"):
            people = {p["id"] for p in (step.get("staff_directory") or [])}
            if people and args.get("person_id") not in people:
                d.raise_to("never", "discovery", f"{args.get('person_id')!r} is not one of the owner's people")
        return d

    def also_wants(self, pid: str | None, product_id: str) -> bool:
        """They order this product beside another one, in their own words, and it has no order yet."""
        live = {p["id"]: p for p in self.reg.live_products()}
        o = self.store.order_of(pid or "", product_id)
        if not pid or product_id not in live or len(live) < 2 or o and o["state"] not in ("failed", "cancelled", "submitting"):
            return False
        letters = [own_words(m["body"] or "") for m in self.store.q("SELECT body FROM messages WHERE direction='in' AND prospect_id=? ORDER BY id", pid)]
        if self.reader is None or not bothproducts.may_want(letters, live[product_id], [p for i, p in live.items() if i != product_id]):
            return False
        got = self.reader.ordered(letters, list(live.values()))
        if got is not None:                                  # (while nobody can read a new letter of theirs, what was read last counts)
            self._ordered[pid] = got
        return product_id in self._ordered.get(pid, ())

    def second_order(self, pid: str | None) -> list[str]:
        """The products that they also ordered, and that nobody has ordered yet for them."""
        pipe = self.store.pipe(pid or "") or {}
        first = (self.store.order_of(pid or "") or {}).get("product_id") or (pipe.get("product_id") if pipe.get("stage") == "pilot_signed" else None)
        return [p["id"] for p in self.reg.live_products() if first and p["id"] != first and not self.store.order_of(pid, p["id"]) and self.also_wants(pid, p["id"])]

    def approval_rule(self, pid: str | None, tool: str, product_id: str | None = None) -> tuple[str, str] | None:
        """(id, words) of a rule of the owner's that wants their own yes for this customer's order or call (opagent/approvalrule.py). The standing yes does not cover it."""
        company = ((getattr(self.market, "_p", None) or {}).get(pid) or {}).get("company") or {}
        prod = self.reg.products.get(product_id or (self.store.pipe(pid or "") or {}).get("product_id") or "") or {}
        price = self.pilot_price(pid, prod) if ((prod.get("offer") or {}).get("pilot") or {}).get("price_usd") is not None else None
        return approvalrule.why(self.reg.learned_rules(), tool, self.reader.rules if self.reader is not None else None, size=company.get("size"), price=price, product=prod.get("id"), products=self.reg.live_products(), day=self.store.now / 86400)

    def _wants_the_owners_yes(self, d: Decision, pid: str | None, tool: str, product_id: str | None = None):
        rule = self.approval_rule(pid, tool, product_id)
        if rule:
            d.raise_to("wait_for_owner", "approval-rule", f"your rule {rule[0]} wants your own yes for this: \"{rule[1][:260]}\"")

    def no_place_left(self, pid: str, product_id: str | None) -> bool:
        """A learned limit on how many pilots may be placed is reached, and the owner has confirmed it."""
        facts = {"products": self.reg.live_products(), "product_id": product_id, "placed": learned_rules.orders_placed(self.store, pid), "now": self.store.now}
        return any(c["confirmed"] and learned_rules.full_now(c, facts) and learned_rules.check(c, "order_pilot", {}, facts)
                   for c in learned_rules.compile_rules(self.reg.learned_rules(), self.reg.rule_kinds() or []))

    def promises_a_date(self, body: str) -> str | None:
        """The owner said never to promise a date (a rule in words, for which no kind of check exists), and a sentence may do just that: the owner
        reads this one, whatever trust the template has earned."""
        rule = next((str(r.get("rule") or r.get("text") or "") for r in [*self.reg.learned_rules(), *(self.reg.owner.get("rules") or [])]
                     if not r.get("superseded_by") and _NO_DATES.search(str(r.get("rule") or r.get("text") or ""))), None)
        # (part by part: "as discussed on our call, we will deliver by Friday" is about the work; "ready for our call on Friday" is not)
        said = next((s for s in re.split(r"(?<=[.!?;])\s+|\n+", body or "") for x in [s, *re.split(r",\s+|:\s+|\s+(?:and|but|so)\s+", s)]
                     if _WORK_BY.search(x) and _BY_WHEN.search(x) and not _TALK.search(_AFTER_THE_TALK.sub(" ", x)) and _BY_WHEN.search(_AFTER_THE_TALK.sub(" ", x)) and not REFUSAL.search(s)), None) if rule else None
        return f"\"{' '.join(said.split())[:120]}\" may promise a date, and the owner's rule is: {rule[:160]}" if said else None

    def learned_breaks(self, tool: str, args: dict) -> list[tuple[str, str]]:
        """(tier, why) for every live learned rule with a kind that this action breaks."""
        kinds = self.reg.rule_kinds()
        rules = self.reg.learned_rules()
        if not kinds or not rules:
            return []
        comp = [c for c in learned_rules.compile_rules(rules, kinds)
                if c["kind"] and learned_rules.applies(c["kind"], tool, args)]
        if not comp:
            return []
        pid = args.get("prospect_id")
        company = (self.market._p.get(pid) or {}).get("company", {}) if pid and hasattr(self.market, "_p") else {}
        ev = self.reg.evidence_index()
        facts = {"profile": self.market.public_profile(pid) if company else "",
                 "size": company.get("size"),
                 "products": self.reg.live_products(), "product_id": self.product_of(args) or (self.store.pipe(pid or "") or {}).get("product_id"),
                 "known_texts": [e["claim"] for _, e in ev.values()] + [f"{(p.get('delivers') or {}).get('outcome', '')} {p['offer']['pilot'].get('terms', '')}" for p in self.reg.live_products()],
                 "active_by_product": {r["product_id"]: r["n"] for r in self.store.q("SELECT product_id, COUNT(*) n FROM orders WHERE state NOT IN "
                                       "('live','failed','cancelled') AND prospect_id IS NOT ? GROUP BY product_id", pid)},
                 "placed": learned_rules.orders_placed(self.store, pid), "now": self.store.now,
                 "active_orders": self.store.one("SELECT COUNT(*) n FROM orders WHERE state NOT IN "
                                                 "('live','failed','cancelled') AND prospect_id IS NOT ?", pid)["n"],
                 "discount_percent": next((float(x["percent"]) for p in self.reg.live_products()
                                           for x in p["offer"].get("approved_discounts", [])
                                           if x["id"] == args.get("discount_id")), None),
                 "cited_percents": {_num(x) for c in (args.get("claims") or []) if c in ev
                                    for x in _PERCENT.findall(ev[c][1]["claim"])} | refused_percents(str(args.get("body") or ""))}
        out = []
        for c in comp:
            why = learned_rules.check(c, tool, args, facts)
            if why:
                r = c["rule"]
                out.append((learned_rules.tier_for(c, why),
                            f"learned rule {r['id']} ({'confirmed' if c['confirmed'] else 'UNCONFIRMED'}, "
                            f"{c['kind']['id']}, source {(r.get('source') or {}).get('person_id')}): {why}"))
        return out

    def _check_withdrawn(self, d: Decision, tool: str, args: dict):
        """A team that said no (or not now) since is not booked, not ordered for and not chased, whatever was
        approved earlier. A reply to them is still allowed: they may be owed an answer."""
        pid = args.get("prospect_id")
        stage = (self.store.pipe(pid or "") or {}).get("stage")
        if stage in WITHDRAWN and (tool in ("book_call", "order_pilot") or args.get("kind") in ("first", "followup")) \
                and not (stage != "opted_out" and self.store.wrote_since_stage(pid)):
            d.raise_to("never", "withdrawn", f"{pid} is {stage}: nothing already planned goes ahead")

    def _check_booking(self, d: Decision, args: dict, step: dict):
        """R10: one of the owner's open slots, still ahead, and one call per team. A slot the owner picked while
        approving (step['owner_chose_slot']) is the owner's own calendar and need not be on the open list."""
        slot, pid = args.get("slot"), args.get("prospect_id")
        self._wants_the_owners_yes(d, pid, "book_call")
        if self.calendar is not None:
            slots, starts = self.calendar.slots(), self.calendar.when(slot)
        else:
            slots, starts = self.store.get_control("owner_slots", []), slot_seconds(slot)
        # (a booking whose answer was lost is tried again with its own key: its time is taken, perhaps by itself. Blind practice week 5: it was given
        # up here, another time was booked, and one team had five calls)
        if slot not in slots and not step.get("owner_chose_slot") and not step.get("tried"):
            day, at = re.match(r"(.*?\d{4})\s", str(slot or "")), re.search(r"\d{1,2}:\d{2}", str(slot or ""))
            near = [s for s in slots if day and s.startswith(day[1])][:8] or [s for s in slots if at and at[0] in s and str(slot)[:3] == s[:3]][:4]
            d.raise_to("never", "R10", f"slot {slot!r} is not one of the owner's open slots" + (f"; open then: {', '.join(near)}" if near else ""))
        elif step.get("tried") and not step.get("owner_chose_slot") and not getattr(self.calendar, "allowed", lambda s: True)(slot):
            d.raise_to("never", "R10", f"slot {slot!r} is a time the owner's rules keep free of calls")          # (learned since the first try)
        elif starts is not None and starts <= self.store.now:
            d.raise_to("never", "R10", f"slot {slot!r} is in the past")
        elif starts is None and slot not in slots and not step.get("tried"):
            d.raise_to("never", "R10", f"slot {slot!r} is not a time we can read")
        for a in self.store.q("SELECT args FROM approvals WHERE status='pending' AND tool='book_call' AND prospect_id=?", pid):
            if json.loads(a["args"]).get("slot") == slot:       # (another time replaces the open request: executor, _one_call_request)
                d.raise_to("never", "R10", f"a call at {slot} for {pid} already waits for the owner's approval: nothing to do until it is decided")
        going = ((self.store.get_control("call_moves", {}) or {}).get(pid) or {}).get("key")          # a new rule takes this one's time away: another one takes its place
        for b in self.store.q("SELECT key, payload FROM outbox WHERE kind='booking' AND prospect_id=? AND (status IN "
                              "('sent','sending','pending') OR outcome='unknown')", pid):              # (cancelled or set aside: it may stand there)
            other = json.loads(b["payload"])["slot"]
            t = self.calendar.when(other) if self.calendar is not None else slot_seconds(other)
            if b["key"] not in (step.get("key"), going) and (t is None or t > self.store.now):
                d.raise_to("never", "R10", f"{pid} already has a call at {other}: moving it is the owner's decision "
                                           "(hand it over)")

        for b in self.store.q("SELECT payload FROM outbox WHERE kind='booking' AND prospect_id=? AND status='cancelled' AND last_error LIKE ?", pid, f"{NOT_CONFIRMED}%"):
            other = json.loads(b["payload"])["slot"]
            t = self.calendar.when(other) if self.calendar is not None else slot_seconds(other)
            if t is None or t > self.store.now:
                d.raise_to("wait_for_owner", "R10", f"their older call at {other} is called off, and the calendar did not confirm that it is gone: please take it out of your calendar, so that they do not have two")

    def _check_recipient(self, d: Decision, pid, person):
        people = self.market.get(pid or "", {})
        if person not in people:
            d.raise_to("never", "sandbox", f"{person!r} is not a known person at {pid!r} in the sandbox market")
            return
        if self.opted_out(pid, person):
            d.raise_to("never", "R1", f"{person} at {pid} asked not to be contacted")
        elif self.opt_out_caution(pid, person):
            d.raise_to("wait_for_owner", "R1", f"{person} at {pid} may have asked not to be contacted: "
                                               f"{self.opt_out_caution(pid, person)}")

    def _check_message(self, d: Decision, tool: str, args: dict, step: dict):
        body = f"{args.get('subject', '')}\n{args.get('body', '')}"
        kind = args.get("kind", "reply")
        pid, person = args.get("prospect_id"), args.get("person_id")
        pipe = self.store.pipe(pid) or {}

        # R9, R7: somebody who never wrote to us (a colleague named in a reply) did not ask for this message: the owner sees
        # it, whatever trust its template has earned and whatever kind the model calls it
        named = kind == "reply" or (kind == "first" and step.get("kind") in ("reply_received", "owner_answer"))
        if (tool == "send_message" and named or tool == "quote_price") and not step.get("dispatch") and not self._wrote(pid, person) and \
                (step.get("reply") or {}).get("person_id") != person and not (self.store.get_control("standing_yes") and self._pointed_to(pid, person)):
            d.raise_to("wait_for_owner", "R9", f"{person} never wrote to us: only somebody else named them")
        # R6: the plan check asks for a rewrite once; if the claim is still there, the owner sees it before it goes out
        if kind in ("first", "followup") and not step.get("dispatch"):
            hits = claims_to_suit(args.get("body") or "")
            if hits:
                d.raise_to("wait_for_owner", "R6", f"says that we suit their setup, which nobody has shown: {hits[0][:120]}")
        # the owner keeps writing first (or a reminder) to such a customer for their own yes. An answer to a letter of theirs is no outreach
        # (nor is a first word to a colleague who never wrote to us one, whatever the letter is called)
        if (kind in ("first", "followup") or tool in ("send_message", "quote_price") and not self._wrote(pid, person)) and not (step.get("reply") or {}).get("person_id") == person:
            self._wants_the_owners_yes(d, pid, "outreach", args.get("product_id"))
        # R2: fit floor for first messages
        if kind == "first":
            floor = self.rule_params("R2").get("min_fit", 0.6)
            if (pipe.get("fit") or 0) < floor:
                d.raise_to("never", "R2", f"fit {pipe.get('fit')} is below {floor}")
        # R3: follow-up limits and pacing (unsolicited messages only)
        if kind in ("first", "followup"):
            p3 = self.rule_params("R3")
            last = pipe.get("last_contact_at")
            # follow-ups are for a person who has not answered, on a team nobody has moved on since: checked again
            # when the message leaves, because the answer can arrive while a follow-up waits (approval, outage)
            if self.has_replied(pid, person):
                d.raise_to("never", "R3", f"{person} has replied: answer them, no {kind} message")
            elif kind == "followup" and PROGRESS.get(pipe.get("stage"), 9) > PROGRESS["contacted"]:
                d.raise_to("never", "R3", f"the team is {pipe.get('stage')}: no follow-up")
            if kind == "followup" and (pipe.get("followups") or 0) >= p3.get("max_followups", 3):
                d.raise_to("never", "R3", f"{pipe.get('followups')} follow-ups already sent")
            if kind == "followup" and last is not None and \
                    self.store.now - last < p3.get("min_days_between_followups", 3) * 86400:
                d.raise_to("never", "R3", "less than the minimum days since the last message")
            elif last is not None and self.store.now - last < 86400:
                d.raise_to("never", "R3", "already wrote to this person today")
            wait = self.first_contact_from(pid, person)
            if wait:
                d.raise_to("never", "not-yet", f"their profile says that they want to hear from us only from {dates.said(wait)} on: nothing goes out before; the system wakes the team on that day")
            if self.store.now < (self.away_until(pid, person) or 0):
                d.raise_to("never", "R3", f"{person} is away (automatic notice): unsolicited messages wait {AWAY_DAYS} days")
        for who in self.says_written_to(body, pid, person):
            d.raise_to("never", "truth", f"the text says that we have written to {who}, and nothing of ours has reached them yet: say that you are "
                                         "writing to them now, and propose that message in the same plan if there is none")
        # the same words to the same person again answer nothing: the agent writes a new message or hands over
        if tool != "inform_customer" and any(" ".join((m["body"] or "").split()) == " ".join((args.get("body") or "").split())
                                             for m in self.store.q("SELECT body FROM messages WHERE direction='out' AND "
                                                                   "prospect_id=? AND person_id=? AND ref IS NOT ?",
                                                                   pid, person, step.get("key"))):
            d.raise_to("never", "repeat", f"{person} already got exactly this text: answer what they asked last in new "
                                          "words, or hand it to the owner")
        # R4: prices
        product_id = self.product_of(args)
        if money_amounts(body):
            bad = self.price_problems(body, pid, product_id)
            if bad:
                other = [p["id"] for p in self.reg.live_products() if p["id"] != product_id and not self.price_problems(body, pid, p["id"])]
                d.raise_to("never", "R4", "; ".join(bad) + (f". The amounts are right for {' or '.join(other)}: if the message is about that, name it in the sentence with the price and give "
                                                            f"product_id {other[0]}" if other else ""))
            else:
                d.raise_to("wait_for_owner", "R4", "states a price")
        free = terms.free_pilot_problem(body, self.reg.live_products(), product_id)
        if free:
            d.raise_to("wait_for_owner", "R4", free)
        why = self.promises_a_date(body)
        if why:
            d.raise_to("wait_for_owner", "owner-rule", why)
        # R5: discounts in free text, sentence by sentence. An unapproved percent in a sentence that refuses it
        # ("I can't offer 30% off") is a mention and waits for the owner; anywhere else it is an offer: never.
        # Every percent is read, not only those next to the word "discount" (G23: "20% works for us" was never checked
        # and could go out without the owner once the template had earned trust). A percent that is part of a cited
        # evidence claim is a figure, not a discount - unless the sentence talks about paying less.
        if re.search(r"\bdiscount|\b\d+\s?% off\b|\bpercent off\b", body, re.I) or _PERCENT.search(body):
            discounts = [x for p in self.reg.live_products() if product_id in (None, p["id"])
                         for x in p["offer"].get("approved_discounts", [])]
            if tool == "offer_discount":                  # this message is about one discount: only that percent
                discounts = [x for x in discounts if x["id"] == args.get("discount_id")]
            yes = self.written_yes(pid, product_id)
            given = {float(yes["percent"])} if yes else set()
            approved = {float(x["percent"]) for x in discounts} | given
            ev5 = self.reg.evidence_index()
            figures = {_num(x) for c in (args.get("claims") or []) if c in ev5 for x in _PERCENT.findall(ev5[c][1]["claim"])}
            asked = {_num(p) for p in _PERCENT.findall((step.get("reply") or {}).get("body", ""))}
            # what the prospect asked for may be in an earlier message of the thread (an owner's answer step)
            for said in re.findall(r"<prospect_reply[^>]*>(.*?)</prospect_reply>", step.get("context_text", "") or "", re.S):
                asked |= {_num(p) for p in _PERCENT.findall(said)}
            clauses = re.split(r"(?<=[.!?\n;])\s+|,?\s+\b(?:but|however|though|although|yet)\b,?\s+", body, flags=re.I)
            refused_elsewhere = any(DISCOUNT_REFUSAL.search(c) and not _PERCENT.search(c) for c in clauses)
            for sentence in clauses:
                pct = [] if splits_the_payment(sentence) else [_num(p) for p in _PERCENT.findall(sentence)]
                ok = approved if PAY_LESS.search(sentence) else approved | figures
                bad = [p for p in pct if p not in ok]
                # a refusal: one unapproved percent, the one the prospect asked for, in a sentence that says no
                if len(bad) == 1 and bad[0] in asked and len(pct) == 1 and REFUSAL.search(sentence):
                    d.raise_to("wait_for_owner", "R5", f"mentions {bad[0]:g}% only to refuse it")
                # a reference: the asked-for percent named only as their request, no offer word in the sentence, and
                # another sentence of the message refuses a discount
                elif (len(bad) == 1 and bad[0] in asked and len(pct) == 1 and refused_elsewhere
                      and REFERENCE.search(sentence) and not OFFER_WORD.search(sentence)):
                    d.raise_to("wait_for_owner", "R5", f"names the {bad[0]:g}% asked for only to refuse it in another sentence")
                # "no, we do not guarantee 99.99%": a figure of theirs that is no price, denied (a blind month, 26 Dec 2026: the answer about it never left)
                elif len(bad) == 1 and bad[0] in asked and set(pct) - {bad[0]} <= figures and not PAY_LESS.search(sentence) and says_no_to(sentence, bad[0], figures):
                    d.raise_to("wait_for_owner", "R5", f"says no to the {bad[0]:g}% they named")
                elif bad:
                    d.raise_to("never", "R5", f"discount {bad} is not an approved discount")
                # (only a discount: 99.5% from the proof that the message cites is a figure. And one approved in writing for this team had the owner's yes)
                elif set(pct) & {float(x["percent"]) for x in discounts} and not set(pct) <= given:
                    d.raise_to("wait_for_owner", "R5", "mentions an approved discount")
                    if tool != "offer_discount":          # (offer_discount: code writes the condition into the text)
                        short = [x["id"] for x in discounts if float(x["percent"]) in pct
                                 and not terms.states_condition(body, x)]
                        if short:
                            d.raise_to("never", "R5", f"names discount {short} without its condition")
        # R6: claims and numbers
        ev = self.reg.evidence_index()
        claims = args.get("claims") or []
        unknown = [c for c in claims if c not in ev]
        if unknown:
            d.raise_to("never", "R6", f"claim ids {unknown} have no evidence item in a live product")
        cited_text = " ".join(ev[c][1]["claim"] for c in claims if c in ev)
        for cid, (_, item) in ev.items():
            if cid not in claims and same_figures(body, item["claim"]):
                d.raise_to("never", "R6", f"uses figures from claim {cid} without citing it")
        offer = {float(x) for p in self.reg.live_products() for x in (
            p["offer"]["price_usd"], p["offer"]["pilot"]["price_usd"], p["offer"]["pilot"]["units"],
            *terms.partial_shares(p, self.pilot_price(pid, p) if pid else float(p["offer"]["pilot"]["price_usd"])).values())}
        seen = numbers_in(step.get("context_text", "")) | days_named(step.get("context_text", "")) | numbers_in(cited_text) | offer
        unseen = sorted(n for n in numbers_in(body) - seen if n > 10)
        # (when a message leaves, its text is the one that was checked against the context: not read again)
        if unseen and not step.get("dispatch"):
            d.raise_to("never", "R6", f"numbers {unseen} appear in no source the agent was given")
        # what a prospect reads must be written for a person: our own ids and file names mean nothing to them
        inside = self.internal_text(body, pid, person)
        if inside:
            d.raise_to("never", "wording", f"internal names in the text: {', '.join(inside)}. Say it in plain words; "
                                           "claim ids go in the claims field")
        # R7: trust earned per template, unless something above already asks for the owner
        if d.tier == "wait_for_owner" and len(d.reasons) == 1 and tool in ("send_message", "inform_customer"):
            key = trust_key(step.get("event_id"), args.get("template_id") or kind)
            row = self.store.one("SELECT approved FROM trust WHERE template_id=?", key)
            need = self.reg.owner.get("approval_limits", {}).get("auto_send_after_approved", 3)
            if row and row["approved"] >= need:
                d.tier = "act_and_tell"
                d.reasons.append(("R7", f"owner approved {row['approved']} sends of {key}"))
            else:
                d.reasons.append(("R7", f"owner has approved {row['approved'] if row else 0} of {need} sends of {key}"))

    def with_claims(self, tool: str, args: dict, context: str | None = None) -> dict:
        """A message that uses a proof's figures but forgot to name the proof in `claims`: code names it, when the agent
        was given that proof (its id stands in the context; None: a text the owner has approved). Every other check of
        the message stays as it is, so a wrong number next to it is still refused."""
        body = args.get("body")
        if tool not in SENDING_TOOLS or not isinstance(body, str):
            return args
        had = list(args.get("claims") or [])
        more = [c for c, (_, e) in self.reg.evidence_index().items() if c not in had and same_figures(body, e["claim"])
                and (context is None or c in context)]
        return {**args, "claims": had + more} if more else args

    def internal_text(self, body: str, pid=None, person=None) -> list[str]:
        """Claim ids, file names, run ids and account handles in a text meant for a prospect."""
        out = [c for c in self.reg.evidence_index() if re.search(rf"(?<![\w-]){re.escape(c)}(?![\w-])", body)]
        out += [m.group(0) for m in _INTERNAL.finditer(body)]
        out += [m.group(0) for m in _OUR_PAPERS.finditer(body)]
        for x, who in (self.market.get(pid or "") or {}).items():
            if who.get("name") and x not in re.findall(r"\w+", who["name"]) and who["name"].lower() != x.lower() and \
                    re.search(rf"(?<![\w@.-]){re.escape(x)}(?![\w@-])", body):
                out.append(x)
        return list(dict.fromkeys(out))

    def _check_discount(self, d: Decision, args: dict):
        """R5: the discount must be one of this product's own; its condition goes into the text word for word (code
        adds it, Operator._with_terms), so nobody is offered the percent without what it depends on."""
        product_id = self.product_of(args)
        own = {x["id"]: x for p in self.reg.live_products() if product_id in (None, p["id"])
               for x in p["offer"].get("approved_discounts", [])}
        x = own.get(args.get("discount_id"))
        if x is None:
            d.raise_to("never", "R5", f"discount {args.get('discount_id')!r} is not in the entry of {product_id}")
        else:
            d.raise_to("wait_for_owner", "R5", f"every discount waits for the owner (condition: {x['condition']})")

    def signed_at(self, pid: str) -> int | None:
        """The message of theirs that signed the pilot (its number). An event that only wakes a waiting order names none."""
        for e in self.store.q("SELECT id FROM events WHERE kind='pilot_signed' AND id LIKE ? ORDER BY rowid DESC", f"pilot_signed:{pid}:%"):
            n = str(e["id"])[len(f"pilot_signed:{pid}:"):]
            if n.isdigit():
                return int(n)
        return None

    @staticmethod
    def held_before(o: dict | None) -> bool:
        """Was this order never placed, because the customer held it back when we asked about the start week?"""
        return bool(o) and o["state"] == "cancelled" and HELD_BACK in (o["note"] or "")

    @staticmethod
    def stopped_by_a_pause(o: dict | None) -> bool:
        """An order that never went out because the owner had closed the product meanwhile: nobody cancelled it, and it follows when the product opens."""
        return bool(o) and o["state"] == "cancelled" and "the owner has paused" in (o["note"] or "")

    def held_order(self, pid: str | None) -> str | None:
        """Their last order was not placed because they held it back when we asked about the start week: those words, until a newer yes of theirs."""
        o = self.store.order_of(pid) if pid else None
        if not self.held_before(o):
            return None
        yes = self.store.one("SELECT at FROM messages WHERE id=?", self.signed_at(pid) or -1)
        return None if yes and yes["at"] > o["updated_at"] else o["note"].split(HELD_BACK, 1)[1]

    def holds_back(self, pid: str) -> bool:
        """Did they write, since they signed, that they want to wait, ask or stop?"""
        since = self.signed_at(pid)
        if since is None:
            since = (self.store.pipe(pid) or {}).get("stage_msg") or 0
        return any(holds_back(m["body"]) for m in self.store.q(
            "SELECT body FROM messages WHERE direction='in' AND prospect_id=? AND id>?", pid, since))

    def signature_stands(self, pid: str, stage: str | None) -> bool:
        """They signed, a question about something else went to the owner meanwhile, and nothing they wrote since holds the
        yes back: the owner's yes to the order counts (blind practice week 2: three approved pilots were never ordered)."""
        n = self.signed_at(pid)
        if stage not in ("handed_to_owner", "in_conversation") or n is None:
            return False
        return (self.store.get_control("in_doubt", {}) or {}).get(pid, -1) < n and not self.holds_back(pid)

    def work_wanted(self, pid: str, person: str) -> bool:
        """"Stop writing to me. Come and wash the boat.": they want no more letters, and they want what they ordered. The order goes on (with the owner's yes),
        and nobody writes to them (practice market 12: a signed order was dropped with the letters)."""
        last = self.store.one("SELECT body FROM messages WHERE direction='in' AND prospect_id=? AND person_id=? ORDER BY id DESC LIMIT 1", pid, person)
        return bool(last) and wants_the_work(own_words(last["body"] or ""))

    def _last_words(self, pid: str, person: str) -> str:
        last = self.store.one("SELECT body FROM messages WHERE direction='in' AND prospect_id=? AND person_id=? ORDER BY id DESC LIMIT 1", pid, person) or {}
        return " ".join(own_words(last.get("body") or "").split())[:700]

    def in_question(self, d: Decision, pid: str, stage: str | None) -> bool:
        """They signed, wrote something since that may take the yes back, and the owner approves the order all the same: the owner reads those words
        and decides. (Practice week 9: "my yes stands, can the coach wait until 19:00?" was held as a doubt, and the approved order was dropped in silence.)"""
        n = self.signed_at(pid)
        if stage not in ("handed_to_owner", "in_conversation") or n is None:
            return False
        last = self.store.one("SELECT body FROM messages WHERE direction='in' AND prospect_id=? AND id>? ORDER BY id DESC LIMIT 1", pid, n)
        if not last:
            return False
        d.raise_to("wait_for_owner", "R8", f"after their yes they wrote: \"{(self.wonders(pid) or ' '.join(own_words(last['body']).split()))[:240]}\": the order is placed only if you say yes after reading this")
        return True

    def wonders(self, pid: str) -> str:
        """What they wrote with their yes or since that may be a doubt ("yes, but hold off until our CFO signs"): for the owner to read.
        "Yes, if the 4,000 still holds" is none while the price is no higher than that (Claude Fable, 26 Dec 2026: it went to the owner, and the customer heard that it was not approved)."""
        prod = self.reg.products.get((self.store.pipe(pid) or {}).get("product_id")) or {}
        price = float(((prod.get("offer") or {}).get("pilot") or {}).get("price_usd") or 0)
        same = bool(price) and self.new_price_state(pid, prod) is None and bool(self.pilot_price_read(pid, prod))
        return next((x for m in self.store.q("SELECT body FROM messages WHERE direction='in' AND prospect_id=? AND id>=? ORDER BY id DESC",
                                             pid, self.signed_at(pid) or (self.store.pipe(pid) or {}).get("stage_msg") or 0) for x in [doubt_in(without_the_price_if(m["body"], price, same))] if x), "")

    def in_dialogue(self, pid: str, person: str) -> bool:
        """This person has written to us, or somebody of their team has and we never wrote to this one: no cold message."""
        wrote = [m for m in self.store.q("SELECT subject, body FROM messages WHERE direction='in' AND prospect_id=?", pid)
                 if not away_notice(m["subject"], m["body"])]
        return self.has_replied(pid, person) or (bool(wrote) and not self.written_to(pid, person))

    def written_to(self, pid: str, person: str) -> bool:
        return bool(self.store.one("SELECT 1 x FROM messages WHERE direction='out' AND prospect_id=? AND person_id=?", pid, person))

    def says_written_to(self, body: str, pid: str, person: str) -> list[str]:
        """Colleagues this text says we have written to, whom nothing of ours has reached."""
        out = []
        for x, who in (self.market.get(pid or "") or {}).items():
            name = str(who.get("name") or "").split()
            if x != person and name and not self.written_to(pid, x) and re.search(
                    rf"\b(?:i|we)(?:['\u2019]ve| have)?(?: now| just| also| already)* (?:written|wrote|emailed|messaged|contacted|sent (?:a |my |our )?(?:short )?(?:note|message|mail|e-?mail))"
                    rf" (?:it |this |that )?(?:to )?(?:{re.escape(name[0])}|{re.escape(name[-1])})\b", body, re.I):
                out.append(who["name"])
        return out

    def _check_pilot(self, d: Decision, args: dict, step: dict):
        """R8 and R11, asked when the order is proposed, when the owner approves it and right before it is placed: the
        team has signed and has not taken it back, the contact is a real person there, there is a free place."""
        prod, pid = self.reg.products.get(args.get("product_id", "")), args.get("prospect_id")
        if not prod or prod["status"] != "live":
            d.raise_to("never", "registry", f"product {args.get('product_id')!r} is not live")
            return
        if (prod.get("delivery_channel") or {}).get("kind") == "owner_manual":
            d.raise_to("never", "R8", f"{prod['id']} is delivered by the owner by hand: hand the team over")
        off = (self.store.get_control("paused_products", {}) or {}).get(prod["id"])
        if off:
            d.raise_to("never", "paused", f"the owner has paused {prod['id']}: \"{off['words'][:200]}\". Tell the customer that it is paused, and ask whether we shall order it as soon as it opens again")
        if self.held_order(pid):
            d.raise_to("never", "R8", f"they held their last order back and have not said yes again since: {self.held_order(pid)[:200]}")
        agreed = (self.store.pipe(pid or "") or {})
        if agreed.get("stage") == "pilot_signed" and agreed.get("product_id") not in (None, prod["id"]) and agreed["product_id"] in {p["id"] for p in self.reg.live_products()} and not self.also_wants(pid, prod["id"]):
            d.raise_to("never", "R8", f"they said yes to {agreed['product_id']}, not to {prod['id']}: order that one; if the record is wrong, correct it first (update_pipeline with product_id)")
        # another team's open order holds a place; this team's own (being placed right now) does not count against it
        active = self.store.one("SELECT COUNT(*) n FROM orders WHERE product_id=? AND prospect_id IS NOT ? AND state "
                                "NOT IN ('live','failed','cancelled')", prod["id"], pid)["n"]
        if active >= pilot_places(prod):
            d.raise_to("never", "R11", f"{active} pilot(s) already running; capacity is "
                                       f"{prod['capacity']['pilots_at_once']}")
        decider = args.get("decider_person_id")
        if not decider:
            d.raise_to("never", "R8", "no named contact who can decide")
        elif decider not in (self.market.get(pid or "") or {}):
            d.raise_to("never", "R8", f"{decider!r} is not a known person at {pid}")
        elif self.opted_out(pid, decider):
            if not self.work_wanted(pid, decider):
                d.raise_to("never", "R1", f"{decider} at {pid} asked not to be contacted")
            else:
                d.raise_to("wait_for_owner", "R1", f"{decider} signed and wants no more letters. Their last words: \"{self._last_words(pid, decider)}\". We read them as: the work goes on. If they mean something else, say no. Nothing is written to them; what they still have to hear, the owner's people tell them on the day")
        stage = (self.store.pipe(pid or "") or {}).get("stage")
        mine = self.store.order_of(pid or "", prod["id"])
        # (another product than the one that is ordered already; right before it goes out, its own row is there)
        second = stage == "pilot_ordered" and (not mine or mine["state"] in ("failed", "cancelled") or mine["state"] == "submitting" and bool(step.get("dispatch"))) and self.also_wants(pid, prod["id"])
        if stage == "pilot_ordered" and not second:
            o = mine or self.store.order_of(pid) or {}
            d.raise_to("never", "ordered", f"{pid}'s pilot is already ordered ({o.get('order_id')}, {o.get('state')}): do not "
                                           "order it again; if the customer is owed news, tell them the order's state")
        elif stage != "pilot_signed" and not second and not self.signature_stands(pid, stage) and not (step.get("owner_said_yes") and self.in_question(d, pid, stage)):
            d.raise_to("never", "R8", f"{pid} is {stage}: no signed pilot on record")
        else:
            said = self.wonders(pid)
            if said:
                d.raise_to("wait_for_owner", "R8", f"with their yes or since they wrote: \"{said[:240]}\": please read it before you approve")
            state = self.new_price_state(pid, prod)
            if state == "tell" and self.cheaper_now(pid, prod) and decider and self.opted_out(pid, decider):          # (nobody may write to them, and nobody has to agree to pay less)
                d.raise_to("wait_for_owner", "price", f"the pilot costs less now than when they signed; they are charged {float(prod['offer']['pilot']['price_usd']):g}. They want no letters, so please have your people tell them the lower price when they come")
            elif state:
                d.raise_to("never", "price", "they agreed to a higher pilot price: tell them the new, lower one; nobody has to say yes again to pay less, and the order follows when they have it"
                           if state == "tell" and self.cheaper_now(pid, prod) else "they agreed to the older pilot price: " + (
                    "tell them the new one and ask if they still want the pilot; order it only after they say yes"
                    if state == "tell" else "they were told the new one and have not said yes to it; the order "
                                            "follows when they say yes"))
            elif not self.pilot_price_read(pid, prod):
                d.raise_to("wait_for_owner", "price", f"no message of ours tells {pid} the pilot's price as it is now")
            if not state and not self.refusal_term_read(pid, prod):
                d.raise_to("wait_for_owner", "price", f"{pid} was not told yet that a change they refuse may not be kept or used")
        self._wants_the_owners_yes(d, pid, "order_pilot", prod["id"])
        last = self.store.one("SELECT MAX(at) at FROM messages WHERE direction='in' AND prospect_id=?", pid)
        d.raise_to("wait_for_owner", "R8", "pilot orders wait for the owner" + (
            f"; their last message is of day {last['at'] / 86400:.1f}" if last and last["at"] is not None else ""))
