"""SIGN header: HMAC-SHA256 of Python json.dumps(body) + webhook URL."""
from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any


def dumps_body(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=True)


def sign_webhook(payload: dict[str, Any], webhook_url: str, secret: str) -> tuple[str, str]:
    body = dumps_body(payload)
    digest = hmac.new(secret.encode(), (body + webhook_url).encode(), hashlib.sha256).hexdigest()
    return body, digest
