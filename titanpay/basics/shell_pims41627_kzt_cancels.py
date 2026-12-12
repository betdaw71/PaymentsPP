"""PIMS-41627: причины отмены KZT депозитов (Mostbet / Aggrepay).

Только чтение. На steepchocolate:

  cd ~/project && docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_pims41627_kzt_cancels.py
"""
from __future__ import annotations

from collections import Counter
from datetime import timedelta
from uuid import UUID

from django.db.models import Count, Q
from django.utils import timezone

from payments.models import PayIn, PayInTraceLog
from payments.psp_payin import _PSP_SESSION_PROVIDER_FIELDS, psp_external_reference
from trade.models import InOrder, InOrderStatusChange

IDS = [
    "ca60bc96-45aa-4d15-a3de-3a9f52484878",
    "4bab0743-5b5e-42b6-b621-4dd9c42378f3",
    "5e2f9cd2-d02d-44bc-8c30-97a63483a6f2",
    "51b58f76-a15c-4a97-9bad-786f29e44b39",
]

REJECTION_MAP = {
    "no-pay": "No payment",
    "inc-check": "Incorrect check",
    "wr-req": "Wrong reqs",
    "wr-dir": "Wrong SBP direction",
}


def _candidates(raw: str) -> list[str]:
    out = [raw]
    if not raw.endswith("g"):
        out.append(raw + "g")
    if raw.endswith("g"):
        out.append(raw[:-1])
    # unique preserve order
    seen = set()
    uniq = []
    for x in out:
        if x not in seen:
            seen.add(x)
            uniq.append(x)
    return uniq


def _find_pay_in(raw: str):
    for token in _candidates(raw):
        pi = (
            PayIn.objects.filter(merchant_order_id=token)
            .select_related(
                "status",
                "currency",
                "payment_system",
                "merchant__user",
                "order__status",
                "order__solution__merchant__user",
                "order__solution__payment_system",
                "order__payment_details__group__trader__user",
                "client",
            )
            .first()
        )
        if pi:
            return pi, "merchant_order_id", token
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
                "order__solution__merchant__user",
                "order__solution__payment_system",
                "order__payment_details__group__trader__user",
                "client",
            )
            .first()
        )
        if pi:
            return pi, "pay_in.id", token
        order = (
            InOrder.objects.filter(id=uid)
            .select_related(
                "status",
                "solution__merchant__user",
                "solution__payment_system",
                "payment_details__group__trader__user",
            )
            .first()
        )
        if order:
            pi = (
                PayIn.objects.filter(order=order)
                .select_related(
                    "status",
                    "currency",
                    "payment_system",
                    "merchant__user",
                    "order__status",
                    "order__solution__merchant__user",
                    "order__solution__payment_system",
                    "order__payment_details__group__trader__user",
                    "client",
                )
                .order_by("-created_at")
                .first()
            )
            if pi:
                return pi, "in_order.id", token
            return None, "in_order_only", order
    return None, "not_found", None


def _session_dump(pay_in: PayIn) -> None:
    import importlib

    for model_path, provider, field_name in _PSP_SESSION_PROVIDER_FIELDS:
        module_name, class_name = model_path.rsplit(".", 1)
        model = getattr(importlib.import_module(module_name), class_name)
        session = model.objects.filter(pay_in_id=pay_in.id).order_by("-id").first()
        if session is None:
            continue
        ext = getattr(session, field_name, None)
        last_status = getattr(session, "last_notified_status", "") or ""
        wh = getattr(session, "last_webhook_payload", None) or {}
        cr = getattr(session, "create_response", None) or {}
        print(f"  PSP session: {provider} ext={ext} last_status={last_status!r}")
        if isinstance(wh, dict) and wh:
            keys = sorted(wh.keys())[:20]
            interesting = {}
            for k in (
                "status",
                "sub_status",
                "state",
                "outcome",
                "reason",
                "cancel_reason",
                "message",
                "error",
                "fail_reason",
                "decline_reason",
            ):
                if k in wh:
                    interesting[k] = wh.get(k)
            print(f"    webhook_keys={keys}")
            if interesting:
                print(f"    webhook_interesting={interesting}")
        if isinstance(cr, dict) and cr:
            interesting = {}
            for k in ("status", "success", "error", "message", "reason"):
                if k in cr:
                    interesting[k] = cr.get(k)
            if interesting:
                print(f"    create_interesting={interesting}")


