"""Сверка заявок из чата саппорта Mostbet (VIP / Expired vs Success).

Только чтение.

  cd ~/project && docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_mostbet_chat_dispute_lookup.py
"""
from __future__ import annotations

import importlib
from uuid import UUID

from django.db.models import Q

from payments.models import PayIn, PayInTraceLog
from payments.psp_payin import _PSP_SESSION_PROVIDER_FIELDS, psp_external_reference
from trade.models import InOrder, InOrderStatusChange

# Unique merchant_order_id / UUID from Mostbet support chat (deduped)
MOIDS = [
    "bb4b3244-0f6e-4df8-9517-daee18d7e313",
    "28b331cb-25ba-4bd3-9448-d55602c90e09",
    "a670d551-ff4f-44e4-88f0-a72648c4f901",
    "330a1ca7-7457-4f86-9a85-cdeda2da7898",
    "df7936b1-975e-4d8f-a17a-5d3a68160d4f",
    "32aee268-2450-4fb0-a2fd-ee62b4ecb1ef",
    "9020b2c9-8486-4002-87de-877a7250abad",
]

# Extra numeric tokens from chat (may be provider/player/internal refs)
EXTRA_TOKENS = [
    "1184246158",
    "260874138",
    "9397815",
    "1175248231",
    "260699566",
    "8072158",
    "1169530557",
]

REJECTION_MAP = {
    "no-pay": "No payment",
    "inc-check": "Incorrect check",
    "wr-req": "Wrong reqs",
    "wr-dir": "Wrong SBP direction",
}


def cands(raw: str) -> list[str]:
    out = [raw]
    if not raw.endswith("g"):
        out.append(raw + "g")
    else:
        out.append(raw[:-1])
    return list(dict.fromkeys(out))


def find_pay_in(raw: str):
    for token in cands(raw):
        pi = (
            PayIn.objects.filter(merchant_order_id=token)
            .select_related(
                "status",
                "currency",
                "payment_system",
                "merchant__user",
                "order__status",
                "order__payment_details__group__trader__user",
            )
            .first()
        )
        if pi:
            return pi, "moid", token
        try:
            uid = UUID(token)
        except Exception:
            continue
        pi = (
            PayIn.objects.filter(id=uid)
            .select_related(
                "status",
                "currency",
                "payment_system",
                "merchant__user",
                "order__status",
                "order__payment_details__group__trader__user",
            )
            .first()
        )
        if pi:
            return pi, "pay_in.id", token
        order = InOrder.objects.filter(id=uid).first()
        if order:
            pi = (
                PayIn.objects.filter(order=order)
                .select_related(
                    "status",
                    "currency",
                    "payment_system",
                    "merchant__user",
                    "order__status",
                    "order__payment_details__group__trader__user",
                )
                .order_by("-created_at")
                .first()
            )
            if pi:
                return pi, "in_order.id", token
    # numeric extras: search psp sessions / traces / merchant_order_id contains
    if raw.isdigit():
        pi = (
            PayIn.objects.filter(merchant_order_id__icontains=raw)
            .select_related(
                "status",
                "currency",
                "payment_system",
                "merchant__user",
                "order__status",
                "order__payment_details__group__trader__user",
            )
            .order_by("-created_at")
            .first()
        )
        if pi:
            return pi, "moid_contains", raw
        # search in trace body note
        log = (
            PayInTraceLog.objects.filter(Q(note__icontains=raw) | Q(body__icontains=raw))
            .order_by("-created_at")
            .first()
        )
        if log and log.pay_in_id:
            pi = (
                PayIn.objects.filter(id=log.pay_in_id)
                .select_related(
                    "status",
                    "currency",
                    "payment_system",
                    "merchant__user",
                    "order__status",
                    "order__payment_details__group__trader__user",
                )
                .first()
            )
            if pi:
                return pi, "trace", raw
    return None, None, None


def dump_sessions(pi: PayIn) -> None:
    for model_path, provider, field_name in _PSP_SESSION_PROVIDER_FIELDS:
        mod, cls = model_path.rsplit(".", 1)
        model = getattr(importlib.import_module(mod), cls)
        s = model.objects.filter(pay_in_id=pi.id).order_by("-id").first()
        if s is None:
            continue
        wh = getattr(s, "last_webhook_payload", None) or {}
        interesting = {}
        if isinstance(wh, dict):
            for k in (
                "status",
                "sub_status",
                "state",
                "outcome",
                "reason",
                "cancel_reason",
                "message",
                "error",
                "amount",
                "paid_amount",
                "fact_amount",
            ):
                if k in wh:
                    interesting[k] = wh.get(k)
        print(
            f"  PSP {provider} ext={getattr(s, field_name, None)} "
            f"last_status={getattr(s, 'last_notified_status', '')!r} interesting={interesting}"
        )


