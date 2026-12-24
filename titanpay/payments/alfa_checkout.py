"""Альфа-Банк → трансгран по телефону: диплинки и данные платёжной страницы."""
from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

ALFA_APP_SCHEME = "alfabank"
# Схема СБП Альфа-Банка из справочника участников НСПК.
ALFA_SBP_SCHEME = "bank100000000008"


def _digits(value: str) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def format_phone(phone: str) -> str:
    digits = _digits(phone)
    if digits.startswith("992") and len(digits) >= 12:
        local = digits[3:12]
        return f"+992-{local[0:2]}-{local[2:5]}-{local[5:9]}"
    if len(digits) == 9:
        return f"+992-{digits[0:2]}-{digits[2:5]}-{digits[5:9]}"
    return (phone or "").strip() or digits


def amount_for_deeplink(amount: Any) -> str:
    text = str(amount or "").strip().replace(" ", "").replace(",", ".")
    try:
        value = float(text)
    except ValueError:
        return text or "0"
    if value == int(value):
        return str(int(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def format_amount(amount: Any, currency: str = "RUB") -> str:
    raw = amount_for_deeplink(amount)
    try:
        value = float(raw)
    except ValueError:
        shown = raw or "0"
    else:
        whole = int(value)
        frac = "" if value == whole else f"{value:.2f}".split(".")[1]
        grouped = f"{whole:,}".replace(",", " ")
        shown = grouped if not frac else f"{grouped}.{frac}"
    cur = (currency or "RUB").upper()
    suffix = "₽" if cur in {"RUB", "RUR", ""} else cur
    return f"{shown} {suffix}"


def is_alfa_payment_system(name: str | None) -> bool:
    raw = (name or "").strip().lower()
    if not raw:
        return False
    compact = raw.replace(" ", "").replace("-", "").replace("_", "")
    if compact in {"alfa", "alfabank", "alfapay", "альфа", "альфабанк"}:
        return True
    return "alfa" in raw or "альфа" in raw


def recipient_country(phone: str, bank: str = "") -> str:
    digits = _digits(phone)
    bank_raw = (bank or "").strip().lower()
    if digits.startswith("992") or "vasl" in bank_raw or "васл" in bank_raw:
        return "Таджикистан"
    return ""


def build_alfa_deeplinks(*, phone: str, amount: Any) -> list[str]:
    """Те же 4 ссылки, что отдаёт ALFAPAY flow для перевода по телефону."""
    digits = _digits(phone)
    if digits.startswith("992") is False and len(digits) == 9:
        digits = f"992{digits}"
    amt = amount_for_deeplink(amount)
    if not digits:
        return []
    query = urlencode({"recipientPhoneNumber": digits, "amount": amt})
    path = f"external_phone_transfer?{query}"
    return [
        f"{ALFA_APP_SCHEME}://{path}",
        f"intent://{ALFA_APP_SCHEME}/{path}",
        f"{ALFA_SBP_SCHEME}://{path}",
        f"intent://{ALFA_SBP_SCHEME}/{path}",
    ]


def _qr_image(page_url: str) -> str:
    if not page_url:
        return ""
    from basics.qr_payload import _make_qr_data_uri

    return _make_qr_data_uri(page_url)


def build_alfa_checkout(
    *,
    amount: Any,
    currency: str = "RUB",
    phone: str = "",
    owner: str = "",
    bank: str = "",
    page_url: str = "",
    invoice_id: str = "",
) -> dict[str, Any]:
    bank_label = (bank or "").strip() or "Vasl"
    country = recipient_country(phone, bank_label) or "Таджикистан"
    amount_label = format_amount(amount, currency)
    phone_display = format_phone(phone)
    deeplinks = build_alfa_deeplinks(phone=phone, amount=amount)
    steps = [
        "Откройте приложение «Альфа-Банк»",
        "Перейдите во вкладку «Платежи»",
        "Выберите «Переводы за рубеж»",
        f"Выберите страну «{country}»",
        "Выберите способ перевода «По номеру телефона»",
        f"Укажите номер получателя «{phone_display}»",
        f"Выберите банк «{bank_label}»",
        "Выберите назначение перевода «За услуги»",
        f"Введите сумму «{amount_label}»",
        "Отправьте перевод",
    ]
    return {
        "flow": "alfa_cross_border",
        "invoice_id": (invoice_id or "").strip(),
        "amount": amount_for_deeplink(amount),
        "amount_label": amount_label,
        "currency": (currency or "RUB").upper(),
        "country": country,
        "bank": bank_label,
        "owner": (owner or "").strip(),
        "phone": _digits(phone),
        "phone_display": phone_display,
        "deeplinks": deeplinks,
        "page_url": page_url,
        "qr_image": _qr_image(page_url),
        "steps": steps,
        "notice_lines": [
            "Главное правило — сумма к получению в TJS не меньше указанной",
            "В противном случае платеж не закроется и заявка будет пересчитана через поддержку",
        ],
    }


def uses_alfa_page(pay_in, query_tpl: str | None = None) -> bool:
    """Страница Альфа-Банка: явный tpl или авто-дизайн метода."""
    from merchant.page_settings import DESIGN_ALFA, DESIGN_AUTO, resolve_design_code

    tpl = (query_tpl or "").strip().lower()
    if tpl in {"alfa", "alfabank", "alfa-bank", "alfapay"}:
        return True
    design = resolve_design_code(getattr(pay_in, "merchant", None), query_tpl, pay_in=pay_in)
    if design == DESIGN_ALFA:
        return True
    if design != DESIGN_AUTO:
        return False
    ps = getattr(pay_in, "payment_system", None)
    return is_alfa_payment_system(getattr(ps, "name", None))
