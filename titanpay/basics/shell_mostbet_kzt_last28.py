"""Mostbet KZT: последние N депозитов — статусы, PSP, причины фейла.

  cd ~/project && docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_mostbet_kzt_last28.py

  LIMIT=28 MERCHANT=mostbet PS=C2CKZT
"""
from __future__ import annotations

import importlib
import os
from collections import Counter

from django.db.models import Q
from django.utils import timezone

from payments.models import PayIn, PayInTraceLog
from payments.psp_payin import _PSP_SESSION_PROVIDER_FIELDS, psp_external_reference
from trade.models import InOrderStatusChange

LIMIT = int(os.environ.get("LIMIT") or "28")
MERCHANT = (os.environ.get("MERCHANT") or "mostbet").strip()
PS = (os.environ.get("PS") or "").strip()  # optional filter, e.g. C2CKZT
CUR = (os.environ.get("CUR") or "KZT").strip()

qs = (
    PayIn.objects.filter(merchant__user__username=MERCHANT, currency__symbol=CUR)
    .select_related(
        "status",
        "currency",
        "payment_system",
        "order__status",
        "order__payment_details__group__trader__user",
    )
    .order_by("-created_at")
)
if PS:
    qs = qs.filter(payment_system__name=PS)

rows = list(qs[:LIMIT])
print(f"=== {MERCHANT} {CUR} last {LIMIT}  now={timezone.now().isoformat()} PS={PS or '*'} ===")
print(f"fetched={len(rows)}")
ctr = Counter(getattr(r.status, "name", None) for r in rows)
print("statuses:", dict(ctr))
ps_ctr = Counter(getattr(r.payment_system, "name", None) for r in rows)
print("payment_systems:", dict(ps_ctr))

trader_ctr = Counter()
psp_status_ctr = Counter()
fail_notes = Counter()

for i, pi in enumerate(rows, 1):
    order = pi.order
    trader = "-"
    if order and order.payment_details and order.payment_details.group and order.payment_details.group.trader:
        trader = getattr(order.payment_details.group.trader.user, "username", None) or "-"
    trader_ctr[trader] += 1

    psp_info = "-"
    last_st = ""
    for model_path, provider, field_name in _PSP_SESSION_PROVIDER_FIELDS:
        mod, cls = model_path.rsplit(".", 1)
        model = getattr(importlib.import_module(mod), cls)
        s = model.objects.filter(pay_in_id=pi.id).order_by("-id").first()
        if s is None:
            continue
        ext = getattr(s, field_name, None) or ""
        last_st = getattr(s, "last_notified_status", "") or ""
        wh = getattr(s, "last_webhook_payload", None) or {}
        wh_st = wh.get("status") if isinstance(wh, dict) else None
        if last_st or wh_st or ext:
            psp_info = f"{provider}:{ext or '-'} st={last_st or wh_st or '-'}"
            key = f"{provider}:{(last_st or wh_st or 'empty')}"
            psp_status_ctr[key] += 1
            break

    rej = getattr(order, "rejection_reason", None) if order else None
    age_m = None
    if pi.created_at and pi.updated_at and getattr(pi.status, "name", None) in {"Failed", "Declined", "Success"}:
        age_m = round((pi.updated_at - pi.created_at).total_seconds() / 60.0, 1)

    # last meaningful routing/callback notes
    notes = list(
        PayInTraceLog.objects.filter(Q(pay_in=pi) | Q(merchant_order_id=pi.merchant_order_id))
        .order_by("-created_at")
        .values_list("direction", "status_code", "note")[:8]
    )
    interesting = []
    for direction, code, note in notes:
        n = note or ""
        if direction.endswith("_out_response") or "callback" in direction or n in {
            "psp provider fallback",
            "create ok",
            "psp create failed",
        }:
            interesting.append(f"{direction}:{code}:{n}")
            if direction.endswith("_out_response") and code not in (None, 200, 201):
                fail_notes[f"{direction}:{code}"] += 1

    print(
        f"{i:02d} {pi.created_at} moid={pi.merchant_order_id} "
        f"amt={pi.amount} ps={getattr(pi.payment_system,'name',None)} "
        f"payin={getattr(pi.status,'name',None)} "
        f"order={getattr(getattr(order,'status',None),'name',None)} "
        f"trader={trader} rej={rej} ttl_min={age_m} {psp_info}"
    )
    if interesting[:4]:
        print("    " + " | ".join(interesting[:4]))

print("\n--- aggregates ---")
print("traders:", dict(trader_ctr))
print("psp final statuses:", dict(psp_status_ctr))
print("provider http errors (from recent traces):", dict(fail_notes))

# slightly wider window for context
from datetime import timedelta
from django.db.models import Count

since = timezone.now() - timedelta(hours=6)
wide = PayIn.objects.filter(
    merchant__user__username=MERCHANT,
    currency__symbol=CUR,
    created_at__gte=since,
)
print(f"\n{MERCHANT} {CUR} last 6h total={wide.count()}")
for row in wide.values("status__name").annotate(c=Count("id")).order_by("-c"):
    print(" ", row)
for row in wide.values("payment_system__name", "status__name").annotate(c=Count("id")).order_by(
    "payment_system__name", "-c"
):
    print(" ", row)

print("DONE")
