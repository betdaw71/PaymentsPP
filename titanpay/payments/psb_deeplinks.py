"""Deep links для ПСБ → За рубеж → Мобильная связь (TJK).

Извлечено из 3dkassa `psbpay` / `payment_link.psbpay_link`
(`https://api.3daccept.live/payment-link/psb_v2?...`):

- Android: `psbmobile://auth/operations?code=25835&1=<phone9>&2=<amount>`
- iOS (каскад схем приложения):
  1. `com.dvoe.teaceremony://...`
  2. `com.vasin.CoffeeAddicted://...`
  3. `uz.bc.nalichnost://...`
  4. `uz.svoybyudzhet://...`
  5. `psbmobile://...`

`code=25835` — код операции «мобильная связь / Таджикистан» из live-формы.
`1` — 9 цифр номера без кода страны 992, `2` — сумма в рублях целым числом.
"""
from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlencode

# Операция «За рубеж → Таджикистан → Мобильная связь» (3dkassa psb_v2).
PSB_MOBCOM_OPERATION_CODE = "25835"

PSB_ANDROID_SCHEME = "psbmobile"
PSB_IOS_SCHEMES = (
    "com.dvoe.teaceremony",
    "com.vasin.CoffeeAddicted",
    "uz.bc.nalichnost",
    "uz.svoybyudzhet",
    PSB_ANDROID_SCHEME,
)

_MOBCOM_BANK_MARKERS = (
    "babilon",
    "вавилон",
    "megafon",
    "tcell",
    "zoodet",
    "beeline",
    "мобиль",
    "mobcom",
)
_BANK_TRANSFER_MARKERS = (
    "vasl",
    "васл",
    "dushanbe",
    "душанбе",
)


def _digits(value: str) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _norm_bank(value: str) -> str:
    return (value or "").strip().lower()


def format_amount_int(amount: str | int | float | Decimal) -> str:
    """Сумма для deeplink — целое число рублей без копеек."""
    if isinstance(amount, bool):
        raise ValueError("invalid amount")
    if isinstance(amount, int):
        return str(amount)
    if isinstance(amount, float):
        return str(int(round(amount)))
    if isinstance(amount, Decimal):
        return str(int(amount.to_integral_value(rounding=ROUND_HALF_UP)))
    text = str(amount or "").strip().replace(" ", "").replace(",", ".")
    if not text:
        return "0"
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError):
        only = _digits(text)
        return only or "0"
    return str(int(value.to_integral_value(rounding=ROUND_HALF_UP)))


def tajik_local_phone(phone: str) -> str:
    """
    Локальный 9-значный номер для параметра `1`.
    +992 91 851 8283 → 918518283
    """
    digits = _digits(phone)
    if digits.startswith("992") and len(digits) >= 12:
        return digits[3:12]
    if len(digits) == 9:
        return digits
    if len(digits) > 9:
        return digits[-9:]
    return digits


def format_tajik_phone_display(phone: str) -> str:
    local = tajik_local_phone(phone)
    if len(local) != 9:
        raw = (phone or "").strip()
        return raw or local
    # Как на 3dkassa: +992 91 851 8283
    return f"+992 {local[0:2]} {local[2:5]} {local[5:9]}"


def build_psb_mobcom_uri(
    *,
    phone: str,
    amount: str | int | float | Decimal,
    scheme: str = PSB_ANDROID_SCHEME,
    operation_code: str = PSB_MOBCOM_OPERATION_CODE,
) -> str:
    local = tajik_local_phone(phone)
    amt = format_amount_int(amount)
    if not local or not amt:
        return ""
    query = urlencode({"code": operation_code, "1": local, "2": amt})
    return f"{scheme}://auth/operations?{query}"


def build_psb_mobcom_deeplink_candidates(
    *,
    phone: str,
    amount: str | int | float | Decimal,
    operation_code: str = PSB_MOBCOM_OPERATION_CODE,
) -> list[dict[str, str]]:
    """Кандидаты deeplink: Android primary, затем iOS-каскад как у 3daccept."""
    local = tajik_local_phone(phone)
    amt = format_amount_int(amount)
    if not local or not amt:
        return []

    candidates: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(label: str, scheme: str, kind: str, priority: int) -> None:
        url = build_psb_mobcom_uri(
            phone=local,
            amount=amt,
            scheme=scheme,
            operation_code=operation_code,
        )
        if not url or url in seen:
            return
        seen.add(url)
        candidates.append(
            {
                "label": label,
                "url": url,
                "scheme": scheme,
                "type": kind,
                "priority": str(priority),
            }
        )

    android_url = build_psb_mobcom_uri(
        phone=local,
        amount=amt,
        scheme=PSB_ANDROID_SCHEME,
        operation_code=operation_code,
    )
    if android_url:
        intent = (
            f"intent://{android_url.replace('psbmobile://', '', 1)}"
            f"#Intent;scheme=psbmobile;package=logo.com.mbanking;end"
        )
        candidates.append(
            {
                "label": "Android intent",
                "url": intent,
                "scheme": PSB_ANDROID_SCHEME,
                "type": "android",
                "priority": "0",
            }
        )
        seen.add(intent)
    add("Android psbmobile", PSB_ANDROID_SCHEME, "android", 2)
    for idx, scheme in enumerate(PSB_IOS_SCHEMES):
        add(f"iOS {scheme}", scheme, "ios", 10 + idx)

    candidates.sort(key=lambda item: int(item["priority"]))
    return candidates


