"""Merchant callbacks go out after commit, then retry when the merchant does not answer 2xx."""
from __future__ import annotations

import logging
import time
from datetime import timedelta

import requests
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

CALLBACK_TIMEOUT_SEC = 15
FAST_RETRY_DELAY_SEC = 2
MAX_ATTEMPTS = 6
RETRY_DELAYS_SEC = (15, 60, 180, 600, 1800)


def schedule_payin_callback(pay_in, data) -> int | None:
    pay_in_id = pay_in.pk
    payload = dict(data or {})
    holder: dict = {}

    def _send() -> None:
        from payments.models import PayIn

        fresh = (
            PayIn.objects.select_related(
                "status",
                "currency",
                "payment_system",
                "merchant",
                "order",
            )
            .filter(pk=pay_in_id)
            .first()
        )
        if fresh is None:
            return
        holder["code"] = deliver_payin_callback(fresh, payload, attempt=1)

    transaction.on_commit(_send)
    return holder.get("code")


def schedule_payout_callback(pay_out, data) -> int | None:
    pay_out_id = pay_out.pk
    payload = dict(data or {})
    holder: dict = {}

    def _send() -> None:
        from payments.models import PayOut

        fresh = (
            PayOut.objects.select_related(
                "status",
                "currency",
                "payment_system",
                "merchant",
                "order",
            )
            .filter(pk=pay_out_id)
            .first()
        )
        if fresh is None:
            return
        holder["code"] = deliver_payout_callback(fresh, payload, attempt=1)

    transaction.on_commit(_send)
    return holder.get("code")


def deliver_payin_callback(pay_in, data, *, attempt: int) -> int | None:
    if not pay_in.callback_url:
        return None
    from payments.integrations.bitwire.callbacks import try_send_bitwire_payin_callback
    from payments.integrations.express.callbacks import try_send_express_payin_callback
    from payments.integrations.melbet.callbacks import try_send_melbet_payin_callback
    from payments.merchant_deal_quote import callback_extra_fields

    status_name = None
    if pay_in.status_id:
        status_name = pay_in.status.name
    elif isinstance(data, dict):
        status_name = data.get("status")
    if try_send_melbet_payin_callback(pay_in, status_name=status_name):
        return None
    if try_send_express_payin_callback(pay_in, status_name=status_name):
        return None
    if try_send_bitwire_payin_callback(pay_in, status_name=status_name):
        return None

    body = dict(data or {})
    body["status"] = status_name
    body["id"] = str(pay_in.id)
    body["order_id"] = pay_in.merchant_order_id
    body["amount"] = float(pay_in.amount)
    body["currency"] = pay_in.currency.symbol if pay_in.currency_id else None
    body["payment_system"] = pay_in.payment_system.name if pay_in.payment_system_id else None
    body["recalculated"] = bool(pay_in.order.recalculated) if pay_in.order_id else False
    body["timestamp"] = int(timezone.now().timestamp())
    body.update(callback_extra_fields(pay_in))
    signature = pay_in.merchant.api_keys.get(active=True).sign_data(body)
    code, response_text = _post(pay_in.callback_url, body, signature)

    from payments.payin_trace import Direction, trace_log

    trace_log(
        pay_in=pay_in,
        direction=Direction.MERCHANT_CALLBACK,
        body={"request": body, "response_preview": response_text},
        http_method="POST",
        url=pay_in.callback_url,
        status_code=code,
        note=f"status={body.get('status')} attempt={attempt}",
    )
    if _ok(code):
        _mark_done(pay_in=pay_in)
        return code
    if attempt == 1:
        time.sleep(FAST_RETRY_DELAY_SEC)
        return deliver_payin_callback(pay_in, data, attempt=2)
    _remember_retry(pay_in=pay_in, attempt=attempt, status_code=code)
    return code


