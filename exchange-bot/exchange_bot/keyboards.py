from __future__ import annotations

from exchange_bot.config import Settings
from exchange_bot.models import Btn
from exchange_bot.texts import CANCEL_REASONS


def _link(text: str, url: str, fallback: str) -> Btn:
    if url:
        return Btn(text, url=url)
    return Btn(text, data=fallback)


def operations() -> list[list[Btn]]:
    return [[Btn("🛒 Купить", "op:buy"), Btn("💵 Продать", "op:sell")]]


def currencies() -> list[list[Btn]]:
    return [
        [Btn("BTC", "cur:BTC"), Btn("LTC", "cur:LTC"), Btn("ETH", "cur:ETH")],
        [Btn("SOL", "cur:SOL"), Btn("USDT", "cur:USDT"), Btn("Другое", "cur:OTHER")],
    ]


def calc_button() -> list[list[Btn]]:
    return [[Btn("🚀 Рассчитать стоимость 🚀", "calc")]]


def ambiguous(raw: str) -> list[list[Btn]]:
    return [
        [Btn(f"{raw} — это рубли", "kind:rub")],
        [Btn(f"{raw} — это монета", "kind:crypto")],
    ]


def methods(offers: list[dict]) -> list[list[Btn]]:
    rows = [[Btn(item["title"], f"m:{index}")] for index, item in enumerate(offers)]
    rows.append([Btn("⬅️ Назад", "back")])
    return rows


def banks(names: list[str]) -> list[list[Btn]]:
    rows = [[Btn(name, f"b:{index}")] for index, name in enumerate(names)]
    rows.append([Btn("⬅️ Назад", "back")])
    return rows


def confirm(bonus_on: bool) -> list[list[Btn]]:
    bonus = "Бонусы ✅" if bonus_on else "Бонусы 📍"
    return [
        [Btn("✅ Подтвердить", "confirm"), Btn(bonus, "bonus")],
        [Btn("🔄 Заново", "restart")],
    ]


def cancel_only() -> list[list[Btn]]:
    return [[Btn("⛔️ Отмена", "cancel")]]


def payment_actions() -> list[list[Btn]]:
    return [
        [Btn("✅ Я оплатил", "paid")],
        [Btn("⛔️ Отмена", "cancel")],
        [Btn("Инструкция QR код", "qr")],
    ]


def cancel_reasons() -> list[list[Btn]]:
    rows = [[Btn(title, f"reason:{code}")] for code, title in CANCEL_REASONS]
    rows.append([Btn("⬅️ Назад", "back")])
    return rows


def history_button() -> list[list[Btn]]:
    return [[Btn("История сделок", "hist")]]


def operator(settings: Settings) -> list[list[Btn]]:
    return [[_link("👨‍💻 Оператор", settings.operator_url, "nolink")]]


def contacts(settings: Settings) -> list[list[Btn]]:
    return [
        [
            _link("🤝 Менеджер", settings.manager_url, "nolink"),
            _link("Канал 📰", settings.channel_url, "nolink"),
        ],
        [
            _link("👨‍💻 Оператор", settings.operator_url, "nolink"),
            _link("Отзывы 📣", settings.reviews_url, "nolink"),
        ],
        [
            _link("🎮 Чат-Админ", settings.chat_admin_url, "nolink"),
            _link("Чат 💬", settings.chat_url, "nolink"),
        ],
    ]


def help_buttons(settings: Settings) -> list[list[Btn]]:
    return [[
        _link("👨‍💻 Оператор", settings.operator_url, "nolink"),
        Btn("⚙️ Инструкция", "manual"),
    ]]
