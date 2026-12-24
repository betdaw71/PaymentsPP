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
OZON_COUNTRY_NAME = {
    "UZ": "Узбекистан",
    "KG": "Киргизия",
    "TJ": "Таджикистан",
    "VN": "Вьетнам",
}
TBANK_ANDROID_PACKAGES = ("com.idamob.tinkoff.android", "ru.tinkoff.mb.payments")
TBANK_ANDROID_SCHEMES = ("tbank", "tinkoffbank", "bank100000000004")
TBANK_IOS_SCHEMES = (
    "tbank",
    "tinkoffbank",
    "bank100000000004",
    "freelancecase",
)
TBANK_MEMBER_IDS = {
    "vasl": "10094",
    "васл": "10094",
    "dushanbe": "10002",
    "душанбе": "10002",
    "dcity": "10002",
    "dcitybank": "10002",
    "humo": "10025",
    "uzcard": "10025",
    "ipak_yuli": "20001",
    "ipakyuli": "20001",
    "aloqa": "20012",
    "anor": "20026",
    "asaka": "20005",
    "agro": "20002",
    "garant": "20029",
    "poytaxt": "20016",
    "octo": "20038",
    "kapital": "20021",
    "uzum": "20033",
    "tbc": "20020",
    "universal": "20025",
    "alif": "10003",
    "eskhata": "10005",
    "spitamen": "10037",
    "amonat": "10086",
}
_JS_SAFE = "-_.!~*'()"


def _digits(value: str) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def _is_card(digits: str) -> bool:
    return 16 <= len(digits) <= 19 and not digits.startswith(("992", "998", "996"))


def country_for_requisite(raw: str, bank: str = "") -> str:
    text = f"{bank or ''} {raw or ''}".lower()
    if any(token in text for token in ("vietnam", "вьетнам", "vietcombank", "napas", " vnd")):
        return "VN"
    if any(token in text for token in ("узбек", "humo", "uzcard", "узкарт")):
        return "UZ"
    if any(token in text for token in ("кырг", "киргиз", "elcart", "элкарт")):
        return "KG"
    if any(token in text for token in ("таджик", "dushanbe", "душанбе", "korti", "корти")):
        return "TJ"
    digits = _digits(raw)
    if digits.startswith("9704"):
        return "VN"
    if digits.startswith(("998", "8600", "9860")):
        return "UZ"
    if digits.startswith(("996", "9417")):
        return "KG"
    if digits.startswith("992"):
        return "TJ"
    if digits.startswith("84") and 10 <= len(digits) <= 12:
        return "VN"
    if _is_card(digits):
        return "UZ"
    return "TJ"


def explicit_country_for_requisite(raw: str, bank: str = "") -> str:
    """Country only when the phone, card or bank names it. The TJ fallback is omitted."""
    text = f"{bank or ''} {raw or ''}".lower()
    digits = _digits(raw)
    named = any(
        token in text
        for token in (
            "vietnam",
            "вьетнам",
            "vietcombank",
            "napas",
            " vnd",
            "узбек",
            "humo",
            "uzcard",
            "узкарт",
            "кырг",
            "киргиз",
            "elcart",
            "элкарт",
            "таджик",
            "dushanbe",
            "душанбе",
            "korti",
            "корти",
        )
    )
    prefixed = digits.startswith(("9704", "998", "8600", "9860", "996", "9417", "992")) or (
        digits.startswith("84") and 10 <= len(digits) <= 12
    )
    if not named and not prefixed:
        return ""
    return country_for_requisite(raw, bank)


def vietnam_requisite(raw: str, bank: str = "") -> bool:
    """True when the requisite is Vietnam: +84, a 9704 card, a local 0-number, or a Vietnam bank."""
    explicit = explicit_country_for_requisite(raw, bank)
    if explicit:
        return explicit == "VN"
    digits = _digits(raw)
    return digits.startswith("0") and len(digits) == 10


def country_for_destination(cross_border_currency: str) -> str:
    geo = (cross_border_currency or "").strip().upper()
    return {"VND": "VN", "UZS": "UZ", "TJS": "TJ", "KGS": "KG"}.get(geo, "")


def _ozon_phone(requisite: str, country: str = "") -> str:
    digits = _digits(requisite)
    if not digits or _is_card(digits) or digits.startswith("992"):
        return digits
    if country == "VN":
        if digits.startswith("84"):
            return digits
        if digits.startswith("0") and len(digits) == 10:
            return f"84{digits[1:]}"
        if len(digits) == 9:
            return f"84{digits}"
        return digits
    if len(digits) == 9:
        return f"992{digits}"
    return digits


