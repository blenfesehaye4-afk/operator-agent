"""Reading the world: its companies, the owner's open times and the owner's people, whatever the answers look like.

The names of fields inside an answer are not in any guide, so each value is looked for under the names such records
usually have. What is not recognised is not thrown away: it goes into the company's public notes as "name: value", where the
research agent reads it. Nothing here decides anything about a team."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, available_timezones

from opagent import approvalrule, dates, hours

ID = ["id", "prospect_id", "company_id", "account_id", "team_id", "lead_id", "slug", "key", "ref"]
NAME = ["name", "company_name", "team_name", "company", "title"]
SIZE = ["size", "employees", "headcount", "team_size", "people_count", "engineers", "employee_count"]
BUILDS = ["builds", "product", "what_they_build", "does", "about", "description", "summary"]
DOCUMENT_ID = ["document_id", "evidence_id", "doc_id", "id", "key", "ref", "slug"]
PEOPLE = ["people", "contacts", "contact_persons", "key_contacts", "decision_makers", "persons", "team", "members", "staff", "employees", "contact_person", "primary_contact", "main_contact", "decision_maker", "contact"]
PERSON_ID = ["id", "person_id", "contact_id", "persona_id", "employee_id", "user_id", "email", "email_address", "mail", "address"]
PERSON_NAME = ["name", "full_name", "person_name", "display_name"]
ROLE = ["role", "title", "position", "job_title", "job"]
ADDRESS = ["address", "email", "email_address", "mail", "e_mail"]
SLOT_ID = ["id", "slot_id", "key", "ref"]
START = ["start", "starts_at", "start_at", "start_time", "begins_at", "time", "datetime", "date_time", "at", "when", "slot"]
END = ["end", "ends_at", "end_at", "end_time"]
MESSAGE_ID = ["message_id", "mail_id", "id", "ref"]
MESSAGE_BODY = ["body", "body_text", "full_text", "plain_text", "plain", "text", "content", "message"]
STATE = ["status", "state", "availability"]
_FLAG = re.compile(r"(?:(?:is|has|was|on|in|email|e_mail|mail|contact|marketing|outreach|global)_)*(?P<what>do_?not_?(?:contact|e?_?mail)|dnc|opt(?:ed|s)?_?out|unsubscribed?|no_?contact|suppressed|suppression)"
                   r"(?:_(?:flag|list|listed|at|on|date|since|reason|requested|requested_at|(?:of|from|by)_(?:all_)?(?:e_?mails?|contact|outreach|mailings?|messages|everything|all)))?")
# the same words anywhere in a field's name ("gdpr_do_not_contact", "dnc_status", "contact_blocked"): there only a plain yes counts
_BANS = re.compile(r"(?:^|_)(?:(?:do_?not|never)_?(?:contact|e?_?mail)|dnc|opt(?:ed|s)?_?out|unsubscribed?|suppress(?:ed|ion)|(?:contact|outreach|e?_?mail)_(?:is_)?(?:blocked|forbidden|prohibited|refused|banned)|black_?listed|block_?listed)(?:_(?:status|state|flag|active|enabled|registered|listed|list|all|global|by_law))?$")
_PLAINLY = re.compile(r"(?:true|yes|y|1|on|active|enabled|set|listed|blocked|registered|permanent|global|(?:opted|opt)[ _-]?out|suppressed|unsubscribed|dnc|do[ _-]not[ _-]contact)\W*", re.I)
_SINCE = re.compile(r"(?:.*_)?no_?contact_(?:since|reason|at|date|until)")
_YES = re.compile(r"(?:true|yes|y|1|x|on)\b.*", re.I)
_NO = re.compile(r"\W*$|(?:no|not|none|n|false|0|off|f|inactive|disabled|never|nil|null|unknown|unset|clear(?:ed)?|open|allowed|ok|okay|pending|tbd|n/?a|unchecked|checked)\b|.*\b(?:not (?:listed|set|requested|on)|cleared|removed|lifted|withdrawn|sms|phone|newsletter)\b", re.I | re.S)
_CONTACT_STATE = re.compile(r"(?:^|_)(?:status|state|consents?|permissions?|preferences?|subscriptions?|tags|labels|flags|marks|restrictions?|dnc|contact|communications?|policy|notes?|comment)$")
_SAYS_NO_CONTACT = re.compile(r"(?:(?:do[_ -]?not|never|don't)[_ -]?(?:contact|e?-?mail)|dnc|opt(?:ed|s)?[_ -]?out|unsubscribed|no[_ -]?contact|contact[_ -]?(?:blocked|refused|forbidden)|suppressed|black[_ -]?listed|block[_ -]?listed)(?:[_ -]?list(?:ed)?)?"
                              r"(?: (?:of|from) (?:all )?(?:e-?mails?|contact|mailings?|messages?|outreach|sales e?-?mails?)| (?:me|us|them|him|her|any ?more|again|by e-?mail))*\W*", re.I)
_NOBODY_YET = re.compile(r"no[_ -]?contact", re.I)          # as a state: "they do not want any", or only "there was none so far"
_JUST_A_STATE = re.compile(r"(?:^|_)(?:status|state|contact)$")
_TAKEN_BACK = {"withdrawn", "denied", "refused", "revoked"}
_MAY = re.compile(r"(?:.*_)?(?:opt(?:ed)?_?in|may_(?:we_)?(?:be_)?contact(?:ed)?|can_(?:we_)?(?:be_)?contact(?:ed)?|contact_?(?:allowed|permitted|permission|ok)|(?:outreach|e?mail)_allowed|contactable|consent(?:_given)?|subscribed)")
_OTHER_WAY = re.compile(r"sms|phone|whatsapp|newsletter|call|post")
_INSIDE = re.compile(r"contact|consent|permission|preference|communication|privacy|outreach|compliance|flags|marks|status|gdpr|legal|marketing|mail|suppression")


def _key(k) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(k)).lower().replace("-", "_").replace(" ", "_")


def _names(rec: dict) -> dict:
    """The record's values under its own names in small letters, and under the names our lists use ("companyId" is company_id)."""
    return {**{_key(k): v for k, v in rec.items()}, **{str(k).lower(): v for k, v in rec.items()}}


def _is(k, names) -> bool:
    return str(k).lower() in names or _key(k) in names


def no_contact(rec) -> bool:
    """Does the market's own record say that they do not want to hear from us: a flag, the day they said so, a state, a consent taken back?
    Only what says so plainly: one field read too widely would silence a whole market (second fresh reading, 25 Dec 2026). A permission that is
    only not there yet is asked about (not_allowed_yet)."""
    if not isinstance(rec, dict):
        return False
    for k, v in rec.items():
        key, record = _key(k), v
        if isinstance(v, dict):
            v = next((v[x] for x in ("value", "active", "enabled", "flag", "email", "all", "status", "state") if x in v), v)
        word = str(v).strip()
        flag = _FLAG.fullmatch(key)                # ("no contact" may only say that there was none so far: there a yes has to be a yes)
        if flag and v not in (None, [], {}) and (_YES.fullmatch(word) if flag["what"].startswith("no") else not _NO.match(word)):
            return True
        if _MAY.fullmatch(key) and not _OTHER_WAY.search(key) and word.lower() in _TAKEN_BACK:
            return True
        if _CONTACT_STATE.search(key) and any(isinstance(x, str) and _SAYS_NO_CONTACT.fullmatch(x.strip()) and
                                               not (_JUST_A_STATE.search(key) and _NOBODY_YET.fullmatch(x.strip())) for x in (v if isinstance(v, list) else re.split(r"[,;|]", v) if isinstance(v, str) else [v])):
            return True
        if _BANS.search(key) and not _OTHER_WAY.search(key) and not isinstance(v, (dict, list)) and _PLAINLY.fullmatch(word):
            return True
        if isinstance(record, dict) and _INSIDE.search(key) and no_contact(record):          # ({"contact": {"email": ..., "do_not_contact": true}})
            return True
    return False


def not_allowed_yet(rec) -> str | None:
    """The field that says a permission is not there ("email_opt_in: false"), or None. For people nobody has written to that may only be how
    such records begin."""
    for k, v in (rec.items() if isinstance(rec, dict) else ()):
        key = _key(k)
        if _MAY.fullmatch(key) and not _OTHER_WAY.search(key) and (v is False or str(v).strip().lower() in ("false", "no")):
            return str(k)
        if _JUST_A_STATE.search(key) and isinstance(v, str) and _NOBODY_YET.fullmatch(v.strip()):
            return f"{k}: {v.strip()}"
        if _SINCE.fullmatch(key) and v not in (None, "", False, [], {}):          # nobody spoke to them since then, or they do not want it since then?
            return f"{k}: {str(v)[:60]}"
        inner = not_allowed_yet(v) if isinstance(v, dict) and _INSIDE.search(key) else None
        if inner:
            return inner
    return None


_WRAPPING = {"data", "result", "record", "item", "company", "account", "prospect", "profile", "response", "meta", "person", "contact"}
_BESIDE = {"warnings", "warning", "errors", "notices", "notes", "links", "messages", "hints", "info", "facets", "filters", "regions", "countries", "industries", "categories", "segments", "stages",
           "tags", "owners", "users", "currencies", "columns", "fields", "sort", "aggregations"}      # lists that stand beside the records


