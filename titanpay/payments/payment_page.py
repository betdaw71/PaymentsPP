"""Hosted payment page for invoice (redirect) integration."""
from __future__ import annotations

import json
import os
import time

from django.conf import settings
from django.http import Http404, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.views.decorators.clickjacking import xframe_options_exempt

from merchant.kzt_settlement import is_melbet_merchant
from merchant.page_settings import (
    DESIGN_CODES,
    DESIGN_GAZPROM,
    DESIGN_PIPAY,
    DESIGN_PSB,
    payment_page_template,
    preview_design_code,
    preview_template,
    uses_psb_form_shell,
)
from payments.deferred_payin import is_deferred_pending, materialize_deferred_payin
from payments.models import PayIn
from payments.payment_page_enrich import resolve_locale
from payments.preview_catalog import (
    DESIGN_PREVIEW_CODES,
    PREVIEW_CODES,
    PSB_FORM_PREVIEW_BY_CODE,
    is_public_catalog_host,
    preview_pages,
    public_preview_pages,
)
from payments.alfa_checkout import build_alfa_checkout, uses_alfa_page
from payments.gazprom_checkout import build_gazprom_checkout, gazprom_app_candidates, uses_gazprom_page
from payments.psb_click_checkout import build_psb_click_checkout
from payments.psb_deeplinks import build_psb_checkout
from payments.psb_payform import psb_payform_html


def uses_melbet_hosted_page(merchant) -> bool:
    """Клон Melbet только для этого мерчанта; выключается MELBET_PAYMENT_PAGE=0."""
    if not getattr(settings, "MELBET_PAYMENT_PAGE_ENABLED", True):
        return False
    return is_melbet_merchant(merchant)


def _page_config(request=None) -> dict:
    """Превью на avapay.cc берёт /payment-page-assets с того же хоста."""
    public = bool(request is not None and is_public_catalog_host(request))
    return {
        "api_base": "" if public else getattr(settings, "PUBLIC_API_URL", "https://api.avapay.net").rstrip("/"),
        "client_gate": os.getenv("CLIENT_GATE", ""),
        "brand": "Оплата" if public else getattr(settings, "PAYMENT_PAGE_BRAND", "AvaPay"),
        "asset_base": "",
        "depersonalized": public,
    }


def _preview_payload_for(request, design: str | None = None) -> dict:
    """На публичном каталоге убираем имя площадки и ссылки на avapay.cc."""
    payload = preview_payload(design)
    if not is_public_catalog_host(request):
        return payload
    appearance = payload.get("appearance")
    if isinstance(appearance, dict):
        payload["appearance"] = {**appearance, "brand": "Оплата"}
    checkout = payload.get("click_checkout")
    if isinstance(checkout, dict) and checkout.get("sender"):
        checkout = dict(checkout)
        checkout["payment_url"] = f"/preview/payment-page/click-{checkout['sender']}/"
        payload["click_checkout"] = checkout
    return payload


