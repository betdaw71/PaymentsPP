from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from typing import Mapping, Protocol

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
from exchange_bot.providers.signing import canonical_json, header, hmac_sha256_hex, signatures_match


class HttpTransport(Protocol):
    async def request(
        self,
        method: str,
        url: str,
        *,
        json_body: dict | None = None,
        headers: dict | None = None,
    ) -> tuple[int, dict]:
        """Возвращает HTTP-статус и JSON-объект."""


class AiohttpTransport:
    def __init__(self, timeout_seconds: float = 20) -> None:
        self.timeout_seconds = timeout_seconds

    async def request(
        self,
        method: str,
        url: str,
        *,
        json_body: dict | None = None,
        headers: dict | None = None,
    ) -> tuple[int, dict]:
        import aiohttp

        timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)
        payload = canonical_json(json_body) if json_body is not None else None
        send_headers = dict(headers or {})
        if payload is not None:
            send_headers.setdefault("Content-Type", "application/json")
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.request(method, url, data=payload, headers=send_headers) as response:
                text = await response.text()
                try:
                    payload = json.loads(text) if text else {}
                except json.JSONDecodeError as exc:
                    raise ProviderError(f"provider returned non-json ({response.status})") from exc
                if not isinstance(payload, dict):
                    raise ProviderError("provider JSON must be an object")
                return response.status, payload


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class HttpProvider(PaymentProvider):
    """Провайдер с общим JSON-контрактом.

    POST {base}/v1/methods
    POST {base}/v1/requisites
    POST {base}/v1/orders/{id}/cancel
    POST {base}/v1/orders/{id}/user-paid

    Вебхук: POST на наш /webhooks/providers/{code}
    Заголовок X-Signature: hex HMAC-SHA256 тела, ключ webhook_secret.
    Тело: {"event":"paid|failed|requisite|expired","merchant_order_id","provider_order_id",...}
    """

    def __init__(
        self,
        *,
        code: str,
        base_url: str,
        token: str = "",
        webhook_secret: str = "",
        transport: HttpTransport | None = None,
        methods_path: str = "/v1/methods",
        issue_path: str = "/v1/requisites",
        cancel_path: str = "/v1/orders/{id}/cancel",
        user_paid_path: str = "/v1/orders/{id}/user-paid",
    ) -> None:
        self.code = code
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.webhook_secret = webhook_secret
        self.transport = transport or AiohttpTransport()
        self.methods_path = methods_path
        self.issue_path = issue_path
        self.cancel_path = cancel_path
        self.user_paid_path = user_paid_path

    def _headers(self, body: dict | None) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if body is not None and self.webhook_secret:
            headers["X-Signature"] = hmac_sha256_hex(self.webhook_secret, canonical_json(body))
        return headers

    async def _post(self, path: str, body: dict) -> dict:
        status, payload = await self.transport.request(
            "POST",
            f"{self.base_url}{path}",
            json_body=body,
            headers=self._headers(body),
        )
        if status >= 400:
            raise ProviderError(payload.get("error") or f"HTTP {status}")
        return payload

    async def available_methods(self, *, amount: Decimal, currency: str, asset: str, network: str) -> MethodList:
        payload = await self._post(
            self.methods_path,
            {
                "direction": "payin",
                "amount": str(amount),
                "currency": currency,
                "asset": asset,
                "network": network,
            },
        )
        offers: list[MethodOffer] = []
        for item in payload.get("methods") or []:
            offers.append(
                MethodOffer(
                    provider_code=self.code,
                    code=str(item["code"]),
                    title=str(item["title"]),
                    kind=str(item.get("kind") or "other"),
                    min_amount=Decimal(str(item.get("min_amount") or "0")),
                    max_amount=Decimal(str(item.get("max_amount") or amount)),
                    banks=tuple(item.get("banks") or ()),
                    upstream_method=str(item.get("upstream") or item["code"]),
                )
            )
        return MethodList(offers=offers, hidden_count=int(payload.get("hidden_count") or 0))

    async def issue(self, deal: DealContext) -> Requisite:
        payload = await self._post(
            self.issue_path,
            {
                "merchant_order_id": deal.merchant_order_id,
                "method": deal.method.upstream_method or deal.method.code,
                "method_code": deal.method.code,
                "amount": str(deal.pay_amount),
                "currency": deal.pay_currency,
                "asset": deal.asset,
                "network": deal.network,
                "crypto_amount": str(deal.crypto_amount),
                "client_id": f"tg-{deal.user_id}",
                "wallet": deal.wallet,
                "bank": deal.bank,
            },
        )
        if payload.get("status") in {"failed", "declined"}:
            raise RequisiteNotReady(payload.get("error") or "requisite declined")
        requisite = _requisite_from_payload(payload)
        if not _has_instrument(requisite):
            raise RequisiteNotReady(payload.get("error") or "requisite is empty")
        return requisite

    async def cancel(self, *, merchant_order_id: str, provider_order_id: str | None) -> None:
        target = provider_order_id or merchant_order_id
        await self._post(
            self.cancel_path.format(id=target),
            {"merchant_order_id": merchant_order_id, "provider_order_id": provider_order_id},
        )

    async def mark_user_paid(self, *, merchant_order_id: str, provider_order_id: str | None) -> None:
        target = provider_order_id or merchant_order_id
        await self._post(
            self.user_paid_path.format(id=target),
            {"merchant_order_id": merchant_order_id, "provider_order_id": provider_order_id},
        )

    def parse_webhook(self, body: bytes, headers: Mapping[str, str]) -> ProviderEvent:
        if self.webhook_secret:
            expected = hmac_sha256_hex(self.webhook_secret, body)
            if not signatures_match(expected, header(headers, "X-Signature")):
                raise InvalidSignature(f"{self.code} webhook signature mismatch")
        data = json.loads(body.decode() or "{}")
        requisite = None
        if data.get("event") == "requisite" or data.get("qr_url") or data.get("card_number") or data.get("phone"):
            if data.get("event") == "requisite" or any(data.get(key) for key in ("qr_url", "card_number", "phone", "account")):
                requisite = _requisite_from_payload(data)
        amount = Decimal(str(data["amount"])) if data.get("amount") is not None else None
        return ProviderEvent(
            type=str(data.get("event") or "noop"),
            provider_order_id=data.get("provider_order_id"),
            merchant_order_id=data.get("merchant_order_id"),
            requisite=requisite if data.get("event") == "requisite" else None,
            amount=amount,
            raw=data,
        )


def _has_instrument(requisite: Requisite) -> bool:
    return bool(requisite.card_number or requisite.phone or requisite.account or requisite.qr_url or requisite.payment_url)


def _requisite_from_payload(payload: dict) -> Requisite:
    original = payload.get("original_amount")
    return Requisite(
        provider_order_id=str(payload.get("provider_order_id") or ""),
        pay_amount=Decimal(str(payload.get("pay_amount") or payload.get("amount") or "0")),
        original_amount=Decimal(str(original)) if original is not None else None,
        bank=payload.get("bank"),
        recipient=payload.get("recipient"),
        card_number=payload.get("card_number"),
        phone=payload.get("phone"),
        account=payload.get("account"),
        qr_url=payload.get("qr_url"),
        payment_url=payload.get("payment_url"),
        expires_at=_parse_dt(payload.get("expires_at")),
        method_title=payload.get("method_title"),
        raw=payload,
    )
