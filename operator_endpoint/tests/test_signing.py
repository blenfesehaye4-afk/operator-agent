"""Standard Webhooks verification (signing.py)."""
import base64
import time

from operator_endpoint.signing import sign, signed_headers, sw_key, verify

from .conftest import new_secret

RAW = b'{"jsonrpc":"2.0","id":1,"method":"ping"}'


def test_valid_signature_passes():
    s = new_secret()
    assert verify(signed_headers(s, "msg_1", RAW), RAW, s) == (True, "ok")


def test_unsigned_fails():
    ok, why = verify({"Content-Type": "application/json"}, RAW, new_secret())
    assert not ok and "unsigned" in why


def test_wrong_secret_and_tampered_body_fail():
    s = new_secret()
    h = signed_headers(s, "msg_1", RAW)
    assert not verify(h, RAW, new_secret())[0]
    assert not verify(h, RAW + b" ", s)[0]


def test_stale_and_future_timestamps_fail():
    s = new_secret()
    assert verify(signed_headers(s, "m", RAW, timestamp=int(time.time()) - 301), RAW, s)[1].startswith("timestamp outside")
    assert not verify(signed_headers(s, "m", RAW, timestamp=int(time.time()) + 301), RAW, s)[0]
    assert verify(signed_headers(s, "m", RAW, timestamp=int(time.time()) - 200), RAW, s)[0]


def test_key_rotation_any_signature_matches():
    s = new_secret()
    h = signed_headers(s, "m", RAW)
    h["webhook-signature"] = "v1," + base64.b64encode(b"x" * 32).decode() + " " + h["webhook-signature"]
    assert verify(h, RAW, s)[0]


def test_no_secret_configured_refuses_everything():
    s = new_secret()
    assert not verify(signed_headers(s, "m", RAW), RAW, "")[0]


def test_whsec_key_is_the_base64_part():
    raw_key = b"0123456789abcdef0123"
    s = "whsec_" + base64.b64encode(raw_key).decode()
    assert sw_key(s) == raw_key
    assert sign(s, "id", 1, b"x") != sign("whsec_" + base64.b64encode(b"other").decode(), "id", 1, b"x")