def _trace_tail(pay_in: PayIn, limit: int = 12) -> None:
    logs = (
        PayInTraceLog.objects.filter(Q(pay_in=pay_in) | Q(merchant_order_id=pay_in.merchant_order_id))
        .order_by("-created_at")[:limit]
    )
    if not logs:
        print("  trace: (empty)")
        return
    print(f"  trace last {len(logs)}:")
    for row in reversed(list(logs)):
        note = (row.note or "")[:120]
        print(
            f"    {row.created_at} dir={row.direction} code={row.status_code} "
            f"note={note!r}"
        )


print("=== PIMS-41627 KZT cancel lookup ===")
print(f"now={timezone.now().isoformat()}")

for raw in IDS:
    print("\n" + "=" * 72)
    print(f"QUERY {raw}")
    pi, how, extra = _find_pay_in(raw)
    if how == "not_found":
        print("  NOT FOUND as merchant_order_id / pay_in.id / in_order.id (+optional g)")
        continue
    if how == "in_order_only":
        order = extra
        print(f"  found InOrder only id={order.id}")
        print(f"  status={getattr(order.status, 'name', None)}")
        print(f"  rejection_reason={order.rejection_reason} ({REJECTION_MAP.get(order.rejection_reason)})")
        print(f"  amount={order.amount} created={order.creation_date}")
        continue

    order = pi.order
    merchant = getattr(getattr(pi.merchant, "user", None), "username", None)
    ps = getattr(pi.payment_system, "name", None)
    cur = getattr(pi.currency, "symbol", None)
    trader = None
    if order and order.payment_details and order.payment_details.group and order.payment_details.group.trader:
        trader = getattr(order.payment_details.group.trader.user, "username", None)

    print(f"  matched_via={how} token={extra}")
    print(f"  pay_in.id={pi.id}")
    print(f"  merchant_order_id={pi.merchant_order_id}")
    print(f"  merchant={merchant} currency={cur} ps={ps} amount={pi.amount}")
    print(f"  pay_in.status={getattr(pi.status, 'name', None)} updated={pi.updated_at} created={pi.created_at}")
    if order is None:
        print("  order: NONE")
    else:
        print(f"  in_order.id={order.id}")
        print(f"  in_order.status={getattr(order.status, 'name', None)}")
        print(
            f"  rejection_reason={order.rejection_reason!r} "
            f"({REJECTION_MAP.get(order.rejection_reason, '-')})"
        )
        print(f"  trader={trader} created={order.creation_date} completed={order.completion_date}")
        changes = (
            InOrderStatusChange.objects.filter(order=order)
            .select_related("status")
            .order_by("created_at")
        )
        print("  status history:")
        for ch in changes:
            print(f"    {ch.created_at} -> {ch.status.name} (+{ch.timedelta}s)")

    ref = psp_external_reference(pi)
    if ref:
        print(f"  psp_ref={ref}")
    _session_dump(pi)
    _trace_tail(pi)

# Health snapshot: KZT last 6h
since = timezone.now() - timedelta(hours=6)
print("\n" + "=" * 72)
print(f"=== KZT PayIn health last 6h since={since.isoformat()} ===")
qs = PayIn.objects.filter(currency__symbol="KZT", created_at__gte=since)
print(f"total={qs.count()}")
by_status = (
    qs.values("status__name")
    .annotate(c=Count("id"))
    .order_by("-c")
)
for row in by_status:
    print(f"  status={row['status__name']!r}: {row['c']}")

by_ps = (
    qs.values("payment_system__name", "status__name")
    .annotate(c=Count("id"))
    .order_by("payment_system__name", "-c")
)
print("by payment_system × status:")
for row in by_ps:
    print(f"  {row['payment_system__name']}/{row['status__name']}: {row['c']}")

for uname in ("aggrepay", "mostbet", "pandapay_local_kzt", "pandapay"):
    mqs = qs.filter(merchant__user__username=uname)
    if not mqs.exists():
        continue
    ctr = Counter(mqs.values_list("status__name", flat=True))
    print(f"merchant={uname} total={mqs.count()} statuses={dict(ctr)}")

print("\nDONE")
