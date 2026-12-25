"""Статика платёжной страницы без collectstatic (Kaspi guide и т.д.)."""
from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.http import FileResponse, Http404

_ASSETS_DIR = Path(__file__).resolve().parent / "static" / "payment_page"

_KNOWN = {
    "kaspi-international-transfers-guide.png": "image/png",
    "halyk-foreign-card-guide.jpg": "image/jpeg",
    "kaspi-step-1.jpg": "image/jpeg",
    "kaspi-step-2.jpg": "image/jpeg",
    "kaspi-step-3.jpg": "image/jpeg",
    "kaspi-banner-1.jpg": "image/jpeg",
    "kaspi-banner-2.jpg": "image/jpeg",
    "kaspi-banner-3.jpg": "image/jpeg",
    "kaspi-mark.png": "image/png",
    "kz-flag.png": "image/png",
    "melbet-logo.svg": "image/svg+xml",
    "melbet-mark.svg": "image/svg+xml",
}


def _asset_type(filename: str) -> str | None:
    if filename in _KNOWN:
        return _KNOWN[filename]
    if filename.startswith("click-") and filename.endswith(".png"):
        return "image/png"
    if filename.startswith("click-") and filename.endswith(".svg"):
        return "image/svg+xml"
    if filename.startswith("melbet-") and filename.endswith(".svg"):
        return "image/svg+xml"
    if filename.startswith("gazprom-") and filename.endswith(".svg"):
        return "image/svg+xml"
    if filename.startswith("gazprom-") and filename.endswith(".jpg"):
        return "image/jpeg"
    if filename.startswith("gazprom-") and filename.endswith(".png"):
        return "image/png"
    if filename.startswith("alfa-") and filename.endswith(".svg"):
        return "image/svg+xml"
    return None


def serve_payment_page_asset(request, filename: str):
    safe = Path(filename).name
    content_type = _asset_type(safe)
    if content_type is None:
        raise Http404("Asset not found")
    path = _ASSETS_DIR / safe
    if not path.is_file():
        raise Http404("Asset not found")
    response = FileResponse(path.open("rb"), content_type=content_type)
    response["Cache-Control"] = "public, max-age=86400"
    return response


def payment_page_public_base() -> str:
    """Базовый URL хоста платёжной страницы (pay.{domain}), не API."""
    page_domain = (getattr(settings, "PAYMENT_PAGE_URL", None) or "").strip().strip("/")
    if page_domain:
        return f"https://pay.{page_domain}"
    return (getattr(settings, "PUBLIC_API_URL", None) or "").rstrip("/")


def kaspi_guide_asset_path() -> str:
    return "/payment-page-assets/kaspi-international-transfers-guide.png"


def kaspi_guide_public_url() -> str:
    """Относительный путь — браузер грузит с того же хоста, что и pay-страница."""
    return kaspi_guide_asset_path()


def halyk_guide_asset_path() -> str:
    return "/payment-page-assets/halyk-foreign-card-guide.jpg"


def halyk_guide_public_url() -> str:
    return halyk_guide_asset_path()
