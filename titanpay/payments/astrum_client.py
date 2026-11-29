"""HTTP client for Astrum PSP (KZT pay-out via Fernet-encrypted applications).

Docs: https://astrum.ac/api/redoc
Auth: Authorization: <API key>
Create payout: POST /source/v2/applications/new with Fernet(private_key).encrypt(json)
"""
from __future__ import annotations

import json
import logging
from decimal import Decimal
from typing import Any

import requests
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

logger = logging.getLogger(__name__)

_PAYOUT_SUCCESS = frozenset({"paid", "corrected", "success"})
_PAYOUT_FAIL = frozenset({"cancelled", "chargeback", "decline"})
_PAYIN_SUCCESS = frozenset({"auto_success", "hand_success", "corrected"})
_PAYIN_FAIL = frozenset({"auto_decline", "chargeback"})


class AstrumProfile:
    """Один кабинет Asterisk: трансгран (любой мерчант) или локал (список мерчантов)."""

    def __init__(
        self,
        *,
        name: str,
        username: str,
        api_base: str,
        api_key: str,
        private_key: str,
        method_type_id: int | None,
        method_name_id: int | None,
        currency: str,
        express: bool,
        merchants: frozenset[str],
    ) -> None:
        self.name = name
        self.username = username
        self.api_base = api_base
        self.api_key = api_key
        self.private_key = private_key
        self.method_type_id = method_type_id
        self.method_name_id = method_name_id
        self.currency = currency
        self.express = express
        self.merchants = merchants


def _parse_int(raw) -> int | None:
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _csv_set(raw) -> frozenset[str]:
    return frozenset(p.strip().lower() for p in str(raw or "").split(",") if p.strip())


def astrum_trader_username() -> str:
    return getattr(settings, "ASTRUM_TRADER_USERNAME", "astrum_kzt") or "astrum_kzt"


def astrum_local_trader_username() -> str:
    return getattr(settings, "ASTRUM_LOCAL_TRADER_USERNAME", "astrum_local_kzt") or "astrum_local_kzt"


def astrum_local_merchant_usernames() -> frozenset[str]:
    return _csv_set(getattr(settings, "ASTRUM_LOCAL_MERCHANTS", "pandapay_local_kzt,pandapay_kz_local"))


def astrum_profiles() -> list[AstrumProfile]:
    primary = AstrumProfile(
        name="astrum",
        username=(astrum_trader_username() or "").strip(),
        api_base=(getattr(settings, "ASTRUM_API_BASE", None) or "https://astrum.ac/api").strip().rstrip("/"),
        api_key=(getattr(settings, "ASTRUM_API_KEY", None) or "").strip(),
        private_key=(getattr(settings, "ASTRUM_PRIVATE_KEY", None) or "").strip(),
        method_type_id=_parse_int(getattr(settings, "ASTRUM_METHOD_TYPE_ID", None)),
        method_name_id=_parse_int(getattr(settings, "ASTRUM_METHOD_NAME_ID", None)),
        currency=(getattr(settings, "ASTRUM_CURRENCY", None) or "KZT").strip().upper() or "KZT",
        express=bool(getattr(settings, "ASTRUM_EXPRESS", False)),
        merchants=frozenset(),
    )
    local_name = (astrum_local_trader_username() or "").strip()
    profiles = [primary]
    if local_name and local_name != primary.username:
        profiles.append(
            AstrumProfile(
                name="astrum_local",
                username=local_name,
                api_base=(getattr(settings, "ASTRUM_LOCAL_API_BASE", None) or primary.api_base).strip().rstrip("/"),
                api_key=(getattr(settings, "ASTRUM_LOCAL_API_KEY", None) or "").strip(),
                private_key=(getattr(settings, "ASTRUM_LOCAL_PRIVATE_KEY", None) or "").strip(),
                method_type_id=_parse_int(getattr(settings, "ASTRUM_LOCAL_METHOD_TYPE_ID", None)),
                method_name_id=_parse_int(getattr(settings, "ASTRUM_LOCAL_METHOD_NAME_ID", None)),
                currency=(getattr(settings, "ASTRUM_LOCAL_CURRENCY", None) or "KZT").strip().upper() or "KZT",
                express=bool(getattr(settings, "ASTRUM_LOCAL_EXPRESS", False)),
                merchants=astrum_local_merchant_usernames(),
            )
        )
    return profiles


