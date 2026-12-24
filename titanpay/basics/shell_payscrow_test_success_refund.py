"""Тестовые заявки payscrow: успех мерчанту и возврат списания трейдеру mnotka.

Мерчант получает Success и callback. Заявка остаётся Completed, поэтому у mnotka
она видна как успешная. Деньги mnotka возвращаются: списание успеха откатывается,
начисленная комиссия трейдера и тимлида снимается. Баланс payscrow не трогается.

  ORDER_ID=7b116b17-250d-444a-b9e6-10cdaa09faa2 \\
  docker compose exec -T -e ORDER_ID app python manage.py shell \\
    < titanpay/basics/shell_payscrow_test_success_refund.py

  ORDER_ID=7b116b17-250d-444a-b9e6-10cdaa09faa2 APPLY=1 \\
  docker compose exec -T -e ORDER_ID -e APPLY app python manage.py shell \\
    < titanpay/basics/shell_payscrow_test_success_refund.py

Вторая заявка, успех со сменой суммы. NEW_AMOUNT — новая сумма в RUB:

  ORDER_ID=263a9c84-ce4f-4e87-b7be-ddd1398f7b07 NEW_AMOUNT=900 \\
  docker compose exec -T -e ORDER_ID -e NEW_AMOUNT app python manage.py shell \\
    < titanpay/basics/shell_payscrow_test_success_refund.py
"""
from __future__ import annotations

import os
from decimal import Decimal, InvalidOperation

from django.db import transaction

from basics.models import Balance
from payments.models import PayIn, PayInStatus
from trade.models import InOrder, Transaction, TransactionType

ALLOWED = {
    "7b116b17-250d-444a-b9e6-10cdaa09faa2": False,
    "263a9c84-ce4f-4e87-b7be-ddd1398f7b07": True,
}
MERCHANT = "payscrow"
TRADER = "mnotka"
REFUND_PREFIX = "Test refund mnotka:"
COMPLETABLE = {"New", "Money sent by user", "Expired", "Cancelled", "Cancelled by trader", "Arbitrage"}


