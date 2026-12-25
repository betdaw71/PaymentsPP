"""Платёжная форма ПСБ → Таджикистан (НБКО Васл).

Страница — собранная форма: телефон или карта, сумма в рублях и инструкция
из семи шагов, когда получатель Васл. Форма сама ходит на
POST /api/v2/external/payments/payins/forms/<id> с action show | confirm | 1click.
На 1click сервер собирает диплинк из телефона и суммы заявки и отдаёт
HTTPS-страницу, которая открывает приложение ПСБ.
"""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from payments.click_checkout import build_psb_vasl_deeplinks
from payments.models import PayIn
from payments.preview_catalog import PSB_FORM_PREVIEW_BY_UUID

_ROOT = Path(__file__).resolve().parent / "static" / "psb_payform"
_TAJIKISTAN = "Таджикистан"
_BUCKET_TYPES = {
    "assets": {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"},
    "fonts": {".woff2": "font/woff2"},
    "instructions": {".png": "image/png"},
}
_SHELL = """<!doctype html>
<html lang="ru" class="dark">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1.0"/>
<meta name="theme-color" content="#18181b"/>
<meta name="referrer" content="no-referrer"/>
<title>Оплата</title>
<script type="module" crossorigin src="/assets/index-DeMuMjTB.js?v=psb-ladder"></script>
<link rel="stylesheet" crossorigin href="/assets/index-B3HOBS7X.css">
</head>
<body><div id="root"></div></body>
</html>
"""


def uses_psb_transgran_page(pay_in) -> bool:
    """Форма ПСБ для платёжной системы PSB и таджикских банков каскада."""
    ps = getattr(pay_in, "payment_system", None)
    name = (getattr(ps, "name", None) or "").strip()
    if not name:
        return False
    if name.upper() == "PSB":
        return True
    from trade.routing.ps_names import psb_bank_ps_names

    return name.lower() in {item.lower() for item in psb_bank_ps_names()}


def psb_form_status_code(pay_in) -> int:
    """Коды формы: 0 ожидание, 3 истёк, 4 отмена, 5 успех, 7 ошибка выдачи."""
    status_name = pay_in.status.name if getattr(pay_in, "status", None) else ""
    order = getattr(pay_in, "order", None)
    order_status = order.status.name if order is not None and getattr(order, "status", None) else ""
    if status_name == "Success" or order_status == "Completed":
        return 5
    if order_status == "Expired" or status_name == "Expired":
        return 3
    if order_status == "Cannot process":
        return 7
    if status_name in {"Failed", "Declined"} or order_status in {
        "Cancelled",
        "Cancelled by support",
        "Cancelled by trader",
    }:
        return 4
    return 0


def _digits(value: str) -> str:
    return "".join(ch for ch in value if ch.isdigit())


def _is_vasl(bank: str) -> bool:
    lowered = bank.lower()
    return "vasl" in lowered or "васл" in lowered


def _is_dushanbe(bank: str) -> bool:
    lowered = bank.lower()
    return "dushanbe" in lowered or "душанбе" in lowered


def _detail_bank(detail) -> str:
    custom = (getattr(detail, "bank_name", None) or "").strip()
    if custom:
        return custom
    group = getattr(detail, "group", None)
    group_bank = (getattr(group, "bank_name", None) or "").strip() if group is not None else ""
    if group_bank:
        return group_bank
    ps = getattr(group, "payment_system", None) if group is not None else None
    return (getattr(ps, "name", None) or "").strip()


def _bank_country(detail) -> str:
    from trade.routing.transgran_requisite import GEO_COUNTRY_RU, normalize_geo

    geo = normalize_geo(getattr(detail, "transgran_geo", ""))
    if not geo:
        group = getattr(detail, "group", None)
        geo = normalize_geo(getattr(group, "transgran_geo", "")) if group is not None else ""
    if geo in GEO_COUNTRY_RU:
        return GEO_COUNTRY_RU[geo]
    return _TAJIKISTAN


def _detail_owner(detail) -> str:
    group = getattr(detail, "group", None)
    return (getattr(group, "owner", None) or "").strip()


def _bank_fields(bank: str) -> dict:
    if _is_vasl(bank):
        return {"bank": "vasl"}
    label = bank or "Банк"
    slug = "dushanbe" if _is_dushanbe(bank) else "other"
    return {"bank": slug, "bank_label": label}


def psb_requisite(detail) -> dict:
    """Реквизит в форме. Телефон Васла включает инструкцию из семи шагов."""
    if detail is None:
        return {}
    phone = (getattr(detail, "phone", None) or "").strip()
    card = (getattr(detail, "card_number", None) or "").strip()
    bank = _detail_bank(detail)
    owner = _detail_owner(detail)
    country = _bank_country(detail)
    if phone:
        digits = _digits(phone)
        kind = 6 if len(digits) == 12 and digits.startswith("992") else 2
        return {
            "type": kind,
            "requisite": phone,
            "name": owner,
            "bank_country": country,
            **_bank_fields(bank),
        }
    if card:
        return {
            "type": 1,
            "requisite": card,
            "name": owner,
            "bank_country": country,
            **_bank_fields(bank),
        }
    return {}


def _iso(moment) -> str | None:
    if moment is None:
        return None
    return moment.isoformat()


def _expires_at(pay_in):
    created = getattr(pay_in, "created_at", None)
    if created is None:
        return None
    ps = getattr(pay_in, "payment_system", None)
    ttl = getattr(ps, "expired_time_in", None) if ps is not None else None
    if ttl is None:
        ttl = timedelta(minutes=15)
    return created + ttl


def build_psb_form(pay_in) -> dict:
    code = psb_form_status_code(pay_in)
    detail = None
    order = getattr(pay_in, "order", None)
    if order is not None:
        detail = getattr(order, "payment_details", None)
    requisite = psb_requisite(detail)
    if code == 0 and not requisite:
        code = 7
    amount = getattr(pay_in, "amount", None)
    actions = []
    if requisite:
        actions.append("requisites")
        if code == 0 and psb_form_deeplinks(pay_in):
            actions.append("1click")
    body = {
        "id": str(pay_in.id),
        "status": code,
        "amount": float(amount or 0),
        "state": "in:psbpay",
        "idempotency_key": str(getattr(pay_in, "merchant_order_id", None) or pay_in.id),
        "created_at": _iso(getattr(pay_in, "created_at", None) or timezone.now()),
        "expired_at": _iso(_expires_at(pay_in)),
        "requisite": requisite,
        "actions": actions,
    }
    redirect = ""
    if code == 5:
        redirect = (getattr(pay_in, "success_url", None) or "").strip()
    elif code in {3, 4, 7}:
        redirect = (getattr(pay_in, "failed_url", None) or "").strip()
    if redirect:
        body["redirect"] = redirect
    return body


def mark_psb_money_sent(pay_in) -> None:
    order = getattr(pay_in, "order", None)
    if order is None or not getattr(order, "pk", None):
        return
    from django.db import transaction
    from rest_framework.exceptions import ValidationError
    from trade.models import InOrder

    try:
        with transaction.atomic():
            locked = InOrder.objects.select_for_update().get(pk=order.pk)
            if locked.status and locked.status.name == "New":
                locked.change_to_money_sent_by_user()
    except ValidationError:
        return


def psb_payform_html() -> str:
    return _SHELL


def psb_form_deeplinks(pay_in) -> dict:
    """Диплинк живой формы: телефон и сумма из заявки."""
    order = getattr(pay_in, "order", None)
    detail = getattr(order, "payment_details", None) if order is not None else None
    phone = (getattr(detail, "phone", None) or "").strip() if detail is not None else ""
    return build_psb_vasl_deeplinks(phone=phone, amount=getattr(pay_in, "amount", None))


def psb_preview_deeplinks() -> dict:
    preview = build_psb_form_preview()
    requisite = preview.get("requisite") or {}
    return build_psb_vasl_deeplinks(
        phone=str(requisite.get("requisite") or ""),
        amount=preview.get("amount"),
    )


def psb_click_launch_path(pay_in_id) -> str:
    """Относительный путь: форма открыта на pay-домене, Host за nginx может быть api.avapay.net."""
    return f"/paymentRequest/{pay_in_id}/psb-app/"


def attach_psb_click(body: dict, links: dict, pay_in_id) -> dict:
    """Диплинк для текущей страницы. Абсолютный URL сюда не кладём."""
    body["android_url"] = links.get("android_url") or ""
    body["ios_url"] = links.get("ios_url") or ""
    body["android_urls"] = list(links.get("android_urls") or [])
    body["ios_urls"] = list(links.get("ios_urls") or [])
    body["urls"] = list(links.get("urls") or [])
    body["redirect"] = psb_click_launch_path(pay_in_id)
    return body


def build_psb_form_preview(state: str = "in:psbpay") -> dict:
    """Демо-payload формы без заявки в БД (для /preview/ и фиксированных UUID)."""
    now = timezone.now()
    return {
        "id": "preview",
        "status": 0,
        "amount": 500.0,
        "state": state or "in:psbpay",
        "idempotency_key": "preview",
        "created_at": _iso(now),
        "expired_at": _iso(now + timedelta(minutes=14)),
        "requisite": {
            "type": 6,
            "requisite": "+992988562395",
            "name": "Preview User",
            "bank_country": _TAJIKISTAN,
            "bank": "vasl",
        },
        "actions": ["requisites", "1click"],
    }


@xframe_options_exempt
def psb_payform_shell(request, pay_in_id=None):
    return HttpResponse(psb_payform_html(), content_type="text/html; charset=utf-8")


def _psb_launch_context(pay_in_id, links: dict, back_url: str) -> dict:
    return {
        "pay_in_id": str(pay_in_id),
        "phone": links.get("phone") or "",
        "amount": links.get("amount") or "",
        "android_url": links.get("android_url") or "",
        "ios_url": links.get("ios_url") or "",
        "android_urls_json": json.dumps(links.get("android_urls") or [], ensure_ascii=False),
        "ios_urls_json": json.dumps(links.get("ios_urls") or [], ensure_ascii=False),
        "urls_json": json.dumps(links.get("urls") or [], ensure_ascii=False),
        "back_url": back_url,
    }


@xframe_options_exempt
def psb_payform_app_launch(request, pay_in_id):
    """HTTPS-страница, которую форма открывает после 1click. Диплинк собирается здесь."""
    preview_state = PSB_FORM_PREVIEW_BY_UUID.get(pay_in_id)
    if preview_state is not None:
        if preview_state != "in:psbpay":
            raise Http404("PSB deeplink unavailable")
        links = psb_preview_deeplinks()
        if not links:
            raise Http404("PSB deeplink unavailable")
        return render(
            request,
            "payment_page/psb_vasl_launch.html",
            _psb_launch_context(pay_in_id, links, f"/paymentRequest/{pay_in_id}/"),
        )

    try:
        pay_in = PayIn.objects.select_related(
            "status",
            "payment_system",
            "order__status",
            "order__payment_details__group__payment_system",
        ).get(id=pay_in_id)
    except PayIn.DoesNotExist as exc:
        raise Http404("Payment not found") from exc
    if not uses_psb_transgran_page(pay_in) or psb_form_status_code(pay_in) != 0:
        raise Http404("PSB deeplink unavailable")
    links = psb_form_deeplinks(pay_in)
    if not links:
        raise Http404("PSB deeplink unavailable")
    return render(
        request,
        "payment_page/psb_vasl_launch.html",
        _psb_launch_context(pay_in_id, links, f"/{pay_in_id}/"),
    )


def serve_psb_static(request, bucket: str, filename: str):
    types = _BUCKET_TYPES.get(bucket)
    safe = Path(filename).name
    content_type = None if types is None else types.get(Path(safe).suffix.lower())
    if content_type is None or safe != filename:
        raise Http404("Asset not found")
    path = _ROOT / bucket / safe
    if not path.is_file():
        raise Http404("Asset not found")
    response = FileResponse(path.open("rb"), content_type=content_type)
    response["Cache-Control"] = "public, max-age=86400"
    return response


@csrf_exempt
@require_POST
def psb_payform_api(request, pay_in_id):
    action, click_step = _form_action(request)
    preview_state = PSB_FORM_PREVIEW_BY_UUID.get(pay_in_id)
    if preview_state is not None:
        body = build_psb_form_preview(preview_state)
        body["id"] = str(pay_in_id)
        body["idempotency_key"] = str(pay_in_id)
        links = psb_preview_deeplinks()
        if action == "1click" and preview_state == "in:psbpay" and links:
            attach_psb_click(body, links, pay_in_id)
        return JsonResponse({"response": body})

    try:
        pay_in = PayIn.objects.select_related(
            "status",
            "payment_system",
            "order__status",
            "order__payment_details__group__payment_system",
        ).get(id=pay_in_id)
    except PayIn.DoesNotExist:
        return JsonResponse({"error": {"code": 404, "message": "Платёж не найден"}}, status=404)
    if not uses_psb_transgran_page(pay_in):
        return JsonResponse({"error": {"code": 404, "message": "Платёж не найден"}}, status=404)
    if action == "confirm":
        mark_psb_money_sent(pay_in)
        pay_in.refresh_from_db()
        if getattr(pay_in, "order_id", None):
            pay_in.order.refresh_from_db()
    body = build_psb_form(pay_in)
    if action == "1click" and "1click" in body.get("actions", []) and body.get("status") == 0:
        attach_psb_click(body, psb_form_deeplinks(pay_in), pay_in.id)
        body["click_step"] = click_step
    return JsonResponse({"response": body})


def _form_action(request) -> tuple[str, int]:
    try:
        payload = json.loads((request.body or b"{}").decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = {}
    if not isinstance(payload, dict):
        return "", 1
    action = str(payload.get("action") or "")
    try:
        click_step = int(payload.get("click_step") or 1)
    except (TypeError, ValueError):
        click_step = 1
    if click_step < 1:
        click_step = 1
    return action, click_step
