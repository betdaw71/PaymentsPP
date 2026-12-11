from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from pathlib import Path

from exchange_bot.buttons import BTN_CONTACTS, BTN_EXCHANGE, BTN_HELP, BTN_HISTORY, BTN_VPN
from exchange_bot.config import Settings
from exchange_bot.db import Database
from exchange_bot.models import Btn, InEvent, OutMessage
from exchange_bot.providers.base import InvalidSignature, MethodList, MethodOffer, PaymentProvider, RequisiteNotReady
from exchange_bot.providers.router import ProviderRouter
from exchange_bot.providers.signing import hmac_sha256_hex, sha256_keyed
from exchange_bot.service import ExchangeApp
from exchange_bot.wallets import wallet_ok
from exchange_bot.wiring import build_router

WALLET = "TS5uJhkh8VoSw1gWCWy2o7s6a3bKapK97d"


def test_wallet_rules():
    assert wallet_ok(WALLET, "TRC20")
    assert not wallet_ok("0xabc", "TRC20")
    assert wallet_ok("0x" + "ab" * 20, "ERC20")
    assert wallet_ok("bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq", "BTC")
    assert not wallet_ok("not-an-address", "SOL")


def test_buy_pay_cancel_and_history(tmp_path: Path):
    asyncio.run(_buy_pay_cancel_and_history(tmp_path))


def test_referral_bonus_and_admin_payout(tmp_path: Path):
    asyncio.run(_referral_bonus_and_admin_payout(tmp_path))


def test_sell_limits_contacts_and_bonus_refund(tmp_path: Path):
    asyncio.run(_sell_limits_contacts_and_bonus_refund(tmp_path))


def test_requisite_not_ready_can_be_cancelled(tmp_path: Path):
    asyncio.run(_requisite_not_ready_can_be_cancelled(tmp_path))


def test_late_payment_does_not_release_crypto(tmp_path: Path):
    asyncio.run(_late_payment_does_not_release_crypto(tmp_path))


def test_webhook_http_rejects_bad_signature(tmp_path: Path):
    asyncio.run(_webhook_http_rejects_bad_signature(tmp_path))


async def _buy_pay_cancel_and_history(tmp_path: Path):
    app, db, _settings = await _app(tmp_path)
    uid = 501
    start = await app.handle(_ev(uid, text="/start"))
    assert start[0].show_menu
    assert "24/7" in start[0].text

    await app.handle(_ev(uid, text=BTN_EXCHANGE))
    buy = await app.handle(_ev(uid, callback="op:buy"))
    assert _buttons(buy[-1], "USDT")

    eth = await app.handle(_ev(uid, callback="cur:ETH"))
    assert "ETH (ERC 20)" in eth[-1].text
    await app.handle(_ev(uid, text=BTN_EXCHANGE))
    await app.handle(_ev(uid, callback="op:buy"))
    amount_screen = await app.handle(_ev(uid, callback="cur:USDT"))
    assert "USDT (TRC 20)" in amount_screen[-1].text
    assert "1000" in amount_screen[-1].text
    calc = await app.handle(_ev(uid, callback="calc"))
    assert "82.43" in calc[-1].text

    quoted = await app.handle(_ev(uid, text="5000"))
    assert "60.65" in quoted[-1].text
    assert "Укажите кошелек" in quoted[-1].text
    bad_wallet = await app.handle(_ev(uid, text="not-a-wallet"))
    assert "не подходит" in bad_wallet[-1].text

    methods = await app.handle(_ev(uid, text=WALLET))
    assert "РФ реквизиты" in methods[-1].text
    assert "увеличить сумму" in methods[-1].text
    assert all(len(button.data or "") <= 64 for button in _flat(methods[-1]))

    banks = await app.handle(_ev(uid, callback="m:3"))
    assert "Сбербанк" in _button_texts(banks[-1])
    confirm = await app.handle(_ev(uid, callback="b:0"))
    assert "Оплата с Сбербанк" in confirm[-1].text
    assert WALLET in confirm[-1].text
    assert any("Подтвердить" in text for text in _button_texts(confirm[-1]))

    issued = await app.handle(_ev(uid, callback="confirm"))
    joined = "\n".join(message.text for message in issued)
    assert "Подбираем для Вас реквизиты" in joined
    assert "№100001" in joined
    assert "скидку" in joined
    assert "4870" in joined
    assert "5000" in joined
    assert "QR код" in joined
    assert "example.com/pay/" in joined
    assert any("Я оплатил" in text for text in _button_texts(issued[1]))
    assert any(message.chat_id == 7 for message in issued)

    marked = await app.handle(_ev(uid, callback="paid"))
    assert "подтверждение" in marked[0].text.lower()
    order = await db.get_by_public_no(100001)
    assert order is not None
    assert order.status == "user_paid"

    body = json.dumps(
        {"event": "paid", "merchant_order_id": order.merchant_order_id, "provider_order_id": order.provider_order_id}
    ).encode()
    paid = await app.apply_webhook("sandbox", body, {"X-Signature": hmac_sha256_hex("sandbox-secret", body)})
    assert "получена" in paid[0].text
    assert (await db.get_by_public_no(100001)).status == "payout_queued"

    history = await app.handle(_ev(uid, text=BTN_HISTORY))
    assert "историю" in history[-1].text
    listing = await app.handle(_ev(uid, callback="hist"))
    assert "№100001" in listing[-1].text
    assert "очереди" in listing[-1].text
    await db.close()


