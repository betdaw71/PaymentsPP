"""Backup 1wpay-style click page: PSB and Uralsib native deeplinks.

PSB (from 1wpay PaymentClickPsbLayout):
  transgran phone — psbmobile://auth/msOperations/210001?ForeignBankId=200000000011&RecipientPhoneNumber=
  iOS scheme      — bank100000000010:// (NSPK id of ПСБ)
  account         — psbmobile://auth/msOperations/512001?EventParametersJson=...
  GOST QR         — ST00012|Purpose=...|Name=...|PersonalAcc=...|Sum=<kopecks>

Uralsib (from payment-page.pay1291mr12.com): click URLs come from their API and
are opened sequentially via window.location.href. Live invoice was expired, so
we ship the same sequential open of NSPK / app schemes that actually launch
Уралсиб (bank100000000007, uralsibonline, ru.bankuralsib.mb.android).
Desktop QR is the hosted payment-page URL — same as 1wpay click.
"""
from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from urllib.parse import quote

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist

from payments.pipay_checkout import (
    _amount_text,
    _digits,
    _format_amount,
    _format_card,
    _format_phone,
    _name_fields,
    _qr_image,
    our_payment_url,
)

PSB_ANDROID_SCHEME = "psbmobile"
PSB_IOS_SCHEME = "bank100000000010"
PSB_ANDROID_PACKAGE = "ru.ftc.faktura.psb"
PSB_FOREIGN_BANK_ID = "200000000011"  # 1wpay constant for TJ / Dushanbe City
PSB_ACCOUNT_OP = "512001"
PSB_PHONE_OP = "210001"

URALSIB_NSPK = "100000000007"
URALSIB_ANDROID_PACKAGE = "ru.bankuralsib.mb.android"
URALSIB_LETO_PACKAGE = "ru.letobank.Prometheus"
URALSIB_IOS_SCHEME = f"bank{URALSIB_NSPK}"
URALSIB_APP_SCHEME = "uralsibonline"

_PAYMENT_DESC = "Перевод денежных средств"


def _ps_name(pay_in: Any) -> str:
    ps = getattr(pay_in, "payment_system", None)
    return (getattr(ps, "name", None) or "").strip()


def _melbet_method(pay_in: Any) -> str:
    try:
        session = pay_in.melbet_session
    except (ObjectDoesNotExist, AttributeError):
        return ""
    if session is None:
        return ""
    return (getattr(session, "melbet_method", None) or "").strip().lower()


def click_sender_for_payin(pay_in: Any) -> str:
    """psb | uralsib | empty — which native app the click page opens."""
    name = _ps_name(pay_in)
    lowered = name.lower()
    if lowered == "uralsib":
        return "uralsib"
    from trade.routing.ps_names import psb_bank_ps_names

    if lowered == "psb" or lowered in {item.lower() for item in psb_bank_ps_names()}:
        return "psb"
    method = _melbet_method(pay_in)
    if "uralsib" in method:
        return "uralsib"
    if method.startswith("psb") or method == "click":
        return "psb"
    return ""


def uses_click_page(pay_in: Any, request=None) -> bool:
    """Uralsib always; PSB family when ?tpl=click / ?payment_method=click or CLICK_PAYMENT_PAGE=1."""
    sender = click_sender_for_payin(pay_in)
    if sender == "uralsib":
        return True
    if sender != "psb":
        return False
    if request is not None:
        query = request.GET
        tpl = (query.get("tpl") or query.get("payment_method") or "").strip().lower()
        if tpl == "click":
            return True
    return bool(getattr(settings, "CLICK_PAYMENT_PAGE_ENABLED", False))


def _scheme(ios: bool, android: str, apple: str) -> str:
    return apple if ios else android


def _android_intent(scheme: str, host_path: str, package: str) -> str:
    target = host_path or "open"
    return f"intent://{target}#Intent;scheme={scheme};package={package};end"


def psb_phone_deeplink(phone: str, *, ios: bool = False) -> str:
    digits = _digits(phone)
    scheme = _scheme(ios, PSB_ANDROID_SCHEME, PSB_IOS_SCHEME)
    return (
        f"{scheme}://auth/msOperations/{PSB_PHONE_OP}"
        f"?ForeignBankId={PSB_FOREIGN_BANK_ID}&RecipientPhoneNumber={digits}"
    )


