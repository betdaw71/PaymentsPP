"""Hosted payment page for invoice (redirect) integration."""
from __future__ import annotations

import os

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.http import Http404, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.views.decorators.clickjacking import xframe_options_exempt

from merchant.kzt_settlement import is_melbet_merchant
from payments.models import PayIn
from payments.payment_page_enrich import resolve_locale
from payments.click_checkout import uses_click_page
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


@xframe_options_exempt
def payment_page(request, pay_in_id):
    """https://pay.{domain}/{pay_in_id} — страница оплаты для invoice-интеграции."""
    try:
        pay_in = PayIn.objects.select_related("currency", "payment_system", "merchant__user").get(id=pay_in_id)
    except PayIn.DoesNotExist as exc:
        raise Http404("Payment not found") from exc
    ctx = {
        "pay_in_id": str(pay_in_id),
        "default_locale": resolve_locale(pay_in, request.GET.get("lang")),
        **_page_config(),
    }
    if uses_click_page(pay_in, request):
        return render(request, "payment_page/pay_click.html", ctx)
    if uses_psb_transgran_page(pay_in):
        return HttpResponse(psb_payform_html(), content_type="text/html; charset=utf-8")
    template = "payment_page/pay_melbet.html" if uses_melbet_hosted_page(pay_in.merchant) else "payment_page/pay.html"
    try:
        if pay_in.pipay_session is not None:
            template = "payment_page/pay_pipay.html"
    except ObjectDoesNotExist:
        pass
    return render(request, template, ctx)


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
