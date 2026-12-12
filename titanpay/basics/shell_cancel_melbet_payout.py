"""Отменить вывод Melbet без новой попытки в каскаде.

Возвращает холд мерчанту, ставит PayOut Failed и шлёт их callback.
deal_expired() здесь не вызывается: он создаёт новую заявку.

Просмотр:
  MERCHANT_ORDER_ID=5638892595 \\
  docker compose exec -T -e MERCHANT_ORDER_ID app \\
    python manage.py shell < titanpay/basics/shell_cancel_melbet_payout.py

Отмена:
  MERCHANT_ORDER_ID=5638892595 APPLY=1 \\
  docker compose exec -T -e MERCHANT_ORDER_ID -e APPLY app \\
    python manage.py shell < titanpay/basics/shell_cancel_melbet_payout.py
"""
from __future__ import annotations

import os

from django.db import transaction
from django.utils import timezone

from payments.integrations.melbet.callbacks import try_send_melbet_payout_callback
from payments.models import PayOut
from trade.models import OutOrder, OutOrderStatus, OutOrderStatusChange, Transaction

MOID = (os.environ.get("MERCHANT_ORDER_ID") or os.environ.get("ORDER_ID") or "").strip()
APPLY = (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes"}
FORCE = (os.environ.get("FORCE") or "").strip().lower() in {"1", "true", "yes"}
SEND_CB = (os.environ.get("SEND_CALLBACK") or "1").strip().lower() not in {"0", "false", "no"}

OPEN = {"New"}
PAID_OUT = {"Money sent by trader", "Completed", "Arbitrage", "Manual check", "Recalculation"}
TERMINAL = {"Cancelled by support", "Cancelled", "Expired", "Cannot process"}


def _candidates(raw: str) -> list[str]:
    raw = (raw or "").strip()
    out = [raw]
    if raw.isdigit():
        out.append(f"w{raw}")
        out.append(f"W{raw}")
    elif raw[:1].lower() == "w" and raw[1:].isdigit():
        out.append(raw[1:])
    seen: set[str] = set()
    uniq: list[str] = []
    for item in out:
        if item and item not in seen:
            seen.add(item)
            uniq.append(item)
    return uniq


def _find(raw: str) -> PayOut | None:
    related = (
        "status",
        "currency",
        "payment_system",
        "merchant__user",
        "order__status",
        "order__solution__merchant__user",
        "order__solution__payment_system",
        "order__payment_details__group__trader__user",
    )
    for cand in _candidates(raw):
        po = (
            PayOut.objects.filter(merchant_order_id=cand)
            .select_related(*related)
            .order_by("-created_at")
            .first()
        )
        if po is not None:
            return po
    return None


def _open_freeze(order: OutOrder) -> bool:
    freezes = Transaction.objects.filter(
        linked_out_order=order, transaction_type__name="Freeze"
    ).count()
    releases = Transaction.objects.filter(
        linked_out_order=order, transaction_type__name="Deposit"
    ).count()
    return freezes > releases


def inspect(pay_out: PayOut) -> None:
    order = pay_out.order
    print("=== inspect ===")
    print(f"  merchant_order_id={pay_out.merchant_order_id}")
    print(f"  pay_out={pay_out.id} status={pay_out.status.name if pay_out.status_id else None}")
    print(f"  amount={pay_out.amount} {pay_out.currency.symbol if pay_out.currency_id else '?'}")
    print(f"  payment_system={pay_out.payment_system.name if pay_out.payment_system_id else None}")
    print(f"  merchant={pay_out.merchant.user.username if pay_out.merchant_id else None}")
    if order is None:
        print("  ERROR: no OutOrder")
        return
    print(f"  out_order={order.id} status={order.status.name if order.status_id else None}")
    if order.payment_details_id:
        print(f"  trader={order.payment_details.group.trader.user.username}")
    else:
        print("  trader=None")
    print(f"  open_freeze={_open_freeze(order)}")


def apply(pay_out: PayOut) -> None:
    if pay_out.order_id is None:
        raise RuntimeError("PayOut has no OutOrder")

    with transaction.atomic():
        od = (
            OutOrder.objects.select_for_update(of=("self",))
            .select_related("status", "payment_details", "solution")
            .get(pk=pay_out.order_id)
        )
        st = od.status.name if od.status_id else None
        print(f"  locked status={st}")
        if st in PAID_OUT and not FORCE:
            raise RuntimeError(
                f"Refuse to cancel from OutOrder status={st}. "
                "Деньги уже могли уйти трейдеру. Повтор с FORCE=1, если отмену подтвердили."
            )
        if st == "Completed" and not FORCE:
            raise RuntimeError("Refuse to cancel a Completed payout")

        if st in TERMINAL or (pay_out.status_id and pay_out.status.name in {"Failed", "Declined"} and st in TERMINAL):
            print("  already terminal — ledger unchanged")
        elif st in OPEN or (st in PAID_OUT and FORCE) or st == "Completed":
            if st == "Completed":
                od.cancel_support()
                print("  -> reversed Completed via cancel_support")
            else:
                status = OutOrderStatus.objects.get(name="Cancelled by support")
                od.status = status
                od.updated_date = timezone.now()
                od.save(update_fields=["status", "updated_date"])
                if _open_freeze(od):
                    od.unfreeze("Merchant cancel")
                    print("  + unfreeze")
                else:
                    print("  freeze already released")
                if od.payment_details_id:
                    od.decrease_current_volume()
                OutOrderStatusChange.create(order=od, status=status)
                print("  -> Cancelled by support, PayOut Failed")
        else:
            raise RuntimeError(f"Refuse to cancel from OutOrder status={st}")

    pay_out.refresh_from_db()
    print(
        f"DONE pay_out={pay_out.status.name if pay_out.status_id else None} "
        f"out_order={pay_out.order.status.name if pay_out.order_id and pay_out.order.status_id else None}"
    )
    if SEND_CB and (not pay_out.status_id or pay_out.status.name in {"Failed", "Declined"}):
        sent = try_send_melbet_payout_callback(pay_out, status_name="Failed")
        print(f"  melbet callback scheduled/sent={sent}")


def run() -> None:
    if not MOID:
        print("ERROR: set MERCHANT_ORDER_ID=...")
        return
    print(f"MERCHANT_ORDER_ID={MOID} APPLY={APPLY} FORCE={FORCE}")
    pay_out = _find(MOID)
    if pay_out is None:
        print("NOT FOUND PayOut by merchant_order_id")
        return
    merchant = pay_out.merchant.user.username if pay_out.merchant_id else ""
    if merchant not in {"melbet", "melbet_test"}:
        print(f"ERROR: merchant={merchant}, expected melbet")
        return
    inspect(pay_out)
    if not APPLY:
        print("DRY-RUN — set APPLY=1 to cancel and send Failed callback")
        return
    apply(pay_out)


run()