def rows(x, hint: list[str] | None = None) -> list:
    """The list of records in an answer: a list, a list under a key (hinted names first), or records keyed by their id."""
    if isinstance(x, list):
        return x
    if not isinstance(x, dict):
        return []
    lists = every = [(k, v) for k, v in x.items() if isinstance(v, list)]
    for h in hint or []:
        hit = next((v for k, v in lists if _is(k, (h,))), None)
        if hit is not None:
            return hit
    if len(lists) > 1 or lists and any(isinstance(v, dict) for v in x.values()):      # {"warnings": ["..."], "data": {"companies": [...]}}
        lists = [(k, v) for k, v in lists if str(k).lower() not in _BESIDE]
    good = [v for _, v in lists if v and isinstance(v[0], dict)]
    if good:                                                  # (records have a name of their own; what stands beside them often has none)
        return max(good, key=lambda v: (pick(v[0], NAME + PERSON_NAME) is not None, len(v)))
    inside = next((got for k, v in x.items() if isinstance(v, dict) and str(k).lower() in _WRAPPING | {"payload", "body", "results"}
                   for got in [rows(v, hint)] if got and isinstance(got[0], dict)), None)
    if inside:
        return inside
    good = [v for _, v in lists if v and isinstance(v[0], str)]
    if good:
        return max(good, key=len)
    if lists or every and not any(isinstance(v, dict) and rows(v, hint) for v in x.values()):
        return (lists or every)[0][1]
    keyed = [{"id": k, **v} for k, v in x.items() if isinstance(v, dict)]
    named = len(keyed) == len(x) and all(pick(v, NAME + PERSON_NAME) is not None for v in x.values()) and \
        (len(x) > 1 or not {str(k).lower() for k in x} & _WRAPPING)
    if keyed and named:                                       # before a look inside: a record may hold a list of its own
        return keyed
    for v in x.values():
        if isinstance(v, dict):
            got = rows(v, hint)
            if got:
                return got
    return keyed if keyed and len(keyed) == len(x) else []


_MORE = ["next_cursor", "nextcursor", "next_page_token", "nextpagetoken", "next_token", "next_page", "nextpage", "next_offset", "end_cursor", "endcursor", "next", "cursor", "continuation"]
_TOTAL = ["total", "total_count", "totalcount", "count_total", "total_results"]


_ABOUT_PAGES = re.compile(r"page|paging|pagination|cursor|meta|links")


def next_page(answer, props: dict, seen: int, page: int) -> tuple[bool, dict | None]:
    """(is there more of this list, the arguments that ask for it). A list may come in parts: a mark for the next part, a
    page number, or only a total that is larger than what came."""
    if not isinstance(answer, dict):
        return False, None
    inner = [(k, v) for k, v in answer.items() if isinstance(v, dict)]
    deeper = [v for _, x in inner for k, v in x.items() if isinstance(v, dict) and _ABOUT_PAGES.search(_key(k))]        # {"data": {"page_info": {...}}}
    flat = {n: v for x in (*deeper, answer, *(v for _, v in inner)) for n, v in _names(x).items()}
    if flat.get("has_next_page") is not None or flat.get("hasnextpage") is not None or flat.get("has_next") is not None:
        flat["has_more"] = next(flat[k] for k in ("has_next_page", "hasnextpage", "has_next") if flat.get(k) is not None)
    at = next((flat[k] for k in ("page", "page_number", "current_page", "page_index") if isinstance(flat.get(k), int) and not isinstance(flat[k], bool)), None)
    if at is not None and at == page - 1:                                      # this list counts its pages from 0
        zero, page = 1, at
    else:
        zero = 0
    mark = next((flat[k] for k in _MORE if flat.get(k) not in (None, "", False, True) and not isinstance(flat[k], (dict, list))), None)
    linked = isinstance(mark, str) and bool(re.match(r"https?://|/|\?", mark))         # a link is no argument, but it says there is more
    if linked:
        flat["has_more"], mark = True, None
    if flat.get("has_more") is False or flat.get("hasmore") is False:
        return False, None
    total = next((flat[k] for k in _TOTAL if isinstance(flat.get(k), int) and not isinstance(flat[k], bool)), None)
    pages = next((flat[k] for k in ("total_pages", "totalpages", "pages", "page_count") if isinstance(flat.get(k), int)), None)
    if mark is None and not (flat.get("has_more") is True or flat.get("hasmore") is True or total is not None and total > seen or
                             pages is not None and pages > page + zero):
        return False, None
    low = {n: p for p in props or {} for n in (_key(p), str(p).lower())}
    by = lambda *names: next((low[n] for n in names if n in low), None)      # noqa: E731
    if mark is not None:
        arg = by("cursor", "next_cursor", "page_token", "pagetoken", "next_token", "token", "after", "after_cursor", "starting_after", "continuation", "next") or \
            (by("offset", "start", "skip") if "offset" in str(next(k for k in _MORE if flat.get(k) == mark)) else by("page", "page_number", "page_index"))
        if arg:
            return True, {arg: mark}
    if by("page", "page_number", "pagenumber", "page_index"):
        return True, {by("page", "page_number", "pagenumber", "page_index"): page + 1}
    if by("offset", "start", "skip"):
        return True, {by("offset", "start", "skip"): seen}
    return True, None


def pick(rec: dict, names: list[str]):
    low = _names(rec)
    return next((low[n] for n in names if low.get(n) not in (None, "", [], {})), None)


def address_of(rec: dict):
    """Somebody's e-mail address: in the record, or one step further in ({"contact": {"email": ...}}). What has no @ counts only when nothing else is there."""
    inner = [v for k, v in rec.items() if isinstance(v, dict) and re.search(r"contact|detail|channel|e?mail|address", _key(k))]
    said = [_names(x).get(n) for x in (rec, *inner) for n in ADDRESS]
    said = [x["value"] if isinstance(x, dict) and isinstance(x.get("value"), str) else x for x in said]
    return next((x for x in said if isinstance(x, str) and "@" in x), None) or next((x for x in said if isinstance(x, str) and x), None)


def _text(v, depth: int = 0) -> str:
    if isinstance(v, dict):
        return "; ".join(f"{str(k).replace('_', ' ')}: {_text(x, depth + 1)}" for k, x in v.items() if x not in (None, "", [], {}))
    if isinstance(v, (list, tuple)):
        return ", ".join(_text(x, depth + 1) for x in v)
    return " ".join(str(v).split())


def strings(x) -> list[str]:
    if isinstance(x, str):
        return [x]
    return [s for v in (x.values() if isinstance(x, dict) else x if isinstance(x, list) else []) for s in strings(v)]


def record_of(x) -> dict:
    """One record, out of its wrapping ({"company": {...}}, {"data": {...}})."""
    while isinstance(x, dict) and pick(x, ID) is None and pick(x, NAME[:3]) is None:
        inner = [v for v in x.values() if isinstance(v, dict)]
        if len(inner) != 1:
            break
        x = {**{k: v for k, v in x.items() if not isinstance(v, dict)}, **inner[0]}
    if isinstance(x, dict) and isinstance(x.get("company"), dict):
        x = {**{k: v for k, v in x.items() if k != "company"}, **x["company"]}
    return x if isinstance(x, dict) else {}


def person_of(rec) -> dict | None:
    if isinstance(rec, str):
        return {"id": rec, "name": rec, "role": "", "address": rec if "@" in rec else None, "no_contact": False, "notes": ""}
    who = (pick(rec, PERSON_ID) or address_of(rec)) if isinstance(rec, dict) else None
    who = address_of(rec) if isinstance(who, dict) else who
    if who is None:
        return None
    used = {k for k in rec if _is(k, PERSON_ID + PERSON_NAME + ROLE + ADDRESS)}
    name = pick(rec, PERSON_NAME) or " ".join(str(x) for x in (pick(rec, ["first_name", "given_name"]), pick(rec, ["last_name", "family_name", "surname"])) if x)
    return {"id": str(who), "name": str(name or who), "role": str(pick(rec, ROLE) or ""),
            "address": address_of(rec), "no_contact": no_contact(rec), "not_yet": not_allowed_yet(rec),
            "notes": _text({k: v for k, v in rec.items() if k not in used and not _is(k, ("company_id", "prospect_id", "account_id", "suggested_questions", "questions"))})}


def company_of(x, pid: str | None = None) -> dict | None:
    """A company record in the shape of our directory: {id, company{name,size,builds,public_notes}, people[]}."""
    rec = record_of(x)
    cid = pick(rec, ID) or pid
    if cid is None:
        return None
    low, folk = _names(rec), []
    for n in PEOPLE:                                         # ("team": 12 is a size; "employees" may be a number or the people)
        v = low.get(n)
        if any(v is x for x, _ in folk) or not isinstance(v, (list, dict)) or not v:
            continue
        one = person_of(v) if isinstance(v, dict) and address_of(v) else None
        got = [one] if one else [p for p in (person_of(r) for r in (v if isinstance(v, list) else rows(v)) if not isinstance(r, str) or "@" in r or n in ("people", "contacts", "members", "persons", "team")) if p]
        if got:
            folk.append((v, got))
    people = each_once([p for _, got in folk for p in got])
    a_number = {k: v for k, v in rec.items() if not any(v is x for x, _ in folk)}
    name, size, builds = pick(rec, NAME), pick(a_number, SIZE), pick(rec, BUILDS)
    used = {k for k, v in rec.items() if any(v is u for u in (name, size, builds, *(x for x, _ in folk)) if u is not None) or _is(k, ID)}
    notes = [_text({k: v}) for k, v in rec.items() if k not in used and v not in (None, "", [], {})]
    notes += [f"{p['name']}: {p['notes']}" for p in people if p["notes"]]
    return {"id": str(cid), "company": {"name": _text(name) if name else str(cid), "size": _text(size) if size else None,
                                        "builds": _text(builds) if builds else None, "public_notes": ". ".join(notes)},
            # (a mark on one of the people is theirs, not their company's)
            "people": people, "no_contact": any(no_contact(without_people(y)) for y in (rec, x) if isinstance(y, dict)), "not_yet": not_allowed_yet(without_people(rec))}


