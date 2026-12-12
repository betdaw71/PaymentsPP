"""Полные trace/PSP ответы по merchant_order_id (PayPlat/Prisma и др.).

  MERCHANT_ORDER_IDS=25042407855,25042405959,25042409559 \\
  docker compose exec -T -e MERCHANT_ORDER_IDS app python manage.py shell \\
    < titanpay/basics/shell_dump_payin_psp_traces.py
"""
from __future__ import annotations

import importlib
import json
import os

from django.db.models import Q

from payments.models import PayIn, PayInTraceLog
from payments.psp_payin import _PSP_SESSION_PROVIDER_FIELDS

MOIDS = [
    x.strip()
    for x in (os.environ.get("MERCHANT_ORDER_IDS") or "").split(",")
    if x.strip()
]
LIMIT = int(os.environ.get("LIMIT") or "40")


def _clip(obj, n: int = 2500):
    try:
        s = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, default=str)
    except Exception:
        s = str(obj)
    if len(s) > n:
        return s[:n] + f"... <truncated {len(s)-n} chars>"
    return s


if not MOIDS:
    print("ERROR: set MERCHANT_ORDER_IDS=id1,id2")
    raise SystemExit(0)

for moid in MOIDS:
    print("\n" + "=" * 72, flush=True)
    print(f"MOID={moid}", flush=True)
    pi = (
        PayIn.objects.filter(merchant_order_id=moid)
        .select_related(
            "status",
            "payment_system",
            "merchant__user",
            "order__status",
            "order__payment_details__group__trader__user",
        )
        .first()
    )
    if not pi:
        print("  NOT FOUND", flush=True)
        continue
    od = pi.order
    trader = "-"
    if od and od.payment_details and od.payment_details.group and od.payment_details.group.trader:
        trader = getattr(od.payment_details.group.trader.user, "username", None) or "-"
    print(
        f"  pay_in={pi.id} merchant={getattr(getattr(pi.merchant,'user',None),'username',None)} "
        f"ps={getattr(pi.payment_system,'name',None)} amt={pi.amount} "
        f"payin={getattr(pi.status,'name',None)} order={getattr(getattr(od,'status',None),'name',None)} "
        f"trader={trader}",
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
        .order_by("created_at")[:LIMIT]
    )
    print(f"  -- traces ({len(logs)}) --", flush=True)
    for row in logs:
        print(
            f"  {row.created_at} dir={row.direction} code={row.status_code} note={(row.note or '')!r}",
            flush=True,
        )
        if row.url:
            print(f"    url={row.url}", flush=True)
        if row.body not in (None, "", {}, []):
            print(f"    body={_clip(row.body, 3500)}", flush=True)

print("\nDONE", flush=True)
