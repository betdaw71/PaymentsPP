"""Hosted payment page for invoice (redirect) integration."""
from __future__ import annotations

import json
import os

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.http import Http404, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.views.decorators.clickjacking import xframe_options_exempt

from merchant.kzt_settlement import is_melbet_merchant
from payments.models import PayIn
from payments.payment_page_enrich import resolve_locale
from payments.psb_deeplinks import build_psb_checkout, uses_psb_mobcom_page
from payments.psb_payform import psb_payform_html, uses_psb_transgran_page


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

    force_psb = (request.GET.get("mode") or "").strip().lower() in {
        "psb",
        "psbpay",
        "psb-mobcom",
        "v3-dark",
    }
    # Babilon / mobcom — клон 3dkassa; Vasl/Dushanbe — существующий psb_payform.
    if force_psb or uses_psb_mobcom_page(pay_in):
        ctx = {
            "pay_in_id": str(pay_in_id),
            "default_locale": resolve_locale(pay_in, request.GET.get("lang")),
            **_page_config(),
        }
        return render(request, "payment_page/pay_psb_mobcom.html", ctx)
    if uses_psb_transgran_page(pay_in):
        return HttpResponse(psb_payform_html(), content_type="text/html; charset=utf-8")

    ctx = {
        "pay_in_id": str(pay_in_id),
        "default_locale": resolve_locale(pay_in, request.GET.get("lang")),
        **_page_config(),
    }
    template = "payment_page/pay_melbet.html" if uses_melbet_hosted_page(pay_in.merchant) else "payment_page/pay.html"
    try:
        if pay_in.pipay_session is not None:
            template = "payment_page/pay_pipay.html"
    except ObjectDoesNotExist:
        pass
    return render(request, template, ctx)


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
