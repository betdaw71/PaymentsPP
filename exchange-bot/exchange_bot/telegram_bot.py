from __future__ import annotations

import logging

from exchange_bot.buttons import (
    BTN_CABINET,
    BTN_CONTACTS,
    BTN_EXCHANGE,
    BTN_HELP,
    BTN_HISTORY,
    BTN_PARTNERS,
    BTN_QR,
    BTN_VPN,
)
from exchange_bot.models import Btn, InEvent, OutMessage
from exchange_bot.service import ExchangeApp

log = logging.getLogger(__name__)


def register_handlers(dispatcher, app: ExchangeApp, bot) -> None:
    from aiogram import F
    from aiogram.types import CallbackQuery, Message

    @dispatcher.message(F.text)
    async def on_text(message: Message) -> None:
        text = message.text or ""
        payload = None
        if text.startswith("/start"):
            parts = text.split(maxsplit=1)
            payload = parts[1].strip() if len(parts) > 1 else ""
            if payload == "":
                payload = None
        await _deliver(
            bot,
            await app.handle(
                InEvent(
                    user_id=message.from_user.id,
                    chat_id=message.chat.id,
                    username=message.from_user.username,
                    text=text,
                    start_payload=payload,
                )
            ),
        )

    @dispatcher.callback_query()
    async def on_callback(query: CallbackQuery) -> None:
        await query.answer()
        if query.message is None or query.from_user is None:
            return
        await _deliver(
            bot,
            await app.handle(
                InEvent(
                    user_id=query.from_user.id,
                    chat_id=query.message.chat.id,
                    username=query.from_user.username,
                    callback=query.data,
                )
            ),
        )


def reply_menu():
    from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_VPN)],
            [KeyboardButton(text=BTN_EXCHANGE), KeyboardButton(text=BTN_CONTACTS)],
            [KeyboardButton(text=BTN_HISTORY), KeyboardButton(text=BTN_CABINET)],
            [KeyboardButton(text=BTN_PARTNERS), KeyboardButton(text=BTN_HELP)],
            [KeyboardButton(text=BTN_QR)],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


def inline_markup(rows: list[list[Btn]] | None):
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    if not rows:
        return None
    keyboard = []
    for row in rows:
        buttons = []
        for button in row:
            if button.url:
                buttons.append(InlineKeyboardButton(text=button.text, url=button.url))
            else:
                buttons.append(InlineKeyboardButton(text=button.text, callback_data=button.data or "noop"))
        keyboard.append(buttons)
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


async def send_messages(bot, messages: list[OutMessage]) -> None:
    await _deliver(bot, messages)


async def _deliver(bot, messages: list[OutMessage]) -> None:
    for message in messages:
        markup = inline_markup(message.inline)
        if markup is None and message.show_menu:
            markup = reply_menu()
        try:
            if message.image:
                caption = message.text if len(message.text) <= 1024 else None
                try:
                    photo = await _photo_source(message.image)
                    await bot.send_photo(
                        message.chat_id,
                        photo,
                        caption=caption,
                        reply_markup=markup if caption is not None else None,
                    )
                    if caption is None:
                        await bot.send_message(message.chat_id, message.text, reply_markup=markup)
                    continue
                except Exception:
                    log.exception("failed to send photo to %s", message.chat_id)
            await bot.send_message(message.chat_id, message.text, reply_markup=markup)
        except Exception:
            log.exception("failed to send message to %s", message.chat_id)


async def _photo_source(image: str):
    if not image.startswith("http"):
        return image
    import aiohttp
    from aiogram.types import BufferedInputFile

    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(image) as response:
            if response.status != 200:
                raise RuntimeError(f"banner status {response.status}")
            data = await response.read()
    return BufferedInputFile(data, filename="banner.png")