async def _referral_bonus_and_admin_payout(tmp_path: Path):
    app, db, settings = await _app(tmp_path)
    await app.handle(_ev(1, text="/start", username="alice"))
    await app.handle(_ev(2, text="/start 1", start="1", username="bob"))
    cabinet = await app.handle(_ev(1, text="Личный Кабинет 👤"))
    assert "Кол-во приглашенных: 1" in cabinet[-1].text
    assert f"https://t.me/{settings.bot_username}?start=1" in cabinet[-1].text

    await _buy_to_payment(app, 2)
    order = await db.get_by_public_no(100001)
    body = json.dumps({"event": "paid", "merchant_order_id": order.merchant_order_id}).encode()
    await app.apply_webhook("sandbox", body, {"X-Signature": hmac_sha256_hex("sandbox-secret", body)})
    alice = await db.get_user(1)
    assert alice.bonus_balance == Decimal("14.56")

    done = await app.handle(_ev(7, text="/sent 100001 abcdef123456"))
    assert any("исполнена" in message.text and message.chat_id == 2 for message in done)
    assert (await db.get_by_public_no(100001)).status == "completed"
    await db.close()


async def _sell_limits_contacts_and_bonus_refund(tmp_path: Path):
    app, db, _settings = await _app(tmp_path, rub_max=Decimal("30000"))
    uid = 9
    await app.handle(_ev(uid, text="/start"))
    await app.handle(_ev(uid, text=BTN_EXCHANGE))
    sell = await app.handle(_ev(uid, callback="op:sell"))
    assert "оператору" in sell[-1].text
    assert sell[-1].inline[0][0].url == "https://t.me/operator"

    await app.handle(_ev(uid, text=BTN_EXCHANGE))
    await app.handle(_ev(uid, callback="op:buy"))
    await app.handle(_ev(uid, callback="cur:USDT"))
    small = await app.handle(_ev(uid, text="10"))
    assert "вне доступного диапазона" in small[-1].text

    other = await app.handle(_ev(uid, callback="cur:OTHER"))
    custom = await app.handle(_ev(uid, text="DOGE"))
    assert "DOGE" in custom[-1].text
    assert "оператор" in custom[-1].text.lower()

    contacts = await app.handle(_ev(uid, text=BTN_CONTACTS))
    assert "Оператор" in contacts[-1].text
    assert "Менеджер" in contacts[-1].text
    help_message = await app.handle(_ev(uid, text=BTN_HELP))
    manual = await app.handle(_ev(uid, callback="manual"))
    assert "Как купить" in manual[-1].text
    vpn = await app.handle(_ev(uid, text=BTN_VPN))
    assert "не настроен" in vpn[-1].text
    assert help_message

    overlap = Settings(
        database_path=str(tmp_path / "overlap.sqlite3"),
        rates={"USDT": Decimal("0.5"), "BTC": Decimal("1"), "ETH": Decimal("1"), "LTC": Decimal("1"), "SOL": Decimal("1")},
        sandbox_enabled=True,
        operator_url="https://t.me/operator",
    )
    overlap_db = Database(overlap.database_path)
    await overlap_db.connect()
    overlap_app = ExchangeApp(overlap_db, build_router(overlap), overlap)
    await overlap_app.handle(_ev(3, text="/start"))
    await overlap_app.handle(_ev(3, text=BTN_EXCHANGE))
    await overlap_app.handle(_ev(3, callback="op:buy"))
    await overlap_app.handle(_ev(3, callback="cur:USDT"))
    ambiguous = await overlap_app.handle(_ev(3, text="5000"))
    assert "Что вы имели в виду" in ambiguous[-1].text
    wallet = await overlap_app.handle(_ev(3, callback="kind:rub"))
    assert "Укажите кошелек" in wallet[-1].text
    await overlap_db.close()

    await db.add_bonus(uid, Decimal("100"))
    await _buy_to_payment(app, uid, toggle_bonus=True)
    order = await db.active_order(uid)
    assert order.bonus_used == Decimal("100")
    assert (await db.get_user(uid)).bonus_balance == Decimal("0")
    fresh = await db.get_order(order.id)
    assert fresh.pay_amount == Decimal("4772.60")
    await app.handle(_ev(uid, callback="cancel"))
    cancelled = await app.handle(_ev(uid, callback="reason:bad_wallet"))
    assert "отменили" in cancelled[-1].text
    assert (await db.get_user(uid)).bonus_balance == Decimal("100")
    assert (await db.get_order(order.id)).status == "cancelled"
    await db.close()