def _click_preview_payload(*, sender: str, expires_at: int) -> dict:
    """Демо click_checkout без живого click_checkout.py (preview-only)."""
    phone = "992900123456"
    amount = "500"
    if sender == "uralsib":
        from payments.uralsib_checkout import URALSIB_WEB_URL, build_uralsib_bank_action

        uralsib = build_uralsib_bank_action(locale="ru")
        checkout = {
            "sender": "uralsib",
            "kind": "phone",
            "paid": "Я оплатил",
            "amount": amount,
            "amount_label": "500 ₽",
            "currency": "RUB",
            "fields": [
                {
                    "id": "phone",
                    "label": "Телефон получателя",
                    "value": "+992 90 012 3456",
                    "copy": phone,
                },
                {
                    "id": "lastName",
                    "label": "Фамилия получателя",
                    "value": "Ivanov",
                    "copy": "Ivanov",
                },
                {
                    "id": "firstName",
                    "label": "Имя получателя",
                    "value": "Ivan",
                    "copy": "Ivan",
                },
            ],
            "bank": "НБКО Васл",
            "bank_logo": "click-defaultbank.svg",
            "country": "Таджикистан",
            "recipient": "Ivan Ivanov",
            "ios_url": uralsib["urls"][0],
            "android_url": uralsib["urls"][0],
            "urls": uralsib["urls"],
            "qr_image": uralsib["qr_image"],
            "qr_payload": URALSIB_WEB_URL,
            "payment_url": "https://avapay.cc/preview/payment-page/click-uralsib/",
            "kicker": "Оплата с Уралсиб",
            "button": "Оплатить в Уралсиб",
            "chip": "click-uralsib.svg",
            "warning": "Оплата принимается только переводом из Уралсиб",
            "warning_sub": "Переводы из других банков не принимаются и приводят к потере средств.",
        }
        ps_name = "Uralsib"
    else:
        checkout = {
            "sender": "psb",
            "kind": "phone",
            "paid": "Я оплатил",
            "amount": amount,
            "amount_label": "500 ₽",
            "currency": "RUB",
            "fields": [
                {
                    "id": "phone",
                    "label": "Телефон получателя",
                    "value": "+992 90 012 3456",
                    "copy": phone,
                },
                {
                    "id": "lastName",
                    "label": "Фамилия получателя",
                    "value": "Ivanov",
                    "copy": "Ivanov",
                },
                {
                    "id": "firstName",
                    "label": "Имя получателя",
                    "value": "Ivan",
                    "copy": "Ivan",
                },
            ],
            "bank": "НБКО Васл",
            "bank_logo": "click-defaultbank.svg",
            "country": "Таджикистан",
            "recipient": "Ivan Ivanov",
            "ios_url": "bank100000000010://",
            "android_url": (
                "psbmobile://auth/msOperations/210001"
                "?ForeignBankId=200000000011&RecipientPhoneNumber=992900123456"
            ),
            "urls": [
                "psbmobile://auth/msOperations/210001"
                "?ForeignBankId=200000000011&RecipientPhoneNumber=992900123456",
                "bank100000000010://",
            ],
            "qr_image": "",
            "payment_url": "https://avapay.cc/preview/payment-page/click-psb/",
            "kicker": "Оплата с ПСБ",
            "button": "Оплатить в ПСБ",
            "chip": "click-psb.svg",
            "warning": "Оплата принимается только переводом из ПСБ",
            "warning_sub": "Переводы из других банков не принимаются и приводят к потере средств.",
        }
        ps_name = "PSB"
    return {
        "id": "preview",
        "status": "New",
        "amount": amount,
        "currency": "RUB",
        "payment_system": ps_name,
        "expires_at": expires_at,
        "payment_details": {
            "phone": phone,
            "owner": "Ivan Ivanov",
            "bank": "НБКО Васл",
        },
        "click_checkout": checkout,
    }


