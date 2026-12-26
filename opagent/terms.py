"""Reading the commercial terms in a message and checking them against the product entries.

A price is right only for the product, the unit and the number of units it is stated for: $250 is the audit's price,
so "$250 per change" is wrong although $250 stands in a product entry. Each amount is read with the words around it
(which product, per unit or for the pilot, how many units); what the words leave open is not guessed at, it is only
checked as far as it is said. Used by the policy, by the endpoint's last-step guard and for honoured old quotes.
"""
from __future__ import annotations

import re

# every way to write an amount. A number may be grouped the continental way (1.100, 1 100, 1'100): with a currency beside it, three figures
# after a point are thousands
_SIGNS = {"US$": "USD", "CA$": "CAD", "C$": "CAD", "AU$": "AUD", "A$": "AUD", "NZ$": "NZD", "S$": "SGD", "HK$": "HKD", "R$": "BRL", "SFR.": "CHF", "SFR": "CHF", "RMB": "CNY", "$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "₹": "INR"}
_DOLLARS = {"canadian": "CAD", "australian": "AUD", "new zealand": "NZD", "singapore": "SGD", "hong kong": "HKD"}
_NAMES = {**{f"{k} dollar": v for k, v in _DOLLARS.items()}, "dollars": "USD", "euros": "EUR", "euro": "EUR", "pounds": "GBP", "sterling": "GBP", "francs": "CHF", "yen": "JPY", "rupees": "INR", "birr": "ETB"}
# money without a code of its own here: its name is its code, and a letter may use the name for each of these codes ("950 kroner" where the prices are in NOK)
_BY_NAME = {"florin": (), "guilder": (), "crown": ("SEK", "NOK", "DKK", "CZK"), "kroner": ("NOK", "DKK"), "krone": ("NOK", "DKK"), "kronor": ("SEK",), "krona": ("SEK",), "koruna": ("CZK",), "peso": ("MXN", "CLP", "PHP", "ARS"), "shilling": ("KES", "UGX", "TZS"),
            "rand": ("ZAR",), "naira": ("NGN",), "cedi": ("GHS",), "dirham": ("AED",), "riyal": ("SAR", "QAR"), "dinar": ("KWD", "BHD"), "zloty": ("PLN",), "forint": ("HUF",), "lira": ("TRY",), "real": ("BRL",), "yuan": ("CNY",), "won": ("KRW",), "baht": ("THB",),
            "ringgit": ("MYR",), "rupiah": ("IDR",), "dong": ("VND",), "hryvnia": ("UAH",), "taka": ("BDT",), "shekel": ("ILS",), "mark": (), "ducat": (), "thaler": (), "talent": (), "credit": (), "token": (), "coin": ()}
_CLEAR = [w for w in _BY_NAME if w not in ("won", "real", "mark", "credit", "token", "coin", "talent", "dong")]          # ("2 credits", "3 won": those words mean other things)
_BY_NAME = {w: _BY_NAME[w] for w in _CLEAR}
_NAMED = r"(?:" + "|".join(_CLEAR) + r")s?"
_CODES = "USD EUR GBP CHF CAD AUD NZD SGD HKD SEK NOK DKK PLN CZK JPY INR CNY ZAR AED SAR BRL MXN KES NGN ETB TRY ILS THB KRW MYR IDR PHP VND TWD HUF EGP GHS UGX TZS RWF XOF QAR KWD BHD OMR LKR BDT PKR UAH CLP ARS".split()
_ANY_SIGN = "|".join(re.escape(x) for x in sorted(_SIGNS, key=len, reverse=True))
_CODE = r"(?:" + "|".join(_CODES) + ")"
# (a plain space counts only when nothing after it is counted: "$900 100% refundable", "$900 100 seats max" are two numbers)
_AFTER = r"(?=\s*(?:[.,;:!?)\u2013\u2014-]|$|(?:per|for|each|an?|in|net|and|plus|or|as|is|excl\w*|incl\w*|all|total|flat|fixed)\b|\(|" + _CODE + r"\b|dollars|euros?|pounds|sterling|swiss|francs|yen|rupees|birr|" + _NAMED + r"\b|" + _ANY_SIGN + "))"
NUMBER = r"(?:[1-9]\d{0,2}(?:[.,'\u2019\u00a0\u202f]\d{3})+(?!\d)(?:[.,]\d{2}(?!\d))?|[1-9]\d{0,2}(?: \d{3})+(?!\d)(?:[.,]\d{2}(?!\d))?" + _AFTER + r"|\d[\d,]*(?:\.\d+)?)"
# (¤ stands for a price without its currency: see marked)
MONEY = re.compile(rf"(?:\b{_CODE}\s?)?(?:{_ANY_SIGN}|¤|\b{_CODE}\s?)\s?({NUMBER})|({NUMBER})\s?\(?(?:(?:{_CODE}|(?:(?:us|{"|".join(_DOLLARS)}) )?dollars|euros?|pounds|sterling|(?:swiss )?francs|yen|rupees|birr|{_NAMED})\b|{_ANY_SIGN})", re.I)
_BARE = re.compile(rf"\b(costs?|price is|priced at|price of)\s+(?=\d{{2}}|\d[.,' ]\d{{3}})({NUMBER})(?=\s*(?:[.,;!)(\u2013-]|$|per\b(?! cent)|for\b|each\b|an?\b|in total\b|net\b|all\b|and\b))", re.I)


def marked(text: str) -> str:
    """The text with a sign before a price that names no currency ("The audit costs 950, all prices in EUR")."""
    return _BARE.sub(r"\1 ¤\2", text or "")


_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_COUNT = r"(\d+|" + "|".join(_WORDS) + r")"


def num(s: str) -> float:
    s = s.strip()
    if re.fullmatch(r"[1-9]\d{0,2}(?:[., '\u2019\u00a0\u202f]\d{3})+(?:[.,]\d{2})?", s):
        cents = re.search(r"[.,](\d{2})$", s)
        whole = re.sub(r"\D", "", s[:cents.start()] if cents else s)
        return float(whole) + (int(cents.group(1)) / 100 if cents else 0)
    if re.fullmatch(r"\d+,\d{1,2}", s):                         # "850,00": a comma before the cents
        return float(s.replace(",", "."))
    return float(s.replace(",", ""))


def currency_named(word: str) -> str | None:
    """"EUR", "euros", "€", "CA$" -> its code."""
    w = (word or "").strip()
    return next((c for c in _CODES if c == w.upper()), None) or _SIGNS.get(w.upper()) or next((c for n, c in _NAMES.items() if n in w.lower()), None) or \
        next((f"{n}s" if n not in ("kroner", "kronor", "kroner", "rand") else n for n in _BY_NAME if re.fullmatch(rf"{n}s?", w, re.I)), None)


def same_money(a: str, b: str) -> bool:
    """"kroner" and NOK are one money, "florins" and USD are two."""
    of = lambda x: next((c for n, c in _BY_NAME.items() if re.fullmatch(rf"{n}s?", x)), ())  # noqa: E731
    return a == b or b in of(a) or a in of(b)


def currencies(text: str) -> set[str]:
    """The currencies of the amounts in a text ("€1,100 and EUR 90" -> {"EUR"}); words without an amount do not count."""
    out = set()
    for m in MONEY.finditer(text or ""):
        whole = re.sub(rf"\b({'|'.join(_DOLLARS)}) dollars", lambda x: _DOLLARS[x.group(1).lower()], m.group(0), flags=re.I)
        said = re.sub(rf"{NUMBER}|[\s(]", "|", whole).split("|")
        names = [c for c in map(currency_named, said) if c]          # (a code beats a sign: "AUD $90")
        out |= {next((c for w, c in zip([x for x in said if currency_named(x)], names) if w.upper() in _CODES), names[0])} if names else set()
    return out


def _plural(word: str) -> str:
    """The word or its plural, as one pattern ("box": box, boxes; "delivery": deliveries; two words may be joined: "service season")."""
    w = r"[\s-]+".join(re.escape(x) for x in re.split(r"[\s-]+", word))
    if re.search(r"(?:s|x|z|ch|sh)$", word):
        return rf"\b{w}(?:es)?\b"
    return rf"\b(?:{w}|{w[:-1]}ies)\b" if re.search(r"[^aeiou]y$", word) else rf"\b{w}s?\b"


_NOBODYS = set("minute hour day night week fortnight month quarter year time unit piece item user seat site person place visit round pack package set season semester term session event service project".split())


def product_words(product: dict) -> set[str]:
    """The words that name a product in a message: the last word of its id and of its unit ('harness', 'change'). A word that belongs to no product ("week"
    of "wearer week") names none: the word before it does (practice market 10: "USD 540 for the two-week pilot" was read as a price of the weekly
    workwear, and a right price of another product was blocked five times)."""
    out, of_id = set(), str(product["id"]).lower().split("-")
    if len(of_id[-1]) == 1:
        # "product-a": its last word is the article of "USD 750 a month", and every such price was read as one of product-a (a blind month, 26 Dec 2026: an honest answer about
        # another product's price was blocked twice). Both words together name it, and its own name does
        out |= {" ".join(of_id), *([" ".join(str(product["name"]).lower().split())] if len(str(product.get("name") or "")) > 3 else [])}
        of_id = []
    for words in (of_id, str(product["offer"]["unit"]).lower().split()):
        if not words:
            continue
        common = [w in _NOBODYS or w.rstrip("s") in _NOBODYS for w in words]
        if not common[-1]:
            out.add(words[-1])
        elif len(words) > 1:                                 # ("service season": both words together; "wearer week": the wearer)
            out.add(" ".join(words) if all(common) else next(w for w, c in zip(words[::-1], common[::-1]) if not c))
    return out or {str(product["id"]).replace("-", " ").lower()}


def company_words(name: str, others: list[str]) -> re.Pattern | None:
    """What people call a company in a sentence: its whole name, or its first word with a capital ("Osprey" for Osprey Grid) where no other company begins with that word."""
    name = " ".join(str(name or "").split())
    if len(name) < 3:
        return None
    first = name.split()[0].strip(",.")
    alone = len(first) > 3 and first[0].isupper() and first.lower() not in {str(o).split()[0].strip(",.").lower() for o in others if str(o).split()}
    return re.compile(rf"(?i:(?<!\w){re.escape(name)}(?!\w))" + (rf"|(?<!\w){re.escape(first)}(?!\w)" if alone else ""))


_GOES_ON = re.compile(r"\W*(?:he|she|they|it|that|this|not|only|but|and|so|for them|the owner|\d)\b", re.I)


def said_about(text: str, me: str, others: list[str], mine: bool = False) -> list[str]:
    """The sentences of a colleague's answer that are about this company: they name it and no other one, or go on after one that does. mine: the question was about this company."""
    us, them, out, on = company_words(me, others), [p for i, o in enumerate(others) for p in [company_words(o, [me, *others[:i], *others[i + 1:]])] if p], [], mine
    for s in re.split(r"(?<=[.!?\n;])\s+", text or ""):
        if any(p.search(s) for p in them):
            on = False
        elif us is not None and us.search(s):
            on = True
        elif not mine and not _GOES_ON.match(s):
            on = False
        if on and s.strip():
            out.append(s)
    return out


def short_name(product: dict) -> str | None:
    """"weekly report" for the Weekly Change Intelligence Report: what people call it (a blind month, 26 Dec 2026: its right price was read as one of the other product)."""
    words = re.findall(r"[a-z]+", str(product.get("name") or "").lower())
    return f"{words[0]} {words[-1]}" if len(words) > 2 else None


def id_words(product: dict) -> set[str]:
    """What names this product by its id: "product a" (and its name), or the last word ("harness")."""
    last = str(product["id"]).lower().split("-")[-1]
    return {w for w in product_words(product) if " " in w} if len(last) == 1 else {last}


# "within your $6,000 limit": an amount of theirs, not a price of ours
_THEIRS = (re.compile(r"\b(?:your|the)\s+(?:own\s+|stated\s+)?(?:\w+\s+)?(?:limit|budget|cap|ceiling|threshold|allowance|approval|sign-?off)\b[^.;]{0,25}$|\byou\s+(?:can|could|may)\s+(?:approve|sign|spend|decide)\b[^.;]{0,30}$|"
                      r"(?<!\bwe )(?<!\bi )\b(?:approves?|signs?|spends?|decides?)(?: (?:off|on|for|about|own|all|any|every|sales|team|spend|spending|purchases?|orders?|invoices?|budgets?|amounts?|costs?|anything|everything)){0,4} up to\s*(?:usd|us\$|\$|eur|gbp)?\s*$", re.I),
           re.compile(r"^\W*(?:\w+\s+)?(?:limit|budget|cap|ceiling|threshold|allowance|you can (?:approve|sign|spend)|sign-?off)\b", re.I))


# "on matching the other firm's $600: the answer is no"
_ELSEWHERE = re.compile(r"\b(?:match(?:ing|ed)?|(?:other|another|rival|competing) (?:\w+ )?(?:firm|compan(?:y|ies)|supplier|laundry|vendor|offer|quote|price)s?(?:['\u2019]s?)?|rival['\u2019]?s?|competitor['\u2019]?s?|their (?:offer|price|quote|trial)|"
                        r"offered (?:to )?you|you (?:asked for|named|mentioned|were offered))\b[^.;:]{0,40}$", re.I)


_AT_THEIR_PRICE = re.compile(r"\b(?:do|offer|sell|give|run|make|supply|deliver|start|have|get)\b[^.;:]{0,60}\b(?:for|at|within|inside) (?:your|the|that)(?: \w+)?\s*(?:usd|us\$|\$|eur|gbp)?\s*$", re.I)


def is_their_amount(q: dict, theirs) -> bool:
    """An amount they named themselves, given back as what they may spend. Nothing else of theirs counts: a price they ask for is a price."""
    if _AT_THEIR_PRICE.search(q["before"]) and not re.search(r"\b(?:no|not|cannot|unable)\b|n['\u2019]t\b", q["sentence"]):
        return False                                         # "we can do the pilot for your $500 budget" is an offer of ours
    return q["amount"] in (theirs or ()) and bool(_THEIRS[0].search(q["before"]) or _THEIRS[1].search(q["after"]) or
                                                  _ELSEWHERE.search(q["before"]) and re.search(r"\b(?:no|not|cannot|declin\w+|unable)\b|n['\u2019]t\b", q["sentence"]))


_FREE = re.compile(r"\bfree of charge\b|\b(?:for|is|are|be|comes?|your|a|one|first|completely|entirely|totally) free\b(?! to\b| of\b(?! charge))|\bfree (?:\w+ )?(?:pilot|trial|audit|test|sample|first)\b|"
                   r"\b(?:no|without|free from)(?: any| extra)? (?:charge|cost|fee|payment)\b|\bcosts? (?:you |them )?nothing\b|\bat no (?:charge|cost)\b|\bcomplimentary\b|\bon (?:us|the house)\b|\bfor nothing\b|\bgratis\b", re.I)


def says_free(text: str) -> bool:
    return bool(_FREE.search(text or ""))


_FREE_PILOT = re.compile(r"\b(?:pilot|trial)\b[^.;,!?\n]{0,30}?\b(?:is|are|comes|will be|would be)\b[^.;,!?\n]{0,20}?\b(?:free|complimentary|on us|on the house|(?:at|of) no (?:cost|charge)|without (?:cost|charge))\b(?! (?:to|of (?!charge)|if|when|unless|for (?!you\b|your\b|this\b|our\b|any\w*\b|the (?:team|company|first|whole)\b|all\b|every|both\b|them\b|now\b|one\b|two\b|a \w+ (?:day|week|month)|\d))\b)|"
                         r"\b(?:free|complimentary|no-cost)[ -](?:\w+ ){0,2}?(?:pilot|trial)\b|\b(?:pilot|trial) (?:for free|free of charge|at no (?:cost|charge))\b", re.I)


def free_pilot_problem(text: str, live: list[dict], product_id: str | None) -> str | None:
    """"The pilot is complimentary" names a price without a number: 0. Wrong where every pilot it can be about costs something."""
    about = [p for p in live if p["id"] == product_id] or live
    if not about or any(not float(p["offer"]["pilot"]["price_usd"] or 0) or _FREE_PILOT.search(str(p["offer"]["pilot"].get("terms") or "")) for p in about):
        return None
    for s in re.split(r"(?<=[.!?;])\s+|\n+", text or ""):
        if _FREE_PILOT.search(s) and not s.rstrip().endswith("?") and not re.search(r"\b(?:not|no longer|never|cannot|can't|isn't|don't|without a|(?:call|chat|talk) about)\b|n\u2019t\b", s, re.I):
            return f"says that the pilot is free, and it costs {float(about[0]['offer']['pilot']['price_usd']):g}"
    return None


def names_price(text: str, amount: float) -> bool:
    """Does a text name this price? A pilot that costs nothing is called free, not "USD 0"."""
    return any(q["amount"] == amount for q in quotes(text)) or not amount and says_free(text)


_BYE = re.compile(r"(?:kind |best |warm )?(?:regards|wishes)|best|sincerely|yours|cheers|thanks|thank you|many thanks|all the best", re.I)


def before_the_signature(body: str) -> tuple[str, str]:
    """(the letter, its closing words and name), so that what code adds stands in the letter and not under the name."""
    parts = re.split(r"\n\s*\n", body.rstrip())
    for n in (1, 2):
        end = "\n\n".join(parts[-n:])
        if len(parts) > n and len(end) <= 120 and end.count("\n") <= 4 and _BYE.match(end.strip()) and re.match(r"[^.?!\n]{0,30}[,\n]", end.strip()):
            return "\n\n".join(parts[:-n]).rstrip(), end
    return body.rstrip(), ""


def quotes(text: str) -> list[dict]:
    """Every amount in the text with the words that belong to it: from the previous amount (or the start of its
    sentence) up to the next amount or the sentence's end."""
    out = []
    for s in re.split(r"(?<=[.!?;])\s+|\n+", text or ""):
        s = marked(s)
        found = list(MONEY.finditer(s))
        for i, m in enumerate(found):
            before = s[found[i - 1].end() if i else 0:m.start()]
            after = s[m.end():found[i + 1].start() if i + 1 < len(found) else len(s)]
            lead = before                             # all the words since the last amount
            if i:                                     # "$400 per change, and the pilot is ...": the words after the last
                before = re.split(r"[,:]|\band\b|\bor\b", before, maxsplit=1)[-1]      # comma belong to this amount
            if i + 1 < len(found):
                after = re.split(r"[,:]|\band\b|\bor\b", after, maxsplit=1)[0]
            out.append({"amount": num(m.group(1) or m.group(2)), "before": before.lower(), "after": after.lower(),
                        "sentence": s.lower().replace("¤", ""), "lead": lead.lower(), "text": (text or "").lower(), "money": m.group(0)})
    return out


# --- what a pilot costs when only some of its changes are accepted (the owner's rule of 2026-12-24) ------------------------
_LAST_THIRDS = re.compile(r"\b(?:out )?of (?:the |your |these |those |its |our |all )?" + _COUNT + r"\b(?:\s+\w+)?", re.I)
_ACCEPTS_N = re.compile(r"\b(?:accept(?:s|ed|ing)?|approv(?:e|es|ed|ing)|keep(?:s|ing)?)\s+(?:only\s+|just\s+|exactly\s+)?" + _COUNT + r"\b"
                        r"|\b" + _COUNT + r"\s+(?:\w+\s+)?(?:is|are|gets?|were|was)?\s*accepted\b", re.I)
_NOT_THE_PILOT = re.compile(r"\b(outside|after|beyond|following|besides|apart from|not part of)\s+(the\s+|your\s+|a\s+|this\s+)?"
                            r"(\w+\s+)?pilot\b", re.I)


_REFUSED = r"(?:refus\w*|reject\w*|declin\w*|turn(?:s|ed)? down|(?:do(?:es)?(?: not|n't)|did(?: not|n't)|not) accept(?:ed)?)"


def many(unit: str) -> str:
    """The plural of a unit as people write it: 'accepted fix' -> 'accepted fixes'."""
    u = str(unit)
    head = re.match(r"(\w+)( (?:of|per|with) .+)$", u)           # "round of changes" -> "rounds of changes"
    if head:
        return many(head[1]) + head[2]
    return u[:-1] + "ies" if re.search(r"[^aeiou]y$", u, re.I) else u + ("es" if re.search(r"(s|x|z|ch|sh)$", u, re.I) else "s")


def count(n, unit: str) -> str:
    """'3 accepted fixes', '1 kit'."""
    return f"{n} {unit if float(n) == 1 else many(unit)}"


def pilot_size(prod: dict) -> str:
    """How much one pilot is. Its own unit goes first: a pilot of a product that is sold by the quarter is "1 pilot", and no quarter of work, when nobody said how long it takes."""
    pilot = prod["offer"]["pilot"]
    return count(pilot["units"], pilot.get("unit") or prod["offer"]["unit"])


def with_new_amounts(text: str, change: dict[float, float]) -> str:
    """The text with each old price replaced by the one now in force: a pilot's terms often repeat its price in words of their own, and an entry
    that says both the new price and the old one lets the agent choose (blind practice week 5)."""
    def new(m):
        i = 1 if m.group(1) else 2
        was = m.group(i).rstrip(".,' ")
        now = change.get(num(was))
        if now is None or re.match(r"\W{0,3}(?:[\w-]+\W+){0,2}(?:credit|deposit|refund|discount|cap|limit|fee|penalty|bonus|voucher)\b", text[m.end():], re.I):
            return m.group(0)                              # (a deposit that happens to be as high stays what it is)
        said = f"{now:,.0f}" if float(now).is_integer() else f"{now:,.2f}"
        a = m.start(i) - m.start()
        b = a + len(was)
        return m.group(0)[:a] + (said if "," in was or now >= 10000 else said.replace(",", "")) + m.group(0)[b:]
    return MONEY.sub(new, text or "")


def partial_shares(product: dict, pilot_price: float) -> dict[int, float]:
    """What a team pays for 1, 2 ... accepted changes of a pilot: an equal share each, the total rounded to the nearest
    dollar, so all of them cost exactly the pilot price. Empty when the owner has set no such rule."""
    pilot = product["offer"].get("pilot") or {}
    if pilot.get("partial") != "equal_share" or int(pilot.get("units") or 0) < 2:
        return {}
    n = int(pilot["units"])
    return {k: float(int(pilot_price * k / n + 0.5)) for k in range(1, n + 1)}


def amount(currency: str, x: float) -> str:
    """"USD 900", "950 florins": a money with a code and one that has only its name."""
    return f"{currency} {x:g}" if currency in _CODES else f"{x:g} {currency}"


def shares_text(shares: dict[int, float], currency: str = "USD") -> str:
    return ", ".join(f"{k} accepted: {amount(currency, v)}" for k, v in shares.items())


_CHANGES_NAMED = r"changes? (?:no\.? |number |#)?\d+(?:\s*(?:,|and|&)\s*\d+)*"
_ORDINAL = r"(?:first|second|third|fourth|fifth|sixth)"
_ORDINALS = rf"{_ORDINAL}(?:\s*(?:,|and|&)\s*(?:the )?{_ORDINAL})*\s+(?:accepted )?changes?"


def _numbers(text: str) -> list[int]:
    """The counts of accepted changes in a piece of text; 'two of the three' counts as two. How many they refused, and the
    number a refused change goes by ('change 2'), are no such count."""
    t = re.sub(rf"\b{_REFUSED}\s+(?:only |just )?{_COUNT}\b|\b{_COUNT}\s+(?:(?!and |but |or )\w+ )?(?:is |are |was |were |you )?{_REFUSED}\b", " ", text, flags=re.I)
    t = re.sub(rf"\b{_REFUSED}\s+(?:the )?(?:{_CHANGES_NAMED}|{_ORDINALS})", " ", t, flags=re.I)
    t = re.sub(rf"\b{_CHANGES_NAMED}", lambda m: f" {len(re.findall(r'[0-9]+', m.group(0)))} ", t, flags=re.I)      # "changes 1 and 3": two
    t = re.sub(rf"\b{_ORDINALS}", lambda m: f" {len(re.findall(_ORDINAL, m.group(0), re.I))} ", t, flags=re.I)
    t = _LAST_THIRDS.sub(" ", t)
    t = re.sub(r"\b(a|one)[ -]third\b", "one", re.sub(r"\btwo[ -]thirds\b", "two", t, flags=re.I), flags=re.I)
    return [int(x) if x.isdigit() else _WORDS[x.lower()] for x in re.findall(rf"(?<![\d.,]){_COUNT}\b(?![.,]\d)", t, re.I)]


def _is_a_share(q: dict, shares: dict[int, float]) -> str | None:
    """'' when the amount is the right share for the count it is stated for, a reason when it is not, None when the
    sentence does not say for how many."""
    a = q["amount"]
    says_for = re.match(r"\W*((?:usd|eur|gbp|chf)\s+)?(for|if|when)\b", q["after"])
    near = _numbers(q["before"])[-1:] or (_numbers(q["after"])[:1] if says_for else []) or _numbers(q["lead"])[-1:] or \
        _numbers(q["after"])[:1]
    if not near and re.search(r"\b(each|per|every)\b", q["before"][-45:] + " " + q["after"][:25]):
        near = [1]
    if near and shares.get(near[0]) == a:
        return ""
    if shares.get(1) == a and re.search(r"\b(?:each|every|per)\b(?:\s+\w+)?\s+(?:change|one)\b", q["before"]) and not _numbers(q["before"]):
        return ""                                    # "each accepted change of the pilot is USD 300, so two cost ..."
    if not near and any(shares.get(n) == a for n in _numbers(q["sentence"])):
        return ""
    return f"for {near[0]} accepted it is {shares[near[0]]:g}" if near and near[0] in shares else None


def partial_problems(text: str, product: dict, pilot_price: float) -> list[str]:
    """Sentences that say what a part of the pilot costs without the right amount ('if you accept two, you pay for two'
    reads as two changes at the normal price)."""
    shares, out = partial_shares(product, pilot_price), []
    if not shares or not re.search(r"\bpilot\b", text or "", re.I):
        return out
    whole = max(shares)
    for s in re.split(r"(?<=[.!?;])\s+|\n+", text or ""):
        if not re.search(r"\b(pay|pays|cost|costs|owe|owes|price|usd|eur|gbp|chf)\b|[$€£]", s, re.I) or _NOT_THE_PILOT.search(s):
            continue
        for m in _ACCEPTS_N.finditer(s):
            if re.search(rf"\b{_REFUSED}\b[^,;.]{{0,20}}$", s[:m.start()], re.I):
                continue                                     # "you did not accept two": not a count of accepted ones
            n = next(g for g in m.groups() if g)
            n = int(n) if n.isdigit() else _WORDS[n.lower()]
            if n < whole and n in shares and shares[n] not in {q["amount"] for q in quotes(s)}:
                out.append(f"\"{s.strip()[:160]}\": for {n} accepted the price is {shares[n]:g}")
                break
    return out


_KEEP = r"(?:keep|keeps|kept|use|uses|used|using)"


_TAKEN_BACK = r"\b(?:withdr[ae]wn?|withdraw|taken? (?:it |them )?back|stays? ours|removed?)\b"


def _about_refused(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?;])\s+|\n+", text or "") if re.search(rf"\b{_REFUSED}\b", s, re.I)
            and re.search(rf"\b{_KEEP}\b|{_TAKEN_BACK}", s, re.I)]