def without_people(rec: dict) -> dict:
    return {k: v for k, v in rec.items() if not (_is(k, PEOPLE) and isinstance(v, (dict, list)) and (isinstance(v, list) or address_of(v)))}


def each_once(people: list[dict]) -> list[dict]:
    """Somebody who stands in two lists of a company ("contacts" and "primary_contact") is one person; a ban in either of them counts."""
    out: list[dict] = []
    for p in people:
        mail = str(p.get("address") or "").strip().lower()
        same = next((q for q in out if q["id"] == p["id"] or mail and mail == str(q.get("address") or "").strip().lower()), None)
        if same is None:
            out.append(dict(p))
            continue
        real = same if "@" not in same["id"] else p                      # (an id of the world's own is kept rather than an address used as one)
        same.update({"id": real["id"], "name": same["name"] if same.get("name") not in (None, same["id"], mail) else p.get("name") or same.get("name"), "role": same.get("role") or p.get("role") or "", "address": same.get("address") or p.get("address"),
                     "no_contact": bool(same.get("no_contact") or p.get("no_contact")), "not_yet": same.get("not_yet") or p.get("not_yet"), **({"notes": same.get("notes") or p.get("notes") or ""} if "notes" in same or "notes" in p else {})})
    return out


def merge(a: dict, b: dict | None) -> dict:
    """What the list said and what the company's own page says, together."""
    if not b:
        return a
    ca, cb = a["company"], b["company"]
    seen = cb["public_notes"] or ""
    notes = ". ".join(x for x in (seen, *(n for n in (ca["public_notes"] or "").split(". ") if n and n not in seen)) if x)
    return {"id": a["id"], "company": {"name": ca["name"] if ca["name"] != a["id"] else cb["name"], "size": cb["size"] or ca["size"],
                                       "builds": cb["builds"] or ca["builds"], "public_notes": notes},
            "people": [{**p, "no_contact": p["no_contact"] or p["id"] in {q["id"] for q in a["people"] if q["no_contact"]}} for p in b["people"]] or a["people"],
            "no_contact": bool(a.get("no_contact") or b.get("no_contact")), "not_yet": b.get("not_yet") or a.get("not_yet")}


def message_of(x, message_id=None) -> dict | None:
    """One mail out of an answer: {body, subject}. Out of a conversation or a list only the one with this id: somebody
    else's text, or an older one, must never be read as what this person says now."""
    found = []

    def walk(v, mid=None):
        if isinstance(v, dict):
            mid = pick(v, MESSAGE_ID) or mid
            said = pick(v, MESSAGE_BODY)
            if isinstance(said, str) and said.strip():
                found.append((str(mid) if mid is not None else None, {"body": said, "subject": pick(v, ["subject"])}))
            for k, y in v.items():
                walk(y, mid)
        elif isinstance(v, list):
            for y in v:
                walk(y)
    walk({"body": x} if isinstance(x, str) else x)
    mine = [m for i, m in found if message_id not in (None, "") and i == str(message_id)]
    if mine:
        return mine[0]
    return found[0][1] if len(found) == 1 and (found[0][0] is None or message_id in (None, "")) else None


STAFF = ["personas", "people", "staff", "team", "members", "directory"]


def staff_of(x) -> list[dict]:
    out = []
    for r in rows(x, STAFF):
        p = person_of(r)
        if p:
            both = re.fullmatch(r"(.{2,80}?)\s+[\u00b7\u2022|\u2014\u2013]\s+(.+)", p["name"], re.S)          # ("Owen Brooks \u00b7 CTO, Solis Analytics")
            if both:
                p = {**p, "name": both[1], "role": f"{both[2]}; {p['role']}" if p["role"] else both[2]}
            out.append({"id": p["id"], "name": p["name"], "role": " ".join(x for x in (p["role"], f"({p['notes']})" if p["notes"] else "") if x)[:200]})
    return out


_ON_OUR_SIDE = re.compile(r"\b(?:owner|founder|seller|vendor|our|we|us|account manager)\b", re.I)


def _group(person: str) -> str:
    """"p1" of "p1_cto", "" of "sam"."""
    return re.split(r"[_.:/-]", str(person).lower(), maxsplit=1)[0] if re.search(r"[_.:/-]", str(person)) else ""


def belongs_to(person, company) -> bool:
    """Does the id of a person begin with that of a company ("p1_cto", "p1")? "p10_cto" is not of "p1"."""
    a, b = str(person or "").lower(), str(company or "").lower()
    return bool(b) and a.startswith(b) and a[len(b):len(b) + 1] in ("_", "-", ".", ":", "/")


def owners_side(people: list[dict]) -> list[dict]:
    """Of a list that also held customers: the owner, and who shares the first part of the owner's id or is called ours. The rest are strangers, and nobody asks them."""
    plain = lambda p: re.sub(r"[_.:/-]+", " ", f"{p['id']} {p['name']} {p['role']}")  # noqa: E731
    sure = [p for p in people if _ON_OUR_SIDE.search(plain(p))]
    groups = {_group(p["id"]) for p in sure}
    return [p for p in people if p in sure or _group(p["id"]) in groups] if sure else people


# --- the world's channels and its inbox ------------------------------------------------------------------------------------
_MAIL = re.compile(r"(?<![a-z])e?-?mail(?![a-z])", re.I)


def mail_channel(x) -> str | None:
    """The id of the channel that carries e-mail."""
    recs = [r if isinstance(r, dict) else {"id": r} for r in rows(x, ["channels"])]
    # (a world lists everybody's boxes. "p1_cto_email" is the customer's own: a mail sent from it would be one of theirs. Practice, 26 Dec 2026)
    recs = [r for r in recs if not str(pick(r, ["owner", "owned_by"]) or "").lower().startswith("person") and str(pick(r, ["direction"]) or "").lower() not in ("inbound", "in")]
    named = [(pick(r, ["channel_id", "id"]), r) for r in recs]
    for look in (lambda i, r: str(i), lambda i, r: " ".join(str(r.get(k) or "") for k in ("kind", "use", "ref", "type")), lambda i, r: " ".join(str(r.get(k) or "") for k in ("title", "name", "description"))):
        hit = next((str(i) for i, r in named if i is not None and _MAIL.search(look(i, r).replace("_", " "))), None)
        if hit:
            return hit
    return None


def chat_names(x) -> list[str]:
    """The chats among this world's channels, by the name they go by ("#practice-approvals"): the one for approvals first."""
    out = []
    for r in rows(x, ["channels"]):
        if isinstance(r, dict) and re.search(r"slack|chat|teams\b|mattermost|discord", " ".join(str(pick(r, [k]) or "") for k in ("kind", "type", "title", "id")), re.I):
            name = str(pick(r, ["handle", "channel_name", "name"]) or "").strip().lstrip("#")
            if name and " " not in name and "@" not in name:
                out.append(name)
    return sorted(dict.fromkeys(out), key=lambda n: ("approv" not in n.lower(), "owner" not in n.lower()))


def post_channel(x) -> dict | None:
    """The owner's own channel on which one post reaches many ("practice_linkedin"): {id, most} (most: characters)."""
    best = None
    for r in rows(x, ["channels"]):
        if not isinstance(r, dict) or not str(pick(r, ["owner", "owned_by"]) or "").lower().startswith(("component", "owner", "brand", "company")):
            continue
        kind = " ".join(str(pick(r, [k]) or "") for k in ("mode", "kind", "type", "ref"))
        cid = pick(r, ["channel_id", "id"])
        # (its own way of sending, not its name: "comms/linkedin-dm" is one letter to one person)
        if cid is None or not re.search(r"\bbroadcast\b|\bmedia/", kind, re.I) or re.search(r"\bdirect\b|\bcomms/|\bdm\b", kind, re.I) and not re.search(r"\bbroadcast\b", kind, re.I) or not re.search(r"linkedin|post|blog|feed", f"{kind} {cid}", re.I):
            continue
        texts = [f for f in r.get("formats") or [] if isinstance(f, dict) and pick(f, ["kind", "format", "id"]) == "text"]
        most = next((f["max_chars"] for f in texts if isinstance(f.get("max_chars"), int)), 3000)
        there = "linkedin" in f"{kind} {cid}".lower()
        if best is None or there and not best[1]:
            best = ({"id": str(cid), "most": most}, there)
    return best and best[0]


_NTH = {w: n for n, ws in enumerate(("one first", "two second", "three third", "four fourth", "five fifth", "six sixth", "seven seventh", "eight eighth"), 1) for w in ws.split()}
_WEEK_N = re.compile(rf"\bweek[\s-]*(\d{{1,2}}|{'|'.join(_NTH)})\b|\b(?:the\s+)?(first|second|third|fourth|fifth|sixth)\s+week\b(?!(?<=first week)\s+(?:(?:that|which|when)\s+)?(?:you|we|they|with|is|has|works?|open|free|available|possible|there)\b)(?!\s+of\s+(?!(?:the|this)\s+(?:cycle|sales|run|campaign)))|"
                     rf"\bin\s+(\d{{1,2}}|{'|'.join(_NTH)})\s+weeks?(?:'?\s+time)?\b|\b(next|following)\s+week\b", re.I)


