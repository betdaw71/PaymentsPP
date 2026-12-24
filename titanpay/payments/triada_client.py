"""Triada NSPK QR pay-in. POST https://api.triada.cloud/api/merchant/invoices.

Merchant API auth: X-Identity is the shop API key, X-Signature is Base64
HMAC-SHA1 of method + full URL + raw JSON body. SBP_QR is the NSPK QR option.
Credentials stay in env and are never logged.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
from decimal import Decimal
from typing import Any

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

_SUCCESS_STATUSES = {"paid", "completed"}
_FAIL_STATUSES = {"canceled", "cancelled", "expired"}


def triada_api_base() -> str:
    return (getattr(settings, "TRIADA_API_BASE", None) or "https://api.triada.cloud").rstrip("/")


def triada_callback_url() -> str:
    base = (getattr(settings, "PUBLIC_API_URL", None) or "https://api.avapay.net").rstrip("/")
    return f"{base}/api/v1/webhooks/psp/triada/"


def triada_trader_username() -> str:
    return (getattr(settings, "TRIADA_TRADER_USERNAME", None) or "triada").strip() or "triada"


def triada_payment_option() -> str:
    code = (getattr(settings, "TRIADA_PAYMENT_OPTION", None) or "SBP_QR").strip()
    return code or "SBP_QR"


def is_triada_trader(trader) -> bool:
    user = getattr(trader, "user", None) if trader is not None else None
    name = (getattr(user, "username", None) or "").strip().lower()
    return bool(name) and name == triada_trader_username().lower()


def _credentials() -> tuple[str, str]:
    api_key = (getattr(settings, "TRIADA_API_KEY", None) or "").strip()
    secret = (getattr(settings, "TRIADA_SECRET", None) or "").strip()
    return api_key, secret


def triada_signature(method: str, url: str, body: str, secret: str) -> str:
    message = f"{method.upper()}{url}{body}".encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def _headers(method: str, url: str, body: str) -> dict[str, str] | None:
    api_key, secret = _credentials()
    if not api_key or not secret:
        return None
    return {
        "X-Identity": api_key,
        "X-Signature": triada_signature(method, url, body, secret),
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def _http_link(value: Any) -> str:
    text = str(value or "").strip()
    if text.startswith("https://") or text.startswith("http://"):
        return text
    return ""


def _invoice_of(payload: Any) -> dict:
    if isinstance(payload, list) and payload and isinstance(payload[0], dict):
        return payload[0]
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, dict):
            return data
        if isinstance(data, list) and data and isinstance(data[0], dict):
            return data[0]
        return payload
    return {}


def _active_deal(invoice: dict) -> dict:
    deals = invoice.get("deals")
    if not isinstance(deals, list):
        deal = invoice.get("deal")
        return deal if isinstance(deal, dict) else {}
    for deal in deals:
        if isinstance(deal, dict) and deal.get("isActive") is not False:
            return deal
    for deal in deals:
        if isinstance(deal, dict):
            return deal
    return {}


def triada_payment_link(payload: Any) -> str:
    """NSPK link from the deal. The hosted invoice page is the fallback."""
    invoice = _invoice_of(payload)
    deal = _active_deal(invoice)
    requisites = deal.get("requisites") if isinstance(deal.get("requisites"), dict) else {}
    for candidate in (
        deal.get("qrCodeLink"),
        requisites.get("requisites"),
        invoice.get("invoiceUrl"),
    ):
        link = _http_link(candidate)
        if link:
            return link
    return ""


def triada_map_requisite(payload: Any) -> dict:
    link = triada_payment_link(payload)
    if not link:
        return {}
    invoice = _invoice_of(payload)
    deal = _active_deal(invoice)
    requisites = deal.get("requisites") if isinstance(deal.get("requisites"), dict) else {}
    out: dict[str, str] = {"payment_form_url": link, "qr_payload": link}
    owner = str(requisites.get("holder") or "").strip()
    bank = str(deal.get("paymentMethodName") or deal.get("paymentMethod") or "").strip()
    if owner:
        out["owner"] = owner
    if bank and not _http_link(bank):
        out["bank"] = bank
    try:
        from basics.qr_payload import _make_qr_data_uri

        image = _make_qr_data_uri(link)
        if image:
            out["qr_image_url"] = image
    except Exception:
        logger.exception("triada qr image")
    return out


def triada_requisite_for_payin(pay_in) -> dict | None:
    session = getattr(pay_in, "triada_session", None)
    if session is None:
        return None
    return triada_map_requisite(session.create_response or {})


def enrich_payin_payment_details(representation: dict, pay_in) -> dict:
    req = triada_requisite_for_payin(pay_in)
    if not req:
        return representation
    details = representation.get("payment_details")
    merged = dict(details) if isinstance(details, dict) else {}
    merged.update(req)
    representation["payment_details"] = merged
    return representation


def triada_webhook_invoice(body: dict) -> dict:
    if not isinstance(body, dict):
        return {}
    for key in ("invoice", "data"):
        nested = body.get(key)
        if isinstance(nested, dict) and (nested.get("id") or nested.get("status")):
            return nested
    return body


def triada_webhook_outcome(body: dict) -> str | None:
    invoice = triada_webhook_invoice(body)
    status = str(invoice.get("status") or "").strip().lower()
    deal = invoice.get("deal") if isinstance(invoice.get("deal"), dict) else _active_deal(invoice)
    deal_status = str(deal.get("status") or "").strip().lower()
    if status in _SUCCESS_STATUSES or deal_status in _SUCCESS_STATUSES:
        return "success"
    if status in _FAIL_STATUSES or deal_status in _FAIL_STATUSES:
        return "fail"
    return None


def triada_notification_token_ok(given: str, expected: str) -> bool:
    left = (given or "").strip()
    right = (expected or "").strip()
    if not left or not right:
        return False
    return hmac.compare_digest(left, right)


def resolve_triada_webhook_session(invoice_id: str | None, internal_id: str | None):
    from payments.models import TriadaPayInSession

    if invoice_id:
        session = (
            TriadaPayInSession.objects.filter(provider_invoice_id=str(invoice_id)[:128])
            .select_related("pay_in")
            .first()
        )
        if session is not None:
            return session
    if internal_id:
        return (
            TriadaPayInSession.objects.filter(external_id=str(internal_id)[:128])
            .select_related("pay_in")
            .first()
        )
    return None


def _notification_token() -> str:
    configured = (getattr(settings, "TRIADA_NOTIFICATION_TOKEN", None) or "").strip()
    if configured:
        return configured
    return secrets.token_urlsafe(24)


def triada_create_invoice(pay_in, *, notification_token: str) -> dict | None:
    api_key, secret = _credentials()
    if not api_key or not secret:
        logger.warning("triada: TRIADA_API_KEY or TRIADA_SECRET is empty")
        return None
    amount = pay_in.amount
    if not isinstance(amount, Decimal):
        amount = Decimal(str(amount or 0))
    client = getattr(pay_in, "client", None)
    user_id = str(getattr(client, "client_id", None) or pay_in.id)
    body_obj = {
        "type": "in",
        "amount": f"{amount.quantize(Decimal('0.01')):.2f}",
        "currency": "RUB",
        "notificationUrl": triada_callback_url(),
        "notificationToken": notification_token,
        "internalId": str(pay_in.id),
        "userId": user_id[:64],
        "paymentOption": triada_payment_option(),
        "paymentMethod": None,
        "startDeal": True,
    }
    raw = json.dumps(body_obj, separators=(",", ":"), ensure_ascii=False)
    url = f"{triada_api_base()}/api/merchant/invoices"
    headers = _headers("POST", url, raw)
    if headers is None:
        return None
    try:
        response = requests.post(url, data=raw.encode("utf-8"), headers=headers, timeout=25)
    except requests.RequestException:
        logger.exception("triada create request failed pay_in=%s", pay_in.id)
        return None
    try:
        payload = response.json()
    except ValueError:
        logger.warning("triada create non-json status=%s pay_in=%s", response.status_code, pay_in.id)
        return None
    invoice = _invoice_of(payload)
    if response.status_code >= 400 or not invoice.get("id"):
        logger.warning(
            "triada create rejected status=%s pay_in=%s",
            response.status_code,
            pay_in.id,
        )
        return None
    if not triada_payment_link(invoice):
        logger.warning("triada create without payment link pay_in=%s", pay_in.id)
        return None
    return invoice


def triada_cancel_invoice(invoice_id: str) -> bool:
    invoice_id = (invoice_id or "").strip()
    if not invoice_id:
        return False
    url = f"{triada_api_base()}/api/merchant/invoices/{invoice_id}/cancel"
    headers = _headers("POST", url, "")
    if headers is None:
        return False
    try:
        response = requests.post(url, data=b"", headers=headers, timeout=20)
    except requests.RequestException:
        logger.exception("triada cancel failed invoice=%s", invoice_id)
        return False
    return response.status_code < 400


def triada_cancel_if_linked(pay_in) -> None:
    session = getattr(pay_in, "triada_session", None)
    if session is None:
        return
    triada_cancel_invoice(session.provider_invoice_id)


def try_attach_triada_session(pay_in, *, client_ip: str | None = None) -> bool:
    from payments.models import TriadaPayInSession
    from payments.psp_payin import payin_routed_group_matches_ps

    _ = client_ip
    order = getattr(pay_in, "order", None)
    details = getattr(order, "payment_details", None) if order is not None else None
    group = getattr(details, "group", None) if details is not None else None
    trader = getattr(group, "trader", None) if group is not None else None
    if not is_triada_trader(trader):
        return False
    if not payin_routed_group_matches_ps(pay_in):
        return False
    existing = getattr(pay_in, "triada_session", None)
    if existing is not None and triada_payment_link(existing.create_response or {}):
        return True
    token = _notification_token()
    invoice = triada_create_invoice(pay_in, notification_token=token)
    if not invoice:
        return False
    TriadaPayInSession.objects.update_or_create(
        pay_in=pay_in,
        defaults={
            "external_id": str(pay_in.id)[:128],
            "provider_invoice_id": str(invoice.get("id") or "")[:128],
            "method_code": triada_payment_option()[:32],
            "notification_token": token[:128],
            "create_response": invoice,
            "last_notified_state": str(invoice.get("status") or "")[:64],
        },
    )
    return True