def _primary_profile() -> AstrumProfile:
    return astrum_profiles()[0]


def profile_for_username(username: str | None) -> AstrumProfile | None:
    uname = (username or "").strip()
    if not uname:
        return None
    for profile in astrum_profiles():
        if profile.username == uname:
            return profile
    return None


def profile_for_trader(trader) -> AstrumProfile | None:
    if trader is None or not getattr(trader, "user", None):
        return None
    return profile_for_username(getattr(trader.user, "username", None))


def is_astrum_trader(trader) -> bool:
    return profile_for_trader(trader) is not None


def _merchant_username(merchant) -> str:
    if merchant is None:
        return ""
    if isinstance(merchant, str):
        return merchant.strip().lower()
    user = getattr(merchant, "user", None)
    return (getattr(user, "username", None) or "").strip().lower()


def astrum_trader_allowed_for_merchant(trader, merchant, payment_system=None) -> bool:
    """Локальный кабинет: свои мерчанты и явно разрешённые local KZT методы."""
    profile = profile_for_trader(trader)
    if profile is None or not profile.merchants:
        return True
    from payments.payin_remap import local_kzt_cascade_for

    if local_kzt_cascade_for(merchant, payment_system) is not None:
        return True
    key = _merchant_username(merchant)
    if not key:
        return False
    return key in profile.merchants


def astrum_payment_system_name() -> str:
    return getattr(settings, "ASTRUM_C2C_NAME", "C2CKZT")


def astrum_payout_callback_url() -> str:
    explicit = (getattr(settings, "ASTRUM_CALLBACK_URL", None) or "").strip().rstrip("/")
    if explicit:
        return f"{explicit}/"
    base = (getattr(settings, "PUBLIC_API_URL", "") or "").rstrip("/")
    return f"{base}/api/v1/webhooks/psp/astrum/payout/"


def astrum_callback_url() -> str:
    """Alias for payout callback (backward compatible)."""
    return astrum_payout_callback_url()


def astrum_payin_callback_url() -> str:
    explicit = (getattr(settings, "ASTRUM_PAYIN_CALLBACK_URL", None) or "").strip().rstrip("/")
    if explicit:
        return f"{explicit}/"
    base = (getattr(settings, "PUBLIC_API_URL", "") or "").rstrip("/")
    return f"{base}/api/v1/webhooks/psp/astrum/payin/"


def astrum_local_phone_method_type_id() -> int | None:
    return _parse_int(getattr(settings, "ASTRUM_LOCAL_PHONE_METHOD_TYPE_ID", None))


def astrum_local_phone_method_name_id() -> int | None:
    return _parse_int(getattr(settings, "ASTRUM_LOCAL_PHONE_METHOD_NAME_ID", None))


def _astrum_payin_method_ids(payment_system, profile: AstrumProfile) -> tuple[int | None, int | None]:
    ps_name = (getattr(payment_system, "name", None) or "").strip().upper()
    phone_name = (getattr(settings, "PHONE_KZT_PS_NAME", None) or "PHONEKZT").strip().upper()
    if profile.username == astrum_local_trader_username() and ps_name == phone_name:
        mt = astrum_local_phone_method_type_id()
        mn = astrum_local_phone_method_name_id()
        return (mt if mt is not None else profile.method_type_id, mn if mn is not None else profile.method_name_id)
    return profile.method_type_id, profile.method_name_id


def _api_base() -> str:
    return (getattr(settings, "ASTRUM_API_BASE", None) or "https://astrum.ac/api").strip().rstrip("/")


def _api_key() -> str:
    return (getattr(settings, "ASTRUM_API_KEY", None) or "").strip()


def _private_key() -> str:
    return (getattr(settings, "ASTRUM_PRIVATE_KEY", None) or "").strip()


def _method_type_id() -> int | None:
    raw = getattr(settings, "ASTRUM_METHOD_TYPE_ID", None)
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _method_name_id() -> int | None:
    raw = getattr(settings, "ASTRUM_METHOD_NAME_ID", None)
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _currency() -> str:
    return (getattr(settings, "ASTRUM_CURRENCY", None) or "KZT").strip().upper() or "KZT"


