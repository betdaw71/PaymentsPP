"""Checkout ПСБ → Таджикистан: диплинки приложения, QR и шаги инструкции.

Телефон открывает перевод за рубеж через СБП. QR на компьютере ведёт на тот же
диплинк, чтобы телефон открыл приложение ПСБ. Если диплинк не сработал, страница
показывает ручные шаги.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any
from urllib.parse import quote, urlencode

PSB_SCHEME = "psbmobile"
PSB_ANDROID_PACKAGE = "logo.com.mbanking"
PSB_SBP_MEMBER = "bank100000000010"
PSB_TRANSBORDER_OPERATION = "210001"
PSB_VASL_OPERATION = "17850"
PSB_FOREIGN_BANK_VASL = "200000000032"
PSB_ABROAD_CODE = "204"
PSB_PHONE_CODE = "191"

_VASL_MARKERS = ("vasl", "васл", "nbko", "нбко")
_DUSHANBE_MARKERS = ("dushanbe", "душанбе", "dcity")


def _digits(value: Any) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def tajik_phone(value: Any) -> str:
    digits = _digits(value)
    if len(digits) == 9:
        return f"992{digits}"
    if digits.startswith("992") and len(digits) >= 12:
        return digits[:12]
    return ""


def format_phone(value: Any) -> str:
    phone = tajik_phone(value)
    if not phone:
        return ""
    local = phone[3:]
    return f"+992 {local[:2]} {local[2:5]} {local[5:]}"


def format_card(value: Any) -> str:
    digits = _digits(value)
    return " ".join(digits[i : i + 4] for i in range(0, len(digits), 4))


def amount_text(amount: Any) -> str:
    if isinstance(amount, Decimal):
        raw = amount
    else:
        try:
            raw = Decimal(str(amount or "0").replace(" ", "").replace(",", "."))
        except (InvalidOperation, ValueError):
            return "0"
    if raw == raw.to_integral():
        return str(int(raw))
    quantized = raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return format(quantized, "f").rstrip("0").rstrip(".")


def amount_label(amount: Any) -> str:
    text = amount_text(amount)
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError):
        return f"{text} ₽"
    if value == value.to_integral():
        grouped = f"{int(value):,}".replace(",", " ")
        return f"{grouped} ₽"
    whole, frac = f"{value:.2f}".split(".")
    grouped = f"{int(whole):,}".replace(",", " ")
    return f"{grouped},{frac} ₽"


def recipient_bank_label(bank: str) -> str:
    lowered = (bank or "").strip().lower()
    if any(marker in lowered for marker in _DUSHANBE_MARKERS):
        return "Душанбе Сити"
    if any(marker in lowered for marker in _VASL_MARKERS) or not lowered:
        return "НБКО Васл"
    return (bank or "").strip() or "НБКО Васл"


def foreign_bank_id(bank: str) -> str:
    lowered = (bank or "").strip().lower()
    if any(marker in lowered for marker in _VASL_MARKERS) or not lowered:
        return PSB_FOREIGN_BANK_VASL
    return PSB_FOREIGN_BANK_VASL


def _psb_url(path: str, query: dict[str, str] | None = None) -> str:
    base = f"{PSB_SCHEME}://auth/{path.lstrip('/')}"
    if not query:
        return base
    return f"{base}?{urlencode(query, quote_via=quote)}"


def android_intent(url: str) -> str:
    tail = url.split("://", 1)[-1]
    return f"intent://{tail}#Intent;scheme={PSB_SCHEME};package={PSB_ANDROID_PACKAGE};end"


def phone_deeplinks(phone: str, amount: Any, bank: str) -> list[str]:
    """Каскад открытия ПСБ. Сумма в форме СБП часто не подставляется, её вводят вручную."""
    number = tajik_phone(phone)
    if not number:
        return []
    bank_id = foreign_bank_id(bank)
    debit = amount_text(amount)
    links = [
        _psb_url(
            f"msOperations/{PSB_TRANSBORDER_OPERATION}",
            {"ForeignBankId": bank_id, "RecipientPhoneNumber": number},
        ),
        _psb_url(
            "msOperations/FAST_TRANSFER_TRANSBORDER_OUTCOME_TRANSFER",
            {"ForeignBankId": bank_id, "RecipientPhoneNumber": number},
        ),
        _psb_url(
            f"msOperations/{PSB_TRANSBORDER_OPERATION}",
            {"ReceiverPhoneNumber": number},
        ),
        _psb_url(
            f"operations/{PSB_VASL_OPERATION}",
            {"1": number, "5": debit} if debit and debit != "0" else {"1": number},
        ),
        _psb_url("payments", {"code": PSB_ABROAD_CODE}),
        _psb_url(f"operations/{PSB_VASL_OPERATION}"),
        _psb_url("payments", {"code": PSB_PHONE_CODE}),
        f"{PSB_SBP_MEMBER}://",
    ]
    seen: set[str] = set()
    ordered: list[str] = []
    for link in links:
        if link not in seen:
            seen.add(link)
            ordered.append(link)
    return ordered


def _qr_image(value: str) -> str:
    if not value:
        return ""
    from basics.qr_payload import _make_qr_data_uri

    return _make_qr_data_uri(value)


def _steps(bank_label: str, amount: str, *, vasl: bool) -> list[dict[str, str]]:
    bank_step = f"В списке банков нажмите «{bank_label}»."
    steps = [
        {
            "title": "Платежи",
            "text": "Если кнопка не открыла форму, на главном экране перейдите в «Платежи».",
            "image": "/instructions/psb-vasl-1.png",
        },
        {
            "title": "За рубеж",
            "text": "В разделе переводов нажмите «За рубеж».",
            "image": "/instructions/psb-vasl-2.png",
        },
        {
            "title": "Таджикистан",
            "text": "В списке стран выберите «Таджикистан».",
            "image": "/instructions/psb-vasl-3.png",
        },
        {
            "title": "По номеру",
            "text": "Выберите перевод «По номеру телефона».",
            "image": "/instructions/psb-vasl-4.png",
        },
        {
            "title": "Банк",
            "text": bank_step,
            "image": "/instructions/psb-vasl-5.png" if vasl else "",
        },
        {
            "title": "Реквизиты",
            "text": f"Введите сумму {amount} и номер телефона получателя.",
            "image": "/instructions/psb-vasl-6.png",
        },
        {
            "title": "Подтверждение",
            "text": "Проверьте данные и нажмите «Далее», затем «Подтвердить».",
            "image": "/instructions/psb-vasl-7.png",
        },
        {
            "title": "Если открылась форма СБП",
            "text": "Кнопка может сразу открыть перевод за рубеж. Номер уже стоит в форме.",
            "image": "",
        },
        {
            "title": "Сумма списания",
            "text": "Справа нажмите «Сумма списания». Вкладку «Сумма зачисления» не заполняйте.",
            "image": "",
        },
        {
            "title": "Сумма",
            "text": f"В поле «Сумма списания» вставьте {amount}.",
            "image": "",
        },
        {
            "title": "Дарение",
            "text": "Нажмите «Назначение платежа» и выберите «Дарение». Не выбирайте «Оплата услуг».",
            "image": "",
        },
        {
            "title": "Рассчитать",
            "text": "Нажмите «Рассчитать», проверьте сумму зачисления и подтвердите перевод.",
            "image": "",
        },
    ]
    return steps


def build_psb_click_checkout(
    *,
    amount: Any,
    phone: str = "",
    card: str = "",
    bank: str = "",
    owner: str = "",
    payment_url: str = "",
) -> dict[str, Any] | None:
    number = tajik_phone(phone)
    card_digits = _digits(card)
    if not number and not card_digits:
        return None

    label = recipient_bank_label(bank)
    vasl = label == "НБКО Васл"
    debit = amount_text(amount)
    pretty = amount_label(amount)
    fields: list[dict[str, str]] = []
    if number:
        fields.append(
            {
                "id": "phone",
                "label": "Телефон получателя",
                "value": format_phone(number),
                "copy": number,
            }
        )
    elif card_digits:
        fields.append(
            {
                "id": "card",
                "label": "Номер карты получателя",
                "value": format_card(card_digits),
                "copy": card_digits,
            }
        )
    owner_text = " ".join(str(owner or "").split())
    if owner_text:
        fields.append(
            {
                "id": "name",
                "label": "Получатель",
                "value": owner_text,
                "copy": owner_text,
            }
        )

    links = phone_deeplinks(number, amount, bank) if number else [f"{PSB_SBP_MEMBER}://"]
    primary = links[0]
    qr_value = primary if number else (payment_url or primary)
    return {
        "sender": "psb",
        "kind": "phone" if number else "card",
        "kicker": "Оплата с ПСБ",
        "button": "Оплатить в ПСБ",
        "paid": "Я оплатил",
        "chip": "click-psb.svg",
        "amount": debit,
        "amount_label": pretty,
        "currency": "RUB",
        "fields": fields,
        "bank": label,
        "bank_logo": "click-psb.svg",
        "country": "Таджикистан",
        "recipient": owner_text,
        "warning": "Оплата принимается только переводом из ПСБ",
        "warning_sub": "Переводы из других банков не принимаются.",
        "exact": f"Оплатите ровно {pretty} одним переводом",
        "ios_url": primary,
        "android_url": android_intent(primary) if primary.startswith(f"{PSB_SCHEME}://") else primary,
        "urls": links,
        "qr_value": qr_value,
        "qr_image": _qr_image(qr_value),
        "qr_caption": "Отсканируйте QR-код с помощью смартфона, чтобы оплатить в один клик",
        "steps": _steps(label, pretty, vasl=vasl),
        "payment_url": payment_url,
    }


def checkout_for_payin(pay_in: Any, payment_details: dict[str, Any] | None = None) -> dict[str, Any] | None:
    from payments.psb_deeplinks import uses_psb_mobcom_page
    from payments.psb_payform import uses_psb_transgran_page

    if uses_psb_mobcom_page(pay_in) or not uses_psb_transgran_page(pay_in):
        return None
    details = payment_details or {}
    return build_psb_click_checkout(
        amount=getattr(pay_in, "amount", None),
        phone=str(details.get("phone") or ""),
        card=str(details.get("card_number") or ""),
        bank=str(details.get("bank") or ""),
        owner=str(details.get("owner") or ""),
    )
