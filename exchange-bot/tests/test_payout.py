from __future__ import annotations

import asyncio
import json
from decimal import Decimal

import pytest

from exchange_bot.payout.base import PayoutRequest, PayoutResult, to_chain_units
from exchange_bot.payout.http_treasury import HttpTreasury
from exchange_bot.payout.sandbox import SandboxSettlement
from exchange_bot.payout.tron import GatewaySettlement, TrongridTrc20Gateway
from exchange_bot.providers.base import InvalidSignature, ProviderError
from exchange_bot.providers.signing import canonical_json, hmac_sha256_hex
from exchange_bot.wiring import build_settlement
from tests.test_flow import WALLET, _app, _buy_to_payment, _ev


class FakeTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def request(self, method, url, *, json_body=None, headers=None):
        self.calls.append({"method": method, "url": url, "json": json_body, "headers": headers or {}})
        if not self.responses:
            raise RuntimeError("treasury unavailable")
        return self.responses.pop(0)


class CountingGateway:
    def __init__(self, txid="chain-tx", fail=False):
        self.txid = txid
        self.fail = fail
        self.calls = []

    async def transfer(self, request: PayoutRequest) -> str:
        self.calls.append(request)
        if self.fail:
            raise ProviderError("node down")
        return self.txid


def test_chain_units_reject_extra_precision():
    assert to_chain_units(Decimal("60.65"), 6) == 60_650_000
    with pytest.raises(ProviderError):
        to_chain_units(Decimal("0.0000001"), 6)


def test_tron_key_is_not_accepted_when_short():
    with pytest.raises(ProviderError):
        TrongridTrc20Gateway(private_key="abcd")


def test_build_settlement_modes():
    from exchange_bot.config import Settings

    assert build_settlement(Settings(payout_mode="manual")).__class__.__name__ == "ManualSettlement"
    assert build_settlement(Settings(payout_mode="sandbox")).automatic is True
    with pytest.raises(SystemExit):
        build_settlement(Settings(payout_mode="http"))
    with pytest.raises(SystemExit):
        build_settlement(Settings(payout_mode="tron"))


def test_http_treasury_is_idempotent_in_the_request():
    asyncio.run(_http_treasury_is_idempotent_in_the_request())


def test_sandbox_payout_sends_once(tmp_path):
    asyncio.run(_sandbox_payout_sends_once(tmp_path))


def test_failed_payout_stays_queued_for_manual_close(tmp_path):
    asyncio.run(_failed_payout_stays_queued_for_manual_close(tmp_path))


def test_pending_payout_completes_on_webhook(tmp_path):
    asyncio.run(_pending_payout_completes_on_webhook(tmp_path))


async def _http_treasury_is_idempotent_in_the_request():
    transport = FakeTransport([(200, {"status": "broadcast", "txid": "abc123"})])
    treasury = HttpTreasury(base_url="https://treasury.example", token="tok", webhook_secret="sec", transport=transport)
    result = await treasury.send(
        PayoutRequest("ex-100001", 100001, "USDT", "TRC20", Decimal("60.65"), WALLET)
    )
    assert result.state == "broadcast"
    assert result.txid == "abc123"
    call = transport.calls[0]
    assert call["headers"]["Idempotency-Key"] == "ex-100001"
    assert call["headers"]["X-Signature"] == hmac_sha256_hex("sec", canonical_json(call["json"]))
    assert call["json"]["to"] == WALLET
    body = json.dumps({"event": "sent", "idempotency_key": "ex-100001", "txid": "abc123"}).encode()
    update = treasury.parse_webhook(body, {"X-Signature": hmac_sha256_hex("sec", body)})
    assert update.type == "sent"
    with pytest.raises(InvalidSignature):
        treasury.parse_webhook(body, {"X-Signature": "bad"})


async def _sandbox_payout_sends_once(tmp_path):
    app, db, _settings = await _app(tmp_path)
    sender = SandboxSettlement()
    app.settlement = sender
    await _buy_to_payment(app, 5)
    order = await db.active_order(5)
    body = json.dumps({"event": "paid", "merchant_order_id": order.merchant_order_id}).encode()
    from exchange_bot.providers.signing import hmac_sha256_hex as sign

    paid = await app.apply_webhook("sandbox", body, {"X-Signature": sign("sandbox-secret", body)})
    assert "исполнена" in paid[0].text
    assert "sandbox-ex-100001" in paid[0].text
    stored = await db.get_by_public_no(100001)
    assert stored.status == "completed"
    assert stored.txid == "sandbox-ex-100001"
    again = await app.apply_webhook("sandbox", body, {"X-Signature": sign("sandbox-secret", body)})
    assert again == []
    assert (await db.get_by_public_no(100001)).status == "completed"
    await db.close()


async def _failed_payout_stays_queued_for_manual_close(tmp_path):
    app, db, _settings = await _app(tmp_path)
    gateway = CountingGateway(fail=True)
    app.settlement = GatewaySettlement({("USDT", "TRC20"): gateway})
    await _buy_to_payment(app, 6)
    order = await db.active_order(6)
    body = json.dumps({"event": "paid", "merchant_order_id": order.merchant_order_id}).encode()
    from exchange_bot.providers.signing import hmac_sha256_hex as sign

    failed = await app.apply_webhook("sandbox", body, {"X-Signature": sign("sandbox-secret", body)})
    assert "не прошла" in failed[0].text
    assert any("не выполнена" in message.text for message in failed)
    assert (await db.get_by_public_no(100001)).status == "payout_queued"
    assert len(gateway.calls) == 1
    closed = await app.handle(_ev(7, text="/sent 100001 deadbeef"))
    assert any("исполнена" in message.text and message.chat_id == 6 for message in closed)
    assert (await db.get_by_public_no(100001)).txid == "deadbeef"
    await db.close()


async def _pending_payout_completes_on_webhook(tmp_path):
    app, db, _settings = await _app(tmp_path)

    class Pending(SandboxSettlement):
        async def send(self, request):
            return PayoutResult(state="pending", payout_id="pay-1")

    app.settlement = Pending(webhook_secret="pay-secret")
    await _buy_to_payment(app, 8)
    order = await db.active_order(8)
    body = json.dumps({"event": "paid", "merchant_order_id": order.merchant_order_id}).encode()
    from exchange_bot.providers.signing import hmac_sha256_hex as sign

    started = await app.apply_webhook("sandbox", body, {"X-Signature": sign("sandbox-secret", body)})
    assert "уже запущена" in started[0].text
    assert (await db.get_by_public_no(100001)).status == "sending"
    payload = json.dumps({"event": "sent", "idempotency_key": "ex-100001", "txid": "treasury-tx"}).encode()
    done = await app.apply_payout_webhook(payload, {"X-Signature": sign("pay-secret", payload)})
    assert "treasury-tx" in done[0].text
    assert (await db.get_by_public_no(100001)).status == "completed"
    retry = await app.handle(_ev(7, text="/payout 100001"))
    assert any("уже отправляется" in message.text or "статусе" in message.text for message in retry)
    await db.close()