def deliver_payout_callback(pay_out, data, *, attempt: int) -> int | None:
    if not pay_out.callback_url:
        return None
    from payments.integrations.bitwire.callbacks import try_send_bitwire_payout_callback
    from payments.integrations.melbet.callbacks import try_send_melbet_payout_callback

    status_name = None
    if pay_out.status_id:
        status_name = pay_out.status.name
    elif isinstance(data, dict):
        status_name = data.get("status")
    if try_send_melbet_payout_callback(pay_out, status_name=status_name):
        return None
    if try_send_bitwire_payout_callback(pay_out, status_name=status_name):
        return None

    body = dict(data or {})
    body["status"] = status_name
    body["id"] = str(pay_out.id)
    body["order_id"] = pay_out.merchant_order_id
    body["amount"] = float(pay_out.amount)
    body["currency"] = pay_out.currency.symbol if pay_out.currency_id else None
    body["payment_system"] = pay_out.payment_system.name if pay_out.payment_system_id else None
    body["recalculated"] = bool(pay_out.order.recalculated) if pay_out.order_id else False
    body["timestamp"] = int(timezone.now().timestamp())
    signature = pay_out.merchant.api_keys.get(active=True).sign_data(body)
    code, response_text = _post(pay_out.callback_url, body, signature)

    from payments.payin_trace import Direction, trace_log

    trace_log(
        pay_in=None,
        merchant=pay_out.merchant,
        merchant_order_id=pay_out.merchant_order_id or "",
        direction=Direction.MERCHANT_CALLBACK,
        body={"request": body, "response_preview": response_text, "pay_out_id": str(pay_out.id)},
        http_method="POST",
        url=pay_out.callback_url,
        status_code=code,
        note=f"payout status={body.get('status')} attempt={attempt}",
    )
    if _ok(code):
        _mark_done(pay_out=pay_out)
        return code
    if attempt == 1:
        time.sleep(FAST_RETRY_DELAY_SEC)
        return deliver_payout_callback(pay_out, data, attempt=2)
    _remember_retry(pay_out=pay_out, attempt=attempt, status_code=code)
    return code


def retry_due_merchant_callbacks(limit: int = 40) -> int:
    from payments.models import MerchantCallbackRetry, PayIn, PayOut

    now = timezone.now()
    rows = list(
        MerchantCallbackRetry.objects.filter(done=False, next_attempt_at__lte=now)
        .order_by("next_attempt_at")[:limit]
    )
    sent = 0
    for row in rows:
        attempt = int(row.attempts or 0) + 1
        if row.pay_in_id:
            pay_in = (
                PayIn.objects.select_related(
                    "status", "currency", "payment_system", "merchant", "order"
                )
                .filter(pk=row.pay_in_id)
                .first()
            )
            if pay_in is None:
                row.done = True
                row.save(update_fields=["done"])
                continue
            deliver_payin_callback(pay_in, {"status": pay_in.status.name if pay_in.status_id else None}, attempt=attempt)
            sent += 1
        elif row.pay_out_id:
            pay_out = (
                PayOut.objects.select_related(
                    "status", "currency", "payment_system", "merchant", "order"
                )
                .filter(pk=row.pay_out_id)
                .first()
            )
            if pay_out is None:
                row.done = True
                row.save(update_fields=["done"])
                continue
            deliver_payout_callback(
                pay_out,
                {"status": pay_out.status.name if pay_out.status_id else None},
                attempt=attempt,
            )
            sent += 1
    return sent


def _post(url: str, body: dict, signature: str) -> tuple[int, str]:
    headers = {"Signature": signature, "Content-Type": "application/json"}
    try:
        response = requests.post(url, json=body, headers=headers, timeout=CALLBACK_TIMEOUT_SEC)
        return response.status_code, (response.text or "")[:2000]
    except Exception as exc:
        logger.error("Callback to %s failed: %s", url, exc)
        return 500, str(exc)[:2000]


def _ok(code: int | None) -> bool:
    return code is not None and 200 <= int(code) < 300


def _remember_retry(*, attempt: int, status_code: int | None, pay_in=None, pay_out=None) -> None:
    from payments.models import MerchantCallbackRetry

    if attempt >= MAX_ATTEMPTS:
        _mark_done(pay_in=pay_in, pay_out=pay_out, exhausted=True)
        return
    delay_index = min(max(attempt - 2, 0), len(RETRY_DELAYS_SEC) - 1)
    delay = RETRY_DELAYS_SEC[delay_index]
    defaults = {
        "attempts": attempt,
        "next_attempt_at": timezone.now() + timedelta(seconds=delay),
        "last_status_code": status_code,
        "done": False,
    }
    if pay_in is not None:
        MerchantCallbackRetry.objects.update_or_create(pay_in=pay_in, defaults=defaults)
    elif pay_out is not None:
        MerchantCallbackRetry.objects.update_or_create(pay_out=pay_out, defaults=defaults)


def _mark_done(*, pay_in=None, pay_out=None, exhausted: bool = False) -> None:
    from payments.models import MerchantCallbackRetry

    qs = MerchantCallbackRetry.objects.all()
    if pay_in is not None:
        qs = qs.filter(pay_in=pay_in)
    elif pay_out is not None:
        qs = qs.filter(pay_out=pay_out)
    else:
        return
    qs.update(done=True, last_status_code=None if exhausted else 200)
