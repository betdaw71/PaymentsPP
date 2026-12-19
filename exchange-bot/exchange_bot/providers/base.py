from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Mapping


class ProviderError(Exception):
    """Провайдер ответил ошибкой или недоступен."""


class RequisiteNotReady(ProviderError):
    """Заявка у провайдера есть, но реквизита ещё нет."""


class InvalidSignature(ProviderError):
    """Подпись вебхука не сошлась."""


@dataclass(frozen=True)
class MethodOffer:
    provider_code: str
    code: str
    title: str
    kind: str
    min_amount: Decimal
    max_amount: Decimal
    banks: tuple[str, ...] = ()
    upstream_method: str = ""

    def as_dict(self) -> dict:
        return {
            "provider": self.provider_code,
            "code": self.code,
            "title": self.title,
            "kind": self.kind,
            "min_amount": str(self.min_amount),
            "max_amount": str(self.max_amount),
            "banks": list(self.banks),
            "upstream": self.upstream_method,
        }

    @classmethod
    def from_dict(cls, data: dict) -> MethodOffer:
        return cls(
            provider_code=str(data["provider"]),
            code=str(data["code"]),
            title=str(data["title"]),
            kind=str(data.get("kind") or "other"),
            min_amount=Decimal(str(data["min_amount"])),
            max_amount=Decimal(str(data["max_amount"])),
            banks=tuple(data.get("banks") or ()),
            upstream_method=str(data.get("upstream") or ""),
        )


@dataclass
class MethodList:
    offers: list[MethodOffer] = field(default_factory=list)
    hidden_count: int = 0


@dataclass
class Requisite:
    provider_order_id: str
    pay_amount: Decimal
    original_amount: Decimal | None = None
    bank: str | None = None
    recipient: str | None = None
    card_number: str | None = None
    phone: str | None = None
    account: str | None = None
    qr_url: str | None = None
    payment_url: str | None = None
    expires_at: datetime | None = None
    method_title: str | None = None
    raw: dict = field(default_factory=dict)


@dataclass
class DealContext:
    merchant_order_id: str
    user_id: int
    username: str | None
    asset: str
    network: str
    crypto_amount: Decimal
    pay_amount: Decimal
    pay_currency: str
    wallet: str
    method: MethodOffer
    bank: str | None = None


@dataclass
class ProviderEvent:
    type: str
    provider_order_id: str | None = None
    merchant_order_id: str | None = None
    requisite: Requisite | None = None
    amount: Decimal | None = None
    raw: dict = field(default_factory=dict)


class PaymentProvider:
    """Контракт провайдера: методы оплаты, выпуск реквизита, отмена и вебхук.

    Продажа (выплата рублей клиенту) заложена методами payout_methods и
    create_payout. Текущий сценарий бота отправляет продажу оператору и
    эти методы не вызывает.
    """

    code: str

    async def available_methods(self, *, amount: Decimal, currency: str, asset: str, network: str) -> MethodList:
        raise NotImplementedError

    async def issue(self, deal: DealContext) -> Requisite:
        raise NotImplementedError

    async def cancel(self, *, merchant_order_id: str, provider_order_id: str | None) -> None:
        return None

    async def mark_user_paid(self, *, merchant_order_id: str, provider_order_id: str | None) -> None:
        return None

    def parse_webhook(self, body: bytes, headers: Mapping[str, str]) -> ProviderEvent:
        raise NotImplementedError

    async def payout_methods(self, *, amount: Decimal, currency: str, asset: str, network: str) -> MethodList:
        return MethodList()

    async def create_payout(self, deal: DealContext) -> Requisite:
        raise NotImplementedError(f"{self.code} does not implement payouts")