# "a release freeze through week-2", "we are away until week 3": no week in which work begins; "after week-2" is the next one
_UP_TO = re.compile(r"\b(?:through|throughout|until|till?|up to|during|by|freeze (?:in|for)|(?<!not )before|not(?: in)?|no longer|instead of|rather than)\s+(?:the\s+)?(?:end of\s+|whole of\s+)?$", re.I)
_BEGINS = re.compile(r"(?<!not )(?<!n't )(?<!n\u2019t )\b(?:start|begin|kick|launch|commence)\w*\b(?:(?!\bnot\b|n['\u2019]t\b|\bcannot\b)[^.;!?]){0,25}\b(?:during|by)\s+(?:the\s+)?(?:end of\s+)?$", re.I)          # ("we can start by week-3")
_AFTER = re.compile(r"\bafter\s+(?:the\s+)?(?:end of\s+)?$", re.I)


def weeks_numbered(text: str) -> list[int]:
    """Every week that a text names by its number: "week-3", "week three"."""
    return [int(w) if w.isdigit() else _NTH[w.lower()] for m in _WEEK_N.finditer(str(text or "")) for w in [m[1] or m[2]] if w and (m[1] or w.lower() != "first")]


def _weeks_in(text: str, this: int) -> list[int]:
    """The weeks of the run that a text names: "week-3", "week three", "the third week", "in two weeks", "next week"."""
    named, later = _named_or_later(text)
    return [n for n in named if n >= this] or [this + n for n in later]


def _named_or_later(text: str) -> tuple[list[int], list[int]]:
    """(the weeks named by their number, how many weeks from now the others are)"""
    num = lambda x: int(x) if x.isdigit() else _NTH[x.lower()]  # noqa: E731
    named = [num(m[1] or m[2]) + (1 if _AFTER.search(text[:m.start()]) else 0) for m in _WEEK_N.finditer(text) if (m[1] or m[2]) and (not _UP_TO.search(text[:m.start()]) or _BEGINS.search(text[:m.start()]))]
    # (counted from today, a week may be that of a call: "let us talk next week" says nothing about the work)
    later = [num(m[3]) if m[3] else 1 for s in re.split(r"(?<=[.!?;\n])\s+", text) if not re.search(r"\b(?:call|talk|speak|meet\w*|chat|get back|write|away|holiday|back)\b", s, re.I)
             for m in _WEEK_N.finditer(s) if m[3] or m[4]]
    return named, later


_OF_ANY_MONTH = re.compile(r"\bweek of (?:any|each|every|a|the) (?:calendar |given |single )?month\b|\bweeks? of (?:the|a) calendar month\b", re.I)


def of_a_month(texts) -> bool:
    """Do our own people number the weeks of a month, not of the run? "Pilots cannot start in the last week of any calendar month (week-4). Every order's start_week must be in week-1, week-2, or week-3."
    The graded market says so, and a replay of it (26 Dec 2026) had the wish "week-2 of next month" ordered as week-6."""
    return any(_OF_ANY_MONTH.search(t) and re.search(r"\bstart", t, re.I) and 0 < max(weeks_numbered(t), default=0) <= 5 for t in map(str, texts or ()))


def nth_week(d) -> int:
    """The week of its month in which a day lies: 1 for the 1st to the 7th."""
    return (d.day - 1) // 7 + 1


def week_of_a_month(texts: list[str], now_days: float, day0=None) -> int | None:
    """The week of a month in which they want to begin, in their own words, the newest text first: 2 for "week-2 of next month", and for "12 January"."""
    for t in texts:
        named, later = _named_or_later(str(t or ""))
        named = [n for n in named if 1 <= n <= 5]
        if named:
            return named[-1]
        if day0 and later:
            return nth_week(day0 + timedelta(days=now_days + 7 * later[-1]))
        if day0 and (got := _days_of_start(str(t or ""), day0)):
            return nth_week(got[-1])
    return None


