from __future__ import annotations

import logging
from decimal import Decimal

from exchange_bot.providers.base import MethodList, MethodOffer, PaymentProvider, ProviderError

log = logging.getLogger(__name__)


class ProviderRouter:
    def __init__(self, providers: list[PaymentProvider]) -> None:
        self._providers: dict[str, PaymentProvider] = {}
        for provider in providers:
            if provider.code in self._providers:
                raise ValueError(f"duplicate provider code: {provider.code}")
            self._providers[provider.code] = provider

    def get(self, code: str) -> PaymentProvider:
        try:
            return self._providers[code]
        except KeyError as exc:
            raise ProviderError(f"unknown provider: {code}") from exc

    def codes(self) -> list[str]:
        return list(self._providers)

    async def available_methods(self, *, amount: Decimal, currency: str, asset: str, network: str) -> MethodList:
        offers: list[MethodOffer] = []
        hidden = 0
        for provider in self._providers.values():
            try:
                listed = await provider.available_methods(amount=amount, currency=currency, asset=asset, network=network)
            except Exception:
                log.exception("provider %s failed to list methods", provider.code)
                continue
            offers.extend(listed.offers)
            hidden += listed.hidden_count
        return MethodList(offers=offers, hidden_count=hidden)
