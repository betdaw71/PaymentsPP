from __future__ import annotations

from exchange_bot.payout.base import PayoutRequest, PayoutResult, Settlement


class ManualSettlement(Settlement):
    """Ключ горячего кошелька у бота нет. Админ закрывает заявку командой /sent."""

    automatic = False

    async def send(self, request: PayoutRequest) -> PayoutResult:
        del request
        return PayoutResult(state="manual")
