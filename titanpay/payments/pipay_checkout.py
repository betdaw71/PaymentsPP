"""Our checkout for PiPay H2H requisites.

The shop returns a card or a phone. The player stays on pay.{our domain}:
the same Ozon and T-Bank links their page builds, with our requisites filled in.
"""
from __future__ import annotations

import re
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
COUNTRY_LABEL = {
    "UZ": "Узбекистан",
    "KG": "Кыргызстан",
    "TJ": "Таджикистан",
}
# The shop method chooses the country when it is known.
METHOD_GEO = {
    "m2ontjs": "TJ",
    "ozonsbp": "UZ",
    "m2tbank": "UZ",
}
TBANK_ANDROID_PACKAGE = "com.idamob.tinkoff.android"
TBANK_SCHEME = "tbank"


def _digits(value: str) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def _is_card(digits: str) -> bool:
    return 16 <= len(digits) <= 19 and not digits.startswith(("992", "998", "996"))


def geo_for(method: str, raw: str) -> str:
    code = (method or "").strip().lower()
    if code in METHOD_GEO:
        return METHOD_GEO[code]
    return country_for_requisite(raw)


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


_SURNAME = re.compile(r"(ov|ev|ova|eva|zoda|zade|ов|ев|ова|ева|зода|ин|ина)$", re.IGNORECASE)
_PATRONYMIC = re.compile(r"(ovich|evich|ovna|evna|вич|вна)$", re.IGNORECASE)
_PHONE_GROUPS = {"992": (3, 2, 2, 2), "998": (2, 3, 2, 2), "996": (3, 2, 2, 2), "7": (3, 3, 2, 2)}


def _amount_text(amount: Any) -> str:
    if isinstance(amount, Decimal):
        text = format(amount, "f")
    else:
        text = str(amount or "").strip()
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _format_amount(amount_text: str) -> str:
    try:
        value = Decimal(amount_text)
    except Exception:
        return amount_text
    if value == value.to_integral():
        grouped = f"{int(value):,}".replace(",", " ")
        return f"{grouped} ₽"
    return f"{value:.2f} ₽"


def _format_card(digits: str) -> str:
    return " ".join(digits[i : i + 4] for i in range(0, len(digits), 4)).strip()


def _format_phone(digits: str) -> str:
    for prefix, groups in _PHONE_GROUPS.items():
        if not digits.startswith(prefix):
            continue
        rest = digits[len(prefix) :]
        if len(rest) != sum(groups):
            continue
        parts = []
        cursor = 0
        for size in groups:
            parts.append(rest[cursor : cursor + size])
            cursor += size
        return f"+{prefix} {' '.join(parts)}"
    return f"+{digits}" if digits else ""


def _split_name(raw: str) -> tuple[str, str, str] | None:
    words = [part for part in raw.split() if part]
    if len(words) < 2:
        return None
    patronymic = ""
    index = next((i for i, word in enumerate(words) if i > 0 and _PATRONYMIC.search(word)), -1)
    if index >= 0:
        patronymic = words[index]
        words = [word for i, word in enumerate(words) if i != index]
    if len(words) < 2:
        return None
    first_word, last_word = words[0], words[-1]
    if _SURNAME.search(first_word) and not _SURNAME.search(last_word):
        last_name, first_name = first_word, " ".join(words[1:])
    else:
        last_name, first_name = last_word, " ".join(words[:-1])
    return first_name.upper(), last_name.upper(), patronymic.upper()


def _name_fields(raw: str, *, latin: bool) -> list[dict[str, str]]:
    parsed = _split_name(raw)
    if parsed is None:
        text = raw.strip().upper()
        if not text:
            return []
        return [{"id": "name", "label": "Получатель", "value": text, "copy": text}]
    first_name, last_name, patronymic = parsed
    last = {"id": "lastName", "label": "Фамилия получателя", "value": last_name, "copy": last_name}
    first = {"id": "firstName", "label": "Имя получателя", "value": first_name, "copy": first_name}
    if latin:
        return [last, first]
    fields = [first, last]
    if patronymic:
        fields.append({"id": "middleName", "label": "Отчество получателя", "value": patronymic, "copy": patronymic})
    return fields


def _bank_logo(bank: str, kind: str) -> str:
    name = (bank or "").lower()
    if "octo" in name or "окто" in name:
        return "click-octobank.svg"
    if "душанбе" in name or "dushanbe" in name or "dcbank" in name:
        return "click-dushanbe.svg"
    if kind == "card":
        return "click-uzcard.svg"
    return "click-defaultbank.svg"


