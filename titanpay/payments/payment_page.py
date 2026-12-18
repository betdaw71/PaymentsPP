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
from payments.psb_deeplinks import build_psb_checkout
from payments.psb_payform import psb_payform_html


def uses_melbet_hosted_page(merchant) -> bool:
    """Клон Melbet только для этого мерчанта; выключается MELBET_PAYMENT_PAGE=0."""
    if not getattr(settings, "MELBET_PAYMENT_PAGE_ENABLED", True):
        return False
    return is_melbet_merchant(merchant)


def _page_config() -> dict:
    return {
        "api_base": getattr(settings, "PUBLIC_API_URL", "https://api.avapay.net").rstrip("/"),
        "client_gate": os.getenv("CLIENT_GATE", ""),
        "brand": getattr(settings, "PAYMENT_PAGE_BRAND", "AvaPay"),
    }


def preview_payload(design: str | None = None) -> dict:
    """Демо-данные obtain, чтобы шаблон открылся без живой заявки."""
    expires_at = int(time.time()) + 14 * 60
    code = preview_design_code(design)
    if code == DESIGN_PIPAY:
        return {
            "id": "preview",
            "status": "New",
            "amount": "1500.00",
            "currency": "RUB",
            "payment_system": "Ozon",
            "expires_at": expires_at,
            "payment_details": {
                "phone": "998901234567",
                "owner": "IVAN IVANOV",
                "bank": "Octobank",
            },
            "pipay_checkout": {
                "method": "ozon",
                "kind": "phone",
                "kicker": "Оплата с Ozon в 1 клик",
                "button": "Оплатить в один клик",
                "chip": "click-ozon.svg",
                "amount": "1500.00",
                "amount_label": "1 500 ₽",
                "currency": "RUB",
                "fields": [
                    {
                        "id": "phone",
                        "label": "Телефон получателя",
                        "value": "+998 90 123 45 67",
                        "copy": "998901234567",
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
                "bank": "Octobank",
                "bank_logo": "click-octobank.svg",
                "country": "Узбекистан",
                "recipient": "Ivan Ivanov",
                "steps": [],
            },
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
        "payment_details": {
            "card_number": "4400430182839016",
            "owner": "IVAN IVANOV",
            "bank": "Kaspi",
        },
        "bank_actions": [],
        "bank_guides": [],
        "receipt_required": False,
    }


def payment_page_preview_base(request=None) -> str:
    """Кабинет на avapay.cc; iframe превью — тот же origin, не api.avapay.net."""
    origin = (getattr(settings, "PAYMENT_PAGE_PREVIEW_ORIGIN", None) or "https://avapay.cc").strip().rstrip("/")
    if origin and "://" not in origin:
        origin = f"https://{origin}"
    return f"{origin}/preview/payment-page"


@xframe_options_exempt
def payment_page_preview(request, design="classic"):
    """Предпросмотр дизайна для селекта в админке. Без живой заявки, можно в iframe."""
    raw = (design or "").strip().lower()
    if raw and raw not in DESIGN_CODES:
        raise Http404("Unknown payment page design")
    code = preview_design_code(raw)
    ctx = {
        "pay_in_id": "preview",
        "default_locale": "ru",
        "preview_payload": preview_payload(code),
        **_page_config(),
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

    query_tpl = (request.GET.get("tpl") or request.GET.get("mode") or "").strip().lower()
    force_psb = query_tpl in {"psb", "psbpay", "psb-mobcom", "v3-dark"}
    if force_psb:
        query_tpl = "psb"

    if uses_psb_form_shell(pay_in, query_tpl):
        return HttpResponse(psb_payform_html(), content_type="text/html; charset=utf-8")

    ctx = {
        "pay_in_id": str(pay_in_id),
        "default_locale": resolve_locale(pay_in, request.GET.get("lang")),
        **_page_config(),
    }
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
            **_page_config(),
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