def preview_payload(design: str | None = None) -> dict:
    """Демо-данные obtain, чтобы шаблон открылся без живой заявки."""
    expires_at = int(time.time()) + 14 * 60
    raw = (design or "").strip().lower()
    if raw == "psb-qr":
        checkout = build_psb_click_checkout(
            amount="711",
            phone="992900123456",
            bank="НБКО Васл",
            owner="IVAN IVANOV",
            payment_url="https://avapay.cc/preview/payment-page/psb-qr/",
        )
        return {
            "id": "preview",
            "status": "New",
            "amount": "711",
            "currency": "RUB",
            "payment_system": "PSB",
            "expires_at": expires_at,
            "payment_details": {
                "phone": "992900123456",
                "owner": "IVAN IVANOV",
                "bank": "НБКО Васл",
            },
            "click_checkout": checkout,
        }
    if raw in {"click-psb", "click-uralsib"}:
        return _click_preview_payload(
            sender="uralsib" if raw == "click-uralsib" else "psb",
            expires_at=expires_at,
        )
    code = preview_design_code(design)
    if code == DESIGN_PIPAY or raw == "pipay-vnd":
        from payments.pipay_checkout import checkout_from_result

        vietnam = raw == "pipay-vnd"
        checkout = checkout_from_result(
            {
                "address": "84901234567" if vietnam else "998901234567",
                "bankName": "Vietcombank" if vietnam else "Octobank",
                "recipient": "NGUYEN VAN A" if vietnam else "IVAN IVANOV",
                "amount": "1500.00",
                "method": "m2ovnd" if vietnam else "m2onuzs",
            },
            method="m2ovnd" if vietnam else "m2onuzs",
            amount="1500",
            cross_border_currency="VND" if vietnam else "",
        ) or {}
        checkout["payment_url"] = (
            "/preview/payment-page/pipay-vnd/" if vietnam else "/preview/payment-page/pipay/"
        )
        return {
            "id": "preview",
            "status": "New",
            "amount": "1500.00",
            "currency": "RUB",
            "payment_system": "Ozon",
            "expires_at": expires_at,
            "payment_details": {
                "phone": "84901234567" if vietnam else "998901234567",
                "owner": "NGUYEN VAN A" if vietnam else "IVAN IVANOV",
                "bank": "Vietcombank" if vietnam else "Octobank",
            },
            "pipay_checkout": checkout,
        }
    if (design or "").strip().lower() == "gazprom" or code == "gazprom":
        checkout = build_gazprom_checkout(
            amount="600",
            currency="RUB",
            phone="992381636325",
            owner="Kakharov Mirzo",
            bank="Васл банк",
            open_url="/preview/payment-page/gazprom-open/",
        )
        return {
            "id": "preview",
            "status": "New",
            "amount": "600",
            "currency": "RUB",
            "payment_system": "Gazprombank",
            "expires_at": expires_at,
            "payment_details": {
                "phone": "992381636325",
                "owner": "Kakharov Mirzo",
                "bank": "Васл банк",
            },
            "gazprom_checkout": checkout,
        }
    if (design or "").strip().lower() == "alfa" or code == "alfa":
        checkout = build_alfa_checkout(
            amount="4130",
            currency="RUB",
            phone="992900123456",
            owner="IVAN IVANOV",
            bank="Vasl",
            page_url="/preview/payment-page/alfa/",
            invoice_id="preview",
        )
        return {
            "id": "preview",
            "status": "New",
            "amount": "4130",
            "currency": "RUB",
            "payment_system": "Alfa",
            "expires_at": expires_at,
            "payment_details": {
                "phone": "992900123456",
                "owner": "IVAN IVANOV",
                "bank": "Vasl",
            },
            "alfa_checkout": checkout,
        }
    if code == DESIGN_PSB:
        return {
            "id": "preview",
            "status": "New",
            "amount": "5000",
            "currency": "RUB",
            "payment_system": "PSB",
            "expires_at": expires_at,
            "appearance": {"brand": "AvaPay"},
            "payment_details": {
                "phone": "992900123456",
                "bank": "Вавилон Мобайл",
                "owner": "Вавилон Мобайл",
            },
            "psb_checkout": {
                "phone": "992900123456",
                "phone_display": "+992 90 012 3456",
                "operator": "Вавилон Мобайл",
            },
        }
    return {
        "id": "preview",
        "status": "New",
        "amount": "5000.00",
        "currency": "KZT",
        "payment_system": "C2CKZT",
        "locale": "ru",
        "expires_at": expires_at,
        "requisites_available": True,
        "page_mode": "h2h",
        "show_fx_note": True,
        "show_lang_kk": True,
        "payment_details": {
            "card_number": "4400430182839016",
            "owner": "IVAN IVANOV",
            "bank": "Kaspi",
        },
        # Melbet KZT: красная кнопка Kaspi рисуется из bank_actions (не из шаблона).
        "bank_actions": [
            {
                "id": "kaspi",
                "label": "Оплатить через Kaspi",
                "url": "https://kaspi.kz/pay/TransferToCard",
                "android_url": (
                    "intent://kaspi.kz/pay/TransferToCard#Intent;"
                    "scheme=https;package=kz.kaspi.mobile;end"
                ),
                "hint": "Откройте Kaspi → Переводы",
            }
        ],
        "bank_guides": [],
        "receipt_required": False,
    }


def payment_page_preview_base(request=None) -> str:
    """Кабинет на avapay.cc; iframe превью — тот же origin, не api.avapay.net."""
    origin = (getattr(settings, "PAYMENT_PAGE_PREVIEW_ORIGIN", None) or "https://avapay.cc").strip().rstrip("/")
    if origin and "://" not in origin:
        origin = f"https://{origin}"
    return f"{origin}/preview/payment-page"


