from __future__ import annotations

import asyncio
import logging

from exchange_bot.config import Settings
from exchange_bot.db import Database
from exchange_bot.service import ExchangeApp
from exchange_bot.telegram_bot import register_handlers, send_messages
from exchange_bot.web import start_web
from exchange_bot.wiring import build_router, build_settlement

log = logging.getLogger(__name__)


async def run() -> None:
    settings = Settings.from_env()
    if not settings.bot_token:
        raise SystemExit("Задайте BOT_TOKEN")
    settings.ensure_database_dir()
    db = Database(settings.database_path)
    await db.connect()
    app = ExchangeApp(db, build_router(settings), settings, settlement=build_settlement(settings))

    from aiogram import Bot, Dispatcher
    from aiogram.client.default import DefaultBotProperties
    from aiogram.enums import ParseMode

    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dispatcher = Dispatcher()
    register_handlers(dispatcher, app, bot)

    async def notify(messages):
        await send_messages(bot, messages)

    runner = await start_web(app, settings, notify)
    log.info("exchange bot polling started, brand=%s", settings.brand)
    try:
        await dispatcher.start_polling(bot)
    finally:
        await runner.cleanup()
        await bot.session.close()
        await db.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass
    asyncio.run(run())
