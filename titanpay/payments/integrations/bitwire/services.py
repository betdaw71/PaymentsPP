from __future__ import annotations

import ipaddress
import logging
from datetime import timezone as dt_timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

import requests
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from basics.models import Currency, PaymentSystem
from merchant.models import MerchantSolution
from payments.integrations.bitwire.models import BitwireIntegrationConfig, BitwireOrderSession
from payments.models import PayIn, PayInStatus, PayOut, PayOutStatus
from payments.serializers import merchant_payin_payment_details
from payments.utils2 import assert_payin_amount_within_solution, check_pending, get_client_object
from trade.models import InOrder, OutOrder, OutOrderStatus

logger = logging.getLogger(__name__)

PHONE_OPS = {"SBP", "MOBILE"}
CARD_OPS = {"TO_CARD", "BT_CHECK"}
SUPPORTED_OPS = PHONE_OPS | CARD_OPS

ISSUER_ALIASES = {
    "sber": "sberbank",
    "sberbank": "sberbank",
    "сбербанк": "sberbank",
    "sber bank": "sberbank",
    "tinkoff": "tinkoff",
    "tbank": "tinkoff",
    "t-bank": "tinkoff",
    "тинькофф": "tinkoff",
    "т-банк": "tinkoff",
}


class BitwireServiceError(Exception):
    def __init__(self, message: str, *, code: int = 400):
        super().__init__(message)
        self.code = code


def _money(value) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise BitwireServiceError("amount must be a decimal") from exc
    if amount <= 0:
        raise BitwireServiceError("amount must be greater than zero")
    return amount.quantize(Decimal("0.01"))


