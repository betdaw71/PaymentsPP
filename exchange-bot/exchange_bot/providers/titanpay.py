from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Mapping

from exchange_bot.providers.base import (
    DealContext,
    InvalidSignature,
    MethodList,
    MethodOffer,
    PaymentProvider,
    ProviderError,
    ProviderEvent,
    Requisite,
    RequisiteNotReady,
)
from exchange_bot.providers.http_provider import HttpTransport
from exchange_bot.providers.signing import header, sha256_keyed, signatures_match


@dataclass(frozen=True)
class TitanMethod:
    payment_system: str
    title: str
    kind: str
    min_amount: Decimal
    max_amount: Decimal
    banks: tuple[str, ...] = ()


@dataclass(frozen=True)
class TitanBank:
    title: str
    payment_system: str


class TitanPayProvider(PaymentProvider):
    """Адаптер мерчантского pay-in API TitanPay (PaymentsPP).

    Создание: POST /api/v1/payments/in/invoice/
    Авторизация: Authorization: Token <public>, Signature: sha256(canonical json + private key).
    Отметка «я оплатил»: POST /api/v1/payments/in/invoice/<id>/sent/
    Входящий callback TitanPay приходит с заголовком Signature и полем status.
    """

    code = "titanpay"

    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        private_key: str,
        callback_url: str,
        methods: tuple[TitanMethod, ...],
        banks: tuple[TitanBank, ...] = (),
        bank_min: Decimal = Decimal("1000"),
        bank_max: Decimal = Decimal("30000"),
        currency: str = "RUB",
        ftd: bool = False,
        gate: str = "",
        success_url: str = "",
        failed_url: str = "",
        transport: HttpTransport,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.private_key = private_key
        self.callback_url = callback_url
        self.methods = methods
        self.banks = banks
        self.bank_min = bank_min
        self.bank_max = bank_max
        self.currency = currency
        self.ftd = ftd
        self.gate = gate
        self.success_url = success_url
        self.failed_url = failed_url
        self.transport = transport

    async def available_methods(self, *, amount: Decimal, currency: str, asset: str, network: str) -> MethodList:
        del currency, asset, network
        offers: list[MethodOffer] = []
        hidden = 0
        for method in self.methods:
            offer = MethodOffer(
                provider_code=self.code,
                code=method.payment_system,
                title=method.title,
                kind=method.kind,
                min_amount=method.min_amount,
                max_amount=method.max_amount,
                upstream_method=method.payment_system,
            )
            if method.min_amount <= amount <= method.max_amount:
                offers.append(offer)
            else:
                hidden += 1
        if self.banks and self.bank_min <= amount <= self.bank_max:
            offers.append(
                MethodOffer(
                    provider_code=self.code,
                    code="banks",
                    title="⚡ Сбер|Альфа|Т-банк|ВТБ (100%) ⚡",
                    kind="bank_group",
                    min_amount=self.bank_min,
                    max_amount=self.bank_max,
                    banks=tuple(bank.title for bank in self.banks),
                    upstream_method="banks",
                )
            )
        elif self.banks:
            hidden += 1
        return MethodList(offers=offers, hidden_count=hidden)

    def _bank_system(self, bank_title: str | None) -> str | None:
        if not bank_title:
            return None
        for bank in self.banks:
            if bank.title == bank_title:
                return bank.payment_system
        return None

    async def issue(self, deal: DealContext) -> Requisite:
        if not self.callback_url:
            raise ProviderError("TitanPay callback_url is empty")
        payment_system = self._bank_system(deal.bank) or deal.method.upstream_method
        if not payment_system or payment_system == "banks":
            raise ProviderError("TitanPay payment system is not set for this method")
        body = {
            "currency": self.currency,
            "amount": str(deal.pay_amount),
            "payment_system": payment_system,
            "ftd": self.ftd,
            "merchant_order_id": deal.merchant_order_id,
            "callback_url": self.callback_url,
            "client": {
                "client_id": f"tg-{deal.user_id}",
                "name": (deal.username or f"tg-{deal.user_id}")[:63],
            },
        }
        if self.success_url:
            body["success_url"] = self.success_url
        if self.failed_url:
            body["failed_url"] = self.failed_url
        status, payload = await self.transport.request(
            "POST",
            f"{self.base_url}/api/v1/payments/in/invoice/",
            json_body=body,
            headers=self._auth_headers(body),
        )
        if status >= 400:
            raise ProviderError(_error_text(payload) or f"TitanPay HTTP {status}")
        if str(payload.get("status") or "") in {"Declined", "Failed"}:
            raise RequisiteNotReady(_error_text(payload) or "TitanPay declined the invoice")
        requisite = requisite_from_invoice(payload, fallback_amount=deal.pay_amount)
        if not _has_instrument(requisite):
            raise RequisiteNotReady("TitanPay invoice has no payment details yet")
        return requisite

    async def mark_user_paid(self, *, merchant_order_id: str, provider_order_id: str | None) -> None:
        del merchant_order_id
        if not provider_order_id:
            raise ProviderError("TitanPay invoice id is missing")
        status, payload = await self.transport.request(
            "POST",
            f"{self.base_url}/api/v1/payments/in/invoice/{provider_order_id}/sent/",
            json_body={},
            headers=self._auth_headers(None),
        )
        if status >= 400:
            raise ProviderError(_error_text(payload) or f"TitanPay sent HTTP {status}")

    def parse_webhook(self, body: bytes, headers: Mapping[str, str]) -> ProviderEvent:
        try:
            data = json.loads(body.decode() or "{}")
        except json.JSONDecodeError as exc:
            raise ProviderError("TitanPay webhook is not json") from exc
        if not isinstance(data, dict):
            raise ProviderError("TitanPay webhook must be an object")
        if self.private_key:
            expected = sha256_keyed(data, self.private_key)
            if not signatures_match(expected, header(headers, "Signature")):
                raise InvalidSignature("TitanPay callback signature mismatch")
        status_name = str(data.get("status") or "")
        event_type = {
            "Success": "paid",
            "Failed": "failed",
            "Declined": "failed",
        }.get(status_name, "noop")
        amount = Decimal(str(data["amount"])) if data.get("amount") is not None else None
        return ProviderEvent(
            type=event_type,
            provider_order_id=str(data["id"]) if data.get("id") else None,
            merchant_order_id=str(data["order_id"]) if data.get("order_id") else None,
            amount=amount,
            raw=data,
        )

    def _auth_headers(self, body: dict | None) -> dict[str, str]:
        headers = {
            "Authorization": f"Token {self.token}",
            "Accept": "application/json",
        }
        if self.gate:
            headers["GATE"] = self.gate
        if body is not None:
            headers["Signature"] = sha256_keyed(body, self.private_key)
        return headers


