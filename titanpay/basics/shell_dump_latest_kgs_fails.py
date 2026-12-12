"""Последние Melbet C2CKGS/PHONEKGS (и опц. QRKGS) + полные PSP/routing traces.

  MERCHANT=melbet LIMIT=6 HOURS=2 \
  docker compose exec -T -e MERCHANT -e LIMIT -e HOURS app python manage.py shell \
    < titanpay/basics/shell_dump_latest_kgs_fails.py
"""
from __future__ import annotations

import importlib
import json
import os
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from payments.models import PayIn, PayInTraceLog
from payments.psp_payin import _PSP_SESSION_PROVIDER_FIELDS

MERCHANT = (os.environ.get("MERCHANT") or "melbet").strip()
LIMIT = int(os.environ.get("LIMIT") or "6")
HOURS = int(os.environ.get("HOURS") or "2")
PS = [
    p.strip().upper()
    for p in (os.environ.get("PS") or "C2CKGS,PHONEKGS,QRKGS").split(",")
    if p.strip()
]


def _clip(obj, n: int = 3500):
    try:
        s = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, default=str)
    except Exception:
        s = str(obj)
    return s if len(s) <= n else s[:n] + f"... <truncated {len(s)-n}>"


since = timezone.now() - timedelta(hours=HOURS)
rows = list(
    PayIn.objects.filter(
        merchant__user__username__iexact=MERCHANT,
        currency__symbol="KGS",
        payment_system__name__in=PS,
        created_at__gte=since,
    )
    .select_related(
        "status",
        "payment_system",
        "order__status",
        "order__payment_details__group__trader__user",
    )
    .order_by("-created_at")[:LIMIT]
)

print(
    f"=== latest {MERCHANT} KGS {PS} since {since.isoformat()} fetched={len(rows)} ===",
    flush=True,
)

for pi in rows:
    od = pi.order
    trader = "-"
    if od and od.payment_details and od.payment_details.group and od.payment_details.group.trader:
        trader = getattr(od.payment_details.group.trader.user, "username", None) or "-"
    print("\n" + "=" * 72, flush=True)
    print(
        f"moid={pi.merchant_order_id} pay_in={pi.id} "
        f"ps={getattr(pi.payment_system,'name',None)} amt={pi.amount} "
        f"payin={getattr(pi.status,'name',None)} "
        f"order={getattr(getattr(od,'status',None),'name',None)} "
        f"trader={trader} created={pi.created_at}",
        flush=True,
    )

    print("  -- PSP sessions --", flush=True)
    any_sess = False
    for model_path, provider, field_name in _PSP_SESSION_PROVIDER_FIELDS:
        mod, cls = model_path.rsplit(".", 1)
        model = getattr(importlib.import_module(mod), cls)
        s = model.objects.filter(pay_in_id=pi.id).order_by("-id").first()
        if s is None:
            continue
        any_sess = True
        print(
            f"  [{provider}] ext={getattr(s, field_name, None)} "
            f"last_status={getattr(s, 'last_notified_status', '')!r}",
            flush=True,
        )
        cr = getattr(s, "create_response", None)
        wh = getattr(s, "last_webhook_payload", None)
        if cr:
            print(f"    create_response: {_clip(cr)}", flush=True)
        if wh:
            print(f"    last_webhook: {_clip(wh)}", flush=True)
    if not any_sess:
        print("  (no PSP sessions)", flush=True)

    logs = list(
        PayInTraceLog.objects.filter(Q(pay_in=pi) | Q(merchant_order_id=pi.merchant_order_id))
        .order_by("created_at")[:50]
    )
    print(f"  -- traces ({len(logs)}) --", flush=True)
    for row in logs:
        # always show routing decisions + provider IO + merchant response
        interesting = (
            row.direction in {
                "merchant_request",
                "merchant_response",
                "routing",
            }
            or row.direction.endswith("_out_request")
            or row.direction.endswith("_out_response")
            or "psp" in (row.direction or "")
        )
        if not interesting:
            continue
        print(
            f"  {row.created_at} dir={row.direction} code={row.status_code} note={(row.note or '')!r}",
            flush=True,
        )
        if row.url:
            print(f"    url={row.url}", flush=True)
        if row.body not in (None, "", {}, []):
            body = row.body
            # compact routing body: keep excluded/included/chosen/skipped
            if row.direction == "routing" and isinstance(body, dict) and "queryset" in body:
                q = body.get("queryset") or {}
                compact = {
                    "chosen": body.get("chosen"),
                    "skipped": body.get("skipped"),
                    "sort": body.get("sort"),
                    "excluded_psp": q.get("excluded_psp"),
                    "included_psp": q.get("included_psp"),
                    "included_traders": q.get("included_traders"),
                    "fallback_candidates": body.get("fallback_candidates"),
                    "amount": q.get("amount") or (body.get("solution") or {}).get("amount"),
                    "ps": q.get("ps"),
                }
                print(f"    body={_clip(compact, 4000)}", flush=True)
            else:
                print(f"    body={_clip(body, 4000)}", flush=True)

print("\nDONE", flush=True)
