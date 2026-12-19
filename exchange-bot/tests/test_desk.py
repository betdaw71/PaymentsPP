from __future__ import annotations

import asyncio
from pathlib import Path

from exchange_bot.config import Settings
from exchange_bot.db import Database
from exchange_bot.models import InEvent
from exchange_bot.providers.router import ProviderRouter
from exchange_bot.service import ExchangeApp
from exchange_bot.wiring import build_router


def test_remote_settings_keep_existing_token_and_override_copy():
    settings = Settings(bot_token="secret-token", brand="EXCHANGE")
    updated = settings.apply_remote(
        {
            "brand": "MY DESK",
            "bot_token": "",
            "screens": {"sell": "Особая продажа {brand}"},
            "images": {"start": "https://example.com/start.png"},
            "operator_url": "",
        }
    )
    assert updated.bot_token == "secret-token"
    assert updated.brand == "MY DESK"
    assert updated.screens["sell"] == "Особая продажа {brand}"
    assert updated.images["start"].endswith("start.png")
    assert updated.operator_url == ""
    assert "secret-token" not in repr(updated)
    renamed = settings.apply_remote({"bot_username": "exchange_bot"})
    assert renamed.bot_username == "rubix_exchange_bot"
    kept = settings.apply_remote({"bot_username": "@custom_bot"})
    assert kept.bot_username == "custom_bot"


def test_screen_override_and_disabled_method(tmp_path: Path):
    asyncio.run(_screen_override_and_disabled_method(tmp_path))


async def _screen_override_and_disabled_method(tmp_path: Path):
    settings = Settings(
        database_path=str(tmp_path / "desk.sqlite3"),
        brand="EXCHANGE",
        operator_url="https://t.me/operator",
        method_catalog=(
            {
                "code": "rf",
                "title": "Карта для теста",
                "kind": "card",
                "min": "1000",
                "max": "30000",
                "enabled": True,
                "banks": [],
            },
            {
                "code": "banks",
                "title": "Сбер|ВТБ",
                "kind": "bank_group",
                "min": "1000",
                "max": "30000",
                "enabled": False,
                "banks": ["ВТБ"],
            },
        ),
        screens={"sell": "Особая продажа через оператора"},
        images={"exchange": "https://example.com/exchange.png"},
    )
    db = Database(settings.database_path)
    await db.connect()
    app = ExchangeApp(db, build_router(settings), settings)
    await app.handle(InEvent(user_id=4, chat_id=4, text="/start"))
    opened = await app.handle(InEvent(user_id=4, chat_id=4, text="🔄 Обмен"))
    assert opened[-1].image == "https://example.com/exchange.png"
    sell = await app.handle(InEvent(user_id=4, chat_id=4, callback="op:sell"))
    assert sell[-1].text == "Особая продажа через оператора"
    await app.handle(InEvent(user_id=4, chat_id=4, text="🔄 Обмен"))
    await app.handle(InEvent(user_id=4, chat_id=4, callback="op:buy"))
    await app.handle(InEvent(user_id=4, chat_id=4, callback="cur:USDT"))
    quoted = await app.handle(InEvent(user_id=4, chat_id=4, text="5000"))
    assert "Укажите кошелек" in quoted[-1].text
    methods = await app.handle(InEvent(user_id=4, chat_id=4, text="TS5uJhkh8VoSw1gWCWy2o7s6a3bKapK97d"))
    assert "Карта для теста" in methods[-1].text
    assert "ВТБ" not in methods[-1].text
    router = app.providers
    assert isinstance(router, ProviderRouter)
    await db.close()


def test_wallet_key_is_preferred_for_tron_mode():
    settings = Settings(payout_mode="tron", tron_private_key="aa" * 32, wallet_keys={"USDT|TRC20": "bb" * 32})
    from exchange_bot.wiring import build_settlement

    settlement = build_settlement(settings)
    gateway = settlement.gateways[("USDT", "TRC20")]
    assert gateway._private_key == "bb" * 32
    assert "bb" * 32 not in repr(settings)
