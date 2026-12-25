"""Каталог всех hosted payment pages для /preview/payment-page/."""
from __future__ import annotations

from uuid import UUID

# Фиксированные UUID для мок-API формы ПСБ (без живой заявки в БД).
PSB_FORM_PREVIEW_UUID = UUID("00000000-0000-4000-8000-000000000001")
PSB_FORM_GAZPROM_PREVIEW_UUID = UUID("00000000-0000-4000-8000-000000000002")

PREVIEW_PAGES: tuple[dict[str, str], ...] = (
    {
        "code": "classic",
        "title": "AvaPay classic",
        "blurb": "Базовая страница (карта / C2C).",
    },
    {
        "code": "melbet",
        "title": "Melbet",
        "blurb": "Клон Melbet для invoice-интеграции.",
    },
    {
        "code": "pipay",
        "badge": "ozon",
        "title": "Ozon",
        "blurb": "Ozon one-click.",
    },
    {
        "code": "pipay-vnd",
        "badge": "ozon",
        "title": "Ozon Vietnam",
        "blurb": "Ozon one-click to Vietnam.",
    },
    {
        "code": "psb",
        "title": "PSB dark (mobcom)",
        "blurb": "Тёмная страница ПСБ → мобильная связь TJ.",
    },
    {
        "code": "psb-form",
        "title": "PSB → Васл (форма)",
        "blurb": "SPA-форма трансграна ПСБ / Васл / Dushanbe.",
    },
    {
        "code": "psb-form-gazprom",
        "title": "Газпромбанк → Васл (форма)",
        "blurb": "Старая SPA-форма с кнопкой Газпромбанка.",
    },
    {
        "code": "gazprom",
        "title": "Газпромбанк",
        "blurb": "Страница оплаты через Газпромбанк: реквизиты, инструкция и открытие приложения.",
    },
    {
        "code": "gazprom-open",
        "title": "Газпромбанк · открытие приложения",
        "blurb": "Промежуточная страница, которая пробует открыть приложение Газпромбанка.",
    },
    {
        "code": "psb-launch",
        "title": "PSB deeplink launch",
        "blurb": "Промежуточная страница открытия приложения ПСБ.",
    },
    {
        "code": "kaspi",
        "title": "Kaspi launch",
        "blurb": "Промежуточная страница deeplink Kaspi (KZT).",
    },
    {
        "code": "psb-qr",
        "title": "ПСБ → Васл",
        "blurb": "Оплата с ПСБ: реквизиты, QR, диплинк и пошаговая инструкция.",
    },
    {
        "code": "click-psb",
        "title": "Click ПСБ",
        "blurb": "1wpay-style click с диплинком ПСБ.",
    },
    {
        "code": "click-uralsib",
        "title": "Click Уралсиб",
        "blurb": "1wpay-style click с диплинком Уралсиб.",
    },
    {
        "code": "alfa",
        "title": "Альфа-Банк → Vasl",
        "blurb": "Трансгран из Альфа-Банка: QR, реквизиты и диплинки в приложение.",
    },
)

PREVIEW_CODES = frozenset(item["code"] for item in PREVIEW_PAGES)

# Коды, которые также являются merchant design themes.
DESIGN_PREVIEW_CODES = frozenset({"classic", "melbet", "pipay", "psb", "gazprom", "alfa", "auto"})

PSB_FORM_PREVIEW_BY_CODE = {
    "psb-form": (PSB_FORM_PREVIEW_UUID, "in:psbpay"),
    "psb-form-gazprom": (PSB_FORM_GAZPROM_PREVIEW_UUID, "in:gazprompay"),
}

PSB_FORM_PREVIEW_BY_UUID = {
    PSB_FORM_PREVIEW_UUID: "in:psbpay",
    PSB_FORM_GAZPROM_PREVIEW_UUID: "in:gazprompay",
}


PUBLIC_CATALOG_HOSTS = frozenset({"expla1231.bid", "www.expla1231.bid"})

# Публичный каталог без названий площадки и мерчантов.
PUBLIC_PREVIEW_PAGES: tuple[dict[str, str], ...] = (
    {"code": "classic", "badge": "classic", "title": "Классическая оплата", "blurb": "Карта или перевод по реквизитам."},
    {"code": "melbet", "badge": "invoice", "title": "Пополнение счёта", "blurb": "Сумма, срок и реквизиты для оплаты."},
    {"code": "pipay", "badge": "ozon", "title": "Ozon", "blurb": "Оплата в один клик."},
    {"code": "psb", "badge": "psb", "title": "ПСБ", "blurb": "Перевод через ПСБ на мобильную связь."},
    {"code": "psb-form", "badge": "psb-form", "title": "ПСБ → Васл", "blurb": "Форма перевода в банк получателя."},
    {"code": "psb-form-gazprom", "badge": "gazprom-form", "title": "Газпромбанк → Васл", "blurb": "Форма перевода из Газпромбанка."},
    {"code": "gazprom", "badge": "gazprom", "title": "Газпромбанк", "blurb": "Реквизиты, инструкция и открытие приложения."},
    {"code": "gazprom-open", "badge": "gazprom-open", "title": "Газпромбанк · приложение", "blurb": "Промежуточная страница открытия приложения."},
    {"code": "psb-launch", "badge": "psb-launch", "title": "ПСБ · приложение", "blurb": "Промежуточная страница открытия приложения ПСБ."},
    {"code": "kaspi", "badge": "kaspi", "title": "Kaspi", "blurb": "Промежуточная страница перевода Kaspi."},
    {"code": "click-psb", "badge": "click-psb", "title": "Click ПСБ", "blurb": "Оплата с переходом в приложение ПСБ."},
    {"code": "click-uralsib", "badge": "click-uralsib", "title": "Click Уралсиб", "blurb": "Оплата с переходом в приложение Уралсиба."},
    {"code": "alfa", "badge": "alfa", "title": "Альфа-Банк → Vasl", "blurb": "QR, реквизиты и переход в приложение."},
)


def preview_pages() -> list[dict[str, str]]:
    return [dict(item) for item in PREVIEW_PAGES]


def public_preview_pages() -> list[dict[str, str]]:
    return [dict(item) for item in PUBLIC_PREVIEW_PAGES]


def is_public_catalog_host(request) -> bool:
    host = (request.get_host() or "").split(":")[0].strip().lower()
    return host in PUBLIC_CATALOG_HOSTS
