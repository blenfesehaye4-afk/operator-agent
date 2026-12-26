"""Standard Webhooks signing, as Sim Hours used it in Week 2 (proven in graded runs).

Headers: webhook-id, webhook-timestamp, webhook-signature: "v1,<base64 HMAC-SHA256 of '{id}.{timestamp}.{raw body}'>",
keyed with the base64 part of the whsec_ secret. The signature header may carry several space-separated signatures
(key rotation), and may arrive as several header fields; every one is read and one match is enough. A timestamp more
than MAX_SKEW seconds from now is refused (replay window).

A secret that cannot be a key is refused outright (review L1): a whsec_ value whose base64 part does not decode, or
decodes to nothing, is NOT used as a literal string key; `check_secret` lets the server refuse to start with it.

Reused from the student's own Week 2 code: harness/server.py (_sw_key, verify_standard), TRP2 Week 2 Interim.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import time

MAX_SKEW_S = 300
_TS = re.compile(r"^\d{1,12}$")          # seconds since 1970: 12 digits is far past any real time, and fits a float


class BadSecret(ValueError):
    """The configured secret cannot be used as a signing key."""


def sw_key(secret: str) -> bytes:
    """The HMAC key: the base64 part of `whsec_<base64>`; any other non-empty secret is used as its bytes."""
    if not secret:
        raise BadSecret("the signing secret is empty")
    if secret.startswith("whsec_"):
        try:
            key = base64.b64decode(secret[len("whsec_"):], validate=True)
        except (ValueError, binascii.Error):
            raise BadSecret("the whsec_ secret's base64 part does not decode (a pasted line break or a cut value?)")
        if not key:
            raise BadSecret("the whsec_ secret has an empty key")
        return key
    return secret.encode()


def check_secret(secret: str) -> str | None:
    """None when the secret can be used; otherwise why not (never the secret itself)."""
    try:
        sw_key(secret)
        return None
    except BadSecret as e:
        return str(e)


def sign(secret: str, webhook_id: str, timestamp: int | str, raw: bytes) -> str:
    mac = hmac.new(sw_key(secret), f"{webhook_id}.{timestamp}.".encode() + raw, hashlib.sha256).digest()
    return "v1," + base64.b64encode(mac).decode()


def signed_headers(secret: str, webhook_id: str, raw: bytes, timestamp: int | None = None) -> dict:
    ts = int(time.time()) if timestamp is None else int(timestamp)
    return {"webhook-id": webhook_id, "webhook-timestamp": str(ts),
            "webhook-signature": sign(secret, webhook_id, ts, raw), "Content-Type": "application/json"}


def _all(headers, name: str) -> list[str]:
    """Every value of a header (http.server's message object, or a plain dict in any case)."""
    if hasattr(headers, "get_all") and not isinstance(headers, dict):
        return [v for v in (headers.get_all(name) or []) if v is not None]
    if hasattr(headers, "get") and not isinstance(headers, dict):
        v = headers.get(name)
        return [v] if v else []
    return [v for k, v in (headers or {}).items() if k.lower() == name.lower() and v]


def _one(headers, name: str) -> tuple[str, bool]:
    """(value, ok). Several fields with different values cannot be trusted: not ok."""
    vals = {v.strip() for v in _all(headers, name)}
    if len(vals) > 1:
        return "", False
    return (vals.pop() if vals else ""), True


def verify(headers, raw: bytes, secret: str, now: float | None = None, max_skew: int = MAX_SKEW_S) -> tuple[bool, str]:
    """(ok, why). Missing headers, a stale or future timestamp, or no matching v1 signature all fail."""
    if not secret:
        return False, "no secret configured on this endpoint"
    try:
        sw_key(secret)
    except BadSecret as e:
        return False, f"bad secret configured on this endpoint: {e}"
    (wid, ok_id), (ts, ok_ts) = _one(headers, "webhook-id"), _one(headers, "webhook-timestamp")
    if not ok_id or not ok_ts:
        return False, "conflicting webhook-id or webhook-timestamp fields"
    sigs = " ".join(_all(headers, "webhook-signature"))
    if not wid or not ts or not sigs.strip():
        return False, "unsigned: missing webhook-id, webhook-timestamp or webhook-signature"
    if not _TS.match(ts):
        return False, "bad signature timestamp"
    skew = abs((time.time() if now is None else now) - int(ts))
    if skew > max_skew:
        return False, f"timestamp outside the {max_skew} s window"
    expected = sign(secret, wid, ts, raw).split(",", 1)[1]
    for part in sigs.split():
        version, _, value = part.partition(",")
        if version == "v1" and hmac.compare_digest(expected, value):
            return True, "ok"
    return False, "bad signature"