def _express_default() -> bool:
    return bool(getattr(settings, "ASTRUM_EXPRESS", False))


def _fernet(profile: AstrumProfile | None = None) -> Fernet | None:
    key = (profile.private_key if profile is not None else _private_key())
    if not key:
        return None
    try:
        return Fernet(key.encode("utf-8") if isinstance(key, str) else key)
    except (ValueError, TypeError, InvalidToken) as exc:
        logger.error("Astrum Fernet key invalid (%s): %s", getattr(profile, "name", "astrum"), exc)
        return None


def encrypt_application(payload: dict[str, Any], profile: AstrumProfile | None = None) -> str | None:
    """Fernet-encrypt payout/payin create payload → token string for encrypted_application."""
    f = _fernet(profile)
    if f is None:
        return None
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return f.encrypt(body.encode("utf-8")).decode("utf-8")


def _headers(profile: AstrumProfile | None = None) -> dict[str, str]:
    key = profile.api_key if profile is not None else _api_key()
    return {
        "accept": "application/json",
        "content-type": "application/json;charset=utf-8",
        "Authorization": key,
    }


def _default_http_timeout() -> float:
    """General Astrum HTTP timeout (balance/info/cancel)."""
    raw = getattr(settings, "ASTRUM_HTTP_TIMEOUT", 15)
    try:
        return max(1.0, float(raw))
    except (TypeError, ValueError):
        return 15.0


def _payin_create_timeout() -> float:
    """Merchant H2H waits on this call — keep short so we can fall back to traders.

    Aggrepay curl error 28 after 2001ms happens when their client timeout is ~2s and
    Astrum (or cascade) is slower. Fail Astrum fast, then try live traders.
    """
    raw = getattr(settings, "ASTRUM_PAYIN_CREATE_TIMEOUT", 5)
    try:
        return max(1.0, float(raw))
    except (TypeError, ValueError):
        return 5.0


def _request(
    method: str,
    path: str,
    *,
    json_payload: dict | None = None,
    params: dict | None = None,
    timeout: float | None = None,
    profile: AstrumProfile | None = None,
) -> tuple[bool, dict[str, Any] | str]:
    profile = profile or _primary_profile()
    if not profile.api_key:
        return False, f"{profile.name} API key is empty"
    base = profile.api_base
    if not base:
        return False, f"{profile.name} API base is empty"
    url = f"{base}/{path.lstrip('/')}"
    if timeout is None:
        timeout = _default_http_timeout()
    try:
        r = requests.request(
            method,
            url,
            json=json_payload,
            params=params,
            headers=_headers(profile),
            timeout=timeout,
        )
    except requests.RequestException as exc:
        logger.exception("Astrum %s %s failed: %s", method, path, exc)
        return False, str(exc)

    try:
        resp_body = r.json() if r.content else {}
    except ValueError:
        resp_body = {"raw": r.text[:2000]}

    if not isinstance(resp_body, dict):
        return False, {"error": str(resp_body), "http_status": r.status_code}

    if not r.ok:
        return False, resp_body if resp_body else {"error": f"http_{r.status_code}"}

    # Astrum: success=True is the business OK signal
    if resp_body.get("success") is False:
        return False, resp_body
    return True, resp_body


def astrum_get_methods() -> tuple[bool, dict[str, Any] | str]:
    return _request("GET", "/source/methods")


def astrum_get_info() -> tuple[bool, dict[str, Any] | str]:
    return _request("GET", "/source/info/api")


def astrum_get_balance() -> tuple[bool, dict[str, Any] | str]:
    return _request("GET", "/source/balance/api/currency")


def astrum_get_payout_info(foreign_id: str) -> tuple[bool, dict[str, Any] | str]:
    return _request("GET", "/source/v2/applications/info", params={"foreignId": foreign_id})