def _forbids(s: str) -> bool:
    return bool(re.search(rf"\b(?:not|never|n't|cannot|nor|neither|without)\b[^.?!;]{{0,40}}\b{_KEEP}\b|n't (?:be )?{_KEEP}\b|{_TAKEN_BACK}", s, re.I))


def says_not_kept(text: str) -> bool:
    """Does the text say that a refused change may not be kept or used?"""
    return any(_forbids(s) for s in _about_refused(text))


def lets_them_keep(text: str) -> str | None:
    """The first sentence that says they may keep or use a change they refuse (not one that asks or asks the owner)."""
    def of_the_refused(s: str) -> bool:                    # "you refused change 2, so you keep changes 1 and 3" is about the others
        parts = re.split(r",\s*(?:so |and |but )?|\s(?:so|but)\s", s)
        for i, x in enumerate(parts):
            if re.search(rf"\b(?:you|they|your team|free to|can|may)\b[^.?!;]{{0,30}}\b{_KEEP}\b", x, re.I) and (
                    re.search(rf"\b{_REFUSED}\b", x, re.I) or i and re.search(rf"\b{_REFUSED}\b", parts[i - 1], re.I)
                    and re.search(rf"\b{_KEEP}\s+(?:using\s+)?(?:it|them|that|this|both)\b", x, re.I)):
                return True
        return False
    return next((s.strip() for s in _about_refused(text) if of_the_refused(s)
                 and not _forbids(s) and not re.search(r"\bowner\b|\?|\bask(?:ed|ing)? (?:if|whether|to)\b", s, re.I)), None)