def requisite_from_invoice(payload: dict, *, fallback_amount: Decimal) -> Requisite:
    details = payload.get("payment_details") or {}
    if not isinstance(details, dict):
        details = {}
    amount_raw = payload.get("amount")
    pay_amount = Decimal(str(amount_raw)) if amount_raw is not None else fallback_amount
    expires = _expires(payload.get("expires_at"))
    redirect = payload.get("redirect_url") or details.get("qr_url") or details.get("payment_url")
    card = details.get("card_number")
    phone = details.get("phone")
    account = details.get("deposit_number") or details.get("account")
    method_title = None
    if redirect and not card and not phone and not account:
        method_title = "QR код"
    elif card:
        method_title = "РФ реквизиты"
    elif phone:
        method_title = payload.get("payment_system") or "СБП"
    return Requisite(
        provider_order_id=str(payload.get("id") or ""),
        pay_amount=pay_amount,
        original_amount=fallback_amount,
        bank=details.get("bank"),
        recipient=details.get("owner") or details.get("recipient"),
        card_number=card,
        phone=phone,
        account=account,
        qr_url=redirect if redirect and not card and not phone else None,
        payment_url=redirect,
        expires_at=expires,
        method_title=method_title,
        raw=payload,
    )


def _expires(value) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
        return datetime.fromtimestamp(int(value), tz=timezone.utc)
    if isinstance(value, str):
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    return None


def _has_instrument(requisite: Requisite) -> bool:
    return bool(requisite.card_number or requisite.phone or requisite.account or requisite.qr_url or requisite.payment_url)


def _error_text(payload: dict) -> str:
    if not payload:
        return ""
    error = payload.get("error") or payload.get("detail") or payload.get("details")
    if isinstance(error, str):
        return error
    if error is not None:
        return json.dumps(error, ensure_ascii=False)
    return ""
