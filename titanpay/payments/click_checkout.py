"""Click-страница ПСБ для мерчантов melbet_smart и 1xbet."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

MELBET_SMART_USERNAME = "melbet_smart"
ONEXBET_USERNAME = "1xbet"
CLICK_PSB_USERNAMES = frozenset({MELBET_SMART_USERNAME, ONEXBET_USERNAME})
PSB_IOS_URL = "bank100000000010://"
PSB_FOREIGN_BANK_ID = "200000000011"


def _username(pay_in) -> str:
    merchant = getattr(pay_in, "merchant", None)
    user = getattr(merchant, "user", None) if merchant is not None else None
    return (getattr(user, "username", None) or "").strip()


def uses_click_psb_page(pay_in) -> bool:
    """Живая выдача PSB открывает форму Васл, click-шаблон больше не выбирается."""
    return False


def uses_melbet_smart_click_psb(pay_in) -> bool:
    """Совместимость: click-страница ПСБ больше не только у melbet_smart."""
    return uses_click_psb_page(pay_in)


def _digits(value: str) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def format_click_phone(phone: str) -> str:
    digits = _digits(phone)
    if digits.startswith("992") and len(digits) == 12:
        return f"+992 {digits[3:5]} {digits[5:8]} {digits[8:12]}"
    if len(digits) == 9:
        return f"+992 {digits[0:2]} {digits[2:5]} {digits[5:9]}"
    return (phone or "").strip()


def split_owner(owner: str) -> tuple[str, str]:
    parts = [part for part in str(owner or "").split() if part]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], parts[0]
    return parts[0], " ".join(parts[1:])


def format_click_amount(amount) -> str:
    try:
        value = Decimal(str(amount))
    except (InvalidOperation, TypeError, ValueError):
        text = str(amount or "").strip()
        return f"{text} ₽" if text else ""
    if value == value.to_integral_value():
        return f"{int(value)} ₽"
    quantized = value.quantize(Decimal("0.01"))
    return f"{quantized} ₽".replace(".", ",")


def psb_recipient_phone(phone: str) -> str:
    """Номер для диплинка ПСБ: 992 и 9 цифр, без плюса и пробелов."""
    digits = _digits(phone)
    if len(digits) == 9:
        return f"992{digits}"
    if digits.startswith("992") and len(digits) >= 12:
        return digits[:12]
    return digits


def psb_android_url(phone: str) -> str:
    digits = psb_recipient_phone(phone)
    return (
        "psbmobile://auth/msOperations/210001"
        f"?ForeignBankId={PSB_FOREIGN_BANK_ID}&RecipientPhoneNumber={digits}"
    )


def build_psb_vasl_deeplinks(*, phone: str, amount=None) -> dict:
    """Лестница ПСБ для Android и iOS. Телефон и сумма берутся из заявки."""
    from payments.psb_ladder import build_psb_platform_ladders

    digits = psb_recipient_phone(phone)
    ladders = build_psb_platform_ladders(phone=digits, amount=amount)
    if not ladders:
        return {}
    return {
        "phone": ladders["phone"],
        "amount": format_click_amount(amount) if amount is not None else "",
        "android_url": ladders["android_url"],
        "ios_url": ladders["ios_url"],
        "android_urls": ladders["android_urls"],
        "ios_urls": ladders["ios_urls"],
        "urls": ladders["urls"],
    }


def build_click_psb_checkout(
    *,
    phone: str,
    owner: str,
    bank: str,
    amount,
    payment_url: str = "",
) -> dict:
    first_name, last_name = split_owner(owner)
    digits = _digits(phone)
    links = build_psb_vasl_deeplinks(phone=phone, amount=amount)
    android = links.get("android_url") or psb_android_url(phone)
    amount_label = format_click_amount(amount)
    return {
        "sender": "psb",
        "kind": "phone",
        "paid": "Я оплатил",
        "amount": str(amount or ""),
        "amount_label": amount_label,
        "currency": "RUB",
        "fields": [
            {
                "id": "phone",
                "label": "Телефон получателя",
                "value": format_click_phone(phone),
                "copy": digits or phone,
            },
            {
                "id": "lastName",
                "label": "Фамилия получателя",
                "value": last_name,
                "copy": last_name,
            },
            {
                "id": "firstName",
                "label": "Имя получателя",
                "value": first_name,
                "copy": first_name,
            },
        ],
        "bank": (bank or "").strip() or "НБКО Васл",
        "bank_logo": "click-defaultbank.svg",
        "country": "Таджикистан",
        "recipient": (owner or "").strip(),
        "ios_url": links.get("ios_url") or PSB_IOS_URL,
        "android_url": android,
        "android_urls": links.get("android_urls") or [android],
        "ios_urls": links.get("ios_urls") or [PSB_IOS_URL],
        "urls": links.get("urls") or [android, PSB_IOS_URL],
        "qr_image": "",
        "payment_url": payment_url,
        "kicker": "Оплата с ПСБ",
        "button": "Оплатить в ПСБ",
        "chip": "click-psb.svg",
        "warning": "Оплата принимается только переводом из ПСБ",
        "warning_sub": "Переводы из других банков не принимаются и приводят к потере средств.",
    }


def click_psb_checkout_for_payin(pay_in, payment_details: dict | None, amount) -> dict | None:
    if not uses_click_psb_page(pay_in):
        return None
    pd = payment_details if isinstance(payment_details, dict) else {}
    phone = str(pd.get("phone") or "").strip()
    if not phone:
        return None
    return build_click_psb_checkout(
        phone=phone,
        owner=str(pd.get("owner") or "").strip(),
        bank=str(pd.get("bank") or "").strip(),
        amount=amount,
    )
