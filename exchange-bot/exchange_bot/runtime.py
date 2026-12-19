from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from exchange_bot.config import Settings
from exchange_bot.db import Database
from exchange_bot.payout.manual import ManualSettlement
from exchange_bot.remote_config import fetch_remote_settings
from exchange_bot.service import ExchangeApp
from exchange_bot.telegram_bot import register_handlers, send_messages
from exchange_bot.profile import DESCRIPTION, SHORT_DESCRIPTION
from exchange_bot.web import start_web
from exchange_bot.wiring import build_router, build_settlement

log = logging.getLogger(__name__)


async def _settings_with_token() -> Settings:
    while True:
        settings = Settings.from_env()
        remote = await fetch_remote_settings()
        if remote:
            settings = settings.apply_remote(remote)
        if settings.bot_token:
            return settings
        url = os.getenv("EXCHANGE_SETTINGS_URL", "").strip()
        key = os.getenv("EXCHANGE_SETTINGS_KEY", "").strip()
        if not url or not key:
            log.error(
                "Бот молчит: нет токена Telegram и не заданы EXCHANGE_SETTINGS_URL или EXCHANGE_SETTINGS_KEY"
            )
        else:
            log.warning(
                "Токен из кабинета ещё не прочитан. Проверьте, что он сохранён и EXCHANGE_BOT_API_KEY совпадает. Повтор через 15 с."
            )
        await asyncio.sleep(15)


async def run() -> None:
    settings = await _settings_with_token()
    settings.ensure_database_dir()
    db = Database(settings.database_path)
    await db.connect()
    try:
        settlement = build_settlement(settings)
    except SystemExit as exc:
        log.error("payout setup failed (%s), queue stays manual", exc)
        settlement = ManualSettlement()
    app = ExchangeApp(db, build_router(settings), settings, settlement=settlement)

    from aiogram import Bot, Dispatcher
    from aiogram.client.default import DefaultBotProperties
    from aiogram.enums import ParseMode

    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dispatcher = Dispatcher()
    register_handlers(dispatcher, app, bot)
    await _rename(bot, settings.brand)
    await _describe(bot)

    async def notify(messages):
        await send_messages(bot, messages)

    async def refresh() -> None:
        current = settings
        while True:
            await asyncio.sleep(30)
            payload = await fetch_remote_settings()
            if not payload:
                continue
            try:
                fresh = Settings.from_env().apply_remote(payload)
            except Exception:
                log.exception("exchange settings were rejected")
                continue
            if not fresh.bot_token:
                continue
            if fresh.bot_token != current.bot_token:
                log.warning("Токен Telegram изменился, перезапускаю опрос")
                await dispatcher.stop_polling()
                return
            app.settings = fresh
            try:
                app.providers = build_router(fresh)
                app.settlement = build_settlement(fresh)
            except SystemExit as exc:
                log.error("payout setup failed (%s), previous payout mode stays", exc)
            if fresh.brand != current.brand:
                await _rename(bot, fresh.brand)
            current = fresh

    runner = await start_web(app, settings, notify)
    refresher = asyncio.create_task(refresh())
    log.info("exchange bot polling started, brand=%s", settings.brand)
    try:
        await dispatcher.start_polling(bot)
    finally:
        refresher.cancel()
        await runner.cleanup()
        await bot.session.close()
        await db.close()


_AVATAR = Path(__file__).resolve().parent.parent / "assets" / "avatar.png"


async def _rename(bot, brand: str) -> None:
    if not brand:
        return
    try:
        await bot.set_my_name(name=brand)
    except Exception:
        log.exception("could not rename the bot")


async def _describe(bot) -> None:
    try:
        await bot.set_my_short_description(short_description=SHORT_DESCRIPTION, language_code="ru")
        await bot.set_my_description(description=DESCRIPTION, language_code="ru")
    except Exception:
        log.exception("could not set the bot description")
    setter = getattr(bot, "set_my_profile_photo", None)
    if setter is None or not _AVATAR.is_file():
        return
    try:
        from aiogram.types import BufferedInputFile

        photo = BufferedInputFile(_AVATAR.read_bytes(), filename="avatar.png")
        try:
            from aiogram.types import InputProfilePhotoStatic

            photo = InputProfilePhotoStatic(photo=photo)
        except ImportError:
            pass
        await setter(photo=photo)
    except Exception:
        log.exception("could not set the bot avatar")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass
    asyncio.run(run())