def _weeks_of_dates(text: str, day0) -> list[int]:
    """"The pilot should start on 12 January": the week of the run that day lies in (day0: the date of its first day)."""
    return [(d - day0).days // 7 + 1 for d in _days_of_start(text, day0)]


def _days_of_start(text: str, day0) -> list:
    out = []
    for s in re.split(r"(?<=[.!?;\n])\s+", text):
        if re.search(r"\b(?:start|begin|kick|pilot)", s, re.I) and not re.search(r"\b(?:call|talk|speak|meet\w*|not|n't|before|until|by)\b", s, re.I):
            out += [d for m in dates._DATE.finditer(s) if not dates.either_way(m, day0) for d in [dates._of(m, day0)] if d]
    return out


def start_week(texts: list[str], now_days: float, day0=None) -> str:
    """The week in which their work begins, in their own words (the newest text first), else the next one: "week-2"."""
    return f"week-{named_week(texts, now_days, day0) or int(max(now_days, 0) // 7) + 2}"


def named_week(texts: list[str], now_days: float, day0=None) -> int | None:
    this = int(max(now_days, 0) // 7) + 1
    for t in texts:
        said = _weeks_in(str(t or ""), this) or ([n for n in _weeks_of_dates(str(t or ""), day0) if n <= this + 8] if day0 else [])
        ahead = [n for n in said if this <= n <= 60]
        if ahead:
            return ahead[-1]
    return None


_PEOPLE = r"(?:people|persons?|employees|engineers|staff|heads|seats|members)"
_SMALL = re.compile(rf"\b(?:under|below|fewer than|less than|smaller than)\s+(\d[\d,]*)\s+{_PEOPLE}\b|\b(\d[\d,]*)\s+(?:{_PEOPLE}\s+(?:or|and)\s+(?:fewer|less|under|below)\b|(?:or|and)\s+(?:fewer|less)\s+{_PEOPLE}\b)|\b(?:up to|at most)\s+(\d[\d,]*)\s+{_PEOPLE}\b", re.I)
_NEEDS_A_YES = re.compile(r"\b(?:approv\w*|sign-?off|sign(?:s|ed)? off|permission|consent|go-?ahead|green light|my (?:own )?(?:written )?(?:yes|ok))\b", re.I)

_NOT_THIS = re.compile(r"\b(?:discount\w*|rebates?|refund\w*|free)\b|%|\bper ?cent\b", re.I)


def free_size(text: str) -> int | None:
    """From how many people on a company gets something free ("free pilots only for companies of 200 people or more"), or needs no yes of the owner's any more, when the words say so."""
    named = re.search(r"free[\s_]+(?:company|team)[\s_]+size\W{1,4}(\d[\d,]*)", str(text or ""), re.I)      # (as a field: "min_free_company_size: 40")
    if named:
        return int(named[1].replace(",", ""))
    for s in re.split(r"(?<=[.;!?])\s+|\n+", str(text or "")):
        m = re.search(r"(\d[\d,]*)\s*(?:\+|or more|and more)?[\s-]*(?:people|persons?|employees|engineers|staff|heads|seats|members)\b", s, re.I)
        small = _NEEDS_A_YES.search(s) and not _NOT_THIS.search(s) and not approvalrule._NEEDS_NONE.search(s) and _SMALL.search(s)     # (a rule that keeps small companies for the owner's own yes: from the size it names on they are free of it)
        if small:
            return int((small[1] or small[2] or small[3]).replace(",", "")) + (0 if small[1] else 1)
        if m and re.search(r"\bfree\b", s, re.I) and re.search(r"\bcompan|\bteams?\b|\bsize|\bcustomers?\b|\bprospects?\b", s, re.I):
            return int(m[1].replace(",", ""))
    return None


def questions_for(records) -> dict[str, list[str]]:
    """{person: the questions that the world itself suggests to ask them}"""
    out = {}
    for r in records or []:
        p, qs = person_of(r) if isinstance(r, dict) else None, pick(r, ["suggested_questions", "questions"]) if isinstance(r, dict) else None
        if p and isinstance(qs, list):
            out[p["id"]] = [" ".join(q.split())[:480] for q in (x.get("question") or x.get("text") if isinstance(x, dict) else x for x in qs) if isinstance(q, str) and q.strip()]
    return out


def days_of_the_run(x) -> float | None:
    """How many days this run lasts, when the world's own clock says it ("duration_ms" beside "now_ms"): 8 in the practice market, 28 in the final one."""
    rec = next((r for r in ([x, *[v for v in x.values() if isinstance(v, dict)]] if isinstance(x, dict) else []) if "clock_origin" in r and isinstance(r.get("now_ms"), int)), {})
    n = rec.get("duration_ms")
    days = n / 86_400_000 if isinstance(n, int) and not isinstance(n, bool) else 0
    return round(days, 3) if 0.5 <= days <= 120 else None


def clock_of(x) -> tuple[str | None, float | None, str | None]:
    """(what time it is, when the run began, which part of the run it is in), when an answer says when its clock began and how far it has run
    ({"run": {"clock_origin": ..., "now_ms": ..., "phase": {"id": ...}}})."""
    rec = next((r for r in ([x, *[v for v in x.values() if isinstance(v, dict)]] if isinstance(x, dict) else []) if "clock_origin" in r and isinstance(r.get("now_ms"), int)), None)
    began = when(rec["clock_origin"]) if rec else None
    if not began:
        return None, None, None
    phase = rec["phase"].get("id") if isinstance(rec.get("phase"), dict) else rec.get("phase")
    return (began + timedelta(milliseconds=rec["now_ms"])).isoformat().replace("+00:00", "Z"), began.timestamp(), str(phase) if phase not in (None, "") else None


_STOPS = re.compile(r"opt[_ -]?(?:ed[_ -]?)?out|unsubscribe", re.I)


def inbox_of(x) -> list[dict]:
    """[{id, from_person, lead_id, subject, body}] of what others wrote to us, whatever the fields are called. What we sent ourselves is left out."""
    out = []
    for r in rows(x, ["messages", "inbox", "items", "inbound", "replies"]):
        if not isinstance(r, dict) or str(pick(r, ["direction"]) or "").lower() in ("out", "outbound", "sent"):
            continue
        inner = {**(r["payload"] if isinstance(r.get("payload"), dict) else {}), **{k: v for k, v in r.items() if k != "payload"}}
        who = pick(inner, ["from_person", "from_persona", "persona_id", "person_id", "from_id", "from", "sender", "author", "handle"])
        who = pick(who, PERSON_ID) if isinstance(who, dict) else who
        body = pick(inner, MESSAGE_BODY)
        body = body if isinstance(body, str) else next((s for s in strings(body) if s.strip()), "")
        kind = str(pick(inner, ["kind", "type", "event"]) or "")
        if not body.strip() and _STOPS.search(kind):
            body = "Please opt me out: do not write to me again."
        if who is None or not body.strip():
            continue
        mid = pick(inner, ["message_id", "id", "event_id", "content_id"]) or hashlib.sha256(json.dumps(r, sort_keys=True, default=str).encode()).hexdigest()[:24]
        out.append({"id": str(mid), "from_person": str(who), "lead_id": pick(inner, ["lead_id", "prospect_id", "company_id", "account_id"]), "subject": str(pick(inner, ["subject", "title"]) or ""), "body": body})
    return out


_A_CHAT = re.compile(r"(?<![\w#&])#([a-z0-9][a-z0-9._-]{1,60})", re.I)
_A_QUEUE = re.compile(r"\b([a-z0-9]+(?:[-_][a-z0-9]+)*[-_]approvals?(?:[-_][a-z0-9]+)*|approvals?(?:[-_][a-z0-9]+)+)\b", re.I)
USUAL_QUEUES = ["approvals", "owner-approvals", "sales-approvals", "deal-approvals", "discount-approvals", "pricing-approvals", "deal-desk", "owner", "sales", "general"]


def queue_names(taken: list[str], texts: list[str]) -> list[str]:
    """Where the owner decides, the likeliest name first."""
    if taken:
        return sorted(taken, key=lambda n: ("approv" not in n.lower(), "owner" not in n.lower()))
    said = [m.rstrip(".-_").lower() for t in texts for p in (_A_QUEUE, _A_CHAT) for m in p.findall(t)]
    said = sorted(dict.fromkeys(said), key=lambda n: "approv" not in n)
    return list(dict.fromkeys([*said, *USUAL_QUEUES]))


# --- times ---------------------------------------------------------------------------------------------------------------
ZONE = ["timezone", "time_zone", "tz", "calendar_timezone", "timezone_name", "zone"]


_ZONES = {"eastern": "America/New_York", "et": "America/New_York", "edt": "America/New_York", "central": "America/Chicago", "ct": "America/Chicago", "cdt": "America/Chicago",
          "mountain": "America/Denver", "pacific": "America/Los_Angeles", "pt": "America/Los_Angeles", "pdt": "America/Los_Angeles", "pst": "America/Los_Angeles",
          "cest": "Europe/Berlin", "central european": "Europe/Berlin", "w. europe": "Europe/Berlin", "romance": "Europe/Paris", "bst": "Europe/London",
          "british": "Europe/London", "jst": "Asia/Tokyo", "japan": "Asia/Tokyo", "kst": "Asia/Seoul", "sgt": "Asia/Singapore", "hkt": "Asia/Hong_Kong", "aest": "Australia/Sydney", "aedt": "Australia/Sydney", "msk": "Europe/Moscow",
          "sast": "Africa/Johannesburg", "gst": "Asia/Dubai", "pkt": "Asia/Karachi", "trt": "Europe/Istanbul", "brt": "America/Sao_Paulo", "nzst": "Pacific/Auckland", "nzdt": "Pacific/Auckland", "eest": "Europe/Athens",
          "greenwich mean": "UTC", "coordinated universal": "UTC", "east africa": "Africa/Nairobi", "e. africa": "Africa/Nairobi", "eat": "Africa/Nairobi"}


_N = r"(?:an?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\d{1,2}(?:[.,]\d{1,2})?)"
_MINS = r"(?:\d{1,2}|fifteen|thirty|forty-five|forty five)"
_HALF = r"(?:a half|half|a quarter|three quarters|\u00bd|\u00bc|\u00be)"
# "two and a half hours behind (the) UTC", "an hour and a half ahead of GMT", "2 h 30 min before UTC", "UTC minus two and a half hours"
_FAR = rf"(?:(?P<n>{_N})\s*(?:(?:and\s+)?(?P<half>{_HALF}))?\s*-?\s*(?:hours?|hrs?|h)\b(?:\s*(?:and\s+)?(?:(?P<half2>{_HALF})(?:\s+hour)?|(?P<mins>{_MINS})\s*(?:minutes?|mins?|m)?\b))?|(?P<only>half an hour|{_MINS}\s*(?:minutes?|mins?)))"
_OFF = re.compile(rf"{_FAR}\s+(?P<way>ahead(?: of)?|behind|before|after|in front of|in advance of|earlier than|later than)(?:\s+(?:the\s+)?(?P<base>utc|gmt|greenwich|universal time)\b)?", re.I)
_SIGNED = re.compile(rf"\b(?:utc|gmt)\s+(?P<sign>minus|plus|less)\s+(?:{_FAR.replace('?P<', '?P<w_')}|(?P<bare>{_N})(?:\s+(?:and\s+)?(?P<bhalf>{_HALF}))?\b)", re.I)
_PART_OF = {"a half": 30, "half": 30, "\u00bd": 30, "a quarter": 15, "\u00bc": 15, "three quarters": 45, "\u00be": 45}
_NUMBER = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())} | {"a": 1, "an": 1, "fifteen": 15, "thirty": 30, "forty-five": 45, "forty five": 45}


def _signs(s: str) -> str:
    """"UTC minus 2:30" and "UTC\u22122:30" as "UTC-2:30"."""
    return re.sub(r"\b(utc|gmt)\s+(?:(minus|less)|plus)\s+(\d{1,2}(?::\d{2})?)(?![\d.,]*\d| and\b)", lambda m: f"{m[1]}{'-' if m[2] else '+'}{m[3]}", re.sub(r"[\u2212\u2013](?=\s?\d)", "-", s), flags=re.I)


def _count(w: str) -> float:
    w = w.lower().replace(",", ".")
    return _NUMBER[w] if w in _NUMBER else float(w)


def _length(m: re.Match, pre: str = "") -> int:
    """The minutes of a length in words."""
    if m[pre + "only"]:
        return 30 if m[pre + "only"].lower().startswith("half") else round(_count(re.match(_MINS, m[pre + "only"], re.I)[0]))
    half = m[pre + "half"] or m[pre + "half2"]
    return round(60 * _count(m[pre + "n"]) + (_PART_OF[re.sub(r"\s+", " ", half.lower())] if half else 0) + (_count(m[pre + "mins"]) if m[pre + "mins"] else 0))


def _distance(text: str) -> list[int]:
    """How far from UTC the clocks are that a text names in words, in minutes."""
    out = []
    for m in _OFF.finditer(text):
        ahead = re.match(r"ahead|before|in |later", m["way"], re.I)
        out += [(1 if ahead else -1) * _length(m)] if m["base"] else []
    for m in _SIGNED.finditer(text):
        n = round(60 * _count(m["bare"]) + (_PART_OF[m["bhalf"].lower()] if m["bhalf"] else 0)) if m["bare"] else _length(m, "w_")
        out.append((1 if m["sign"].lower() == "plus" else -1) * n)
    return [n for n in out if abs(n) <= 14 * 60]


_CITIES: dict[str, str] = {}


def city_zone(name: str) -> str | None:
    """"London time" -> "Europe/London", for every place that the list of zones names (never a guess: an invented town is in no list)."""
    if not _CITIES:
        for z in sorted(available_timezones()):
            area, _, rest = z.partition("/")
            if area in ("Europe", "America", "Asia", "Africa", "Australia", "Pacific", "Atlantic", "Indian") and rest:
                _CITIES.setdefault(rest.rpartition("/")[2].replace("_", " ").lower(), z)
        for x in ("easter", "center", "central", "eastern", "pacific", "north", "south", "west", "east"):
            _CITIES.pop(x, None)
        _CITIES[""] = ""
    return _CITIES.get(name.strip().lower()) or None