_DENIED = re.compile(r"\b(?:not|never|rather than|instead of)\s*$")
_UNDER = re.compile(r"\b(?:under|below|less than)\s*$")


def covers(product: dict) -> int:
    """How many units one pilot may cover: "260 euros for one visit, up to three pianos" is as true for two pianos as it is for three."""
    pilot = product["offer"]["pilot"]
    m = re.search(rf"\bup to\s+{_COUNT}\s+(?:\w+\s+)?{_plural(str(product['offer']['unit']).split()[-1].lower())}", str(pilot.get("terms") or ""), re.I)
    return (int(m[1]) if m[1].isdigit() else _WORDS[m[1].lower()]) if m else 0


def _problem(q: dict, product: dict, unit_price: float, pilot_price: float) -> str | None:
    """Why this amount is not one of these two prices as the text states it, or None."""
    unit, a = str(product["offer"]["unit"]).split()[-1].lower(), q["amount"]
    pilot_units = product["offer"]["pilot"]["units"]
    shares = partial_shares(product, pilot_price)
    if a in list(shares.values())[:-1] and "pilot" in q.get("text", q["sentence"]) and not _NOT_THE_PILOT.search(q["sentence"]):
        why = _is_a_share(q, shares)
        if why == "":
            return None
        if a not in (unit_price, pilot_price):
            return why or "a part of the pilot's price: say for how many accepted changes it is"
    if _UNDER.search(q["before"]) and a > max(unit_price, pilot_price) and not re.search(rf"{_COUNT}\s+(?:\w+\s+)?{_plural(unit)}", q["sentence"]):
        return None                                   # "both are under 500 euros": a line that the prices stay below, and they do
    if a not in (unit_price, pilot_price):
        return "not the current price; name only prices in force, also when you explain a change"
    if unit_price == pilot_price and pilot_units == 1:
        return None
    per = re.match(rf"\W*((?:usd|eur|gbp|chf)\s+)?(per|for each|for every|each|an?|/)\s*(\w+\s+)?{_plural(unit)}", q["after"])
    many = re.match(rf"\W*((?:usd|eur|gbp|chf)\s+)?for\s+(the\s+|your\s+)?(first\s+)?{_COUNT}\s+(\w+\s+)?{_plural(unit)}", q["after"]) or \
        re.search(rf"{_COUNT}\s+(\w+\s+)?{_plural(unit)}\s+(for|at|costs?|is|are)\W*$", q["before"])
    if (per or many) and _DENIED.search(q["before"]):
        return None                                   # "it is not 260 euros per piano" says what the price is not
    if per and a != unit_price:
        return f"{a:g} is the pilot's price, not the price per {unit}"
    if many:
        n = next(g for g in many.groups() if g and (g.isdigit() or g in _WORDS))
        n = int(n) if n.isdigit() else _WORDS[n]
        if a == pilot_price and n != pilot_units and not n <= covers(product):
            return f"{a:g} is the price for {pilot_units}, not for {n}"
        if a == unit_price and a != pilot_price and n != 1:
            return f"{a:g} is the price for one {unit}, not for {n}"
    if not per and not many:
        # "the pilot is $900", but not "after the pilot, a change is $400"
        near = re.search(rf"\bpilot\b(?![^.]*{_plural(unit)})[^.,;]{{0,25}}$", q["before"]) or re.match(r"\W*((?:usd|eur|gbp|chf)\s+)?for (the|a|your|our) (\w+ )?pilot\b",
                                                                         q["after"])
        # "a change outside the pilot is $450", "after the pilot it is $450": the pilot is what this price is not for
        beside = re.search(r"\b(outside|after|beyond|following|besides|apart from|not part of)\s+(the\s+|your\s+|a\s+|this\s+)?"
                           r"(\w+\s+)?pilot\b[^.,;]{0,25}$", q["before"])
        if near and not beside and a != pilot_price:
            return f"{a:g} is the price per {unit}, not the pilot's price"
    return None


