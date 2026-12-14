"""Our checkout for PiPay H2H requisites.

The shop returns a card or a phone. The player stays on pay.{our domain}:
the same Ozon and T-Bank links their page builds, with our requisites filled in.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any
from urllib.parse import quote, urlencode

from django.conf import settings

OZON_PACKAGE = "ru.ozon.fintech.finance"
OZON_COUNTRY_ID = {
    "UZ": "019c6fc7-e0a6-7aa7-a594-23914b807607",
    "KG": "019c6fc7-e0a6-7aae-86b3-6389d11efa55",
    "TJ": "019c6fc7-e0a6-7a9b-bedb-dc64eb761e14",
}
TBANK_ANDROID_PACKAGE = "com.idamob.tinkoff.android"
TBANK_SCHEME = "tbank"


def _digits(value: str) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def _is_card(digits: str) -> bool:
    return 16 <= len(digits) <= 19 and not digits.startswith(("992", "998", "996"))


def country_for_requisite(raw: str) -> str:
    digits = _digits(raw)
    if digits.startswith(("998", "8600", "9860")):
        return "UZ"
    if digits.startswith("992"):
        return "TJ"
    if digits.startswith(("996", "9417")):
        return "KG"
    if _is_card(digits):
        return "UZ"
    return "TJ"


def ozon_https(requisite: str, country: str | None = None) -> str:
    digits = _digits(requisite)
    geo = country or country_for_requisite(digits)
    country_id = OZON_COUNTRY_ID.get(geo, OZON_COUNTRY_ID["TJ"])
    if _is_card(digits):
        path = "/m/lk/lk-pay/foreign-by-card"
        query = urlencode({"countryId": country_id, "deeplink": "true", "cardNumber": digits})
    else:
        phone = digits
        if len(phone) == 9:
            phone = f"992{phone}"
        path = "/m/lk/lk-pay/foreign-by-phone"
        query = urlencode({"countryId": country_id, "deeplink": "true", "phone": phone})
    return f"https://finance.ozon.ru{path}?{query}"


def ozon_links(https_url: str) -> dict[str, str]:
    encoded = quote(https_url, safe="")
    return {
        "browser_url": https_url,
        "ios_url": f"ozonbank://web?url={encoded}",
        "android_url": (
            f"intent://web?url={encoded}#Intent;scheme=ozonbank;package={OZON_PACKAGE};end"
        ),
    }


def tbank_links(card: str, amount: str) -> dict[str, str]:
    digits = _digits(card)
    tail = f"Pay/C2C?amount={quote(str(amount), safe='')}&targetCardNumber={quote(digits, safe='')}"
    ios = f"{TBANK_SCHEME}://Main/{tail}"
    android = (
        f"intent://Main/{tail}#Intent;scheme={TBANK_SCHEME};package={TBANK_ANDROID_PACKAGE};end"
    )
    return {
        "browser_url": "https://www.tbank.ru/auth",
        "ios_url": ios,
        "android_url": android,
    }


def _amount_text(amount: Any) -> str:
    if isinstance(amount, Decimal):
        text = format(amount, "f")
    else:
        text = str(amount or "").strip()
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _format_card(digits: str) -> str:
    return " ".join(digits[i : i + 4] for i in range(0, len(digits), 4)).strip()


def _format_phone(digits: str) -> str:
    if digits.startswith("998") and len(digits) >= 12:
        return f"+{digits}"
    if digits.startswith("+"):
        return digits
    return f"+{digits}" if digits else ""


def _steps(kind: str, bank: str) -> list[str]:
    place = bank or "банк получателя"
    if kind == "phone":
        return [
            "Скопируйте номер телефона.",
            "Откройте Ozon Банк.",
            "Платежи → За рубеж.",
            "Узбекистан → По номеру телефона.",
            "Номер уже в форме. Проверьте его.",
            f"Выберите банк получателя — {place}.",
            "Введите точную сумму и нажмите «Перевести».",
        ]
    return [
        "Скопируйте номер карты.",
        "Откройте приложение Т-Банка.",
        "Платежи → В другую страну.",
        "Узбекистан → На карту или счёт.",
        "Вставьте номер карты.",
        f"Выберите банк получателя — {place}.",
        "Введите точную сумму и подтвердите перевод.",
    ]


def _result(data: dict) -> dict:
    result = data.get("result") if isinstance(data, dict) else None
    return result if isinstance(result, dict) else {}


def checkout_from_result(result: dict, *, method: str, amount: Any) -> dict | None:
    address = str(result.get("address") or "").strip()
    digits = _digits(address)
    if not digits:
        return None
    method_code = (method or str(result.get("method") or "")).strip().lower()
    kind = "card" if _is_card(digits) else "phone"
    bank = str(result.get("bankName") or result.get("bank") or "").strip()
    recipient = " ".join(str(result.get("recipient") or "").split())
    amount_text = _amount_text(result.get("amount") or amount)
    if kind == "card":
        links = tbank_links(digits, amount_text)
        label = "Номер карты"
        shown = _format_card(digits)
        title = "Перевод на карту"
        button = "Открыть Т-Банк"
    else:
        https = ozon_https(digits)
        links = ozon_links(https)
        label = "Номер телефона"
        shown = _format_phone(digits)
        title = "Перевод через Ozon"
        button = "Открыть Ozon Банк"
    return {
        "method": method_code,
        "kind": kind,
        "title": title,
        "button": button,
        "amount": amount_text,
        "currency": "RUB",
        "requisite_label": label,
        "requisite": shown,
        "copy_text": digits if kind == "card" else shown,
        "bank": bank,
        "recipient": recipient,
        "steps": _steps(kind, bank),
        **links,
    }


def our_payment_url(pay_in: Any) -> str:
    ps = ""
    payment_system = getattr(pay_in, "payment_system", None)
    if payment_system is not None:
        ps = getattr(payment_system, "name", "") or ""
    host = (getattr(settings, "PAYMENT_PAGE_URL", None) or "").strip()
    if not host:
        base = (getattr(settings, "PUBLIC_API_URL", None) or "").rstrip("/")
        return f"{base}/{pay_in.id}/" if base else f"/{pay_in.id}/"
    if ps == "SberPay":
        prefix = "payments"
    elif ps == "SBP":
        prefix = "payment"
    else:
        prefix = "pay"
    return f"https://{prefix}.{host}/{pay_in.id}"


def checkout_for_payin(pay_in: Any) -> dict | None:
    from django.core.exceptions import ObjectDoesNotExist

    try:
        session = pay_in.pipay_session
    except ObjectDoesNotExist:
        return None
    if session is None:
        return None
    result = _result(session.create_response or {})
    built = checkout_from_result(result, method=session.method_code or "", amount=pay_in.amount)
    if built is None:
        return None
    built["payment_url"] = our_payment_url(pay_in)
    return built