def psb_phone_fallbacks(phone: str, *, ios: bool = False) -> list[str]:
    """1wpay also had operations 25835 / 17836 (phone + amount-less)."""
    digits = _digits(phone)
    scheme = _scheme(ios, PSB_ANDROID_SCHEME, PSB_IOS_SCHEME)
    return [
        f"{scheme}://auth/operations/25835?1={digits}&2=",
        f"{scheme}://auth/operations/17836?1=&5={digits}",
    ]


def psb_account_payload(account: str, name: str, amount: Any) -> str:
    amount_text = _amount_text(amount)
    try:
        total = int(round(float(Decimal(amount_text))))
    except Exception:
        total = 0
    return json.dumps(
        {
            "TransferDirection": 1,
            "TransferKind": 3,
            "PaymentReceiverType": 1,
            "ReceiverName": (name or "").strip(),
            "ReceiverAccountNumber": _digits(account) or str(account or "").strip(),
            "Sum": total,
            "PaymentDesc": _PAYMENT_DESC,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


def psb_account_deeplink(account: str, name: str, amount: Any, *, ios: bool = False) -> str:
    payload = psb_account_payload(account, name, amount)
    scheme = _scheme(ios, PSB_ANDROID_SCHEME, PSB_IOS_SCHEME)
    return f"{scheme}://auth/msOperations/{PSB_ACCOUNT_OP}?EventParametersJson={quote(payload, safe='')}"


def psb_gost_qr(account: str, name: str, amount: Any) -> str:
    amount_text = _amount_text(amount)
    try:
        kopecks = int(round(float(Decimal(amount_text)) * 100))
    except Exception:
        kopecks = 0
    holder = (name or "").strip()
    acc = _digits(account) or str(account or "").strip()
    return f"ST00012|Purpose={_PAYMENT_DESC}|Name={holder}|PersonalAcc={acc}|Sum={kopecks}"


def uralsib_deeplink_candidates(*, ios: bool = False, card: str = "", amount: str = "") -> list[str]:
    """Sequential open list, same pattern as pay1291 `Ki(urls)`."""
    nspk = f"{URALSIB_IOS_SCHEME}://"
    app = f"{URALSIB_APP_SCHEME}://"
    digits = _digits(card)
    amt = quote(str(amount or ""), safe="")
    extras: list[str] = []
    if digits:
        extras.extend(
            [
                f"{URALSIB_IOS_SCHEME}://transfer?card={digits}&amount={amt}",
                f"{URALSIB_APP_SCHEME}://transfer?card={digits}&amount={amt}",
            ]
        )
    if ios:
        return extras + [nspk, app]
    intents = [
        _android_intent(URALSIB_IOS_SCHEME, "", URALSIB_ANDROID_PACKAGE),
        _android_intent(URALSIB_APP_SCHEME, "", URALSIB_ANDROID_PACKAGE),
        _android_intent(URALSIB_APP_SCHEME, "", URALSIB_LETO_PACKAGE),
    ]
    if digits:
        host = f"transfer?card={digits}&amount={amt}"
        intents = [
            _android_intent(URALSIB_IOS_SCHEME, host, URALSIB_ANDROID_PACKAGE),
            _android_intent(URALSIB_APP_SCHEME, host, URALSIB_ANDROID_PACKAGE),
        ] + intents
    return intents + extras + [nspk, app]


def _psb_links(phone: str, card: str, owner: str, amount: Any) -> tuple[str, str, list[str]]:
    if phone:
        ios = psb_phone_deeplink(phone, ios=True)
        android = psb_phone_deeplink(phone, ios=False)
        android_intent = _android_intent(
            PSB_ANDROID_SCHEME,
            (
                f"auth/msOperations/{PSB_PHONE_OP}"
                f"?ForeignBankId={PSB_FOREIGN_BANK_ID}&RecipientPhoneNumber={_digits(phone)}"
            ),
            PSB_ANDROID_PACKAGE,
        )
        urls = [android, android_intent, ios, *psb_phone_fallbacks(phone, ios=False)]
        return ios, android_intent, urls
    ios = psb_account_deeplink(card, owner, amount, ios=True)
    android = psb_account_deeplink(card, owner, amount, ios=False)
    host = f"auth/msOperations/{PSB_ACCOUNT_OP}?EventParametersJson={quote(psb_account_payload(card, owner, amount), safe='')}"
    android_intent = _android_intent(PSB_ANDROID_SCHEME, host, PSB_ANDROID_PACKAGE)
    urls = [android, android_intent, ios]
    return ios, android_intent, urls


def checkout_from_details(
    *,
    sender: str,
    phone: str = "",
    card: str = "",
    owner: str = "",
    bank: str = "",
    amount: Any = "",
    payment_url: str = "",
) -> dict | None:
    sender = (sender or "").strip().lower()
    if sender not in {"psb", "uralsib"}:
        return None
    phone_digits = _digits(phone)
    card_digits = _digits(card)
    if not phone_digits and not card_digits:
        return None
    amount_text = _amount_text(amount)
    fields: list[dict[str, str]] = []
    if phone_digits:
        fields.append(
            {
                "id": "phone",
                "label": "Телефон получателя",
                "value": _format_phone(phone_digits),
                "copy": phone_digits,
            }
        )
    if card_digits:
        fields.append(
            {
                "id": "card",
                "label": "Номер карты получателя" if len(card_digits) >= 16 else "Номер счета получателя",
                "value": _format_card(card_digits) if len(card_digits) >= 16 else card_digits,
                "copy": card_digits,
            }
        )
    fields.extend(_name_fields(owner, latin=bool(phone_digits) and not card_digits))
    if sender == "psb":
        ios_url, android_url, urls = _psb_links(phone_digits, card_digits, owner, amount_text)
        copy = {
            "kicker": "Оплата с ПСБ",
            "button": "Оплатить в ПСБ",
            "chip": "click-psb.svg",
            "warning": "Оплата принимается только переводом из ПСБ",
            "warning_sub": "Переводы из других банков не принимаются и приводят к потере средств.",
        }
    else:
        ios_url = uralsib_deeplink_candidates(ios=True, card=card_digits or phone_digits, amount=amount_text)[0]
        android_list = uralsib_deeplink_candidates(ios=False, card=card_digits or phone_digits, amount=amount_text)
        android_url = android_list[0]
        urls = android_list + uralsib_deeplink_candidates(
            ios=True, card=card_digits or phone_digits, amount=amount_text
        )
        copy = {
            "kicker": "Оплата с Уралсиб",
            "button": "Оплатить в Уралсиб",
            "chip": "click-uralsib.svg",
            "warning": "Оплата принимается только переводом из Уралсиб",
            "warning_sub": "Переводы из других банков не принимаются и приводят к потере средств.",
        }
    qr_value = payment_url or (ios_url if sender == "psb" else payment_url)
    unique: list[str] = []
    for url in urls:
        if url and url not in unique:
            unique.append(url)
    urls = unique
    return {
        "sender": sender,
        "kind": "phone" if phone_digits and not card_digits else "card",
        "paid": "Я оплатил",
        "amount": amount_text,
        "amount_label": _format_amount(amount_text),
        "currency": "RUB",
        "fields": fields,
        "bank": bank,
        "bank_logo": "click-defaultbank.svg",
        "country": "Таджикистан",
        "recipient": owner,
        "ios_url": ios_url,
        "android_url": android_url,
        "urls": urls,
        "qr_image": _qr_image(qr_value) if qr_value else "",
        "payment_url": payment_url,
        **copy,
    }


def _detail_fields(pay_in: Any) -> tuple[str, str, str, str]:
    order = getattr(pay_in, "order", None)
    detail = getattr(order, "payment_details", None) if order is not None else None
    if detail is None:
        return "", "", "", ""
    phone = (getattr(detail, "phone", None) or "").strip()
    card = (getattr(detail, "card_number", None) or "").strip()
    owner = ""
    bank = (getattr(detail, "bank_name", None) or "").strip()
    group = getattr(detail, "group", None)
    if group is not None:
        owner = (getattr(group, "owner", None) or "").strip()
        if not bank:
            ps = getattr(group, "payment_system", None)
            bank = (getattr(ps, "name", None) or "").strip()
    return phone, card, owner, bank


def checkout_for_payin(pay_in: Any) -> dict | None:
    sender = click_sender_for_payin(pay_in)
    if not sender:
        return None
    phone, card, owner, bank = _detail_fields(pay_in)
    payment_url = our_payment_url(pay_in)
    built = checkout_from_details(
        sender=sender,
        phone=phone,
        card=card,
        owner=owner,
        bank=bank,
        amount=getattr(pay_in, "amount", None),
        payment_url=payment_url,
    )
    return built
