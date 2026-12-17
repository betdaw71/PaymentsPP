"""Отменить pay-in (Failed/Cancelled) + merchant callback + PSP cancel.

  ORDER_ID=89434be6-c85f-4c5c-abe6-3584fc549573 \\
  docker compose exec -T -e ORDER_ID app python manage.py shell \\
    < titanpay/basics/shell_force_payin_cancel.py

  ORDER_ID=... APPLY=1 docker compose exec -T -e ORDER_ID -e APPLY app \\
    python manage.py shell < titanpay/basics/shell_force_payin_cancel.py
"""
from __future__ import annotations

import os
import re
import uuid

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from payments.models import PayIn, PayInStatus
from payments.psp_payin import cancel_psp_if_linked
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
        print(f"  trader={pd.group.trader.user.username} detail={pd.id}")
    else:
        print("  detail=None")


def _cancel_astrum_local_aware(pay_in: PayIn) -> None:
    """Astrum cancel через профиль трейдера заявки (local vs primary)."""
    from payments.astrum_client import (
        AstrumPayInSession,
        profile_for_trader,
        _request,
    )

    try:
        s = AstrumPayInSession.objects.get(pay_in=pay_in)
    except Exception:
        return
    order = pay_in.order
    trader = None
    if order and order.payment_details_id and order.payment_details.group_id:
        trader = order.payment_details.group.trader
    profile = profile_for_trader(trader) if trader else None
    ext = s.external_id or str(pay_in.id)
    ok, data = _request(
        "PUT",
        "/source/deal/cancel",
        json_payload={"foreignId": str(ext)},
        profile=profile,
    )
    print(f"  astrum cancel ok={ok} data={data}")


def apply(pay_in: PayIn) -> None:
    order = pay_in.order
    if order is None:
        if SEND_CB:
            pay_in.failed()
        else:
            st = PayInStatus.objects.get(name="Failed")
            pay_in.status = st
            pay_in.updated_at = timezone.now()
            pay_in.save(update_fields=["status", "updated_at"])
        print("PayIn Failed (no InOrder)")
        return

    with transaction.atomic():
        od = InOrder.objects.select_for_update(of=("self",)).get(pk=order.pk)
        st = od.status.name if od.status_id else None
        print(f"  cancel from InOrder status={st}")

        if st in {"Cancelled", "Cancelled by support", "Cancelled by trader", "Expired", "Cannot process"}:
            print(f"  InOrder already terminal ({st})")
        elif st == "New":
            od.cancel_order()
            print("  -> cancel_order (Cancelled)")
        elif st == "Money sent by user":
            od.deal_time_expired()
            print("  -> deal_time_expired (Expired)")
        elif st == "Completed":
            raise RuntimeError("Refuse: already Completed — нужен reverse/chargeback, не простая отмена")
        else:
            raise RuntimeError(f"Refuse to cancel from InOrder status={st}")

        pi = PayIn.objects.select_for_update(of=("self",)).get(pk=pay_in.pk)
        terminal = {"Failed", "Declined"}
        if not pi.status or pi.status.name not in terminal:
            if SEND_CB:
                pi.failed()
                print("  -> PayIn Failed + callback")
            else:
                failed = PayInStatus.objects.get(name="Failed")
                pi.status = failed
                pi.updated_at = timezone.now()
                pi.save(update_fields=["status", "updated_at"])
                print("  -> PayIn Failed (no callback)")
        elif SEND_CB:
            pi.send_callback({"status": "Failed"})
            print("  -> callback re-sent (уже Failed/Declined)")

    # PSP cancel вне atomic (HTTP)
    try:
        _cancel_astrum_local_aware(pay_in)
    except Exception as exc:
        print(f"  ! astrum cancel err={exc}")
    try:
        cancel_psp_if_linked(pay_in)
        print("  cancel_psp_if_linked done")
    except Exception as exc:
        print(f"  ! cancel_psp_if_linked err={exc}")

    pay_in.refresh_from_db()
    if pay_in.order_id:
        pay_in.order.refresh_from_db()
    print(
        f"DONE pay_in={pay_in.status.name} "
        f"in_order={pay_in.order.status.name if pay_in.order_id else None}"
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
        print("DRY-RUN — set APPLY=1 to cancel + callback")
        return
    apply(pay_in)


run()
