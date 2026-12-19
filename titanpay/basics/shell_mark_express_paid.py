"""Отметить Express-заявку оплаченной (для шага «Оплата, вебхук и реальная комиссия»).

Не отменять заявку — Express ждёт status=success + webhook status_changed.

  # dry-run
  docker compose exec -T -e ORDER_ID=3c3379b7745aab511562e9b543d84e45 \\
    app python manage.py shell < titanpay/basics/shell_mark_express_paid.py

  # apply
  docker compose exec -T -e APPLY=1 -e ORDER_ID=3c3379b7745aab511562e9b543d84e45 \\
    app python manage.py shell < titanpay/basics/shell_mark_express_paid.py

Опционально: PAID_AMOUNT=1000 (по умолчанию payment_amount заявки).
"""
from __future__ import annotations

import os
from decimal import Decimal

from payments.integrations.express.models import ExpressOrder
from payments.integrations.express.services import mark_order_paid, net_usdt_for

APPLY = os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}
ORDER_ID = (os.environ.get("ORDER_ID") or "").strip().lower()
PAID_RAW = (os.environ.get("PAID_AMOUNT") or "").strip()


def run() -> None:
    if not ORDER_ID:
        print("Set ORDER_ID=... (32 hex)")
        return
    order = (
        ExpressOrder.objects.select_related("method", "config")
        .filter(external_id=ORDER_ID)
        .first()
    )
    if order is None:
        print(f"  ! ExpressOrder {ORDER_ID} not found")
        return
    paid = Decimal(PAID_RAW) if PAID_RAW else order.payment_amount
    expected = net_usdt_for(order.method, paid)
    print("=" * 60)
    print(f"Express mark paid APPLY={int(APPLY)}")
    print(f"  id        : {order.external_id}")
    print(f"  method    : {order.method.code} fee={order.method.total_fee}%")
    print(f"  status    : {order.status} → success")
    print(f"  paid      : {paid}")
    print(f"  usdt_rate : {order.method.usdt_rate}")
    print(f"  net_usdt  : {expected}")
    print(f"  is_test   : {order.is_test}")
    print("=" * 60)
    if not APPLY:
        print("Dry run. Re-run with APPLY=1.")
        return
    mark_order_paid(order, paid=paid)
    order.refresh_from_db()
    print(f"Done. status={order.status} paid_amount={order.paid_amount} net_usdt={order.net_usdt}")
    print("Then click «Проверить» in Express panel.")


run()
