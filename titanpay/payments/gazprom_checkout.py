"""Газпромбанк → таджикский банк: данные страницы и открытие приложения.

Живой заказ gt-secure для method_type=gazprom открывает
`/deep/<token>` и запрашивает список ссылок. На проверенном заказе
`gazprom_vasl` сервер вернул пустой `deeplinks` и `web_fallback: null`,
поэтому страница показала «Не удалось получить ссылку банка (EMPTY)».

На нашей странице кнопка повторяет этот промежуточный шаг и пробует
открыть официальное приложение Газпромбанка. Эти ссылки открывают
приложение, реквизиты перевода пользователь вводит сам.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

GAZPROM_ANDROID_PACKAGE = "ru.gazprombank.android.mobilebank.app"
# Схема СБП Газпромбанка из справочника участников НСПК.
GAZPROM_SBP_SCHEME = "bank100000000001"
GAZPROM_WEB_URL = "https://online.gazprombank.ru/"

_COMMON_STEPS = (
    ("gazprom-step-1.jpg", "Шаг 1: внутри приложения Газпромбанка перейдите в раздел «Платежи»."),
    ("gazprom-step-2.jpg", "Шаг 2: далее выберите раздел «За рубеж»."),
    ("gazprom-step-3.jpg", "Шаг 3: в списке стран выберите или введите «Таджикистан»."),
    ("gazprom-step-4.jpg", "Шаг 4: в способах перевода выберите «По номеру телефона»."),
)

_BANK_STEPS = {
    "vasl": (
        ("gazprom-vasl-step-5.jpg", "Шаг 5: в списке банков-получателей выберите «Васл Банк»."),
        ("gazprom-vasl-step-6.jpg", "Шаг 6: введите сумму для перевода и нажмите «Продолжить»."),
        ("gazprom-vasl-step-7.jpg", "Шаг 7: проверьте данные и сумму для перевода, затем нажмите «Продолжить»."),
    ),
    "matin": (
        ("gazprom-matin-step-5.jpg", "Шаг 5: в списке банков-получателей выберите «Матин банк»."),
        ("gazprom-matin-step-6.jpg", "Шаг 6: введите сумму для перевода и нажмите «Продолжить»."),
        ("gazprom-matin-step-7.jpg", "Шаг 7: проверьте данные и сумму для перевода, затем нажмите «Продолжить»."),
    ),
    "dushanbe": (
        ("gazprom-dc-step-5.jpg", "Шаг 5: в списке банков-получателей выберите «Душанбе Сити»."),
        ("gazprom-dc-step-6.jpg", "Шаг 6: введите сумму для перевода и нажмите «Продолжить»."),
        ("gazprom-dc-step-7.jpg", "Шаг 7: проверьте правильность данных и суммы, затем нажмите «Оплатить»."),
    ),
}

_BANK_META = {
    "vasl": {"label": "Васл банк", "logo": "gazprom-vasl.svg", "flow": "gazprom_vasl"},
    "matin": {"label": "Матин банк", "logo": "gazprom-matin.svg", "flow": "gazprom_matin"},
    "dushanbe": {"label": "Душанбе Сити", "logo": "gazprom-dushanbe.svg", "flow": "gazprom_dushanbe"},
}


def is_gazprom_payment_system(name: str | None) -> bool:
    raw = (name or "").strip().lower()
    if not raw:
        return False
    compact = raw.replace(" ", "").replace("-", "").replace("_", "")
    if compact in {"gazprom", "gazprombank", "gpb", "газпром", "газпромбанк"}:
        return True
    return "gazprom" in raw or "газпром" in raw


def recipient_bank_key(bank: str | None) -> str:
    raw = (bank or "").strip().lower()
    compact = raw.replace(" ", "").replace("-", "").replace("_", "")
    if "vasl" in raw or "васл" in raw:
        return "vasl"
    if "matin" in raw or "матин" in raw:
        return "matin"
    if "dushanbe" in compact or "душанбе" in raw or "dcity" in compact:
        return "dushanbe"
    return "vasl"


def _digits(value: str) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def format_phone(phone: str) -> str:
    digits = _digits(phone)
    if digits.startswith("992") and len(digits) >= 12:
        return f"+{digits[:12]}"
    if len(digits) == 9:
        return f"+992{digits}"
    return (phone or "").strip() or digits


def format_amount(amount: Any, currency: str = "RUB") -> str:
    text = str(amount or "").strip().replace(" ", "").replace(",", ".")
    try:
        value = float(text)
    except ValueError:
        value = 0
    if value == int(value):
        shown = f"{int(value)}"
    else:
        shown = f"{value:.2f}".rstrip("0").rstrip(".")
    cur = (currency or "RUB").upper()
    suffix = "₽" if cur in {"RUB", "RUR", ""} else cur
    return f"{shown} {suffix}"


def gazprom_app_candidates() -> list[dict[str, str]]:
    """Ссылки, которые открывают приложение Газпромбанка."""
    package = GAZPROM_ANDROID_PACKAGE
    scheme = GAZPROM_SBP_SCHEME
    web = GAZPROM_WEB_URL
    return [
        {
            "id": "sbp-scheme",
            "label": "Схема приложения Газпромбанка",
            "url": f"{scheme}://",
            "note": "Открывает приложение. Реквизиты перевода схема не подставляет.",
        },
        {
            "id": "android-intent-scheme",
            "label": "Android intent, схема банка",
            "url": (
                f"intent://#Intent;scheme={scheme};package={package};"
                f"S.browser_fallback_url={quote(web, safe='')};end"
            ),
            "note": f"Пакет {package}.",
        },
        {
            "id": "android-intent-launch",
            "label": "Android intent, запуск приложения",
            "url": (
                "intent:#Intent;action=android.intent.action.MAIN;"
                f"category=android.intent.category.LAUNCHER;package={package};end"
            ),
            "note": "Запасной запуск, если схема банка не открылась.",
        },
        {
            "id": "web",
            "label": "Интернет-банк Газпромбанка",
            "url": web,
            "note": "Если приложение не установлено.",
        },
    ]


def build_gazprom_checkout(
    *,
    amount: Any,
    currency: str = "RUB",
    phone: str = "",
    owner: str = "",
    bank: str = "",
    pay_in_id: str = "",
    open_url: str = "",
) -> dict[str, Any]:
    key = recipient_bank_key(bank)
    meta = _BANK_META[key]
    steps = [
        {"src": src, "alt": alt}
        for src, alt in (*_COMMON_STEPS, *_BANK_STEPS[key])
    ]
    phone_display = format_phone(phone)
    return {
        "flow": meta["flow"],
        "bank_key": key,
        "bank_label": (bank or "").strip() or meta["label"],
        "bank_logo": meta["logo"],
        "phone": _digits(phone),
        "phone_display": phone_display,
        "owner": (owner or "").strip(),
        "amount": str(amount or "").strip(),
        "amount_label": format_amount(amount, currency),
        "currency": (currency or "RUB").upper(),
        "country": "Таджикистан",
        "steps": steps,
        "open_url": open_url or (f"/{pay_in_id}/gazprom-open/" if pay_in_id else ""),
        "candidates": gazprom_app_candidates(),
        "manual_hint": (
            "Откройте приложение Газпромбанка, раздел «Платежи». "
            "Выберите перевод по указанным реквизитам и банк получателя из заявки."
        ),
    }


def uses_gazprom_page(pay_in, query_tpl: str | None = None) -> bool:
    """Новая страница Газпромбанка: явный tpl или авто-дизайн метода."""
    from merchant.page_settings import DESIGN_AUTO, DESIGN_GAZPROM, resolve_design_code

    tpl = (query_tpl or "").strip().lower()
    if tpl in {"gazprom", "gpb", "gazprombank"}:
        return True
    design = resolve_design_code(getattr(pay_in, "merchant", None), query_tpl, pay_in=pay_in)
    if design == DESIGN_GAZPROM:
        return True
    if design != DESIGN_AUTO:
        return False
    ps = getattr(pay_in, "payment_system", None)
    return is_gazprom_payment_system(getattr(ps, "name", None))
