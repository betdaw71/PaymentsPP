from __future__ import annotations

import hashlib
import hmac


def sign_value(secret_key: str, value: str) -> str:
    digest = hmac.new(
        (secret_key or "").encode("utf-8"),
        (value or "").encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return digest


def signature_matches(secret_key: str, value: str, given: str) -> bool:
    expected = sign_value(secret_key, value)
    got = (given or "").strip().lower()
    if len(got) != len(expected):
        return False
    return hmac.compare_digest(expected, got)