def astrum_create_payout(
    *,
    foreign_id: str,
    amount: Decimal | float | str,
    requisite: str,
    client_initials: str,
    method_type_id: int | None = None,
    method_name_id: int | None = None,
    express: bool | None = None,
    currency: str | None = None,
) -> tuple[bool, dict[str, Any] | str]:
    """POST /source/v2/applications/new (camelCase, new connections)."""
    mt = method_type_id if method_type_id is not None else _method_type_id()
    if mt is None:
        return False, "ASTRUM_METHOD_TYPE_ID is empty — run: python manage.py astrum_probe --methods"
    mn = method_name_id if method_name_id is not None else _method_name_id()
    payload: dict[str, Any] = {
        "foreignId": str(foreign_id),
        "amount": float(amount),
        "requisite": str(requisite).strip(),
        "methodTypeId": int(mt),
        "methodNameId": int(mn) if mn is not None else None,
        "clientInitials": (client_initials or "").strip() or "Client",
        "express": bool(_express_default() if express is None else express),
        "currency": (currency or _currency()).strip().upper() or None,
    }
    token = encrypt_application(payload)
    if not token:
        return False, "ASTRUM_PRIVATE_KEY is empty or invalid for Fernet"
    return _request("POST", "/source/v2/applications/new", json_payload={"encrypted_application": token})


def astrum_create_payin(
    *,
    foreign_id: str,
    amount: Decimal | float | str,
    method_type_id: int | None = None,
    method_name_id: int | None = None,
    client_id: str | None = None,
    initials: str | None = None,
    currency: str | None = None,
    profile: AstrumProfile | None = None,
) -> tuple[bool, dict[str, Any] | str]:
    """POST /source/deal — create KZT pay-in and get card/phone requisite."""
    profile = profile or _primary_profile()
    mt = method_type_id if method_type_id is not None else profile.method_type_id
    if mt is None:
        return False, f"{profile.name} METHOD_TYPE_ID is empty — run: python manage.py astrum_probe --methods"
    mn = method_name_id if method_name_id is not None else profile.method_name_id
    payload: dict[str, Any] = {
        "foreignId": str(foreign_id),
        "amount": float(amount),
        "methodTypeId": int(mt),
        "methodNameId": int(mn) if mn is not None else None,
        "clientId": (client_id or "").strip() or None,
        "initials": (initials or "").strip() or None,
        "currency": (currency or profile.currency).strip().upper() or None,
    }
    token = encrypt_application(payload, profile)
    if not token:
        return False, f"{profile.name} PRIVATE_KEY is empty or invalid for Fernet"
    return _request(
        "POST",
        "/source/deal",
        json_payload={"encrypted_application": token},
        timeout=_payin_create_timeout(),
        profile=profile,
    )


def astrum_cancel_payin(foreign_id: str) -> tuple[bool, dict[str, Any] | str]:
    """PUT /source/deal/cancel."""
    return _request("PUT", "/source/deal/cancel", json_payload={"foreignId": str(foreign_id)})


def astrum_get_payin_info(foreign_id: str) -> tuple[bool, dict[str, Any] | str]:
    """GET /source/deal/info?foreignId=…"""
    return _request("GET", "/source/deal/info", params={"foreignId": str(foreign_id)})


def _deal_result(create_body: dict | None) -> dict:
    if not isinstance(create_body, dict):
        return {}
    result = create_body.get("result")
    return result if isinstance(result, dict) else {}


def astrum_map_requisite(create_body: dict | None) -> dict:
    """Map Astrum POST /source/deal response → merchant payment_details fields."""
    result = _deal_result(create_body)
    raw = (result.get("requisite") or "").strip() if result else ""
    if not raw and isinstance(create_body, dict):
        raw = str(create_body.get("requisite") or "").strip()
    if not raw:
        return {}

    first = (result.get("firstName") or result.get("first_name") or "").strip()
    mid = (result.get("middleName") or result.get("middle_name") or "").strip()
    last = (result.get("lastName") or result.get("last_name") or "").strip()
    owner = " ".join(p for p in (first, mid, last) if p).strip()
    bank = (result.get("methodName") or result.get("method_name") or "").strip()

    digits = "".join(c for c in raw if c.isdigit())
    if len(digits) >= 16:
        out = {"card_number": digits[:16]}
    elif raw.startswith("+") or (digits and len(digits) <= 12):
        out = {"phone": raw if raw.startswith("+") else f"+{digits}"}
    else:
        out = {"card_number": raw}

    if owner:
        out["owner"] = owner
    if bank:
        out["bank"] = bank
    return out