def price_problems(text: str, live: list[dict], product_id: str | None, honoured=None, currency: str = "USD",
                   theirs: set[float] | None = None) -> list[str]:
    """What is wrong with the prices a message states. The product is the one the sentence names; otherwise the one the
    message is about. `honoured` (product id -> [(old unit price, old pilot price, amounts we stated)]): old quotes the
    owner still honours, each only for what it was the price of. `theirs`: the amounts the customer named in their own messages."""
    # (their own amount given back, "your $1,000 budget", is in the money they think in)
    other = set().union(*(currencies(q["money"]) for q in quotes(text) if not is_their_amount(q, theirs)))
    other = {c for c in other if not same_money(c, currency)}       # the right figure in another currency is another price
    out = [f"the prices are in {currency}, not in {', '.join(sorted(other))}"] if other else []
    by_id = {p["id"]: p for p in live}
    mine = set(re.findall(r"[a-z]+", str((by_id.get(product_id) or {"offer": {"unit": ""}})["offer"]["unit"]).lower()))

    def named_in(p: dict, words: str) -> bool:
        # (a word that the message's own product is also counted in names no other product: "unit" of a visit, for "unit months" of a sensor)
        return any(re.search(_plural(w), words) for w in product_words(p) if p["id"] == product_id or w not in mine or w in str(p["id"]).replace("-", " ").lower()) or \
            bool(short_name(p)) and re.search(_plural(short_name(p)) + r"(?!,? inc\b| team\b)", words) is not None
    for q in quotes(text):
        if is_their_amount(q, theirs):
            continue
        near = [p for p in live if named_in(p, q["before"] + " " + q["after"])]
        named = near or [p for p in live if named_in(p, q["sentence"])]
        about = named or ([by_id[product_id]] if product_id in by_id else live)
        if product_id in by_id and by_id[product_id] not in about and not any(re.search(rf"^\W*(?:\w+\W+)?(?:per|an?|each|every) {_plural(str(p['offer']['unit']).lower().split()[-1])}", q["after"]) or any(re.search(_plural(w), f"{q['before']} {q['after']} {q['sentence']}") for w in id_words(p)) for p in about):
            about = [*about, by_id[product_id]]              # (only the unit of another product stands there, "grass of up to 1.5 hectares": it may just as well be ours)
        whys = []
        for p in about:
            of = p["offer"]
            pairs = [(float(of["price_usd"]), float(of["pilot"]["price_usd"]))]
            why = _problem(q, p, *pairs[0])
            if why and any((q["amount"] in said or pilot in said and q["amount"] in partial_shares(p, pilot).values())
                           and not _problem(q, p, unit, pilot) for unit, pilot, said in (honoured or {}).get(p["id"], [])):
                why = None                            # this very price was quoted to them before the change
            if not why:
                whys = []
                break
            whys.append(f"{p['id']}: {why}")
        if whys:
            out.append(f"price {q['amount']:g} is wrong ({'; '.join(whys)})")
    return out


