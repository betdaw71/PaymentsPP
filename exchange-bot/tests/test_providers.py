from __future__ import annotations

import asyncio
import json
from decimal import Decimal

import pytest

from exchange_bot.config import Settings, parse_titan_banks, parse_titan_methods
from exchange_bot.providers.base import InvalidSignature, RequisiteNotReady
from exchange_bot.providers.http_provider import HttpProvider
from exchange_bot.providers.signing import hmac_sha256_hex, sha256_keyed
from exchange_bot.providers.titanpay import TitanPayProvider
from exchange_bot.wiring import build_router


class FakeTransport:
    def __init__(self, responses: list[tuple[int, dict]]) -> None:
        self.responses = list(responses)
        self.calls: list[dict] = []

    async def request(self, method, url, *, json_body=None, headers=None):
        self.calls.append({"method": method, "url": url, "json": json_body, "headers": headers or {}})
        return self.responses.pop(0)


def test_titanpay_invoice_and_callback():
    asyncio.run(_titanpay_invoice_and_callback())


def test_http_provider_contract():
    asyncio.run(_http_provider_contract())


def test_settings_parse_providers(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TITANPAY_BASE_URL", "https://pay.example")
    monkeypatch.setenv("TITANPAY_TOKEN", "public")
    monkeypatch.setenv("TITANPAY_PRIVATE_KEY", "secret")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://bot.example")
    monkeypatch.setenv("TITANPAY_METHODS", "SBP|РФ реквизиты|sbp|1000|30000")
    monkeypatch.setenv("TITANPAY_BANKS", "Сбербанк:Sber|Альфа-Банк:Alfa")
    monkeypatch.delenv("SANDBOX_PROVIDER", raising=False)
    settings = Settings.from_env()
    assert settings.sandbox_enabled is False
    assert settings.titanpay_callback_url == "https://bot.example/webhooks/providers/titanpay"
    assert settings.titanpay_methods[0].payment_system == "SBP"
    assert settings.titanpay_banks[1].payment_system == "Alfa"
    router = build_router(settings, transport=FakeTransport([]))
    assert router.codes() == ["titanpay"]
    assert parse_titan_methods("SBP|РФ|sbp|1|2")[0].kind == "sbp"
    assert parse_titan_banks("Сбербанк:Sber")[0].title == "Сбербанк"


async def _titanpay_invoice_and_callback():
    transport = FakeTransport(
        [
            (
                200,
                {
                    "id": "inv-1",
                    "status": "In Progress",
                    "amount": "4900.00",
                    "expires_at": 1_800_000_000,
                    "payment_details": {"phone": "+79990001122", "bank": "Sber", "owner": "Ivan"},
                    "redirect_url": "https://pay.example/invoice/inv-1",
                },
            )
        ]
    )
    provider = TitanPayProvider(
        base_url="https://pay.example",
        token="public",
        private_key="secret",
        callback_url="https://bot.example/webhooks/providers/titanpay",
        methods=parse_titan_methods("SBP|РФ реквизиты|sbp|1000|30000"),
        transport=transport,
    )
    listed = await provider.available_methods(
        amount=Decimal("5000"), currency="RUB", asset="USDT", network="TRC20"
    )
    assert listed.offers[0].upstream_method == "SBP"
    from exchange_bot.providers.base import DealContext

    requisite = await provider.issue(
        DealContext(
            merchant_order_id="ex-100001",
            user_id=5,
            username="bob",
            asset="USDT",
            network="TRC20",
            crypto_amount=Decimal("60.65"),
            pay_amount=Decimal("5000.00"),
            pay_currency="RUB",
            wallet="TS5uJhkh8VoSw1gWCWy2o7s6a3bKapK97d",
            method=listed.offers[0],
        )
    )
    call = transport.calls[0]
    assert call["url"].endswith("/api/v1/payments/in/invoice/")
    assert call["headers"]["Authorization"] == "Token public"
    assert call["headers"]["Signature"] == sha256_keyed(call["json"], "secret")
    assert call["json"]["payment_system"] == "SBP"
    assert call["json"]["client"]["client_id"] == "tg-5"
    assert requisite.provider_order_id == "inv-1"
    assert requisite.phone == "+79990001122"
    assert requisite.pay_amount == Decimal("4900.00")

    payload = {"status": "Success", "id": "inv-1", "order_id": "ex-100001", "amount": 4900.0}
    body = json.dumps(payload).encode()
    event = provider.parse_webhook(body, {"Signature": sha256_keyed(payload, "secret")})
    assert event.type == "paid"
    assert event.merchant_order_id == "ex-100001"
    with pytest.raises(InvalidSignature):
        provider.parse_webhook(body, {"Signature": "bad"})

    transport.responses.append((400, {"error": "no details"}))
    with pytest.raises(Exception):
        await provider.issue(
            DealContext(
                merchant_order_id="ex-2",
                user_id=5,
                username="bob",
                asset="USDT",
                network="TRC20",
                crypto_amount=Decimal("1"),
                pay_amount=Decimal("1000"),
                pay_currency="RUB",
                wallet="TS5uJhkh8VoSw1gWCWy2o7s6a3bKapK97d",
                method=listed.offers[0],
            )
        )


async def _http_provider_contract():
    transport = FakeTransport(
        [
            (
                200,
                {
                    "methods": [
                        {
                            "code": "sbp",
                            "title": "СБП",
                            "kind": "sbp",
                            "min_amount": "1000",
                            "max_amount": "30000",
                            "upstream": "sbp",
                        }
                    ],
                    "hidden_count": 2,
                },
            ),
            (
                200,
                {
                    "provider_order_id": "p-1",
                    "pay_amount": "5000.00",
                    "phone": "+70000000000",
                    "method_title": "СБП",
                    "expires_at": "2026-12-11T12:00:00+00:00",
                },
            ),
        ]
    )
    provider = HttpProvider(code="psp", base_url="https://psp.example", webhook_secret="whsec", transport=transport)
    listed = await provider.available_methods(amount=Decimal("5000"), currency="RUB", asset="USDT", network="TRC20")
    assert listed.hidden_count == 2
    assert transport.calls[0]["headers"]["X-Signature"] == hmac_sha256_hex(
        "whsec",
        __import__("exchange_bot.providers.signing", fromlist=["canonical_json"]).canonical_json(transport.calls[0]["json"]),
    )
    from exchange_bot.providers.base import DealContext

    requisite = await provider.issue(
        DealContext(
            merchant_order_id="ex-7",
            user_id=1,
            username=None,
            asset="USDT",
            network="TRC20",
            crypto_amount=Decimal("60"),
            pay_amount=Decimal("5000"),
            pay_currency="RUB",
            wallet="TS5uJhkh8VoSw1gWCWy2o7s6a3bKapK97d",
            method=listed.offers[0],
        )
    )
    assert requisite.phone == "+70000000000"
    body = json.dumps({"event": "failed", "merchant_order_id": "ex-7", "provider_order_id": "p-1"}).encode()
    event = provider.parse_webhook(body, {"X-Signature": hmac_sha256_hex("whsec", body)})
    assert event.type == "failed"
    with pytest.raises(InvalidSignature):
        provider.parse_webhook(body, {"X-Signature": "bad"})


def test_declined_invoice_has_no_requisite():
    asyncio.run(_declined_invoice_has_no_requisite())


async def _declined_invoice_has_no_requisite():
    transport = FakeTransport([(200, {"id": "inv-x", "status": "Declined", "payment_details": {}})])
    provider = TitanPayProvider(
        base_url="https://pay.example",
        token="public",
        private_key="secret",
        callback_url="https://bot.example/hook",
        methods=parse_titan_methods("SBP|СБП|sbp|1000|30000"),
        transport=transport,
    )
    from exchange_bot.providers.base import DealContext

    with pytest.raises(RequisiteNotReady):
        await provider.issue(
            DealContext(
                merchant_order_id="ex-9",
                user_id=1,
                username="a",
                asset="USDT",
                network="TRC20",
                crypto_amount=Decimal("1"),
                pay_amount=Decimal("1000"),
                pay_currency="RUB",
                wallet="T" + "1" * 33,
                method=(
                    await provider.available_methods(
                        amount=Decimal("1000"), currency="RUB", asset="USDT", network="TRC20"
                    )
                ).offers[0],
            )
        )