def zone_of(name):
    """The zone somebody names ("America/New_York", "UTC+1", "+01:00", "Eastern Time", "two and a half hours behind the UTC", "Saltholm time (UTC-2:30)"), or
    None: a zone we do not know is never guessed."""
    s = _signs(str(name or "")).strip()
    s = _ZONES.get(re.sub(r"(?: (?:standard|daylight|summer))?(?: time)?$", "", s.lower()), s)
    s = city_zone(re.sub(r" (?:time|clock)$", "", s, flags=re.I)) or s if re.fullmatch(r"[A-Z][\w' -]+ (?i:time|clock)", s) else s
    said = _OFF.fullmatch(re.sub(r"^(?:utc|gmt)\W+", "", s, flags=re.I))
    far = [(1 if re.match(r"ahead|before|in |later", said["way"], re.I) else -1) * _length(said)] if said else _distance(s)
    if len(set(far)) == 1 and abs(far[0]) <= 14 * 60:
        return timezone(timedelta(minutes=far[0]))
    inside = re.findall(r"\b(?:UTC|GMT)\s?[+-]\s?\d{1,2}(?::?\d{2})?\b", s, re.I)
    if len(inside) == 1 and re.search(r"[a-z]{4,}", s.replace(inside[0], ""), re.I):          # "Saltholm time (UTC-2:30)"
        s = inside[0].replace(" ", "")
    m = re.fullmatch(r"(?:UTC|GMT)?\s*([+-])(\d{1,2})(?::?(\d{2}))?", s, re.I)
    if m and int(m[2]) < 15:
        return timezone((1 if m[1] == "+" else -1) * timedelta(hours=int(m[2]), minutes=int(m[3] or 0)))
    if s.upper() in ("UTC", "GMT", "Z", "ETC/UTC"):
        return timezone.utc
    try:
        return ZoneInfo(s) if s else None
    except Exception:  # noqa: BLE001 - not a name of a zone, or this computer has no list of zones
        return None


def zone_in(answer) -> str | None:
    """The zone a calendar's answer names for all its times, at the top or some steps in ({"data": {"calendar": {"time_zone": ...}}})."""
    level = [answer] if isinstance(answer, dict) else []
    for _ in range(4):
        for x in level:
            got = pick(x, ZONE)
            if isinstance(got, str):
                return got
        level = [v for x in level for k, v in x.items() if isinstance(v, dict) and not re.search(r"viewer|user|client|requester|locale|browser", _key(k))]
    return None


NAMED_ZONE = re.compile(r"\b(?:Europe|America|Asia|Africa|Australia|Pacific|Atlantic|Indian)/[A-Z][A-Za-z]+(?:[_/-][A-Z][A-Za-z]+)*\b|\b(?:UTC|GMT)\s?[+-]\s?\d{1,2}(?::?\d{2})?\b|"
                         r"\b(?:CES?T|EES?T|E[SD]T|C[SD]T|M[SD]T|P[SD]T|BST|JST|KST|SGT|HKT|AE[SD]T|MSK|SAST|GST|PKT|TRT|BRT|NZ[SD]T|EAT)\b(?: time)?|\b(?:Eastern|Pacific) [Tt]ime\b|"
                         r"(?<=\d:\d\d)\s?\+\d{2}:?\d{2}\b|(?<=[-\u2013]\d\d:\d\d)\s?-\d{2}:?\d{2}\b")
_A_CLOCK = re.compile(r"(?<![\d:+])(\d{1,2})(?::(\d{2}))?\s?([ap]\.?m\.?)(?!\w)|(?<![\d:+])(\d{1,2}):(\d{2})(?![\d:])", re.I)
_BARE_SPAN = re.compile(r"(?<![\d:.,-])(\d{1,2})(\s*(?:-|\u2013|to|and|until)\s*)(\d{1,2})(?=\s+UTC\b)")          # ("9-17 CET", never "at most 2-3")


# the owner's own clock by a name that no list of zones has: "Saltholm time", "town time", "by the clock on the fish hall"
_OWN = r"(?<!their )(?<!'s )(?<!\u2019s )local (?:time|clock)(?! (?:of|for|where|at|there))|(?:town|our|my|the owner's|shop|harbou?r|office|island|village) (?:time|clock)|the (?:town|harbou?r|office|shop|island) clock"
_NAMED_CLOCK = re.compile(r"\b(?P<x>[A-Z][\w'\u2019-]+(?: [A-Z][\w'\u2019-]+)?) (?i:time|clock)\b|\b(?i:the clock (?:in|of|at) )(?P<y>[A-Z][\w'\u2019-]+)")
_ITS_CLOCK = re.compile(r"\b(?P<x>[A-Z][\w'\u2019-]+)(?: \w+)? (?:is|are|keeps?|runs?|lies|sits?|has)\b")


def clocks_of(texts: list[str]) -> dict[str, int]:
    """The places whose clock a text explains, with their minutes from UTC: "Customers give times in Saltholm time, two and a half hours behind UTC"."""
    out: dict[str, set] = {}
    for s in (s for t in texts for s in re.split(r"(?<=[.!?;])\s+|\n+", str(t or ""))):
        far = {round(z.utcoffset(None).total_seconds() / 60) for x in re.findall(r"\b(?:UTC|GMT)\s?[+-]\s?\d{1,2}(?::?\d{2})?\b", _signs(s)) for z in [zone_of(x)] if isinstance(z, timezone)} | set(_distance(s))
        names = {m["x"] or m["y"] for m in _NAMED_CLOCK.finditer(s)} or {m["x"] for m in _ITS_CLOCK.finditer(s)}
        names = {re.sub(r"^(?:In|By|The|At|All|On|Our) ", "", n) for n in names} - set("The It This That Our My Your We They UTC GMT Time What When Everything Everybody Nobody One Here There".split())
        if len(far) == 1 and len(names) == 1 and zone_of(f"{min(names)} time") is None:
            out.setdefault(min(names), set()).update(far)
    return {k: min(v) for k, v in out.items() if len(v) == 1}


def home_clock(home: str | None, texts: list[str], at: float) -> tuple[str, int] | None:
    """(what the owner's own clock is called, its minutes from UTC at this moment), or None when nobody said."""
    named = clocks_of([*texts, str(home or "")])
    zone, mine = zone_of(home) if home else None, next((k for k in named if home and k.lower() in str(home).lower()), None)
    off = datetime.fromtimestamp(at, zone).utcoffset() if zone else None
    if not named and not (off and off.total_seconds()):         # "we are an hour ahead of UTC": no name, and still their clock
        we = {n for t in texts for s in re.split(r"(?<=[.!?;])\s+|\n+", str(t or "")) if re.search(r"\b(?:we|our (?:clocks?|time|town|island|office|yard|shop|harbou?r|village)|the (?:town|island|village|harbou?r))(?:\s+(?:is|are|runs?|lives?|keeps?|lies)|['\u2019]re)\b", s, re.I) for n in _distance(s)}
        if len(we) == 1:
            return "the owner's own clock", we.pop()
    if off is None:
        return (f"{mine} time", named[mine]) if mine else (f"{min(named)} time", named[min(named)]) if len(named) == 1 and not home else None
    minutes = round(off.total_seconds() / 60)
    if not minutes and len(named) == 1:                        # (the calendar's zone was taken for the owner's, and their rules explain another clock)
        return f"{min(named)} time", named[min(named)]
    same = mine or next((k for k, v in named.items() if v == minutes), None)
    city = re.fullmatch(r"[A-Z]\w+/(?:\w+/)?([A-Z][A-Za-z_]+)", str(home).strip())
    return f"{same} time" if same else f"{city[1].replace('_', ' ')} time" if city and city[1] != "UTC" else "the owner's own clock", minutes


def utc_words(minutes: int) -> str:
    return "UTC" if not minutes else f"UTC{'+' if minutes > 0 else '-'}{abs(minutes) // 60}" + (f":{abs(minutes) % 60:02d}" if minutes % 60 else "")


def _clocks_here(rules: list[dict], at: float, home: str | None) -> tuple:
    """(the owner's zone, as the brief or a rule names it, (what their clock is called, its minutes from UTC) or None, every clock that somebody explained)."""
    texts = [x for r in rules if not r.get("superseded_by") for x in (r.get("rule"), *(r.get("quotes") or []))]
    named, own = clocks_of([*texts, str(home or "")]), home_clock(home, texts, at)
    if own and (zone_of(home) is None or own[1] and not named and zone_of(home) == timezone.utc):                          # (the brief's zone is only a name, and a rule explains it)
        home = utc_words(own[1])
    return home, own, {**{k.lower(): utc_words(v) for k, v in named.items()}, **({"": utc_words(own[1])} if own else {})}


def own_zone(rules: list[dict], at: float, home: str | None):
    """The zone of the owner's own clock, or None when it is UTC or nobody said."""
    zone = zone_of(_clocks_here(rules, at, home)[0] or "") if rules or home else None
    return zone if zone is not None and datetime.fromtimestamp(at, zone).utcoffset() else None


def zones_in(rules: list[dict], at: float, home: str | None) -> list:
    """Every zone that a rule names: the clocks there may change on other days."""
    local = _clocks_here(rules, at, home)[2]
    names = {z for r in rules for x in (r.get("rule"), *(r.get("quotes") or [])) for z in NAMED_ZONE.findall(_clocks_named(x or "", local))}
    return [z for n in sorted(names) for z in [zone_of(n)] if z is not None]