def ozon_https(requisite: str, country: str | None = None, bank: str = "") -> str:
    digits = _digits(requisite)
    geo = country or country_for_requisite(digits, bank)
    if geo == "VN" and _is_card(digits):
        return "https://finance.ozon.ru/m/lk/payments/internal-transfers"
    country_id = OZON_COUNTRY_ID.get(geo)
    if not country_id and geo == "VN":
        # Vietnam has no published Ozon countryId. Keep the phone and do not open Tajikistan.
        phone = _ozon_phone(digits, geo)
        query = urlencode({"deeplink": "true", "phone": phone})
        return f"https://finance.ozon.ru/m/lk/lk-pay/foreign-by-phone?{query}"
    country_id = country_id or OZON_COUNTRY_ID["TJ"]
    if _is_card(digits):
        path = "/m/lk/lk-pay/foreign-by-card"
        query = urlencode({"countryId": country_id, "deeplink": "true", "cardNumber": digits})
    else:
        phone = _ozon_phone(digits, geo)
        path = "/m/lk/lk-pay/foreign-by-phone"
        query = urlencode({"countryId": country_id, "deeplink": "true", "phone": phone})
    return f"https://finance.ozon.ru{path}?{query}"


def ozon_links(https_url: str) -> dict:
    encoded = quote(https_url, safe=_JS_SAFE)
    ios = f"ozonbank://web?url={encoded}"
    android = f"intent://web?url={encoded}#Intent;scheme=ozonbank;package={OZON_PACKAGE};end"
    return {
        "browser_url": https_url,
        "ios_url": ios,
        "android_url": android,
        "ios_urls": [ios, https_url],
        "android_urls": [android, ios, https_url],
    }


def _tbank_amount(amount: str) -> str:
    text = str(amount or "").strip().replace(",", ".")
    try:
        value = Decimal(text)
    except Exception:
        return text or "0"
    if value == value.to_integral():
        return str(int(value))
    return f"{value:.2f}"


def tbank_member_id(bank: str = "") -> str:
    text = (bank or "").strip().lower()
    if "vasl" in text or "васл" in text:
        return "10094"
    if any(token in text for token in ("dushanbe", "душанбе", "dcity")):
        return "10002"
    compact = text.replace(" ", "").replace("-", "").replace("_", "")
    for key, member in TBANK_MEMBER_IDS.items():
        needle = key.replace("-", "").replace("_", "")
        if needle and (needle in compact or compact in needle):
            return member
    return "10002"


def _tbank_tail(requisite: str, amount: str, bank: str = "") -> str:
    digits = _digits(requisite)
    amount_text = quote(_tbank_amount(amount), safe=_JS_SAFE)
    if _is_card(digits):
        card = quote(digits, safe=_JS_SAFE)
        return f"Pay/C2C?amount={amount_text}&targetCardNumber={card}"
    phone = _ozon_phone(digits) or digits
    member = quote(tbank_member_id(bank), safe=_JS_SAFE)
    return (
        f"PayByMobileNumber?numberPhone=%2B{quote(phone, safe=_JS_SAFE)}"
        f"&amount={amount_text}&bankMemberId={member}"
    )