def _iso(dt) -> str:
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, dt_timezone.utc)
    return dt.astimezone(dt_timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _issuer_code(bank: str | None, fallback: str) -> str:
    raw = (bank or "").strip()
    if not raw:
        return (fallback or "bank").strip().lower() or "bank"
    return ISSUER_ALIASES.get(raw.lower(), raw)


def _callback_for_payin(url: str) -> str:
    text = (url or "").strip()
    if len(text) <= 200:
        return text
    return "https://bitwire.invalid/callback"


def _resolve_method(config: BitwireIntegrationConfig, *, currency: str, operation: str, is_sbp: bool) -> tuple[Currency, PaymentSystem]:
    symbol = (currency or "").strip().upper()
    if not symbol:
        raise BitwireServiceError("currency is required")
    currency_obj = Currency.objects.filter(symbol__iexact=symbol).first()
    if currency_obj is None:
        raise BitwireServiceError(f"Currency {symbol} is not supported")
    op = (operation or "").strip().upper()
    if op not in SUPPORTED_OPS:
        raise BitwireServiceError(f"operationType {op or '—'} is not supported")
    phone = op in PHONE_OPS or bool(is_sbp)
    if symbol == "RUB":
        ps_name = "SBP" if phone else "C2C"
    elif symbol == "KZT":
        ps_name = "PHONEKZT" if phone else "C2C"
    elif symbol == "KGS":
        ps_name = "PHONEKGS" if phone else "C2CKGS"
    else:
        raise BitwireServiceError(f"Currency {symbol} is not supported")
    payment_system = PaymentSystem.objects.filter(name=ps_name, currency=currency_obj).first()
    if payment_system is None:
        raise BitwireServiceError(f"Payment system {ps_name} is not available for {symbol}")
    enabled = config.merchant.payment_systems.filter(id=payment_system.id).exists()
    if not enabled:
        raise BitwireServiceError(f"Payment system {ps_name} is not enabled for this shop")
    return currency_obj, payment_system


def _solution(merchant, payment_system, *, ftd: bool) -> MerchantSolution:
    solution = MerchantSolution.objects.filter(
        merchant=merchant,
        payment_system=payment_system,
        ftd=ftd,
        status=1,
    ).first()
    if solution is None and ftd:
        solution = MerchantSolution.objects.filter(
            merchant=merchant,
            payment_system=payment_system,
            ftd=False,
            status=1,
        ).first()
    if solution is None:
        raise BitwireServiceError("This payment method is not active")
    return solution


def _client(payload: dict, merchant):
    client_id = str(payload.get("userId") or payload.get("internalId") or "").strip()
    if not client_id:
        raise BitwireServiceError("internalId is required")
    client, ok = get_client_object({"client_id": client_id[:255]}, merchant)
    if not ok:
        raise BitwireServiceError("Client is blacklisted")
    return client


def _assert_new_order(config: BitwireIntegrationConfig, internal_id: str) -> None:
    if BitwireOrderSession.objects.filter(config=config, internal_id=internal_id).exists():
        raise BitwireServiceError("Order with this internalId already exists", code=409)
    merchant = config.merchant
    if PayIn.objects.filter(merchant=merchant, merchant_order_id=internal_id).exists():
        raise BitwireServiceError("Order with this internalId already exists", code=409)
    if PayOut.objects.filter(merchant=merchant, merchant_order_id=internal_id).exists():
        raise BitwireServiceError("Order with this internalId already exists", code=409)


def create_deposit(config: BitwireIntegrationConfig, payload: dict) -> dict:
    internal_id = str(payload.get("internalId") or "").strip()
    callback_url = str(payload.get("callbackUrl") or "").strip()
    if not internal_id:
        raise BitwireServiceError("internalId is required")
    if not callback_url:
        raise BitwireServiceError("callbackUrl is required")
    amount = _money(payload.get("amount"))
    operation = str(payload.get("operationType") or "").strip().upper()
    is_sbp = bool(payload.get("isSbp"))
    _assert_new_order(config, internal_id)
    currency, payment_system = _resolve_method(
        config,
        currency=str(payload.get("currency") or ""),
        operation=operation,
        is_sbp=is_sbp,
    )
    payments_count = payload.get("userPaymentsCount")
    ftd = payments_count == 0
    solution = _solution(config.merchant, payment_system, ftd=ftd)
    try:
        assert_payin_amount_within_solution(solution, amount)
    except ValidationError as exc:
        detail = exc.detail
        message = detail.get("error") if isinstance(detail, dict) else str(detail)
        raise BitwireServiceError(str(message)) from exc
    client = _client(payload, config.merchant)
    if check_pending(client, _in=True):
        raise BitwireServiceError("Client has a pending pay-in", code=409)

    with transaction.atomic():
        try:
            in_order = InOrder.create(
                amount=amount,
                solution=solution,
                client_deposit_count=client.order_count,
                merchant_order_id=internal_id,
            )
        except ValidationError as exc:
            raise BitwireServiceError(str(exc.detail)) from exc
        pay_in = PayIn.objects.create(
            amount=amount,
            currency=currency,
            payment_system=payment_system,
            merchant_order_id=internal_id,
            callback_url=_callback_for_payin(callback_url),
            merchant=config.merchant,
            order=in_order,
            status=PayInStatus.objects.get(name="New"),
            client=client,
        )
        BitwireOrderSession.objects.create(
            config=config,
            pay_in=pay_in,
            internal_id=internal_id,
            operation_type=operation or ("SBP" if is_sbp else "TO_CARD"),
            callback_url=callback_url,
        )

    from payments.psp_payin import decline_payin, ensure_psp_payin_requisites_or_decline, try_attach_psp_sessions

    in_order.refresh_from_db()
    if in_order.status.name == "Cannot process":
        decline_payin(pay_in, send_callback=False)
        raise BitwireServiceError("Could not allocate payment requisites")
    try_attach_psp_sessions(pay_in)
    ensure_psp_payin_requisites_or_decline(pay_in)
    pay_in.refresh_from_db()
    if pay_in.status.name in {"Declined", "Failed"} or pay_in.order is None:
        raise BitwireServiceError("Could not allocate payment requisites")
    return deposit_response(pay_in)


def deposit_response(pay_in: PayIn) -> dict:
    details = merchant_payin_payment_details(pay_in) or {}
    session = pay_in.bitwire_session
    operation = (session.operation_type or "").upper()
    phone = (details.get("phone") or "").strip()
    card = str(details.get("card_number") or "").strip()
    qr = str(details.get("qr_payload") or details.get("qr_image_url") or "").strip()
    bank = (details.get("bank") or "").strip()
    if not bank:
        detail = getattr(getattr(pay_in, "order", None), "payment_details", None)
        group = getattr(detail, "group", None)
        bank = (
            (getattr(detail, "bank_name", None) or "").strip()
            or (getattr(group, "bank_name", None) or "").strip()
        )
    if operation in PHONE_OPS and not phone:
        raise BitwireServiceError("Allocated requisite has no phone number")
    if operation in CARD_OPS and not card:
        raise BitwireServiceError("Allocated requisite has no card number")
    order = pay_in.order
    usd = Decimal(order.usd_amount or 0)
    if usd <= 0:
        raise BitwireServiceError("Settlement amount is missing")
    rate = (Decimal(pay_in.amount) / usd).quantize(Decimal("0.0001"))
    expires = pay_in.created_at + pay_in.payment_system.expired_time_in
    body = {
        "orderId": str(pay_in.id),
        "issuer": _issuer_code(bank, pay_in.payment_system.name),
        "amount": float(pay_in.amount),
        "amountByCurrency": float(usd),
        "currencyRate": float(rate),
        "timeExpires": _iso(expires),
        "holderName": details.get("owner") or None,
        "cardNumber": card or None,
        "phoneNumber": phone or None,
        "qrCodeLink": qr or None,
        "deeplink": None,
    }
    return body


def _payout_details(payment_system: PaymentSystem, payload: dict) -> dict:
    required = payment_system.required_fields if isinstance(payment_system.required_fields, dict) else {}
    card = str(payload.get("cardNumber") or "").replace(" ", "")
    phone = str(payload.get("phoneNumber") or "").strip()
    issuer = str(payload.get("issuer") or "").strip()
    holder = str(payload.get("holderName") or "").strip() or "Recipient"
    details: dict[str, str] = {}
    if "card_number" in required:
        if not card:
            raise BitwireServiceError("cardNumber is required")
        details["card_number"] = card
    if "phone" in required:
        if not phone:
            raise BitwireServiceError("phoneNumber is required")
        details["phone"] = phone
    if "bank" in required:
        details["bank"] = issuer or "bank"
    if "bank_name" in required:
        details["bank_name"] = issuer or "bank"
    if "owner" in required:
        details["owner"] = holder
    if not details:
        if card:
            details["card_number"] = card
        elif phone:
            details["phone"] = phone
        else:
            raise BitwireServiceError("cardNumber or phoneNumber is required")
    return details


def create_payout(config: BitwireIntegrationConfig, payload: dict) -> dict:
    internal_id = str(payload.get("internalId") or "").strip()
    callback_url = str(payload.get("callbackUrl") or "").strip()
    if not internal_id:
        raise BitwireServiceError("internalId is required")
    if not callback_url:
        raise BitwireServiceError("callbackUrl is required")
    amount = _money(payload.get("amount"))
    is_sbp = bool(payload.get("isSbp")) or str(payload.get("operationType") or "").upper() == "SBP"
    operation = "SBP" if is_sbp else "TO_CARD"
    _assert_new_order(config, internal_id)
    currency, payment_system = _resolve_method(
        config,
        currency=str(payload.get("currency") or ""),
        operation=operation,
        is_sbp=is_sbp,
    )
    solution = _solution(config.merchant, payment_system, ftd=False)
    if not solution.min_limit_out <= amount <= solution.max_limit_out:
        raise BitwireServiceError("Amount out of limits")
    client = _client(payload, config.merchant)
    if check_pending(client, _in=False):
        raise BitwireServiceError("Client has a pending pay-out", code=409)
    details = _payout_details(payment_system, payload)

    with transaction.atomic():
        try:
            out_order = OutOrder.create(
                amount=amount,
                merchant_order_id=internal_id,
                details=details,
                solution=solution,
            )
        except ValidationError as exc:
            detail = exc.detail
            message = detail.get("details") if isinstance(detail, dict) else detail
            raise BitwireServiceError(str(message)) from exc
        if isinstance(out_order, ValidationError):
            raise BitwireServiceError(str(out_order.detail))
        pay_out = PayOut.objects.create(
            amount=amount,
            currency=currency,
            payment_system=payment_system,
            merchant_order_id=internal_id,
            callback_url=_callback_for_payin(callback_url),
            merchant=config.merchant,
            order=out_order,
            status=PayOutStatus.objects.get(name="New"),
            details=details,
            client=client,
        )
        BitwireOrderSession.objects.create(
            config=config,
            pay_out=pay_out,
            internal_id=internal_id,
            operation_type=operation,
            callback_url=callback_url,
        )

    out_order.refresh_from_db()
    if out_order.status.name == "Cannot process":
        pay_out.declined()
        raise BitwireServiceError("Could not process withdrawal")
    usd = Decimal(out_order.usd_amount or 0)
    if usd <= 0:
        raise BitwireServiceError("Settlement amount is missing")
    rate = (Decimal(pay_out.amount) / usd).quantize(Decimal("0.0001"))
    expires = pay_out.created_at + payment_system.expired_time_out
    return {
        "orderId": str(pay_out.id),
        "amount": float(pay_out.amount),
        "amountByCurrency": float(usd),
        "currencyRate": float(rate),
        "timeExpires": _iso(expires),
    }


def session_for_order(config: BitwireIntegrationConfig, order_id: str) -> BitwireOrderSession:
    session = (
        BitwireOrderSession.objects.select_related("pay_in", "pay_in__order", "pay_out", "pay_out__order")
        .filter(config=config)
        .filter(models_q_order(order_id))
        .first()
    )
    if session is None:
        raise BitwireServiceError("Order not found", code=404)
    return session


def models_q_order(order_id: str):
    from django.db.models import Q

    raw = (order_id or "").strip()
    return Q(pay_in_id=raw) | Q(pay_out_id=raw)


def cancel_order(config: BitwireIntegrationConfig, order_id: str) -> None:
    session = session_for_order(config, order_id)
    session.cancelled_by_provider = True
    session.save(update_fields=["cancelled_by_provider"])
    if session.pay_in_id:
        order = session.pay_in.order
        if order is None:
            raise BitwireServiceError("Order cannot be cancelled")
        try:
            with transaction.atomic():
                locked = InOrder.objects.select_for_update().get(id=order.id)
                locked.cancel_order()
        except ValidationError as exc:
            raise BitwireServiceError(str(exc.detail)) from exc
        return
    order = session.pay_out.order if session.pay_out_id else None
    if order is None or order.status.name != "New":
        raise BitwireServiceError("Order cannot be cancelled")
    with transaction.atomic():
        locked = OutOrder.objects.select_for_update().get(id=order.id)
        if locked.status.name != "New":
            raise BitwireServiceError("Order cannot be cancelled")
        status = OutOrderStatus.objects.get(name="Cancelled by support")
        locked.status = status
        locked.updated_date = timezone.now()
        locked.save(update_fields=["status", "updated_date"])
        locked.unfreeze("BitWire cancel")
        locked.decrease_current_volume()
        from trade.models import OutOrderStatusChange

        OutOrderStatusChange.create(order=locked, status=status)


def _safe_link(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise BitwireServiceError("Receipt link must be http or https")
    host = parsed.hostname.lower()
    if host in {"localhost", "127.0.0.1", "::1"}:
        raise BitwireServiceError("Receipt link host is not allowed")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
        raise BitwireServiceError("Receipt link host is not allowed")


def _download(url: str) -> tuple[bytes, str]:
    _safe_link(url)
    try:
        response = requests.get(url, timeout=15)
    except requests.RequestException as exc:
        raise BitwireServiceError("Could not download receipt") from exc
    if response.status_code >= 400 or not response.content:
        raise BitwireServiceError("Could not download receipt")
    if len(response.content) > 5 * 1024 * 1024:
        raise BitwireServiceError("Receipt is larger than 5 MB")
    name = urlparse(url).path.rsplit("/", 1)[-1] or "receipt"
    return response.content, name


def _receipt_kind(content: bytes, filename: str) -> tuple[str, str]:
    lower = (filename or "").lower()
    if content.startswith(b"%PDF") or lower.endswith(".pdf"):
        return "application/pdf", "pdf"
    if content.startswith(b"\x89PNG") or lower.endswith(".png"):
        return "image/png", "png"
    if content[:3] == b"\xff\xd8\xff" or lower.endswith((".jpg", ".jpeg")):
        return "image/jpeg", "jpeg"
    raise BitwireServiceError("Only PNG, JPEG and PDF receipts are allowed")


def attach_receipt(config: BitwireIntegrationConfig, order_id: str, files: list[tuple[bytes, str]]) -> None:
    if not files:
        raise BitwireServiceError("Receipt file is required")
    session = session_for_order(config, order_id)
    content, filename = files[0]
    if len(content) > 5 * 1024 * 1024:
        raise BitwireServiceError("Receipt is larger than 5 MB")
    content_type, ext = _receipt_kind(content, filename)
    from payments.utils import upload_receipt_storage

    if session.pay_in_id:
        pay_in = session.pay_in
        order = pay_in.order
        if order is None:
            raise BitwireServiceError("Order not found", code=404)
        uploaded = ContentFile(content, name=f"in-{str(pay_in.id)[:8]}.{ext}")
        uploaded.content_type = content_type
        file_url = upload_receipt_storage(uploaded, f"in-{str(pay_in.id)[:8]}.{ext}")
        order.pic = file_url
        order.save(update_fields=["pic"])
        status_name = order.status.name
        try:
            with transaction.atomic():
                locked = InOrder.objects.select_for_update().get(id=order.id)
                if locked.status.name == "New":
                    locked.change_to_money_sent_by_user()
                elif locked.status.name in {"Cancelled", "Expired", "Cancelled by support", "Cancelled by trader"}:
                    locked.arbitrage()
                elif locked.status.name in {"Money sent by user", "Arbitrage"}:
                    return
                else:
                    raise BitwireServiceError(f"Receipt cannot be attached in status {status_name}")
        except ValidationError as exc:
            raise BitwireServiceError(str(exc.detail)) from exc
        return
    pay_out = session.pay_out
    if pay_out is None or pay_out.order is None:
        raise BitwireServiceError("Order not found", code=404)
    uploaded = ContentFile(content, name=f"out-{str(pay_out.id)[:8]}.{ext}")
    uploaded.content_type = content_type
    file_url = upload_receipt_storage(uploaded, f"out-{str(pay_out.id)[:8]}.{ext}")
    pay_out.order.pic = file_url
    pay_out.order.save(update_fields=["pic"])


def receipts_from_request(request) -> list[tuple[bytes, str]]:
    links = request.data.get("links") if hasattr(request, "data") else None
    if isinstance(links, list) and links:
        files = []
        for link in links:
            files.append(_download(str(link)))
        return files
    uploaded = request.FILES.getlist("file") if hasattr(request, "FILES") else []
    files = []
    for item in uploaded:
        files.append((item.read(), item.name or "receipt"))
    return files