def by_clock(rules: list[dict], at: float, home: str | None) -> tuple[list[dict], list[dict]]:
    """(the rules to be kept on the clock of UTC, with their hours put into it; the rules that speak of the owner's own clock and of no other, in their own hours)."""
    zone = own_zone(rules, at, home)
    if zone is None:
        return in_utc(rules, at, home), []
    _, own, local = _clocks_here(rules, at, home)
    theirs = lambda z: zone_of(z) == zone or bool(own) and re.sub(r"\s", "", z) == utc_words(own[1])  # noqa: E731
    mine = {}
    for i, r in enumerate(rules):
        said = [_clocks_named(x or "", local) for x in (r.get("rule"), *(r.get("quotes") or []))]
        if all(theirs(z) for x in said for z in NAMED_ZONE.findall(x)) and not any(re.search(r"\b(?:UTC|GMT|Zulu)\b(?!\s?[+-]\s?\d)", NAMED_ZONE.sub(" ", x)) for x in said):
            bare = [re.sub(r" {2,}", " ", NAMED_ZONE.sub("", x)) for x in said]
            mine[i] = {**r, "rule": bare[0], "quotes": bare[1:]}
    return [r for i, r in enumerate(in_utc(rules, at, home)) if i not in mine], list(mine.values())


def in_utc(rules: list[dict], at: float | None, home: str | None = None) -> list[dict]:
    """The owner's rules with their hours in UTC, the clock of the code that keeps them ("09:00-17:00 Europe/Oslo" -> "08:00-16:00 UTC" in winter). `home`: the
    zone the brief names for the owner, for hours that name none. Only the hours change; what would reach into another day stays as it was said."""
    if at is None:
        return rules
    home, own, local = _clocks_here(rules, at, home)
    clear = lambda t: _said_in_utc(_clocks_named(t, local), at, home)  # noqa: E731
    there = datetime.fromtimestamp(at, zone_of(home)).utcoffset() if zone_of(home) else None
    midnight = own[1] if own else round(there.total_seconds() / 60) if there else 0
    return [{**r, "midnight": midnight, "rule": clear(r.get("rule") or ""), "quotes": [clear(q) for q in r.get("quotes") or []]} for r in rules]


_ANY_SPAN = r"\d{1,2}:\d{2}\s*(?:-|\u2013|to|and|until)\s*\d{1,2}:\d{2}"
_UTC_BEHIND = re.compile(rf"({_ANY_SPAN})([^()\d]{{0,45}})\(\s*(?:that is|that['\u2019]s|i\.?e\.?,?|=)?\s*({_ANY_SPAN})\s*(?:UTC|GMT)\b(?!\s?[+-]\s?\d)[^()]*\)")
_UTC_AHEAD = re.compile(rf"({_ANY_SPAN}\s*(?:UTC|GMT)\b(?!\s?[+-]\s?\d)[^()\d]{{0,45}})\([^()]*{_ANY_SPAN}[^()]*\)")


def _one_clock(text: str) -> str:
    """"09:00-17:00 Oslo time (07:00-15:00 UTC)": the same hours twice. The ones in UTC are kept, with the days that stand beside them."""
    keep = lambda m: f"{m[3]} UTC{re.sub(r'(?i)[A-Z]?[a-z]* ?(?:local )?(?:time|clock)', '', m[2]) if hours._days(m[2]) else ' '}"  # noqa: E731
    return _UTC_AHEAD.sub(r"\1", _UTC_BEHIND.sub(keep, text))


def _own_distance(s: str) -> str:
    """"between 09:00 and 17:00, two hours ahead of UTC": the sentence says its clock itself. The word UTC in it is no sign that the hours are in UTC."""
    far = [m for m in _OFF.finditer(s) if m["base"]]
    if len(far) != 1 or len(_distance(s)) != 1 or not _A_CLOCK.search(s) or re.search(r"\b(?:UTC|GMT)\b", s[:far[0].start()] + s[far[0].end():]):
        return s
    named = _NAMED_CLOCK.search(s) or re.search(rf"\b(?:{_OWN})\b", s, re.I)
    rest = re.sub(r"\s*,?\s*(?:(?:which|that|it) is\s*|we are\s*|\(\s*)?$", "", s[:far[0].start()]) + re.sub(r"^\s*\)", "", s[far[0].end():])
    zone = utc_words(_distance(s)[0])
    return rest.replace(named[0], zone) if named and named[0] in rest else re.sub(r"(\W*)$", rf" {zone}\1", rest, count=1)


def _clocks_named(text: str, local: dict[str, str]) -> str:
    """Hours in words as figures, and the names of clocks that somebody explained as their distance from UTC. In a sentence that gives its hours in both
    clocks ("between noon and two, town time: that is 14:30 to 16:30 UTC") the local ones are put into UTC here."""
    names = "|".join(re.escape(k) for k in local if k)
    at = "|".join(([rf"(?:{names}) (?:time|clock)|(?:by |on )?the clock (?:in|of|at) (?:{names})"] if names else []) + ([_OWN] if "" in local else []))
    out, before = [], None
    text = _one_clock(hours.in_figures(str(text)))
    text = re.sub(r"\b([A-Z][\w'\u2019-]+(?: [A-Z][\w'\u2019-]+)?) (?:time|clock)\b", lambda m: city_zone(m[1]) or m[0] if m[1].lower() not in local else m[0], text)
    for s in map(_own_distance, re.split(r"((?<=[.!?;])\s+|\n+)", text)):
        if before and _A_CLOCK.search(s) and not NAMED_ZONE.search(s) and not re.search(r"\b(?:UTC|GMT)\b", s) and not (at and re.search(rf"\b(?:{at})\b", s, re.I)):
            s = re.sub(r"(\W*)$", rf" {before}\1", s, count=1)              # "Never between noon and two, town time. Over by noon or from two on.": still that clock
        found = re.search(rf"\b(?:{at})\b", s, re.I) if at else None
        if found:
            zone = next((v for k, v in local.items() if k and k in found[0].lower()), None) or local.get("") or ""
            before = zone or before
            plain = [m.end() for m in re.finditer(r"\b(?:UTC|GMT)\b(?!\s?[+-]\s?\d)", s)]
            if plain and zone:
                start, off = max([x for x in plain if x <= found.start()] or [0]), zone_of(zone).utcoffset(None)
                moved, bad = _shifted(s[start:found.start()], round(off.total_seconds() / 60))
                s = s if bad else f"{s[:start]}{moved}UTC{s[found.end():]}"
            elif zone:
                s = re.sub(rf"\b(?:{at})\b", lambda m: next((v for k, v in local.items() if k and k in m[0].lower()), None) or local.get("") or m[0], s, flags=re.I)
        out.append(s)
    return "".join(out)


def _minutes_of(m: re.Match) -> int:
    return ((int(m[1]) % 12 + (12 if m[3].lower().startswith("p") else 0)) * 60 + int(m[2] or 0)) if m[3] else int(m[4]) * 60 + int(m[5])


def _shifted(text: str, minutes: int) -> tuple[str, bool]:
    """The clock times of a text, that many minutes earlier, and whether they cannot be said for the same day. Hours that all lie on another day ("from 22:00 to 23:00", two
    and a half hours behind UTC) keep their length when no day is named; one end that reaches over midnight ends there."""
    bad = []
    all_times = [_minutes_of(m) - minutes for m in _A_CLOCK.finditer(text)]
    over = len(all_times) > 1 and not hours._days(text) and (all(t >= 24 * 60 for t in all_times) or all(t < 0 for t in all_times))

    def shift(m):
        if re.search(r"\b(?:takes?|lasts?|for|within|about|around|under|over|of)\s+$", m.string[:m.start()], re.I) and not m[3]:
            return m[0]                                              # "takes 1:30" is a length
        t = _minutes_of(m) - minutes
        t = t % (24 * 60) if over else t
        bad.extend([1] if not -14 * 60 < t < 38 * 60 or len(all_times) > 1 and hours._days(text) and (all(x >= 24 * 60 for x in all_times) or all(x < 0 for x in all_times)) else [])
        t = max(0, min(24 * 60, t))
        return f"{t // 60:02d}:{t % 60:02d}"
    return _A_CLOCK.sub(shift, text), bool(bad)


def _said_in_utc(text: str, at: float, home: str | None) -> str:
    out = []
    for s in re.split(r"((?<=[.!?;])\s+|\n+)", str(text)):
        zones = {re.sub(r"\s|time$", "", z, flags=re.I) for z in NAMED_ZONE.findall(s)}
        plain = re.search(r"\b(?:UTC|GMT|Zulu)\b(?!\s?[+-]\s?\d)", s)
        name = zones.pop() if len(zones) == 1 and not plain else home if not zones and not plain else None
        zone = zone_of(name) if name else None
        off = datetime.fromtimestamp(at, zone).utcoffset() if zone else None
        minutes = round(off.total_seconds() / 60) if off is not None else None
        there = NAMED_ZONE.sub(" UTC", s) if NAMED_ZONE.search(s) else s
        if minutes is None or not (_A_CLOCK.search(there) or _BARE_SPAN.search(there)):
            out.append(s)
            continue
        if not _A_CLOCK.search(there):                               # ("9-5 EST": until five in the afternoon)
            there = _BARE_SPAN.sub(lambda m: f"{int(m[1]):02d}:00{m[2]}{int(m[3]) + (12 if 5 <= int(m[1]) <= 11 and 1 <= int(m[3]) <= 7 else 0):02d}:00" if int(m[1]) < 25 and int(m[3]) < 25 else m[0], there)
        done, bad = _shifted(there, minutes)
        out.append(re.sub(r"(\W*)$", r" local time\1", s, count=1) if bad else re.sub(r"\s+UTC", " UTC", done))          # (never read as if it were UTC)
    return "".join(out)


