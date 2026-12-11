from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Mapping, Protocol

from exchange_bot.providers.base import InvalidSignature, ProviderError
from exchange_bot.providers.signing import header, hmac_sha256_hex, signatures_match

USDT_TRC20_CONTRACT = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"
USDT_DECIMALS = 6


@dataclass(frozen=True)
class PayoutRequest:
    idempotency_key: str
    order_no: int
    asset: str
    network: str
    amount: Decimal
    to_address: str


@dataclass(frozen=True)
class PayoutResult:
    """manual — ключ не у бота, заявку закроет админ.
    broadcast — сеть приняла перевод, есть txid.
    pending — казначейство приняло заявку, txid придёт вебхуком.
    failed — отправка не началась, можно повторить.
    """

    state: str
    txid: str | None = None
    payout_id: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class PayoutUpdate:
    type: str
    idempotency_key: str
    txid: str | None = None
    error: str | None = None


class TransferGateway(Protocol):
    async def transfer(self, request: PayoutRequest) -> str:
        """Возвращает txid. Повтор с тем же idempotency_key не создаёт второй перевод."""


class Settlement:
    automatic: bool = False

    async def send(self, request: PayoutRequest) -> PayoutResult:
        raise NotImplementedError

    def parse_webhook(self, body: bytes, headers: Mapping[str, str]) -> PayoutUpdate:
        raise ProviderError("payout webhook is disabled")


def to_chain_units(amount: Decimal, decimals: int) -> int:
    if amount <= 0:
        raise ProviderError("payout amount must be positive")
    scaled = amount * (Decimal(10) ** decimals)
    if scaled != scaled.to_integral_value():
        raise ProviderError(f"amount {amount} has more precision than {decimals} decimals")
    return int(scaled)


def parse_payout_webhook(body: bytes, headers: Mapping[str, str], secret: str) -> PayoutUpdate:
    if secret:
        expected = hmac_sha256_hex(secret, body)
        if not signatures_match(expected, header(headers, "X-Signature")):
            raise InvalidSignature("payout webhook signature mismatch")
    try:
        data = json.loads(body.decode() or "{}")
    except json.JSONDecodeError as exc:
        raise ProviderError("payout webhook is not json") from exc
    if not isinstance(data, dict):
        raise ProviderError("payout webhook must be an object")
    event_type = str(data.get("event") or data.get("status") or "")
    if event_type in {"broadcast", "sent", "completed"}:
        kind = "sent"
    elif event_type == "failed":
        kind = "failed"
    else:
        kind = "noop"
    key = str(data.get("idempotency_key") or data.get("merchant_order_id") or "")
    if kind != "noop" and not key:
        raise ProviderError("payout webhook has no idempotency_key")
    return PayoutUpdate(
        type=kind,
        idempotency_key=key,
        txid=(str(data["txid"]) if data.get("txid") else None),
        error=(str(data["error"]) if data.get("error") else None),
    )