def get_psb_mobcom_primary_deeplink(
    *,
    phone: str,
    amount: str | int | float | Decimal,
    operation_code: str = PSB_MOBCOM_OPERATION_CODE,
) -> str:
    candidates = build_psb_mobcom_deeplink_candidates(
        phone=phone,
        amount=amount,
        operation_code=operation_code,
    )
    return candidates[0]["url"] if candidates else ""


def is_psb_payment_system(name: str | None) -> bool:
    return "psb" in _norm_bank(name or "")


def looks_like_psb_mobcom(payment_details: dict[str, Any] | None) -> bool:
    """Мобильный top-up (Babilon и т.п.), не перевод на Vasl/Dushanbe."""
    pd = payment_details or {}
    bank = _norm_bank(
        str(pd.get("bank") or pd.get("bankName") or pd.get("operator") or pd.get("name") or "")
    )
    phone = _digits(pd.get("phone") or "")
    card = _digits(pd.get("card_number") or "")

    if any(marker in bank for marker in _BANK_TRANSFER_MARKERS):
        return False
    if any(marker in bank for marker in _MOBCOM_BANK_MARKERS):
        return True
    if card and not phone:
        return False
    return phone.startswith("992") or (len(phone) == 9 and not card)


def uses_psb_mobcom_page(pay_in) -> bool:
    """Нужна ли hosted-страница ПСБ mobcom (клон 3dkassa v3-dark)."""
    ps = getattr(pay_in, "payment_system", None)
    if not is_psb_payment_system(getattr(ps, "name", None)):
        return False

    order = getattr(pay_in, "order", None)
    detail = getattr(order, "payment_details", None) if order is not None else None
    if detail is None:
        # Без реквизитов — не перехватываем Vasl/Dushanbe payform.
        return False

    bank = (
        (getattr(detail, "bank_name", None) or "")
        or (
            getattr(
                getattr(getattr(detail, "group", None), "payment_system", None),
                "name",
                None,
            )
            or ""
        )
    )
    phone = getattr(detail, "phone", None) or ""
    card = getattr(detail, "card_number", None) or ""
    return looks_like_psb_mobcom(
        {
            "bank": bank,
            "phone": phone,
            "card_number": card,
        }
    )


def build_psb_checkout(
    *,
    amount: str | int | float | Decimal,
    payment_details: dict[str, Any],
    locale: str = "ru",
) -> dict[str, Any] | None:
    """Payload для кнопки «Оплатить ПСБ» и launch-страницы."""
    pd = payment_details or {}
    phone = (pd.get("phone") or "").strip()
    if not phone:
        return None
    if not looks_like_psb_mobcom(pd) and not _digits(phone).startswith("992"):
        # всё равно отдаём deeplink, если явно есть TJ-телефон
        if len(tajik_local_phone(phone)) != 9:
            return None

    candidates = build_psb_mobcom_deeplink_candidates(phone=phone, amount=amount)
    if not candidates:
        return None

    operator = (
        (pd.get("bank") or pd.get("bankName") or pd.get("operator") or pd.get("name") or "")
        .strip()
        or "Вавилон Мобайл"
    )
    amt = format_amount_int(amount)
    return {
        "operation_code": PSB_MOBCOM_OPERATION_CODE,
        "phone": phone,
        "phone_display": format_tajik_phone_display(phone),
        "phone_local": tajik_local_phone(phone),
        "amount": amt,
        "amount_display": f"{int(amt):,} ₽".replace(",", " ") if amt.isdigit() else f"{amt} ₽",
        "operator": operator,
        "country": "Таджикистан",
        "method_label": "Мобильная связь",
        "primary_url": candidates[0]["url"],
        "android_url": build_psb_mobcom_uri(phone=phone, amount=amount, scheme=PSB_ANDROID_SCHEME),
        "ios_urls": [
            c["url"]
            for c in candidates
            if c["type"] == "ios"
        ],
        "candidates": candidates,
        "steps": (
            [
                "В приложении ПСБ выберите Платежи → За рубеж",
                "Таджикистан → Мобильная связь",
            ]
            if locale != "kk"
            else [
                "ПСБ қосымшасында Төлемдер → Шетелге таңдаңыз",
                "Тәжікстан → Мобильді байланыс",
            ]
        ),
        "hint": (
            "Оплатите одним переводом ровно указанную сумму"
            if locale != "kk"
            else "Көрсетілген соманы бір аударыммен төлеңіз"
        ),
    }