def _steps(kind: str, bank: str, geo: str) -> list[dict[str, str]]:
    place = bank or "банк получателя"
    country = COUNTRY_LABEL.get(geo, COUNTRY_LABEL["TJ"])
    if kind == "phone" and geo == "TJ":
        # The Ozon link already opens foreign-by-phone with the Tajikistan countryId and the phone.
        rows = [
            ("click-ozon-01.png", "Оплатить", "Нажмите «Оплатить в один клик». Откроется Ozon Банк: страна уже Таджикистан, номер получателя подставлен ссылкой."),
            ("click-ozon-05.png", "Телефон", "Проверьте номер. Если поле пустое, вставьте его из буфера — он копируется вместе с переходом."),
            ("click-ozon-07.png", "Банк и получатель", f"Банк должен быть строго «{place}». В «Получатель» вставьте фамилию и имя (копируются по отдельности) и введите сумму с этой страницы."),
            ("click-ozon-08.png", "Перевести", "Проверьте данные и нажмите «Перевести»."),
        ]
    elif kind == "phone":
        rows = [
            ("click-ozon-01.png", "Платежи", "В приложении Ozon Банка откройте раздел «Платежи»."),
            ("click-ozon-02.png", "За рубеж", "В разделе платежей нажмите «За рубеж»."),
            ("click-ozon-03.png", country, f"Выберите или найдите в поиске «{country}»."),
            ("click-ozon-04.png", "По номеру", "В способах перевода нажмите «По номеру телефона»."),
            ("click-ozon-05.png", "Телефон", "Номер уже подставлен из ссылки — проверьте его. Если поле пустое, вставьте из буфера."),
            ("click-ozon-06.png", "Банк", f"В списке банков нажмите «{place}»."),
            ("click-ozon-07.png", "Сумма", "В «Получатель» вставьте фамилию и имя (копируются по отдельности), введите сумму и нажмите «Продолжить»."),
            ("click-ozon-08.png", "Перевести", "Проверьте данные и нажмите «Перевести»."),
        ]
    else:
        rows = [
            ("click-tbank-01.png", "Платежи", "На главном экране перейдите в раздел «Платежи»."),
            ("click-tbank-02.png", "В другую страну", "В разделе «Переводы» нажмите «В другую страну»."),
            ("click-tbank-03.png", country, f"В списке стран выберите «{country}»."),
            ("click-tbank-04.png", "По номеру карты", "Выберите «По номеру карты»."),
            ("click-tbank-05.png", "Перевести", "Проверьте данные, укажите сумму и нажмите «Перевести»."),
        ]
    return [{"image": f"/payment-page-assets/{image}", "title": title, "text": text} for image, title, text in rows]


def _qr_image(value: str) -> str:
    from basics.qr_payload import _make_qr_data_uri

    return _make_qr_data_uri(value) if value else ""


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
    geo = geo_for(method_code, digits)
    use_ozon = kind == "phone" or method_code in {"ozonsbp", "m2ontjs"}
    bank = str(result.get("bankName") or result.get("bank") or "").strip()
    recipient = " ".join(str(result.get("recipient") or "").split())
    amount_text = _amount_text(result.get("amount") or amount)
    if use_ozon:
        https = ozon_https(digits, geo)
        links = ozon_links(https)
        if kind == "card":
            fields = [{
                "id": "card",
                "label": "Номер карты получателя",
                "value": _format_card(digits),
                "copy": digits,
            }]
        else:
            fields = [{
                "id": "phone",
                "label": "Телефон получателя",
                "value": _format_phone(digits),
                "copy": digits,
            }]
        kicker = "Оплата с Ozon · Таджикистан" if geo == "TJ" else "Оплата с Ozon в 1 клик"
        chip = "click-ozon.svg"
        qr_value = links["browser_url"]
        step_kind = "phone" if kind == "phone" else "card"
    else:
        links = tbank_links(digits, amount_text)
        fields = [{
            "id": "card",
            "label": "Номер карты получателя",
            "value": _format_card(digits),
            "copy": digits,
        }]
        kicker = "Оплата с Т‑Банка в 1 клик"
        chip = "click-tbank.svg"
        qr_value = links["ios_url"]
        step_kind = "card"
    fields.extend(_name_fields(recipient, latin=use_ozon))
    return {
        "method": method_code,
        "kind": kind,
        "geo": geo,
        "kicker": kicker,
        "button": "Оплатить в один клик",
        "chip": chip,
        "amount": amount_text,
        "amount_label": _format_amount(amount_text),
        "currency": "RUB",
        "fields": fields,
        "bank": bank,
        "bank_logo": _bank_logo(bank, kind),
        "country": COUNTRY_LABEL.get(geo, COUNTRY_LABEL["TJ"]),
        "recipient": recipient,
        "steps": _steps(step_kind, bank, geo),
        "qr_image": _qr_image(qr_value),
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