def tbank_links(card: str, amount: str, bank: str = "") -> dict:
    tail = _tbank_tail(card, amount, bank)
    ios_urls = [f"{scheme}://Main/{tail}" for scheme in TBANK_IOS_SCHEMES]
    android_urls = []
    for scheme in TBANK_ANDROID_SCHEMES:
        for package in TBANK_ANDROID_PACKAGES:
            android_urls.append(
                f"intent://Main/{tail}#Intent;scheme={scheme};package={package};end"
            )
        android_urls.append(f"{scheme}://Main/{tail}")
    browser = "https://www.tbank.ru/auth"
    return {
        "browser_url": browser,
        "ios_url": ios_urls[0],
        "android_url": android_urls[0],
        "ios_urls": ios_urls + [browser],
        "android_urls": android_urls + [browser],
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
    if kind == "card":
        return "click-uzcard.svg"
    return "click-defaultbank.svg"


def _steps(kind: str, bank: str, *, sender: str, country: str) -> list[dict[str, str]]:
    place = bank or "банк получателя"
    country_name = OZON_COUNTRY_NAME.get(country, "Узбекистан")
    if sender == "ozon":
        way = "По номеру карты" if kind == "card" else "По номеру телефона"
        field = "Карта" if kind == "card" else "Телефон"
        rows = [
            ("click-ozon-01.png", "Платежи", "В приложении Ozon Банка откройте раздел «Платежи»."),
            ("click-ozon-02.png", "За рубеж", "В разделе платежей нажмите «За рубеж»."),
            ("click-ozon-03.png", country_name, f"Выберите или найдите в поиске «{country_name}»."),
            ("click-ozon-04.png", way, f"В способах перевода нажмите «{way}»."),
            ("click-ozon-05.png", field, "Реквизит уже подставлен из ссылки — проверьте его. Если поле пустое, вставьте из буфера."),
            ("click-ozon-06.png", "Банк", f"В списке банков нажмите «{place}»."),
            ("click-ozon-07.png", "Сумма", "В «Получатель» вставьте фамилию и имя (копируются по отдельности), введите сумму и нажмите «Продолжить»."),
            ("click-ozon-08.png", "Перевести", "Проверьте данные и нажмите «Перевести»."),
        ]
    else:
        way = "По номеру карты" if kind == "card" else "По номеру телефона"
        rows = [
            ("click-tbank-01.png", "Платежи", "На главном экране перейдите в раздел «Платежи»."),
            ("click-tbank-02.png", "В другую страну", "В разделе «Переводы» нажмите «В другую страну»."),
            ("click-tbank-03.png", country_name, f"В списке стран выберите «{country_name}»."),
            ("click-tbank-04.png", way, f"Выберите «{way}»."),
            ("click-tbank-05.png", "Перевести", "Проверьте данные, укажите сумму и нажмите «Перевести»."),
        ]
    # These screenshots were captured on the Uzbekistan and Tajikistan flows.
    stale_for_vietnam = {
        "click-ozon-03.png",
        "click-ozon-04.png",
        "click-ozon-05.png",
        "click-ozon-06.png",
        "click-ozon-07.png",
        "click-ozon-08.png",
    }
    steps = []
    for image, title, text in rows:
        hide = country == "VN" and image in stale_for_vietnam
        steps.append({
            "image": "" if hide else f"/payment-page-assets/{image}",
            "title": title,
            "text": text,
        })
    return steps


def _qr_image(value: str) -> str:
    from basics.qr_payload import _make_qr_data_uri

    return _make_qr_data_uri(value) if value else ""


def _result(data: dict) -> dict:
    result = data.get("result") if isinstance(data, dict) else None
    return result if isinstance(result, dict) else {}


def checkout_from_result(
    result: dict,
    *,
    method: str,
    amount: Any,
    cross_border_currency: str = "",
) -> dict | None:
    address = str(result.get("address") or "").strip()
    digits = _digits(address)
    if not digits:
        return None
    method_code = (method or str(result.get("method") or "")).strip().lower()
    kind = "card" if _is_card(digits) else "phone"
    bank = str(result.get("bankName") or result.get("bank") or "").strip()
    recipient = " ".join(str(result.get("recipient") or "").split())
    amount_text = _amount_text(result.get("amount") or amount)
    sender = _sender_for_method(method_code, kind)
    destination = country_for_destination(cross_border_currency)
    requisite_country = explicit_country_for_requisite(digits, bank)
    if destination and requisite_country and destination != requisite_country:
        country = requisite_country
    else:
        country = destination or country_for_requisite(digits, bank)
    if sender == "tbank":
        links = tbank_links(digits, amount_text, bank)
        kicker = "Оплата с Т‑Банка в 1 клик"
        chip = "click-tbank.svg"
        qr_value = links["ios_url"]
    else:
        https = ozon_https(digits, country, bank)
        links = ozon_links(https)
        kicker = "Оплата с Ozon в 1 клик"
        chip = "click-ozon.svg"
        qr_value = links["browser_url"]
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
            "value": _format_phone(_ozon_phone(digits, country) or digits),
            "copy": _ozon_phone(digits, country) or digits,
        }]
    fields.extend(_name_fields(recipient, latin=sender == "ozon"))
    return {
        "method": method_code,
        "kind": kind,
        "kicker": kicker,
        "button": "Оплатить в один клик",
        "chip": chip,
        "amount": amount_text,
        "amount_label": _format_amount(amount_text),
        "currency": "RUB",
        "fields": fields,
        "bank": bank,
        "bank_logo": _bank_logo(bank, kind),
        "country": OZON_COUNTRY_NAME.get(country, "Узбекистан"),
        "recipient": recipient,
        "steps": _steps(kind, bank, sender=sender, country=country),
        "qr_image": _qr_image(qr_value),
        **links,
    }


def _sender_for_method(method_code: str, kind: str) -> str:
    code = (method_code or "").strip().lower()
    if "tbank" in code or "tinkoff" in code:
        return "tbank"
    if "ozon" in code or code.startswith("m2on") or code in {"ozonsbp", "ozon_sbp", "m2ovnd"}:
        return "ozon"
    return "tbank" if kind == "card" else "ozon"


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
    built = checkout_from_result(
        result,
        method=session.method_code or "",
        amount=pay_in.amount,
        cross_border_currency=getattr(pay_in, "cross_border_currency", "") or "",
    )
    if built is None:
        return None
    built["payment_url"] = our_payment_url(pay_in)
    return built