def _catalog_context(request) -> dict:
    if is_public_catalog_host(request):
        return {
            "pages": public_preview_pages(),
            "catalog_title": "Платёжные страницы",
            "catalog_lead": "Демонстрационные страницы оплаты без живой заявки. Откройте карточку — внутри учебные реквизиты.",
            "catalog_note": "Формы перевода открываются на этом же сайте с демонстрационными реквизитами.",
            "depersonalized": True,
        }
    return {
        "pages": preview_pages(),
        "catalog_title": "Предпросмотр платёжных страниц",
        "catalog_lead": "Все hosted-страницы AvaPay без живой заявки. Откройте карточку — внутри демо-реквизиты.",
        "catalog_note": "Формы ПСБ и Газпромбанка открываются на этом же сайте с демо-реквизитами.",
        "depersonalized": False,
    }


@xframe_options_exempt
def payment_page_preview_index(request):
    """Каталог всех предпросмотров платёжных страниц."""
    response = render(request, "payment_page/preview_index.html", _catalog_context(request))
    response["Content-Security-Policy"] = "frame-ancestors *"
    return response


@xframe_options_exempt
def public_payment_catalog(request):
    """Корень expla1231.bid: каталог обезличенных платёжных страниц."""
    if not is_public_catalog_host(request):
        raise Http404("Not found")
    return payment_page_preview_index(request)


@xframe_options_exempt
def payment_page_preview(request, design="classic"):
    """Предпросмотр дизайна / shell. Без живой заявки, можно в iframe."""
    raw = (design or "").strip().lower()
    if raw and raw not in PREVIEW_CODES and raw not in DESIGN_CODES:
        raise Http404("Unknown payment page design")

    if raw in PSB_FORM_PREVIEW_BY_CODE:
        preview_uuid, _state = PSB_FORM_PREVIEW_BY_CODE[raw]
        # Форма и её /assets живут на том же .cc хосте, что и каталог превью.
        return HttpResponseRedirect(f"/paymentRequest/{preview_uuid}/")

    if raw == "alfa":
        payload = preview_payload("alfa")
        checkout = payload.get("alfa_checkout") or {}
        page_url = request.build_absolute_uri("/preview/payment-page/alfa/")
        payload["alfa_checkout"] = build_alfa_checkout(
            amount=checkout.get("amount") or "4130",
            currency="RUB",
            phone=checkout.get("phone") or "992900123456",
            owner=checkout.get("owner") or "IVAN IVANOV",
            bank=checkout.get("bank") or "Vasl",
            page_url=page_url,
            invoice_id="preview",
        )
        ctx = {
            "pay_in_id": "preview",
            "default_locale": "ru",
            "preview_payload": payload,
            **_page_config(request),
        }
        response = render(request, "payment_page/pay_alfa.html", ctx)
        response["Content-Security-Policy"] = "frame-ancestors *"
        return response

    if raw == "gazprom":
        ctx = {
            "pay_in_id": "preview",
            "default_locale": "ru",
            "preview_payload": _preview_payload_for(request, "gazprom"),
            **_page_config(request),
        }
        response = render(request, "payment_page/pay_gazprom.html", ctx)
        response["Content-Security-Policy"] = "frame-ancestors *"
        return response

    if raw == "gazprom-open":
        checkout = build_gazprom_checkout(
            amount="600",
            currency="RUB",
            phone="992381636325",
            owner="Kakharov Mirzo",
            bank="Васл банк",
            open_url="/preview/payment-page/gazprom-open/",
        )
        response = render(
            request,
            "payment_page/gazprom_launch.html",
            {
                "back_url": "/preview/payment-page/gazprom/",
                "preview": True,
                "preview_json": json.dumps(True),
                "candidates_json": json.dumps(checkout["candidates"], ensure_ascii=False),
                **_page_config(request),
            },
        )
        response["Content-Security-Policy"] = "frame-ancestors *"
        return response

    if raw == "psb-launch":
        checkout = build_psb_checkout(
            amount="500",
            payment_details={
                "phone": "992900123456",
                "bank": "Вавилон Мобайл",
                "owner": "Вавилон Мобайл",
            },
            locale="ru",
        )
        response = render(
            request,
            "payment_page/psb_launch.html",
            {
                "pay_in_id": "preview",
                "locale": "ru",
                "checkout": checkout,
                "checkout_json": json.dumps(checkout, ensure_ascii=False),
                "back_url": (
                    "/preview/payment-page/"
                    if is_public_catalog_host(request)
                    else f"{payment_page_preview_base(request)}/"
                ),
                "preview": True,
                **_page_config(request),
            },
        )
        response["Content-Security-Policy"] = "frame-ancestors *"
        return response

    if raw == "kaspi":
        candidates = [
            {
                "label": "Kaspi demo (preview)",
                "type": "https",
                "url": "https://kaspi.kz/",
            }
        ]
        response = render(
            request,
            "payment_page/kaspi_launch.html",
            {
                "locale": "ru",
                "card_masked": "4400 43•• •••• 9016",
                "amount": "5000",
                "clipboard_json": json.dumps("4400430182839016\n5000", ensure_ascii=False),
                "candidates_json": json.dumps(candidates, ensure_ascii=False),
                "preview": True,
                **_page_config(request),
            },
        )
        response["Content-Security-Policy"] = "frame-ancestors *"
        return response

    if raw == "psb-qr":
        ctx = {
            "pay_in_id": "preview",
            "default_locale": "ru",
            "preview_payload": preview_payload("psb-qr"),
            **_page_config(request),
        }
        response = render(request, "payment_page/pay_psb_click.html", ctx)
        response["Content-Security-Policy"] = "frame-ancestors *"
        return response

    if raw in {"click-psb", "click-uralsib"}:
        ctx = {
            "pay_in_id": "preview",
            "default_locale": "ru",
            "preview_payload": _preview_payload_for(request, raw),
            **_page_config(request),
        }
        response = render(request, "payment_page/pay_click.html", ctx)
        response["Content-Security-Policy"] = "frame-ancestors *"
        return response

    if raw == "pipay-vnd":
        ctx = {
            "pay_in_id": "preview",
            "default_locale": "ru",
            "preview_payload": _preview_payload_for(request, raw),
            **_page_config(request),
        }
        response = render(request, "payment_page/pay_pipay.html", ctx)
        response["Content-Security-Policy"] = "frame-ancestors *"
        return response

    if raw and raw not in DESIGN_PREVIEW_CODES and raw not in DESIGN_CODES:
        raise Http404("Unknown payment page design")

    code = preview_design_code(raw)
    ctx = {
        "pay_in_id": "preview",
        "default_locale": "ru",
        "preview_payload": _preview_payload_for(request, code),
        **_page_config(request),
    }
    response = render(request, preview_template(code), ctx)
    response["Content-Security-Policy"] = "frame-ancestors *"
    return response


