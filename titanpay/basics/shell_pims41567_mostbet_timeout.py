"""PIMS-41567: разбор Mostbet KZT Read timed out по merchant_order_id / pay_in id.

Mostbet пишет:
  Problem during execute http-request Error : Read timed out
Это их клиентский HTTP timeout на наш create (H2H), не наш exception.

  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_pims41567_mostbet_timeout.py

  ID=767f0b5c-1c27-4e58-a1bd-30add8a57cb9 \\
  docker compose exec -T -e ID=\"$ID\" app python manage.py shell \\
    < titanpay/basics/shell_pims41567_mostbet_timeout.py
"""
from __future__ import annotations

import os
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from payments.models import PayIn, PayInTraceLog

OID = (os.environ.get("ID") or "767f0b5c-1c27-4e58-a1bd-30add8a57cb9").strip()
AROUND_H = int((os.environ.get("AROUND_H") or "2").strip() or "2")

print("=" * 72)
print(f"PIMS-41567 / Mostbet timeout lookup  id={OID}")
print("=" * 72)

qs = PayIn.objects.select_related(
    "status",
    "currency",
    "payment_system",
    "merchant",
    "merchant__user",
    "order",
    "order__status",
    "order__payment_details",
    "order__payment_details__group",
    "order__payment_details__group__trader",
    "order__payment_details__group__trader__user",
).filter(Q(id=OID) | Q(merchant_order_id=OID)).order_by("-created_at")

rows = list(qs[:10])
if not rows:
    print("PayIn НЕ найден ни по id, ни по merchant_order_id.")
    print("Значит Mostbet оборвал HTTP до нашего успешного create, либо id чужой системы.")
    print()
    print("Смотри access/app логи по этой строке (команды ниже в комментарии скрипта).")
else:
    for pay_in in rows:
        order = pay_in.order
        trader = None
        if order and order.payment_details_id and order.payment_details and order.payment_details.group_id:
            trader = order.payment_details.group.trader
        uname = getattr(getattr(trader, "user", None), "username", None) or "—"
        print(f"pay_in:          {pay_in.id}")
        print(f"merchant_order:  {pay_in.merchant_order_id}")
        print(f"merchant:        {getattr(getattr(pay_in.merchant, 'user', None), 'username', None)}")
        print(f"status:          {getattr(pay_in.status, 'name', None)}")
        print(f"amount:          {pay_in.amount} {getattr(pay_in.currency, 'symbol', '')}")
        print(f"payment_system:  {getattr(pay_in.payment_system, 'name', None)}")
        print(f"created_at:      {pay_in.created_at}")
        print(f"in_order:        {getattr(order, 'id', None)} status={getattr(getattr(order, 'status', None), 'name', None)}")
        print(f"issuer:          {uname}")
        print()

        traces = list(
            PayInTraceLog.objects.filter(
                Q(pay_in=pay_in) | Q(merchant_order_id=pay_in.merchant_order_id or OID)
            )
            .order_by("created_at")[:80]
        )
        print(f"trace rows: {len(traces)}")
        for tr in traces:
            raw = tr.body if isinstance(tr.body, dict) else {}
            elapsed = raw.get("elapsed_ms") or raw.get("duration_ms") or raw.get("elapsed")
            prov = raw.get("psp_provider") or raw.get("provider") or ""
            snippet = str(raw)[:180] if raw else (tr.note or "")
            print(
                f"  {tr.created_at}  {tr.direction}  http={tr.status_code}  "
                f"elapsed={elapsed} psp={prov}  {tr.url[:80]}  {snippet}"
            )
        print("-" * 72)

        # соседний трафик mostbet KZT вокруг события
        if pay_in.created_at:
            t0 = pay_in.created_at - timedelta(hours=AROUND_H)
            t1 = pay_in.created_at + timedelta(hours=AROUND_H)
            near = (
                PayIn.objects.filter(
                    merchant__user__username__iexact="mostbet",
                    currency__symbol="KZT",
                    created_at__gte=t0,
                    created_at__lte=t1,
                )
                .select_related("status", "payment_system")
                .order_by("created_at")
            )
            print(f"mostbet KZT ±{AROUND_H}h around event: {near.count()}")
            by_status: dict[str, int] = {}
            by_ps: dict[str, int] = {}
            for row in near:
                st = getattr(row.status, "name", None) or "?"
                ps = getattr(row.payment_system, "name", None) or "?"
                by_status[st] = by_status.get(st, 0) + 1
                by_ps[ps] = by_ps.get(ps, 0) + 1
            print("  by status:", by_status)
            print("  by PS:", by_ps)

print()
print(
    """Дополнительно на хосте:

  docker compose logs --since 48h app 2>&1 | grep -F '767f0b5c-1c27-4e58-a1bd-30add8a57cb9' | tail -n 100

  docker compose logs --since 48h app 2>&1 | grep -Ei 'Read timed out|timed out|Timeout|mostbet' | tail -n 200

  # access / traefik (если есть)
  docker compose logs --since 48h traefik 2>&1 | grep -F '767f0b5c' | tail -n 50
"""
)
print("Готово.")
