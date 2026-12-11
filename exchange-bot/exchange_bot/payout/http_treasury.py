from __future__ import annotations

import json
from typing import Mapping

from exchange_bot.payout.base import PayoutRequest, PayoutResult, PayoutUpdate, Settlement, parse_payout_webhook
from exchange_bot.providers.http_provider import HttpTransport
from exchange_bot.providers.signing import canonical_json, hmac_sha256_hex


class HttpTreasury(Settlement):
    """Казначейство, которое само подписывает и рассылает транзакции.

    POST {base}/v1/payouts
    {
      "idempotency_key", "order_no", "asset", "network", "amount", "to"
    }
    Ответ: {"status": "broadcast", "txid"} или {"status": "pending", "payout_id"}
    или {"status": "failed", "error"}.

    Повтор с тем же idempotency_key обязан вернуть уже созданный перевод.
    Вебхук на /webhooks/payouts: {"event": "sent"|"failed", "idempotency_key", "txid"}.
    """

    automatic = True

    def __init__(
        self,
        *,
        base_url: str,
        token: str = "",
        webhook_secret: str = "",
        transport: HttpTransport,
        payout_path: str = "/v1/payouts",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.webhook_secret = webhook_secret
        self.transport = transport
        self.payout_path = payout_path

    async def send(self, request: PayoutRequest) -> PayoutResult:
        body = {
            "idempotency_key": request.idempotency_key,
            "order_no": request.order_no,
            "asset": request.asset,
            "network": request.network,
            "amount": str(request.amount),
            "to": request.to_address,
        }
        headers = {"Accept": "application/json", "Idempotency-Key": request.idempotency_key}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if self.webhook_secret:
            headers["X-Signature"] = hmac_sha256_hex(self.webhook_secret, canonical_json(body))
        try:
            status, payload = await self.transport.request(
                "POST",
                f"{self.base_url}{self.payout_path}",
                json_body=body,
                headers=headers,
            )
        except Exception as exc:
            return PayoutResult(state="failed", error=str(exc))
        if status >= 400:
            return PayoutResult(state="failed", error=_error(payload) or f"HTTP {status}")
        return _result(payload)

    def parse_webhook(self, body: bytes, headers: Mapping[str, str]) -> PayoutUpdate:
        return parse_payout_webhook(body, headers, self.webhook_secret)


def _result(payload: dict) -> PayoutResult:
    status = str(payload.get("status") or "")
    if status in {"broadcast", "sent", "completed"} and payload.get("txid"):
        return PayoutResult(state="broadcast", txid=str(payload["txid"]), payout_id=_id(payload))
    if status == "pending":
        return PayoutResult(state="pending", payout_id=_id(payload))
    if status in {"broadcast", "sent", "completed"}:
        return PayoutResult(state="pending", payout_id=_id(payload))
    return PayoutResult(state="failed", error=_error(payload) or "treasury did not accept the payout")


def _id(payload: dict) -> str | None:
    value = payload.get("payout_id") or payload.get("id")
    return str(value) if value else None


def _error(payload: dict) -> str:
    error = payload.get("error") or payload.get("detail")
    if isinstance(error, str):
        return error
    if error is not None:
        return json.dumps(error, ensure_ascii=False)
    return ""
