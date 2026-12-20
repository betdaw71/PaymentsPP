"""GRX / haxc7hbi H2H: POST /trades/make, header token_access.

Two shops:
  ozon   — RUB Ozon H2H, trader MDR 10.5%, USDT/RUB from Rapira sell
  kzt_qr — KZT QR ИП, trader MDR 9%, XE +4

Shop cards: Ozon RUB method SBP_Ozon_Trans. KZT QR tries QR_KZT, then
QR_KZT_1, then QR_KZT_2. Override with GRX_OZON_PAYMENT_METHOD and
GRX_KZT_QR_PAYMENT_METHOD (comma-separated).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import struct
import time
from decimal import Decimal
from typing import Any

import requests
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

CABINET_OZON = "ozon"
CABINET_KZT_QR = "kzt_qr"

_SUCCESS_STATUSES = {"closed"}
_FAIL_STATUSES = {
    "cancelled user",
    "cancelled timeout",
    "cancelled duplicate",
    "cancelled trader",
    "cancelled merchant",
}
_WEBHOOK_IPS = {
    "157.180.127.109",
    "89.167.33.180",
    "65.21.185.227",
    "37.27.25.21",
    "65.108.62.88",
    "37.27.32.128",
}


def _norm_status(raw) -> str:
    return " ".join(str(raw or "").strip().lower().replace("_", " ").split())


def grx_api_base() -> str:
    return (getattr(settings, "GRX_API_BASE", None) or "https://q5jt.haxc7hbi.com/api").rstrip("/")


def grx_sso_base() -> str:
    return (getattr(settings, "GRX_SSO_BASE", None) or "https://sso.haxc7hbi.com").rstrip("/")


def grx_callback_url() -> str:
    base = (getattr(settings, "PUBLIC_API_URL", None) or "https://api.avapay.net").rstrip("/")
    return f"{base}/api/v1/webhooks/psp/grx/"


def _cabinet_spec(cabinet: str) -> dict[str, str]:
    key = (cabinet or CABINET_OZON).strip().lower()
    if key in {CABINET_KZT_QR, "kzt", "qr"}:
        return {
            "id": CABINET_KZT_QR,
            "token_setting": "GRX_KZT_QR_TOKEN_ACCESS",
            "login_setting": "GRX_KZT_QR_LOGIN",
            "otp_setting": "GRX_KZT_QR_OTP",
            "sign_setting": "GRX_KZT_QR_SIGN_KEY",
            "method_setting": "GRX_KZT_QR_PAYMENT_METHOD",
            "method_default": "QR_KZT,QR_KZT_1,QR_KZT_2",
            "username_setting": "GRX_KZT_QR_TRADER_USERNAME",
            "username_default": "grx_kzt_qr",
            "currency": "KZT",
        }
    return {
        "id": CABINET_OZON,
        "token_setting": "GRX_OZON_TOKEN_ACCESS",
        "login_setting": "GRX_OZON_LOGIN",
        "otp_setting": "GRX_OZON_OTP",
        "sign_setting": "GRX_OZON_SIGN_KEY",
        "method_setting": "GRX_OZON_PAYMENT_METHOD",
        "method_default": "SBP_Ozon_Trans",
        "username_setting": "GRX_OZON_TRADER_USERNAME",
        "username_default": "grx_ozon",
        "currency": "RUB",
    }


def grx_trader_username(cabinet: str = CABINET_OZON) -> str:
    spec = _cabinet_spec(cabinet)
    return (getattr(settings, spec["username_setting"], None) or spec["username_default"]).strip()


def grx_trader_usernames() -> set[str]:
    return {grx_trader_username(CABINET_OZON), grx_trader_username(CABINET_KZT_QR)}


def is_grx_trader(trader) -> bool:
    if trader is None:
        return False
    user = getattr(trader, "user", None)
    name = (getattr(user, "username", None) or "").strip()
    return name in grx_trader_usernames()


def grx_cabinet_for_trader(trader) -> str | None:
    user = getattr(trader, "user", None)
    name = (getattr(user, "username", None) or "").strip()
    if name == grx_trader_username(CABINET_OZON):
        return CABINET_OZON
    if name == grx_trader_username(CABINET_KZT_QR):
        return CABINET_KZT_QR
    return None


def grx_payment_methods(cabinet: str) -> list[str]:
    spec = _cabinet_spec(cabinet)
    raw = (getattr(settings, spec["method_setting"], None) or spec["method_default"]).strip()
    methods = [part.strip() for part in raw.split(",") if part.strip()]
    return methods or [spec["method_default"]]


def grx_payment_method(cabinet: str) -> str:
    return grx_payment_methods(cabinet)[0]


def _setting(name: str) -> str:
    return (getattr(settings, name, None) or "").strip()


def totp_code(secret: str, *, now: int | None = None, digits: int = 6, period: int = 30) -> str:
    raw = (secret or "").strip().replace(" ", "").upper()
    pad = "=" * ((8 - len(raw) % 8) % 8)
    key = base64.b32decode(raw + pad, casefold=True)
    counter = int((now if now is not None else time.time()) // period)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(code % (10**digits)).zfill(digits)


def _otp_value(raw: str) -> str:
    value = (raw or "").strip()
    if value.isdigit() and len(value) in {6, 8}:
        return value
    if not value:
        return ""
    return totp_code(value)


def _pick(data: dict, *keys: str) -> str:
    for key in keys:
        val = data.get(key)
        if val:
            return str(val).strip()
    return ""


def grx_login(cabinet: str) -> tuple[str, str]:
    """SSO POST /login. Returns (token_access, sign_key). Empty strings if not configured."""
    spec = _cabinet_spec(cabinet)
    login = _setting(spec["login_setting"])
    otp_raw = _setting(spec["otp_setting"])
    if not login or not otp_raw:
        return "", ""
    body = {"login": login, "otp": _otp_value(otp_raw)}
    url = f"{grx_sso_base()}/login"
    try:
        response = requests.post(url, json=body, timeout=20)
    except requests.RequestException as exc:
        logger.warning("GRX SSO login failed cabinet=%s: %s", cabinet, exc)
        return "", ""
    try:
        data = response.json()
    except ValueError:
        data = {}
    if not isinstance(data, dict) or response.status_code >= 400:
        logger.warning("GRX SSO login HTTP %s cabinet=%s", response.status_code, cabinet)
        return "", ""
    token = _pick(data, "token_access", "tokenAccess", "access_token", "token")
    sign = _pick(data, "sign_key", "signKey", "sing_key", "sign")
    return token, sign


def grx_refresh_token(long_token: str, sign_key: str) -> str:
    """GET /refresh. The acquiring API wants this 20-minute token in the token_access header."""
    if not long_token or not sign_key:
        return ""
    url = f"{grx_sso_base()}/refresh"
    headers = {"token_access": long_token, "sign_key": sign_key, "Accept": "application/json"}
    try:
        response = requests.get(url, headers=headers, timeout=20)
    except requests.RequestException as exc:
        logger.warning("GRX SSO refresh failed: %s", exc)
        return ""
    try:
        data = response.json()
    except ValueError:
        text = (response.text or "").strip()
        return text if response.status_code < 400 and text else ""
    if response.status_code >= 400 or not isinstance(data, dict):
        logger.warning("GRX SSO refresh HTTP %s", response.status_code)
        return ""
    return _pick(data, "refresh_token", "refreshToken", "token_access", "tokenAccess", "access_token", "token")


def grx_token_access(cabinet: str) -> str:
    spec = _cabinet_spec(cabinet)
    static = _setting(spec["token_setting"])
    cache_key = f"grx:api-token:{spec['id']}"
    cached = cache.get(cache_key)
    if isinstance(cached, str) and cached:
        return cached
    if static:
        cache.set(cache_key, static, 60 * 15)
        return static
    long_key = f"grx:token:{spec['id']}"
    sign_key = f"grx:sign:{spec['id']}"
    long_token = cache.get(long_key)
    sign = cache.get(sign_key)
    if not (isinstance(long_token, str) and long_token and isinstance(sign, str) and sign):
        long_token, sign = grx_login(cabinet)
        if long_token:
            cache.set(long_key, long_token, 60 * 60 * 17)
        if sign:
            cache.set(sign_key, sign, 60 * 60 * 17)
    refreshed = grx_refresh_token(long_token or "", sign or "")
    token = refreshed or (long_token or "")
    if token:
        cache.set(cache_key, token, 60 * 15 if refreshed else 60 * 5)
    return token


def _headers(cabinet: str) -> dict[str, str]:
    token = grx_token_access(cabinet)
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if token:
        headers["token_access"] = token
    return headers


def _trace(pay_in, direction: str, body: dict, *, url: str = "", note: str = "") -> None:
    if pay_in is None:
        return
    try:
        from payments.payin_trace import trace_log

        trace_log(pay_in=pay_in, direction=direction, body=body, http_method="POST", url=url, note=note)
    except Exception:
        logger.debug("GRX trace skipped", exc_info=True)


def grx_create_trade(
    *,
    cabinet: str,
    amount,
    merchant_payment_id: str,
    customer_id: str,
    currency: str,
    sub_merchant_id: str = "",
    payment_method: str = "",
    pay_in: Any = None,
) -> tuple[bool, dict]:
    token = grx_token_access(cabinet)
    if not token:
        return False, {"error": "grx_token_missing", "cabinet": cabinet}
    method = (payment_method or grx_payment_method(cabinet)).strip()
    dec = Decimal(str(amount))
    amount_out: int | float = int(dec) if dec == dec.to_integral_value() else float(dec)
    payload = {
        "amount": amount_out,
        "currency_code": (currency or _cabinet_spec(cabinet)["currency"]).upper(),
        "crypto_currency_code": "USDT",
        "payment_method": method,
        "customer_id": customer_id,
        "merchant_payment_id": merchant_payment_id,
    }
    if sub_merchant_id:
        payload["sub_merchant_id"] = sub_merchant_id
    url = f"{grx_api_base()}/trades/make"
    from payments.payin_trace import Direction

    _trace(pay_in, Direction.GRX_OUT_REQUEST, payload, url=url, note=cabinet)
    try:
        response = requests.post(url, json=payload, headers=_headers(cabinet), timeout=25)
    except requests.RequestException as exc:
        err = {"error": "grx_request_failed", "detail": str(exc)}
        _trace(pay_in, Direction.GRX_OUT_RESPONSE, err, url=url, note=cabinet)
        return False, err
    try:
        data = response.json()
    except ValueError:
        data = {"raw": (response.text or "")[:2000]}
    if not isinstance(data, dict):
        data = {"payload": data}
    _trace(pay_in, Direction.GRX_OUT_RESPONSE, data, url=url, note=f"http={response.status_code}")
    if response.status_code >= 400 or data.get("error"):
        data = dict(data)
        data["http_status"] = response.status_code
        if not data.get("error") and not data.get("message") and not data.get("detail"):
            data["error"] = f"http_{response.status_code}"
        return False, data
    status = _norm_status(data.get("status"))
    if status and status != "opened":
        return False, data
    return True, data


def grx_cancel_trade(*, cabinet: str, provider_id: str, pay_in: Any = None) -> tuple[bool, dict]:
    if not provider_id or not grx_token_access(cabinet):
        return False, {"error": "grx_cancel_skipped"}
    url = f"{grx_api_base()}/trades/{provider_id}/cancel"
    try:
        response = requests.post(url, headers=_headers(cabinet), timeout=20)
    except requests.RequestException as exc:
        return False, {"error": str(exc)}
    try:
        data = response.json()
    except ValueError:
        data = {"raw": (response.text or "")[:500]}
    if not isinstance(data, dict):
        data = {"payload": data}
    return response.status_code < 400 and not data.get("error"), data


def grx_webhook_outcome(body: dict | None) -> str | None:
    if not isinstance(body, dict):
        return None
    kind = _norm_status(body.get("type") or body.get("callback_type"))
    if kind == "correction":
        return None
    status = _norm_status(body.get("status"))
    if status in _SUCCESS_STATUSES:
        return "success"
    if status in _FAIL_STATUSES or status.startswith("cancelled"):
        return "fail"
    return None


def grx_webhook_ip_allowed(remote_addr: str | None) -> bool:
    flag = str(getattr(settings, "GRX_WEBHOOK_IP_CHECK", "1")).strip().lower()
    if flag in {"0", "false", "no", "off"}:
        return True
    ip = (remote_addr or "").strip()
    if "," in ip:
        ip = ip.split(",")[0].strip()
    extra = str(getattr(settings, "GRX_WEBHOOK_IPS", "") or "")
    allowed = set(_WEBHOOK_IPS)
    allowed.update(part.strip() for part in extra.split(",") if part.strip())
    return ip in allowed


def _digits(value: str) -> str:
    return "".join(ch for ch in value if ch.isdigit())


def _is_url(value: str) -> bool:
    return value.lower().startswith("http://") or value.lower().startswith("https://")


def _target_bank(url: str) -> str:
    marker = "targetbank="
    lower = url.lower()
    pos = lower.find(marker)
    if pos < 0:
        return ""
    raw = url[pos + len(marker) :]
    return raw.split("&", 1)[0].strip()


def grx_map_requisite(body: dict | None, *, include_links: bool = True) -> dict:
    """Merchant requisites.

    Ozon RUB (include_links=False) is phone + holder only. The provider link is dropped.
    A URL in pan (Kaspi QR) is a QR payload, not a card number.
    """
    if not isinstance(body, dict):
        return {}
    pan = str(body.get("pan") or "").strip()
    phone = str(body.get("phone") or "").strip()
    owner = str(body.get("seller_name") or body.get("name_holder") or body.get("owner") or "").strip() or "—"
    banks = body.get("support_banks") or body.get("support_bank") or body.get("bank")
    if isinstance(banks, list):
        bank = ", ".join(str(item) for item in banks if item)
    else:
        bank = str(banks or "").strip()
    qr_link = str(body.get("qr_link") or body.get("deep_link") or "").strip()
    qr_data = str(body.get("qr_data") or body.get("emv_co_qr") or "").strip()
    pan_is_url = _is_url(pan)
    if pan_is_url and not qr_link:
        qr_link = pan
    if not bank:
        bank = _target_bank(qr_link) or ("Kaspi" if "kaspi" in (pan + qr_link).lower() else "Ozon")
    digits = "" if pan_is_url else _digits(pan)
    out: dict[str, str] = {"owner": owner, "bank": bank}
    if include_links and qr_data:
        out["qr_payload"] = qr_data
    if include_links and qr_link:
        out["payment_form_url"] = qr_link
        if not qr_data:
            out["qr_payload"] = qr_link
    if phone and not digits:
        formatted = phone if phone.startswith("+") else f"+{_digits(phone)}"
        out["phone"] = formatted
    elif len(digits) >= 16:
        out["card_number"] = digits[:19]
    elif 10 <= len(digits) <= 15:
        out["phone"] = f"+{digits}"
    return out


def grx_requisite_for_payin(pay_in: Any) -> dict | None:
    from payments.models import GrxPayInSession
    from payments.psp_payin import requisite_payload_has_fields

    session = GrxPayInSession.objects.filter(pay_in_id=pay_in.pk).first()
    if session is None:
        return None
    include_links = (session.cabinet or "") != CABINET_OZON
    req = grx_map_requisite(session.create_response or {}, include_links=include_links)
    return req if requisite_payload_has_fields(req) else None


def enrich_payin_payment_details(representation: dict, pay_in: Any) -> dict:
    req = grx_requisite_for_payin(pay_in)
    if req:
        representation["payment_details"] = req
    return representation


def try_attach_grx_session(pay_in: Any) -> bool | None:
    from payments.models import GrxPayInSession
    from payments.psp_payin import payin_routed_group_matches_ps, requisite_payload_has_fields

    if pay_in.order is None or pay_in.order.payment_details is None:
        return None
    trader = pay_in.order.payment_details.group.trader
    cabinet = grx_cabinet_for_trader(trader)
    if cabinet is None:
        return None
    if not payin_routed_group_matches_ps(pay_in):
        return False

    external_id = str(pay_in.id)
    currency = ""
    if pay_in.currency:
        currency = (pay_in.currency.symbol or "").strip().upper()
    merchant_name = ""
    solution = getattr(pay_in.order, "solution", None)
    merchant = getattr(solution, "merchant", None) if solution is not None else None
    user = getattr(merchant, "user", None) if merchant is not None else None
    merchant_name = (getattr(user, "username", None) or "").strip()
    customer = ""
    client = getattr(pay_in, "client", None)
    if client is not None:
        customer = str(getattr(client, "client_id", None) or getattr(client, "id", None) or "")
    if not customer:
        customer = f"cust-{external_id}"

    session, _ = GrxPayInSession.objects.get_or_create(
        pay_in=pay_in,
        defaults={"external_id": external_id, "cabinet": cabinet, "create_response": {}, "last_webhook_payload": {}},
    )
    session.cabinet = cabinet
    session.save(update_fields=["cabinet", "updated_at"])

    methods = grx_payment_methods(cabinet)
    last: dict = {}
    for index, method in enumerate(methods):
        merchant_payment_id = external_id if index == 0 else f"{external_id}-{index}"
        ok, data = grx_create_trade(
            cabinet=cabinet,
            amount=pay_in.amount,
            merchant_payment_id=merchant_payment_id,
            customer_id=customer[:128],
            currency=currency,
            sub_merchant_id=merchant_name,
            payment_method=method,
            pay_in=pay_in,
        )
        last = data if isinstance(data, dict) else {"payload": data}
        provider_id = str(last.get("id") or "")
        req = grx_map_requisite(last) if ok else {}
        if ok and requisite_payload_has_fields(req):
            session.external_id = merchant_payment_id
            session.create_response = last
            session.provider_trade_id = provider_id
            session.save(update_fields=["external_id", "create_response", "provider_trade_id", "updated_at"])
            return True
        if provider_id:
            grx_cancel_trade(cabinet=cabinet, provider_id=provider_id, pay_in=pay_in)
        logger.warning("GRX method %s gave no requisite PayIn=%s", method, pay_in.id)
    session.external_id = external_id
    session.create_response = last or {"error": "no_payment_detail_in_response"}
    session.provider_trade_id = ""
    session.save(update_fields=["external_id", "create_response", "provider_trade_id", "updated_at"])
    logger.error("GRX create trade failed PayIn=%s cabinet=%s", pay_in.id, cabinet)
    return False


def grx_cancel_if_linked(pay_in: Any) -> None:
    from payments.models import GrxPayInSession

    try:
        session = GrxPayInSession.objects.get(pay_in=pay_in)
    except GrxPayInSession.DoesNotExist:
        return
    if not session.provider_trade_id:
        return
    ok, data = grx_cancel_trade(cabinet=session.cabinet or CABINET_OZON, provider_id=session.provider_trade_id, pay_in=pay_in)
    if not ok:
        logger.warning("GRX cancel failed PayIn=%s: %s", pay_in.id, data)


def resolve_grx_webhook_session(*, merchant_payment_id: str | None, provider_id: str | None):
    from payments.models import GrxPayInSession

    if merchant_payment_id:
        session = GrxPayInSession.objects.filter(external_id=str(merchant_payment_id)).select_related("pay_in").first()
        if session is not None:
            return session
    if provider_id:
        return GrxPayInSession.objects.filter(provider_trade_id=str(provider_id)).select_related("pay_in").first()
    return None


def rapira_book_url() -> str:
    return (
        getattr(settings, "RAPIRA_BOOK_URL", None) or "https://api.rapira.net/market/exchange-plate-mini"
    ).strip()


def rapira_rates_url() -> str:
    return (getattr(settings, "GRX_RAPIRA_RATES_URL", None) or "https://api.rapira.net/open/market/rates").strip()


def rapira_ps_names() -> set[str]:
    raw = getattr(settings, "RAPIRA_PS_NAMES", None) or "OZONRUB,MTS,VTB,SberBank,TBank,Ozon,PSB"
    return {part.strip().upper() for part in str(raw).split(",") if part.strip()}


def rapira_http_timeout() -> float:
    raw = getattr(settings, "RAPIRA_HTTP_TIMEOUT", 5)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        value = 5.0
    return value if value > 0 else 5.0


_USDT_RUB_CACHE: dict[str, Any] = {"at": 0.0, "rate": None, "filled": False}
_USDT_RUB_CACHE_TTL = 25.0


def reset_usdt_rub_rate_cache() -> None:
    _USDT_RUB_CACHE["at"] = 0.0
    _USDT_RUB_CACHE["rate"] = None
    _USDT_RUB_CACHE["filled"] = False


def uses_rapira_rate(payment_system_name: str) -> bool:
    return (payment_system_name or "").strip().upper() in rapira_ps_names()


def parse_rapira_red_top(payload) -> Decimal | None:
    """First SELL row of the USDT/RUB book. On the site that row is the red top price."""
    ask = payload.get("ask") if isinstance(payload, dict) else None
    if not isinstance(ask, dict):
        return None
    direction = str(ask.get("direction") or "SELL").strip().upper()
    if direction != "SELL":
        return None
    items = ask.get("items") or []
    if not items or not isinstance(items[0], dict):
        return None
    raw = items[0].get("price")
    try:
        rate = Decimal(str(raw))
    except Exception:
        return None
    if rate <= 0:
        return None
    return rate.quantize(Decimal("0.01"))


def fetch_rapira_order_book() -> dict | None:
    import urllib.parse
    import urllib.request

    body = urllib.parse.urlencode({"symbol": "USDT/RUB"}).encode("utf-8")
    request = urllib.request.Request(rapira_book_url(), data=body, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=rapira_http_timeout()) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception:
        logger.warning("Rapira order book fetch failed", exc_info=True)
        return None
    return payload if isinstance(payload, dict) else None


def abcex_book_url() -> str:
    return (
        getattr(settings, "ABCEX_BOOK_URL", None)
        or "https://api.abcex.io/api/v2/exchange/public/orderbook/depth"
    ).strip()


def abcex_instrument_code() -> str:
    return (getattr(settings, "ABCEX_INSTRUMENT_CODE", None) or "USDTRUB").strip() or "USDTRUB"


def parse_abcex_red_top(payload) -> Decimal | None:
    """First ASK row of the ABCEX USDTRUB book — red top sell price on the site."""
    if not isinstance(payload, dict):
        return None
    asks = payload.get("ask") or payload.get("asks") or []
    if not isinstance(asks, list) or not asks:
        return None
    first = asks[0]
    raw = None
    if isinstance(first, dict):
        raw = first.get("price")
    elif isinstance(first, (list, tuple)) and first:
        raw = first[0]
    try:
        rate = Decimal(str(raw))
    except Exception:
        return None
    if rate <= 0:
        return None
    return rate.quantize(Decimal("0.01"))


def fetch_abcex_order_book() -> dict | None:
    import urllib.parse
    import urllib.request

    query = urllib.parse.urlencode({"instrumentCode": abcex_instrument_code()})
    url = f"{abcex_book_url()}?{query}"
    request = urllib.request.Request(url, method="GET", headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception:
        logger.warning("ABCEX order book fetch failed", exc_info=True)
        return None
    return payload if isinstance(payload, dict) else None


def fetch_abcex_usdt_rub() -> Decimal | None:
    book = fetch_abcex_order_book()
    if book is None:
        return None
    return parse_abcex_red_top(book)


def _fetch_rapira_usdt_rub_uncached() -> Decimal | None:
    """USDT/RUB red-top: Rapira book → Rapira ticker → ABCEX ask[0]."""
    import urllib.request

    book = fetch_rapira_order_book()
    if book is not None:
        rate = parse_rapira_red_top(book)
        if rate is not None:
            return rate
    url = rapira_rates_url()
    try:
        with urllib.request.urlopen(url, timeout=rapira_http_timeout()) as response:
            payload = json.loads(response.read().decode("utf-8"))
        rate = parse_rapira_usdt_rub(payload)
        if rate is not None:
            return rate
    except Exception:
        logger.warning("Rapira USDT/RUB ticker fetch failed", exc_info=True)
    abcex = fetch_abcex_usdt_rub()
    if abcex is not None:
        logger.info("USDT/RUB from ABCEX red top %s: %s", abcex_book_url(), abcex)
        return abcex
    return None


def fetch_rapira_usdt_rub() -> Decimal | None:
    """Same red-top for every RUB method in one cron pass.

    Rapira is asked once. If it is down, ABCEX is asked once and that rate is
    reused, so a hung Rapira cannot spend the gunicorn timeout before ABCEX.
    """
    now = time.monotonic()
    if _USDT_RUB_CACHE["filled"] and now - float(_USDT_RUB_CACHE["at"]) < _USDT_RUB_CACHE_TTL:
        cached = _USDT_RUB_CACHE["rate"]
        return cached if isinstance(cached, Decimal) else None
    rate = _fetch_rapira_usdt_rub_uncached()
    _USDT_RUB_CACHE["at"] = now
    _USDT_RUB_CACHE["rate"] = rate
    _USDT_RUB_CACHE["filled"] = True
    return rate


def parse_rapira_usdt_rub(payload) -> Decimal | None:
    rows = payload
    if isinstance(payload, dict):
        rows = payload.get("data") or payload.get("result") or payload.get("rates") or []
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list):
        return None
    for row in rows:
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("symbol") or row.get("pair") or row.get("name") or "").upper().replace("-", "/")
        if symbol not in {"USDT/RUB", "USDTRUB"} and "USDT" not in symbol:
            continue
        if "RUB" not in symbol and symbol not in {"USDT/RUB", "USDTRUB"}:
            continue
        for key in ("askPrice", "ask", "sell", "close", "price", "rate"):
            raw = row.get(key)
            if raw in (None, ""):
                continue
            try:
                rate = Decimal(str(raw))
            except Exception:
                continue
            if rate > 0:
                return rate.quantize(Decimal("0.001"))
    return None
