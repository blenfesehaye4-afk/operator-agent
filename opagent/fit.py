"""Reading a public profile against a product's fit and unfit signs, for the rule-based stand-in model (G8).

The words come from the product entry, not from here: `delivers.sign_terms` lists, for each sign, the groups of
terms that count as that sign (every group must be met; a group is met by any of its terms). This module only
normalises text the same way on both sides and applies three general rules:

  stems      lower case, hyphens and slashes as spaces, simple plural/verb endings removed ("fixes" = "fix",
             "tested" = "test"); a term ending in '*' matches any ending ("outsourc*")
  negation   a term with "no / not / without / lack / never / n't / zero" shortly before it, in the same clause,
             is evidence AGAINST the sign, not for it ("no test suite")
  numbers    a sign with `at_least: N` is met only by a number >= N just before one of its first group's terms
             ("35 open tickets"); a smaller number is evidence against; no number leaves the sign unknown

Each sign comes out met, against or unknown. A sign with no `sign_terms` entry falls back to its own words.
A language model reads the signs themselves; this is only how the stand-in reads them.
"""
from __future__ import annotations

import re

NEGATORS = {"no", "not", "without", "lack", "lacks", "lacking", "never", "none", "zero", "nor", "n't", "neither",
            "isn't", "aren't", "don't", "doesn't", "haven't", "hasn't"}
NUMBER_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
                "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
                "dozen": 12, "dozens": 24, "hundred": 100, "hundreds": 200, "thousand": 1000, "thousands": 2000}
STOP = {"with", "that", "have", "team", "work", "small", "someone", "needs", "wants", "or", "and", "a", "an", "the",
        "of", "for", "but", "to", "who", "can", "per", "an", "no"}
WINDOW = 3          # tokens before a term in which a negator or a number counts


def stem(w: str) -> str:
    """A very small stemmer, applied the same way to profile words and registry terms."""
    w = w.lower().strip("'")
    if len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"
    elif len(w) > 4 and w.endswith("es") and w[-3] in "sxz" or w.endswith(("ches", "shes")):
        w = w[:-2]
    elif len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us")) and not (len(w) > 4 and w.endswith("is")):
        w = w[:-1]
    if len(w) > 5 and w.endswith("ing"):
        w = w[:-3]
    elif len(w) > 4 and w.endswith("ed"):
        w = w[:-2]
    if len(w) > 3 and w.endswith("e"):
        w = w[:-1]
    return w


def tokens(text: str) -> list[str]:
    """Words and clause marks ('|'), stemmed. Numbers stay as written."""
    t = re.sub(r"(?<=\w)\.(?=\w)", " ", (text or "").lower().replace("-", " ").replace("/", " ").replace("’", "'"))
    out = []
    for m in re.finditer(r"\d+\+?|[a-z]+(?:'[a-z]+)?|[.;:!?()]|,", t):
        x = m.group(0)
        out.append("|" if x in ".;:!?()" else ("," if x == "," else (x if x[0].isdigit() else stem(x))))
    return out


def _term_tokens(term: str) -> list[tuple[str, bool]]:
    """A registry term -> [(stemmed token, is_prefix)]."""
    out = []
    for w in re.findall(r"[a-z0-9]+\*?|'[a-z]+", term.lower().replace("-", " ").replace("/", " ")):
        if w.endswith("*"):
            out.append((stem(w[:-1]), True))     # stemmed too, so 'service*' meets 'services' (stem 'servic')
        else:
            out.append((w if w[0].isdigit() else stem(w), False))
    return out


def _find(term: str, toks: list[str]) -> list[int]:
    """Start positions of a term's token sequence in the profile's tokens."""
    tt = _term_tokens(term)
    if not tt:
        return []
    hits = []
    for i in range(len(toks) - len(tt) + 1):
        if all((toks[i + j].startswith(w) if pre else toks[i + j] == w) for j, (w, pre) in enumerate(tt)):
            hits.append(i)
    return hits


def _negated(toks: list[str], i: int) -> bool:
    for j in range(i - 1, max(-1, i - 1 - WINDOW), -1):
        if toks[j] in ("|",):
            return False
        if toks[j] in NEGATORS or toks[j].endswith("n't"):
            return True
    return False


def _number_before(toks: list[str], i: int) -> int | None:
    for j in range(i - 1, max(-1, i - 1 - WINDOW), -1):
        if toks[j] in ("|", ","):
            return None
        x = toks[j].rstrip("+")
        if x.isdigit():
            return int(x)
        if toks[j] in NUMBER_WORDS:
            return NUMBER_WORDS[toks[j]]
    return None


def _group(terms: list[str], toks: list[str]) -> tuple[str, list[int]]:
    """-> ('pos' | 'neg' | 'missing', positions of the positive occurrences)."""
    pos, neg = [], 0
    for term in terms:
        for i in _find(term, toks):
            (neg := neg + 1) if _negated(toks, i) else pos.append(i)
    return ("pos" if pos else "neg" if neg else "missing"), pos


def judge_sign(sign: str, entry: dict | None, toks: list[str]) -> tuple[str, str]:
    """One sign against a profile -> ('met' | 'against' | 'unknown', what was seen)."""
    if not entry:                                   # no terms in the registry: the sign's own words
        words = [w for w in re.findall(r"[a-z]{4,}", sign.lower()) if w not in STOP]
        entry = {"groups": [[w] for w in words]}
        need = max(1, len(words) // 2)
        found = [w for w in words if _group([w], toks)[0] == "pos"]
        return ("met", ", ".join(found)) if len(found) >= need else ("unknown", "")
    groups = entry.get("groups") or []
    states = [_group(g, toks) for g in groups]
    if any(st == "neg" for st, _ in states):
        return "against", "negated: " + "; ".join(g[0] for g, (st, _) in zip(groups, states) if st == "neg")
    if not all(st == "pos" for st, _ in states):
        return "unknown", ""
    n_min = entry.get("at_least")
    if n_min:
        nums = [x for i in states[0][1] if (x := _number_before(toks, i)) is not None]
        if not nums:
            return "unknown", "no number given"
        return ("met", f"{max(nums)} >= {n_min}") if max(nums) >= n_min else ("against", f"{max(nums)} < {n_min}")
    return "met", ""


def asks_about(terms: list[str], text: str) -> bool:
    """Does one of the text's questions use one of these terms? (a limit's `asks` words, read like a sign's terms)"""
    questions = [q for q in re.split(r"(?<=[.!?])\s+|\n+", text or "") if q.rstrip().endswith("?")]
    return any(_find(t, tokens(q)) for q in questions for t in terms)


def read_profile(product: dict, profile: str) -> dict:
    """A product's fit and unfit signs against a profile -> {met, against, unfit, unknown} (lists of signs)."""
    toks = tokens(profile)
    terms = {t["sign"]: t for t in (product["delivers"].get("sign_terms") or [])}
    out = {"met": [], "against": [], "unfit": [], "unknown": []}
    for s in product["delivers"]["fit_signs"]:
        state, _ = judge_sign(s, terms.get(s), toks)
        out[state].append(s)
    for s in product["delivers"].get("unfit_signs", []):
        state, _ = judge_sign(s, terms.get(s), toks)
        if state == "met":
            out["unfit"].append(s)
    return out