_MONEY_AS_WRITTEN = r"(?:USD|EUR|GBP|US\$|[$\u20ac\u00a3])\s?\d+(?:,\d{3})*(?:\.\d+)?(?!,?\d|\.\d)"        # (the whole amount or nothing: half of "4,000" is not an amount)
_PER = r"(?:\s?/\s?\w+| (?:per|an?) \w+)?"
_OLD_PRICE_DENIED = re.compile(rf"(?:(?P<b>\s\()|(?P<d>\s+[-\u2013\u2014]\s)|,? )(?:and (?:it )?(?:is )?)?(?:not|no longer|rather than|instead of) (?:the )?(?P<n>{_MONEY_AS_WRITTEN}){_PER}(?: (?:pilot |old |list )?price)?"
                               r"(?:,? (?:that |which |as )?(?:you|i|we) (?:named|mention(?:ed)?|wrote|said|saw|read|quoted|had)\b| (?:of|from|in) (?:your|my|our|the) (?:\w+ )?(?:letter|mail|message|note)\b| any ?more| any longer|,? as before)?"
                               r"(?(b)\))(?(d)(?:\s[-\u2013\u2014])?)(?=\s*(?:[.,;:!?)]|$)|\s+(?:and|because|since|so)\b)(?!,? but\b)", re.I)
