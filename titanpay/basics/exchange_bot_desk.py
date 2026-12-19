"""Настройки обменного бота для кабинета главы поддержки.

Секреты шифруются перед записью в базу. В ответ кабинету уходит только признак
«ключ задан» и последние символы. Полные ключи получает сам бот по отдельному
запросу с сервисным ключом.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from decimal import Decimal, InvalidOperation

IMAGE_KEYS = ("start", "exchange", "contacts", "cabinet", "partners", "help", "qr", "vpn", "payment")

SECRET_FIELDS = (
    "bot_token",
    "titanpay_token",
    "titanpay_private_key",
    "payout_token",
    "payout_webhook_secret",
    "tron_private_key",
    "tron_api_key",
)

# Кабинет говорит AvaPay. В базе остаются прежние ключи, чтобы уже сохранённый токен не пропал.
PUBLIC_NAMES = {
    "avapay_token": "titanpay_token",
    "avapay_private_key": "titanpay_private_key",
    "avapay_base_url": "titanpay_base_url",
    "avapay_gate": "titanpay_gate",
    "avapay_currency": "titanpay_currency",
    "avapay_callback_url": "titanpay_callback_url",
    "avapay_ftd": "titanpay_ftd",
}

CONTACT_KEYS = (
    "operator_url",
    "manager_url",
    "chat_admin_url",
    "channel_url",
    "reviews_url",
    "chat_url",
    "rules_url",
    "vpn_url",
)

PAYOUT_MODES = ("manual", "sandbox", "http", "tron")
METHOD_KINDS = ("card", "phone", "sbp", "cross_border", "qr", "bank_group", "other")

DEFAULT_RATES = {
    "BTC": "8500000",
    "LTC": "7500",
    "ETH": "320000",
    "SOL": "14000",
    "USDT": "82.43",
}

DEFAULT_METHODS = (
    {
        "code": "rf",
        "title": "🇷🇺 РФ реквизиты 🇷🇺",
        "kind": "card",
        "min": "1000",
        "max": "30000",
        "payment_system": "",
        "banks": [],
        "enabled": True,
    },
    {
        "code": "cross_border",
        "title": "💱 Трансграничный перевод 💱",
        "kind": "cross_border",
        "min": "1000",
        "max": "30000",
        "payment_system": "",
        "banks": [],
        "enabled": True,
    },
    {
        "code": "cross_border_link",
        "title": "Трансграничный перевод (Оплата по ссылке)",
        "kind": "qr",
        "min": "1000",
        "max": "30000",
        "payment_system": "",
        "banks": [],
        "enabled": True,
    },
    {
        "code": "banks",
        "title": "⚡ Сбер|Альфа|Т-банк|ВТБ (100%) ⚡",
        "kind": "bank_group",
        "min": "1000",
        "max": "30000",
        "payment_system": "",
        "banks": ["Сбербанк", "Альфа-Банк", "Т-банк", "ВТБ"],
        "enabled": True,
    },
    {
        "code": "card_high",
        "title": "Карта от 20 000",
        "kind": "card",
        "min": "20000",
        "max": "300000",
        "payment_system": "",
        "banks": [],
        "enabled": True,
    },
)

DEFAULT_WALLETS = (
    {"asset": "USDT", "network": "TRC20", "address": "", "enabled": True},
    {"asset": "BTC", "network": "BTC", "address": "", "enabled": False},
    {"asset": "ETH", "network": "ERC20", "address": "", "enabled": False},
    {"asset": "LTC", "network": "LTC", "address": "", "enabled": False},
    {"asset": "SOL", "network": "SOL", "address": "", "enabled": False},
)

def _public_brand(value) -> str:
    brand = str(value or "").strip()
    if brand.upper() in ("", "EXCHANGE"):
        return "Rubix"
    return brand


def _public_username(value) -> str:
    name = str(value or "").strip().lstrip("@")
    if name.lower() in ("", "exchange_bot", "rubix_bot"):
        return "rubix_exchange_bot"
    return name


SCREENS = (
    {
        "key": "start",
        "title": "Старт",
        "placeholders": ["brand"],
        "text": (
            "<b>{brand}</b>\nОбмен валюты 24/7!\n"
            "/start — перезапуск бота.\n\n"
            "Выберите раздел в меню снизу.\n"
            "«Обмен» — купить криптовалюту за рубли.\n"
            "Продажа криптовалюты идёт через оператора."
        ),
    },
    {
        "key": "exchange",
        "title": "Выбор операции",
        "placeholders": ["brand"],
        "text": "<b>{brand}</b>\nОбмен валюты 24/7\n\nКакую операцию Вы хотите совершить?",
    },
    {
        "key": "sell",
        "title": "Продажа",
        "placeholders": ["brand"],
        "text": "Чтобы продать криптовалюту, напишите нашему оператору",
    },
    {
        "key": "amount",
        "title": "Сумма",
        "placeholders": ["label", "rub_min", "rub_max", "asset", "crypto_min", "crypto_max"],
        "text": (
            "Ваша заявка:\n\n"
            "Операция: Покупка\n"
            "Валюта: {label}\n\n"
            "🔹 Введите сумму в Рублях!\n"
            "от {rub_min} Рублей\n"
            "до {rub_max} Рублей\n\n"
            "🔸 Или введите сумму в {asset}!\n"
            "от {crypto_min} {asset}\n"
            "до {crypto_max} {asset}"
        ),
    },
    {
        "key": "wallet",
        "title": "Кошелёк",
        "placeholders": ["label", "crypto", "asset"],
        "text": "Ваша заявка:\n\nОперация: Покупка\nВалюта: {label}\nКол-во: {crypto} {asset}\n\n🔸 Укажите кошелек!",
    },
    {
        "key": "methods",
        "title": "Методы оплаты",
        "placeholders": ["methods", "limits_note"],
        "text": (
            "🔸 Для оплаты по Вашей заявке на данный момент доступны следующие методы оплаты:\n\n"
            "{methods}\n\n"
            "Уведомляем, что для каждого метода предусмотрен свой лимит по сумме.\n"
            "{limits_note}"
        ),
    },
    {
        "key": "confirm",
        "title": "Подтверждение",
        "placeholders": ["label", "crypto", "asset", "method", "wallet", "bonus_line"],
        "text": (
            "👀 Проверьте и подтвердите Ваши данные!\n\n"
            "Ваша заявка:\n\n"
            "Операция: Покупка\n"
            "Валюта: {label}\n"
            "Кол-во: {crypto} {asset}\n"
            "Способ оплаты: {method}\n"
            "Кошелек: <code>{wallet}</code>\n"
            "{bonus_line}\n"
            "📍 Используйте «Бонусы»\n"
            "✅ Чтобы продолжить, нажмите «Подтвердить»\n"
            "🔄 Если вы допустили ошибку, нажмите «Заново»\n\n"
            "❗ Нажав кнопку «Подтвердить», Вы автоматически соглашаетесь с условиями сделки!"
        ),
    },
    {
        "key": "matching",
        "title": "Подбор реквизитов",
        "placeholders": ["order_no", "crypto", "asset", "method", "wallet"],
        "text": (
            "Ваша заявка: №{order_no}\n\n"
            "⚠️ Подбираем для Вас реквизиты, они появятся здесь!\n"
            "Мы пришлем дополнительное уведомление!\n\n"
            "Вы получите: {crypto} {asset}\n"
            "Способ оплаты: {method}\n"
            "Ваш кошелек: <code>{wallet}</code>\n\n"
            "❌ Если Вы хотите отменить заявку, нажмите «Отмена»!"
        ),
    },
    {
        "key": "payment",
        "title": "Реквизиты на оплату",
        "placeholders": ["brand", "pay_amount", "ttl", "extra", "bank", "recipient", "requisites", "crypto", "asset", "method", "wallet", "order_no"],
        "text": (
            "🔴 <b>НЕВЕРНАЯ / НЕСВОЕВРЕМЕННАЯ ОПЛАТА ВЛЕЧЕТ ЗА СОБОЙ НЕОБРАТИМУЮ ПОТЕРЮ СРЕДСТВ!</b>\n"
            "{extra}\n"
            "⚠️ Для завершения сделки оплатите <b>{pay_amount} RUB</b> в течение <b>{ttl} минут</b> "
            "на счёт {brand}:\n\n"
            "Банк: {bank}\n"
            "Получатель: {recipient}\n"
            "{requisites}\n\n"
            "Вы получите: {crypto} {asset}\n"
            "Способ оплаты: {method}\n"
            "Ваш кошелек: <code>{wallet}</code>\n\n"
            "Заявка №{order_no}\n\n"
            "✅ После оплаты нажмите «Я оплатил» и ожидайте ответ от бота!\n"
            "❌ Если Вы хотите отменить заявку, нажмите «Отмена»!"
        ),
    },
    {
        "key": "user_paid",
        "title": "Клиент нажал «Я оплатил»",
        "placeholders": ["order_no"],
        "text": (
            "Заявка №{order_no}: отметку «Я оплатил» приняли.\n"
            "Ожидаем подтверждение от платёжного провайдера. Криптовалюта уйдёт на кошелёк после него."
        ),
    },
    {
        "key": "payout_done",
        "title": "Монета отправлена",
        "placeholders": ["order_no", "crypto", "asset", "txid"],
        "text": "Заявка №{order_no} исполнена.\nНа кошелёк отправлено {crypto} {asset}.\nTx: <code>{txid}</code>",
    },
    {
        "key": "payout_pending",
        "title": "Отправка запущена",
        "placeholders": ["order_no", "crypto", "asset", "wallet"],
        "text": (
            "Оплата по заявке №{order_no} получена.\n"
            "Отправка {crypto} {asset} на <code>{wallet}</code> уже запущена. "
            "Хеш транзакции придёт следующим сообщением."
        ),
    },
    {
        "key": "payout_failed",
        "title": "Автоотправка не прошла",
        "placeholders": ["order_no", "crypto", "asset"],
        "text": (
            "Оплата по заявке №{order_no} получена.\n"
            "Автоматическая отправка {crypto} {asset} не прошла. "
            "Оператор отправит перевод вручную, повторно платить не нужно."
        ),
    },
    {
        "key": "cancel_question",
        "title": "Причина отмены",
        "placeholders": [],
        "text": "По какой причине решили отменить заявку?",
    },
    {
        "key": "cancelled",
        "title": "Заявка отменена",
        "placeholders": [],
        "text": (
            "❌ Вы самостоятельно отменили данную заявку!\n\n"
            "✅ Чтобы создать новую, выберите нужную валюту из предложенных ниже "
            "или нажмите «Обмен» в меню снизу!"
        ),
    },
    {
        "key": "contacts",
        "title": "Контакты",
        "placeholders": [],
        "text": (
            "🙏 Пожалуйста, обращайтесь к сотрудникам, которые компетентны в ваших вопросах!\n\n"
            "💰 <b>Оператор</b> — обмен и выплаты: заявки, оплата, комиссии, бонусы, "
            "а также работа автоматического бота.\n\n"
            "🤝 <b>Менеджер</b> — реклама, акции, скидки, предложения о сотрудничестве, "
            "вопросы по недавним изменениям в сервисе и жалобам на работу.\n\n"
            "🎮 <b>Администратор чата</b> — розыгрыши, правила чата, жалобы на участников "
            "и доступ к чату."
        ),
    },
    {
        "key": "cabinet",
        "title": "Личный кабинет",
        "placeholders": ["brand", "referral_percent", "bonus", "balance", "invited", "link"],
        "text": (
            "🌐 Добро пожаловать!\n"
            "В данном разделе хранится информация по Вашим активам в сервисе <b>{brand}</b>\n\n"
            "Чтобы получить бонусы, нужно выполнить несколько простых шагов:\n\n"
            "✅ Поделиться с другом Вашей уникальной реферальной ссылкой\n"
            "(Ваша ссылка снизу)\n\n"
            "✅ Приглашённый друг должен совершить обмен через бота, перейдя строго по Вашей ссылке\n\n"
            "✅ Вам будет начислено до {referral_percent}% в бонусах "
            "от суммы уплаченной комиссии Вашего приглашённого друга. "
            "Бонусы отображаются в данном разделе, а также при списании во время обмена. "
            "(1 бонус = 1 рубль)\n\n"
            "📍 Бонусы: {bonus}\n"
            "💰 Баланс: {balance}\n"
            "👥 Кол-во приглашенных: {invited}\n"
            "📄 Ваша реферальная ссылка:\n{link}"
        ),
    },
    {
        "key": "partners",
        "title": "Партнёрам",
        "placeholders": ["brand", "referral_percent", "invited", "bonus", "link"],
        "text": (
            "<b>Партнёрская программа {brand}</b>\n\n"
            "Приведите клиента по своей ссылке. После его оплаченного обмена вам начислится "
            "до {referral_percent}% от комиссии сервиса по этой сделке.\n"
            "1 бонус = 1 рубль. Бонусы можно списать при следующей покупке.\n\n"
            "Приглашено: {invited}\n"
            "Бонусы: {bonus}\n"
            "Ссылка:\n{link}"
        ),
    },
    {
        "key": "help",
        "title": "Помощь",
        "placeholders": ["brand"],
        "text": (
            "🌐 <b>{brand}</b> предоставляет инструкцию по работе бота-обменника. "
            "Ознакомьтесь с ней по кнопке «Инструкция».\n\n"
            "Вопрос по работе бота можно задать оператору."
        ),
    },
    {
        "key": "manual",
        "title": "Инструкция",
        "placeholders": [],
        "text": (
            "<b>Как купить криптовалюту</b>\n"
            "1. «Обмен» → «Купить» → валюта\n"
            "2. Сумма в рублях или в монете, в пределах лимита\n"
            "3. Адрес кошелька в нужной сети\n"
            "4. Способ оплаты из тех, что выдал провайдер\n"
            "5. «Подтвердить» и оплата строго по выданным реквизитам\n"
            "6. «Я оплатил» и ожидание подтверждения\n\n"
            "Продажа криптовалюты идёт через оператора.\n"
            "Неверный или просроченный перевод провайдер не зачисляет."
        ),
    },
    {
        "key": "qr",
        "title": "Инструкция по QR",
        "placeholders": [],
        "text": (
            "<b>Инструкция по QR-оплате</b>\n"
            "1. Откройте ссылку из заявки или отсканируйте QR в приложении банка.\n"
            "2. Проверьте сумму: она должна совпасть до копейки, включая скидку.\n"
            "3. Оплатите в отведённый срок. Старые реквизиты другой заявки не подходят.\n"
            "4. Вернитесь в бот и нажмите «Я оплатил».\n"
            "5. Дождитесь подтверждения провайдера. Только после него монета уходит на кошелёк."
        ),
    },
    {
        "key": "vpn",
        "title": "VPN",
        "placeholders": ["vpn_url"],
        "text": "Бесплатный VPN: {vpn_url}",
    },
    {
        "key": "history",
        "title": "История",
        "placeholders": [],
        "text": "Тут можно посмотреть историю ваших сделок",
    },
)

_SCREEN_TEXT = {item["key"]: item["text"].strip() for item in SCREENS}

SCALAR_TEXT = (
    "brand",
    "bot_username",
    "payout_mode",
    "payout_url",
    "tron_api_url",
    "tron_usdt_contract",
    "titanpay_base_url",
    "titanpay_gate",
    "titanpay_currency",
    "titanpay_callback_url",
    "admin_ids",
)

SCALAR_DECIMAL = (
    "rub_min",
    "rub_max",
    "commission_percent",
    "referral_percent",
    "sandbox_discount_percent",
)

SCALAR_BOOL = ("sandbox_enabled", "titanpay_ftd")


class DeskError(ValueError):
    pass


def seal(payload: dict, secret: str) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    key = hashlib.sha256(secret.encode()).digest()
    nonce = os.urandom(16)
    stream = _stream(key, nonce, len(raw))
    cipher = bytes(left ^ right for left, right in zip(raw, stream))
    mac = hmac.new(key, nonce + cipher, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(nonce + mac + cipher).decode()


def unseal(blob: str, secret: str) -> dict:
    if not blob:
        return {}
    try:
        data = base64.urlsafe_b64decode(blob.encode())
        nonce, mac, cipher = data[:16], data[16:48], data[48:]
        key = hashlib.sha256(secret.encode()).digest()
        expected = hmac.new(key, nonce + cipher, hashlib.sha256).digest()
        if not hmac.compare_digest(mac, expected):
            raise DeskError("хранилище ключей бота не расшифровалось")
        stream = _stream(key, nonce, len(cipher))
        raw = bytes(left ^ right for left, right in zip(cipher, stream))
        value = json.loads(raw.decode())
    except DeskError:
        raise
    except Exception as exc:
        raise DeskError("хранилище ключей бота повреждено") from exc
    if not isinstance(value, dict):
        raise DeskError("хранилище ключей бота повреждено")
    return value


def _stream(key: bytes, nonce: bytes, length: int) -> bytes:
    chunks = []
    produced = 0
    counter = 0
    while produced < length:
        block = hashlib.sha256(key + nonce + counter.to_bytes(8, "big")).digest()
        chunks.append(block)
        produced += len(block)
        counter += 1
    return b"".join(chunks)[:length]


def mask_secret(value: str) -> str:
    if not value:
        return ""
    tail = value[-4:] if len(value) >= 4 else value
    return f"••••{tail}"


def editor_state(config: dict, secrets: dict, image_urls: dict, updated_at: str = "") -> dict:
    config = config or {}
    secrets = secrets or {}
    contacts = {key: "" for key in CONTACT_KEYS}
    contacts.update({key: str((config.get("contacts") or {}).get(key) or "") for key in CONTACT_KEYS})
    rates = dict(DEFAULT_RATES)
    rates.update({str(key).upper(): str(value) for key, value in (config.get("rates") or {}).items()})
    methods = config["methods"] if "methods" in config else [dict(item) for item in DEFAULT_METHODS]
    wallets = _public_wallets(config, secrets)
    saved_screens = config.get("screens") or {}
    screens = []
    for item in SCREENS:
        screens.append(
            {
                "key": item["key"],
                "title": item["title"],
                "placeholders": list(item["placeholders"]),
                "text": saved_screens.get(item["key"]) or item["text"],
            }
        )
    secret_view = {}
    public_secrets = {
        "bot_token": "bot_token",
        "avapay_token": "titanpay_token",
        "avapay_private_key": "titanpay_private_key",
        "payout_token": "payout_token",
        "payout_webhook_secret": "payout_webhook_secret",
        "tron_private_key": "tron_private_key",
        "tron_api_key": "tron_api_key",
    }
    for public, stored in public_secrets.items():
        current = str(secrets.get(stored) or secrets.get(public) or "")
        secret_view[f"{public}_set"] = bool(current)
        secret_view[f"{public}_hint"] = mask_secret(current)
    return {
        "brand": _public_brand(config.get("brand")),
        "bot_username": _public_username(config.get("bot_username")),
        "rub_min": str(config.get("rub_min") or "1000"),
        "rub_max": str(config.get("rub_max") or "30000"),
        "payment_ttl_minutes": int(config.get("payment_ttl_minutes") or 15),
        "commission_percent": str(config.get("commission_percent") or "3"),
        "referral_percent": str(config.get("referral_percent") or "10"),
        "sandbox_enabled": bool(config.get("sandbox_enabled", True)),
        "sandbox_discount_percent": str(config.get("sandbox_discount_percent") or "2.6"),
        "payout_mode": config.get("payout_mode") or "manual",
        "payout_url": config.get("payout_url") or "",
        "tron_api_url": config.get("tron_api_url") or "https://api.trongrid.io",
        "tron_usdt_contract": config.get("tron_usdt_contract") or "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t",
        "avapay_base_url": config.get("titanpay_base_url") or config.get("avapay_base_url") or "",
        "avapay_gate": config.get("titanpay_gate") or config.get("avapay_gate") or "",
        "avapay_currency": config.get("titanpay_currency") or config.get("avapay_currency") or "RUB",
        "avapay_ftd": bool(config.get("titanpay_ftd", config.get("avapay_ftd", False))),
        "avapay_callback_url": config.get("titanpay_callback_url") or config.get("avapay_callback_url") or "",
        "admin_ids": config.get("admin_ids") or "",
        "rates": rates,
        "contacts": contacts,
        "methods": methods,
        "wallets": wallets,
        "screens": screens,
        "images": [{"key": key, "url": image_urls.get(key) or ""} for key in IMAGE_KEYS],
        "secrets": secret_view,
        "updated_at": updated_at,
        "saved": bool(config),
    }


def _stored_body(body: dict) -> dict:
    renamed = dict(body)
    for public, stored in PUBLIC_NAMES.items():
        if public in renamed and stored not in renamed:
            renamed[stored] = renamed[public]
    incoming = dict(renamed.get("secrets") or {})
    for public, stored in PUBLIC_NAMES.items():
        if public in incoming and stored not in incoming:
            incoming[stored] = incoming[public]
        clear = f"{public}_clear"
        stored_clear = f"{stored}_clear"
        if incoming.get(clear) and stored_clear not in incoming:
            incoming[stored_clear] = incoming[clear]
    renamed["secrets"] = incoming
    return renamed


def merge_editor_update(config: dict, secrets: dict, body: dict) -> tuple[dict, dict]:
    if not isinstance(body, dict):
        raise DeskError("ожидался объект с настройками")
    body = _stored_body(body)
    config = dict(config or {})
    secrets = dict(secrets or {})
    for key in SCALAR_TEXT:
        if key not in body:
            continue
        config[key] = str(body.get(key) or "").strip()
    config["brand"] = _public_brand(config.get("brand"))
    config["bot_username"] = _public_username(config.get("bot_username"))
    if config.get("payout_mode") and config["payout_mode"] not in PAYOUT_MODES:
        raise DeskError("режим выплаты должен быть manual, sandbox, http или tron")
    if "payment_ttl_minutes" in body:
        try:
            minutes = int(body["payment_ttl_minutes"])
        except (TypeError, ValueError) as exc:
            raise DeskError("срок оплаты должен быть целым числом минут") from exc
        if minutes < 1 or minutes > 180:
            raise DeskError("срок оплаты должен быть от 1 до 180 минут")
        config["payment_ttl_minutes"] = minutes
    for key in SCALAR_DECIMAL:
        if key not in body:
            continue
        config[key] = _decimal_text(body.get(key), key)
    for key in SCALAR_BOOL:
        if key in body:
            config[key] = bool(body.get(key))
    if "rates" in body:
        config["rates"] = _rates(body.get("rates") or {})
    if "contacts" in body:
        incoming = body.get("contacts") or {}
        config["contacts"] = {key: str(incoming.get(key) or "").strip() for key in CONTACT_KEYS}
    if "methods" in body:
        config["methods"] = _methods(body.get("methods") or [])
    if "wallets" in body:
        config["wallets"], secrets["wallets"] = _wallets(body.get("wallets") or [], secrets.get("wallets") or {})
    if "screens" in body:
        config["screens"] = _screens(body.get("screens") or {})
    incoming_secrets = body.get("secrets") or {}
    for name in SECRET_FIELDS:
        value = incoming_secrets.get(name)
        if isinstance(value, str) and value.strip():
            secrets[name] = value.strip()
            continue
        if incoming_secrets.get(f"{name}_clear"):
            secrets.pop(name, None)
    return config, secrets


def runtime_state(config: dict, secrets: dict, image_urls: dict) -> dict:
    config = config or {}
    secrets = secrets or {}
    payload = {"images": {key: image_urls[key] for key in IMAGE_KEYS if image_urls.get(key)}}
    for key in SCALAR_TEXT + SCALAR_DECIMAL + ("payment_ttl_minutes",):
        if key in config:
            payload[key] = config[key]
    for key in SCALAR_BOOL:
        if key in config:
            payload[key] = bool(config[key])
    if "rates" in config:
        payload["rates"] = config["rates"]
    if "contacts" in config:
        for key in CONTACT_KEYS:
            payload[key] = str((config["contacts"] or {}).get(key) or "")
    if "methods" in config:
        payload["methods"] = config["methods"]
    screens = {key: value for key, value in (config.get("screens") or {}).items() if str(value).strip()}
    if screens:
        payload["screens"] = screens
    wallets = list(config.get("wallets") or [])
    stored = dict(secrets.get("wallets") or {})
    usdt = next((item for item in wallets if item.get("asset") == "USDT" and item.get("network") == "TRC20"), None)
    usdt_on = usdt is None or bool(usdt.get("enabled", True))
    wallet_keys = {}
    if usdt_on and stored.get("USDT|TRC20"):
        wallet_keys["USDT|TRC20"] = stored["USDT|TRC20"]
    if wallet_keys:
        payload["wallet_keys"] = wallet_keys
    if usdt_on and not wallet_keys and secrets.get("tron_private_key"):
        payload["tron_private_key"] = secrets["tron_private_key"]
    for name in SECRET_FIELDS:
        if name == "tron_private_key":
            continue
        if secrets.get(name):
            payload[name] = secrets[name]
    if usdt_on and secrets.get("tron_private_key") and "tron_private_key" not in payload and not wallet_keys:
        payload["tron_private_key"] = secrets["tron_private_key"]
    payload["brand"] = _public_brand(payload.get("brand"))
    payload["bot_username"] = _public_username(payload.get("bot_username") or config.get("bot_username"))
    return payload


def _decimal_text(value, label: str) -> str:
    try:
        number = Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, AttributeError) as exc:
        raise DeskError(f"поле {label} должно быть числом") from exc
    if number < 0:
        raise DeskError(f"поле {label} не может быть отрицательным")
    return format(number, "f")


def _rates(raw) -> dict:
    if not isinstance(raw, dict):
        raise DeskError("курсы должны быть объектом")
    rates = {}
    for code, value in raw.items():
        rates[str(code).upper()] = _decimal_text(value, f"курс {code}")
    return rates


def _methods(raw) -> list[dict]:
    if not isinstance(raw, list):
        raise DeskError("методы оплаты должны быть списком")
    methods = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            raise DeskError("метод оплаты должен быть объектом")
        code = str(item.get("code") or "").strip()
        title = str(item.get("title") or "").strip()
        kind = str(item.get("kind") or "card").strip()
        if not code or not title:
            raise DeskError("у метода оплаты нужны код и название")
        if code in seen:
            raise DeskError(f"код метода {code} повторяется")
        if kind not in METHOD_KINDS:
            raise DeskError(f"неизвестный тип метода {kind}")
        seen.add(code)
        banks = item.get("banks") or []
        if isinstance(banks, str):
            banks = [part.strip() for part in banks.split(",") if part.strip()]
        methods.append(
            {
                "code": code,
                "title": title,
                "kind": kind,
                "min": _decimal_text(item.get("min") or "0", f"минимум {code}"),
                "max": _decimal_text(item.get("max") or "0", f"максимум {code}"),
                "payment_system": str(item.get("payment_system") or "").strip(),
                "banks": [str(bank).strip() for bank in banks if str(bank).strip()],
                "enabled": bool(item.get("enabled", True)),
            }
        )
    return methods


def _wallets(raw, current_keys: dict) -> tuple[list[dict], dict]:
    if not isinstance(raw, list):
        raise DeskError("кошельки должны быть списком")
    keys = dict(current_keys or {})
    wallets = []
    for item in raw:
        if not isinstance(item, dict):
            raise DeskError("кошелёк должен быть объектом")
        asset = str(item.get("asset") or "").strip().upper()
        network = str(item.get("network") or "").strip().upper()
        if not asset or not network:
            raise DeskError("у кошелька нужны монета и сеть")
        slot = f"{asset}|{network}"
        if item.get("clear_key"):
            keys.pop(slot, None)
        private_key = str(item.get("private_key") or "").strip()
        if private_key:
            keys[slot] = private_key
        wallets.append(
            {
                "asset": asset,
                "network": network,
                "address": str(item.get("address") or "").strip(),
                "enabled": bool(item.get("enabled", True)),
            }
        )
    return wallets, keys


def _screens(raw) -> dict:
    if isinstance(raw, list):
        mapped = {str(item.get("key")): item.get("text") for item in raw if isinstance(item, dict)}
    elif isinstance(raw, dict):
        mapped = raw
    else:
        raise DeskError("тексты экранов должны быть объектом")
    saved = {}
    for item in SCREENS:
        text = str(mapped.get(item["key"]) or "")
        if text.strip() and text.strip() != _SCREEN_TEXT[item["key"]]:
            saved[item["key"]] = text
    return saved


def _public_wallets(config: dict, secrets: dict) -> list[dict]:
    source = config["wallets"] if "wallets" in config else [dict(item) for item in DEFAULT_WALLETS]
    stored = secrets.get("wallets") or {}
    view = []
    for item in source:
        slot = f"{item.get('asset')}|{item.get('network')}"
        current = str(stored.get(slot) or "")
        view.append(
            {
                "asset": item.get("asset"),
                "network": item.get("network"),
                "address": item.get("address") or "",
                "enabled": bool(item.get("enabled", True)),
                "key_set": bool(current),
                "key_hint": mask_secret(current),
            }
        )
    return view
