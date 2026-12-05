"""Download Aggrepay (and similar) receipts posted as links in ticket text.

SUPPORT often writes ``🧾 https://ary.pay-s3m.xyz/.../file.jpg`` with no Telegram
media attachment. Without fetching that URL the appeal stays in ``await_receipt``
and never reaches the provider.
"""

from __future__ import annotations

import logging
import re
from urllib.parse import unquote, urlparse

import requests

logger = logging.getLogger(__name__)

# Image/PDF (and common S3 hosts) — Aggrepay posts both .pdf and .jpg links.
RECEIPT_URL_RE = re.compile(
    r"https?://[^\s<>\"')\]]+?(?:"
    r"\.(?:pdf|jpe?g|png|webp|gif|heic|mp4|mov|webm)"
    r"|ary\.pay-s3m\.xyz"
    r"|et-storage"
    r")[^\s<>\"')\]]*",
    re.IGNORECASE,
)

_MAX_BYTES = 25 * 1024 * 1024
_TIMEOUT_SEC = 60


def find_receipt_urls(text: str) -> list[str]:
    if not text:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for match in RECEIPT_URL_RE.finditer(text):
        url = match.group(0).rstrip(").,;]")
        key = url.lower()
        if key in seen:
            continue
        seen.add(key)
        found.append(url)
    return found


def _filename_from_url(url: str, content_type: str = "") -> str:
    path = unquote(urlparse(url).path or "")
    name = path.rsplit("/", 1)[-1] if path else ""
    if name and "." in name:
        return name[:180]
    ctype = (content_type or "").split(";")[0].strip().lower()
    ext = {
        "application/pdf": ".pdf",
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "video/mp4": ".mp4",
    }.get(ctype, ".bin")
    return f"receipt{ext}"


def download_receipt_from_url(url: str) -> tuple[bytes, str]:
    """Return (bytes, filename) or (b'', '') on failure."""
    url = (url or "").strip().rstrip(").,;]")
    if not url.startswith(("http://", "https://")):
        return b"", ""
    try:
        response = requests.get(url, timeout=_TIMEOUT_SEC, stream=True)
        if response.status_code >= 400:
            logger.warning("receipt url http %s for %s", response.status_code, url[:120])
            return b"", ""
        chunks: list[bytes] = []
        total = 0
        for chunk in response.iter_content(chunk_size=64 * 1024):
            if not chunk:
                continue
            total += len(chunk)
            if total > _MAX_BYTES:
                logger.warning("receipt url too large for %s", url[:120])
                return b"", ""
            chunks.append(chunk)
        data = b"".join(chunks)
        if not data:
            return b"", ""
        name = _filename_from_url(url, response.headers.get("Content-Type", ""))
        return data, name
    except Exception as exc:
        logger.warning("receipt url download failed %s: %s", url[:120], exc)
        return b"", ""


def download_receipt_from_text(text: str) -> tuple[bytes, str]:
    """Try each receipt-looking URL in ``text`` until one downloads."""
    for url in find_receipt_urls(text or ""):
        data, name = download_receipt_from_url(url)
        if data:
            return data, name
    return b"", ""
