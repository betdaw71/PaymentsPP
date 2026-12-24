"""Transgran pay-in shop. POST /api/v2/payments, HMAC-SHA256 of the compact JSON body.

Merchant sends the bank as payment_system (SberBank, TBank, Ozon) and
cross_border_currency as the destination geo (UZS, TJS, VND, ...). The shop method
code is chosen from that pair. Credentials stay in env and are never logged.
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

BANK_BY_PS = {
    "mts": "mts",
    "vtb": "vtb",
    "sberbank": "sber",
    "tbank": "tbank",
    "ozon": "ozon",
}
# Shop method code for a bank and a destination. senderBank is the bank slug.
# Brazil QR codes in the shop catalog: m2cbrl and m2vbrl.
# Ozon: TJS m2ontjs, Uzbekistan m2onuzs, Vietnam m2onvnd.
# ozonsbp is local Ozon SBP. A live Ozon+VND create with ozonsbp returned Tajikistan.
GEO_METHOD = {
    ("mts", "BRL"): "m2cbrl",
    ("vtb", "BRL"): "m2vbrl",
    ("sber", "BRL"): "m2cbrl",
    ("tbank", "UZS"): "m2tbank",
    ("ozon", "TJS"): "m2ontjs",
    ("ozon", "UZS"): "m2onuzs",
    ("ozon", "VND"): "m2onvnd",
}
TRADER_MDR = {
    "MTS": Decimal("11.2"),
    "VTB": Decimal("11.2"),
    "SberBank": Decimal("11.2"),
    "TBank": Decimal("9"),
    "Ozon": Decimal("11.2"),
}
MERCHANT_MDR = Decimal("14")


def pipay_api_base() -> str:
    return (getattr(settings, "PIPAY_API_BASE", None) or "https://pipay.su").rstrip("/")


def pipay_callback_url() -> str:
    base = (getattr(settings, "PUBLIC_API_URL", None) or "https://api.avapay.net").rstrip("/")
    return f"{base}/api/v1/webhooks/psp/pipay/"


def pipay_trader_username() -> str:
    return (getattr(settings, "PIPAY_TRADER_USERNAME", None) or "pipay").strip() or "pipay"


def is_pipay_trader(trader) -> bool:
    user = getattr(trader, "user", None) if trader is not None else None
    name = (getattr(user, "username", None) or "").strip().lower()
    return bool(name) and name == pipay_trader_username().lower()


def pipay_sign(body: str, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), body.encode("utf-8"), hashlib.sha256).hexdigest()


def _method_overrides() -> dict[str, str]:
    raw = getattr(settings, "PIPAY_METHOD_MAP", None) or ""
    if isinstance(raw, dict):
        return {str(k).strip().upper(): str(v).strip() for k, v in raw.items() if str(v).strip()}
    text = str(raw).strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        logger.warning("PIPAY_METHOD_MAP is not JSON")
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {str(k).strip().upper(): str(v).strip() for k, v in parsed.items() if str(v).strip()}


def bank_slug(payment_system_name: str) -> str:
    name = (payment_system_name or "").strip().lower()
    if name in BANK_BY_PS:
        return BANK_BY_PS[name]
    if name in {"mts", "мтс"}:
        return "mts"
    if name in {"vtb", "втб"}:
        return "vtb"
    if "sber" in name:
        return "sber"
    if "tbank" in name or "tinkoff" in name or name == "t-bank":
        return "tbank"
    if "ozon" in name:
        return "ozon"
    return ""


def pipay_method_for(payment_system_name: str, cross_border_currency: str) -> tuple[str, str] | None:
    bank = bank_slug(payment_system_name)
    if not bank:
        return None
    geo = (cross_border_currency or "").strip().upper()
    overrides = _method_overrides()
    method = overrides.get(f"{bank.upper()}:{geo}") or GEO_METHOD.get((bank, geo))
    if not method:
        return None
    return method, bank


def pipay_webhook_outcome(body: dict) -> str | None:
    result = body.get("result") if isinstance(body.get("result"), dict) else body
    state = str((result or {}).get("state") or body.get("state") or "").strip().lower()
    if state in _SUCCESS_STATES:
        return "success"
    if state in _FAIL_STATES:
        return "fail"
    return None


def _result(data: dict) -> dict:
    result = data.get("result") if isinstance(data, dict) else None
    return result if isinstance(result, dict) else {}


def pipay_map_requisite(data: dict) -> dict:
    result = _result(data) or (data if isinstance(data, dict) else {})
    address = str(result.get("address") or "").strip()
    owner = str(result.get("recipient") or "").strip()
    bank = str(result.get("bankName") or result.get("bank") or "").strip()
    page = str(result.get("url") or (data.get("url") if isinstance(data, dict) else "") or "").strip()
    out: dict[str, str] = {}
    if owner:
        out["owner"] = owner
    if bank:
        out["bank"] = bank
    if page:
        out["payment_form_url"] = page
    digits = "".join(ch for ch in address if ch.isdigit())
    if address.startswith("http://") or address.startswith("https://"):
        out.setdefault("payment_form_url", address)
    elif len(digits) >= 16:
        out["card_number"] = digits[:19]
    elif digits:
        out["phone"] = address if address.startswith("+") else f"+{digits}"
    return out


def _dump(payload: dict) -> str:
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def pipay_list_methods(currency: str = "RUB") -> tuple[bool, dict]:
    """GET /api/v2/methods. Read-only shop catalog for this merchant."""
    token = (getattr(settings, "PIPAY_API_TOKEN", None) or "").strip()
    secret = (getattr(settings, "PIPAY_SECRET", None) or "").strip()
    if not token or not secret:
        return False, {"error": "pipay_not_configured"}
    cur = (currency or "RUB").strip().upper() or "RUB"
    body = "{}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Signature": pipay_sign(body, secret),
        "Content-Type": "application/json",
    }
    url = f"{pipay_api_base()}/api/v2/methods?currency={cur}"
    try:
        response = requests.get(url, headers=headers, timeout=25)
    except requests.RequestException as exc:
        logger.warning("pipay methods failed: %s", exc)
        return False, {"error": "request_failed"}
    try:
        data = response.json()
    except ValueError:
        data = {"raw": (response.text or "")[:500]}
    if not isinstance(data, dict):
        data = {"payload": data}
    return response.status_code < 400, data


def pipay_requisite_matches_geo(pay_in: Any, data: dict) -> bool:
    geo = (getattr(pay_in, "cross_border_currency", None) or "").strip().upper()
    if geo != "VND":
        return True
    from payments.pipay_checkout import vietnam_requisite

    req = pipay_map_requisite(data)
    raw = req.get("phone") or req.get("card_number") or ""
    return vietnam_requisite(raw, req.get("bank") or "")


def pipay_create_payment(pay_in: Any) -> tuple[bool, dict]:
    token = (getattr(settings, "PIPAY_API_TOKEN", None) or "").strip()
    secret = (getattr(settings, "PIPAY_SECRET", None) or "").strip()
    merchant_id = (getattr(settings, "PIPAY_MERCHANT_ID", None) or "").strip()
    if not token or not secret or not merchant_id:
        return False, {"error": "pipay_not_configured"}

    ps_name = ""
    if getattr(pay_in, "payment_system", None) is not None:
        ps_name = pay_in.payment_system.name or ""
    picked = pipay_method_for(ps_name, getattr(pay_in, "cross_border_currency", "") or "")
    if picked is None:
        return False, {"error": "unsupported_method"}
    method, sender_bank = picked

    client = getattr(pay_in, "client", None)
    user_id = ""
    if client is not None:
        user_id = str(getattr(client, "client_id", None) or getattr(client, "id", None) or "")
    if not user_id:
        user_id = str(pay_in.id)
    user_id = user_id[:64]
    fingerprint = hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:64]

    amount = pay_in.amount
    if isinstance(amount, Decimal) and amount == amount.to_integral():
        amount_value: int | float = int(amount)
    else:
        amount_value = float(amount)

    success = (getattr(pay_in, "success_url", None) or "").strip() or "https://avapay.net"
    fail = (getattr(pay_in, "failed_url", None) or "").strip() or success
    currency = "RUB"
    if getattr(pay_in, "currency", None) is not None and pay_in.currency.symbol:
        currency = pay_in.currency.symbol.strip().upper()

    payload = {
        "orderId": str(pay_in.id),
        "merchantId": merchant_id,
        "amount": amount_value,
        "currency": currency,
        "method": method,
        "callbackUri": pipay_callback_url(),
        "successUri": success,
        "failUri": fail,
        "payer": {
            "userId": user_id,
            "fingerprint": fingerprint,
            "senderBank": sender_bank,
        },
    }
    body = _dump(payload)
    headers = {
        "Authorization": f"Bearer {token}",
        "Signature": pipay_sign(body, secret),
        "Content-Type": "application/json",
    }
    url = f"{pipay_api_base()}/api/v2/payments"
    try:
        response = requests.post(url, data=body.encode("utf-8"), headers=headers, timeout=25)
    except requests.RequestException as exc:
        logger.warning("pipay create failed PayIn=%s: %s", pay_in.id, exc)
        return False, {"error": "request_failed"}
    try:
        data = response.json()
    except ValueError:
        data = {"raw": (response.text or "")[:500]}
    if not isinstance(data, dict):
        data = {"payload": data}
    ok = response.status_code < 400 and data.get("status") is True
    result = _result(data)
    page = str(result.get("url") or data.get("url") or "").strip()
    if ok and not (page or result.get("address")):
        ok = False
    data["_method"] = method
    return ok, data


def pipay_requisite_for_payin(pay_in: Any) -> dict | None:
    from payments.models import PipayPayInSession
    from payments.psp_payin import requisite_payload_has_fields

    session = PipayPayInSession.objects.filter(pay_in_id=pay_in.pk).first()
    if session is None:
        return None
    req = pipay_map_requisite(session.create_response or {})
    if not requisite_payload_has_fields(req):
        return None
    if not pipay_requisite_matches_geo(pay_in, session.create_response or {}):
        return None
    from payments.pipay_checkout import our_payment_url

    # Merchant, Melbet and the trader cabinet get our page. The shop URL stays in the session.
    req = dict(req)
    req["payment_form_url"] = our_payment_url(pay_in)
    return req


def enrich_payin_payment_details(representation: dict, pay_in: Any) -> dict:
    from payments.pipay_checkout import our_payment_url

    req = pipay_requisite_for_payin(pay_in)
    if req:
        req = dict(req)
        # Player and merchant stay on our domain. The shop page is not the link we give out.
        req["payment_form_url"] = our_payment_url(pay_in)
        representation["payment_details"] = req
    return representation


def try_attach_pipay_session(pay_in: Any) -> bool | None:
    from payments.models import PipayPayInSession
    from payments.psp_payin import payin_routed_group_matches_ps

    if pay_in.order is None or pay_in.order.payment_details is None:
        return None
    trader = pay_in.order.payment_details.group.trader
    if not is_pipay_trader(trader):
        return None
    if not payin_routed_group_matches_ps(pay_in):
        return False

    session, _ = PipayPayInSession.objects.get_or_create(
        pay_in=pay_in,
        defaults={
            "external_id": str(pay_in.id),
            "cross_border_currency": (getattr(pay_in, "cross_border_currency", None) or "")[:8],
            "create_response": {},
            "last_webhook_payload": {},
        },
    )
    ok, data = pipay_create_payment(pay_in)
    result = _result(data)
    session.method_code = str(data.get("_method") or "")[:32]
    session.cross_border_currency = (getattr(pay_in, "cross_border_currency", None) or "")[:8]
    session.create_response = {k: v for k, v in data.items() if k != "_method"}
    session.provider_payment_id = str(result.get("id") or "")[:128]
    session.save(
        update_fields=[
            "method_code",
            "cross_border_currency",
            "create_response",
            "provider_payment_id",
            "updated_at",
        ]
    )
    if ok and not pipay_requisite_matches_geo(pay_in, data):
        logger.error(
            "pipay create returned a non-Vietnam requisite PayIn=%s method=%s",
            pay_in.id,
            session.method_code,
        )
        ok = False
    if not ok:
        logger.error("pipay create gave no page PayIn=%s", pay_in.id)
    return bool(ok)


def resolve_pipay_webhook_session(order_id: str | None, provider_id: str | None):
    from payments.models import PipayPayInSession

    if order_id:
        session = PipayPayInSession.objects.filter(external_id=str(order_id)[:128]).first()
        if session is not None:
            return session
        session = PipayPayInSession.objects.filter(pay_in_id=str(order_id)).first()
        if session is not None:
            return session
    if provider_id:
        return PipayPayInSession.objects.filter(provider_payment_id=str(provider_id)[:128]).first()
    return None


def pipay_signature_ok(raw_body: bytes, header_value: str) -> bool:
    secret = (getattr(settings, "PIPAY_SECRET", None) or "").strip()
    if not secret or not header_value:
        return False
    try:
        text = raw_body.decode("utf-8")
    except UnicodeDecodeError:
        return False
    expected = pipay_sign(text, secret)
    return hmac.compare_digest(expected, header_value.strip())