def _payment_details_from_payin(pay_in: PayIn) -> dict:
    order = getattr(pay_in, "order", None)
    detail = getattr(order, "payment_details", None) if order is not None else None
    if detail is None:
        return {}
    group = getattr(detail, "group", None)
    ps = getattr(group, "payment_system", None) if group is not None else None
    return {
        "phone": (getattr(detail, "phone", None) or "").strip(),
        "card_number": (getattr(detail, "card_number", None) or "").strip(),
        "owner": (getattr(group, "owner", None) or "").strip() if group is not None else "",
        "bank": (
            (getattr(detail, "bank_name", None) or "").strip()
            or (getattr(ps, "name", None) or "").strip()
        ),
    }


@xframe_options_exempt
def payment_page(request, pay_in_id):
    """https://pay.{domain}/{pay_in_id} — страница оплаты для invoice-интеграции."""
    try:
        pay_in = PayIn.objects.select_related(
            "currency",
            "payment_system",
            "merchant__user",
            "order__payment_details__group__payment_system",
        ).get(id=pay_in_id)
    except PayIn.DoesNotExist as exc:
        raise Http404("Payment not found") from exc

    if is_deferred_pending(pay_in):
        pay_in = materialize_deferred_payin(pay_in)

    from payments.integrations.melbet.services import nspk_provider_link

    nspk_link = nspk_provider_link(pay_in)
    if nspk_link:
        return HttpResponseRedirect(nspk_link)
    if (getattr(pay_in.payment_system, "name", "") or "").strip().upper() == "NSPKQR":
        raise Http404("Payment link not found")

    query_tpl = (request.GET.get("tpl") or request.GET.get("mode") or "").strip().lower()
    force_psb = query_tpl in {"psb", "psbpay", "psb-mobcom", "v3-dark"}
    if force_psb:
        query_tpl = "psb"

    if uses_alfa_page(pay_in, query_tpl):
        ctx = {
            "pay_in_id": str(pay_in_id),
            "default_locale": resolve_locale(pay_in, request.GET.get("lang")),
            **_page_config(request),
        }
        return render(request, "payment_page/pay_alfa.html", ctx)

    if uses_gazprom_page(pay_in, query_tpl):
        ctx = {
            "pay_in_id": str(pay_in_id),
            "default_locale": resolve_locale(pay_in, request.GET.get("lang")),
            **_page_config(request),
        }
        return render(request, "payment_page/pay_gazprom.html", ctx)

    if uses_psb_form_shell(pay_in, query_tpl):
        return HttpResponse(psb_payform_html(), content_type="text/html; charset=utf-8")

    ctx = {
        "pay_in_id": str(pay_in_id),
        "default_locale": resolve_locale(pay_in, request.GET.get("lang")),
        **_page_config(request),
    }
    if query_tpl == "psb-form" and uses_psb_form_shell(pay_in, "auto"):
        return HttpResponse(psb_payform_html(), content_type="text/html; charset=utf-8")

    if query_tpl == "psb-qr" and uses_psb_form_shell(pay_in, "auto"):
        return render(request, "payment_page/pay_psb_click.html", ctx)

    return render(request, payment_page_template(pay_in, query_tpl), ctx)


