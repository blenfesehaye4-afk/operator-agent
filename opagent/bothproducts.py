"""One customer, two products: "First the pilot. Second the weekly report. Please make both orders." One order for a customer was all that the code knew, so the second one
was promised in a letter and never placed (a blind month, 26 Dec 2026). Words like these only say that somebody has to look: whether they ordered the second product too, the model reads
(operator_endpoint/closeread.py), and its quote has to stand in their letters. Patterns took "the weekly report can wait" for an order and "we want both" for none."""
from __future__ import annotations

import re

from . import terms

def names(product: dict) -> set[str]:
    name = " ".join(str(product.get("name") or "").lower().split())
    return {w for w in {*terms.product_words(product), name, name.split(" ")[-1] if name else "", str(product["id"]).replace("-", " ").lower()} if len(w) > 3}


def the_pilot(products: list[dict]) -> str | None:
    """The one product that is sold with a smaller first step of its own: "the pilot" in anybody's letter is that one. (Of a subscription the first order is just its first month.)"""
    own = [p["id"] for p in products if (((p.get("offer") or {}).get("pilot") or {}).get("price_usd") or 0) != (p.get("offer") or {}).get("price_usd")]
    return own[0] if len(own) == 1 else None


def may_want(letters: list[str], product: dict, others: list[dict]) -> bool:
    """A letter names the other product, or says "both". Nothing more is asked of its words: "please add the weekly report" has no "too" in it."""
    mine = names(product) - {w for p in others for w in names(p)}
    return any(re.search(r"\bboth\b", b or "", re.I) or any(re.search(terms._plural(w), b.lower()) for w in mine) for b in letters if b)