def astrum_requisite_for_payin(pay_in: Any) -> dict | None:
    from payments.models import AstrumPayInSession
    from payments.psp_payin import requisite_payload_has_fields

    s = AstrumPayInSession.objects.filter(pay_in_id=pay_in.pk).first()
    if s is None:
        return None
    req = astrum_map_requisite(s.create_response or {})
    return req if requisite_payload_has_fields(req) else None


def enrich_payin_payment_details(representation: dict, pay_in: Any) -> dict:
    req = astrum_requisite_for_payin(pay_in)
    if req:
        representation["payment_details"] = req
    return representation


def astrum_cancel_if_linked(pay_in: Any) -> None:
    from payments.models import AstrumPayInSession

    try:
        s = AstrumPayInSession.objects.get(pay_in=pay_in)
    except AstrumPayInSession.DoesNotExist:
        return
    ext = s.external_id or str(pay_in.id)
    ok, data = astrum_cancel_payin(ext)
    if not ok:
        logger.warning("Astrum cancel failed PayIn=%s detail=%s", pay_in.id, data)


def _client_id_for_payin(pay_in: Any) -> str | None:
    if getattr(pay_in, "client_id", None) and getattr(pay_in, "client", None):
        return str(pay_in.client.client_id)
    return None


def _initials_for_payin(pay_in: Any) -> str | None:
    if getattr(pay_in, "client_id", None) and getattr(pay_in, "client", None):
        name = (getattr(pay_in.client, "name", None) or "").strip()
        if name:
            return name
    return None


def try_attach_astrum_session(pay_in: Any) -> bool | None:
    """Astrum POST /source/deal for virtual astrum_kzt group."""
    from payments.models import AstrumPayInSession
    from payments.psp_payin import payin_routed_group_matches_ps

    if pay_in.order is None or pay_in.order.payment_details is None:
        return None
    trader = pay_in.order.payment_details.group.trader
    profile = profile_for_trader(trader)
    if profile is None:
        return None
    if not payin_routed_group_matches_ps(pay_in):
        return False

    external_id = str(pay_in.id)
    currency_sym = (pay_in.currency.symbol or "KZT").strip().upper() if pay_in.currency else "KZT"

    session, _ = AstrumPayInSession.objects.get_or_create(
        pay_in=pay_in,
        defaults={"external_id": external_id, "create_response": {}, "last_webhook_payload": {}},
    )
    session.external_id = external_id
    session.save(update_fields=["external_id", "updated_at"])
    method_type_id, method_name_id = _astrum_payin_method_ids(pay_in.payment_system, profile)

    ok, data = astrum_create_payin(
        foreign_id=external_id,
        amount=pay_in.amount,
        method_type_id=method_type_id,
        method_name_id=method_name_id,
        client_id=_client_id_for_payin(pay_in),
        initials=_initials_for_payin(pay_in),
        currency=currency_sym,
        profile=profile,
    )
    if not ok:
        session.create_response = data if isinstance(data, dict) else {"error": str(data)}
        session.save(update_fields=["create_response", "updated_at"])
        logger.error("Astrum create pay-in failed PayIn=%s: %s", pay_in.id, data)
        return False

    session.create_response = data if isinstance(data, dict) else {"payload": data}
    result = _deal_result(session.create_response)
    session.provider_deal_id = str(result.get("innerId") or result.get("inner_id") or "")
    session.save(update_fields=["create_response", "provider_deal_id", "updated_at"])

    req = astrum_map_requisite(session.create_response)
    if not req:
        session.create_response = {
            "error": "no_payment_detail_in_response",
            "upstream": session.create_response,
        }
        session.provider_deal_id = ""
        session.save(update_fields=["create_response", "provider_deal_id", "updated_at"])
        astrum_cancel_payin(external_id)
        logger.error("Astrum: no requisite PayIn=%s", pay_in.id)
        return False
    return True


def _norm_status(raw: str | None) -> str:
    return (raw or "").strip().lower()


def _webhook_payload(body: dict) -> dict:
    if not isinstance(body, dict):
        return {}
    if isinstance(body.get("result"), dict) and "status" not in body:
        return body["result"]
    return body


def astrum_payout_webhook_outcome(body: dict) -> str | None:
    """success | fail | None (ignore intermediate)."""
    status = _norm_status(_webhook_payload(body).get("status"))
    if status in _PAYOUT_SUCCESS:
        return "success"
    if status in _PAYOUT_FAIL:
        return "fail"
    return None


