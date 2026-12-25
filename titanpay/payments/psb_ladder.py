"""Лестница открытия ПСБ, как на странице PiPay.

Для телефона собираются те же варианты перевода, которые их форма держит
в запасе: операция 210001, трансграничный перевод, ReceiverPhoneNumber,
operations/17850 с суммой и телефоном, затем коды платежей 204 и 191.
На Android перед каждой схемой идёт intent пакета logo.com.mbanking.
iOS получает те же схемы psbmobile. В конце остаётся схема СБП
bank100000000010://. Сайт банка в автоматический перебор не входит,
чтобы не уводить плательщика со страницы оплаты.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from urllib.parse import quote

PSB_SCHEME = "psbmobile"
PSB_ANDROID_PACKAGE = "logo.com.mbanking"
PSB_VASL_BANK_ID = "200000000011"
PSB_FALLBACK_BANK_ID = "200000000032"
PSB_SBP_URL = "bank100000000010://"

_AUTH = f"{PSB_SCHEME}://auth"


def _digits(value: str) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def psb_ladder_phone(phone: str) -> str:
    digits = _digits(phone)
    if len(digits) == 9:
        return f"992{digits}"
    if digits.startswith("992") and len(digits) >= 12:
        return digits[:12]
    return ""


def psb_ladder_amount(amount) -> str:
    if amount is None or amount == "":
        return ""
    text = str(amount).strip().replace(" ", "").replace(",", ".")
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError):
        return ""
    if value <= 0:
        return ""
    if value == value.to_integral_value():
        return str(int(value))
    return f"{value:.2f}"


def _query(pairs: list[tuple[str, str]]) -> str:
    return "&".join(f"{quote(key, safe='')}={quote(value, safe='')}" for key, value in pairs if value)


def _ms_operation(operation: str, bank_id: str, field: str, phone: str) -> str:
    query = _query([("ForeignBankId", bank_id), (field, phone)])
    return f"{_AUTH}/msOperations/{operation}?{query}"


def android_intent(url: str) -> str:
    path = url.replace(f"{PSB_SCHEME}://", "", 1)
    return f"intent://{path}#Intent;scheme={PSB_SCHEME};package={PSB_ANDROID_PACKAGE};end"


def psb_scheme_ladder(*, phone: str, amount=None) -> list[str]:
    """Схемы psbmobile в порядке запаса PiPay. Пустой список, если телефона нет."""
    digits = psb_ladder_phone(phone)
    if not digits:
        return []
    amount_text = psb_ladder_amount(amount)
    urls: list[str] = []
    for bank_id in (PSB_VASL_BANK_ID, PSB_FALLBACK_BANK_ID):
        urls.append(_ms_operation("210001", bank_id, "RecipientPhoneNumber", digits))
        urls.append(
            _ms_operation(
                "FAST_TRANSFER_TRANSBORDER_OUTCOME_TRANSFER",
                bank_id,
                "RecipientPhoneNumber",
                digits,
            )
        )
        urls.append(_ms_operation("210001", bank_id, "ReceiverPhoneNumber", digits))
    operation_query = _query([("1", amount_text), ("5", digits)])
    operation = f"{_AUTH}/operations/17850"
    urls.append(f"{operation}?{operation_query}" if operation_query else operation)
    urls.extend(
        [
            f"{_AUTH}/payments?code=204",
            f"{_AUTH}/payments/204",
            f"{_AUTH}/payments?code=191",
            f"{_AUTH}/payments/191",
            f"{_AUTH}/payments/191?code=191",
            PSB_SBP_URL,
        ]
    )
    seen: set[str] = set()
    ordered: list[str] = []
    for url in urls:
        if url and url not in seen:
            seen.add(url)
            ordered.append(url)
    return ordered


def psb_android_ladder(*, phone: str, amount=None) -> list[str]:
    urls: list[str] = []
    for url in psb_scheme_ladder(phone=phone, amount=amount):
        if url.startswith(f"{PSB_SCHEME}://"):
            urls.append(android_intent(url))
        urls.append(url)
    return urls


def psb_ios_ladder(*, phone: str, amount=None) -> list[str]:
    return psb_scheme_ladder(phone=phone, amount=amount)


def build_psb_platform_ladders(*, phone: str, amount=None) -> dict:
    schemes = psb_scheme_ladder(phone=phone, amount=amount)
    if not schemes:
        return {}
    android_urls = psb_android_ladder(phone=phone, amount=amount)
    ios_urls = psb_ios_ladder(phone=phone, amount=amount)
    return {
        "phone": psb_ladder_phone(phone),
        "android_url": schemes[0],
        "ios_url": schemes[0],
        "android_urls": android_urls,
        "ios_urls": ios_urls,
        "urls": schemes,
    }
