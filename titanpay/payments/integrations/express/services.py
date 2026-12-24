"""Express exchanger contract: orders, balance, receipts, withdrawals."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError

from payments.integrations.express.models import (
    ExpressIntegrationConfig,
    ExpressMethod,
    ExpressOrder,
    ExpressReceipt,
    ExpressWithdrawal,
)

HEX_ID = re.compile(r"^[0-9a-f]{32}$")
FINAL_STATUSES = {"success", "canceled", "autocanceled", "expired", "failed"}
SBP_KINDS = {ExpressMethod.KIND_SBP, ExpressMethod.KIND_TRANSGRAN}
GEO_COUNTRY = {
    "TJS": "Tajikistan",
    "UZS": "Uzbekistan",
    "BRL": "Brazil",
    "VND": "Vietnam",
}


class ExpressError(Exception):
    def __init__(self, text: str, status: int = 400):
        super().__init__(text)
        self.text = text
        self.status = status


def dec_str(value: Decimal | None) -> str:
    if value is None:
        return "0"
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def parse_amount(raw: Any) -> Decimal:
    if isinstance(raw, bool) or raw is None:
        raise ExpressError("amount is required")
    try:
        amount = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ExpressError("amount is not a number") from exc
    if amount <= 0:
        raise ExpressError("amount must be greater than 0")
    return amount


def _whole(amount: Decimal) -> Decimal:
    if amount != amount.to_integral():
        raise ExpressError("needed_amount must be a whole amount")
    return amount.to_integral()


# net_usdt uses the rate the commission check compares against.
# RUB: ABCEX red top. KZT: Bybit Kaspi sell price for 20 000, without the XE+5% trading markup.
EXPRESS_KZT_RATE_AMOUNT = "20000"
EXPRESS_KZT_KASPI_PAYMENT_ID = "150"


def _remember_rate(method: ExpressMethod, live: Decimal) -> Decimal:
    if method.pk and method.usdt_rate != live:
        ExpressMethod.objects.filter(pk=method.pk).update(usdt_rate=live)
        method.usdt_rate = live
    return live


def fetch_express_rub_rate() -> Decimal | None:
    """USDT/RUB для net_usdt: ABCEX ask[0], если стакан пуст — Rapira."""
    try:
        from payments.grx_client import fetch_abcex_usdt_rub, fetch_rapira_usdt_rub

        live = fetch_abcex_usdt_rub()
        if live is not None and live > 0:
            return live
        live = fetch_rapira_usdt_rub()
        if live is not None and live > 0:
            return live
    except Exception:
        return None
    return None


def fetch_express_kzt_rate() -> Decimal | None:
    """USDT/KZT для net_usdt: первая цена Kaspi на Bybit, сумма 20 000."""
    import requests

    payload = {
        "userId": "",
        "tokenId": "USDT",
        "currencyId": "KZT",
        "payment": [EXPRESS_KZT_KASPI_PAYMENT_ID],
        "side": "1",
        "size": "10",
        "page": "1",
        "amount": EXPRESS_KZT_RATE_AMOUNT,
        "authMaker": False,
        "canTrade": False,
    }
    try:
        response = requests.post(
            "https://api2.bybit.com/fiat/otc/item/online",
            json=payload,
            timeout=15,
        )
        response.raise_for_status()
        data = response.json()
    except Exception:
        return None
    if not isinstance(data, dict) or data.get("ret_code") != 0:
        return None
    items = (data.get("result") or {}).get("items") or []
    for item in items:
        if not isinstance(item, dict):
            continue
        payments = {str(p) for p in (item.get("payments") or [])}
        if EXPRESS_KZT_KASPI_PAYMENT_ID not in payments:
            continue
        try:
            rate = Decimal(str(item.get("price") or "0"))
        except (InvalidOperation, ValueError, TypeError):
            continue
        if rate > 0:
            return rate.quantize(Decimal("0.01"))
    return None


def _live_usdt_rate(method: ExpressMethod) -> Decimal:
    """Курс для комиссии Express. Торговый курс PS сюда не подставляем."""
    if (method.currency or "").strip().upper() == "KZT":
        live = fetch_express_kzt_rate()
        if live is not None and live > 0:
            return _remember_rate(method, live)
        rate = method.usdt_rate or Decimal("500")
        return rate if rate > 0 else Decimal("500")
    live = fetch_express_rub_rate()
    if live is not None and live > 0:
        return _remember_rate(method, live)
    rate = method.usdt_rate or Decimal("100")
    return rate if rate > 0 else Decimal("100")


def net_usdt_for(method: ExpressMethod, paid: Decimal) -> Decimal:
    rate = _live_usdt_rate(method)
    fee = method.total_fee or Decimal("0")
    net = (paid / rate) * (Decimal("1") - fee / Decimal("100"))
    return net.quantize(Decimal("0.000001"))


def create_payload(order: ExpressOrder) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": order.external_id,
        "status": order.status,
        "payment_amount": dec_str(order.payment_amount),
        "credentials": order.credentials,
    }
    if order.method.kind in SBP_KINDS:
        body["bank_name"] = order.bank_name
        body["recipient_name"] = order.recipient_name
    if order.method.kind == ExpressMethod.KIND_TRANSGRAN:
        body["recipient_country"] = order.recipient_country
    return body


def status_payload(order: ExpressOrder) -> dict[str, Any]:
    body = create_payload(order)
    if order.status == "success":
        body["paid_amount"] = dec_str(order.paid_amount)
        body["net_usdt"] = dec_str(order.net_usdt)
    return body


def settings_payload(config: ExpressIntegrationConfig) -> list[dict[str, Any]]:
    rows = []
    for method in config.methods.filter(active=True).order_by("code"):
        rows.append({
            "payment_settings": method.code,
            "currency": method.currency,
            "min_amount": dec_str(method.min_amount),
            "max_amount": dec_str(method.max_amount),
            "total_fee": dec_str(method.total_fee),
            "receipt_required": bool(method.receipt_required),
        })
    return rows


def balance_payload(config: ExpressIntegrationConfig) -> dict[str, str]:
    amount = Decimal("0")
    balance = getattr(config.merchant, "balance", None)
    if balance is not None and balance.amount is not None:
        amount = Decimal(balance.amount)
    return {"available_balance": dec_str(amount)}


def _numeric_tail(order_id: str, length: int) -> str:
    """Test credentials must be a real phone or card. Order ids are hex, and letters fail that check."""
    digits = []
    for char in order_id:
        if char.isdigit():
            digits.append(char)
        elif char.lower() in "abcdef":
            digits.append(str(int(char.lower(), 16) % 10))
        if len(digits) >= length:
            break
    while len(digits) < length:
        digits.append("0")
    return "".join(digits[:length])


def _luhn_card(prefix: str, order_id: str, length: int = 16) -> str:
    body = prefix + _numeric_tail(order_id, length - len(prefix) - 1)
    total = 0
    for index, char in enumerate(reversed(body)):
        digit = int(char)
        if index % 2 == 0:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return body + str((10 - total % 10) % 10)


def recipient_country_for(method: ExpressMethod) -> str:
    geo = (method.cross_border_currency or "").strip().upper()
    if geo in GEO_COUNTRY:
        return GEO_COUNTRY[geo]
    if (getattr(method, "currency", "") or "").strip().upper() == "KZT" and method.kind == ExpressMethod.KIND_TRANSGRAN:
        return "Kazakhstan"
    if method.kind == ExpressMethod.KIND_TRANSGRAN:
        return "Tajikistan"
    return ""


def _synthetic(order_id: str, method: ExpressMethod) -> dict[str, str]:
    currency = (getattr(method, "currency", "") or "").strip().upper()
    ps_name = (method.payment_system_name or "").strip().upper()
    if method.kind == ExpressMethod.KIND_CARD or (currency == "KZT" and ps_name in {"C2C", "C2CKZT"}):
        prefix = "4400" if currency == "KZT" else "2200"
        details = {
            "credentials": _luhn_card(prefix, order_id),
            "bank_name": "",
            "recipient_name": "",
            "recipient_country": "",
        }
        if method.kind == ExpressMethod.KIND_TRANSGRAN:
            details["bank_name"] = "Kaspi Bank"
            details["recipient_name"] = "Test Recipient"
            details["recipient_country"] = "Kazakhstan"
        return details
    if method.kind == ExpressMethod.KIND_TRANSGRAN:
        geo = (method.cross_border_currency or "").strip().upper()
        bank = (method.payment_system_name or "Ozon").strip() or "Ozon"
        if geo == "UZS":
            return {
                "credentials": "+99890" + _numeric_tail(order_id, 7),
                "bank_name": bank,
                "recipient_name": "Test Recipient",
                "recipient_country": "Uzbekistan",
            }
        if geo == "BRL":
            return {
                "credentials": "+55119" + _numeric_tail(order_id, 8),
                "bank_name": bank,
                "recipient_name": "Test Recipient",
                "recipient_country": "Brazil",
            }
        if geo == "VND":
            return {
                "credentials": "+8490" + _numeric_tail(order_id, 7),
                "bank_name": bank,
                "recipient_name": "Test Recipient",
                "recipient_country": "Vietnam",
            }
        return {
            "credentials": "+99290" + _numeric_tail(order_id, 7),
            "bank_name": bank if bank != "Ozon" else "Dushanbe City",
            "recipient_name": "Test Recipient",
            "recipient_country": "Tajikistan",
        }
    if currency == "KZT":
        return {
            "credentials": "+7701" + _numeric_tail(order_id, 7),
            "bank_name": (method.payment_system_name or "PHONEKZT").strip() or "PHONEKZT",
            "recipient_name": "Test Recipient",
            "recipient_country": "",
        }
    return {
        "credentials": "+7999" + _numeric_tail(order_id, 7),
        "bank_name": "Test Bank",
        "recipient_name": "Test Recipient",
        "recipient_country": "",
    }


def _get_method(config: ExpressIntegrationConfig, code: str) -> ExpressMethod:
    method = config.methods.filter(code=code, active=True).first()
    if method is None:
        raise ExpressError("Unknown payment_settings")
    return method


def create_order(config: ExpressIntegrationConfig, payload: dict[str, Any]) -> ExpressOrder:
    external_id = str(payload.get("id") or "").strip().lower()
    if not HEX_ID.fullmatch(external_id):
        raise ExpressError("id must be 32 lowercase hex characters")
    existing = ExpressOrder.objects.filter(config=config, external_id=external_id).select_related("method").first()
    if existing is not None:
        return existing

    method = _get_method(config, str(payload.get("payment_settings") or "").strip())
    amount = _whole(parse_amount(payload.get("needed_amount")))
    if amount < method.min_amount or amount > method.max_amount:
        raise ExpressError("needed_amount is outside method limits")
    webhook = str(payload.get("webhook") or "").strip()
    if not webhook:
        raise ExpressError("webhook is required")

    is_test = payload.get("test") is True
    if is_test:
        details = _synthetic(external_id, method)
        try:
            return ExpressOrder.objects.create(
                config=config,
                external_id=external_id,
                method=method,
                needed_amount=amount,
                payment_amount=amount,
                status="payment_wait",
                webhook_url=webhook,
                user_uid=str(payload.get("user_uid") or "")[:64],
                user_orders=int(payload.get("user_orders") or 0),
                is_test=True,
                **details,
            )
        except IntegrityError:
            return ExpressOrder.objects.select_related("method").get(config=config, external_id=external_id)
    return _create_live(config, method, external_id, amount, webhook, payload)


def _create_live(
    config: ExpressIntegrationConfig,
    method: ExpressMethod,
    external_id: str,
    amount: Decimal,
    webhook: str,
    payload: dict[str, Any],
) -> ExpressOrder:
    from basics.models import Currency, PaymentSystem
    from merchant.models import MerchantSolution
    from payments.models import PayIn, PayInStatus
    from payments.psp_payin import ensure_psp_payin_requisites_or_decline, try_attach_psp_sessions
    from payments.utils2 import assert_payin_amount_within_solution, get_client_object
    from trade.models import InOrder

    if not method.payment_system_name:
        raise ExpressError("Could not allocate payment requisites")
    currency = Currency.objects.filter(symbol=method.currency).first()
    payment_system = PaymentSystem.objects.filter(name=method.payment_system_name, currency=currency).first()
    if currency is None or payment_system is None:
        raise ExpressError("Could not allocate payment requisites")
    solution = MerchantSolution.objects.filter(
        merchant=config.merchant,
        payment_system=payment_system,
        ftd=False,
        status=1,
    ).first()
    if solution is None:
        raise ExpressError("This payment method is not active")
    try:
        assert_payin_amount_within_solution(solution, amount)
    except ValidationError as exc:
        raise ExpressError(str(exc.detail)) from exc

    client, ok = get_client_object({"client_id": str(payload.get("user_uid") or external_id)}, config.merchant)
    if not ok:
        raise ExpressError("Client is blacklisted")

    with transaction.atomic():
        try:
            in_order = InOrder.create(
                amount=amount,
                solution=solution,
                client_deposit_count=client.order_count,
                merchant_order_id=external_id,
                cross_border_currency=(method.cross_border_currency or "").strip().upper(),
            )
        except ValidationError as exc:
            raise ExpressError("Could not allocate payment requisites") from exc
        pay_in = PayIn.objects.create(
            amount=amount,
            currency=currency,
            payment_system=payment_system,
            merchant_order_id=external_id,
            callback_url=webhook,
            merchant=config.merchant,
            order=in_order,
            status=PayInStatus.objects.get(name="In Progress"),
            client=client,
            cross_border_currency=(method.cross_border_currency or "").strip().upper(),
        )

    in_order.refresh_from_db()
    if in_order.status and in_order.status.name != "Cannot process":
        try_attach_psp_sessions(pay_in)
        ensure_psp_payin_requisites_or_decline(pay_in)
    pay_in.refresh_from_db()
    details = _credentials_from_payin(pay_in, method)
    if details is None:
        from payments.psp_payin import decline_payin

        decline_payin(pay_in, send_callback=False)
        raise ExpressError("Could not allocate payment requisites")
    credentials, bank_name, recipient_name, recipient_country = details
    return ExpressOrder.objects.create(
        config=config,
        external_id=external_id,
        method=method,
        needed_amount=amount,
        payment_amount=amount,
        status="payment_wait",
        webhook_url=webhook,
        user_uid=str(payload.get("user_uid") or "")[:64],
        user_orders=int(payload.get("user_orders") or 0),
        is_test=False,
        credentials=credentials,
        bank_name=bank_name,
        recipient_name=recipient_name,
        recipient_country=recipient_country,
        pay_in=pay_in,
    )


def _order_trader(pay_in):
    order = getattr(pay_in, "order", None)
    details = getattr(order, "payment_details", None) if order is not None else None
    group = getattr(details, "group", None) if details is not None else None
    return getattr(group, "trader", None) if group is not None else None


def _credentials_from_payin(pay_in, method: ExpressMethod) -> tuple[str, str, str, str] | None:
    from payments.psp_payin import is_psp_trader, requisite_for_payin

    kind = method.kind
    phone = ""
    card = ""
    bank = ""
    owner = ""
    order = pay_in.order
    details = getattr(order, "payment_details", None) if order is not None else None
    req = requisite_for_payin(pay_in) or {}
    # PSP groups keep a stub phone or card. The payer must get the provider requisite.
    if is_psp_trader(_order_trader(pay_in)):
        phone = str(req.get("phone") or "")
        card = str(req.get("card_number") or "")
        bank = str(req.get("bank") or req.get("bank_name") or "")
        owner = str(req.get("owner") or req.get("recipient") or req.get("recipient_name") or "")
    else:
        if details is not None:
            phone = str(details.phone or "")
            card = str(details.card_number or "")
            bank = str(details.bank_name or "")
            group = getattr(details, "group", None)
            if group is not None:
                owner = str(group.owner or "")
        phone = phone or str(req.get("phone") or "")
        card = card or str(req.get("card_number") or "")
        bank = bank or str(req.get("bank") or req.get("bank_name") or "")
        owner = owner or str(req.get("owner") or req.get("recipient") or req.get("recipient_name") or "")
    # PiPay ozonsbp often omits bank/owner while phone/card are present.
    if kind in SBP_KINDS:
        bank = bank or (method.payment_system_name or "").strip() or "Bank"
        owner = owner or "Recipient"
    currency = (getattr(method, "currency", "") or "").strip().upper()
    ps_name = (method.payment_system_name or "").strip().upper()
    if kind == ExpressMethod.KIND_CARD or ps_name in {"C2C", "C2CKZT"}:
        credentials = card or phone
    else:
        digits = "".join(ch for ch in phone if ch.isdigit())
        credentials = f"+{digits}" if digits else ""
        if not credentials and card:
            # PiPay may return a card for some corridors; still usable as credentials.
            credentials = card
    country = recipient_country_for(method)
    if currency == "KZT" and kind == ExpressMethod.KIND_TRANSGRAN:
        bank = bank or "Kaspi Bank"
        owner = owner or "Recipient"
        country = country or "Kazakhstan"
    if not credentials:
        return None
    return credentials[:255], bank[:128], owner[:128], country


def get_order(config: ExpressIntegrationConfig, external_id: str) -> ExpressOrder:
    order = (
        ExpressOrder.objects.select_related("method")
        .filter(config=config, external_id=str(external_id or "").strip().lower())
        .first()
    )
    if order is None:
        raise ExpressError("Order not found", status=404)
    return order


def cancel_order(order: ExpressOrder) -> ExpressOrder:
    if order.status in FINAL_STATUSES:
        return order
    order.status = "canceled"
    order.save(update_fields=["status", "updated_at"])
    if order.pay_in_id and order.pay_in.order_id:
        from trade.models import InOrder

        try:
            with transaction.atomic():
                in_order = InOrder.objects.select_for_update().get(id=order.pay_in.order_id)
                in_order.cancel_order()
        except Exception:
            pass
    from payments.integrations.express.callbacks import send_order_webhook

    send_order_webhook(order, event="status_changed")
    return order


def mark_order_paid(order: ExpressOrder, paid: Decimal | None = None) -> ExpressOrder:
    amount = paid if paid is not None else order.payment_amount
    order.paid_amount = amount
    order.net_usdt = net_usdt_for(order.method, amount)
    order.status = "success"
    order.save(update_fields=["paid_amount", "net_usdt", "status", "updated_at"])
    from payments.integrations.express.callbacks import send_order_webhook

    send_order_webhook(order, event="status_changed")
    return order


def save_receipt(order: ExpressOrder, upload, kind: str, evidence_request_id: str) -> ExpressReceipt:
    limits = {
        "image/jpeg": 5 * 1024 * 1024,
        "image/png": 5 * 1024 * 1024,
        "image/webp": 5 * 1024 * 1024,
        "application/pdf": 5 * 1024 * 1024,
        "video/mp4": 20 * 1024 * 1024,
        "video/quicktime": 20 * 1024 * 1024,
    }
    content_type = getattr(upload, "content_type", "") or ""
    limit = limits.get(content_type)
    if limit is None:
        raise ExpressError("Unsupported receipt file type")
    if kind not in {"receipt", "video", "statement"}:
        raise ExpressError("kind must be receipt, video or statement")
    size = getattr(upload, "size", 0) or 0
    if size <= 0 or size > limit:
        raise ExpressError("Receipt file is empty or larger than the limit")
    return ExpressReceipt.objects.create(
        order=order,
        kind=kind,
        evidence_request_id=(evidence_request_id or "")[:64],
        content_type=content_type,
        body=upload,
    )


def create_withdrawal(config: ExpressIntegrationConfig, payload: dict[str, Any]) -> ExpressWithdrawal:
    request_id = str(payload.get("client_request_id") or "").strip().lower()
    if not HEX_ID.fullmatch(request_id):
        raise ExpressError("client_request_id must be 32 lowercase hex characters")
    existing = ExpressWithdrawal.objects.filter(config=config, client_request_id=request_id).first()
    if existing is not None:
        return existing
    amount = parse_amount(payload.get("amount"))
    wallet = str(payload.get("wallet") or "").strip()
    if not wallet.startswith("T") or len(wallet) < 30:
        raise ExpressError("wallet must be a TRC20 address")
    is_test = payload.get("test") is True
    try:
        return ExpressWithdrawal.objects.create(
            config=config,
            client_request_id=request_id,
            amount=amount,
            wallet=wallet[:128],
            status="pending",
            txid="",
            is_test=is_test,
        )
    except IntegrityError:
        return ExpressWithdrawal.objects.get(config=config, client_request_id=request_id)


def withdrawal_payload(row: ExpressWithdrawal) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": row.client_request_id,
        "client_request_id": row.client_request_id,
        "status": row.status,
        "amount": dec_str(row.amount),
    }
    if row.txid and not row.is_test:
        body["txid"] = row.txid
    return body


def withdrawal_list(config: ExpressIntegrationConfig) -> list[dict[str, Any]]:
    return [withdrawal_payload(row) for row in config.withdrawals.order_by("-created_at")]
