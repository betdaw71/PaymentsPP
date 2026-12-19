"""Подтвердить pay-in в Success (+ merchant callback).

Ищет по PayIn.id / InOrder.id / merchant_order_id.

  # осмотр
  ORDER_ID=bad1920a-6e72-4abc-93ab-810a7a27408f \\
  docker compose exec -T -e ORDER_ID app python manage.py shell \\
    < titanpay/basics/shell_force_payin_success.py

  # в успех
  ORDER_ID=bad1920a-6e72-4abc-93ab-810a7a27408f APPLY=1 \\
  docker compose exec -T -e ORDER_ID -e APPLY app python manage.py shell \\
    < titanpay/basics/shell_force_payin_success.py
"""
from __future__ import annotations

import os
import re
import uuid
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from payments.models import PayIn, PayInStatus
from payments.psp_payin import ensure_psp_frozen_for_complete
from trade.models import InOrder, InOrderStatus, InOrderStatusChange

ORDER_ID = (os.environ.get("ORDER_ID") or os.environ.get("MERCHANT_ORDER_ID") or "").strip()
APPLY = (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes", "on"}
SEND_CB = (os.environ.get("SEND_CALLBACK") or "1").strip().lower() not in {"0", "false", "no"}


_UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


def _as_uuid(raw: str):
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError, AttributeError):
        return None


def _extract_uuid(raw: str):
    uid = _as_uuid(raw)
    if uid is not None:
        return uid
    match = _UUID_RE.search(str(raw) or "")
    if match:
        return _as_uuid(match.group(0))
    return None


def find_payin(raw: str) -> PayIn | None:
    qs = PayIn.objects.select_related(
        "status",
        "currency",
        "payment_system",
        "merchant__user",
        "order__status",
        "order__payment_details__group__trader__user",
        "order__solution__merchant__user",
        "order__solution__payment_system",
    )
    uid = _extract_uuid(raw)
    if uid is not None:
        hit = qs.filter(Q(id=uid) | Q(order_id=uid)).order_by("-created_at").first()
        if hit is not None:
            return hit
    hit = qs.filter(merchant_order_id=raw).order_by("-created_at").first()
    if hit is not None:
        return hit
    if uid is not None:
        return qs.filter(merchant_order_id=str(uid)).order_by("-created_at").first()
    return None


def inspect(pay_in: PayIn) -> None:
    order = pay_in.order
    print("=== inspect ===")
    print(f"  merchant_order_id={pay_in.merchant_order_id}")
    print(f"  pay_in={pay_in.id} status={pay_in.status.name if pay_in.status_id else None}")
    print(f"  amount={pay_in.amount} {pay_in.currency.symbol if pay_in.currency_id else '?'}")
    print(f"  payment_system={pay_in.payment_system.name if pay_in.payment_system_id else None}")
    print(f"  merchant={pay_in.merchant.user.username if pay_in.merchant_id else None}")
    if order is None:
        print("  ERROR: no InOrder")
        return
    print(f"  in_order={order.id} status={order.status.name if order.status_id else None}")
    pd = order.payment_details
    if pd and pd.group_id and pd.group.trader_id:
        print(
            f"  detail={pd.id} trader={pd.group.trader.user.username} "
            f"ps={pd.group.payment_system.name if pd.group.payment_system_id else None}"
        )
    else:
        print("  detail=None")


def apply(pay_in: PayIn) -> None:
    order = pay_in.order
    if order is None:
        raise RuntimeError("PayIn has no InOrder")
    if order.payment_details_id is None:
        raise RuntimeError(
            "InOrder has no payment_details — нельзя закрыть без реквизита. "
            "Сначала назначьте группу/detail."
        )

    with transaction.atomic():
        # of=("self",): иначе FOR UPDATE + nullable join → NotSupportedError
        od = InOrder.objects.select_for_update(of=("self",)).get(pk=order.pk)
        st = od.status.name if od.status_id else None
        print(f"  complete from InOrder status={st}")

        already_done = st == "Completed"
        if already_done:
            print("  InOrder already Completed")
        elif st in {"New", "Money sent by user", "Expired", "Cancelled", "Cancelled by trader", "Arbitrage"}:
            ensure_psp_frozen_for_complete(od)
            od.complete_from_psp_success(paid_amount=None)
            print("  -> complete_from_psp_success (PayIn Success sync + callback внутри)")
        elif st == "Cannot process":
            raise RuntimeError(
                "Cannot process без реквизита/переназначения — "
                "используйте shell_force_melbet_payin_success.py с TRADER=..."
            )
        else:
            raise RuntimeError(f"Refuse to complete from InOrder status={st}")

        pi = PayIn.objects.select_for_update(of=("self",)).get(pk=pay_in.pk)
        if not pi.status or pi.status.name != "Success":
            if SEND_CB:
                pi.success()
                print("  -> PayIn Success + callback (sync missed)")
            else:
                ok = PayInStatus.objects.get(name="Success")
                pi.status = ok
                pi.updated_at = timezone.now()
                pi.save(update_fields=["status", "updated_at"])
                print("  -> PayIn Success (no callback)")
        elif already_done and SEND_CB:
            pi.send_callback({"status": "Success"})
            print("  -> callback re-sent (уже был Success)")

    pay_in.refresh_from_db()
    order.refresh_from_db()
    print(
        f"DONE pay_in={pay_in.status.name} in_order={order.status.name} "
        f"trader={order.payment_details.group.trader.user.username if order.payment_details_id else None}"
    )


def run() -> None:
    if not ORDER_ID:
        print("ERROR: set ORDER_ID=...")
        return
    print(f"ORDER_ID={ORDER_ID} APPLY={APPLY} SEND_CALLBACK={int(SEND_CB)}")
    pay_in = find_payin(ORDER_ID)
    if pay_in is None:
        print("NOT FOUND")
        return
    inspect(pay_in)
    if not APPLY:
        print("DRY-RUN — set APPLY=1 to complete + callback")
        return
    apply(pay_in)


run()