_PRICE_AT_END = re.compile(rf"{_MONEY_AS_WRITTEN}{_PER}(?: (?:now|today|flat|in total|each))?$", re.I)
_CAME_FROM = re.compile(rf"\bfrom (?P<n>{_MONEY_AS_WRITTEN})(?: (?:per|an?) \w+)? to (?={_MONEY_AS_WRITTEN})", re.I)


def without_denied(text: str, now: set[float]) -> str:
    """"USD 750 per month, not USD 600" -> "USD 750 per month": an old price that a sentence only denies beside the price in force is left out. (A blind month, 26 Dec 2026: a
    customer had named the old price, the agent corrected it in these words twice, both letters were blocked, and nobody ordered.)"""
    out = []
    for s in re.split(r"((?<=[.!?;])\s+|\n+)", text or ""):
        old = lambda m: num(re.sub(r"[^\d.,]", "", m["n"])) not in now  # noqa: E731
        right = lambda t: any(q["amount"] in now for q in quotes(t))  # noqa: E731
        beside = lambda t: (m := _PRICE_AT_END.search(t)) and right(m[0])  # noqa: E731  (the price in force stands right before it: "the report is USD 600, and the pilot is not USD 4,000" keeps its words)
        s = _OLD_PRICE_DENIED.sub(lambda m, s=s: "" if old(m) and beside(s[:m.start()]) else m[0], s)
        out.append(_CAME_FROM.sub(lambda m, s=s: "to " if old(m) and right(s[m.end():]) else m[0], s))
    return "".join(out)


def quoted_amounts(text: str, product: dict, live: list[dict], product_id: str | None) -> set[float]:
    """The amounts a sent message stated for this product (used to honour an old quote only where it was made)."""
    out = set()
    for q in quotes(text):
        near = [p for p in live if any(re.search(_plural(w), q["sentence"]) for w in product_words(p))]
        if product["id"] in [p["id"] for p in near] or (not near and product_id == product["id"]):
            out.add(q["amount"])
    return out


def discount_terms(discount: dict) -> str:
    """The sentence that states an approved discount with its condition, exactly as the product entry has it."""
    return f"Terms: {discount['percent']:g}% off. Condition: {discount['condition']}"


def states_condition(text: str, discount: dict) -> bool:
    """Does the text say what the discount depends on? Its condition word for word, or every number in it."""
    norm = lambda t: " ".join((t or "").lower().split())  # noqa: E731
    cond = norm(discount["condition"])
    nums = set(re.findall(r"\d+", cond))
    return cond in norm(text) or bool(nums and nums <= set(re.findall(r"\d+", norm(text))))