def astrum_payin_webhook_outcome(body: dict) -> str | None:
    """success | fail | None (ignore intermediate)."""
    status = _norm_status(_webhook_payload(body).get("status"))
    if status in _PAYIN_SUCCESS:
        return "success"
    if status in _PAYIN_FAIL:
        return "fail"
    return None


def astrum_webhook_foreign_id(body: dict) -> str | None:
    if not isinstance(body, dict):
        return None
    for key in ("foreign_id", "foreignId"):
        val = body.get(key)
        if val:
            return str(val)
    result = body.get("result")
    if isinstance(result, dict):
        for key in ("foreign_id", "foreignId"):
            val = result.get(key)
            if val:
                return str(val)
    return None


def astrum_webhook_inner_id(body: dict) -> str | None:
    if not isinstance(body, dict):
        return None
    for key in ("inner_id", "innerId"):
        val = body.get(key)
        if val:
            return str(val)
    result = body.get("result")
    if isinstance(result, dict):
        for key in ("inner_id", "innerId"):
            val = result.get(key)
            if val:
                return str(val)
    return None


def _requisite_from_payout(pay_out: Any) -> str | None:
    details = pay_out.details if isinstance(pay_out.details, dict) else {}
    for key in ("card_number", "requisite", "iban", "phone", "account_number", "deposit_number"):
        raw = details.get(key)
        if raw is None:
            continue
        value = str(raw).strip().replace(" ", "")
        if value:
            return value
    return None


def _client_initials_from_payout(pay_out: Any) -> str:
    details = pay_out.details if isinstance(pay_out.details, dict) else {}
    for key in ("clientInitials", "client_initials", "owner", "name", "fio"):
        raw = (details.get(key) or "").strip()
        if raw:
            return raw
    first = (details.get("firstName") or details.get("first_name") or "").strip()
    last = (details.get("lastName") or details.get("last_name") or "").strip()
    mid = (details.get("middleName") or details.get("middle_name") or "").strip()
    joined = " ".join(p for p in (first, mid, last) if p).strip()
    if joined:
        return joined
    if pay_out.client_id and getattr(pay_out, "client", None):
        name = (getattr(pay_out.client, "name", None) or "").strip()
        if name:
            return name
    return "Client"


def try_create_astrum_payout(pay_out: Any, *, client_ip: str | None = None) -> bool | None:
    """Create Astrum withdrawal after OutOrder for astrum_kzt trader.

    Returns:
      None — not our trader / skip
      True — provider accepted
      False — create failed (caller should decline OutOrder)
    """
    del client_ip  # Astrum create payload has no client IP field
    from payments.models import AstrumPayOutSession

    order = getattr(pay_out, "order", None)
    if order is None or order.payment_details is None:
        return None
    trader = order.payment_details.group.trader
    if not is_astrum_trader(trader):
        return None

    requisite = _requisite_from_payout(pay_out)
    if not requisite:
        logger.error("Astrum payout: missing requisite PayOut=%s", pay_out.id)
        return False

    external_id = str(pay_out.id)
    session, _ = AstrumPayOutSession.objects.get_or_create(
        pay_out=pay_out,
        defaults={"external_id": external_id, "create_response": {}, "last_webhook_payload": {}},
    )
    session.external_id = external_id
    session.save(update_fields=["external_id", "updated_at"])

    ok, data = astrum_create_payout(
        foreign_id=external_id,
        amount=pay_out.amount,
        requisite=requisite,
        client_initials=_client_initials_from_payout(pay_out),
    )
    if not ok:
        session.create_response = data if isinstance(data, dict) else {"error": str(data)}
        session.save(update_fields=["create_response", "updated_at"])
        logger.error("Astrum create payout failed PayOut=%s: %s", pay_out.id, data)
        return False

    session.create_response = data if isinstance(data, dict) else {"payload": data}
    result = session.create_response.get("result") if isinstance(session.create_response, dict) else None
    inner_id = ""
    if isinstance(result, dict):
        inner_id = str(result.get("innerId") or result.get("inner_id") or "")
    session.provider_application_id = inner_id
    session.save(update_fields=["create_response", "provider_application_id", "updated_at"])
    return True
