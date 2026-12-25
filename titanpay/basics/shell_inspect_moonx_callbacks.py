"""Проверка и повторная отправка merchant callback для moonx.

Только чтение по умолчанию: статус заявок, callback_url, записи PayInTraceLog
(merchant_callback) с HTTP-кодом и телом ответа. Для одной заявки печатает
тело и заголовок Signature, восстановленный из сохранённого тела и активного
API-ключа. Статус заявки не меняет.

  # осмотр обеих тестовых заявок moonx + тело/Signature для 54cad99e...
  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_inspect_moonx_callbacks.py

  # повторно отправить текущий статус, без смены заявки
  APPLY=1 docker compose exec -T -e APPLY app python manage.py shell \\
    < titanpay/basics/shell_inspect_moonx_callbacks.py

ORDER_IDS — UUID через запятую или пробел. По умолчанию две заявки moonx.
SHARE_ID — заявка, для которой печатается тело и Signature (по умолчанию 54cad99e...).
MERCHANT — ожидаемый логин (по умолчанию moonx).
"""
from __future__ import annotations

import json
import os
import re
import uuid

from payments.merchant_deal_quote import callback_extra_fields
from payments.models import APIKeys, PayIn, PayInTraceLog
from payments.payin_trace import Direction

DEFAULT_ORDER_IDS = (
    "54cad99e-e32d-4933-b312-55e4a4e83b89",
    "fdaccca7-4828-43d9-9f34-b2e0b374b8eb",
)
DEFAULT_SHARE_ID = DEFAULT_ORDER_IDS[0]
DEFAULT_MERCHANT = "moonx"

_UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


def _apply() -> bool:
    return (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes", "on"}


def _merchant_name() -> str:
    return (os.environ.get("MERCHANT") or DEFAULT_MERCHANT).strip() or DEFAULT_MERCHANT


def _order_ids() -> list[str]:
    raw = (os.environ.get("ORDER_IDS") or "").strip()
    if not raw:
        return list(DEFAULT_ORDER_IDS)
    found = _UUID_RE.findall(raw)
    return found or [part for part in re.split(r"[\s,]+", raw) if part]


def _share_id() -> str:
    return (os.environ.get("SHARE_ID") or DEFAULT_SHARE_ID).strip() or DEFAULT_SHARE_ID


def _as_uuid(raw: str):
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError, AttributeError):
        return None


def find_payin(raw: str) -> PayIn | None:
    uid = _as_uuid(raw)
    qs = PayIn.objects.select_related(
        "status",
        "currency",
        "payment_system",
        "merchant__user",
        "order__status",
    )
    if uid is not None:
        hit = qs.filter(id=uid).first()
        if hit is not None:
            return hit
        hit = qs.filter(order_id=uid).order_by("-created_at").first()
        if hit is not None:
            return hit
    return qs.filter(merchant_order_id=raw).order_by("-created_at").first()


def _active_key(pay_in: PayIn) -> APIKeys | None:
    if not pay_in.merchant_id:
        return None
    return (
        APIKeys.objects.filter(merchant_id=pay_in.merchant_id, active=True)
        .order_by("-created_at")
        .first()
    )


def callback_traces(pay_in: PayIn) -> list[PayInTraceLog]:
    return list(
        PayInTraceLog.objects.filter(
            pay_in=pay_in,
            direction=Direction.MERCHANT_CALLBACK,
        ).order_by("created_at")
    )


def _request_body(trace: PayInTraceLog) -> dict | None:
    body = trace.body if isinstance(trace.body, dict) else {}
    request = body.get("request")
    return request if isinstance(request, dict) else None


def reconstructed_payload(pay_in: PayIn) -> dict:
    """То же тело, что соберёт PayIn.send_callback для текущего статуса."""
    data = {"status": pay_in.status.name if pay_in.status_id else None}
    data["id"] = str(pay_in.id)
    data["order_id"] = pay_in.merchant_order_id
    data["amount"] = float(pay_in.amount)
    data["currency"] = pay_in.currency.symbol if pay_in.currency_id else None
    data["payment_system"] = pay_in.payment_system.name if pay_in.payment_system_id else None
    data["recalculated"] = bool(pay_in.order.recalculated) if pay_in.order_id else False
    data["timestamp"] = None
    data.update(callback_extra_fields(pay_in))
    return data


def sign_payload(pay_in: PayIn, payload: dict) -> str | None:
    key = _active_key(pay_in)
    if key is None:
        return None
    return key.sign_data(payload)


