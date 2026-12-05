"""Telegram *user* client that can see other bots (Mel Transaction Bot).

Bot API cannot receive another bot's messages. A user account can. This process
logs in as that user, watches merchant groups, and POSTs the same
process_message/ payload as appealbot/bot.py.

It never writes ticket text into a provider chat. The backend already strips
counterparty names before forwarding.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
import time

import requests
from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl.types import DocumentAttributeFilename, MessageMediaDocument, MessageMediaPhoto

from ticket_detect import (
    env_flag,
    generic_receipt_name,
    inline_button_action,
    attachment_is_ticket_file,
    is_receipt_document,
    looks_like_ticket,
    looks_like_ticket_document,
    parse_int_ids,
    parse_usernames,
    should_watch_sender,
)

# Aggrepay DISPUT: receipt is often a bare URL (jpg/pdf), not Telegram media.
_RECEIPT_URL_RE = re.compile(
    r"https?://[^\s<>\"')\]]+?(?:"
    r"\.(?:pdf|jpe?g|png|webp|gif|heic)"
    r"|ary\.pay-s3m\.xyz"
    r"|et-storage"
    r")[^\s<>\"')\]]*",
    re.IGNORECASE,
)

BACKEND_URL = os.getenv("BACKEND_URL", "http://app:8080/api/v1/bot/appeals")
TGBOT_TOKEN = os.getenv("TGBOT_TOKEN", "")
TELEGRAM_API_ID = (os.getenv("TELEGRAM_API_ID") or "").strip()
TELEGRAM_API_HASH = (os.getenv("TELEGRAM_API_HASH") or "").strip()
TELEGRAM_SESSION_STRING = (os.getenv("TELEGRAM_SESSION_STRING") or "").strip()
WATCH_CHAT_IDS = parse_int_ids(os.getenv("USERBOT_WATCH_CHAT_IDS") or "")
SOURCE_USERNAMES = parse_usernames(os.getenv("USERBOT_SOURCE_USERNAMES") or "")
# Mostbet CX<>Avapay_Op: appeals come from human CSSUP* agents, not bots.
# Default on so Melbet bots + Mostbet humans both work; content filters drop chatter.
ALLOW_HUMANS = env_flag(os.getenv("USERBOT_ALLOW_HUMANS", "1"))
CLICK_INLINE = env_flag(os.getenv("USERBOT_CLICK_INLINE"))
CLICK_POLL_SEC = max(5, int((os.getenv("USERBOT_CLICK_POLL_SEC") or "8").strip() or "8"))
PENDING_TICKET_TTL_SEC = 15 * 60
MEDIA_GROUP_FLUSH_SEC = float(os.getenv("APPEAL_MEDIA_GROUP_FLUSH_SEC", "1.8"))

HEADERS = {"Authorization": f"Token {TGBOT_TOKEN}"}
CHAT_ROLE_TTL_SEC = 5 * 60
_CHAT_ROLES: dict[int, tuple[str, float]] = {}
_MEDIA_ALBUMS: dict[str, dict] = {}
_MEDIA_ALBUMS_LOCK = threading.Lock()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("appeal-userbot")


def _api_json(response: requests.Response) -> dict:
    try:
        payload = response.json()
        if isinstance(payload, dict):
            return payload
    except ValueError:
        pass
    body = (response.text or "")[:300]
    logger.error("API non-JSON response %s: %s", response.status_code, body)
    return {"ok": False, "message": f"Ошибка API ({response.status_code})"}


def backend_chat_role(chat_id: int) -> str:
    now = time.time()
    cached = _CHAT_ROLES.get(chat_id)
    if cached and now - cached[1] < CHAT_ROLE_TTL_SEC:
        return cached[0]
    role = "unknown"
    try:
        response = requests.post(
            f"{BACKEND_URL}/chat_role/",
            json={"chat_id": chat_id},
            headers=HEADERS,
            timeout=15,
        )
        payload = _api_json(response)
        if payload.get("ok"):
            role = (payload.get("role") or "unknown").strip().lower() or "unknown"
    except requests.RequestException:
        logger.warning("chat_role lookup failed chat_id=%s", chat_id, exc_info=True)
    _CHAT_ROLES[chat_id] = (role, now)
    return role


def backend_process_message(
    chat_id: int,
    message_id: int,
    text: str,
    file_bytes: bytes,
    filename: str,
    ticket_file_bytes: bytes | None = None,
) -> dict:
    files = {}
    upload_name = generic_receipt_name(filename, file_bytes) if file_bytes else (filename or "receipt.bin")
    if file_bytes:
        files["file"] = (upload_name or "receipt.bin", file_bytes)
    if ticket_file_bytes:
        files["ticket_file"] = ("ticket.pdf", ticket_file_bytes)
    merged_text = (text or "").strip()
    original = (filename or "").strip()
    if original and original not in merged_text and not original.startswith("receipt."):
        merged_text = f"{merged_text}\n{original}".strip() if merged_text else original
    data = {
        "chat_id": str(chat_id),
        "message_id": str(message_id),
        "text": merged_text,
        "original_filename": original,
    }
    url = f"{BACKEND_URL}/process_message/"
    if files:
        response = requests.post(url, data=data, files=files, headers=HEADERS, timeout=60)
    else:
        response = requests.post(url, data=data, headers=HEADERS, timeout=60)
    payload = _api_json(response)
    payload.setdefault("recognized", False)
    payload.setdefault("outcome", "rejected")
    return payload


def backend_pending_inline_clicks() -> list[dict]:
    response = requests.get(
        f"{BACKEND_URL}/pending_inline_clicks/",
        headers=HEADERS,
        timeout=15,
    )
    payload = _api_json(response)
    items = payload.get("items") or []
    return [item for item in items if isinstance(item, dict)]


def backend_mark_inline_clicked(appeal_id: str) -> None:
    requests.post(
        f"{BACKEND_URL}/mark_inline_clicked/",
        json={"id": appeal_id},
        headers=HEADERS,
        timeout=15,
    )


def _skip_chat(chat_id: int) -> bool:
    if WATCH_CHAT_IDS and chat_id not in WATCH_CHAT_IDS:
        # Silent drops look like «мониторинг не видит» (Aggrepay DISPUT / new groups).
        logger.warning(
            "skip chat_id=%s — not in USERBOT_WATCH_CHAT_IDS=%s",
            chat_id,
            sorted(WATCH_CHAT_IDS),
        )
        return True
    role = backend_chat_role(chat_id)
    if role == "provider":
        logger.info("ignore provider chat_id=%s", chat_id)
        return True
    if role == "unknown":
        logger.warning(
            "chat_id=%s role=unknown — сделайте /init <counterparty uuid> в этом чате "
            "(иначе process_message вернёт skip без реакции)",
            chat_id,
        )
    return False


async def _enqueue_media_group(message, client: TelegramClient) -> bool:
    """Buffer album items. Returns True when caller should process this message now."""
    media_group_id = getattr(message, "grouped_id", None)
    if not media_group_id:
        return True
    key = f"{message.chat_id}:{media_group_id}"
    with _MEDIA_ALBUMS_LOCK:
        stale = [
            album_key
            for album_key, bucket in _MEDIA_ALBUMS.items()
            if time.time() - bucket.get("ts", 0) > PENDING_TICKET_TTL_SEC
        ]
        for album_key in stale:
            old = _MEDIA_ALBUMS.pop(album_key, None)
            task = (old or {}).get("task")
            if task is not None and not task.done():
                task.cancel()
        bucket = _MEDIA_ALBUMS.get(key)
        if bucket is None:
            bucket = {"messages": [], "ts": time.time(), "task": None, "client": client}
            _MEDIA_ALBUMS[key] = bucket

            async def _delayed_flush(album_key: str = key) -> None:
                try:
                    await asyncio.sleep(MEDIA_GROUP_FLUSH_SEC)
                    await _flush_media_group(album_key)
                except asyncio.CancelledError:
                    return

            bucket["task"] = asyncio.create_task(_delayed_flush())
        bucket["messages"].append(message)
        bucket["ts"] = time.time()
        bucket["client"] = client
    return False


async def _flush_media_group(key: str) -> None:
    with _MEDIA_ALBUMS_LOCK:
        bucket = _MEDIA_ALBUMS.pop(key, None)
    if not bucket:
        return
    messages = list(bucket.get("messages") or [])
    client = bucket.get("client")
    if not messages or client is None:
        return
    messages.sort(key=lambda item: item.id)
    try:
        await _process_album(client, messages)
    except Exception:
        logger.exception("userbot media group flush failed key=%s", key)


async def _process_album(client: TelegramClient, messages) -> None:
    chat_id = messages[0].chat_id
    if chat_id is None or _skip_chat(int(chat_id)):
        return
    texts: list[str] = []
    receipt_bytes = b""
    receipt_name = ""
    ticket_bytes = None
    anchor = messages[0]
    for message in messages:
        text = (message.raw_text or "").strip()
        if text and text not in texts:
            texts.append(text)
        mime, name = _document_meta(message)
        caption = text
        data = await client.download_media(message, file=bytes) if message.media else None
        if not data:
            continue
        is_photo = isinstance(message.media, MessageMediaPhoto) or bool(getattr(message, "photo", None))
        if attachment_is_ticket_file(mime, name, caption):
            ticket_bytes = ticket_bytes or data
            continue
        if is_photo:
            receipt_bytes, receipt_name = data, generic_receipt_name(name, data)
            anchor = message
            # Prefer photos; keep scanning for ticket PDFs only.
            continue
        if not receipt_bytes and is_receipt_document(mime, name):
            # Keep original name for ID mining when present.
            receipt_bytes = data
            receipt_name = (name or "").strip() or generic_receipt_name(name, data)
            anchor = message
    combined = "\n".join(texts)
    if not looks_like_ticket(combined) and not ticket_bytes:
        return
    if not receipt_bytes and not ticket_bytes:
        return
    logger.info(
        "userbot album chat=%s messages=%s text=%r",
        chat_id,
        [m.id for m in messages],
        combined[:180],
    )
    try:
        payload = await asyncio.to_thread(
            backend_process_message,
            int(chat_id),
            int(anchor.id),
            combined,
            receipt_bytes,
            receipt_name,
            ticket_bytes,
        )
    except requests.RequestException:
        logger.exception("backend request failed")
        await _react(anchor, "👎")
        return
    await _apply_userbot_outcome(anchor, payload)


async def _apply_userbot_outcome(message, payload: dict) -> None:
    if payload.get("skip"):
        logger.warning(
            "userbot backend skip chat=%s msg=%s — чат не привязан (/init) или не merchant",
            getattr(message, "chat_id", None),
            getattr(message, "id", None),
        )
        return
    outcome = payload.get("outcome") or "rejected"
    logger.info(
        "userbot outcome chat=%s msg=%s outcome=%s ok=%s recognized=%s message=%s",
        getattr(message, "chat_id", None),
        getattr(message, "id", None),
        outcome,
        payload.get("ok"),
        payload.get("recognized"),
        (payload.get("message") or "")[:180],
    )
    if outcome == "success":
        await _react(message, "👍")
        return
    # await_id used to fall through to 👎, so a found-looking ticket was marked failed.
    if outcome in {"pending", "partial", "await_receipt", "await_id"}:
        await _react(message, "👀")
        return
    await _react(message, "👎")


def _document_meta(message) -> tuple[str, str]:
    media = message.media
    if not isinstance(media, MessageMediaDocument) or media.document is None:
        return "", ""
    mime = getattr(media.document, "mime_type", "") or ""
    name = ""
    for attr in media.document.attributes or []:
        if isinstance(attr, DocumentAttributeFilename):
            name = attr.file_name or ""
            break
    return mime, name


def _download_url_receipt(text: str) -> tuple[bytes, str]:
    match = _RECEIPT_URL_RE.search(text or "")
    if not match:
        return b"", ""
    url = match.group(0).rstrip(").,;]")
    try:
        response = requests.get(url, timeout=60)
        if response.status_code >= 400 or not response.content:
            return b"", ""
        name = url.rsplit("/", 1)[-1] or "receipt.bin"
        if "?" in name:
            name = name.split("?", 1)[0]
        return response.content, name or "receipt.bin"
    except requests.RequestException:
        logger.warning("userbot receipt url download failed", exc_info=True)
        return b"", ""


async def _download_payload(client: TelegramClient, message) -> tuple[bytes, str, bytes | None]:
    """Return (receipt_bytes, receipt_name, ticket_pdf_or_none)."""
    if not message.media:
        return b"", "", None
    mime, name = _document_meta(message)
    caption = message.raw_text or ""
    data = await client.download_media(message, file=bytes)
    if not data:
        return b"", "", None
    is_photo = isinstance(message.media, MessageMediaPhoto) or bool(getattr(message, "photo", None))
    if attachment_is_ticket_file(mime, name, caption):
        return b"", "", data
    if is_photo or is_receipt_document(mime, name):
        # Keep original filename for backend ID mining; provider side still sanitizes.
        safe = generic_receipt_name(name, data)
        return data, (name or "").strip() or safe, None
    return b"", "", None


async def _react(message, emoji: str) -> None:
    try:
        react = getattr(message, "react", None)
        if callable(react):
            await react(emoji)
            return
        from telethon.tl.functions.messages import SendReactionRequest
        from telethon.tl.types import ReactionEmoji

        await message.client(
            SendReactionRequest(
                peer=await message.get_input_chat(),
                msg_id=message.id,
                reaction=[ReactionEmoji(emoticon=emoji)],
            )
        )
    except Exception as exc:
        logger.warning("userbot react failed msg=%s: %s", message.id, exc)


async def _click_inline(client: TelegramClient, chat_id: int, message_id: int, approved: bool) -> str:
    want = "approve" if approved else "reject"
    try:
        message = await client.get_messages(chat_id, ids=message_id)
    except Exception:
        logger.warning("get_messages failed chat=%s msg=%s", chat_id, message_id, exc_info=True)
        return "error"
    if not message:
        return "no_button"
    markup = getattr(message, "reply_markup", None)
    rows = getattr(markup, "rows", None) or []
    for row in rows:
        for button in getattr(row, "buttons", None) or []:
            action = inline_button_action(getattr(button, "text", "") or "")
            if action != want:
                continue
            try:
                await message.click(text=button.text)
                logger.info("clicked %s on chat=%s msg=%s", want, chat_id, message_id)
                return "clicked"
            except Exception:
                logger.warning("click failed chat=%s msg=%s", chat_id, message_id, exc_info=True)
                return "error"
    return "no_button"


def _configured() -> bool:
    if not TELEGRAM_API_ID or not TELEGRAM_API_HASH or not TELEGRAM_SESSION_STRING:
        return False
    try:
        int(TELEGRAM_API_ID)
    except ValueError:
        return False
    return True


async def _on_new_message(event: events.NewMessage.Event, client: TelegramClient) -> None:
    message = event.message
    if message is None:
        return
    chat_id = event.chat_id
    if chat_id is None or _skip_chat(int(chat_id)):
        return

    sender = await event.get_sender()
    username = (getattr(sender, "username", None) or "") if sender else ""
    is_bot = bool(getattr(sender, "bot", False)) if sender else False
    if not should_watch_sender(
        is_self=bool(event.out),
        is_bot=is_bot,
        username=username,
        allowed_usernames=SOURCE_USERNAMES,
        allow_humans=ALLOW_HUMANS,
    ):
        logger.info(
            "skip sender chat=%s msg=%s from=%s bot=%s allow_humans=%s",
            chat_id,
            message.id,
            username or "?",
            is_bot,
            ALLOW_HUMANS,
        )
        return

    text = (message.raw_text or "").strip()
    mime, name = _document_meta(message)
    has_media = bool(message.media)
    # Albums: buffer even when caption is only on a later item.
    if getattr(message, "grouped_id", None):
        if not has_media and not looks_like_ticket(text):
            return
        if not await _enqueue_media_group(message, client):
            return
    elif not looks_like_ticket(text) and not looks_like_ticket_document(mime, name, text):
        return

    logger.info(
        "userbot ingest chat=%s msg=%s from=%s bot=%s text=%r",
        chat_id,
        message.id,
        username or "?",
        is_bot,
        text[:180],
    )
    file_bytes, filename, ticket_bytes = await _download_payload(client, message)
    if not file_bytes:
        url_bytes, url_name = await asyncio.to_thread(_download_url_receipt, text)
        if url_bytes:
            file_bytes, filename = url_bytes, url_name
    if not file_bytes and not ticket_bytes and not looks_like_ticket(text):
        return
    try:
        payload = await asyncio.to_thread(
            backend_process_message,
            int(chat_id),
            int(message.id),
            text,
            file_bytes,
            filename,
            ticket_bytes,
        )
    except requests.RequestException:
        logger.exception("backend request failed")
        await _react(message, "👎")
        return

    await _apply_userbot_outcome(message, payload)


async def _click_loop(client: TelegramClient) -> None:
    while True:
        await asyncio.sleep(CLICK_POLL_SEC)
        if not CLICK_INLINE:
            continue
        try:
            items = await asyncio.to_thread(backend_pending_inline_clicks)
        except requests.RequestException:
            logger.warning("pending_inline_clicks failed", exc_info=True)
            continue
        for item in items:
            appeal_id = str(item.get("id") or "")
            chat_id = item.get("chat_id")
            message_id = item.get("message_id")
            approved = bool(item.get("approved"))
            if not appeal_id or chat_id is None or message_id is None:
                continue
            result = await _click_inline(client, int(chat_id), int(message_id), approved)
            if result in {"clicked", "no_button"}:
                try:
                    await asyncio.to_thread(backend_mark_inline_clicked, appeal_id)
                except requests.RequestException:
                    logger.warning("mark_inline_clicked failed id=%s", appeal_id, exc_info=True)


async def run() -> None:
    if not _configured():
        raise SystemExit(
            "Appeal userbot is not configured. Set TELEGRAM_API_ID, TELEGRAM_API_HASH, "
            "TELEGRAM_SESSION_STRING (see appealbot/USERBOT.txt)"
        )
    if not TGBOT_TOKEN:
        logger.warning("TGBOT_TOKEN is empty — API calls will fail")

    client = TelegramClient(
        StringSession(TELEGRAM_SESSION_STRING),
        int(TELEGRAM_API_ID),
        TELEGRAM_API_HASH,
    )

    @client.on(events.NewMessage(incoming=True))
    async def handler(event: events.NewMessage.Event) -> None:
        try:
            await _on_new_message(event, client)
        except Exception:
            logger.exception("userbot handler failed")

    await client.start()
    me = await client.get_me()
    logger.info(
        "Appeal userbot started as id=%s username=%s backend=%s watch_chats=%s sources=%s "
        "allow_humans=%s click_inline=%s",
        me.id,
        getattr(me, "username", None) or "",
        BACKEND_URL,
        sorted(WATCH_CHAT_IDS) or "any-non-provider",
        sorted(SOURCE_USERNAMES) or ("any-sender" if ALLOW_HUMANS else "any-bot"),
        ALLOW_HUMANS,
        CLICK_INLINE,
    )
    click_task = asyncio.create_task(_click_loop(client))
    try:
        await client.run_until_disconnected()
    finally:
        click_task.cancel()


if __name__ == "__main__":
    asyncio.run(run())