def when(raw, zone: str | None = None) -> datetime | None:
    """A moment, or None. A time without a zone is in the one its calendar names, else UTC (never this computer's own zone)."""
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 1e8:
        return datetime.fromtimestamp(raw / 1000 if raw > 1e11 else raw, timezone.utc)
    try:
        d = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if d.tzinfo:
        return d
    there = zone_of(zone) if zone else timezone.utc
    return d.replace(tzinfo=there) if there is not None else None


def label(d: datetime) -> str:
    """'Wed 6 January 2027 10:00 UTC': the way a call time is written to a customer."""
    off = d.utcoffset().total_seconds() / 3600 if d.utcoffset() is not None else 0
    zone = "UTC" if not off else f"UTC{off:+g}"
    return f"{d:%a} {d.day} {d:%B} {d.year} {d:%H:%M} {zone}"


_OPEN = ["slots", "open_slots", "available_slots", "free_slots", "available", "availability", "available_times", "open_times", "free_times", "available_windows", "open_windows", "free_windows", "windows",
         "bookable_slots", "bookable", "call_slots", "call_times", "time_slots", "timeslots", "openings", "vacancies", "open_appointments", "available_appointments", "times"]
# what already stands in a calendar is no open time, unless its entries say that they are open
_IN_THE_WAY = re.compile(r"(?!(?:available|open|free|bookable)_)(?:\w+_)?(?:meetings|events|appointments|bookings|reservations|agenda|calls|entries)")
_SHUT_STATE = re.compile(r"(?:not |un|in)(?:available|bookable)|booked|taken|busy|closed|held|hold|on hold|reserved|occupied|blocked|tentative|scheduled|confirmed|pending|full|filled|past|expired|cancel\w*|gone|used|false", re.I)
_OPEN_STATE = re.compile(r"available|open|free|bookable|vacant|true", re.I)
_NOT_OPEN = re.compile(r"(?:\w+_)?(?:booked|busy|taken|closed|closures?|unavailable|blocked|holidays?|reserved|occupied|breaks|days_off|time_off|blackouts?|exceptions)"
                       r"(?:_(?:slots|times|hours|dates|days|periods))?")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _open_part(x):
    """A calendar's answer without what it says about the hours that are gone ("booked": {...}, "holidays": [...])."""
    gone = lambda k, v: isinstance(v, (list, dict)) and _NOT_OPEN.fullmatch(_key(k))  # noqa: E731
    left = lambda k, v: [r for r in v if _says_open(r)] if isinstance(v, list) and _IN_THE_WAY.fullmatch(_key(k)) else _open_part(v)          # noqa: E731 - (beside what stands in it, only what says that it is open)
    return {k: left(k, v) for k, v in x.items() if not gone(k, v)} if isinstance(x, dict) else x


def _says_open(r) -> bool | None:
    """True: this entry says that it is open. False: that it is not. None: it says nothing about it."""
    if not isinstance(r, dict):
        return None
    low = {re.sub(r"^(?:is|currently)_", "", _key(k)): v for k, v in r.items()}
    yes = [v for k in ("available", "open", "free", "bookable", "vacant") for v in [low.get(k)] if isinstance(v, bool) or str(v).lower() in ("true", "false", "yes", "no")]
    no = [v for k in ("booked", "taken", "reserved", "busy", "blocked", "occupied", "held", "unavailable", "closed", "cancelled") for v in [low.get(k)] if isinstance(v, bool) or str(v).lower() in ("true", "false", "yes", "no")]
    state = str(pick(r, STATE) or "").replace("_", " ").strip()
    if any(str(v).lower() in ("false", "no") for v in yes) or any(str(v).lower() in ("true", "yes") for v in no) or _SHUT_STATE.fullmatch(state) or \
            any(low.get(k) not in (None, "", False, [], {}) for k in ("booked_by", "held_by", "reserved_by", "reserved_for", "booking_id", "taken_by")):
        return False
    return True if yes or _OPEN_STATE.fullmatch(state) else None


def _named(x) -> list | None:
    """The list that is called the open slots, wherever it stands (not the one of a single day: _dated)."""
    if not isinstance(x, dict) or any(_DATE.fullmatch(str(k)) for k in x):
        return None
    low = {_key(k): v for k, v in x.items()}
    return next((low[n] for n in _OPEN if isinstance(low.get(n), list) and low[n] and not pick(x, ["date", "day"])), None) or \
        next((got for v in x.values() for got in [_named(v)] if got), None)


_DAY_OF_THE_RUN = re.compile(r"(?:.*[^a-z0-9])?d(?:ay)?[-_ ]?(\d{1,3})[-_ tT]+(\d{2}):?(\d{2})", re.I)


def of_the_run(raw, began: float | None) -> str | None:
    """"p-d3-1000", "day-3 10:00": ten o'clock on the third day of a run that began at `began`."""
    m = _DAY_OF_THE_RUN.fullmatch(str(raw or "").strip()) if began is not None else None
    if not m or int(m[2]) > 23 or int(m[3]) > 59:
        return None
    first = datetime.fromtimestamp(began, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return (first + timedelta(days=int(m[1]), hours=int(m[2]), minutes=int(m[3]))).isoformat()


def slots_of(x, began: float | None = None) -> list[dict]:
    """[{label, slot, start, end}] of the times that are open. `began`: when the run did, for a calendar that counts its days from there."""
    out = []
    whole, x = zone_in(x), _open_part(x)
    for r in _by_the_day(_named(x) or _dated(x) or rows(x, _OPEN)):
        zone, given = whole, None
        if isinstance(r, dict):
            if _says_open(r) is False:
                continue
            zone, day = pick(r, ZONE) or whole, pick(r, ["date", "day"])
            start, end = pick(r, START), pick(r, END)
            if isinstance(start, dict):                     # {"dateTime": "...", "timeZone": "Europe/Berlin"}
                given, zone, start = start, pick(start, ZONE) or zone, pick(start, START)
            hours = re.fullmatch(r"\s*(\d{1,2}:\d{2})\s*(?:-|\u2013|to)\s*(\d{1,2}:\d{2})\s*", str(start or ""))
            if hours:                                       # "10:00-10:30"
                start, end = hours[1], end or hours[2]
            start, end = on_the_day(day, start), on_the_day(day, end)
            sid = pick(r, SLOT_ID) or start
        else:
            sid, start, end = r, r, None
        if when(start, zone) is None:
            start = of_the_run(start or sid, began) or of_the_run(sid, began) or start
        d, own = when(start, zone), when(start)
        written = {"given": given or start}
        if sid is None:
            continue
        if d is None or own is None or d.timestamp() == own.timestamp():
            text = label(d) if d else label(own).rsplit(" ", 1)[0] + f" ({zone} time)" if own else str(start or sid)
            out.append({"label": text, "slot": sid, "start": None if own and not d else start, "end": end, **(written if given or own and not d else {})})
        else:                                               # the moment for us; for the calendar its own writing of it
            out.append({"label": label(d), "slot": sid, "start": d.isoformat(), "end": end, **written, "zone": zone})
    return out


def on_the_day(day, t):
    """"10:00" on its day; anything else as it is."""
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})(?::\d{2})?\s*([ap]m)?\s*", str(t or ""), re.I)
    whole_day = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?:T00:00(?::00)?(?:\.0+)?(?:Z|\+00:00)?)?", str(day or "").strip())
    if not m or not whole_day:
        return t
    h = int(m[1]) % 12 + (12 if m[3].lower() == "pm" else 0) if m[3] else int(m[1])
    return f"{whole_day[1]}T{h:02d}:{m[2]}:00"


def _dated(x) -> list | None:
    """{"2027-01-06": ["10:00", "11:00"]} as records of one day each."""
    if not isinstance(x, dict) or not x:
        return None
    days = {k: v if isinstance(v, list) else pick(_open_part(v), _OPEN) for k, v in x.items() if _DATE.fullmatch(str(k))}
    if days and len(days) == len(x) and all(isinstance(v, list) for v in days.values()):
        return [{"date": k, "slots": v} for k, v in days.items()]
    return next((got for v in x.values() for got in [_dated(v)] if got), None)


def moment_of(raw, day=None):
    """The time an event names, out of a record of its own if it has one: {"date": ..., "time": ...}."""
    if isinstance(raw, dict):
        inner = pick(raw, START)
        if isinstance(inner, dict):
            return moment_of(inner, day)
        return on_the_day(pick(raw, ["date", "day"]) or day, pick(raw, START) or pick(raw, SLOT_ID))
    return on_the_day(day, raw)


def _by_the_day(found: list) -> list:
    """[{"date": ..., "slots": ["10:00", ...]}] as one record for each time."""
    out = []
    for r in found:
        inner = pick(r, ["slots", "open_slots", "times", "available_times", "available"]) if isinstance(r, dict) and pick(r, ["date", "day"]) else None
        if isinstance(inner, list):
            rest = {k: v for k, v in r.items() if v is not inner}
            out += [{**rest, **(t if isinstance(t, dict) else {"start": t})} for t in inner]
        else:
            out.append(r)
    return out