def _print_share(pay_in: PayIn, traces: list[PayInTraceLog]) -> None:
    print("\n=== SHARE (тело + Signature) ===")
    print(f"  pay_in={pay_in.id}")
    historical = None
    for trace in reversed(traces):
        body = _request_body(trace)
        if body and str(body.get("status") or "") == "Success":
            historical = (trace, body)
            break
    if historical is None:
        for trace in reversed(traces):
            body = _request_body(trace)
            if body:
                historical = (trace, body)
                break

    key = _active_key(pay_in)
    if key is None:
        print("  ERROR: нет активного API-ключа — Signature восстановить нельзя")
        return
    print(f"  api_key_id={key.id} created_at={key.created_at.isoformat()}")
    print("  private_key не печатается")

    if historical is not None:
        trace, body = historical
        signature = key.sign_data(body)
        print("  source=historical trace (то же тело, что ушло мерчанту)")
        print(f"  sent_at={trace.created_at.isoformat()} http={trace.status_code} url={trace.url}")
        print("  Content-Type: application/json")
        print(f"  Signature: {signature}")
        print("  body:")
        print(json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True))
        print("  compact (то, что подписывается):")
        print(json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        return

    payload = reconstructed_payload(pay_in)
    print("  source=reconstructed now — в trace нет исходящего callback")
    print("  timestamp пустой: свежая отправка поставит новый timestamp и новую Signature")
    print("  Content-Type: application/json")
    print("  body без timestamp:")
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def inspect_one(raw: str, *, expected_merchant: str) -> PayIn | None:
    print(f"\n=== {raw} ===")
    pay_in = find_payin(raw)
    if pay_in is None:
        print("  NOT FOUND")
        return None
    merchant = pay_in.merchant.user.username if pay_in.merchant_id and pay_in.merchant.user_id else None
    print(f"  pay_in={pay_in.id}")
    print(f"  merchant_order_id={pay_in.merchant_order_id}")
    print(f"  merchant={merchant}")
    print(f"  status={pay_in.status.name if pay_in.status_id else None}")
    print(f"  amount={pay_in.amount} {pay_in.currency.symbol if pay_in.currency_id else '?'}")
    print(f"  payment_system={pay_in.payment_system.name if pay_in.payment_system_id else None}")
    print(f"  callback_url={pay_in.callback_url or ''}")
    if pay_in.order_id:
        print(
            f"  in_order={pay_in.order_id} "
            f"status={pay_in.order.status.name if pay_in.order.status_id else None} "
            f"recalculated={pay_in.order.recalculated}"
        )
    if expected_merchant and (merchant or "").lower() != expected_merchant.lower():
        print(f"  ERROR: merchant is {merchant}, expected {expected_merchant}")
        return None
    if not pay_in.callback_url:
        print("  WARN: callback_url пустой — колбэк некуда слать")

    traces = callback_traces(pay_in)
    print(f"  merchant_callback traces={len(traces)}")
    if not traces:
        print("  колбэк в PayInTraceLog не найден")
    for trace in traces:
        body = trace.body if isinstance(trace.body, dict) else {}
        request = body.get("request")
        response = body.get("response_preview")
        print(
            f"  - at={trace.created_at.isoformat()} http={trace.status_code} "
            f"note={trace.note} url={trace.url}"
        )
        print(f"    request={json.dumps(request, ensure_ascii=False, sort_keys=True)}")
        print(f"    response={response}")
        if request and isinstance(request, dict):
            signature = sign_payload(pay_in, request)
            if signature:
                print(f"    Signature(recomputed)={signature}")
    return pay_in


def resend_one(pay_in: PayIn) -> None:
    status_name = pay_in.status.name if pay_in.status_id else None
    if not status_name:
        print("  SKIP resend: нет статуса")
        return
    if not pay_in.callback_url:
        print("  SKIP resend: пустой callback_url")
        return
    if not pay_in.order_id:
        print("  SKIP resend: у PayIn нет InOrder, send_callback не соберёт тело")
        return
    print(f"  resend status={status_name} -> {pay_in.callback_url}")
    code = pay_in.send_callback({"status": status_name})
    print(f"  resend http={code}")
    fresh = callback_traces(pay_in)
    if fresh:
        last = fresh[-1]
        body = last.body if isinstance(last.body, dict) else {}
        print(f"  last trace http={last.status_code} response={body.get('response_preview')}")
        request = body.get("request")
        if isinstance(request, dict):
            signature = sign_payload(pay_in, request)
            print("  resent body:")
            print(json.dumps(request, ensure_ascii=False, indent=2, sort_keys=True))
            if signature:
                print(f"  Signature: {signature}")


def run() -> None:
    apply = _apply()
    merchant = _merchant_name()
    order_ids = _order_ids()
    share_id = _share_id()
    print(f"APPLY={int(apply)} MERCHANT={merchant} SHARE_ID={share_id}")
    print(f"ORDER_IDS={', '.join(order_ids)}")

    found: dict[str, PayIn] = {}
    share_payin = None
    share_traces: list[PayInTraceLog] = []
    for raw in order_ids:
        pay_in = inspect_one(raw, expected_merchant=merchant)
        if pay_in is None:
            continue
        found[str(pay_in.id)] = pay_in
        if str(pay_in.id) == str(_as_uuid(share_id) or share_id) or raw == share_id:
            share_payin = pay_in
            share_traces = callback_traces(pay_in)

    if share_payin is None:
        share_payin = find_payin(share_id)
        if share_payin is not None:
            merchant_name = (
                share_payin.merchant.user.username
                if share_payin.merchant_id and share_payin.merchant.user_id
                else None
            )
            if merchant and (merchant_name or "").lower() != merchant.lower():
                print(f"\nSHARE_ID merchant is {merchant_name}, expected {merchant}")
                share_payin = None
            else:
                share_traces = callback_traces(share_payin)

    if share_payin is not None:
        _print_share(share_payin, share_traces)
    else:
        print(f"\nSHARE_ID {share_id} не найден")

    if not apply:
        print("\nDRY-RUN — статусы не менялись, колбэки не отправлялись. APPLY=1 чтобы переотправить текущий статус.")
        return

    print("\n=== RESEND ===")
    for pay_in in found.values():
        print(f"\n--- {pay_in.id} ---")
        resend_one(pay_in)


if not str(__name__).startswith("basics."):
    run()