@xframe_options_exempt
def payment_page_psb_open(request, pay_in_id):
    """Каскад deeplink ПСБ (как 3daccept psb_v2 stage=0..N)."""
    try:
        pay_in = PayIn.objects.select_related(
            "currency",
            "payment_system",
            "order__payment_details__group__payment_system",
        ).get(id=pay_in_id)
    except PayIn.DoesNotExist as exc:
        raise Http404("Payment not found") from exc

    locale = resolve_locale(pay_in, request.GET.get("lang"))
    pd = _payment_details_from_payin(pay_in)
    phone = (request.GET.get("phone") or pd.get("phone") or "").strip()
    amount = request.GET.get("amount") or pay_in.amount
    if phone:
        pd = {**pd, "phone": phone}
    checkout = build_psb_checkout(amount=amount, payment_details=pd, locale=locale)
    if not checkout:
        raise Http404("PSB deeplink unavailable")

    return render(
        request,
        "payment_page/psb_launch.html",
        {
            "pay_in_id": str(pay_in_id),
            "locale": locale,
            "checkout": checkout,
            "checkout_json": json.dumps(checkout, ensure_ascii=False),
            "back_url": f"/{pay_in_id}/",
            **_page_config(request),
        },
    )


@xframe_options_exempt
def payment_page_gazprom_open(request, pay_in_id):
    """Промежуточная страница: пробует открыть приложение Газпромбанка."""
    try:
        pay_in = PayIn.objects.select_related(
            "currency",
            "payment_system",
            "order__payment_details__group__payment_system",
        ).get(id=pay_in_id)
    except PayIn.DoesNotExist as exc:
        raise Http404("Payment not found") from exc

    pd = _payment_details_from_payin(pay_in)
    checkout = build_gazprom_checkout(
        amount=pay_in.amount,
        currency=getattr(getattr(pay_in, "currency", None), "symbol", None) or "RUB",
        phone=pd.get("phone") or "",
        owner=pd.get("owner") or "",
        bank=pd.get("bank") or "",
        pay_in_id=str(pay_in_id),
    )
    return render(
        request,
        "payment_page/gazprom_launch.html",
        {
            "back_url": f"/{pay_in_id}/",
            "preview": False,
            "preview_json": json.dumps(False),
            "candidates_json": json.dumps(checkout["candidates"] or gazprom_app_candidates(), ensure_ascii=False),
            **_page_config(request),
        },
    )


@xframe_options_exempt
def payment_page_redirect(request, pay_in_id):
    """HTTP-редирект на success_url / failed_url мерчанта (удобно для deep links)."""
    try:
        pay_in = PayIn.objects.select_related("status").get(id=pay_in_id)
    except PayIn.DoesNotExist as exc:
        raise Http404("Payment not found") from exc

    status_name = pay_in.status.name if pay_in.status else ""
    if status_name == "Success" and pay_in.success_url:
        return HttpResponseRedirect(pay_in.success_url)
    if status_name in ("Failed", "Declined") and pay_in.failed_url:
        return HttpResponseRedirect(pay_in.failed_url)
    if status_name in ("New", "In Progress") and getattr(pay_in, "pending_url", None):
        return HttpResponseRedirect(pay_in.pending_url)
    return HttpResponseRedirect(f"/{pay_in_id}/")