def _apply() -> bool:
    return (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes", "on"}


def _send_cb() -> bool:
    return (os.environ.get("SEND_CALLBACK") or "1").strip().lower() not in {"0", "false", "no"}


def _new_amount() -> Decimal | None:
    raw = (os.environ.get("NEW_AMOUNT") or "").strip().replace(",", ".")
    if not raw:
        return None
    try:
        value = Decimal(raw).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        raise SystemExit(f"ERROR: NEW_AMOUNT={raw!r} не число")
    if value <= 0:
        raise SystemExit("ERROR: NEW_AMOUNT должен быть больше 0")
    return value


def _order_id() -> str:
    return (os.environ.get("ORDER_ID") or "").strip().lower()


def _trader(order: InOrder):
    if order.payment_details_id is None:
        return None
    return order.payment_details.group.trader


def _already_refunded(order: InOrder) -> bool:
    return Transaction.objects.filter(
        linked_in_order=order,
        comment__startswith=REFUND_PREFIX,
    ).exists()


def _balances(trader) -> tuple[Decimal, Decimal]:
    trader.balance_usdt.refresh_from_db()
    trader.frozen_balance_usdt.refresh_from_db()
    return trader.balance_usdt.amount, trader.frozen_balance_usdt.amount


def inspect(pay_in: PayIn) -> None:
    order = pay_in.order
    trader = _trader(order) if order is not None else None
    print("=== inspect ===")
    print(f"  pay_in={pay_in.id} status={pay_in.status.name if pay_in.status_id else None}")
    print(f"  amount={pay_in.amount} recalculated={int(bool(pay_in.recalculated))}")
    print(f"  payment_system={pay_in.payment_system.name if pay_in.payment_system_id else None}")
    print(f"  merchant={pay_in.merchant.user.username if pay_in.merchant_id else None}")
    if order is None:
        print("  ERROR: no InOrder")
        return
    print(f"  in_order={order.id} status={order.status.name if order.status_id else None}")
    print(f"  order_amount={order.amount} usd={order.usd_amount} trader_fee={order.trader_fee}")
    if trader is None:
        print("  trader=None")
        return
    available, frozen = _balances(trader)
    print(f"  trader={trader.user.username} available={available} frozen={frozen}")
    print(f"  already_refunded={int(_already_refunded(order))}")
    if pay_in.merchant_id and pay_in.merchant.balance_id:
        pay_in.merchant.balance.refresh_from_db()
        print(f"  merchant_balance={pay_in.merchant.balance.amount}")


def _refund_trader(order: InOrder) -> None:
    if _already_refunded(order):
        print("  refund already done")
        return
    trader = _trader(order)
    blockchain = Balance.objects.get(type=3)
    aggregator = Balance.objects.get(type=2)
    deposit = TransactionType.objects.get(name="Deposit")
    charge = TransactionType.objects.get(name="Charge")

    returned = Decimal("0")
    charges = Transaction.objects.filter(
        linked_in_order=order,
        comment="In-order completed",
        from_balance_id=trader.frozen_balance_usdt_id,
    )
    for tx in charges:
        Transaction.create(
            _from=blockchain,
            _to=trader.balance_usdt,
            value=tx.value,
            _transaction_type=deposit,
            _linked_in_order=order,
            _comment=REFUND_PREFIX + " return charge",
        )
        returned += tx.value
        print(f"  + trader charge returned {tx.value}")

    commissions = Transaction.objects.filter(
        linked_in_order=order,
        comment="Commission",
        to_balance_id=trader.balance_usdt_id,
    )
    for tx in commissions:
        Transaction.create(
            _from=trader.balance_usdt,
            _to=aggregator,
            value=tx.value,
            _transaction_type=charge,
            _linked_in_order=order,
            _comment=REFUND_PREFIX + " claw commission",
        )
        print(f"  - trader commission clawed {tx.value}")

    teamlead_txs = Transaction.objects.filter(
        linked_in_order=order,
        comment="Teamlead commission",
        from_balance_id=trader.balance_usdt_id,
    )
    for tx in teamlead_txs:
        Transaction.create(
            _from=tx.to_balance,
            _to=trader.balance_usdt,
            value=tx.value,
            _transaction_type=deposit,
            _linked_in_order=order,
            _comment=REFUND_PREFIX + " return teamlead",
        )
        print(f"  + teamlead share returned {tx.value}")

    if returned <= 0:
        raise RuntimeError("Не нашёл списание In-order completed у mnotka — возврат остановлен")


def apply(pay_in: PayIn, new_amount: Decimal | None) -> None:
    order = pay_in.order
    if order is None:
        raise RuntimeError("PayIn has no InOrder")
    merchant_before = None
    if pay_in.merchant.balance_id:
        pay_in.merchant.balance.refresh_from_db()
        merchant_before = pay_in.merchant.balance.amount

    with transaction.atomic():
        locked = InOrder.objects.select_for_update(of=("self",)).get(pk=order.pk)
        state = locked.status.name if locked.status_id else None
        print(f"  complete from InOrder status={state}")
        if state == "Completed":
            print("  InOrder already Completed")
        elif state in COMPLETABLE:
            locked.complete_from_psp_success(paid_amount=new_amount)
            print("  -> complete_from_psp_success")
        else:
            raise RuntimeError(f"Refuse to complete from InOrder status={state}")

        locked.refresh_from_db()
        _refund_trader(locked)

        pay_in.refresh_from_db()
        if not pay_in.status or pay_in.status.name != "Success":
            if _send_cb():
                pay_in.success()
                print("  -> PayIn Success + callback")
            else:
                pay_in.status = PayInStatus.objects.get(name="Success")
                pay_in.save(update_fields=["status", "updated_at"])
                print("  -> PayIn Success (no callback)")
        elif _send_cb():
            pay_in.send_callback({"status": "Success"})
            print("  -> callback re-sent")

    pay_in.refresh_from_db()
    order.refresh_from_db()
    trader = _trader(order)
    available, frozen = _balances(trader)
    print(
        f"DONE pay_in={pay_in.status.name} amount={pay_in.amount} "
        f"recalculated={int(bool(pay_in.recalculated))} in_order={order.status.name}"
    )
    print(f"  trader={trader.user.username} available={available} frozen={frozen}")
    if merchant_before is not None:
        pay_in.merchant.balance.refresh_from_db()
        print(f"  merchant_balance {merchant_before} -> {pay_in.merchant.balance.amount}")
    print("  mnotka still sees the order as Completed")


def run() -> None:
    order_id = _order_id()
    if order_id not in ALLOWED:
        raise SystemExit("ERROR: ORDER_ID должен быть одной из двух тестовых заявок payscrow")
    needs_amount = ALLOWED[order_id]
    new_amount = _new_amount()
    if needs_amount and new_amount is None:
        raise SystemExit("ERROR: для второй заявки задайте NEW_AMOUNT=<новая сумма RUB>")
    if not needs_amount and new_amount is not None:
        raise SystemExit("ERROR: первая заявка закрывается без смены суммы, NEW_AMOUNT не нужен")

    print(f"ORDER_ID={order_id} APPLY={int(_apply())} NEW_AMOUNT={new_amount or '-'}")
    pay_in = (
        PayIn.objects.select_related(
            "status",
            "payment_system",
            "merchant__user",
            "merchant__balance",
            "order__status",
            "order__payment_details__group__trader__user",
            "order__payment_details__group__trader__balance_usdt",
            "order__payment_details__group__trader__frozen_balance_usdt",
        )
        .filter(id=order_id)
        .first()
    )
    if pay_in is None:
        raise SystemExit("NOT FOUND")
    inspect(pay_in)

    merchant = pay_in.merchant.user.username if pay_in.merchant_id else ""
    trader = _trader(pay_in.order) if pay_in.order_id else None
    trader_name = trader.user.username if trader is not None else ""
    if merchant.lower() != MERCHANT:
        raise SystemExit(f"ERROR: merchant={merchant}, ожидался payscrow")
    if trader_name.lower() != TRADER:
        raise SystemExit(f"ERROR: trader={trader_name}, ожидался mnotka")

    if not _apply():
        print("DRY-RUN — APPLY=1 закроет в Success, отправит callback и вернёт mnotka списание")
        return
    apply(pay_in, new_amount)


if not str(__name__).startswith("basics."):
    run()