async def _requisite_not_ready_can_be_cancelled(tmp_path: Path):
    settings = Settings(database_path=str(tmp_path / "empty.sqlite3"), sandbox_enabled=False)
    db = Database(settings.database_path)
    await db.connect()
    app = ExchangeApp(db, ProviderRouter([_EmptyProvider()]), settings)
    await _buy_to_confirm(app, 4)
    issued = await app.handle(_ev(4, callback="confirm"))
    assert "Подбираем" in issued[-1].text
    assert "example.com" not in issued[-1].text
    await app.handle(_ev(4, callback="cancel"))
    cancelled = await app.handle(_ev(4, callback="reason:no_requisite"))
    assert "отменили" in cancelled[-1].text
    assert (await db.active_order(4)) is None
    await db.close()


async def _late_payment_does_not_release_crypto(tmp_path: Path):
    app, db, _settings = await _app(tmp_path)
    await _buy_to_payment(app, 8)
    order = await db.active_order(8)
    await app.handle(_ev(8, callback="cancel"))
    await app.handle(_ev(8, callback="reason:bad_requisite"))
    body = json.dumps({"event": "paid", "merchant_order_id": order.merchant_order_id}).encode()
    late = await app.apply_webhook("sandbox", body, {"X-Signature": hmac_sha256_hex("sandbox-secret", body)})
    assert "ручная проверка" in late[0].text
    assert (await db.get_order(order.id)).status == "cancelled"
    bad = json.dumps({"event": "paid", "merchant_order_id": order.merchant_order_id}).encode()
    try:
        await app.apply_webhook("sandbox", bad, {"X-Signature": "nope"})
    except InvalidSignature:
        pass
    else:
        raise AssertionError("bad signature must be rejected")
    await db.close()


async def _webhook_http_rejects_bad_signature(tmp_path: Path):
    from aiohttp.test_utils import TestClient, TestServer

    from exchange_bot.web import create_web_app

    app, db, _settings = await _app(tmp_path / "web")
    delivered: list = []

    async def notify(messages):
        delivered.extend(messages)

    client = TestClient(TestServer(create_web_app(app, notify)))
    await client.start_server()
    try:
        health = await client.get("/health")
        assert health.status == 200
        rejected = await client.post("/webhooks/providers/sandbox", data=b"{}", headers={"X-Signature": "bad"})
        assert rejected.status == 401
        assert delivered == []
    finally:
        await client.close()
        await db.close()


async def _app(tmp_path: Path, **overrides):
    settings = Settings(
        database_path=str(tmp_path / "bot.sqlite3"),
        sandbox_enabled=True,
        admin_ids=(7,),
        operator_url="https://t.me/operator",
        **overrides,
    )
    db = Database(settings.database_path)
    await db.connect()
    return ExchangeApp(db, build_router(settings), settings), db, settings


def _ev(uid: int, text: str | None = None, callback: str | None = None, start: str | None = None, username: str = "client"):
    return InEvent(user_id=uid, chat_id=uid, username=username, text=text, callback=callback, start_payload=start)


async def _buy_to_confirm(app: ExchangeApp, uid: int, toggle_bonus: bool = False):
    await app.handle(_ev(uid, text="/start"))
    await app.handle(_ev(uid, text=BTN_EXCHANGE))
    await app.handle(_ev(uid, callback="op:buy"))
    await app.handle(_ev(uid, callback="cur:USDT"))
    await app.handle(_ev(uid, text="5000"))
    methods = await app.handle(_ev(uid, text=WALLET))
    method_buttons = [button for button in _flat(methods[-1]) if button.data and button.data.startswith("m:")]
    bank_button = next((button for button in method_buttons if "ВТБ" in button.text), None)
    if bank_button is not None:
        await app.handle(_ev(uid, callback=bank_button.data))
        await app.handle(_ev(uid, callback="b:0"))
    else:
        await app.handle(_ev(uid, callback=method_buttons[0].data))
    if toggle_bonus:
        await app.handle(_ev(uid, callback="bonus"))


async def _buy_to_payment(app: ExchangeApp, uid: int, toggle_bonus: bool = False):
    await _buy_to_confirm(app, uid, toggle_bonus=toggle_bonus)
    return await app.handle(_ev(uid, callback="confirm"))


def _flat(message: OutMessage) -> list[Btn]:
    if not message.inline:
        return []
    return [button for row in message.inline for button in row]


def _buttons(message: OutMessage, text: str) -> bool:
    return text in _button_texts(message)


def _button_texts(message: OutMessage) -> list[str]:
    return [button.text for button in _flat(message)]


class _EmptyProvider(PaymentProvider):
    code = "empty"

    async def available_methods(self, *, amount, currency, asset, network):
        del currency, asset, network
        return MethodList(
            offers=[
                MethodOffer(self.code, "card", "Карта", "card", Decimal("1000"), Decimal("30000"), upstream_method="card")
            ]
        )

    async def issue(self, deal):
        del deal
        raise RequisiteNotReady("empty")

    def parse_webhook(self, body, headers):
        del body, headers
        raise InvalidSignature("unused")
