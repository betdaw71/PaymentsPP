"""Fynzah (Paayzen) pay-in. POST https://paayzen.com/api/v2/payments.

Auth matches the shop contract: Authorization Bearer plus Signature, the
HMAC-SHA256 hex of the exact compact JSON body. NSPK returns a payable link.
C2CKZT asks the shop for method m2c_c2c_kz and returns the Kazakhstan card.
Credentials stay in env and are never logged.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
from decimal import Decimal
from typing import Any

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

_SUCCESS_STATES = {"finished"}
_FAIL_STATES = {"canceled", "cancelled", "expired", "failed"}
_LINK_KEYS = (
    "address",
    "url",
    "qr",
    "qrUrl",
    "qr_url",
    "paymentUrl",
    "payment_url",
    "nspk",
    "deeplink",
)


def fynzah_api_base() -> str:
    return (getattr(settings, "FYNZAH_API_BASE", None) or "https://paayzen.com").rstrip("/")


def fynzah_callback_url() -> str:
    base = (getattr(settings, "PUBLIC_API_URL", None) or "https://api.avapay.net").rstrip("/")
    return f"{base}/api/v1/webhooks/psp/fynzah/"


def fynzah_trader_username() -> str:
    return (getattr(settings, "FYNZAH_TRADER_USERNAME", None) or "fynzah").strip() or "fynzah"


def fynzah_method_code() -> str:
    """Shop method for «НСПК QR». Override with FYNZAH_NSPK_METHOD (nspk, nspk_m, nspk_std)."""
    code = (getattr(settings, "FYNZAH_NSPK_METHOD", None) or "nspk").strip()
    return code or "nspk"


def fynzah_c2ckzt_method_code() -> str:
    """Shop method for C2CKZT. The live cabinet lists m2c_c2c_kz for KZT."""
    code = (getattr(settings, "FYNZAH_C2CKZT_METHOD", None) or "m2c_c2c_kz").strip()
    return code or "m2c_c2c_kz"


def _payin_ps_name(pay_in) -> str:
    payment_system = getattr(pay_in, "payment_system", None)
    return (getattr(payment_system, "name", None) or "").strip().upper()


def _payin_currency(pay_in) -> str:
    currency = getattr(pay_in, "currency", None)
    symbol = (getattr(currency, "symbol", None) or "").strip().upper()
    if symbol:
        return symbol
    payment_system = getattr(pay_in, "payment_system", None)
    ps_currency = getattr(payment_system, "currency", None) if payment_system is not None else None
    return (getattr(ps_currency, "symbol", None) or "").strip().upper()


def fynzah_is_c2ckzt(pay_in) -> bool:
    expected = (getattr(settings, "C2CKZT_NAME", None) or "C2CKZT").strip().upper() or "C2CKZT"
    return _payin_ps_name(pay_in) == expected and _payin_currency(pay_in) in {"", "KZT"}


def fynzah_route_for_payin(pay_in) -> tuple[str, str] | None:
    """Return (method, currency) for a pay-in Fynzah can open, else None."""
    if fynzah_is_c2ckzt(pay_in):
        return fynzah_c2ckzt_method_code(), "KZT"
    name = _payin_ps_name(pay_in)
    if name in {"", "NSPKQR"} and _payin_currency(pay_in) in {"", "RUB"}:
        return fynzah_method_code(), "RUB"
    return None


def is_fynzah_trader(trader) -> bool:
    user = getattr(trader, "user", None) if trader is not None else None
    name = (getattr(user, "username", None) or "").strip().lower()
    return bool(name) and name == fynzah_trader_username().lower()


def _credentials() -> tuple[str, str, str]:
    token = (getattr(settings, "FYNZAH_API_TOKEN", None) or "").strip()
    secret = (getattr(settings, "FYNZAH_SECRET", None) or "").strip()
    merchant_id = (getattr(settings, "FYNZAH_MERCHANT_ID", None) or "").strip()
    return token, secret, merchant_id


def _sign(secret: str, raw: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()


def fynzah_signature_ok(raw: bytes, signature: str) -> bool:
    secret = (getattr(settings, "FYNZAH_SECRET", None) or "").strip()
    given = (signature or "").strip().lower()
    if not secret or not given:
        return False
    expected = _sign(secret, raw)
    return hmac.compare_digest(expected, given)


def _http_link(value: Any) -> str:
    text = str(value or "").strip()
    if text.startswith("https://") or text.startswith("http://"):
        return text
    return ""


def _result_of(payload: dict) -> dict:
    result = payload.get("result") if isinstance(payload.get("result"), dict) else {}
    if result:
        return result
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    return data


def fynzah_payment_link(payload: dict) -> str:
    """Prefer an NSPK link. The shop page is the fallback when address is not a URL."""
    if not isinstance(payload, dict):
        return ""
    result = _result_of(payload)
    found: list[str] = []
    for source in (result, payload):
        for key in _LINK_KEYS:
            link = _http_link(source.get(key))
            if link and link not in found:
                found.append(link)
    for link in found:
        lowered = link.lower()
        if "nspk" in lowered or "qr." in lowered:
            return link
    for link in found:
        if "paayzen.com/pay" not in link.lower():
            return link
    return found[0] if found else ""


def _card_digits(value: Any) -> str:
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    if 16 <= len(digits) <= 19:
        return digits[:19]
    return ""


def _phone_value(value: Any) -> str:
    text = str(value or "").strip()
    digits = "".join(ch for ch in text if ch.isdigit())
    if text.startswith("+") and len(digits) >= 10:
        return "+" + digits
    if 10 <= len(digits) <= 15:
        return "+" + digits
    return ""


def fynzah_map_requisite(payload: dict) -> dict:
    """NSPK link, or the C2CKZT card and phone from the same create response."""
    if not isinstance(payload, dict):
        return {}
    result = _result_of(payload)
    out: dict[str, str] = {}
    link = fynzah_payment_link(payload)
    if link:
        out["payment_form_url"] = link
        out["qr_payload"] = link
    card = _card_digits(result.get("card") or result.get("cardNumber") or result.get("card_number"))
    address = str(result.get("address") or "").strip()
    if not card and not _http_link(address):
        card = _card_digits(address)
    phone = _phone_value(result.get("phone") or "")
    if not phone and not _http_link(address) and not _card_digits(address):
        phone = _phone_value(address)
    if card:
        out["card_number"] = card
    if phone:
        out["phone"] = phone
    owner = str(result.get("recipient") or result.get("holder") or "").strip()
    bank = str(result.get("bankName") or result.get("bank") or "").strip()
    if owner:
        out["owner"] = owner
    if bank and not _http_link(bank):
        out["bank"] = bank
    if link:
        try:
            from basics.qr_payload import _make_qr_data_uri

            image = _make_qr_data_uri(link)
            if image:
                out["qr_image_url"] = image
        except Exception:
            logger.exception("fynzah qr image")
    if not (out.get("payment_form_url") or out.get("card_number") or out.get("phone")):
        return {}
    return out


def fynzah_requisite_for_payin(pay_in) -> dict | None:
    session = getattr(pay_in, "fynzah_session", None)
    if session is None:
        return None
    mapped = fynzah_map_requisite(session.create_response or {})
    if not mapped:
        return None
    # Melbet prefers payment_form_url over the card. C2CKZT must hand over the card.
    if fynzah_is_c2ckzt(pay_in) and (mapped.get("card_number") or mapped.get("phone")):
        mapped = dict(mapped)
        mapped.pop("payment_form_url", None)
        mapped.pop("qr_payload", None)
        mapped.pop("qr_image_url", None)
    return mapped


def enrich_payin_payment_details(representation: dict, pay_in) -> dict:
    req = fynzah_requisite_for_payin(pay_in)
    if not req:
        return representation
    details = representation.get("payment_details")
    merged = dict(details) if isinstance(details, dict) else {}
    merged.update(req)
    representation["payment_details"] = merged
    return representation


def fynzah_webhook_outcome(body: dict) -> str | None:
    result = _result_of(body) if isinstance(body, dict) else {}
    state = str((body or {}).get("state") or result.get("state") or "").strip().lower()
    status_flag = (body or {}).get("status")
    if state in _SUCCESS_STATES and status_flag not in (False, 0, "false", "0"):
        return "success"
    if state in _FAIL_STATES:
        return "fail"
    return None


def resolve_fynzah_webhook_session(order_id: str | None, provider_id: str | None):
    from payments.models import FynzahPayInSession

    if order_id:
        session = (
            FynzahPayInSession.objects.filter(external_id=str(order_id)[:128])
            .select_related("pay_in")
            .first()
        )
        if session is not None:
            return session
    if provider_id:
        return (
            FynzahPayInSession.objects.filter(provider_payment_id=str(provider_id)[:128])
            .select_related("pay_in")
            .first()
        )
    return None


def _payer(pay_in, client_ip: str | None) -> dict:
    client = getattr(pay_in, "client", None)
    user_id = str(getattr(client, "client_id", None) or pay_in.id)
    payer: dict[str, str] = {"userId": user_id[:64]}
    phone = str(getattr(client, "phone", None) or "").strip()
    email = str(getattr(client, "email", None) or "").strip()
    if phone:
        payer["phone"] = phone[:32]
    # Some nspk providers accept a payment only when phone and email are both set.
    if not email and user_id:
        email = f"{user_id[:40]}@payer.avapay.net"
    if email:
        payer["email"] = email[:120]
    ip = (client_ip or "").strip()
    if ip:
        payer["userIp"] = ip[:64]
    order = getattr(pay_in, "order", None)
    solution = getattr(order, "solution", None) if order is not None else None
    if solution is not None and getattr(solution, "ftd", None) is not None:
        payer["type"] = "ftd" if solution.ftd else "std"
    return payer


def fynzah_create_payment(pay_in, *, client_ip: str | None = None) -> dict | None:
    token, secret, merchant_id = _credentials()
    if not token or not secret or not merchant_id:
        logger.warning("fynzah: FYNZAH_API_TOKEN, FYNZAH_SECRET or FYNZAH_MERCHANT_ID is empty")
        return None
    route = fynzah_route_for_payin(pay_in)
    if route is None:
        logger.warning("fynzah: payment system is not NSPKQR or C2CKZT pay_in=%s", getattr(pay_in, "id", ""))
        return None
    method, currency = route
    amount = pay_in.amount
    if isinstance(amount, Decimal) and amount == amount.to_integral():
        amount_value: int | float = int(amount)
    else:
        amount_value = float(amount or 0)
    body = {
        "orderId": str(pay_in.id),
        "merchantId": merchant_id,
        "amount": amount_value,
        "method": method,
        "currency": currency,
        "callbackUri": fynzah_callback_url(),
        "payer": _payer(pay_in, client_ip),
    }
    raw = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {token}",
        "Signature": _sign(secret, raw),
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    url = f"{fynzah_api_base()}/api/v2/payments"
    try:
        response = requests.post(url, data=raw, headers=headers, timeout=25)
    except requests.RequestException:
        logger.exception("fynzah create request failed pay_in=%s", pay_in.id)
        return None
    try:
        payload = response.json()
    except ValueError:
        logger.warning("fynzah create non-json status=%s pay_in=%s", response.status_code, pay_in.id)
        return None
    if response.status_code >= 400 or not isinstance(payload, dict) or payload.get("status") is False:
        logger.warning(
            "fynzah create rejected status=%s pay_in=%s error=%s",
            response.status_code,
            pay_in.id,
            str(payload.get("error") or payload.get("message") or "")[:180],
        )
        return None
    mapped = fynzah_map_requisite(payload)
    if fynzah_is_c2ckzt(pay_in):
        if not (mapped.get("card_number") or mapped.get("phone")):
            logger.warning(
                "fynzah create without KZT card pay_in=%s state=%s",
                pay_in.id,
                _result_of(payload).get("state"),
            )
            return None
    elif not mapped.get("payment_form_url"):
        logger.warning("fynzah create without payment link pay_in=%s state=%s", pay_in.id, _result_of(payload).get("state"))
        return None
    return payload


def try_attach_fynzah_session(pay_in, *, client_ip: str | None = None) -> bool:
    from payments.models import FynzahPayInSession
    from payments.psp_payin import payin_routed_group_matches_ps

    order = getattr(pay_in, "order", None)
    details = getattr(order, "payment_details", None) if order is not None else None
    group = getattr(details, "group", None) if details is not None else None
    trader = getattr(group, "trader", None) if group is not None else None
    if not is_fynzah_trader(trader):
        return False
    if not payin_routed_group_matches_ps(pay_in):
        return False
    if fynzah_route_for_payin(pay_in) is None:
        return False
    existing = getattr(pay_in, "fynzah_session", None)
    if existing is not None and fynzah_map_requisite(existing.create_response or {}):
        return True
    payload = fynzah_create_payment(pay_in, client_ip=client_ip)
    if not payload:
        return False
    result = _result_of(payload)
    provider_id = str(result.get("id") or "")[:128]
    method = (fynzah_route_for_payin(pay_in) or (fynzah_method_code(), "RUB"))[0]
    FynzahPayInSession.objects.update_or_create(
        pay_in=pay_in,
        defaults={
            "external_id": str(pay_in.id)[:128],
            "provider_payment_id": provider_id,
            "method_code": method[:32],
            "create_response": payload,
            "last_notified_state": str(result.get("state") or "")[:64],
        },
    )
    return True
