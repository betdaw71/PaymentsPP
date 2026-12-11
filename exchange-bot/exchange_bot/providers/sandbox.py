from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Mapping

from exchange_bot.money import RUB_QUANT
from exchange_bot.providers.base import (
    DealContext,
    InvalidSignature,
    MethodList,
    MethodOffer,
    PaymentProvider,
    ProviderEvent,
    Requisite,
)
from exchange_bot.providers.signing import header, hmac_sha256_hex, signatures_match

_BANKS = ("Сбербанк", "Альфа-Банк", "Т-банк", "ВТБ")


class SandboxProvider(PaymentProvider):
    """Локальный провайдер с фиктивными реквизитами для разработки и тестов.

    Состав методов повторяет витрину обменника: часть способов скрывается,
    если сумма не попадает в лимит, и бот предлагает увеличить сумму.
    """

    code = "sandbox"

    def __init__(
        self,
        *,
        discount_percent: Decimal = Decimal("2.6"),
        ttl_minutes: int = 15,
        webhook_secret: str = "sandbox-secret",
        rub_min: Decimal = Decimal("1000"),
        rub_max: Decimal = Decimal("30000"),
        high_min: Decimal = Decimal("20000"),
        catalog: tuple[MethodOffer, ...] | None = None,
    ) -> None:
        self.discount_percent = discount_percent
        self.ttl_minutes = ttl_minutes
        self.webhook_secret = webhook_secret
        self._catalog = catalog if catalog is not None else (
            MethodOffer(self.code, "rf", "🇷🇺 РФ реквизиты 🇷🇺", "card", rub_min, rub_max, upstream_method="card"),
            MethodOffer(
                self.code,
                "cross_border",
                "💱 Трансграничный перевод 💱",
                "cross_border",
                rub_min,
                rub_max,
                upstream_method="cross_border",
            ),
            MethodOffer(
                self.code,
                "cross_border_link",
                "Трансграничный перевод (Оплата по ссылке)",
                "qr",
                rub_min,
                rub_max,
                upstream_method="cross_border_link",
            ),
            MethodOffer(
                self.code,
                "banks",
                "⚡ Сбер|Альфа|Т-банк|ВТБ (100%) ⚡",
                "bank_group",
                rub_min,
                rub_max,
                banks=_BANKS,
                upstream_method="bank",
            ),
            MethodOffer(
                self.code,
                "card_high",
                "Карта от 20 000",
                "card",
                high_min,
                Decimal("300000"),
                upstream_method="card_high",
            ),
        )

    async def available_methods(self, *, amount: Decimal, currency: str, asset: str, network: str) -> MethodList:
        del currency, asset, network
        offers = [item for item in self._catalog if item.min_amount <= amount <= item.max_amount]
        hidden = len(self._catalog) - len(offers)
        return MethodList(offers=offers, hidden_count=hidden)

    async def issue(self, deal: DealContext) -> Requisite:
        discount = (deal.pay_amount * self.discount_percent / Decimal(100)).quantize(RUB_QUANT, rounding=ROUND_HALF_UP)
        pay = deal.pay_amount - discount
        if pay <= 0:
            pay = deal.pay_amount
        expires = datetime.now(timezone.utc) + timedelta(minutes=self.ttl_minutes)
        provider_order_id = f"sbx-{deal.merchant_order_id}"
        kind = deal.method.kind
        qr_url = None
        card = None
        phone = None
        bank = "Sandbox Bank"
        recipient = "TEST USER"
        method_title = deal.method.title
        if kind in {"qr", "bank_group"}:
            qr_url = f"https://example.com/pay/{provider_order_id}"
            bank = deal.bank
            recipient = None
            method_title = "QR код"
        elif kind == "cross_border":
            phone = "+70000000000"
            method_title = "Трансграничный перевод"
        else:
            card = "2200000000000004"
            method_title = "РФ реквизиты"
        return Requisite(
            provider_order_id=provider_order_id,
            pay_amount=pay,
            original_amount=deal.pay_amount,
            bank=bank,
            recipient=recipient,
            card_number=card,
            phone=phone,
            qr_url=qr_url,
            expires_at=expires,
            method_title=method_title,
            raw={"sandbox": True, "upstream": deal.method.upstream_method, "bank": deal.bank},
        )

    def parse_webhook(self, body: bytes, headers: Mapping[str, str]) -> ProviderEvent:
        expected = hmac_sha256_hex(self.webhook_secret, body)
        if not signatures_match(expected, header(headers, "X-Signature")):
            raise InvalidSignature("sandbox webhook signature mismatch")
        data = json.loads(body.decode() or "{}")
        return ProviderEvent(
            type=str(data.get("event") or "noop"),
            provider_order_id=data.get("provider_order_id"),
            merchant_order_id=data.get("merchant_order_id"),
            amount=Decimal(str(data["amount"])) if data.get("amount") is not None else None,
            raw=data,
        )


def offers_from_catalog(items: tuple[dict, ...] | list[dict], code: str = "sandbox") -> tuple[MethodOffer, ...]:
    offers = []
    for item in items:
        if not item.get("enabled", True):
            continue
        banks = item.get("banks") or ()
        offers.append(
            MethodOffer(
                code,
                str(item["code"]),
                str(item["title"]),
                str(item.get("kind") or "card"),
                Decimal(str(item["min"])),
                Decimal(str(item["max"])),
                banks=tuple(str(bank).split(":", 1)[0] for bank in banks),
                upstream_method=str(item.get("payment_system") or item["code"]),
            )
        )
    return tuple(offers)
