"""Login details that a customer pastes into a message are taken out before the message is stored anywhere.

We never need them, and what was never stored cannot leak, end up in a model's context or have to be deleted later.
Only text that is clearly a secret is touched: a login inside a URL, a token of a well-known form, and a value with
letters and digits right after a word like "password" or "API token".
"""
from __future__ import annotations

import re

MARK = "[login details removed on arrival, never stored]"
_URL = re.compile(r"\b([a-z][\w+.-]*://)[^\s/@:]+:[^\s@]+@", re.I)
_TOKEN = re.compile(r"\b(?:(?:sk|pk|rk|sb|ghp|gho|ghs|glpat|whsec|xox[abprs])[-_]|github_pat_|AKIA)[A-Za-z0-9_-]{12,}")
_NAMED = re.compile(r"\b(pass ?word|passwd|pwd|passphrase|passcode|(?:api|access|auth|bearer|secret)[ _-]?(?:key|token)|token|"
                    r"secret)\b((?:\s+is)?\s*[:=]?\s*[\"'`]?)(?!\[)(?=[^\s\"'`]*\d)(?=[^\s\"'`]*[A-Za-z])([^\s\"'`]{8,})", re.I)


def redact(value):
    """The same text, list or dict without login details."""
    if isinstance(value, str):
        out = _URL.sub(lambda m: f"{m.group(1)}{MARK}@", value)
        out = _TOKEN.sub(MARK, out)
        return _NAMED.sub(lambda m: f"{m.group(1)}{m.group(2)}{MARK}", out)
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value
