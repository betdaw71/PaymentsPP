from __future__ import annotations

from typing import Mapping

from exchange_bot.payout.base import PayoutRequest, PayoutResult, PayoutUpdate, Settlement, parse_payout_webhook


class SandboxSettlement(Settlement):
    """Мгновенный фиктивный txid. В сеть ничего не уходит."""

    automatic = True

    def __init__(self, webhook_secret: str = "") -> None:
        self.webhook_secret = webhook_secret

    async def send(self, request: PayoutRequest) -> PayoutResult:
        return PayoutResult(state="broadcast", txid=f"sandbox-{request.idempotency_key}")

    def parse_webhook(self, body: bytes, headers: Mapping[str, str]) -> PayoutUpdate:
        return parse_payout_webhook(body, headers, self.webhook_secret)