print("=== Mostbet chat disputes (unique MOIDs) ===")
print(f"unique_moids={len(MOIDS)}")
for raw in MOIDS:
    print("\n" + "=" * 72)
    print("QUERY", raw)
    pi, how, token = find_pay_in(raw)
    if not pi:
        print("  NOT FOUND")
        continue
    order = pi.order
    trader = "-"
    if order and order.payment_details and order.payment_details.group and order.payment_details.group.trader:
        trader = getattr(order.payment_details.group.trader.user, "username", None) or "-"
    print(f"  via={how} token={token}")
    print(f"  pay_in={pi.id} moid={pi.merchant_order_id}")
    print(
        f"  merchant={getattr(getattr(pi.merchant, 'user', None), 'username', None)} "
        f"{getattr(pi.currency, 'symbol', None)} {getattr(pi.payment_system, 'name', None)} "
        f"amount={pi.amount}"
    )
    print(
        f"  pay_in.status={getattr(pi.status, 'name', None)} "
        f"created={pi.created_at} updated={pi.updated_at}"
    )
    if not order:
        print("  order=NONE")
    else:
        print(
            f"  in_order={order.id} status={getattr(order.status, 'name', None)} "
            f"recalculated={getattr(order, 'recalculated', None)} "
            f"amount={order.amount} rej={order.rejection_reason!r} "
            f"({REJECTION_MAP.get(order.rejection_reason, '-')})"
        )
        print(f"  trader={trader} created={order.creation_date} completed={order.completion_date}")
        for ch in (
            InOrderStatusChange.objects.filter(order=order)
            .select_related("status")
            .order_by("created_at")
        ):
            print(f"    {ch.created_at} -> {ch.status.name} (+{ch.timedelta}s)")
    ref = psp_external_reference(pi)
    if ref:
        print(f"  psp_ref={ref}")
    dump_sessions(pi)
    # mismatch flag
    ps = getattr(pi.status, "name", None)
    os_ = getattr(getattr(order, "status", None), "name", None) if order else None
    if ps == "Success" and os_ and os_ != "Completed":
        print(f"  !! MISMATCH pay_in=Success but in_order={os_}")
    if os_ == "Completed" and ps and ps != "Success":
        print(f"  !! MISMATCH in_order=Completed but pay_in={ps}")
    if ps == "Failed" and os_ == "Expired":
        print("  note: Failed+Expired = типичный TTL/auto_decline путь")
    if ps == "Success" and os_ == "Completed":
        print("  note: у нас SUCCESS/Completed")

print("\n=== Extra numeric tokens (best-effort) ===")
for raw in EXTRA_TOKENS:
    pi, how, token = find_pay_in(raw)
    if not pi:
        # also search psp external ids
        found = None
        for model_path, provider, field_name in _PSP_SESSION_PROVIDER_FIELDS:
            mod, cls = model_path.rsplit(".", 1)
            model = getattr(importlib.import_module(mod), cls)
            # try common id fields as string contains
            for f in (field_name, "external_id", "provider_order_id", "provider_deal_id"):
                if not hasattr(model, f):
                    continue
                s = model.objects.filter(**{f"{f}__icontains": raw}).order_by("-id").first()
                if s is not None:
                    found = (provider, f, getattr(s, f, None), s.pay_in_id)
                    break
            if found:
                break
        if found:
            provider, f, val, pay_in_id = found
            pi = PayIn.objects.filter(id=pay_in_id).select_related("status", "order__status").first()
            print(
                f"  {raw} -> PSP {provider}.{f}={val} pay_in={pay_in_id} "
                f"payin={getattr(getattr(pi, 'status', None), 'name', None)} "
                f"order={getattr(getattr(getattr(pi, 'order', None), 'status', None), 'name', None)} "
                f"moid={getattr(pi, 'merchant_order_id', None)}"
            )
        else:
            print(f"  {raw} -> NOT FOUND")
        continue
    print(
        f"  {raw} via={how} moid={pi.merchant_order_id} "
        f"payin={getattr(pi.status, 'name', None)} "
        f"order={getattr(getattr(pi.order, 'status', None), 'name', None)} "
        f"amount={pi.amount}"
    )

print("\nDONE")
